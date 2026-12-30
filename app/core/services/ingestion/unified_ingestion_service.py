"""
Unified Ingestion Service - Orchestration Layer
================================================

Ingestion is one-way: the vault authors, the graph obeys. A re-sync of an
edited file upserts the entity, re-chunks its body and MERGEs the edges its
frontmatter declares; a target dropped from a registered frontmatter field
loses its edge on that sync — only the edges the file itself authored (the
``authored_edges`` fingerprint on its tracker row, found by path or, when a
rename and an edit land in one sync, by the uid it authors) are retracted, and an edge
MERGEd by both a file and an app door is one edge that the file's retraction
removes, because the vault is the author (ADR-070 Decision 10). The MOC
body-link pass refreshes its own edges the same way. A deleted file removes
what it declared. Nothing in this service writes into the content vault.
Curriculum structure (Ku, PathStep, LearningPath, CURRICULUM-scope Exercise)
has no create/update/delete route in the app — ADR-070 Decision 10 holds the
ruling and the inventory of what SKUEL does author in-app.

This module orchestrates content ingestion by composing:
- config.py - Entity configurations and constants
- types.py - Data classes (IngestionStats, ValidationResult, etc.)
- parser.py - MD/YAML file parsing
- detector.py - Format and entity type detection
- preparer.py - Entity data preparation
- validator.py - Validation pipeline
- batch.py - Concurrent batch operations

Architecture:
- The orchestrator delegates parsing/validation/persistence to the modules
  above and owns the cross-cutting seams: vault-descriptor ownership + walls
  (ADR-070), the post-persist embedding step (ADR-074), and the shared
  body-chunk step for ``chunks_body_content`` types (PathStep, Ku)
- Each module has ONE job (separation of concerns)
- Clear data flow: Parse → Detect → Validate → Prepare → Ingest

Key Design Decisions (ADR-014):
- Format Support: Both MD + YAML as first-class citizens
- Architecture: Single unified service (one path forward)
- UID Format: authored dot form (`ku.{ns}.{slug}`), stored verbatim — a colon-spelled
  uid fails prefix validation (ADR-013; CURRICULUM_GROUPING_PATTERNS § Authoring Spelling)
- Performance: BulkUpsertBackend for batch operations (10-100x faster)

See: /docs/decisions/ADR-014-unified-ingestion.md
"""

from __future__ import annotations

__version__ = "2.0"

import asyncio
import functools
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from core.ingestion.ingestion_types import PostWriteRow
    from core.ports.ingestion_protocols import (
        BulkUpsertOperations,
        IngestionBackendOperations,
        IngestionWriteOperations,
    )
    from core.services.user_entry.user_entry_processing_service import (
        UserEntryProcessingService,
    )
    from core.services.user_entry.user_entry_service import UserEntryService
    from core.services.vault.vault_descriptor import VaultRegistry

from core.events import GoalContributionsChanged, GoalHabitsChanged, publish_event
from core.events.knowledge_credit_publisher import (
    KNOWLEDGE_CREDIT_EDGES,
    KnowledgeCreditSource,
    publish_knowledge_credit,
)
from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.models.enums.pipeline import Pipeline
from core.models.goal.goal_contribution import CONTRIBUTOR_TYPES
from core.models.ps_content.content_chunks import ChunkingParams
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, UserUID
from core.services.completion_stamp import COMPLETION_FIELDS
from core.services.vault.vault_descriptor import VaultKind
from core.utils.decorators import with_error_handling
from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS, NEO4J_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

from .authored_edges import (
    already_named_targets,
    authored_edge_fingerprint,
    goals_losing_contributions,
    goals_losing_habits,
    retracted_edges,
)
from .batch import classify_user_entry_failure, ingest_directory, parse_file_for_batch
from .config import (
    DEFAULT_MAX_CONCURRENT_PARSING,
    DEFAULT_MAX_FILE_SIZE_BYTES,
    ENTITY_CONFIGS,
    SyncAllowlist,
    ingested_model_class,
    is_ingestible_path,
    je_pro_skip_reason,
    resolve_chunking_params,
)
from .detector import detect_entity_type, detect_format, is_edge_type
from .exercise_teacher import refuse_unqualified_teachers
from .ingestion_tracker import IngestionTracker, edge_identity
from .moc_links import extract_moc_link_suffixes, frontmatter_organizes_targets
from .parser import parse_markdown, parse_yaml
from .preparer import (
    prepare_edge_data,
    prepare_entity_data,
)
from .status_transitions import (
    COMPLETION_ROWS,
    REOPEN_ROWS,
    build_completion_events,
    build_reopen_events,
    classify_ingest_status_transitions,
)
from .types import (
    ChunkSource,
    DirectoryValidationResult,
    IncrementalStats,
    IngestionError,
    IngestionStats,
    ParseVerdicts,
    ValidationResult,
)
from .user_entry_ingestion import build_user_entry_request, ingest_user_entry, own_entry_uid
from .validator import (
    validate_directory,
    validate_edge_data,
    validate_entity_data,
    validate_file,
    validate_required_fields,
    validate_uid_format,
)
from .vault_policy import (
    MINTED_IDENTITY_TYPES,
    TrackedIdentity,
    admit_frontmatter_targets,
    personal_file_uid,
    read_tracked_identities,
    read_uids_held_elsewhere,
    uid_in_use_reason,
    unstorable_value_reason,
    vault_refusal,
)

logger = get_logger("skuel.services.unified_ingestion")


def _uids_by_owner(
    entities: list[dict[str, Any]],  # boundary: prepared frontmatter dicts, keyed by type
) -> dict[UserUID, tuple[str, ...]]:
    """A persisted batch's uids grouped by owner, for the per-owner goal announcements;
    a row with no uid or no owner is skipped."""
    by_owner: dict[UserUID, list[str]] = {}
    for entity in entities:
        if entity.get("uid") and entity.get("user_uid"):
            by_owner.setdefault(UserUID(str(entity["user_uid"])), []).append(str(entity["uid"]))
    return {owner: tuple(uids) for owner, uids in by_owner.items()}


