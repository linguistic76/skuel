"""Add-relationship authoring modal — one modal, four lateral edge types.

A single "Add relationship" button opens an :func:`AlpineModal` holding a type
selector and one sub-form per authorable lateral type (BLOCKS / PREREQUISITE_FOR
/ ALTERNATIVE_TO / COMPLEMENTARY_TO). The selector (``x-model="relType"``) reveals
exactly one sub-form via ``x-show``; each sub-form posts *directly* to its
existing ``POST /api/{domain}/{uid}/lateral/{segment}`` route (no duplicated
create logic) with ``hx_swap="none"``.

On success the route emits ``HX-Trigger: relationships-changed``; the modal's
``x-on:relationships-changed.window`` closes it and the shared readers/graph
refresh off the same event. Errors surface via the global toast handler
(``X-Toast-Message``) and leave the modal open.

Target selection reuses :func:`EntityPicker`; CSRF rides the global
``htmx:configRequest`` ``X-CSRF-Token`` header (no hidden field needed).

Authoring is enabled for the six Activity entity types the picker supports
(task/goal/habit/event/choice/principle); DEPENDS_ON stays task-scoped in its
own section.
"""

from __future__ import annotations

from fasthtml.common import FT, H3, Div, Form, Option, Span

from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from ui.components.button import Button, ButtonT
from ui.forms import Input, LabelSelect, Select
from ui.patterns.entity_picker import EntityPicker
from ui.patterns.modal import AlpineModal

__all__ = ["AddRelationshipModal", "PICKER_TYPES"]

# entity_type (route form, the plural slug) → EntityPicker target_type (the value).
# Only the six Activity Domains support authoring.
PICKER_TYPES: dict[str, str] = {t.plural_slug(): t.value for t in EntityType.activity_types()}

# (relType value, path segment, label) for each authorable lateral type.
# relType speaks the canonical RelationshipName value (drives x-model/x-show).
_LATERAL_FORMS: tuple[tuple[str, str, str], ...] = (
    (RelationshipName.BLOCKS.value, "blocks", "Blocks"),
    (RelationshipName.PREREQUISITE_FOR.value, "prerequisites", "Prerequisite for"),
    (RelationshipName.ALTERNATIVE_TO.value, "alternatives", "Alternative to"),
    (RelationshipName.COMPLEMENTARY_TO.value, "complementary", "Complementary to"),
)


def _sub_form(
    entity_uid: str,
    entity_type: str,
    picker_type: str,
    rel_value: str,
    segment: str,
    *metadata_fields: object,
) -> FT:
    """One lateral sub-form, shown only when the selector matches ``rel_value``."""
    return Div(
        Form(
            EntityPicker(
                name="target_uid",
                target_type=picker_type,
                exclude_uid=entity_uid,
                required=True,
            ),
            *metadata_fields,
            Button("Add relationship", type="submit", cls=ButtonT.primary, size="sm"),
            hx_post=f"/api/{entity_type}/{entity_uid}/lateral/{segment}",
            hx_swap="none",
            cls="space-y-3",
            # Clear inputs after a successful write so a reopened modal is fresh.
            **{"hx-on::after-request": "if (event.detail.successful) this.reset()"},
        ),
        **{"x-show": f"relType === '{rel_value}'"},
    )


def AddRelationshipModal(entity_uid: str, entity_type: str) -> FT:
    """Render the "Add relationship" button + authoring modal for an entity.

    Args:
        entity_uid: The entity the new edge originates from.
        entity_type: Route-form domain (e.g. ``"tasks"``) — also picks the
            EntityPicker target type.
    """
    picker_type = PICKER_TYPES.get(entity_type, "task")

    severity_select = Select(
        Option("Required", value="required"),
        Option("Recommended", value="recommended"),
        Option("Suggested", value="suggested"),
        name="severity",
        aria_label="Blocking severity",
    )

    blocks_form = _sub_form(
        entity_uid,
        entity_type,
        picker_type,
        RelationshipName.BLOCKS.value,
        "blocks",
        Input(name="reason", placeholder="Why must this finish first?", required=True),
        severity_select,
    )
    prereq_form = _sub_form(
        entity_uid,
        entity_type,
        picker_type,
        RelationshipName.PREREQUISITE_FOR.value,
        "prerequisites",
        Input(name="reasoning", placeholder="Why is this a prerequisite? (optional)"),
    )
    # The three optional criteria are the comparison grid's criteria rows. Each
    # renders "N/A" until authored here, so this sub-form is the writer for the
    # whole comparison axis — see AlternativesComparisonGrid.
    alt_form = _sub_form(
        entity_uid,
        entity_type,
        picker_type,
        RelationshipName.ALTERNATIVE_TO.value,
        "alternatives",
        Input(name="comparison_criteria", placeholder="How do these compare?", required=True),
        Input(name="timeframe", placeholder="Timeframe — how long? (optional)"),
        Input(name="difficulty", placeholder="Difficulty — how hard? (optional)"),
        Input(name="resources", placeholder="Resources — what does it take? (optional)"),
    )
    comp_form = _sub_form(
        entity_uid,
        entity_type,
        picker_type,
        RelationshipName.COMPLEMENTARY_TO.value,
        "complementary",
        Input(name="synergy_description", placeholder="How do these complement?", required=True),
    )

    modal = AlpineModal(
        H3("Add relationship", id=f"add-rel-title-{entity_uid}", cls="text-lg font-bold mb-4"),
        LabelSelect(
            *[Option(label, value=value) for value, _seg, label in _LATERAL_FORMS],
            label="Relationship type",
            name="__rel_type_selector",
            **{"x-model": "relType"},
        ),
        Div(
            blocks_form,
            prereq_form,
            alt_form,
            comp_form,
            cls="mt-4",
        ),
        Div(
            Button(
                "Cancel",
                type="button",
                cls=ButtonT.ghost,
                size="sm",
                **{"x-on:click": "open = false"},
            ),
            cls="mt-4 flex justify-end",
        ),
        show="open",
        close="open = false",
        title_id=f"add-rel-title-{entity_uid}",
        max_width="max-w-lg",
        # The alternatives sub-form carries five fields — tall enough to exceed
        # a phone's visual viewport once the on-screen keyboard opens. Without
        # this the flex-centred box is clipped at both ends with no way to
        # reach the submit button.
        scrollable=True,
        id=f"add-rel-modal-{entity_uid}",
    )

    return Div(
        Button(
            Span("＋ ", cls="font-bold"),
            "Add relationship",
            type="button",
            cls=ButtonT.primary,
            size="sm",
            **{"x-on:click": "open = true"},
        ),
        modal,
        # relType seeds the selector; a successful write dispatches
        # relationships-changed (via HX-Trigger) which closes the modal.
        **{
            "x-data": f"{{ open: false, relType: '{RelationshipName.BLOCKS.value}' }}",
            "x-on:relationships-changed.window": "open = false",
        },
    )
