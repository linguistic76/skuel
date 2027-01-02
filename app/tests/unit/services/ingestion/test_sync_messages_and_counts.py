"""Plain-English vault sync refusals and non-negative file counts.

Covers five authoring-report and counting invariants across the ingestion pipeline:

1. Singular + non-list plural UID fields (``knowledge_uid`` / ``knowledge_uids`` and
   ``learning_path_uid`` / ``learning_path_uids``) refuse with plain-English text at the
   ``preparation`` stage instead of leaking ``AttributeError`` / ``TypeError``.
2. Non-mapping ``connections:``, ``contains:``, or ``recommends:`` refuse cleanly at the
   ``preparation`` stage instead of leaking ``'list' object has no attribute 'items'``.
3. Unhashable / non-string values in Edge file fields (``from``, ``to``, ``relationship``,
   ``temporality``, ``source``) are refused by ``validate_edge_data`` without raising
   ``TypeError: unhashable type``.
4. An out-of-range moment an author dates (``created_at``, ``completed_at``, a choice's
   deadline and decision, a habit's start and last completion) refuses at the ``preparation``
   stage naming that field instead of falling through to ``stage='unknown'`` with bare
   ``'date value out of range'``.
5. Non-string top-level keys in ``user_entry`` ``metadata:`` return a ``VALIDATION``
   result with ``field='metadata'`` (classified into ``ignored``, not ``errors``) instead
   of raising a raw Pydantic ``ValidationError``.
6. ``IngestionStats.successful`` and ``IncrementalStats.files_ingested`` count distinct
   processed files without errors and never go negative when multiple error dicts or
   operation-level errors occur.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from core.ingestion.ingestion_types import IngestionResult
from core.models.enums.entity_enums import EntityType
from core.ports.vault_bridge_protocol import VaultSyncStats
from core.services.ingestion.batch import (
    classify_user_entry_failure,
    ingest_directory,
    parse_file_sync,
)
from core.services.ingestion.preparer import prepare_entity_data
from core.services.ingestion.types import (
    DeletionReconciliation,
    IncrementalStats,
    IngestionStats,
)
from core.services.ingestion.user_entry_ingestion import build_user_entry_request
from core.services.ingestion.validator import validate_edge_data, validate_file
from core.services.vault.vault_reconciler import _CONTENT_FAULT_STAGES, _merge_ingest_stats
from core.utils.result_simplified import ErrorCategory, Errors, Result
from core.utils.zone_context import zone_scope
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER

_PS_MD = Path("step.md")


# ============================================================================
# 1A. Singular + non-list plural UID fields
# ============================================================================


class TestSingularAndPluralUidFields:
    @pytest.mark.parametrize(
        ("singular_field", "plural_field"),
        [
            ("knowledge_uid", "knowledge_uids"),
            ("learning_path_uid", "learning_path_uids"),
        ],
    )
    @pytest.mark.parametrize(
        ("bad_plural", "expected_kind"),
        [
            pytest.param(None, "an empty value", id="empty"),
            pytest.param("ku.other", "text", id="str"),
            pytest.param("ku.a", "text", id="same-str"),
            pytest.param(5, "a number", id="int"),
            pytest.param({"a": 1}, "a mapping", id="dict"),
            pytest.param(True, "a boolean", id="bool"),
        ],
    )
    def test_non_list_plural_beside_singular_raises_plain_value_error(
        self,
        singular_field: str,
        plural_field: str,
        bad_plural: object,
        expected_kind: str,
    ) -> None:
        data: dict[str, Any] = {  # boundary: heterogeneous YAML frontmatter fixture
            "title": "Step",
            singular_field: "ku.a",
            plural_field: bad_plural,
        }
        with pytest.raises(ValueError) as exc:
            prepare_entity_data(EntityType.PATH_STEP, data, None, _PS_MD, INGESTION_TEST_OWNER)
        msg = str(exc.value)
        assert f"'{plural_field}'" in msg
        assert f"'{singular_field}'" in msg
        assert expected_kind in msg
        assert "has no attribute" not in msg
        assert "not iterable" not in msg

    def test_parse_file_sync_classifies_bad_plural_as_preparation_content_fault(
        self, tmp_path: Path
    ) -> None:
        file_path = tmp_path / "step.md"
        file_path.write_text(
            "---\n"
            "type: PathStep\n"
            "uid: ps.demo.step\n"
            "title: Demo Step\n"
            "knowledge_uid: ku.a\n"
            "knowledge_uids: ku.b\n"
            "---\n"
            "Body.\n",
            encoding="utf-8",
        )
        etype, edata, error = parse_file_sync(file_path, INGESTION_TEST_OWNER)
        assert etype is None and edata is None
        assert error is not None
        assert error["stage"] == "preparation"
        assert error["stage"] in _CONTENT_FAULT_STAGES
        assert "'knowledge_uids'" in error["error"]
        assert "has no attribute" not in error["error"]

    def test_valid_singular_and_plural_consolidation_unchanged(self) -> None:
        original_list = ["ku.b"]
        prepared = prepare_entity_data(
            EntityType.PATH_STEP,
            {"title": "Step", "knowledge_uid": "ku.a", "knowledge_uids": original_list},
            None,
            _PS_MD,
            INGESTION_TEST_OWNER,
        )
        assert prepared["knowledge_uids"] == ["ku.a", "ku.b"]
        assert original_list == ["ku.b"]

        deduped = prepare_entity_data(
            EntityType.PATH_STEP,
            {"title": "Step", "knowledge_uid": "ku.a", "knowledge_uids": ["ku.a", "ku.b"]},
            None,
            _PS_MD,
            INGESTION_TEST_OWNER,
        )
        assert deduped["knowledge_uids"] == ["ku.a", "ku.b"]

        solo = prepare_entity_data(
            EntityType.PATH_STEP,
            {"title": "Step", "knowledge_uid": "ku.a"},
            None,
            _PS_MD,
            INGESTION_TEST_OWNER,
        )
        assert solo["knowledge_uids"] == ["ku.a"]

        plural_only_str = prepare_entity_data(
            EntityType.PATH_STEP,
            {"title": "Step", "knowledge_uids": "ku.b"},
            None,
            _PS_MD,
            INGESTION_TEST_OWNER,
        )
        assert plural_only_str["knowledge_uids"] == "ku.b"


# ============================================================================
# 1B. Non-mapping connections / contains / recommends
# ============================================================================


class TestNonMappingRelationshipSections:
    @pytest.mark.parametrize("section", ["connections", "contains", "recommends"])
    @pytest.mark.parametrize(
        ("bad_value", "expected_kind"),
        [
            pytest.param(["ku.a"], "a list", id="list"),
            pytest.param("ku.a", "text", id="str"),
            pytest.param(5, "a number", id="int"),
            pytest.param(True, "a boolean", id="bool"),
        ],
    )
    def test_non_mapping_section_raises_plain_value_error(
        self, section: str, bad_value: object, expected_kind: str
    ) -> None:
        data: dict[str, Any] = {  # boundary: heterogeneous YAML frontmatter fixture
            "title": "Step",
            section: bad_value,
        }
        with pytest.raises(ValueError) as exc:
            prepare_entity_data(EntityType.PATH_STEP, data, None, _PS_MD, INGESTION_TEST_OWNER)
        msg = str(exc.value)
        assert f"'{section}'" in msg
        assert "mapping" in msg
        assert expected_kind in msg
        assert "has no attribute" not in msg

    @pytest.mark.parametrize("section", ["connections", "contains", "recommends"])
    @pytest.mark.parametrize("empty_value", [None, {}, []])
    def test_empty_or_null_section_still_skipped(self, section: str, empty_value: object) -> None:
        prepared = prepare_entity_data(
            EntityType.PATH_STEP,
            {"title": "Step", section: empty_value},
            None,
            _PS_MD,
            INGESTION_TEST_OWNER,
        )
        assert section not in prepared

    @pytest.mark.parametrize("section", ["connections", "contains", "recommends"])
    def test_user_entry_with_empty_list_section_remains_accepted(
        self, tmp_path: Path, section: str
    ) -> None:
        file_path = tmp_path / "note.md"
        file_path.write_text(
            f"---\ntype: user_entry\npipeline: knowledge\ntitle: Note\n{section}: []\n---\nBody.\n",
            encoding="utf-8",
        )
        etype, edata, error = parse_file_sync(file_path, INGESTION_TEST_OWNER)
        assert etype is EntityType.USER_ENTRY
        assert edata is not None
        assert error is None

    def test_parse_file_sync_classifies_non_mapping_connections_as_content_fault(
        self, tmp_path: Path
    ) -> None:
        file_path = tmp_path / "ku.md"
        file_path.write_text(
            "---\ntype: ku\nuid: ku.demo\ntitle: Demo\nconnections: [ku.other]\n---\nBody.\n",
            encoding="utf-8",
        )
        etype, edata, error = parse_file_sync(file_path, INGESTION_TEST_OWNER)
        assert etype is None and edata is None
        assert error is not None
        assert error["stage"] == "preparation"
        assert error["stage"] in _CONTENT_FAULT_STAGES
        assert "'connections'" in error["error"]
        assert "mapping" in error["error"]
        assert "has no attribute" not in error["error"]


# ============================================================================
# 1C. Edge file unhashable / non-string fields
# ============================================================================


class TestEdgeNonStringAndUnhashableFields:
    @pytest.mark.parametrize("field", ["temporality", "source", "relationship", "from", "to"])
    @pytest.mark.parametrize(
        ("bad_value", "expected_kind"),
        [
            pytest.param(["value"], "a list", id="list"),
            pytest.param({"a": 1}, "a mapping", id="dict"),
            pytest.param(123, "a number", id="int"),
            pytest.param(True, "a boolean", id="bool"),
        ],
    )
    def test_validate_edge_data_refuses_non_string_without_type_error(
        self, field: str, bad_value: object, expected_kind: str
    ) -> None:
        data: dict[str, Any] = {  # boundary: heterogeneous YAML edge fixture
            "from": "ku.a",
            "to": "ku.b",
            "relationship": "REQUIRES_KNOWLEDGE",
            field: bad_value,
        }
        result = validate_edge_data(data)
        assert result.is_error
        err = result.expect_error()
        assert err.category is ErrorCategory.VALIDATION
        msg = err.display_message
        assert f"'{field}'" in msg
        assert expected_kind in msg
        assert "unhashable" not in msg

    def test_parse_file_sync_refuses_list_temporality_and_source_as_validation(
        self, tmp_path: Path
    ) -> None:
        edge_path = tmp_path / "edge.yaml"
        edge_path.write_text(
            "type: edge\n"
            "from: ku.a\n"
            "to: ku.b\n"
            "relationship: REQUIRES_KNOWLEDGE\n"
            "temporality: [days]\n"
            "source: [research]\n",
            encoding="utf-8",
        )
        etype, edata, error = parse_file_sync(edge_path, INGESTION_TEST_OWNER)
        assert etype is None and edata is None
        assert error is not None
        assert error["stage"] == "validation"
        assert error["stage"] in _CONTENT_FAULT_STAGES
        assert error["entity_type"] == "edge"
        assert "'temporality'" in error["error"]
        assert "'source'" in error["error"]
        assert "unhashable" not in error["error"]


# ============================================================================
# 2. Out-of-range moments
# ============================================================================

# Each moment a file's author dates, on a type that holds it.
_DATED_FIELDS = [
    ("ku", "created_at"),
    ("event", "completed_at"),
    ("choice", "decision_deadline"),
    ("choice", "decided_at"),
    ("habit", "started_at"),
    ("habit", "last_completed"),
]


def _dated_file(tmp_path: Path, kind: str, field_name: str, raw_value: str) -> Path:
    file_path = tmp_path / "edge-date.md"
    file_path.write_text(
        "---\n"
        f"type: {kind}\n"
        f"uid: {kind}.edge-date\n"
        "title: Edge Date\n"
        f"{field_name}: {raw_value}\n"
        "---\n"
        "Body.\n",
        encoding="utf-8",
    )
    return file_path


class TestOutOfRangeMoment:
    @pytest.mark.parametrize(("kind", "field_name"), _DATED_FIELDS)
    @pytest.mark.parametrize(
        ("raw_value", "tz_name", "expected_snippet"),
        [
            pytest.param(
                "9999-12-31T20:00:00",
                "America/Vancouver",
                "9999-12-31T20:00:00",
                id="max-moment-neg-offset",
            ),
            pytest.param("0001-01-01", "Asia/Tokyo", "0001-01-01", id="min-date-pos-offset"),
            pytest.param(
                '"9999-12-31T20:00:00"',
                "America/Vancouver",
                "9999-12-31T20:00:00",
                id="max-iso-str-neg-offset",
            ),
            pytest.param(
                '"0001-01-01T00:00:00"',
                "Asia/Tokyo",
                "0001-01-01T00:00:00",
                id="min-iso-str-pos-offset",
            ),
        ],
    )
    def test_an_out_of_range_moment_names_its_field_and_classifies_as_ignored(
        self,
        tmp_path: Path,
        kind: str,
        field_name: str,
        raw_value: str,
        tz_name: str,
        expected_snippet: str,
    ) -> None:
        file_path = _dated_file(tmp_path, kind, field_name, raw_value)
        with zone_scope(ZoneInfo(tz_name)):
            etype, edata, error = parse_file_sync(file_path, INGESTION_TEST_OWNER)

        assert etype is None and edata is None
        assert error is not None
        assert error["stage"] == "preparation"
        assert error["stage"] in _CONTENT_FAULT_STAGES
        assert f"'{field_name}'" in error["error"]
        assert expected_snippet in error["error"]
        assert "out of range" in error["error"]

        sync_stats = VaultSyncStats()
        _merge_ingest_stats(
            sync_stats,
            IncrementalStats(total_files=1, files_ingested=0, files_failed=1, errors=[error]),
            tmp_path,
        )
        assert sync_stats.files_ignored == 1
        assert sync_stats.files_failed == 0
        assert sync_stats.errors == []
        assert f"'{field_name}'" in sync_stats.ignored[0]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("kind", "field_name"), _DATED_FIELDS)
    async def test_validate_file_names_the_field_of_an_out_of_range_date(
        self, tmp_path: Path, kind: str, field_name: str
    ) -> None:
        file_path = _dated_file(tmp_path, kind, field_name, "0001-01-01")
        with zone_scope(ZoneInfo("Asia/Tokyo")):
            res = await validate_file(file_path, INGESTION_TEST_OWNER)
        assert res.is_ok
        assert not res.value.valid
        assert any(f"'{field_name}'" in err for err in res.value.errors)

    @pytest.mark.parametrize(("kind", "field_name"), _DATED_FIELDS)
    @pytest.mark.parametrize(
        ("tz_name", "stored"),
        [
            ("America/Vancouver", "9999-12-31T07:00:00Z"),
            ("Asia/Bangkok", "9999-12-30T17:00:00Z"),
        ],
    )
    @pytest.mark.parametrize("written", ["9999-12-31", "'9999-12-31'"])
    def test_the_last_day_has_a_start_quoted_or_not(
        self, tmp_path: Path, written: str, tz_name: str, stored: str, kind: str, field_name: str
    ) -> None:
        """The day's end is past the calendar; the moment a bare day names is its start."""
        file_path = _dated_file(tmp_path, kind, field_name, written)
        with zone_scope(ZoneInfo(tz_name)):
            _, entity_data, error = parse_file_sync(file_path, INGESTION_TEST_OWNER)

        assert error is None and entity_data is not None
        assert entity_data[field_name] == stored

    def test_valid_created_at_still_canonicalizes_to_utc_z(self) -> None:
        with zone_scope(ZoneInfo("America/Vancouver")):
            prepared = prepare_entity_data(
                EntityType.KU,
                {"title": "Normal", "created_at": date(2026, 6, 15)},
                None,
                Path("normal.md"),
                INGESTION_TEST_OWNER,
            )
        assert prepared["created_at"] == "2026-06-15T07:00:00Z"


