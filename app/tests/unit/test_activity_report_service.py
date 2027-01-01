"""
Unit Tests for ActivityReportService
======================================

Tests create_snapshot() with pre-built UserContext.
"""

from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest

from adapters.persistence.neo4j.neo4j_mapper import to_neo4j_node
from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.models.enums.pipeline import ReportSource
from core.models.report.activity_report import ActivityReport
from core.services.report.activity_report_service import ActivityReportService
from core.services.user.unified_user_context import UserContext
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import as_utc, today_in
from core.utils.zone_context import current_zone
from tests.helpers.laptop_clock import laptop_wall
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.stored_node import STAMPS

# A report's period bounds are its midnights in the user's zone (Vancouver, the
# laptop's), held on the stored (UTC) clock — built here with laptop_wall.
pytestmark = pytest.mark.usefixtures("laptop_zone")


@pytest.fixture
def mock_backend():
    backend = MagicMock()
    backend.create = AsyncMock()
    backend.get_history = AsyncMock(return_value=Result.ok([]))
    backend.annotate = AsyncMock(return_value=Result.ok([]))
    backend.get_annotation = AsyncMock(return_value=Result.ok([]))
    backend.get_admin_snapshots = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def mock_event_bus():
    bus = MagicMock()
    bus.publish_async = AsyncMock()
    return bus


_KIND_TYPES = {
    "tasks": "task",
    "goals": "goal",
    "habits": "habit",
    "events": "event",
    "choices": "choice",
    "principles": "principle",
}

# A row that names no creation or update instant was created and last written before
# every period these tests read (a stored node always holds both stamps).
_LONG_AGO = "2025-01-01T00:00:00"


def _make_context(activity_rich: dict | None = None) -> UserContext:
    """A minimal UserContext holding ``activity_rich``'s stored rows as the build does:
    each row's properties read as its model by the reader the query executor calls."""
    merged: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
        "entities": {
            kind: [
                {
                    "entity": {
                        "entity_type": _KIND_TYPES[kind],
                        "user_uid": "user_ghost",
                        "created_at": _LONG_AGO,
                        "updated_at": _LONG_AGO,
                        **row["entity"],
                    },
                    "graph_context": row.get("graph_context", {}),
                }
                for row in rows
            ]
            for kind, rows in (activity_rich or {}).items()
        }
    }
    read_rich_context_nodes(merged)
    assert merged["unread_rich_nodes"] == (), merged["unread_rich_nodes"]
    context = UserContext(user_uid="user_ghost", username="ghost")
    context.entities_rich = merged["entities"]
    return context


@pytest.fixture
def mock_context_builder():
    builder = MagicMock()
    builder.build_rich = AsyncMock(return_value=Result.ok(_make_context()))
    return builder


@pytest.fixture
def service(mock_backend, mock_context_builder, mock_event_bus):
    sharing = MagicMock()
    sharing.get_shared_by_me = AsyncMock(return_value=Result.ok([]))
    return ActivityReportService(
        backend=mock_backend,
        context_builder=mock_context_builder,
        event_bus=mock_event_bus,
        sharing_service=sharing,
    )


# ============================================================================
# SINGLE ROUND-TRIP TESTS
# ============================================================================


class TestSnapshotAcceptsContext:
    """create_snapshot() accepts a pre-built UserContext (no internal build_rich)."""

    @pytest.mark.asyncio
    async def test_does_not_call_build_rich(self, service, mock_context_builder):
        """create_snapshot no longer calls context_builder.build_rich — context is pre-built."""
        mock_context_builder.build_rich.reset_mock()
        context = _make_context()

        await service.create_snapshot(context)

        assert mock_context_builder.build_rich.call_count == 0

    @pytest.mark.asyncio
    async def test_uses_context_user_uid_as_subject(self, service):
        """subject_uid is extracted from context.user_uid."""
        context = _make_context()

        result = await service.create_snapshot(context)

        assert result.value["subject_uid"] == "user_ghost"


# ============================================================================
# EMPTY RESULT TESTS
# ============================================================================


