"""
Analytics Dashboard UI Routes
==============================

UI routes for statistical domain analytics. All HTML construction
delegated to ui/analytics/.

Both pages belong to the Insights section (``active_page="insights"``): Insights
links them, and the navbar's Insights icon stays lit on them.

Uses StatCard/StatsGrid from ui/patterns/stats_grid.py for all metric displays.
"""

from datetime import date, timedelta
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from core.models.analytics import AnalyticsSummary
    from core.models.type_hints import UserUID
    from core.services.analytics_service import AnalyticsService

from fasthtml.common import FT
from starlette.responses import Response

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import status_for_error, ui_boundary_handler
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.route_factories import (
    parse_date_param_strict,
    parse_enum_param_strict,
    refuse_malformed,
)
from core.config.settings import get_settings
from core.models.enums import AnalyticsDomain, AnalyticsPeriod
from core.utils.logging import get_logger
from core.utils.result_simplified import ErrorContext, Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from ui.analytics import (
    render_analytics_dashboard,
    render_analytics_result,
    render_period_fields,
    render_weekly_life_summary,
)
from ui.layouts.base_page import BasePage, HtmlDocument
from ui.patterns.error_banner import render_error_banner

logger = get_logger("skuel.routes.analytics.ui")


# ============================================================================
# QUERY READERS
# ============================================================================
#
# The dashboard's domain and period pickers mint their values, so one that does
# not read is a crafted or stale request: a bare 400 (``refuse_malformed``), and
# HTMX leaves the slot as it was. The custom range's dates are the learner's own
# typing, so a range that does not read answers the form's banner instead. The
# download door reads the same query: the result card mints its link, so there a
# domain, a period or a range that does not read is a bare 400.


def _read_period(request: Request) -> Result[AnalyticsPeriod]:
    """The picker's period; missing or blank is this week, the picker's first choice."""
    period = parse_enum_param_strict(request.query_params.get("period"), "period", AnalyticsPeriod)
    if period.is_error:
        return Result.fail(period)
    return Result.ok(period.value or AnalyticsPeriod.WEEK_CURRENT)


def _read_domain(request: Request) -> Result[AnalyticsDomain]:
    """The picker's domain; missing or blank is tasks, the picker's first choice."""
    domain = parse_enum_param_strict(
        request.query_params.get("analytics_domain"), "analytics_domain", AnalyticsDomain
    )
    if domain.is_error:
        return Result.fail(domain)
    return Result.ok(domain.value or AnalyticsDomain.TASKS)


def _read_custom_range(request: Request) -> Result[tuple[date, date]]:
    """The learner's typed range, or the refusal its banner shows.

    A custom range has no default: either date left blank is a refusal, as is a
    date that does not read or a start after the end (one day is a range).
    """
    start = parse_date_param_strict(
        request.query_params.get("start_date"), "start_date", default=None
    )
    end = parse_date_param_strict(request.query_params.get("end_date"), "end_date", default=None)
    if start.is_error or end.is_error:
        return Result.fail(Errors.validation("Enter each date as YYYY-MM-DD."))
    if start.value is None or end.value is None:
        return Result.fail(Errors.validation("A custom range needs both a start and an end date."))
    if start.value > end.value:
        return Result.fail(Errors.validation("The start date must be on or before the end date."))
    return Result.ok((start.value, end.value))


class _Refused(NamedTuple):
    """A request that names no report: one of its own values does not read.

    ``typed`` marks the custom range, the one value a learner types into the form.
    """

    error: ErrorContext
    typed: bool


async def _report_asked_for(
    request: Request, user_uid: UserUID, analytics_service: AnalyticsService
) -> Result[AnalyticsSummary] | _Refused:
    """The report the request's domain, period and range name, computed for this answer.

    The view door and the download door both answer with it, so the two read one
    query and pick the report by one rule. A read: it saves nothing.
    """
    domain = _read_domain(request)
    if domain.is_error:
        return _Refused(domain.expect_error(), typed=False)
    period = _read_period(request)
    if period.is_error:
        return _Refused(period.expect_error(), typed=False)

    analytics_domain = domain.value
    today = today_in(current_zone())

    match period.value:
        case AnalyticsPeriod.WEEK_CURRENT:
            week_start = today - timedelta(days=today.weekday())
            return await analytics_service.generate_weekly_report(
                user_uid, analytics_domain, week_start
            )
        case AnalyticsPeriod.WEEK_LAST:
            last_week_start = today - timedelta(days=today.weekday() + 7)
            return await analytics_service.generate_weekly_report(
                user_uid, analytics_domain, last_week_start
            )
        case AnalyticsPeriod.MONTH_CURRENT:
            return await analytics_service.generate_monthly_report(
                user_uid, analytics_domain, today.year, today.month
            )
        case AnalyticsPeriod.MONTH_LAST:
            last_month_end = today.replace(day=1) - timedelta(days=1)
            return await analytics_service.generate_monthly_report(
                user_uid, analytics_domain, last_month_end.year, last_month_end.month
            )
        case AnalyticsPeriod.YEAR_CURRENT:
            return await analytics_service.generate_yearly_report(
                user_uid, analytics_domain, today.year
            )
        case AnalyticsPeriod.CUSTOM:
            custom_range = _read_custom_range(request)
            if custom_range.is_error:
                return _Refused(custom_range.expect_error(), typed=True)
            start, end = custom_range.value
            return await analytics_service.generate_report(user_uid, analytics_domain, start, end)


