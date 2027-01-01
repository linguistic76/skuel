"""
Ingestion Tracker - Incremental Ingestion State Management
==========================================================

Tracks file ingestion state in Neo4j for incremental operations.
Enables delta ingestion by detecting changed files based on content hash and mtime.

Key Design Decisions:
- Content hash (SHA-256) for definitive change detection
- File mtime as fast pre-filter before hash computation
- IngestionMetadata nodes stored in Neo4j alongside entity nodes
- Supports both "incremental" and "smart" ingestion modes

Usage:
    tracker = IngestionTracker(backend)

    # Check which files need ingestion
    result = await tracker.get_ingestion_metadata(file_paths)
    metadata = result.value if result.is_ok else {}
    files_to_ingest = [f for f in files if tracker.needs_ingestion(f, metadata.get(str(f)))]

    # After successful ingestion, update metadata
    await tracker.update_ingestion_metadata(file_path, entity_uid, content_hash)
"""

import hashlib
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.constants import MASS_DELETION_MAX_FRACTION, MASS_DELETION_MIN_COUNT
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, UserUID
from core.models.user_entry.user_entry import PERIODIC_NOTE_KINDS
from core.services.ingestion.config import is_ingestible_path
from core.services.ingestion.detector import (
    authored_uid,
    detect_entity_type,
    is_edge_type,
    is_non_entity_note,
    read_document,
)
from core.services.ingestion.move_detection import (
    MoveCandidate,
    NewFileCandidate,
    match_moves_by_hash,
    match_moves_by_similarity,
)
from core.services.ingestion.parser import check_file_size, parse_markdown
from core.services.ingestion.types import (
    DeletionPlan,
    DeletionReconciliation,
    FileMove,
    FileRename,
    MovePlan,
    PlannedEdgeDeletion,
    PlannedEntityDeletion,
    TrackerProjection,
)
from core.services.ingestion.vault_policy import (
    MINTED_IDENTITY_TYPES,
    TrackedIdentity,
    keeps_tracked_uid,
)
from core.utils.logging import get_logger
from core.utils.path_display import display_path
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import as_utc
from core.utils.uid_grammar import GENERATED_UID

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.ports.ingestion_protocols import IngestionBackendOperations
    from core.services.ingestion.config import SyncAllowlist

logger = get_logger("skuel.services.ingestion.ingestion_tracker")

# Edge files are tracked in IngestionMetadata like entity files, with the
# relationship identity encoded in the entity_uid slot. The prefix tells
# reconciliation to delete a relationship instead of a node.
EDGE_UID_PREFIX = "edge:"
_EDGE_IDENTITY_SEP = "|"


def edge_identity(from_uid: str, rel_type: str, to_uid: str) -> str:
    """Encode an edge's identity for the IngestionMetadata entity_uid slot."""
    return f"{EDGE_UID_PREFIX}{from_uid}{_EDGE_IDENTITY_SEP}{rel_type}{_EDGE_IDENTITY_SEP}{to_uid}"


def parse_edge_identity(identity: str) -> tuple[str, str, str] | None:
    """Decode (from_uid, rel_type, to_uid) from an edge identity string."""
    if not identity.startswith(EDGE_UID_PREFIX):
        return None
    parts = identity[len(EDGE_UID_PREFIX) :].split(_EDGE_IDENTITY_SEP)
    if len(parts) != 3 or not all(parts):
        return None
    return parts[0], parts[1], parts[2]


# The file_mtime of a pending tracker row — one whose file must be re-ingested on
# its next sync (``IngestionTracker._pending_row``, ``mark_pending``). No real file carries the epoch as its mtime.
PENDING_MTIME = 0.0

# The end of a kept row's path (``IngestionTracker._overwritten_rows``). No tracked
# file's path ends so: each ends in an extension the ingest reads.
_OVERWRITTEN = " (overwritten)"


def _file_of(row_path: str) -> str:
    """The file a tracker row stands for: its path, or the overwritten file of a kept row."""
    return row_path.rpartition("/")[0] if row_path.endswith(_OVERWRITTEN) else row_path


def _shown(row: Mapping[str, Any], directory: Path) -> str:  # boundary: tracker row
    """How a person reads a gone row: its file, or what an overwritten file held."""
    row_path, uid = str(row["file_path"]), str(row["entity_uid"])
    shown = display_path(_file_of(row_path), directory)
    if _file_of(row_path) == row_path:
        return shown
    return f"{' '.join(parse_edge_identity(uid) or [uid])} (its file {shown} was overwritten)"


def _has_left(
    holder: Mapping[str, Any],  # boundary: tracker row
    stamped: Mapping[str, str | None],
    read: Collection[str],
) -> bool:
    """Whether a row's file no longer holds the row's uid: it is gone, or names another.

    ``stamped``: the uid each file stored now is given. ``read``: the files this sync
    read; one it did not store is asked what it names. No other file is opened (the
    vault's wall may close it, or this run's pattern leave it out), and one that cannot
    tell has not left. Nor has a non-entity note: the preview does not judge one.
    """
    path, uid = str(holder["file_path"]), str(holder["entity_uid"])
    named = stamped.get(path)
    if named is None:
        if not Path(path).exists(follow_symlinks=False):
            return True
        if path not in read or is_non_entity_note(Path(path)):
            return False
        named = authored_uid(read_document(Path(path), as_text=True))
    return named is not None and named != uid


#: The warning a person reads when the move pass's title read fails (the cause is logged).
TITLE_PASS_FAILED = (
    "Move detection by title failed; a renamed Activity file may be treated as "
    "delete + create this sync"
)

# metadata.entry_kind values that derive a periodic uid in
# build_user_entry_request — such files never honor a prior (rewritten) uid.
# The vocabulary is the model's PERIODIC_NOTE_KINDS (one list, no drift).


#: How many file names one hold line lists before "and N more".
_HOLD_LINE_NAMES = 3


def _named(paths: Sequence[str]) -> str:
    """``a.md``, ``a.md and b.md``, ``a.md, b.md, c.md and 2 more``."""
    shown = list(paths[:_HOLD_LINE_NAMES])
    rest = len(paths) - len(shown)
    if rest:
        return f"{', '.join(shown)} and {rest} more"
    if len(shown) == 1:
        return shown[0]
    return f"{', '.join(shown[:-1])} and {shown[-1]}"


def deletion_hold_warning(held: Sequence[str], unstored: Sequence[str]) -> str:
    """The one line a sync and its preview give for the unstored-file hold.

    ``held``: the gone files whose deletion waits; ``unstored``: the files
    that could not be stored, which the person fixes or removes (both
    vault-relative).
    """
    held_part = held[0] if len(held) == 1 else f"{len(held)} files ({_named(held)})"
    which = "it" if len(unstored) == 1 else "either" if len(unstored) == 2 else "any of them"
    target = "that file" if len(held) == 1 else "one of them"
    fix = "it" if len(unstored) == 1 else "them"
    return (
        f"deletion held for {held_part} until {_named(unstored)} can be stored — "
        f"{which} may be {target}, renamed; fix or remove {fix} and sync again"
    )


def _may_be_renamed(file_path: str, root: Path, wall_folders: frozenset[str] | None) -> bool:
    """Whether a gone tracked file may have been renamed, rather than walled.

    Not when the file is still at its path (walled where it is), and not when it
    lies under a top-level folder the agent's wall does not open this sync
    (``wall_folders``; ``None`` where no wall was read): that file was walled,
    not renamed, whichever refresh swept it from the mirror. The unstored-file
    hold keeps only such a file's deletion, and the title pass pairs only such a
    file.
    """
    path = Path(file_path)
    if path.exists(follow_symlinks=False):
        return False
    if wall_folders is None or not path.is_relative_to(root):
        return True
    return path.relative_to(root).parts[0] in wall_folders


def _similarity_candidate_content(file_path: Path) -> str | None:
    """Resolve a new file's comparison content — ``None`` if not a candidate.

    A similarity rewrite is only safe when the file will actually HONOR the
    rewritten row's uid, i.e. when it routes through the user-entry pipeline
    and passes ``build_user_entry_request``'s prior-uid hard gates (Codex
    #618). A file that would ignore the prior uid (authored ``uid:``,
    derived periodic uid, non-user_entry ``type:``) must not be matched: ingestion would re-stamp the row with
    its own uid — or fuse the note into the gone node's identity — while
    deletion reconciliation no longer sees the old path, orphaning the gone
    node. Exclusion falls back to delete+create, the safe failure.

    Deliberately mirrored here are ONLY the conditions that change which
    uid a *successful* ingest honors — not ingestion's full validation
    (pipeline/status/audience/ownership, some DB-dependent). A gated-in
    file that then FAILS ingest is a designed-for state, not a hole: the
    rewritten row's pending mark forces a retry (and the file's error is
    re-reported) every sync; fixing the file ingests with the preserved
    identity, and deleting it leaves the uid unclaimed so reconciliation
    deletes the gone node normally (Codex #618 round 6, considered).

    For candidates, the returned content is resolved the way ingestion
    resolves it — explicit frontmatter ``content:`` wins (key presence, not
    truthiness), else the markdown body — because the gone node's ``content``
    is the RESOLVED body: comparing raw file text would dilute the score
    with frontmatter noise. Unparseable / oversized files, non-mapping
    frontmatter, and empty resolved content return ``None``.
    """
    parsed = parse_markdown(file_path)
    if parsed.is_error:
        return None
    frontmatter, body = parsed.value
    if not isinstance(frontmatter, dict):
        # Valid-YAML-but-not-a-mapping frontmatter (e.g. a list): the file
        # will fail ingestion's own validation — never a move destination.
        return None
    if not isinstance(frontmatter.get("type", ""), str):
        return None  # malformed type value — ingestion's detection would choke
    try:
        detected = detect_entity_type(frontmatter, file_path)
    except ValueError:
        # THE detector's own verdict, not an approximation: undetectable or
        # ADR-054-retired types (je_input/je_output/exercise_submission —
        # which EntityType.from_string would happily alias back to
        # USER_ENTRY) will fail ingestion's detection, so a rewritten row
        # pointing at such a file could never be honored.
        return None
    if detected is not EntityType.USER_ENTRY:
        return None
    # Mirror the prior-uid gate exactly: build_user_entry_request honors the
    # tracker's uid for every vault note without an authored uid (a bare or
    # empty ``uid:`` is none) — a declared exercise included, since a vault
    # note is always a living draft (R9) — so such a file is safe to bridge.
    if frontmatter.get("uid"):
        return None
    metadata = frontmatter.get("metadata")
    if isinstance(metadata, dict) and metadata.get("entry_kind") in PERIODIC_NOTE_KINDS:
        return None
    content = frontmatter.get("content", body)
    text = "" if content is None else str(content)
    return text if text.strip() else None


