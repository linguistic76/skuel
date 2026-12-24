"""
Habit occurrences — the one definition of "which days does this habit recur on".

A habit is an ongoing practice with no scheduled date: its days are projected
from its recurrence pattern, the day it began and the last day of its schedule.
:func:`occurrence_days` is that projection over a window of days, and
:func:`recurs_on` asks it about one day. The calendar projects every chip and
decides "does this habit recur today" through them
(``CalendarService._generate_habit_occurrences``), and the user context sorts the
daily habits still pending today through them (``UserContextPopulator``): one
projection, which each caller hands the habit's pattern, inception and end as it
read them.

Whether an occurrence is done is not decided here: a caller overlays the
completions it read.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta

from core.models.enums.scheduling_enums import RecurrencePattern

_SATURDAY = 5  # date.weekday(): Monday is 0


def occurrence_days(
    recurrence_pattern: str | None,
    *,
    began_on: date | None,
    ends_on: date | None,
    first_day: date,
    last_day: date,
) -> list[date]:
    """The days from ``first_day`` to ``last_day`` on which the habit recurs, in order.

    ``began_on`` is the habit's inception (its start, else its creation) and the
    anchor every periodic pattern is phased from: a weekly habit recurs on the
    weekday it began on, a biweekly one on that weekday's fourteen-day cycle, a
    monthly, quarterly or yearly one on its day of the month (and month). No day
    before it is an occurrence. With no readable inception the window's first day
    is the anchor and nothing is clamped. ``ends_on`` is the last day of a finite
    schedule (``None``: open-ended); no day after it is an occurrence.

    ``recurrence_pattern`` is the stored value, a :class:`RecurrencePattern` or
    its string (the two compare equal). A one-time habit (``none``) has one
    occurrence, on its anchor. A custom pattern, and a habit that stores no
    pattern, project no occurrence.
    """
    anchor = began_on or first_day
    if began_on is not None and began_on > first_day:
        first_day = began_on
    if ends_on is not None and ends_on < last_day:
        last_day = ends_on

    days: list[date] = []
    current: date | None = first_day

    if recurrence_pattern == RecurrencePattern.NONE:
        if first_day <= anchor <= last_day:
            days.append(anchor)

    elif recurrence_pattern == RecurrencePattern.DAILY:
        while current is not None and current <= last_day:
            days.append(current)
            current = _advance(current, timedelta(days=1))

    elif recurrence_pattern == RecurrencePattern.WEEKDAYS:
        while current is not None and current <= last_day:
            if current.weekday() < _SATURDAY:
                days.append(current)
            current = _advance(current, timedelta(days=1))

    elif recurrence_pattern == RecurrencePattern.WEEKENDS:
        while current is not None and current <= last_day:
            if current.weekday() >= _SATURDAY:
                days.append(current)
            current = _advance(current, timedelta(days=1))

    elif recurrence_pattern == RecurrencePattern.WEEKLY:
        current = _advance_to_weekday(first_day, anchor.weekday(), last_day)
        while current is not None and current <= last_day:
            days.append(current)
            current = _advance(current, timedelta(weeks=1))

    elif recurrence_pattern == RecurrencePattern.BIWEEKLY:
        current = _advance_to_weekday(first_day, anchor.weekday(), last_day)
        if current is not None and current <= last_day and ((current - anchor).days // 7) % 2:
            # onto the anchor's fourteen-day cycle
            current = _advance(current, timedelta(weeks=1))
        while current is not None and current <= last_day:
            days.append(current)
            current = _advance(current, timedelta(weeks=2))

    elif recurrence_pattern == RecurrencePattern.MONTHLY:
        days.extend(_monthly_days(anchor.day, first_day, last_day, step_months=1))

    elif recurrence_pattern == RecurrencePattern.QUARTERLY:
        days.extend(
            _monthly_days(anchor.day, first_day, last_day, step_months=3, phase_month=anchor)
        )

    elif recurrence_pattern == RecurrencePattern.YEARLY:
        for year in range(first_day.year, last_day.year + 1):
            try:
                day = date(year, anchor.month, anchor.day)
            except ValueError:
                continue  # 29 February in a year that has none
            if first_day <= day <= last_day:
                days.append(day)

    return days


def recurs_on(
    recurrence_pattern: str | None,
    *,
    began_on: date | None,
    ends_on: date | None,
    day: date,
) -> bool:
    """Whether the habit recurs on ``day``: :func:`occurrence_days` asked about that one day."""
    return day in occurrence_days(
        recurrence_pattern, began_on=began_on, ends_on=ends_on, first_day=day, last_day=day
    )


def _advance(day: date, delta: timedelta) -> date | None:
    """``day + delta``, or ``None`` past the last representable date.

    A window may end on ``date.max``; stepping once more would raise where the
    calendar ends, and every loop here stops instead.
    """
    try:
        return day + delta
    except OverflowError:
        return None


def _advance_to_weekday(start: date, weekday: int, limit: date) -> date | None:
    """The first date on ``weekday`` (Monday is 0) at or after ``start``.

    A date past ``limit`` when the weekday never falls in range, or ``None`` when
    the calendar ends first: either way the caller's loop adds nothing.
    """
    day: date | None = start
    while day is not None and day <= limit and day.weekday() != weekday:
        day = _advance(day, timedelta(days=1))
    return day


def _monthly_days(
    target_day: int,
    first_day: date,
    last_day: date,
    *,
    step_months: int,
    phase_month: date | None = None,
) -> list[date]:
    """``target_day`` of each qualifying month from ``first_day`` to ``last_day``.

    ``step_months`` is the cadence (1 monthly, 3 quarterly). ``phase_month``
    anchors it, so a quarterly habit stays on its own quarter whatever the
    window; ``None`` takes every month. ``target_day`` is clamped to each
    month's length (the 31st is the 30th in April).
    """
    days: list[date] = []
    anchor_index = phase_month.year * 12 + (phase_month.month - 1) if phase_month is not None else 0
    month = first_day.replace(day=1)
    while month.year * 12 + month.month <= last_day.year * 12 + last_day.month:
        month_index = month.year * 12 + (month.month - 1)
        if step_months == 1 or (month_index - anchor_index) % step_months == 0:
            day = month.replace(day=min(target_day, monthrange(month.year, month.month)[1]))
            if first_day <= day <= last_day:
                days.append(day)
        try:
            month = (
                month.replace(year=month.year + 1, month=1)
                if month.month == 12
                else month.replace(month=month.month + 1)
            )
        except ValueError:
            break  # the calendar ends with this month
    return days
