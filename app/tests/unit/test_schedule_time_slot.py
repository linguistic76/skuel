"""
Unit Tests — the slot schedule-aware recommendations are scored for
====================================================================

``ScheduleIntelligenceMixin._get_current_time_slot`` answers with the user's preferred
slot, else the clock's. ``TimeOfDay.ANYTIME`` is the default preference and means "no
preference", so it falls through to the clock — through ``TimeOfDay.from_hour``, the one
hour↔slot mapping. The scorer then has a verdict for every slot ``TimeOfDay`` has.

The free time the recommendations are ranked against comes from the calendar: the
user's events in the horizon take the minutes they overlap it, an overlap counted once,
and what is left is capped at the day's minutes. The workload score takes none of it: a
user whose score is at its cap is still offered the task and the habit that fit.

The energy a candidate is matched against is a guess from the user's workload score:
"low" above 0.7, "medium" otherwise.
"""

from datetime import date, datetime, time, timedelta

import pytest
import time_machine

from core.models.context_types import ScheduleAwareRecommendation
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.habit_enums import CompletionStatus
from core.models.enums.scheduling_enums import TimeOfDay
from core.models.event.calendar_models import CalendarItem, CalendarItemType
from core.models.habit.habit import Habit
from core.models.task.task import Task
from core.services.user.intelligence.schedule_intelligence import ScheduleIntelligenceMixin
from core.services.user.unified_user_context import RichUserContext
from core.utils.result_simplified import Errors, Result
from core.utils.zone_context import current_zone

DAY = date(2026, 10, 8)


class _Calendar:
    """The calendar reads the schedule mixin makes: fixed events, and the habits ``pending``
    today (each recurs on the day and is not done on it)."""

    def __init__(
        self,
        events: list[CalendarItem] | None = None,
        fails: bool = False,
        pending: tuple[str, ...] = (),
    ) -> None:
        self.events = events or []
        self.fails = fails
        self.pending = pending
        self.asked: list[tuple[str, date, date]] = []

    async def event_items_in_range(
        self, user_uid: str, start_date: date, end_date: date
    ) -> Result[list[CalendarItem]]:
        self.asked.append((user_uid, start_date, end_date))
        if self.fails:
            return Result.fail(Errors.database("read", "the calendar is down"))
        return Result.ok(self.events)

    async def habit_items_for_day(self, _user_uid: str, day: date) -> Result[list[CalendarItem]]:
        start = datetime.combine(day, time(9))
        return Result.ok(
            [
                CalendarItem(
                    uid=f"habit-{uid}",
                    source_uid=uid,
                    item_type=CalendarItemType.HABIT,
                    title=uid,
                    start_time=start,
                    end_time=start + timedelta(minutes=15),
                    occurrence_data={
                        "date": day.isoformat(),
                        "status": CompletionStatus.PENDING.value,
                    },
                )
                for uid in self.pending
            ]
        )


class _Schedule(ScheduleIntelligenceMixin):
    """The schedule mixin over a context and a calendar — it reads nothing else."""

    def __init__(self, context: RichUserContext, calendar: _Calendar | None = None) -> None:
        self.context = context
        self.calendar = calendar or _Calendar()  # type: ignore[assignment]


def _event(
    start_hour: float, minutes: int, status: EntityStatus = EntityStatus.SCHEDULED
) -> CalendarItem:
    start = datetime.combine(DAY, time()) + timedelta(hours=start_hour)
    return CalendarItem(
        uid=f"event-{start_hour}",
        source_uid=f"event.test.{start_hour}",
        item_type=CalendarItemType.EVENT,
        title="An event",
        start_time=start,
        end_time=start + timedelta(minutes=minutes),
        status=status,
    )


def _at(hour: int) -> time_machine.travel:
    """Freeze the process clock at ``hour`` o'clock in the current zone."""
    instant = datetime.combine(DAY, time(hour=hour), tzinfo=current_zone())
    return time_machine.travel(instant.timestamp(), tick=False)


def _schedule(preferred: TimeOfDay = TimeOfDay.ANYTIME) -> _Schedule:
    context = RichUserContext(user_uid="user_test")
    context.preferred_time = preferred
    return _Schedule(context)


