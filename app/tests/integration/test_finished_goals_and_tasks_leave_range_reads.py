"""A cancelled goal or task is finished: a read that leaves out finished items leaves it out.

Ruled 2026-12-14. The Goals facade and search service already counted CANCELLED as
finished, but the facade answers a range read through its core service, whose own config
counted only COMPLETED, so the calendar and the goal metrics showed cancelled goals as
open. Every service of a domain now holds one ``DomainConfig`` (the identity test is
``tests/unit/services/test_activity_domain_config_shared.py``); these are its effects on
the readers users see, against a real graph:

- the calendar's goal and task fetches (``include_completed=False``, the view's default);
- the Today ribbon's dated read (its in-memory rule is ``ui/today/membership.py``).

FAILED was not ruled finished, so a failed task stays in.

``AnalyticsMetricsService.calculate_goal_metrics`` makes no range read: it counts a
user's goals by ``core/services/analytics/period.py``, where a cancelled goal is in no
period. That it is not counted as active is held here beside the range reads' effects.

Requires: Docker running with Neo4j testcontainer.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from core.models.enums import EntityStatus
from core.models.goal.goal import Goal
from core.models.task.task import Task
from core.services.analytics.analytics_metrics_service import AnalyticsMetricsService
from core.services.calendar_service import CalendarService
from core.utils.uid_generator import UIDGenerator

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

DAY = date(2026, 11, 10)


async def _seed_goals(services: Any, user_uid: str) -> dict[EntityStatus, str]:
    uids: dict[EntityStatus, str] = {}
    for status in (EntityStatus.ACTIVE, EntityStatus.COMPLETED, EntityStatus.CANCELLED):
        uid = UIDGenerator.generate_random_uid("goal")
        goal = Goal(
            uid=uid, title=f"{status.value} goal", user_uid=user_uid, status=status, target_date=DAY
        )
        created = await services.goals.core.backend.create(goal)
        assert created.is_ok, created
        uids[status] = uid
    return uids


async def _seed_tasks(services: Any, user_uid: str) -> dict[EntityStatus, str]:
    uids: dict[EntityStatus, str] = {}
    for status in (
        EntityStatus.ACTIVE,
        EntityStatus.COMPLETED,
        EntityStatus.CANCELLED,
        EntityStatus.FAILED,
    ):
        uid = UIDGenerator.generate_random_uid("task")
        task = Task(
            uid=uid, title=f"{status.value} task", user_uid=user_uid, status=status, due_date=DAY
        )
        created = await services.tasks.core.backend.create(task)
        assert created.is_ok, created
        uids[status] = uid
    return uids


def _calendar(services: Any) -> CalendarService:
    return CalendarService(
        tasks_service=services.tasks,
        events_service=services.events,
        habits_service=MagicMock(),
        goals_service=services.goals,
    )


async def test_the_calendar_leaves_out_a_cancelled_goal(clean_neo4j, services, test_user) -> None:
    uids = await _seed_goals(services, test_user.uid)

    items = await _calendar(services)._fetch_goals(
        test_user.uid, DAY - timedelta(days=1), DAY + timedelta(days=1), include_completed=False
    )
    shown = {item.source_uid for item in items}
    assert shown == {uids[EntityStatus.ACTIVE]}

    every = await _calendar(services)._fetch_goals(
        test_user.uid, DAY - timedelta(days=1), DAY + timedelta(days=1), include_completed=True
    )
    assert {item.source_uid for item in every} == set(uids.values())


async def test_goal_metrics_do_not_count_a_cancelled_goal_as_active(
    clean_neo4j, services, test_user
) -> None:
    await _seed_goals(services, test_user.uid)

    result = await AnalyticsMetricsService(goals_service=services.goals).calculate_goal_metrics(
        test_user.uid, DAY - timedelta(days=1), DAY + timedelta(days=1)
    )

    assert result.is_ok, result
    assert result.value["total_active"] == 1
    assert result.value["total_completed"] == 1


async def test_the_calendar_leaves_out_a_cancelled_task_and_keeps_a_failed_one(
    clean_neo4j, services, test_user
) -> None:
    uids = await _seed_tasks(services, test_user.uid)

    items = await _calendar(services)._fetch_tasks(
        test_user.uid, DAY - timedelta(days=1), DAY + timedelta(days=1), include_completed=False
    )

    assert {item.source_uid for item in items} == {
        uids[EntityStatus.ACTIVE],
        uids[EntityStatus.FAILED],
    }


async def test_the_today_dated_read_leaves_out_a_cancelled_task(
    clean_neo4j, services, test_user
) -> None:
    """The ribbon's read, as ``TodayOrchestrator.build_context`` makes it."""
    uids = await _seed_tasks(services, test_user.uid)

    result = await services.tasks.get_user_items_in_range(
        test_user.uid, DAY, DAY, include_completed=False, date_field=["due_date", "scheduled_date"]
    )

    assert result.is_ok, result
    assert {task.uid for task in result.value} == {
        uids[EntityStatus.ACTIVE],
        uids[EntityStatus.FAILED],
    }
