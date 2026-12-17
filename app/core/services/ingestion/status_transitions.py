"""
Ingest-door status transitions — the vault's half of ADR-087.
=============================================================

The app's update chokepoints decide a status transition *by* the write
(``backend.update_with_status_guard``): the statement takes the node's
write-lock, reads the prior status, applies the stamp or clears it, and returns
the prior so the service can derive its verdicts. The vault doors do not go
through that primitive — they ``MERGE`` in bulk — so the same three jobs are
reassembled here from the prior status the bulk upsert now returns
(``IngestionResult.prior_status_by_uid``):

1. **the completion event** on a genuine transition — prior not ``completed``,
   new status ``completed`` — and **the reopen event** on the mirror transition
   (prior ``completed``, resulting status not), for the domains that have one;
2. **the stamp-clear** on any entity the write leaves NOT completed while a
   completion stamp sits on it. That is the mirror transition (prior
   ``completed``, new status not) *and* the file authored open-beside-a-stamp,
   which has no prior at all to transition from — the stamp's invariant is
   "non-null exactly when the entity is completed", and a create can break it
   just as an edit can;
3. nothing at all for a repeat, which is what makes a ``--force`` re-ingest of
   a vault full of already-completed files silent.

Only the five stamping domains have a completion field (``COMPLETION_FIELDS``),
and only three of them have an entity-completion event: ``HabitCompleted`` is a
logged daily *occurrence* and ``ChoiceMade`` is the DRAFT→ACTIVE *decide*
moment, neither of which is the entity retiring. Habit and Choice therefore get
the stamp-clear and no event — inventing one with no subscribers would be
staged bloat, not a fix. Two reopen events exist. ``TaskReopened``'s subscriber is
context invalidation, so a cached context refreshes after a task reopened in
Obsidian as after one reopened in the app (goal progress hears every vault task
change through ``GoalContributionsChanged``, which the ingest door publishes for each
task and event it persists). ``GoalReopened`` has that subscriber too, and goal
progress, which gives a reopened goal the figure its measure names.

The classification reads the prepared file dicts — parsed YAML, so a status may be
absent, null or a string. The events are built from each entity as the graph holds it
after the write, read back as its model, so every value they read is already its
field's type.

See: /docs/decisions/ADR-087-status-guarded-conditional-writes.md,
     /docs/roadmap/done/vault-task-door-no-events.md
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from core.events import (
    BaseEvent,
    CalendarEventCompleted,
    GoalAchieved,
    GoalReopened,
    TaskCompleted,
    TaskReopened,
)
from core.models.entity import Entity
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.task.task import Task
from core.models.type_hints import UserUID
from core.models.user_owned_entity import UserOwnedEntity
from core.services.completion_stamp import COMPLETION_FIELDS, completion_moment
from core.utils.timestamp_helpers import as_stored_clock, as_utc, day_of, parse_stamp
from core.utils.zone_context import current_zone

__all__ = [
    "COMPLETION_EVENT_TYPES",
    "REOPEN_EVENT_TYPES",
    "IngestStatusTransitions",
    "build_completion_events",
    "build_reopen_events",
    "classify_ingest_status_transitions",
]

_COMPLETED = EntityStatus.COMPLETED.value


@dataclass(frozen=True)
class IngestStatusTransitions:
    """What one persisted batch's status changes oblige the door to do.

    ``stamp_clear_uids`` are the entities left holding a completion stamp while
    NOT completed — the invariant is "non-null exactly when the entity is
    completed", so the stamp has to go. ``completed_uids`` are the ones that
    transitioned INTO completed and owe a domain event; ``reopened_uids`` the ones
    that transitioned OUT of it (prior ``completed``, resulting status not) and owe
    the reopen event where the domain has one — always a subset of
    ``stamp_clear_uids``. A goal is listed there only when the status the file
    leaves it holding is a working one: a goal moved to a terminal status keeps its
    figure as its record, as at ``update_goal``, and a file that erases the status
    names nowhere for the goal to have gone. All are empty for a batch that changed
    no entity's completion state — the ordinary case, and the one a ``--force``
    re-ingest must produce.

    The events are built separately (:func:`build_completion_events`) because
    they describe the entity as PERSISTED, which needs a read the classification
    itself cannot do. ``authored_days`` holds, for a completed entity whose file
    authors its moment stamp (``completed_at``) as a calendar day, that day: the
    model reads a stored bare day as the stored clock's midnight, and the event
    reports the day's first instant in the owner's zone, as every authored day is
    read at this door.
    """

    stamp_clear_uids: tuple[str, ...] = ()
    completed_uids: tuple[str, ...] = ()
    reopened_uids: tuple[str, ...] = ()
    authored_days: Mapping[str, date] = field(default_factory=dict)


def classify_ingest_status_transitions(
    entity_type: EntityType,
    # boundary: prepared ingestion entity dicts are genuinely heterogeneous —
    # parsed YAML frontmatter plus the preparer's injected keys. This is the
    # type both doors already hand to every other post-persist step.
    entities: list[dict[str, Any]],
    prior_status_by_uid: Mapping[str, str | None],
) -> IngestStatusTransitions:
    """Derive the completion events and stamp-clears one persisted batch owes.

    The clear is decided from the status the entity ENDS UP holding, not from a
    transition, because the file that strands a stamp most cheaply is one that
    never transitions: a brand-new file authored ``status: in_progress`` beside
    a leftover ``completion_date:`` has no prior at all, so there is nothing for
    a transition to be measured against. What both shapes share — that file and
    a file edited out of ``completed`` — is that the entity is left not
    completed while a stamp sits on it.

    Args:
        entity_type: The domain being ingested. Types with no completion field
            (everything outside the five stamping domains) yield nothing.
        entities: The dicts that were just persisted, exactly as the upsert saw
            them — ``status`` is the NEW status, and its ABSENCE as a key is
            distinct from its presence holding ``None`` (see the loop).
        prior_status_by_uid: What each node's status was before the write, from
            ``IngestionResult.prior_status_by_uid``. A uid absent from the map is
            treated as having no prior status (the shape a create produces), so a
            file the write created and declares completed still cascades.

    Returns:
        The batch's :class:`IngestStatusTransitions`. Never raises: an entity
        with no uid, or one whose status is unreadable, is simply not a
        transition.
    """
    if entity_type not in COMPLETION_FIELDS:
        return IngestStatusTransitions()

    stamp_field = COMPLETION_FIELDS[entity_type]
    stamp_clear: list[str] = []
    completed: list[str] = []
    reopened: list[str] = []
    authored_days: dict[str, date] = {}
    for entity in entities:
        uid = entity.get("uid")
        if not uid:
            continue
        uid = str(uid)
        # Presence, not truthiness: the upsert's ``SET n += props`` writes
        # whatever key the file declares, and a null value REMOVES the stored
        # property. So an absent ``status:`` key leaves the stored status alone
        # — the entity keeps whatever it held — while a present-but-empty one
        # (``status:`` / ``status: none``, both of which the ingest validator
        # deliberately admits as absence) deletes it, leaving an entity that is
        # definitively no longer completed. This is where the ingest door's
        # reading legitimately differs from ``is_reopen_transition``: there a
        # null status means "not changing the status", here it means "erase it".
        declares_status = "status" in entity
        new_status = _status_of(entity.get("status"))
        prior_status = prior_status_by_uid.get(uid)
        resulting_status = new_status if declares_status else prior_status
        if new_status == _COMPLETED and prior_status != _COMPLETED:
            completed.append(uid)
            authored = parse_stamp(entity.get(stamp_field))
            if entity_type in _MOMENT_STAMPED and type(authored) is date:
                authored_days[uid] = authored
        elif resulting_status != _COMPLETED and (
            # Either the entity is leaving ``completed`` — so whatever stamp
            # that completion left has to go with it — or this write just put a
            # stamp on it. Anything else has no stamp this door is answerable
            # for, and listing it would carry a whole ordinary sync to a write
            # that could only no-op. (A node with no stamp at all matches
            # nothing in the clear, so an over-listed uid is harmless, not free.)
            prior_status == _COMPLETED or entity.get(stamp_field) is not None
        ):
            stamp_clear.append(uid)
            if prior_status == _COMPLETED and (
                entity_type is not EntityType.GOAL or _is_working_status(resulting_status)
            ):
                reopened.append(uid)

    return IngestStatusTransitions(
        tuple(stamp_clear), tuple(completed), tuple(reopened), authored_days
    )


#: The domains with an entity-completion event. Habit and Choice stamp a completion
#: and announce none.
COMPLETION_EVENT_TYPES: frozenset[EntityType] = frozenset(
    {EntityType.TASK, EntityType.GOAL, EntityType.EVENT}
)

#: The domains with a reopen event.
REOPEN_EVENT_TYPES: frozenset[EntityType] = frozenset({EntityType.TASK, EntityType.GOAL})

#: The domains whose completion stamp is a moment (``completed_at``), not a day.
_MOMENT_STAMPED: frozenset[EntityType] = frozenset(
    {EntityType.EVENT, EntityType.HABIT, EntityType.CHOICE}
)


def build_reopen_events(
    entity_type: EntityType,
    reopened_uids: tuple[str, ...],
    persisted_by_uid: Mapping[str, Entity],
) -> tuple[BaseEvent, ...]:
    """Build the reopen events a classified batch owes, from the entities as persisted.

    Mirrors the update chokepoints' reopen publishes (``TasksCoreService.update_task``'s
    ``TaskReopened``, ``GoalsCoreService.update_goal``'s ``GoalReopened``), so an entity
    reopened in Obsidian reaches the same subscribers as one reopened in the app. A
    reopen records no moment, so the event carries none of the file's dates. A goal
    the classification lists is announced only while the goal as persisted holds a
    status that is not terminal, so a goal another writer archived or completed
    between the upsert and this read keeps its figure. A uid with no persisted entity
    is skipped, as in :func:`build_completion_events`.
    """
    if entity_type not in REOPEN_EVENT_TYPES:
        return ()
    events: list[BaseEvent] = []
    for uid in reopened_uids:
        entity = persisted_by_uid.get(uid)
        if entity is None:
            continue
        user_uid = UserUID(_owner_of(entity))
        if entity_type is EntityType.TASK:
            events.append(TaskReopened(task_uid=uid, user_uid=user_uid))
        elif not entity.status.is_terminal():
            events.append(GoalReopened(goal_uid=uid, user_uid=user_uid))
    return tuple(events)


def _is_working_status(value: str | None) -> bool:
    """Whether a status names one that is not terminal. An absent or unknown status is
    not one: a goal reopen is announced only when the file says where the goal went."""
    if value is None:
        return False
    try:
        return not EntityStatus(value).is_terminal()
    except ValueError:
        return False


def build_completion_events(
    entity_type: EntityType,
    completed_uids: tuple[str, ...],
    persisted_by_uid: Mapping[str, Entity],
    authored_days: Mapping[str, date] | None = None,
) -> tuple[BaseEvent, ...]:
    """Build the completion events a classified batch owes, from the entities as persisted.

    ``persisted_by_uid`` holds each entity read back AFTER the upsert, as its model,
    which is the only honest source: the upsert merges (``SET n += props``), so the
    file payload is a subset of what the node ends up holding and an event built from
    it would report a task as neither overdue nor timed while the persisted task
    carries both.

    Mirrors each domain's born-completed create-door publish
    (``*CoreService._publish_born_completed``) so the vault door and the create
    door announce a completion identically. Habit and Choice yield nothing: their
    events (``HabitCompleted`` — a daily occurrence, ``ChoiceMade`` — the decide
    moment) describe different moments than the entity retiring.

    A uid with no persisted entity is skipped rather than guessed at: it means the
    node vanished between the write and this read, and an event about an entity
    that is gone has nobody to serve. ``authored_days`` is the classification's
    (:class:`IngestStatusTransitions`): a day it holds for a uid is that entity's
    completion stamp.
    """
    if entity_type not in COMPLETION_EVENT_TYPES:
        return ()
    events: list[BaseEvent] = []
    for uid in completed_uids:
        entity = persisted_by_uid.get(uid)
        if entity is None:
            continue
        event = _completion_event(entity_type, uid, entity, (authored_days or {}).get(uid))
        if event is not None:
            events.append(event)
    return tuple(events)


def _completion_event(
    entity_type: EntityType, uid: str, entity: Entity, authored_day: date | None
) -> BaseEvent | None:
    """Build one domain completion event from the entity as persisted.

    ``occurred_at`` carries the entity's own completion stamp, which is what lets
    a historical vault line report the day it happened rather than the ingest
    moment.
    """
    user_uid = UserUID(_owner_of(entity))
    occurred_at = completion_moment(authored_day or _stamp_of(entity_type, entity), current_zone())

    if isinstance(entity, Task):
        due_date = entity.due_date
        actual_minutes = entity.actual_minutes
        return TaskCompleted(
            task_uid=uid,
            user_uid=user_uid,
            completion_time_seconds=actual_minutes * 60 if actual_minutes is not None else None,
            # Measured against the completion moment, not today: a task
            # completed on time last March must not be announced overdue purely
            # because March has passed (the overdue branch APPENDS an insight).
            was_overdue=due_date < day_of(occurred_at, current_zone()) if due_date else False,
            occurred_at=occurred_at,
        )
    if isinstance(entity, Goal):
        return GoalAchieved(
            goal_uid=uid,
            user_uid=user_uid,
            # created_at → the completion moment, which is what the create door
            # measures too (there the two dates are the same moment). Measuring
            # to *now* instead would contradict this event's own occurred_at.
            # Floored at 0: a goal whose file authors no created_at is stamped
            # with the ingest moment, so a backdated achievement would otherwise
            # report a negative span — and the calibration handler reads a
            # negative ratio as "ahead of schedule". Zero is what the create door
            # reports for the same shape: no observed time in SKUEL.
            actual_duration_days=max((as_utc(occurred_at) - as_utc(entity.created_at)).days, 0),
            occurred_at=occurred_at,
        )
    if isinstance(entity, Event):
        return CalendarEventCompleted(
            event_uid=uid,
            user_uid=user_uid,
            completion_date=entity.event_date or day_of(occurred_at, current_zone()),
            # Honestly None on this door, as at the update chokepoint: the score
            # is owned by the progress / habit-completion services.
            quality_score=None,
            occurred_at=occurred_at,
        )
    return None


def _owner_of(entity: Entity) -> str:
    """The uid of the user who owns the entity; empty for one no user owns."""
    return entity.user_uid if isinstance(entity, UserOwnedEntity) and entity.user_uid else ""


def _stamp_of(entity_type: EntityType, entity: Entity) -> date | datetime | None:
    """The domain's completion stamp (``COMPLETION_FIELDS`` names the field).

    Task and Goal stamp a calendar date, which :func:`completion_moment` widens to the
    first instant of that day in the zone; the datetime domains stamp a moment, read
    here on the stored clock, the naive form ``occurred_at`` takes.
    """
    stamp = getattr(entity, COMPLETION_FIELDS[entity_type])
    if isinstance(stamp, datetime):
        return as_stored_clock(stamp)
    return stamp if isinstance(stamp, date) else None


def _status_of(value: Any) -> str | None:  # boundary: parsed YAML value
    """The canonical status string, or ``None`` when the entity declares none."""
    if isinstance(value, EntityStatus):
        return value.value
    if isinstance(value, str) and value:
        return value
    return None