class TestTheSlot:
    def test_the_default_preference_falls_through_to_the_clock(self) -> None:
        with _at(9):
            assert _schedule()._get_current_time_slot() is TimeOfDay.MORNING

    def test_a_stated_preference_wins_over_the_clock(self) -> None:
        with _at(9):
            assert _schedule(TimeOfDay.EVENING)._get_current_time_slot() is TimeOfDay.EVENING

    @pytest.mark.parametrize(
        ("hour", "slot"),
        [
            (6, TimeOfDay.EARLY_MORNING),
            (14, TimeOfDay.AFTERNOON),
            (22, TimeOfDay.NIGHT),
            (2, TimeOfDay.LATE_NIGHT),
        ],
    )
    def test_the_clock_maps_through_the_one_hour_slot_mapping(
        self, hour: int, slot: TimeOfDay
    ) -> None:
        with _at(hour):
            assert _schedule()._get_current_time_slot() is slot


class TestTheEnergyGuess:
    @pytest.mark.parametrize(
        ("workload", "energy"),
        [(0.0, "medium"), (0.7, "medium"), (0.71, "low"), (1.0, "low")],
    )
    def test_energy_is_low_above_a_workload_of_seven_tenths(
        self, workload: float, energy: str
    ) -> None:
        schedule = _schedule()
        schedule.context.current_workload_score = workload

        assert schedule._assess_current_energy() == energy


def _fit(entity_type: str, slot: TimeOfDay) -> float:
    score = _schedule()._calculate_schedule_score(
        entity_type=entity_type,
        priority=0.5,
        energy_required="medium",
        current_energy="medium",
        time_slot=slot,
        respect_energy=True,
    )
    return score["schedule_fit"]


class TestEverySlotHasAVerdict:
    @pytest.mark.parametrize(
        ("entity_type", "slot", "fit"),
        [
            ("task", TimeOfDay.MORNING, 0.9),
            ("task", TimeOfDay.EARLY_MORNING, 0.9),
            ("task", TimeOfDay.AFTERNOON, 0.9),
            ("task", TimeOfDay.EVENING, 0.7),
            ("task", TimeOfDay.LATE_NIGHT, 0.5),
            ("knowledge", TimeOfDay.EARLY_MORNING, 0.95),
            ("knowledge", TimeOfDay.MORNING, 0.95),
            ("knowledge", TimeOfDay.AFTERNOON, 0.7),
            ("knowledge", TimeOfDay.LATE_NIGHT, 0.5),
            ("habit", TimeOfDay.LATE_NIGHT, 0.85),
            ("goal", TimeOfDay.MORNING, 0.75),
            ("goal", TimeOfDay.LATE_NIGHT, 0.5),
        ],
    )
    def test_fit(self, entity_type: str, slot: TimeOfDay, fit: float) -> None:
        assert _fit(entity_type, slot) == fit


class TestTheRecommendationCarriesTheSlot:
    @pytest.mark.asyncio
    async def test_a_task_at_nine_with_no_preference_fits_the_morning(self) -> None:
        schedule = _schedule()
        schedule.context.active_task_uids = ["task.test.today"]
        schedule.context.today_task_uids = ["task.test.today"]

        with _at(9):
            recommendations = await schedule.get_schedule_aware_recommendations()

        assert recommendations.is_ok
        (task,) = [r for r in recommendations.value if r.uid == "task.test.today"]
        assert task.schedule_fit_score == 0.9
        assert task.suggested_time_slot == TimeOfDay.MORNING.value


