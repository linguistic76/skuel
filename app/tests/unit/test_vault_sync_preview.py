"""Dry-run vault sync preview (vault security arc PR 7).

Two layers under test:

1. ``IngestionTracker.plan_deletions`` — the read-only planning half of
   deletion reconciliation. It must classify everything (moved/stale split,
   valves, owner scope, edge parseability) WITHOUT executing any delete.
2. ``VaultReconciler.preview`` — the same descriptor resolution, per-root
   lock, and consent gate as ``sync()``, reporting what a sync WOULD do.
   Nothing is written to the graph or the vault; every path it surfaces is
   vault-relative (#525 sanitization policy).

Route fragments take their handlers from ``route_collector()``.
"""

from __future__ import annotations

from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import to_xml

from adapters.inbound.vault_routes import create_vault_routes
from core.services.ingestion.config import SyncAllowlist
from core.services.ingestion.ingestion_tracker import IngestionTracker
from core.services.ingestion.types import ParseVerdicts
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import (
    VaultDescription,
    VaultReconciler,
    VaultSyncPreview,
)
from core.utils.result_simplified import Result
from tests.fixtures.csrf import attach_csrf
from tests.helpers.route_collector import route_collector
from ui.vault.sync_fragments import preview_fragment

# ---------------------------------------------------------------------------
# plan_deletions — read-only classification
# ---------------------------------------------------------------------------


def _tracker_with_tracked(rows: list[dict]) -> tuple[IngestionTracker, MagicMock]:
    backend = MagicMock()
    backend.get_tracked_files_under = AsyncMock(return_value=Result.ok(rows))
    backend.get_entity_owner_uids = AsyncMock(return_value=Result.ok([]))
    backend.delete_entities_with_metadata = AsyncMock()
    backend.delete_edge_with_metadata = AsyncMock()
    backend.delete_ingestion_metadata = AsyncMock()
    return IngestionTracker(backend), backend


def _assert_no_deletes(backend: MagicMock) -> None:
    backend.delete_entities_with_metadata.assert_not_called()
    backend.delete_edge_with_metadata.assert_not_called()
    backend.delete_ingestion_metadata.assert_not_called()


class TestPlanDeletionsIsReadOnly:
    @pytest.mark.asyncio
    async def test_plan_classifies_without_calling_any_delete(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "ku.gone.md"  # never created
        gone_edge = tmp_path / "edge-a-b.yaml"  # never created
        moved_new = tmp_path / "renamed" / "ku.moved.md"
        moved_new.parent.mkdir()
        moved_new.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "ku.gone"},
                {"file_path": str(gone_edge), "entity_uid": "edge:ku.a|RELATED_TO|ku.b"},
                {"file_path": str(tmp_path / "ku.moved.md"), "entity_uid": "ku.moved"},
                {"file_path": str(moved_new), "entity_uid": "ku.moved"},
            ]
        )

        result = await tracker.plan_deletions(tmp_path)
        assert result.is_ok
        plan = result.value

        assert [(p.entity_uid, p.display_path) for p in plan.entity_deletions] == [
            ("ku.gone", "ku.gone.md")
        ]
        assert [(e.from_uid, e.to_uid, e.display_path) for e in plan.edge_deletions] == [
            ("ku.a", "ku.b", "edge-a-b.yaml")
        ]
        assert plan.stale_file_paths == (str(tmp_path / "ku.moved.md"),)
        assert not plan.mass_deletion_refused
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_plan_display_paths_are_vault_relative(self, tmp_path) -> None:
        alive = tmp_path / "notes" / "keep.md"
        alive.parent.mkdir()
        alive.write_text("x")
        gone = tmp_path / "notes" / "gone.md"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.keep"},
                {"file_path": str(gone), "entity_uid": "ku.gone"},
            ]
        )

        result = await tracker.plan_deletions(tmp_path)
        assert result.is_ok
        assert result.value.entity_deletions[0].display_path == "notes/gone.md"
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_plan_threshold_refusal_still_no_deletes(self, tmp_path) -> None:
        present = tmp_path / "ku.present.md"
        present.write_text("x")
        rows = [{"file_path": str(present), "entity_uid": "ku.present"}]
        rows.extend(
            {"file_path": str(tmp_path / f"ku.m-{i}.md"), "entity_uid": f"ku.m-{i}"}
            for i in range(14)
        )
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.plan_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.refusal_warning is not None
        _assert_no_deletes(backend)