# ============================================================================
# 3. user_entry non-string metadata keys
# ============================================================================


class TestUserEntryNonStringMetadataKeys:
    @pytest.mark.parametrize(
        ("bad_key", "expected_snippet"),
        [
            pytest.param(date(2026, 8, 1), "'2026-08-01'", id="date-key"),
            pytest.param(42, "42", id="int-key"),
            pytest.param(True, "'true'", id="bool-key"),
            pytest.param(None, "null", id="null-key"),
        ],
    )
    def test_non_string_metadata_key_returns_content_fault_validation_error(
        self, tmp_path: Path, bad_key: object, expected_snippet: str
    ) -> None:
        note_path = tmp_path / "note.md"
        result = build_user_entry_request(
            {"title": "Note", "pipeline": "knowledge", "metadata": {bad_key: "note"}},
            note_path,
            INGESTION_TEST_OWNER,
            "Body",
        )
        assert result.is_error
        err = result.expect_error()
        assert err.category is ErrorCategory.VALIDATION
        assert err.details.get("field") == "metadata"
        msg = err.display_message
        assert "'metadata'" in msg
        assert expected_snippet in msg
        assert "quote" in msg.lower()
        assert "UserEntryCreateRequest" not in msg

        stage, error_type = classify_user_entry_failure(err)
        assert (stage, error_type) == ("validation", "validation")
        assert stage in _CONTENT_FAULT_STAGES

        sync_stats = VaultSyncStats()
        _merge_ingest_stats(
            sync_stats,
            IncrementalStats(
                total_files=1,
                files_ingested=0,
                files_failed=1,
                errors=[
                    {
                        "file": str(note_path),
                        "error": msg,
                        "stage": stage,
                        "error_type": error_type,
                        "entity_type": EntityType.USER_ENTRY.value,
                    }
                ],
            ),
            tmp_path,
        )
        assert sync_stats.files_ignored == 1
        assert sync_stats.files_failed == 0
        assert sync_stats.errors == []

    def test_nested_date_key_in_metadata_remains_accepted(self, tmp_path: Path) -> None:
        result = build_user_entry_request(
            {
                "title": "Note",
                "pipeline": "knowledge",
                "metadata": {"nested": {date(2026, 8, 1): "note"}},
            },
            tmp_path / "note.md",
            INGESTION_TEST_OWNER,
            "Body",
        )
        assert result.is_ok
        assert result.value.metadata["nested"] == {date(2026, 8, 1): "note"}


