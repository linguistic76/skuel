"""The report-period vocabulary (``core/utils/report_periods.py``) and the
period-key contract it reads (``core/utils/period_keys.py``).

One resolver serves the rich context builder, the generator and the admin
snapshot, so its verdicts are pinned here once: trailing tokens end now,
calendar tokens carry a fixed end, the data cutoff never passes that end, and
an unknown token raises rather than becoming some default window.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from core.models.enums.user_entry_enums import ReportPeriodKind
from core.utils.period_keys import (
    monthly_period_key,
    monthly_period_start,
    weekly_period_key,
    weekly_period_start,
)
from core.utils.report_periods import (
    UnknownReportPeriodError,
    report_period_token,
    resolve_report_period,
)
from core.utils.timestamp_helpers import day_of
from tests.helpers.forced_zone import forced_zone
from tests.helpers.laptop_clock import laptop_wall

NOW = datetime(2026, 9, 12, 10, 30, 0, tzinfo=UTC)

# The laptop's case: a report user on the default zone. A calendar period's bounds
# are its midnights in that zone, as instants in UTC. The other zones are below.
ZONE = ZoneInfo("America/Vancouver")


pytestmark = pytest.mark.usefixtures("laptop_zone")


# ---------------------------------------------------------------------------
# Trailing windows
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("token", "days"), [("7d", 7), ("14d", 14), ("30d", 30), ("90d", 90)])
def test_trailing_tokens_end_now_and_reach_back_their_days(token: str, days: int) -> None:
    period = resolve_report_period(token, NOW, ZONE)
    assert period.kind is ReportPeriodKind.TRAILING
    assert not period.is_calendar
    assert period.end == NOW
    assert (period.end - period.start).days == days
    assert period.label == f"the last {days} days"
    # A trailing window is never partial and never closes: it ends where it was asked.
    assert period.data_cutoff(NOW) == NOW
    assert not period.is_closed(NOW)
    assert not period.is_partial_at(NOW)


# ---------------------------------------------------------------------------
# Calendar periods
# ---------------------------------------------------------------------------


def test_month_token_spans_the_calendar_month() -> None:
    period = resolve_report_period("2026-09", NOW, ZONE)
    assert period.kind is ReportPeriodKind.MONTH
    assert period.is_calendar
    assert period.start == laptop_wall(2026, 9, 1)
    assert day_of(period.end, ZONE) == date(2026, 9, 30)
    assert period.end > laptop_wall(2026, 9, 30, 23, 59, 59)
    assert period.label == "September 2026"


def test_week_token_spans_monday_to_sunday_of_the_iso_week() -> None:
    period = resolve_report_period("2026-W37", NOW, ZONE)
    assert period.kind is ReportPeriodKind.WEEK
    assert period.start == laptop_wall(2026, 9, 7)  # Monday
    assert day_of(period.end, ZONE) == date(2026, 9, 13)  # Sunday
    assert period.label == "week 37 of 2026"


def test_data_cutoff_is_now_while_the_period_is_open_and_its_end_once_closed() -> None:
    september = resolve_report_period("2026-09", NOW, ZONE)
    assert september.data_cutoff(NOW) == NOW  # the 12th: partial
    assert september.is_partial_at(september.data_cutoff(NOW))
    assert not september.is_closed(NOW)

    october_first = datetime(2026, 10, 1, 8, 0, 0, tzinfo=UTC)
    assert september.data_cutoff(october_first) == september.end
    assert september.is_closed(october_first)
    assert not september.is_partial_at(september.data_cutoff(october_first))


def test_a_report_counted_before_the_end_stays_partial_even_after_the_period_closes() -> None:
    """The staleness rule's premise: partiality is a fact about the CUTOFF the
    report was counted at, not about when it is looked at."""
    september = resolve_report_period("2026-09", NOW, ZONE)
    counted_on_the_11th = datetime(2026, 9, 11, 9, 0, 0, tzinfo=UTC)
    assert september.is_partial_at(counted_on_the_11th)


def test_preceding_token_is_the_adjacent_period_of_the_same_kind() -> None:
    assert resolve_report_period("2026-09", NOW, ZONE).preceding_token() == "2026-08"
    assert resolve_report_period("2026-01", NOW, ZONE).preceding_token() == "2025-12"
    assert resolve_report_period("2026-W37", NOW, ZONE).preceding_token() == "2026-W36"
    assert resolve_report_period("2027-W01", NOW, ZONE).preceding_token() == "2026-W53"
    assert resolve_report_period("7d", NOW, ZONE).preceding_token() is None


def test_label_through_names_a_partial_period_as_such() -> None:
    september = resolve_report_period("2026-09", NOW, ZONE)
    assert september.label_through(NOW) == "September 2026 so far (counted through Sep 12, 2026)"
    assert september.label_through(september.end) == "September 2026"
    assert resolve_report_period("7d", NOW, ZONE).label_through(NOW) == "the last 7 days"


def test_a_period_has_started_once_its_first_instant_has_passed() -> None:
    assert resolve_report_period("2026-09", NOW, ZONE).has_started(NOW)
    assert resolve_report_period("2026-W37", NOW, ZONE).has_started(NOW)
    assert not resolve_report_period("2026-10", NOW, ZONE).has_started(NOW)
    assert not resolve_report_period("2026-W38", NOW, ZONE).has_started(NOW)
    assert resolve_report_period("7d", NOW, ZONE).has_started(NOW)


# ---------------------------------------------------------------------------
# No default
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "token",
    [
        "unknown",
        "",
        "2026",
        "2026-Q3",
        "2026-13",
        "2026-W99",
        "7",
        # Non-canonical spellings of a real period are refused too: the cooldown
        # and the period door compare stored tokens exactly, so a second spelling
        # would be a second period.
        "02026-09",
        "2026-9",
        "2026-W037",
        "2026-W7",
        " 2026-09",
    ],
)
def test_unknown_tokens_raise_instead_of_defaulting(token: str) -> None:
    with pytest.raises(UnknownReportPeriodError):
        resolve_report_period(token, NOW, ZONE)


# ---------------------------------------------------------------------------
# Tokens from a date — the calendar doors' direction
# ---------------------------------------------------------------------------


def test_period_token_names_the_period_containing_the_date() -> None:
    assert report_period_token("monthly", date(2026, 9, 12)) == "2026-09"
    assert report_period_token("weekly", date(2026, 9, 12)) == "2026-W37"
    # A week that straddles a year boundary belongs to its ISO year.
    assert report_period_token("weekly", date(2027, 1, 1)) == "2026-W53"


def test_period_token_rejects_kinds_reports_do_not_have() -> None:
    with pytest.raises(UnknownReportPeriodError):
        report_period_token("quarterly", date(2026, 9, 12))


def test_key_builders_and_parsers_round_trip() -> None:
    for day in (date(2026, 1, 1), date(2026, 9, 12), date(2026, 12, 31)):
        assert weekly_period_start(weekly_period_key(day)) is not None
        assert monthly_period_start(monthly_period_key(day)) == day.replace(day=1)
        assert resolve_report_period(weekly_period_key(day), NOW, ZONE).start.date() <= day
        assert resolve_report_period(monthly_period_key(day), NOW, ZONE).start.date() <= day


# ---------------------------------------------------------------------------
# Whose days — a calendar period's days are the report user's
# ---------------------------------------------------------------------------


def test_a_week_starts_at_the_users_midnight_in_utc() -> None:
    # Monday 2026-09-07 00:00 in Bangkok (UTC+7) is Sunday 17:00Z.
    bangkok = resolve_report_period("2026-W37", NOW, ZoneInfo("Asia/Bangkok"))
    assert bangkok.start == datetime(2026, 9, 6, 17, 0, 0, tzinfo=UTC)
    # Sunday 2026-09-13 ends at 24:00 Bangkok — Sunday 17:00Z.
    assert bangkok.end == datetime(2026, 9, 13, 16, 59, 59, 999999, tzinfo=UTC)


def test_whatever_the_host_zone_a_vancouver_week_starts_at_its_midnight_in_utc() -> None:
    # Monday 00:00 in Vancouver is 07:00Z, whatever zone the process runs in.
    for host in ("UTC", "Asia/Bangkok"):
        with forced_zone(host):
            period = resolve_report_period("2026-W37", NOW, ZONE)
        assert period.start == datetime(2026, 9, 7, 7, 0, 0, tzinfo=UTC)
        assert period.end == datetime(2026, 9, 14, 6, 59, 59, 999999, tzinfo=UTC)
        assert period.start.utcoffset() == period.end.utcoffset() == timedelta(0)


def test_the_preceding_period_comes_from_the_token_not_the_host_clock_day() -> None:
    # A Bangkok week's first instant falls on the host's Sunday; the week before
    # is still W36, and the month before September is still August.
    bangkok = ZoneInfo("Asia/Bangkok")
    assert resolve_report_period("2026-W37", NOW, bangkok).preceding_token() == "2026-W36"
    assert resolve_report_period("2026-09", NOW, bangkok).preceding_token() == "2026-08"


def test_a_trailing_window_is_the_same_in_every_zone() -> None:
    for zone in (ZONE, ZoneInfo("Asia/Bangkok"), ZoneInfo("UTC")):
        period = resolve_report_period("7d", NOW, zone)
        assert (period.start, period.end) == (datetime(2026, 9, 5, 10, 30, 0, tzinfo=UTC), NOW)


def test_the_day_counted_through_is_the_users_on_a_host_in_another_zone() -> None:
    # 02:00Z on October 1st: a UTC host has turned the month, Vancouver has not —
    # its September is still open, counted through the 30th.
    with forced_zone("UTC"):
        now = datetime(2026, 10, 1, 2, 0, tzinfo=UTC)
        september = resolve_report_period("2026-09", NOW, ZONE)
        assert not september.is_closed(now)
        assert september.calendar_day(now) == date(2026, 9, 30)
        assert (
            september.label_through(september.data_cutoff(now))
            == "September 2026 so far (counted through Sep 30, 2026)"
        )
