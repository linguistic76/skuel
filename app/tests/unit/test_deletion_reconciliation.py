"""Unit tests for IngestionTracker.reconcile_deletions.

Deletion propagation ruling (2026-06-12): a vault file deleted means the graph
entity is deleted. Covers the happy path, the moved/renamed-file guard (stale
metadata only), the mass-deletion safety valve, and the no-op cases.

Backend is mocked; file existence is real (tmp_path) since the tracker checks
the filesystem directly.
"""

from __future__ import annotations

import hashlib
import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.services.ingestion.ingestion_tracker import (
    IngestionTracker,
    deletion_hold_warning,
    edge_identity,
)
from core.utils.result_simplified import Errors, Result


def _tracker_with_tracked(rows: list[dict]) -> tuple[IngestionTracker, MagicMock]:
    backend = MagicMock()
    backend.get_tracked_files_under = AsyncMock(return_value=Result.ok(rows))
    backend.get_entity_owner_uids = AsyncMock(return_value=Result.ok([]))
    backend.delete_entities_with_metadata = AsyncMock(
        side_effect=_echo_items_as_result,
    )
    backend.delete_edge_with_metadata = AsyncMock(
        return_value=Result.ok([{"file_path": "x"}]),
    )
    backend.delete_ingestion_metadata = AsyncMock(
        return_value=Result.ok([{"deleted": 1}]),
    )
    return IngestionTracker(backend), backend


async def _echo_items_as_result(items: list[dict]) -> Result[list[dict]]:
    return Result.ok(items)


