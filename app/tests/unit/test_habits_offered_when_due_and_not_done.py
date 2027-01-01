"""
Unit Tests — a habit is offered only when it is due today and not done today
=============================================================================

The daily plan (``DailyPlanningMixin.get_ready_to_work_on_today``) and the schedule-aware
recommendations (``ScheduleIntelligenceMixin.get_schedule_aware_recommendations``) each ask
the calendar once which of the user's habits recur on the zone's day and are not done on
it (``CalendarService.habit_items_for_day``), and offer no other habit.

The rule is the calendar's. These tests stub the calendar, so they hold the callers only:
what each asks and how often, what it keeps of the answer, and what a failed read does.
``pending_habit_uids`` is the one reader of the day stamp both callers share. The rule
itself, over a real graph: ``tests/integration/test_habits_offered_when_due_and_not_done.py``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.models.context_types import ContextualHabit, ContextualTask
from core.models.enums.entity_enums import EntityType
from core.models.enums.habit_enums import CompletionStatus
from core.models.event.calendar_models import CalendarItem, CalendarItemType, pending_habit_uids
from core.services.user.intelligence import daily_planning
from core.services.user.intelligence.schedule_intelligence import ScheduleIntelligenceMixin
from core.services.user.unified_user_context import RichUserContext
from core.utils.result_simplified import Errors, Result
from core.utils.zone_context import zone_scope
from tests.unit.test_daily_planning_domain_stats import MockDailyPlanningService, make_context

if TYPE_CHECKING:
    from core.services.calendar_service import CalendarService

USER = "user_test"
DAY = date(2027, 1, 6)
VANCOUVER = ZoneInfo("America/Vancouver")
TOKYO = ZoneInfo("Asia/Tokyo")

# (the user's zone, the instant on that zone's clock, the day the calendar is asked for)
ZONE_DAYS = pytest.mark.parametrize(
    ("zone", "wall", "day"),
    [
        # 23:30 in Vancouver is already the next day in UTC
        (VANCOUVER, datetime(2027, 1, 6, 23, 30), date(2027, 1, 6)),
        (VANCOUVER, datetime(2027, 1, 7, 0, 30), date(2027, 1, 7)),
        # 00:30 in Tokyo is still the day before in UTC
        (TOKYO, datetime(2027, 1, 7, 0, 30), date(2027, 1, 7)),
    ],
    ids=["vancouver-23:30", "vancouver-00:30", "tokyo-00:30"],
)


def _travelled(when: datetime) -> time_machine.travel:
    """The clock stood on the instant, the process still on UTC: an aware datetime handed
    to ``travel`` would move the process's zone too, and a read of the host's day would
    then answer the zone's."""
    return time_machine.travel(when.timestamp(), tick=False)


def _habit_item(uid: str, status: CompletionStatus | None) -> CalendarItem:
    """A habit calendar item; ``status`` is its day stamp's state, ``None`` for no stamp."""
    return CalendarItem(
        uid=f"habit-{uid}",
        source_uid=uid,
        item_type=CalendarItemType.HABIT,
        title=uid,
        start_time=datetime(2027, 1, 6, 9),
        end_time=datetime(2027, 1, 6, 9, 15),
        occurrence_data=(
            None if status is None else {"date": DAY.isoformat(), "status": status.value}
        ),
    )


class _Calendar:
    """The calendar's two reads the hub makes: ``pending`` habits recur on the day and are
    not done on it, ``done`` ones recur and are done, any other habit does not recur."""

    def __init__(
        self, pending: tuple[str, ...] = (), done: tuple[str, ...] = (), fails: bool = False
    ) -> None:
        self.items = [_habit_item(uid, CompletionStatus.DONE) for uid in done] + [
            _habit_item(uid, CompletionStatus.PENDING) for uid in pending
        ]
        self.fails = fails
        self.habit_days_asked: list[tuple[str, date]] = []

    async def habit_items_for_day(self, user_uid: str, day: date) -> Result[list[CalendarItem]]:
        self.habit_days_asked.append((user_uid, day))
        if self.fails:
            return Result.fail(Errors.database("read", "the calendar is down"))
        return Result.ok(self.items)

    async def event_items_in_range(
        self, _user_uid: str, _start_date: date, _end_date: date
    ) -> Result[list[CalendarItem]]:
        return Result.ok([])