# ============================================================================
# 4. Non-negative files_ingested / successful counts
# ============================================================================


def _make_fake_tracker(
    files_to_process: list[Path],
    *,
    stamp_result: Result[None],
    reconcile_result: Result[DeletionReconciliation] | None = None,
) -> MagicMock:
    tracker = MagicMock()
    tracker.ensure_constraints = AsyncMock(return_value=Result.ok(None))
    tracker.get_ingestion_metadata = AsyncMock(return_value=Result.ok({}))
    tracker.filter_files_needing_ingestion = MagicMock(return_value=(files_to_process, []))
    tracker.detect_and_apply_moves = AsyncMock(
        return_value=Result.ok(MagicMock(moves=[], warnings=[]))
    )
    tracker.compute_file_hash = MagicMock(return_value="hash-abc")
    tracker.update_ingestion_metadata_batch = AsyncMock(return_value=stamp_result)
    tracker.get_authored_edges = AsyncMock(return_value=Result.ok({}))
    if reconcile_result is not None:
        tracker.reconcile_deletions = AsyncMock(return_value=reconcile_result)
    else:
        tracker.reconcile_deletions = AsyncMock(
            return_value=Result.ok(
                MagicMock(
                    entities_deleted=0,
                    edges_deleted=0,
                    stale_metadata_removed=0,
                    renames=[],
                    goals_losing_contributions=(),
                    goals_losing_habits=(),
                    warnings=[],
                    held_entity_uids=[],
                    held_file_paths=[],
                    unstored_file_paths=[],
                    mass_deletion_refused=False,
                    failure=None,
                )
            )
        )
    return tracker


