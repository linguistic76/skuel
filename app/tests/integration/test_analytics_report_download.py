"""
The Analytics report downloads as the report the learner is looking at
======================================================================

``GET /ui/analytics/download`` answers the report for the query's domain and period as
a Markdown file: ``text/markdown``, an attachment named for the report's domain and its
first and last day. It is the same read as ``GET /ui/analytics/view``: computed for the
answer, saved nowhere on the server. The result card's "Download .md" link names its
report's own domain and dates.

One learner with a task, a habit, a goal, a principle and a choice created at the real
create doors. For each of the 36 pairs of domain and period, the view's card, the
download asked with the view's own query and the download the card links to are one
report: the same markdown but for the minute it was made, under one file name. Each test
gives the composed analytics service its own empty report directory, and after its
downloads hands a report to the service's writer itself: the file lands in the directory
the test read.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, timedelta
from html import unescape
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums import AnalyticsDomain, AnalyticsPeriod
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._analytics_reports_rig import (
    card_markdown,
    files,
    period_of,
    the_writer_fills_this_directory,
    without_its_minute,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

    import httpx

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzardl"
USER = seed_user_uid(MARK)
HTMX = {"HX-Request": "true"}
VIEW = "/ui/analytics/view"
DOWNLOAD = "/ui/analytics/download"
VIEWS = [(domain, period) for domain in AnalyticsDomain for period in AnalyticsPeriod]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        client: httpx.AsyncClient,
    ) -> None:
        self.analytics = services.analytics
        self.client = client
        # The custom range each test types: thirty days either side of the day it was made.
        self.typed_start = today_in(current_zone()) - timedelta(days=30)
        self.typed_end = self.typed_start + timedelta(days=60)

    def query(self, domain: AnalyticsDomain, period: AnalyticsPeriod) -> str:
        """The view's query for the pair, with the typed range where the period is custom."""
        query = f"analytics_domain={domain.value}&period={period.value}"
        if period is AnalyticsPeriod.CUSTOM:
            query += f"&start_date={self.typed_start}&end_date={self.typed_end}"
        return query


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    async with signed_in_client(skuel_app, USER, MARK) as client:
        today = today_in(current_zone())
        await create(client, "tasks", f"{MARK} task", due_date=today.isoformat())
        await create(client, "habits", f"{MARK} habit")
        await create(
            client,
            "goals",
            f"{MARK} goal",
            start_date=(today - timedelta(days=10)).isoformat(),
            target_date=today.isoformat(),
        )
        await create(client, "principles", f"{MARK} principle")
        await create(client, "choices", f"{MARK} choice")
        yield Env(skuel_app.state.services, client)


@pytest.fixture
def reports(env: Env, tmp_path: Path) -> Iterator[Path]:
    """The composed analytics service's report directory for one test: new and empty."""
    with pytest.MonkeyPatch.context() as service:
        service.setattr(env.analytics, "report_dir", tmp_path)
        assert files(env.analytics, tmp_path) == []
        yield tmp_path


async def _downloaded(env: Env, path: str) -> tuple[str, str]:
    """One download: the file's name and its text."""
    response = await env.client.get(path)
    assert response.status_code == 200, (path, response.text[:300])
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    named = re.fullmatch(
        r'attachment; filename="([a-z]+-report-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.md)"',
        response.headers["content-disposition"],
    )
    assert named is not None, response.headers["content-disposition"]
    assert response.content.decode("utf-8") == response.text
    return named.group(1), response.text


async def _card(env: Env, query: str) -> str:
    card = await env.client.get(f"{VIEW}?{query}", headers=HTMX)
    assert card.status_code == 200, card.text[:300]
    return card.text


def _link(card: str) -> str:
    link = re.search(r'<a href="([^"]*)"[^>]*>Download \.md</a>', card)
    assert link is not None, card[:300]
    return unescape(link.group(1))


def _is_the_period(period: AnalyticsPeriod, start: date, end: date, asked_on: date) -> bool:
    """Whether the days are the period picked on ``asked_on``: the week from its Monday,
    the whole month, the whole year, or the one before it."""
    if period in (AnalyticsPeriod.WEEK_CURRENT, AnalyticsPeriod.WEEK_LAST):
        whole = start.weekday() == 0 and end == start + timedelta(days=6)
        holds = asked_on if period is AnalyticsPeriod.WEEK_CURRENT else asked_on - timedelta(7)
    elif period in (AnalyticsPeriod.MONTH_CURRENT, AnalyticsPeriod.MONTH_LAST):
        whole = (start.day, end.day) == (1, monthrange(end.year, end.month)[1])
        holds = asked_on
        if period is AnalyticsPeriod.MONTH_LAST:
            holds = asked_on.replace(day=1) - timedelta(days=1)
    else:
        whole = (start, end) == (date(start.year, 1, 1), date(start.year, 12, 31))
        holds = asked_on
    return whole and start <= holds <= end


