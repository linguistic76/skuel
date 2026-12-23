"""
Event standing — the one definition of "does this event repeat" and "was it missed".

An event **repeats** when it carries a recurrence pattern other than ``none``
(:func:`event_repeats`). The create form sends ``none`` for an event that happens once,
and the word is stored, so a stored pattern alone does not say an event repeats.

An event has **passed unattended** when it is dated before the day asked about and is
neither completed nor cancelled (:func:`event_passed_unattended`): scheduled, active,
or holding no status at all. It was **missed** when it passed unattended within the
seven days before that day (:func:`event_missed`); an event dated the day itself is not
missed until the next day, whatever the hour.

A reader that asks one of the three calls the function and does not restate it. The
functions take the day they are asked on; the caller names it in the user's zone.
"""

from datetime import date, timedelta

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.scheduling_enums import RecurrencePattern

MISSED_WINDOW_DAYS = 7
"""How far back "missed" reaches: the seven days before today, the same weekday of
last week included."""

_ATTENDED_OR_CALLED_OFF = frozenset({EntityStatus.COMPLETED.value, EntityStatus.CANCELLED.value})


def event_repeats(recurrence_pattern: str | None) -> bool:
    """Whether a stored recurrence pattern says the event repeats.

    Takes the pattern as the node or the model holds it: a ``RecurrencePattern``
    member is its own value. No pattern and ``none`` both mean it happens once.
    """
    return recurrence_pattern is not None and recurrence_pattern != RecurrencePattern.NONE.value


def event_passed_unattended(event_date: date | None, status: str | None, today: date) -> bool:
    """Whether the event is dated before ``today`` and is neither completed nor cancelled.

    An event with no date has not passed. A missing status reads as scheduled, as the
    model reads it.
    """
    if event_date is None or event_date >= today:
        return False
    return status not in _ATTENDED_OR_CALLED_OFF


def event_missed(event_date: date | None, status: str | None, today: date) -> bool:
    """Whether the event passed unattended within the seven days before ``today``.

    The day seven days back is in the window and the day eight days back is not.
    """
    if event_date is None or event_date < today - timedelta(days=MISSED_WINDOW_DAYS):
        return False
    return event_passed_unattended(event_date, status, today)
