"""In the period: the rule, and each Analytics metric's reading of it.

``core/services/analytics/period.py`` states what a period holds. The first half
here holds ``standing_in_period`` to it, case by case. The second half holds each
``AnalyticsMetricsService.calculate_*_metrics`` to the dates and predicates it names
for its type, over a facade stub that answers everything the user owns.

The period is the week of Monday 4 to Sunday 10 January 2027, the clock is held at
noon UTC on the Wednesday, and the zone is UTC unless a test sets another.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from itertools import product
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.models.choice.choice import Choice
from core.models.choice.choice_review import ChoiceReview
from core.models.enums import AnalyticsDomain, EntityStatus
from core.models.enums.entity_enums import NO_CATEGORY_LABEL
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.services.analytics.analytics_metrics_service import AnalyticsMetricsService
from core.services.analytics.period import (
    NOT_IN_PERIOD,
    PeriodStanding,
    local_day,
    on_a_day_in,
    standing_in_period,
)
from core.services.analytics_service import NO_FIGURE, AnalyticsService
from core.utils.result_simplified import Result
from core.utils.zone_context import zone_scope
from ui.analytics.domain_metrics import render_choices_metrics

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

USER = "user_in_the_period"
DAY = timedelta(days=1)

MONDAY = date(2027, 1, 4)
SUNDAY = date(2027, 1, 10)
WEDNESDAY = date(2027, 1, 6)
TUESDAY = date(2027, 1, 5)
BEFORE = date(2026, 12, 1)  # a day before the week
LAST_WEEK = date(2026, 12, 30)  # another day before the week, after BEFORE
AFTER = date(2027, 1, 20)  # a day after the week

# The first instant of year 1 falls on no local day west of UTC.
NO_LOCAL_DAY = datetime.min.replace(tzinfo=UTC)
WEST_OF_UTC = ZoneInfo("America/Vancouver")

IN = PeriodStanding(in_period=True, begun_in_period=False, finished_in_period=False)
BEGUN_IN = PeriodStanding(in_period=True, begun_in_period=True, finished_in_period=False)
FINISHED_IN = PeriodStanding(in_period=True, begun_in_period=False, finished_in_period=True)
BEGUN_AND_FINISHED_IN = PeriodStanding(
    in_period=True, begun_in_period=True, finished_in_period=True
)


@pytest.fixture(autouse=True)
def _wednesday_noon_in_utc() -> Iterator[None]:
    with (
        time_machine.travel(datetime(2027, 1, 6, 12, 0, tzinfo=UTC), tick=False),
        zone_scope(ZoneInfo("UTC")),
    ):
        yield


def _standing(
    *,
    start: date | None = None,
    planned_end: date | None = None,
    finished: bool = False,
    finished_on: date | None = None,
    in_play: bool = True,
) -> PeriodStanding:
    """One thing's standing in the week. Unfinished and in play unless told otherwise."""
    return standing_in_period(
        start=start,
        planned_end=planned_end,
        finished=finished,
        finished_on=finished_on,
        in_play=in_play and not finished,
        period_start=MONDAY,
        period_end=SUNDAY,
    )


# --------------------------------------------------------------------------------------
# The rule
# --------------------------------------------------------------------------------------


class TestWhereALifeBegins:
    def test_started_before_the_period_and_ongoing_is_in_it(self) -> None:
        assert _standing(start=BEFORE) == IN

    def test_started_in_the_period_is_in_it_and_begun_there(self) -> None:
        assert _standing(start=WEDNESDAY) == BEGUN_IN
        assert _standing(start=MONDAY) == BEGUN_IN
        assert _standing(start=MONDAY - DAY) == IN

    def test_started_after_the_period_is_not_in_it(self) -> None:
        assert _standing(start=AFTER) == NOT_IN_PERIOD

    def test_the_period_s_last_day_is_in_and_the_day_after_is_not(self) -> None:
        assert _standing(start=SUNDAY) == BEGUN_IN
        assert _standing(start=SUNDAY + DAY) == NOT_IN_PERIOD

    def test_with_no_start_the_life_begins_at_the_planned_end(self) -> None:
        assert _standing(planned_end=WEDNESDAY) == BEGUN_IN
        assert _standing(planned_end=AFTER) == NOT_IN_PERIOD

    def test_the_start_is_read_before_the_planned_end(self) -> None:
        assert _standing(start=AFTER, planned_end=WEDNESDAY) == NOT_IN_PERIOD
        assert _standing(start=BEFORE, planned_end=AFTER) == IN

    def test_an_undated_thing_is_in_no_period(self) -> None:
        assert _standing() == NOT_IN_PERIOD

    def test_an_undated_thing_finished_in_the_period_is_in_no_period(self) -> None:
        assert _standing(finished=True, finished_on=WEDNESDAY) == NOT_IN_PERIOD


class TestThePlannedEndDoesNotEndALife:
    """The one reading most likely to be reversed, held on its own: a thing past its
    due or target date and still in play is carried into every later period."""

    def test_a_thing_past_its_planned_end_and_in_play_is_in_the_period(self) -> None:
        assert _standing(start=BEFORE, planned_end=LAST_WEEK) == IN

    def test_a_thing_with_only_a_planned_end_before_the_period_is_in_it(self) -> None:
        assert _standing(planned_end=LAST_WEEK) == IN

    def test_it_is_in_every_later_period_too(self) -> None:
        for weeks_on in (1, 10, 100):
            later = standing_in_period(
                start=None,
                planned_end=LAST_WEEK,
                finished=False,
                finished_on=None,
                in_play=True,
                period_start=MONDAY + weeks_on * 7 * DAY,
                period_end=SUNDAY + weeks_on * 7 * DAY,
            )
            assert later == IN


