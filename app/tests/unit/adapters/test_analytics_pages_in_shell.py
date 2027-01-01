"""The /ui/analytics pages answer in the page shell (adapters/inbound/analytics_ui.py).

A full-page request to the dashboard or the weekly life summary gets ``BasePage``:
one ``<main id="main-content">``, the top navbar and the bottom nav — on success, on
a failed read, and on a crash, whose banner the boundary builds with the summary's
own shell. Both are Insights-section
pages: the navbar's Insights icon is lit on them. The result fragment the dashboard's
form loads stays a fragment. The weekly summary reads ``start_date`` by the one query
rule: blank is this week, malformed is a 400.

The dashboard's result (``/ui/analytics/view``) and period fields read the same rule.
The domain and period pickers mint their values: missing or blank is the picker's
first choice, a word outside the vocabulary a bare 400 the slot never swaps in. The
custom range's dates are the learner's typing, so a range that does not read answers
the form's banner (200). No refusal reaches the service.

The download door (``/ui/analytics/download``) reads the same query and asks for the
same report, and answers its markdown as a file. The result card mints its link, so a
domain, a period or a range that does not read there is a bare 400, and a report that
fails answers an error status and no file.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime
from html import unescape
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app
from starlette.testclient import TestClient

import adapters.inbound.analytics_ui as analytics_ui
from adapters.inbound import boundary
from core.models.analytics.analytics import AnalyticsSummary
from core.models.enums import AnalyticsDomain, AnalyticsPeriod
from core.models.type_hints import UserUID
from core.utils.auth_context import AuthState, auth_state_var
from core.utils.result_simplified import ErrorContext, Errors, Result
from tests.helpers.settings_stub import settings_stub

PAGES = ["/ui/analytics", "/ui/analytics/weekly-life-summary"]
SUMMARY = {"period": {"start": "2026-10-26", "end": "2026-11-01"}, "total_activity_score": 74.0}
REPORT = AnalyticsSummary(
    uid="report_0123456789abcdef",
    user_uid=UserUID("user_learner"),
    analytics_domain=AnalyticsDomain.TASKS,
    period_start=date(2026, 10, 26),
    period_end=date(2026, 11, 1),
    metrics={"total_count": 7},
    generated_at=datetime(2026, 10, 30, 9, 0, tzinfo=UTC),
    title="Tasks Report: Week of Oct 26, 2026",
    markdown_content="# Tasks Report: Week of Oct 26, 2026\n\n- **Average**: —\n",
)
#: The two doors that answer a report: the result fragment and the file.
VIEW = "/ui/analytics/view"
DOWNLOAD = "/ui/analytics/download"
DOORS = [VIEW, DOWNLOAD]
#: The report methods ``/ui/analytics/view`` dispatches to.
REPORT_METHODS = (
    "generate_report",
    "generate_weekly_report",
    "generate_monthly_report",
    "generate_yearly_report",
)


class _SignedInChrome:
    """Sets the auth state the chrome reads, as ``AuthContextMiddleware`` does."""

    def __init__(self, app: object) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: object, send: object) -> None:
        token = auth_state_var.set(AuthState(user_uid="user_learner"))
        try:
            await self.app(scope, receive, send)  # type: ignore[operator]
        finally:
            auth_state_var.reset(token)


def _client(monkeypatch: pytest.MonkeyPatch, service: MagicMock) -> TestClient:
    def signed_in(_request: object) -> UserUID:
        return UserUID("user_learner")

    monkeypatch.setattr(analytics_ui, "require_authenticated_user", signed_in)
    monkeypatch.setattr(analytics_ui, "get_settings", settings_stub(debug=False))
    monkeypatch.setattr(boundary, "get_settings", settings_stub(debug=False))
    app, rt = fast_app(pico=False, default_hdrs=False)
    analytics_ui.create_analytics_ui_routes(rt, service)
    return TestClient(_SignedInChrome(app))


def _service() -> MagicMock:
    service = MagicMock()
    service.generate_weekly_life_summary = AsyncMock(return_value=Result.ok(SUMMARY))
    for method in REPORT_METHODS:
        setattr(service, method, AsyncMock(return_value=Result.ok(REPORT)))
    return service


def _assert_no_report(service: MagicMock) -> None:
    for method in REPORT_METHODS:
        getattr(service, method).assert_not_awaited()


def _assert_no_generate_report(service: MagicMock) -> None:
    """No report was asked for by its days yet (a closed period asks by its own method)."""
    service.generate_report.assert_not_awaited()


def _assert_in_shell(page: str) -> None:
    assert page.count('id="main-content"') == 1, "the page is not the shell's"
    assert 'aria-label="Main navigation"' in page
    assert 'aria-label="Primary navigation"' in page  # the bottom nav


@pytest.mark.parametrize("path", PAGES)
def test_each_page_answers_in_the_shell(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    response = _client(monkeypatch, _service()).get(path)

    assert response.status_code == 200
    _assert_in_shell(response.text)


@pytest.mark.parametrize("path", PAGES)
def test_each_page_lights_the_insights_section(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    page = _client(monkeypatch, _service()).get(path).text

    lit = re.findall(r'<a[^>]*aria-current="page"[^>]*>', page[: page.index('id="main-content"')])
    assert [re.search(r'href="([^"]*)"', tag).group(1) for tag in lit] == ["/insights"]  # type: ignore[union-attr]


#: Every route the module registers — each a read, so each answers GET alone.
ROUTES = [*PAGES, "/ui/analytics/period-fields", VIEW, DOWNLOAD]


@pytest.mark.parametrize("path", ROUTES)
def test_each_route_answers_get_and_refuses_post(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client = _client(monkeypatch, _service())

    assert client.get(path).status_code == 200
    assert client.post(path).status_code == 405


def test_the_alignment_page_is_folded_into_life_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """It lives at /lifepath/alignment now; the old path is no page."""
    response = _client(monkeypatch, _service()).get("/ui/analytics/life-path-alignment")

    assert response.status_code == 404


def test_the_dashboard_builds_no_navbar_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    page = _client(monkeypatch, _service()).get("/ui/analytics").text

    assert page.count('aria-label="Main navigation"') == 1
    main = page[page.index('id="main-content"') :]
    assert 'aria-label="Main navigation"' not in main


def test_the_result_slot_is_out_of_the_layout_until_a_result_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _client(monkeypatch, _service()).get("/ui/analytics").text

    slot = re.search(r'<div id="analytics-display" class="([^"]*)"></div>', page)
    assert slot is not None
    assert set(slot.group(1).split()) == {"mt-6", "empty:hidden"}


def test_a_failed_read_renders_its_banner_in_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    service.generate_weekly_life_summary = AsyncMock(
        return_value=Result.fail(Errors.database("read_weekly_summary", "read failed"))
    )
    response = _client(monkeypatch, service).get("/ui/analytics/weekly-life-summary")
    message = "Could not load your weekly life summary"

    assert response.status_code == 200
    _assert_in_shell(response.text)
    assert message in response.text
    assert "read failed" not in response.text  # the detail renders only in debug


def test_a_crashed_summary_renders_its_banner_in_its_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The boundary builds the failure with the page's own shell: chrome, Insights lit."""
    service = _service()
    service.generate_weekly_life_summary = AsyncMock(side_effect=RuntimeError("socket closed"))
    response = _client(monkeypatch, service).get("/ui/analytics/weekly-life-summary")
    page = response.text

    assert response.status_code == 200
    _assert_in_shell(page)
    main = page[page.index('id="main-content"') :]
    assert "Could not load your weekly life summary" in main
    assert "socket closed" not in page  # the detail renders only in debug
    lit = re.findall(r'<a[^>]*aria-current="page"[^>]*>', page[: page.index('id="main-content"')])
    assert [re.search(r'href="([^"]*)"', tag).group(1) for tag in lit] == ["/insights"]  # type: ignore[union-attr]


