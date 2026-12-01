"""The embedding worker sends no private note's text, and stores no vector on one.

A note's request holds its text from when the note was written; a note marked
``private: true`` since must not be embedded (canon P3). Each batch reads once which of
its notes, and which of its chunk requests' note parents, are private now, and drops
their requests before generation. A batch with no note reads nothing; a chunk request
whose parent is named as a PathStep is never asked about.

Over the real ``EmbeddingBackgroundWorker`` and the real ``EmbeddingsService``: the stand-
ins are the embeddings backend (it answers the private read from a set, can be made to
fail it, and records stores), the chunk adapter, and the inference client, which records
each text it is sent.

- A private note's entity and chunk requests send nothing; the task, the PathStep's
  chunks and the ordinary note in the same batches are sent and stored (the control).
- One read per batch, asked only about notes and unlabelled chunk parents.
- When the read fails, no note's text is sent that pass and the rest of the batch
  proceeds; the held requests are generated on the pass whose read succeeds, and are
  dropped after the retry budget when it never does.
- A store the backend refuses (the note was marked private while its text was being
  embedded) is not retried, not counted as a failure, and announces no vector.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.events import ChunkEmbeddingRequested, TaskEmbeddingRequested
from core.events.embedding_events import EmbeddingStored, UserEntryEmbeddingRequested
from core.models.enums.neo_labels import NeoLabel
from core.ports.embeddings_protocols import PRIVATE_NOTE_REFUSAL
from core.services.background.embedding_worker import (
    MAX_GENERATION_ATTEMPTS,
    EmbeddingBackgroundWorker,
    _PendingChunkRequest,
    _PendingRequest,
)
from core.services.embeddings_service import EmbeddingsService
from core.utils.result_simplified import Errors, Result

DIM = 8
VECTOR = [1.0] + [0.0] * (DIM - 1)

TASK = "task.a"
STEP = "ps.ns.step"
PRIVATE = "ue_private"
ORDINARY = "ue_ordinary"


class _Model:
    """The inference client: records each text it is sent."""

    model = "test-embedder"
    dimension = DIM
    max_input_chars = 20000

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def embed(self, text: str) -> Result[list[float]]:
        self.sent.append(text)
        return Result.ok(VECTOR)


class _Backend:
    """The embeddings backend: private notes by set, a failable private read, stores recorded.

    Its row-returning methods answer ``Result[list[dict[str, Any]]]``, as the
    ``EmbeddingsBackendOperations`` they stand in for do.
    """

    def __init__(self, private: set[str], *, failing_reads: int = 0) -> None:
        self.private = private
        self.failing_reads = failing_reads
        self.private_reads: list[list[str]] = []
        self.stored: list[str] = []
        self.refuse_on_store: set[str] = set()

    async def get_withheld_note_uids(self, uids: list[str]) -> Result[set[str]]:
        self.private_reads.append(list(uids))
        if self.failing_reads:
            self.failing_reads -= 1
            return Result.fail(Errors.database("get_withheld_note_uids", "the graph is away"))
        return Result.ok({uid for uid in uids if uid in self.private})

    async def store_embedding_metadata(
        self,
        label: NeoLabel,
        uid: str,
        embedding: list[float],
        version: str,
        model: str,
        text_hash: str,
    ) -> Result[list[dict[str, Any]]]:  # boundary: the port's Neo4j row shape
        if uid in self.refuse_on_store:
            return Result.fail(
                Errors.business(rule=PRIVATE_NOTE_REFUSAL, message=f"{uid} is private", uid=uid)
            )
        self.stored.append(uid)
        return Result.ok([{"uid": uid, "private_note": False}])

    # boundary: the port's Neo4j row shape
    async def get_embedding_freshness(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        return Result.ok([])

    # boundary: the port's Neo4j row shape
    async def touch_embedding_updated_at(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        return Result.ok([])


class _ChunkAdapter:
    """Nothing stored yet; every store lands."""

    def __init__(self) -> None:
        self.stored: list[str] = []

    # boundary: the content adapter's Neo4j row shape
    async def get_chunk_embedding_freshness(self, chunk_uids: list[str]) -> list[dict[str, Any]]:
        return []

    async def store_chunk_embeddings(
        self,
        chunk_uids: list[str],
        embeddings: list[list[float]],
        version: str,
        model: str,
        texts: list[str],
    ) -> bool:
        self.stored.extend(chunk_uids)
        return True


def _rig(
    private: set[str], *, failing_reads: int = 0
) -> tuple[EmbeddingBackgroundWorker, _Backend, _Model, _ChunkAdapter, MagicMock]:
    backend = _Backend(private, failing_reads=failing_reads)
    model = _Model()
    service = EmbeddingsService(backend, embedding_client=model)  # type: ignore[arg-type]  # recording double
    adapter = _ChunkAdapter()
    bus = MagicMock()
    bus.publish_async = AsyncMock()
    worker = EmbeddingBackgroundWorker(
        event_bus=bus, embeddings_service=service, content_adapter=adapter
    )
    return worker, backend, model, adapter, bus


def _task() -> _PendingRequest:
    return _PendingRequest(
        TaskEmbeddingRequested(
            entity_uid=TASK,
            entity_type="task",
            embedding_text="zztask water the plants",
            requested_at=datetime.now(),
        )
    )


def _note(uid: str) -> _PendingRequest:
    return _PendingRequest(
        UserEntryEmbeddingRequested(
            entity_uid=uid,
            entity_type="user_entry",
            embedding_text=f"zz{uid} the note's text",
            requested_at=datetime.now(),
        )
    )


def _chunks(parent: str, label: str | None) -> _PendingChunkRequest:
    return _PendingChunkRequest(
        ChunkEmbeddingRequested(
            parent_uid=parent,
            chunk_uids=(f"{parent}-c1", f"{parent}-c2"),
            chunk_texts=(f"zz{parent} first chunk", f"zz{parent} second chunk"),
            requested_at=datetime.now(),
            parent_label=label,
        )
    )


def _sent_of(model: _Model, uid: str) -> list[str]:
    return [text for text in model.sent if f"zz{uid}" in text]


async def _one_pass(worker: EmbeddingBackgroundWorker) -> None:
    """One pass of the timer loop: an entity batch, then a chunk batch."""
    await worker._process_batch(await worker._dequeue_entity_batch())
    await worker._process_chunk_batch(await worker._dequeue_chunk_batch())


@pytest.mark.asyncio
async def test_a_private_notes_requests_are_dropped_before_any_text_is_sent() -> None:
    worker, backend, model, adapter, _bus = _rig(private={PRIVATE})
    worker._pending_requests = [_task(), _note(PRIVATE), _note(ORDINARY)]
    worker._pending_chunk_requests = [
        _chunks(PRIVATE, NeoLabel.USER_ENTRY.value),
        _chunks(STEP, NeoLabel.PATH_STEP.value),
        _chunks(ORDINARY, NeoLabel.USER_ENTRY.value),
    ]

    await worker.drain()

    # The control: everything else in both batches was sent and stored.
    assert len(_sent_of(model, "task")) == 1
    assert len(_sent_of(model, STEP)) == 2
    assert len(_sent_of(model, ORDINARY)) == 3
    assert sorted(backend.stored) == [TASK, ORDINARY]
    assert sorted(adapter.stored) == sorted(
        [f"{ORDINARY}-c1", f"{ORDINARY}-c2", f"{STEP}-c1", f"{STEP}-c2"]
    )
    # The rule: nothing of the private note was sent, and nothing is waiting or retried.
    assert _sent_of(model, PRIVATE) == []
    assert worker._pending_requests == []
    assert worker._pending_chunk_requests == []
    assert worker.get_metrics()["total_dropped"] == 0
    # One read per batch, asked only about the notes.
    assert [sorted(read) for read in backend.private_reads] == [
        [ORDINARY, PRIVATE],
        [ORDINARY, PRIVATE],
    ]


@pytest.mark.asyncio
async def test_a_batch_with_no_note_reads_nothing() -> None:
    worker, backend, _model, adapter, _bus = _rig(private={PRIVATE})
    worker._pending_requests = [_task()]
    worker._pending_chunk_requests = [_chunks(STEP, NeoLabel.PATH_STEP.value)]

    await worker.drain()

    assert backend.private_reads == []
    assert backend.stored == [TASK]
    assert sorted(adapter.stored) == [f"{STEP}-c1", f"{STEP}-c2"]


@pytest.mark.asyncio
async def test_a_chunk_request_that_names_no_parent_label_is_asked_about() -> None:
    worker, backend, model, _adapter, _bus = _rig(private={PRIVATE})
    worker._pending_chunk_requests = [
        _chunks(PRIVATE, None),
        _chunks(STEP, NeoLabel.PATH_STEP.value),
    ]

    await worker.drain()

    assert backend.private_reads == [[PRIVATE]]
    assert _sent_of(model, PRIVATE) == []
    assert len(_sent_of(model, STEP)) == 2


@pytest.mark.asyncio
async def test_when_the_read_fails_no_note_text_is_sent_that_pass_and_the_rest_proceeds() -> None:
    # The entity batch's read and the chunk batch's read both fail on the first pass.
    worker, backend, model, adapter, _bus = _rig(private={PRIVATE}, failing_reads=2)
    worker._pending_requests = [_task(), _note(PRIVATE), _note(ORDINARY)]
    worker._pending_chunk_requests = [
        _chunks(PRIVATE, NeoLabel.USER_ENTRY.value),
        _chunks(STEP, NeoLabel.PATH_STEP.value),
        _chunks(ORDINARY, NeoLabel.USER_ENTRY.value),
    ]

    await _one_pass(worker)

    # That pass: no note's text, ordinary or private; the task and the step proceed.
    assert _sent_of(model, PRIVATE) == _sent_of(model, ORDINARY) == []
    assert len(_sent_of(model, "task")) == 1
    assert len(_sent_of(model, STEP)) == 2
    assert backend.stored == [TASK]
    # The note requests wait, one attempt spent each.
    assert sorted(p.event.entity_uid for p in worker._pending_requests) == [ORDINARY, PRIVATE]
    assert sorted(p.event.parent_uid for p in worker._pending_chunk_requests) == [
        ORDINARY,
        PRIVATE,
    ]
    assert {p.attempts for p in worker._pending_requests} == {1}
    assert {p.attempts for p in worker._pending_chunk_requests} == {1}

    # The next pass reads: the ordinary note is sent and stored, the private one dropped.
    await _one_pass(worker)

    assert len(_sent_of(model, ORDINARY)) == 3
    assert sorted(backend.stored) == [TASK, ORDINARY]
    assert sorted(adapter.stored) == sorted(
        [f"{ORDINARY}-c1", f"{ORDINARY}-c2", f"{STEP}-c1", f"{STEP}-c2"]
    )
    assert _sent_of(model, PRIVATE) == []
    assert worker._pending_requests == []
    assert worker._pending_chunk_requests == []


@pytest.mark.asyncio
async def test_a_read_that_never_succeeds_drops_the_held_requests_after_the_retry_budget() -> None:
    worker, backend, model, _adapter, _bus = _rig(private=set(), failing_reads=1_000)
    worker._pending_requests = [_task(), _note(ORDINARY)]
    worker._pending_chunk_requests = [
        _chunks(STEP, NeoLabel.PATH_STEP.value),
        _chunks(ORDINARY, NeoLabel.USER_ENTRY.value),
    ]

    await worker.drain()

    assert _sent_of(model, ORDINARY) == []
    assert len(_sent_of(model, "task")) == 1
    assert len(_sent_of(model, STEP)) == 2
    assert worker._pending_requests == []
    assert worker._pending_chunk_requests == []
    assert worker.get_metrics()["total_dropped"] == 2
    # One read per pass for each held kind, until the budget is spent.
    assert len(backend.private_reads) == 2 * MAX_GENERATION_ATTEMPTS


@pytest.mark.asyncio
async def test_a_store_refused_for_a_private_note_is_not_retried_nor_a_failure() -> None:
    """The note was not private when the batch read it, and was by the time it was stored."""
    worker, backend, model, _adapter, bus = _rig(private=set())
    backend.refuse_on_store = {PRIVATE}
    metrics = MagicMock()
    worker.prometheus_metrics = metrics
    worker._pending_requests = [_note(PRIVATE), _task()]

    await worker.drain()

    assert len(_sent_of(model, PRIVATE)) == 1  # sent before the store refused it
    assert backend.stored == [TASK]
    assert worker._pending_requests == []
    assert worker.get_metrics()["total_failed"] == 0
    assert worker.get_metrics()["total_success"] == 1
    announced = [
        call.args[0].entity_uid
        for call in bus.publish_async.await_args_list
        if isinstance(call.args[0], EmbeddingStored)
    ]
    assert announced == [TASK]
    statuses = [
        call.kwargs.get("status")
        for call in metrics.ai.embeddings_processed_total.labels.call_args_list
    ]
    assert "failed" not in statuses