class TestFinished:
    def test_finished_in_the_period_is_in_it_and_counted_as_finished_there(self) -> None:
        assert _standing(start=BEFORE, finished=True, finished_on=WEDNESDAY) == FINISHED_IN

    def test_finished_before_the_period_is_not_in_it(self) -> None:
        assert _standing(start=BEFORE, finished=True, finished_on=LAST_WEEK) == NOT_IN_PERIOD

    def test_finished_after_the_period_is_in_it_and_not_counted_as_finished_there(self) -> None:
        assert _standing(start=BEFORE, finished=True, finished_on=AFTER) == IN

    def test_the_period_s_first_day_is_in_and_the_day_before_is_not(self) -> None:
        assert _standing(start=BEFORE, finished=True, finished_on=MONDAY) == FINISHED_IN
        assert _standing(start=BEFORE, finished=True, finished_on=MONDAY - DAY) == NOT_IN_PERIOD

    def test_the_planned_end_of_a_finished_thing_is_not_read(self) -> None:
        # achieved this week, target next month: finished here
        assert (
            _standing(start=BEFORE, planned_end=AFTER, finished=True, finished_on=WEDNESDAY)
            == FINISHED_IN
        )
        # achieved last week, target this week: not here
        assert (
            _standing(start=BEFORE, planned_end=WEDNESDAY, finished=True, finished_on=LAST_WEEK)
            == NOT_IN_PERIOD
        )

    def test_finished_before_its_life_would_begin_it_is_in_the_period_it_was_finished_in(
        self,
    ) -> None:
        # and it began the day it was finished: in no period after that one
        assert (
            _standing(planned_end=AFTER, finished=True, finished_on=WEDNESDAY)
            == BEGUN_AND_FINISHED_IN
        )
        assert _standing(planned_end=WEDNESDAY, finished=True, finished_on=LAST_WEEK) == (
            NOT_IN_PERIOD
        )

    def test_begun_and_finished_in_the_period_is_both(self) -> None:
        assert (
            _standing(start=MONDAY, finished=True, finished_on=WEDNESDAY) == BEGUN_AND_FINISHED_IN
        )
        # begun in the week, finished after it: begun here, finished there
        assert _standing(start=MONDAY, finished=True, finished_on=AFTER) == BEGUN_IN

    def test_finished_with_no_day_on_record_is_read_at_its_planned_end(self) -> None:
        assert _standing(start=BEFORE, planned_end=WEDNESDAY, finished=True) == FINISHED_IN
        assert _standing(start=BEFORE, planned_end=LAST_WEEK, finished=True) == NOT_IN_PERIOD
        assert _standing(start=BEFORE, planned_end=AFTER, finished=True) == IN

    def test_finished_with_no_day_on_record_and_no_planned_end_is_counted_nowhere(self) -> None:
        assert _standing(start=BEFORE, finished=True) == NOT_IN_PERIOD
        assert _standing(start=WEDNESDAY, finished=True) == NOT_IN_PERIOD

    def test_finished_is_read_before_in_play(self) -> None:
        standing = standing_in_period(
            start=BEFORE,
            planned_end=None,
            finished=True,
            finished_on=WEDNESDAY,
            in_play=True,
            period_start=MONDAY,
            period_end=SUNDAY,
        )
        assert standing == FINISHED_IN


class TestDropped:
    @pytest.mark.parametrize(
        ("dates", "in_play"),
        [
            ({"start": BEFORE}, IN),
            ({"start": WEDNESDAY}, BEGUN_IN),
            ({"planned_end": WEDNESDAY}, BEGUN_IN),
            ({"start": BEFORE, "planned_end": AFTER}, IN),
        ],
    )
    def test_a_thing_neither_finished_nor_in_play_is_in_no_period(
        self, dates: dict[str, date], in_play: PeriodStanding
    ) -> None:
        assert _standing(in_play=False, **dates) == NOT_IN_PERIOD
        assert _standing(in_play=True, **dates) == in_play  # the same dates, in play


def test_begun_or_finished_in_the_period_implies_in_the_period() -> None:
    days = [None, BEFORE, LAST_WEEK, MONDAY, WEDNESDAY, SUNDAY, AFTER]
    checked = 0
    for start, planned_end, finished_on, finished, in_play in product(
        days, days, days, (True, False), (True, False)
    ):
        standing = standing_in_period(
            start=start,
            planned_end=planned_end,
            finished=finished,
            finished_on=finished_on,
            in_play=in_play,
            period_start=MONDAY,
            period_end=SUNDAY,
        )
        checked += 1
        assert standing.in_period or not standing.finished_in_period
        assert standing.in_period or not standing.begun_in_period
        if not finished:
            assert not standing.finished_in_period
    assert checked == 7 * 7 * 7 * 4


@pytest.mark.parametrize(
    ("day", "inside"),
    [
        (None, False),
        (MONDAY - DAY, False),
        (MONDAY, True),
        (WEDNESDAY, True),
        (SUNDAY, True),
        (SUNDAY + DAY, False),
    ],
)
def test_on_a_day_in(day: date | None, inside: bool) -> None:
    assert on_a_day_in(day, MONDAY, SUNDAY) is inside