class TestReconcileDeletions:
    @pytest.mark.asyncio
    async def test_missing_file_deletes_entity(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "ku.gone.md"  # never created

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "ku.gone"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.entities_deleted == 1
        assert result.value.stale_metadata_removed == 0
        assert not result.value.mass_deletion_refused

        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(gone), "entity_uid": "ku.gone"}]

    @pytest.mark.asyncio
    async def test_moved_file_removes_stale_metadata_not_entity(self, tmp_path) -> None:
        # Same entity_uid tracked under old (missing) and new (existing) paths
        # — a rename re-ingested under the new path. Entity must survive.
        new_path = tmp_path / "renamed" / "ku.thing.md"
        new_path.parent.mkdir()
        new_path.write_text("x")
        old_path = tmp_path / "ku.thing.md"  # missing
        alive = tmp_path / "ku.other.md"
        alive.write_text("y")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(old_path), "entity_uid": "ku.thing"},
                {"file_path": str(new_path), "entity_uid": "ku.thing"},
                {"file_path": str(alive), "entity_uid": "ku.other"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.entities_deleted == 0
        assert result.value.stale_metadata_removed == 1
        backend.delete_entities_with_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_mass_deletion_refused(self, tmp_path) -> None:
        # Every tracked file missing at once = unmounted vault / sync wipe.
        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(tmp_path / "a.md"), "entity_uid": "ku.a"},
                {"file_path": str(tmp_path / "b.md"), "entity_uid": "ku.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.entities_deleted == 0
        backend.delete_entities_with_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_scoped_run_refused_when_vault_globally_gone(self, tmp_path) -> None:
        """The valve is global: even a scoped run refuses when NO tracked file
        under the directory exists (unmounted vault), in or out of scope."""
        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(tmp_path / "a.md"), "entity_uid": "ku.a"},
                {"file_path": str(tmp_path / "b.yaml"), "entity_uid": "task.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, pattern="*.md")
        assert result.is_ok
        assert result.value.mass_deletion_refused
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_scoped_wipe_propagates_when_out_of_scope_file_exists(self, tmp_path) -> None:
        """100% of in-scope files missing is NOT a vault wipe when an
        out-of-scope tracked file still exists — in-scope deletions propagate."""
        alive_yaml = tmp_path / "task.alive.yaml"
        alive_yaml.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(tmp_path / "a.md"), "entity_uid": "ku.a"},
                {"file_path": str(tmp_path / "b.md"), "entity_uid": "ku.b"},
                {"file_path": str(alive_yaml), "entity_uid": "task.alive"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, pattern="*.md")
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 2
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert {item["entity_uid"] for item in items} == {"ku.a", "ku.b"}

    @pytest.mark.asyncio
    async def test_nothing_tracked_is_noop(self, tmp_path) -> None:
        tracker, backend = _tracker_with_tracked([])
        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.entities_deleted == 0
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_deleted_edge_file_removes_relationship(self, tmp_path) -> None:
        """An Edge YAML's tracking row carries the relationship identity —
        deleting the file deletes the relationship."""
        from core.models.relationship_names import RelationshipName

        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone_edge = tmp_path / "edge-a-b.yaml"  # never created

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone_edge), "entity_uid": "edge:ku.a|RELATED_TO|ku.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.edges_deleted == 1
        assert result.value.entities_deleted == 0
        backend.delete_edge_with_metadata.assert_awaited_once_with(
            str(gone_edge), "ku.a", "ku.b", RelationshipName.RELATED_TO
        )
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_unparseable_edge_identity_cleans_tracking_only(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone_edge = tmp_path / "edge-bad.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone_edge), "entity_uid": "edge:not-an-identity"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.edges_deleted == 0
        assert result.value.stale_metadata_removed == 1
        backend.delete_edge_with_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stale_metadata_delete_failure_propagates(self, tmp_path) -> None:
        """A backend failure removing a stale (moved-file) tracking row must
        fail the reconciliation — not report a clean sync."""
        from core.utils.result_simplified import Errors

        new_path = tmp_path / "ku.thing-new.md"
        new_path.write_text("x")
        old_path = tmp_path / "ku.thing.md"  # missing
        alive = tmp_path / "ku.other.md"
        alive.write_text("y")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(old_path), "entity_uid": "ku.thing"},
                {"file_path": str(new_path), "entity_uid": "ku.thing"},
                {"file_path": str(alive), "entity_uid": "ku.other"},
            ]
        )
        backend.delete_ingestion_metadata = AsyncMock(
            return_value=Result.fail(Errors.database(operation="delete", message="boom"))
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_error

    @pytest.mark.asyncio
    async def test_pattern_scope_protects_out_of_scope_rows(self, tmp_path) -> None:
        """A *.md-scoped run has no authority over tracked YAML files — a
        missing yaml row is ignored, only the missing md row is deleted."""
        alive_md = tmp_path / "ku.alive.md"
        alive_md.write_text("x")
        gone_md = tmp_path / "ku.gone.md"  # missing, in scope
        gone_yaml = tmp_path / "task.gone.yaml"  # missing, OUT of scope

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive_md), "entity_uid": "ku.alive"},
                {"file_path": str(gone_md), "entity_uid": "ku.gone"},
                {"file_path": str(gone_yaml), "entity_uid": "task.gone"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, pattern="*.md")
        assert result.is_ok
        assert result.value.entities_deleted == 1

        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(gone_md), "entity_uid": "ku.gone"}]

    @pytest.mark.asyncio
    async def test_relative_paths_stored_canonical(self, tmp_path, monkeypatch) -> None:
        """Metadata written from a relative path reaches the backend as the
        resolved absolute string — otherwise reconciliation's absolute
        directory-prefix query would never see it and deletions would not
        propagate for relative-path callers."""
        from pathlib import Path

        monkeypatch.chdir(tmp_path)
        target = tmp_path / "ku.rel.md"
        target.write_text("x")

        backend = MagicMock()
        backend.get_ingestion_metadata = AsyncMock(return_value=Result.ok([]))
        backend.update_ingestion_metadata = AsyncMock(return_value=Result.ok([{"updated": 1}]))
        tracker = IngestionTracker(backend)

        await tracker.update_ingestion_metadata_batch([(Path("ku.rel.md"), "ku.rel", "hash", [])])

        items = backend.update_ingestion_metadata.await_args.args[0]
        assert items[0]["file_path"] == str(target.resolve())

    @pytest.mark.asyncio
    async def test_all_files_present_is_noop(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        tracker, backend = _tracker_with_tracked(
            [{"file_path": str(alive), "entity_uid": "ku.alive"}]
        )
        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.entities_deleted == 0
        backend.delete_entities_with_metadata.assert_not_called()


class TestReconcileDeletionsThresholdValve:
    """Threshold mass-deletion valve (2026-07-05 vault security review): the
    GLOBAL valve only catches everything-vanished — deleting all-but-one file
    bypassed it and wiped the graph in one sync. The threshold valve refuses
    when >= MASS_DELETION_MIN_COUNT (10) deletions exceed
    MASS_DELETION_MAX_FRACTION (0.5) of all tracked files. Evaluated AFTER the
    moved/stale split, metadata-only cleanup, and owner-scope filtering (Kody
    #524): reorganizations, malformed edges, and foreign-owned skips never
    inflate the ratio, and a refusal still leaves metadata cleanup done."""

    def _rows(self, tmp_path, present: int, missing: int) -> list[dict]:
        rows = []
        for i in range(present):
            f = tmp_path / f"ku.present-{i}.md"
            f.write_text("x")
            rows.append({"file_path": str(f), "entity_uid": f"ku.present-{i}"})
        rows.extend(
            {
                "file_path": str(tmp_path / f"ku.missing-{i}.md"),
                "entity_uid": f"ku.missing-{i}",
            }
            for i in range(missing)
        )
        return rows

    @pytest.mark.asyncio
    async def test_majority_wipe_refused_and_surfaced(self, tmp_path) -> None:
        # 12 of 15 missing (80% > 50%, 12 >= floor) but one file present, so the
        # global valve does NOT fire — the threshold valve must.
        tracker, backend = _tracker_with_tracked(self._rows(tmp_path, present=3, missing=12))

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.entities_deleted == 0
        assert result.value.stale_metadata_removed == 0
        assert result.value.refusal_warning is not None
        assert "12 of 15" in result.value.refusal_warning
        assert "ingestion dashboard" in result.value.refusal_warning
        # User-facing refusal never leaks the absolute vault root (PR 5).
        assert "this vault" in result.value.refusal_warning
        assert str(tmp_path) not in result.value.refusal_warning
        backend.delete_entities_with_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_refusal_still_cleans_stale_rows(self, tmp_path) -> None:
        # Kody #524: a refusal must not skip the metadata-only paths — a moved
        # file's stale row is cleaned even when the majority wipe is refused.
        rows = self._rows(tmp_path, present=3, missing=12)
        moved_new = tmp_path / "renamed" / "ku.moved.md"
        moved_new.parent.mkdir()
        moved_new.write_text("x")
        rows.append({"file_path": str(tmp_path / "ku.moved.md"), "entity_uid": "ku.moved"})
        rows.append({"file_path": str(moved_new), "entity_uid": "ku.moved"})
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.stale_metadata_removed == 1  # cleanup ran pre-valve
        backend.delete_ingestion_metadata.assert_awaited_once()
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_foreign_owned_skips_dont_count_toward_threshold(self, tmp_path) -> None:
        # Kody #524: the valve counts rows that would ACTUALLY delete graph
        # data. 11 of 15 missing, but all 11 are foreign-owned (skipped by the
        # owner scope) — nothing would be deleted, so the valve must not fire.
        tracker, backend = _tracker_with_tracked(self._rows(tmp_path, present=4, missing=11))
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok(
                [{"uid": f"ku.missing-{i}", "user_uid": "user_other"} for i in range(11)]
            )
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 0
        assert len(result.value.ownership_mismatches) == 11
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_all_but_one_deleted_refused(self, tmp_path) -> None:
        # The exact bypass from the security review: delete all-but-one file.
        tracker, backend = _tracker_with_tracked(self._rows(tmp_path, present=1, missing=14))

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.refusal_warning is not None
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_small_cleanup_below_floor_proceeds(self, tmp_path) -> None:
        # 3 of 5 missing = 60% but below the 10-deletion floor — small vaults
        # and small cleanups never trip the valve.
        tracker, _backend = _tracker_with_tracked(self._rows(tmp_path, present=2, missing=3))

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 3
        assert result.value.refusal_warning is None

    @pytest.mark.asyncio
    async def test_minority_deletion_proceeds(self, tmp_path) -> None:
        # 20 of 100 missing = 20% — over the floor but well under the fraction.
        tracker, _backend = _tracker_with_tracked(self._rows(tmp_path, present=80, missing=20))

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 20

    @pytest.mark.asyncio
    async def test_exactly_half_proceeds(self, tmp_path) -> None:
        # Fraction must EXCEED the ceiling: 10 of 20 = exactly 0.5 → proceeds.
        tracker, _backend = _tracker_with_tracked(self._rows(tmp_path, present=10, missing=10))

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 10

    @pytest.mark.asyncio
    async def test_big_reorg_does_not_trip_valve(self, tmp_path) -> None:
        # 12 identities all moved to new paths: 12 old rows missing, but every
        # identity is re-claimed by an existing new-path row → all stale_rows,
        # zero delete_rows. The threshold valve must not fire; only stale
        # metadata is removed.
        (tmp_path / "new").mkdir()
        rows = []
        for i in range(12):
            new_path = tmp_path / "new" / f"ku.thing-{i}.md"
            new_path.write_text("x")
            rows.append(
                {"file_path": str(tmp_path / f"ku.thing-{i}.md"), "entity_uid": f"ku.thing-{i}"}
            )
            rows.append({"file_path": str(new_path), "entity_uid": f"ku.thing-{i}"})

        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 0
        assert result.value.stale_metadata_removed >= 1
        assert result.value.refusal_warning is None
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_global_valve_also_surfaces_warning(self, tmp_path) -> None:
        # The unmount valve was refusal-by-log-line only; it now surfaces the
        # same refusal_warning shape so callers merge it into stats warnings.
        tracker, _backend = _tracker_with_tracked(
            [
                {"file_path": str(tmp_path / "a.md"), "entity_uid": "ku.a"},
                {"file_path": str(tmp_path / "b.md"), "entity_uid": "ku.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)
        assert result.is_ok
        assert result.value.mass_deletion_refused
        assert result.value.refusal_warning is not None
        assert "unmounted vault" in result.value.refusal_warning
        # User-facing refusal never leaks the absolute vault root (PR 5).
        assert "this vault" in result.value.refusal_warning
        assert str(tmp_path) not in result.value.refusal_warning


class TestReconcileDeletionsOwnerScope:
    """Owner-scoped deletion (per-user vault roots follow-up): a descriptor-
    governed sync must never delete an entity owned by a DIFFERENT user than
    the vault's owner — path prefix alone decided deletion before per-user
    roots. Foreign-owned rows are skipped (entity + tracking row survive) and
    surfaced via ownership_mismatches; ownerless SHARED entities and Edge
    YAMLs stay path-scoped."""

    @pytest.mark.asyncio
    async def test_unscoped_run_never_queries_owners(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "task.gone.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "task_gone_abc"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)  # owner_uid=None
        assert result.is_ok
        assert result.value.entities_deleted == 1
        backend.get_entity_owner_uids.assert_not_called()

    @pytest.mark.asyncio
    async def test_vault_owner_entity_deleted(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "task.gone.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "task_gone_abc"},
            ]
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "task_gone_abc", "user_uid": "user_owner"}])
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        assert result.is_ok
        assert result.value.entities_deleted == 1
        assert result.value.ownership_mismatches == []

    @pytest.mark.asyncio
    async def test_foreign_owned_entity_skipped_and_surfaced(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "task.gone.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "task_gone_abc"},
            ]
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "task_gone_abc", "user_uid": "user_victim"}])
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        assert result.is_ok
        # Entity NOT deleted, tracking row NOT removed, anomaly surfaced.
        assert result.value.entities_deleted == 0
        assert result.value.stale_metadata_removed == 0
        assert len(result.value.ownership_mismatches) == 1
        assert "task_gone_abc" in result.value.ownership_mismatches[0]
        # Path rendered vault-relative — never the absolute host path (PR 5).
        assert "task.gone.yaml" in result.value.ownership_mismatches[0]
        assert str(tmp_path) not in result.value.ownership_mismatches[0]
        backend.delete_entities_with_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_ownerless_shared_entity_still_deleted(self, tmp_path) -> None:
        # SHARED curriculum carries no user_uid → no owner row → path-scoped
        # deletion proceeds exactly as before.
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "ku.gone.md"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "ku.gone"},
            ]
        )
        backend.get_entity_owner_uids = AsyncMock(return_value=Result.ok([]))

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_admin")
        assert result.is_ok
        assert result.value.entities_deleted == 1
        assert result.value.ownership_mismatches == []

    @pytest.mark.asyncio
    async def test_owner_lookup_failure_fails_closed(self, tmp_path) -> None:
        from core.utils.result_simplified import Errors

        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone = tmp_path / "task.gone.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone), "entity_uid": "task_gone_abc"},
            ]
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.fail(Errors.database(operation="owners", message="boom"))
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        # The guard fails CLOSED: no unscoped delete slips through.
        assert result.is_error
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_foreign_owned_group_skipped(self, tmp_path) -> None:
        # Kody #522: :Group carries owner_uid (not user_uid) and is deleted by
        # the same query — the owner lookup must cover it so a foreign-owned
        # group cannot read as "ownerless" and slip past the guard.
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone_group = tmp_path / "group.gone.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone_group), "entity_uid": "group_gone_abc"},
            ]
        )
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "group_gone_abc", "user_uid": "user_teacher"}])
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        assert result.is_ok
        assert result.value.entities_deleted == 0
        assert len(result.value.ownership_mismatches) == 1
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_edge_deletion_stays_path_scoped(self, tmp_path) -> None:
        # Relationships carry no owner — an owner-scoped run still deletes a
        # vanished Edge YAML's relationship, and never queries owners for it.
        alive = tmp_path / "ku.alive.md"
        alive.write_text("x")
        gone_edge = tmp_path / "edge-a-b.yaml"

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(gone_edge), "entity_uid": "edge:ku.a|RELATED_TO|ku.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")
        assert result.is_ok
        assert result.value.edges_deleted == 1
        backend.get_entity_owner_uids.assert_not_called()