class TestSnapshotEmptyResult:
    """Empty entities_rich produces zero-count domain sections."""

    @pytest.mark.asyncio
    async def test_empty_result_all_domains_present(self, service):
        """Empty result still populates all 6 domain keys with zero counts."""
        result = await service.create_snapshot(_make_context())

        assert not result.is_error
        snapshot = result.value
        assert snapshot["domains"]["tasks"]["count"] == 0
        assert snapshot["domains"]["goals"]["count"] == 0
        assert snapshot["domains"]["habits"]["count"] == 0
        assert snapshot["domains"]["choices"]["count"] == 0
        assert snapshot["domains"]["events"]["count"] == 0
        assert snapshot["domains"]["principles"]["count"] == 0

    @pytest.mark.asyncio
    async def test_empty_result_metadata_correct(self, service):
        """Snapshot metadata is populated regardless of activity data."""
        result = await service.create_snapshot(_make_context(), time_period="30d")

        snapshot = result.value
        assert snapshot["subject_uid"] == "user_ghost"
        assert snapshot["time_period"] == "30d"
        assert "start_date" in snapshot
        assert "end_date" in snapshot


# ============================================================================
# DOMAIN FILTER TESTS
# ============================================================================


class TestSnapshotDomainFilter:
    """domains parameter limits which sections appear in the snapshot."""

    @pytest.mark.asyncio
    async def test_tasks_only_filter(self, service):
        """domains=['tasks'] → only tasks key in snapshot['domains']."""
        result = await service.create_snapshot(_make_context(), domains=["tasks"])

        snapshot = result.value
        assert "tasks" in snapshot["domains"]
        assert "goals" not in snapshot["domains"]
        assert "habits" not in snapshot["domains"]
        assert "choices" not in snapshot["domains"]

    @pytest.mark.asyncio
    async def test_goals_habits_filter(self, service):
        """domains=['goals','habits'] → only those two keys present."""
        result = await service.create_snapshot(_make_context(), domains=["goals", "habits"])

        snapshot = result.value
        assert "goals" in snapshot["domains"]
        assert "habits" in snapshot["domains"]
        assert "tasks" not in snapshot["domains"]
        assert "choices" not in snapshot["domains"]


# ============================================================================
# RECORD MAPPING TESTS
# ============================================================================


