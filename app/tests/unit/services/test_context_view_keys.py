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
"""

from typing import cast

import pytest

from core.models.enums.scheduling_enums import TimeOfDay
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


def _service() -> UserContextService:
    context = RichUserContext(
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