def test_local_day() -> None:
    late_sunday = datetime(2027, 1, 10, 23, 30, tzinfo=UTC)

    assert local_day(None, WEST_OF_UTC) is None
    assert local_day(late_sunday, ZoneInfo("UTC")) == SUNDAY
    assert local_day(late_sunday, ZoneInfo("Pacific/Kiritimati")) == SUNDAY + DAY
    assert local_day(NO_LOCAL_DAY, ZoneInfo("UTC")) == date.min
    assert local_day(NO_LOCAL_DAY, WEST_OF_UTC) is None
    assert local_day(datetime.max.replace(tzinfo=UTC), ZoneInfo("Pacific/Kiritimati")) is None


# --------------------------------------------------------------------------------------
# Each metric's reading of the rule
# --------------------------------------------------------------------------------------


class _Owns:
    """A Layer-1 facade: everything the user owns of one type, whatever its status or
    dates, under each facade's name for that read. It counts its reads."""

    def __init__(
        self,
        items: list[Any],  # boundary: one stub for six model types
        rates: dict[str, float] | None = None,
    ) -> None:
        self._items = items
        self._rates = rates or {}
        self.adherence_reads: list[list[str]] = []

    async def _everything(
        self, user_uid: str
    ) -> Result[list[Any]]:  # boundary: one stub for six model types
        return Result.ok(list(self._items))

    get_user_tasks = _everything
    get_user_habits = _everything
    get_user_goals = _everything
    get_user_events = _everything
    get_user_choices = _everything
    get_user_principles = _everything

    async def get_adherence_rates(self, habits: list[Habit]) -> Result[dict[str, float]]:
        self.adherence_reads.append([habit.uid for habit in habits])
        return Result.ok(
            {habit.uid: self._rates[habit.uid] for habit in habits if habit.uid in self._rates}
        )


def _noon(day: date) -> datetime:
    return datetime.combine(day, time(12, 0), tzinfo=UTC)


async def _week(
    domain: str,
    items: list[Any],  # boundary: any of the six model types
    **stub: Any,  # boundary: the stub's own keywords
) -> dict[str, Any]:  # boundary: the metric's own dict
    """The metric of ``domain`` for the week, over a user who owns ``items``."""
    kwarg = "principle_service" if domain == "principle" else f"{domain}s_service"
    service = AnalyticsMetricsService(**{kwarg: _Owns(items, **stub)})
    result = await getattr(service, f"calculate_{domain}_metrics")(USER, MONDAY, SUNDAY)
    assert result.is_ok, result
    return result.value


def _task(
    name: str, status: EntityStatus = EntityStatus.ACTIVE, **dates: Any
) -> Task:  # boundary: the model's own keyword fields
    dates.setdefault("created_at", _noon(BEFORE))
    return Task(uid=f"task_{name}", title=name, user_uid=USER, status=status, **dates)


class TestTasks:
    async def test_a_task_begins_on_its_scheduled_date_else_its_due_date(self) -> None:
        metrics = await _week(
            "task",
            [
                _task("scheduled_before", scheduled_date=BEFORE),
                _task("scheduled_this_week", scheduled_date=WEDNESDAY),
                _task("scheduled_after_due_this_week", scheduled_date=AFTER, due_date=WEDNESDAY),
                _task("due_this_week", due_date=WEDNESDAY),
                _task("due_after", due_date=AFTER),
                _task("undated"),
            ],
        )

        # scheduled_before, scheduled_this_week, due_this_week
        assert metrics["total_count"] == 3

    async def test_the_day_a_task_was_made_does_not_place_it(self) -> None:
        metrics = await _week("task", [_task("undated", created_at=_noon(WEDNESDAY))])

        assert metrics["total_count"] == 0

    async def test_a_task_due_earlier_and_still_open_is_carried_into_the_period(self) -> None:
        metrics = await _week("task", [_task("late", due_date=LAST_WEEK)])

        assert metrics["total_count"] == 1
        assert metrics["overdue_count"] == 1
        assert metrics["completed_count"] == 0

    async def test_completed_is_counted_where_the_completion_date_falls(self) -> None:
        done = EntityStatus.COMPLETED
        metrics = await _week(
            "task",
            [
                _task("due_earlier_done_here", done, due_date=LAST_WEEK, completion_date=WEDNESDAY),
                _task("due_here_done_earlier", done, due_date=WEDNESDAY, completion_date=LAST_WEEK),
                _task("due_and_done_earlier", done, due_date=BEFORE, completion_date=LAST_WEEK),
                _task("open", due_date=WEDNESDAY),
            ],
        )

        assert metrics["total_count"] == 2
        assert metrics["completed_count"] == 1
        assert metrics["completion_rate"] == 50.0

    @pytest.mark.parametrize("status", [EntityStatus.CANCELLED, EntityStatus.FAILED])
    async def test_a_dropped_task_is_in_no_figure(self, status: EntityStatus) -> None:
        metrics = await _week("task", [_task("dropped", status, due_date=WEDNESDAY)])

        assert metrics["total_count"] == 0
        assert metrics["priority_distribution"] == {}

    async def test_each_status_figure_reads_the_status_now(self) -> None:
        metrics = await _week(
            "task",
            [
                _task("active", EntityStatus.ACTIVE, due_date=WEDNESDAY),
                _task("draft", EntityStatus.DRAFT, due_date=WEDNESDAY),
                _task("scheduled", EntityStatus.SCHEDULED, due_date=WEDNESDAY),
                _task("paused", EntityStatus.PAUSED, due_date=WEDNESDAY),
                _task("blocked", EntityStatus.BLOCKED, due_date=WEDNESDAY),
            ],
        )

        assert metrics["total_count"] == 5
        assert metrics["in_progress_count"] == 1
        assert metrics["pending_count"] == 2

    async def test_the_average_completion_time_is_over_the_tasks_completed_in_the_period(
        self,
    ) -> None:
        done = EntityStatus.COMPLETED
        metrics = await _week(
            "task",
            [
                # made 1 December, completed 6 January: 36 days
                _task("here", done, due_date=BEFORE, completion_date=WEDNESDAY),
                # completed last week: 29 days, and not this period's
                _task("earlier", done, due_date=BEFORE, completion_date=LAST_WEEK),
                # no completion date on record: read at its due date, with no span to average
                _task("no_stamp", done, due_date=WEDNESDAY),
                # in the week (open all through it) and completed after it: 50 days,
                # a completion of the period its completion date falls in
                _task("later", done, due_date=BEFORE, completion_date=AFTER),
            ],
        )

        assert metrics["total_count"] == 3
        assert metrics["completed_count"] == 2
        assert metrics["completion_rate"] == 66.7
        assert metrics["avg_completion_time_days"] == 36.0

    async def test_a_task_made_at_an_instant_no_local_day_can_hold_has_no_span(self) -> None:
        done = EntityStatus.COMPLETED
        tasks = [
            _task("here", done, due_date=BEFORE, completion_date=WEDNESDAY),
            _task(
                "made", done, due_date=BEFORE, completion_date=WEDNESDAY, created_at=NO_LOCAL_DAY
            ),
        ]

        with zone_scope(WEST_OF_UTC):
            metrics = await _week("task", tasks)

        assert metrics["completed_count"] == 2
        assert metrics["avg_completion_time_days"] == 36.0

    async def test_no_tasks_is_all_zeros(self) -> None:
        assert await _week("task", []) == {
            "total_count": 0,
            "completed_count": 0,
            "in_progress_count": 0,
            "pending_count": 0,
            "overdue_count": 0,
            "completion_rate": 0.0,
            "priority_distribution": {},
            "avg_completion_time_days": 0,
        }


