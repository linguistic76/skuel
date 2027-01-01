"""Unit tests for Event card/detail views and Event create form.

Covers:
- Recurrence section gated by ``event_repeats`` (hidden for ``None`` and ``RecurrencePattern.NONE``).
- Event create form recurrence select has a single one-time option (``""``) and no duplicate ``none``.
- Past-date error styling on both ``EventCard`` and ``EventDetailView`` gated by
  ``event_passed_unattended`` in the active user's timezone (``CANCELLED`` and ``COMPLETED``
  past events never render red).
"""

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
import time_machine
from fasthtml.common import to_xml

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.scheduling_enums import RecurrencePattern
from core.models.event.event import Event
from core.utils.zone_context import zone_scope
from ui.activities.events_form import EventCreateForm
from ui.activities.events_views import EventCard, EventDetailView
from ui.patterns.activity_form_helper import FormFill

TODAY = date(2027, 1, 6)
PAST = date(2027, 1, 5)
FUTURE = date(2027, 1, 7)


def _event(
    *,
    event_date: date | None = TODAY,
    status: EntityStatus = EntityStatus.SCHEDULED,
    recurrence_pattern: RecurrencePattern | None = None,
    recurrence_end_date: date | None = None,
) -> Event:
    return Event(
        uid="event.test",
        title="Team Check-in",
        user_uid="user_test",
        event_date=event_date,
        status=status,
        recurrence_pattern=recurrence_pattern,
        recurrence_end_date=recurrence_end_date,
    )


class TestEventDetailRecurrence:
    def test_hides_recurrence_section_when_pattern_is_none_enum(self) -> None:
        html = to_xml(EventDetailView(_event(recurrence_pattern=RecurrencePattern.NONE), []))

        assert "Recurrence" not in html
        assert "Pattern" not in html

    def test_hides_recurrence_section_when_pattern_is_absent(self) -> None:
        html = to_xml(EventDetailView(_event(recurrence_pattern=None), []))

        assert "Recurrence" not in html

    def test_shows_recurrence_section_for_repeating_pattern(self) -> None:
        html = to_xml(
            EventDetailView(
                _event(
                    recurrence_pattern=RecurrencePattern.WEEKLY,
                    recurrence_end_date=date(2027, 3, 1),
                ),
                [],
            )
        )

        assert "Recurrence" in html
        assert "weekly" in html
        assert "2027-03-01" in html


class TestEventCreateFormRecurrenceSelect:
    def test_no_duplicate_none_option_in_recurrence_select(self) -> None:
        html = to_xml(EventCreateForm())

        assert 'name="recurrence_pattern"' in html
        assert "Does not repeat" in html
        assert 'value="none"' not in html
        assert 'value="weekly"' in html

    def test_refused_submit_preserves_selected_repeating_pattern(self) -> None:
        fill = FormFill(values={"recurrence_pattern": "weekly"})
        html = to_xml(EventCreateForm(fill))

        assert 'value="weekly" selected' in html or 'selected value="weekly"' in html

    def test_none_value_selects_does_not_repeat(self) -> None:
        fill = FormFill(values={"recurrence_pattern": RecurrencePattern.NONE.value})
        html = to_xml(EventCreateForm(fill))

        assert 'value="none"' not in html
        assert "Does not repeat" in html


def _date_tag(html: str, expected_date: date) -> str:
    """Return the ``<small>`` (card) or ``<span>`` (detail) element rendering ``expected_date``."""
    match = re.search(
        rf"<(?:small|span)[^>]*>{re.escape(str(expected_date))}[^<]*</(?:small|span)>", html
    )
    assert match is not None, f"Date {expected_date} not found in HTML: {html}"
    return match.group(0)


class TestEventPastDateStyling:
    @pytest.mark.parametrize(
        ("event_date", "status", "expect_red"),
        [
            (PAST, EntityStatus.SCHEDULED, True),
            (PAST, EntityStatus.ACTIVE, True),
            (PAST, EntityStatus.COMPLETED, False),
            (PAST, EntityStatus.CANCELLED, False),
            (TODAY, EntityStatus.SCHEDULED, False),
            (FUTURE, EntityStatus.SCHEDULED, False),
        ],
    )
    def test_card_and_detail_apply_error_class_only_when_passed_unattended(
        self, event_date: date, status: EntityStatus, expect_red: bool
    ) -> None:
        noon_utc = datetime(2027, 1, 6, 12, 0, tzinfo=ZoneInfo("UTC"))
        ev = _event(event_date=event_date, status=status)

        with zone_scope(ZoneInfo("UTC")), time_machine.travel(noon_utc, tick=False):
            card_date = _date_tag(to_xml(EventCard(ev)), event_date)
            detail_date = _date_tag(to_xml(EventDetailView(ev, [])), event_date)

        assert ("text-error" in card_date) is expect_red
        assert ("text-error" in detail_date) is expect_red

    def test_past_check_uses_active_user_timezone(self) -> None:
        # 23:30 on 2027-01-06 in America/Vancouver is already 2027-01-07 in UTC.
        instant = datetime(2027, 1, 6, 23, 30, tzinfo=ZoneInfo("America/Vancouver"))
        day = date(2027, 1, 6)
        scheduled = _event(event_date=day, status=EntityStatus.SCHEDULED)
        cancelled = _event(event_date=day, status=EntityStatus.CANCELLED)

        with time_machine.travel(instant.timestamp(), tick=False):
            with zone_scope(ZoneInfo("America/Vancouver")):
                card_date = _date_tag(to_xml(EventCard(scheduled)), day)
                detail_date = _date_tag(to_xml(EventDetailView(scheduled, [])), day)
                assert "text-error" not in card_date
                assert "text-warning" in card_date
                assert "text-error" not in detail_date

            with zone_scope(ZoneInfo("UTC")):
                assert "text-error" in _date_tag(to_xml(EventCard(scheduled)), day)
                assert "text-error" in _date_tag(to_xml(EventDetailView(scheduled, [])), day)
                assert "text-error" not in _date_tag(to_xml(EventCard(cancelled)), day)
                assert "text-error" not in _date_tag(to_xml(EventDetailView(cancelled, [])), day)