class TestSnapshotUnreadNodes:
    """A node the context could not read is in no domain's items; the snapshot lists it."""

    @pytest.mark.asyncio
    async def test_a_refused_node_is_listed_and_its_kind_counts_without_it(self, service):
        today = today_in(current_zone()).isoformat()
        context = _make_context(
            activity_rich={
                "tasks": [
                    {
                        "entity": {
                            "uid": "t1",
                            "title": "Reads",
                            "status": "active",
                            "due_date": today,
                        }
                    }
                ]
            }
        )
        stored: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
            "entities": {
                "tasks": [
                    {
                        "entity": {
                            "uid": "t2",
                            "title": "Does not read",
                            "entity_type": "task",
                            "user_uid": "user_ghost",
                            "priority": "urgent-ish",
                            **STAMPS,
                        },
                        "graph_context": {},
                    }
                ]
            }
        }
        read_rich_context_nodes(stored)
        context.unread_rich_nodes = stored["unread_rich_nodes"]

        result = await service.create_snapshot(context)

        assert result.is_ok, result.error
        assert [item["title"] for item in result.value["domains"]["tasks"]["items"]] == ["Reads"]
        [listed] = result.value["unread_nodes"]
        assert (listed["kind"], listed["uid"], listed["title"]) == ("task", "t2", "Does not read")
        assert "priority='urgent-ish'" in listed["reason"]

    @pytest.mark.asyncio
    async def test_a_snapshot_of_some_domains_lists_only_their_unread_nodes(self, service):
        stored: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
            "entities": {
                kind: [
                    {
                        "entity": {
                            "uid": f"{kind}_refused",
                            "title": f"Refused {kind}",
                            "entity_type": entity_type,
                            "user_uid": "user_ghost",
                            "status": "pondering",
                        },
                        "graph_context": {},
                    }
                ]
                for kind, entity_type in (("tasks", "task"), ("goals", "goal"))
            },
            "rich": {
                "path_steps": [{"step": {"uid": "", "title": "No uid", "entity_type": "path_step"}}]
            },
        }
        read_rich_context_nodes(stored)
        context = _make_context()
        context.unread_rich_nodes = stored["unread_rich_nodes"]
        assert len(context.unread_rich_nodes) == 3

        tasks_only = await service.create_snapshot(context, domains=["tasks"])
        steps_and_goals = await service.create_snapshot(context, domains=["path_steps", "goals"])

        assert [n["uid"] for n in tasks_only.value["unread_nodes"]] == ["tasks_refused"]
        assert sorted(n["kind"] for n in steps_and_goals.value["unread_nodes"]) == [
            "goal",
            "path_step",
        ]

    @pytest.mark.asyncio
    async def test_an_unread_ku_is_not_counted_or_listed_in_the_knowledge_domain(self, service):
        # A Ku's mastery score comes from its own projection, read whether or not the
        # Ku's node is; an unread Ku is named under unread_nodes and nowhere else.
        stored: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
            "rich": {
                "knowledge": [
                    {
                        "uid": uid,
                        "ku": {"uid": uid, "title": title, "entity_type": "ku", **STAMPS, **extra},
                        "graph_context": {},
                    }
                    for uid, title, extra in (
                        ("ku.t.read", "Breath", {}),
                        ("ku.t.refused", "Labels", {"domain": "feelings-ish"}),
                    )
                ]
            }
        }
        read_rich_context_nodes(stored)
        context = _make_context()
        context.knowledge_units_rich = {item["uid"]: item for item in stored["rich"]["knowledge"]}
        context.unread_rich_nodes = stored["unread_rich_nodes"]
        context.knowledge_mastery = {"ku.t.refused": 0.9, "ku.t.read": 0.4}
        context.mastered_knowledge_uids = {"ku.t.refused"}
        context.in_progress_knowledge_uids = {"ku.t.read"}

        result = await service.create_snapshot(context, domains=["knowledge"])

        knowledge = result.value["domains"]["knowledge"]
        assert (knowledge["mastered_count"], knowledge["in_progress_count"]) == (0, 1)
        assert [item["title"] for item in knowledge["items"]] == ["Breath"]
        assert [node["uid"] for node in result.value["unread_nodes"]] == ["ku.t.refused"]

        # the unread Ku is counted in neither set, whichever one holds it
        context.mastered_knowledge_uids = {"ku.t.read"}
        context.in_progress_knowledge_uids = {"ku.t.refused"}
        swapped = (await service.create_snapshot(context, domains=["knowledge"])).value
        counts = swapped["domains"]["knowledge"]
        assert (counts["mastered_count"], counts["in_progress_count"]) == (1, 0)

    @pytest.mark.asyncio
    async def test_a_context_that_read_every_node_lists_none(self, service):
        result = await service.create_snapshot(_make_context())

        assert result.is_ok, result.error
        assert result.value["unread_nodes"] == []


