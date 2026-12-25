"""
Focus Routes
============

The one task a learner marks as their focus and the one goal they mark as primary.

Routes, for ``tasks`` and for ``goals``:
- GET  /{domain}/{uid}/focus            - HTMX fragment: the page's focus section
- POST /api/{domain}/{uid}/focus        - make this the focus, in place of any other
- POST /api/{domain}/{uid}/focus/clear  - stop focusing on this

See: /docs/domains/tasks.md § Focus
"""

from typing import TYPE_CHECKING, Protocol

from fasthtml.common import FT, FtResponse
from starlette.responses import Response

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler, status_for_error
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.route_factories import (
    is_not_found,
    require_owned_entity,
    verify_entity_ownership,
)
from core.models.enums.entity_enums import EntityType
from core.ports.query_types import FocusState
from core.utils.result_simplified import Result
from ui.activities.focus_section import FocusSectionContent

if TYPE_CHECKING:
    from core.models.type_hints import UserUID
    from core.services.user_service import UserService


class OwnerVerifier(Protocol):
    """The slice of a domain facade these routes use: its owner-checked read."""

    async def verify_ownership(self, uid: str, user_uid: UserUID) -> Result[object]: ...


def create_focus_routes(
    rt: RouteDecorator,
    user_service: UserService,
    tasks_service: OwnerVerifier,
    goals_service: OwnerVerifier,
) -> None:
    """Register the focus section and its two doors for tasks and for goals.

    ``UserService`` owns the focus (the edge is the user's); the domain facade
    answers whether the task or goal is the caller's, as at every other door.
    """
    _register(rt, user_service, tasks_service, EntityType.TASK, "tasks")
    _register(rt, user_service, goals_service, EntityType.GOAL, "goals")


def _register(
    rt: RouteDecorator,
    user_service: UserService,
    owner: OwnerVerifier,
    entity_type: EntityType,
    domain: str,
) -> None:
    def answer(request: Request, state: Result[FocusState]) -> Result[FocusState] | FtResponse:
        """The section to the page's control, the state to any other client.

        A refusal is the same error either way: HTMX swaps nothing and the page's
        toast reads its message.
        """
        if state.is_ok and request.headers.get("HX-Request"):
            return FtResponse(FocusSectionContent(entity_type, state.value))
        return state

    @rt(f"/{domain}/{{uid}}/focus", methods=["GET"])
    async def focus_fragment(request: Request, uid: str) -> FT | str | Response:
        """HTMX fragment: where this task or goal stands with the caller's focus.

        Writes nothing. A uid that is not the caller's own task or goal is 404,
        identical to a missing one, and HTMX leaves the page as it is. A read that
        failed answers its own status, never "not found".
        """
        user_uid = require_authenticated_user(request)
        _, refusal = await require_owned_entity(owner, uid, user_uid, "Focus")
        if refusal:
            return refusal
        state = await user_service.get_focus_state(user_uid, entity_type, uid)
        if state.is_error:
            error = state.expect_error()
            words = "not found" if is_not_found(error) else "unavailable"
            return Response(f"Focus {words}", status_code=status_for_error(error))
        return FocusSectionContent(entity_type, state.value)

    @rt(f"/api/{domain}/{{uid}}/focus", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def set_focus(request: Request, uid: str) -> Result[FocusState] | FtResponse:
        """Make this task or goal the caller's focus of its kind, replacing any other.

        Not the caller's (another user's, a template, another type, nothing) → 404
        alike. The caller's but not open (a task) or not active (a goal) → 422, and
        nothing is written.
        """
        user_uid = require_authenticated_user(request)
        ownership_error = await verify_entity_ownership(owner, uid, user_uid, domain)
        if ownership_error:
            return ownership_error
        return answer(request, await user_service.set_focus(user_uid, entity_type, uid))

    @rt(f"/api/{domain}/{{uid}}/focus/clear", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def clear_focus(request: Request, uid: str) -> Result[FocusState] | FtResponse:
        """Stop focusing on this task or goal; answers the state it is left in.

        Clears this thing's focus only: when the caller's focus is another thing by
        now, nothing changes and the answer says which. Not the caller's → 404.
        """
        user_uid = require_authenticated_user(request)
        ownership_error = await verify_entity_ownership(owner, uid, user_uid, domain)
        if ownership_error:
            return ownership_error
        return answer(request, await user_service.clear_focus(user_uid, entity_type, uid))