# ---------------------------------------------------------------------------
# VaultReconciler.preview
# ---------------------------------------------------------------------------


def _preview_harness(tmp_path, *, consented: bool = True):
    """A reconciler wired for PERSONAL preview over a real tmp vault root."""
    notes = tmp_path / "periodic_notes"
    notes.mkdir(exist_ok=True)
    allowlist = SyncAllowlist(
        governed_root=tmp_path.resolve(), allowed_dirs=frozenset({notes.resolve()})
    )
    descriptor = VaultDescriptor(
        kind=VaultKind.PERSONAL,
        root=tmp_path,
        owner_uid="user_owner",
        allowlist=allowlist,
        bridge=MagicMock(),
        supports_task_round_trip=True,
    )
    registry = VaultRegistry(content=None, personal=descriptor)

    backend = MagicMock()
    backend.get_ingestion_metadata = AsyncMock(return_value=Result.ok([]))
    backend.get_tracked_files_under = AsyncMock(return_value=Result.ok([]))
    backend.get_entity_owner_uids = AsyncMock(return_value=Result.ok([]))
    # A personal vault keeps a LIVE node nobody owns (shared content); by default
    # the tracked rows here name nodes that are already gone, so their rows clear.
    backend.get_live_entity_uids = AsyncMock(return_value=Result.ok([]))
    backend.delete_entities_with_metadata = AsyncMock()
    backend.delete_edge_with_metadata = AsyncMock()
    backend.delete_ingestion_metadata = AsyncMock()

    ingestion = MagicMock()
    ingestion.ingestion_backend = backend
    # The parse stage accepts every file here; the refusal path is driven through
    # the real ingestion service in the integration tier.
    ingestion.parse_verdicts = AsyncMock(return_value=Result.ok(ParseVerdicts()))

    user = SimpleNamespace(preferences=SimpleNamespace(vault_write_consent=consented))
    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=Result.ok(user))

    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=MagicMock(),
        tasks_service=MagicMock(),
        user_service=user_service,
    )
    return reconciler, backend, notes


def _walk_strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [s for item in value for s in _walk_strings(item)]
    return []