@pytest.mark.asyncio
class TestNonNegativeFilesIngestedCounts:
    async def test_pending_file_plus_failed_stamp_never_reports_negative(
        self, tmp_path: Path
    ) -> None:
        note = tmp_path / "note.md"
        note.write_text(
            "---\ntype: user_entry\npipeline: knowledge\ntitle: Note\n---\nBody.\n",
            encoding="utf-8",
        )
        tracker = _make_fake_tracker(
            [note],
            stamp_result=Result.fail(Errors.database("update_ingestion_metadata", "db down")),
        )

        async def _ingest_pending(
            _path: Path,
        ) -> Result[dict[str, object]]:
            return Result.ok(
                {
                    "uid": "ue_0123456789abcdef",
                    "nodes_created": 1,
                    "nodes_updated": 0,
                    "reconciliation_refusals": ["kept day"],
                }
            )

        with patch("core.services.ingestion.batch.IngestionTracker", return_value=tracker):
            res = await ingest_directory(
                directory=tmp_path,
                default_user_uid=INGESTION_TEST_OWNER,
                bulk_backend=MagicMock(),
                write_backend=MagicMock(),
                ingestion_backend=MagicMock(),
                ingest_file_fn=_ingest_pending,
                ingestion_mode="incremental",
                validate_targets=False,
            )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IncrementalStats)
        assert stats.files_ingested == 0
        assert stats.successful == 0
        assert stats.files_failed == 2
        assert len(stats.errors or []) == 2

    async def test_single_file_with_multiple_errors_plus_stamp_failure_stays_zero(
        self, tmp_path: Path
    ) -> None:
        note = tmp_path / "note.md"
        note.write_text(
            "---\ntype: user_entry\npipeline: knowledge\ntitle: Note\n---\nBody.\n",
            encoding="utf-8",
        )
        tracker = _make_fake_tracker(
            [note],
            stamp_result=Result.fail(Errors.database("update_ingestion_metadata", "db down")),
        )

        async def _ingest_extract_fail(
            _path: Path,
        ) -> Result[dict[str, object]]:
            return Result.ok(
                {
                    "uid": "ue_0123456789abcdef",
                    "nodes_created": 1,
                    "nodes_updated": 0,
                    "extraction_error": "extract failed",
                }
            )

        with patch("core.services.ingestion.batch.IngestionTracker", return_value=tracker):
            res = await ingest_directory(
                directory=tmp_path,
                default_user_uid=INGESTION_TEST_OWNER,
                bulk_backend=MagicMock(),
                write_backend=MagicMock(),
                ingestion_backend=MagicMock(),
                ingest_file_fn=_ingest_extract_fail,
                ingestion_mode="incremental",
                validate_targets=False,
            )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IncrementalStats)
        assert stats.files_ingested == 0
        assert stats.files_failed == 3
        assert len(stats.errors or []) == 3

    async def test_operation_error_does_not_subtract_from_clean_ingested_files(
        self, tmp_path: Path
    ) -> None:
        f1 = tmp_path / "a.md"
        f2 = tmp_path / "b.md"
        f1.write_text("---\ntype: ku\nuid: ku.a\ntitle: A\n---\nBody A.\n", encoding="utf-8")
        f2.write_text("---\ntype: ku\nuid: ku.b\ntitle: B\n---\nBody B.\n", encoding="utf-8")
        tracker = _make_fake_tracker(
            [f1, f2],
            stamp_result=Result.ok(None),
            reconcile_result=Result.fail(Errors.database("reconcile_deletions", "db down")),
        )
        bulk = MagicMock()
        bulk.upsert_nodes = AsyncMock(
            return_value=Result.ok(
                IngestionResult(
                    total_processed=2,
                    nodes_created=2,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                )
            )
        )
        bulk.create_relationships = AsyncMock(
            return_value=Result.ok(
                IngestionResult(
                    total_processed=2,
                    nodes_created=0,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                )
            )
        )

        write_backend = MagicMock()
        write_backend.find_existing_uids_for_label = AsyncMock(return_value=[])

        with patch("core.services.ingestion.batch.IngestionTracker", return_value=tracker):
            res = await ingest_directory(
                directory=tmp_path,
                default_user_uid=INGESTION_TEST_OWNER,
                bulk_backend=bulk,
                write_backend=write_backend,
                ingestion_backend=MagicMock(),
                ingestion_mode="incremental",
                validate_targets=False,
            )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IncrementalStats)
        assert stats.files_ingested == 2
        assert stats.files_failed == 1

        merged = VaultSyncStats()
        _merge_ingest_stats(merged, stats, tmp_path)
        assert merged.files_ignored == 0
        assert merged.files_failed == 1
        assert len(merged.errors) == 1

    async def test_failed_bulk_batch_marks_all_batch_files_un_ingested(
        self, tmp_path: Path
    ) -> None:
        for name in ("a", "b", "c"):
            (tmp_path / f"{name}.md").write_text(
                f"---\ntype: ku\nuid: ku.{name}\ntitle: {name.upper()}\n---\nBody.\n",
                encoding="utf-8",
            )
        bulk = MagicMock()
        bulk.upsert_nodes = AsyncMock(
            return_value=Result.fail(Errors.database("upsert_nodes", "neo4j down"))
        )

        res = await ingest_directory(
            directory=tmp_path,
            default_user_uid=INGESTION_TEST_OWNER,
            bulk_backend=bulk,
            write_backend=MagicMock(),
            ingestion_mode="full",
            validate_targets=False,
        )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IngestionStats)
        assert stats.successful == 0
        assert stats.failed == 1

    async def test_mix_of_clean_and_ignored_files_stays_consistent_through_merge(
        self, tmp_path: Path
    ) -> None:
        good1 = tmp_path / "good1.md"
        good2 = tmp_path / "good2.md"
        bad = tmp_path / "bad.md"
        good1.write_text("---\ntype: ku\nuid: ku.g1\ntitle: G1\n---\nBody.\n", encoding="utf-8")
        good2.write_text("---\ntype: ku\nuid: ku.g2\ntitle: G2\n---\nBody.\n", encoding="utf-8")
        bad.write_text(
            "---\ntype: ku\nuid: ku.bad\ntitle: Bad\nconnections: [ku.g1]\n---\nBody.\n",
            encoding="utf-8",
        )
        tracker = _make_fake_tracker([good1, good2, bad], stamp_result=Result.ok(None))
        bulk = MagicMock()
        bulk.upsert_nodes = AsyncMock(
            return_value=Result.ok(
                IngestionResult(
                    total_processed=2,
                    nodes_created=2,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                )
            )
        )
        bulk.create_relationships = AsyncMock(
            return_value=Result.ok(
                IngestionResult(
                    total_processed=2,
                    nodes_created=0,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                )
            )
        )

        write_backend = MagicMock()
        write_backend.find_existing_uids_for_label = AsyncMock(return_value=[])

        with patch("core.services.ingestion.batch.IngestionTracker", return_value=tracker):
            res = await ingest_directory(
                directory=tmp_path,
                default_user_uid=INGESTION_TEST_OWNER,
                bulk_backend=bulk,
                write_backend=write_backend,
                ingestion_backend=MagicMock(),
                ingestion_mode="incremental",
                validate_targets=False,
            )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IncrementalStats)
        assert stats.files_ingested == 2
        assert stats.files_failed == 1

        merged = VaultSyncStats()
        _merge_ingest_stats(merged, stats, tmp_path)
        assert merged.files_ignored == 1
        assert merged.files_failed == 0
        assert merged.errors == []
        assert "'connections'" in merged.ignored[0]

    async def test_duplicate_uid_files_both_count_un_ingested_when_relationships_fail(
        self, tmp_path: Path
    ) -> None:
        first = tmp_path / "first.md"
        second = tmp_path / "second.md"
        content = (
            "---\n"
            "type: task\n"
            "uid: task.dup.shared\n"
            "title: Shared\n"
            f"user_uid: {INGESTION_TEST_OWNER}\n"
            "connections:\n"
            "  applies_knowledge:\n"
            "    - ku.target\n"
            "---\n"
            "Body.\n"
        )
        first.write_text(content, encoding="utf-8")
        second.write_text(content, encoding="utf-8")
        tracker = _make_fake_tracker([first, second], stamp_result=Result.ok(None))
        bulk = MagicMock()
        bulk.upsert_nodes = AsyncMock(
            return_value=Result.ok(
                IngestionResult(
                    total_processed=2,
                    nodes_created=1,
                    nodes_updated=1,
                    relationships_created=0,
                    errors=[],
                )
            )
        )
        bulk.create_relationships = AsyncMock(
            return_value=Result.fail(Errors.database("create_relationships", "db down"))
        )

        with patch("core.services.ingestion.batch.IngestionTracker", return_value=tracker):
            res = await ingest_directory(
                directory=tmp_path,
                default_user_uid=INGESTION_TEST_OWNER,
                bulk_backend=bulk,
                write_backend=MagicMock(),
                ingestion_backend=MagicMock(),
                ingestion_mode="incremental",
                validate_targets=False,
            )

        assert res.is_ok
        stats = res.value
        assert isinstance(stats, IncrementalStats)
        assert stats.files_ingested == 0
        assert stats.files_failed == 1