def _download_filename(report: AnalyticsSummary) -> str:
    """The file's name: the report's domain and its first and last day, and no user."""
    return (
        f"{report.analytics_domain.value}-report-"
        f"{report.period_start.isoformat()}-to-{report.period_end.isoformat()}.md"
    )


def _weekly_summary_page(request: Request, content: FT) -> HtmlDocument:
    """The weekly life summary's shell, for its result, its refusal and its crash alike."""
    return BasePage(content, title="Weekly Life Summary", request=request, active_page="insights")


# ============================================================================
# ROUTE HANDLERS
# ============================================================================


def create_analytics_ui_routes(rt: RouteDecorator, analytics_service: AnalyticsService) -> None:
    """Register analytics UI routes."""

    @rt("/ui/analytics", methods=["GET"])
    def analytics_dashboard(
        request: Request,
    ) -> HtmlDocument:
        """Analytics dashboard."""
        require_authenticated_user(request)
        return render_analytics_dashboard(request)

    @rt("/ui/analytics/period-fields", methods=["GET"])
    def get_period_fields(request: Request) -> FT | str | Response:
        """The date inputs the picker's period needs (only a custom range has any)."""
        require_authenticated_user(request)
        period = _read_period(request)
        if period.is_error:
            return refuse_malformed(period.expect_error())
        return render_period_fields(period.value)

    @rt("/ui/analytics/view", methods=["GET"])
    @ui_boundary_handler("Error generating analytics")
    async def view_analytics(request: Request) -> FT | Response:
        """The report for the picked domain and period, into the dashboard's result slot.

        A read: the report is computed for this answer and saved nowhere.
        """
        user_uid = require_authenticated_user(request)
        asked = await _report_asked_for(request, user_uid, analytics_service)
        if isinstance(asked, _Refused):
            if asked.typed:
                return render_error_banner(asked.error.display_message)
            return refuse_malformed(asked.error)
        if asked.is_error:
            return render_error_banner(
                "Could not generate your analytics",
                technical_details=asked.expect_error().message,
                show_details=get_settings().application.debug,
            )
        return render_analytics_result(asked.value)

    @rt("/ui/analytics/download", methods=["GET"])
    async def download_analytics(request: Request) -> Response:
        """The report for the query's domain and period, as a Markdown file.

        A read, as the view is: the report is computed for this answer and saved
        nowhere on the server. The result card's link names its report's own
        domain and dates, so the file is that report, read again. A report that
        fails answers an error status, never an empty file.
        """
        user_uid = require_authenticated_user(request)
        asked = await _report_asked_for(request, user_uid, analytics_service)
        if isinstance(asked, _Refused):
            return refuse_malformed(asked.error)
        if asked.is_error:
            error = asked.expect_error()
            logger.error(f"Analytics report download failed: {error.message}")
            return Response(
                "Report unavailable", status_code=status_for_error(error), media_type="text/plain"
            )
        report = asked.value
        return Response(
            content=report.markdown_content,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{_download_filename(report)}"',
                "Cache-Control": "no-store",
            },
        )

    @rt("/ui/analytics/weekly-life-summary", methods=["GET"])
    @ui_boundary_handler("Could not load your weekly life summary", page=_weekly_summary_page)
    async def weekly_life_summary_ui(request: Request) -> HtmlDocument | Response:
        """Weekly life summary page (ALL layers); ``start_date`` picks the week."""
        user_uid = require_authenticated_user(request)
        start_date = parse_date_param_strict(
            request.query_params.get("start_date"), "start_date", default=None
        )
        if start_date.is_error:
            return refuse_malformed(start_date.expect_error())

        if start_date.value:
            result = await analytics_service.generate_weekly_life_summary(
                user_uid, week_start=start_date.value
            )
        else:
            result = await analytics_service.generate_weekly_life_summary(user_uid)

        content = (
            render_error_banner(
                "Could not load your weekly life summary",
                technical_details=result.expect_error().message,
                show_details=get_settings().application.debug,
            )
            if result.is_error
            else render_weekly_life_summary(result.value)
        )
        return _weekly_summary_page(request, content)

    logger.info("Analytics UI routes registered (dashboard, report download, weekly life summary)")


__all__ = ["create_analytics_ui_routes"]