class TestTheFreeTimeComesFromTheCalendar:
    """The horizon is 9:00-13:00; the daily budget is set high so it never caps."""

    async def _available(
        self, calendar: _Calendar, workload: float = 0.0, daily_minutes: int = 1000
    ) -> Result[int]:
        context = RichUserContext(user_uid="user_test")
        context.available_minutes_daily = daily_minutes
        context.current_workload_score = workload
        with _at(9):
            return await _Schedule(context, calendar)._calculate_available_minutes(4)

    @pytest.mark.asyncio
    async def test_an_event_takes_its_real_duration(self) -> None:
        calendar = _Calendar([_event(10, 90)])

        available = await self._available(calendar)

        assert available.value == 240 - 90
        assert calendar.asked == [("user_test", DAY, DAY)]

    @pytest.mark.asyncio
    async def test_only_the_part_inside_the_horizon_counts(self) -> None:
        # 8:30-9:30 overlaps 30 minutes; 12:30-14:00 overlaps 30; 15:00 is outside.
        available = await self._available(
            _Calendar([_event(8.5, 60), _event(12.5, 90), _event(15, 60)])
        )

        assert available.value == 240 - 60

    @pytest.mark.asyncio
    async def test_overlapping_events_count_once(self) -> None:
        # 10:00-11:00 and 10:30-11:30 take 10:00-11:30.
        available = await self._available(_Calendar([_event(10, 60), _event(10.5, 60)]))

        assert available.value == 240 - 90

    @pytest.mark.asyncio
    async def test_a_cancelled_or_completed_event_takes_no_time(self) -> None:
        available = await self._available(
            _Calendar(
                [
                    _event(10, 60, EntityStatus.CANCELLED),
                    _event(11, 60, EntityStatus.COMPLETED),
                    _event(12, 30),
                ]
            )
        )

        assert available.value == 240 - 30

    @pytest.mark.asyncio
    async def test_no_events_leave_the_whole_horizon(self) -> None:
        assert (await self._available(_Calendar())).value == 240

    @pytest.mark.asyncio
    async def test_a_failed_calendar_read_fails_the_answer(self) -> None:
        schedule = _schedule()
        schedule.calendar = _Calendar(fails=True)  # type: ignore[assignment]

        with _at(9):
            recommendations = await schedule.get_schedule_aware_recommendations()

        assert recommendations.is_error

    @pytest.mark.parametrize("workload", [0.0, 0.25, 0.9, 1.0])
    @pytest.mark.asyncio
    async def test_the_workload_score_takes_no_minutes(self, workload: float) -> None:
        available = await self._available(_Calendar([_event(10, 90)]), workload=workload)

        assert available.value == 240 - 90

    @pytest.mark.parametrize(
        ("daily_minutes", "events", "free"),
        [
            (60, [], 60),  # the day's minutes cap the horizon
            (60, [_event(9.5, 180)], 60),  # 60 of the horizon are left: the cap is met
            (60, [_event(9.5, 190)], 50),  # the events leave less than the day's minutes
            (10, [], 10),
            (0, [], 0),
        ],
        ids=["capped", "exactly-the-cap", "under-the-cap", "ten-minute-day", "no-minutes"],
    )
    @pytest.mark.asyncio
    async def test_what_the_events_leave_is_capped_at_the_days_minutes(
        self, daily_minutes: int, events: list[CalendarItem], free: int
    ) -> None:
        available = await self._available(
            _Calendar(events), workload=1.0, daily_minutes=daily_minutes
        )

        assert available.value == free

    @pytest.mark.asyncio
    async def test_events_filling_the_horizon_leave_nothing(self) -> None:
        # 8:00-14:00 covers 9:00-13:00 and more: the answer is never below zero.
        assert (await self._available(_Calendar([_event(8, 360)]))).value == 0


def _full_day(
    *,
    daily_minutes: int = 60,
    tasks: int = 0,
    due_today: int = 0,
    habits: int = 0,
    events: list[CalendarItem] | None = None,
) -> _Schedule:
    """A user's day, the score and the flag derived as the builder's last step derives them.

    Every habit is daily and pending today; an event counts in the score as one of today's;
    a task counts when it is due today.
    """
    task_uids = [f"task.test.{n}" for n in range(tasks)]
    habit_uids = [f"habit.test.{n}" for n in range(habits)]
    context = RichUserContext(
        user_uid="user_test",
        active_task_uids=task_uids,
        today_task_uids=task_uids[:due_today],
        today_event_uids=[event.source_uid for event in events or []],
        active_habit_uids=list(habit_uids),
        daily_habits=list(habit_uids),
        pending_daily_habits=list(habit_uids),
        available_minutes_daily=daily_minutes,
    )
    context.current_workload_score = context.calculate_current_workload()
    context.is_overwhelmed = context.current_workload_score >= 1.0
    return _Schedule(context, _Calendar(events, pending=tuple(habit_uids)))


async def _offered(schedule: _Schedule) -> list[ScheduleAwareRecommendation]:
    """Every recommendation at nine, the horizon running to five."""
    with _at(9):
        answered = await schedule.get_schedule_aware_recommendations(max_recommendations=50)
    assert answered.is_ok, answered
    return answered.value


def _fits(recommendations: list[ScheduleAwareRecommendation], kind: EntityType) -> list[bool]:
    return [rec.fits_available_time for rec in recommendations if rec.entity_type == kind.value]


