"""
Background Embedding Worker
============================

Listens for EmbeddingRequested events and generates embeddings in batches.

Architecture:
- Event-driven: Subscribes to all *EmbeddingRequested events
- Batch processing: Processes entities in groups every 30-60s
- Zero latency impact: User creation returns immediately
- Graceful degradation: Errors don't block entity creation
- A private note is never embedded (canon P3): a note can be marked
  ``private: true`` after its request was queued, and the request still holds
  its text, so each batch reads which of its notes (and chunk parents) are
  private now or deleted — one read per batch, none for a batch with no note —
  and drops their requests BEFORE generation, unretried. Fails CLOSED: when
  that read fails, no note's text is sent that pass.
- Content-hash idempotency (ADR-074 §8): stored embedding_text_hash (entities)
  / embedding_source_text (chunks) is checked BEFORE generation — unchanged
  text is skipped, so force re-ingests don't re-embed the corpus. Fails OPEN.
- Announces each stored entity embedding (``EmbeddingStored``) once its batch's
  vectors are all stored, so a reader of the new vector runs once it exists — task
  grounding (``TaskGroundingService``) — and delays no store

Performance:
- Batch size: 25 entities per batch
- Interval: 30 seconds between batches
- Concurrency: items in a batch embed concurrently (the inference clients
  are single-text, so "batching" is concurrency, not a batch endpoint)

Retry policy (bounded — no infinite loops):
- Generation failures are PER ITEM: one poison text never fails its batchmates
- Each request retries up to MAX_GENERATION_ATTEMPTS, then is dropped with an
  error log (and a Prometheus `status="dropped"` count)
- Re-queueing respects MAX_QUEUE_SIZE; overflow drops instead of growing
- Storage failures (Neo4j-side) are not re-queued — they are logged and counted
- A request dropped because its note is private or deleted, or whose store the
  backend refused for a private note, is not re-queued and is not counted as a
  failure

Implementation:
- Queue pending requests in memory (wrapped with an attempt counter)
- Process batches on timer (asyncio.sleep loop)
- Update Neo4j nodes with embeddings
- Log success/failures for debugging

Two run modes:
- App process: start() — subscribe + timer loop (dev bootstrap background task)
- Script process: subscribe() before the sync, then drain() once after — so a
  one-shot sync's embedding events are processed in-process instead of
  evaporating with the script (ADR-074 script-mode freshness)
"""

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.type_hints import EntityUID

if TYPE_CHECKING:
    from datetime import datetime

    from core.services.embeddings_service import EmbeddingsService

from core.events import ChunkEmbeddingRequested, ReferenceChunkEmbeddingRequested, publish_event
from core.events.embedding_events import EmbeddingRequested, EmbeddingStored
from core.events.embedding_publisher import EMBEDDING_EVENT_TYPES
from core.ports.infrastructure_protocols import EventBusOperations
from core.services.embeddings_service import EMBEDDING_VERSION, is_private_note_refusal
from core.utils.exception_types import NEO4J_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.result_simplified import Result

_EMBEDDING_EXCEPTIONS = (*NEO4J_EXCEPTIONS, ConnectionError, TimeoutError)

# Generation attempts per request before the worker gives up on it.
MAX_GENERATION_ATTEMPTS = 5
# Re-queue overflow guard — beyond this, failed requests drop instead of growing the queue.
MAX_QUEUE_SIZE = 1000


class _StoreOutcome(Enum):
    """What became of one entity store."""

    STORED = "stored"
    REFUSED = "refused"  # the store refused a private note
    FAILED = "failed"


#: Chunk parents the worker asks about: a note, or a parent whose label the request
#: does not carry. Every other parent (PathStep, Ku, a canon book) is never private.
_CHUNK_PARENTS_TO_CHECK: frozenset[str | None] = frozenset({NeoLabel.USER_ENTRY.value, None})


@dataclass
class _PendingRequest:
    """A queued entity-embedding request with its retry budget."""

    event: EmbeddingRequested
    attempts: int = field(default=0)


@dataclass
class _PendingChunkRequest:
    """A queued chunk-embedding request with its retry budget.

    Carries either a curriculum ``ChunkEmbeddingRequested`` or a canon
    ``ReferenceChunkEmbeddingRequested`` — the batch selects the matching
    adapter per request by the event's concrete type.
    """

    event: ChunkEmbeddingRequested | ReferenceChunkEmbeddingRequested
    attempts: int = field(default=0)