def _habit(
    name: str, status: EntityStatus = EntityStatus.ACTIVE, **fields: Any
) -> Habit:  # boundary: the model's own keyword fields
    fields.setdefault("created_at", _noon(BEFORE))
    return Habit(uid=f"habit_{name}", title=name, user_uid=USER, status=status, **fields)


class TestHabits:
    async def test_a_habit_made_before_the_period_is_in_it(self) -> None:
        metrics = await _week("habit", [_habit("old"), _habit("new", created_at=_noon(WEDNESDAY))])

        assert metrics["total_active"] == 2

    async def test_started_counts_the_habits_that_began_in_the_period(self) -> None:
        metrics = await _week(
            "habit",
            [
                _habit("old"),
                _habit("older"),
                _habit("new", created_at=_noon(WEDNESDAY)),
                _habit("new_and_paused", EntityStatus.PAUSED, created_at=_noon(MONDAY)),
                _habit("new_and_archived", EntityStatus.ARCHIVED, created_at=_noon(WEDNESDAY)),
                _habit("made_later", created_at=_noon(AFTER)),
            ],
        )

        assert metrics["total_active"] == 3
        assert metrics["started_count"] == 2

    async def test_a_habit_begins_on_its_started_at_when_it_has_one(self) -> None:
        metrics = await _week(
            "habit",
            [
                _habit("starts_later", started_at=_noon(AFTER)),
                _habit("started_earlier", created_at=_noon(AFTER), started_at=_noon(BEFORE)),
                _habit("made_later", created_at=_noon(AFTER)),
            ],
        )

        assert metrics["total_active"] == 1
        assert list(metrics["current_streaks"]) == ["started_earlier"]

    async def test_a_paused_habit_has_its_figures_and_is_not_counted_as_active(self) -> None:
        habits = [
            _habit("active", current_streak=3, best_streak=9),
            _habit("paused", EntityStatus.PAUSED, current_streak=1, best_streak=4),
        ]

        metrics = await _week("habit", habits, rates={"habit_active": 1.0, "habit_paused": 0.5})

        assert metrics["total_active"] == 1
        assert metrics["current_streaks"] == {"active": 3, "paused": 1}
        assert metrics["best_streaks"] == {"active": 9, "paused": 4}
        assert metrics["consistency_rate"] == 75.0
        assert metrics["completion_rate"] == 75.0

    @pytest.mark.parametrize(
        "status", [EntityStatus.ARCHIVED, EntityStatus.CANCELLED, EntityStatus.COMPLETED]
    )
    async def test_a_habit_no_longer_in_play_is_in_no_figure(self, status: EntityStatus) -> None:
        gone = _habit("gone", status, completed_at=_noon(WEDNESDAY), current_streak=7)
        stub = _Owns([gone, _habit("kept")], rates={"habit_gone": 1.0})
        service = AnalyticsMetricsService(habits_service=stub)

        metrics = (await service.calculate_habit_metrics(USER, MONDAY, SUNDAY)).value

        assert metrics["total_active"] == 1
        assert metrics["current_streaks"] == {"kept": 0}
        assert stub.adherence_reads == [["habit_kept"]]

    async def test_no_habit_in_the_period_makes_no_adherence_read(self) -> None:
        stub = _Owns([_habit("made_later", created_at=_noon(AFTER))])
        service = AnalyticsMetricsService(habits_service=stub)

        metrics = (await service.calculate_habit_metrics(USER, MONDAY, SUNDAY)).value

        assert metrics == {
            "total_active": 0,
            "started_count": 0,
            "completion_rate": 0.0,
            "current_streaks": {},
            "best_streaks": {},
            "consistency_rate": 0.0,
        }
        assert stub.adherence_reads == []


