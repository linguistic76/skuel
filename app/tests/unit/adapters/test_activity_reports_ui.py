"""Activity report producers: generate now, annotate, download as Markdown.

Handlers are invoked directly on request stubs, as the other route suites do;
the two POST routes read url-encoded form bodies, and CSRF is a real
cookie+header pair (``tests/fixtures/csrf``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import time_machine
from fastcore.xml import to_xml
from fasthtml.common import FtResponse, Redirect
from starlette.datastructures import FormData
from starlette.responses import Response

from adapters.inbound.activity_reports_ui import (
    REPORTS_PAGE,
    create_activity_reports_ui_routes,
)
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from adapters.outbound.activity_report_renderer import (
    activity_report_filename,
    render_activity_report_md,
)
from core.models.enums.pipeline import ReportSource
from core.models.report.activity_report import ActivityReport
from core.utils.result_simplified import Errors, Result
from core.utils.zone_context import current_zone_var
from tests.fixtures.csrf import attach_csrf
from tests.helpers.forced_zone import forced_zone
from tests.helpers.laptop_clock import laptop_wall
from tests.helpers.route_collector import route_collector
from ui.patterns.generate_report import REPORT_PERIOD_TARGET


def _make_request(
    *,
    user_uid: str = "user_reports",
    form_data: dict | None = None,
    query_params: dict | None = None,
    method: str = "POST",
):
    request = SimpleNamespace()
    request.session = {"user_uid": user_uid}
    request.url = SimpleNamespace(path="/test")
    request.method = method
    request.cookies = {}
    request.headers = {}
    request.query_params = query_params or {}
    request.form = AsyncMock(return_value=form_data if form_data is not None else {})
    return attach_csrf(request)


def _report(**overrides) -> ActivityReport:
    fields = {
        "uid": "activity_report_abc123",
        "title": "Activity Report — Sep 1 - Sep 8, 2026",
        "user_uid": "user_reports",
        "subject_uid": "user_reports",
        "processor_type": ReportSource.AUTOMATIC,
        "time_period": "7d",
        "period_start": laptop_wall(2026, 9, 1),
        "period_end": laptop_wall(2026, 9, 8),
        "depth": "standard",
        "domains_covered": ("tasks", "habits"),
        "processed_content": "# Progress Report\n\n- **Completed:** 3 / 5",
        "created_at": laptop_wall(2026, 9, 8, 7, 30),
    }
    fields.update(overrides)
    return ActivityReport(**fields)


def _body(response) -> str:
    if isinstance(response, FtResponse):
        return to_xml(response.content)
    if isinstance(response, Response):
        return bytes(response.body).decode()
    return to_xml(response)


@pytest.fixture
def review_queue():
    queue = AsyncMock()
    queue.get_pending_request = AsyncMock(return_value=Result.ok(None))
    return queue


@pytest.fixture
def registry_orchestrator_generator(review_queue):
    rt, registry = route_collector()
    orchestrator = AsyncMock()
    generator = AsyncMock()
    create_activity_reports_ui_routes(
        rt, orchestrator=orchestrator, progress_generator=generator, review_queue=review_queue
    )
    return registry, orchestrator, generator


# ============================================================================
# Registration
# ============================================================================


def test_producer_routes_are_registered(registry_orchestrator_generator) -> None:
    registry, _, _ = registry_orchestrator_generator
    for key in [
        ("/api/reports/progress/generate", "POST"),
        ("/api/activity-reports/annotate", "POST"),
        ("/activity-reports/md", "GET"),
    ]:
        assert key in registry, key


# ============================================================================
# Generate now
# ============================================================================


class TestGenerate:
    @pytest.mark.asyncio
    async def test_generates_for_the_session_user_and_links_the_report(
        self, registry_orchestrator_generator
    ) -> None:
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(return_value=Result.ok(_report()))
        handler = registry["/api/reports/progress/generate", "POST"]

        response = await handler(
            _make_request(form_data={"time_period": "30d", "depth": "summary"})
        )

        assert response.status_code == 200
        generator.generate.assert_awaited_once_with(
            user_uid="user_reports",
            time_period="30d",
            domains=None,
            depth="summary",
            include_insights=True,
        )
        html = _body(response)
        assert "/activity-reports/detail?uid=activity_report_abc123" in html
        # The recent-reports list is refreshed out of band.
        assert 'id="progress-list"' in html and "hx-swap-oob" in html

    @pytest.mark.asyncio
    async def test_cooldown_refusal_renders_inline(self, registry_orchestrator_generator) -> None:
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(
            return_value=Result.fail(
                Errors.business("cooldown", "A report was generated 12 minutes ago")
            )
        )
        handler = registry["/api/reports/progress/generate", "POST"]

        response = await handler(_make_request(form_data={"time_period": "7d"}))

        assert response.status_code == 200
        assert "12 minutes ago" in _body(response)

    @pytest.mark.asyncio
    async def test_malformed_body_is_400(self, registry_orchestrator_generator) -> None:
        registry, _, generator = registry_orchestrator_generator
        handler = registry["/api/reports/progress/generate", "POST"]

        response = await handler(_make_request(form_data={"time_period": "last-tuesday"}))

        assert response.status_code == 400
        generator.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_csrf_is_refused(self, registry_orchestrator_generator) -> None:
        registry, _, generator = registry_orchestrator_generator
        handler = registry["/api/reports/progress/generate", "POST"]
        request = _make_request(form_data={"time_period": "7d"})
        request.headers = {}

        response = await handler(request)

        assert response.status_code == 403
        generator.generate.assert_not_awaited()


# ============================================================================
# Annotate
# ============================================================================


class TestAnnotate:
    @pytest.mark.asyncio
    async def test_saves_through_the_owner_scoped_delegation(
        self, registry_orchestrator_generator
    ) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.annotate_activity_report = AsyncMock(
            return_value=Result.ok({"uid": "r1", "annotation_mode": "additive"})
        )
        handler = registry["/api/activity-reports/annotate", "POST"]

        response = await handler(
            _make_request(
                form_data={
                    "uid": "r1",
                    "annotation_mode": "additive",
                    "annotation_text": "Good week.",
                }
            )
        )

        assert response.status_code == 200
        assert "Saved" in _body(response)
        orchestrator.annotate_activity_report.assert_awaited_once_with(
            "r1",
            "user_reports",
            "additive",
            user_annotation="Good week.",
            user_revision=None,
        )

    @pytest.mark.asyncio
    async def test_mode_without_text_renders_inline(self, registry_orchestrator_generator) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.annotate_activity_report = AsyncMock(
            return_value=Result.fail(
                Errors.validation("user_annotation required for additive mode")
            )
        )
        handler = registry["/api/activity-reports/annotate", "POST"]

        response = await handler(
            _make_request(form_data={"uid": "r1", "annotation_mode": "additive"})
        )

        assert response.status_code == 200
        assert "user_annotation required" in _body(response)

    @pytest.mark.asyncio
    async def test_foreign_report_is_not_found(self, registry_orchestrator_generator) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.annotate_activity_report = AsyncMock(
            return_value=Result.fail(Errors.not_found("ActivityReport", "r9"))
        )
        handler = registry["/api/activity-reports/annotate", "POST"]

        response = await handler(
            _make_request(
                form_data={"uid": "r9", "annotation_mode": "revision", "annotation_text": "x"}
            )
        )

        assert response.status_code == 404


# ============================================================================
# Download as Markdown
# ============================================================================


class TestDownload:
    @pytest.mark.asyncio
    async def test_owned_report_downloads_as_markdown(
        self, registry_orchestrator_generator
    ) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.get_activity_report = AsyncMock(return_value=Result.ok(_report()))
        handler = registry["/activity-reports/md", "GET"]

        response = await handler(
            _make_request(method="GET", query_params={"uid": "activity_report_abc123"})
        )

        assert response.status_code == 200
        assert response.media_type == "text/markdown; charset=utf-8"
        assert response.headers["content-disposition"] == (
            'attachment; filename="activity-report-7d-2026-09-08.md"'
        )
        assert "# Activity Report" in response.body.decode()
        orchestrator.get_activity_report.assert_awaited_once_with(
            "activity_report_abc123", "user_reports"
        )

    @pytest.mark.asyncio
    async def test_foreign_report_is_404_and_never_rendered(
        self, registry_orchestrator_generator, monkeypatch
    ) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.get_activity_report = AsyncMock(
            return_value=Result.fail(Errors.not_found("nope"))
        )
        rendered: list[object] = []

        def _record_render(report: object) -> str:
            rendered.append(report)
            return ""

        monkeypatch.setattr(
            "adapters.inbound.activity_reports_ui.render_activity_report_md", _record_render
        )
        handler = registry["/activity-reports/md", "GET"]

        response = await handler(_make_request(method="GET", query_params={"uid": "r9"}))

        assert response.status_code == 404
        assert response.media_type == "text/plain"
        assert rendered == []

    @pytest.mark.asyncio
    async def test_missing_uid_is_404(self, registry_orchestrator_generator) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        handler = registry["/activity-reports/md", "GET"]

        response = await handler(_make_request(method="GET", query_params={}))

        assert response.status_code == 404
        orchestrator.get_activity_report.assert_not_awaited()


# ============================================================================
# Renderer
# ============================================================================


class TestRenderer:
    # The frontmatter dates each instant on the reader's clock; ``_report``'s
    # stamps are moments on the laptop's wall clock, so the laptop's zone reads them.
    @pytest.mark.usefixtures("laptop_zone")
    def test_frontmatter_title_and_content(self) -> None:
        md = render_activity_report_md(_report())

        assert md.startswith("---\nuid: activity_report_abc123\n")
        assert "period: 7d" in md
        assert "period_start: 2026-09-01" in md
        assert "domains: tasks, habits" in md
        assert "processor: automatic" in md
        assert "# Activity Report — Sep 1 - Sep 8, 2026" in md
        assert "- **Completed:** 3 / 5" in md

    def test_additive_annotation_follows_the_content(self) -> None:
        md = render_activity_report_md(
            _report(annotation_mode="additive", user_annotation="Slept badly on Tuesday.")
        )

        assert "## Your notes\n\nSlept badly on Tuesday." in md
        assert "- **Completed:** 3 / 5" in md

    def test_revision_replaces_the_content(self) -> None:
        md = render_activity_report_md(
            _report(annotation_mode="revision", user_revision="My own account of the week.")
        )

        assert "My own account of the week." in md
        assert "- **Completed:** 3 / 5" not in md

    def test_recommendations_are_listed(self) -> None:
        md = render_activity_report_md(
            _report(
                metadata={
                    "intelligence": {
                        "recommendations": [
                            {"domain": "habits", "severity": "warning", "text": "Fewer habits."},
                            {"text": "Keep going."},
                            "not-a-dict",
                        ]
                    }
                }
            )
        )

        assert "## Recommendations" in md
        assert "- Fewer habits. _(habits · warning)_" in md
        assert "- Keep going." in md

    def test_filename_is_slug_safe(self) -> None:
        assert activity_report_filename(_report()) == "activity-report-7d-2026-09-08.md"
        assert activity_report_filename(_report(time_period=None, created_at=None)) == (
            "activity-report.md"
        )


class TestAnnotateModes:
    @pytest.mark.asyncio
    async def test_revision_mode_routes_the_text_to_user_revision(
        self, registry_orchestrator_generator
    ) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.annotate_activity_report = AsyncMock(
            return_value=Result.ok({"uid": "r1", "annotation_mode": "revision"})
        )
        handler = registry["/api/activity-reports/annotate", "POST"]

        await handler(
            _make_request(
                form_data={"uid": "r1", "annotation_mode": "revision", "annotation_text": "Mine."}
            )
        )

        orchestrator.annotate_activity_report.assert_awaited_once_with(
            "r1", "user_reports", "revision", user_annotation=None, user_revision="Mine."
        )

    @pytest.mark.asyncio
    async def test_unknown_mode_is_400(self, registry_orchestrator_generator) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        handler = registry["/api/activity-reports/annotate", "POST"]

        response = await handler(
            _make_request(
                form_data={"uid": "r1", "annotation_mode": "sideways", "annotation_text": "x"}
            )
        )

        assert response.status_code == 400
        orchestrator.annotate_activity_report.assert_not_awaited()


class TestDownloadFailures:
    @pytest.mark.asyncio
    async def test_read_failure_is_unavailable_not_absent(
        self, registry_orchestrator_generator
    ) -> None:
        registry, orchestrator, _ = registry_orchestrator_generator
        orchestrator.get_activity_report = AsyncMock(
            return_value=Result.fail(Errors.database("get_activity_report", "graph unreachable"))
        )
        handler = registry["/activity-reports/md", "GET"]

        response = await handler(_make_request(method="GET", query_params={"uid": "r1"}))

        assert response.status_code == 503


# ============================================================================
# POST /activity-reports/for — the detail page's "Regenerate" mints one period
# ============================================================================


@pytest.fixture
def prompt_pages(monkeypatch: pytest.MonkeyPatch):
    """Render the sidebar shell as a dict so the prompt's content is inspectable."""

    def fake_base_page(**kwargs):
        return {"__base_page__": True, **kwargs}

    import ui.patterns.sidebar as sidebar_module

    monkeypatch.setattr(sidebar_module, "BasePage", fake_base_page)