def test_a_crashed_report_stays_a_fragment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The result is a fragment swapped into the dashboard's slot, so its crash is too."""
    service = _service()
    service.generate_weekly_report = AsyncMock(side_effect=RuntimeError("socket closed"))
    response = _client(monkeypatch, service).get(
        "/ui/analytics/view?analytics_domain=tasks&period=week_current",
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "Error generating analytics" in response.text
    assert "<html" not in response.text
    assert 'id="main-content"' not in response.text


def test_the_result_fragment_stays_a_fragment(monkeypatch: pytest.MonkeyPatch) -> None:
    response = _client(monkeypatch, _service()).get(
        "/ui/analytics/period-fields?period=custom", headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    assert "<html" not in response.text
    assert 'name="start_date"' in response.text


def test_a_blank_start_date_reads_this_week(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    response = _client(monkeypatch, service).get("/ui/analytics/weekly-life-summary?start_date=")

    assert response.status_code == 200
    service.generate_weekly_life_summary.assert_awaited_once_with("user_learner")


def test_a_start_date_picks_its_week(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(
        "/ui/analytics/weekly-life-summary?start_date=2026-10-26"
    )

    assert response.status_code == 200
    service.generate_weekly_life_summary.assert_awaited_once_with(
        "user_learner", week_start=date(2026, 10, 26)
    )


def test_a_malformed_start_date_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(
        "/ui/analytics/weekly-life-summary?start_date=last-week"
    )

    assert response.status_code == 400
    assert "start_date" in response.text
    service.generate_weekly_life_summary.assert_not_awaited()


# ---------------------------------------------------------------------------
# /ui/analytics/view and /ui/analytics/period-fields — the one query rule
# ---------------------------------------------------------------------------


def test_the_pickers_offer_each_member_of_their_vocabulary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _client(monkeypatch, _service()).get("/ui/analytics").text

    for name, vocabulary in (("analytics_domain", AnalyticsDomain), ("period", AnalyticsPeriod)):
        select = re.search(rf'<select[^>]*name="{name}".*?</select>', page, re.DOTALL)
        assert select is not None
        offered = re.findall(r'<option value="([^"]*)"', select.group(0))
        assert offered == [member.value for member in vocabulary]


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("/ui/analytics/view?analytics_domain=finance&period=week_current", "analytics_domain"),
        ("/ui/analytics/view?analytics_domain=tasks&period=fortnight", "period"),
        ("/ui/analytics/view?analytics_domain=Tasks&period=custom&start_date=2026-10-01&end_date=2026-10-30", "analytics_domain"),
        ("/ui/analytics/download?analytics_domain=finance&period=week_current", "analytics_domain"),
        ("/ui/analytics/download?analytics_domain=tasks&period=fortnight", "period"),
        ("/ui/analytics/download?analytics_domain=Tasks&period=custom&start_date=2026-10-01&end_date=2026-10-30", "analytics_domain"),
        ("/ui/analytics/period-fields?period=fortnight", "period"),
    ],
)  # fmt: skip
def test_a_picker_value_that_does_not_read_is_a_bare_400(
    monkeypatch: pytest.MonkeyPatch, path: str, field: str
) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(path, headers={"HX-Request": "true"})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert "X-SKUEL-Refusal" not in response.headers  # htmx leaves the slot as it was
    assert response.text.startswith(f"{field} must be one of: ")
    _assert_no_report(service)


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize(
    "query", ["", "?analytics_domain=&period=", "?analytics_domain=&period=&start_date=junk"]
)
def test_missing_pickers_read_this_weeks_tasks(
    monkeypatch: pytest.MonkeyPatch, door: str, query: str
) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(f"{door}{query}")

    assert response.status_code == 200
    assert REPORT.title in response.text
    service.generate_weekly_report.assert_awaited_once()
    user_uid, domain, week_start = service.generate_weekly_report.await_args.args
    assert (user_uid, domain) == ("user_learner", AnalyticsDomain.TASKS)
    assert week_start.weekday() == 0  # this week's Monday


@pytest.mark.parametrize(
    ("today", "period", "method", "args"),
    [
        (date(2026, 10, 30), "week_current", "generate_weekly_report", (date(2026, 10, 26),)),
        (date(2026, 10, 30), "week_last", "generate_weekly_report", (date(2026, 10, 19),)),
        (date(2026, 10, 30), "month_current", "generate_monthly_report", (2026, 10)),
        (date(2026, 10, 30), "month_last", "generate_monthly_report", (2026, 9)),
        (date(2026, 1, 15), "month_last", "generate_monthly_report", (2025, 12)),
        (date(2026, 10, 30), "year_current", "generate_yearly_report", (2026,)),
    ],
)  # fmt: skip
@pytest.mark.parametrize("door", DOORS)
def test_each_period_asks_for_its_report(
    monkeypatch: pytest.MonkeyPatch,
    door: str,
    today: date,
    period: str,
    method: str,
    args: tuple[int | date, ...],
) -> None:
    def fixed_today(_zone: object) -> date:
        return today

    monkeypatch.setattr(analytics_ui, "today_in", fixed_today)
    service = _service()
    response = _client(monkeypatch, service).get(f"{door}?analytics_domain=habits&period={period}")

    assert response.status_code == 200
    getattr(service, method).assert_awaited_once_with("user_learner", AnalyticsDomain.HABITS, *args)


TYPED_RANGES = pytest.mark.parametrize(
    ("dates", "message"),
    [
        ("", "A custom range needs both a start and an end date."),
        ("&start_date=&end_date=2026-10-30", "A custom range needs both a start and an end date."),
        ("&start_date=2026-10-01&end_date=", "A custom range needs both a start and an end date."),
        ("&start_date=2026-10-30&end_date=2026-10-01", "The start date must be on or before the end date."),
        ("&start_date=10/01/2026&end_date=2026-10-30", "Enter each date as YYYY-MM-DD."),
        ("&start_date=2026-10-01&end_date=2026-02-30", "Enter each date as YYYY-MM-DD."),
    ],
)  # fmt: skip


@TYPED_RANGES
def test_a_typed_range_that_does_not_read_answers_the_forms_banner(
    monkeypatch: pytest.MonkeyPatch, dates: str, message: str
) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(
        f"/ui/analytics/view?analytics_domain=goals&period=custom{dates}",
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "<html" not in response.text
    assert 'role="alert"' in response.text
    assert message in response.text
    _assert_no_report(service)


@pytest.mark.parametrize("door", DOORS)
def test_a_one_day_range_is_a_range(monkeypatch: pytest.MonkeyPatch, door: str) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(
        f"{door}?analytics_domain=events&period=custom&start_date=2026-10-30&end_date=2026-10-30"
    )

    assert response.status_code == 200
    service.generate_report.assert_awaited_once_with(
        "user_learner", AnalyticsDomain.EVENTS, date(2026, 10, 30), date(2026, 10, 30)
    )


def test_a_failed_report_shows_the_learner_no_developer_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.generate_weekly_report = AsyncMock(
        return_value=Result.fail(Errors.database("calculate_task_metrics", "read failed"))
    )
    response = _client(monkeypatch, service).get(
        "/ui/analytics/view?analytics_domain=tasks&period=week_current"
    )

    assert response.status_code == 200
    assert "Could not generate your analytics" in response.text
    assert "read failed" not in response.text  # the detail renders only in debug
    assert "database:" not in response.text  # nor ErrorContext's developer form


@pytest.mark.parametrize("query", ["", "?period=", "?period=week_last"])
def test_a_closed_period_needs_no_date_fields(monkeypatch: pytest.MonkeyPatch, query: str) -> None:
    response = _client(monkeypatch, _service()).get(
        f"/ui/analytics/period-fields{query}", headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    assert 'name="start_date"' not in response.text


# ---------------------------------------------------------------------------
# /ui/analytics/download — the report as a file
# ---------------------------------------------------------------------------


def test_the_download_answers_the_reports_markdown_as_a_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _client(monkeypatch, _service()).get(
        f"{DOWNLOAD}?analytics_domain=tasks&period=week_current"
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="tasks-report-2026-10-26-to-2026-11-01.md"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.content == REPORT.markdown_content.encode("utf-8")
    assert "—" in response.text


def test_the_files_name_is_the_reports_domain_and_days_and_names_no_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.generate_report = AsyncMock(
        return_value=Result.ok(
            replace(
                REPORT,
                analytics_domain=AnalyticsDomain.PRINCIPLES,
                period_start=date(2026, 12, 31),
                period_end=date(2027, 1, 2),
            )
        )
    )
    response = _client(monkeypatch, service).get(
        f"{DOWNLOAD}?analytics_domain=principles&period=custom"
        "&start_date=2026-12-31&end_date=2027-01-02"
    )

    disposition = response.headers["content-disposition"]
    assert disposition == 'attachment; filename="principles-report-2026-12-31-to-2027-01-02.md"'
    assert REPORT.user_uid not in disposition
    assert REPORT.uid not in disposition


def test_the_cards_link_downloads_the_report_on_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    """The link names the report's own domain and days, whatever period was picked."""
    service = _service()
    client = _client(monkeypatch, service)
    card = client.get(f"{VIEW}?analytics_domain=tasks&period=week_last").text

    link = re.search(r'<a href="([^"]*)"[^>]*>Download \.md</a>', card)
    assert link is not None, card
    href = unescape(link.group(1))
    assert href == (
        f"{DOWNLOAD}?analytics_domain=tasks&period=custom&start_date=2026-10-26&end_date=2026-11-01"
    )
    _assert_no_generate_report(service)

    response = client.get(href)

    assert response.status_code == 200
    assert response.content == REPORT.markdown_content.encode("utf-8")
    service.generate_report.assert_awaited_once_with(
        "user_learner", AnalyticsDomain.TASKS, REPORT.period_start, REPORT.period_end
    )


def test_the_card_keeps_its_markdown_toggle_beside_the_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card = _client(monkeypatch, _service()).get(f"{VIEW}?analytics_domain=tasks").text

    row = re.search(r'<div class="flex flex-wrap items-center gap-2">(.*?)</div>', card, re.DOTALL)
    assert row is not None, card
    assert re.findall(r">([^<>]+)</(?:button|a)>", row.group(1)) == [
        "View as Markdown",
        "Download .md",
    ]


@TYPED_RANGES
def test_a_range_that_does_not_read_is_a_bare_400_at_the_download(
    monkeypatch: pytest.MonkeyPatch, dates: str, message: str
) -> None:
    service = _service()
    response = _client(monkeypatch, service).get(
        f"{DOWNLOAD}?analytics_domain=goals&period=custom{dates}"
    )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert "content-disposition" not in response.headers
    assert response.text == message
    _assert_no_report(service)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (Errors.database("calculate_task_metrics", "read failed"), 503),
        (Errors.system("generate_report", "read failed"), 500),
    ],
)
def test_a_failed_report_downloads_no_file(
    monkeypatch: pytest.MonkeyPatch, error: ErrorContext, status: int
) -> None:
    service = _service()
    service.generate_weekly_report = AsyncMock(return_value=Result.fail(error))
    response = _client(monkeypatch, service).get(
        f"{DOWNLOAD}?analytics_domain=tasks&period=week_current"
    )

    assert response.status_code == status
    assert response.headers["content-type"].startswith("text/plain")
    assert "content-disposition" not in response.headers
    assert response.text == "Report unavailable"  # no developer text