class TestSnapshotRecordMapping:
    """Records from entities_rich are correctly shaped into snapshot dicts."""

    @pytest.mark.asyncio
    async def test_task_records_mapped(self, service):
        """entities_rich tasks → tasks domain: the period's play (completed in it
        by ``completion_date``, or open at its end), never an old completion the
        context carried along."""
        today = today_in(current_zone()).isoformat()
        context = _make_context(
            activity_rich={
                "tasks": [
                    {
                        "entity": {
                            "uid": "t1",
                            "title": "Write tests",
                            "status": "completed",
                            "completion_date": today,
                            "priority": "high",
                            "progress": None,
                        },
                        "graph_context": {"contributing_goals": [], "applied_knowledge": []},
                    },
                    {
                        "entity": {
                            "uid": "t2",
                            "title": "Fix bug",
                            "status": "active",
                            "priority": "medium",
                            "progress": None,
                        },
                        "graph_context": {"contributing_goals": [], "applied_knowledge": []},
                    },
                    {
                        "entity": {
                            "uid": "t0",
                            "title": "Done years ago",
                            "status": "completed",
                            "completion_date": "2020-01-01",
                        },
                        "graph_context": {"contributing_goals": [], "applied_knowledge": []},
                    },
                ],
            }
        )

        result = await service.create_snapshot(context)

        tasks = result.value["domains"]["tasks"]
        assert tasks["count"] == 2
        assert tasks["completed"] == 1
        assert [item["title"] for item in tasks["items"]] == ["Write tests", "Fix bug"]

    @pytest.mark.asyncio
    async def test_closed_period_snapshot_admits_only_what_existed_by_its_end(self, service):
        """A closed calendar period's snapshot applies the generator's own
        eligibility: rows created after the period are absent, and the live
        streak — rewritten by every completion since — is not reported."""
        context = _make_context(
            activity_rich={
                "goals": [
                    {
                        "entity": {
                            "uid": "g_jan",
                            "title": "January",
                            "created_at": "2026-01-05T09:00:00",
                        }
                    },
                    {
                        "entity": {
                            "uid": "g_feb",
                            "title": "February",
                            "created_at": "2026-02-05T09:00:00",
                        }
                    },
                ],
                "habits": [
                    {
                        "entity": {
                            "uid": "h_jan",
                            "title": "Old habit",
                            "created_at": "2025-12-01T09:00:00",
                            "current_streak": 9,
                        }
                    },
                ],
                "events": [
                    {
                        "entity": {
                            "uid": "e_jan",
                            "title": "In January",
                            "event_date": "2026-01-20",
                            "status": "completed",
                            "event_type": "meeting",
                            "is_milestone_event": True,
                        }
                    },
                    {
                        "entity": {
                            "uid": "e_jan_missed",
                            "title": "Missed in January",
                            "event_date": "2026-01-22",
                            "status": "cancelled",
                            "event_type": "meeting",
                        }
                    },
                    {
                        "entity": {
                            "uid": "e_feb",
                            "title": "In February",
                            "event_date": "2026-02-02",
                        }
                    },
                ],
            }
        )

        result = await service.create_snapshot(context, time_period="2026-01")

        assert result.is_ok, result.error
        domains = result.value["domains"]
        assert [g["title"] for g in domains["goals"]["items"]] == ["January"]
        assert domains["habits"]["items"][0]["streak"] is None
        attended, missed = domains["events"]["items"]
        assert [attended["title"], missed["title"]] == ["In January", "Missed in January"]
        # Attendance is the counted fact; type, milestone flag and any other
        # status are live state and absent on a closed period.
        assert attended["status"] == "completed"
        assert missed["status"] is None
        assert attended["event_type"] is None and attended["is_milestone"] is None

    @pytest.mark.asyncio
    async def test_choice_principles_mapped(self, service):
        """guiding_principles in graph_context → choices items principles field."""
        context = _make_context(
            activity_rich={
                "choices": [
                    {
                        "entity": {
                            "uid": "c1",
                            "title": "Chose to rest",
                            "status": "active",
                        },
                        "graph_context": {
                            "guiding_principles": [
                                {"uid": "p1", "title": "Recovery"},
                                {"uid": "p2", "title": "Balance"},
                            ]
                        },
                    }
                ],
            }
        )

        result = await service.create_snapshot(context)

        choices = result.value["domains"]["choices"]
        assert choices["count"] == 1
        assert choices["items"][0]["principles"] == ["Recovery", "Balance"]

    @pytest.mark.asyncio
    async def test_event_is_milestone_mapped(self, service):
        """is_milestone comes from the entity's is_milestone_event property."""
        context = _make_context(
            activity_rich={
                "events": [
                    {
                        "entity": {
                            "uid": "e1",
                            "title": "Workshop",
                            "status": "completed",
                            "event_type": "workshop",
                            "is_milestone_event": True,
                        },
                        "graph_context": {},
                    }
                ],
            }
        )

        result = await service.create_snapshot(context)

        events = result.value["domains"]["events"]
        assert events["count"] == 1
        assert events["items"][0]["is_milestone"] is True


# ============================================================================
# PERSIST TESTS
# ============================================================================