# =============================================================================
# The reader of the day stamp
# =============================================================================


class TestTheReaderOfTheDayStamp:
    def test_a_pending_occurrence_names_its_habit(self) -> None:
        assert pending_habit_uids([_habit_item("habit_a", CompletionStatus.PENDING)]) == {"habit_a"}

    def test_a_done_occurrence_names_no_habit(self) -> None:
        assert pending_habit_uids([_habit_item("habit_a", CompletionStatus.DONE)]) == frozenset()

    def test_an_item_with_no_day_stamp_names_no_habit(self) -> None:
        assert pending_habit_uids([_habit_item("habit_a", None)]) == frozenset()

    def test_an_event_names_no_habit(self) -> None:
        event = CalendarItem(
            uid="event-e",
            source_uid="event_e",
            item_type=CalendarItemType.EVENT,
            title="An event",
            start_time=datetime(2027, 1, 6, 9),
            end_time=datetime(2027, 1, 6, 10),
        )

        assert pending_habit_uids([event]) == frozenset()

    def test_each_item_is_read_for_itself(self) -> None:
        items = [
            _habit_item("habit_done", CompletionStatus.DONE),
            _habit_item("habit_a", CompletionStatus.PENDING),
            _habit_item("habit_bare", None),
            _habit_item("habit_b", CompletionStatus.PENDING),
        ]

        assert pending_habit_uids(items) == {"habit_a", "habit_b"}


# =============================================================================
# The daily plan
# =============================================================================


def _ranked(*uids: str) -> list[ContextualHabit]:
    return [ContextualHabit(uid=uid, title=uid) for uid in uids]


def _planner(
    calendar: _Calendar,
    ranked: tuple[str, ...] = (),
    daily: tuple[str, ...] = (),
) -> MockDailyPlanningService:
    """A planner over a user whose ranked habits are ``ranked`` and daily habits ``daily``."""
    context = make_context(user_uid=USER)
    context.active_habit_uids = list(dict.fromkeys((*ranked, *daily)))
    context.daily_habits = list(daily)
    service = MockDailyPlanningService(context=context)
    service.habits.get_at_risk_habits_for_user = AsyncMock(return_value=Result.ok(_ranked(*ranked)))
    service.calendar = cast("CalendarService", calendar)
    return service


