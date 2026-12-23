"""
In the period — what the Analytics page counts for a week, a month, a year
==========================================================================

A thing has a life, and it is in a period when its life overlaps the period.

**Where a life begins.** At the thing's start: the date its owner sets for a
task (``scheduled_date``) or a goal (``start_date``); for a habit, a principle
and a choice, the day it was made (``Habit.started_at`` and
``Principle.adopted_date`` where a file sets one). With no start and a planned
end (a task with only a due date, a goal with only a target date) the life
begins at that end. With neither, the thing is undated and is in no period.

**Where a life ends.** At the day the thing was finished: a task's
``completion_date``, a goal's ``achieved_date``, a choice's ``decided_at`` (else
its ``completed_at``). A thing that is not finished and is in play has no end:
it is in every period from its beginning on. The planned end does not end a
life. A task past its due date or a goal past its target date, still in play,
is in every later period until it is finished or dropped. A habit and a
principle are kept or set aside, not finished: one in play is in every period
from its beginning on, and one that is not is in none.

**Begun.** A figure about what began (habits started, principles adopted)
counts a thing only in the period its life begins in.

**Finished.** A finished thing is in the periods its life overlapped, up to and
including the one it was finished in. A figure about what happened (tasks
completed, goals achieved, decisions made) counts it only in the period the
finishing day falls in. Finished before the day its life would have begun, it
is in the period it was finished in. Finished with no finishing day on record,
it is read at its planned end; with neither, it is counted nowhere.

**Dropped.** A thing in a terminal status that is not finished (cancelled,
archived, failed) is in no period.

**In play** is the status's own reading, ``not status.is_terminal()``, and a
status is read as it stands now: the page has no record of what a status was on
an earlier day.

**An event is a point, not a life.** It is in the period its ``event_date``
falls in, whatever its status (:func:`on_a_day_in`).

Each metric function of ``AnalyticsMetricsService`` names its type's dates and
predicates where it calls :func:`standing_in_period`. The rule is stated here,
and the docs point at this module.
"""

from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from core.utils.timestamp_helpers import day_of


@dataclass(frozen=True)
class PeriodStanding:
    """How one thing stands in one period.

    ``begun_in_period`` and ``finished_in_period`` each imply ``in_period``.
    """

    in_period: bool
    begun_in_period: bool
    finished_in_period: bool


NOT_IN_PERIOD = PeriodStanding(in_period=False, begun_in_period=False, finished_in_period=False)


def local_day(instant: datetime | None, zone: tzinfo) -> date | None:
    """The day ``instant`` falls on in ``zone``, for the rule's dates.

    ``None`` for no instant, and for an instant no local day can hold (the first
    hours of year 1 west of UTC, the last of year 9999 east of it): the thing is
    placed as it would be with that date not set.
    """
    if instant is None:
        return None
    try:
        return day_of(instant, zone)
    except OverflowError:
        return None


def on_a_day_in(day: date | None, period_start: date, period_end: date) -> bool:
    """Whether ``day`` falls in the period, both ends included. No day is in no period."""
    return day is not None and period_start <= day <= period_end


def standing_in_period(
    *,
    start: date | None,
    planned_end: date | None,
    finished: bool,
    finished_on: date | None,
    in_play: bool,
    period_start: date,
    period_end: date,
) -> PeriodStanding:
    """Whether a thing's life overlaps the period, and whether it began or was finished in it.

    Args:
        start: The day the life begins, when the thing has one.
        planned_end: Its due or target date, when it has one.
        finished: Whether it is finished. Read before ``in_play``.
        finished_on: The day it was finished, when one is on record.
        in_play: Whether it is still pursued (not in a terminal status).
        period_start: The period's first day.
        period_end: The period's last day.
    """
    begins = start or planned_end
    if begins is None:
        return NOT_IN_PERIOD

    if finished:
        ended = finished_on or planned_end
        if ended is None:
            return NOT_IN_PERIOD
        # Finished before the day its life would have begun, it began the day it was finished.
        begins = min(begins, ended)
        in_period = begins <= period_end and ended >= period_start
        return PeriodStanding(
            in_period=in_period,
            begun_in_period=in_period and on_a_day_in(begins, period_start, period_end),
            finished_in_period=on_a_day_in(ended, period_start, period_end),
        )

    if not in_play:
        return NOT_IN_PERIOD

    # An unfinished thing in play has no last day: ``planned_end`` is not read here.
    last_day: date | None = None
    in_period = begins <= period_end and (last_day is None or last_day >= period_start)
    return PeriodStanding(
        in_period=in_period,
        begun_in_period=in_period and on_a_day_in(begins, period_start, period_end),
        finished_in_period=False,
    )
