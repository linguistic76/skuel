"""Principles UI routes.

Provides the read-focused principle list view at /principles and detail view
at /principles/detail. The detail page and the cards list the principle's links in
both directions, under the principle's names for them (the registry's page views,
ADR-090 §2). The detail page also HTMX-loads /principles/choice-outcomes: how the
choices the principle informs turned out (``PrincipleChoiceOutcomes``).

Also registers the create / edit forms (``GET|POST /principles/create``,
``GET|POST /principles/edit``) which use ``ui/activities/principles_form.py`` to
render :class:`~ui.patterns.form_generator.FormGenerator`. Cross-domain UID
fields on Principle are list-typed and assigned via the detail-page relationship
picker, so no EntityPicker widgets are wired here.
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
)
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.route_factories import refuse, refuse_not_found
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.principle_enums import AlignmentLevel
from core.models.principle.principle_request import PrincipleCreateRequest, PrincipleUpdateRequest
from core.utils.activity_list_views import PRINCIPLE_LIST_VIEW
from ui.activities.filter_bar import FILTER_CONFIGS
from ui.activities.principles_form import PrincipleCreateForm, PrincipleEditForm
from ui.activities.principles_views import (
    CHOICE_OUTCOMES_SLOT,
    PrincipleChoiceOutcomesSection,
    PrincipleDetailView,
    PrincipleList,
    PrincipleStatsBar,
)
from ui.patterns.error_banner import render_slot_error

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.ports import ConnectionFetchOperations
    from core.services.principles_service import PrinciplesService


def create_principles_ui_routes(
    rt: RouteDecorator,
    principles_service: PrinciplesService,
    connection_fetch_backend: ConnectionFetchOperations,
) -> None:
    """Register Principles UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        domain_name="principles",
        domain_singular="principle",
        page_title="Principles",
        list_view=PRINCIPLE_LIST_VIEW,
        page_facets=("category", "strength"),
        get_all=principles_service.get_user_principles,
        get_owned=principles_service.verify_ownership,
        backend=connection_fetch_backend,
        link_label=NeoLabel.PRINCIPLE,
        filter_config=FILTER_CONFIGS["principles"],
        list_component=PrincipleList,
        stats_component=PrincipleStatsBar,
        detail_component=PrincipleDetailView,
        create_href="/principles/create",
        dual_track_assess=principles_service.intelligence.assess_alignment_dual_track,
        dual_track_level_enum=AlignmentLevel,
        dual_track_label="Alignment",
        list_categories=principles_service.search.list_user_categories,
    )
    create_activity_ui_routes(rt, config)

    @rt("/principles/choice-outcomes")
    async def principle_choice_outcomes_fragment(request: Request) -> FT | FtResponse:
        """HTMX fragment: how the choices one principle informs turned out.

        A foreign or missing principle answers the slot's 404, a failed read its own
        status (``refuse``).
        """
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        slot = partial(render_slot_error, CHOICE_OUTCOMES_SLOT)
        if not uid:
            return refuse_not_found(slot("Missing principle UID"))

        owned = await principles_service.verify_ownership(uid, user_uid)
        if owned.is_error:
            return refuse(owned.expect_error(), slot, "Principle")

        outcomes = await principles_service.get_choice_guidance_effectiveness(uid, user_uid)
        if outcomes.is_error:
            return refuse(outcomes.expect_error(), slot, "Principle")
        return PrincipleChoiceOutcomesSection(outcomes.value)

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=PrincipleCreateRequest,
            update_request=PrincipleUpdateRequest,
            to_intent=PrincipleUpdateRequest.to_intent,
            create=principles_service.create_principle,
            update=principles_service.update_principle,
            get_owned=principles_service.verify_ownership,
            create_form=PrincipleCreateForm,
            edit_form=PrincipleEditForm,
        ),
    )
