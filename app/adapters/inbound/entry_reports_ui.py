"""
Phase 3: EntryReport — Student-Facing Feedback Pages
=========================================================

Student view of exercise feedback. An EntryReport is created when a teacher
or AI evaluates a submission (Phase 2: UserEntry):

    UserEntry → EntryReport  (teacher: ReportSource.HUMAN)
              → EntryReport  (AI: ReportSource.LLM)

The page names its author ("From <name>"; an AI report names no person), the entry it
answers, and what it did (APPROVED, NEEDS_REVISION, AI_EVALUATED, in the step page section's
words). A report that asked for a revision carries that revision's box: where it stands and the
turn-in it offers, read and worded as the revision page reads and words them (Phase 4).

The list surface is the GradeBook exchange lines (/gradebook, arc 2 C1) —
this file keeps only the detail page.

Routes:
- GET /entry-reports/detail?uid=  — The report, its author and turn-in, and its revision's box.
  An owner read (ADR-088 §3): the student the report was written for sees it;
  anyone else — the authoring teacher included — gets the rendered not-found
  page at a real 404 (teachers read their own artifacts on /teaching/*). The
  revision's standing is read only after the owner read admitted the reader.

Renderers: ui/learning_loop/report.py
Services: EntryReportService (AI), TeacherReviewService (teacher)
See: /docs/architecture/REPORT_ARCHITECTURE.md
See: /docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md
"""

from functools import partial
from typing import Any

from fasthtml.common import (
    Div,
    FtResponse,
)

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.result_helpers import require_found
from adapters.inbound.route_factories import refuse
from core.utils.logging import get_logger
from ui.activities.nav import render_activity_sidebar_error, render_activity_sidebar_page
from ui.gradebook.summary import GRADEBOOK_TITLE
from ui.layouts.base_page import HtmlDocument
from ui.learning_loop.report import render_entry_report_detail

logger = get_logger("skuel.routes.entry_reports")


# ============================================================================
# ROUTE CREATION
# ============================================================================


def create_entry_reports_ui_routes(
    rt: RouteDecorator,
    orchestrator: Any = None,
) -> None:
    """Create the entry-report detail route.

    Args:
        rt: Router instance
        orchestrator: SubmissionsOrchestrator for unified state
    """

    # ========================================================================
    # EXERCISE REPORT DETAIL PAGE
    # ========================================================================

    @rt("/entry-reports/detail")
    async def entry_report_detail(request: Request) -> HtmlDocument | FtResponse:
        """The report for the student it was written for; a refusal is one not-found at 404."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "").strip()

        if not uid:
            return render_activity_sidebar_error(
                "Report UID is required",
                active="gradebook",
                request=request,
                title=GRADEBOOK_TITLE,
            )

        if not orchestrator:
            return render_activity_sidebar_error(
                "Report service unavailable",
                active="gradebook",
                request=request,
                title=GRADEBOOK_TITLE,
            )

        view_result = require_found(
            await orchestrator.get_entry_report_view(uid, user_uid), "Report", uid
        )
        if view_result.is_error:
            # An owner read (ADR-088 §3): absent and not-owned are one
            # not-found, rendered at a real 404 through the one refusal door.
            logger.warning(f"Exercise report not found or not owned: {uid}")
            return refuse(
                view_result.expect_error(),
                partial(
                    render_activity_sidebar_error,
                    active="gradebook",
                    request=request,
                    title=GRADEBOOK_TITLE,
                ),
                "Report",
            )

        view = view_result.value
        content = Div(
            render_entry_report_detail(
                view["report"],
                author_name=view["author_name"],
                turn_in=view["turn_in"],
                revision=view["revision"],
                standing=view["standing"],
            )
        )
        return render_activity_sidebar_page(
            content=content,
            active="gradebook",
            request=request,
            title=GRADEBOOK_TITLE,
        )

    logger.info("Entry Reports UI routes created (/entry-reports/detail)")
