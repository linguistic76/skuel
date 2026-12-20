"""
Form Submissions API - User Routes
====================================

User-facing routes for submitting, viewing, and sharing form responses.
"""

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler, json_response_carries
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.form_helpers import read_json_body
from adapters.inbound.route_factories import parse_int_param_strict
from core.models.entity_converters import entity_to_response
from core.models.forms.form_submission import FormSubmission
from core.models.forms.form_submission_request import (
    FormSubmissionCreateRequest,
    FormSubmissionShareRequest,
)
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from core.services.forms.form_submission_service import FormSubmissionService

logger = get_logger(__name__)


def create_form_submissions_api_routes(
    rt: RouteDecorator,
    form_submission_service: FormSubmissionService,
    user_service: Any = None,
) -> None:
    """Create form submission API routes (authenticated users)."""

    # ========================================================================
    # SUBMIT
    # ========================================================================

    @rt("/api/form-submissions/submit", methods=["POST"])
    @csrf_protected
    @boundary_handler(success_status=201)
    async def submit_form(request: Request) -> Result[dict[str, Any]]:
        """Submit a form response."""
        user_uid = require_authenticated_user(request)

        try:
            body = await read_json_body(request)
            req = FormSubmissionCreateRequest(**body)
        except Exception as e:  # safety-net: JSON parsing boundary
            return Result.fail(Errors.validation(f"Invalid request body: {e}", field="body"))

        # The answers are stored as JSON text and come back parsed, in a list of
        # submissions: what that list could not send is refused here, not stored.
        if not json_response_carries([{"form_data": req.form_data}]):
            return Result.fail(
                Errors.validation(
                    "Form data cannot be sent back as JSON: it holds a number that is not "
                    "finite (NaN or Infinity), text that is not Unicode, or values nested "
                    "too deep",
                    field="form_data",
                )
            )

        result: Result[FormSubmission] = await form_submission_service.submit_form(
            user_uid=user_uid,
            form_template_uid=req.form_template_uid,
            form_data=req.form_data,
            title=req.title,
            group_uid=req.group_uid,
            recipient_uids=req.recipient_uids,
            share_with_admin=req.share_with_admin,
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok({"submission": entity_to_response(result.value)})

    # ========================================================================
    # READ
    # ========================================================================

    @rt("/api/form-submissions", methods=["GET"])
    @boundary_handler()
    async def list_my_submissions(request: Request) -> Result[list[FormSubmission]]:
        """List the authenticated user's form submissions."""
        user_uid = require_authenticated_user(request)
        limit = parse_int_param_strict(request.query_params.get("limit"), "limit", 1, default=50)
        if limit.is_error:
            return Result.fail(limit)
        return await form_submission_service.get_my_submissions(user_uid, limit=limit.value)

    @rt("/api/form-submissions/get", methods=["GET"])
    @boundary_handler()
    async def get_form_submission(request: Request) -> Result[FormSubmission]:
        """Get a form submission by UID (ownership-verified)."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid")
        if not uid:
            return Result.fail(Errors.validation("uid is required", field="uid"))
        return await form_submission_service.get_submission(uid, user_uid)

    # ========================================================================
    # DELETE
    # ========================================================================

    @rt("/api/form-submissions/delete", methods=["DELETE"])
    @csrf_protected
    @boundary_handler()
    async def delete_form_submission(request: Request) -> Result[bool]:
        """Delete a user's form submission (ownership-verified)."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid")
        if not uid:
            return Result.fail(Errors.validation("uid is required", field="uid"))
        return await form_submission_service.delete_submission(uid, user_uid)

    # ========================================================================
    # SHARE (post-submit)
    # ========================================================================

    @rt("/api/form-submissions/share", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def share_form_submission(request: Request) -> Result[bool]:
        """Share an existing form submission with groups/users/admin."""
        user_uid = require_authenticated_user(request)

        try:
            body = await read_json_body(request)
            req = FormSubmissionShareRequest(**body)
        except ValidationError as e:
            return Result.fail(Errors.validation(str(e), field="body"))
        except Exception as e:  # safety-net: JSON parsing boundary
            return Result.fail(Errors.validation(f"Invalid request body: {e}", field="body"))

        return await form_submission_service.share_submission(
            uid=req.uid,
            user_uid=user_uid,
            group_uid=req.group_uid,
            recipient_uids=req.recipient_uids,
            share_with_admin=req.share_with_admin,
        )