class TestReconcileDeletionsWall:
    """Wall symmetry (Codex R4): a tracked row is retracted when its file becomes
    disallowed by the vault wall, not only when deleted from disk — otherwise
    previously-synced content lingers in the graph after the wall is narrowed."""

    def _wall(self, root, *allowed):
        from core.services.ingestion.config import SyncAllowlist

        return SyncAllowlist(
            governed_root=root.resolve(),
            allowed_dirs=frozenset(a.resolve() for a in allowed),
        )

    @pytest.mark.asyncio
    async def test_walled_file_purged_even_though_present(self, tmp_path) -> None:
        # A non-staging folder that is not on the allowlist: the file exists on
        # disk but is now private, so its already-ingested entity is purged.
        (tmp_path / "periodic_notes").mkdir()
        (tmp_path / "oldnotes").mkdir()
        allowed = tmp_path / "periodic_notes" / "note.md"
        allowed.write_text("x")
        walled = tmp_path / "oldnotes" / "private.md"
        walled.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(allowed), "entity_uid": "ku.allowed"},
                {"file_path": str(walled), "entity_uid": "ku.walled"},
            ]
        )
        result = await tracker.reconcile_deletions(
            tmp_path, allowlist=self._wall(tmp_path, tmp_path / "periodic_notes")
        )
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 1
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(walled), "entity_uid": "ku.walled"}]

    @pytest.mark.asyncio
    async def test_staging_file_purged_without_allowlist(self, tmp_path) -> None:
        # The staging floor retracts too, even when no privacy wall is active.
        (tmp_path / "notes").mkdir()
        (tmp_path / "je_out").mkdir()
        alive = tmp_path / "notes" / "n.md"
        alive.write_text("x")
        staging = tmp_path / "je_out" / "transcript.md"
        staging.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(staging), "entity_uid": "ku.staging"},
            ]
        )
        result = await tracker.reconcile_deletions(tmp_path)  # allowlist=None
        assert result.is_ok
        assert result.value.entities_deleted == 1
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(staging), "entity_uid": "ku.staging"}]

    @pytest.mark.asyncio
    async def test_walled_but_reingested_at_allowed_path_survives(self, tmp_path) -> None:
        # Same entity claimed by a walled old path AND an allowed new path (a move
        # into the synced folder). Entity survives; only the stale walled row goes.
        (tmp_path / "periodic_notes").mkdir()
        (tmp_path / "oldnotes").mkdir()
        walled_old = tmp_path / "oldnotes" / "thing.md"
        walled_old.write_text("x")
        allowed_new = tmp_path / "periodic_notes" / "thing.md"
        allowed_new.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(walled_old), "entity_uid": "ku.thing"},
                {"file_path": str(allowed_new), "entity_uid": "ku.thing"},
            ]
        )
        result = await tracker.reconcile_deletions(
            tmp_path, allowlist=self._wall(tmp_path, tmp_path / "periodic_notes")
        )
        assert result.is_ok
        assert result.value.entities_deleted == 0
        assert result.value.stale_metadata_removed == 1
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_all_walled_but_present_purges_not_refused(self, tmp_path) -> None:
        # Everything walled but physically on disk: the vault is mounted, so the
        # unmount valve does NOT fire — the rows are purged (recoverable by
        # re-allowing the folder and re-syncing, since the vault is source of truth).
        (tmp_path / "oldnotes").mkdir()
        a = tmp_path / "oldnotes" / "a.md"
        a.write_text("x")
        b = tmp_path / "oldnotes" / "b.md"
        b.write_text("y")

        tracker, _backend = _tracker_with_tracked(
            [
                {"file_path": str(a), "entity_uid": "ku.a"},
                {"file_path": str(b), "entity_uid": "ku.b"},
            ]
        )
        # Allowlist points at a folder with no tracked files → everything walled.
        result = await tracker.reconcile_deletions(
            tmp_path, allowlist=self._wall(tmp_path, tmp_path / "periodic_notes")
        )
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 2

    @pytest.mark.asyncio
    async def test_je_pro_consent_narrowing_deletes_stored_entry(self, tmp_path) -> None:
        # ADR-073 amendment: a stored je_pro entry whose file flips to
        # `je_use: exemplar` (or loses `pipeline:`) withdraws consent — the file
        # is on disk but reads as not-collectible, so the node is retracted.
        (tmp_path / "je_pro").mkdir()
        (tmp_path / "knowledge").mkdir()
        narrowed = tmp_path / "je_pro" / "withdrawn.md"
        narrowed.write_text(
            "---\ntype: user_entry\npipeline: knowledge\nje_use: exemplar\n---\nBody.\n"
        )
        still_consented = tmp_path / "je_pro" / "kept.md"
        still_consented.write_text("---\ntype: user_entry\npipeline: knowledge\n---\nBody.\n")
        alive = tmp_path / "knowledge" / "note.md"
        alive.write_text("x")

        tracker, backend = _tracker_with_tracked(
            [
                {"file_path": str(narrowed), "entity_uid": "ue_withdrawn"},
                {"file_path": str(still_consented), "entity_uid": "ue_kept"},
                {"file_path": str(alive), "entity_uid": "ue_alive"},
            ]
        )
        result = await tracker.reconcile_deletions(
            tmp_path,
            allowlist=self._wall(tmp_path, tmp_path / "je_pro", tmp_path / "knowledge"),
        )
        assert result.is_ok
        assert not result.value.mass_deletion_refused
        assert result.value.entities_deleted == 1
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(narrowed), "entity_uid": "ue_withdrawn"}]