def _goal(
    name: str, status: EntityStatus = EntityStatus.ACTIVE, **dates: Any
) -> Goal:  # boundary: the model's own keyword fields
    return Goal(uid=f"goal_{name}", title=name, user_uid=USER, status=status, **dates)


class TestGoals:
    async def test_a_goal_begins_on_its_start_date_else_its_target_date(self) -> None:
        metrics = await _week(
            "goal",
            [
                _goal("ongoing", start_date=BEFORE),
                _goal("ongoing_to_a_later_target", start_date=BEFORE, target_date=AFTER),
                _goal("starts_later", start_date=AFTER),
                _goal("target_only_this_week", target_date=WEDNESDAY),
                _goal("target_only_later", target_date=AFTER),
                _goal("undated"),
            ],
        )

        # ongoing, ongoing_to_a_later_target, target_only_this_week
        assert metrics["total_active"] == 3
        assert metrics["on_track_count"] + metrics["at_risk_count"] == 3

    async def test_a_goal_past_its_target_and_still_pursued_is_carried_into_the_period(
        self,
    ) -> None:
        metrics = await _week("goal", [_goal("late", start_date=BEFORE, target_date=LAST_WEEK)])

        assert metrics["total_active"] == 1
        assert metrics["at_risk_count"] == 1

    async def test_achieved_is_counted_where_the_achieved_date_falls(self) -> None:
        done = EntityStatus.COMPLETED
        metrics = await _week(
            "goal",
            [
                # achieved here, target far outside the week
                _goal("here", done, start_date=BEFORE, target_date=AFTER, achieved_date=WEDNESDAY),
                # achieved last week, target in the week: not here
                _goal(
                    "earlier",
                    done,
                    start_date=BEFORE,
                    target_date=WEDNESDAY,
                    achieved_date=LAST_WEEK,
                ),
                _goal("open", start_date=BEFORE),
            ],
        )

        assert metrics["total_completed"] == 1
        assert metrics["total_active"] == 1
        assert metrics["completion_rate"] == 50.0

    async def test_a_paused_or_draft_goal_is_paced_and_is_not_counted_as_active(self) -> None:
        metrics = await _week(
            "goal",
            [
                _goal("active", start_date=BEFORE),
                _goal("paused", EntityStatus.PAUSED, start_date=BEFORE),
                _goal("draft", EntityStatus.DRAFT, start_date=BEFORE),
            ],
        )

        assert metrics["total_active"] == 1
        assert metrics["on_track_count"] + metrics["at_risk_count"] == 3

    @pytest.mark.parametrize(
        "status", [EntityStatus.ARCHIVED, EntityStatus.CANCELLED, EntityStatus.FAILED]
    )
    async def test_a_goal_set_aside_is_in_no_figure(self, status: EntityStatus) -> None:
        metrics = await _week("goal", [_goal("set_aside", status, start_date=BEFORE)])

        assert metrics == {
            "total_active": 0,
            "total_completed": 0,
            "on_track_count": 0,
            "at_risk_count": 0,
            "avg_progress_percentage": 0.0,
            "completion_rate": 0.0,
        }


def _event(
    name: str, day: date | None, **fields: Any
) -> Event:  # boundary: the model's own keyword fields
    return Event(uid=f"event_{name}", title=name, user_uid=USER, event_date=day, **fields)


class TestEvents:
    async def test_an_event_is_in_the_period_its_date_falls_in_whatever_its_status(self) -> None:
        metrics = await _week(
            "event",
            [
                _event("scheduled", WEDNESDAY),
                _event("completed", MONDAY, status=EntityStatus.COMPLETED),
                _event("cancelled", SUNDAY, status=EntityStatus.CANCELLED),
                _event("last_week", LAST_WEEK),
                _event("later", AFTER),
                _event("undated", None),
            ],
        )

        assert metrics["total_count"] == 3
        assert metrics["completed_count"] == 1
        assert metrics["cancelled_count"] == 1

    async def test_hours_scheduled_read_the_start_and_end_when_no_duration_is_stored(
        self,
    ) -> None:
        metrics = await _week(
            "event", [_event("ninety", WEDNESDAY, start_time=time(9, 0), end_time=time(10, 30))]
        )

        assert metrics["total_hours_scheduled"] == 1.5

    async def test_a_stored_duration_is_read_before_the_start_and_end(self) -> None:
        metrics = await _week(
            "event",
            [
                _event(
                    "stored",
                    WEDNESDAY,
                    start_time=time(9, 0),
                    end_time=time(10, 30),
                    duration_minutes=30,
                )
            ],
        )

        assert metrics["total_hours_scheduled"] == 0.5

    async def test_an_event_with_no_duration_and_no_end_adds_no_hours(self) -> None:
        metrics = await _week(
            "event",
            [
                _event("start_only", WEDNESDAY, start_time=time(9, 0)),
                _event("no_times", WEDNESDAY),
                _event("ends_before_it_starts", WEDNESDAY, start_time=time(9), end_time=time(8)),
            ],
        )

        assert metrics["total_count"] == 3
        assert metrics["total_hours_scheduled"] == 0.0

    async def test_hours_add_up_over_the_events_in_the_period(self) -> None:
        metrics = await _week(
            "event",
            [
                _event("a", MONDAY, start_time=time(9, 0), end_time=time(9, 45)),
                _event("b", SUNDAY, duration_minutes=60),
                _event("outside", AFTER, duration_minutes=600),
            ],
        )

        assert metrics["total_hours_scheduled"] == 1.8  # 105 minutes


