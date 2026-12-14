"""Goals UI routes.

Provides the read-focused goal list view at /goals and detail view at /goals/detail.
The detail page and the cards list the goal's links in both directions, under the
goal's names for them (the registry's page views, ADR-090 §2). The detail page also
HTMX-loads /goals/habits: the habits that support the goal, each at its tier, with the
controls that link, re-tier and unlink them (``GoalHabitsSection``).

Also registers the create / edit forms (``GET|POST /goals/create``,
``GET|POST /goals/edit``) which use ``ui/activities/goals_form.py`` to render
:class:`~ui.patterns.form_generator.FormGenerator`. The create form wires an
:class:`~ui.patterns.entity_picker.EntityPicker` for the ``parent_goal_uid``
field; ``GoalUpdateRequest`` exposes no cross-domain UID fields so the edit
form has no pickers.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from fasthtml.common import FT, FtResponse

from adapters.inbound.activity_ui_factory import (
    ActivityFormConfig,
    ActivityUIConfig,
    create_activity_form_routes,
    create_activity_ui_routes,
    title_read,
)
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.route_factories import refuse, refuse_not_found
from core.models.enums.activity_enums import ProgressLevel
from core.models.enums.neo_labels import NeoLabel
from core.models.goal.goal_request import GoalCreateRequest, GoalUpdateRequest
from core.utils.activity_list_views import GOAL_LIST_VIEW
from ui.activities.filter_bar import FILTER_CONFIGS
from ui.activities.goals_form import GoalCreateForm, GoalEditForm
from ui.activities.goals_views import (
    GoalDetailView,
    GoalHabitsSection,
    GoalList,
    GoalStatsBar,
    goal_habits_id,
)
from ui.patterns.error_banner import render_slot_error

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.ports import ConnectionFetchOperations
    from core.services.goals_service import GoalsService


def create_goals_ui_routes(
    rt: RouteDecorator,
    goals_service: GoalsService,
    connection_fetch_backend: ConnectionFetchOperations,
) -> None:
    """Register Goals UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        domain_name="goals",
        domain_singular="goal",
        page_title="Goals",
        list_view=GOAL_LIST_VIEW,
        page_facets=("category",),
        get_all=goals_service.get_user_goals,
        get_owned=goals_service.verify_ownership,
        backend=connection_fetch_backend,
        link_label=NeoLabel.GOAL,
        filter_config=FILTER_CONFIGS["goals"],
        list_component=GoalList,
        stats_component=GoalStatsBar,
        detail_component=GoalDetailView,
        create_href="/goals/create",
        dual_track_assess=goals_service.intelligence.assess_progress_dual_track,
        dual_track_level_enum=ProgressLevel,
        dual_track_label="Progress",
        list_categories=goals_service.search.list_user_categories,
    )
    create_activity_ui_routes(rt, config)

    @rt("/goals/habits")
    async def goal_habits_fragment(request: Request) -> FT | FtResponse:
        """HTMX fragment: the habits that support one goal, each at its tier, with the
        controls that change them (``GoalHabitsSection``).

        A foreign or missing goal answers the slot's 404, a failed read its own status
        (``refuse``).
        """
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        slot = partial(render_slot_error, goal_habits_id(uid))
        if not uid:
            return refuse_not_found(slot("Missing goal UID"))

        owned = await goals_service.verify_ownership(uid, user_uid)
        if owned.is_error:
            return refuse(owned.expect_error(), slot, "Goal")

        links = await goals_service.get_habit_system(uid)
        if links.is_error:
            return refuse(links.expect_error(), slot, "Goal")
        return GoalHabitsSection(owned.value, links.value)

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=GoalCreateRequest,
            update_request=GoalUpdateRequest,
            to_intent=GoalUpdateRequest.to_intent,
            create=goals_service.create_goal,
            update=goals_service.update_goal,
            get_owned=goals_service.verify_ownership,
            create_form=GoalCreateForm,
            edit_form=GoalEditForm,
            picker_titles={"parent_goal_uid": title_read(goals_service.get_visible_to_user)},
        ),
    )
