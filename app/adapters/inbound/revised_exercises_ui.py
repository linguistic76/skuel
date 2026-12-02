"""
Phase 4: RevisedExercise — Student-Facing Revision Pages
=========================================================

Student view of teacher-created revision instructions. Phase 4 closes the feedback
loop: after a teacher returns NEEDS_REVISION (Phase 3: EntryReport), they create
a RevisedExercise targeting the student's gaps. The student then submits against it,
re-entering Phase 2 (new UserEntry) for another round:

    EntryReport (NEEDS_REVISION) → RevisedExercise → UserEntry v2 → ...

Revisions surface on the GradeBook exchange lines and inside /exchange threads
(arc 2 C1) — this file keeps the detail page.

Routes:
- GET /revised-exercises/detail?uid=            — Revision detail with feedback points + submit link

Renderers: ui/learning_loop/revised_exercise.py
Teacher creation: TeacherReviewService.request_revision() (the review page)
See: /docs/architecture/LEARNING_LOOP_ARCHITECTURE.md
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
from ui.learning_loop.revised_exercise import render_revised_exercise_detail

logger = get_logger("skuel.routes.revised_exercises_ui")


# ============================================================================
# ROUTE CREATION
# ============================================================================


def create_revised_exercises_ui_routes(
    rt: RouteDecorator,
    orchestrator: Any = None,
) -> None:
    """Create the revised-exercise detail route.

    Args:
        rt: Router instance
        orchestrator: the UserEntryOrchestrator, which reads the revision
    """

    # ========================================================================
    # REVISION DETAIL PAGE
    # ========================================================================

    @rt("/revised-exercises/detail")
    async def revised_exercise_detail(request: Request) -> HtmlDocument | FtResponse:
        """Revision detail view — full instructions, feedback points, rationale.

        For the revision's owner and the student it is addressed to: the
        orchestrator reads it through its audience read (ADR-085 §2), so a uid
        that names nothing and one that is not the caller's are one refusal,
        rendered at a real 404.
        """
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "").strip()

        if not uid:
            return render_activity_sidebar_error(
                "Revision UID is required",
                active="gradebook",
                request=request,
                title=GRADEBOOK_TITLE,
            )

        if not orchestrator:
            return render_activity_sidebar_error(
                "Revision orchestrator unavailable",
                active="gradebook",
                request=request,
                title=GRADEBOOK_TITLE,
            )

        result = require_found(
            await orchestrator.get_revised_exercise(uid, user_uid), "Revision", uid
        )
        if result.is_error:
            logger.warning(f"Revised exercise not found or not the caller's: {uid}")
            return refuse(
                result.expect_error(),
                partial(
                    render_activity_sidebar_error,
                    active="gradebook",
                    request=request,
                    title=GRADEBOOK_TITLE,
                ),
                "Revision",
            )

        content = Div(render_revised_exercise_detail(result.value))
        return render_activity_sidebar_page(
            content=content,
            active="gradebook",
            request=request,
            title=GRADEBOOK_TITLE,
        )

    logger.info("Revised Exercises UI routes created (/revised-exercises/detail)")
