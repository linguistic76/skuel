"""
RelativeOffset Helpers for the Vault Door
=========================================

An Activity Template's ``*_offset`` fields (Task, Goal, Habit, Event, Choice)
each hold a ``RelativeOffset``, which the persistence mapper stores as one JSON
property, ``{"days": 7, "hours": 0, "minutes": 0}``, and reads back as the
dataclass. ``authored_offset_to_jsonable`` reads an offset a vault file
authors into that same three-key shape.

``TEMPLATE_OFFSET_FIELDS`` names which fields those are, per EntityType — the
vault ingest door's preparer and validator read it rather than each keeping
its own list.
"""

from __future__ import annotations

import json

from core.models.enums.entity_enums import EntityType

# Which fields hold a RelativeOffset, per Activity Template type. THE list:
# the vault ingest door walks the row for the type it is preparing. PrincipleTemplate
# has no scheduling, hence the empty tuple — an explicit row, so the map
# enumerates all six types and cannot silently omit one.
TEMPLATE_OFFSET_FIELDS: dict[EntityType, tuple[str, ...]] = {
    EntityType.TASK_TEMPLATE: ("due_offset", "scheduled_offset", "recurrence_end_offset"),
    EntityType.GOAL_TEMPLATE: ("start_offset", "target_offset"),
    EntityType.HABIT_TEMPLATE: ("recurrence_end_offset",),
    EntityType.EVENT_TEMPLATE: ("event_offset", "recurrence_end_offset"),
    EntityType.CHOICE_TEMPLATE: ("decision_deadline_offset",),
    EntityType.PRINCIPLE_TEMPLATE: (),
}

# The keys a RelativeOffset is built from. An authored mapping carrying
# anything else is a typo whose value would be silently dropped to zero.
OFFSET_KEYS: frozenset[str] = frozenset({"days", "hours", "minutes"})


def authored_offset_to_jsonable(raw: object) -> dict[str, int] | None:
    """The canonical storage dict for a vault-authored offset, or None if unauthorable.

    The vault door's read of an authored ``due_offset: {days: 7}``. Returns the
    three-key dict the mapper stores for a ``RelativeOffset``, so an authored
    offset and a model's persist one shape; returns None for anything that is
    no such mapping — an int, a list, an unparseable string — and for a mapping
    carrying keys outside :data:`OFFSET_KEYS` or non-integer values, which
    would otherwise round-trip to a silent zero.

    None means "not authorable", never "absent": the caller checks for absence
    before calling. Ingestion leaves an unauthorable value verbatim so
    ``validate_entity_data`` owns the rejection and the author gets one
    actionable per-file message.
    """
    data: object = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError, TypeError:
            return None
    if not isinstance(data, dict):
        return None
    if not set(data).issubset(OFFSET_KEYS):
        return None
    parsed: dict[str, int] = {}
    for key in ("days", "hours", "minutes"):
        value = data.get(key, 0)
        if value is None:
            value = 0
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        parsed[key] = value
    return parsed
