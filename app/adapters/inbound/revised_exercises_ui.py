"""
Phase 4: RevisedExercise — the Revision Page
=============================================

A teacher-created revision, for the student it is addressed to and the teacher who sent
it. Phase 4 closes the feedback loop: after a teacher returns NEEDS_REVISION (Phase 3:
EntryReport), they create a RevisedExercise targeting the student's gaps. The student then
submits against it, re-entering Phase 2 (new UserEntry) for another round:

    EntryReport (NEEDS_REVISION) → RevisedExercise → UserEntry v2 → ...

Revisions surface on the GradeBook exchange lines, inside /exchange threads and on `/search`
— this file keeps the detail page.

Routes:
- GET /revised-exercises/detail?uid=            — the revision, its state and what it rests on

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
from core.models.enums.user_enums import UserRole
from core.utils.logging import get_logger
from ui.activities.nav import render_activity_sidebar_error, render_activity_sidebar_page
from ui.gradebook.summary import GRADEBOOK_TITLE
from ui.layouts.base_page import HtmlDocument
from ui.learning_loop.revised_exercise import render_revised_exercise_detail
from ui.teaching.nav import render_teaching_sidebar_page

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
        """Revision detail view — where it stands, its instructions, feedback points, rationale.

        For the revision's owner and the student it is addressed to: the
        orchestrator reads it through its audience read (ADR-085 §2), so a uid
        that names nothing and one that is not the caller's are one refusal,
        rendered at a real 404. Only then is its standing read — its state under the
        one rule and what that rests on — so a refusal costs one statement and a page
        two. The teacher who sent it, holding the teaching role, reads it under the
        Teaching sidebar with Review Queue lit; the student and an owner without the
        role under the Tasks+ sidebar with GradeBook lit.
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

        revision = result.value
        standing = require_found(await orchestrator.get_revision_standing(uid), "Revision", uid)
        if standing.is_error:
            return refuse(
                standing.expect_error(),
                partial(
                    render_activity_sidebar_error,
                    active="gradebook",
                    request=request,
                    title=GRADEBOOK_TITLE,
                ),
                "Revision",
            )

        by_owner = revision.user_uid == user_uid
        owner_role = UserRole.from_string(standing.value["owner_role"])
        teaches = by_owner and owner_role is not None and owner_role.is_teacher()
        content = Div(
            render_revised_exercise_detail(
                revision, standing.value, by_owner=by_owner, teaches=teaches
            )
        )
        if teaches:
            return render_teaching_sidebar_page(content=content, active="queue", request=request)
        return render_activity_sidebar_page(
            content=content,
            active="gradebook",
            request=request,
            title=GRADEBOOK_TITLE,
        )

    logger.info("Revised Exercises UI routes created (/revised-exercises/detail)")