async def test_each_download_is_the_report_its_view_shows_and_writes_no_file(
    env: Env, reports: Path
) -> None:
    assert len(VIEWS) == 36

    for domain, period in VIEWS:
        query = env.query(domain, period)
        asked_on = today_in(current_zone())
        card = await _card(env, query)
        shown = card_markdown(card)
        start, end = period_of(shown)
        if period is AnalyticsPeriod.CUSTOM:
            assert (start, end) == (env.typed_start, env.typed_end)
        else:
            # The day can turn between the two reads of it; the period is right for either.
            assert _is_the_period(period, start, end, asked_on) or _is_the_period(
                period, start, end, today_in(current_zone())
            ), (domain, period, start, end)
        assert shown.startswith(f"# {domain.get_label()} Report - ")
        name = f"{domain.value}-report-{start}-to-{end}.md"

        asked_as_viewed = await _downloaded(env, f"{DOWNLOAD}?{query}")
        linked = _link(card)
        assert linked == (
            f"{DOWNLOAD}?analytics_domain={domain.value}&period=custom"
            f"&start_date={start}&end_date={end}"
        )
        from_the_card = await _downloaded(env, linked)

        for file_name, text in (asked_as_viewed, from_the_card):
            assert file_name == name
            assert without_its_minute(text) == without_its_minute(shown), (domain, period)

    assert files(env.analytics, reports) == []
    await the_writer_fills_this_directory(env.analytics, USER, reports)


async def test_the_file_counts_what_the_learner_owns_and_names_no_user(
    env: Env, reports: Path
) -> None:
    query = env.query(AnalyticsDomain.TASKS, AnalyticsPeriod.CUSTOM)
    response = await env.client.get(f"{DOWNLOAD}?{query}")
    name, text = await _downloaded(env, f"{DOWNLOAD}?{query}")

    assert name == f"tasks-report-{env.typed_start}-to-{env.typed_end}.md"
    assert "- **Total Count**: 1" in text
    assert text.endswith("*Generated by SKUEL Analytics Service*")
    for header in response.headers.values():
        assert USER not in header
        assert MARK not in header
    assert files(env.analytics, reports) == []


@pytest.mark.parametrize(
    ("query", "refusal"),
    [
        ("analytics_domain=finance&period=week_current", "analytics_domain must be one of: "),
        ("analytics_domain=tasks&period=fortnight", "period must be one of: "),
        ("analytics_domain=tasks&period=custom", "A custom range needs both"),
        (
            "analytics_domain=tasks&period=custom&start_date=2026-10-30&end_date=2026-10-01",
            "The start date must be on or before the end date.",
        ),
        (
            "analytics_domain=tasks&period=custom&start_date=10/01/2026&end_date=2026-10-30",
            "Enter each date as YYYY-MM-DD.",
        ),
    ],
)
async def test_a_value_that_does_not_read_is_a_400_and_no_file(
    env: Env, reports: Path, query: str, refusal: str
) -> None:
    response = await env.client.get(f"{DOWNLOAD}?{query}")

    assert response.status_code == 400, response.text[:300]
    assert response.headers["content-type"].startswith("text/plain")
    assert "content-disposition" not in response.headers
    assert response.text.startswith(refusal)
    assert files(env.analytics, reports) == []


async def test_a_report_that_fails_answers_an_error_and_no_file(
    env: Env, reports: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unreadable(*_: object) -> Result[dict[str, Any]]:  # boundary: a metrics dict
        return Result.fail(Errors.database("calculate_task_metrics", "the read failed"))

    query = env.query(AnalyticsDomain.TASKS, AnalyticsPeriod.WEEK_CURRENT)
    assert (await env.client.get(f"{DOWNLOAD}?{query}")).status_code == 200
    monkeypatch.setattr(env.analytics.metrics, "calculate_task_metrics", unreadable)

    response = await env.client.get(f"{DOWNLOAD}?{query}")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/plain")
    assert "content-disposition" not in response.headers
    assert response.text == "Report unavailable"
    assert files(env.analytics, reports) == []


async def test_the_door_answers_get_alone(env: Env) -> None:
    query = env.query(AnalyticsDomain.TASKS, AnalyticsPeriod.WEEK_CURRENT)

    assert (await env.client.post(f"{DOWNLOAD}?{query}")).status_code == 405


async def test_a_signed_out_request_downloads_nothing(env: Env) -> None:
    query = env.query(AnalyticsDomain.TASKS, AnalyticsPeriod.WEEK_CURRENT)
    session = dict(env.client.cookies)
    env.client.cookies.clear()
    try:
        response = await env.client.get(f"{DOWNLOAD}?{query}")
    finally:
        env.client.cookies.update(session)

    assert response.status_code == 401, response.text[:300]
    assert "content-disposition" not in response.headers
    assert "Total Count" not in response.text
    # Signed in again, the same address is the file.
    await _downloaded(env, f"{DOWNLOAD}?{query}")
