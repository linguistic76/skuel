"""
LifePath UI Routes
==================

UI routes for LifePath domain. All HTML construction delegated to ui/lifepath/.

UI Routes:
- GET /lifepath - Main dashboard
- GET /lifepath/content - HTMX fragment: dashboard body
- GET /lifepath/vision - Vision capture page
- POST /lifepath/vision - Capture the vision, then its recommendations (sent by htmx)
- GET /lifepath/vision/recommendations - LPs recommended from the saved vision
- POST /lifepath/designate - Designate an LP as life path (sent by htmx)
- GET /lifepath/alignment - Alignment dashboard
- GET /lifepath/alignment/content - HTMX fragment: alignment dashboard body
- GET /api/lifepath/alignment/chart - Chart.js radar config (5 dimensions)
"""

import asyncio
from typing import TYPE_CHECKING

from fasthtml.common import FT, Div, FtResponse, Redirect
from starlette.responses import HTMLResponse, RedirectResponse

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.form_helpers import safe_form_string
from adapters.inbound.route_factories.route_helpers import refuse_unavailable
from core.config.settings import get_settings
from core.ports.query_types import AlignmentDimensions, ChartJsConfig
from core.utils.logging import get_logger
from core.utils.palette import ChartColor, SemanticColor, rgba
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, Result
from ui.layouts.base_page import HtmlDocument
from ui.lifepath import (
    lifepath_sidebar_page,
    render_alignment_dashboard,
    render_dashboard_content,
    render_designation_refused,
    render_lived_cards,
    render_path_matches,
    render_recommendations_page,
    render_vision_form,
    vision_form,
)
from ui.patterns.error_banner import render_error_banner
from ui.patterns.loading import content_loading_placeholder

if TYPE_CHECKING:
    from core.ports.service_protocols import LifePathOperations
    from core.services.analytics_service import AnalyticsService

logger = get_logger("skuel.routes.lifepath.ui")


def _read_failed_banner(message: str, error: ErrorContext) -> FT:
    """A failed read's banner: a plain sentence, its detail only in debug."""
    return render_error_banner(
        message, technical_details=error.message, show_details=get_settings().application.debug
    )


def _refusal_banner(error: ErrorContext, retry_message: str) -> FT:
    """The banner a refused Life Path form shows: a validation refusal's own
    reason, anything else a plain retry message (its detail only in debug)."""
    if error.category == ErrorCategory.VALIDATION:
        return render_error_banner(error.display_message)
    return _read_failed_banner(retry_message, error)


# ============================================================================
# ROUTE HANDLERS
# ============================================================================