class TestVaultPreview:
    @pytest.mark.asyncio
    async def test_a_new_file_claiming_a_gone_row_identity_is_a_move_not_a_deletion(
        self, tmp_path
    ) -> None:
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "kept.md").write_text("---\ntype: task\n---\nkept")
        renamed = notes / "renamed.md"
        renamed.write_text("---\ntype: task\n---\nedited body")
        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "file_path": str((notes / "old.md").resolve()),
                        "entity_uid": "task.owned-name",
                        "content_hash": "a-hash-no-file-has",
                    },
                    {
                        "file_path": str((notes / "kept.md").resolve()),
                        "entity_uid": "task_0a0a0a0a0a0a0a0a",
                        "content_hash": "h",
                    },
                ]
            )
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "task.owned-name", "user_uid": "user_owner"}])
        )
        reconciler._ingestion.parse_verdicts = AsyncMock(
            return_value=Result.ok(ParseVerdicts(identities={renamed: "task.owned-name"}))
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")

        assert result.is_ok
        assert result.value.would_delete_entities == 0
        assert result.value.would_move_examples == (
            "periodic_notes/old.md → periodic_notes/renamed.md",
        )
        assert result.value.stale_cleanup_count == 1

    @pytest.mark.asyncio
    async def test_preview_requires_consent_before_any_read(self, tmp_path) -> None:
        """Consent covers READING (ADR-070 Decision 6 amendment): a
        not-yet-consented user gets first_run_notice and NO vault/tracker read."""
        reconciler, backend, _notes = _preview_harness(tmp_path, consented=False)

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        assert result.value.first_run_notice
        backend.get_ingestion_metadata.assert_not_called()
        backend.get_tracked_files_under.assert_not_called()

    @pytest.mark.asyncio
    async def test_preview_reports_would_ingest_new_file(self, tmp_path) -> None:
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "note1.md").write_text("---\ntype: user_entry\npipeline: knowledge\n---\n# hello")

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        preview = result.value
        assert preview.would_ingest_count == 1
        assert preview.would_ingest_new == 1
        assert preview.would_ingest_changed == 0
        assert preview.would_ingest_examples == ("periodic_notes/note1.md (new)",)
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_preview_sets_aside_untyped_notes(self, tmp_path) -> None:
        """A loose note with no ``type:`` is never tracked, so the tracker compare
        calls it "new" on every preview, forever. The ingest gate sets it aside,
        so the preview must too — one count, no phantom pending ingest. Every
        other file goes to the sync's parse stage (stubbed here), which decides a
        refusal: a typed note, a declared-but-unknown type, and a typeless
        ``moc: true`` file, which that stage refuses in a personal vault."""
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "typed.md").write_text("---\ntype: user_entry\npipeline: knowledge\n---\nbody")
        (notes / "moc.md").write_text("---\nmoc: true\n---\n[[typed]]")
        (notes / "typo.md").write_text("---\ntype: knowlege\n---\nbody")
        (notes / "loose.md").write_text("# just a note")
        (notes / "half.md").write_text("---\ntype:\n---\nempty type line")

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        preview = result.value
        assert preview.non_entity_notes == 2
        assert preview.would_ingest_count == 3
        assert preview.would_ingest_new == 3
        assert preview.would_ingest_changed == 0
        assert set(preview.would_ingest_examples) == {
            "periodic_notes/typed.md (new)",
            "periodic_notes/typo.md (new)",
            "periodic_notes/moc.md (new)",
        }
        (parsed,) = reconciler._ingestion.parse_verdicts.await_args.args
        assert {path.name for path in parsed} == {"typed.md", "typo.md", "moc.md"}
        assert preview.would_ignore_count == 0
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_preview_lists_a_parse_stage_refusal_as_not_ingested(self, tmp_path) -> None:
        """A file the sync's parse stage refuses for its content is listed as the
        sync lists it, ignored with the stage's reason. A file the stage could not
        read is no ingest either: it is listed with that reason and the stage's
        suggestion, never as a pending ingest."""
        reconciler, backend, notes = _preview_harness(tmp_path)
        refused = notes / "refused.md"
        refused.write_text("---\ntype: user_entry\npipeline: knowledge\n---\nbody")
        unreadable = notes / "unreadable.md"
        unreadable.write_text("---\ntype: user_entry\npipeline: knowledge\n---\nbody")
        reconciler._ingestion.parse_verdicts = AsyncMock(
            return_value=Result.ok(
                ParseVerdicts(
                    refusals={
                        refused: {
                            "file": str(refused),
                            "error": "'status' must be one of: active; got 'banana'",
                            "stage": "validation",
                            "entity_type": "user_entry",
                        },
                        unreadable: {
                            "file": str(unreadable),
                            "error": "An unexpected error occurred",
                            "stage": "file_io",
                            "suggestion": "Check file permissions and encoding (UTF-8).",
                        },
                    }
                )
            )
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        preview = result.value
        assert set(preview.would_ignore_examples) == {
            "periodic_notes/refused.md — declared 'type: user_entry' but not ingested: "
            "'status' must be one of: active; got 'banana'",
            "periodic_notes/unreadable.md — could not be read: An unexpected error "
            "occurred. Check file permissions and encoding (UTF-8).",
        }
        assert preview.would_ingest_examples == ()
        assert preview.would_ingest_count == 0
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_a_refused_new_file_beside_a_gone_one_holds_the_deletion(self, tmp_path) -> None:
        """The sync will hold the deletion (the unstored-file hold), so the preview
        lists nothing to delete and gives the sync's own line instead."""
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "kept.md").write_text("---\ntype: task\n---\nkept")
        broken = notes / "renamed.md"
        broken.write_text("---\ntype: task\ntitle: [unclosed\n---\nbody")
        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str((notes / "old.md").resolve()), "entity_uid": "task_a"},
                    {"file_path": str((notes / "kept.md").resolve()), "entity_uid": "task_b"},
                ]
            )
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "task_a", "user_uid": "user_owner"}])
        )
        reconciler._ingestion.parse_verdicts = AsyncMock(
            return_value=Result.ok(
                ParseVerdicts(
                    refusals={
                        broken: {
                            "file": str(broken),
                            "error": "File renamed.md has a frontmatter syntax error",
                            "stage": "parsing",
                        }
                    }
                )
            )
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")

        assert result.is_ok
        preview = result.value
        assert preview.would_delete_entities == 0
        assert preview.would_delete_entity_examples == ()
        assert preview.hold_warning == (
            "deletion held for periodic_notes/old.md until periodic_notes/renamed.md can be "
            "stored — it may be that file, renamed; fix or remove it and sync again"
        )
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_an_accepted_new_file_beside_a_gone_one_holds_nothing(self, tmp_path) -> None:
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "kept.md").write_text("---\ntype: task\n---\nkept")
        (notes / "new.md").write_text("---\ntype: task\n---\nanother body")
        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str((notes / "old.md").resolve()), "entity_uid": "task_a"},
                    {"file_path": str((notes / "kept.md").resolve()), "entity_uid": "task_b"},
                ]
            )
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "task_a", "user_uid": "user_owner"}])
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")

        assert result.is_ok
        assert result.value.would_delete_entity_examples == ("periodic_notes/old.md",)
        assert result.value.hold_warning is None

    @pytest.mark.asyncio
    async def test_preview_reports_would_delete_without_deleting(self, tmp_path) -> None:
        reconciler, backend, notes = _preview_harness(tmp_path)
        alive = notes / "keep.md"
        alive.write_text("x")
        gone = notes / "gone.md"  # tracked but deleted from disk

        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str(alive), "entity_uid": "ku.keep"},
                    {"file_path": str(gone), "entity_uid": "ku.gone"},
                ]
            )
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        preview = result.value
        assert preview.would_delete_entities == 1
        assert preview.would_delete_entity_examples == ("periodic_notes/gone.md",)
        # The owner scope of a governed sync applies to the plan too.
        assert backend.get_entity_owner_uids.await_args_list
        assert all(
            call.args == (["ku.gone"],) for call in backend.get_entity_owner_uids.await_args_list
        )
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_preview_never_plans_deleting_shared_content(self, tmp_path) -> None:
        """A personal vault's preview keeps a live node nobody owns, and says so."""
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "keep.md").write_text("x")
        gone = notes / "atom.md"
        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str(notes / "keep.md"), "entity_uid": "task_keep"},
                    {"file_path": str(gone), "entity_uid": "ku.shared"},
                ]
            )
        )
        backend.get_live_entity_uids = AsyncMock(return_value=Result.ok([{"uid": "ku.shared"}]))

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")

        assert result.is_ok
        preview = result.value
        assert preview.would_delete_entities == 0
        (kept,) = preview.ownership_mismatches
        assert "periodic_notes/atom.md" in kept and "shared content" in kept
        _assert_no_deletes(backend)

    @pytest.mark.asyncio
    async def test_preview_contains_no_absolute_paths(self, tmp_path) -> None:
        """#525 policy: no string in the preview may carry the host vault root."""
        reconciler, backend, notes = _preview_harness(tmp_path)
        (notes / "new-note.md").write_text("x")
        gone = notes / "gone.md"
        alive = notes / "keep.md"
        alive.write_text("x")
        backend.get_tracked_files_under = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str(alive), "entity_uid": "ku.keep"},
                    {"file_path": str(gone), "entity_uid": "ku.gone"},
                ]
            )
        )

        result = await reconciler.preview(VaultKind.PERSONAL, "user_owner")
        assert result.is_ok
        for text in _walk_strings(list(asdict(result.value).values())):
            assert str(tmp_path) not in text


