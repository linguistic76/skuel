"""
The instant ``track_habit`` stamps a completion at
=================================================

``HabitsService.track_habit`` reads its request's ``completion_date``, a string, and hands
``HabitsCompletionService.record_completion`` the instant to store:

- **a day with no time** is that day's first instant in the user's zone, so every reader
  that asks which day the completion fell on in that zone answers the day the request
  named;
- **a string that carries a time** is the instant it names: offset-less digits are UTC,
  an offset is honoured;
- **no date** is now;
- **an instant off the calendar in UTC** is refused, and nothing is recorded.

Whatever it was written as, the instant is handed on as aware UTC.

Each test hands the real request model to the real method; the habit read and the
completion writer are stubs, and the writer's ``completed_at`` is what is asserted. Every
zone is named by the test (``zone_scope``), so none depends on the app default.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.models.habit.habit_request import TrackHabitRequest
from core.services.habits._completion_mixin import _CompletionMixin
from core.utils.result_simplified import ErrorCategory, Result
from core.utils.timestamp_helpers import day_of
from core.utils.zone_context import zone_scope

HABIT = "habit.track-date"
OWNER = "user_track_date"
DAY = date(2027, 1, 6)

ZONES = ("America/Vancouver", "UTC", "Asia/Tokyo", "Asia/Kolkata", "Pacific/Kiritimati")

# Days with no time, with the day each names: the calendar date and the week date, extended
# and basic, and a week with no day, which is its Monday.
DAY_ONLY: dict[str, date] = {
    "2027-01-06": DAY,
    "20270106": DAY,
    "2027-W01-3": DAY,
    "2027W013": DAY,
    "2027-W01": date(2027, 1, 4),
    "2027W01": date(2027, 1, 4),
}

# Strings that carry a time, with the instant each names.
WITH_A_TIME: dict[str, datetime] = {
    "2027-01-06T09:30:00": datetime(2027, 1, 6, 9, 30, tzinfo=UTC),
    "2027-01-06 09:30": datetime(2027, 1, 6, 9, 30, tzinfo=UTC),
    "20270106T0930": datetime(2027, 1, 6, 9, 30, tzinfo=UTC),
    # a midnight that is written is a time, not a day
    "2027-01-06T00:00:00": datetime(2027, 1, 6, tzinfo=UTC),
    "2027-01-06T00": datetime(2027, 1, 6, tzinfo=UTC),
    "2027-01-06T09:30:00Z": datetime(2027, 1, 6, 9, 30, tzinfo=UTC),
    "2027-01-06T00:00:00+00:00": datetime(2027, 1, 6, tzinfo=UTC),
    "2027-01-06T23:30:00-08:00": datetime(2027, 1, 6, 23, 30, tzinfo=timezone(timedelta(hours=-8))),
    "2027-01-06T10:00:00+02:00": datetime(2027, 1, 6, 10, tzinfo=timezone(timedelta(hours=2))),
}


class _Habits(_CompletionMixin):
    """The mixin over a stubbed habit read and a stubbed completion writer."""

    def __init__(self) -> None:
        owned = Mock()
        owned.user_uid = OWNER
        self.core = Mock()
        self.core.get_habit = AsyncMock(return_value=Result.ok(owned))
        self.record = AsyncMock(return_value=Result.ok(Mock()))
        self.completions = Mock()
        self.completions.record_completion = self.record
        self.logger = Mock()


async def _stamped(completion_date: str | None, zone_name: str) -> datetime:
    """What ``track_habit`` hands the writer as ``completed_at``, for a user in the zone."""
    habits = _Habits()
    request = TrackHabitRequest(habit_uid=HABIT, completion_date=completion_date)
    with zone_scope(ZoneInfo(zone_name)):
        result = await habits.track_habit(request)
    assert result.is_ok, result
    habits.record.assert_awaited_once()
    awaited = habits.record.await_args
    assert awaited is not None
    stamped = awaited.kwargs["completed_at"]
    assert isinstance(stamped, datetime)
    return stamped


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_name", ZONES)
@pytest.mark.parametrize("text", list(DAY_ONLY))
async def test_a_day_with_no_time_is_its_first_instant_in_the_users_zone(
    text: str, zone_name: str
) -> None:
    zone = ZoneInfo(zone_name)

    stamped = await _stamped(text, zone_name)

    assert stamped == datetime.combine(DAY_ONLY[text], time.min, tzinfo=zone)
    assert stamped.utcoffset() == timedelta(0), "aware UTC"
    assert day_of(stamped, zone) == DAY_ONLY[text]


@pytest.mark.asyncio
async def test_west_of_utc_the_first_instant_is_later_that_day_in_utc() -> None:
    """Phoenix keeps one offset all year: its midnight is 07:00 UTC."""
    assert await _stamped("2027-01-06", "America/Phoenix") == datetime(2027, 1, 6, 7, tzinfo=UTC)


@pytest.mark.asyncio
async def test_east_of_utc_the_first_instant_is_on_the_day_before_in_utc() -> None:
    """Tokyo keeps one offset all year: its midnight is 15:00 UTC the day before."""
    assert await _stamped("2027-01-06", "Asia/Tokyo") == datetime(2027, 1, 5, 15, tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("zone_name", "day"),
    [
        # the clocks go forward at midnight: the day's first instant is 01:00
        ("America/Havana", date(2026, 3, 8)),
        ("Asia/Beirut", date(2026, 3, 29)),
        # a 23-hour and a 25-hour day
        ("America/New_York", date(2026, 3, 8)),
        ("America/New_York", date(2026, 11, 1)),
    ],
)
async def test_a_day_the_clocks_change_on_is_still_that_day(zone_name: str, day: date) -> None:
    zone = ZoneInfo(zone_name)

    stamped = await _stamped(day.isoformat(), zone_name)

    assert day_of(stamped, zone) == day
    assert day_of(stamped - timedelta(seconds=1), zone) == day - timedelta(days=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_name", ZONES)
async def test_the_last_day_there_is_has_a_first_instant(zone_name: str) -> None:
    """The day after it cannot be written, and is not asked for."""
    zone = ZoneInfo(zone_name)

    stamped = await _stamped(date.max.isoformat(), zone_name)

    assert stamped == datetime.combine(date.max, time.min, tzinfo=zone)


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_name", ZONES)
@pytest.mark.parametrize("text", list(WITH_A_TIME))
async def test_a_string_with_a_time_is_the_instant_it_names(text: str, zone_name: str) -> None:
    stamped = await _stamped(text, zone_name)

    assert stamped == WITH_A_TIME[text]
    assert stamped.utcoffset() == timedelta(0), "aware UTC"


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["2027-1-6", "2027-01-06T", "tomorrow", " 2027-01-06"])
async def test_a_string_that_names_neither_raises(text: str) -> None:
    habits = _Habits()
    request = TrackHabitRequest(habit_uid=HABIT, completion_date=text)

    with zone_scope(ZoneInfo("America/Vancouver")), pytest.raises(ValueError):
        await habits.track_habit(request)

    habits.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "zone_name"),
    [
        ("9999-12-31T23:59:59-08:00", "America/Vancouver"),
        ("0001-01-01T00:00:00+07:00", "America/Vancouver"),
        # a day whose first instant in the zone is before the calendar's first in UTC
        ("0001-01-01", "Asia/Tokyo"),
    ],
)
async def test_an_instant_off_the_calendar_in_utc_is_refused(text: str, zone_name: str) -> None:
    habits = _Habits()
    request = TrackHabitRequest(habit_uid=HABIT, completion_date=text)

    with zone_scope(ZoneInfo(zone_name)):
        result = await habits.track_habit(request)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.VALIDATION
    habits.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("completion_date", [None, ""])
async def test_no_date_is_now(completion_date: str | None) -> None:
    now = datetime(2027, 1, 7, 7, 45, 12, tzinfo=UTC)
    with time_machine.travel(now.timestamp(), tick=False):
        stamped = await _stamped(completion_date, "America/Vancouver")

    assert stamped == now
    assert stamped.utcoffset() == timedelta(0), "aware UTC"


def test_the_request_model_carries_the_date_as_a_string() -> None:
    """The route's body is validated into the model: ``date`` is its alias, and a day
    arrives as the text it was sent as."""
    request = TrackHabitRequest.model_validate({"habit_uid": HABIT, "date": "2027-01-06"})

    assert request.completion_date == "2027-01-06"
