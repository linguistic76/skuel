"""Habits UI routes.

Provides the read-focused habit list view at /habits and detail view at /habits/detail.
Habits enter via YAML upload OR through the create form; this UI shows them with status
controls, streaks, atomic habits, cross-domain connections, and EntityRelationshipsSection.
The detail page also HTMX-loads /habits/insights-fragment (Atomic Habits pattern insights
via HabitsPatternService.analyze_patterns). A habit's links to choices, both ways, are in its
Connections section (the registry's page views, ADR-090 §2).

Also registers the create / edit forms (``GET|POST /habits/create``,
``GET|POST /habits/edit``) which use ``ui/activities/habits_form.py`` to render
:class:`~ui.patterns.form_generator.FormGenerator`. HabitCreateRequest / HabitUpdateRequest
expose no single-UID cross-domain fields, so no EntityPicker widgets are wired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fasthtml.common import FT, Div, FtResponse

from adapters.inbound.activity_ui_factory import (
    ActivityFormConfig,
    ActivityUIConfig,
    create_activity_form_routes,
    create_activity_ui_routes,
)
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.route_factories import refuse, refuse_not_found
from core.models.enums.activity_enums import ConsistencyLevel
from core.models.enums.neo_labels import NeoLabel
from core.models.habit.habit_request import HabitCreateRequest, HabitUpdateRequest
from core.utils.activity_list_views import HABIT_LIST_VIEW
from ui.activities.filter_bar import FILTER_CONFIGS
from ui.activities.habits_form import HabitCreateForm, HabitEditForm
from ui.activities.habits_views import (
    HabitDetailView,
    HabitInsightsSection,
    HabitList,
    HabitStatsBar,
)
from ui.patterns.error_banner import render_error_banner

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.ports import ConnectionFetchOperations
    from core.services.habits_service import HabitsService


def _insights_slot(message: str) -> FT:
    """The refused pattern insights in their slot, spaced as the section they stand in for."""
    return Div(render_error_banner(message), id="habit-insights", cls="my-4")


def create_habits_ui_routes(
    rt: RouteDecorator,
    habits_service: HabitsService,
    connection_fetch_backend: ConnectionFetchOperations,
) -> None:
    """Register Habits UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        domain_name="habits",
        domain_singular="habit",
        page_title="Habits",
        list_view=HABIT_LIST_VIEW,
        page_facets=("category",),
        get_all=habits_service.get_user_habits,
        # get_for_user, not verify_ownership: the same owner check, and the habit
        # comes back carrying its derived success_rate for the detail page.
        get_owned=habits_service.get_for_user,
        backend=connection_fetch_backend,
        link_label=NeoLabel.HABIT,
        filter_config=FILTER_CONFIGS["habits"],
        list_component=HabitList,
        stats_component=HabitStatsBar,
        detail_component=HabitDetailView,
        create_href="/habits/create",
        dual_track_assess=habits_service.intelligence.assess_consistency_dual_track,
        dual_track_level_enum=ConsistencyLevel,
        dual_track_label="Consistency",
        list_categories=habits_service.search.list_user_categories,
    )
    create_activity_ui_routes(rt, config)

    @rt("/habits/insights-fragment")
    async def habit_insights_fragment(request: Request) -> FT | FtResponse:
        """HTMX fragment: Atomic Habits pattern insights for one habit.

        Ownership is enforced inside analyze_patterns (verify_ownership →
        NOT_FOUND for habits the user doesn't own); the refusal renders in
        the slot at the status the failure earns — 404 for not-yours/missing,
        the fault's own status for an analysis failure.
        """
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        slot = _insights_slot
        if not uid:
            return refuse_not_found(slot("Missing habit UID"))

        result = await habits_service.patterns.analyze_patterns(uid, user_uid)
        if result.is_error:
            return refuse(result.expect_error(), slot, "Habit")

        return HabitInsightsSection(result.value)

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=HabitCreateRequest,
            update_request=HabitUpdateRequest,
            to_intent=HabitUpdateRequest.to_intent,
            create=habits_service.create_habit,
            update=habits_service.update_habit,
            get_owned=habits_service.verify_ownership,
            create_form=HabitCreateForm,
            edit_form=HabitEditForm,
        ),
    )