def _choice(
    name: str, status: EntityStatus = EntityStatus.ACTIVE, **fields: Any
) -> Choice:  # boundary: the model's own keyword fields
    fields.setdefault("created_at", _noon(BEFORE))
    return Choice(uid=f"choice_{name}", title=name, user_uid=USER, status=status, **fields)


class TestChoices:
    async def test_a_choice_with_no_dates_of_its_own_is_in_from_the_day_it_was_made(
        self,
    ) -> None:
        metrics = await _week(
            "choice",
            [
                _choice("made_earlier"),
                _choice("made_this_week", created_at=_noon(WEDNESDAY)),
                _choice("made_later", created_at=_noon(AFTER)),
            ],
        )

        assert metrics["total_choices"] == 2

    async def test_a_deadline_does_not_place_a_choice(self) -> None:
        metrics = await _week(
            "choice",
            [
                _choice("deadline_long_past", decision_deadline=_noon(BEFORE)),
                _choice(
                    "made_later_deadline_here",
                    created_at=_noon(AFTER),
                    decision_deadline=_noon(WEDNESDAY),
                ),
            ],
        )

        assert metrics["total_choices"] == 1

    async def test_decision_quality_is_the_mean_over_the_choices_decided_in_the_period(
        self,
    ) -> None:
        full = _choice(
            "full",
            decided_at=_noon(WEDNESDAY),
            decision_rationale="because",
            satisfaction_score=5,
            actual_outcome="it went well",
        )
        bare = _choice("bare", decided_at=_noon(MONDAY))
        assert (full.get_decision_quality_score(), bare.get_decision_quality_score()) == (1.0, 0.3)

        metrics = await _week(
            "choice",
            [
                full,
                bare,
                # decided last week with every mark: not this period's
                _choice(
                    "earlier",
                    decided_at=_noon(LAST_WEEK),
                    decision_rationale="because",
                    satisfaction_score=5,
                    actual_outcome="it went well",
                ),
                # open all through the week and decided after it, with every mark: in the
                # week, and a decision of the period it was made in
                _choice(
                    "later",
                    decided_at=_noon(AFTER),
                    decision_rationale="because",
                    satisfaction_score=5,
                    actual_outcome="it went well",
                ),
                _choice("pending"),
            ],
        )

        assert metrics["total_choices"] == 4
        assert metrics["decided_count"] == 2
        assert metrics["decision_quality_avg"] == 0.65

    async def test_with_no_choice_decided_in_the_period_there_is_no_quality_figure(self) -> None:
        metrics = await _week("choice", [_choice("pending")])

        assert metrics["total_choices"] == 1
        assert metrics["decided_count"] == 0
        assert metrics["decision_quality_avg"] is None

    async def test_no_choices_is_no_quality_figure_either(self) -> None:
        assert await _week("choice", []) == {
            "total_choices": 0,
            "decided_count": 0,
            "reviewed_count": 0,
            "choices_by_domain": {},
            "decision_quality_avg": None,
        }

    async def test_a_choice_closed_without_a_recorded_decision_is_decided_when_it_was_closed(
        self,
    ) -> None:
        closed = _choice("closed", EntityStatus.COMPLETED, completed_at=_noon(WEDNESDAY))

        metrics = await _week("choice", [closed])

        assert metrics["total_choices"] == 1
        assert metrics["decision_quality_avg"] == 0.3

    async def test_a_closed_choice_with_no_stamp_is_read_at_its_deadline_or_nowhere(self) -> None:
        metrics = await _week(
            "choice",
            [
                _choice("at_deadline", EntityStatus.COMPLETED, decision_deadline=_noon(WEDNESDAY)),
                _choice("nowhere", EntityStatus.COMPLETED),
            ],
        )

        assert metrics["total_choices"] == 1

    async def test_an_archived_choice_never_decided_is_in_no_period(self) -> None:
        metrics = await _week(
            "choice",
            [
                _choice("set_aside", EntityStatus.ARCHIVED),
                _choice("decided_then_archived", EntityStatus.ARCHIVED, decided_at=_noon(MONDAY)),
            ],
        )

        assert metrics["total_choices"] == 1
        assert metrics["decision_quality_avg"] == 0.3

    async def test_an_instant_no_local_day_can_hold_is_read_as_a_date_not_set(self) -> None:
        """Each choice is placed as it would be with that one date not set."""
        choices = [
            # in from the day it was made
            _choice("pending", decision_deadline=NO_LOCAL_DAY),
            # decided on the Wednesday
            _choice("decided", decided_at=_noon(WEDNESDAY), decision_deadline=NO_LOCAL_DAY),
            # closed, with no day on record and no deadline: counted nowhere
            _choice("closed", EntityStatus.COMPLETED, completed_at=NO_LOCAL_DAY),
            # no day it was made, and no deadline: undated
            _choice("made", created_at=NO_LOCAL_DAY),
        ]

        with zone_scope(WEST_OF_UTC):
            metrics = await _week("choice", choices)

        assert metrics["total_choices"] == 2
        assert metrics["decided_count"] == 1

    async def test_the_day_a_choice_was_made_is_a_day_in_the_user_s_zone(self) -> None:
        """23:30 UTC on the Sunday is already Monday in Kiritimati: next week there."""
        late_sunday = datetime(2027, 1, 10, 23, 30, tzinfo=UTC)
        choices = [_choice("late_sunday", created_at=late_sunday)]

        in_utc = await _week("choice", choices)
        with zone_scope(ZoneInfo("Pacific/Kiritimati")):
            in_kiritimati = await _week("choice", choices)

        assert in_utc["total_choices"] == 1
        assert in_kiritimati["total_choices"] == 0