class TestGoalsLosingContributions:
    """A deleted task or event file, or a deleted CONTRIBUTES_TO_GOAL Edge YAML, takes a
    contribution from a goal; the reconciliation hands those goals to its caller, which
    announces them — no later sync can, since the tracker rows go with the deletes."""

    @staticmethod
    def _vault(tmp_path):
        for name in ("task.alive-1.md", "task.alive-2.md", "task.alive-3.md"):
            (tmp_path / name).write_text("x")
        rows = [
            {"file_path": str(tmp_path / name), "entity_uid": name.removesuffix(".md")}
            for name in ("task.alive-1.md", "task.alive-2.md", "task.alive-3.md")
        ]
        rows.append({"file_path": str(tmp_path / "task.gone.md"), "entity_uid": "task.gone"})
        rows.append(
            {
                "file_path": str(tmp_path / "gone-edge.yaml"),
                "entity_uid": "edge:event.x|CONTRIBUTES_TO_GOAL|goal.edge",
            }
        )
        return rows

    @pytest.mark.asyncio
    async def test_deleted_contributors_name_their_goals(self, tmp_path) -> None:
        tracker, backend = _tracker_with_tracked(self._vault(tmp_path))
        backend.delete_entities_with_metadata = AsyncMock(
            return_value=Result.ok(
                [{"file_path": "x", "entity_uid": "task.gone", "goal_uids": ["goal.task"]}]
            )
        )

        result = await tracker.reconcile_deletions(tmp_path)

        assert result.is_ok
        assert result.value.goals_losing_contributions == ["goal.edge", "goal.task"]
        assert result.value.failure is None

    @pytest.mark.asyncio
    async def test_a_failed_edge_delete_keeps_the_goals_already_committed(self, tmp_path) -> None:
        """The task's delete committed before the Edge YAML's failed: its goal still
        reaches the caller, beside the failure the caller reports as an error."""
        tracker, backend = _tracker_with_tracked(self._vault(tmp_path))
        backend.delete_entities_with_metadata = AsyncMock(
            return_value=Result.ok(
                [{"file_path": "x", "entity_uid": "task.gone", "goal_uids": ["goal.task"]}]
            )
        )
        backend.delete_edge_with_metadata = AsyncMock(
            return_value=Result.fail(Errors.database(message="paused", operation="delete_edge"))
        )

        result = await tracker.reconcile_deletions(tmp_path)

        assert result.is_ok
        assert result.value.entities_deleted == 1
        assert result.value.edges_deleted == 0
        assert result.value.goals_losing_contributions == ["goal.task"]
        assert result.value.failure is not None and "paused" in result.value.failure


class TestGoalsLosingHabits:
    """The habit twin: a deleted habit file, or a deleted SUPPORTS_GOAL Edge YAML, takes a
    supporting habit from a goal; the reconciliation hands those goals to its caller
    apart from the contribution ones, so each is announced on its own trigger."""

    @staticmethod
    def _vault(tmp_path):
        for name in ("habit.alive-1.md", "habit.alive-2.md", "habit.alive-3.md"):
            (tmp_path / name).write_text("x")
        rows = [
            {"file_path": str(tmp_path / name), "entity_uid": name.removesuffix(".md")}
            for name in ("habit.alive-1.md", "habit.alive-2.md", "habit.alive-3.md")
        ]
        rows.append({"file_path": str(tmp_path / "habit.gone.md"), "entity_uid": "habit.gone"})
        rows.append(
            {
                "file_path": str(tmp_path / "gone-edge.yaml"),
                "entity_uid": "edge:habit.x|SUPPORTS_GOAL|goal.edge",
            }
        )
        return rows

    @pytest.mark.asyncio
    async def test_deleted_habits_name_their_goals(self, tmp_path) -> None:
        tracker, backend = _tracker_with_tracked(self._vault(tmp_path))
        backend.delete_entities_with_metadata = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "file_path": "x",
                        "entity_uid": "habit.gone",
                        "goal_uids": [],
                        "supported_goal_uids": ["goal.habit"],
                    }
                ]
            )
        )

        result = await tracker.reconcile_deletions(tmp_path)

        assert result.is_ok
        assert result.value.goals_losing_habits == ["goal.edge", "goal.habit"]
        assert result.value.goals_losing_contributions == []


