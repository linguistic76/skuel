# skuel-lint: disable-file=SKUEL005 -- batch pipeline reports per-file errors as dicts aggregated into the batch report (deliberate carrier shape); orchestrator-level failures raise
"""
Ingestion Batch Operations - Concurrent File Processing
========================================================

Handles concurrent file parsing and batch ingestion operations.
Contains thread-pool workers and async semaphore-controlled processing.

Key Features:
- Incremental ingestion support via IngestionTracker (skip unchanged files)
- Parallel file parsing with configurable concurrency
- Progress callback for large operations
- Relationship target validation before ingestion

Extracted from unified_ingestion_service.py for separation of concerns.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from core.ingestion.ingestion_types import RelationshipConfig
from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.type_hints import UserUID
from core.services.vault.vault_descriptor import VaultKind
from core.utils.exception_types import (
    DATA_CONVERSION_EXCEPTIONS,
    FILE_IO_EXCEPTIONS,
    NEO4J_EXCEPTIONS,
)
from core.utils.logging import get_logger
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, Result

from .authored_edges import (
    already_named_targets,
    authored_edge_fingerprint,
    goals_losing_contributions,
    goals_losing_habits,
    parse_authored_edge,
    retracted_edges,
)
from .config import (
    DEFAULT_MAX_CONCURRENT_PARSING,
    DEFAULT_MAX_FILE_SIZE_BYTES,
    ENTITY_CONFIGS,
    SyncAllowlist,
    collect_files,
    collect_files_detailed,
    ingested_model_class,
)
from .detector import detect_entity_type, detect_format, is_edge_type
from .exercise_teacher import refuse_unqualified_teachers
from .ingestion_tracker import IngestionTracker, edge_identity
from .moc_links import frontmatter_organizes_targets
from .parser import parse_markdown, parse_yaml
from .preparer import prepare_edge_data, prepare_entity_data
from .types import (
    ChunkSource,
    IncrementalStats,
    IngestionError,
    IngestionStats,
)
from .validator import (
    validate_edge_data,
    validate_entity_data,
    validate_relationship_targets,
    validate_required_fields,
    validate_uid_format,
)
from .vault_policy import (
    MINTED_IDENTITY_TYPES,
    TrackedIdentity,
    admit_frontmatter_targets,
    missing_target_warning,
    personal_file_uid,
    read_tracked_identities,
    read_uids_held_elsewhere,
    uid_in_use_reason,
    unstorable_value_reason,
    vault_refusal,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from core.ports.ingestion_protocols import BulkUpsertOperations, IngestionWriteOperations

logger = get_logger("skuel.services.ingestion.batch")

#: The warning a person reads when the move pre-pass fails (the cause is logged).
MOVE_PASS_FAILED = (
    "Move detection failed; renamed files may be treated as delete + create this sync"
)


# USER_ENTRY frontmatter fields whose validation failures are the FILE'S OWN
# CONTENT — the ``user_entry_ingestion`` parsers tag each with the field they
# validated. Validation failures on anything else are pipeline/state faults
# the owner must see as sync errors, NOT ignorable content: a feedback
# request that reaches no teacher (``feedback_target``) is a state-of-the-world
# failure (Codex #788).
_USER_ENTRY_CONTENT_FIELDS: frozenset[str] = frozenset(
    {"pipeline", "status", "je_use", "private", "audience", "metadata", "uid"}
)


def classify_user_entry_failure(error: ErrorContext) -> tuple[str, str]:
    """(stage, error_type) for a failed per-file USER_ENTRY ingest.

    Content faults (a frontmatter field the file's author controls failed
    validation) get the ``validation`` content stage so the vault sync
    report classifies them as ignored-with-reason; everything else —
    forbidden, database, and validation failures that encode pipeline state
    (no reachable reviewer) — stays a ``user_entry_pipeline`` error.
    """
    is_content_fault = (
        error.category == ErrorCategory.VALIDATION
        and str(error.details.get("field", "")) in _USER_ENTRY_CONTENT_FIELDS
    )
    if is_content_fault:
        return ("validation", "validation")
    return ("user_entry_pipeline", "service")


def classify_group_failure(error: ErrorContext) -> tuple[str, str]:
    """(stage, error_type) for a failed per-file GROUP ingest.

    A content fault (the file's own frontmatter failed validation) takes the
    ``validation`` content stage so the report files it under
    ignored-with-reason. A refused owner — no ``:User`` node for the file's
    ``owner_uid``, a DATABASE-category failure by the rule door 2 follows
    (ADR-086 § 1) — and every other failure stay an error the vault owner
    must see.
    """
    if error.category == ErrorCategory.VALIDATION:
        return ("validation", "validation")
    if error.category == ErrorCategory.DATABASE:
        return ("group_ownership", "database")
    return ("group_ownership", "service")


def create_error(
    file_path: Path,
    error: str,
    stage: str,
    error_type: str = "unknown",
    entity_type: str | None = None,
    line_number: int | None = None,
    column: int | None = None,
    field: str | None = None,
    suggestion: str | None = None,
) -> IngestionError:
    """
    Create a rich IngestionError with full context.

    Args:
        file_path: Path to the file that caused the error
        error: Error message
        stage: Processing stage (format_detection, parsing, type_detection, etc.)
        error_type: Error category (validation, parse, format, system, exception)
        entity_type: Entity type if detected
        line_number: Line number if available
        column: Column number if available
        field: Field name for validation errors
        suggestion: Helpful hint for fixing

    Returns:
        IngestionError with full context
    """
    return IngestionError(
        file=str(file_path),
        error=error,
        stage=stage,
        error_type=error_type,
        entity_type=entity_type,
        line_number=line_number,
        column=column,
        field=field,
        suggestion=suggestion,
    )


def parse_file_sync(
    file_path: Path,
    default_user_uid: UserUID,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
    *,
    owner_is_authoritative: bool = False,
    vault_kind: VaultKind | None = None,
    identities: Mapping[str, TrackedIdentity] | None = None,
    held_uids: frozenset[str] = frozenset(),
) -> tuple[EntityType | NonEntityDomain, dict[str, Any], None] | tuple[None, None, dict[str, Any]]:
    """
    Synchronous file parsing for use in thread pool.

    Handles format detection, parsing, validation, and data preparation.
    Returns rich error context via IngestionError on failure.

    Intentional seam vs. ``UnifiedIngestionService.ingest_file``: both run the
    same parse → validate → prepare pipeline (identical contract, one preparer);
    the remaining divergence is the error channel only — this path reports
    per-file ``IngestionError`` dicts the batch aggregates (and runs inside a
    thread pool), where ``ingest_file`` returns ``Result``.

    Args:
        file_path: Path to file to parse
        default_user_uid: Default user UID for multi-tenant entities
        max_file_size_bytes: Maximum file size
        vault_kind: The kind of vault the file lives in — each vault refuses
            what it may not hold (``vault_policy.vault_refusal``) as a content
            fault. ``None`` refuses nothing by kind.
        identities: The tracker's identity per canonical path, when the vault
            gives its uid-less files their own identity (a personal vault; empty
            when no tracker is wired). ``None`` derives ``{prefix}.{file stem}``.
        held_uids: The derived uids another path's row holds, which a file with
            no row skips (``vault_policy.read_uids_held_elsewhere``).

    Returns:
        Tuple of (entity_type, entity_data, None) on success
        or (None, None, IngestionError.to_dict()) on failure
    """
    entity_type_str: str | None = None

    try:
        # Stage 1: Format detection
        file_format = detect_format(file_path)

        # Stage 2: Parsing. The parsers catch file-IO exceptions internally
        # and return them as SYSTEM-category Results — those are read/stat
        # failures, not the file's content, and must keep a system stage
        # (``file_io``) so the sync report never files an unreadable file
        # under ignored (Codex #788). Only VALIDATION-category failures
        # (broken YAML, oversized file) are the ``parsing`` content stage.
        if file_format == "markdown":
            parse_result = parse_markdown(file_path, max_file_size_bytes)
            if parse_result.is_error:
                err = parse_result.expect_error()
                if err.category != ErrorCategory.VALIDATION:
                    error = create_error(
                        file_path=file_path,
                        error=err.display_message,
                        stage="file_io",
                        error_type="system",
                        suggestion="Check file permissions and encoding (UTF-8).",
                    )
                    return (None, None, error.to_dict())
                error = create_error(
                    file_path=file_path,
                    error=err.display_message,
                    stage="parsing",
                    error_type="parse",
                    suggestion="Check YAML frontmatter syntax between --- markers.",
                )
                return (None, None, error.to_dict())
            data, body = parse_result.value
        else:
            yaml_result = parse_yaml(file_path, max_file_size_bytes)
            if yaml_result.is_error:
                err = yaml_result.expect_error()
                if err.category != ErrorCategory.VALIDATION:
                    error = create_error(
                        file_path=file_path,
                        error=err.display_message,
                        stage="file_io",
                        error_type="system",
                        suggestion="Check file permissions and encoding (UTF-8).",
                    )
                    return (None, None, error.to_dict())
                # Line number is now embedded in the error message
                # Extract it for structured error if present
                line_num = None
                col = None
                msg = err.message or ""
                if "at line " in msg:
                    line_match = re.search(r"at line (\d+)", msg)
                    if line_match:
                        line_num = int(line_match.group(1))
                    col_match = re.search(r"column (\d+)", msg)
                    if col_match:
                        col = int(col_match.group(1))
                error = create_error(
                    file_path=file_path,
                    error=err.display_message,
                    stage="parsing",
                    error_type="parse",
                    line_number=line_num,
                    column=col,
                    suggestion="Check YAML syntax: proper indentation, colons, and quotes.",
                )
                return (None, None, error.to_dict())
            data = yaml_result.value
            body = None

        # Stage 3a: Check for edge type (edges are NOT entities)
        if is_edge_type(data):
            refusal = vault_refusal(vault_kind, None, data)
            if refusal is not None:
                error = create_error(
                    file_path=file_path,
                    error=refusal,
                    stage="validation",
                    error_type="validation",
                    entity_type="edge",
                )
                return (None, None, error.to_dict())
            validation = validate_edge_data(data)
            if validation.is_error:
                err = validation.expect_error()
                error = create_error(
                    file_path=file_path,
                    error=err.display_message,
                    stage="validation",
                    error_type="validation",
                    entity_type="edge",
                    suggestion="Check edge YAML: requires 'from', 'to', 'relationship' fields.",
                )
                return (None, None, error.to_dict())
            edge_data = prepare_edge_data(data, file_path)
            # Return with sentinel: entity_type=None but entity_data has "_edge" marker
            edge_data["_is_edge"] = True
            # Use a cast-compatible return: (None, edge_data, None) won't match
            # the entity_type check downstream, so we use a special convention:
            # Return (None, edge_data, None) — the caller checks _is_edge
            return (None, edge_data, None)  # type: ignore[return-value]

        # Stage 3b: Entity type detection
        try:
            entity_type = detect_entity_type(data, file_path)
            entity_type_str = entity_type.value
        except ValueError as e:
            error = create_error(
                file_path=file_path,
                error=str(e),
                stage="type_detection",
                error_type="validation",
                suggestion="Add 'type: <entity_type>' field (e.g., type: ku, type: task).",
            )
            return (None, None, error.to_dict())

        # Stage 3c: what this vault may hold (ADR-070 Decision 11) — before any uid or field
        # check, so a refused file is reported for what it is.
        refusal = vault_refusal(vault_kind, entity_type, data)
        if refusal is not None:
            error = create_error(
                file_path=file_path,
                error=refusal,
                stage="validation",
                error_type="validation",
                entity_type=entity_type_str,
                field="type",
            )
            return (None, None, error.to_dict())

        # Stage 4: Pre-preparation validation (same contract as the single-file
        # door — ingest_file validates the uid grammar then required fields, for
        # every type, ``user_entry`` included).
        uid_result = validate_uid_format(entity_type, data, file_path)
        if uid_result.is_error:
            err = uid_result.expect_error()
            error = create_error(
                file_path=file_path,
                error=err.display_message,
                stage="validation",
                error_type="validation",
                entity_type=entity_type_str,
                field="uid",
                suggestion=f"Use a {entity_type_str} uid in the uid grammar (see error).",
            )
            return (None, None, error.to_dict())

        validation_result = validate_required_fields(entity_type, data, file_path)
        if validation_result.is_error:
            err = validation_result.expect_error()
            error = create_error(
                file_path=file_path,
                error=err.display_message,
                stage="validation",
                error_type="validation",
                entity_type=entity_type_str,
                field=getattr(err, "field", None),
                suggestion=f"Add the missing required fields for {entity_type_str} entity.",
            )
            return (None, None, error.to_dict())

        # Stage 5: Data preparation
        file_uid = (
            personal_file_uid(
                entity_type,
                file_path,
                default_user_uid,
                identities.get(str(file_path.resolve())),
                held_elsewhere=held_uids,
            )
            if identities is not None
            and isinstance(entity_type, EntityType)
            and entity_type in MINTED_IDENTITY_TYPES
            and "uid" not in data
            else None
        )
        try:
            entity_data = prepare_entity_data(
                entity_type,
                data,
                body,
                file_path,
                default_user_uid,
                owner_is_authoritative=owner_is_authoritative,
                file_uid=file_uid,
            )
        except DATA_CONVERSION_EXCEPTIONS as e:
            error = create_error(
                file_path=file_path,
                error=f"Failed to prepare entity data: {e}",
                stage="preparation",
                error_type="system",
                entity_type=entity_type_str,
                suggestion="Check field values and data types match expected format.",
            )
            return (None, None, error.to_dict())

        # Stage 6: Post-preparation validation
        validation_result = validate_entity_data(entity_type, entity_data, file_path)
        if validation_result.is_error:
            err = validation_result.expect_error()
            error = create_error(
                file_path=file_path,
                error=err.display_message,
                stage="validation",
                error_type="validation",
                entity_type=entity_type_str,
                field=getattr(err, "field", None),
                suggestion="Fix the reported field values in the file (see error).",
            )
            return (None, None, error.to_dict())

        return (entity_type, entity_data, None)

    except ValueError as e:
        error = create_error(
            file_path=file_path,
            error=str(e),
            stage="format_detection",
            error_type="format",
            entity_type=entity_type_str,
            suggestion="Use .md, .yaml, or .yml file extension.",
        )
        return (None, None, error.to_dict())
    except FILE_IO_EXCEPTIONS as e:
        error = create_error(
            file_path=file_path,
            error=str(e),
            stage="file_io",
            error_type="system",
            entity_type=entity_type_str,
            suggestion="Check file permissions and encoding (UTF-8).",
        )
        return (None, None, error.to_dict())
    except Exception as e:  # safety-net: catch unexpected errors
        error = create_error(
            file_path=file_path,
            error=str(e),
            stage="unknown",
            error_type="exception",
            entity_type=entity_type_str,
            suggestion="Unexpected error. Check file permissions and encoding (UTF-8).",
        )
        return (None, None, error.to_dict())


async def parse_file_for_batch(
    file_path: Path,
    semaphore: asyncio.Semaphore,
    default_user_uid: UserUID,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
    *,
    owner_is_authoritative: bool = False,
    vault_kind: VaultKind | None = None,
    identities: Mapping[str, TrackedIdentity] | None = None,
    held_uids: frozenset[str] = frozenset(),
) -> tuple[EntityType | NonEntityDomain, dict[str, Any], None] | tuple[None, None, dict[str, Any]]:
    """
    Parse and validate a single file for batch ingestion.

    Runs file I/O in thread pool for non-blocking operation.
    Returns either (entity_type, entity_data, None) on success,
    or (None, None, error_dict) on failure.

    Args:
        file_path: Path to file to parse
        semaphore: Concurrency limiter
        default_user_uid: Default user UID
        max_file_size_bytes: Maximum file size

    Returns:
        Tuple of (entity_type, entity_data, None) or (None, None, IngestionError.to_dict())
    """
    async with semaphore:
        try:
            # Run synchronous file parsing in thread pool
            return await asyncio.to_thread(
                parse_file_sync,
                file_path,
                default_user_uid,
                max_file_size_bytes,
                owner_is_authoritative=owner_is_authoritative,
                vault_kind=vault_kind,
                identities=identities,
                held_uids=held_uids,
            )
        except (OSError, RuntimeError) as e:
            error = create_error(
                file_path=file_path,
                error=str(e),
                stage="thread_dispatch",
                error_type="system",
                suggestion="Thread pool or file system error. Check file format and encoding.",
            )
            return (None, None, error.to_dict())
        except Exception as e:  # safety-net: catch unexpected errors
            error = create_error(
                file_path=file_path,
                error=str(e),
                stage="thread_dispatch",
                error_type="exception",
                suggestion="This is an unexpected error. Check the file format and encoding.",
            )
            return (None, None, error.to_dict())


@dataclass(frozen=True)
class _EdgeBatchOutcome:
    """What one edge-file batch did — the write half of the sync's edge report.

    ``created``/``updated`` are counted from the upsert's own signal rather than
    summed into one "written" total: a vault author needs to know whether a new
    Edge YAML established a relationship or refreshed one that already existed.
    Each entry in ``successes`` carries {source_file, from_uid, to_uid, rel_type}
    so the caller can record IngestionMetadata for the edge file — which is what
    makes edge-file deletion propagate (and unchanged edge files skip).
    """

    created: int = 0
    updated: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    successes: list[dict[str, str]] = field(default_factory=list)

    @property
    def written(self) -> int:
        """Edges the batch wrote, created and refreshed alike."""
        return self.created + self.updated


async def _ingest_edge_batch(
    write_backend: IngestionWriteOperations,
    edge_files: list[dict[str, Any]],
) -> _EdgeBatchOutcome:
    """
    Ingest a batch of prepared edge data into Neo4j.

    The write is an upsert, so re-ingesting an edge refreshes its properties
    instead of adding a second one; ``ingest_edge`` reports which of the two
    happened via MERGE's own ``created`` flag (#890) and the counts keep them
    apart.

    Args:
        write_backend: Ingestion write backend (edge Cypher lives below the
            boundary, ADR-044)
        edge_files: List of prepared edge dicts (from prepare_edge_data)

    Returns:
        An :class:`_EdgeBatchOutcome` carrying the create/update split, the
        per-edge errors, and the successes the caller tracks metadata for.
    """
    edges_created = 0
    edges_updated = 0
    errors: list[dict[str, str]] = []
    successes: list[dict[str, str]] = []

    for edge_data in edge_files:
        from_uid = edge_data["from_uid"]
        to_uid = edge_data["to_uid"]
        props = edge_data["properties"]

        # Convert the validated-but-stringly-typed dict value into a typed
        # RelationshipName at the boundary; the enum (not caller discipline) is what
        # makes the rel-type interpolation in IngestionWriteBackend injection-safe.
        rel_type = RelationshipName.from_string(edge_data["relationship"])
        if rel_type is None:
            errors.append(
                IngestionError(
                    file=props.get("source_file", "<edge>"),
                    error=f"Unknown relationship type: {edge_data['relationship']!r}",
                    stage="edge_ingestion",
                    error_type="validation",
                ).to_dict()
            )
            continue

        try:
            # Cypher lives in IngestionWriteBackend below the boundary (ADR-044).
            records = await write_backend.ingest_edge(from_uid, to_uid, rel_type, props)
            if records:
                # MERGE's own ON CREATE / ON MATCH flag — not inferred from the
                # data the write just stamped (the bug #890 fixed).
                if records[0]["created"]:
                    edges_created += 1
                else:
                    edges_updated += 1
                successes.append(
                    {
                        "source_file": props.get("source_file", ""),
                        "from_uid": from_uid,
                        "to_uid": to_uid,
                        "rel_type": str(rel_type),
                    }
                )
            else:
                edge_error = IngestionError(
                    file=props.get("source_file", "<edge>"),
                    error=f"Entity not found: from={from_uid} or to={to_uid}",
                    stage="edge_ingestion",
                    error_type="not_found",
                )
                errors.append(edge_error.to_dict())
        except (*NEO4J_EXCEPTIONS, ValueError, TypeError, OverflowError) as e:
            # The last three are the driver's own, for a property it does not send: a set,
            # a mapping whose key is no text, a whole number of more than 64 bits.
            edge_error = IngestionError(
                file=props.get("source_file", "<edge>"),
                error=str(e),
                stage="edge_ingestion",
                error_type="database",
            )
            errors.append(edge_error.to_dict())

    return _EdgeBatchOutcome(
        created=edges_created, updated=edges_updated, errors=errors, successes=successes
    )


def _reconcile_failure(failure: str) -> dict[str, str]:
    """A deletion reconciliation that stopped part-way, as a sync error."""
    return {
        "message": f"Deletion reconciliation failed: {failure}",
        "operation": "reconcile_deletions",
    }


async def _announce_goals(
    goals_fn: Callable[[tuple[str, ...]], Awaitable[None]] | None,
    goal_uids: Iterable[str],
) -> None:
    """Hand ``goals_fn`` (``goal_contributions_fn`` or ``goal_habits_fn``) the goals a sync
    changed that input of, if any."""
    goals = tuple(sorted(set(goal_uids)))
    if goals_fn is not None and goals:
        await goals_fn(goals)


async def _without_older_copies(
    tracker: IngestionTracker,
    files: list[Path],
    unread_files: Sequence[Path],
    unremoved_files: Sequence[Path],
) -> list[Path]:
    """``files`` without the older copies of notes SKUEL may have written into since.

    The copy of a file this sync could not read does not hold the lines SKUEL has
    written into the file since, so a pending row or ``force`` would read it as an edit
    that undoes them. One with no tracker row was never stored, so SKUEL has written
    nothing into it, and it is read as any new file is. A copy of a file gone from the
    vault (``unremoved_files``) says nothing any more and is always left out. A lookup
    that fails leaves out every copy.
    """
    rows = await tracker.get_ingestion_metadata(list(unread_files))
    older = {path.resolve() for path in unremoved_files}
    older.update(
        path.resolve()
        for path in unread_files
        if rows.is_error or str(path.resolve()) in rows.value
    )
    return [path for path in files if path.resolve() not in older]


async def ingest_directory(
    directory: Path,
    default_user_uid: UserUID,
    write_backend: IngestionWriteOperations | None = None,  # edges, existence checks (ADR-044)
    bulk_backend: BulkUpsertOperations | None = None,  # node upsert + constraints (ADR-044)
    ingestion_backend: Any = None,  # IngestionBackend for ingestion tracking
    pattern: str = "*",
    batch_size: int = 500,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT_PARSING,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
    ingestion_mode: Literal["full", "incremental", "smart"] = "full",
    force: bool = False,
    validate_targets: bool = False,
    ingest_file_fn: Callable[[Path], Awaitable[Result[Any]]] | None = None,
    allowlist: SyncAllowlist | None = None,
    owner_is_authoritative: bool = False,
    post_persist_fn: Callable[
        [EntityType | NonEntityDomain, list[dict[str, Any]], dict[str, ChunkSource]],
        Awaitable[None],
    ]
    | None = None,
    moc_pass_fn: Callable[[str, list[str], Path, list[str]], Awaitable[list[str]]] | None = None,
    status_transition_fn: Callable[
        [EntityType | NonEntityDomain, list[dict[str, Any]], Mapping[str, str | None]],
        Awaitable[None],
    ]
    | None = None,
    goal_contributions_fn: Callable[[tuple[str, ...]], Awaitable[None]] | None = None,
    goal_habits_fn: Callable[[tuple[str, ...]], Awaitable[None]] | None = None,
    links_created_fn: Callable[
        [
            EntityType | NonEntityDomain,
            # boundary: prepared frontmatter dicts — keys vary by entity type and file
            list[dict[str, Any]],
            Mapping[str, Mapping[str, tuple[str, ...]]],
        ],
        Awaitable[None],
    ]
    | None = None,
    vault_kind: VaultKind | None = None,
    unread_files: Sequence[Path] = (),
    unremoved_files: Sequence[Path] = (),
    wall_folders: frozenset[str] | None = None,
) -> Result[IngestionStats | IncrementalStats]:
    """
    Ingest all supported files in a directory.

    Processes both MD and YAML files in PARALLEL, batching by entity type
    for efficient bulk operations.

    Args:
        directory: Directory to scan
        default_user_uid: Default user UID
        write_backend: Ingestion write backend — edges + existence checks (required
            for edge ingestion). Cypher lives below the hexagonal boundary
            (ADR-044).
        bulk_backend: Bulk upsert backend — node upsert + constraints (required
            whenever the scan finds an entity to persist).
        ingestion_backend: IngestionBackend for incremental tracking (optional)
        pattern: Glob pattern for files (default: "*" for all supported)
        batch_size: Batch size for bulk operations
        max_concurrent: Maximum concurrent file parsing operations (default: 20)
        max_file_size_bytes: Maximum file size
        ingestion_mode: Ingestion strategy:
            - "full": Process all files (default, backward compatible)
            - "incremental": Skip files with unchanged content hash
            - "smart": Skip files with unchanged mtime (fast), verify with hash if changed
        force: Re-process every surviving file regardless of hash/mtime while
            KEEPING tracked-mode semantics — metadata rows are re-stamped and
            deletion reconciliation still runs. This is force ≠ full: full mode
            skips reconciliation (and would leak the vault wall), force does
            not. Requires a tracked mode (incremental/smart); a full-mode force
            is rejected because "re-process unchanged" only has meaning under
            tracking.
        validate_targets: If True, validate relationship targets exist before ingestion
        ingest_file_fn: Optional per-file ingest callback for entity types that
            require a service pipeline (e.g. ``EntityType.USER_ENTRY``). When
            supplied, USER_ENTRY files bypass the bulk upsert engine and are
            routed through this callback instead — ensuring the OWNS edge,
            audience resolution, and post-persist pipeline (EXTRACT_ACTIVITIES)
            all run. Callback signature: ``async (path) -> Result[Any]``.
        allowlist: Optional fail-closed folder allowlist (SyncAllowlist). When
            set, files under its governed vault root are ingested only if they
            also sit under an allowed dir; files outside the root are unaffected.
            Applied in ``collect_files`` so every caller inherits the same wall.
        post_persist_fn: Optional per-type-batch callback invoked AFTER a
            successful bulk upsert with the persisted entity dicts plus the
            ``chunks_body_content`` (PathStep, Ku) content the engine popped
            pre-upsert (keyed by uid; empty for every other type) — the batch
            door's half of the shared post-persist step (ADR-074:
            ``UnifiedIngestionService._ingest_post_persist``, embedding
            publishes + body chunking). Never called for failed batches.
            Neither step reads graph edges, which is why
            this one runs inside phase 1 and ``status_transition_fn`` does not.
        moc_pass_fn: Optional MOC edge-pass callback
            (``UnifiedIngestionService._apply_moc_links``). Files with
            ``moc: true`` have their body-link suffixes collected during the
            per-type loops and applied END of sync — after IngestionMetadata
            rows are stamped and deletion reconciliation ran — so link targets
            ingested in the SAME sync resolve. Signature:
            ``async (entity_uid, link_suffixes, file_path,
            protected_target_uids) -> warnings``;
            returned warnings merge into the sync stats (content-vault
            posture; personal vaults return none).
        status_transition_fn: Optional per-type-batch callback for the rules the
            domain primitives would have applied to a batch the upsert bypassed
            (``UnifiedIngestionService._apply_primitive_parity``: the Task
            keep-a-day rule over the batch, then the ADR-087 status contract —
            the completion event a file's status change earns, and the
            stamp-clear it owes), invoked with the persisted entity dicts and
            the prior status the upsert read under each node's write-lock.
            Signature: ``async (entity_type, entities, prior_status_by_uid)``.
            Deliberately NOT part of ``post_persist_fn``: a completion event is
            consumed SYNCHRONOUSLY by subscribers that traverse the entity's
            edges — ``PsPracticeService.handle_event_completed`` follows
            ``APPLIES_KNOWLEDGE``, which is exactly what the Task and Event
            relationship configs author — and phase 1 has written none of them
            yet, so this runs at end-of-sync, after every edge this run writes.
            Never called for failed batches.
        goal_contributions_fn: Optional end-of-sync callback with the goals this
            sync took a contribution from or gave one to through a path that leaves
            the contributor unable to name them: a dropped
            ``connections.contributes_to_goal`` target, a deleted task or event file,
            a written or deleted ``CONTRIBUTES_TO_GOAL`` Edge YAML. The contributors a
            sync re-ingests are announced by ``status_transition_fn``.
        goal_habits_fn: Optional end-of-sync callback, the habit twin of
            ``goal_contributions_fn``: the goals this sync took a supporting habit from
            or gave one to through a path the habit cannot name afterwards — a dropped
            ``connections.supports_goal`` / ``connections.supporting_habits`` target, a
            deleted habit file, a written or deleted ``SUPPORTS_GOAL`` Edge YAML. The
            habits and goals a sync re-ingests are announced by ``status_transition_fn``.
        links_created_fn: Optional callback after each type batch's relationship
            pass, with the persisted entity dicts and the frontmatter links that pass
            CREATED (``IngestionResult.created_targets``: uid → field → targets no
            edge of the field's type joined before). Signature:
            ``async (entity_type, entities, created_targets)``. An unchanged
            re-ingest creates none; called only when the pass created some.
        vault_kind: The kind of vault ``directory`` is (the facade resolves it
            from the registry; ``None`` when none governs it). A PERSONAL vault
            refuses the files it may not hold, gives each uid-less Activity or
            life-path file its own identity through the tracker, and admits a
            file's frontmatter targets only when they are its owner's
            (``default_user_uid``) or nobody's — see ``vault_policy``.
        unread_files: Files the vault holds that this sync could not read — on
            the ``local_agent`` transport, the listed files the mirror could not
            fetch. The older copy ``directory`` may hold of a stored one is not
            ingested (``_without_older_copies``). With every file this sync
            processed, they are the ``new_files`` deletion reconciliation holds its
            deletions over while one of them holds no tracker row (the
            unstored-file hold).
        unremoved_files: Copies ``directory`` still holds of files gone from the
            vault — on the ``local_agent`` transport, those the mirror could not
            remove. None is ingested, and no deletion is held over one.
        wall_folders: The top-level folders the agent's wall opens this sync, on
            the ``local_agent`` transport. The unstored-file hold keeps no
            deletion under another folder: that file was walled, not renamed.
            ``None`` where no wall was read.

    Returns:
        Result with IngestionStats (full mode) or IncrementalStats (incremental/smart mode)
    """
    start_time = datetime.now()

    if not directory.exists():
        return Result.fail(Errors.not_found("Directory", directory))

    # Validate ingestion_backend is provided for incremental modes
    if ingestion_mode != "full" and ingestion_backend is None:
        return Result.fail(
            Errors.validation(
                "IngestionBackend required for incremental/smart ingestion mode",
                field="ingestion_backend",
            )
        )

    # Force is defined on top of tracked ingestion (see docstring) — the facade
    # coerces full → smart before delegating here, so this only fires on a
    # direct mis-call.
    if force and ingestion_mode == "full":
        return Result.fail(
            Errors.validation(
                "force re-ingestion requires a tracked mode (incremental/smart); "
                "full mode already processes every file but skips deletion "
                "reconciliation",
                field="force",
            )
        )

    # Owner scope for deletion reconciliation: when a vault registry governs
    # this scan (owner_is_authoritative), default_user_uid IS the descriptor-
    # resolved vault owner — entity deletions are then refused for anything
    # owned by a different user (cross-owner guard). Ungoverned scans (minimal
    # composes, no registry) keep legacy path-only scoping.
    deletion_owner_scope = default_user_uid if owner_is_authoritative else None

    # Collect all supported files using simplified pattern matching, with
    # skip-reason bookkeeping (G10): walled/unsupported files are reported in
    # the stats instead of silently vanishing from the totals.
    all_files, collection_skips = collect_files_detailed(directory, pattern, allowlist=allowlist)

    if not all_files:
        if ingestion_mode == "full":
            return Result.ok(
                IngestionStats(
                    total_files=0,
                    duration_seconds=0,
                    errors=[{"message": "No files found"}],
                )
            )
        # Deletion propagation must still run: deleting the last files matching
        # the pattern lands here with all_files empty. The mass-deletion valve
        # (inside reconcile_deletions) covers the everything-vanished case;
        # this covers e.g. all *.md deleted while tracked *.yaml files survive.
        empty_errors: list[dict[str, Any]] = [{"message": "No files found"}]
        empty_warnings: list[str] = list(collection_skips.warnings)
        entities_deleted = 0
        edges_deleted = 0
        stale_metadata_removed = 0
        empty_renames: list[str] = []
        mass_deletion_refused = False
        if ingestion_backend is not None:
            empty_tracker = IngestionTracker(ingestion_backend)
            reconcile_result = await empty_tracker.reconcile_deletions(
                directory,
                pattern,
                allowlist=allowlist,
                owner_uid=deletion_owner_scope,
                owner_only=vault_kind is VaultKind.PERSONAL,
                new_files=unread_files,
                wall_folders=wall_folders,
            )
            if reconcile_result.is_ok:
                entities_deleted = reconcile_result.value.entities_deleted
                edges_deleted = reconcile_result.value.edges_deleted
                stale_metadata_removed = reconcile_result.value.stale_metadata_removed
                empty_renames = reconcile_result.value.renames
                await _announce_goals(
                    goal_contributions_fn, reconcile_result.value.goals_losing_contributions
                )
                await _announce_goals(goal_habits_fn, reconcile_result.value.goals_losing_habits)
                empty_warnings.extend(reconcile_result.value.ownership_mismatches)
                mass_deletion_refused = reconcile_result.value.mass_deletion_refused
                if reconcile_result.value.refusal_warning:
                    empty_warnings.append(reconcile_result.value.refusal_warning)
                if reconcile_result.value.hold_warning:
                    empty_warnings.append(reconcile_result.value.hold_warning)
                if reconcile_result.value.failure:
                    empty_errors.append(_reconcile_failure(reconcile_result.value.failure))
            else:
                empty_errors.append(
                    {
                        "message": f"Deletion reconciliation failed: {reconcile_result.error}",
                        "operation": "reconcile_deletions",
                    }
                )
        return Result.ok(
            IncrementalStats(
                total_files=0,
                duration_seconds=0,
                entities_deleted=entities_deleted,
                edges_deleted=edges_deleted,
                stale_metadata_removed=stale_metadata_removed,
                moves_detected=len(empty_renames),
                moves=empty_renames,
                files_walled=collection_skips.walled,
                files_unsupported=collection_skips.unsupported,
                mass_deletion_refused=mass_deletion_refused,
                warnings=empty_warnings,
                errors=empty_errors,
            )
        )

    # Initialize ingestion tracking for incremental modes
    files_to_process = all_files
    files_skipped = 0
    skipped_unchanged = 0
    skipped_hash_match = 0
    tracker: IngestionTracker | None = None

    if ingestion_mode != "full" and ingestion_backend is not None:
        tracker = IngestionTracker(ingestion_backend)
        await tracker.ensure_constraints()

        if unread_files or unremoved_files:
            files_to_process = await _without_older_copies(
                tracker, all_files, unread_files, unremoved_files
            )
            files_skipped = len(all_files) - len(files_to_process)

        if force:
            # Force: bypass the hash/mtime skip filter — every surviving file
            # re-processes. The tracker stays live so metadata rows are
            # re-stamped below and deletion reconciliation still runs.
            logger.info(
                f"Force re-ingestion: processing all {len(files_to_process)} files "
                "regardless of hash/mtime"
            )
        else:
            # Get existing ingestion metadata
            metadata_result = await tracker.get_ingestion_metadata(files_to_process)
            metadata_map = metadata_result.value if metadata_result.is_ok else {}

            # Filter to only files needing ingestion
            files_to_process, decisions = tracker.filter_files_needing_ingestion(
                files_to_process, metadata_map
            )

            # Count skip reasons
            for decision in decisions:
                if not decision.needs_ingestion:
                    files_skipped += 1
                    if decision.reason == "unchanged":
                        if (
                            decision.existing_metadata
                            and decision.existing_metadata.file_mtime
                            == decision.file_path.stat().st_mtime
                        ):
                            skipped_unchanged += 1
                        else:
                            skipped_hash_match += 1

            logger.info(
                f"Incremental ingestion: {len(files_to_process)}/{len(all_files)} files need processing "
                f"({files_skipped} skipped: {skipped_unchanged} unchanged, {skipped_hash_match} hash match)"
            )

    if not files_to_process:
        # All surviving files are up to date — but a deletion-only vault change
        # lands exactly here (the deleted file is simply absent from all_files),
        # so deletion propagation must still run before returning.
        entities_deleted = 0
        edges_deleted = 0
        stale_metadata_removed = 0
        renames: list[str] = []
        mass_deletion_refused = False
        reconcile_errors: list[dict[str, Any]] = []
        reconcile_warnings: list[str] = list(collection_skips.warnings)
        if tracker is not None:
            reconcile_result = await tracker.reconcile_deletions(
                directory,
                pattern,
                allowlist=allowlist,
                owner_uid=deletion_owner_scope,
                owner_only=vault_kind is VaultKind.PERSONAL,
                new_files=unread_files,
                wall_folders=wall_folders,
            )
            if reconcile_result.is_ok:
                entities_deleted = reconcile_result.value.entities_deleted
                edges_deleted = reconcile_result.value.edges_deleted
                stale_metadata_removed = reconcile_result.value.stale_metadata_removed
                renames = reconcile_result.value.renames
                await _announce_goals(
                    goal_contributions_fn, reconcile_result.value.goals_losing_contributions
                )
                await _announce_goals(goal_habits_fn, reconcile_result.value.goals_losing_habits)
                reconcile_warnings.extend(reconcile_result.value.ownership_mismatches)
                mass_deletion_refused = reconcile_result.value.mass_deletion_refused
                if reconcile_result.value.refusal_warning:
                    reconcile_warnings.append(reconcile_result.value.refusal_warning)
                if reconcile_result.value.hold_warning:
                    reconcile_warnings.append(reconcile_result.value.hold_warning)
                if reconcile_result.value.failure:
                    reconcile_errors.append(_reconcile_failure(reconcile_result.value.failure))
            else:
                # Same error surface as the non-empty processing path — a
                # silently-skipped reconciliation would report a clean sync
                # while the deleted entity is still in the graph.
                reconcile_errors.append(
                    {
                        "message": f"Deletion reconciliation failed: {reconcile_result.error}",
                        "operation": "reconcile_deletions",
                    }
                )

        duration = (datetime.now() - start_time).total_seconds()
        return Result.ok(
            IncrementalStats(
                total_files=len(all_files),
                files_checked=len(all_files),
                files_skipped=files_skipped,
                files_ingested=0,
                duration_seconds=duration,
                skipped_unchanged=skipped_unchanged,
                skipped_hash_match=skipped_hash_match,
                entities_deleted=entities_deleted,
                edges_deleted=edges_deleted,
                stale_metadata_removed=stale_metadata_removed,
                moves_detected=len(renames),
                moves=renames,
                files_walled=collection_skips.walled,
                files_unsupported=collection_skips.unsupported,
                mass_deletion_refused=mass_deletion_refused,
                warnings=reconcile_warnings,
                errors=reconcile_errors if reconcile_errors else None,
            )
        )

    # Move pre-pass (uid-less renames): rewrite old-path tracker rows to the
    # new path BEFORE the ingestion loop (so the path-keyed uid resolution
    # reuses the uid, #616) and BEFORE deletion reconciliation (so the old
    # path is never classified a deletion). Exact hash catches pure renames;
    # mutual-best lexical similarity over the residual catches a note renamed
    # and edited in one sync (annotated with its score in the stats); in a
    # personal vault, the same title catches an Activity file renamed and
    # edited (``(same title)``; the agent's wall keeps a walled file out of it).
    # Failure degrades to a delete + create rather than failing the sync,
    # surfaced as a warning.
    moves_detected = 0
    applied_moves: list[str] = []
    move_warnings: list[str] = []
    if tracker is not None:
        move_result = await tracker.detect_and_apply_moves(
            directory,
            files_to_process,
            pattern,
            allowlist=allowlist,
            owner_uid=deletion_owner_scope,
            owner_only=vault_kind is VaultKind.PERSONAL,
            wall_folders=wall_folders,
        )
        if move_result.is_ok:
            moves_detected = len(move_result.value.moves)
            applied_moves = [move.line for move in move_result.value.moves]
            move_warnings.extend(move_result.value.warnings)
            if moves_detected:
                logger.info(
                    f"Move detection: {moves_detected} renamed file(s) preserved "
                    f"identity — {', '.join(applied_moves)}"
                )
        else:
            # The diagnostic goes to the log, never into the warning a person reads.
            logger.warning(f"Move detection failed: {move_result.error}")
            move_warnings.append(MOVE_PASS_FAILED)

    logger.info(
        f"Processing {len(files_to_process)} files from {directory} (max_concurrent={max_concurrent})"
    )

    # Per-file identity (personal vaults): each uid-less file keeps the uid its
    # tracker row holds — read AFTER the move pre-pass, so a renamed file finds
    # its row at the new path — or takes the uid derived from its owner and path
    # (``vault_policy.personal_file_uid``). A failed read fails the sync: it
    # would otherwise hand a renamed file a new identity.
    # A file with no row skips any uid derived from its path that another path's
    # row holds — a moved file's (``vault_policy.read_uids_held_elsewhere``).
    identities: dict[str, TrackedIdentity] | None = None
    held_uids: frozenset[str] = frozenset()
    if vault_kind is VaultKind.PERSONAL:
        identities = {}
        if tracker is not None and write_backend is not None:
            identities_result = await read_tracked_identities(
                tracker, write_backend, files_to_process
            )
            if identities_result.is_error:
                return Result.fail(identities_result)
            identities = identities_result.value
            held_result = await read_uids_held_elsewhere(
                tracker, files_to_process, default_user_uid, identities
            )
            if held_result.is_error:
                return Result.fail(held_result)
            held_uids = held_result.value

    # PARALLEL PARSING: Process all files concurrently with semaphore limiting
    semaphore = asyncio.Semaphore(max_concurrent)
    parse_tasks = [
        parse_file_for_batch(
            fp,
            semaphore,
            default_user_uid,
            max_file_size_bytes,
            owner_is_authoritative=owner_is_authoritative,
            vault_kind=vault_kind,
            identities=identities,
            held_uids=held_uids,
        )
        for fp in files_to_process
    ]
    parse_results = await asyncio.gather(*parse_tasks)

    # Group entities by type for batch processing (keyed by EntityType | NonEntityDomain)
    entities_by_type: dict[EntityType | NonEntityDomain, list[dict[str, Any]]] = {}
    edge_files: list[dict[str, Any]] = []  # Prepared edge data for separate processing
    file_entity_map: dict[
        str, tuple[EntityType | NonEntityDomain, str]
    ] = {}  # file_path -> (entity_type, uid)
    # file_path -> uid of an entity that persisted but whose file must be
    # re-ingested next sync — stamped as a pending tracker row.
    retry_uids: dict[str, str] = {}
    errors: list[dict[str, str]] = []

    for i, (entity_type, entity_data, error) in enumerate(parse_results):
        if error is not None:
            errors.append(error)
        elif entity_data is not None and entity_data.get("_is_edge"):
            # Edge file — processed separately after entity ingestion
            entity_data.pop("_is_edge", None)
            edge_files.append(entity_data)
        elif entity_type is not None and entity_data is not None:
            if entity_type not in entities_by_type:
                entities_by_type[entity_type] = []
            # Embed the source file path so per-file routing can recover it
            # (e.g. USER_ENTRY entities handled by ingest_file_fn below).
            entity_data["_file_path"] = str(files_to_process[i])
            entities_by_type[entity_type].append(entity_data)
            # Track file -> entity mapping for ingestion metadata updates
            file_entity_map[str(files_to_process[i])] = (entity_type, entity_data.get("uid", ""))

    # Optional: Validate relationship targets before ingestion. Dangling
    # targets no-op inside the relationship Cypher (the MATCH miss drops the
    # UNWIND row), so this pre-check is the ONLY place a phantom UID becomes
    # visible — every missing (source, target) pair gets its own warning (G10),
    # not just the aggregate repeat-count summary.
    #
    # Payload-aware: a target that resolves to another entity in THIS sync is
    # valid even though it isn't in the graph yet — the two-phase ingest below
    # persists ALL nodes (Phase 1) before ANY relationships (Phase 2), so
    # same-sync forward references resolve on this pass. The map spans every type
    # batch (a PathStep's uses_kus target is a Ku in a different batch), so it is
    # built once across entities_by_type and passed to every per-type check.
    # Without it the pre-check false-alarms on any wave of new,
    # mutually-referencing entities ("edge not created") even though Phase 2
    # creates the edge — a cosmetic warning that historically prompted a needless
    # second --force pass. Only truly-missing targets (typos, cross-vault refs)
    # still warn.
    #
    # Keyed by label (not a flat set): each node is registered under its domain
    # label AND the base Entity label — the multi-label reality Phase 2's
    # MATCH (target:{target_label}) queries. A same-sync UID therefore validates
    # only under the label the edge will look for, so a mis-labelled reference
    # (uses_kus pointing at a same-sync PathStep) still warns rather than silently
    # dropping.
    # Seeded with per-file collection skips (je_pro consent gate) so the
    # "add pipeline: knowledge to promote" hint reaches the sync UI/API,
    # plus any move-detection degradation from the pre-pass above.
    validation_warnings: list[str] = list(collection_skips.warnings) + move_warnings

    # Every exercise names its teacher (ADR-091 S3): a file whose ``teacher`` is not a
    # user with the TEACHER role or higher writes nothing and is reported by name. It
    # is an error, not an ignored note — the uid is checked against the users in the
    # graph, so the fix may lie outside the file. A failed read writes nothing.
    exercise_entities = entities_by_type.get(EntityType.EXERCISE, [])
    if exercise_entities:
        if write_backend is None:
            return Result.fail(
                Errors.system(
                    "Exercise files need the ingestion write backend to read their teacher"
                )
            )
        refused_teachers = await refuse_unqualified_teachers(write_backend, exercise_entities)
        if refused_teachers.is_error:
            return Result.fail(refused_teachers)
        refused_ids = {id(entity) for entity, _reason in refused_teachers.value}
        for entity, reason in refused_teachers.value:
            refused_path = str(entity.get("_file_path", ""))
            errors.append(
                create_error(
                    file_path=Path(refused_path),
                    error=f"File {Path(refused_path).name}: {reason}",
                    stage="exercise_teacher",
                    error_type="validation",
                    entity_type=EntityType.EXERCISE.value,
                    field="teacher",
                ).to_dict()
            )
            file_entity_map.pop(refused_path, None)
        entities_by_type[EntityType.EXERCISE] = [
            entity for entity in exercise_entities if id(entity) not in refused_ids
        ]
        if not entities_by_type[EntityType.EXERCISE]:
            del entities_by_type[EntityType.EXERCISE]

    # A personal vault's frontmatter targets (ADR-070 Decision 11): admitted BEFORE any node
    # lands, so a refused target never reaches an edge or a property. The uids
    # this sync is about to create count as the owner's (their nodes land in
    # phase 1); a refusal is removed from the entity and warned as a missing
    # target is. A failed read writes nothing.
    if vault_kind is VaultKind.PERSONAL and write_backend is not None:
        linked = [
            (entity, config.relationship_config)
            for etype, ents in entities_by_type.items()
            if (config := ENTITY_CONFIGS.get(etype)) is not None and config.relationship_config
            for entity in ents
        ]
        pending_labels = {
            str(entity["uid"]): [cfg.entity_label, *([cfg.base_label] if cfg.base_label else [])]
            for etype, ents in entities_by_type.items()
            if (cfg := ENTITY_CONFIGS.get(etype)) is not None
            for entity in ents
            if entity.get("uid")
        }
        admitted = await admit_frontmatter_targets(
            write_backend,
            entities=linked,
            owner_uid=str(default_user_uid),
            pending_labels=pending_labels,
        )
        if admitted.is_error:
            return Result.fail(admitted)
        validation_warnings.extend(admitted.value)

    if validate_targets and write_backend is not None:
        known_uids_by_label: dict[str, set[str]] = {}
        for etype, ents in entities_by_type.items():
            cfg = ENTITY_CONFIGS.get(etype)
            if not cfg:
                continue
            for ent in ents:
                uid = ent.get("uid")
                if not uid:
                    continue
                uid = str(uid)
                known_uids_by_label.setdefault(cfg.entity_label, set()).add(uid)
                if cfg.base_label is not None:
                    known_uids_by_label.setdefault(cfg.base_label, set()).add(uid)
        for entity_type, entities in entities_by_type.items():
            config = ENTITY_CONFIGS.get(entity_type)
            if config and config.relationship_config:
                validation_result = await validate_relationship_targets(
                    entities,
                    config.relationship_config,
                    write_backend,
                    known_uids_by_label=known_uids_by_label,
                )
                if validation_result.is_ok and not validation_result.value.valid:
                    for source_uid, targets in sorted(
                        validation_result.value.missing_by_entity.items()
                    ):
                        for target_uid in targets:
                            warning = missing_target_warning(source_uid, target_uid)
                            logger.warning(f"[{entity_type.value}] {warning}")
                            validation_warnings.append(warning)

    total_nodes_created = 0
    total_nodes_updated = 0
    total_relationships_created = 0
    # Each uid a file this sync refused names (another owner's node, a value the
    # write refuses, or the single-file door's refusal of its content), with that
    # file's paths. The file wrote nothing and was not stamped: deletion
    # reconciliation keeps a gone row naming it, and a file drawing an edge to it
    # stays pending.
    held_by_refusal: dict[str, list[str]] = {}

    # MOC edge passes (``moc: true`` files) collected during the per-type loops
    # and applied END of sync — after metadata stamping + deletion
    # reconciliation — so same-sync link targets resolve via their
    # IngestionMetadata rows. (entity_uid, ordered link suffixes, source file,
    # frontmatter ``organizes:`` targets spared from the stale-edge refresh)
    moc_items: list[tuple[str, list[str], Path, list[str]]] = []
    # Per-type (entities, prior statuses) for the deferred primitive-parity
    # pass at end-of-sync — see ``status_transition_fn``.
    status_transition_batches: list[
        tuple[EntityType | NonEntityDomain, list[dict[str, Any]], Mapping[str, str | None]]
    ] = []
    # Goals this sync took a contribution from (or gave one to) that no contributor
    # can name afterwards — see ``goal_contributions_fn``.
    touched_goal_uids: set[str] = set()
    # The habit twin: goals this sync took a supporting habit from (or gave one to) that
    # no habit can name afterwards — see ``goal_habits_fn``.
    touched_habit_goal_uids: set[str] = set()

    # Per-file routing — two types whose persistence is more than the bulk
    # upsert, so the batch door hands each file to ingest_file_fn (the
    # single-file door) and records the uid it returns. UserEntry runs the
    # full UserEntryService pipeline (OWNS edge, audience resolution,
    # extraction); Group needs its owner's :OWNS edge, which the bulk template
    # writes for :Entity rows only (ADR-086 § 1, door 5). Without
    # ingest_file_fn both are warned and skipped — no orphan nodes. A failed
    # file is recorded and dropped from file_entity_map so smart mode stamps no
    # success hash and the next sync retries it.
    user_entry_entities = entities_by_type.pop(EntityType.USER_ENTRY, [])
    group_entities = entities_by_type.pop(NonEntityDomain.GROUP, [])
    if (user_entry_entities or group_entities) and ingest_file_fn is None:
        logger.warning(
            f"{len(user_entry_entities)} UserEntry + {len(group_entities)} Group file(s) found "
            "in directory ingest but ingest_file_fn is not wired — skipping (no OWNS edge or "
            "pipeline). Wire UnifiedIngestionService to enable per-file routing."
        )
        user_entry_entities, group_entities = [], []
    if ingest_file_fn is not None and (user_entry_entities or group_entities):
        per_file_fn = ingest_file_fn

        async def _route_per_file(
            entity_path: Path,
            entity_type_value: str,
            classify: Callable[[ErrorContext], tuple[str, str]],
        ) -> dict[str, Any] | None:
            """One file through the single-file door; None when it failed —
            the error recorded, the file unstamped so the next sync retries."""
            if not entity_path.exists():
                errors.append(
                    IngestionError(
                        file=str(entity_path),
                        error=f"{entity_type_value} file not found for per-file routing",
                        stage="routing",
                        error_type="not_found",
                        entity_type=entity_type_value,
                    ).to_dict()
                )
                return None
            per_file_result = await per_file_fn(entity_path)
            if per_file_result.is_error:
                per_file_error = per_file_result.expect_error()
                stage, error_type = classify(per_file_error)
                is_content_fault = stage == "validation"
                errors.append(
                    IngestionError(
                        file=str(entity_path),
                        error=(
                            per_file_error.display_message
                            if is_content_fault
                            else str(per_file_error)
                        ),
                        stage=stage,
                        error_type=error_type,
                        entity_type=entity_type_value,
                    ).to_dict()
                )
                _, refused_uid = file_entity_map.pop(str(entity_path), (None, ""))
                if is_content_fault and refused_uid:
                    held_by_refusal.setdefault(str(refused_uid), []).append(str(entity_path))
                return None
            return per_file_result.value or {}

        for ue_entity in user_entry_entities:
            ue_path = Path(ue_entity.get("_file_path", ""))
            result_data = await _route_per_file(
                ue_path, EntityType.USER_ENTRY.value, classify_user_entry_failure
            )
            if result_data is None:
                continue
            ue_uid = str(result_data.get("uid") or "")
            if result_data.get("extraction_error"):
                # Persistence succeeded but post-persist extraction failed.
                # Surface as an error; the note is stamped pending (below), so
                # the next incremental sync retries extraction on the same uid.
                errors.append(
                    IngestionError(
                        file=str(ue_path),
                        error=result_data["extraction_error"],
                        stage="extract_activities",
                        error_type="service",
                        entity_type=EntityType.USER_ENTRY.value,
                    ).to_dict()
                )
                file_entity_map.pop(str(ue_path), None)
                if ue_uid:
                    retry_uids[str(ue_path)] = ue_uid
            else:
                total_nodes_created += result_data.get("nodes_created", 0)
                total_nodes_updated += result_data.get("nodes_updated", 0)
                # Record the REAL entry uid the service minted (e.g. a
                # periodic note's ``periodic_note_uid``), not the parse-phase
                # title-derived guess — the tracker row feeds deletion
                # propagation, and a uid that matches no node makes
                # file-deletion a silent no-op on the entity side (G10).
                if result_data.get("uid"):
                    file_entity_map[str(ue_path)] = (
                        EntityType.USER_ENTRY,
                        str(result_data["uid"]),
                    )
                    # MOC user_entry (e.g. a knowledge-pipeline map):
                    # collect against the REAL service uid; the edge
                    # pass runs end-of-sync (ingest_file deferred it).
                    if "_moc_links" in ue_entity:
                        moc_items.append(
                            (
                                str(result_data["uid"]),
                                list(ue_entity.get("_moc_links") or []),
                                ue_path,
                                frontmatter_organizes_targets(ue_entity),
                            )
                        )
                # A vault note marked `status: submitted` whose frozen copy
                # was not filed (R9): the note synced, the submission did not
                # — an error to fix, retried next sync.
                if result_data.get("submission_error"):
                    errors.append(
                        IngestionError(
                            file=str(ue_path),
                            error=result_data["submission_error"],
                            stage="submission",
                            error_type="service",
                            entity_type=EntityType.USER_ENTRY.value,
                        ).to_dict()
                    )
                # A refused vault edit of a 🆔 line (R4 C1: the task's domain
                # door said no — a task keeps a day, an overdue priority is
                # not lowered) is a WARNING, not a failure: the run completed
                # and the entry persisted. But the edge held its base for a
                # retry, and the retry is the note's next ingest. Both cases
                # are stamped pending (below), so smart mode re-ingests the
                # note every sync — re-warning, re-trying the copy — on the
                # uid it already has, until it lands.
                if result_data.get("reconciliation_refusals") or result_data.get(
                    "submission_error"
                ):
                    file_entity_map.pop(str(ue_path), None)
                    if ue_uid:
                        retry_uids[str(ue_path)] = ue_uid
                # Problems that did not fail the file — per-line extraction
                # errors (G10), an audience declared on a draft (R9): surface
                # as warnings; the entry persisted and stays tracked, but the
                # user must see what was not done.
                for warning in result_data.get("warnings") or []:
                    validation_warnings.append(f"{ue_path.name}: {warning}")

        for group_entity in group_entities:
            group_path = Path(group_entity.get("_file_path", ""))
            result_data = await _route_per_file(
                group_path, NonEntityDomain.GROUP.value, classify_group_failure
            )
            if result_data is None:
                continue
            total_nodes_created += result_data.get("nodes_created", 0)
            total_nodes_updated += result_data.get("nodes_updated", 0)
            if result_data.get("uid"):
                file_entity_map[str(group_path)] = (NonEntityDomain.GROUP, str(result_data["uid"]))

    # Batch ingest by entity type
    if entities_by_type and bulk_backend is None:
        return Result.fail(
            Errors.validation(
                "Bulk upsert backend required for ingestion",
                field="bulk_backend",
            )
        )

    # Two-phase ingest: ALL node batches land first, then ALL relationship
    # batches. Relationship Cypher MATCHes targets (no stub nodes), so an edge
    # to an entity persisted by a LATER type batch — or a later row of the same
    # batch — would silently drop. Under incremental sync the source file then
    # hashes as unchanged and the edge is never retried, so "linked on a later
    # re-ingest" never comes. Running edges strictly after every node exists
    # makes one sync produce the complete graph.
    relationship_passes: list[
        tuple[EntityType | NonEntityDomain, list[dict[str, Any]], dict[str, RelationshipConfig]]
    ] = []
    for entity_type, entities in entities_by_type.items():
        config = ENTITY_CONFIGS.get(entity_type)
        if not config or bulk_backend is None:
            continue

        # Strip the engine's private bookkeeping key before persistence — the
        # bulk backend stores every remaining key as a node property, so leaving
        # _file_path on would (and historically did) leak it into the graph.
        # chunks_body_content (PathStep, Ku) content is popped for the same
        # reason: it lives on the :Content node (chunked, post-upsert), never
        # the :Entity node — the same shape ingest_file produces. The popped
        # body is threaded to post_persist_fn keyed by uid so the shared
        # chunk step can run.
        chunk_sources: dict[str, ChunkSource] = {}
        batch_moc_items: list[tuple[str, list[str], Path, list[str]]] = []
        # uid -> every file that authored it: two files may name one uid.
        source_paths: dict[str, list[str]] = {}
        for entity in entities:
            source_path = entity.pop("_file_path", None)
            if source_path:
                source_paths.setdefault(str(entity["uid"]), []).append(source_path)
            # MOC link suffixes are engine-private too — popped for every
            # entity (never a node property), collected for the end-of-sync
            # edge pass when the file carried ``moc: true``.
            moc_links = entity.pop("_moc_links", None)
            if moc_links is not None and source_path:
                batch_moc_items.append(
                    (
                        str(entity["uid"]),
                        list(moc_links),
                        Path(source_path),
                        frontmatter_organizes_targets(entity),
                    )
                )
            if config.chunks_body_content:
                # `or ""` — frontmatter `content:` with no value parses to None
                content_body = entity.pop("content", "") or ""
                # Unconditional on purpose: an emptied body must overwrite the
                # previous ingest's word_count (`n += props` never removes
                # omitted keys) and still reach the shared chunk step, whose
                # empty-body branch clears the stale :Content subtree
                # (ADR-074 clear path — same behavior as the single-file door).
                entity["word_count"] = len(content_body.split())
                chunk_sources[entity["uid"]] = ChunkSource(
                    content=content_body,
                    file_format=detect_format(Path(source_path)) if source_path else "markdown",
                    source_path=source_path or "",
                )

        rel_config = config.relationship_config or {}
        result = await bulk_backend.upsert_nodes(
            entity_label=config.entity_label,
            base_label=config.base_label,
            entities=entities,
            relationship_config=rel_config,
            batch_size=batch_size,
            entity_class=ingested_model_class(entity_type),
        )

        if result.is_ok:
            stats = result.value
            total_nodes_created += stats.nodes_created
            total_nodes_updated += stats.nodes_updated
            # A refused row names a node someone else owns (the upsert's owner
            # gate): nothing was written, so its file is reported, left
            # unstamped, and dropped from every step below.
            refused = set(stats.refused_uids)
            for uid in sorted(refused):
                for refused_path in source_paths.get(uid, [f"<batch:{entity_type.value}>"]):
                    errors.append(
                        create_error(
                            file_path=Path(refused_path),
                            error=uid_in_use_reason(uid),
                            stage="validation",
                            error_type="validation",
                            entity_type=entity_type.value,
                            field="uid",
                        ).to_dict()
                    )
                    file_entity_map.pop(refused_path, None)
            # A file holding a value no read of its node could read back was not
            # written either: reported against its field, left unstamped, dropped.
            for uid, unstorable in sorted(stats.unstorable_by_uid.items()):
                for refused_path in source_paths.get(uid, [f"<batch:{entity_type.value}>"]):
                    errors.append(
                        create_error(
                            file_path=Path(refused_path),
                            error=unstorable_value_reason(unstorable),
                            stage="validation",
                            error_type="validation",
                            entity_type=entity_type.value,
                            field=unstorable.field,
                        ).to_dict()
                    )
                    file_entity_map.pop(refused_path, None)
            refused |= set(stats.unstorable_by_uid)
            for uid in refused:
                held_by_refusal.setdefault(uid, []).extend(source_paths.get(uid, []))
            entities = [entity for entity in entities if str(entity["uid"]) not in refused]
            chunk_sources = {
                uid: source for uid, source in chunk_sources.items() if uid not in refused
            }
            batch_moc_items = [item for item in batch_moc_items if item[0] not in refused]
            logger.info(f"Ingested {len(entities)} {entity_type.value} entities")
            if rel_config:
                relationship_passes.append((entity_type, entities, rel_config))
            if post_persist_fn is not None:
                await post_persist_fn(entity_type, entities, chunk_sources)
            # The status-transition step is DEFERRED to end-of-sync (see the
            # pass below): its subscribers traverse edges no phase-1 batch has
            # written yet.
            status_transition_batches.append((entity_type, entities, stats.prior_status_by_uid))
            # Only persisted entities get their MOC edge pass — a failed
            # batch would refresh edges against a node that never landed.
            moc_items.extend(batch_moc_items)
        else:
            # Nothing landed: the batch's files stay unstamped so the next sync
            # retries them, rather than reading as ingested.
            for paths in source_paths.values():
                for source_path in paths:
                    file_entity_map.pop(source_path, None)
            batch_error = IngestionError(
                file=f"<batch:{entity_type.value}>",
                error=str(result.expect_error()),
                stage="ingestion",
                error_type="database",
                entity_type=entity_type.value,
                suggestion="Check Neo4j connection and database constraints.",
            )
            errors.append(batch_error.to_dict())

    # Phase 2: relationships for every successfully-upserted type batch, plus
    # the frontmatter retraction: the edges a file authored at its previous
    # ingest (its tracker row's ``authored_edges`` fingerprint) but omits from
    # its current frontmatter are deleted. One file's MERGE and its retraction
    # address disjoint edge sets; the retraction runs only once the pass's
    # MERGE landed, so a failed pass takes nothing away. The same fingerprint
    # tells the pass which lines are old (``already_named_targets``). A file
    # whose prior fingerprint could not be read, or whose retraction failed, is
    # dropped from the metadata stamp below so the next sync re-processes it
    # against the row it still has — a stamped file is skipped before phase 2
    # runs, so a stamped-but-unretracted drop would never retry.
    uid_to_file = {uid: file_str for file_str, (_, uid) in file_entity_map.items() if uid}
    prior_authored_edges: dict[str, list[str]] = {}
    prior_lookup_failed = False
    if tracker is not None and relationship_passes:
        # Keyed by path; a path with no row (a rename landing with an edit)
        # borrows the moved-from row's fingerprint by the uid it authors.
        prior_result = await tracker.get_authored_edges(
            [Path(p) for p in file_entity_map],
            uids_by_path={p: uid for p, (_, uid) in file_entity_map.items() if uid},
        )
        if prior_result.is_ok:
            prior_authored_edges = prior_result.value
        else:
            prior_lookup_failed = True
            errors.append(
                IngestionError(
                    file="<tracker>",
                    error=(
                        "Could not read prior frontmatter edge fingerprints "
                        f"({prior_result.error}); files with relationship fields are "
                        "left unstamped so the next sync retracts what they dropped"
                    ),
                    stage="relationships",
                    error_type="database",
                    suggestion="Check Neo4j connection and database constraints.",
                ).to_dict()
            )
    # The fingerprint stamped per file below (absent → the prior stays).
    authored_edges_by_file: dict[str, list[str]] = {}
    # The fingerprint a pending file's row takes: a file left pending only for a
    # refused target. Every other pending file keeps the fingerprint its row has.
    pending_edges_by_file: dict[str, list[str]] = {}
    # The uids this sync refused whose node is not in the graph: an edge to one was
    # not drawn. A refused edit of a node already stored leaves that node, and its
    # edges, in place. Unread (a failed lookup) counts every refused uid as absent.
    absent_refused: set[str] = set()
    if held_by_refusal and relationship_passes:
        absent_refused = set(held_by_refusal)
        if write_backend is not None:
            try:
                absent_refused -= set(
                    await write_backend.find_existing_uids_for_label(
                        NeoLabel.ENTITY, sorted(held_by_refusal)
                    )
                )
            except NEO4J_EXCEPTIONS as e:
                errors.append(
                    IngestionError(
                        file="<batch>",
                        error=(
                            f"Could not read whether the refused files' entities exist ({e}); "
                            "files linking to them are left unstamped"
                        ),
                        stage="relationships",
                        error_type="database",
                        suggestion="Check Neo4j connection and database constraints.",
                    ).to_dict()
                )

    def _leave_pending(
        pass_entities: list[dict[str, Any]],  # boundary: prepared frontmatter dicts, by type
    ) -> None:
        """A relationship pass that failed may not have written its edges: its files
        stay unstamped, so the next sync re-processes them rather than skipping them
        as unchanged."""
        for entity in pass_entities:
            file_str = uid_to_file.get(str(entity.get("uid", "")))
            if file_str is not None:
                file_entity_map.pop(file_str, None)
                retry_uids[file_str] = str(entity["uid"])

    for entity_type, entities, rel_config in relationship_passes:
        config = ENTITY_CONFIGS.get(entity_type)
        if not config or bulk_backend is None:
            continue
        # What each file already named, so that an old line does not undo a move made in
        # the app since. Unread, every line counts as old: a move stands, and the file is
        # left pending below, so its next ingest writes what is new in it.
        already_named: dict[str, dict[str, list[str]]] = {}
        for entity in entities:
            uid = str(entity["uid"])
            prior = (
                authored_edge_fingerprint(entity, rel_config)
                if prior_lookup_failed
                else prior_authored_edges.get(uid_to_file.get(uid, ""), [])
            )
            already_named[uid] = already_named_targets(prior, rel_config)
        rel_result = await bulk_backend.create_relationships(
            entity_label=config.entity_label,
            base_label=config.base_label,
            entities=entities,
            relationship_config=rel_config,
            batch_size=batch_size,
            entity_class=ingested_model_class(entity_type),
            already_named=already_named,
        )
        if rel_result.is_error:
            rel_error = IngestionError(
                file=f"<batch:{entity_type.value}>",
                error=str(rel_result.expect_error()),
                stage="relationships",
                error_type="database",
                entity_type=entity_type.value,
                suggestion="Check Neo4j connection and database constraints.",
            )
            errors.append(rel_error.to_dict())
            _leave_pending(entities)
            continue
        outcome = rel_result.value
        total_relationships_created += outcome.relationships_created
        # What the pass created is announced even when it stopped part-way: those
        # edges are committed, and the retry finds them already there.
        if links_created_fn is not None and outcome.created_targets:
            await links_created_fn(entity_type, entities, outcome.created_targets)
        if outcome.errors:
            errors.append(
                IngestionError(
                    file=f"<batch:{entity_type.value}>",
                    error="; ".join(outcome.errors),
                    stage="relationships",
                    error_type="database",
                    entity_type=entity_type.value,
                    suggestion="Check Neo4j connection and database constraints.",
                ).to_dict()
            )
            _leave_pending(entities)
            continue

        for entity in entities:
            file_str = uid_to_file.get(str(entity.get("uid", "")))
            if file_str is None:
                continue
            if prior_lookup_failed:
                file_entity_map.pop(file_str, None)
                retry_uids[file_str] = str(entity["uid"])
                continue
            fingerprint = authored_edge_fingerprint(entity, rel_config)
            # A target whose file this sync refused and whose node is not stored drew
            # no edge: the edge is named as missing and the file stays pending, read
            # again next sync, when the target's file may be fixed. Its other edges
            # are handled as usual — what it dropped is retracted below — and the
            # pending row keeps this fingerprint, so the retry diffs against it.
            refused_targets = sorted(
                {
                    edge.target_uid
                    for key in fingerprint
                    if (edge := parse_authored_edge(key)) is not None
                    and edge.target_uid in absent_refused
                }
            )
            if refused_targets:
                for target_uid in refused_targets:
                    validation_warnings.append(
                        missing_target_warning(str(entity["uid"]), target_uid)
                    )
                file_entity_map.pop(file_str, None)
                retry_uids[file_str] = str(entity["uid"])
                pending_edges_by_file[file_str] = fingerprint
            authored_edges_by_file[file_str] = fingerprint
            dropped = retracted_edges(prior_authored_edges.get(file_str, []), fingerprint)
            if not dropped:
                continue
            source_uid = str(entity["uid"])
            if write_backend is None:
                logger.warning(
                    f"{source_uid}: {len(dropped)} dropped frontmatter edge(s) cannot be "
                    "retracted without a write backend — file left unstamped"
                )
                file_entity_map.pop(file_str, None)
                retry_uids[file_str] = source_uid
                pending_edges_by_file.pop(file_str, None)
                continue
            try:
                deleted = await write_backend.delete_authored_edges(source_uid, dropped)
            except NEO4J_EXCEPTIONS as e:
                errors.append(
                    IngestionError(
                        file=file_str,
                        error=(
                            f"Failed to retract {len(dropped)} frontmatter edge(s) "
                            f"{source_uid} no longer declares: {e}"
                        ),
                        stage="relationships",
                        error_type="database",
                        entity_type=entity_type.value,
                        suggestion="Check Neo4j connection and database constraints.",
                    ).to_dict()
                )
                file_entity_map.pop(file_str, None)
                retry_uids[file_str] = source_uid
                pending_edges_by_file.pop(file_str, None)
                continue
            logger.info(
                f"Retracted {deleted} frontmatter edge(s) {source_uid} no longer declares "
                f"({len(dropped)} dropped from its registered fields)"
            )
            touched_goal_uids.update(goals_losing_contributions(dropped))
            touched_habit_goal_uids.update(goals_losing_habits(dropped, source_uid))

    # Ingest edge files (after entities, so referenced nodes likely exist)
    edge_outcome = _EdgeBatchOutcome()
    if edge_files and write_backend is not None:
        edge_outcome = await _ingest_edge_batch(write_backend, edge_files)
        errors.extend(edge_outcome.errors)
        touched_goal_uids.update(
            success["to_uid"]
            for success in edge_outcome.successes
            if success["rel_type"] == RelationshipName.CONTRIBUTES_TO_GOAL.value
        )
        touched_habit_goal_uids.update(
            success["to_uid"]
            for success in edge_outcome.successes
            if success["rel_type"] == RelationshipName.SUPPORTS_GOAL.value
        )
        if edge_outcome.written:
            logger.info(
                f"Ingested {edge_outcome.written} edges from {len(edge_files)} edge files "
                f"({edge_outcome.created} created, {edge_outcome.updated} updated)"
            )
    edge_successes = edge_outcome.successes

    # Update ingestion metadata for successfully processed files
    if tracker is not None and ingestion_mode != "full":
        ingestion_updates: list[tuple[Path, str, str, Sequence[str]]] = []
        for file_path in files_to_process:
            file_str = str(file_path)
            if file_str in file_entity_map:
                _, uid = file_entity_map[file_str]
                content_hash = tracker.compute_file_hash(file_path)
                # The fingerprint phase 2 computed; a file that reached no
                # relationship pass keeps the one its row already carries.
                authored_edges = authored_edges_by_file.get(
                    file_str, prior_authored_edges.get(file_str, [])
                )
                ingestion_updates.append((file_path, uid, content_hash, authored_edges))

        # Edge files: tracked with the relationship identity in the uid slot,
        # so unchanged edge files skip on later runs and deleting the file
        # propagates to the relationship. They author no frontmatter edges —
        # the identity row IS the edge — so their fingerprint is empty.
        for success in edge_successes:
            if not success["source_file"]:
                continue
            edge_path = Path(success["source_file"])
            if not edge_path.exists():
                continue
            identity = edge_identity(success["from_uid"], success["rel_type"], success["to_uid"])
            ingestion_updates.append(
                (edge_path, identity, tracker.compute_file_hash(edge_path), [])
            )

        if ingestion_updates:
            await tracker.update_ingestion_metadata_batch(ingestion_updates)
            logger.info(f"Updated ingestion metadata for {len(ingestion_updates)} files")

        # A file that persisted but must be retried keeps its identity in a
        # pending row, so its next sync re-ingests it on the same uid — a
        # first sync's minted uid is never lost to a retry.
        for file_str, uid in retry_uids.items():
            pending = await tracker.record_pending(
                Path(file_str), uid, authored_edges=pending_edges_by_file.get(file_str)
            )
            if pending.is_error:
                # The file persisted but its identity and its retry did not:
                # an existing row keeps its old stamp (the next sync may skip
                # the file), and a first sync's minted uid is not recorded.
                errors.append(
                    IngestionError(
                        file=file_str,
                        error=(
                            f"Could not record {uid} for a retry ({pending.expect_error()}) — "
                            "the next sync may skip this file or give it a new uid; "
                            "re-sync, or sync with --force"
                        ),
                        stage="tracking",
                        error_type="database",
                    ).to_dict()
                )

    # Deletion propagation: vault file deleted -> graph entity/edge deleted.
    # Runs after the metadata updates above so moved/renamed files (already
    # re-ingested under their new path) are recognized as moves, not deletions.
    entities_deleted = 0
    edges_deleted = 0
    stale_metadata_removed = 0
    mass_deletion_refused = False
    # The unstored-file hold: a new file this sync could not store holds no
    # tracker row now, and may be a gone file renamed (``plan_deletions``).
    held_entity_uids: list[str] = []
    held_paths: list[str] = []
    unstored_paths: list[str] = []
    if tracker is not None and ingestion_mode != "full":
        reconcile_result = await tracker.reconcile_deletions(
            directory,
            pattern,
            allowlist=allowlist,
            owner_uid=deletion_owner_scope,
            owner_only=vault_kind is VaultKind.PERSONAL,
            held=held_by_refusal,
            new_files=[*files_to_process, *unread_files],
            wall_folders=wall_folders,
        )
        if reconcile_result.is_ok:
            entities_deleted = reconcile_result.value.entities_deleted
            edges_deleted = reconcile_result.value.edges_deleted
            stale_metadata_removed = reconcile_result.value.stale_metadata_removed
            applied_moves.extend(reconcile_result.value.renames)
            touched_goal_uids.update(reconcile_result.value.goals_losing_contributions)
            touched_habit_goal_uids.update(reconcile_result.value.goals_losing_habits)
            validation_warnings.extend(reconcile_result.value.ownership_mismatches)
            validation_warnings.extend(reconcile_result.value.kept_for_refused)
            held_entity_uids = reconcile_result.value.held_entity_uids
            held_paths = reconcile_result.value.held_file_paths
            unstored_paths = reconcile_result.value.unstored_file_paths
            if reconcile_result.value.hold_warning:
                validation_warnings.append(reconcile_result.value.hold_warning)
            mass_deletion_refused = reconcile_result.value.mass_deletion_refused
            if reconcile_result.value.refusal_warning:
                validation_warnings.append(reconcile_result.value.refusal_warning)
            if reconcile_result.value.failure:
                errors.append(_reconcile_failure(reconcile_result.value.failure))
        else:
            errors.append(
                {
                    "message": f"Deletion reconciliation failed: {reconcile_result.error}",
                    "operation": "reconcile_deletions",
                }
            )

    # MOC edge passes — LAST, so every same-sync target has its
    # IngestionMetadata row (stamped above) and deleted files are already
    # retracted. Failure-isolated per MOC: the node persisted; the error is
    # surfaced AND the file's metadata row is dropped so the next sync
    # re-processes it (its hash would otherwise read as unchanged and the
    # edge pass would never retry).
    #
    # A link to a file this sync refused finds no tracker row for its path: the
    # refresh spares the edge to that file's entity, and the MOC stays pending, so
    # the sync after the file is fixed resolves the link. A link to a new file
    # this sync could not store is the same, with the entities whose deletion it
    # held spared: it may be one of them renamed. A link to a row the hold keeps
    # resolves as ever (the shortest tracked path), and the MOC stays pending, so
    # the sync that deletes the held entity resolves the link again.
    refused_by_path = {
        Path(path).as_posix(): uid for uid, paths in held_by_refusal.items() for path in paths
    }
    unstored_posix = [Path(path).as_posix() for path in unstored_paths]
    held_posix = [Path(path).as_posix() for path in held_paths]
    if moc_items and moc_pass_fn is not None:
        for moc_uid, moc_links, moc_path, moc_protected in moc_items:
            linked_refused = sorted(
                {
                    uid
                    for path, uid in refused_by_path.items()
                    if any(path.endswith(suffix) for suffix in moc_links)
                }
            )
            linked_unstored = any(
                path.endswith(suffix) for path in unstored_posix for suffix in moc_links
            )
            linked_held = any(path.endswith(suffix) for path in held_posix for suffix in moc_links)
            spared = held_entity_uids if linked_unstored else []
            moc_pending = bool(linked_refused) or linked_unstored or linked_held
            try:
                validation_warnings.extend(
                    await moc_pass_fn(
                        moc_uid, moc_links, moc_path, [*moc_protected, *linked_refused, *spared]
                    )
                )
            except NEO4J_EXCEPTIONS as e:
                errors.append(
                    IngestionError(
                        file=str(moc_path),
                        error=f"MOC edge pass failed for {moc_uid}: {e}",
                        stage="moc_edge_pass",
                        error_type="database",
                    ).to_dict()
                )
                moc_pending = True
            if moc_pending and tracker is not None and ingestion_mode != "full":
                # Pending, not deleted: the row keeps the uid a uid-less
                # note was given, so the retry upserts the same entity.
                await tracker.record_pending(moc_path, moc_uid)

    # Status transitions (ADR-087) — AFTER every edge this run writes: phase
    # 2's frontmatter relationships, the edge files, and the MOC pass above.
    # A completion event is consumed synchronously (``publish_async`` awaits its
    # subscribers), and those subscribers traverse the entity's edges:
    # ``PsPracticeService.handle_event_completed`` follows APPLIES_KNOWLEDGE,
    # which the Task and Event relationship configs both author.
    # Publishing in phase 1 would hand them an entity with no edges yet, they
    # would find nothing and skip, and NOTHING would repair it: the next sync
    # reads the node as already completed and publishes no event at all. The
    # rule is deliberately unconditional — "after every edge", not "after the
    # edges today's subscribers happen to read" — so a future subscriber cannot
    # silently fall outside it. (Same ordering constraint the create door states
    # in ``TasksCoreService._publish_created``.)
    if status_transition_fn is not None:
        for st_entity_type, st_entities, st_prior in status_transition_batches:
            await status_transition_fn(st_entity_type, st_entities, st_prior)
    await _announce_goals(goal_contributions_fn, touched_goal_uids)
    await _announce_goals(goal_habits_fn, touched_habit_goal_uids)

    duration = (datetime.now() - start_time).total_seconds()

    # Return appropriate stats type based on ingestion mode
    if ingestion_mode == "full":
        return Result.ok(
            IngestionStats(
                total_files=len(all_files),
                successful=len(files_to_process) - len(errors),
                failed=len(errors),
                nodes_created=total_nodes_created,
                nodes_updated=total_nodes_updated,
                relationships_created=total_relationships_created,
                duration_seconds=duration,
                files_walled=collection_skips.walled,
                files_unsupported=collection_skips.unsupported,
                warnings=validation_warnings,
                errors=errors if errors else None,
            )
        )
    else:
        return Result.ok(
            IncrementalStats(
                total_files=len(all_files),
                files_checked=len(all_files),
                files_skipped=files_skipped,
                files_ingested=len(files_to_process) - len(errors),
                files_failed=len(errors),
                nodes_created=total_nodes_created,
                nodes_updated=total_nodes_updated,
                relationships_created=total_relationships_created,
                duration_seconds=duration,
                skipped_unchanged=skipped_unchanged,
                skipped_hash_match=skipped_hash_match,
                edges_created=edge_outcome.created,
                edges_updated=edge_outcome.updated,
                entities_deleted=entities_deleted,
                edges_deleted=edges_deleted,
                stale_metadata_removed=stale_metadata_removed,
                moves_detected=len(applied_moves),
                moves=applied_moves,
                files_walled=collection_skips.walled,
                files_unsupported=collection_skips.unsupported,
                mass_deletion_refused=mass_deletion_refused,
                warnings=validation_warnings,
                errors=errors if errors else None,
            )
        )


__all__ = [
    "collect_files",
    "create_error",
    "ingest_directory",
    "parse_file_for_batch",
    "parse_file_sync",
]
