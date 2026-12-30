"""
Ingestion Types - Data Classes for Ingestion Operations
========================================================

Pure data carriers for ingestion statistics, validation results, and errors.
No logic, no dependencies on service implementations.

Extracted from unified_ingestion_service.py for separation of concerns.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.models.relationship_names import RelationshipName


@dataclass(frozen=True)
class ChunkSource:
    """Content popped off a body-chunked entity pre-upsert (batch door).

    For entity types with ``chunks_body_content`` set (PathStep, Ku), content
    lives on the :Content node, never the :Entity node, so the batch engine
    pops it before the bulk upsert and threads it here — keyed by entity
    uid — to the post-persist chunk step
    (``UnifiedIngestionService._chunk_entity_content``). Empty ``content``
    is threaded too: the chunk step's empty-body branch clears any stale
    :Content subtree from a prior non-empty ingest (ADR-074).
    """

    content: str
    file_format: str  # "markdown" | "yaml"
    source_path: str


@dataclass
class IngestionStats:
    """Statistics from an ingestion operation."""

    total_files: int = 0
    successful: int = 0
    failed: int = 0
    nodes_created: int = 0
    nodes_updated: int = 0
    relationships_created: int = 0
    duration_seconds: float = 0.0
    # Skip-reason bookkeeping (G10): files the scan saw but did not process —
    # walled = supported files excluded by the vault wall (allowlist/staging/
    # symlink); unsupported = non-hidden files with unsupported extensions.
    files_walled: int = 0
    files_unsupported: int = 0
    # Surfaced-but-non-fatal problems (e.g. dangling relationship targets).
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] | None = None


@dataclass
class ValidationResult:
    """
    Result from dry-run validation of a file or directory.

    Allows previewing what would be ingested without writing to Neo4j.
    Use validate_file() or validate_directory() for dry-run validation.
    """

    valid: bool
    file_path: str
    entity_type: str  # EntityType/NonEntityDomain value for JSON serialization
    uid: str
    title: str | None = None
    format: str = "unknown"  # "markdown" or "yaml"
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Preview of prepared data (without actually ingesting)
    prepared_data: dict[str, Any] | None = None
    # Relationship targets that would be created
    relationship_targets: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class DirectoryValidationResult:
    """Result from validating a directory of files."""

    total_files: int = 0
    valid_files: int = 0
    invalid_files: int = 0
    results: list[ValidationResult] = field(default_factory=list)
    duration_seconds: float = 0.0

    @property
    def all_valid(self) -> bool:
        """Check if all files are valid."""
        return self.invalid_files == 0 and self.total_files > 0


@dataclass
class RelationshipValidationResult:
    """
    Result from validating relationship targets.

    Checks that all UIDs referenced in connections actually exist in Neo4j.
    Use validate_relationship_targets() before ingestion to catch missing targets.
    """

    valid: bool
    total_references: int = 0
    valid_references: int = 0
    missing_references: int = 0
    # Missing targets grouped by source entity UID
    missing_by_entity: dict[str, list[str]] = field(default_factory=dict)
    # All missing UIDs (unique)
    missing_uids: set[str] = field(default_factory=set)
    # Warnings (e.g., "ku.prereq referenced by 3 entities but does not exist")
    warnings: list[str] = field(default_factory=list)

    def add_missing(self, source_uid: str, missing_target: str) -> None:
        """Add a missing relationship target."""
        if source_uid not in self.missing_by_entity:
            self.missing_by_entity[source_uid] = []
        self.missing_by_entity[source_uid].append(missing_target)
        self.missing_uids.add(missing_target)
        self.missing_references += 1


@dataclass
class IncrementalStats:
    """
    Statistics from an incremental ingestion operation.

    Extends IngestionStats with incremental-ingestion-specific metrics.
    """

    total_files: int = 0
    files_checked: int = 0
    files_skipped: int = 0  # Unchanged files
    files_ingested: int = 0  # Actually processed
    files_failed: int = 0
    # The mass-deletion valve fired (``DeletionReconciliation.mass_deletion_refused``):
    # every tracked file vanished at once, or a majority would be deleted in one
    # run. Deletions were refused; the refusal text is in ``warnings``. Carried
    # as a flag too because a consumer that must HOLD on it (the vault
    # retirement sweep) cannot key on prose.
    mass_deletion_refused: bool = False
    nodes_created: int = 0
    nodes_updated: int = 0
    relationships_created: int = 0
    duration_seconds: float = 0.0
    # Breakdown by skip reason
    skipped_unchanged: int = 0
    skipped_hash_match: int = 0
    # Edge-YAML writes, split by what the upsert actually did (the create flag
    # is MERGE's own, not an inference). Unchanged edge files are filtered on
    # hash before parsing, so these count author action: a new edge file, an
    # edited one, or a forced re-ingest. Standalone Edge YAMLs only —
    # relationships declared in entity frontmatter are relationships_created.
    edges_created: int = 0  # new Edge YAMLs: relationship created
    edges_updated: int = 0  # re-written Edge YAMLs: existing relationship refreshed
    # Deletion propagation (vault file deleted -> graph entity/edge deleted)
    entities_deleted: int = 0
    edges_deleted: int = 0  # deleted Edge YAMLs: relationship removed
    stale_metadata_removed: int = 0  # moved/renamed files: old tracking row only
    # Every rename that kept its entity: the move pre-pass's matches (tracker
    # row rewritten, uid-less identity preserved) and the renames the
    # moved/stale split kept (the new file claims the old uid).
    moves_detected: int = 0
    moves: list[str] = field(default_factory=list)  # vault-relative "old → new" lines
    # Skip-reason bookkeeping (G10): files the scan saw but did not process —
    # walled = supported files excluded by the vault wall (allowlist/staging/
    # symlink); unsupported = non-hidden files with unsupported extensions.
    files_walled: int = 0
    files_unsupported: int = 0
    # Surfaced-but-non-fatal problems: dangling relationship targets
    # (validate_targets), per-line extraction errors that did not fail the file.
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] | None = None

    # Compatibility properties to match IngestionStats interface
    @property
    def successful(self) -> int:
        """Alias for files_ingested - matches IngestionStats interface."""
        return self.files_ingested

    @property
    def failed(self) -> int:
        """Alias for files_failed - matches IngestionStats interface."""
        return self.files_failed


@dataclass
class DeletionReconciliation:
    """Outcome of vault-deletion reconciliation (incremental/smart modes).

    A tracked file missing from disk means the vault author deleted it; the
    corresponding graph entity (or, for Edge YAMLs, the relationship) is
    deleted. Moved/renamed files (same identity still claimed by a file that
    exists) lose only their stale tracking row.
    """

    entities_deleted: int = 0
    edges_deleted: int = 0
    stale_metadata_removed: int = 0
    # Renames the moved/stale split kept, as ``old → new`` lines (vault-relative).
    renames: list[str] = field(default_factory=list)
    # Safety valves: every tracked file under the directory vanished at once
    # (unmounted vault, sync wipe), OR a majority of tracked files would be
    # deleted in one sync (threshold valve). Deletion is refused; counts stay
    # zero.
    mass_deletion_refused: bool = False
    # Human-readable refusal message (set iff mass_deletion_refused) — merged
    # into IncrementalStats.warnings by callers so the refusal reaches the
    # vault sync UI/API instead of hiding in a log line.
    refusal_warning: str | None = None
    # Owner-scoped deletion (descriptor-governed syncs): tracked entities whose
    # user_uid differs from the syncing vault's owner are SKIPPED (entity and
    # tracking row both survive) and reported here — one message per file —
    # so the anomaly is surfaced instead of another user's data being deleted.
    ownership_mismatches: list[str] = field(default_factory=list)
    # A tracked file gone from its path while a file this sync refused claims its
    # identity (moved and, in the same edit, given a value the write refuses): the
    # entity and its row are KEPT and reported here, one message per file, so the
    # next sync decides again once that file is fixed.
    kept_for_refused: list[str] = field(default_factory=list)
    # What was deleted because another file was moved over its file, one line each: the
    # path still holds a file, so no list of deleted files would name it.
    overwritten_deleted: list[str] = field(default_factory=list)
    # Gone rows kept because a file could not be stored (``DeletionPlan.
    # held_for_unstored``): the entities kept and their rows' files, the files that
    # could not be stored (absolute paths), and the one line telling the person
    # which file to fix.
    held_entity_uids: list[str] = field(default_factory=list)
    held_file_paths: list[str] = field(default_factory=list)
    unstored_file_paths: list[str] = field(default_factory=list)
    hold_warning: str | None = None
    # The goals a deleted task or event, or a deleted CONTRIBUTES_TO_GOAL Edge YAML,
    # took a contribution from — captured before the delete, announced by the caller.
    goals_losing_contributions: list[str] = field(default_factory=list)
    # The goals a deleted habit file, or a deleted SUPPORTS_GOAL Edge YAML, took a
    # supporting habit from — captured before the delete, announced by the caller.
    goals_losing_habits: list[str] = field(default_factory=list)
    # An Edge-YAML delete that failed after earlier deletes committed: the run stops
    # there, and the caller reports this as a reconciliation error. Carried on the
    # outcome rather than as a failed Result so the committed deletes' counts and
    # goals still reach the caller.
    failure: str | None = None

    @property
    def warnings(self) -> list[str]:
        """The lines a person reads, which every caller adds to ``IncrementalStats.warnings``."""
        lines = [*self.ownership_mismatches, *self.kept_for_refused, *self.overwritten_deleted]
        return lines + [line for line in (self.hold_warning, self.refusal_warning) if line]


@dataclass(frozen=True)
class PlannedEntityDeletion:
    """One tracked entity row that deletion reconciliation would delete.

    ``file_path`` is the absolute tracked path (the execute phase keys backend
    deletes on it); ``display_path`` is the vault-relative rendering (#525
    sanitization policy) — the ONLY form that may reach user-facing surfaces —
    and, for an entity whose file was overwritten, names the entity.
    ``content_hash`` is the last-ingested SHA-256 — the move-detection
    pre-pass matches it against new files' on-disk hashes to turn a pure
    rename into a tracker-row rewrite instead of a delete+create.
    """

    file_path: str
    entity_uid: str
    display_path: str
    content_hash: str | None = None


@dataclass(frozen=True)
class PlannedEdgeDeletion:
    """One tracked Edge-YAML row whose relationship would be deleted."""

    file_path: str
    from_uid: str
    to_uid: str
    rel_type: RelationshipName
    display_path: str


@dataclass(frozen=True)
class DeletionPlan:
    """Read-only classification of what deletion reconciliation WOULD do.

    Produced by ``IngestionTracker.plan_deletions`` (pure classification —
    no delete is executed); consumed by ``reconcile_deletions`` (execute
    phase) and by the vault sync preview. Every guard ``plan_deletions`` applies
    (pattern scope, the wall, the moved/stale split, the refused-claimant hold,
    both mass-deletion valves, owner scope, edge parseability, the unstored-file
    hold) is already applied here; the refused-claimant hold keeps rows only for
    the write's refusals, which the preview does not have.
    """

    entity_deletions: tuple[PlannedEntityDeletion, ...] = ()
    edge_deletions: tuple[PlannedEdgeDeletion, ...] = ()
    # Moved/renamed files: only the stale tracking row goes (absolute paths).
    stale_file_paths: tuple[str, ...] = ()
    # The stale rows whose identity exactly one collected file claims, and that file.
    renames: tuple[FileRename, ...] = ()
    # Unparseable edge identities: tracking row cleaned, graph untouched.
    unparseable_edge_file_paths: tuple[str, ...] = ()
    ownership_mismatches: tuple[str, ...] = ()
    # Gone rows whose identity a file this sync refused claims: entity and row kept.
    kept_for_refused: tuple[str, ...] = ()
    # Gone rows kept because a file could not be stored, which may be one of them
    # renamed: the entity and Edge deletions of files gone from disk wait until it is
    # stored or removed. One that names a uid at a tracked path holds only that
    # entity's. ``unstored_file_paths`` are those
    # files (absolute paths); ``hold_warning`` names them to the person.
    held_for_unstored: tuple[PlannedEntityDeletion | PlannedEdgeDeletion, ...] = ()
    unstored_file_paths: tuple[str, ...] = ()
    hold_warning: str | None = None
    mass_deletion_refused: bool = False
    refusal_warning: str | None = None


def move_line(
    display_old: str,
    display_new: str,
    similarity: float | None = None,
    *,
    same_title: bool = False,
) -> str:
    """How a sync report and its preview name one rename: ``old → new`` (vault-relative).

    A similarity match adds its score; a title match adds ``(same title)``.
    """
    line = f"{display_old} → {display_new}"
    if same_title:
        return f"{line} (same title)"
    return line if similarity is None else f"{line} (similarity {similarity:.2f})"


@dataclass(frozen=True)
class FileMove:
    """One rename the move-detection pre-pass matched, keeping the entity's uid.

    A gone tracked path and a new untracked file matched — an exact content
    hash 1:1 (pure rename), a mutual-best lexical similarity (a note renamed
    and edited in one sync), or the same title (a personal Activity file
    renamed and edited) — so the tracker row moves ``old_path → new_path``
    under the SAME ``entity_uid``: the node, its edges, and ``created_at``
    all survive the rename. ``IngestionTracker.plan_moves`` finds it without
    writing; ``detect_and_apply_moves`` rewrites the row. Absolute paths key
    the tracker; ``display_*`` are the vault-relative renderings (#525) for
    user-facing surfaces. ``content_hash`` is the new file's SHA-256 and
    ``authored_edges`` the old row's edge fingerprint — both carried onto the
    rewritten row. ``similarity`` is the Jaccard score for a similarity
    match, ``None`` otherwise; ``same_title`` marks a title match.
    """

    old_path: str
    new_path: str
    entity_uid: str
    display_old: str
    display_new: str
    content_hash: str = ""
    authored_edges: tuple[str, ...] = ()
    similarity: float | None = None
    same_title: bool = False

    @property
    def line(self) -> str:
        return move_line(
            self.display_old, self.display_new, self.similarity, same_title=self.same_title
        )


@dataclass(frozen=True)
class MovePlan:
    """The renames the move-detection pre-pass matched (exact hash, similarity, title).

    ``warnings``: a pass that failed while the others' pairs stand (the title read).
    """

    moves: tuple[FileMove, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class TrackerProjection:
    """The tracker as a sync will have it after its move pre-pass and ingest.

    A dry run has no rows for the files the sync's ingest has yet to write, and
    still has the rows the move pre-pass would rewrite. ``rewritten_from``: the
    old paths of the planned moves (their rows move to the new path).
    ``new_rows``: ``(canonical path, identity)`` for each row the ingest will
    write, replacing any row at that path — the identity the file names by
    itself, or a planned move's uid; ``None`` when the sync mints it, so the
    row counts and claims nothing. The kept rows of what the ingest overwrites
    follow from ``new_rows`` (``IngestionTracker._overwritten_rows``).
    """

    rewritten_from: frozenset[str] = frozenset()
    new_rows: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True)
class FileRename:
    """A gone tracked path whose identity one collected file claims: a rename.

    The uid-based moved/stale split keeps the entity (only the old row is
    cleaned); this names where it went. Absolute ``old_path``/``new_path``;
    ``display_*`` vault-relative.
    """

    old_path: str
    new_path: str
    display_old: str
    display_new: str

    @property
    def line(self) -> str:
        return move_line(self.display_old, self.display_new)


@dataclass(frozen=True)
class ParseVerdicts:
    """What a directory sync's parse stage says of each file, before any write.

    ``refusals`` maps a refused file to its ``IngestionError`` dict.
    ``identities`` maps an accepted file to the identity its ingest writes to
    its tracker row — an entity's uid, an Edge file's ``edge_identity`` —
    when the file names it by itself; a UserEntry with no authored or periodic
    uid names none (its uid is the tracker's or a fresh mint). ``unwritten``:
    every file whose ingest writes no tracker row — each refused file, whatever
    the cause, and a UserEntry its door refuses for a reason that is not its
    content (a sync error, not an ignore). A
    refusal that depends on graph state (an owner gate, a uid another type
    holds, a teacher's qualification, a frontmatter target, the UserEntry
    create checks) is decided only by the write, so it is in none of these.
    """

    # boundary: IngestionError.to_dict rows
    refusals: dict[Path, dict[str, Any]] = field(default_factory=dict)
    identities: dict[Path, str] = field(default_factory=dict)
    unwritten: set[Path] = field(default_factory=set)


@dataclass
class IngestionError:
    """
    Rich error context for debugging ingestion failures.

    Provides detailed information about what went wrong, where, and how to fix it.
    """

    file: str
    error: str
    stage: str  # format_detection, parsing, type_detection, validation, preparation, ingestion
    error_type: str = "unknown"  # validation, parse, format, system, exception
    entity_type: str | None = None  # If we got far enough to detect it
    line_number: int | None = None  # For YAML/markdown parse errors
    column: int | None = None  # For YAML parse errors
    field: str | None = None  # For validation errors (which field failed)
    suggestion: str | None = None  # Helpful hint for fixing

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        result: dict[str, Any] = {
            "file": self.file,
            "error": self.error,
            "stage": self.stage,
            "error_type": self.error_type,
        }
        if self.entity_type:
            result["entity_type"] = self.entity_type
        if self.line_number is not None:
            result["line_number"] = self.line_number
        if self.column is not None:
            result["column"] = self.column
        if self.field:
            result["field"] = self.field
        if self.suggestion:
            result["suggestion"] = self.suggestion
        return result

    def __str__(self) -> str:
        """Human-readable error string."""
        parts = [f"{self.file}: {self.error}"]
        if self.line_number:
            parts.append(f"(line {self.line_number})")
        if self.entity_type:
            parts.append(f"[{self.entity_type}]")
        parts.append(f"@ {self.stage}")
        return " ".join(parts)


__all__ = [
    "DeletionPlan",
    "FileMove",
    "FileRename",
    "MovePlan",
    "ParseVerdicts",
    "TrackerProjection",
    "DeletionReconciliation",
    "DirectoryValidationResult",
    "IngestionError",
    "IngestionStats",
    "PlannedEdgeDeletion",
    "PlannedEntityDeletion",
    "RelationshipValidationResult",
    "IncrementalStats",
    "ValidationResult",
    "move_line",
]