class TestTheDailyPlan:
    @ZONE_DAYS
    @pytest.mark.asyncio
    async def test_it_asks_the_calendar_once_for_the_zones_day(
        self, zone: ZoneInfo, wall: datetime, day: date
    ) -> None:
        calendar = _Calendar(pending=("habit_a", "habit_d"))
        planner = _planner(calendar, ranked=("habit_a",), daily=("habit_d",))

        with zone_scope(zone), _travelled(wall.replace(tzinfo=zone)):
            plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert plan.value.habits == ("habit_a", "habit_d")
        assert calendar.habit_days_asked == [(USER, day)]

    @pytest.mark.asyncio
    async def test_the_first_slot_takes_the_first_three_pending_of_the_whole_ranking(
        self,
    ) -> None:
        ranked = ("habit_0", "habit_1", "habit_2", "habit_3", "habit_4", "habit_5")
        # habit_0 is done today, habit_3 does not recur today
        calendar = _Calendar(
            pending=("habit_1", "habit_2", "habit_4", "habit_5"), done=("habit_0",)
        )
        planner = _planner(calendar, ranked=ranked)

        plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert plan.value.habits == ("habit_1", "habit_2", "habit_4")
        assert [h.uid for h in plan.value.contextual_habits] == ["habit_1", "habit_2", "habit_4"]
        assert plan.value.estimated_time_minutes == 45
        # the ranking is asked for every active habit, so a pending one ranked sixth is in reach
        asked = cast("AsyncMock", planner.habits.get_at_risk_habits_for_user)
        asked.assert_awaited_once_with(planner.context, limit=len(ranked))

    @pytest.mark.asyncio
    async def test_the_daily_slot_takes_the_first_three_pending_daily_habits_left_out(
        self,
    ) -> None:
        daily = ("habit_0", "habit_1", "habit_2", "habit_3", "habit_4", "habit_5", "habit_6")
        # habit_0 is done today, habit_1 does not recur today, habit_2 is in the first slot
        calendar = _Calendar(
            pending=("habit_2", "habit_3", "habit_4", "habit_5", "habit_6"), done=("habit_0",)
        )
        planner = _planner(calendar, ranked=("habit_2",), daily=daily)

        plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert [h.uid for h in plan.value.contextual_habits] == ["habit_2"]
        assert plan.value.habits == ("habit_2", "habit_3", "habit_4", "habit_5")
        assert len(calendar.habit_days_asked) == 1

    @pytest.mark.asyncio
    async def test_every_habit_done_today_leaves_the_plan_without_a_habit(self) -> None:
        habits = ("habit_0", "habit_1")
        planner = _planner(_Calendar(done=habits), ranked=habits, daily=habits)

        plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert plan.value.habits == ()
        assert plan.value.contextual_habits == ()
        assert plan.value.estimated_time_minutes == 0

    @pytest.mark.asyncio
    async def test_a_user_with_no_habit_to_offer_costs_no_calendar_read(self) -> None:
        calendar = _Calendar()
        planner = _planner(calendar)

        plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert plan.value.habits == ()
        assert calendar.habit_days_asked == []

    @pytest.mark.asyncio
    async def test_a_failed_calendar_read_offers_no_habit_and_the_plan_still_answers(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A stdlib logger answers the same warning call and is what caplog captures.
        monkeypatch.setattr(
            daily_planning, "logger", logging.getLogger("test.daily_planning"), raising=False
        )
        calendar = _Calendar(pending=("habit_a", "habit_d"), fails=True)
        planner = _planner(calendar, ranked=("habit_a",), daily=("habit_d",))
        planner.tasks.get_actionable_tasks_for_user = AsyncMock(
            return_value=Result.ok([ContextualTask(uid="task_1", title="A task")])
        )

        with caplog.at_level(logging.WARNING, logger="test.daily_planning"):
            plan = await planner.get_ready_to_work_on_today()

        assert plan.is_ok, plan
        assert plan.value.habits == ()
        assert plan.value.contextual_habits == ()
        # the slots after the habits are planned: the handler got through
        assert plan.value.tasks == ("task_1",)
        assert plan.value.estimated_time_minutes == 30
        assert plan.value.priorities == ("Complete 1 tasks",)
        assert len(calendar.habit_days_asked) == 1
        warned = [record.getMessage() for record in caplog.records]
        assert len(warned) == 1
        assert "the calendar is down" in warned[0]


# =============================================================================
# The schedule-aware recommendations
# =============================================================================


class _Schedule(ScheduleIntelligenceMixin):
    """The schedule mixin over a context and a calendar — it reads nothing else."""

    def __init__(self, context: RichUserContext, calendar: _Calendar) -> None:
        self.context = context
        self.calendar = cast("CalendarService", calendar)


def _schedule(
    calendar: _Calendar, at_risk: tuple[str, ...] = (), daily: tuple[str, ...] = ()
) -> _Schedule:
    context = RichUserContext(user_uid=USER, at_risk_habits=list(at_risk), daily_habits=list(daily))
    return _Schedule(context, calendar)


async def _habit_recommendations(schedule: _Schedule) -> dict[str, str]:
    """Each recommended habit and the rationale it is offered with."""
    answered = await schedule.get_schedule_aware_recommendations(max_recommendations=50)
    assert answered.is_ok, answered
    habits = [rec for rec in answered.value if rec.entity_type == EntityType.HABIT.value]
    assert len({rec.uid for rec in habits}) == len(habits)
    return {rec.uid: rec.rationale for rec in habits}


PROTECT = "Protect your 0-day streak!"
MAINTAIN = "Maintain your 0-day streak"


class TestTheSchedule:
    @ZONE_DAYS
    @pytest.mark.asyncio
    async def test_it_asks_the_calendar_once_for_the_zones_day(
        self, zone: ZoneInfo, wall: datetime, day: date
    ) -> None:
        calendar = _Calendar(pending=("habit_r", "habit_d"))
        schedule = _schedule(calendar, at_risk=("habit_r",), daily=("habit_d",))

        with zone_scope(zone), _travelled(wall.replace(tzinfo=zone)):
            offered = await _habit_recommendations(schedule)

        assert offered == {"habit_r": PROTECT, "habit_d": MAINTAIN}
        assert calendar.habit_days_asked == [(USER, day)]

    @pytest.mark.asyncio
    async def test_the_at_risk_item_takes_the_first_three_pending_at_risk_habits(self) -> None:
        at_risk = ("habit_0", "habit_1", "habit_2", "habit_3", "habit_4", "habit_5")
        # habit_0 is done today, habit_2 does not recur today
        calendar = _Calendar(
            pending=("habit_1", "habit_3", "habit_4", "habit_5"), done=("habit_0",)
        )

        offered = await _habit_recommendations(_schedule(calendar, at_risk=at_risk))

        assert offered == {"habit_1": PROTECT, "habit_3": PROTECT, "habit_4": PROTECT}

    @pytest.mark.asyncio
    async def test_the_streak_item_takes_the_first_three_pending_daily_habits_not_at_risk(
        self,
    ) -> None:
        daily = ("habit_0", "habit_1", "habit_2", "habit_3", "habit_4", "habit_5")
        # habit_0 is done today, habit_1 does not recur today, habit_3 is at risk and
        # excluded before slicing so habit_2, habit_4 and habit_5 all fill the three slots
        calendar = _Calendar(
            pending=("habit_2", "habit_3", "habit_4", "habit_5"), done=("habit_0",)
        )

        offered = await _habit_recommendations(
            _schedule(calendar, at_risk=("habit_3",), daily=daily)
        )

        assert offered == {
            "habit_3": PROTECT,
            "habit_2": MAINTAIN,
            "habit_4": MAINTAIN,
            "habit_5": MAINTAIN,
        }

    @pytest.mark.asyncio
    async def test_at_risk_daily_habits_ahead_do_not_crowd_out_non_at_risk_daily_habits(
        self,
    ) -> None:
        daily = ("habit_0", "habit_1", "habit_2", "habit_3", "habit_4")
        calendar = _Calendar(pending=daily)

        offered = await _habit_recommendations(
            _schedule(calendar, at_risk=("habit_0", "habit_1", "habit_2"), daily=daily)
        )

        assert offered == {
            "habit_0": PROTECT,
            "habit_1": PROTECT,
            "habit_2": PROTECT,
            "habit_3": MAINTAIN,
            "habit_4": MAINTAIN,
        }

    @pytest.mark.asyncio
    async def test_every_habit_done_today_leaves_no_habit_recommended(self) -> None:
        habits = ("habit_0", "habit_1")
        calendar = _Calendar(done=habits)

        offered = await _habit_recommendations(_schedule(calendar, at_risk=habits, daily=habits))

        assert offered == {}
        assert len(calendar.habit_days_asked) == 1

    @pytest.mark.asyncio
    async def test_a_user_with_no_habit_to_offer_costs_no_habit_read(self) -> None:
        calendar = _Calendar()

        offered = await _habit_recommendations(_schedule(calendar))

        assert offered == {}
        assert calendar.habit_days_asked == []

    @pytest.mark.asyncio
    async def test_a_failed_habit_read_fails_the_answer(self) -> None:
        calendar = _Calendar(pending=("habit_r",), fails=True)
        schedule = _schedule(calendar, at_risk=("habit_r",))

        answered = await schedule.get_schedule_aware_recommendations()

        assert answered.is_error
        assert "the calendar is down" in answered.expect_error().message
        assert len(calendar.habit_days_asked) == 1
