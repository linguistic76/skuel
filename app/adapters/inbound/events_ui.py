"""Events UI routes.

Provides the read-focused event list view at /events and detail view at /events/detail.
Events enter via YAML upload OR the create form; this UI shows them with status
controls, scheduling info, cross-domain connections, and EntityRelationshipsSection.

Also registers the create / edit forms (``GET|POST /events/create``,
``GET|POST /events/edit``) which use ``ui/activities/events_form.py`` to render
:class:`~ui.patterns.form_generator.FormGenerator` with
:class:`~ui.patterns.entity_picker.EntityPicker` widgets for the cross-domain
goal/habit pickers. The goal picker collects user input that the service routes
to a ``(Event)-[:CELEBRATES_GOAL]->(Goal)`` edge (graph-native, not a property).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from adapters.inbound.activity_ui_factory import (
    ActivityFormConfig,
    ActivityUIConfig,
    create_activity_form_routes,
    create_activity_ui_routes,
    title_read,
)
from core.models.enums.neo_labels import NeoLabel
from core.models.event.event_request import EventCreateRequest, EventUpdateRequest
from core.utils.activity_list_views import EVENT_LIST_VIEW
from core.utils.result_simplified import Result
from ui.activities.events_form import EventCreateForm, EventEditForm
from ui.activities.events_views import EventDetailView, EventList, EventStatsBar
from ui.activities.filter_bar import FILTER_CONFIGS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.models.event.event import Event
    from core.ports import ConnectionFetchOperations
    from core.services.events_service import EventsService
    from core.services.goals_service import GoalsService
    from core.services.habits_service import HabitsService


def create_events_ui_routes(
    rt: RouteDecorator,
    events_service: EventsService,
    connection_fetch_backend: ConnectionFetchOperations,
    goals_service: GoalsService,
    habits_service: HabitsService,
) -> None:
    """Register Events UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        domain_name="events",
        domain_singular="event",
        page_title="Events",
        list_view=EVENT_LIST_VIEW,
        get_all=events_service.get_user_events,
        get_owned=events_service.verify_ownership,
        backend=connection_fetch_backend,
        link_label=NeoLabel.EVENT,
        filter_config=FILTER_CONFIGS["events"],
        list_component=EventList,
        stats_component=EventStatsBar,
        detail_component=EventDetailView,
        create_href="/events/create",
    )
    create_activity_ui_routes(rt, config)

    async def stored_picks(event: Event) -> Result[Mapping[str, str | None]]:
        """What the edit form's pickers start from: the event's REINFORCES_HABIT and
        CELEBRATES_GOAL edges."""
        reinforced = await events_service.get_reinforced_habit(event.uid)
        if reinforced.is_error:
            return Result.fail(reinforced)
        celebrated = await events_service.get_celebrated_goal(event.uid)
        if celebrated.is_error:
            return Result.fail(celebrated)
        return Result.ok(
            {
                "reinforces_habit_uid": reinforced.value,
                "milestone_celebration_for_goal": celebrated.value,
            }
        )

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=EventCreateRequest,
            update_request=EventUpdateRequest,
            to_intent=EventUpdateRequest.to_intent,
            create=events_service.create_event,
            update=events_service.update_event,
            get_owned=events_service.verify_ownership,
            create_form=EventCreateForm,
            edit_form=EventEditForm,
            picker_titles={
                "reinforces_habit_uid": title_read(habits_service.get_visible_to_user),
                "milestone_celebration_for_goal": title_read(goals_service.get_visible_to_user),
            },
            stored_picks=stored_picks,
        ),
    )