class UnifiedIngestionService:
    """
    Unified service for ingesting content from both MD and YAML formats.

    Orchestrates capabilities from decomposed modules:
    - Auto-detects file format (MD vs YAML)
    - Routes to the appropriate entity type (every ENTITY_CONFIGS entry)
    - Normalizes UIDs to dot notation
    - Uses BulkUpsertBackend for batch performance
    - Creates graph-native relationships

    Usage:
        # backends = create_all_backends(...) at the composition root
        service = UnifiedIngestionService(
            write_backend=backends["ingestion_write_backend"],
            bulk_backend=backends["bulk_upsert_backend"],
            default_user_uid=owner,
        )

        # Single file
        result = await service.ingest_file(Path("ku_machine-learning.md"))

        # Directory (the reconciler's walk — VaultReconciler.sync)
        result = await service.ingest_directory(Path("/docs"))
    """

    def __init__(
        self,
        write_backend: IngestionWriteOperations,
        bulk_backend: BulkUpsertOperations,
        *,
        default_user_uid: UserUID,
        max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
        chunking_service: Any | None = None,
        content_adapter: Any | None = None,
        event_bus: Any | None = None,
        embeddings_enabled: bool = True,
        ingestion_backend: IngestionBackendOperations | None = None,
        user_entry_service: UserEntryService | None = None,
        user_entry_processor: UserEntryProcessingService | None = None,
        sync_allowlist: SyncAllowlist | None = None,
    ) -> None:
        """
        Initialize unified ingestion service.

        Args:
            write_backend: IngestionWriteOperations port for edge/existence/ownership writes.
            bulk_backend: BulkUpsertOperations port for node upsert + constraints + delete.
                Both are built by the composition root's ``create_all_backends`` and
                injected, so this service never imports the adapter (ADR-044 / SKUEL022).
            default_user_uid: The owner a user-owned file that names none is stamped
                              with when no vault governs its path. The composition root
                              passes ``SKUEL_DEFAULT_USER_UID``; a test names its own.
            max_file_size_bytes: Maximum file size in bytes (default: 10 MB).
                                 Files larger than this will be rejected to prevent OOM.
            chunking_service: Optional EntityChunkingService for automatic chunk generation.
                              If not provided, ingestion works without chunking (graceful degradation).
            content_adapter: Neo4jContentAdapter for persisting :Content and :ContentChunk nodes
                             after chunk generation. Required in production for RAG retrieval;
                             when omitted, chunks remain in-memory only.
            event_bus: EventBusOperations for every post-persist publish — the ADR-087
                       completion events a vault file's status change earns, and the
                       ADR-074 embedding requests (``*EmbeddingRequested`` per persisted
                       embeddable entity, ``ChunkEmbeddingRequested`` for chunks). Wired in
                       BOTH tiers: the completion cascade (PS engagement auto-complete,
                       context invalidation) and the goal tally's trigger
                       (``GoalContributionsChanged``) are Analog behavior whose
                       subscribers are wired unconditionally, and the app's own update
                       chokepoints already publish it at CORE — withholding the bus here
                       would make the vault door the one write path that does not cascade.
                       Ingestion never embeds inline (ADR-074).
            embeddings_enabled: The tier gate, and it gates the embedding requests
                       ALONE. False in CORE, where the embedding worker isn't running and
                       a publish would be a queue-with-no-listener. Completion events are
                       not behind it: they are Analog, and separating the two is what
                       lets the bus be wired in both tiers.
            ingestion_backend: Backend for ingestion tracking (optional).
            user_entry_service: UserEntryService for routing UserEntry YAMLs through
                                the same create_entry() pipeline as /submissions/submit. Required
                                when ingesting ``type: user_entry`` files.
            user_entry_processor: UserEntryProcessingService that runs the
                          entry's ``pipeline`` after persistence. When wired, a
                          ``pipeline: extract_activities`` periodic note has its
                          ``- [ ]`` lines extracted into Tasks on ingest (ADR-069).
                          Extraction failures are isolated — the journal node
                          persists regardless. Late-bound at the composition root.
            sync_allowlist: Optional fail-closed folder allowlist (SyncAllowlist)
                          — the fallback wall for a path no vault descriptor
                          governs, enforced on directory scans
                          (``ingest_directory`` → collect_files, driving the
                          reconciler) AND the per-file pipeline (``ingest_file``).
                          When set, files under the governed vault root are
                          ingested only if they sit under an allowed dir;
                          ``None`` = no wall. Late-bound at the composition root
                          once the vault root is known.
        """
        if write_backend is None or bulk_backend is None:
            raise ValueError("IngestionWriteBackend and BulkUpsertBackend are required")

        # All ingestion Cypher lives below the boundary (ADR-044): edge/existence
        # writes in IngestionWriteBackend, node upsert + constraints + delete in
        # BulkUpsertBackend. Both are injected at the composition root; the service
        # orchestrates and calls these backends and never authors Cypher, opens
        # sessions, or imports the adapter (SKUEL022).
        self._write_backend = write_backend
        self._bulk_backend = bulk_backend
        self.ingestion_backend = ingestion_backend
        self.default_user_uid = default_user_uid
        self.max_file_size_bytes = max_file_size_bytes
        self.chunking = chunking_service  # Can be None - graceful degradation
        self.content_adapter = content_adapter  # Can be None - graceful degradation
        self.event_bus = event_bus
        # The tier gate for EMBEDDING publishes only — completion events are Analog
        # and ride the same bus in both tiers (see the ``event_bus`` arg note).
        self.embeddings_enabled = embeddings_enabled
        self.user_entry_service = user_entry_service
        # Late-bound at the composition root (UserEntryProcessingService is built
        # after this service); runs entry.pipeline after persistence.
        self.user_entry_processor = user_entry_processor
        # Fail-closed folder allowlist, late-bound at the composition root once the
        # governed vault root is resolved. Applied to every ingest_directory scan
        # so both ingestion doors inherit the same privacy wall.
        self.sync_allowlist = sync_allowlist
        # Late-bound at the composition root. Resolves which vault governs a target
        # path so the OWNER of USER_OWNED entities is a function of the vault, not
        # of the ingest surface (dashboard/reconciler/script all agree). ``None``
        # (minimal composes / tests) → owner falls back to the acting hint.
        self.vault_registry: VaultRegistry | None = None
        self.logger = logger

        # Log chunking availability
        if self.chunking:
            self.logger.info(
                "✅ Chunking service available - will generate chunks during "
                "PathStep/Ku body ingestion"
            )
        else:
            self.logger.warning(
                "⚠️ Chunking service not available - PathStep/Ku ingestion will work without chunks"
            )

        # Chunks reach Neo4j only when both the chunker and the content adapter are wired.
        # In tests, omitting either keeps the path entirely in-memory; in production
        # both are wired in compose.py so the full ingest → persist → embed chain runs.
        if self.chunking and not self.content_adapter:
            self.logger.warning(
                "⚠️ Chunking enabled but content_adapter missing — chunks will not be persisted to Neo4j"
            )
        if self.content_adapter and not (self.event_bus and self.embeddings_enabled):
            self.logger.info(
                "Embedding publishes disabled — chunks persist but no embedding events "
                "publish (expected in CORE tier, miswired in FULL)"
            )

    # ========================================================================
    # EDGE INGESTION
    # ========================================================================

    @with_error_handling("ingest_edge", error_type="system")
    async def ingest_edge(self, edge_data: dict[str, Any]) -> Result[dict[str, Any]]:
        """
        Ingest a standalone edge (relationship) into Neo4j.

        Uses the edge-write backend (not the bulk node upsert) since edges create
        relationships, not nodes. Idempotent: re-ingesting an edge refreshes its
        evidence properties instead of adding a second one, and ``created`` then
        reports ``False``.

        Args:
            edge_data: Prepared edge data from prepare_edge_data()

        Returns:
            Result with edge details (from_uid, to_uid, relationship, created —
            whether this call created the edge rather than updating one already
            in the graph)
        """
        from_uid = edge_data["from_uid"]
        to_uid = edge_data["to_uid"]
        props = edge_data["properties"]

        # Convert the validated-but-stringly-typed dict value into a typed
        # RelationshipName at the boundary — this is where the value re-enters the
        # typed world, so the enum (not "validated by caller" discipline) is what
        # guarantees the rel-type interpolation in IngestionWriteBackend is safe.
        rel_type = RelationshipName.from_string(edge_data["relationship"])
        if rel_type is None:
            return Result.fail(
                Errors.validation(
                    f"Unknown relationship type: {edge_data['relationship']!r}",
                    field="relationship",
                )
            )

        try:
            # The Cypher lives in IngestionWriteBackend below the boundary (ADR-044).
            records = await self._write_backend.ingest_edge(from_uid, to_uid, rel_type, props)

            if not records:
                # An end that names no entity — absent, or a :User / :Group the
                # writer refuses — is not diagnosed per end: the batch door says
                # the same, and a per-end probe would tell a refused end from a
                # missing one.
                return Result.fail(
                    Errors.not_found(resource="Entity", identifier=f"{from_uid} or {to_uid}")
                )

            record = records[0]
            was_created = record["created"]
            self.logger.info(
                f"{'Created' if was_created else 'Updated'} edge: "
                f"({from_uid})-[:{rel_type}]->({to_uid})"
            )
            if rel_type is RelationshipName.CONTRIBUTES_TO_GOAL:
                await self._announce_goal_contributions(self.default_user_uid, goal_uids=(to_uid,))
            if rel_type is RelationshipName.SUPPORTS_GOAL:
                await self._announce_goal_habits(self.default_user_uid, goal_uids=(to_uid,))

            return Result.ok(
                {
                    "from_uid": from_uid,
                    "to_uid": to_uid,
                    "relationship": rel_type,
                    "created": was_created,
                    "success": True,
                }
            )

        except NEO4J_EXCEPTIONS as e:
            self.logger.error(f"Failed to ingest edge ({from_uid})-[:{rel_type}]->({to_uid}): {e}")
            return Result.fail(
                Errors.database(
                    operation="ingest_edge",
                    message=f"Edge ingestion failed: {e}",
                )
            )

    # ========================================================================
    # OWNERSHIP
    # ========================================================================

    @property
    def _owner_is_authoritative(self) -> bool:
        """Whether the descriptor-resolved owner overrides a file-supplied ``user_uid``.

        True when a vault registry governs ownership (descriptor wins — a file
        cannot spoof ownership of a USER_OWNED entity); False in minimal composes
        where the file's own ``user_uid`` is still honored.
        """
        return self.vault_registry is not None

    def _resolve_owner(self, path: Path, user_uid: UserUID | None) -> UserUID:
        """Owner to attribute to what ``path`` yields — a function of the vault.

        ``user_uid`` is the *acting-user hint* (whoever triggered the ingest). The
        real owner comes from the vault descriptor governing ``path`` (via
        :meth:`VaultRegistry.resolve_by_path`), so the same file gets the same
        owner regardless of ingest surface: content-vault paths → the content
        acts-as owner; personal-vault paths → that vault's bound owner (the
        primary VAULT_ROOT owner, or the ``{uid}`` of a ``user_vaults/{uid}/``
        member vault). The hint never decides ownership when a registry governs.
        Only ``requires_user_uid`` entity types actually persist this owner;
        SHARED curriculum drops it (see ``preparer.prepare_entity_data``).

        Falls back to ``user_uid or self.default_user_uid`` when no registry is
        wired (minimal composes / unit tests) — never a random user.
        """
        acting = user_uid or self.default_user_uid
        if self.vault_registry is None:
            return acting
        descriptor = self.vault_registry.resolve_by_path(path, acting)
        return descriptor.value.owner_uid if descriptor.is_ok else acting

    def _resolve_vault_kind(self, path: Path) -> VaultKind | None:
        """The kind of vault that governs ``path`` — what decides what it may hold.

        ``None`` when no registry is wired or no descriptor governs the path; a
        caller refuses nothing by kind then (``vault_policy.vault_refusal``).
        Owner-independent, so the acting hint is ``self.default_user_uid``.
        """
        if self.vault_registry is None:
            return None
        descriptor = self.vault_registry.resolve_by_path(path, self.default_user_uid)
        return descriptor.value.kind if descriptor.is_ok else None

    def _resolve_allowlist(
        self, path: Path, allowlist: SyncAllowlist | None
    ) -> SyncAllowlist | None:
        """Fail-closed wall for a file or directory ``path`` — a function of the vault.

        An explicit ``allowlist`` always wins: the descriptor-driven reconciler
        passes the target vault's own wall, and it must not be second-guessed.
        Otherwise, when a registry is wired, derive the wall from the descriptor
        governing ``path`` (via :meth:`VaultRegistry.resolve_by_path`) so every
        surface inherits the same per-vault wall the reconciler uses — the by-path
        counterpart to :meth:`_resolve_owner`. This is what applies the content
        vault's ``je_*`` staging floor to a content file ingested through the
        single-file door, matching the directory / reconciler paths.

        Safe because the caller resolves against a path that is unambiguously in
        one vault: a single file, or a directory guarded to be single-vault (see
        :meth:`VaultRegistry.nested_vault_roots`). Falls back to
        ``self.sync_allowlist`` when no registry is wired or no descriptor governs
        the path. Owner-independent, so the acting hint is ``self.default_user_uid``.
        """
        if allowlist is not None:
            return allowlist
        if self.vault_registry is None:
            return self.sync_allowlist
        descriptor = self.vault_registry.resolve_by_path(path, self.default_user_uid)
        return descriptor.value.allowlist if descriptor.is_ok else self.sync_allowlist

    # ========================================================================
    # POST-PERSIST EMBEDDING STEP (ADR-074)
    # ========================================================================

    async def _publish_embedding_requests(
        self, entity_type: EntityType | NonEntityDomain, entities: list[dict[str, Any]]
    ) -> None:
        """
        Publish ``*EmbeddingRequested`` for persisted entities — both ingest doors.

        The one place ingestion touches embeddings: after persistence, for
        entity types whose ``ENTITY_CONFIGS.embeddable`` flag is set, publish
        the type's event through the shared chokepoint
        (``core.events.embedding_publisher``); the background worker embeds
        asynchronously. Ingestion never embeds inline (ADR-074).

        No-op when embedding publishes are disabled (CORE tier — the worker isn't
        running, so a publish would be a queue-with-no-listener), when there is no
        bus at all, for NonEntityDomain types, and for non-embeddable configs. The
        ADR-087 completion publish is deliberately NOT behind this gate: it is
        Analog behavior and runs in both tiers.
        """
        if (
            self.event_bus is None
            or not self.embeddings_enabled
            or not isinstance(entity_type, EntityType)
        ):
            return
        config = ENTITY_CONFIGS.get(entity_type)
        if config is None or not config.embeddable:
            return

        from core.events.embedding_publisher import publish_embedding_requested

        for entity_data in entities:
            await publish_embedding_requested(self.event_bus, entity_type, entity_data, self.logger)

    async def _chunk_entity_content(
        self,
        uid: str,
        content_body: str,
        file_format: str,
        source_path: str,
        params: ChunkingParams,
        *,
        parent_type: EntityType | NonEntityDomain,
        preserve_entity_body: bool = False,
    ) -> bool:
        """
        The shared body-chunk step — both ingest doors, all
        ``chunks_body_content`` entity types (PathStep, Ku), plus non-private
        knowledge UserEntries (canon P3 — additive substrate, body NOT popped).

        ``preserve_entity_body=True`` (UserEntry) keeps the inline
        ``UserEntry.content`` property intact — it stays load-bearing for
        /gradebook and the journal digest; the chunk subtree is purely
        additive. Default ``False`` follows the popped-body contract
        (Ku/PathStep): persisting the subtree also clears any legacy inline
        body so no stale copy can be served.

        Chunk the popped content body, persist it as :Content + :ContentChunk
        nodes, and publish ``ChunkEmbeddingRequested`` for the background
        worker. Body-content semantics live in CHUNK embeddings; the entity
        vector covers frontmatter fields only (ADR-074).

        Failures never fail ingestion — chunks can be regenerated later.
        Chunking and persistence run in CORE too (Analog behavior); only the
        embedding publish is tier-gated (``embeddings_enabled`` False → no publish).

        An empty body takes the explicit clear path instead (ADR-074): an
        entity re-ingested with its body emptied must not keep the previous
        body's :Content/:ContentChunk subtree serving stale chunk vectors.
        Clearing needs only the content adapter, so it runs chunker or not.

        Returns whether chunks were generated (persisted when the content
        adapter is wired; in-memory only otherwise).
        """
        if not content_body:
            if self.content_adapter:
                await self.content_adapter.delete_content_subtree(uid)
            return False
        if not self.chunking:
            return False

        chunk_result = self.chunking.process_content_for_ingestion(
            parent_uid=uid,
            content_body=content_body,
            format=file_format,
            source_path=source_path,
            params=params,
        )

        if chunk_result.is_error:
            # Log warning but don't fail ingestion - chunks can be regenerated later
            self.logger.warning(
                f"Failed to generate chunks for {uid}: {chunk_result.expect_error().message}"
            )
            return False

        content, _metadata = chunk_result.value
        self.logger.info(
            f"Generated {content.chunk_count} chunks for {uid} ({content.word_count} words)"
        )

        if not self.content_adapter:
            # Chunks generated in-memory but not persisted — flag for the caller.
            return True

        # Persist chunks to Neo4j so retrieval can target them
        stored = await self.content_adapter.store_content_with_chunks(
            uid, content, clear_inline_body=not preserve_entity_body
        )
        if not stored:
            self.logger.warning(f"Chunk persistence failed for {uid}")
            return False

        # Request async embedding generation for the persisted chunks
        if self.event_bus and self.embeddings_enabled and content.chunks:
            from datetime import datetime

            from core.events import ChunkEmbeddingRequested, publish_event
            from core.models.enums.neo_labels import NeoLabel

            parent_label = NeoLabel.from_domain(parent_type)
            await publish_event(
                self.event_bus,
                ChunkEmbeddingRequested(
                    parent_uid=uid,
                    chunk_uids=tuple(c.chunk_id for c in content.chunks),
                    chunk_texts=tuple(c.context_window for c in content.chunks),
                    requested_at=datetime.now(),
                    parent_label=parent_label.value if parent_label else None,
                ),
                self.logger,
            )
        return True

    async def _ingest_post_persist(
        self,
        entity_type: EntityType | NonEntityDomain,
        entities: list[dict[str, Any]],
        chunk_sources: dict[str, ChunkSource],
    ) -> None:
        """
        Batch-door post-persist step: embedding publishes + body chunking.

        Passed to ``batch.ingest_directory`` as ``post_persist_fn``, invoked
        per successful per-type upsert. Mirrors ``ingest_file``'s post-persist
        sequence: entity ``*EmbeddingRequested`` publishes first, then the
        shared chunk step for each ``chunks_body_content`` entity whose
        content the engine popped pre-upsert (``chunk_sources`` is empty for
        every other type).

        The primitive-parity step (the Task keep-a-day rule + the ADR-087 status
        transitions) is NOT here: the latter publishes events whose subscribers
        traverse edges the batch door has not written yet, so both run as
        ``status_transition_fn`` at end-of-sync instead. Neither step below
        reads an edge, which is why they stay in phase 1.
        """
        await self._publish_embedding_requests(entity_type, entities)
        params = resolve_chunking_params(entity_type)
        for uid, source in chunk_sources.items():
            await self._chunk_entity_content(
                uid,
                source.content,
                source.file_format,
                source.source_path,
                params,
                parent_type=entity_type,
            )

    async def _apply_primitive_parity(
        self,
        entity_type: EntityType | NonEntityDomain,
        entities: list[dict[str, Any]],
        prior_status_by_uid: Mapping[str, str | None],
    ) -> None:
        """What the domain primitives would have done for this batch — both ingest doors.

        The bulk upsert ``MERGE``s node properties and bypasses every domain
        service, so the rules those services hold at create and at update are
        reproduced here over the batch the upsert reported, keyed by the prior
        status it read under each node's write-lock: the Task keep-a-day rule
        (``_apply_creation_rules``), then ADR-087's status contract
        (``_apply_status_transitions``). Dates first: a born-completed task's
        completion event reads ``due_date`` back to decide ``was_overdue``, and
        the service door publishes that event from the dated entity too.

        Registered as ``status_transition_fn`` with the directory door (run at
        end-of-sync, after every edge this run writes — see that parameter's
        doc in ``batch.ingest_directory``) and called directly by the
        single-file door.

        Last, every task and event in the batch is announced to goal progress
        (``GoalContributionsChanged``): a re-ingested file may have moved its status
        between the tally's classes, gained a ``connections.contributes_to_goal``
        target or changed ``completion_updates_goal``, and the recompute counts
        graph state, so announcing a contributor whose goals did not change costs a
        recount and changes nothing. (A dropped target cannot be found from the
        contributor afterwards; the retraction announces it — see
        ``_announce_goal_contributions``.)

        Its habit twin (``GoalHabitsChanged``): every habit in the batch, whose
        ``connections.supports_goal`` may have gained a goal, and every goal, whose
        ``connections.supporting_habits`` may have gained a habit, so a HABIT_BASED
        goal's figure follows its habits. A goal file's own figure on a habit-based goal
        is overwritten by the recompute: its habits are that figure's one writer.
        """
        await self._apply_creation_rules(entity_type, prior_status_by_uid)
        await self._apply_status_transitions(entity_type, entities, prior_status_by_uid)
        if entity_type in CONTRIBUTOR_TYPES:
            for owner_uid, contributor_uids in _uids_by_owner(entities).items():
                await self._announce_goal_contributions(
                    owner_uid, contributor_uids=contributor_uids
                )
        if entity_type is EntityType.HABIT:
            for owner_uid, habit_uids in _uids_by_owner(entities).items():
                await self._announce_goal_habits(owner_uid, habit_uids=habit_uids)
        if entity_type is EntityType.GOAL:
            for owner_uid, goal_uids in _uids_by_owner(entities).items():
                await self._announce_goal_habits(owner_uid, goal_uids=goal_uids)

    async def _credit_created_knowledge(
        self,
        entity_type: EntityType | NonEntityDomain,
        entities: list[dict[str, Any]],  # boundary: prepared frontmatter dicts, keyed by type
        created_targets: Mapping[str, Mapping[str, tuple[str, ...]]],
    ) -> None:
        """Credit the knowledge links a relationship pass CREATED — both ingest doors.

        A file's knowledge field (``connections.applies_knowledge`` on a task,
        ``reinforces_knowledge`` on a habit, ``informed_by_knowledge`` on a choice) is
        its owner's link, and the node is upserted here rather than created at the
        domain's door, so this is where it is credited: each link the pass created is
        announced as its domain's substance event (``publish_knowledge_credit``). A
        first ingest credits every link it writes; a target added to the file credits
        that Ku; an unchanged or ``--force`` re-ingest finds every link already there
        and credits nothing. A dangling target writes no edge, and a personal vault's
        refused one never reaches the write. An Event's links are credited when it is
        completed, not here (``KNOWLEDGE_CREDIT_EDGES``).
        """
        if self.event_bus is None or not isinstance(entity_type, EntityType):
            return
        edge = KNOWLEDGE_CREDIT_EDGES.get(entity_type)
        config = ENTITY_CONFIGS.get(entity_type)
        if edge is None or config is None:
            return
        fields = [
            name
            for name, rel in (config.relationship_config or {}).items()
            if rel.get("rel_type") == edge.value
        ]
        credited: set[str] = set()
        for entity in entities:
            uid = str(entity.get("uid", ""))
            # Two files may name one uid; their links are one entry, credited once.
            if uid in credited:
                continue
            credited.add(uid)
            owner = entity.get("user_uid")
            created = created_targets.get(uid, {})
            knowledge_uids = [target for name in fields for target in created.get(name, ())]
            if not knowledge_uids or not owner:
                continue
            priority = entity.get("priority")
            frequency = entity.get("recurrence_pattern")
            await publish_knowledge_credit(
                self.event_bus,
                KnowledgeCreditSource(
                    entity_type=entity_type,
                    uid=uid,
                    user_uid=UserUID(str(owner)),
                    title=entity.get("title"),
                    priority=None if priority is None else str(priority),
                    frequency=None if frequency is None else str(frequency),
                ),
                knowledge_uids,
                self.logger,
            )

    async def _announce_goal_contributions(
        self,
        user_uid: UserUID,
        *,
        goal_uids: tuple[str, ...] = (),
        contributor_uids: tuple[str, ...] = (),
    ) -> None:
        """Publish ``GoalContributionsChanged`` — the vault doors' half of the goal tally's trigger.

        ``goal_uids`` are goals a contribution left or joined through a path its
        contributor cannot name afterwards (a retracted frontmatter target, a deleted
        file, an Edge YAML); ``contributor_uids`` are tasks and events whose current
        goals are recounted. Analog: runs in both tiers, like the completion events.
        """
        if self.event_bus is None or not (goal_uids or contributor_uids):
            return
        await publish_event(
            self.event_bus,
            GoalContributionsChanged(
                user_uid=user_uid, goal_uids=goal_uids, contributor_uids=contributor_uids
            ),
            self.logger,
        )

    async def _announce_goal_habits(
        self,
        user_uid: UserUID,
        *,
        goal_uids: tuple[str, ...] = (),
        habit_uids: tuple[str, ...] = (),
    ) -> None:
        """Publish ``GoalHabitsChanged`` — the vault doors' half of a habit-based goal's
        trigger, the twin of :meth:`_announce_goal_contributions`.

        ``goal_uids`` are goals a habit left or joined through a path the habit cannot
        name afterwards (a retracted frontmatter target, a deleted habit file, an Edge
        YAML) or goals a sync re-ingested; ``habit_uids`` are habits whose current goals
        are recomputed. Analog: runs in both tiers.
        """
        if self.event_bus is None or not (goal_uids or habit_uids):
            return
        await publish_event(
            self.event_bus,
            GoalHabitsChanged(user_uid=user_uid, goal_uids=goal_uids, habit_uids=habit_uids),
            self.logger,
        )

    async def _apply_creation_rules(
        self,
        entity_type: EntityType | NonEntityDomain,
        prior_status_by_uid: Mapping[str, str | None],
    ) -> None:
        """Hold the Task keep-a-day invariant over a persisted batch (both ingest doors).

        A task carries a ``due_date`` or a ``scheduled_date`` — creation fills one
        in (``Task.with_creation_due_date``) and an app update may not clear the
        last one (``TasksCoreService._validate_update``). This door never builds a
        ``Task`` and cannot refuse a file for state its validator does not see, so
        the write backend applies the creation rule on the node to EVERY task the
        batch persisted, creates and re-syncs alike, and the write's own guard
        (undated, has a ``created_at``) decides which rows it touches: a new
        undated file is dated on its creation day; a re-sync that dropped the
        file's last date line has that day restored — the vault's equivalent of
        the refusal, since the upsert has already merged the removal. The write is
        conditional on the node still being undated when it lands. A failed write
        is logged, not raised — the entity has already landed, and the backfill
        script is the remedy for an undated task, so failing the file would only
        hide it.
        """
        if entity_type is not EntityType.TASK or not prior_status_by_uid:
            return
        uids = sorted(prior_status_by_uid)
        try:
            dated = await self._write_backend.apply_task_creation_due_dates(uids)
        except NEO4J_EXCEPTIONS as e:
            self.logger.error(
                f"Failed to apply the creation due date across {len(uids)} task(s) — "
                f"an undated one renders on no day until "
                f"scripts/backfill_task_creation_due_dates.py runs: {e}"
            )
            return
        if dated:
            self.logger.info(
                f"Keep-a-day: dated {dated} of {len(uids)} task(s) on their creation day "
                "(neither due_date nor scheduled_date on the node)"
            )

    async def _apply_status_transitions(
        self,
        entity_type: EntityType | NonEntityDomain,
        entities: list[dict[str, Any]],
        prior_status_by_uid: Mapping[str, str | None],
    ) -> None:
        """Honour ADR-087's status contract for a persisted batch — both ingest doors.

        The bulk upsert ``MERGE``s rather than going through
        ``update_with_status_guard``, so the primitive's two prior-dependent jobs
        are done here from the prior status the upsert returned (read under the
        node's write-lock, so a re-ingest cannot mistake a repeat for a
        transition):

        - a file that arrives ``completed`` when the node was not publishes the
          domain's completion event, so PS engagement auto-complete, productivity
          analytics and context invalidation see the vault's completions exactly as
          they see the app's;
        - a file that takes an entity OUT of ``completed`` publishes the domain's
          reopen event (``TaskReopened``, ``GoalReopened``), so a cached context
          refreshes after a vault reopen as after an app one, and a reopened goal
          takes the figure its measure names;
        - an entity the write leaves NOT completed loses its completion stamp, so
          the invariant "the stamp is non-null exactly when the entity is
          completed" survives both an edit made in Obsidian and a file authored
          open beside a leftover ``completion_date:`` line. The second has no
          prior to transition from, which is why the clear is decided from the
          status the entity ends up holding rather than from a transition.

        A ``--force`` re-ingest of already-completed files is neither, and is
        therefore silent.

        Both halves are Analog and run in CORE: the clear is a graph write, and the
        completion event reaches subscribers (PS engagement auto-complete, context
        invalidation) that the composition root wires in
        both tiers — the app's update chokepoints already publish it at CORE, so
        gating the vault door's copy would make it the one write path that does
        not cascade. The tier gate belongs to the EMBEDDING publishes alone
        (``embeddings_enabled``). A failed clear is logged, not
        raised: the entity and its tracker stamp have already landed, so failing
        the file would only hide a stranded stamp behind a sync error that the
        next run — seeing an unchanged hash — would never retry.
        """
        if not isinstance(entity_type, EntityType):
            return
        transitions = classify_ingest_status_transitions(entity_type, entities, prior_status_by_uid)
        if transitions.completed_uids and self.event_bus is not None:
            await self._publish_completions(entity_type, transitions.completed_uids)
        if transitions.stamp_clear_uids:
            await self._clear_stamps(entity_type, transitions.stamp_clear_uids)
        if transitions.reopened_uids and self.event_bus is not None:
            await self._publish_reopens(entity_type, transitions.reopened_uids)

    async def _clear_stamps(self, entity_type: EntityType, uids: tuple[str, ...]) -> None:
        """Remove the completion stamp from entities the vault left not completed.

        Backend: IngestionWriteBackend.clear_completion_stamps.
        """
        field_name = COMPLETION_FIELDS[entity_type]
        try:
            cleared = await self._write_backend.clear_completion_stamps(field_name, list(uids))
            self.logger.info(
                f"Stamp-clear: removed {field_name} from {cleared} "
                f"{entity_type.value} entit(ies) the vault left not completed"
            )
        except NEO4J_EXCEPTIONS as e:
            self.logger.error(
                f"Failed to clear {field_name} for {len(uids)} "
                f"{entity_type.value} entit(ies) — the stamp is stranded on a "
                f"non-completed entity until the file changes again: {e}"
            )

    async def _publish_reopens(
        self, entity_type: EntityType, reopened_uids: tuple[str, ...]
    ) -> None:
        """Announce entities this ingest moved OUT of completed, as the graph now holds them.

        The mirror of :meth:`_publish_completions`, for the domains with a reopen
        event (``REOPEN_ROWS`` — Task, Goal). Both events' subscriber is
        context invalidation: the vault door publishes no ``TaskUpdated`` or
        ``GoalUpdated``, so without this a cached context would keep an entity reopened
        in Obsidian as completed. A reopened goal's progress subscriber gives it the
        figure its measure names; a reopened task's goals hear it through
        ``GoalContributionsChanged``, published by ``_apply_primitive_parity``. A read
        failure loses the announcement, logged at ERROR, as a completion's does.

        Backend: IngestionWriteBackend.read_post_write_rows.
        """
        row_class = REOPEN_ROWS.get(entity_type)
        if row_class is None:
            return
        rows = await self._read_post_write_rows(entity_type, row_class, reopened_uids, "reopen")
        for event in build_reopen_events(reopened_uids, rows):
            await publish_event(self.event_bus, event, self.logger)

    async def _publish_completions(
        self, entity_type: EntityType, completed_uids: tuple[str, ...]
    ) -> None:
        """Announce entities this ingest moved INTO completed, as the graph now holds them.

        The event describes the PERSISTED entity, not the file fragment that
        completed it. The upsert merges (``SET n += props``), so a file that
        declares nothing but ``status`` leaves the stored due date and elapsed
        duration standing on the node — building the event from the payload
        alone would report a task as neither overdue nor timed while the
        persisted task carries both. So the fields each domain's event reads are
        fetched back after the write, as that event's row (``COMPLETION_ROWS``).

        A read failure loses the announcement rather than the ingest: the
        entities and their edges have landed, and there is nothing left to retry
        against (the next ingest reads them as already completed). It is logged
        at ERROR for that reason. So is an entity whose completion day or moment
        lies at the calendar's edge: that one event is not published, and the
        batch's others are.

        Backend: IngestionWriteBackend.read_post_write_rows.
        """
        row_class = COMPLETION_ROWS.get(entity_type)
        if row_class is None:
            return
        rows = await self._read_post_write_rows(
            entity_type, row_class, completed_uids, "completion"
        )
        events, beyond_the_calendar = build_completion_events(completed_uids, rows)
        if beyond_the_calendar:
            self.logger.error(
                f"{len(beyond_the_calendar)} {entity_type.value} entit(ies) hold a completion "
                "day or moment at the calendar's edge, which no event can carry "
                f"({', '.join(beyond_the_calendar)}); those completion events are not "
                "published and nothing retries them."
            )
        for event in events:
            await publish_event(self.event_bus, event, self.logger)

    async def _read_post_write_rows[R: PostWriteRow](
        self, entity_type: EntityType, row_class: type[R], uids: tuple[str, ...], event_kind: str
    ) -> Mapping[str, R]:
        """The rows the ``event_kind`` events of ``uids`` are built from; what is lost is logged.

        A failed read answers no rows: none of the batch's events is published. An
        entity the read could not build a row for (its node holds a value the event
        reads and cannot take) is left out and the others are answered: that one
        event is not published. Nothing retries either, so both are logged at ERROR.
        """
        read = await self._write_backend.read_post_write_rows(entity_type, row_class, list(uids))
        if read.is_error:
            self.logger.error(
                f"Failed to read back {len(uids)} {entity_type.value} entit(ies); their "
                f"{event_kind} events are not published and nothing retries them: "
                f"{read.expect_error().message}"
            )
            return {}
        if read.value.unread_uids:
            self.logger.error(
                f"{len(read.value.unread_uids)} {entity_type.value} entit(ies) hold a stored "
                f"value their {event_kind} event cannot be built from "
                f"({', '.join(read.value.unread_uids)}); those events are not published and "
                "nothing retries them. Each value is named in an 'Unreadable stored value' "
                "line above; ./dev stored-value-census lists them."
            )
        return read.value.rows

    # ========================================================================
    # MOC EDGE PASS — ``moc: true`` body links → ORGANIZES edges
    # ========================================================================

    async def _apply_moc_links(
        self,
        entity_uid: str,
        link_suffixes: list[str],
        file_path: Path,
        protected_target_uids: list[str] | None = None,
    ) -> list[str]:
        """The MOC edge pass (resolve half): body links → ordered ORGANIZES edges.

        ``moc: true`` on any ingestible file has exactly one effect — this pass.
        Each extracted link suffix is resolved against the tracker's path→uid
        mapping (``IngestionMetadata``), scoped to the vault that governs the
        MOC file; resolved targets become ``(moc)-[:ORGANIZES {order}]->(target)``
        edges with ``order`` = document position. The write is a full refresh:
        edges for links removed from the body are deleted (mirrors how
        rel-config ``order_property`` values refresh on re-ingest).

        MOC identity stays emergent — nothing reads the ``moc`` node property;
        this pass runs off the frontmatter at ingestion time only, so dangling
        links fill in when the MOC file is next re-ingested (edit or --force).

        Unresolved links are posture-dependent: PERSONAL vaults skip silently
        (a MOC names territory before content exists — dangling links are
        plans, not errors); the CONTENT vault gets warnings (returned for the
        sync stats). No registry → personal posture, unscoped resolution
        (tests / minimal composes).

        ``protected_target_uids`` (the file's own ``organizes:`` frontmatter
        targets, normalized): the refresh's stale-delete spares these — the
        rel-config authoring surface and the body-link surface coexist on one
        file without the MOC pass erasing the frontmatter-authored edges.

        Backend: IngestionWriteBackend.resolve_path_suffixes /
        refresh_moc_organizes.
        """
        root_prefix: str | None = None
        content_posture = False
        if self.vault_registry is not None:
            descriptor = self.vault_registry.resolve_by_path(file_path, self.default_user_uid)
            if descriptor.is_ok:
                root_prefix = str(descriptor.value.root.resolve())
                content_posture = descriptor.value.kind is VaultKind.CONTENT

        resolved_by_suffix: dict[str, str] = {}
        if link_suffixes:
            rows = await self._write_backend.resolve_path_suffixes(link_suffixes, root_prefix)
            # Same basename in two folders → multiple rows for one suffix.
            # Deterministic winner: shortest path, then lexicographic (closest
            # to Obsidian's shortest-path link resolution).
            candidates: dict[str, list[tuple[int, str, str]]] = {}
            for row in rows:
                path = str(row["file_path"])
                candidates.setdefault(str(row["suffix"]), []).append(
                    (len(path), path, str(row["entity_uid"]))
                )
            for suffix, matches in candidates.items():
                resolved_by_suffix[suffix] = min(matches)[2]

        target_uids: list[str] = []
        for suffix in link_suffixes:
            uid = resolved_by_suffix.get(suffix)
            # Self-links are dropped (a MOC linking itself draws nothing);
            # two links resolving to one entity keep the first position.
            if uid is not None and uid != entity_uid and uid not in target_uids:
                target_uids.append(uid)

        edges = await self._write_backend.refresh_moc_organizes(
            entity_uid, target_uids, protected_target_uids or []
        )

        unresolved = [s for s in link_suffixes if s not in resolved_by_suffix]
        self.logger.info(
            f"MOC edge pass for {entity_uid}: {edges} ORGANIZES edges "
            f"({len(target_uids)} resolved, {len(unresolved)} unresolved of "
            f"{len(link_suffixes)} links)"
        )
        if content_posture and unresolved:
            return [
                f"{entity_uid}: MOC link target '{suffix}' does not resolve to an "
                "ingested entity — ORGANIZES edge not created"
                for suffix in unresolved
            ]
        return []

    async def _resolve_prior_user_entry_uid(self, file_path: Path, user_uid: UserUID) -> str | None:
        """Path-keyed identity: the tracker's prior uid for a vault UserEntry file.

        A uid-less knowledge note mints a random ``ue_`` uid on first sync; the
        tracker's ``IngestionMetadata`` path→uid row lets every later sync reuse
        it so the note upserts in place instead of orphaning the old node
        (contract: docs/roadmap/done/uidless-vault-entry-identity-upsert.md). Both ingest
        doors converge on ``ingest_file``'s USER_ENTRY branch, so this single
        lookup covers the reconciler sync path and the direct door alike.

        The tracker row is keyed by **path**, so a file previously ingested as a
        different entity type (or an edge) and later re-typed to ``user_entry``
        without an authored uid would carry that FOREIGN identity (e.g. a
        ``ku.*`` node uid or an ``edge:`` identity). Reuse it only after
        confirming it still names a ``:UserEntry`` owned by this user — otherwise
        mint fresh. Without this guard a foreign uid would either collide with
        the ``:Entity.uid`` uniqueness constraint (failing every sync) or, for an
        ``edge:`` identity that names no node, create a ``:UserEntry`` with an
        edge id.

        Returns None when no tracker/service is wired (minimal composes / tests),
        the file is new, the tracked uid is not this user's UserEntry, or it
        names a frozen submission — all fall back to minting a fresh uid. The
        rest of the gating (an authored or periodic uid wins) lives in
        ``build_user_entry_request``; this method only supplies a validated
        candidate.
        """
        if self.ingestion_backend is None or self.user_entry_service is None:
            return None
        tracker = IngestionTracker(self.ingestion_backend)
        meta_result = await tracker.get_ingestion_metadata([file_path])
        if meta_result.is_error:
            return None
        # One path queried → at most one row; take it regardless of key form.
        row = next(iter(meta_result.value.values()), None)
        if row is None:
            return None
        prior_uid = str(row.entity_uid)
        # Label + ownership guard: get_entry reads through the UserEntry-scoped
        # backend (MATCH on :UserEntry), so a foreign uid / edge identity → None.
        existing = await self.user_entry_service.get_entry(prior_uid, user_uid)
        if existing.is_error or existing.value is None:
            return None
        # A frozen submission is never a note's living identity (R9): a
        # tracked uid that resolves to a turn-in, a teacher_review node or a
        # filed copy is not reused — upserting the note onto it would change
        # what the teacher was handed. The note mints a fresh living node.
        if existing.value.is_frozen_submission():
            return None
        return prior_uid

    # ========================================================================
    # SINGLE FILE INGESTION
    # ========================================================================

    @with_error_handling("ingest_file", error_type="system")
    async def ingest_file(
        self,
        file_path: Path,
        *,
        user_uid: UserUID | None = None,
        defer_moc_pass: bool = False,
    ) -> Result[dict[str, Any]]:
        """
        Ingest a single file (MD or YAML) into Neo4j.

        Auto-detects format and entity type, normalizes UID,
        and persists using BulkUpsertBackend. If the file declares
        type: Edge, it is ingested as a relationship instead of a node.

        Intentional seam vs. ``batch.parse_file_sync``: both run the same
        parse → validate → prepare pipeline (identical contract, one preparer);
        the remaining divergence is the error channel only — this path returns
        ``Result``, while the batch path reports per-file ``IngestionError``
        dicts the batch aggregates.

        Args:
            file_path: Path to file to ingest
            user_uid: Override user UID for multi-tenant entities.
                      If not provided, uses self.default_user_uid.
            defer_moc_pass: When True (the directory/batch door), a
                      ``moc: true`` file's ORGANIZES edge pass is NOT run
                      inline — the batch applies it end-of-sync, after
                      IngestionMetadata rows land, so same-sync link targets
                      resolve. Direct callers keep the default (inline).

        Returns:
            Result with ingestion details including uid, title, entity_type
        """
        if not file_path.exists():
            return Result.fail(Errors.not_found("File", file_path))

        # ingest_file is reachable without a collect_files scan (the vault
        # UserEntry door, scripts, tests), so the vault exclusions are enforced
        # here too — a belt-and-suspenders for the per-file directory path,
        # the only guard for a direct call. One predicate covers symlinks,
        # the je_* staging floor, and the fail-closed allowlist. The wall is the
        # one governing THIS file's vault (descriptor-resolved), so a content
        # file gets the content staging floor rather than the personal wall —
        # consistent with the directory / reconciler paths.
        if not is_ingestible_path(file_path, self._resolve_allowlist(file_path, None)):
            # je_pro consent skips get the actionable hint (one frontmatter
            # line away from ingesting); path-wall rejects keep the generic
            # boundary message.
            je_pro_reason = je_pro_skip_reason(file_path) if "je_pro" in file_path.parts else None
            if je_pro_reason is not None:
                return Result.fail(
                    Errors.validation(
                        f"je_pro file not ingested: {je_pro_reason}",
                        field="path",
                    )
                )
            return Result.fail(
                Errors.validation(
                    "File is excluded by the vault sync boundary (symlink, je_* "
                    f"staging folder, or outside the allowlist): {file_path}",
                    field="path",
                )
            )

        file_format = detect_format(file_path)
        read_result = self._read_file(file_path)
        if read_result.is_error:
            return Result.fail(read_result)
        data, body = read_result.value

        # What this file's vault may hold (ADR-070 Decision 11) — the same verdict the
        # directory door's parse stage gives, so both doors refuse alike.
        vault_kind = self._resolve_vault_kind(file_path)

        # Check for edge type BEFORE entity type detection
        if is_edge_type(data):
            refusal = vault_refusal(vault_kind, None, data)
            if refusal is not None:
                return Result.fail(Errors.validation(refusal, field="type"))
            validation = validate_edge_data(data)
            if validation.is_error:
                return Result.fail(validation)
            prepared = prepare_edge_data(data, file_path)
            return await self.ingest_edge(prepared)

        # Detect domain type (returns EntityType/NonEntityDomain enum - type-safe!)
        entity_type = detect_entity_type(data, file_path)
        config = ENTITY_CONFIGS.get(entity_type)
        if not config:
            return Result.fail(
                Errors.validation(
                    f"Unsupported entity type: {entity_type.value}",
                    field="type",
                )
            )
        refusal = vault_refusal(vault_kind, entity_type, data)
        if refusal is not None:
            return Result.fail(Errors.validation(refusal, field="type"))

        # An authored uid fits the uid grammar, for every type (UserEntry included)
        # — before any door, so both write paths below are behind it.
        uid_result = validate_uid_format(entity_type, data, file_path)
        if uid_result.is_error:
            return Result.fail(uid_result)

        # UserEntry has its own creation pipeline (audience resolution,
        # Interaction audit, TRANSFORMS edges, compensation delete) that the
        # bulk engine cannot replicate. Route through UserEntryService so
        # vault ingest and /submissions/submit share every downstream step.
        if entity_type == EntityType.USER_ENTRY:
            if self.user_entry_service is None:
                return Result.fail(
                    Errors.system(
                        "UserEntry ingestion requires user_entry_service "
                        "to be wired into UnifiedIngestionService.",
                        operation="ingest_user_entry",
                    )
                )
            effective_user_uid = self._resolve_owner(file_path, user_uid)
            # Path-keyed identity for uid-less vault notes: reuse the tracker's
            # prior uid so re-syncs upsert in place instead of orphaning the old
            # node. Gated inside build_user_entry_request (an authored or
            # periodic uid wins; a relative path from a script never honors it).
            prior_uid = await self._resolve_prior_user_entry_uid(file_path, effective_user_uid)
            ue_result = await ingest_user_entry(
                data=data,
                file_path=file_path,
                user_uid=effective_user_uid,
                user_entry_service=self.user_entry_service,
                body=body,
                user_entry_processor=self.user_entry_processor,
                prior_uid=prior_uid,
            )
            # MOC edge pass — the user-entry door bypasses prepare_entity_data,
            # so link extraction happens here. The batch door defers to
            # end-of-sync (same-sync targets need their metadata rows first).
            if ue_result.is_ok and data.get("moc") is True and not defer_moc_pass:
                ue_moc_warnings = await self._apply_moc_links(
                    str(ue_result.value["uid"]), extract_moc_link_suffixes(body), file_path
                )
                if ue_moc_warnings:
                    ue_result.value["moc_warnings"] = ue_moc_warnings
            # Chunk substrate for companion retrieval (canon P3): non-private
            # knowledge notes get :ContentChunk children; everything else takes
            # the shared step's explicit clear path (empty body → subtree
            # delete), so a pipeline- or private-flip retracts stale chunks on
            # the next sync — unconditionally, per synced file. Deliberately
            # NOT a ``chunks_body_content`` config: the body stays on
            # ``UserEntry.content`` (load-bearing); chunks are additive.
            if ue_result.is_ok:
                chunkable = ue_result.value.get(
                    "pipeline"
                ) == Pipeline.KNOWLEDGE.value and not ue_result.value.get("private")
                # Explicit ``content:`` wins even when falsy — same resolution
                # build_user_entry_request applies to the persisted content.
                effective_content = data.get("content", body)
                ue_result.value["chunks_generated"] = await self._chunk_entity_content(
                    str(ue_result.value["uid"]),
                    str(effective_content or "") if chunkable else "",
                    file_format,
                    str(file_path),
                    resolve_chunking_params(EntityType.USER_ENTRY),
                    parent_type=EntityType.USER_ENTRY,
                    preserve_entity_body=True,
                )
            return ue_result

        # Validate required fields before preparation (early fail-fast)
        validation_result = validate_required_fields(entity_type, data, file_path)
        if validation_result.is_error:
            return Result.fail(validation_result)

        # Prepare entity data (one sync path for both ingest doors — ADR-074).
        # Owner is descriptor-derived from the file's vault (surface-independent);
        # only requires_user_uid types persist it, SHARED curriculum drops it.
        effective_user_uid = self._resolve_owner(file_path, user_uid)
        # A uid-less personal Activity / life-path file keeps the identity its
        # tracker row holds, or is given its own (``vault_policy.personal_file_uid``).
        file_uid: str | None = None
        if (
            vault_kind is VaultKind.PERSONAL
            and isinstance(entity_type, EntityType)
            and entity_type in MINTED_IDENTITY_TYPES
            and "uid" not in data
        ):
            tracked = None
            held: frozenset[str] = frozenset()
            if self.ingestion_backend is not None:
                tracker = IngestionTracker(self.ingestion_backend)
                identities = await read_tracked_identities(
                    tracker, self._write_backend, [file_path]
                )
                if identities.is_error:
                    return Result.fail(identities)
                tracked = identities.value.get(str(file_path.resolve()))
                held_result = await read_uids_held_elsewhere(
                    tracker, [file_path], effective_user_uid, identities.value
                )
                if held_result.is_error:
                    return Result.fail(held_result)
                held = held_result.value
            file_uid = personal_file_uid(
                entity_type, file_path, effective_user_uid, tracked, held_elsewhere=held
            )
        try:
            entity_data = prepare_entity_data(
                entity_type,
                data,
                body,
                file_path,
                effective_user_uid,
                owner_is_authoritative=self._owner_is_authoritative,
                file_uid=file_uid,
            )
        except ValueError as e:
            # Content faults the preparer raises (blank ``uid:``, colon-spelled
            # relationship targets) are the file author's to fix — a validation
            # failure (HTTP 400), not a system error. Without this, the method's
            # ``@with_error_handling(error_type="system")`` wrapper would turn
            # an authoring mistake into a 500. Mirrors the batch door, where
            # "preparation" is a content-fault stage.
            return Result.fail(
                Errors.validation(str(e), user_message=f"File {file_path.name}: {e}")
            )

        # Validate entity data after preparation (ensures auto-generated fields present)
        validation_result = validate_entity_data(entity_type, entity_data, file_path)
        if validation_result.is_error:
            return Result.fail(validation_result)

        # Every exercise names its teacher (ADR-091 S3) — admitted before anything is
        # written, as the directory door does.
        if entity_type is EntityType.EXERCISE:
            refused_teacher = await refuse_unqualified_teachers(self._write_backend, [entity_data])
            if refused_teacher.is_error:
                return Result.fail(refused_teacher)
            if refused_teacher.value:
                _entity, reason = refused_teacher.value[0]
                return Result.fail(
                    Errors.validation(
                        reason,
                        field="teacher",
                        user_message=f"File {file_path.name}: {reason}",
                    )
                )

        # MOC edge pass input (``moc: true`` files): the transient link-suffix
        # list must never persist as a node property — pop before the upsert,
        # apply after (the plain ``moc`` field itself stays, inert).
        moc_link_suffixes: list[str] | None = entity_data.pop("_moc_links", None)

        # For chunks_body_content types (PathStep, Ku): pop content before
        # Neo4j storage — content lives on the :Content node, not the :Entity
        # node. word_count is written unconditionally: the bulk upsert
        # (`n += props`) never removes omitted keys, so an emptied body must
        # overwrite the previous ingest's count with 0 (ADR-074 clear path).
        chunk_content_body = ""
        if config.chunks_body_content:
            # `or ""` — frontmatter `content:` with no value parses to None
            chunk_content_body = entity_data.pop("content", "") or ""
            entity_data["word_count"] = len(chunk_content_body.split())

        # A personal file's frontmatter targets are its owner's or nobody's
        # (ADR-070 Decision 11) — admitted before anything is written, as the directory door
        # does; a refused target is warned as a missing one.
        rel_config = config.relationship_config or {}
        target_warnings: list[str] = []
        if vault_kind is VaultKind.PERSONAL and rel_config:
            admitted = await admit_frontmatter_targets(
                self._write_backend,
                entities=[(entity_data, rel_config)],
                owner_uid=str(effective_user_uid),
                pending_labels={
                    str(entity_data["uid"]): [
                        config.entity_label,
                        *([config.base_label] if config.base_label else []),
                    ]
                },
            )
            if admitted.is_error:
                return Result.fail(admitted)
            target_warnings = admitted.value

        # The edges this file authored at its last ingest: what the statement below reads
        # to leave a move made in the app since, and what the retraction after it diffs.
        # Read before anything is written, so a failed read writes nothing. Without a
        # tracker (minimal composes) there is no prior, and no stamp.
        source_uid = str(entity_data["uid"])
        prior_authored_edges: list[str] = []
        if self.ingestion_backend is not None:
            prior_result = await IngestionTracker(self.ingestion_backend).get_authored_edges(
                [file_path], uids_by_path={str(file_path): source_uid}
            )
            if prior_result.is_error:
                return Result.fail(prior_result)
            prior_authored_edges = prior_result.value.get(str(file_path), [])

        # Ingest with relationships (node upsert + edge creation below the boundary)
        result = await self._bulk_backend.upsert_with_relationships(
            entity_label=config.entity_label,
            base_label=config.base_label,
            entities=[entity_data],
            relationship_config=rel_config,
            entity_class=ingested_model_class(entity_type),
            already_named={source_uid: already_named_targets(prior_authored_edges, rel_config)},
        )

        if result.is_error:
            return Result.fail(result)

        stats = result.value
        # The upsert never changes a node's owner: a uid naming a node someone
        # else owns took no write, and the file is the author's to fix.
        if str(entity_data["uid"]) in stats.refused_uids:
            return Result.fail(
                Errors.validation(uid_in_use_reason(str(entity_data["uid"])), field="uid")
            )
        # A value no read of the node could read back took no write either.
        unstorable = stats.unstorable_by_uid.get(str(entity_data["uid"]))
        if unstorable is not None:
            reason = unstorable_value_reason(unstorable)
            return Result.fail(
                Errors.validation(
                    reason,
                    field=unstorable.field,
                    user_message=f"File {file_path.name} ({entity_type.value}): {reason}",
                )
            )
        self.logger.info(f"Ingested {entity_type.value}: {entity_data['uid']}")
        # Before any step below can return early: the links exist now, and a re-ingest
        # creates none, so a credit skipped here would never be published.
        await self._credit_created_knowledge(entity_type, [entity_data], stats.created_targets)
        if stats.errors:
            # The relationship pass failed: the file is left unstamped for a retry.
            return Result.fail(Errors.database("ingest_file", "; ".join(stats.errors)))

        # A Group is owned or its file fails (ADR-086 § 1, door 5): the bulk
        # template writes :OWNS for :Entity rows only, so the Group's edge is a
        # second statement here, BEFORE the tracker stamp — a file whose owner
        # has no :User node is reported and left unstamped, so the next sync
        # retries it instead of hash-skipping a property-only Group that no
        # :OWNS traversal can reach. DATABASE category on purpose, door 2's
        # rule: the sync report files VALIDATION failures under
        # ignored-with-reason, and a refused owner is a failure the vault
        # owner must see.
        if entity_type == NonEntityDomain.GROUP:
            owner_uid = entity_data.get("owner_uid")
            try:
                owns_edges = (
                    await self._write_backend.create_group_ownership(
                        str(owner_uid), str(entity_data["uid"])
                    )
                    if owner_uid
                    else 0
                )
            except NEO4J_EXCEPTIONS as e:
                return Result.fail(
                    Errors.database(
                        "ingest_file",
                        f"Failed to write the :OWNS edge for group {entity_data['uid']}: {e}",
                    )
                )
            if owns_edges == 0:
                return Result.fail(
                    Errors.database(
                        "ingest_file",
                        f"Group {entity_data['uid']} names owner '{owner_uid}' who has no "
                        ":User node — no :OWNS edge written; the file is not stamped and is "
                        "retried on the next sync (ADR-086 § 1: a Group is owned or its file "
                        "fails)",
                    )
                )

        # Frontmatter retraction + the file's tracker stamp — one identity per
        # file, shared with the directory door: the edges this file authored at
        # its previous ingest but omits now are deleted, then its row
        # records the new fingerprint (so the directory door sees the file as
        # ingested and diffs against the same row). Runs BEFORE the MOC pass so
        # a target dropped from ``organizes:`` but still body-linked is
        # re-MERGEd inside this call. A failed retraction is loud: the entity
        # and its new edges landed, but the graph would otherwise keep an edge
        # the file has dropped, with nothing left to retry it.
        authored_edges = authored_edge_fingerprint(entity_data, rel_config)
        if self.ingestion_backend is not None:
            tracker = IngestionTracker(self.ingestion_backend)
            dropped = retracted_edges(prior_authored_edges, authored_edges)
            if dropped:
                try:
                    deleted = await self._write_backend.delete_authored_edges(source_uid, dropped)
                except NEO4J_EXCEPTIONS as e:
                    return Result.fail(
                        Errors.database(
                            "ingest_file",
                            f"Failed to retract {len(dropped)} frontmatter edge(s) "
                            f"{source_uid} no longer declares: {e}",
                        )
                    )
                self.logger.info(
                    f"Retracted {deleted} frontmatter edge(s) {source_uid} no longer declares "
                    f"({len(dropped)} dropped from its registered fields)"
                )
                await self._announce_goal_contributions(
                    effective_user_uid, goal_uids=tuple(goals_losing_contributions(dropped))
                )
                await self._announce_goal_habits(
                    effective_user_uid,
                    goal_uids=tuple(dict.fromkeys(goals_losing_habits(dropped, source_uid))),
                )
            # A stamp failure is logged by the tracker; the entity write stands
            # and the row keeps its prior fingerprint (a superset — re-diffed on
            # the next ingest, where an already-deleted edge matches nothing).
            await tracker.update_ingestion_metadata(
                file_path,
                EntityUID(source_uid),
                tracker.compute_file_hash(file_path),
                authored_edges,
            )

        # Post-persist embedding step (ADR-074): publish the entity's
        # *EmbeddingRequested event for the background worker. For chunked
        # types the content body was popped above and is deliberately NOT
        # re-attached: the entity vector covers frontmatter fields;
        # body-content semantics live in CHUNK embeddings (below) — one
        # consistent recipe across ingest, in-app update, and backfill triggers.
        await self._publish_embedding_requests(entity_type, [entity_data])

        # Chunk the popped content body — the same shared step the batch
        # door runs (chunk → :Content/:ContentChunk persist → chunk-embedding
        # publish), so both doors produce the same content shape.
        chunks_generated = False
        if config.chunks_body_content:
            chunks_generated = await self._chunk_entity_content(
                entity_data["uid"],
                chunk_content_body,
                file_format,
                str(file_path),
                resolve_chunking_params(entity_type),
                parent_type=entity_type,
            )

        # MOC edge pass (inline for the direct single-file door; the batch
        # door defers to end-of-sync so same-sync targets resolve). The file's
        # own ``organizes:`` frontmatter targets are protected from the
        # stale-edge refresh — both authoring surfaces coexist.
        moc_warnings: list[str] = []
        if moc_link_suffixes is not None and not defer_moc_pass:
            moc_warnings = await self._apply_moc_links(
                str(entity_data["uid"]),
                moc_link_suffixes,
                file_path,
                frontmatter_organizes_targets(entity_data),
            )

        # Status transitions (ADR-087) — the completion event this file's status
        # change earns and the stamp-clear it owes, off the prior status the
        # upsert read under the node's write-lock. LAST, after every edge this
        # call writes (relationships, then the MOC pass above): the event is
        # consumed synchronously by subscribers that traverse those edges —
        # ``PsPracticeService.handle_event_completed`` follows APPLIES_KNOWLEDGE,
        # which this file's relationship config authors — and nothing would
        # repair a cascade they skipped, since the next ingest reads the node as
        # already completed and publishes nothing. Same rule and same reason as
        # the batch door's end-of-sync pass.
        await self._apply_primitive_parity(entity_type, [entity_data], stats.prior_status_by_uid)

        result_payload: dict[str, Any] = {
            "uid": entity_data["uid"],
            "title": entity_data.get("title") or entity_data.get("name"),
            "entity_type": entity_type.value,  # Serialize as string for JSON
            "format": file_format,
            "success": True,
            "nodes_created": stats.nodes_created,
            "nodes_updated": stats.nodes_updated,
            "relationships_created": stats.relationships_created,
            "chunks_generated": chunks_generated,  # Track whether chunking succeeded
        }
        if moc_warnings:
            result_payload["moc_warnings"] = moc_warnings
        if target_warnings:
            result_payload["warnings"] = target_warnings
        return Result.ok(result_payload)

    # ========================================================================
    # BATCH OPERATIONS - Delegate to batch module
    # ========================================================================

    async def ingest_directory(
        self,
        directory: Path,
        pattern: str = "*",
        batch_size: int = 500,
        max_concurrent: int = 20,
        ingestion_mode: Literal["full", "incremental", "smart"] = "full",
        force: bool = False,
        validate_targets: bool = False,
        *,
        user_uid: UserUID | None = None,
        allowlist: SyncAllowlist | None = None,
        unread_files: Sequence[Path] = (),
        unremoved_files: Sequence[Path] = (),
        wall_folders: frozenset[str] | None = None,
    ) -> Result[IngestionStats | IncrementalStats]:
        """
        Ingest all supported files in a directory.

        Args:
            directory: Directory to scan
            pattern: Glob pattern for files (default: "*" for all supported)
            batch_size: Batch size for bulk operations
            max_concurrent: Maximum concurrent file parsing operations
            ingestion_mode: Ingestion strategy:
                - "full": Process all files (default)
                - "incremental": Skip files with unchanged content hash
                - "smart": Skip files with unchanged mtime (fast), verify with hash if changed
            force: Re-process every surviving file regardless of the
                IngestionMetadata hash/mtime match. Force ≠ full: a force run
                keeps tracked-mode semantics — the fail-closed allowlist,
                metadata re-stamping, and deletion reconciliation all stay
                active — so it is the sanctioned re-chunk/migration path.
                A "full"-mode request with force is coerced to "smart".
            validate_targets: If True, validate relationship targets exist before ingestion
            unread_files: Files the vault holds that this sync could not read (the
                ``local_agent`` mirror's failed fetches); deletion reconciliation
                holds its deletions while one of them is new (batch.ingest_directory).
            unremoved_files: Copies the directory still holds of files gone from the
                vault (the ``local_agent`` mirror's failed removals): not ingested, and
                no deletion is held over one.
            wall_folders: The top-level folders the agent's wall opens this sync
                (``local_agent``); a deletion under any other folder is not held.
                ``None`` where no wall was read.

        Returns:
            Result with IngestionStats (full mode) or IncrementalStats (incremental/smart mode)

        Delegates to batch.ingest_directory.

        USER_ENTRY files are routed through ``self.ingest_file`` (per-file
        pipeline) instead of the bulk upsert engine so the OWNS edge, audience
        resolution, and post-persist extraction (EXTRACT_ACTIVITIES) all run.

        The fail-closed folder allowlist is applied to every scan here — the
        single chokepoint every ingestion door traverses — so a vault wall cannot
        be bypassed by any caller. ``allowlist`` selects which wall: the
        descriptor-driven reconciler passes the target vault's own allowlist; a
        direct call (a script, a test) falls back to ``self.sync_allowlist`` (the
        personal vault's wall). Files under the governed vault root are ingested
        only if they sit under an allowed dir.

        When the wall governs ``directory``, a ``full``-mode request is upgraded to
        ``smart``: full mode skips deletion reconciliation, but fail-closed
        retraction of now-walled rows depends on it, so the wall would otherwise
        leak on a full-mode ingest.
        """
        # A directory scan attributes ONE owner and ONE wall (below) to the whole
        # batch, so it is sound only if every file it may collect resolves by-path
        # to the same vault as the directory. Reject a scan that nests a vault
        # resolving to a DIFFERENT kind — an ancestor scan (roots differ) or a
        # personal vault nested inside a content scan (its private files would be
        # stamped with the content owner). Content nested inside a personal root
        # resolves to the same personal descriptor and passes here; compose
        # refuses that layout at boot (``VaultConfig.validate_roots``).
        if self.vault_registry is not None:
            acting_hint = user_uid or self.default_user_uid
            conflicting = self.vault_registry.conflicting_nested_roots(directory, acting_hint)
            if conflicting:
                return Result.fail(
                    Errors.validation(
                        "Directory scan would sweep a nested vault with a different "
                        f"owner (nested vault root(s): {', '.join(str(r) for r in conflicting)}); "
                        "scan a single vault root instead.",
                        field="directory",
                    )
                )

        # Resolve the owner from the vault governing ``directory`` — the same
        # chokepoint ingest_file uses, but applied here because the bulk upsert
        # engine (which handles every USER_OWNED activity type) stamps this owner
        # directly and never passes through ingest_file. Without this, a content-
        # vault Task ingested via the dashboard would be owned by the acting admin
        # instead of the content acts-as account. The single-vault guard above
        # makes this per-directory owner equivalent to per-file resolution.
        # USER_ENTRY files re-resolve per-path in ingest_file (same answer);
        # curriculum drops the owner.
        effective_user_uid = self._resolve_owner(directory, user_uid)
        effective_allowlist = self._resolve_allowlist(directory, allowlist)

        effective_mode = ingestion_mode
        if force and ingestion_mode == "full":
            # Force means "re-process unchanged files", which only has meaning
            # under tracked ingestion — coerce to smart so the tracker, the
            # wall, and deletion reconciliation all stay active (force ≠ full).
            effective_mode = "smart"
        if (
            effective_mode == "full"
            and self.ingestion_backend is not None
            and effective_allowlist is not None
            and effective_allowlist.governs(directory)
        ):
            self.logger.info(
                "Vault wall governs %s — upgrading full → smart ingestion so deletion "
                "reconciliation retracts now-walled entries",
                directory,
            )
            effective_mode = "smart"

        async def _ingest_file_for_batch(path: Path) -> Result[Any]:
            # defer_moc_pass: the batch applies MOC edge passes end-of-sync
            # (after IngestionMetadata rows land) so same-sync targets resolve.
            return await self.ingest_file(path, user_uid=effective_user_uid, defer_moc_pass=True)

        return await ingest_directory(
            directory=directory,
            vault_kind=self._resolve_vault_kind(directory),
            write_backend=self._write_backend,
            bulk_backend=self._bulk_backend,
            ingestion_backend=self.ingestion_backend,
            pattern=pattern,
            batch_size=batch_size,
            max_concurrent=max_concurrent,
            default_user_uid=effective_user_uid,
            max_file_size_bytes=self.max_file_size_bytes,
            ingestion_mode=effective_mode,
            force=force,
            validate_targets=validate_targets,
            ingest_file_fn=_ingest_file_for_batch,
            allowlist=effective_allowlist,
            owner_is_authoritative=self._owner_is_authoritative,
            post_persist_fn=self._ingest_post_persist,
            moc_pass_fn=self._apply_moc_links,
            status_transition_fn=self._apply_primitive_parity,
            goal_contributions_fn=functools.partial(
                self._announce_goals_of_sync, effective_user_uid
            ),
            goal_habits_fn=functools.partial(
                self._announce_habit_goals_of_sync, effective_user_uid
            ),
            links_created_fn=self._credit_created_knowledge,
            unread_files=unread_files,
            unremoved_files=unremoved_files,
            wall_folders=wall_folders,
        )

    async def _announce_goals_of_sync(self, user_uid: UserUID, goal_uids: tuple[str, ...]) -> None:
        """The directory door's ``goal_contributions_fn``: announce the goals a sync touched."""
        await self._announce_goal_contributions(user_uid, goal_uids=goal_uids)

    async def _announce_habit_goals_of_sync(
        self, user_uid: UserUID, goal_uids: tuple[str, ...]
    ) -> None:
        """The directory door's ``goal_habits_fn``: announce the goals whose habits a sync
        touched."""
        await self._announce_goal_habits(user_uid, goal_uids=goal_uids)

    # ========================================================================
    # VALIDATION - Delegate to validator module
    # ========================================================================

    async def parse_verdicts(
        self, files: Sequence[Path], *, root: Path, user_uid: UserUID | None
    ) -> Result[ParseVerdicts]:
        """What a directory sync's parse stage would say of each file, by path.

        Runs the stage ``ingest_directory`` runs before any write (parse, detect,
        prepare, validate) — and for a UserEntry the entry request its door
        builds (``_user_entry_verdict``) — with the owner, vault kind and size
        cap that door resolves for ``root``. Nothing is written. A refused file maps to its
        ``IngestionError`` dict, whose ``stage`` says whether the file's content
        or the system caused it. An accepted file maps to the identity its
        ingest writes to its tracker row, when the file names it by itself: the
        prepared uid (authored, or derived from the file), an Edge file's
        ``edge_identity``, a UserEntry's authored or periodic uid
        (``own_entry_uid``, over the frontmatter its own door reads). A personal
        vault's uid-less files are parsed under the identity their tracker row
        holds, as the sync parses them (``read_tracked_identities``).
        """
        owner = self._resolve_owner(root, user_uid)
        vault_kind = self._resolve_vault_kind(root)
        # A personal vault's uid-less files take the identity their tracker row
        # holds, read as the sync reads it — so a changed file is parsed under the
        # uid its ingest keeps, a new one under the uid derived from its path.
        identities: dict[str, TrackedIdentity] | None = None
        held_uids: frozenset[str] = frozenset()
        if vault_kind is VaultKind.PERSONAL:
            identities = {}
            if self.ingestion_backend is not None:
                tracker = IngestionTracker(self.ingestion_backend)
                identities_result = await read_tracked_identities(
                    tracker, self._write_backend, files
                )
                if identities_result.is_error:
                    return Result.fail(identities_result)
                identities = identities_result.value
                held_result = await read_uids_held_elsewhere(tracker, files, owner, identities)
                if held_result.is_error:
                    return Result.fail(held_result)
                held_uids = held_result.value
        semaphore = asyncio.Semaphore(DEFAULT_MAX_CONCURRENT_PARSING)
        parsed = await asyncio.gather(
            *(
                parse_file_for_batch(
                    file_path,
                    semaphore,
                    owner,
                    self.max_file_size_bytes,
                    owner_is_authoritative=self._owner_is_authoritative,
                    vault_kind=vault_kind,
                    identities=identities,
                    held_uids=held_uids,
                )
                for file_path in files
            )
        )
        verdicts = ParseVerdicts()
        for file_path, (entity_type, data, error) in zip(files, parsed, strict=True):
            identity: str | None = None
            if error is None and entity_type is EntityType.USER_ENTRY:
                error, identity, written = self._user_entry_verdict(file_path, owner)
                if not written:
                    verdicts.unwritten.add(file_path)
            elif error is None:
                identity = self._claimed_identity(data or {})
            if error is not None:
                verdicts.refusals[file_path] = error
                verdicts.unwritten.add(file_path)
                continue
            if identity is not None:
                verdicts.identities[file_path] = identity
        return Result.ok(verdicts)

    def _read_file(
        self, file_path: Path
    ) -> Result[tuple[dict[str, Any], str | None]]:  # boundary: parsed YAML data
        """A file's data and markdown body, parsed by its format (a YAML file has no body)."""
        if detect_format(file_path) == "markdown":
            parsed = parse_markdown(file_path, self.max_file_size_bytes)
            if parsed.is_error:
                return Result.fail(parsed)
            data, body = parsed.value
            return Result.ok((data, body))
        yaml_result = parse_yaml(file_path, self.max_file_size_bytes)
        if yaml_result.is_error:
            return Result.fail(yaml_result)
        return Result.ok((yaml_result.value, None))

    def _claimed_identity(
        self,
        data: dict[str, Any],  # boundary: prepared entity / edge data
    ) -> str | None:
        """The identity a parsed entity or Edge file's ingest writes to its tracker row."""
        if data.get("_is_edge"):
            rel_type = RelationshipName.from_string(str(data["relationship"]))
            if rel_type is None:
                return None  # the edge ingest refuses an unknown relationship
            return edge_identity(str(data["from_uid"]), str(rel_type), str(data["to_uid"]))
        uid = data.get("uid")
        return None if uid is None else str(uid)

    def _user_entry_verdict(
        self, file_path: Path, owner: UserUID
    ) -> tuple[dict[str, Any] | None, str | None, bool]:  # boundary: IngestionError.to_dict row
        """(refusal, identity, written) the sync's UserEntry door gives a parsed note.

        That door reads the file's own data (``ingest_file``) and builds the
        entry request from it (``build_user_entry_request``) — checks the batch
        parse stage does not run. A request it refuses for the file's own
        content is a refusal, as the sync reports it
        (``classify_user_entry_failure``); one it refuses for any other reason
        is a sync error, not a refusal. Either way the note writes no tracker
        row (``written`` is false) and claims nothing. An accepted note claims
        its authored or periodic uid (``own_entry_uid``) — none when the sync
        mints it.
        """
        read_result = self._read_file(file_path)
        if read_result.is_error or not isinstance(read_result.value[0], dict):
            return None, None, False
        data, body = read_result.value
        try:
            request = build_user_entry_request(data, file_path, owner, body)
        except DATA_CONVERSION_EXCEPTIONS:
            # The request model refused a value (a title over its cap, say): the
            # sync's door raises too, and its error handling makes it a sync error.
            return None, None, False
        if request.is_error:
            failure = request.expect_error()
            stage, error_type = classify_user_entry_failure(failure)
            if stage != "validation":
                return None, None, False
            refusal = IngestionError(
                file=str(file_path),
                error=failure.display_message,
                stage=stage,
                error_type=error_type,
                entity_type=EntityType.USER_ENTRY.value,
            )
            return refusal.to_dict(), None, False
        return None, own_entry_uid(data, owner), True

    async def validate_file(self, file_path: Path) -> Result[ValidationResult]:
        """
        Validate a file without persisting to Neo4j (dry-run mode).

        Delegates to validator.validate_file.
        """
        return await validate_file(
            file_path=file_path,
            default_user_uid=self.default_user_uid,
            max_file_size_bytes=self.max_file_size_bytes,
        )

    async def validate_directory(
        self,
        directory: Path,
        pattern: str = "*",
        max_concurrent: int = 20,
    ) -> Result[DirectoryValidationResult]:
        """
        Validate all files in a directory without persisting (dry-run mode).

        Delegates to validator.validate_directory.
        """
        return await validate_directory(
            directory=directory,
            pattern=pattern,
            max_concurrent=max_concurrent,
            default_user_uid=self.default_user_uid,
            max_file_size_bytes=self.max_file_size_bytes,
        )