def create_lifepath_ui_routes(
    rt: RouteDecorator,
    lifepath_service: LifePathOperations,
    analytics_service: AnalyticsService,
) -> None:
    """Create LifePath UI routes.

    ``analytics_service`` supplies the alignment page's step-level half: the
    learner's personal substance over every step of the designated path.
    """

    @rt("/lifepath")
    def lifepath_dashboard(request: Request) -> HtmlDocument:
        """Main life path dashboard — shell only, content loads via HTMX."""
        require_authenticated_user(request)
        content = content_loading_placeholder("/lifepath/content", "lifepath-dashboard-content")
        return lifepath_sidebar_page("dashboard", content, request)

    @rt("/lifepath/content")
    async def lifepath_dashboard_content(request: Request) -> FT:
        """HTMX fragment: lifepath dashboard body."""
        user_uid = require_authenticated_user(request)
        status_result = await lifepath_service.get_full_status(user_uid)
        if status_result.is_error:
            return Div(
                _read_failed_banner("Could not load your Life Path", status_result.expect_error()),
                id="lifepath-dashboard-content",
            )
        return Div(
            render_dashboard_content(status_result.value),
            id="lifepath-dashboard-content",
        )

    @rt("/lifepath/vision", methods=["GET"])
    async def vision_capture_page(request: Request) -> HtmlDocument:
        """Vision capture page: the saved vision in the form, ready to revise.

        A failed read is its banner and no form — an empty form would invite the
        learner to replace a vision they cannot see.
        """
        user_uid = require_authenticated_user(request)

        vision_result = await lifepath_service.get_vision(user_uid)
        if vision_result.is_error:
            content = _read_failed_banner(
                "Could not load your vision", vision_result.expect_error()
            )
            return lifepath_sidebar_page("vision", content, request)

        vision = vision_result.value
        content = render_vision_form(vision["statement"] if vision else "")
        return lifepath_sidebar_page("vision", content, request)

    @rt("/lifepath/vision", methods=["POST"])
    @csrf_protected
    async def process_vision_capture(
        request: Request,
    ) -> FtResponse | Redirect:
        """Capture the vision, then go to the recommendations its saved themes rebuild.

        The form is sent by htmx: a refused or unsaved vision is the form again, its
        banner above the field and the text kept, swapped in where the form was.
        A POST that htmx did not send is answered with a redirect and never a page
        (a saved vision to its recommendations, a refused one back to the form,
        empty), so the browser keeps no answer to a POST that it could show or
        send again under a later session.
        """
        user_uid = require_authenticated_user(request)

        form = await request.form()
        vision_statement = safe_form_string(form.get("vision_statement"))

        result = await lifepath_service.capture_vision(user_uid, vision_statement)
        if result.is_error:
            if not request.headers.get("HX-Request"):
                return Redirect("/lifepath/vision")
            error = result.expect_error()
            refusal = _refusal_banner(error, "Could not save your vision")
            return refuse_unavailable(vision_form(vision_statement, refusal), error)

        return Redirect("/lifepath/vision/recommendations")

    @rt("/lifepath/vision/recommendations", methods=["GET"])
    async def vision_recommendations_page(request: Request) -> HtmlDocument | RedirectResponse:
        """Learning Paths recommended from the saved vision's themes, under the
        learner's designated path — shown whether the themes find it or not.

        Rebuilt from what was saved, with no theme extraction, so a reload costs
        a search and nothing more. No saved vision goes back to the form.
        """
        user_uid = require_authenticated_user(request)

        vision_result = await lifepath_service.get_vision(user_uid)
        if vision_result.is_error:
            content = _read_failed_banner(
                "Could not load your vision", vision_result.expect_error()
            )
            return lifepath_sidebar_page("vision", content, request)

        vision = vision_result.value
        if vision is None:
            return RedirectResponse(url="/lifepath/vision", status_code=303)

        matches_result = await lifepath_service.match_learning_paths(
            vision["themes"], vision["life_path_uid"]
        )
        matches = (
            _read_failed_banner("Could not load your Learning Paths", matches_result.expect_error())
            if matches_result.is_error
            else render_path_matches(matches_result.value, has_themes=bool(vision["themes"]))
        )

        content = render_recommendations_page(vision, matches)
        return lifepath_sidebar_page("vision", content, request)

    @rt("/lifepath/designate", methods=["POST"])
    @csrf_protected
    async def designate_life_path(
        request: Request,
    ) -> FtResponse | Redirect:
        """Designate an LP as the user's life path, then go to its alignment.

        The recommendation card's form is sent by htmx: a refused choice is its
        banner and the way back to the recommendations, swapped in for the page's
        block. The block goes because the choice can be stored before a later step
        is refused, and the page read before it names the path it replaced. A POST
        that htmx did not send is answered with a redirect and never a page (a
        designation to its alignment, a refused one back to the recommendations).
        """
        user_uid = require_authenticated_user(request)

        form = await request.form()
        life_path_uid = safe_form_string(form.get("life_path_uid"))

        error: ErrorContext | None
        if life_path_uid:
            result = await lifepath_service.designate_and_calculate(user_uid, life_path_uid)
            error = result.expect_error() if result.is_error else None
        else:
            error = Errors.validation("Please choose a Learning Path.", field="life_path_uid")
        if error is None:
            return Redirect("/lifepath/alignment")
        if not request.headers.get("HX-Request"):
            return Redirect("/lifepath/vision/recommendations")
        banner = _refusal_banner(error, "Could not set your Life Path")
        return refuse_unavailable(render_designation_refused(banner), error)

    @rt("/lifepath/alignment")
    def alignment_dashboard(request: Request) -> HtmlDocument:
        """Alignment dashboard — shell only, content loads via HTMX."""
        require_authenticated_user(request)
        content = content_loading_placeholder(
            "/lifepath/alignment/content", "lifepath-alignment-content"
        )
        return lifepath_sidebar_page(
            "alignment",
            content,
            request,
            extra_scripts=["/static/vendor/chart.js/chart.umd.js"],
        )

    @rt("/lifepath/alignment/content")
    async def alignment_dashboard_content(request: Request) -> FT | HTMLResponse:
        """HTMX fragment: lifepath alignment body.

        The five-dimension alignment and the steps' personal substance are read
        together; a failed substance read banners its own cards and leaves the
        five-dimension half standing. Alignment is measured against a designated
        path, so a learner without one goes where a path is chosen: the
        recommendations page (which sends a learner with no vision on to the form).
        """
        user_uid = require_authenticated_user(request)
        status_result, lived_result = await asyncio.gather(
            lifepath_service.get_full_status(user_uid),
            analytics_service.calculate_life_path_alignment(user_uid),
        )
        if status_result.is_error:
            return Div(
                _read_failed_banner(
                    "Could not load your Life Path alignment", status_result.expect_error()
                ),
                id="lifepath-alignment-content",
            )
        status = status_result.value
        if not status.get("has_designation"):
            return HTMLResponse(
                "", status_code=200, headers={"HX-Redirect": "/lifepath/vision/recommendations"}
            )
        lived = (
            _read_failed_banner(
                "Could not load how your path's steps are lived", lived_result.expect_error()
            )
            if lived_result.is_error
            else render_lived_cards(lived_result.value)
        )
        return Div(render_alignment_dashboard(status, lived), id="lifepath-alignment-content")

    @rt("/api/lifepath/alignment/chart")
    @boundary_handler(success_status=200)
    async def alignment_radar_chart(request: Request) -> Result[ChartJsConfig]:
        """Chart.js radar config for the 5 alignment dimensions.

        Fetched by the chartVis Alpine component on the /lifepath/alignment
        dashboard. Without a designation the alignment carries no dimensions and
        the radar draws an empty frame; a failed alignment read is an error
        response, which the card shows.
        """
        user_uid = require_authenticated_user(request)
        alignment_result = await lifepath_service.get_alignment(user_uid)
        if alignment_result.is_error:
            return Result.fail(alignment_result)
        return Result.ok(_alignment_radar_config(alignment_result.value.get("dimensions")))

    logger.info("LifePath UI routes registered")