class TestPreviewFragmentMoves:
    """Every rendering state of the would-move count."""

    @pytest.mark.parametrize(
        ("preview", "present", "absent"),
        [
            pytest.param(
                VaultSyncPreview(would_move_count=1, would_move_examples=("old.md → new.md",)),
                ("This sync would:", "keep ", "renamed notes", "old.md → new.md"),
                ("already in sync",),
                id="a move is pending work, listed by its sync line",
            ),
            pytest.param(
                VaultSyncPreview(),
                ("already in sync",),
                ("renamed notes",),
                id="no move: no '0 renamed notes' row",
            ),
        ],
    )
    def test_move_count_per_rendering_state(
        self,
        preview: VaultSyncPreview,
        present: tuple[str, ...],
        absent: tuple[str, ...],
    ) -> None:
        html = to_xml(preview_fragment(preview))
        for text in present:
            assert text in html, f"expected {text!r}"
        for text in absent:
            assert text not in html, f"unexpected {text!r}"


class TestPreviewFragmentSetAside:
    """Every rendering state of the set-aside count, in one table (Kody rule:
    state-driven row construction gets per-state tests that enumerate the
    states, so an added state with no test is visible at a glance)."""

    @pytest.mark.parametrize(
        ("state", "preview", "present", "absent"),
        [
            pytest.param(
                "pending_work",
                VaultSyncPreview(would_ingest_count=1, would_ingest_new=1, non_entity_notes=230),
                ("This sync would:", "set aside", "230"),
                ("already in sync",),
                id="pending_work: one line under the ingest line, never listed as an ingest",
            ),
            pytest.param(
                "in_sync",
                VaultSyncPreview(non_entity_notes=230),
                ("already in sync", "230 notes stay set aside"),
                ("This sync would:",),
                id="in_sync: set-aside is not pending work, but the summary still says why "
                "the sync report will list 230 ignored files",
            ),
            pytest.param(
                "zero_set_aside",
                VaultSyncPreview(),
                ("already in sync",),
                ("set aside",),
                id="zero_set_aside: no permanent '0 notes' row",
            ),
        ],
    )
    def test_set_aside_count_per_rendering_state(
        self,
        state: str,
        preview: VaultSyncPreview,
        present: tuple[str, ...],
        absent: tuple[str, ...],
    ) -> None:
        html = to_xml(preview_fragment(preview))
        for text in present:
            assert text in html, f"{state}: expected {text!r}"
        for text in absent:
            assert text not in html, f"{state}: did not expect {text!r}"