def _content_html(page) -> str:
    assert page["__base_page__"] is True
    return to_xml(page["content"])


class TestSubmitActivityReportShell:
    @pytest.mark.asyncio
    async def test_the_request_form_renders_under_the_tasks_plus_sidebar(
        self, registry_orchestrator_generator, prompt_pages
    ):
        registry, _, _ = registry_orchestrator_generator
        handler = registry["/submit-activity-report", "GET"]

        page = await handler(_make_request(method="GET"))

        html = _content_html(page)
        assert 'aria-label="Tasks+ sidebar"' in html
        assert 'aria-label="GradeBook sidebar"' not in html
        assert page["title"] == "Request Activity Report"
        # Both asks, told apart: the machine report now, a person's review later.
        assert "Generate now" in html
        assert "Ask for a review" in html
        assert 'hx-post="/api/activity-reviews/request"' in html

    @pytest.mark.asyncio
    async def test_a_pending_request_is_shown_and_offers_no_second_ask(
        self, registry_orchestrator_generator, review_queue, prompt_pages
    ):
        review_queue.get_pending_request = AsyncMock(return_value=Result.ok(PENDING_REQUEST))
        registry, _, _ = registry_orchestrator_generator

        page = await registry["/submit-activity-report", "GET"](_make_request(method="GET"))

        html = _content_html(page)
        assert "it&#x27;s waiting" in html or "it's waiting" in html
        assert "for the last 30 days" in html
        assert "Look at my habits" in html
        assert "Ask for a review" not in html
        review_queue.get_pending_request.assert_awaited_once_with("user_reports")

    @pytest.mark.asyncio
    async def test_a_failed_pending_read_says_so_above_the_form(
        self, registry_orchestrator_generator, review_queue, prompt_pages
    ):
        review_queue.get_pending_request = AsyncMock(
            return_value=Result.fail(Errors.database("get_pending_request", "lost"))
        )
        registry, _, _ = registry_orchestrator_generator

        page = await registry["/submit-activity-report", "GET"](_make_request(method="GET"))

        html = _content_html(page)
        assert "Could not check for a request you already made" in html
        assert "Ask for a review" in html