def _file_move(
    row: MoveCandidate,
    new_file: NewFileCandidate,
    directory: Path,
    *,
    similarity: float | None,
    same_title: bool = False,
) -> FileMove:
    """One matched rename, as the plan reports it and the rewrite applies it."""
    return FileMove(
        old_path=row.file_path,
        new_path=new_file.file_path,
        entity_uid=row.entity_uid,
        display_old=display_path(_file_of(row.file_path), directory),
        display_new=display_path(new_file.file_path, directory),
        content_hash=new_file.content_hash,
        authored_edges=row.authored_edges,
        similarity=similarity,
        same_title=same_title,
    )


#: The types the title pass pairs: the six Activity types, each a type a uid-less
#: personal file takes its tracked uid for (``MINTED_IDENTITY_TYPES``). LifePath is
#: minted too but not an Activity: a renamed one is not paired by its title.
_TITLE_PASS_TYPES: frozenset[EntityType] = frozenset(
    entity_type for entity_type in MINTED_IDENTITY_TYPES if entity_type.is_activity()
)


def _activity_title(file_path: Path) -> tuple[tuple[EntityType, str], bool] | None:
    """A new file's Activity type and title, and whether it may take a gone row's uid.

    ``None`` unless the file's frontmatter (or YAML document) reads as one of the six
    Activity types with a ``title:`` that is a non-blank string — not ``name:``, not
    the file name, not a value YAML reads as a date. Every such file counts toward a
    tie; it may take the uid (the second item) only with no ``uid`` key, which a
    personal vault refuses and the parse would not read past (the similarity pass's
    rule: never bridge to a file that would not take the row's uid).
    """
    data = read_document(file_path)
    if data is None or is_edge_type(data):
        return None
    if not isinstance(data.get("type", ""), str):
        return None  # malformed type value — ingestion's detection would choke
    try:
        detected = detect_entity_type(data, file_path)
    except ValueError:
        return None
    if not isinstance(detected, EntityType) or detected not in _TITLE_PASS_TYPES:
        return None
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    return (detected, title), "uid" not in data


def _matches_pattern(path_str: str, pattern: str) -> bool:
    """Mirror collect_files() pattern semantics for tracked-row filtering.

    Reconciliation must not delete outside the run's requested scope — a
    *.md-scoped run has no authority over tracked YAML files (and out-of-scope
    rows would dodge the mass-deletion valve).
    """
    if pattern in ("*", "**/*"):
        return True
    name = Path(path_str).name
    if pattern.endswith((".md", ".yaml", ".yml")):
        return fnmatch(name, pattern)
    return fnmatch(Path(path_str).stem, pattern)


@dataclass
class FileIngestionMetadata:
    """Ingestion state for a single file."""

    file_path: str
    content_hash: str  # SHA-256 of file content
    file_mtime: float  # File modification timestamp (Unix epoch)
    last_ingested_at: datetime
    entity_uid: EntityUID
    # Frontmatter edge fingerprint stamped at the last ingest — the
    # ``rel_type|direction|target_uid`` keys of every edge the file's registered
    # relationship fields declared (``authored_edge_fingerprint``). Empty for
    # Edge YAML rows and for rows stamped before the fingerprint existed.
    authored_edges: list[str] = field(default_factory=list)


@dataclass
class IngestionDecision:
    """Result of ingestion decision for a file."""

    file_path: Path
    needs_ingestion: bool
    reason: str  # "new", "pending", "modified", "hash_changed", "unchanged"
    existing_metadata: FileIngestionMetadata | None = None


@dataclass(frozen=True)
class _GoneRowClassification:
    """Gone-row classification shared by ``plan_deletions`` and the move pre-pass.

    Pattern scope, collectible check, moved/stale split, and owner-scope
    filtering are applied here; the mass-deletion valves are NOT — they are
    deletion-only safety devices, applied by ``plan_deletions`` on top. The
    move pre-pass must see candidates even when a whole-folder rename makes
    every old path physically vanish (the case the physical-existence valve
    reads as "unmounted vault"; for MOVES the disambiguating evidence is the
    new files on disk, which an unmounted vault cannot produce).
    """

    all_tracked: list[dict[str, Any]]
    stale_rows: list[dict[str, Any]]
    # The stale rows whose identity exactly one collected file claims.
    renames: list[FileRename]
    # Owner-filtered entity delete candidates (edge rows split out).
    entity_rows: list[dict[str, Any]]
    edge_rows: list[dict[str, Any]]
    ownership_mismatches: list[str]
    # The gone rows a file refused this sync claims, kept, one message per file.
    kept_for_refused: list[str] = field(default_factory=list)