_IGNORED_LINE = "Habits/a_tmpl.md — declared 'type: habit_template' but not ingested: too long"


class TestPreviewFragmentIgnored:
    """Every rendering state of the would-ignore row."""

    @pytest.mark.parametrize(
        ("state", "preview", "present", "absent"),
        [
            pytest.param(
                "only_ignored",
                VaultSyncPreview(would_ignore_count=1, would_ignore_examples=(_IGNORED_LINE,)),
                ("This sync would:", "ignore ", _IGNORED_LINE),
                ("already in sync",),
                id="only_ignored: a refused file is never hidden behind 'in sync'",
            ),
            pytest.param(
                "beside_ingests",
                VaultSyncPreview(
                    would_ingest_count=1,
                    would_ingest_new=1,
                    would_ignore_count=1,
                    would_ignore_examples=(_IGNORED_LINE,),
                ),
                ("This sync would:", "ignore ", _IGNORED_LINE),
                ("already in sync",),
                id="beside_ingests: listed with its reason under the ingest line",
            ),
            pytest.param(
                "none_ignored",
                VaultSyncPreview(would_ingest_count=1, would_ingest_new=1),
                ("This sync would:",),
                ("ignore ",),
                id="none_ignored: no permanent '0 files' row",
            ),
        ],
    )
    def test_ignored_row_per_rendering_state(
        self,
        state: str,
        preview: VaultSyncPreview,
        present: tuple[str, ...],
        absent: tuple[str, ...],
    ) -> None:
        html = to_xml(preview_fragment(preview))
        for text in present:
            assert text in html, f"{state}: expected {text!r}"
        for text in absent:
            assert text not in html, f"{state}: did not expect {text!r}"


# ---------------------------------------------------------------------------
# Route fragment — /settings/vault/preview
# ---------------------------------------------------------------------------


def _request():
    request = SimpleNamespace()
    request.session = {"user_uid": "user_owner"}
    request.method = "POST"
    request.url = SimpleNamespace(path="/settings/vault/preview")
    return attach_csrf(request)


