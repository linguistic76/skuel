"""
Event create / edit form
========================

FormGenerator-rendered Event forms used by ``adapters/inbound/events_ui.py``
(``GET /events/create`` and ``GET /events/edit``).

Wires the searchable cross-domain :class:`~ui.patterns.entity_picker.EntityPicker`
for the two single-UID fields on EventCreateRequest / EventUpdateRequest:

- ``reinforces_habit_uid`` — habit this event reinforces
- ``milestone_celebration_for_goal`` — goal milestone being celebrated

List-typed cross-domain fields (``practices_knowledge_uids``, ``executes_tasks``,
``attendee_emails``, ``tags``) are intentionally omitted; assign those via the
detail-page relationship picker.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fasthtml.common import Option

from core.models.enums.scheduling_enums import RecurrencePattern
from core.models.event.event import Event
from core.models.event.event_request import EventCreateRequest, EventUpdateRequest
from ui.forms import Select
from ui.patterns.activity_form_helper import NO_FILL, FormFill, render_activity_form

if TYPE_CHECKING:
    from fasthtml.common import FT

_CREATE_SECTIONS: dict[str, dict[str, Any]] = {
    "Basics": {"icon": "info", "accent": "blue", "fields": ["title", "description"]},
    "Scheduling": {
        "icon": "calendar",
        "accent": "amber",
        "fields": [
            "event_date",
            "start_time",
            "end_time",
            "recurrence_pattern",
            "recurrence_end_date",
        ],
    },
    "Type & Priority": {
        "icon": "tag",
        "accent": "violet",
        "fields": ["event_type", "priority"],
    },
    "Location": {
        "icon": "map-pin",
        "accent": "emerald",
        "fields": ["location", "is_online", "meeting_url"],
    },
    "Attendees": {"icon": "users", "accent": "cyan", "fields": ["max_attendees"]},
    "Reminder": {"icon": "bell", "accent": "rose", "fields": ["reminder_minutes"]},
    "Connections": {
        "icon": "link-2",
        "accent": "violet",
        "fields": ["reinforces_habit_uid", "milestone_celebration_for_goal"],
    },
    "Tracking": {
        "icon": "check-circle",
        "accent": "emerald",
        "fields": ["habit_completion_quality", "knowledge_retention_check"],
    },
}

_EDIT_SECTIONS: dict[str, dict[str, Any]] = {
    "Basics": {"icon": "info", "accent": "blue", "fields": ["title", "description"]},
    "Scheduling": {
        "icon": "calendar",
        "accent": "amber",
        "fields": ["event_date", "start_time", "end_time"],
    },
    "Type & Priority": {
        "icon": "tag",
        "accent": "violet",
        "fields": ["event_type", "status", "priority"],
    },
    "Location": {
        "icon": "map-pin",
        "accent": "emerald",
        "fields": ["location", "is_online", "meeting_url"],
    },
    "Reminder": {"icon": "bell", "accent": "rose", "fields": ["reminder_minutes"]},
    "Connections": {
        "icon": "link-2",
        "accent": "violet",
        "fields": ["reinforces_habit_uid", "milestone_celebration_for_goal"],
    },
    "Tracking": {
        "icon": "check-circle",
        "accent": "emerald",
        "fields": ["habit_completion_quality", "knowledge_retention_check"],
    },
}

_FIELD_LABELS: dict[str, str] = {
    "title": "Title",
    "description": "Description",
    "event_date": "Date",
    "start_time": "Start time",
    "end_time": "End time",
    "recurrence_pattern": "Recurrence",
    "recurrence_end_date": "Recurrence end date",
    "event_type": "Event type",
    "status": "Status",
    "priority": "Priority",
    "location": "Location",
    "is_online": "Online event",
    "meeting_url": "Meeting URL",
    "max_attendees": "Max attendees",
    "reminder_minutes": "Reminder (minutes before)",
    "reinforces_habit_uid": "Habit reinforced",
    "milestone_celebration_for_goal": "Milestone for goal",
    "habit_completion_quality": "Habit completion quality (1-5)",
    "knowledge_retention_check": "Knowledge retention check",
}

_FIELD_HELP: dict[str, str] = {
    "meeting_url": "Required when 'Online event' is checked.",
    "reminder_minutes": "How long before the event to remind you (0–10080 / one week).",
    "reinforces_habit_uid": "Link this event to a habit it reinforces.",
    "milestone_celebration_for_goal": "Link this event to a goal milestone it celebrates.",
    "habit_completion_quality": "If this completes a habit, rate the quality 1-5.",
    "knowledge_retention_check": "Mark if this event tests retention of knowledge.",
}


def _pickers(fill: FormFill) -> dict[str, FT]:
    """The two single-UID pickers, each holding ``fill``'s selection for its field."""
    return {
        "reinforces_habit_uid": fill.picker("reinforces_habit_uid", "habit"),
        "milestone_celebration_for_goal": fill.picker("milestone_celebration_for_goal", "goal"),
    }


def _recurrence_select(selected: object = None) -> FT:
    """Recurrence dropdown without duplicate blank and ``none`` choices.

    The empty option submits ``""`` (parsed as ``None``); repeating choices come
    from ``RecurrencePattern`` excluding ``NONE``.
    """
    normalized = selected.value if isinstance(selected, RecurrencePattern) else selected
    is_one_time = not normalized or str(normalized) == RecurrencePattern.NONE.value
    options = [
        Option("Does not repeat", value="", selected=is_one_time),
        *(
            Option(
                str(member.value),
                value=member.value,
                selected=(not is_one_time and str(member.value) == str(normalized)),
            )
            for member in RecurrencePattern
            if member is not RecurrencePattern.NONE
        ),
    ]
    return Select(
        *options,
        cls="",
        full_width=True,
        help_text=None,
        error_text=None,
        compact=False,
        name="recurrence_pattern",
        **{"@input": "clearError('recurrence_pattern')"},
    )


def EventCreateForm(fill: FormFill = NO_FILL) -> Any:
    """Render the Event create form with EntityPicker for cross-domain UIDs; ``fill``
    carries what a refused submit posted."""
    return render_activity_form(
        domain_slug="events",
        entity_name="Event",
        request_model=EventCreateRequest,
        operation="create",
        sections=_CREATE_SECTIONS,
        labels=_FIELD_LABELS,
        help_texts=_FIELD_HELP,
        custom_widgets={
            **_pickers(fill),
            "recurrence_pattern": _recurrence_select((fill.values or {}).get("recurrence_pattern")),
        },
        values=fill.values,
    )


def EventEditForm(event: Event, fill: FormFill = NO_FILL) -> Any:
    """Render the Event edit form prefilled from an existing event.

    Args:
        event: Event being edited (UID context + field prefill).
        fill: The pickers' selections — the habit and goal the event's
            ``REINFORCES_HABIT`` / ``CELEBRATES_GOAL`` edges name (graph-native, not
            properties on the event), or the ones a refused submit posted — and that
            submit's values, shown in place of the stored ones.
    """
    return render_activity_form(
        domain_slug="events",
        entity_name="Event",
        request_model=EventUpdateRequest,
        operation="edit",
        sections=_EDIT_SECTIONS,
        labels=_FIELD_LABELS,
        help_texts=_FIELD_HELP,
        entity=event,
        custom_widgets=_pickers(fill),
        values=fill.values,
    )


__all__ = ["EventCreateForm", "EventEditForm"]
