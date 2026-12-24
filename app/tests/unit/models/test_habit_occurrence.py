"""The days a habit recurs on (``core/models/habit/occurrence.py``).

``occurrence_days`` projects a habit's recurrence over a window from its pattern, the day
it began and the last day of its schedule; ``recurs_on`` asks it about one day. The
calendar's chips and the user context's pending daily habits both read it
(``tests/unit/services/test_calendar_habit_occurrences.py`` holds the calendar's use).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from core.models.enums import RecurrencePattern
from core.models.habit.occurrence import occurrence_days, recurs_on

BEGAN = date(2026, 11, 25)  # a Wednesday
MONDAY = date(2027, 1, 4)
WEEK = [MONDAY + timedelta(days=n) for n in range(7)]
WEDNESDAY, SATURDAY, SUNDAY = WEEK[2], WEEK[5], WEEK[6]


def _days(pattern: RecurrencePattern | str | None, **window: date | None) -> list[date]:
    bounds = {"began_on": BEGAN, "ends_on": None, "first_day": MONDAY, "last_day": SUNDAY}
    return occurrence_days(pattern, **{**bounds, **window})


@pytest.mark.parametrize(
    ("pattern", "days"),
    [
        (RecurrencePattern.DAILY, WEEK),
        (RecurrencePattern.WEEKDAYS, WEEK[:5]),
        (RecurrencePattern.WEEKENDS, [SATURDAY, SUNDAY]),
        (RecurrencePattern.WEEKLY, [WEDNESDAY]),  # the weekday it began on
        (RecurrencePattern.BIWEEKLY, [WEDNESDAY]),  # six weeks after it began
        (RecurrencePattern.MONTHLY, []),  # the 25th
        (RecurrencePattern.QUARTERLY, []),
        (RecurrencePattern.YEARLY, []),
        (RecurrencePattern.NONE, []),  # its one occurrence was the day it began
        (RecurrencePattern.CUSTOM, []),
        (None, []),
    ],
    ids=str,
)
def test_a_pattern_recurs_on_its_days_of_one_week(
    pattern: RecurrencePattern | None, days: list[date]
) -> None:
    assert _days(pattern) == days
    # a stored value is the member's string: the same days
    assert _days(pattern.value if pattern is not None else None) == days
    assert [
        day for day in WEEK if recurs_on(pattern, began_on=BEGAN, ends_on=None, day=day)
    ] == days


def test_no_day_before_the_habit_began_is_an_occurrence() -> None:
    assert _days(RecurrencePattern.DAILY, began_on=WEDNESDAY) == WEEK[2:]
    assert _days(RecurrencePattern.DAILY, began_on=SUNDAY + timedelta(days=1)) == []
    assert recurs_on(RecurrencePattern.DAILY, began_on=WEDNESDAY, ends_on=None, day=WEDNESDAY)
    assert not recurs_on(RecurrencePattern.DAILY, began_on=WEDNESDAY, ends_on=None, day=WEEK[1])


def test_no_day_after_the_schedule_ends_is_an_occurrence() -> None:
    assert _days(RecurrencePattern.DAILY, ends_on=WEDNESDAY) == WEEK[:3]
    assert _days(RecurrencePattern.DAILY, ends_on=MONDAY - timedelta(days=1)) == []
    assert recurs_on(RecurrencePattern.DAILY, began_on=BEGAN, ends_on=WEDNESDAY, day=WEDNESDAY)
    assert not recurs_on(RecurrencePattern.DAILY, began_on=BEGAN, ends_on=WEDNESDAY, day=WEEK[3])


def test_a_one_time_habit_occurs_on_the_day_it_began() -> None:
    assert _days(RecurrencePattern.NONE, began_on=WEDNESDAY) == [WEDNESDAY]


def test_a_habit_with_no_readable_inception_is_anchored_on_the_window() -> None:
    assert _days(RecurrencePattern.DAILY, began_on=None) == WEEK
    assert _days(RecurrencePattern.WEEKLY, began_on=None) == [MONDAY]


def test_a_biweekly_habit_skips_the_weeks_between() -> None:
    off_week = [day + timedelta(days=7) for day in WEEK]
    assert _days(RecurrencePattern.BIWEEKLY, first_day=off_week[0], last_day=off_week[-1]) == []


def test_a_window_ending_on_the_last_date_stops_there() -> None:
    assert occurrence_days(
        RecurrencePattern.DAILY,
        began_on=BEGAN,
        ends_on=None,
        first_day=date.max - timedelta(days=1),
        last_day=date.max,
    ) == [date.max - timedelta(days=1), date.max]