class TestPreviewRoute:
    @pytest.mark.asyncio
    async def test_preview_fragment_reports_counts_and_sync_button(self) -> None:
        rt, registry = route_collector()
        reconciler = MagicMock()
        reconciler.preview = AsyncMock(
            return_value=Result.ok(
                VaultSyncPreview(
                    would_ingest_count=2,
                    would_ingest_new=1,
                    would_ingest_changed=1,
                    would_ingest_examples=(
                        "periodic_notes/a.md (new)",
                        "periodic_notes/b.md (changed)",
                    ),
                    would_delete_entities=1,
                    would_delete_entity_examples=("periodic_notes/gone.md",),
                    stale_cleanup_count=1,
                )
            )
        )
        create_vault_routes(rt=rt, vault_reconciler=reconciler, user_service=MagicMock())

        handler = registry["/settings/vault/preview", "POST"]
        html = to_xml(await handler(_request()))

        assert "nothing has been changed" in html
        assert "This sync would" in html
        assert "periodic_notes/a.md (new)" in html
        assert "periodic_notes/gone.md" in html
        assert "Run sync now" in html
        # The run-sync button posts to the REAL sync endpoint.
        assert 'hx-post="/settings/vault/sync"' in html

    @pytest.mark.asyncio
    async def test_preview_first_run_notice_renders_consent_form(self) -> None:
        rt, registry = route_collector()
        reconciler = MagicMock()
        reconciler.preview = AsyncMock(
            return_value=Result.ok(VaultSyncPreview(first_run_notice=True))
        )
        reconciler.describe = AsyncMock(
            return_value=Result.ok(
                VaultDescription(vault_configured=True, allowed_folders=("periodic_notes",))
            )
        )
        create_vault_routes(rt=rt, vault_reconciler=reconciler, user_service=MagicMock())

        handler = registry["/settings/vault/preview", "POST"]
        html = to_xml(await handler(_request()))

        assert "Allow SKUEL to sync" in html
        assert "periodic_notes/" in html
        # Kody #527: consent reached from Preview must continue into a
        # PREVIEW, never a real sync.
        assert 'hx-post="/settings/vault/preview/consent"' in html
        assert "Allow and preview" in html
        assert 'hx-post="/settings/vault/consent"' not in html

    @pytest.mark.asyncio
    async def test_preview_consent_route_reruns_preview_not_sync(self) -> None:
        # Kody #527: the preview-consent door grants consent then re-runs the
        # DRY-RUN preview; the real sync is never invoked.
        rt, registry = route_collector()
        reconciler = MagicMock()
        reconciler.grant_consent = AsyncMock(return_value=Result.ok(None))
        reconciler.preview = AsyncMock(
            return_value=Result.ok(VaultSyncPreview(would_ingest_count=1, would_ingest_new=1))
        )
        reconciler.sync = AsyncMock()
        create_vault_routes(rt=rt, vault_reconciler=reconciler, user_service=MagicMock())

        handler = registry["/settings/vault/preview/consent", "POST"]
        html = to_xml(await handler(_request()))

        reconciler.grant_consent.assert_awaited_once()
        reconciler.preview.assert_awaited_once()
        reconciler.sync.assert_not_called()
        assert "nothing has been changed" in html

    @pytest.mark.asyncio
    async def test_zero_count_preview_with_warnings_is_not_in_sync(self) -> None:
        # Kody #527: a refused mass deletion must never hide behind an
        # "already in sync" header just because every count is zero.
        rt, registry = route_collector()
        reconciler = MagicMock()
        reconciler.preview = AsyncMock(
            return_value=Result.ok(
                VaultSyncPreview(
                    refusal_warning=(
                        "Deletion reconciliation refused: 12 of 15 tracked files "
                        "would be deleted in one sync."
                    )
                )
            )
        )
        create_vault_routes(rt=rt, vault_reconciler=reconciler, user_service=MagicMock())

        handler = registry["/settings/vault/preview", "POST"]
        html = to_xml(await handler(_request()))

        assert "already in sync" not in html
        assert "warning" in html.lower()
        assert "Deletion reconciliation refused" in html

    def test_a_held_deletion_is_a_warning_not_in_sync(self) -> None:
        line = (
            "deletion held for notes/old.md until notes/renamed.md can be stored — it may "
            "be that file, renamed; fix or remove it and sync again"
        )
        html = to_xml(preview_fragment(VaultSyncPreview(hold_warning=line)))

        assert "already in sync" not in html
        assert "1 warning" in html
        assert line in html

    def test_preview_button_posts_to_preview_door(self) -> None:
        # The sync page composes preview_button next to sync_button (page-level
        # render is covered in test_vault_sync_privacy_wall_route.py); assert
        # the button wiring directly — the fragment posts to the preview door.
        from ui.vault.sync_fragments import preview_button

        html = to_xml(preview_button())
        assert 'hx-post="/settings/vault/preview"' in html
        assert "Preview sync" in html


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
