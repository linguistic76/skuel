"""Choices UI routes.

Provides the read-focused choice list view at /choices and detail view at /choices/detail.
Choices enter via YAML upload OR the create form; this UI shows them with status controls,
decision framework, options, cross-domain connections, and EntityRelationshipsSection.

Also registers the create / edit forms (``GET|POST /choices/create``,
``GET|POST /choices/edit``) which use ``ui/activities/choices_form.py`` to render
:class:`~ui.patterns.form_generator.FormGenerator`. ChoiceCreateRequest exposes no
single-UID cross-domain fields; nested options and list fields are added on the
detail page rather than at create time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from adapters.inbound.activity_ui_factory import (
    ActivityFormConfig,
    ActivityUIConfig,
    create_activity_form_routes,
    create_activity_ui_routes,
)
from core.models.choice.choice_request import ChoiceCreateRequest, ChoiceUpdateRequest
from core.models.enums.entity_enums import EntityType
from core.utils.activity_list_views import CHOICE_LIST_VIEW
from ui.activities.choices_form import ChoiceCreateForm, ChoiceEditForm
from ui.activities.choices_views import ChoiceDetailView, ChoiceList, ChoiceStatsBar

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.ports import ConnectionFetchOperations
    from core.services.choices_service import ChoicesService


def create_choices_ui_routes(
    rt: RouteDecorator,
    choices_service: ChoicesService,
    connection_fetch_backend: ConnectionFetchOperations,
) -> None:
    """Register Choices UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        entity_type=EntityType.CHOICE,
        list_view=CHOICE_LIST_VIEW,
        get_all=choices_service.get_user_choices,
        get_owned=choices_service.verify_ownership,
        backend=connection_fetch_backend,
        list_component=ChoiceList,
        stats_component=ChoiceStatsBar,
        detail_component=ChoiceDetailView,
    )
    create_activity_ui_routes(rt, config)

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=ChoiceCreateRequest,
            update_request=ChoiceUpdateRequest,
            to_intent=ChoiceUpdateRequest.to_intent,
            create=choices_service.create_choice,
            update=choices_service.update_choice,
            get_owned=choices_service.verify_ownership,
            create_form=ChoiceCreateForm,
            edit_form=ChoiceEditForm,
        ),
    )