class TestAFullDayStillOffersWhatFits:
    """A score at its cap recommends rest; it does not take the time the day has."""

    @pytest.mark.asyncio
    async def test_four_daily_habits_on_a_sixty_minute_day_fit(self) -> None:
        schedule = _full_day(habits=4)
        assert schedule.context.current_workload_score == 1.0

        offered = await _offered(schedule)

        assert _fits(offered, EntityType.HABIT) == [True, True, True]
        assert offered[0].recommendation_type == "rest"

    @pytest.mark.asyncio
    async def test_two_tasks_due_today_and_two_daily_habits_on_a_sixty_minute_day_fit(
        self,
    ) -> None:
        # four tasks open, two of them due later: two tasks and two habits are left of today
        schedule = _full_day(tasks=4, due_today=2, habits=2)
        assert schedule.context.current_workload_score == 1.0

        offered = await _offered(schedule)

        assert _fits(offered, EntityType.TASK) == [True, True]
        assert offered[0].recommendation_type == "rest"

    @pytest.mark.asyncio
    async def test_a_day_shorter_than_a_habit_still_says_the_habit_is_too_long(self) -> None:
        schedule = _full_day(daily_minutes=10, habits=1)
        assert schedule.context.current_workload_score == 1.0

        assert _fits(await _offered(schedule), EntityType.HABIT) == [False]

    @pytest.mark.asyncio
    async def test_events_that_leave_twenty_minutes_fit_a_habit_and_not_a_task(self) -> None:
        # 9:20-17:00 leaves 9:00-9:20 of the horizon, under the day's 60 minutes.
        schedule = _full_day(tasks=1, due_today=1, habits=1, events=[_event(9 + 1 / 3, 460)])
        assert schedule.context.current_workload_score == 0.75

        offered = await _offered(schedule)

        assert _fits(offered, EntityType.HABIT) == [True]
        assert _fits(offered, EntityType.TASK) == [False]


def _due_today(
    priorities: dict[str, float], *, finished: tuple[str, ...] = (), unscored: tuple[str, ...] = ()
) -> _Schedule:
    """Tasks due today in the order given: each open with its number from the priority
    map, then the ``unscored`` (open, absent from the map), then the ``finished``."""
    open_uids = [*priorities, *unscored]
    context = RichUserContext(
        user_uid="user_test",
        active_task_uids=open_uids,
        today_task_uids=[*open_uids, *finished],
        task_priorities=dict(priorities),
        available_minutes_daily=480,
    )
    return _Schedule(context)


def _tasks(recommendations: list[ScheduleAwareRecommendation]) -> list[str]:
    return [rec.uid for rec in recommendations if rec.entity_type == EntityType.TASK.value]


class TestTodaysTasksAreTheOpenOnesRankedThenCut:
    """Of the tasks due today the card offers three: the open ones, highest priority first."""

    @pytest.mark.asyncio
    async def test_a_high_priority_task_fourth_in_the_list_is_offered(self) -> None:
        schedule = _due_today({"low.1": 0.25, "low.2": 0.25, "low.3": 0.25, "high": 1.0})

        offered = _tasks(await _offered(schedule))

        assert offered == ["high", "low.1", "low.2"]

    @pytest.mark.asyncio
    async def test_tasks_of_one_priority_keep_the_order_of_the_list(self) -> None:
        schedule = _due_today({"a": 0.5, "b": 0.5, "c": 0.5, "d": 0.5})

        assert _tasks(await _offered(schedule)) == ["a", "b", "c"]

    @pytest.mark.asyncio
    async def test_a_task_the_map_does_not_hold_ranks_as_medium(self) -> None:
        schedule = _due_today({"low": 0.25, "high": 1.0}, unscored=("plain",))

        assert _tasks(await _offered(schedule)) == ["high", "plain", "low"]

    @pytest.mark.asyncio
    async def test_a_finished_task_due_today_is_not_offered(self) -> None:
        schedule = _due_today({"open": 0.5}, finished=("completed", "cancelled"))

        assert _tasks(await _offered(schedule)) == ["open"]

    @pytest.mark.asyncio
    async def test_finished_tasks_ahead_in_the_list_take_no_place_from_an_open_one(self) -> None:
        schedule = _due_today({}, finished=("done.1", "done.2", "done.3"))
        schedule.context.today_task_uids.append("open")
        schedule.context.active_task_uids.append("open")

        assert _tasks(await _offered(schedule)) == ["open"]


class TestOverdueTasksAreRankedThenCut:
    """Overdue tasks are ranked by priority before taking three, matching today's tasks."""

    @pytest.mark.asyncio
    async def test_high_priority_overdue_tasks_after_the_first_three_are_offered(self) -> None:
        context = RichUserContext(
            user_uid="user_test",
            overdue_task_uids=["low.1", "low.2", "low.3", "high.1", "high.2"],
            task_priorities={
                "low.1": 0.25,
                "low.2": 0.25,
                "low.3": 0.25,
                "high.1": 1.0,
                "high.2": 1.0,
            },
            available_minutes_daily=480,
        )

        assert _tasks(await _offered(_Schedule(context))) == ["high.1", "high.2", "low.1"]

    @pytest.mark.asyncio
    async def test_unscored_overdue_task_ranks_as_medium_and_ties_keep_order(self) -> None:
        context = RichUserContext(
            user_uid="user_test",
            overdue_task_uids=["low.1", "plain", "low.2", "high"],
            task_priorities={"low.1": 0.25, "low.2": 0.25, "high": 1.0},
            available_minutes_daily=480,
        )

        assert _tasks(await _offered(_Schedule(context))) == ["high", "plain", "low.1"]