PENDING_REQUEST = {
    "uid": "rr_0123456789abcdef",
    "status": "pending",
    "user_uid": "user_reports",
    "time_period": "30d",
    "domains": ["habits"],
    "message": "Look at my habits",
    "created_at": "2026-11-08T10:00:00Z",
    "created": True,
}

REVIEW_DOOR = ("/api/activity-reviews/request", "POST")


def _review_post(pairs: list[tuple[str, str]], *, htmx: bool = True):
    """The review card's post: url-encoded, repeated ``domains``, HTMX unless told not."""
    request = _make_request()
    request.headers["content-type"] = "application/x-www-form-urlencoded"
    if htmx:
        request.headers["HX-Request"] = "true"
    request.form = AsyncMock(return_value=FormData(pairs))
    return request


class TestActivityReviewRequestDoor:
    @pytest.mark.asyncio
    async def test_a_new_request_is_201_and_reaches_the_queue_with_its_choices(
        self, registry_orchestrator_generator, review_queue
    ):
        review_queue.request_review = AsyncMock(return_value=Result.ok(PENDING_REQUEST))
        registry, _, _ = registry_orchestrator_generator

        response = await registry[REVIEW_DOOR](
            _review_post(
                [
                    ("time_period", "30d"),
                    ("domains", "habits"),
                    ("domains", "tasks"),
                    ("message", "Look at my habits"),
                ]
            )
        )

        assert response.status_code == 201
        assert "it&#x27;s waiting" in _body(response) or "it's waiting" in _body(response)
        review_queue.request_review.assert_awaited_once_with(
            "user_reports",
            time_period="30d",
            domains=["habits", "tasks"],
            message="Look at my habits",
        )

    @pytest.mark.asyncio
    async def test_asking_again_while_pending_is_200_and_answers_the_open_one(
        self, registry_orchestrator_generator, review_queue
    ):
        review_queue.request_review = AsyncMock(
            return_value=Result.ok({**PENDING_REQUEST, "created": False})
        )
        registry, _, _ = registry_orchestrator_generator

        response = await registry[REVIEW_DOOR](_review_post([("time_period", "7d")], htmx=False))

        assert response.status_code == 200
        assert '"uid":"rr_0123456789abcdef"' in _body(response).replace(" ", "")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "pairs",
        [
            [("time_period", "45d")],
            [("time_period", "7d"), ("domains", "knowledge")],
            [("time_period", "7d"), ("message", "x" * 1001)],
        ],
        ids=["period outside the vocabulary", "domain outside the six", "message too long"],
    )
    async def test_a_body_outside_the_vocabulary_is_a_rendered_400(
        self, registry_orchestrator_generator, review_queue, pairs
    ):
        review_queue.request_review = AsyncMock()
        registry, _, _ = registry_orchestrator_generator

        response = await registry[REVIEW_DOOR](_review_post(pairs))

        assert response.status_code == 400
        assert response.headers == {"X-SKUEL-Refusal": "rendered"}
        assert "Choose a period from the list" in _body(response)
        review_queue.request_review.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failed_write_answers_its_own_status(
        self, registry_orchestrator_generator, review_queue
    ):
        review_queue.request_review = AsyncMock(
            return_value=Result.fail(Errors.database("create_review_request", "lost"))
        )
        registry, _, _ = registry_orchestrator_generator

        response = await registry[REVIEW_DOOR](_review_post([("time_period", "7d")]))

        assert response.status_code == 503
        assert "could not be sent" in _body(response)


