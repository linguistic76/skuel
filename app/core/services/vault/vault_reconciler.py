"""
VaultReconciler — ADR-070 Stage 1
===================================

Orchestrates the bidirectional Obsidian ↔ SKUEL vault sync:

    Inbound  (vault → SKUEL):  ingest_directory → extract_activities → Tasks
    Outbound (SKUEL → vault):  inject 🆔 IDs, write [x] + ✅ done-dates

Triggered by the user's "Update from my vault" button
(``POST /api/vault/sync``).  Stage 1 uses ``FilesystemVaultAdapter`` for
outbound writes; Stage 2+ swaps in ``LocalAgentVaultAdapter`` without
changing any logic here.

**First-run notice** (ADR-070 Decision 6, amended 2026-07-05):
Before touching the vault AT ALL — inbound read included — a personal sync
checks ``user.preferences.vault_write_consent``.  Returns
``Result.ok(VaultSyncStats(first_run_notice=True))`` on the first call,
without ingesting anything, so the route can render the consent modal
without treating it as an error.  After the user grants consent,
``POST /api/vault/sync/consent`` sets the preference flag and subsequent
sync calls proceed normally.  The content vault is admin inbound-only and
stays consent-free.

See: docs/decisions/ADR-070-bidirectional-vault-bridge.md
"""

from __future__ import annotations

import asyncio
import re
import secrets
import string
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.pipeline import Pipeline
from core.models.task.task_request import TaskUpdateRequest
from core.models.type_hints import UserUID
from core.models.user_entry.user_entry_request import UserEntryUpdateRequest
from core.ports.query_types import VaultRetiredTaskRow
from core.ports.vault_bridge_protocol import (
    VAULT_ID_RE,
    TaskLineUpdate,
    VaultSyncStats,
    apply_task_updates,
    needs_mark_undone,
    normalize_vault_line_hash,
    vault_id_line_matches_base,
)
from core.services.ingestion.config import collect_files, is_ingestible_path
from core.services.ingestion.detector import is_non_entity_note
from core.services.ingestion.ingestion_tracker import IngestionDecision, IngestionTracker
from core.services.ingestion.types import IncrementalStats, IngestionStats, TrackerProjection
from core.services.vault.vault_descriptor import (
    AdmittedRoot,
    VaultDescriptor,
    VaultKind,
    VaultRegistry,
)
from core.utils.exception_types import FILE_IO_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.path_display import display_path, strip_root_prefix
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone, default_zone, zone_scope

if TYPE_CHECKING:
    from core.models.user_entry.user_entry import UserEntry
    from core.ports.embedding_coverage_protocols import EmbeddingCoverageOperations
    from core.services.embeddings.retrievability import EmbeddingCoverage
    from core.services.ingestion.unified_ingestion_service import UnifiedIngestionService
    from core.services.tasks_service import TasksService
    from core.services.user_entry.user_entry_service import UserEntryService
    from core.services.user_service import UserService

logger = get_logger("skuel.services.vault.reconciler")

_BASE36 = string.ascii_lowercase + string.digits

# Which vault folders may be ingested is now decided by a fail-closed allowlist
# (``SyncAllowlist``, seeded from the code-defined ``_DEFAULT_SYNC_SUBDIRS``)
# applied inside
# ``UnifiedIngestionService.ingest_directory`` — the single chokepoint this
# reconciler drives (ADR-070 Decision 9). Everything under the vault
# root that is not explicitly allowed (the je_* journal staging folders,
# templates, loose notes, …) is walled off by default, so this reconciler no
# longer maintains its own je_* denylist.
_UNCHECKED_RE = re.compile(r"^[-*]\s*\[\s*\]")
_CHECKED_RE = re.compile(r"^[-*]\s*\[[xX]\]")


@dataclass(frozen=True)
class VaultDescription:
    """Read-only, UI-safe summary of what a vault sync may touch.

    The data behind the sync page's "What SKUEL can see" panel and the consent
    form's folder list — the wall shown to the user comes from the live
    allowlist, never from hardcoded prose. Folder names are RELATIVE to the
    vault root (#525 policy: absolute host paths never leave the service
    layer). A user with no personal vault gets ``vault_configured=False`` — a
    normal state, not an error.
    """

    vault_configured: bool
    allowed_folders: tuple[str, ...] = ()


# How many example file names a preview lists per category — enough to see
# what a sync would touch without dumping a thousand-line vault inventory.
PREVIEW_EXAMPLE_LIMIT = 20


@dataclass(frozen=True)
class VaultSyncPreview:
    """Dry-run report of what a vault sync WOULD do — nothing is written.

    Built by :meth:`VaultReconciler.preview` from read-only machinery only
    (tracker metadata compare + ``IngestionTracker.plan_deletions``). Every
    path in this object is vault-RELATIVE (#525 sanitization policy — absolute
    host paths never leave the service layer). ``first_run_notice`` mirrors
    the sync consent gate: preview reads the vault (hashing/comparing files),
    so a not-yet-consented user gets the consent form, not a preview.

    Outbound preview (would-inject 🆔 IDs / would-mark-done) is deliberately
    deferred — this covers the inbound ingest + deletion halves only.
    """

    first_run_notice: bool = False
    would_ingest_count: int = 0
    would_ingest_new: int = 0
    would_ingest_changed: int = 0
    would_ingest_examples: tuple[str, ...] = ()
    # New/changed files with no ``type:`` (and no ``moc: true``): the ingest
    # gate sets them aside as non-entity notes, so they are excluded from every
    # would_ingest_* figure and reported here once, as one number.
    non_entity_notes: int = 0
    # New/changed files the sync would refuse for their content — one this vault
    # may not hold (``vault_policy.vault_refusal``: an Edge, Group or curriculum
    # file in a personal vault), or one its parse stage refuses (a malformed
    # field, a template over a spawn rule): the sync reports them as
    # ignored-with-reason, so the preview lists them that way — "path — reason"
    # lines — and leaves them out of every would_ingest_* figure. A file the parse
    # stage cannot read is listed here too, with its reason: the sync reports it
    # as a failed file, and ingests it no more than an ignored one.
    would_ignore_count: int = 0
    would_ignore_examples: tuple[str, ...] = ()
    # Renamed files whose entity a sync keeps, as the sync's ``moves`` lines
    # (``old → new``): the move pre-pass's matches, and the renames whose new
    # file claims the old uid. Their old paths are in no would-delete figure.
    would_move_count: int = 0
    would_move_examples: tuple[str, ...] = ()
    would_delete_entities: int = 0
    would_delete_entity_examples: tuple[str, ...] = ()
    would_delete_edges: int = 0
    would_delete_edge_examples: tuple[str, ...] = ()
    stale_cleanup_count: int = 0
    ownership_mismatches: tuple[str, ...] = ()
    refusal_warning: str | None = None
    # A new file the sync could not store, beside a gone one: the sync's hold
    # line (``plan_deletions``' unstored-file hold); its deletions are listed in
    # no would-delete figure. Foreseen only for the refusals the parse stage
    # sees (a syntax error, a refused field or type, an unreadable file), not
    # for one the write decides (a value the write refuses, a teacher who names
    # no user, an Edge whose target is missing).
    hold_warning: str | None = None


def _rel_visit_order(
    rel: dict[str, Any],  # boundary: EXTRACTED_FROM row — heterogeneous by protocol
) -> str:
    """Stable visit order for one entry's ``EXTRACTED_FROM`` rows.

    The backend read is unordered; the reconciler correlates edges to vault
    lines while walking these, so the walk needs an order that does not depend
    on Neo4j traversal.
    """
    return str(rel.get("entity_uid", ""))


@dataclass(frozen=True)
class _PendingInjection:
    """One 🆔 to persist onto its ``EXTRACTED_FROM`` edge after the file write.

    ``update_index`` points at the queued ``TaskLineUpdate`` whose OWN outcome
    decides whether the 🆔 may be persisted (``WriteResult.was_applied``).
    ``None`` marks the recovery case — the vault line already carried the 🆔,
    so nothing was queued and there is no write to gate on; ``base`` and
    ``line_hash`` let recovery advance ``EXTRACTED_FROM.source_line`` by
    applying the recovered 🆔 to the stored base text once the persist lands.
    """

    entity_uid: str
    vault_id: str
    update_index: int | None
    base: str | None = None
    line_hash: str | None = None