def _reviewed(*instants: datetime) -> tuple[ChoiceReview, ...]:
    return tuple(ChoiceReview(reviewed_at=instant, note="looked at it") for instant in instants)


class TestChoicesReviewed:
    """``reviewed_count``: the choices holding a review dated in the period."""

    async def test_a_choice_reviewed_in_the_period_counts_once_however_often(self) -> None:
        """Three choices in the week. Two hold a review dated in it, one of them two."""
        metrics = await _week(
            "choice",
            [
                _choice("twice", reviews=_reviewed(_noon(MONDAY), _noon(WEDNESDAY))),
                _choice("once", reviews=_reviewed(_noon(SUNDAY))),
                _choice("never"),
            ],
        )

        assert metrics["total_choices"] == 3
        assert metrics["reviewed_count"] == 2

    async def test_a_review_outside_the_period_does_not_count(self) -> None:
        """One review before the week, one after, and a choice holding one of each."""
        metrics = await _week(
            "choice",
            [
                _choice("before", reviews=_reviewed(_noon(BEFORE))),
                _choice("after", reviews=_reviewed(_noon(AFTER))),
                _choice("both_sides", reviews=_reviewed(_noon(LAST_WEEK), _noon(AFTER))),
            ],
        )

        assert metrics["total_choices"] == 3
        assert metrics["reviewed_count"] == 0

    async def test_one_review_in_the_period_among_others_outside_it_counts(self) -> None:
        metrics = await _week(
            "choice",
            [_choice("mixed", reviews=_reviewed(_noon(BEFORE), _noon(TUESDAY), _noon(AFTER)))],
        )

        assert metrics["reviewed_count"] == 1

    async def test_both_ends_of_the_period_are_in_it(self) -> None:
        """The first second of Monday and the last of Sunday are in; the second before
        and the one after are not."""
        first = datetime.combine(MONDAY, time(0, 0), tzinfo=UTC)
        last = datetime.combine(SUNDAY, time(23, 59, 59), tzinfo=UTC)
        second = timedelta(seconds=1)

        inside = await _week(
            "choice",
            [_choice("first", reviews=_reviewed(first)), _choice("last", reviews=_reviewed(last))],
        )
        outside = await _week(
            "choice",
            [
                _choice("too_early", reviews=_reviewed(first - second)),
                _choice("too_late", reviews=_reviewed(last + second)),
            ],
        )

        assert inside["reviewed_count"] == 2
        assert outside["reviewed_count"] == 0

    async def test_a_choice_outside_the_period_reviewed_in_it_counts(self) -> None:
        """Neither choice is in the week: one was decided before it, one was set aside
        undecided. Each holds a review dated in the week, so "Reviewed" is the larger
        figure."""
        metrics = await _week(
            "choice",
            [
                _choice(
                    "decided_before", decided_at=_noon(LAST_WEEK), reviews=_reviewed(_noon(TUESDAY))
                ),
                _choice("set_aside", EntityStatus.ARCHIVED, reviews=_reviewed(_noon(WEDNESDAY))),
            ],
        )

        assert metrics["total_choices"] == 0
        assert metrics["decided_count"] == 0
        assert metrics["reviewed_count"] == 2

    async def test_a_choice_made_after_the_period_is_not_reviewed_in_it(self) -> None:
        metrics = await _week(
            "choice",
            [_choice("later", created_at=_noon(AFTER), reviews=_reviewed(_noon(AFTER)))],
        )

        assert metrics["total_choices"] == 0
        assert metrics["reviewed_count"] == 0

    async def test_the_day_of_a_review_is_a_day_in_the_user_s_zone(self) -> None:
        """06:30 UTC on the Monday is still Sunday in Vancouver: last week there. 23:30
        UTC on the Sunday is already Monday in Kiritimati: next week there."""
        early_monday = datetime(2027, 1, 4, 6, 30, tzinfo=UTC)
        late_sunday = datetime(2027, 1, 10, 23, 30, tzinfo=UTC)
        choices = [
            _choice("early_monday", reviews=_reviewed(early_monday)),
            _choice("late_sunday", reviews=_reviewed(late_sunday)),
        ]

        in_utc = await _week("choice", choices)
        with zone_scope(WEST_OF_UTC):
            in_vancouver = await _week("choice", choices)
        with zone_scope(ZoneInfo("Pacific/Kiritimati")):
            in_kiritimati = await _week("choice", choices)

        assert in_utc["reviewed_count"] == 2
        assert in_vancouver["reviewed_count"] == 1
        assert in_kiritimati["reviewed_count"] == 1

    async def test_a_stored_instant_with_no_zone_is_read_as_utc(self) -> None:
        """The door stamps the process clock, which holds no zone: 06:30 on the Monday
        is in the week in UTC and on the Sunday before it in Vancouver."""
        choices = [_choice("stamped", reviews=_reviewed(datetime(2027, 1, 4, 6, 30)))]

        in_utc = await _week("choice", choices)
        with zone_scope(WEST_OF_UTC):
            in_vancouver = await _week("choice", choices)

        assert in_utc["reviewed_count"] == 1
        assert in_vancouver["reviewed_count"] == 0

    async def test_an_instant_no_local_day_can_hold_is_in_no_period(self) -> None:
        with zone_scope(WEST_OF_UTC):
            metrics = await _week("choice", [_choice("unplaced", reviews=_reviewed(NO_LOCAL_DAY))])

        assert metrics["reviewed_count"] == 0


