"""
Ku UI Routes — Learning State API
===================================

POST mutation endpoints for HTMX learning state actions on /explore/ku/{uid}.
The Ku browse and detail PAGES live under /explore (learning_loop_routes.py) —
no GET routes are registered here.

Routes:
- POST /api/ku/{uid}/mark-studying   — Mark Ku as studying (IN_PROGRESS)
- POST /api/ku/{uid}/mark-understood — Mark Ku as understood (MASTERED)
"""

from fasthtml.common import FT, FtResponse
from starlette.responses import Response

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import status_for_error
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.route_factories.route_helpers import (
    refuse_not_found,
    refuse_unavailable,
)
from core.services.ku_service import (
    KU_ALREADY_MASTERED_RULE,
    KU_STUDYING_CAP_RULE,
    KuService,
)
from core.utils.logging import get_logger
from core.utils.result_simplified import ErrorCategory, ErrorContext
from ui.explore.ku_detail import render_ku_status_control

logger = get_logger("skuel.routes.ku.ui")

_OPERATIONAL_ERROR_MESSAGE = "Could not update your learning status. Please try again."
_NOT_FOUND_MESSAGE = "This concept could not be found."


def _operational_error_response(error: ErrorContext) -> Response:
    """Return a non-swapping error response with a user-visible toast header.

    Omits ``X-SKUEL-Refusal`` so HTMX leaves ``#ku-status-control`` at its
    previous server state while ``toastManager`` surfaces the error.
    """
    return Response(
        _OPERATIONAL_ERROR_MESSAGE,
        status_code=status_for_error(error),
        headers={
            "X-Toast-Message": _OPERATIONAL_ERROR_MESSAGE,
            "X-Toast-Type": "error",
        },
    )


# =============================================================================
# Route factory
# =============================================================================


def create_ku_ui_routes(
    rt: RouteDecorator,
    ku_service: KuService,
) -> None:
    """Create the Ku learning-state API routes.

    POST mutation endpoints for HTMX learning state actions. Each handler returns
    the shared ``render_ku_status_control`` fragment so the page reflects only
    what the server persisted.
    """

    # -----------------------------------------------------------------
    # POST /api/ku/{uid}/mark-studying — Mark Ku as studying
    # -----------------------------------------------------------------

    @rt("/api/ku/{uid}/mark-studying", methods=["POST"])
    @csrf_protected
    async def mark_ku_as_studying(request: Request, uid: str) -> FT | FtResponse | Response:
        """Mark Ku as studying. Returns updated status control for HTMX swap.

        Enforces the 5-Ku active studying limit and mastery finality atomically
        in ``KuService.mark_as_studying``.
        """
        user_uid = require_authenticated_user(request)
        result = await ku_service.mark_as_studying(user_uid, uid)
        if result.is_ok:
            return render_ku_status_control(uid, "studying")

        error = result.expect_error()
        if error.category == ErrorCategory.NOT_FOUND:
            return refuse_not_found(
                render_ku_status_control(uid, "none", feedback=_NOT_FOUND_MESSAGE)
            )
        if error.category == ErrorCategory.BUSINESS:
            rule = error.details.get("rule")
            if rule == KU_ALREADY_MASTERED_RULE:
                return refuse_unavailable(
                    render_ku_status_control(uid, "understood", feedback=error.display_message),
                    error,
                )
            if rule == KU_STUDYING_CAP_RULE:
                return refuse_unavailable(
                    render_ku_status_control(uid, "none", feedback=error.display_message),
                    error,
                )

        logger.warning(
            "Failed to mark Ku as studying",
            user_uid=user_uid,
            ku_uid=uid,
            error=error.message,
        )
        return _operational_error_response(error)

    # -----------------------------------------------------------------
    # POST /api/ku/{uid}/mark-understood — Mark Ku as understood
    # -----------------------------------------------------------------

    @rt("/api/ku/{uid}/mark-understood", methods=["POST"])
    @csrf_protected
    async def mark_ku_as_understood(request: Request, uid: str) -> FT | FtResponse | Response:
        """Mark Ku as understood. Returns updated status control for HTMX swap."""
        user_uid = require_authenticated_user(request)
        result = await ku_service.mark_as_understood(user_uid, uid)
        if result.is_ok:
            return render_ku_status_control(uid, "understood")

        error = result.expect_error()
        if error.category == ErrorCategory.NOT_FOUND:
            return refuse_not_found(
                render_ku_status_control(uid, "none", feedback=_NOT_FOUND_MESSAGE)
            )

        logger.warning(
            "Failed to mark Ku as understood",
            user_uid=user_uid,
            ku_uid=uid,
            error=error.message,
        )
        return _operational_error_response(error)

    logger.info(
        "Ku API routes registered: /api/ku/{uid}/mark-studying, /api/ku/{uid}/mark-understood"
    )


__all__ = ["create_ku_ui_routes"]
