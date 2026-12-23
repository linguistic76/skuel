"""
Unit Tests — the keys the context views answer with
====================================================

``UserContextService`` reshapes a user's rich context into three JSON views:

- the dashboard (``GET /api/context/dashboard``), whose ``capacity`` map holds the user's
  available minutes, workload score and preferred time;
- the summary (``GET /api/context/analysis``), whose ``key_metrics`` map holds the active
  item count, the completion rate and the learning progress;
- the health view (``GET /api/context/health``), whose ``metrics`` is the summary's
  ``key_metrics`` map.

Each map is held to its exact keys, so a key added to or dropped from a response fails here.

The summary's ``alerts`` are held to the three the context can raise (overdue tasks, at-risk
habits, more than three blocked tasks), each a map of four keys, and the health view's
recommendations to one line for each. The workload score raises none: it is at most 1.0,
and what a score at its cap means is said by the readers of ``is_overwhelmed``.
"""

from typing import cast

import pytest

from core.models.enums.scheduling_enums import TimeOfDay
from core.ports.query_types import ContextAlert
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_builder import UserContextBuilder
from core.services.user.user_context_service import UserContextService
from core.services.user_service import UserService
from core.utils.result_simplified import Result

_OWNER = "user_0123456789abcdef"


class _Builder:
    """Stands in for ``UserContextBuilder``: answers ``build_rich`` with one fixed context."""

    def __init__(self, context: RichUserContext) -> None:
        self._context = context

    async def build_rich(self, user_uid: str) -> Result[RichUserContext]:
        return Result.ok(self._context)


def _service(context: RichUserContext | None = None) -> UserContextService:
    context = context or RichUserContext(
        user_uid=_OWNER,
        active_task_uids=["task_a"],
        completed_task_uids={"task_b", "task_c", "task_d"},
        blocked_task_uids=set(),
        at_risk_habits=[],
        available_minutes_daily=90,
        current_workload_score=0.25,
        preferred_time=TimeOfDay.MORNING,
        life_path_alignment_score=0.5,
    )
    return UserContextService(
        context_builder=cast("UserContextBuilder", _Builder(context)),
        user_service=cast("UserService", object()),
    )


@pytest.mark.asyncio
async def test_the_dashboard_capacity_map_holds_minutes_workload_and_preferred_time() -> None:
    dashboard = await _service().get_context_dashboard(_OWNER)

    assert dashboard.is_ok, dashboard
    assert dashboard.value["capacity"] == {
        "available_minutes_daily": 90,
        "current_workload": 0.25,
        "preferred_time": "morning",
    }


@pytest.mark.asyncio
async def test_the_summary_key_metrics_map_holds_items_completion_and_learning() -> None:
    summary = await _service().get_context_summary(_OWNER)

    assert summary.is_ok, summary
    assert summary.value["key_metrics"] == {
        "active_items": 1,
        "completion_rate": 0.75,
        "learning_progress": 0.5,
    }


@pytest.mark.asyncio
async def test_the_health_metrics_map_is_the_summary_key_metrics_map() -> None:
    service = _service()

    health = await service.get_context_health(_OWNER)
    summary = await service.get_context_summary(_OWNER)

    assert health.is_ok, health
    assert health.value["metrics"] == summary.value["key_metrics"]
    assert set(health.value["metrics"]) == {"active_items", "completion_rate", "learning_progress"}


def test_an_alert_holds_its_type_severity_message_and_count() -> None:
    assert set(ContextAlert.__annotations__) == {"type", "severity", "message", "item_count"}


def _troubled(workload: float) -> RichUserContext:
    """Two overdue tasks, one habit at risk and four blocked tasks, at ``workload``."""
    return RichUserContext(
        user_uid=_OWNER,
        active_task_uids=[f"task_{n}" for n in range(6)],
        overdue_task_uids=["task_0", "task_1"],
        blocked_task_uids={"task_2", "task_3", "task_4", "task_5"},
        at_risk_habits=["habit_a"],
        current_workload_score=workload,
        is_overwhelmed=workload >= 1.0,
    )


# 1.6 is a score no build produces (the score is capped at 1.0): no reader waits for one.
@pytest.mark.parametrize("workload", [0.25, 1.0, 1.6], ids=["quarter", "at-the-cap", "past-it"])
@pytest.mark.asyncio
async def test_the_summary_raises_three_alerts_and_none_for_the_workload_score(
    workload: float,
) -> None:
    summary = await _service(_troubled(workload)).get_context_summary(_OWNER)

    assert summary.is_ok, summary
    assert summary.value["alerts"] == [
        {
            "type": "overdue_tasks",
            "severity": "high",
            "message": "2 tasks are overdue",
            "item_count": 2,
        },
        {
            "type": "at_risk_habits",
            "severity": "medium",
            "message": "1 habits need attention",
            "item_count": 1,
        },
        {
            "type": "blocked_tasks",
            "severity": "medium",
            "message": "4 tasks are blocked",
            "item_count": 4,
        },
    ]


@pytest.mark.parametrize("workload", [0.25, 1.0, 1.6], ids=["quarter", "at-the-cap", "past-it"])
@pytest.mark.asyncio
async def test_the_health_view_recommends_one_line_for_each_alert(workload: float) -> None:
    health = await _service(_troubled(workload)).get_context_health(_OWNER)

    assert health.is_ok, health
    assert health.value["overall_health"] == "fair"  # one alert of high severity
    assert health.value["recommendations"] == [
        "Address 2 overdue tasks to reduce backlog",
        "Focus on 1 habits that need attention",
        "Unblock 4 tasks to maintain workflow",
    ]


@pytest.mark.parametrize("workload", [1.0, 1.6], ids=["at-the-cap", "past-it"])
@pytest.mark.asyncio
async def test_a_full_day_alone_raises_no_alert(workload: float) -> None:
    context = RichUserContext(
        user_uid=_OWNER,
        active_task_uids=[f"task_{n}" for n in range(4)],
        blocked_task_uids=set(),
        at_risk_habits=[],
        current_workload_score=workload,
        is_overwhelmed=True,
    )
    service = _service(context)

    summary = await service.get_context_summary(_OWNER)
    health = await service.get_context_health(_OWNER)

    assert summary.value["alerts"] == []
    assert health.value["alerts"] == []
    assert health.value["overall_health"] == "fair"  # nothing completed, no alert
    assert health.value["recommendations"] == [
        "Consider reviewing active items - completion rate could be improved"
    ]