class TestReportTitle:
    """``ActivityReport.create`` names the range the report COUNTS: a partial
    report says so and ends at its cutoff wherever only the title is shown."""

    @staticmethod
    def _create(**overrides):
        from core.models.enums.pipeline import ReportSource
        from core.models.report.activity_report import ActivityReport

        return ActivityReport.create(
            user_uid=seed_user_uid("alice"),
            subject_uid=seed_user_uid("alice"),
            content="Test content",
            processor_type=ReportSource.AUTOMATIC,
            time_period="2026-09",
            zone=ZoneInfo("America/Vancouver"),
            **overrides,
        )

    def test_a_partial_report_is_titled_through_its_cutoff(self):
        report = self._create(
            period_start=laptop_wall(2026, 9, 1),
            period_end=laptop_wall(2026, 9, 30, 23, 59, 59),
            data_cutoff=laptop_wall(2026, 9, 12, 10, 30),
        )
        assert report.title == "Activity Report — Sep 01 to Sep 12, 2026 (partial)"

    def test_a_final_report_is_titled_through_the_period_end(self):
        report = self._create(
            period_start=laptop_wall(2026, 9, 1),
            period_end=laptop_wall(2026, 9, 30, 23, 59, 59),
            data_cutoff=laptop_wall(2026, 9, 30, 23, 59, 59),
        )
        assert report.title == "Activity Report — Sep 01 to Sep 30, 2026"

    def test_the_titles_days_are_the_users_on_a_host_in_another_zone(self):
        """On a UTC host (the pinned app) an open Vancouver September at 02:00Z on
        October 1st is still September 30th for its user — the title says so."""
        from core.utils.report_periods import resolve_report_period
        from tests.helpers.forced_zone import forced_zone

        vancouver = ZoneInfo("America/Vancouver")
        with forced_zone("UTC"):
            now = datetime(2026, 10, 1, 2, 0)
            period = resolve_report_period("2026-09", now, vancouver)
            report = self._create(
                period_start=period.start,
                period_end=period.end,
                data_cutoff=period.data_cutoff(now),
            )
        assert report.title == "Activity Report — Sep 01 to Sep 30, 2026 (partial)"

    def test_a_report_without_a_cutoff_is_titled_through_the_period_end(self):
        report = self._create(
            period_start=laptop_wall(2026, 9, 1), period_end=laptop_wall(2026, 9, 7, 23, 59, 59)
        )
        assert report.title == "Activity Report — Sep 01 to Sep 07, 2026"


class TestPersist:
    """persist() delegates to backend.create()."""

    @pytest.mark.asyncio
    async def test_persist_calls_backend_create(self, service, mock_backend):
        """persist() calls backend.create() with the given report."""
        from core.models.enums.pipeline import ReportSource
        from core.models.report.activity_report import ActivityReport

        mock_backend.create.return_value = Result.ok(MagicMock())
        report = ActivityReport.create(
            user_uid=seed_user_uid("alice"),
            subject_uid=seed_user_uid("alice"),
            content="Test content",
            processor_type=ReportSource.AUTOMATIC,
            period_start=datetime.now(),
            period_end=datetime.now(),
            time_period="7d",
            zone=ZoneInfo("America/Vancouver"),
        )

        await service.persist(report)

        assert mock_backend.create.call_count == 1
        assert mock_backend.create.call_args[0][0] is report


# ============================================================================
# find_by_period — the period door's reusable-report verdict
# ============================================================================


def _period_report(token: str, cutoff: datetime | None):
    from core.models.enums.pipeline import ReportSource
    from core.models.report.activity_report import ActivityReport

    return ActivityReport(
        uid=f"ar_{token}",
        title=f"Report {token}",
        user_uid=seed_user_uid("alice"),
        subject_uid=seed_user_uid("alice"),
        processor_type=ReportSource.AUTOMATIC,
        time_period=token,
        period_start=laptop_wall(2026, 1, 1),
        period_end=laptop_wall(2026, 1, 31, 23, 59, 59, 999999),
        data_cutoff=cutoff,
    )


