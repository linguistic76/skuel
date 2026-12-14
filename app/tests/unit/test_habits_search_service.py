#!/usr/bin/env python3
"""
HabitsSearchService Test Suite
===============================

Tests for search and discovery operations in HabitsSearchService.

Habits override ``get_upcoming``/``get_overdue``/``get_active`` from
TimeQueryMixin with frequency-window logic: "due" is computed from
``last_completed`` + ``recurrence_pattern`` rather than from a stored
``due_date`` column.
"""

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from core.models.enums import Domain, EntityStatus, RecurrencePattern
from core.models.habit.habit import Habit
from core.models.habit.habit_dto import HabitDTO
from core.services.habits.habits_search_service import HabitsSearchService
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import as_stored_clock, local_day_bounds, today_in
from core.utils.zone_context import current_zone

# ============================================================================
# FIXTURES
# ============================================================================


@pytest.fixture
def mock_backend() -> Any:
    backend = Mock()
    backend.find_by = AsyncMock(return_value=Result.ok([]))
    backend.get_active_habits_prioritized = AsyncMock(return_value=Result.ok([]))
    backend.upcoming_raw = AsyncMock(return_value=Result.ok([]))
    backend.overdue_raw = AsyncMock(return_value=Result.ok([]))
    backend.active_raw = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def search_service(mock_backend) -> HabitsSearchService:
    return HabitsSearchService(backend=mock_backend)


def _start_of_today() -> datetime:
    """The first instant of today in the current zone, on the stored clock — the
    naive moment a completion made just after midnight carries."""
    zone = current_zone()
    return as_stored_clock(local_day_bounds(today_in(zone), zone)[0])


def _habit(
    uid: str,
    *,
    status: EntityStatus = EntityStatus.ACTIVE,
    recurrence: str = RecurrencePattern.DAILY.value,
    last_completed: datetime | None = None,
    current_streak: int = 0,
    best_streak: int = 0,
    user_uid: str = "user_demo",
) -> Habit:
    dto = HabitDTO(
        uid=uid,
        title=f"Habit {uid}",
        user_uid=user_uid,
        domain=Domain.HEALTH,
        status=status,
        recurrence_pattern=recurrence,
        last_completed=last_completed,
        current_streak=current_streak,
        best_streak=best_streak,
        created_at=datetime.now() - timedelta(days=30),
    )
    return Habit.from_dto(dto)


# ============================================================================
# INITIALIZATION
# ============================================================================


def test_init_with_backend(mock_backend):
    service = HabitsSearchService(backend=mock_backend)
    assert service.backend == mock_backend


def test_init_without_backend():
    with pytest.raises(ValueError, match=r"[Bb]ackend is REQUIRED"):
        HabitsSearchService(backend=None)


# ============================================================================
# HARMONIZED TIME-QUERY SURFACE — DOMAIN-SPECIFIC OVERRIDES
# ============================================================================
#
# Habits override get_upcoming, get_overdue, and get_active so they can
# reason about frequency windows rather than due-date columns. These
# tests exercise the overrides end-to-end via backend.find_by().


@pytest.mark.asyncio
async def test_get_upcoming_never_completed_is_due(search_service, mock_backend):
    """Habits never completed are always upcoming."""
    habit = _habit("habit:new", last_completed=None)
    mock_backend.find_by.return_value = Result.ok([habit.to_dto().to_dict()])

    result = await search_service.get_upcoming(days_ahead=7, user_uid="user_demo")

    assert result.is_ok
    assert len(result.value) == 1
    assert result.value[0].uid == "habit:new"


@pytest.mark.asyncio
async def test_get_upcoming_excludes_paused(search_service, mock_backend):
    """Paused habits are not upcoming (INACTIVE_STATUSES includes PAUSED)."""
    paused = _habit("habit:paused", status=EntityStatus.PAUSED)
    mock_backend.find_by.return_value = Result.ok([paused.to_dto().to_dict()])

    result = await search_service.get_upcoming(user_uid="user_demo")

    assert result.is_ok
    assert result.value == []


@pytest.mark.asyncio
async def test_get_upcoming_recently_completed_is_not_due(search_service, mock_backend):
    """A daily habit completed today isn't due again yet."""
    today_completed = _habit(
        "habit:today",
        recurrence=RecurrencePattern.DAILY.value,
        last_completed=_start_of_today(),
    )
    mock_backend.find_by.return_value = Result.ok([today_completed.to_dto().to_dict()])

    result = await search_service.get_upcoming(user_uid="user_demo")

    assert result.is_ok
    assert result.value == []


@pytest.mark.asyncio
async def test_get_overdue_weekly_beyond_window(search_service, mock_backend):
    """A weekly habit last completed 10 days ago is overdue."""
    stale = _habit(
        "habit:stale",
        recurrence=RecurrencePattern.WEEKLY.value,
        last_completed=datetime.now() - timedelta(days=10),
    )
    mock_backend.find_by.return_value = Result.ok([stale.to_dto().to_dict()])

    result = await search_service.get_overdue(user_uid="user_demo")

    assert result.is_ok
    assert len(result.value) == 1
    assert result.value[0].uid == "habit:stale"


