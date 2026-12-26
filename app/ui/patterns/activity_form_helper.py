"""
Activity form helper
====================

Thin wrapper around ``FormGenerator`` that encodes the three conventions every
activity domain form shares:

- action URL pattern: ``/{slug}/create`` and ``/{slug}/edit?uid={uid}`` (plural slug)
- submit label pattern: ``"Create {Entity}"`` / ``"Save Changes"``
- form id pattern: ``{entity}-{create|edit}-form`` (singular entity, lowercased)
- how it is sent: by htmx, to its ``action``; the answer to a refusal replaces the
  form's block (``render_activity_form_block``), and the form's own htmx attributes
  stop at the form (``hx-disinherit``), so a picker inside it inherits none of them

Everything genuinely per-domain (sections, labels, help text, EntityPicker
widgets, prefill overrides) stays as plain dicts passed through.

``FormFill`` is what a form shows beyond its entity: the values a refused submit
posted, and each picker's selection. Every Activity form function takes one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from fasthtml.common import Div, Option

from core.models.enums.entity_enums import Domain
from ui.forms import Select
from ui.patterns.entity_picker import EntityPicker
from ui.patterns.error_banner import render_error_banner
from ui.patterns.form_generator import FormGenerator

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fasthtml.common import FT
    from pydantic import BaseModel

_MISSING = object()


@dataclass(frozen=True)
class PickedEntity:
    """A picker's selection: the uid its hidden input posts and the title its
    search box shows (``None`` when the title could not be read)."""

    uid: str
    title: str | None = None


@dataclass(frozen=True)
class FormFill:
    """What a form shows beyond its entity.

    Attributes:
        values: What a refused submit posted, keyed by request field, as the text
            each control sent (``None`` for a control posted blank). They show in
            place of the entity's stored values, so a refusal keeps what was typed.
            ``None`` on a first render.
        picked: Each picker's selection, keyed by its request field. A picker with
            no entry renders empty.
    """

    values: Mapping[str, str | None] | None = None
    picked: Mapping[str, PickedEntity] = field(default_factory=dict)

    def picker(self, name: str, target_type: str) -> FT:
        """The EntityPicker for ``name``, holding this fill's selection for it."""
        selection = self.picked.get(name)
        return EntityPicker(
            name,
            target_type=target_type,
            value=selection.uid if selection else None,
            display=selection.title if selection else None,
        )


NO_FILL = FormFill()

#: The block an Activity form page holds its form in. The form's htmx request names
#: it as its target, and a refusal answers the block again.
ACTIVITY_FORM_BLOCK_ID = "activity-form"


def render_activity_form_block(form: FT | None, error: str | None = None) -> FT:
    """An Activity form in its block, under the banner of the refusal it answers.

    ``form`` is ``None`` where the refusal leaves no form to show (an entity that
    is not the learner's).
    """
    return Div(
        render_error_banner(error) if error is not None else None,
        form,
        id=ACTIVITY_FORM_BLOCK_ID,
        cls="space-y-6",
    )


def category_select(stored: Domain | None, fill: FormFill = NO_FILL) -> FT:
    """The ``domain`` control of a form: no category, or one subject area.

    A select generated from the ``Domain`` enum would offer every member; a
    category is a subject area only (``Category``), and no choice is a choice.
    ``stored`` is the entity's category on an edit form; what a refused submit
    posted shows in its place.

    A stored value that is no category stays selected, labelled as such, so a
    save that leaves it alone is refused with the list and never clears it
    unasked. ``knowledge`` is the exception: it is what an entity holds when
    nobody chose, so it shows as no category.
    """
    posted = fill.values
    chosen = posted.get("domain") if posted is not None and "domain" in posted else stored
    if chosen == Domain.KNOWLEDGE.value:
        chosen = None
    areas = [area.value for area in Domain.subject_areas()]
    kept = [] if not chosen or chosen in areas else [str(chosen)]
    # boundary: fasthtml-elements — the select's HTML attributes, one of them Alpine's
    attrs: dict[str, Any] = {"name": "domain", "@input": "clearError('domain')"}
    return Select(
        Option("No category", value="", selected=not chosen),
        *(Option(f"{value} (not a category)", value=value, selected=True) for value in kept),
        *(Option(area, value=area, selected=area == chosen) for area in areas),
        **attrs,
    )


def render_activity_form(
    *,
    domain_slug: str,
    entity_name: str,
    request_model: type[BaseModel],
    operation: Literal["create", "edit"],
    sections: dict[str, dict[str, Any]],
    labels: dict[str, str] | None = None,
    help_texts: dict[str, str] | None = None,
    custom_widgets: dict[str, Any] | None = None,
    entity: Any = None,
    values: Mapping[str, Any] | None = None,
) -> Any:
    """Render an activity domain create or edit form with SKUEL conventions.

    ``entity`` is required when ``operation="edit"`` — its ``uid`` builds the
    action URL and its attributes auto-prefill the form (same extraction as
    ``FormGenerator.from_instance``). ``values`` overrides specific keys on top
    of that prefill — use it for fields with no 1:1 attribute on the entity
    (e.g. Principle's ``why_important``, which lives inside ``description``).
    """
    entity_slug = entity_name.lower()
    if operation == "create":
        action = f"/{domain_slug}/create"
        submit_label = f"Create {entity_name}"
        form_id = f"{entity_slug}-create-form"
    else:
        if entity is None:
            raise ValueError("entity is required when operation='edit'")
        action = f"/{domain_slug}/edit?uid={entity.uid}"
        submit_label = "Save Changes"
        form_id = f"{entity_slug}-edit-form"

    if values:
        unknown = set(values.keys()) - set(request_model.model_fields)
        if unknown:
            raise ValueError(
                f"values keys {sorted(unknown)} are not on {request_model.__name__}.model_fields"
            )

    common: dict[str, Any] = {
        "action": action,
        "method": "POST",
        "sections": sections,
        "labels": labels or {},
        "help_texts": help_texts or {},
        "custom_widgets": custom_widgets or {},
        "submit_label": submit_label,
        "form_attrs": {
            "id": form_id,
            "hx_post": action,
            "hx_target": f"#{ACTIVITY_FORM_BLOCK_ID}",
            "hx_swap": "outerHTML show:window:top",
            "hx_disabled_elt": "find button[type=submit]",
            "hx_disinherit": "*",
        },
    }

    if operation == "edit":
        prefill: dict[str, Any] = {
            field_name: val
            for field_name in request_model.model_fields
            if (val := getattr(entity, field_name, _MISSING)) is not _MISSING
        }
        if values:
            prefill.update(values)
        return FormGenerator.from_model(request_model, values=prefill, **common)

    if values is not None:
        return FormGenerator.from_model(request_model, values=dict(values), **common)

    return FormGenerator.from_model(request_model, **common)


__all__ = [
    "ACTIVITY_FORM_BLOCK_ID",
    "NO_FILL",
    "FormFill",
    "PickedEntity",
    "render_activity_form",
    "render_activity_form_block",
]