def _principle(
    name: str, status: EntityStatus = EntityStatus.ACTIVE, **fields: Any
) -> Principle:  # boundary: the model's own keyword fields
    fields.setdefault("created_at", _noon(BEFORE))
    return Principle(uid=f"principle_{name}", title=name, user_uid=USER, status=status, **fields)


class TestPrinciples:
    async def test_a_principle_with_no_adopted_date_is_in_from_the_day_it_was_made(self) -> None:
        metrics = await _week(
            "principle",
            [
                _principle("made_earlier"),
                _principle("made_this_week", created_at=_noon(WEDNESDAY)),
                _principle("made_later", created_at=_noon(AFTER)),
            ],
        )

        assert metrics["total_principles"] == 2

    async def test_an_adopted_date_is_read_before_the_day_it_was_made(self) -> None:
        adopted_later = _principle("adopted_later", adopted_date=AFTER)
        adopted_earlier = _principle(
            "adopted_earlier", created_at=_noon(AFTER), adopted_date=BEFORE
        )

        assert (await _week("principle", [adopted_later]))["total_principles"] == 0
        assert (await _week("principle", [adopted_earlier]))["total_principles"] == 1

    async def test_adopted_counts_the_principles_whose_life_begins_in_the_period(self) -> None:
        metrics = await _week(
            "principle",
            [
                _principle("made_earlier"),
                _principle("made_this_week", created_at=_noon(WEDNESDAY)),
                _principle("made_earlier_adopted_this_week", adopted_date=MONDAY),
                _principle(
                    "made_this_week_adopted_earlier",
                    created_at=_noon(WEDNESDAY),
                    adopted_date=BEFORE,
                ),
                _principle(
                    "made_this_week_and_archived",
                    EntityStatus.ARCHIVED,
                    created_at=_noon(WEDNESDAY),
                ),
            ],
        )

        assert metrics["total_principles"] == 4
        assert metrics["adopted_count"] == 2

    async def test_a_principle_made_at_an_instant_no_local_day_can_hold_is_undated(self) -> None:
        principles = [_principle("kept"), _principle("made", created_at=NO_LOCAL_DAY)]

        with zone_scope(WEST_OF_UTC):
            metrics = await _week("principle", principles)

        assert metrics["total_principles"] == 1

    async def test_an_archived_principle_is_in_no_period(self) -> None:
        metrics = await _week(
            "principle", [_principle("kept"), _principle("archived", EntityStatus.ARCHIVED)]
        )

        assert metrics["total_principles"] == 1
        assert metrics["principles_by_category"] == {NO_CATEGORY_LABEL: 1}

    async def test_a_paused_principle_is_counted_under_active(self) -> None:
        metrics = await _week(
            "principle", [_principle("held"), _principle("paused", EntityStatus.PAUSED)]
        )

        assert metrics["total_principles"] == 2
        assert metrics["active_principles"] == 2


# --------------------------------------------------------------------------------------
# What the report and the page show for choices
# --------------------------------------------------------------------------------------


async def _choices_report(choices: list[Choice], tmp_path: Path) -> str:
    service = AnalyticsService(choices_service=_Owns(choices), report_dir=tmp_path)
    result = await service.generate_report(USER, AnalyticsDomain.CHOICES, MONDAY, SUNDAY)
    assert result.is_ok, result
    return result.value.markdown_content


async def test_the_report_shows_no_number_for_decision_quality_with_nothing_decided(
    tmp_path: Path,
) -> None:
    markdown = await _choices_report([_choice("pending")], tmp_path)

    assert f"- **Decision Quality Avg**: {NO_FIGURE}" in markdown
    assert "None" not in markdown
    assert "0.0" not in markdown


async def test_the_report_shows_the_decision_quality_of_a_decided_choice(tmp_path: Path) -> None:
    markdown = await _choices_report([_choice("bare", decided_at=_noon(MONDAY))], tmp_path)

    assert "- **Decision Quality Avg**: 0.3" in markdown


async def test_the_report_and_the_page_show_the_reviewed_figure(tmp_path: Path) -> None:
    """Two choices in the week, one of them reviewed in it; a third, decided before
    the week, reviewed in it too. Total 2, Reviewed 2."""
    from fasthtml.common import to_xml

    choices = [
        _choice("reviewed", reviews=_reviewed(_noon(TUESDAY))),
        _choice("pending"),
        _choice("decided_before", decided_at=_noon(LAST_WEEK), reviews=_reviewed(_noon(MONDAY))),
    ]
    markdown = await _choices_report(choices, tmp_path)
    page = _page_text(to_xml(render_choices_metrics(await _week("choice", choices))))

    assert "- **Total Choices**: 2" in markdown
    assert "- **Reviewed Count**: 2" in markdown
    assert "Total Choices 2 Reviewed 2" in page


async def test_with_no_review_the_report_and_the_page_show_zero(tmp_path: Path) -> None:
    from fasthtml.common import to_xml

    markdown = await _choices_report([_choice("pending")], tmp_path)
    page = _page_text(to_xml(render_choices_metrics(await _week("choice", [_choice("pending")]))))

    assert "- **Reviewed Count**: 0" in markdown
    assert "Total Choices 1 Reviewed 0" in page


def _page_text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