def _alignment_radar_config(dimensions: AlignmentDimensions | None) -> ChartJsConfig:
    """The radar's Chart.js config: one axis from 0 to 1 per alignment dimension.

    The axes carry the names the score rows below the radar print, and the
    scale draws no tick numbers: Chart.js puts them along the first axis, under
    its point, and the rows print every score.
    """
    scores = (
        [
            dimensions["knowledge"],
            dimensions["activity"],
            dimensions["goal"],
            dimensions["principle"],
            dimensions["momentum"],
        ]
        if dimensions
        else [0.0] * 5
    )
    return {
        "type": "radar",
        "data": {
            "labels": ["Knowledge", "Activity", "Goal", "Principle", "Momentum"],
            "datasets": [
                {
                    "label": "Your Alignment",
                    "data": [float(score) for score in scores],
                    "backgroundColor": rgba(SemanticColor.PRIMARY, ChartColor.AREA_ALPHA),
                    "borderColor": rgba(SemanticColor.PRIMARY, 1),
                    "borderWidth": 2,
                    "pointBackgroundColor": rgba(SemanticColor.PRIMARY, 1),
                    "pointBorderColor": ChartColor.POINT_BORDER,
                }
            ],
        },
        "options": {
            "scales": {"r": {"min": 0, "max": 1, "ticks": {"stepSize": 0.2, "display": False}}},
            "plugins": {"legend": {"display": False}},
        },
    }