class TestReconcileDeletionsUnstoredFileHold:
    """A file this sync could not store may be a gone file renamed: while a new
    one exists, every entity and Edge deletion of a file gone from disk waits
    (``held_for_unstored``), and one line names the file to fix. One at a tracked
    path holds the uid it names, or as a new one does where it names none. A file
    that was stored (its row has its bytes, or the move pass paired it) and a
    non-entity note hold nothing, a file walled where it is is retracted, and
    the valves and the metadata-only cleanup decide exactly as without it."""

    def _vault(self, tmp_path):
        alive = tmp_path / "ku.alive.md"
        alive.write_text("---\ntype: ku\n---\n")
        gone = tmp_path / "ku.gone.md"  # never created: deleted from the vault
        rows = [
            {"file_path": str(alive), "entity_uid": "ku.alive"},
            {"file_path": str(gone), "entity_uid": "ku.gone"},
        ]
        return alive, gone, rows

    @pytest.mark.asyncio
    async def test_a_new_file_with_no_row_holds_the_deletion(self, tmp_path) -> None:
        _, _, rows = self._vault(tmp_path)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.is_ok
        assert result.value.entities_deleted == 0
        backend.delete_entities_with_metadata.assert_not_called()
        assert result.value.held_entity_uids == ["ku.gone"]
        assert result.value.unstored_file_paths == [str(broken)]
        assert result.value.hold_warning == (
            "deletion held for ku.gone.md until renamed.md can be stored — it may be "
            "that file, renamed; fix or remove it and sync again"
        )
        assert str(tmp_path) not in result.value.hold_warning
        assert not result.value.mass_deletion_refused

    @pytest.mark.asyncio
    async def test_a_new_file_that_holds_a_row_holds_nothing(self, tmp_path) -> None:
        """Stored this sync, or paired by the move pass (a pending row)."""
        _, _, rows = self._vault(tmp_path)
        stored = tmp_path / "ku.new.md"
        stored.write_text("---\ntype: ku\n---\n")
        tracker, backend = _tracker_with_tracked(
            [*rows, {"file_path": str(stored), "entity_uid": "ku.new"}]
        )
        backend.get_live_entity_uids = AsyncMock(return_value=Result.ok([]))

        # A personal vault's: the row alone says it was stored, since such a file names no uid.
        result = await tracker.reconcile_deletions(tmp_path, owner_only=True, new_files=[stored])

        assert result.value.entities_deleted == 1
        assert backend.delete_entities_with_metadata.await_args.args[0][0]["entity_uid"] == (
            "ku.gone"
        )
        assert result.value.held_entity_uids == []
        assert result.value.hold_warning is None

    @pytest.mark.parametrize(
        ("name", "text"),
        [("plain.md", "# Just a note\n"), ("Untitled.md", "")],
        ids=["untyped-note", "empty-markdown"],
    )
    @pytest.mark.asyncio
    async def test_a_non_entity_note_holds_nothing(self, tmp_path, name, text) -> None:
        _, _, rows = self._vault(tmp_path)
        note = tmp_path / name
        note.write_text(text)
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[note])

        assert result.value.entities_deleted == 1
        assert result.value.hold_warning is None

    def _over(self, tmp_path, text: str, stored: str = "---\ntype: ku\nuid: ku.over\n---\n"):
        """The vault with one more tracked file, holding ``text`` where ``stored`` was read."""
        _, _, rows = self._vault(tmp_path)
        over = tmp_path / "ku.over.md"
        over.write_text(text)
        row = {
            "file_path": str(over),
            "entity_uid": "ku.over",
            "content_hash": hashlib.sha256(stored.encode()).hexdigest(),
        }
        other = {"file_path": str(tmp_path / "ku.other.md"), "entity_uid": "ku.other"}
        return over, [*rows, other, row]

    @pytest.mark.parametrize(
        ("lines", "owner_only", "held"),
        [
            # The file names one uid: only that uid's deletion waits, whatever else is wrong.
            ("type: ku\nuid: ku.gone\nuses: ku:a\n", False, ["ku.gone"]),
            ("type: ku\nuid: ku.gone\nreviewed: 2026-02-30\n", False, ["ku.gone"]),
            ("type: kuu\nuid: ku.gone\n", False, ["ku.gone"]),
            ("type: ku\nuid: ku.over\nreviewed: 2026-02-30\n", False, []),
            # Its identity is its own file name's, or no entity's at all.
            ("type: ku\ntitle: [a]\n", False, []),
            ("type: edge\nfrom: ku.a\nuid: ku.gone\n", False, []),
            ("uid: ku.gone\n", False, []),
            # Nobody can tell: any gone file.
            ("type: ku\nuid: ku.gone\ntitle: [unclosed\n", False, ["ku.gone", "ku.other"]),
            ("type: ku\nuid: ku:gone\n", False, ["ku.gone", "ku.other"]),
            ("type: ku\nuid: 7\n", False, ["ku.gone", "ku.other"]),
            ("type: ku\nuid:\n", False, ["ku.gone", "ku.other"]),
            # A personal file authors no uid: the line it may not have claims nothing.
            ("type: goal\ntitle: 5\n", True, ["ku.gone", "ku.other"]),
            ("type: goal\nuid: ku.elsewhere\n", True, ["ku.gone", "ku.other"]),
            ("title: a loose note\n", True, []),
        ],
    )
    @pytest.mark.asyncio
    async def test_an_unstored_file_at_a_tracked_path(
        self, tmp_path, lines, owner_only, held
    ) -> None:
        over, rows = self._over(tmp_path, f"---\n{lines}---\n")
        tracker, backend = _tracker_with_tracked(rows)
        backend.get_live_entity_uids = AsyncMock(return_value=Result.ok([]))

        result = await tracker.reconcile_deletions(
            tmp_path, owner_only=owner_only, new_files=[over]
        )

        assert result.is_ok
        assert sorted(result.value.held_entity_uids) == held
        assert result.value.entities_deleted == 2 - len(held)
        assert result.value.unstored_file_paths == ([str(over)] if held else [])
        assert (result.value.hold_warning is None) is (not held)

    @pytest.mark.asyncio
    async def test_a_tracked_file_that_names_a_uid_holds_no_gone_edge_file(self, tmp_path) -> None:
        """It can be the gone file of that uid, and an Edge file is of no uid."""
        over, rows = self._over(tmp_path, "---\ntype: ku\nuid: ku.gone\nuses: ku:a\n---\n")
        gone_edge = {
            "file_path": str(tmp_path / "edge-a-b.yaml"),
            "entity_uid": "edge:ku.a|RELATED_TO|ku.b",
        }
        tracker, _ = _tracker_with_tracked([*rows, gone_edge])

        result = await tracker.reconcile_deletions(tmp_path, new_files=[over])

        assert result.value.edges_deleted == 1
        assert sorted(result.value.held_entity_uids) == ["ku.gone"]

    @pytest.mark.asyncio
    async def test_a_tracked_file_whose_bytes_are_its_rows_was_stored(self, tmp_path) -> None:
        """Whatever its text says: it is what the sync last stored, or could not fetch."""
        broken = "---\ntype: ku\ntitle: [unclosed\n---\n"
        over, rows = self._over(tmp_path, broken, stored=broken)
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[over])

        assert result.value.entities_deleted == 2
        assert result.value.hold_warning is None

    @pytest.mark.skipif(os.geteuid() == 0, reason="the superuser reads any file")
    @pytest.mark.asyncio
    async def test_a_tracked_file_nobody_can_read_holds(self, tmp_path) -> None:
        over, rows = self._over(tmp_path, "---\ntype: ku\nuid: ku.over\n---\nEdited.\n")
        tracker, _ = _tracker_with_tracked(rows)
        over.chmod(0)
        try:
            result = await tracker.reconcile_deletions(tmp_path, new_files=[over])
        finally:
            over.chmod(0o644)

        assert result.is_ok
        assert sorted(result.value.held_entity_uids) == ["ku.gone", "ku.other"]

    @pytest.mark.asyncio
    async def test_a_walled_file_whose_uid_another_file_names_is_retracted(self, tmp_path) -> None:
        """It is still at its own path, so the file naming its uid is no rename of it."""
        withdrawn, wall = self._je_pro_wall(tmp_path)
        over, rows = self._over(tmp_path, "---\ntype: ku\nuid: ku.withdrawn\nx: ku:a\n---\n")
        tracker, backend = _tracker_with_tracked(
            [rows[0], rows[-1], {"file_path": str(withdrawn), "entity_uid": "ku.withdrawn"}]
        )

        result = await tracker.reconcile_deletions(tmp_path, allowlist=wall, new_files=[over])

        [item] = backend.delete_entities_with_metadata.await_args.args[0]
        assert item["entity_uid"] == "ku.withdrawn"
        assert result.value.hold_warning is None

    @pytest.mark.asyncio
    async def test_a_tracked_file_not_on_disk_holds_nothing(self, tmp_path) -> None:
        """Listed and not fetched, its mirror copy gone: it is itself one of the gone rows."""
        over, rows = self._over(tmp_path, "---\ntype: ku\ntitle: [unclosed\n---\n")
        over.unlink()
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[over])

        assert result.value.entities_deleted == 3
        assert result.value.hold_warning is None

    @pytest.mark.asyncio
    async def test_the_line_names_only_the_files_that_hold(self, tmp_path) -> None:
        """An ordinary mistake beside a file moved over another is not the reason."""
        over, rows = self._over(tmp_path, "---\ntype: ku\nuid: ku.gone\ntitle: [a]\n---\n")
        own = tmp_path / "ku.own.md"
        own.write_text("---\ntype: ku\nuid: ku.own\ntitle: [a]\n---\n")
        tracker, _ = _tracker_with_tracked(
            [*rows, {"file_path": str(own), "entity_uid": "ku.own", "content_hash": "0"}]
        )

        result = await tracker.reconcile_deletions(tmp_path, new_files=[own, over])

        assert result.value.hold_warning == (
            "deletion held for ku.gone.md until ku.over.md can be stored — it may be "
            "that file, renamed; fix or remove it and sync again"
        )
        assert result.value.entities_deleted == 1

    @pytest.mark.asyncio
    async def test_a_value_yaml_cannot_construct_holds_and_plans(self, tmp_path) -> None:
        """``2026-02-30`` is no date: a file no reader can build is no non-entity
        note, and the plan is still made."""
        _, _, rows = self._vault(tmp_path)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\nreviewed: 2026-02-30\n---\n")
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.is_ok
        assert result.value.entities_deleted == 0
        assert result.value.held_entity_uids == ["ku.gone"]

    @staticmethod
    def _je_pro_wall(tmp_path):
        from core.services.ingestion.config import SyncAllowlist

        (tmp_path / "je_pro").mkdir()
        withdrawn = tmp_path / "je_pro" / "withdrawn.md"
        withdrawn.write_text(
            "---\ntype: user_entry\npipeline: knowledge\nje_use: exemplar\n---\nBody.\n"
        )
        wall = SyncAllowlist(
            governed_root=tmp_path.resolve(),
            allowed_dirs=frozenset({tmp_path.resolve(), (tmp_path / "je_pro").resolve()}),
        )
        return withdrawn, wall

    @pytest.mark.asyncio
    async def test_a_file_walled_where_it_is_is_retracted_beside_an_unstored_one(
        self, tmp_path
    ) -> None:
        """Consent withdrawn (``je_use: exemplar``) leaves the file at its own
        path: no renamed file, so the hold keeps only the file gone from disk."""
        _, _, rows = self._vault(tmp_path)
        withdrawn, wall = self._je_pro_wall(tmp_path)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, backend = _tracker_with_tracked(
            [*rows, {"file_path": str(withdrawn), "entity_uid": "ue_withdrawn"}]
        )

        result = await tracker.reconcile_deletions(tmp_path, allowlist=wall, new_files=[broken])

        assert result.value.entities_deleted == 1
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(withdrawn), "entity_uid": "ue_withdrawn"}]
        assert result.value.held_entity_uids == ["ku.gone"]
        assert result.value.hold_warning is not None
        assert result.value.hold_warning.startswith("deletion held for ku.gone.md until")

    @pytest.mark.asyncio
    async def test_only_files_walled_where_they_are_hold_nothing(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("---\ntype: ku\n---\n")
        withdrawn, wall = self._je_pro_wall(tmp_path)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, _ = _tracker_with_tracked(
            [
                {"file_path": str(alive), "entity_uid": "ku.alive"},
                {"file_path": str(withdrawn), "entity_uid": "ue_withdrawn"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, allowlist=wall, new_files=[broken])

        assert result.value.entities_deleted == 1
        assert result.value.held_entity_uids == []
        assert result.value.unstored_file_paths == []
        assert result.value.hold_warning is None

    @staticmethod
    def _behind_a_wall(tmp_path, gone_folder: str):
        """``periodic_notes`` open, ``knowledge`` hidden by the agent's wall."""
        (tmp_path / "periodic_notes").mkdir()
        alive = tmp_path / "periodic_notes" / "alive.md"
        alive.write_text("---\ntype: ku\n---\n")
        broken = tmp_path / "periodic_notes" / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        gone = tmp_path / gone_folder / "gone.md"  # off disk: deleted, or swept
        rows = [
            {"file_path": str(alive), "entity_uid": "ku.alive"},
            {"file_path": str(gone), "entity_uid": "ku.gone"},
        ]
        return broken, gone, rows

    @pytest.mark.asyncio
    async def test_a_gone_path_outside_the_wall_is_deleted_beside_an_unstored_one(
        self, tmp_path
    ) -> None:
        """A folder the agent's wall does not open this sync was swept from the
        mirror: consent withdrawn, not a rename, so it is retracted at once."""
        broken, gone, rows = self._behind_a_wall(tmp_path, "knowledge")
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(
            tmp_path, new_files=[broken], wall_folders=frozenset({"periodic_notes"})
        )

        assert result.value.entities_deleted == 1
        items = backend.delete_entities_with_metadata.await_args.args[0]
        assert items == [{"file_path": str(gone), "entity_uid": "ku.gone"}]
        assert result.value.held_entity_uids == []
        assert result.value.hold_warning is None

    @pytest.mark.asyncio
    async def test_a_gone_path_inside_the_wall_is_held(self, tmp_path) -> None:
        broken, _, rows = self._behind_a_wall(tmp_path, "periodic_notes")
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(
            tmp_path, new_files=[broken], wall_folders=frozenset({"periodic_notes"})
        )

        assert result.value.entities_deleted == 0
        backend.delete_entities_with_metadata.assert_not_called()
        assert result.value.held_entity_uids == ["ku.gone"]

    @pytest.mark.asyncio
    async def test_an_empty_yaml_file_holds(self, tmp_path) -> None:
        """An empty .yaml is no non-entity note: the sync reports it unread."""
        _, _, rows = self._vault(tmp_path)
        empty = tmp_path / "edge.yaml"
        empty.write_text("")
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[empty])

        assert result.value.entities_deleted == 0
        assert result.value.held_entity_uids == ["ku.gone"]

    @pytest.mark.asyncio
    async def test_a_file_not_on_disk_holds(self, tmp_path) -> None:
        """A listed file the transport could not fetch is not on disk at all."""
        _, _, rows = self._vault(tmp_path)
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[tmp_path / "unfetched.md"])

        assert result.value.entities_deleted == 0
        assert result.value.unstored_file_paths == [str(tmp_path / "unfetched.md")]

    @pytest.mark.asyncio
    async def test_an_edge_deletion_is_held_too(self, tmp_path) -> None:
        _, _, rows = self._vault(tmp_path)
        gone_edge = tmp_path / "a-related-b.yaml"
        broken = tmp_path / "a-related-b-renamed.yaml"
        broken.write_text("type: edge\nfrom: [unclosed\n")
        tracker, backend = _tracker_with_tracked(
            [
                rows[0],
                {
                    "file_path": str(gone_edge),
                    "entity_uid": edge_identity("ku.a", "RELATED_TO", "ku.b"),
                },
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.value.edges_deleted == 0
        backend.delete_edge_with_metadata.assert_not_called()
        assert result.value.held_entity_uids == []
        assert result.value.hold_warning is not None
        assert result.value.hold_warning.startswith("deletion held for a-related-b.yaml until")

    @pytest.mark.asyncio
    async def test_the_metadata_only_cleanup_still_runs(self, tmp_path) -> None:
        """A moved row (same uid at a live path) is cleaned up under the hold."""
        _, _, rows = self._vault(tmp_path)
        moved_to = tmp_path / "sub" / "ku.thing.md"
        moved_to.parent.mkdir()
        moved_to.write_text("---\ntype: ku\n---\n")
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, backend = _tracker_with_tracked(
            [
                *rows,
                {"file_path": str(tmp_path / "ku.thing.md"), "entity_uid": "ku.thing"},
                {"file_path": str(moved_to), "entity_uid": "ku.thing"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.value.stale_metadata_removed == 1
        backend.delete_ingestion_metadata.assert_awaited_once()
        assert result.value.entities_deleted == 0
        assert result.value.held_entity_uids == ["ku.gone"]

    @pytest.mark.asyncio
    async def test_the_threshold_valve_still_refuses_and_says_so(self, tmp_path) -> None:
        rows = TestReconcileDeletionsThresholdValve()._rows(tmp_path, present=3, missing=12)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.value.mass_deletion_refused
        assert result.value.refusal_warning is not None
        assert "12 of 15" in result.value.refusal_warning
        assert result.value.hold_warning is not None
        assert result.value.hold_warning.startswith(
            "deletion held for 12 files (ku.missing-0.md, ku.missing-1.md, "
            "ku.missing-10.md and 9 more) until renamed.md can be stored"
        )
        backend.delete_entities_with_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_nothing_to_delete_gives_no_hold_line(self, tmp_path) -> None:
        alive = tmp_path / "ku.alive.md"
        alive.write_text("---\ntype: ku\n---\n")
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, _ = _tracker_with_tracked([{"file_path": str(alive), "entity_uid": "ku.alive"}])

        result = await tracker.reconcile_deletions(tmp_path, new_files=[broken])

        assert result.value.hold_warning is None
        assert result.value.unstored_file_paths == []

    @pytest.mark.asyncio
    async def test_no_new_files_deletes_as_before(self, tmp_path) -> None:
        _, _, rows = self._vault(tmp_path)
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path)

        assert result.value.entities_deleted == 1
        assert result.value.hold_warning is None

    @pytest.mark.asyncio
    async def test_the_plan_names_what_it_holds(self, tmp_path) -> None:
        """The preview reads the plan: nothing listed to delete, the line instead."""
        _, gone, rows = self._vault(tmp_path)
        broken = tmp_path / "renamed.md"
        broken.write_text("---\ntype: ku\ntitle: [unclosed\n---\n")
        tracker, _ = _tracker_with_tracked(rows)

        plan = (await tracker.plan_deletions(tmp_path, new_files=[broken])).value

        assert plan.entity_deletions == ()
        assert [p.file_path for p in plan.held_for_unstored] == [str(gone)]
        assert plan.unstored_file_paths == (str(broken),)
        assert plan.hold_warning is not None


class TestOverwrittenFile:
    """The row of an entity whose file another tracked file was moved over stands at a path
    no file can have, and is planned as a gone file's: read with the file's name and what
    the file held."""

    def _vault(self, tmp_path, name: str = "b.md", uid: str = "ps.b"):
        over = tmp_path / name
        over.write_text("---\ntype: path_step\nuid: ps.a\n---\n")
        kept = f"{over}/{uid} (overwritten)"
        rows = [
            {"file_path": str(over), "entity_uid": "ps.a"},
            {"file_path": kept, "entity_uid": uid},
        ]
        return over, kept, rows

    @pytest.mark.parametrize(("pattern", "deleted"), [("*.md", 1), ("b*", 1), ("*.yaml", 0)])
    @pytest.mark.asyncio
    async def test_it_is_in_the_scope_its_file_is_in(self, tmp_path, pattern, deleted) -> None:
        _, _, rows = self._vault(tmp_path)
        tracker, _ = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path, pattern)

        assert result.value.entities_deleted == deleted
        assert result.value.warnings == ["deleted ps.b (its file b.md was overwritten)"] * deleted

    @pytest.mark.asyncio
    async def test_an_edge_reads_as_the_relationship_it_held(self, tmp_path) -> None:
        (tmp_path / "links").mkdir()
        _, kept, rows = self._vault(tmp_path, "links/b.yaml", "edge:ku.a|RELATED_TO|ku.b")
        tracker, backend = _tracker_with_tracked(rows)

        result = await tracker.reconcile_deletions(tmp_path)

        assert result.value.edges_deleted == 1
        assert backend.delete_edge_with_metadata.await_args.args[0] == kept
        assert result.value.warnings == [
            "deleted ku.a RELATED_TO ku.b (its file links/b.yaml was overwritten)"
        ]

        backend.delete_edge_with_metadata = AsyncMock(
            return_value=Result.fail(Errors.database(operation="delete", message="boom"))
        )
        failed = await tracker.reconcile_deletions(tmp_path)
        assert failed.value.failure is not None
        assert failed.value.warnings == [], "only what was deleted is said to be"

    @pytest.mark.asyncio
    async def test_another_users_entity_is_kept_and_named(self, tmp_path) -> None:
        _, _, rows = self._vault(tmp_path)
        tracker, backend = _tracker_with_tracked(rows)
        backend.get_entity_owner_uids = AsyncMock(
            return_value=Result.ok([{"uid": "ps.b", "user_uid": "user_other"}])
        )

        result = await tracker.reconcile_deletions(tmp_path, owner_uid="user_owner")

        assert result.value.entities_deleted == 0
        [line] = result.value.warnings
        assert line.startswith("deletion skipped for ps.b (its file b.md was overwritten): ")
        assert str(tmp_path) not in line

    @pytest.mark.asyncio
    async def test_its_file_put_back_where_it_was_is_no_move(self, tmp_path) -> None:
        over, kept, _ = self._vault(tmp_path)
        tracker, _ = _tracker_with_tracked(
            [
                {"file_path": str(over), "entity_uid": "ps.b"},
                {"file_path": kept, "entity_uid": "ps.b"},
            ]
        )

        result = await tracker.reconcile_deletions(tmp_path)

        assert (result.value.stale_metadata_removed, result.value.renames) == (1, [])
        assert (result.value.entities_deleted, result.value.warnings) == (0, [])

    @pytest.mark.asyncio
    async def test_the_kept_row_is_written_with_the_row_that_replaces_it(self, tmp_path) -> None:
        """One statement, with the entity's own fingerprint; a failed read stamps nothing."""
        over, kept, _ = self._vault(tmp_path)
        row = {
            "file_path": str(over),
            "entity_uid": "ps.b",
            "content_hash": "hb",
            "file_mtime": 1.0,
            "last_ingested_at": None,
            "authored_edges": ["USES_KU|outgoing|ku.b"],
        }
        tracker, backend = _tracker_with_tracked([])
        backend.get_ingestion_metadata = AsyncMock(return_value=Result.ok([row]))
        backend.get_ingestion_metadata_by_uids = AsyncMock(
            return_value=Result.ok([{"file_path": str(tmp_path / "a.md"), "entity_uid": "ps.a"}])
        )
        backend.update_ingestion_metadata = AsyncMock(return_value=Result.ok([{"updated": 2}]))
        stamp: list = [(over, "ps.a", "ha", ())]

        await tracker.update_ingestion_metadata_batch(stamp)

        (written,) = backend.update_ingestion_metadata.await_args.args
        assert [item["file_path"] for item in written] == [str(over), kept]
        assert written[1] == {**row, "file_path": kept}

        backend.update_ingestion_metadata.reset_mock()
        backend.get_ingestion_metadata_by_uids = AsyncMock(
            return_value=Result.fail(Errors.database(operation="read", message="boom"))
        )
        assert (await tracker.update_ingestion_metadata_batch(stamp)).is_error
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_file_that_still_names_its_uid_has_not_moved_away(self, tmp_path) -> None:
        """``b.md`` overwritten with a copy of ``a.md`` while ``a.md`` is edited too keeps no row."""
        a = tmp_path / "a.md"
        b = tmp_path / "b.md"
        a.write_text("---\ntype: path_step\nuid: ps.a\n---\nEdited.\n")
        b.write_text("---\ntype: path_step\nuid: ps.a\n---\nCopy.\n")
        row_a = {
            "file_path": str(a),
            "entity_uid": "ps.a",
            "content_hash": "ha0",
            "file_mtime": 1.0,
            "last_ingested_at": None,
            "authored_edges": [],
        }
        row_b = {
            "file_path": str(b),
            "entity_uid": "ps.b",
            "content_hash": "hb0",
            "file_mtime": 1.0,
            "last_ingested_at": None,
            "authored_edges": [],
        }
        tracker, backend = _tracker_with_tracked([])
        backend.get_ingestion_metadata = AsyncMock(return_value=Result.ok([row_a, row_b]))
        backend.get_ingestion_metadata_by_uids = AsyncMock(return_value=Result.ok([row_a]))
        backend.update_ingestion_metadata = AsyncMock(return_value=Result.ok([{"updated": 2}]))

        result = await tracker.update_ingestion_metadata_batch(
            [(a, "ps.a", "ha1", ()), (b, "ps.a", "ha1", ())],
            read=[a, b],
        )

        assert result.is_ok
        (written,) = backend.update_ingestion_metadata.await_args.args
        assert [item["file_path"] for item in written] == [str(a), str(b)]

    @pytest.mark.asyncio
    async def test_only_files_that_held_that_uid_are_asked(self, tmp_path) -> None:
        """``a.md`` moved over ``b.md`` keeps ``ps.b`` even when ``c.md`` is copied over ``d.md``."""
        a = tmp_path / "a.md"  # gone: moved over b.md
        b = tmp_path / "b.md"
        c = tmp_path / "c.md"  # still on disk: copied over d.md
        d = tmp_path / "d.md"
        b.write_text("---\ntype: path_step\nuid: ps.a\n---\n")
        c.write_text("---\ntype: path_step\nuid: ps.c\n---\n")
        d.write_text("---\ntype: path_step\nuid: ps.c\n---\n")
        row_b = {
            "file_path": str(b),
            "entity_uid": "ps.b",
            "content_hash": "hb",
            "file_mtime": 1.0,
            "last_ingested_at": None,
            "authored_edges": [],
        }
        row_d = {
            "file_path": str(d),
            "entity_uid": "ps.d",
            "content_hash": "hd",
            "file_mtime": 1.0,
            "last_ingested_at": None,
            "authored_edges": [],
        }
        tracker, backend = _tracker_with_tracked([])
        backend.get_ingestion_metadata = AsyncMock(return_value=Result.ok([row_b, row_d]))
        backend.get_ingestion_metadata_by_uids = AsyncMock(
            return_value=Result.ok(
                [
                    {"file_path": str(a), "entity_uid": "ps.a"},
                    {"file_path": str(c), "entity_uid": "ps.c"},
                ]
            )
        )
        backend.update_ingestion_metadata = AsyncMock(return_value=Result.ok([{"updated": 3}]))

        result = await tracker.update_ingestion_metadata_batch(
            [(b, "ps.a", "ha", ()), (d, "ps.c", "hc", ())],
            read=[b, c, d],
        )

        assert result.is_ok
        (written,) = backend.update_ingestion_metadata.await_args.args
        assert [item["file_path"] for item in written] == [
            str(b),
            str(d),
            f"{b}/ps.b (overwritten)",
        ]


@pytest.mark.parametrize(
    ("held", "unstored", "line"),
    [
        (
            ["a.md", "b.md"],
            ["x.md", "y.md"],
            "deletion held for 2 files (a.md and b.md) until x.md and y.md can be stored — "
            "either may be one of them, renamed; fix or remove them and sync again",
        ),
        (
            ["a.md"],
            ["w.md", "x.md", "y.md", "z.md"],
            "deletion held for a.md until w.md, x.md, y.md and 1 more can be stored — "
            "any of them may be that file, renamed; fix or remove them and sync again",
        ),
        (
            ["a.md", "b.md", "c.md"],
            ["x.md"],
            "deletion held for 3 files (a.md, b.md and c.md) until x.md can be stored — "
            "it may be one of them, renamed; fix or remove it and sync again",
        ),
    ],
    ids=["two-and-two", "one-and-four", "three-and-one"],
)
def test_the_hold_line_reads_for_any_count(held, unstored, line) -> None:
    assert deletion_hold_warning(held, unstored) == line