class EmbeddingBackgroundWorker:
    """
    Background worker that listens for embedding events and processes in batches.

    Zero-latency async embedding generation for all activity domains.

    Metrics Tracking:
    - Total entities processed
    - Success/failure counts
    - Average batch size
    - Processing time per batch
    """

    def __init__(
        self,
        event_bus: EventBusOperations,
        embeddings_service: EmbeddingsService,
        content_adapter: Any | None = None,  # Neo4jContentAdapter for chunk storage
        reference_chunk_adapter: Any | None = None,  # Neo4jReferenceChunkAdapter for canon chunks
        batch_size: int = 25,
        batch_interval_seconds: int = 30,
        prometheus_metrics: Any | None = None,  # PrometheusMetrics for real-time instrumentation
    ) -> None:
        """
        Initialize background worker.

        Args:
            event_bus: Event bus for subscribing to embedding requests
            embeddings_service: EmbeddingsService for generating + storing embeddings
                (owns version/model metadata — the worker never writes those itself)
            content_adapter: Neo4jContentAdapter for chunk embedding storage (optional)
            reference_chunk_adapter: Neo4jReferenceChunkAdapter for canon
                reference-chunk embedding storage (optional; parallel to
                content_adapter, selected by event type)
            batch_size: Number of entities to process per batch
            batch_interval_seconds: Seconds between batch processing runs
            prometheus_metrics: PrometheusMetrics for exposing metrics
        """
        self.event_bus = event_bus
        self.embeddings_service = embeddings_service
        self.content_adapter = content_adapter
        self.reference_chunk_adapter = reference_chunk_adapter
        self.batch_size = batch_size
        self.batch_interval = batch_interval_seconds
        self.prometheus_metrics = prometheus_metrics
        self._pending_requests: list[_PendingRequest] = []
        self._pending_chunk_requests: list[_PendingChunkRequest] = []
        self.logger = get_logger("skuel.background.embeddings")
        self._queue_lock: asyncio.Lock = asyncio.Lock()

        # Internal counters behind get_metrics() (unit-test introspection);
        # the external surface is Prometheus (skuel_embedding_* series).
        self._total_processed = 0
        self._total_success = 0
        self._total_failed = 0
        self._total_dropped = 0
        self._total_skipped = 0
        self._batches_processed = 0
        self._started_at: datetime | None = None

    def subscribe(self) -> None:
        """
        Register this worker's queue callbacks on the event bus.

        Split from ``start()`` so one-shot script callers (``vault_bridge_sync``)
        can subscribe BEFORE their sync publishes embedding events, then
        ``drain()`` the queues once — without the timer loop. In the app process,
        ``start()`` calls this and then loops.
        """
        # DERIVED from the publisher's map: iterating EMBEDDING_EVENT_TYPES makes
        # "publishable" and "subscribed" the same fact, so a type that gains an
        # event class is subscribed by that alone.
        # UserEntry rides this loop like the rest — it is pipeline-scoped at the
        # PUBLISHER (UserEntryService gates on Pipeline.grounds_knowledge and
        # ``private``); a note marked private after its request was queued is
        # dropped here, before generation (_drop_private_requests).
        for event_cls in EMBEDDING_EVENT_TYPES.values():
            self.event_bus.subscribe(event_cls, self._queue_request)

        # Chunk events are NOT in that map and stay explicit: they carry no
        # EntityType, land in a separate queue, and are keyed by chunk uid.
        # Subscribe to chunk embedding requests (separate queue). Both the
        # curriculum and canon reference variants share the queue and the
        # _PendingChunkRequest wrapper — the batch routes each to its adapter
        # by event type.
        self.event_bus.subscribe(ChunkEmbeddingRequested, self._queue_chunk_request)
        self.event_bus.subscribe(ReferenceChunkEmbeddingRequested, self._queue_chunk_request)

    async def start(self) -> Result[None]:
        """
        Start listening for embedding events.

        Subscribes to all domain embedding request events and starts batch processing loop.
        """
        self.subscribe()

        # Track start time for metrics
        from datetime import datetime

        self._started_at = datetime.now()

        self.logger.info(
            f"🔄 Embedding background worker started (batch_size={self.batch_size}, "
            f"interval={self.batch_interval}s)"
        )

        # Start batch processing loop
        await self._process_batches_loop()
        return Result.ok(None)

    async def drain(  # skuel-lint: disable=SKUEL005 -- script-mode drain returns processed counts; failures re-queue with bounded retries (fail-soft worker)
        self,
    ) -> dict[str, int]:
        """
        Process both queues until empty, once — no timer loop.

        The script-mode counterpart to ``start()`` (ADR-074 script-mode
        freshness): a one-shot sync (``vault_bridge_sync``) calls
        ``subscribe()`` before ingesting, then drains after, so the embedding
        events its ingest published are processed in the same process instead
        of evaporating when the script exits. Terminates: per-request retries
        are bounded by MAX_GENERATION_ATTEMPTS, so re-queued failures cannot
        loop forever.

        Returns:
            Counts of dequeued work: ``entity_requests`` and ``chunk_parents``
            (bounded retries re-dequeue, so counts include retry passes).
        """
        entity_requests = 0
        chunk_parents = 0
        while self._pending_requests or self._pending_chunk_requests:
            if self._pending_requests:
                batch = await self._dequeue_entity_batch()
                entity_requests += len(batch)
                await self._process_batch(batch)
            if self._pending_chunk_requests:
                chunk_batch = await self._dequeue_chunk_batch()
                chunk_parents += len(chunk_batch)
                await self._process_chunk_batch(chunk_batch)
        return {"entity_requests": entity_requests, "chunk_parents": chunk_parents}

    async def _queue_request(self, event: EmbeddingRequested) -> None:
        """
        Add embedding request to pending queue.

        Args:
            event: EmbeddingRequested event from entity creation
        """
        async with self._queue_lock:
            self._pending_requests.append(_PendingRequest(event))
        self.logger.debug(
            f"Queued embedding request for {event.entity_type} {event.entity_uid} "
            f"(queue size: {len(self._pending_requests)})"
        )

    async def _queue_chunk_request(
        self, event: ChunkEmbeddingRequested | ReferenceChunkEmbeddingRequested
    ) -> None:
        """
        Add chunk embedding request to pending queue.

        Args:
            event: ChunkEmbeddingRequested (curriculum) or
                ReferenceChunkEmbeddingRequested (canon) event from ingestion or
                regeneration
        """
        async with self._queue_lock:
            self._pending_chunk_requests.append(_PendingChunkRequest(event))
        self.logger.debug(
            f"Queued chunk embedding request for {event.parent_uid} "
            f"({len(event.chunk_uids)} chunks, queue size: {len(self._pending_chunk_requests)})"
        )

    async def _dequeue_entity_batch(self) -> list[_PendingRequest]:
        """Slice up to batch_size entity requests off the queue, under the lock."""
        async with self._queue_lock:
            batch = self._pending_requests[: self.batch_size]
            self._pending_requests = self._pending_requests[self.batch_size :]
        return batch

    async def _dequeue_chunk_batch(self) -> list[_PendingChunkRequest]:
        """Slice up to batch_size chunk requests off the queue, under the lock."""
        async with self._queue_lock:
            batch = self._pending_chunk_requests[: self.batch_size]
            self._pending_chunk_requests = self._pending_chunk_requests[self.batch_size :]
        return batch

    async def _process_batches_loop(self) -> None:
        """
        Process pending embedding requests in batches every N seconds.

        Infinite loop that runs batch processing at regular intervals.
        Processes both entity embeddings and chunk embeddings.

        Exposes queue sizes to Prometheus in real-time.
        """
        while True:
            await asyncio.sleep(self.batch_interval)

            # Update Prometheus queue size gauges
            if self.prometheus_metrics:
                self.prometheus_metrics.ai.embedding_queue_size.labels(queue_type="entity").set(
                    len(self._pending_requests)
                )

                self.prometheus_metrics.ai.embedding_queue_size.labels(queue_type="chunk").set(
                    len(self._pending_chunk_requests)
                )

            # Process entity embeddings
            if self._pending_requests:
                batch = await self._dequeue_entity_batch()

                self.logger.info(
                    f"Processing batch of {len(batch)} embedding requests "
                    f"({len(self._pending_requests)} remaining in queue)"
                )

                await self._process_batch(batch)

            # Process chunk embeddings
            if self._pending_chunk_requests:
                chunk_batch = await self._dequeue_chunk_batch()

                self.logger.info(
                    f"Processing batch of {len(chunk_batch)} chunk embedding requests "
                    f"({len(self._pending_chunk_requests)} remaining in queue)"
                )

                await self._process_chunk_batch(chunk_batch)

    async def _process_batch(self, batch: list[_PendingRequest]) -> None:
        """
        Generate and store embeddings for a batch, per item.

        Items embed concurrently but succeed or fail INDIVIDUALLY — one poison
        text re-queues (or drops) alone instead of failing its batchmates.
        Generation failures go through _retry_or_drop (bounded retries);
        storage failures are logged and counted but not re-queued.

        Args:
            batch: Pending requests sliced off the queue by the timer loop
        """
        import time

        batch_start = time.time()

        try:
            # A private note's text is never sent: drop the requests of notes
            # marked private since they were queued.
            batch = await self._drop_private_requests(batch)
            if not batch:
                return

            # Content-hash idempotency: drop requests whose stored embedding
            # already matches the event text BEFORE any generation spend — force
            # re-ingests publish for every re-processed file, changed or not.
            # Inside the safety net: an unexpected raise here (fail-open covers
            # Result errors, not bugs) must not kill the timer loop.
            batch = await self._drop_fresh_requests(batch)
            if not batch:
                return

            # Concurrent per-item generation; exceptions are captured per item
            # so a raising call degrades exactly like a Result failure.
            results = await asyncio.gather(
                *(self.embeddings_service.create_embedding(p.event.embedding_text) for p in batch),
                return_exceptions=True,
            )

            success_count = 0
            refused_count = 0
            entity_type_stats: dict[str, dict[str, int]] = {}
            stored_events: list[EmbeddingRequested] = []

            for pending, result in zip(batch, results, strict=True):
                event = pending.event
                stats = entity_type_stats.setdefault(
                    event.entity_type, {"success": 0, "failed": 0, "dropped": 0}
                )

                if isinstance(result, BaseException):
                    self.logger.warning(
                        f"Embedding generation raised for {event.entity_type} "
                        f"{event.entity_uid}: {result}"
                    )
                    self._retry_or_drop(pending, stats)
                    continue

                if result.is_error:
                    self.logger.warning(
                        f"Embedding generation failed for {event.entity_type} "
                        f"{event.entity_uid}: {result.expect_error().message}"
                    )
                    self._retry_or_drop(pending, stats)
                    continue

                outcome = await self._store_embedding(
                    event.entity_uid, event.entity_type, result.value, event.embedding_text
                )
                if outcome is _StoreOutcome.STORED:
                    success_count += 1
                    stats["success"] += 1
                    stored_events.append(event)
                elif outcome is _StoreOutcome.REFUSED:
                    # A private note: logged in _store_embedding, never re-queued
                    refused_count += 1
                else:
                    # Neo4j-side failure: logged in _store_embedding, not re-queued
                    stats["failed"] += 1

            # Announce each new vector once the whole batch is stored, so a reader's
            # work (task grounding's LLM judge) delays no store; the worker stays free
            # of what its readers do with a vector.
            for event in stored_events:
                await publish_event(
                    self.event_bus,
                    EmbeddingStored(entity_uid=event.entity_uid, entity_type=event.entity_type),
                    self.logger,
                )

            # Track internal metrics (backward compatibility)
            failed_count = len(batch) - success_count - refused_count
            self._total_processed += len(batch)
            self._total_success += success_count
            self._total_failed += failed_count
            self._batches_processed += 1

            # Track Prometheus metrics
            if self.prometheus_metrics:
                # Per-entity-type counters
                for entity_type, stats in entity_type_stats.items():
                    for status in ("success", "failed", "dropped"):
                        if stats[status] > 0:
                            self.prometheus_metrics.ai.embeddings_processed_total.labels(
                                entity_type=entity_type, status=status
                            ).inc(stats[status])

                # Batch size histogram
                self.prometheus_metrics.ai.embedding_batch_size.observe(len(batch))

            batch_duration = time.time() - batch_start

            self.logger.info(
                f"✅ Generated {success_count}/{len(batch)} embeddings successfully "
                f"(took {batch_duration:.2f}s, total: {self._total_success}/{self._total_processed})"
            )

        except Exception as e:  # safety-net: a bug here must not kill the timer loop
            self.logger.error(f"Batch processing exception: {e}")
            self._total_failed += len(batch)
            for pending in batch:
                self._retry_or_drop(pending, {"failed": 0, "dropped": 0})

    async def _drop_private_requests(self, batch: list[_PendingRequest]) -> list[_PendingRequest]:
        """
        Drop the requests of notes that are ``private: true`` now, or deleted, before generation.

        A note's request is queued when the note is written and holds its text;
        a note marked private later must not be embedded, nor its text sent
        (canon P3). A note deleted since may have been marked private first, and
        nothing can hold its vector, so its request is dropped too. One read
        covers every note in the batch (``EmbeddingsService.withheld_note_uids``);
        a batch with no note reads nothing. A dropped request is logged and never
        re-queued.

        Fails CLOSED: when the read fails, no note's text is sent this pass —
        each note's request spends one attempt of the bounded retry
        (``_retry_or_drop``) — and the rest of the batch proceeds.
        """
        note_uids = {
            p.event.entity_uid for p in batch if p.event.entity_type == EntityType.USER_ENTRY.value
        }
        if not note_uids:
            return batch

        withheld = await self.embeddings_service.withheld_note_uids(note_uids)
        if withheld.is_error:
            held = [p for p in batch if p.event.entity_uid in note_uids]
            self.logger.warning(
                f"Could not read whether {len(held)} note(s) are private — their embedding "
                f"requests wait for the next pass: {withheld.expect_error().message}"
            )
            for pending in held:
                self._retry_or_drop(pending, {})
            return [p for p in batch if p.event.entity_uid not in note_uids]

        if not withheld.value:
            return batch
        kept = [p for p in batch if p.event.entity_uid not in withheld.value]
        self.logger.info(
            f"Dropped {len(batch) - len(kept)} embedding request(s) for private or deleted "
            f"notes, text not sent: {sorted(withheld.value)}"
        )
        return kept

    async def _drop_fresh_requests(self, batch: list[_PendingRequest]) -> list[_PendingRequest]:
        """
        Drop requests whose stored embedding already matches the event text.

        One batched freshness read (EmbeddingsService.verify_fresh_embeddings
        owns the skip semantics — version-current + text-hash match, with the
        timestamp touch); the skip sits BEFORE generation because a skip at
        store time saves nothing. Fails OPEN: a freshness-read error embeds
        the full batch — correctness over savings. Same fail-open rule for a
        uid queued with CONFLICTING texts in one batch (two updates whose bus
        dispatch may not match persistence order): ambiguity never skips —
        only uids with exactly one distinct text are hash-check candidates.
        """
        texts_by_uid: dict[str, set[str]] = {}
        for pending in batch:
            texts_by_uid.setdefault(pending.event.entity_uid, set()).add(
                pending.event.embedding_text
            )
        candidates: dict[str, str] = {
            uid: next(iter(texts)) for uid, texts in texts_by_uid.items() if len(texts) == 1
        }
        fresh_result = await self.embeddings_service.verify_fresh_embeddings(candidates)
        if fresh_result.is_error:
            self.logger.warning(
                f"Embedding freshness pre-check failed — embedding full batch: "
                f"{fresh_result.expect_error().message}"
            )
            return batch

        fresh = fresh_result.value
        if not fresh:
            return batch

        kept = [p for p in batch if p.event.entity_uid not in fresh]
        skipped = len(batch) - len(kept)
        self._total_skipped += skipped

        if self.prometheus_metrics:
            skipped_by_type: dict[str, int] = {}
            for p in batch:
                if p.event.entity_uid in fresh:
                    skipped_by_type[p.event.entity_type] = (
                        skipped_by_type.get(p.event.entity_type, 0) + 1
                    )
            for entity_type, count in skipped_by_type.items():
                self.prometheus_metrics.ai.embeddings_processed_total.labels(
                    entity_type=entity_type, status="skipped"
                ).inc(count)

        self.logger.info(
            f"⏭️ Skipped {skipped}/{len(batch)} embedding requests (text unchanged — "
            f"hash match, total skipped: {self._total_skipped})"
        )
        return kept

    def _retry_or_drop(self, pending: _PendingRequest, stats: dict[str, int]) -> None:
        """Spend one retry attempt: re-queue the request, or drop it at the caps.

        Drops when the attempt budget (MAX_GENERATION_ATTEMPTS) is exhausted or
        the queue is at MAX_QUEUE_SIZE — a persistently failing request must
        not retry forever, and a full queue must not grow unbounded.
        """
        event = pending.event
        pending.attempts += 1
        stats["failed"] = stats.get("failed", 0) + 1

        if pending.attempts >= MAX_GENERATION_ATTEMPTS:
            self._total_dropped += 1
            stats["dropped"] = stats.get("dropped", 0) + 1
            self.logger.error(
                f"🗑️ Dropping embedding request for {event.entity_type} {event.entity_uid} "
                f"after {pending.attempts} failed attempts"
            )
        elif len(self._pending_requests) >= MAX_QUEUE_SIZE:
            self._total_dropped += 1
            stats["dropped"] = stats.get("dropped", 0) + 1
            self.logger.error(
                f"🗑️ Queue full ({MAX_QUEUE_SIZE}) — dropping embedding request for "
                f"{event.entity_type} {event.entity_uid}"
            )
        else:
            self._pending_requests.append(pending)
            self.logger.debug(
                f"Re-queued embedding request for {event.entity_type} {event.entity_uid} "
                f"(attempt {pending.attempts}/{MAX_GENERATION_ATTEMPTS})"
            )

    async def _store_embedding(
        self, entity_uid: EntityUID, entity_type: str, embedding: list[float], text: str
    ) -> _StoreOutcome:
        """
        Store embedding in Neo4j node with version tracking.

        Args:
            entity_uid: UID of entity
            entity_type: Type of entity (task, goal, etc.)
            embedding: Embedding vector
            text: The embedded text (the service hashes it for freshness checks)

        Returns:
            STORED; REFUSED when the store refused a private note (a note marked
            private while its text was being embedded); FAILED otherwise
        """
        try:
            # Resolve the Neo4j label through the one shared map (the events
            # carry EntityType.value strings). Fallback mirrors the old local
            # map's behavior for any string that isn't a known EntityType.
            from core.events.embedding_publisher import EMBEDDING_NODE_LABELS
            from core.models.enums.entity_enums import EntityType

            entity_type_enum = EntityType.from_string(entity_type)
            label = (
                EMBEDDING_NODE_LABELS.get(entity_type_enum, entity_type.capitalize())
                if entity_type_enum
                else entity_type.capitalize()
            )

            # Storage goes through the service — it owns label validation and
            # the version/model metadata (single source of truth).
            result = await self.embeddings_service.store_embedding_with_metadata(
                uid=entity_uid,
                label=label,
                embedding=embedding,
                text=text,
            )

            if is_private_note_refusal(result):
                self.logger.info(
                    f"Not stored: {entity_type} {entity_uid} is a private note, which "
                    "holds no vector"
                )
                return _StoreOutcome.REFUSED
            if result.is_error:
                self.logger.warning(
                    f"Failed to store embedding for {entity_type} {entity_uid}: "
                    f"{result.expect_error().message}"
                )
                return _StoreOutcome.FAILED

            self.logger.debug(f"Stored embedding for {entity_type} {entity_uid}")
            return _StoreOutcome.STORED

        except _EMBEDDING_EXCEPTIONS as e:
            self.logger.error(f"Failed to store embedding for {entity_uid}: {e}")
            return _StoreOutcome.FAILED
        except Exception as e:  # safety-net: catch unexpected errors
            self.logger.error(f"Failed to store embedding for {entity_uid}: {e}")
            return _StoreOutcome.FAILED

    async def _process_chunk_batch(self, batch: list[_PendingChunkRequest]) -> None:
        """
        Generate embeddings for a batch of chunk requests, per request.

        Each request carries all chunks of one parent and succeeds or fails
        as a unit (chunk storage is an all-chunks-of-parent write), but
        requests fail INDIVIDUALLY — one bad parent re-queues (or drops)
        alone via _retry_or_drop_chunks instead of failing its batchmates.

        Args:
            batch: Pending chunk requests sliced off the queue by the timer loop
        """
        import time

        batch_start = time.time()
        batch = await self._drop_private_chunk_requests(batch)
        if not batch:
            return
        total_chunks = sum(len(p.event.chunk_uids) for p in batch)
        self.logger.info(f"Processing {total_chunks} chunks from {len(batch)} parents")

        success_chunks = 0
        skipped_chunks = 0
        for pending in batch:
            event = pending.event
            try:
                # Route to the adapter matching the event kind: canon reference
                # chunks land on :ReferenceChunk (own index), curriculum chunks
                # on :ContentChunk. Both adapters expose the same method names,
                # so this is a one-object swap. A missing adapter (tier/wiring)
                # skips just this parent, not the batch.
                adapter = (
                    self.reference_chunk_adapter
                    if isinstance(event, ReferenceChunkEmbeddingRequested)
                    else self.content_adapter
                )
                if adapter is None:
                    self.logger.warning(
                        f"No chunk adapter configured for {type(event).__name__} — "
                        f"skipping parent {event.parent_uid}"
                    )
                    continue

                # Content idempotency: a force re-chunk of an unchanged body
                # recreates identical chunks with their embeddings preserved
                # (store_*_chunks) but still publishes an event — skip the
                # chunks whose stored source text matches BEFORE generation.
                pairs = list(zip(event.chunk_uids, event.chunk_texts, strict=True))
                fresh = await self._fresh_chunk_uids(pairs, adapter)
                todo = [(uid, text) for uid, text in pairs if uid not in fresh]
                if fresh:
                    skipped_chunks += len(fresh)
                    self._total_skipped += len(fresh)
                if not todo:
                    self.logger.debug(
                        f"All {len(pairs)} chunks fresh for parent {event.parent_uid} — skipped"
                    )
                    continue

                embeddings_result = await self.embeddings_service.create_batch_embeddings(
                    [text for _, text in todo]
                )

                if embeddings_result.is_error:
                    self.logger.warning(
                        f"Chunk embedding generation failed for parent {event.parent_uid}: "
                        f"{embeddings_result.expect_error().message}"
                    )
                    self._retry_or_drop_chunks(pending)
                    continue

                stored = await adapter.store_chunk_embeddings(
                    chunk_uids=[uid for uid, _ in todo],
                    embeddings=embeddings_result.value,
                    version=EMBEDDING_VERSION,
                    model=self.embeddings_service.model,
                    texts=[text for _, text in todo],
                )

                if not stored:
                    self.logger.warning(
                        f"Failed to store chunk embeddings for parent {event.parent_uid}"
                    )
                    self._retry_or_drop_chunks(pending)
                    continue

                success_chunks += len(todo)

            except Exception as e:  # safety-net: one parent's bug must not kill the loop
                self.logger.error(f"Chunk processing exception for parent {event.parent_uid}: {e}")
                self._retry_or_drop_chunks(pending)

        batch_duration = time.time() - batch_start
        self.logger.info(
            f"✅ Generated {success_chunks}/{total_chunks} chunk embeddings "
            f"({skipped_chunks} skipped: text unchanged; took {batch_duration:.2f}s)"
        )

    async def _drop_private_chunk_requests(
        self, batch: list[_PendingChunkRequest]
    ) -> list[_PendingChunkRequest]:
        """
        Drop the chunk requests whose parent is a ``private: true`` note now, or gone.

        The chunk half of ``_drop_private_requests``: a note marked private (or
        deleted) after its chunks were queued must not have their text sent. Only a
        request whose
        ``parent_label`` names a note, or names nothing, is asked about — one read
        for the batch, none when no such request is in it. A canon request
        (``ReferenceChunkEmbeddingRequested``) is never a note's. A dropped request
        is logged and never re-queued.

        Fails CLOSED, as the entity half does: when the read fails, those requests
        spend one attempt of the bounded retry (``_retry_or_drop_chunks``) and the
        rest of the batch proceeds.
        """
        asked = [
            p
            for p in batch
            if isinstance(p.event, ChunkEmbeddingRequested)
            and p.event.parent_label in _CHUNK_PARENTS_TO_CHECK
        ]
        if not asked:
            return batch

        withheld = await self.embeddings_service.withheld_note_uids(
            {p.event.parent_uid for p in asked}
        )
        if withheld.is_error:
            self.logger.warning(
                f"Could not read whether {len(asked)} chunk parent(s) are private notes — "
                f"their chunk requests wait for the next pass: {withheld.expect_error().message}"
            )
            for pending in asked:
                self._retry_or_drop_chunks(pending)
            held = {id(p) for p in asked}
            return [p for p in batch if id(p) not in held]

        dropped = {id(p) for p in asked if p.event.parent_uid in withheld.value}
        if not dropped:
            return batch
        self.logger.info(
            f"Dropped {len(dropped)} chunk embedding request(s) for private or deleted notes, "
            f"text not sent: {sorted(withheld.value)}"
        )
        return [p for p in batch if id(p) not in dropped]

    async def _fresh_chunk_uids(self, pairs: list[tuple[str, str]], adapter: Any) -> set[str]:
        """
        Chunk uids whose stored embedding already covers the event's text.

        Fresh = embedding present, version current, and the stored
        ``embedding_source_text`` (written by store_chunk_embeddings at embed
        time) equals the event's context window — chunks compare raw text, no
        hash field needed. Version outranks the text match, so a model
        migration re-embeds every chunk. Fails OPEN: the adapter returns no
        rows on a read failure, so nothing is skipped.

        Args:
            pairs: (chunk_uid, context_window_text) pairs from the event
            adapter: the chunk adapter selected for this event kind
                (content or reference) — same freshness contract on both
        """
        if adapter is None:  # _process_chunk_batch already skipped; belt for direct callers
            return set()
        rows = await adapter.get_chunk_embedding_freshness([uid for uid, _ in pairs])
        by_uid = {row["uid"]: row for row in rows}
        fresh: set[str] = set()
        for uid, text in pairs:
            row = by_uid.get(uid)
            if (
                row
                and row.get("has_embedding")
                and row.get("version") == EMBEDDING_VERSION
                and row.get("source_text") == text
            ):
                fresh.add(uid)
        return fresh

    def _retry_or_drop_chunks(self, pending: _PendingChunkRequest) -> None:
        """Spend one retry attempt on a chunk request; drop at the caps.

        Same bounded-retry policy as _retry_or_drop, on the chunk queue.
        """
        pending.attempts += 1

        if pending.attempts >= MAX_GENERATION_ATTEMPTS:
            self._total_dropped += 1
            self.logger.error(
                f"🗑️ Dropping chunk embedding request for parent {pending.event.parent_uid} "
                f"({len(pending.event.chunk_uids)} chunks) after {pending.attempts} failed attempts"
            )
        elif len(self._pending_chunk_requests) >= MAX_QUEUE_SIZE:
            self._total_dropped += 1
            self.logger.error(
                f"🗑️ Chunk queue full ({MAX_QUEUE_SIZE}) — dropping request for parent "
                f"{pending.event.parent_uid}"
            )
        else:
            self._pending_chunk_requests.append(pending)
            self.logger.debug(
                f"Re-queued chunk embedding request for parent {pending.event.parent_uid} "
                f"(attempt {pending.attempts}/{MAX_GENERATION_ATTEMPTS})"
            )

    def get_metrics(self) -> dict[str, Any]:
        """
        Get worker performance metrics.

        Returns:
            Dictionary with worker statistics:
            - total_processed: Total entities processed
            - total_success: Successfully embedded entities
            - total_failed: Failed embedding attempts (retried ones count per attempt)
            - total_dropped: Requests abandoned after exhausting retries (or queue overflow)
            - total_skipped: Requests/chunks skipped pre-generation (stored embedding
              already matches the text — content-hash idempotency)
            - batches_processed: Number of batches processed
            - queue_size: Current pending requests count
            - chunk_queue_size: Current pending chunk requests count
            - uptime_seconds: Worker uptime in seconds
            - success_rate: Percentage of successful embeddings
            - avg_batch_size: Average entities per batch
        """
        from datetime import datetime

        uptime = (datetime.now() - self._started_at).total_seconds() if self._started_at else 0

        success_rate = (
            (self._total_success / self._total_processed * 100)
            if self._total_processed > 0
            else 0.0
        )

        avg_batch = (
            (self._total_processed / self._batches_processed)
            if self._batches_processed > 0
            else 0.0
        )

        return {
            "total_processed": self._total_processed,
            "total_success": self._total_success,
            "total_failed": self._total_failed,
            "total_dropped": self._total_dropped,
            "total_skipped": self._total_skipped,
            "batches_processed": self._batches_processed,
            "queue_size": len(self._pending_requests),
            "chunk_queue_size": len(self._pending_chunk_requests),
            "uptime_seconds": uptime,
            "success_rate": round(success_rate, 2),
            "avg_batch_size": round(avg_batch, 2),
        }
