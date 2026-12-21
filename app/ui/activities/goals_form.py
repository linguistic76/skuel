"""
Goal create / edit form
=======================

Wires the searchable cross-domain :class:`~ui.patterns.entity_picker.EntityPicker`
into FormGenerator-rendered Goal forms so users pick a parent goal instead of
typing a UID by hand.

Used by ``adapters/inbound/goals_ui.py`` (``GET /goals/create`` and
``GET /goals/edit``).
"""

from __future__ import annotations

from typing import Any

from core.models.goal.goal import Goal
from core.models.goal.goal_request import GoalCreateRequest, GoalUpdateRequest
from ui.patterns.activity_form_helper import (
    NO_FILL,
    FormFill,
    category_select,
    render_activity_form,
)

_CREATE_SECTIONS: dict[str, dict[str, Any]] = {
    "Basics": {
        "icon": "info",
        "accent": "blue",
        "fields": ["title", "description", "vision_statement"],
    },
    "Classification": {
        "icon": "tag",
        "accent": "violet",
        "fields": ["goal_type", "domain", "timeframe", "priority"],
    },
    "Measurement": {
        "icon": "ruler",
        "accent": "cyan",
        "fields": ["measurement_type", "target_value", "unit_of_measurement"],
    },
    "Timeline": {
        "icon": "calendar",
        "accent": "amber",
        "fields": ["start_date", "target_date"],
    },
    "Motivation": {
        "icon": "flame",
        "accent": "rose",
        "fields": ["why_important", "success_criteria"],
    },
    "Hierarchy": {
        "icon": "git-branch",
        "accent": "emerald",
        "fields": ["parent_goal_uid", "progress_weight"],
    },
}

# parent_goal_uid intentionally absent: GoalUpdateRequest doesn't accept it.
_EDIT_SECTIONS: dict[str, dict[str, Any]] = {
    "Basics": {
        "icon": "info",
        "accent": "blue",
        "fields": ["title", "description", "vision_statement"],
    },
    "Classification": {
        "icon": "tag",
        "accent": "violet",
        "fields": ["goal_type", "domain", "timeframe", "priority", "status"],
    },
    "Measurement": {
        "icon": "ruler",
        "accent": "cyan",
        "fields": ["measurement_type", "target_value", "unit_of_measurement"],
    },
    "Timeline": {"icon": "calendar", "accent": "amber", "fields": ["target_date"]},
    "Motivation": {
        "icon": "flame",
        "accent": "rose",
        "fields": ["why_important", "success_criteria"],
    },
}

_FIELD_LABELS: dict[str, str] = {
    "title": "Title",
    "description": "Description",
    "vision_statement": "Long-term vision",
    "goal_type": "Type",
    "domain": "Category",
    "timeframe": "Timeframe",
    "priority": "Priority",
    "status": "Status",
    "measurement_type": "Measurement type",
    "target_value": "Target value",
    "unit_of_measurement": "Unit",
    "start_date": "Start date",
    "target_date": "Target date",
    "why_important": "Why this matters",
    "success_criteria": "Success criteria",
    "parent_goal_uid": "Parent goal",
    "progress_weight": "Progress weight",
}

_FIELD_HELP: dict[str, str] = {
    "vision_statement": "What does success look like long-term?",
    "parent_goal_uid": "Make this a subgoal of a larger goal.",
    "progress_weight": "How much this subgoal contributes to its parent (1.0 = equal weight).",
    "why_important": "Why is achieving this goal meaningful to you?",
    "success_criteria": "How will you know you've succeeded?",
}


def GoalCreateForm(fill: FormFill = NO_FILL) -> Any:
    """Render the Goal create form with EntityPicker for the parent-goal UID;
    ``fill`` carries what a refused submit posted.

    List-typed fields (``required_knowledge_uids``, ``supporting_habit_uids``,
    ``supporting_principle_uids``, ``potential_obstacles``, ``strategies``, ``tags``)
    are intentionally omitted — UID-list relationships belong on the detail-page
    relationship picker, and free-text list fields hit the FormGenerator list
    bug.
    """
    return render_activity_form(
        domain_slug="goals",
        entity_name="Goal",
        request_model=GoalCreateRequest,
        operation="create",
        sections=_CREATE_SECTIONS,
        labels=_FIELD_LABELS,
        help_texts=_FIELD_HELP,
        custom_widgets={
            "parent_goal_uid": fill.picker("parent_goal_uid", "goal"),
            "domain": category_select(None, fill),
        },
        values=fill.values,
    )


def GoalEditForm(goal: Goal, fill: FormFill = NO_FILL) -> Any:
    """Render the Goal edit form prefilled from an existing goal; ``fill.values`` are
    what a refused submit posted, shown in place of the stored values.

    GoalUpdateRequest exposes no cross-domain single-UID fields, so no
    EntityPicker widgets are wired here.
    """
    return render_activity_form(
        domain_slug="goals",
        entity_name="Goal",
        request_model=GoalUpdateRequest,
        operation="edit",
        sections=_EDIT_SECTIONS,
        labels=_FIELD_LABELS,
        help_texts=_FIELD_HELP,
        custom_widgets={"domain": category_select(goal.domain, fill)},
        entity=goal,
        values=fill.values,
    )


__all__ = ["GoalCreateForm", "GoalEditForm"]