def _period_post(token: str, *, htmx: bool = True):
    """The period form as htmx sends it (``htmx=False``: a browser with scripting off)."""
    request = _make_request(form_data={"time_period": token})
    if htmx:
        request.headers["HX-Request"] = "true"
    return request


def _refusal_html(response: FtResponse, status: int) -> str:
    """The fragment a refusal answers htmx with, at the refusal's status."""
    assert isinstance(response, FtResponse)
    assert response.status_code == status
    assert response.headers == {REFUSAL_HEADER: REFUSAL_RENDERED}
    return to_xml(response.content)


class TestForPeriodGenerate:
    """``POST /activity-reports/for`` answers no page: a redirect, or the prompt for the swap."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("htmx", [True, False], ids=["htmx", "no-htmx"])
    async def test_generates_the_period_and_lands_on_the_report(
        self, registry_orchestrator_generator, htmx: bool
    ):
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(
            return_value=Result.ok(_report(uid="ar_new", time_period="2026-01"))
        )
        handler = registry["/activity-reports/for", "POST"]

        response = await handler(_period_post("2026-01", htmx=htmx))

        # FastHTML's Redirect: the HX-Redirect header to htmx, a 303 to any other sender.
        assert isinstance(response, Redirect)
        assert response.loc == "/activity-reports/detail?uid=ar_new"
        generator.generate.assert_awaited_once_with(user_uid="user_reports", time_period="2026-01")

    @pytest.mark.asyncio
    async def test_cooldown_refusal_answers_the_prompt_with_the_reason(
        self, registry_orchestrator_generator
    ):
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(
            return_value=Result.fail(Errors.business("report_cooldown", "Wait an hour."))
        )
        handler = registry["/activity-reports/for", "POST"]

        response = await handler(_period_post("2026-01"))

        html = _refusal_html(response, 422)
        assert "Wait an hour." in html
        # The block the swap replaces, and the offer to try again: the same
        # CSRF-protected POST, sent by htmx, carrying the token.
        assert 'data-report-period="2026-01"' in html
        assert "Generate a report for January 2026" in html
        assert 'action="/activity-reports/for"' in html and 'method="post"' in html
        assert 'hx-post="/activity-reports/for"' in html
        assert f'hx-target="{REPORT_PERIOD_TARGET}"' in html
        assert 'name="time_period" value="2026-01"' in html
        assert 'name="csrf_token"' in html

    @pytest.mark.asyncio
    async def test_a_generation_that_failed_answers_the_prompt_and_not_its_detail(
        self, registry_orchestrator_generator
    ):
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(
            return_value=Result.fail(Errors.database("generate", "connection reset"))
        )
        handler = registry["/activity-reports/for", "POST"]

        response = await handler(_period_post("2026-01"))

        html = _refusal_html(response, 503)
        assert "Could not generate the report. Please try again." in html
        assert "connection reset" not in html
        assert 'hx-post="/activity-reports/for"' in html

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("token", "outcome"),
        [
            ("2026-01", Result.fail(Errors.business("report_cooldown", "Wait an hour."))),
            ("2026-01", Result.fail(Errors.database("generate", "connection reset"))),
            ("someday", None),
        ],
        ids=["cooldown", "failed", "unknown-token"],
    )
    async def test_a_refusal_sent_without_htmx_goes_to_the_reports_page(
        self, registry_orchestrator_generator, token: str, outcome: object
    ):
        """A POST the browser sent itself is answered with no page it could keep."""
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(return_value=outcome)
        handler = registry["/activity-reports/for", "POST"]

        response = await handler(_period_post(token, htmx=False))

        assert isinstance(response, Redirect)
        assert response.loc == REPORTS_PAGE

    @pytest.mark.asyncio
    async def test_the_prompt_reads_the_utc_clock_not_the_process_clock(
        self, registry_orchestrator_generator
    ):
        """Week 37 of 2026 ends at 07:00Z on Monday 14 September for a Vancouver
        user. At 10:00Z it has closed, while a Vancouver process's naive clock
        still reads 03:00 that Monday — a naive ``now()`` would call it open."""
        registry, _, generator = registry_orchestrator_generator
        generator.generate = AsyncMock(
            return_value=Result.fail(Errors.business("report_cooldown", "Wait an hour."))
        )
        handler = registry["/activity-reports/for", "POST"]
        after_the_week = datetime(2026, 9, 14, 10, 0, tzinfo=UTC).timestamp()
        token = current_zone_var.set(ZoneInfo("America/Vancouver"))
        try:
            with forced_zone("America/Vancouver"), time_machine.travel(after_the_week, tick=False):
                response = await handler(_period_post("2026-W37"))
        finally:
            current_zone_var.reset(token)

        assert "week 37 of 2026 has closed" in _refusal_html(response, 422)

    @pytest.mark.asyncio
    async def test_unknown_token_is_400_before_any_generation(
        self, registry_orchestrator_generator
    ):
        registry, _, generator = registry_orchestrator_generator
        handler = registry["/activity-reports/for", "POST"]

        response = await handler(_period_post("someday"))

        html = _refusal_html(response, 400)
        assert "Unknown report period" in html
        assert "someday" not in html
        generator.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_csrf_is_refused(self, registry_orchestrator_generator):
        registry, _, generator = registry_orchestrator_generator
        handler = registry["/activity-reports/for", "POST"]
        request = SimpleNamespace(
            session={"user_uid": "user_reports"},
            url=SimpleNamespace(path="/activity-reports/for"),
            method="POST",
            cookies={},
            headers={},
            query_params={},
            form=AsyncMock(return_value={"time_period": "2026-01"}),
        )

        response = await handler(request)

        assert response.status_code == 403
        generator.generate.assert_not_awaited()