class TestStoredDurationsFromEntitiesRich:
    """Tasks and habits use stored ``duration_minutes`` from ``entities_rich``, falling
    back to 30 / 15 when absent, non-positive, or at standard depth (empty ``entities_rich``)."""

    @pytest.mark.asyncio
    async def test_five_minute_habit_fits_a_ten_minute_day(self) -> None:
        daily = Habit(uid="habit.daily", title="Quick stretch", duration_minutes=5, user_uid="u")
        at_risk = Habit(uid="habit.risk", title="Breathe", duration_minutes=5, user_uid="u")
        context = RichUserContext(
            user_uid="user_test",
            available_minutes_daily=10,
            daily_habits=[daily.uid],
            at_risk_habits=[at_risk.uid],
            entities_rich={
                "habits": [
                    {"entity": daily, "graph_context": {}},
                    {"entity": at_risk, "graph_context": {}},
                ]
            },
        )
        schedule = _Schedule(context, _Calendar(pending=(daily.uid, at_risk.uid)))

        by_uid = {rec.uid: rec for rec in await _offered(schedule)}

        assert (
            by_uid[daily.uid].estimated_duration_minutes,
            by_uid[daily.uid].fits_available_time,
        ) == (5, True)
        assert (
            by_uid[at_risk.uid].estimated_duration_minutes,
            by_uid[at_risk.uid].fits_available_time,
        ) == (5, True)

    @pytest.mark.asyncio
    async def test_ninety_minute_tasks_do_not_fit_a_thirty_minute_day(self) -> None:
        overdue = Task(uid="task.over", title="Deep review", duration_minutes=90, user_uid="u")
        today = Task(uid="task.today", title="Write spec", duration_minutes=90, user_uid="u")
        context = RichUserContext(
            user_uid="user_test",
            available_minutes_daily=30,
            active_task_uids=[overdue.uid, today.uid],
            overdue_task_uids=[overdue.uid],
            today_task_uids=[today.uid],
            entities_rich={
                "tasks": [
                    {"entity": overdue, "graph_context": {}},
                    {"entity": today, "graph_context": {}},
                ]
            },
        )

        by_uid = {rec.uid: rec for rec in await _offered(_Schedule(context))}

        assert (
            by_uid[overdue.uid].estimated_duration_minutes,
            by_uid[overdue.uid].fits_available_time,
        ) == (90, False)
        assert (
            by_uid[today.uid].estimated_duration_minutes,
            by_uid[today.uid].fits_available_time,
        ) == (90, False)

    @pytest.mark.asyncio
    async def test_unset_non_positive_and_missing_rich_items_fall_back_to_defaults(self) -> None:
        t_none = Task(uid="task.none", title="No dur", duration_minutes=None, user_uid="u")
        t_zero = Task(uid="task.zero", title="Zero dur", duration_minutes=0, user_uid="u")
        h_neg = Habit(uid="habit.neg", title="Neg dur", duration_minutes=-5, user_uid="u")
        context = RichUserContext(
            user_uid="user_test",
            available_minutes_daily=20,
            active_task_uids=[t_none.uid, t_zero.uid, "task.standard"],
            today_task_uids=[t_none.uid, t_zero.uid, "task.standard"],
            daily_habits=[h_neg.uid, "habit.standard"],
            entities_rich={
                "tasks": [
                    {"entity": t_none, "graph_context": {}},
                    {"entity": t_zero, "graph_context": {}},
                ],
                "habits": [{"entity": h_neg, "graph_context": {}}],
            },
        )
        schedule = _Schedule(context, _Calendar(pending=(h_neg.uid, "habit.standard")))

        by_uid = {rec.uid: rec for rec in await _offered(schedule)}

        for uid in (t_none.uid, t_zero.uid, "task.standard"):
            assert (by_uid[uid].estimated_duration_minutes, by_uid[uid].fits_available_time) == (
                30,
                False,
            )
        for uid in (h_neg.uid, "habit.standard"):
            assert (by_uid[uid].estimated_duration_minutes, by_uid[uid].fits_available_time) == (
                15,
                True,
            )