@dataclass(frozen=True)
class _OwnWrite:
    """One queued line mutation, with the edge's base it is applied to as well.

    SKUEL's own outbound writes are, by definition, seen: the base
    (``EXTRACTED_FROM.source_line``, the line as SKUEL last saw it — ADR-070
    Decision 3) takes the SAME mutation the file takes, so the next ingest
    does not read SKUEL's ``[x] ✅`` (or its un-check, or its 🆔) as a
    vault-side edit — which, with the task reopened (or re-completed) in
    SKUEL between the write and the ingest, would re-apply the state SKUEL
    had just withdrawn. Applied to the BASE, not copied from the file: a
    vault edit sitting on the line stays a diff against the new base. Gated
    on the update landing (``WriteResult.was_applied``), like the 🆔 persist.
    ``base`` is ``None`` for an edge that holds none yet (the ingest seeds it).
    """

    update_index: int
    entity_uid: str
    vault_id: str
    base: str | None


def _mint_vault_id() -> str:
    """Mint a 6-character base-36 vault ID with ``sk_`` prefix (ADR-070 Decision 1)."""
    return "sk_" + "".join(secrets.choice(_BASE36) for _ in range(6))


def _find_line_by_hash(content: str, target_hash: str, claimed: set[int]) -> int | None:
    """Return 0-based index of the first UNCLAIMED checkbox line matching the hash.

    ``claimed`` holds line indices already spoken for by another entity in the
    same pass. Two identical task lines in one note share a
    ``source_line_hash`` — the digest is content-based and 🆔-blind by design —
    so a bare first-match lookup hands the SAME line to both of their entities:
    they mint duplicate ids, or a recovery copies the first line's 🆔 onto the
    second entity's edge and its completion write-back lands on the wrong line.
    """
    for i, line in enumerate(content.splitlines()):
        if i in claimed:
            continue
        if _UNCHECKED_RE.match(line) or _CHECKED_RE.match(line):
            if normalize_vault_line_hash(line) == target_hash:
                return i
    return None