@pytest.mark.asyncio
async def test_get_overdue_excludes_archived(search_service, mock_backend):
    """Archived habits are never overdue."""
    archived = _habit(
        "habit:archived",
        status=EntityStatus.ARCHIVED,
        last_completed=datetime.now() - timedelta(days=30),
    )
    mock_backend.find_by.return_value = Result.ok([archived.to_dto().to_dict()])

    result = await search_service.get_overdue(user_uid="user_demo")

    assert result.is_ok
    assert result.value == []


@pytest.mark.asyncio
async def test_get_active_excludes_terminal_statuses_in_the_query_and_keeps_paused(
    search_service, mock_backend
):
    """Habits.get_active keeps paused entries (still 'alive') and filters IN THE
    QUERY: excluding statuses after a fetched page lets archived rows consume
    the limit and drop an alive habit past it."""
    paused = _habit("habit:paused", status=EntityStatus.PAUSED)
    active = _habit("habit:active", status=EntityStatus.ACTIVE)
    mock_backend.active_raw.return_value = Result.ok(
        [paused.to_dto().to_dict(), active.to_dto().to_dict()]
    )

    result = await search_service.get_active(user_uid="user_demo", limit=25)

    assert result.is_ok
    assert {h.uid for h in result.value} == {"habit:paused", "habit:active"}
    kwargs = mock_backend.active_raw.call_args.kwargs
    assert kwargs["user_uid"] == "user_demo"
    assert kwargs["limit"] == 25
    assert set(kwargs["exclude_statuses"]) == {
        EntityStatus.ARCHIVED.value,
        EntityStatus.COMPLETED.value,
        EntityStatus.CANCELLED.value,
    }
    mock_backend.find_by.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_active_propagates_a_failed_read(search_service, mock_backend):
    from core.utils.result_simplified import Errors

    mock_backend.active_raw.return_value = Result.fail(Errors.database("active_raw", "boom"))

    result = await search_service.get_active(user_uid="user_demo")

    assert result.is_error


# ============================================================================
# HABIT-SPECIFIC METHODS
# ============================================================================


@pytest.mark.asyncio
async def test_get_by_frequency(search_service, mock_backend):
    habit = _habit("habit:weekly", recurrence=RecurrencePattern.WEEKLY.value)
    mock_backend.find_by.return_value = Result.ok([habit.to_dto().to_dict()])

    result = await search_service.get_by_frequency(RecurrencePattern.WEEKLY)

    assert result.is_ok
    assert len(result.value) == 1
    kwargs = mock_backend.find_by.call_args.kwargs
    assert kwargs["frequency"] == RecurrencePattern.WEEKLY.value


@pytest.mark.asyncio
async def test_get_needing_attention_low_streak(search_service, mock_backend):
    """Habits with low current streak need attention."""
    low = _habit("habit:low", current_streak=1, best_streak=5)
    mock_backend.find_by.return_value = Result.ok([low.to_dto().to_dict()])

    result = await search_service.get_needing_attention("user_demo", streak_threshold=3)

    assert result.is_ok
    # best_streak (5) >= threshold (3) but current_streak (1) < threshold → lost streak
    assert len(result.value) == 1


@pytest.mark.asyncio
async def test_get_user_due_today(search_service, mock_backend):
    """Daily habit last completed yesterday is due today."""
    yesterday = datetime.combine(today_in(current_zone()) - timedelta(days=1), datetime.min.time())
    habit = _habit(
        "habit:daily",
        recurrence=RecurrencePattern.DAILY.value,
        last_completed=yesterday,
    )
    mock_backend.find_by.return_value = Result.ok([habit.to_dto().to_dict()])

    result = await search_service.get_user_due_today(user_uid="user_demo")

    assert result.is_ok
    assert len(result.value) == 1


@pytest.mark.asyncio
async def test_get_user_due_today_skips_completed_today(search_service, mock_backend):
    """Already completed today → not due."""
    today = _start_of_today()
    habit = _habit(
        "habit:done-today",
        recurrence=RecurrencePattern.DAILY.value,
        last_completed=today,
    )
    mock_backend.find_by.return_value = Result.ok([habit.to_dto().to_dict()])

    result = await search_service.get_user_due_today(user_uid="user_demo")

    assert result.is_ok
    assert result.value == []


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


# ============================================================================
# GOAL-LINK ENRICHMENT (the shared core/services/goal_links.py projection)
# ============================================================================


@pytest.mark.asyncio
async def test_enrich_with_goal_links_prefers_an_active_goal(search_service, mock_backend):
    linked, unlinked = _habit("habit_linked"), _habit("habit_unlinked")
    mock_backend.get_goal_links_for_habits = AsyncMock(
        return_value=Result.ok({linked.uid: ["goal_old", "goal_active"]})
    )

    enriched = await search_service.enrich_with_goal_links([linked, unlinked], ["goal_active"])

    assert [h.supports_goal_uid for h in enriched] == ["goal_active", None]
    mock_backend.get_goal_links_for_habits.assert_awaited_once_with(
        ["habit_linked", "habit_unlinked"]
    )


@pytest.mark.asyncio
async def test_enrich_with_goal_links_is_fail_soft(search_service, mock_backend):
    habits = [_habit("habit_a")]
    mock_backend.get_goal_links_for_habits = AsyncMock(
        return_value=Result.fail(Errors.database("get_goal_links_for_habits", "down"))
    )

    assert await search_service.enrich_with_goal_links(habits, ["goal_x"]) == habits
