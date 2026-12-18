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

The classification reads the prepared file dicts: parsed YAML, so a status may be
absent, null or a string. The events are built from typed rows read back from the
graph after the write (``COMPLETION_ROWS``, ``REOPEN_ROWS``), each holding only the
fields its event reads. An entity whose node holds a value one of those fields
refuses has no row and no event; the rest of its batch is announced.

See: /docs/decisions/ADR-087-status-guarded-conditional-writes.md,
     /docs/roadmap/done/vault-task-door-no-events.md
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from types import MappingProxyType
from typing import Any

from core.events import (
    BaseEvent,
    CalendarEventCompleted,
    GoalAchieved,
    GoalReopened,
    TaskCompleted,
    TaskReopened,
)
from core.ingestion.ingestion_types import (
    CompletionRow,
    EventCompletionRow,
    GoalAchievementRow,
    GoalReopenRow,
    ReopenRow,
    TaskCompletionRow,
    TaskReopenRow,
)
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.services.completion_stamp import COMPLETION_FIELDS, completion_moment
from core.utils.timestamp_helpers import as_stored_clock, as_utc, day_of, instant_of
from core.utils.zone_context import current_zone

__all__ = [
    "COMPLETION_ROWS",
    "REOPEN_ROWS",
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
    ``stamp_clear_uids``. All are empty for a batch that changed no entity's
    completion state — the ordinary case, and the one a ``--force`` re-ingest must
    produce.

    The events are built separately (:func:`build_completion_events`) because
    they describe the entity as PERSISTED, which needs a read the classification
    itself cannot do.
    """

    stamp_clear_uids: tuple[str, ...] = ()
    completed_uids: tuple[str, ...] = ()
    reopened_uids: tuple[str, ...] = ()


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
            if prior_status == _COMPLETED:
                reopened.append(uid)

    return IngestStatusTransitions(tuple(stamp_clear), tuple(completed), tuple(reopened))


#: The row each domain's completion event is built from: the fields it reads of the
#: entity as PERSISTED, fetched back from the graph after the write. The file payload
#: is only the half the file happens to declare (``SET n += props`` keeps every
#: property the frontmatter omits, so a file that changes nothing but ``status`` still
#: leaves a due date and an elapsed duration standing on the node). Habit and Choice
#: stamp a completion and announce none, so they have no row.
COMPLETION_ROWS: Mapping[EntityType, type[CompletionRow]] = MappingProxyType(
    {
        EntityType.TASK: TaskCompletionRow,
        EntityType.GOAL: GoalAchievementRow,
        EntityType.EVENT: EventCompletionRow,
    }
)


#: The row each domain's reopen event is built from — Task and Goal have one. A
#: goal's holds its status too: only a return to a working status is a goal reopen.
REOPEN_ROWS: Mapping[EntityType, type[ReopenRow]] = MappingProxyType(
    {EntityType.TASK: TaskReopenRow, EntityType.GOAL: GoalReopenRow}
)


def build_reopen_events(
    reopened_uids: tuple[str, ...], rows: Mapping[str, ReopenRow]
) -> tuple[BaseEvent, ...]:
    """Build the reopen events a classified batch owes, from PERSISTED state.

    Mirrors the update chokepoints' reopen publishes (``TasksCoreService.update_task``'s
    ``TaskReopened``, ``GoalsCoreService.update_goal``'s ``GoalReopened``), so an entity
    reopened in Obsidian reaches the same subscribers as one reopened in the app. A
    reopen records no moment, so the event carries none of the file's dates. A goal
    moved out of completed to a terminal status (cancelled, archived, failed) is not
    reopened, as at ``update_goal``, and neither is one whose node holds no status: the
    reopen is announced only when the node says where the goal went. A uid with no row
    is skipped, as in :func:`build_completion_events`.
    """
    events: list[BaseEvent] = []
    for uid in reopened_uids:
        row = rows.get(uid)
        if row is None:
            continue
        if isinstance(row, TaskReopenRow):
            events.append(TaskReopened(task_uid=uid, user_uid=row.user_uid))
        elif row.status is not None and not row.status.is_terminal():
            events.append(GoalReopened(goal_uid=uid, user_uid=row.user_uid))
    return tuple(events)


def build_completion_events(
    completed_uids: tuple[str, ...], rows: Mapping[str, CompletionRow]
) -> tuple[tuple[BaseEvent, ...], tuple[str, ...]]:
    """Build the completion events a classified batch owes, from PERSISTED state.

    Answers the events, and the uids of the entities no event could be built for.

    ``rows`` holds each entity's completion row (:data:`COMPLETION_ROWS`) read back
    AFTER the upsert, which is the only honest source: the upsert merges
    (``SET n += props``), so the file payload is a subset of what the node ends up
    holding and an event built from it would report a task as neither overdue nor
    timed while the persisted task carries both.

    Mirrors each domain's born-completed create-door publish
    (``*CoreService._publish_born_completed``) so the vault door and the create
    door announce a completion identically.

    A uid with no row is skipped rather than guessed at: its node vanished between
    the write and this read, and an event about an entity that is gone has nobody to
    serve; or its node holds a value the event cannot be built from, which the read
    named and logged.

    A row whose day or moment lies at the calendar's edge (``completion_date:
    9999-12-31``: the day has no end the calendar can hold; a stamp within its
    offset of year 1 or year 9999) has no moment an event can carry. That entity's
    uid is answered beside the events, once, and the rest of the batch is built.
    """
    events: list[BaseEvent] = []
    beyond_the_calendar: list[str] = []
    for uid in completed_uids:
        row = rows.get(uid)
        if row is None:
            continue
        try:
            events.append(_completion_event(uid, row))
        except OverflowError:
            beyond_the_calendar.append(uid)
    return tuple(events), tuple(dict.fromkeys(beyond_the_calendar))


def _completion_event(uid: str, row: CompletionRow) -> BaseEvent:
    """Build one domain completion event from the entity's completion row.

    ``occurred_at`` carries the entity's own completion stamp, which is what lets
    a historical vault line report the day it happened rather than the ingest
    moment. A calendar day (Task and Goal stamp one; an Event's ``completed_at``
    may hold one) is its first instant in the current zone — the vault owner's,
    under the sync's zone scope.

    Raises:
        OverflowError: a day or moment of the row lies at the calendar's edge, so
            the moment the event would carry is outside it.
    """
    zone = current_zone()
    if isinstance(row, TaskCompletionRow):
        occurred_at = completion_moment(row.completion_date, zone)
        return TaskCompleted(
            task_uid=uid,
            user_uid=row.user_uid,
            completion_time_seconds=(
                row.actual_minutes * 60 if row.actual_minutes is not None else None
            ),
            # Measured against the completion moment, not today: a task
            # completed on time last March must not be announced overdue purely
            # because March has passed (the overdue branch APPENDS an insight).
            was_overdue=row.due_date < day_of(occurred_at, zone) if row.due_date else False,
            occurred_at=occurred_at,
        )
    if isinstance(row, GoalAchievementRow):
        occurred_at = completion_moment(row.achieved_date, zone)
        created_at = instant_of(row.created_at, zone)
        return GoalAchieved(
            goal_uid=uid,
            user_uid=row.user_uid,
            # created_at → the completion moment, which is what the create door
            # measures too (there the two dates are the same moment). Measuring
            # to *now* instead would contradict this event's own occurred_at.
            # Floored at 0: a goal whose file authors no created_at is stamped
            # with the ingest moment, so a backdated achievement would otherwise
            # report a negative span — and the calibration handler reads a
            # negative ratio as "ahead of schedule". Zero is what the create door
            # reports for the same shape: no observed time in SKUEL.
            actual_duration_days=(
                max((as_utc(occurred_at) - created_at).days, 0) if created_at else None
            ),
            occurred_at=occurred_at,
        )
    occurred_at = completion_moment(_on_stored_clock(row.completed_at, zone), zone)
    return CalendarEventCompleted(
        event_uid=uid,
        user_uid=row.user_uid,
        completion_date=row.event_date or day_of(occurred_at, zone),
        # Honestly None on this door, as at the update chokepoint: the score
        # is owned by the progress / habit-completion services.
        quality_score=None,
        occurred_at=occurred_at,
    )


def _on_stored_clock(stamp: datetime | date | None, zone: tzinfo) -> datetime | None:
    """A completion moment as the naive stored-clock datetime ``occurred_at`` takes.

    A moment reads as the instant it names, whatever offset it was stored with; a
    calendar day is its first instant in ``zone``, as ``completion_moment`` widens
    one. ``None`` stays ``None``.
    """
    moment = instant_of(stamp, zone)
    return as_stored_clock(moment) if moment is not None else None


def _status_of(value: Any) -> str | None:  # boundary: parsed YAML value
    """The canonical status string, or ``None`` when the entity declares none."""
    if isinstance(value, EntityStatus):
        return value.value
    if isinstance(value, str) and value:
        return value
    return None