class VaultReconciler:
    """Bidirectional vault sync orchestrator (ADR-070).

    Wires together the ingestion pipeline (inbound) and VaultBridgePort
    adapter (outbound) to implement the full sync loop. Descriptor-driven: a
    single instance serves every vault (content + personal) — the per-vault
    root, owner, allowlist, and bridge adapter come from the
    :class:`VaultRegistry`, not from instance state.
    """

    def __init__(
        self,
        registry: VaultRegistry,
        unified_ingestion: UnifiedIngestionService,
        user_entry_service: UserEntryService,
        tasks_service: TasksService,
        user_service: UserService,
        embedding_coverage: EmbeddingCoverageOperations | None = None,
    ) -> None:
        self._registry = registry
        self._ingestion = unified_ingestion
        self._user_entry = user_entry_service
        self._tasks = tasks_service
        self._user_service = user_service
        # Optional retrievability gauge: when wired, sync() probes embedding
        # coverage before and after ingest so the stats can say how much of
        # this sync's content is not yet vector-searchable. None → the
        # retrievability fields stay at their defaults (no probe, no flag).
        self._embedding_coverage = embedding_coverage
        # Per-root concurrency locks, keyed by resolved vault root. Created
        # lazily; bounded by the number of distinct vault roots. Different
        # roots never serialize against each other.
        self._root_locks: dict[str, asyncio.Lock] = {}

    # =========================================================================
    # PUBLIC API
    # =========================================================================

    @property
    def embedding_coverage(self) -> EmbeddingCoverageOperations | None:
        """The wired retrievability gauge, or ``None`` when not composed.

        Read-only door for one-shot script syncs (``vault_bridge_sync.py``)
        that drain the embedding worker AFTER ``sync()`` returns: the stats'
        retrievability figures describe the pre-drain graph, so the script
        re-probes through the same gauge to report post-drain coverage.
        """
        return self._embedding_coverage

    async def sync(
        self, kind: VaultKind, user_uid: UserUID, *, force: bool = False
    ) -> Result[VaultSyncStats]:
        """Run a full vault sync for ``kind``.

        ``user_uid`` is the acting user; for ``VaultKind.CONTENT`` it is ignored
        (the content vault's fixed admin owner wins). All per-vault specifics —
        root, ingest-owner, allowlist, outbound bridge, and whether the task
        round-trip runs — come from the resolved :class:`VaultDescriptor`.

        ``force=True`` re-processes unchanged files too (re-chunk/migration
        campaigns) while keeping smart-mode semantics — the wall, metadata
        re-stamping, and deletion reconciliation all stay active.

        1. For personal (task-round-trip) vaults, check vault sync consent on
           the owner (ADR-070 Decision 6 first-run gate) — BEFORE any read.
           Not yet consented → return ``first_run_notice`` without ingesting.
        2. For a ``local_agent``-transport vault (``descriptor.mirror_pull``
           set, ADR-075 Decision 4), refresh the server-side staging mirror
           from the user's agent — fetch changed/new allowed files, delete
           mirror files absent from the agent's listing. No connected agent →
           the sync fails fast with a clear integration error, mirror
           untouched. Everything downstream sees the mirror as the vault.
        3. Ingest the vault directory (smart mode — only changed files, unless
           ``force``), attributed to the descriptor's owner, walled by the
           descriptor's allowlist.
        4. If the vault supports the task round-trip, for each ingested
           UserEntry with the EXTRACT_ACTIVITIES pipeline:
           a. inject 🆔 IDs into ID-less task lines;
           b. write ``[x]`` + ``✅ date`` for SKUEL-completed tasks, and take
              both back for a task reopened in SKUEL.
           A note step 2 or 3 did not read is left alone (:meth:`_run_outbound`).
           One this step wrote into is read by the next sync whatever its bytes,
           in a vault with no mirror (:meth:`_process_entry_outbound`).
        5. The retirement sweep (R4): every task whose 🆔 line vanished
           BEFORE this sync started and is still stamped has had its one-sync
           grace — terminal or still tracked from another note, the stamp is
           cleared; open and untracked, the task is CANCELLED through the
           Tasks facade and the stamp cleared only when that write lands
           (R4 rule 1). Skipped entirely over an incomplete inbound pass.
        """
        admission = self._registry.admit(kind, user_uid)
        if admission.is_error:
            return Result.fail(admission)
        descriptor, admitted = admission.value.descriptor, admission.value.root
        zone_result = await self._vault_zone(descriptor)
        if zone_result.is_error:
            return Result.fail(zone_result)
        # Every calendar value the sync writes — a ✅ date, a completion stamp, an
        # undated event's day — is a day in the vault's zone, however deep in
        # the ingest it is read, and whichever door started the sync.
        with zone_scope(zone_result.value):
            return await self._sync_in_zone(descriptor, force=force, admitted=admitted)

    async def _vault_zone(self, descriptor: VaultDescriptor) -> Result[ZoneInfo]:
        """The zone a vault's calendar values belong to.

        A personal vault's owner's zone; the app default (``SKUEL_TIMEZONE``) for
        the content vault, whose curriculum is no one user's calendar.
        """
        if descriptor.kind is VaultKind.CONTENT:
            return Result.ok(default_zone())
        return await self._user_service.get_user_zone(descriptor.owner_uid)

    async def _sync_in_zone(
        self, descriptor: VaultDescriptor, *, force: bool, admitted: AdmittedRoot
    ) -> Result[VaultSyncStats]:
        """:meth:`sync` for a resolved vault, run in the vault's zone.

        ``admitted`` is the root as the lookup admitted it.
        """
        owner = descriptor.owner_uid

        async with self._root_lock(descriptor):
            # Step 1: first-run consent gate (ADR-070 Decision 6, amended
            # 2026-07-05) — on the vault owner, BEFORE the first inbound read.
            # Consent covers the whole sync: SKUEL reading the allowed doorway
            # folders as much as writing 🆔 IDs back. Only vaults that support
            # the task round-trip belong to a consenting user, so the gate
            # engages there; the content vault is admin inbound-only and stays
            # consent-free. Curriculum writeback, when built, will engage the
            # same gate without blocking inbound ingest meanwhile.
            consent_result = await self._needs_first_run_consent(descriptor)
            if consent_result.is_error:
                return Result.fail(consent_result)
            if consent_result.value:
                return Result.ok(VaultSyncStats(first_run_notice=True))

            stats = VaultSyncStats()

            # The sweep's cutoff, read BEFORE anything this sync retires and
            # from the database's own clock (R4, "one clock"): the stamps are
            # written by ``datetime()`` inside the retiring statements, and an
            # application-clock cutoff against them would let modest skew make
            # a retirement look older than the sync it happened in — the grace
            # would vanish. Only vaults with the task round-trip retire.
            sync_cutoff: datetime | None = None
            if descriptor.supports_task_round_trip:
                clock_result = await self._user_entry.read_graph_clock()
                if clock_result.is_error:
                    return Result.fail(clock_result)
                sync_cutoff = clock_result.value

            # Retrievability before-probe: a snapshot of embedding coverage
            # BEFORE ingest, so the after-probe can report the delta — how many
            # items THIS sync added that are not yet vector-searchable.
            # Optional and fail-soft; see _apply_retrievability.
            coverage_before: EmbeddingCoverage | None = None
            if self._embedding_coverage is not None:
                coverage_before = await self._probe_coverage()

            # The lookup again, after the waits above and before the first vault
            # read: the root must still be this account's alone.
            served = self._still_served(descriptor, admitted)
            if served.is_error:
                return Result.fail(served)

            # Step 2: mirror refresh (ADR-075 Decision 4) — local_agent
            # transport only. Runs INSIDE the per-root lock (a preview can
            # never race a half-refreshed mirror) and AFTER the consent gate
            # (consent covers the first list/read RPC as much as a local read).
            # Pull warnings survive into the sync stats (G10): a torn read or
            # walled row is a real "your sync did not cover this" signal.
            unread_files: list[Path] = []
            wall_folders: frozenset[str] | None = None
            if descriptor.mirror_pull is not None:
                pull_result = await descriptor.mirror_pull.refresh(owner)
                if pull_result.is_error:
                    return Result.fail(pull_result)
                stats.warnings.extend(pull_result.value.warnings)
                # A file the mirror could not refresh is read stale (or not at
                # all) by the ingest below — it has not had its say, and the
                # retirement sweep must hold on it like on a failed file. One
                # the mirror never held is a new file the ingest cannot see:
                # the deletions wait for it as for a new file it could not store.
                stats.mirror_files_stale = pull_result.value.stale
                unread_files = pull_result.value.unfetched
                # A file under a folder the wall does not open this sync is
                # walled, not renamed: no unstored file holds its deletion.
                wall_folders = pull_result.value.effective_folders

            # Step 3: ingest (inbound — smart mode skips unchanged files). The
            # descriptor's own fail-closed allowlist scopes which folders are
            # read; entries are attributed to the descriptor's owner. Passing
            # ``user_uid``/``allowlist`` explicitly is belt-and-suspenders: the
            # ingestion mechanism resolves the same owner and wall by path
            # (resolve_by_path), and the registry serves only a root that shares
            # no directory with another vault's, so by-kind and by-path agree.
            # ``validate_targets=True`` (G10): dangling relationship targets
            # no-op inside the relationship Cypher, so real syncs must run the
            # pre-check and surface every phantom UID as a warning — not a
            # silent row drop, not a hard failure.
            ingest_result = await self._ingestion.ingest_directory(
                descriptor.root,
                ingestion_mode="smart",
                force=force,
                validate_targets=True,
                user_uid=owner,
                allowlist=descriptor.allowlist,
                unread_files=unread_files,
                wall_folders=wall_folders,
            )
            if ingest_result.is_error:
                return Result.fail(ingest_result)
            _merge_ingest_stats(stats, ingest_result.value, descriptor.root)

            # Retrievability after-probe: fill the coverage fields now that
            # ingest has persisted — before the outbound half, so BOTH return
            # paths below carry them. Corpus-wide ABSOLUTES only for content
            # syncs (admin-only door): a personal sync's stats reach a
            # non-admin surface, which must not see corpus aggregates.
            if self._embedding_coverage is not None:
                await self._apply_retrievability(
                    stats,
                    coverage_before,
                    include_absolutes=descriptor.kind is VaultKind.CONTENT,
                )

            # Step 4: outbound. Only vaults that support the task round-trip
            # have anything to write back; curriculum vaults are inbound-only
            # today (structural no-op).
            if not descriptor.supports_task_round_trip or sync_cutoff is None:
                return Result.ok(stats)

            unread = _unread_files(ingest_result.value, unread_files)
            await self._run_outbound(descriptor, stats, unread)

            # Step 5: the retirement sweep — after both halves, so a 🆔 that
            # reappeared anywhere in this sync has already re-linked its task.
            await self._sweep_retired_tasks(owner, sync_cutoff, stats)
            return Result.ok(stats)

    async def preview(self, kind: VaultKind, user_uid: UserUID) -> Result[VaultSyncPreview]:
        """Dry-run: report what :meth:`sync` WOULD do without writing anything.

        Same descriptor resolution (``VaultRegistry.resolve``: a root that is
        one account's alone), per-root lock, and first-run consent gate as
        :meth:`sync` — consent covers READING
        (ADR-070 Decision 6 amendment), and preview hashes/compares vault
        files, which is a read; a not-yet-consented user gets
        ``first_run_notice`` so the routes render the same consent form.

        Inbound half: the tracker's read-only compare (``collect_files`` under
        the descriptor's allowlist → ``get_ingestion_metadata`` →
        ``filter_files_needing_ingestion``) — never the ingest path — then the
        ingest gate's own no-type verdict per pending file
        (``is_non_entity_note``), so loose untyped notes are set aside and
        counted, not listed as pending ingests; and the sync's own parse stage
        per remaining file (``parse_refusals``), so a file it would refuse for
        its content is listed as ignored with the sync's reason. Moves and
        deletions: the sync's move pre-pass, planned without its row rewrites
        (``IngestionTracker.plan_moves``), then
        ``IngestionTracker.plan_deletions`` with the descriptor's allowlist +
        owner (the same scope ``sync``'s ingest passes when the registry
        governs the root), over the tracker as the sync will have it after
        its move pre-pass and ingest (``TrackerProjection``: each moved row at
        its new path, a row for each new file under the identity it names by
        itself — ``parse_verdicts``). So the moved/stale split and both
        mass-deletion valves see what the sync's reconciliation sees: a
        renamed file is reported as a move, as the sync reports it, never as
        a deletion. A file the parse stage refuses is planned as one the sync
        will not store, so a gone file it may be is held here too, in the
        sync's own line. Neither the graph nor the vault is touched; outbound
        preview (would-inject 🆔 IDs / would-mark-done) is deferred.

        A preview never dials the agent (ADR-075 Decision 4): for a
        ``local_agent``-transport vault it reports the MIRROR's state as of
        the last refresh — read-only against server-local files, like every
        other preview.
        """
        admission = self._registry.admit(kind, user_uid)
        if admission.is_error:
            return Result.fail(admission)
        descriptor, admitted = admission.value.descriptor, admission.value.root

        # Same per-root lock as sync(): a preview racing a live sync would
        # compare against a half-updated tracker state and report noise.
        async with self._root_lock(descriptor):
            consent_result = await self._needs_first_run_consent(descriptor)
            if consent_result.is_error:
                return Result.fail(consent_result)
            if consent_result.value:
                return Result.ok(VaultSyncPreview(first_run_notice=True))

            backend = self._ingestion.ingestion_backend
            if backend is None:
                return Result.fail(
                    Errors.system(
                        "vault sync preview requires the ingestion tracking backend, "
                        "which is not wired in this composition",
                        user_message="Preview is unavailable — sync tracking is not configured.",
                    )
                )
            tracker = IngestionTracker(backend)

            # The lookup again, after waiting for the lock and reading consent,
            # before the scan: a queued preview lists no other account's files.
            served = self._still_served(descriptor, admitted)
            if served.is_error:
                return Result.fail(served)

            # Inbound: which collected files would smart-mode ingest (new or
            # changed)? Tracker-level compare only — no ingest engine, no writes.
            files = collect_files(descriptor.root, "*", allowlist=descriptor.allowlist)
            metadata_result = await tracker.get_ingestion_metadata(files)
            if metadata_result.is_error:
                return Result.fail(metadata_result)
            _, decisions = tracker.filter_files_needing_ingestion(files, metadata_result.value)
            # The tracker compare is path-and-hash only, and a loose note with
            # no ``type:`` is never tracked — so it would read as "new" on every
            # preview, forever. Apply the ingest gate's own no-type verdict
            # (``is_non_entity_note`` — the detector's predicate, not a copy)
            # so the would-ingest figures describe what a sync would write; the
            # set-aside notes are reported once, as one number.
            would_ingest: list[IngestionDecision] = []
            would_ignore: list[str] = []
            non_entity_notes = 0
            for decision in decisions:
                if not decision.needs_ingestion:
                    continue
                if is_non_entity_note(decision.file_path):
                    non_entity_notes += 1
                else:
                    would_ingest.append(decision)
            # A file the sync's own parse stage refuses for its content (a
            # broken field, a type this vault may not hold) is reported as the
            # sync reports it, ignored with the same line, by running that
            # stage here (``parse_verdicts``) rather than restating its rules.
            verdicts = await self._ingestion.parse_verdicts(
                [d.file_path for d in would_ingest],
                root=descriptor.root,
                user_uid=descriptor.owner_uid,
            )
            if verdicts.is_error:
                return Result.fail(verdicts)
            # A file the stage cannot read (``file_io``) is not ingested either:
            # it is listed with the reason the stage gives, never as an ingest.
            accepted: list[IngestionDecision] = []
            for decision in would_ingest:
                error = verdicts.value.refusals.get(decision.file_path)
                if error is not None and error.get("stage") in _PREVIEW_UNINGESTED_STAGES:
                    would_ignore.append(_format_ignored_file(error, descriptor.root))
                else:
                    accepted.append(decision)
            would_ingest = accepted
            new_count = sum(1 for d in would_ingest if d.reason == "new")
            ingest_examples = tuple(
                f"{display_path(d.file_path, descriptor.root)}"
                f" ({'new' if d.reason == 'new' else 'changed'})"
                for d in would_ingest
            )[:PREVIEW_EXAMPLE_LIMIT]

            # Moves: the sync's move pre-pass over the files it would process,
            # planned without its row rewrites.
            owner_only = descriptor.kind is VaultKind.PERSONAL
            move_result = await tracker.plan_moves(
                descriptor.root,
                [d.file_path for d in decisions if d.needs_ingestion],
                "*",
                allowlist=descriptor.allowlist,
                owner_uid=descriptor.owner_uid,
                owner_only=owner_only,
            )
            if move_result.is_error:
                return Result.fail(move_result)
            if move_result.value.warnings:
                # A pass the sync goes on without: shown, its renames would read
                # as deletions, so the preview reports the failure instead.
                return Result.fail(
                    Errors.database(
                        operation="plan_moves", message="; ".join(move_result.value.warnings)
                    )
                )
            moves = move_result.value.moves

            # The tracker as the sync will have it after its move pre-pass and
            # ingest: each planned move's row at its new path, and the row each
            # other accepted file's ingest writes — under the identity the file
            # names by itself; a new file whose uid the sync mints gets a row
            # that claims nothing, a changed one keeps the row it has.
            # A file the sync's door will refuse writes none; a refusal decided
            # only by the write (graph state) is not foreseen.
            new_identities: dict[str, str | None] = {}
            for d in would_ingest:
                if d.file_path in verdicts.value.unwritten:
                    continue
                identity = verdicts.value.identities.get(d.file_path)
                if identity is not None or d.reason == "new":
                    new_identities[str(d.file_path.resolve())] = identity
            new_identities.update({move.new_path: move.entity_uid for move in moves})
            projection = TrackerProjection(
                rewritten_from=frozenset(move.old_path for move in moves),
                new_rows=tuple(new_identities.items()),
            )

            # Deletions: the read-only planning half of reconciliation, with
            # the same owner scope a descriptor-governed sync applies.
            plan_result = await tracker.plan_deletions(
                descriptor.root,
                "*",
                allowlist=descriptor.allowlist,
                owner_uid=descriptor.owner_uid,
                owner_only=owner_only,
                projection=projection,
                # A changed file the sync will store may keep its old row here, so only
                # one it will not store is passed.
                new_files=[
                    d.file_path
                    for d in decisions
                    if d.needs_ingestion
                    and (d.reason == "new" or d.file_path in verdicts.value.unwritten)
                ],
            )
            if plan_result.is_error:
                return Result.fail(plan_result)
            plan = plan_result.value
            move_lines = [move.line for move in moves] + [rename.line for rename in plan.renames]

            return Result.ok(
                VaultSyncPreview(
                    would_ingest_count=len(would_ingest),
                    would_ingest_new=new_count,
                    would_ingest_changed=len(would_ingest) - new_count,
                    would_ingest_examples=ingest_examples,
                    non_entity_notes=non_entity_notes,
                    would_ignore_count=len(would_ignore),
                    would_ignore_examples=tuple(would_ignore[:PREVIEW_EXAMPLE_LIMIT]),
                    would_move_count=len(move_lines),
                    would_move_examples=tuple(move_lines[:PREVIEW_EXAMPLE_LIMIT]),
                    would_delete_entities=len(plan.entity_deletions),
                    would_delete_entity_examples=tuple(
                        planned.display_path for planned in plan.entity_deletions
                    )[:PREVIEW_EXAMPLE_LIMIT],
                    would_delete_edges=len(plan.edge_deletions),
                    would_delete_edge_examples=tuple(
                        planned.display_path for planned in plan.edge_deletions
                    )[:PREVIEW_EXAMPLE_LIMIT],
                    stale_cleanup_count=len(plan.stale_file_paths)
                    + len(plan.unparseable_edge_file_paths),
                    ownership_mismatches=plan.ownership_mismatches,
                    refusal_warning=plan.refusal_warning,
                    hold_warning=plan.hold_warning,
                )
            )

    def _still_served(self, descriptor: VaultDescriptor, admitted: AdmittedRoot) -> Result[None]:
        """Whether the registry still serves ``descriptor``'s vault, in the same place.

        ``VaultRegistry.admit`` admitted the root when the operation began; a
        sync or preview then waits (the per-root lock, the consent read) before
        it reads the vault, and a root can move meanwhile. Asked again just
        before the first read (``VaultRegistry.admitted_root``), the same
        lookup answers the same refusal — and an answer naming another
        directory than the one this descriptor's wall was built for
        (``allowlist.governed_root``, resolved when it was built — a re-pointed
        family root holding this uid too, a family directory swapped for a
        link) is refused as well: the operation holds this root's lock and
        descriptor, and must not read either directory under them. So is the
        same path holding another directory than the one the admission checked
        (``admitted.identity`` — a volume unmounted from it, a directory put in
        its place); a root absent when admitted may since have been created.
        """
        again = self._registry.admitted_root(descriptor.kind, descriptor.owner_uid)
        moved = again is None or again.path != descriptor.allowlist.governed_root
        # Nothing there when admitted (a mirror its first pull creates) has no
        # directory to be swapped out; one that was there must still be it.
        replaced = (
            again is not None
            and admitted.identity is not None
            and again.identity != admitted.identity
        )
        if moved or replaced:
            resource = "content vault" if descriptor.kind is VaultKind.CONTENT else "personal vault"
            identifier = "content" if descriptor.kind is VaultKind.CONTENT else descriptor.owner_uid
            return Result.fail(Errors.not_found(resource=resource, identifier=str(identifier)))
        return Result.ok(None)

    def _root_lock(self, descriptor: VaultDescriptor) -> asyncio.Lock:
        """Per-root concurrency guard, shared by sync and preview.

        Two concurrent syncs of the same root would interleave ingest and
        outbound writes (only the per-file SHA-256 stale-read guard protects
        individual writes). A second operation on the SAME root simply waits
        its turn — it serializes, it does not error. Keyed by the directory the
        descriptor's wall was built for (``allowlist.governed_root``), never the
        live path, so a root moved while an operation waits cannot hand it
        another directory's lock (the move itself is :meth:`_still_served`'s);
        distinct vault roots never block each other.
        """
        return self._root_locks.setdefault(str(descriptor.allowlist.governed_root), asyncio.Lock())

    async def _needs_first_run_consent(self, descriptor: VaultDescriptor) -> Result[bool]:
        """Whether the first-run consent gate blocks this vault operation.

        True iff the vault supports the task round-trip (i.e. belongs to a
        consenting user — the content vault is admin inbound-only and stays
        consent-free) and its owner has not granted ``vault_write_consent``.
        Post-2026-07-05 amendment, consent covers READING as much as writing,
        so both sync and preview check it BEFORE any vault read.
        """
        if not descriptor.supports_task_round_trip:
            return Result.ok(False)
        user_result = await self._user_service.get_user(descriptor.owner_uid)
        if user_result.is_error:
            return Result.fail(user_result)
        user = user_result.value
        if user is None:
            return Result.fail(
                Errors.not_found(resource="User", identifier=str(descriptor.owner_uid))
            )
        return Result.ok(not user.preferences.vault_write_consent)

    async def _probe_coverage(self) -> EmbeddingCoverage | None:
        """One fail-soft embedding-coverage probe — ``None`` on error, logged.

        Backend: EmbeddingCoverageBackend.measure_embedding_coverage (a count
        query; CORE-tier safe, no embedding client involved).
        """
        if self._embedding_coverage is None:
            return None
        result = await self._embedding_coverage.measure_embedding_coverage()
        if result.is_error:
            logger.warning("embedding-coverage probe failed: %s", result.expect_error())
            return None
        return result.value

    async def _apply_retrievability(
        self,
        stats: VaultSyncStats,
        before: EmbeddingCoverage | None,
        *,
        include_absolutes: bool,
    ) -> None:
        """Fill the retrievability fields from a post-ingest coverage probe.

        Fail-soft by ruling: a failed probe sets ``coverage_probe_failed`` and
        NOTHING else — never a warning, never an error — so an optional
        probe's outage can never flip ``is_clean`` or turn a perfect sync's
        banner red. Absolute counts come from the after-probe alone; the
        delta needs both probes. Both probes are corpus-wide (the gauge's
        design), so the delta is the gap's growth across this sync's window:
        in the common case exactly what this sync added, though a concurrent
        writer on another root lands in the same window — every counted item
        is genuinely not yet searchable either way. Clamped at zero because
        the FULL-tier worker may embed concurrently mid-sync, shrinking the
        missing count — never report a negative credit.

        ``include_absolutes`` gates the corpus-wide counts: only content-vault
        syncs (admin-only door) carry them. A personal sync's stats serialize
        through non-admin responses, and corpus aggregates over other users'
        entities are admin-surface data (the PR-gauge lives behind
        /admin/knowledge-health for the same reason) — a personal sync
        reports only its window delta and the probe flag.
        """
        after = await self._probe_coverage()
        if after is None or before is None:
            stats.coverage_probe_failed = True
        if after is None:
            return
        if include_absolutes:
            stats.chunks_awaiting_embedding = after.missing_chunks
            stats.entities_awaiting_embedding = after.missing_entities
        if before is not None:
            stats.retrievability_delta = max(0, after.missing - before.missing)

    async def grant_consent(self, user_uid: UserUID) -> Result[None]:
        """Record vault-write consent for the user (ADR-070 Decision 6 first-run gate)."""
        result = await self._user_service.update_preferences(
            user_uid, {"vault_write_consent": True}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(None)

    async def describe(self, kind: VaultKind, user_uid: UserUID) -> Result[VaultDescription]:
        """Describe the privacy wall of ``(kind, user_uid)``'s vault — read-only.

        The sanctioned read door for UI surfaces (sync page, consent form):
        routes never touch the registry directly. Reads nothing from the vault;
        it only reports what a sync WOULD be allowed to read, derived from the
        descriptor's fail-closed allowlist. No vault for this user →
        ``vault_configured=False`` (not an error — the page renders a
        "no vault configured" note).

        For a ``local_agent``-transport vault with a live agent, the wall is
        additionally sourced from the agent's ``describe_wall`` (ADR-075 B4):
        the shown folders are the INTERSECTION of server allowlist and
        agent-side wall — what a sync can actually reach. Folder names are the
        pre-consent maximum (ADR-075 Decision 5), so this read is
        consent-free; no connected agent → the server-side wall is shown
        unchanged.
        """
        descriptor_result = self._registry.resolve(kind, user_uid)
        if descriptor_result.is_error:
            return Result.ok(VaultDescription(vault_configured=False))

        descriptor = descriptor_result.value
        allowlist = descriptor.allowlist
        root = allowlist.governed_root
        # A personal vault's wall is its doorway folders, each strictly under
        # the root (compose refuses a root that would open the whole vault —
        # VaultConfig.validate_roots). An allowed dir outside the governed root
        # cannot come out of build_sync_allowlist — skip defensively rather than
        # leak an absolute path (#525).
        folders = [
            allowed.relative_to(root).as_posix()
            for allowed in allowlist.allowed_dirs
            if allowed != root and allowed.is_relative_to(root)
        ]

        if descriptor.mirror_pull is not None:
            wall_result = await descriptor.mirror_pull.describe_wall(descriptor.owner_uid)
            if wall_result.is_ok:
                folders = sorted(set(folders) & set(wall_result.value.allowed_folders))

        return Result.ok(
            VaultDescription(vault_configured=True, allowed_folders=tuple(sorted(folders)))
        )

    # =========================================================================
    # OUTBOUND
    # =========================================================================

    async def _run_outbound(
        self, descriptor: VaultDescriptor, stats: VaultSyncStats, unread: frozenset[Path]
    ) -> None:
        """Inject IDs and reconcile each 🆔 line's done-state for the owner's vault entries.

        A note the inbound half did not read is left alone: one of ``unread``
        (:func:`_unread_files`), or one the vault wall or the ``je_pro`` consent gate
        does not open, whose entry is still here (``is_ingestible_path``; a deletion the
        sync refused). It may hold an edit SKUEL has not seen, which a write from
        SKUEL's side would undo. Every write is driven by state, so the first sync that
        reads the note makes the ones that waited.
        """
        owner = descriptor.owner_uid
        page_size = 500
        offset = 0
        resolved_vault_root = descriptor.root.resolve()

        while True:
            entries_result = await self._user_entry.list_for_user(
                user_uid=owner,
                pipeline=Pipeline.EXTRACT_ACTIVITIES,
                limit=page_size,
                offset=offset,
            )
            if entries_result.is_error:
                stats.errors.append(f"list_for_user failed: {entries_result.expect_error()}")
                return

            entries = entries_result.value or []
            for entry in entries:
                vault_file_path = (entry.metadata or {}).get("vault_file_path")
                if not vault_file_path:
                    continue
                # Guard: resolve both paths so ".." segments cannot bypass the check,
                # and skip upload entries whose source path is outside this vault root.
                resolved_vfp = Path(vault_file_path).resolve()
                if not resolved_vfp.is_relative_to(resolved_vault_root):
                    continue
                if resolved_vfp in unread or not is_ingestible_path(
                    Path(vault_file_path), descriptor.allowlist
                ):
                    continue
                await self._process_entry_outbound(descriptor, entry, str(resolved_vfp), stats)

            if len(entries) < page_size:
                break
            offset += page_size

    async def _process_entry_outbound(
        self,
        descriptor: VaultDescriptor,
        entry: UserEntry,
        vault_file_path: str,
        stats: VaultSyncStats,
    ) -> None:
        """Process one UserEntry: inject IDs for new tasks, sync each 🆔 line's done state.

        Checkbox authority runs BOTH directions outbound: a COMPLETED task's
        line is checked and stamped ``✅ date``, and a task that is no longer
        completed has its line un-checked and the stale ✅ date stripped. Both
        arms are driven by STATE — the task's current status against the line's
        current shape — so each is idempotent and re-evaluable on any sync.
        Inbound runs first: a vault-side check, uncheck or field edit of a 🆔
        line reaches the task on the note's ingest (the extraction identity
        branch reconciles the line against the base its edge holds, ADR-070
        Decision 3). ``_run_outbound`` hands this pass only a note whose ingest
        went through in this sync, or that has not changed since the last one that
        did, so the vault's own edits are already in the task it reads and what it
        writes back is SKUEL's side of the merge. Within a read note, each 🆔
        line whose edge carries a ``source_line`` base is written only when the
        on-disk line matches that base verbatim: a line whose inbound edit was
        refused or could not be parsed keeps its prior base and is left untouched
        while healthy sibling lines in the same note continue to sync. A note this
        pass changed is marked, so the next sync reads it even where an undo of
        the write restored its bytes. A mirrored vault's note is not marked: there
        such an undo is written over.

        A minted 🆔 is persisted onto its ``EXTRACTED_FROM`` edge only when the
        write reports THAT injection as applied — never on file-level success
        alone (done/reopen-vault-surface.md § Phantom-🆔). The two task-line counters are
        settled the same way, from what landed.

        An edge whose 🆔 the file no longer carries takes the same injection
        arm as one that never had a 🆔: the line is found by its digest and
        the edge re-keyed to the 🆔 it ends up with. A line gone from the
        note is not this pass's to retire — the extraction pre-pass does that
        on the file's re-ingest (both keys absent), and this pass skips it.
        """
        owner = descriptor.owner_uid
        rels_result = await self._user_entry.get_extracted_entities(entry.uid)
        if rels_result.is_error:
            stats.errors.append(
                f"get_extracted_entities failed for {entry.uid}: {rels_result.expect_error()}"
            )
            return

        rels = rels_result.value or []
        if not rels:
            return
        # The backend read carries no ORDER BY, so give the pass a stable order
        # of its own: which edge is visited first otherwise decides which line a
        # recovery adopts. This makes the outcome REPRODUCIBLE — it does not
        # recover a "true" edge→line mapping for byte-identical lines, because
        # none is recorded and none exists: the digest is position-free and
        # 🆔-blind by design (ADR-070 Decision 1), so two identical lines carry
        # the same text and the same state, and which one an entity adopts is
        # arbitrary and unobservable. A line that diverges from its twin also
        # diverges in the digest (the ✅ date is deliberately inside it) and
        # stops matching, which is the discriminator the design does have.
        rels.sort(key=_rel_visit_order)

        try:
            snapshot = await descriptor.bridge.read_note(owner, vault_file_path)
        except FILE_IO_EXCEPTIONS as exc:
            # Full absolute detail in the log; user-facing stats stay
            # vault-relative (stats reach the HTMX fragment / JSON API verbatim).
            logger.warning("read_note failed for %s: %s", vault_file_path, exc)
            stats.errors.append(
                f"read_note failed for {display_path(vault_file_path, descriptor.root)}: "
                f"{strip_root_prefix(str(exc), descriptor.root)}"
            )
            return

        updates: list[TaskLineUpdate] = []
        injections: list[_PendingInjection] = []
        # Every queued mutation, with the base it advances on landing.
        own_writes: list[_OwnWrite] = []
        # Outbound write counters are settled AFTER the write, from each
        # update's own outcome — never at queue time. ``(entity_uid, index)``
        # for the un-checks because theirs is the one that can also warn.
        queued_dones: list[int] = []
        queued_undones: list[tuple[str, int]] = []
        # Hash lookups must be INJECTIVE across this entry (see
        # ``_find_line_by_hash``): a line whose 🆔 one of these edges already
        # owns is off the table before the loop starts, and every line a lookup
        # takes is off it afterwards.
        owned_ids = {rel.get("vault_id") for rel in rels if rel.get("vault_id")}
        present_ids = set(VAULT_ID_RE.findall(snapshot.content))
        claimed_lines = {
            i
            for i, line in enumerate(snapshot.content.splitlines())
            if (owner_match := VAULT_ID_RE.search(line)) and owner_match.group(1) in owned_ids
        }

        for rel in rels:
            entity_uid = rel.get("entity_uid", "")
            vault_id = rel.get("vault_id")
            line_hash = rel.get("source_line_hash", "")
            base = rel.get("source_line")

            if not vault_id or vault_id not in present_ids:
                # The file does not carry this edge's 🆔 — the edge has none
                # (never minted; or a previous sync wrote the file but the DB
                # update failed, so the FILE has one the edge does not), or the
                # one on the edge is no longer in the note (the user stripped
                # the token). Either way the line, if it is still here, is
                # found by its digest, and the edge is (re-)keyed to whatever
                # 🆔 that line ends up carrying: the one it already has, or a
                # fresh mint.
                if not line_hash:
                    continue
                line_idx = _find_line_by_hash(snapshot.content, line_hash, claimed_lines)
                if line_idx is None:
                    # No line to key: a bridge / DSL prose entity (no physical
                    # counterpart in the file — nothing to round-trip), or a
                    # 🆔 line the user deleted, whose edge the ingest pre-pass
                    # retires on the file's re-ingest. Skip silently.
                    logger.debug(
                        "ID injection: skipping %s — no matching checkbox line in %s"
                        " (bridge/DSL entity, or a deleted 🆔 line)",
                        entity_uid,
                        vault_file_path,
                    )
                    continue
                claimed_lines.add(line_idx)
                found_line = snapshot.content.splitlines()[line_idx]
                existing_id_match = VAULT_ID_RE.search(found_line)
                if existing_id_match:
                    # Recovery: vault already has this ID; sync it to Neo4j without
                    # touching the file.  Prevents a new mint from permanently
                    # diverging Neo4j from the vault after a partial-write failure.
                    injections.append(
                        _PendingInjection(
                            entity_uid=entity_uid,
                            vault_id=existing_id_match.group(1),
                            update_index=None,
                            base=base,
                            line_hash=line_hash,
                        )
                    )
                else:
                    new_vault_id = _mint_vault_id()
                    updates.append(
                        TaskLineUpdate(
                            vault_id=new_vault_id,
                            inject_vault_id=True,
                            source_line_hash=line_hash,
                        )
                    )
                    injections.append(
                        _PendingInjection(
                            entity_uid=entity_uid,
                            vault_id=new_vault_id,
                            update_index=len(updates) - 1,
                        )
                    )
                    own_writes.append(_OwnWrite(len(updates) - 1, entity_uid, new_vault_id, base))
            else:
                # Leave any 🆔 line whose on-disk text differs from its edge's
                # base untouched: inbound did not accept the line's edit
                # (refused, unparsable, or unread), so outbound must not
                # overwrite it. Healthy sibling lines in the same note continue.
                if base is not None and not vault_id_line_matches_base(
                    snapshot.content, vault_id, base
                ):
                    logger.debug(
                        "Outbound: skipping %s (🆔 %s) in %s — line differs from base",
                        entity_uid,
                        vault_id,
                        vault_file_path,
                    )
                    continue
                # The file carries the edge's 🆔 — check if COMPLETED in SKUEL
                task_result = await self._tasks.get_task(entity_uid)
                if task_result.is_error or task_result.value is None:
                    continue
                task = task_result.value
                if task.status == EntityStatus.COMPLETED:
                    # The obsidian-tasks ✅ date is the completion, so it reads
                    # the stamp — not the mutable updated_at, which would rewrite
                    # the vault line every time a long-done task is edited. Only
                    # a completion that predates the stamp (and the one-shot
                    # backfill) has none; today in the vault's zone is the honest floor.
                    done_date = (
                        task.completion_date.isoformat()
                        if task.completion_date
                        else today_in(current_zone()).isoformat()
                    )
                    updates.append(
                        TaskLineUpdate(
                            vault_id=vault_id,
                            mark_done=True,
                            done_date=done_date,
                        )
                    )
                    queued_dones.append(len(updates) - 1)
                    own_writes.append(_OwnWrite(len(updates) - 1, entity_uid, vault_id, base))
                elif needs_mark_undone(snapshot.content, vault_id):
                    # The vault surface of a reopen (ADR-070 Resolved Design
                    # Question 2, amended 2026-08-24). STATE, not the
                    # ``TaskReopened`` event, is the trigger: ``is_reopen`` is
                    # only knowable after the guarded write returns the prior,
                    # so the graph write has already committed and a failed
                    # vault write has no retry — re-issuing writes nothing,
                    # because the prior is no longer ``completed``. "Not
                    # completed AND its line still carries SKUEL's own ✅ date"
                    # is instead re-evaluable on every sync and idempotent.
                    #
                    # ⚠ The ✅ date, not the checkbox, is the discriminator: it
                    # is the token SKUEL wrote, so this only ever takes back
                    # SKUEL's own completion. A dateless [x] is a box the USER
                    # ticked in Obsidian — a completion the inbound pass reads
                    # (Guard 2b, ADR-070 Decision 3), after which the done arm
                    # above stamps SKUEL's ✅ date onto it; should that
                    # completion not have landed, the line stays as the user
                    # wrote it rather than being reverted.
                    #
                    # The gate is what keeps this arm cheap: without it the
                    # batch would be non-empty for nearly every file holding
                    # tasks, and every sync would issue a write RPC per file.
                    updates.append(TaskLineUpdate(vault_id=vault_id, mark_undone=True))
                    queued_undones.append((entity_uid, len(updates) - 1))
                    own_writes.append(_OwnWrite(len(updates) - 1, entity_uid, vault_id, base))

        if not updates and not injections:
            return

        # Every pass goes through the write door, INCLUDING one with nothing to
        # write. A recovery needs no mutation — the file already carries its 🆔
        # — but it adopts an id read from the snapshot, and both transports run
        # the SHA-256 stale-read guard on an EMPTY batch without touching the
        # file. So the empty call is the validation: without it a concurrent
        # edit that removed the 🆔 between ``read_note`` and here would be
        # persisted as a phantom, the state this whole change closes.
        # (Gating the tail on ``updates`` had also made the recovery arm
        # unreachable in its own defining case — the healing pass has nothing
        # left to write — so the divergence it exists to heal was permanent.)
        write_result = await descriptor.bridge.write_task_updates(
            user_uid=owner,
            path=vault_file_path,
            updates=updates,
            expected_sha256=snapshot.sha256,
        )
        if not write_result.success:
            logger.error(
                "write_task_updates failed for %s: %s", vault_file_path, write_result.error
            )
            stats.errors.append(
                f"write_task_updates failed for {display_path(vault_file_path, descriptor.root)}: "
                f"{strip_root_prefix(str(write_result.error), descriptor.root)}"
            )
            # The snapshot every recovery 🆔 was read from is stale by
            # definition here — nothing from this pass is trustworthy.
            return

        # A note this pass changed is read by the next sync whatever its bytes: its
        # owner's undo of SKUEL's write restores the ones the last read stamped, and a
        # skipped note is an edit written over. The merge sees that edit against the
        # base this write advances below. A write that changed nothing (every done
        # line, every sync) marks nothing. Nor does one into a mirrored vault: the
        # mirror may go on holding its copy from before the write (a failed fetch or
        # removal), and a marked row would have that copy read as the owner's undo.
        backend = self._ingestion.ingestion_backend
        if (
            any(write_result.updates_applied)
            and backend is not None
            and descriptor.mirror_pull is None
        ):
            marked = await IngestionTracker(backend).mark_pending(
                Path(vault_file_path), written_hash=write_result.new_sha256
            )
            if marked.is_error:
                error = marked.expect_error()
                logger.error("mark_pending failed for %s: %s", vault_file_path, error)
                stats.errors.append(
                    f"{display_path(vault_file_path, descriptor.root)}: written, but not marked "
                    "to be read again — an edit that takes the write back may be missed: "
                    f"{error.display_message}"
                )

        # The two task-line counters are settled here, from what LANDED — the
        # same standard the 🆔 persist below holds, and the same standard
        # ``stats.ids_injected`` moved to. A queued write that the file already
        # satisfied changed nothing, so counting it at queue time told the user
        # their vault moved when it did not: every repeat sync of an unchanged
        # vault re-reported every completed task as "marked done" again.
        #
        # Only the un-check warns on a False outcome. A ``mark_done`` no-op is
        # ORDINARY — the line is already `[x] ✅`, which is the steady state of
        # every completed task. A ``mark_undone`` no-op is not: its arm is
        # gated on the mutation itself against this very snapshot, so a write
        # that succeeded and still changed nothing means the file moved
        # underneath the batch. Recoverable, never durable — the state
        # predicate re-evaluates the whole thing on the next sync.
        stats.tasks_marked_done += sum(1 for i in queued_dones if write_result.was_applied(i))
        for undone_uid, undone_index in queued_undones:
            if not write_result.was_applied(undone_index):
                logger.warning(
                    "reopen un-check no-oped for %s in %s — line no longer marked done",
                    undone_uid,
                    vault_file_path,
                )
                stats.warnings.append(
                    f"reopen un-check found no marked-done line for {undone_uid} in "
                    f"{display_path(vault_file_path, descriptor.root)} — retried next sync"
                )
                continue
            stats.tasks_marked_undone += 1

        # Persist injected 🆔s onto their EXTRACTED_FROM edges — each gated on
        # ITS OWN update landing, never on file-level success. An update that
        # matched no line is a no-op inside a successful write; persisting its
        # 🆔 would strand the task with an id its file never received, and no
        # later sync could find the line to write its completion back
        # (done/reopen-vault-surface.md § Phantom-🆔). Withholding is recoverable, never
        # permanent: the edge keeps no vault_id, so the next sync either
        # re-mints (the line still has no 🆔) or adopts the 🆔 the file already
        # carries (the recovery arm above) — which is exactly why that arm has
        # to run, and to be guarded, on a pass with nothing to write.
        advances: list[tuple[str, str, str, str]] = []
        for pending in injections:
            if pending.update_index is not None:
                if not write_result.was_applied(pending.update_index):
                    logger.warning(
                        "🆔 injection no-oped for %s in %s — %s not persisted",
                        pending.entity_uid,
                        vault_file_path,
                        pending.vault_id,
                    )
                    stats.warnings.append(
                        f"🆔 injection found no line for {pending.entity_uid} in "
                        f"{display_path(vault_file_path, descriptor.root)} — "
                        "not persisted, retried next sync"
                    )
                    continue
                stats.ids_injected += 1
            upd_result = await self._user_entry.update_extracted_vault_id(
                entry.uid, pending.entity_uid, pending.vault_id
            )
            if upd_result.is_error:
                stats.errors.append(
                    f"update_extracted_vault_id failed ({pending.entity_uid}): "
                    f"{upd_result.expect_error()}"
                )
                continue
            if pending.update_index is None and pending.base is not None:
                recovery_update = TaskLineUpdate(
                    vault_id=pending.vault_id,
                    inject_vault_id=True,
                    source_line_hash=pending.line_hash,
                )
                advanced, (applied,) = apply_task_updates(pending.base + "\n", [recovery_update])
                if applied:
                    new_base = advanced.rstrip("\n")
                    advances.append(
                        (
                            pending.entity_uid,
                            normalize_vault_line_hash(new_base),
                            pending.vault_id,
                            new_base,
                        )
                    )

        # SKUEL's own writes are seen: each landed mutation is applied to its
        # edge's base too, and base + digest advance to the result — after the
        # 🆔 persist above, because the advance is keyed on the 🆔 an injection
        # has only just written. A mutation that does not apply to the base
        # (the base holds no 🆔 yet, or is already in the written state) leaves
        # it for the ingest to bring current.
        for own in own_writes:
            if own.base is None or not write_result.was_applied(own.update_index):
                continue
            advanced, (applied,) = apply_task_updates(own.base + "\n", [updates[own.update_index]])
            if not applied:
                continue
            new_base = advanced.rstrip("\n")
            advances.append(
                (own.entity_uid, normalize_vault_line_hash(new_base), own.vault_id, new_base)
            )
        if advances:
            advance_result = await self._user_entry.advance_extracted_from_links(
                entry.uid, advances
            )
            if advance_result.is_error:
                stats.errors.append(
                    f"advance_extracted_from_links failed for {entry.uid}: "
                    f"{advance_result.expect_error()}"
                )

        # Update vault_sync_hash on UserEntry metadata
        if write_result.new_sha256:
            new_meta = dict(entry.metadata or {})
            new_meta["vault_sync_hash"] = write_result.new_sha256
            update_req = UserEntryUpdateRequest(metadata=new_meta)
            update_result = await self._user_entry.update_entry(entry.uid, owner, update_req)
            if update_result.is_error:
                stats.errors.append(
                    f"vault_sync_hash update failed for {entry.uid}: {update_result.expect_error()}"
                )

    # =========================================================================
    # RETIREMENT SWEEP (R4)
    # =========================================================================

    async def _sweep_retired_tasks(
        self, owner: UserUID, sync_cutoff: datetime, stats: VaultSyncStats
    ) -> None:
        """Judge every retirement stamp older than this sync — the end of the grace.

        A stamp is written when a 🆔 line vanishes (a line deleted from a
        surviving note, or a deleted note) and cleared when the 🆔 reappears
        within one sync (the revival re-link). What is still stamped from
        BEFORE this sync started has had its grace. Terminal, or still
        tracked from another note (a task can hold two lines; losing one is
        not losing the task): the stamp is cleared. Open and untracked: the
        line is gone for good, and removing an open task's line is a decision
        — the task is CANCELLED (R4 rule 1: reversible, the graph keeps its
        edges and history) through the Tasks facade's status-guarded door
        (C3), and its stamp is cleared only when that write returns ok. A
        refused or failed cancel keeps the stamp — it is the retry record —
        and is named in the sync's warnings, so the next sweep tries again.
        A stamp whose task carries no readable status is held the same way:
        the sweep cancels what it can read as open, nothing else.

        The sweep runs only after a COMPLETE inbound pass
        (``VaultSyncStats.inbound_pass_incomplete``). A note that failed to
        ingest — or opted in and could not be read, or that a local-agent
        mirror could not refresh — has not had its say: it may hold the very
        line that would revive a stamped task, and clearing even a terminal
        task's stamp on such a sync destroys the only 🆔 mapping its restored
        line could revive by (Guard 4 ignores terminal twins, so the next
        clean sync would mint a duplicate completed task). A vault the walk
        found empty or the deletion valve refused (unmounted, mid-resync,
        wiped) is every note in doubt at once — the same hold, or an
        unmounted vault would cancel every open task awaiting its paste. With
        any of these, nothing is judged and the next clean sync decides.
        """
        listed = await self._user_entry.list_vault_retired_tasks(owner, sync_cutoff)
        if listed.is_error:
            stats.errors.append(f"retirement sweep failed: {listed.expect_error()}")
            return
        pending = listed.value or []
        if not pending:
            return
        if stats.inbound_pass_incomplete:
            stats.retirements_held = len(pending)
            stats.warnings.append(
                f"{len(pending)} vault retirement(s) held: not every note had its say "
                "this sync (a file failed or could not be read, or the vault read as "
                "empty or wiped) — judged on the next clean sync"
            )
            return
        clearable: list[tuple[str, str]] = []
        to_cancel: list[VaultRetiredTaskRow] = []
        for row in pending:
            status = EntityStatus.from_string(row["status"] or "")
            if row["still_tracked"] or (status is not None and status.is_terminal()):
                clearable.append((row["entity_uid"], row["retired_vault_id"]))
            elif status is None:
                stats.warnings.append(
                    f"cancel not attempted for {row['entity_uid']} (its 🆔 line was removed "
                    f"from the vault): status {row['status']!r} is unreadable — retried next sync"
                )
            else:
                to_cancel.append(row)

        # One intent for every cancel: status only, so the guarded write
        # decides the transition from the prior it reads under the node's
        # lock (ADR-087) and nothing else on the task is touched.
        cancel = TaskUpdateRequest(status=EntityStatus.CANCELLED).to_intent()
        for row in to_cancel:
            cancelled = await self._tasks.update_task(row["entity_uid"], cancel)
            if cancelled.is_error:
                stats.warnings.append(
                    f"cancel refused for {row['entity_uid']} (its 🆔 line was removed from "
                    f"the vault): {cancelled.expect_error()} — retried next sync"
                )
                continue
            stats.tasks_cancelled_by_deletion += 1
            clearable.append((row["entity_uid"], row["retired_vault_id"]))

        if not clearable:
            return
        cleared = await self._user_entry.clear_vault_retirement_stamps(owner, clearable)
        if cleared.is_error:
            # The cancels that landed are terminal now; their stamps are
            # cleared by the next sweep's clear-only path, never re-cancelled.
            stats.errors.append(f"retirement sweep failed: {cleared.expect_error()}")
            return
        logger.info(
            "retirement sweep: cleared %d of %d stamp(s) for %s (%d cancelled by deletion)",
            cleared.value,
            len(pending),
            owner,
            stats.tasks_cancelled_by_deletion,
        )


# =========================================================================
# HELPERS
# =========================================================================


# Ingestion stages caused by the FILE'S OWN CONTENT (broken frontmatter,
# missing/empty type:, empty uid:, invalid enum value). Failures at these
# stages are classified as ignored-with-reason — the sync did its job; the
# file opted out or needs author attention. Every other stage (ingestion =
# DB write, edge_ingestion, relationships, moc_edge_pass, file_io,
# user_entry_pipeline, unknown ...) is a system fault and stays an error.
_CONTENT_FAULT_STAGES: frozenset[str] = frozenset(
    {"parsing", "type_detection", "validation", "preparation"}
)

#: The parse-stage refusals a preview lists as not ingested: the content faults, a
#: file the stage could not read, and one of a format it has no parser for.
_PREVIEW_UNINGESTED_STAGES: frozenset[str] = _CONTENT_FAULT_STAGES | {
    "file_io",
    "format_detection",
}


# The stage of a note whose lines were read, though the ingest names it in an error: only
# the frozen copy its ``status: submitted`` asks for was not filed.
_LINES_READ_STAGES: frozenset[str] = frozenset({"submission"})


def _unread_files(
    ingest: IngestionStats | IncrementalStats | None, unfetched: Iterable[Path]
) -> frozenset[Path]:
    """The files, resolved, that this sync's inbound half did not read.

    Each one the ingest names in an error, whatever the stage but ``_LINES_READ_STAGES``,
    and each one the mirror could not refresh (``unfetched``). A file so named holds no
    stamp, so an untouched one is named again by the next sync.
    """
    errors = (ingest.errors if ingest is not None else None) or []
    return frozenset(
        path.resolve()
        for path in (
            *unfetched,
            *(
                Path(str(error["file"]))
                for error in errors
                if error.get("file") and error.get("stage") not in _LINES_READ_STAGES
            ),
        )
    )


def _merge_ingest_stats(
    stats: VaultSyncStats,
    ingest: IngestionStats | IncrementalStats | None,
    vault_root: Path,
) -> None:
    """Carry the ingestion outcome into the sync stats — counts AND problems.

    Historically only the node counts survived (``_count_ingested``), so
    every sync door reported "Sync complete" over failed files, dropped
    edges, and dropped lines (G10). Errors are dict-shaped
    (``IngestionError.to_dict`` / ad-hoc ``{"message": ...}``) — flatten to
    readable strings for the UI/API surface. Ingest errors/warnings carry
    ABSOLUTE host paths; ``vault_root`` relativizes them before they land in
    the user-facing stats (the fragment/JSON render these verbatim).

    Classification (2026-07-23 ruling): errors tagged with a content-fault
    stage become ``ignored`` per-file reasons; ``errors``/``files_failed``
    keep only system-caused failures. A sync whose only findings are ignored
    files reports clean.
    """
    if not isinstance(ingest, (IngestionStats, IncrementalStats)):
        return
    stats.entries_ingested = int(ingest.nodes_created or 0) + int(ingest.nodes_updated or 0)
    stats.files_walled = int(ingest.files_walled or 0)
    stats.files_unsupported = int(ingest.files_unsupported or 0)
    stats.warnings.extend(strip_root_prefix(warning, vault_root) for warning in ingest.warnings)
    for error in ingest.errors or []:
        if error.get("stage") in _CONTENT_FAULT_STAGES:
            stats.ignored.append(_format_ignored_file(error, vault_root))
            # A file that opted in and could not be read is a note that has
            # not had its say (the sweep holds on it); a loose note with no
            # ``type:`` at all is deliberately not an entity and is not.
            file = error.get("file")
            if not file or not is_non_entity_note(Path(str(file))):
                stats.files_broken += 1
        else:
            stats.errors.append(_format_ingest_error(error, vault_root))
    stats.files_ignored = len(stats.ignored)
    # The engine counts every per-file problem in ``failed``; content-caused
    # ones just moved to the ignored bucket, so only the remainder are
    # genuine failures.
    stats.files_failed = max(0, int(ingest.failed or 0) - stats.files_ignored)
    if isinstance(ingest, IncrementalStats):
        # A walk that found nothing, or a deletion valve that refused, is a
        # vault SKUEL could not trust this sync — every note is in doubt, not
        # one file (``files_failed`` stays 0 on both). The sweep holds on it.
        stats.vault_read_refused = int(ingest.total_files or 0) == 0 or bool(
            ingest.mass_deletion_refused
        )
        stats.edges_created = int(ingest.edges_created or 0)
        stats.edges_updated = int(ingest.edges_updated or 0)
        stats.entities_deleted = int(ingest.entities_deleted or 0)
        stats.edges_deleted = int(ingest.edges_deleted or 0)
        stats.moves_detected = int(ingest.moves_detected or 0)
        stats.moves = [strip_root_prefix(move, vault_root) for move in ingest.moves]


def _format_ingest_error(error: dict[str, Any], vault_root: Path) -> str:
    """One readable line per ingestion error dict — vault-relative paths only.

    The ``file`` field is an absolute host path (``operation`` fallbacks are
    plain words and pass through :func:`display_path` unchanged); the message
    may embed paths too, so both are sanitized against ``vault_root``.
    """
    file = error.get("file") or error.get("operation") or ""
    message = error.get("error") or error.get("message") or str(error)
    stage = error.get("stage")
    prefix = f"{display_path(str(file), vault_root)}: " if file else ""
    suffix = f" [{stage}]" if stage else ""
    return f"{prefix}{strip_root_prefix(str(message), vault_root)}{suffix}"


def _format_ignored_file(error: dict[str, Any], vault_root: Path) -> str:
    """One vault-relative ``path — reason`` line per ignored file.

    Three flavors the reason text keeps distinct: a file with no ``type:`` at
    all (likely a deliberate non-entity note — the detector's message says
    so), a file that DECLARED a type but has a malformed field — that
    author opted in and probably wants to fix it, so the declared type is
    called out up front — and a file the parse stage could not read, with the
    stage's suggestion.
    """
    file = error.get("file") or ""
    message = strip_root_prefix(
        str(error.get("error") or error.get("message") or str(error)), vault_root
    )
    path = display_path(str(file), vault_root) if file else "(unknown file)"
    if error.get("stage") == "file_io":
        suggestion = str(error.get("suggestion") or "").strip()
        reason = f"could not be read: {message.rstrip('.')}"
        return f"{path} — {reason}. {suggestion}" if suggestion else f"{path} — {reason}"
    entity_type = error.get("entity_type")
    if entity_type:
        return f"{path} — declared 'type: {entity_type}' but not ingested: {message}"
    return f"{path} — {message}"