class TestFindByPeriod:
    """Reuse while the period stands; a closed period's partial report is stale."""

    @pytest.mark.asyncio
    async def test_reads_the_newest_owned_report_for_the_token(self, service, mock_backend):
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(None))

        result = await service.latest_for_period(
            seed_user_uid("alice"), seed_user_uid("alice"), "2026-01"
        )

        assert result.is_ok and result.value is None
        mock_backend.find_by_period.assert_awaited_once_with(
            seed_user_uid("alice"), seed_user_uid("alice"), "2026-01"
        )

    @pytest.mark.asyncio
    async def test_a_closed_periods_final_report_is_reused(self, service, mock_backend):
        final = _period_report("2026-01", laptop_wall(2026, 1, 31, 23, 59, 59, 999999))
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(final))

        result = await service.find_by_period(
            seed_user_uid("alice"), seed_user_uid("alice"), "2026-01"
        )

        assert result.is_ok and result.value is not None
        assert result.value.uid == "ar_2026-01"

    @pytest.mark.asyncio
    async def test_a_closed_periods_partial_report_is_stale_and_absent(self, service, mock_backend):
        partial = _period_report("2026-01", laptop_wall(2026, 1, 20, 9, 0))
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(partial))

        result = await service.find_by_period(
            seed_user_uid("alice"), seed_user_uid("alice"), "2026-01"
        )

        assert result.is_ok and result.value is None

    @pytest.mark.asyncio
    async def test_a_report_with_no_recorded_cutoff_is_stale_once_closed(
        self, service, mock_backend
    ):
        unknown = _period_report("2026-01", None)
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(unknown))

        result = await service.find_by_period(
            seed_user_uid("alice"), seed_user_uid("alice"), "2026-01"
        )

        assert result.is_ok and result.value is None

    @pytest.mark.asyncio
    async def test_an_open_periods_partial_report_is_reused(self, service, mock_backend):
        token = f"{datetime.now().year + 1}-01"  # next January: still open
        partial = _period_report(token, laptop_wall(2026, 1, 20, 9, 0))
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(partial))

        result = await service.find_by_period(seed_user_uid("alice"), seed_user_uid("alice"), token)

        assert result.is_ok and result.value is not None

    @pytest.mark.asyncio
    async def test_a_trailing_window_report_is_always_reused(self, service, mock_backend):
        weekly = _period_report("7d", None)
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(weekly))

        result = await service.find_by_period(seed_user_uid("alice"), seed_user_uid("alice"), "7d")

        assert result.is_ok and result.value is not None

    @pytest.mark.asyncio
    async def test_unknown_token_is_a_validation_failure(self, service, mock_backend):
        mock_backend.find_by_period = AsyncMock(return_value=Result.ok(None))

        result = await service.find_by_period(
            seed_user_uid("alice"), seed_user_uid("alice"), "someday"
        )

        assert result.is_error
        mock_backend.find_by_period.assert_not_awaited()


class TestFuturePeriods:
    """A period that has not started generates nothing on the admin paths either."""

    @pytest.mark.asyncio
    async def test_snapshot_of_a_future_period_is_refused(self, service):
        token = f"{datetime.now().year + 1}-01"
        result = await service.create_snapshot(_make_context(), time_period=token)
        assert result.is_error
        assert "has not started" in result.expect_error().message

    @pytest.mark.asyncio
    async def test_submit_report_for_an_open_period_persists_its_cutoff(
        self, service, mock_backend
    ):
        """A human-authored report of a period still open is partial like a
        generated one: the door and the detail page read the same cutoff."""
        from core.utils.period_keys import monthly_period_key

        mock_backend.create.return_value = Result.ok(MagicMock())
        token = monthly_period_key(today_in(current_zone()))

        result = await service.submit_report(
            "user_admin", seed_user_uid("alice"), "text", time_period=token
        )

        assert result.is_ok, result.error
        report = mock_backend.create.call_args[0][0]
        assert report.data_cutoff is not None and report.period_end is not None
        assert report.data_cutoff < report.period_end
        assert report.metadata["is_partial"] is True
        assert report.metadata["data_cutoff"] == report.data_cutoff.isoformat()

    @pytest.mark.asyncio
    async def test_submit_report_for_a_future_period_is_refused(self, service, mock_backend):
        token = f"{datetime.now().year + 1}-01"
        result = await service.submit_report(
            "admin_1", seed_user_uid("alice"), "text", time_period=token
        )
        assert result.is_error
        mock_backend.create.assert_not_called()


