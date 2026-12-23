"""An event's standing: does it repeat, did it pass unattended, was it missed.

One rule (``core/models/event/standing.py``), three questions:

    repeats            it carries a recurrence pattern other than ``none``.
    passed unattended  it is dated before the day asked about and is neither completed
                       nor cancelled.
    missed             it passed unattended within the seven days before that day.

Each table names every member of the enum it reads, so a new recurrence pattern or a
new Event status fails here until the rule says what it means.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.scheduling_enums import RecurrencePattern
from core.models.event.standing import (
    MISSED_WINDOW_DAYS,
    event_missed,
    event_passed_unattended,
    event_repeats,
)

TODAY = date(2027, 1, 6)
DAY = timedelta(days=1)

REPEATS = {
    RecurrencePattern.NONE: False,
    RecurrencePattern.DAILY: True,
    RecurrencePattern.WEEKDAYS: True,
    RecurrencePattern.WEEKENDS: True,
    RecurrencePattern.WEEKLY: True,
    RecurrencePattern.BIWEEKLY: True,
    RecurrencePattern.MONTHLY: True,
    RecurrencePattern.QUARTERLY: True,
    RecurrencePattern.YEARLY: True,
    RecurrencePattern.CUSTOM: True,
}

# An Event status, and whether an event holding it the day before today passed unattended.
UNATTENDED = {
    EntityStatus.SCHEDULED: True,
    EntityStatus.ACTIVE: True,
    EntityStatus.COMPLETED: False,
    EntityStatus.CANCELLED: False,
}


class TestEventRepeats:
    def test_the_table_names_every_recurrence_pattern(self) -> None:
        assert set(REPEATS) == set(RecurrencePattern)

    @pytest.mark.parametrize("pattern", list(RecurrencePattern), ids=str)
    def test_every_pattern_but_none_repeats(self, pattern: RecurrencePattern) -> None:
        assert event_repeats(pattern.value) is REPEATS[pattern]
        # the member is its own value: the model's field and the node's word agree
        assert event_repeats(pattern) is REPEATS[pattern]

    def test_no_pattern_does_not_repeat(self) -> None:
        assert event_repeats(None) is False


class TestEventPassedUnattended:
    def test_the_table_names_every_event_status(self) -> None:
        assert set(UNATTENDED) == set(EntityType.EVENT.valid_statuses())

    @pytest.mark.parametrize("status", list(UNATTENDED), ids=str)
    def test_every_status_but_completed_and_cancelled(self, status: EntityStatus) -> None:
        assert event_passed_unattended(TODAY - DAY, status.value, TODAY) is UNATTENDED[status]
        assert event_passed_unattended(TODAY - DAY, status, TODAY) is UNATTENDED[status]

    def test_no_status_reads_as_scheduled(self) -> None:
        assert event_passed_unattended(TODAY - DAY, None, TODAY) is True

    @pytest.mark.parametrize(
        ("days_from_today", "passed"),
        [(-400, True), (-1, True), (0, False), (1, False)],
        ids=["long ago", "yesterday", "today", "tomorrow"],
    )
    def test_only_a_day_before_today_has_passed(self, days_from_today: int, passed: bool) -> None:
        assert event_passed_unattended(TODAY + days_from_today * DAY, "scheduled", TODAY) is passed

    def test_an_event_with_no_date_has_not_passed(self) -> None:
        assert event_passed_unattended(None, "scheduled", TODAY) is False


class TestEventMissed:
    def test_the_window_is_seven_days(self) -> None:
        assert MISSED_WINDOW_DAYS == 7

    @pytest.mark.parametrize(
        ("days_from_today", "missed"),
        [(-400, False), (-8, False), (-7, True), (-1, True), (0, False), (1, False)],
        ids=["long ago", "eight days back", "seven days back", "yesterday", "today", "tomorrow"],
    )
    def test_the_seven_days_before_today(self, days_from_today: int, missed: bool) -> None:
        assert event_missed(TODAY + days_from_today * DAY, "scheduled", TODAY) is missed

    @pytest.mark.parametrize("status", list(UNATTENDED), ids=str)
    def test_every_status_inside_the_window(self, status: EntityStatus) -> None:
        assert event_missed(TODAY - 3 * DAY, status.value, TODAY) is UNATTENDED[status]

    def test_no_status_reads_as_scheduled(self) -> None:
        assert event_missed(TODAY - 3 * DAY, None, TODAY) is True

    def test_an_event_with_no_date_is_not_missed(self) -> None:
        assert event_missed(None, "scheduled", TODAY) is False

    @pytest.mark.parametrize("days_from_today", range(-10, 3))
    def test_missed_is_passed_unattended_inside_the_window(self, days_from_today: int) -> None:
        day = TODAY + days_from_today * DAY
        for status in (*UNATTENDED, None):
            word = status.value if status else None
            in_window = day >= TODAY - MISSED_WINDOW_DAYS * DAY
            assert event_missed(day, word, TODAY) is (
                in_window and event_passed_unattended(day, word, TODAY)
            )