class IngestionTracker:
    """
    Track ingestion state in Neo4j for incremental operations.

    Stores IngestionMetadata nodes with file path, content hash, and timestamps.
    Used by ingest_directory() to skip unchanged files.
    """

    def __init__(self, backend: IngestionBackendOperations) -> None:
        """
        Initialize ingestion tracker.

        Args:
            backend: Typed backend for ingestion persistence
        """
        self.backend = backend
        self.logger = logger

    @staticmethod
    def _canonical(file_path: Path) -> str:
        """Canonical absolute path string — THE key form for IngestionMetadata.

        Metadata written with relative paths (direct service calls with a
        relative directory) would be invisible to deletion reconciliation,
        which queries by absolute directory prefix. Resolving at the tracker
        boundary keeps storage, lookup, and reconciliation in one form.
        """
        return str(file_path.resolve())

    @staticmethod
    def _pending_row(
        canonical_path: str,
        entity_uid: str,
        content_hash: str,
        authored_edges: Sequence[str] | None,
    ) -> dict[str, str | float | list[str] | None]:
        """A tracker row marked pending — ``file_mtime`` is ``PENDING_MTIME``.

        ``needs_ingestion`` always re-ingests a pending row, so the file is
        re-processed on its next sync — under the row's uid, which prior-uid
        resolution reads. The row keeps the file's real content hash, so move
        detection still recognises the file if it is renamed before then.
        ``authored_edges=None`` keeps the fingerprint the row already has.
        """
        return {
            "file_path": canonical_path,
            "content_hash": content_hash,
            "file_mtime": PENDING_MTIME,
            "entity_uid": entity_uid,
            "authored_edges": None if authored_edges is None else list(authored_edges),
        }

    async def mark_pending(
        self, file_path: Path, *, written_hash: str | None = None
    ) -> Result[None]:
        """Have the next sync read a file SKUEL has just written into, whatever its bytes.

        The row keeps its last-ingested ``content_hash`` (so an undo + rename
        still matches on the pre-write bytes) and optionally records
        ``written_hash`` (the post-write SHA-256, so a rename without undo also
        matches by exact hash). Only the mtime and ``written_hash`` of the row
        at this path are set: which entity it names is the ingest's to say,
        never the writer's. A file with no row gets none, and is read as a new
        file is.

        Backend: IngestionBackend.mark_ingestion_metadata.
        """
        return await self.backend.mark_ingestion_metadata(
            self._canonical(file_path), PENDING_MTIME, written_hash=written_hash or None
        )

    async def _overwritten_rows(
        self, stamped: Mapping[str, str | None], read: Iterable[Path]
    ) -> Result[list[dict[str, Any]]]:  # boundary: tracker rows
        """The kept rows of the entities whose files other tracked files were moved over.

        A row is found by its path, so the stamp of a file moved over a tracked one
        gives that path's row its own uid, and nothing would name the entity the path
        held. That entity keeps its row, fingerprint included, at a path under the
        file's own, where no file can be. To every reader it is a gone file's row, so
        ``plan_deletions`` decides it with the guards of any deletion, on this sync or,
        while one of them keeps it, on a later one.

        Only for a file moved: the uid the path takes had a row at another path, and
        every such file has left it (``_has_left``). An entity whose file was given a
        new uid in place, or was overwritten by a copy or by a file never tracked, gets
        no row, and stays in the graph.

        ``stamped``: the uid each path is given (``None``: one the sync mints), for
        every file of the sync at once: a holder's own new uid must be seen before its
        row is replaced. ``read``: the files the sync read (``_has_left``).

        Backend (reads only): IngestionBackend.get_ingestion_metadata /
        get_ingestion_metadata_by_uids.
        """
        rows = await self.backend.get_ingestion_metadata(sorted(stamped))
        if rows.is_error:
            return Result.fail(rows)
        replaced = [
            (row, uid)
            for row in rows.value or []
            if (uid := stamped[str(row["file_path"])]) is not None and uid != row["entity_uid"]
        ]
        if not replaced:
            return Result.ok([])
        holders = await self.backend.get_ingestion_metadata_by_uids(
            sorted({uid for _, uid in replaced})
        )
        if holders.is_error:
            return Result.fail(holders)
        read_paths = {self._canonical(path) for path in read}
        kept: list[dict[str, Any]] = []
        for row, uid in replaced:
            path = str(row["file_path"])
            left = [
                _has_left(holder, stamped, read_paths)
                for holder in holders.value or []
                if holder["entity_uid"] == uid and _file_of(str(holder["file_path"])) != path
            ]
            if left and all(left):
                kept.append({**row, "file_path": f"{path}/{row['entity_uid']}{_OVERWRITTEN}"})
        return Result.ok(kept)

    async def _upsert(
        self,
        items: list[dict[str, Any]],  # boundary: tracker rows
        read: Iterable[Path] = (),
    ) -> Result[list[dict[str, Any]]]:
        """Write rows and, in the one statement, the kept rows of what they overwrite.

        Backend: ``_overwritten_rows``'s reads / update_ingestion_metadata.
        """
        kept = await self._overwritten_rows(
            {str(item["file_path"]): str(item["entity_uid"]) for item in items}, read
        )
        if kept.is_error:
            return Result.fail(kept)
        return await self.backend.update_ingestion_metadata([*items, *kept.value])

    async def ensure_constraints(self) -> Result[None]:
        """
        Ensure Neo4j constraints exist for IngestionMetadata nodes.

        Creates unique constraint on file_path for fast lookups.
        """
        result = await self.backend.ensure_tracker_constraints()
        if result.is_error:
            self.logger.error(
                "Failed to create IngestionMetadata constraint",
                extra={
                    "error_message": str(result.error),
                },
            )
            return Result.fail(result)
        return Result.ok(None)

    async def get_ingestion_metadata(
        self, file_paths: list[Path]
    ) -> Result[dict[str, FileIngestionMetadata]]:
        """
        Fetch existing ingestion metadata from Neo4j for given files.

        Args:
            file_paths: List of file paths to query

        Returns:
            Result containing dict mapping file path strings to FileIngestionMetadata
        """
        if not file_paths:
            return Result.ok({})

        path_strings = [self._canonical(fp) for fp in file_paths]

        result = await self.backend.get_ingestion_metadata(path_strings)

        if result.is_error:
            self.logger.error(
                "Failed to fetch ingestion metadata",
                extra={
                    "file_count": len(file_paths),
                    "error_message": str(result.error),
                },
            )
            return Result.fail(result)

        result_map: dict[str, FileIngestionMetadata] = {}
        for record in result.value:
            # Handle datetime - Neo4j returns neo4j.time.DateTime
            last_ingested = record["last_ingested_at"]
            if getattr(type(last_ingested), "__module__", "") == "neo4j.time":
                last_ingested = as_utc(last_ingested.to_native())

            metadata = FileIngestionMetadata(
                file_path=record["file_path"],
                content_hash=record["content_hash"],
                file_mtime=record["file_mtime"],
                last_ingested_at=last_ingested,
                entity_uid=record["entity_uid"],
                # Null on a row stamped before the fingerprint existed — nothing
                # to diff against, so that file's first re-ingest retracts nothing.
                authored_edges=[str(key) for key in (record.get("authored_edges") or [])],
            )
            result_map[record["file_path"]] = metadata

        self.logger.debug(
            f"Retrieved ingestion metadata for {len(result_map)}/{len(file_paths)} files"
        )
        return Result.ok(result_map)

    async def get_authored_edges(
        self,
        file_paths: list[Path],
        *,
        uids_by_path: Mapping[str, str] | None = None,
    ) -> Result[dict[str, list[str]]]:
        """The frontmatter edge fingerprint each file's tracker row carries.

        Keyed by ``str(file_path)`` exactly as passed — the caller's own key
        form — so the batch door can look up prior fingerprints by the path
        strings it already holds. A row stamped before the fingerprint existed
        maps to an empty list: nothing was recorded, so nothing can be
        retracted for it on this ingest.

        A file with NO row maps to an empty list too, and so does one whose
        row names another uid than ``uids_by_path`` gives it: that row is of
        the file it was moved over, whose edges are not its own — unless a row
        for its uid exists whose own file is gone. That row is the moved-from
        row of a rename and an edit landing in one ingest (the directory
        door's move pre-pass claims neither a file with no matchable body nor
        one at a path with a row, and the single-file door has no pre-pass at
        all), so its fingerprint is the prior: the edges the file dropped in
        the same sync as the rename are retracted, not kept. A same-uid row
        whose file still exists is a duplicate-uid conflict, not a move, and
        is never borrowed.

        Backend: IngestionBackend.get_ingestion_metadata,
        IngestionBackend.get_ingestion_metadata_by_uids.
        """
        meta_result = await self.get_ingestion_metadata(file_paths)
        if meta_result.is_error:
            return Result.fail(meta_result)
        rows = meta_result.value
        for file_path in file_paths:
            uid = (uids_by_path or {}).get(str(file_path))
            row = rows.get(self._canonical(file_path))
            if uid and row is not None and row.entity_uid != uid:
                del rows[self._canonical(file_path)]  # the file this one was moved over
        fingerprints = {
            str(file_path): (
                list(row.authored_edges)
                if (row := rows.get(self._canonical(file_path))) is not None
                else []
            )
            for file_path in file_paths
        }
        if not uids_by_path:
            return Result.ok(fingerprints)

        unrowed = {
            str(file_path): uid
            for file_path in file_paths
            if rows.get(self._canonical(file_path)) is None
            and (uid := uids_by_path.get(str(file_path)))
        }
        if not unrowed:
            return Result.ok(fingerprints)

        by_uid_result = await self.backend.get_ingestion_metadata_by_uids(
            sorted(set(unrowed.values()))
        )
        if by_uid_result.is_error:
            return Result.fail(by_uid_result)
        moved_from: dict[str, set[str]] = {}
        for record in by_uid_result.value:
            if Path(str(record["file_path"])).exists():
                continue  # a live file claiming the uid is a conflict, not a move
            moved_from.setdefault(str(record["entity_uid"]), set()).update(
                str(key) for key in (record.get("authored_edges") or [])
            )
        for key, uid in unrowed.items():
            if uid in moved_from:
                fingerprints[key] = sorted(moved_from[uid])
        return Result.ok(fingerprints)

    async def tracked_uid_paths(self, uids: list[str]) -> Result[dict[str, frozenset[str]]]:
        """The canonical paths of the files whose tracker rows hold each of ``uids``.

        A kept row's is the overwritten file's own path, so a file put back there finds
        its uid held nowhere else. A uid no row holds is absent.

        Backend: IngestionBackend.get_ingestion_metadata_by_uids.
        """
        if not uids:
            return Result.ok({})
        rows = await self.backend.get_ingestion_metadata_by_uids(uids)
        if rows.is_error:
            return Result.fail(rows)
        paths: dict[str, set[str]] = {}
        for row in rows.value or []:
            paths.setdefault(str(row["entity_uid"]), set()).add(_file_of(str(row["file_path"])))
        return Result.ok({uid: frozenset(found) for uid, found in paths.items()})

    async def update_ingestion_metadata(
        self,
        file_path: Path,
        entity_uid: EntityUID,
        content_hash: str,
        authored_edges: Sequence[str] = (),
    ) -> Result[None]:
        """
        Update ingestion metadata after successful ingestion.

        Uses MERGE for idempotent upsert.

        Args:
            file_path: Path to the ingested file
            entity_uid: UID of the entity created/updated
            content_hash: SHA-256 hash of file content
            authored_edges: The file's frontmatter edge fingerprint
                (``authored_edge_fingerprint``) — what the next ingest diffs
                its declaration against. Empty for files that author no edges.
        """
        try:
            file_mtime = file_path.stat().st_mtime
        except OSError as e:
            self.logger.error(
                "Failed to stat file for ingestion metadata update",
                extra={
                    "file_path": str(file_path),
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )
            return Result.fail(
                Errors.system(
                    "Failed to stat file for ingestion metadata update",
                    exception=e,
                    file_path=str(file_path),
                )
            )

        result = await self._upsert(
            [
                {
                    "file_path": self._canonical(file_path),
                    "content_hash": content_hash,
                    "file_mtime": file_mtime,
                    "entity_uid": entity_uid,
                    "authored_edges": list(authored_edges),
                }
            ]
        )

        if result.is_error:
            self.logger.error(
                "Failed to update ingestion metadata",
                extra={
                    "file_path": str(file_path),
                    "entity_uid": entity_uid,
                    "error_message": str(result.error),
                },
            )
            return Result.fail(result)

        return Result.ok(None)

    async def update_ingestion_metadata_batch(
        self,
        updates: Sequence[tuple[Path, str, str, Sequence[str]]],
        pending: Sequence[tuple[Path, str, Sequence[str] | None]] = (),
        read: Iterable[Path] = (),
    ) -> Result[int]:
        """
        Batch update ingestion metadata for multiple files.

        More efficient than individual updates for large ingestion operations.

        Args:
            updates: List of (file_path, entity_uid, content_hash,
                authored_edges) tuples — ``authored_edges`` is the file's
                frontmatter edge fingerprint (empty for Edge YAML rows and
                for files that author no edges).
            pending: (file_path, entity_uid, authored_edges) of each file whose
                entity persisted but whose ingest must be retried (its frozen
                copy was not filed, its extraction failed, its vault edit was
                refused): stamped normally it would be skipped, and with no
                row the uid a first sync minted would be lost (``_pending_row``).
            read: The files the sync read (``_has_left``).

        Returns:
            Result with count of rows written, kept rows included. A failure
            wrote none, a pending file that cannot be hashed included.
        """
        items: list[dict[str, Any]] = []  # boundary: tracker rows
        for file_path, entity_uid, content_hash, authored_edges in updates:
            try:
                file_mtime = file_path.stat().st_mtime
                items.append(
                    {
                        "file_path": self._canonical(file_path),
                        "entity_uid": entity_uid,
                        "content_hash": content_hash,
                        "file_mtime": file_mtime,
                        "authored_edges": list(authored_edges),
                    }
                )
            except OSError:
                # File may have been deleted/moved during ingestion
                continue
        for file_path, entity_uid, edges in pending:
            try:
                content_hash = self.compute_file_hash(file_path)
            except OSError as e:
                return Result.fail(Errors.system("Failed to hash a file to retry", exception=e))
            items.append(
                self._pending_row(self._canonical(file_path), entity_uid, content_hash, edges)
            )

        if not items:
            return Result.ok(0)

        result = await self._upsert(items, read)

        if result.is_error:
            self.logger.error(
                "Failed to batch update ingestion metadata",
                extra={
                    "batch_size": len(items),
                    "error_message": str(result.error),
                },
            )
            return Result.fail(result)

        records = result.value
        updated_count = records[0]["updated"] if records else 0
        return Result.ok(updated_count)

    async def delete_ingestion_metadata(self, file_paths: list[Path]) -> Result[int]:
        """
        Delete ingestion metadata for removed files.

        Call this when files are deleted from the vault.

        Args:
            file_paths: List of file paths to delete metadata for

        Returns:
            Result with count of deleted records
        """
        if not file_paths:
            return Result.ok(0)

        result = await self.backend.delete_ingestion_metadata(
            [self._canonical(fp) for fp in file_paths]
        )

        if result.is_error:
            self.logger.error(
                "Failed to delete ingestion metadata",
                extra={
                    "file_count": len(file_paths),
                    "error_message": str(result.error),
                },
            )
            return Result.fail(result)

        records = result.value
        deleted_count = records[0]["deleted"] if records else 0
        return Result.ok(deleted_count)

    async def _classify_gone_rows(
        self,
        directory: Path,
        pattern: str = "*",
        *,
        allowlist: SyncAllowlist | None = None,
        owner_uid: UserUID | None = None,
        owner_only: bool = False,
        projection: TrackerProjection | None = None,
        held: Mapping[str, Sequence[str]] | None = None,
        new_files: Sequence[Path] = (),
    ) -> Result[_GoneRowClassification | None]:
        """Shared gone-row classification — the valve-free half of ``plan_deletions``.

        Applies pattern scope, the collectible check (``is_ingestible_path`` —
        wall symmetry with ``collect_files``), the moved/stale split (uid still
        claimed by a collectible file → stale row, entity survives), the hold
        (``held``: each uid a file this sync refused claims, with that file's
        paths — a gone row with one of them keeps its row and its entity), the
        entity/edge split, and the owner-scope filter (fail-closed: an owner
        lookup error fails the run rather than falling through to an unscoped
        delete). ``owner_only`` (a personal vault) narrows that filter to the
        vault owner's own nodes: a live node nobody owns — shared content a
        legacy row still names — is kept and reported too, since a personal
        vault never authors shared content (ADR-070 Decision 11); a row whose
        node is already gone still clears. Returns ``None`` when nothing is
        tracked in scope or nothing is gone.

        ``projection`` (a dry run's): the tracker as the sync will have it after
        its move pre-pass and ingest — the rewritten rows leave, the new rows
        arrive, and with them the kept rows of what they overwrite — so the
        moved/stale split, and the valves ``plan_deletions`` applies over
        ``all_tracked``, see what the sync's reconciliation sees.
        A stale row whose identity exactly one collectible file claims is a
        rename, reported in ``renames``.

        Deliberately does NOT apply the mass-deletion valves: those protect
        DELETION. The move pre-pass consumes this classification too, and must
        see candidates even when a whole-folder rename makes every old path
        vanish at once — the physical-existence valve reads that as an
        unmounted vault, but a real unmount produces no new files to match, so
        move detection stays inert there without the valve (Codex #617).

        Backend (reads only): IngestionBackend.get_tracked_files_under /
        get_entity_owner_uids, and for a projection ``_overwritten_rows``'s.
        """
        # Trailing separator so /vault/a never matches /vault/abc.
        prefix = str(directory.resolve()).rstrip("/") + "/"
        tracked_result = await self.backend.get_tracked_files_under(prefix)
        if tracked_result.is_error:
            return Result.fail(tracked_result)

        all_tracked = tracked_result.value or []
        if projection is not None:
            new_rows = dict(projection.new_rows)
            kept_rows = await self._overwritten_rows(new_rows, new_files)
            if kept_rows.is_error:
                return Result.fail(kept_rows)
            replaced = projection.rewritten_from | new_rows.keys()
            all_tracked = [row for row in all_tracked if str(row["file_path"]) not in replaced] + [
                {"file_path": new_path, "entity_uid": identity}
                for new_path, identity in new_rows.items()
            ]
            all_tracked += kept_rows.value
        tracked = [
            row for row in all_tracked if _matches_pattern(_file_of(str(row["file_path"])), pattern)
        ]
        if not tracked:
            return Result.ok(None)

        def _collectible(row: dict[str, Any]) -> bool:
            # Survives iff collect_files would still collect it: on disk AND not
            # excluded by the vault wall (staging floor / allowlist).
            path = Path(str(row["file_path"]))
            return path.exists() and is_ingestible_path(path, allowlist)

        collectible_paths = {str(row["file_path"]) for row in all_tracked if _collectible(row)}
        # "gone" = deleted from disk OR now walled — both are retracted.
        gone = [row for row in tracked if str(row["file_path"]) not in collectible_paths]
        if not gone:
            return Result.ok(None)

        # Identities still claimed by a file that would still be collected =
        # moves/renames to an allowed location (covers duplicate edge files too).
        # Claims are checked against ALL tracked rows, not just the pattern scope —
        # an identity owned by an out-of-scope allowed file must survive.
        claimants: dict[str, set[str]] = {}
        for row in all_tracked:
            # A projected row whose uid the sync mints claims nothing.
            if str(row["file_path"]) in collectible_paths and row["entity_uid"] is not None:
                claimants.setdefault(str(row["entity_uid"]), set()).add(str(row["file_path"]))
        stale_rows = [row for row in gone if str(row["entity_uid"]) in claimants]
        delete_rows = [row for row in gone if str(row["entity_uid"]) not in claimants]
        # A file this sync refused claims the identity — moved, and in the same
        # edit given a value the write refuses, it was never stamped, so it claims
        # nothing above. Neither row nor entity goes: the next sync, reading the
        # fixed file, finds the rename, and reading it unfixed, holds it again.
        kept_for_refused: list[str] = []
        if held:
            for row in delete_rows:
                refused_paths = held.get(str(row["entity_uid"]))
                if refused_paths is None:
                    continue
                claimed_by = ", ".join(display_path(path, directory) for path in refused_paths)
                kept_for_refused.append(
                    f"deletion skipped for {_shown(row, directory)}: "
                    f"entity {row['entity_uid']} is claimed by "
                    f"{claimed_by or 'a file'}, which this sync refused — fix that file "
                    "and sync again"
                )
            delete_rows = [row for row in delete_rows if str(row["entity_uid"]) not in held]
        renames: list[FileRename] = []
        for row in stale_rows:
            paths = claimants[str(row["entity_uid"])]
            if len(paths) != 1:
                continue  # two files claim one identity: a duplicate, not a rename
            (new_path,) = paths
            old_file = _file_of(str(row["file_path"]))
            if old_file == new_path:
                continue  # an overwritten file put back where it was
            renames.append(
                FileRename(
                    old_path=str(row["file_path"]),
                    new_path=new_path,
                    display_old=display_path(old_file, directory),
                    display_new=display_path(new_path, directory),
                )
            )

        entity_rows = [
            row for row in delete_rows if not str(row["entity_uid"]).startswith(EDGE_UID_PREFIX)
        ]
        edge_rows = [
            row for row in delete_rows if str(row["entity_uid"]).startswith(EDGE_UID_PREFIX)
        ]

        ownership_mismatches: list[str] = []
        if owner_uid is not None and entity_rows:
            owners_result = await self.backend.get_entity_owner_uids(
                [str(row["entity_uid"]) for row in entity_rows]
            )
            if owners_result.is_error:
                # Fail the run rather than fall through to an UNSCOPED delete —
                # the guard must fail closed.
                return Result.fail(owners_result)
            owner_by_uid = {
                str(rec["uid"]): str(rec["user_uid"]) for rec in owners_result.value or []
            }
            foreign_uids = {uid for uid, owner in owner_by_uid.items() if owner != str(owner_uid)}
            shared_uids: set[str] = set()
            if owner_only:
                unowned = [
                    str(row["entity_uid"])
                    for row in entity_rows
                    if str(row["entity_uid"]) not in owner_by_uid
                ]
                if unowned:
                    live_result = await self.backend.get_live_entity_uids(unowned)
                    if live_result.is_error:
                        return Result.fail(live_result)
                    shared_uids = {str(rec["uid"]) for rec in live_result.value or []}
            kept = foreign_uids | shared_uids
            if kept:
                skipped = [row for row in entity_rows if str(row["entity_uid"]) in kept]
                entity_rows = [row for row in entity_rows if str(row["entity_uid"]) not in kept]
                # Mismatch rows surface in the sync UI/API — render paths
                # relative to the sync root; the log below keeps absolutes.
                for row in skipped:
                    whose = (
                        "is shared content, which a personal vault never deletes"
                        if str(row["entity_uid"]) in shared_uids
                        else "belongs to a different user than this vault's owner"
                    )
                    ownership_mismatches.append(
                        f"deletion skipped for {_shown(row, directory)}: "
                        f"entity {row['entity_uid']} {whose} — resolve ownership before deleting"
                    )
                self.logger.warning(
                    "Deletion reconciliation: skipped %d entity deletion(s) under %s "
                    "not owned by the vault owner %s: %s",
                    len(skipped),
                    directory,
                    owner_uid,
                    ", ".join(str(row["file_path"]) for row in skipped),
                )

        return Result.ok(
            _GoneRowClassification(
                all_tracked=all_tracked,
                stale_rows=stale_rows,
                renames=renames,
                entity_rows=entity_rows,
                edge_rows=edge_rows,
                ownership_mismatches=ownership_mismatches,
                kept_for_refused=kept_for_refused,
            )
        )

    def _unstored_files(
        self,
        files: Sequence[Path],
        all_tracked: Sequence[Mapping[str, Any]],  # boundary: tracker rows
        *,
        owner_only: bool,
    ) -> dict[str, str | None]:
        """The files a sync read and did not store, each with the uid it can be a gone file of.

        ``None``: any gone file. That is each file at a path with no row, and a file at a
        tracked path that names no uid: it cannot be read, its ``uid:`` line holds no uid,
        or it is a personal vault's (``owner_only``), which authors none. A tracked path's
        file that names one can be only the file that had it, so an ordinary mistake in a
        file still at its own path, under its own uid, is no gone file. One with no
        ``uid:`` line, and an Edge file, carries no entity's uid and is not listed.

        A tracked file was stored when its bytes are the ones its row names. A dry run's
        projected row names none, and stands for a file the sync will store; a file not
        on disk was not read.
        """
        row_by_path = {str(row["file_path"]): row for row in all_tracked}
        unstored: dict[str, str | None] = {}
        for path in sorted({self._canonical(file) for file in files}):
            file_path = Path(path)
            row = row_by_path.get(path)
            if row is not None:
                stored_hash = row.get("content_hash")
                if not stored_hash or not file_path.exists():
                    continue
                try:
                    if self.compute_file_hash(file_path) == stored_hash:
                        continue
                except OSError:
                    pass  # A file nobody can read was not stored.
            if is_non_entity_note(file_path):
                continue
            fields = read_document(file_path, as_text=True)
            if row is None or owner_only or fields is None:
                unstored[path] = None
            elif "uid" in fields and not is_edge_type(fields):
                unstored[path] = authored_uid(fields)
        return unstored

    async def plan_deletions(
        self,
        directory: Path,
        pattern: str = "*",
        *,
        allowlist: SyncAllowlist | None = None,
        owner_uid: UserUID | None = None,
        owner_only: bool = False,
        projection: TrackerProjection | None = None,
        held: Mapping[str, Sequence[str]] | None = None,
        new_files: Sequence[Path] = (),
        wall_folders: frozenset[str] | None = None,
    ) -> Result[DeletionPlan]:
        """
        Classify what deletion reconciliation WOULD do — read-only.

        The planning half of ``reconcile_deletions``: performs the full
        classification (pattern scope, collectible check, moved/stale split,
        both mass-deletion valves, owner-scope filtering, edge parseability)
        and returns a :class:`DeletionPlan` without deleting anything. Reads
        only: tracked rows (``get_tracked_files_under``), on-disk existence,
        and — when ``owner_uid`` is set — entity owners
        (``get_entity_owner_uids``). Display paths in the plan are rendered
        vault-relative against ``directory`` (#525 sanitization policy).

        The guards:
        - **Pattern scope**: only tracked files matching the run's pattern are
          DELETED — a *.md-scoped run never deletes tracked YAML entities.
        - **Moved/renamed files**: if the same entity_uid is still claimed by
          ANY tracked file that would still be collected (existing AND allowed),
          only the stale tracking row is removed — the entity survives.
        - **Overwritten file**: the entity of a file another tracked file was
          moved over keeps a row where no file can be (``_overwritten_rows``).
          It is a gone file's to every guard here; its ``display_path`` names the
          entity, since the path still holds a file.
        - **Refused claimant** (``held``, the write's refusals): if a file
          this sync refused claims the entity_uid (a move whose edit the write
          refused, so the file was never stamped), the row and the entity both
          survive and the file is reported (``kept_for_refused``). A file refused
          before any write claims through the last guard below.
        - **Mass-deletion safety valve (GLOBAL)**: an unmounted vault or sync
          wipe makes EVERY tracked file physically vanish — so the valve checks
          PHYSICAL existence of all tracked files (independent of the wall: a
          mounted vault whose files are merely walled is still mounted and we DO
          want to purge those rows). If none physically exist, deletion is refused
          and a warning logged. A real full-vault teardown is an explicit admin
          operation, not a watcher side effect.
        - **Mass-deletion safety valve (THRESHOLD)**: evaluated AFTER the
          moved/stale split so vault reorganizations (identities re-claimed by
          new paths) never trip it. Refuses when at least
          ``MASS_DELETION_MIN_COUNT`` entities/edges would be deleted AND they
          exceed ``MASS_DELETION_MAX_FRACTION`` of ALL tracked files under the
          directory — deleting all-but-one file must not wipe the graph in one
          sync. Refusals surface via ``refusal_warning``; escape hatch: delete
          explicitly via the ingestion dashboard, or sync in smaller batches.
        - **Wall symmetry**: "would be collected" uses ``is_ingestible_path`` —
          the exact predicate ``collect_files`` applies — so ingestion and
          retraction never disagree.
        - **Owner scope** (``owner_uid``, descriptor-governed syncs): a tracked
          user-owned node (:Entity ``user_uid``, :Group ``owner_uid``,
          :Expense ``user_uid`` — every shape the delete query removes) whose
          owner differs from the syncing vault's owner is never deleted — the
          row and node both survive and the mismatch is reported
          (``ownership_mismatches``). Path prefix alone decided deletion before
          per-user vault roots; this closes the cross-owner hole for legacy
          rows and misconfigured roots. SHARED curriculum (ownerless) and Edge
          YAMLs (relationships carry no owner) stay path-scoped — except that
          with ``owner_only`` (a personal vault) a live ownerless node is kept
          as well (``_classify_gone_rows``).

        - **Unstored file** (``new_files``, ADR-070 amendments 2026-12-21 and
          2026-12-30): a file that could not be stored may be a gone file,
          renamed: a syntax error names no uid, and a personal file never
          authors one. Each of
          ``new_files`` that holds no tracker row when the plan is made (in
          ``projection``, for a dry run) and is not a non-entity note
          (``is_non_entity_note``) is such a file; while one exists, every entity
          and Edge deletion of a file gone from disk is held (``held_for_unstored``,
          rows and entities kept, ``hold_warning`` naming the files to fix). So is
          one at a tracked path, whose bytes are not its row's (a gone file moved
          over it), but where it names a uid it holds that uid's deletion alone
          (``_unstored_files``). A file
          still at its path but walled (consent withdrawn, the allowlist narrowed)
          is no renamed file and is retracted as without the hold; so is a file
          under a top-level folder the agent's wall does not open this sync
          (``wall_folders``, the ``local_agent`` mirror's: ``None`` where no wall
          was read), however long ago a refresh swept it. Applied after
          the valves, so they and the metadata-only cleanup decide exactly as
          without it. The hold ends on the first sync where every such file is
          stored, or removed.

        ``projection`` (a dry run's): the tracker as the sync will have it after
        its move pre-pass and ingest — see ``_classify_gone_rows``.

        Backend (reads only): IngestionBackend.get_tracked_files_under /
        get_entity_owner_uids.
        """
        classification_result = await self._classify_gone_rows(
            directory,
            pattern,
            allowlist=allowlist,
            owner_uid=owner_uid,
            owner_only=owner_only,
            projection=projection,
            held=held,
            new_files=new_files,
        )
        if classification_result.is_error:
            return Result.fail(classification_result)
        classification = classification_result.value
        if classification is None:
            return Result.ok(DeletionPlan())

        all_tracked = classification.all_tracked
        stale_rows = classification.stale_rows
        entity_rows = classification.entity_rows
        edge_rows = classification.edge_rows
        ownership_mismatches = list(classification.ownership_mismatches)

        # Mass-deletion valve is PHYSICAL-existence only (mount detection), so a
        # wall change that leaves files on disk still purges them.
        physically_present = [row for row in all_tracked if Path(str(row["file_path"])).exists()]
        if not physically_present:
            # Refusal warnings surface in the sync UI/API — say "this vault",
            # never the absolute directory (host-path leak). The log keeps it.
            warning = (
                f"Deletion reconciliation refused: all {len(all_tracked)} tracked "
                "files in this vault are missing — looks like an unmounted "
                "vault or sync wipe, not authoring. Delete explicitly via the "
                "ingestion dashboard if intended."
            )
            self.logger.warning("%s [vault root: %s]", warning, directory)
            return Result.ok(DeletionPlan(mass_deletion_refused=True, refusal_warning=warning))

        # Split edge rows by parseability up front: an unparseable identity only
        # ever gets its tracking row cleaned (metadata-only, no graph data), so
        # it is classified BEFORE the threshold valve and never counted by it.
        deletable_edges: list[PlannedEdgeDeletion] = []
        unparseable_edge_paths: list[str] = []
        for row in edge_rows:
            parsed = parse_edge_identity(str(row["entity_uid"]))
            rel_type = RelationshipName.from_string(parsed[1]) if parsed else None
            if parsed is None or rel_type is None:
                # Unparseable identity — plan a tracking-row-only cleanup.
                self.logger.warning(
                    "Edge deletion skipped (unparseable identity %r) for %s — "
                    "removing tracking row only",
                    row["entity_uid"],
                    row["file_path"],
                )
                unparseable_edge_paths.append(str(row["file_path"]))
                continue
            deletable_edges.append(
                PlannedEdgeDeletion(
                    file_path=str(row["file_path"]),
                    from_uid=parsed[0],
                    to_uid=parsed[2],
                    rel_type=rel_type,
                    display_path=_shown(row, directory),
                )
            )

        # Threshold mass-deletion valve (Kody #524: placed after every
        # metadata-only path). It counts ONLY rows that would actually delete
        # graph data — owner-filtered entity rows plus parseable edge rows —
        # so vault reorganizations (stale rows), foreign-owned skips, and
        # malformed edges never inflate the ratio, and a refusal still leaves
        # all metadata-only cleanup done. The floor keeps small vaults /
        # small cleanups friction-free; the fraction catches a majority wipe
        # (e.g. deleting all-but-one file, which slips past the
        # physical-existence valve above).
        # A kept row whose entity has a file again is no second tracked file.
        refusal_warning: str | None = None
        graph_delete_count = len(entity_rows) + len(deletable_edges)
        tracked_count = len(all_tracked) - sum(
            str(row["file_path"]).endswith(_OVERWRITTEN) for row in stale_rows
        )
        if (
            graph_delete_count >= MASS_DELETION_MIN_COUNT
            and graph_delete_count / tracked_count > MASS_DELETION_MAX_FRACTION
        ):
            refusal_warning = (
                f"Deletion reconciliation refused: {graph_delete_count} of "
                f"{tracked_count} tracked files in this vault would be "
                "deleted in one sync — that majority wipe looks like data loss, "
                "not authoring. Delete explicitly via the ingestion dashboard, "
                "or sync in smaller batches."
            )
            self.logger.warning("%s [vault root: %s]", refusal_warning, directory)

        entity_deletions = tuple(
            PlannedEntityDeletion(
                file_path=str(row["file_path"]),
                entity_uid=str(row["entity_uid"]),
                display_path=_shown(row, directory),
                content_hash=(str(row["content_hash"]) if row.get("content_hash") else None),
            )
            for row in entity_rows
        )
        edge_deletions = tuple(deletable_edges)
        held_for_unstored: tuple[PlannedEntityDeletion | PlannedEdgeDeletion, ...] = ()
        unstored: list[str] = []
        hold_warning: str | None = None
        if (entity_deletions or edge_deletions) and (
            claims := self._unstored_files(new_files, all_tracked, owner_only=owner_only)
        ):
            # A walled file is no renamed file: one still at its own path (consent
            # withdrawn, the allowlist narrowed), or one under a folder the agent's
            # wall does not open, is retracted as ever.
            root = directory.resolve()
            claimed = set(claims.values())
            holds_any = None in claimed
            held_entities = [
                p
                for p in entity_deletions
                if (holds_any or p.entity_uid in claimed)
                and _may_be_renamed(p.file_path, root, wall_folders)
            ]
            held_edges = [
                p
                for p in edge_deletions
                if holds_any and _may_be_renamed(p.file_path, root, wall_folders)
            ]
            held_for_unstored = (*held_entities, *held_edges)
            held_paths = {p.file_path for p in held_for_unstored}
            entity_deletions = tuple(p for p in entity_deletions if p.file_path not in held_paths)
            edge_deletions = tuple(p for p in edge_deletions if p.file_path not in held_paths)
            # The files that hold something, which the one line names.
            held_uids = {p.entity_uid for p in held_entities}
            unstored = [
                path
                for path, uid in claims.items()
                if (uid is None and held_for_unstored) or uid in held_uids
            ]
        if unstored:
            hold_warning = deletion_hold_warning(
                sorted({planned.display_path for planned in held_for_unstored}),
                [display_path(path, directory) for path in unstored],
            )
            self.logger.warning("%s [vault root: %s]", hold_warning, directory)

        return Result.ok(
            DeletionPlan(
                entity_deletions=entity_deletions,
                edge_deletions=edge_deletions,
                stale_file_paths=tuple(str(row["file_path"]) for row in stale_rows),
                renames=tuple(classification.renames),
                unparseable_edge_file_paths=tuple(unparseable_edge_paths),
                ownership_mismatches=tuple(ownership_mismatches),
                kept_for_refused=tuple(classification.kept_for_refused),
                held_for_unstored=held_for_unstored,
                unstored_file_paths=tuple(unstored),
                hold_warning=hold_warning,
                mass_deletion_refused=refusal_warning is not None,
                refusal_warning=refusal_warning,
            )
        )

    async def plan_moves(
        self,
        directory: Path,
        files_to_process: list[Path],
        pattern: str = "*",
        *,
        allowlist: SyncAllowlist | None = None,
        owner_uid: UserUID | None = None,
        owner_only: bool = False,
        wall_folders: frozenset[str] | None = None,
    ) -> Result[MovePlan]:
        """Content-hash move detection, read-only: which uid-less renames a sync bridges.

        A uid-less vault file's identity is path-keyed (#616), so a rename is
        a new path — without this pass the sync mints a fresh uid at the new
        path and deletion reconciliation deletes the old node, losing the
        uid, grounding edges, manual/MOC links, and ``created_at``. A pure
        rename preserves content, so the old row and the new file share a
        SHA-256: each unambiguous 1:1 match is a :class:`FileMove`, which
        ``detect_and_apply_moves`` turns into a tracker-row rewrite (old path
        → new path, SAME uid). The sync preview calls this half alone, so it
        reports the moves a sync would make without making them.

        Three matching strategies in sequence. **Exact hash** catches pure
        renames. **Lexical similarity** over the exact pass's residual
        catches a note renamed and edited in the same sync: the gone node's
        last-ingested body (``UserEntry.content``) is compared against each new
        markdown file's resolved on-disk content (word-shingle Jaccard), and
        only a MUTUAL best match at or above
        ``SIMILARITY_MOVE_THRESHOLD`` is matched — annotated with its score.
        **Same title** over what is left, in a personal vault only, catches a
        personal Activity file renamed and edited: a gone row whose node is the
        owner's Activity of that title and a new file of that type and title,
        each the only one (``_detect_title_moves``; ``wall_folders`` is read by
        this pass alone). Safety rails:
        - only a row whose uid is in the generated shape is a source: a uid
          in the authored shape is the file's own (its ``uid:`` line, or its
          file name), so the new file claims it — or does not — by itself,
          and the uid-based moved/stale split decides the rename. Bridging
          one would put the old uid on the new path's row, which the ingest
          then overwrites with the file's own uid, stranding the old node
          with no row;
        - ambiguity (2+ candidates sharing a hash, or a tied similarity
          top score) → skip, delete+create;
        - trivial content (empty / whitespace-only) → never matched;
        - only rows whose uid names a live node are matched (mirrors #616;
          for similarity the content fetch itself is the live-node proof);
        - foreign-owned rows never qualify (shared owner-scope filter).

        Move-source candidates come from ``_classify_gone_rows`` — the same
        valve-free classification ``plan_deletions`` builds on — so a move can
        only ever REDUCE the delete set. The mass-deletion valves deliberately
        do NOT gate this pass (Codex #617): a whole-folder rename makes every
        old path vanish at once, which the physical-existence valve reads as
        an unmounted vault — but a real unmount produces no new files to
        match, so move detection is naturally inert there, while a genuine
        reorganization gets its identities preserved.

        Backend (reads only): IngestionBackend.get_tracked_files_under (via the
        shared classification) / get_live_entity_uids / get_entity_contents /
        get_rename_identities.
        """
        if not files_to_process:
            return Result.ok(MovePlan())

        classification_result = await self._classify_gone_rows(
            directory, pattern, allowlist=allowlist, owner_uid=owner_uid, owner_only=owner_only
        )
        if classification_result.is_error:
            return Result.fail(classification_result)
        classification = classification_result.value
        if classification is None:
            return Result.ok(MovePlan())

        candidates = [
            MoveCandidate(
                file_path=str(row["file_path"]),
                entity_uid=str(row["entity_uid"]),
                content_hash=str(row["content_hash"]),
                authored_edges=tuple(str(key) for key in (row.get("authored_edges") or [])),
                written_hash=str(row["written_hash"]) if row.get("written_hash") else None,
            )
            for row in classification.entity_rows
            if row.get("content_hash")
            and GENERATED_UID.fullmatch(str(row["entity_uid"])) is not None
        ]
        if not candidates:
            return Result.ok(MovePlan())

        # New files = files this sync will process that have NO tracker row
        # (identity unclaimed). Queried directly — not derived from the smart-
        # mode "changed" flags — so force runs classify identically.
        meta_result = await self.get_ingestion_metadata(files_to_process)
        if meta_result.is_error:
            return Result.fail(meta_result)
        tracked_paths = set(meta_result.value)

        new_files: list[NewFileCandidate] = []
        for file_path in files_to_process:
            canonical = self._canonical(file_path)
            if canonical in tracked_paths:
                continue
            if check_file_size(file_path).is_error:
                # Over the limit the parse refuses it, so it is read by nothing.
                continue
            try:
                data = file_path.read_bytes()
            except OSError:
                continue
            if not data.strip():
                # Trivial content: empty-note hash collisions are meaningless.
                continue
            new_files.append(
                NewFileCandidate(
                    file_path=canonical,
                    content_hash=hashlib.sha256(data).hexdigest(),
                )
            )
        if not new_files:
            return Result.ok(MovePlan())

        match = match_moves_by_hash(candidates, new_files)
        for message in match.ambiguous:
            self.logger.info("Move detection: %s", message)

        moves: list[FileMove] = []
        if match.pairs:
            # Live-node guard (mirrors #616): a stale row pointing at a deleted
            # node is not a move source.
            live_result = await self.backend.get_live_entity_uids(
                [pair.row.entity_uid for pair in match.pairs]
            )
            if live_result.is_error:
                return Result.fail(live_result)
            live_uids = {str(record["uid"]) for record in live_result.value or []}

            for pair in match.pairs:
                if pair.row.entity_uid not in live_uids:
                    self.logger.info(
                        "Move detection: skipping %s → %s — entity %s no longer exists",
                        pair.row.file_path,
                        pair.new_file.file_path,
                        pair.row.entity_uid,
                    )
                    continue
                moves.append(_file_move(pair.row, pair.new_file, directory, similarity=None))

        similarity_result = await self._detect_similarity_moves(
            match.residual_rows, match.residual_files, directory
        )
        if similarity_result.is_error:
            return Result.fail(similarity_result)
        moves.extend(similarity_result.value)

        if owner_only and owner_uid is not None:
            paired_rows = {move.old_path for move in similarity_result.value}
            paired_files = {move.new_path for move in similarity_result.value}
            title_result = await self._detect_title_moves(
                tuple(row for row in match.residual_rows if row.file_path not in paired_rows),
                tuple(f for f in match.residual_files if f.file_path not in paired_files),
                directory,
                owner_uid,
                wall_folders,
            )
            if title_result.is_error:
                # The other passes' pairs stand; only the title pairs are lost. The
                # diagnostic goes to the log, never into the warning a person reads.
                self.logger.warning("Move detection by title failed: %s", title_result.error)
                return Result.ok(MovePlan(moves=tuple(moves), warnings=(TITLE_PASS_FAILED,)))
            moves.extend(title_result.value)

        return Result.ok(MovePlan(moves=tuple(moves)))

    async def detect_and_apply_moves(
        self,
        directory: Path,
        files_to_process: list[Path],
        pattern: str = "*",
        *,
        allowlist: SyncAllowlist | None = None,
        owner_uid: UserUID | None = None,
        owner_only: bool = False,
        wall_folders: frozenset[str] | None = None,
    ) -> Result[MovePlan]:
        """The move pre-pass: apply each rename ``plan_moves`` matches.

        Each :class:`FileMove` becomes a tracker-row rewrite (old path → new
        path, SAME uid), after which the ingest keeps the uid
        (``_resolve_prior_user_entry_uid``, ``personal_file_uid``) and
        reconciliation sees no row for the old path (no deletion).

        MUST run after ``files_to_process`` is collected and BEFORE both the
        ingestion loop and deletion reconciliation — later, and the new path
        has already minted a fresh uid or the old node is already gone.

        The rewritten row is marked pending (``PENDING_MTIME``): the
        current run's ingest re-stamps it on success, and if that ingest
        fails the next sync re-processes the file instead of hash-skipping a
        node whose path metadata never updated.

        Backend: ``plan_moves``'s reads / update_ingestion_metadata /
        delete_ingestion_metadata.
        """
        plan_result = await self.plan_moves(
            directory,
            files_to_process,
            pattern,
            allowlist=allowlist,
            owner_uid=owner_uid,
            owner_only=owner_only,
            wall_folders=wall_folders,
        )
        if plan_result.is_error:
            return Result.fail(plan_result)
        for move in plan_result.value.moves:
            rewrite_result = await self._rewrite_move_row(move)
            if rewrite_result.is_error:
                return Result.fail(rewrite_result)
        return plan_result

    async def _detect_similarity_moves(
        self,
        residual_rows: tuple[MoveCandidate, ...],
        residual_files: tuple[NewFileCandidate, ...],
        directory: Path,
    ) -> Result[list[FileMove]]:
        """Similarity pass over the exact-hash residual (rename + edit in one sync).

        Comparison source is the gone node's own last-ingested body
        (``UserEntry.content`` — already in the graph, no new storage) vs each
        new markdown file's resolved on-disk content; scoring is cheap
        synchronous lexical similarity (word-shingle Jaccard), CORE-tier-safe
        — deliberately NOT embeddings. Only a mutual best match at or above
        ``SIMILARITY_MOVE_THRESHOLD`` is matched; a tied top score abstains.
        The content fetch is also the live-node guard: a hand-deleted node
        yields no content row, so its row can never be a move source.

        Candidacy is gated to the uid-less UserEntry world on BOTH sides
        (Codex #618): a source must be a UserEntry whose uid was minted — a
        generated uid (``plan_moves`` admits no other) on a note with no
        ``metadata.period_key`` (a periodic note's uid derives from its
        period, so it is stable across paths). The uid-based moved/stale
        split owns those, and bridging one here would fuse identities or
        orphan the gone node. Destinations must be markdown files that will
        honor the rewritten uid (``_similarity_candidate_content``'s gates —
        uid-less notes are markdown; YAML entity files author their uids and
        have no body to compare). Reads only.
        """
        if not residual_rows or not residual_files:
            return Result.ok([])
        markdown_files = [
            new_file
            for new_file in residual_files
            if Path(new_file.file_path).suffix.lower() == ".md"
        ]
        if not markdown_files:
            return Result.ok([])

        contents_result = await self.backend.get_entity_contents(
            [row.entity_uid for row in residual_rows]
        )
        if contents_result.is_error:
            return Result.fail(contents_result)
        content_by_uid = {
            record["uid"]: record["content"]
            for record in contents_result.value or []
            if record["content"].strip() and record["period_key"] is None
        }
        rows_with_content = [
            (row, content_by_uid[row.entity_uid])
            for row in residual_rows
            if row.entity_uid in content_by_uid
        ]
        if not rows_with_content:
            return Result.ok([])

        files_with_content: list[tuple[NewFileCandidate, str]] = []
        for new_file in markdown_files:
            resolved = _similarity_candidate_content(Path(new_file.file_path))
            if resolved is not None:
                files_with_content.append((new_file, resolved))
        if not files_with_content:
            return Result.ok([])

        match = match_moves_by_similarity(rows_with_content, files_with_content)
        for message in match.ambiguous:
            self.logger.info("Move detection: %s", message)
        return Result.ok(
            [
                _file_move(pair.row, pair.new_file, directory, similarity=pair.score)
                for pair in match.pairs
            ]
        )

    async def _detect_title_moves(
        self,
        residual_rows: tuple[MoveCandidate, ...],
        residual_files: tuple[NewFileCandidate, ...],
        directory: Path,
        owner_uid: UserUID,
        wall_folders: frozenset[str] | None,
    ) -> Result[list[FileMove]]:
        """Title pass over what the hash and similarity passes left (a personal vault only).

        A personal Activity file renamed and edited in one sync keeps its entity when
        its title is unchanged. A gone row and a new file are paired when, for one
        Activity type and one title, exactly one gone row's node is the owner's node
        of that type with that stored title (the rule the parse keeps a tracked uid
        by, ``keeps_tracked_uid``) and exactly one new file reads as that type with
        that ``title:`` — counting every such file, a file with a ``uid`` key too,
        though only a file without one may be the pair. Titles match exactly. A
        source is a gone file that may have been renamed (``_may_be_renamed``: not
        still on disk, not under a folder the agent's wall closes). A new Activity
        file of the gone file's title is not always it (the file deleted while
        another of its title was made is paired too); a tie, another type, another
        title or no ``title:`` line pairs nothing, and the gone entity is deleted
        as before.

        Reads the graph only when some new file is a destination and some gone row
        a source. Backend: IngestionBackend.get_rename_identities.
        """
        root = directory.resolve()
        sources = [
            row for row in residual_rows if _may_be_renamed(row.file_path, root, wall_folders)
        ]
        if not sources:
            return Result.ok([])

        files_by_key: dict[tuple[EntityType, str], list[tuple[NewFileCandidate, bool]]] = {}
        for new_file in residual_files:
            read = _activity_title(Path(new_file.file_path))
            if read is not None:
                key, eligible = read
                files_by_key.setdefault(key, []).append((new_file, eligible))
        destinations = {
            key: files[0][0]
            for key, files in files_by_key.items()
            if len(files) == 1 and files[0][1]
        }
        if not destinations:
            return Result.ok([])

        identities_result = await self.backend.get_rename_identities(
            [row.entity_uid for row in sources]
        )
        if identities_result.is_error:
            return Result.fail(identities_result)
        row_by_uid = {row.entity_uid: row for row in sources}
        rows_by_key: dict[tuple[EntityType, str], list[MoveCandidate]] = {}
        for identity in identities_result.value or []:
            title = identity["title"]
            row = row_by_uid.get(identity["uid"])
            if title is None or row is None:
                continue
            tracked = TrackedIdentity(
                uid=identity["uid"],
                labels=frozenset(identity["labels"]),
                owners=frozenset(identity["owners"]),
            )
            for entity_type in _TITLE_PASS_TYPES:
                if keeps_tracked_uid(entity_type, owner_uid, tracked):
                    rows_by_key.setdefault((entity_type, title), []).append(row)

        moves: list[FileMove] = []
        for key, rows in rows_by_key.items():
            entity_type, title = key
            if len(files_by_key.get(key, ())) > 1:
                self.logger.info(
                    "Move detection: %d new %s files titled %r — no title pair",
                    len(files_by_key[key]),
                    entity_type.value,
                    title,
                )
            elif len(rows) > 1 and key in destinations:
                self.logger.info(
                    "Move detection: %d gone %s files titled %r — no title pair",
                    len(rows),
                    entity_type.value,
                    title,
                )
            elif key in destinations:
                moves.append(
                    _file_move(
                        rows[0], destinations[key], directory, similarity=None, same_title=True
                    )
                )
        return Result.ok(moves)

    async def _rewrite_move_row(self, move: FileMove) -> Result[None]:
        """Rewrite one tracker row old path → new path under the same uid.

        Upserts the new-path row FIRST, then drops the old one — a crash
        between the two leaves both rows claiming one uid, which the
        uid-based moved/stale split resolves as a stale row, never a node
        deletion. The new row is marked pending (``PENDING_MTIME``, its real
        hash kept) so a failed ingest this run still retries next sync, and
        carries the old row's edge fingerprint, so the ingest at the new path
        still retracts what the file dropped.
        """
        upsert_result = await self.backend.update_ingestion_metadata(
            [
                self._pending_row(
                    move.new_path, move.entity_uid, move.content_hash, move.authored_edges
                )
            ]
        )
        if upsert_result.is_error:
            return Result.fail(upsert_result)
        delete_result = await self.backend.delete_ingestion_metadata([move.old_path])
        if delete_result.is_error:
            return Result.fail(delete_result)
        if move.same_title:
            self.logger.info(
                "Move detected (same title): %s → %s (uid %s)",
                move.old_path,
                move.new_path,
                move.entity_uid,
            )
        elif move.similarity is None:
            self.logger.info(
                "Move detected (content hash): %s → %s (uid %s)",
                move.old_path,
                move.new_path,
                move.entity_uid,
            )
        else:
            self.logger.info(
                "Move detected (similarity %.3f): %s → %s (uid %s)",
                move.similarity,
                move.old_path,
                move.new_path,
                move.entity_uid,
            )
        return Result.ok(None)

    async def reconcile_deletions(
        self,
        directory: Path,
        pattern: str = "*",
        *,
        allowlist: SyncAllowlist | None = None,
        owner_uid: UserUID | None = None,
        owner_only: bool = False,
        held: Mapping[str, Sequence[str]] | None = None,
        new_files: Sequence[Path] = (),
        wall_folders: frozenset[str] | None = None,
    ) -> Result[DeletionReconciliation]:
        """
        Propagate vault deletions to the graph for one directory.

        Plan/execute split: :meth:`plan_deletions` performs ALL classification
        (the guards documented there) read-only; this method executes the
        resulting :class:`DeletionPlan`. A mass-deletion refusal still executes
        the metadata-only cleanup (stale rows, unparseable edge rows) — only
        graph-data deletion is refused. ``held``: each uid a file this sync
        refused claims, with that file's paths (the refused-claimant guard).
        ``new_files``: the files this sync read, or could not read, among which the
        plan finds the ones not stored (the unstored-file hold); ``wall_folders``:
        the folders the agent's wall opens this sync, outside which it holds nothing.

        Backend: IngestionBackend.get_tracked_files_under / get_entity_owner_uids /
        delete_entities_with_metadata.
        """
        plan_result = await self.plan_deletions(
            directory,
            pattern,
            allowlist=allowlist,
            owner_uid=owner_uid,
            owner_only=owner_only,
            held=held,
            new_files=new_files,
            wall_folders=wall_folders,
        )
        if plan_result.is_error:
            return Result.fail(plan_result)
        return await self._execute_deletion_plan(plan_result.value, directory)

    async def _execute_deletion_plan(
        self, plan: DeletionPlan, directory: Path
    ) -> Result[DeletionReconciliation]:
        """Execute a :class:`DeletionPlan`: metadata cleanup, then graph deletes."""
        held_entities = [
            planned
            for planned in plan.held_for_unstored
            if isinstance(planned, PlannedEntityDeletion)
        ]
        held_entity_uids = [planned.entity_uid for planned in held_entities]
        held_file_paths = [planned.file_path for planned in held_entities]
        stale_removed = 0
        if plan.stale_file_paths:
            stale_result = await self.delete_ingestion_metadata(
                [Path(p) for p in plan.stale_file_paths]
            )
            if stale_result.is_error:
                # A swallowed failure here would leave the old path's row to be
                # rediscovered every run while the API reports a clean sync.
                return Result.fail(stale_result)
            stale_removed = stale_result.value

        for path in plan.unparseable_edge_file_paths:
            cleanup_result = await self.delete_ingestion_metadata([Path(path)])
            if cleanup_result.is_error:
                return Result.fail(cleanup_result)
            stale_removed += 1

        if plan.mass_deletion_refused:
            # Metadata-only cleanup above still ran (Kody #524); graph-data
            # deletion is refused.
            return Result.ok(
                DeletionReconciliation(
                    mass_deletion_refused=True,
                    refusal_warning=plan.refusal_warning,
                    stale_metadata_removed=stale_removed,
                    renames=[rename.line for rename in plan.renames],
                    ownership_mismatches=list(plan.ownership_mismatches),
                    kept_for_refused=list(plan.kept_for_refused),
                    held_entity_uids=held_entity_uids,
                    held_file_paths=held_file_paths,
                    unstored_file_paths=list(plan.unstored_file_paths),
                    hold_warning=plan.hold_warning,
                )
            )

        entities_deleted = 0
        goals_losing_contributions: list[str] = []
        goals_losing_habits: list[str] = []
        if plan.entity_deletions:
            items = [
                {"file_path": planned.file_path, "entity_uid": planned.entity_uid}
                for planned in plan.entity_deletions
            ]
            delete_result = await self.backend.delete_entities_with_metadata(items)
            if delete_result.is_error:
                return Result.fail(delete_result)
            entities_deleted = len(delete_result.value or [])
            for row in delete_result.value or []:
                goals_losing_contributions.extend(str(uid) for uid in row.get("goal_uids") or [])
                goals_losing_habits.extend(str(uid) for uid in row.get("supported_goal_uids") or [])
            self.logger.info(
                "Deletion propagation: removed %d entities for vault-deleted files under %s",
                entities_deleted,
                directory,
            )

        edges_deleted = 0
        failure: str | None = None
        for planned_edge in plan.edge_deletions:
            edge_result = await self.backend.delete_edge_with_metadata(
                planned_edge.file_path,
                planned_edge.from_uid,
                planned_edge.to_uid,
                planned_edge.rel_type,
            )
            if edge_result.is_error:
                # The entity and edge deletes before this one have committed, with
                # their tracker rows, so no later sync names their goals again: the
                # outcome still carries them, beside the failure.
                failure = str(edge_result.expect_error())
                break
            edges_deleted += 1
            if planned_edge.rel_type is RelationshipName.CONTRIBUTES_TO_GOAL:
                goals_losing_contributions.append(planned_edge.to_uid)
            if planned_edge.rel_type is RelationshipName.SUPPORTS_GOAL:
                goals_losing_habits.append(planned_edge.to_uid)
        if edges_deleted:
            self.logger.info(
                "Deletion propagation: removed %d relationships for vault-deleted "
                "edge files under %s",
                edges_deleted,
                directory,
            )

        deleted: list[PlannedEntityDeletion | PlannedEdgeDeletion] = [
            *plan.entity_deletions,
            *plan.edge_deletions[:edges_deleted],
        ]
        return Result.ok(
            DeletionReconciliation(
                entities_deleted=entities_deleted,
                edges_deleted=edges_deleted,
                stale_metadata_removed=stale_removed,
                renames=[rename.line for rename in plan.renames],
                ownership_mismatches=list(plan.ownership_mismatches),
                kept_for_refused=list(plan.kept_for_refused),
                held_entity_uids=held_entity_uids,
                held_file_paths=held_file_paths,
                unstored_file_paths=list(plan.unstored_file_paths),
                hold_warning=plan.hold_warning,
                overwritten_deleted=[
                    f"deleted {planned.display_path}"
                    for planned in deleted
                    if _file_of(planned.file_path) != planned.file_path
                ],
                goals_losing_contributions=sorted(set(goals_losing_contributions)),
                goals_losing_habits=sorted(set(goals_losing_habits)),
                failure=failure,
            )
        )

    def compute_file_hash(self, file_path: Path) -> str:
        """
        Compute SHA-256 hash of file content.

        Args:
            file_path: Path to file

        Returns:
            Hex-encoded SHA-256 hash string
        """
        sha256 = hashlib.sha256()
        with file_path.open("rb") as f:
            while chunk := f.read(8192):
                sha256.update(chunk)
        return sha256.hexdigest()

    def needs_ingestion(
        self,
        file_path: Path,
        metadata: FileIngestionMetadata | None,
    ) -> IngestionDecision:
        """
        Determine if file needs re-ingestion based on hash/mtime.

        Strategy:
        1. If no metadata exists -> needs ingestion (new file)
        2. If file mtime unchanged -> skip (fast path)
        3. If mtime changed, check content hash -> ingest only if hash differs

        Args:
            file_path: Path to check
            metadata: Existing ingestion metadata (or None if new)

        Returns:
            IngestionDecision with needs_ingestion flag and reason
        """
        # New file - always needs ingestion
        if metadata is None:
            return IngestionDecision(
                file_path=file_path,
                needs_ingestion=True,
                reason="new",
            )

        # Pending row: the last ingest persisted but must be retried
        # (``_pending_row``), or SKUEL has written into the file
        # since (mark_pending) — never skipped, whatever the hash.
        if metadata.file_mtime == PENDING_MTIME:
            return IngestionDecision(
                file_path=file_path,
                needs_ingestion=True,
                reason="pending",
                existing_metadata=metadata,
            )

        try:
            current_mtime = file_path.stat().st_mtime

            # Fast path: mtime unchanged means file hasn't been touched
            if current_mtime == metadata.file_mtime:
                return IngestionDecision(
                    file_path=file_path,
                    needs_ingestion=False,
                    reason="unchanged",
                    existing_metadata=metadata,
                )

            # Mtime changed - compute hash to verify actual content change
            # (handles cases where file was touched but content unchanged)
            current_hash = self.compute_file_hash(file_path)

            if current_hash == metadata.content_hash:
                # Content unchanged despite mtime change (e.g., file was touched)
                return IngestionDecision(
                    file_path=file_path,
                    needs_ingestion=False,
                    reason="unchanged",
                    existing_metadata=metadata,
                )

            # Content actually changed
            return IngestionDecision(
                file_path=file_path,
                needs_ingestion=True,
                reason="hash_changed",
                existing_metadata=metadata,
            )

        except OSError as e:
            # File may have been deleted - treat as needing removal
            self.logger.warning(
                "Cannot access file for ingestion check - treating as modified",
                extra={
                    "file_path": str(file_path),
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )
            return IngestionDecision(
                file_path=file_path,
                needs_ingestion=True,
                reason="modified",  # Will fail during ingestion, handled there
                existing_metadata=metadata,
            )

    def filter_files_needing_ingestion(
        self,
        file_paths: list[Path],
        metadata_map: dict[str, FileIngestionMetadata],
    ) -> tuple[list[Path], list[IngestionDecision]]:
        """
        Filter files to only those needing ingestion.

        Convenience method that applies needs_ingestion to all files.

        Args:
            file_paths: All file paths to consider
            metadata_map: Existing metadata keyed by file path string

        Returns:
            Tuple of (files_to_ingest, all_decisions)
        """
        files_to_ingest: list[Path] = []
        all_decisions: list[IngestionDecision] = []

        for file_path in file_paths:
            metadata = metadata_map.get(self._canonical(file_path))
            decision = self.needs_ingestion(file_path, metadata)
            all_decisions.append(decision)

            if decision.needs_ingestion:
                files_to_ingest.append(file_path)

        return files_to_ingest, all_decisions


__all__ = [
    "EDGE_UID_PREFIX",
    "FileIngestionMetadata",
    "IngestionDecision",
    "IngestionTracker",
    "edge_identity",
    "parse_edge_identity",
]