class TestRowConversion:
    """Every owner-scoped read hands the service the report the backend's mapper read
    from the stored node — the temporal fields and the JSON ``metadata`` blob included."""

    @staticmethod
    def _reading(rows: list[dict]) -> ActivityReportService:
        """The service over the real backend, its query answering ``rows``."""
        backend = build_production_backends(MagicMock(), MagicMock())["activity_report_backend"]
        backend.execute_query = AsyncMock(return_value=Result.ok(rows))  # type: ignore[method-assign]
        return ActivityReportService(
            backend=backend,
            context_builder=MagicMock(),
            event_bus=MagicMock(),
            sharing_service=MagicMock(),
        )

    @pytest.mark.asyncio
    async def test_get_for_user_decodes_the_stored_node(self):
        stored = _period_report("2026-01", laptop_wall(2026, 1, 31, 23, 59, 59, 999999))
        node = to_neo4j_node(stored, ActivityReport)
        # The node holds ISO strings for every temporal field, data_cutoff included.
        assert isinstance(node["data_cutoff"], str)

        result = await self._reading([{"n": node}]).get_for_user(
            "ar_2026-01", seed_user_uid("alice")
        )

        assert result.is_ok
        assert result.value.uid == "ar_2026-01"
        assert result.value.time_period == "2026-01"
        assert result.value.data_cutoff == as_utc(laptop_wall(2026, 1, 31, 23, 59, 59, 999999))

    @pytest.mark.asyncio
    async def test_get_history_decodes_every_row(self):
        rows = [
            {"n": to_neo4j_node(_period_report("2026-01", None), ActivityReport)},
            {"n": to_neo4j_node(_period_report("7d", None), ActivityReport)},
        ]

        result = await self._reading(rows).get_history(seed_user_uid("alice"))

        assert result.is_ok
        assert [r.time_period for r in result.value] == ["2026-01", "7d"]


class TestSubmitReportOwnership:
    """An admin-written report is the subject's own (Submit & Share arc R11): the subject
    owns it, the admin is ``created_by``, no share link is written, and the
    subject is rung through ``ActivityReportWritten`` (arc R10)."""

    @pytest.mark.asyncio
    async def test_the_subject_owns_the_report_and_the_admin_is_its_author(
        self, service, mock_backend
    ):
        mock_backend.create.return_value = Result.ok(MagicMock())

        result = await service.submit_report("user_admin", seed_user_uid("alice"), "Good week.")

        assert result.is_ok, result.error
        report = mock_backend.create.call_args[0][0]
        assert report.user_uid == seed_user_uid("alice")
        assert report.subject_uid == seed_user_uid("alice")
        assert report.created_by == "user_admin"
        assert "reviewed_by" not in report.metadata
        assert report.processor_type is ReportSource.HUMAN

    @pytest.mark.asyncio
    async def test_the_subject_is_rung_once_the_report_is_persisted(
        self, service, mock_backend, mock_event_bus
    ):
        from core.events.learning_loop_events import ActivityReportWritten

        mock_backend.create.return_value = Result.ok(MagicMock())

        result = await service.submit_report(
            "user_admin", seed_user_uid("alice"), "Good week.", time_period="7d"
        )

        assert result.is_ok, result.error
        published = [
            call.args[0]
            for call in mock_event_bus.publish_async.call_args_list
            if isinstance(call.args[0], ActivityReportWritten)
        ]
        assert len(published) == 1
        event = published[0]
        assert event.report_uid == result.value.uid
        assert event.subject_uid == seed_user_uid("alice")
        assert event.author_uid == "user_admin"
        assert event.time_period == "7d"

    @pytest.mark.asyncio
    async def test_a_failed_persist_rings_nobody(self, service, mock_backend, mock_event_bus):
        from core.events.learning_loop_events import ActivityReportWritten
        from core.utils.result_simplified import Errors

        mock_backend.create.return_value = Result.fail(Errors.database("create", "down"))

        result = await service.submit_report("user_admin", seed_user_uid("alice"), "Good week.")

        assert result.is_error
        assert not any(
            isinstance(call.args[0], ActivityReportWritten)
            for call in mock_event_bus.publish_async.call_args_list
        )

    @pytest.mark.asyncio
    async def test_the_comparison_history_asks_for_generated_reports_only(
        self, service, mock_backend
    ):
        await service.get_history(seed_user_uid("alice"), limit=5, generated_only=True)
        mock_backend.get_history.assert_awaited_once_with(seed_user_uid("alice"), 5, True)

    @pytest.mark.asyncio
    async def test_the_gradebook_history_keeps_admin_reports(self, service, mock_backend):
        await service.get_history(seed_user_uid("alice"))
        mock_backend.get_history.assert_awaited_once_with(seed_user_uid("alice"), 20, False)
