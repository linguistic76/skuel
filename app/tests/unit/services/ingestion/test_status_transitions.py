"""
The vault door's ADR-087 status contract — classification + event shape (arc PR-3).
===================================================================================

The bulk upsert ``MERGE``s instead of going through
``update_with_status_guard``, so the primitive's prior-dependent jobs are
reassembled from the prior status the upsert returns. These tests pin the
derivation itself; ``tests/integration/test_vault_door_status_transitions.py``
drives it through the real ingestion doors against a real graph.

The derivation is two steps, and the split is the point: classification says
WHICH entities transitioned, and the event is built from the entity as
PERSISTED — the upsert merges, so the file payload is only the half the file
happens to declare. The builders take the typed rows the post-write read answers
(``COMPLETION_ROWS``, ``REOPEN_ROWS``); how each stored shape becomes a row is
held by ``tests/unit/adapters/test_post_write_rows.py``.

Pinned here:

- a file that arrives ``completed`` over a node that was not is a transition; a
  repeat (prior already ``completed``) is not — the ``--force`` guarantee;
- the mirror: prior ``completed``, new status not, clears the stamp and is a
  reopen (``TaskReopened`` for a task) — including a
  present-but-null status, which ERASES the stored one, and excluding an absent
  status key, which writes nothing;
- the clear is decided from the status the entity ENDS UP holding, so a file
  authored open beside a ``completion_date:`` line loses that stamp on its FIRST
  ingest, where there is no prior and therefore no transition to read;
- an entity with no stamp to lose is never listed, so an ordinary sync carries
  nothing to a write that could only no-op;
- ``occurred_at`` carries the entity's own authored completion stamp, so a
  historical vault line reports the day it happened;
- Habit and Choice get the stamp-clear and no event (``HabitCompleted`` is a
  daily occurrence, ``ChoiceMade`` is the decide moment — neither is the entity
  retiring);
- domains with no completion field (Principle, Ku) derive nothing at all.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from core.events import (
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
    TaskCompletionRow,
    TaskReopenRow,
)
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.type_hints import UserUID
from core.services.completion_stamp import COMPLETION_FIELDS
from core.services.ingestion.status_transitions import (
    COMPLETION_ROWS,
    REOPEN_ROWS,
    build_completion_events,
    build_reopen_events,
    classify_ingest_status_transitions,
)
from core.utils.timestamp_helpers import as_utc
from core.utils.zone_context import zone_scope
from tests.helpers.laptop_clock import laptop_wall

# An authored day widens to its first instant in the owner's zone (the laptop's,
# on the default), held on the stored (UTC) clock — laptop_wall builds it.
pytestmark = pytest.mark.usefixtures("laptop_zone")

OWNER = UserUID("user_status_transitions")


def _task(uid: str, status: str, **extra: Any) -> dict[str, Any]:
    return {"uid": uid, "user_uid": OWNER, "title": uid, "status": status, **extra}


def _task_row(
    completion_date: date | None = None,
    due_date: date | None = None,
    actual_minutes: int | None = None,
) -> TaskCompletionRow:
    return TaskCompletionRow(OWNER, completion_date, due_date, actual_minutes)


def _goal_row(
    achieved_date: date | None = None, created_at: datetime | date | None = None
) -> GoalAchievementRow:
    return GoalAchievementRow(OWNER, achieved_date, created_at)


def _event_row(
    completed_at: datetime | date | None = None, event_date: date | None = None
) -> EventCompletionRow:
    return EventCompletionRow(OWNER, completed_at, event_date)


def _task_uids(events: tuple[Any, ...]) -> list[str]:  # boundary: either task event class
    return [event.task_uid for event in events]


def _one_event(uid: str, row: CompletionRow) -> Any:  # boundary: one of three event classes
    """Build the single event for ``uid`` from its completion row."""
    events, beyond_the_calendar = build_completion_events((uid,), {uid: row})
    assert beyond_the_calendar == ()
    assert len(events) == 1
    return events[0]


# ---------------------------------------------------------------------------
# the transition gate
# ---------------------------------------------------------------------------


def test_completed_over_absent_prior_is_a_transition() -> None:
    """A node this write created has no prior status — a create is a transition."""
    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [_task("task.born", "completed")], {}
    )

    assert transitions.completed_uids == ("task.born",)
    assert transitions.stamp_clear_uids == ()


def test_completed_over_open_prior_is_a_transition() -> None:
    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [_task("task.edited", "completed")], {"task.edited": "in_progress"}
    )

    assert transitions.completed_uids == ("task.edited",)


def test_completed_over_completed_prior_is_silent() -> None:
    """The ``--force`` guarantee: re-ingesting a completed file announces nothing."""
    entities = [_task(f"task.force-{i}", "completed") for i in range(5)]
    prior = {e["uid"]: "completed" for e in entities}

    transitions = classify_ingest_status_transitions(EntityType.TASK, entities, prior)

    assert transitions.completed_uids == ()
    assert transitions.stamp_clear_uids == ()


def test_open_over_open_prior_is_silent() -> None:
    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [_task("task.open", "in_progress")], {"task.open": "in_progress"}
    )

    assert transitions == classify_ingest_status_transitions(EntityType.TASK, [], {})


# ---------------------------------------------------------------------------
# the reopen mirror — presence, not truthiness
# ---------------------------------------------------------------------------


def test_reopen_yields_a_clear_and_no_completion() -> None:
    transitions = classify_ingest_status_transitions(
        EntityType.TASK,
        [_task("task.reopened", "in_progress", completion_date="2026-03-04")],
        {"task.reopened": "completed"},
    )

    assert transitions.stamp_clear_uids == ("task.reopened",)
    assert transitions.completed_uids == ()
    assert transitions.reopened_uids == ("task.reopened",)


def test_a_reopen_builds_task_reopened_from_the_persisted_owner() -> None:
    """Goal progress recomputes on ``TaskReopened`` — the vault door must announce it."""
    (event,) = build_reopen_events(("task.reopened",), {"task.reopened": TaskReopenRow(OWNER)})

    assert isinstance(event, TaskReopened)
    assert event.task_uid == "task.reopened"
    assert event.user_uid == OWNER


@pytest.mark.parametrize(
    "status",
    [status for status in EntityStatus if not status.is_terminal()],
    ids=str,
)
def test_a_goal_reopened_to_a_working_status_builds_goal_reopened(status: EntityStatus) -> None:
    """Goal progress gives a reopened goal its measure's figure on ``GoalReopened``,
    so the vault door must announce it as ``update_goal`` does."""
    (event,) = build_reopen_events(
        ("goal.reopened",), {"goal.reopened": GoalReopenRow(OWNER, status)}
    )

    assert isinstance(event, GoalReopened)
    assert event.goal_uid == "goal.reopened"
    assert event.user_uid == OWNER


@pytest.mark.parametrize(
    "status",
    [
        EntityStatus.ARCHIVED,
        EntityStatus.CANCELLED,
        EntityStatus.FAILED,
        EntityStatus.COMPLETED,
        None,
    ],
    ids=str,
)
def test_a_goal_left_completed_for_no_working_status_is_not_announced(
    status: EntityStatus | None,
) -> None:
    """A terminal status keeps the goal's figure as its record, as at ``update_goal``;
    a node that holds no status (``None`` in the row, never the type's default) says
    nowhere for the goal to have gone."""
    rows = {"goal.left": GoalReopenRow(OWNER, status)}

    assert build_reopen_events(("goal.left",), rows) == ()


def test_a_reopened_uid_with_no_row_is_skipped_and_the_rest_announced() -> None:
    """A row is missing for a node that is gone or that the read refused."""
    events = build_reopen_events(("task.gone", "task.here"), {"task.here": TaskReopenRow(OWNER)})

    assert [type(e) for e in events] == [TaskReopened]
    assert _task_uids(events) == ["task.here"]


def test_a_uid_named_twice_is_announced_twice() -> None:
    """Two files naming one uid are each classified; the builders follow the uids."""
    rows = {"task.twice": TaskReopenRow(OWNER)}

    assert len(build_reopen_events(("task.twice", "task.twice"), rows)) == 2
    events, _ = build_completion_events(("task.twice",) * 2, {"task.twice": _task_row()})
    assert len(events) == 2


def test_a_stamp_clear_without_a_completed_prior_is_no_reopen() -> None:
    """Born open beside a stamp: the stamp goes, but nothing left ``completed``."""
    transitions = classify_ingest_status_transitions(
        EntityType.TASK,
        [_task("task.born-open-stamp", "in_progress", completion_date="2026-03-04")],
        {},
    )

    assert transitions.stamp_clear_uids == ("task.born-open-stamp",)
    assert transitions.reopened_uids == ()


def test_missing_status_key_is_not_a_reopen() -> None:
    """No ``status`` key writes no status — the stored ``completed`` survives."""
    entity = {"uid": "task.no-status", "user_uid": OWNER, "title": "No status"}

    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [entity], {"task.no-status": "completed"}
    )

    assert transitions.stamp_clear_uids == ()
    assert transitions.completed_uids == ()


def test_a_present_but_null_status_is_a_reopen() -> None:
    """``status:`` / ``status: none`` prepare to a present key holding None.

    The upsert's ``SET n += props`` DELETES a property written null, so the
    entity ends up with no status at all — definitively not completed. Presence
    of the key, not truthiness of the value, is what separates this from the
    test above.
    """
    entity = {"uid": "task.erased", "user_uid": OWNER, "status": None}

    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [entity], {"task.erased": "completed"}
    )

    assert transitions.stamp_clear_uids == ("task.erased",)
    assert transitions.completed_uids == ()
    assert transitions.reopened_uids == ("task.erased",)


def test_a_null_status_over_an_open_prior_changes_nothing() -> None:
    entity = {"uid": "task.erased-open", "user_uid": OWNER, "status": None}

    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [entity], {"task.erased-open": "in_progress"}
    )

    assert transitions.stamp_clear_uids == ()
    assert transitions.completed_uids == ()


# ---------------------------------------------------------------------------
# the stamp-clear reaches a create, where there is no transition to read
# ---------------------------------------------------------------------------


def test_a_new_file_authored_open_with_a_stamp_is_cleared() -> None:
    """The half the guard cannot judge, on the door that can.

    A brand-new file carrying ``status: in_progress`` beside a leftover
    ``completion_date:`` has NO prior status, so no transition exists to be read
    — and the stamp lands on an entity that is open. The clear is decided from
    the status the entity ends up holding, which is knowable for a create.
    """
    transitions = classify_ingest_status_transitions(
        EntityType.TASK,
        [_task("task.born-open", "in_progress", completion_date="2026-03-04")],
        {},
    )

    assert transitions.stamp_clear_uids == ("task.born-open",)
    assert transitions.completed_uids == ()


def test_a_new_file_authored_open_without_a_stamp_is_silent() -> None:
    """Nothing to clear, so nothing is carried to the write."""
    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [_task("task.born-clean", "in_progress")], {}
    )

    assert transitions.stamp_clear_uids == ()


def test_re_ingesting_the_same_open_file_clears_again() -> None:
    """``SET n += props`` re-writes the stamp on every ingest, so the clear
    cannot be a one-time repair of the first one."""
    transitions = classify_ingest_status_transitions(
        EntityType.TASK,
        [_task("task.still-open", "in_progress", completion_date="2026-03-04")],
        {"task.still-open": "active"},
    )

    assert transitions.stamp_clear_uids == ("task.still-open",)


def test_a_stamp_authored_beside_completed_is_kept() -> None:
    """The file is the source of truth for its own dates — this one is honest."""
    transitions = classify_ingest_status_transitions(
        EntityType.TASK,
        [_task("task.honest", "completed", completion_date="2026-03-04")],
        {},
    )

    assert transitions.completed_uids == ("task.honest",)
    assert transitions.stamp_clear_uids == ()


def test_a_completed_node_correcting_its_date_keeps_the_stamp() -> None:
    """No ``status`` key resolves against the prior, which is ``completed`` — so
    a file that edits only its ``completion_date:`` re-dates rather than strands."""
    entity = {"uid": "task.re-dated", "user_uid": OWNER, "completion_date": "2026-03-05"}

    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [entity], {"task.re-dated": "completed"}
    )

    assert transitions.stamp_clear_uids == ()
    assert transitions.completed_uids == ()


def test_an_open_node_gaining_a_bare_stamp_is_cleared() -> None:
    """The same no-status shape over an OPEN prior is the stranding one."""
    entity = {"uid": "task.bare-stamp", "user_uid": OWNER, "completion_date": "2026-03-05"}

    transitions = classify_ingest_status_transitions(
        EntityType.TASK, [entity], {"task.bare-stamp": "active"}
    )

    assert transitions.stamp_clear_uids == ("task.bare-stamp",)


def test_each_domain_reads_its_own_stamp_field() -> None:
    """The field is per-domain (``COMPLETION_FIELDS``), so a Task's key must not
    be what decides a Habit — the datetime domains stamp ``completed_at``."""
    for entity_type, field in COMPLETION_FIELDS.items():
        uid = f"{entity_type.value}.open-stamped"
        transitions = classify_ingest_status_transitions(
            entity_type,
            [{"uid": uid, "user_uid": OWNER, "status": "active", field: "2026-03-04"}],
            {},
        )
        assert transitions.stamp_clear_uids == (uid,), entity_type

        wrong_field = classify_ingest_status_transitions(
            entity_type,
            [{"uid": uid, "user_uid": OWNER, "status": "active", "updated_at": "2026-03-04"}],
            {},
        )
        assert wrong_field.stamp_clear_uids == (), entity_type


# ---------------------------------------------------------------------------
# events are built from PERSISTED state
# ---------------------------------------------------------------------------


def test_the_event_reads_persisted_properties_the_file_never_declared() -> None:
    """The upsert merges, so the node keeps what the file omits (Codex #1290).

    A file that changes nothing but ``status`` still leaves the stored due date
    and elapsed duration on the node; an event built from the file payload would
    report the task as neither overdue nor timed.
    """
    event = _one_event(
        "task.merged",
        _task_row(completion_date=date(2026, 3, 14), due_date=date(2026, 3, 10), actual_minutes=45),
    )

    assert isinstance(event, TaskCompleted)
    assert event.user_uid == OWNER
    assert event.was_overdue is True
    assert event.completion_time_seconds == 45 * 60


def test_a_uid_with_no_row_is_skipped_and_the_rest_announced() -> None:
    """A node that vanished between the write and the read has nobody to serve, and a
    node the read refused has no row either; the batch's other events are built."""
    events, beyond_the_calendar = build_completion_events(
        ("task.gone", "task.here", "task.unread"), {"task.here": _task_row()}
    )

    assert _task_uids(events) == ["task.here"]
    assert beyond_the_calendar == ()


def test_events_follow_the_order_of_the_completed_uids() -> None:
    """The order the files were classified in — neither the rows' nor the uids' own."""
    rows = {"task.a": _task_row(), "task.b": _task_row()}

    events, _ = build_completion_events(("task.b", "task.a"), rows)

    assert _task_uids(events) == ["task.b", "task.a"]


_WEST = timezone(timedelta(hours=-8))
_EAST = timezone(timedelta(hours=8))


@pytest.mark.parametrize(
    ("zone", "at_the_edge", "beside_it"),
    [
        pytest.param(
            "America/Vancouver", _task_row(date(9999, 12, 31)), _task_row(), id="task-last-day"
        ),
        pytest.param(
            "Asia/Bangkok", _task_row(date(1, 1, 1)), _task_row(), id="task-first-day-east-of-utc"
        ),
        pytest.param(
            "America/Vancouver", _goal_row(date(9999, 12, 31)), _goal_row(), id="goal-last-day"
        ),
        pytest.param(
            "America/Vancouver",
            _goal_row(date(2026, 3, 4), date(9999, 12, 31)),
            _goal_row(),
            id="goal-created-on-the-last-day",
        ),
        pytest.param(
            "America/Vancouver",
            _goal_row(date(2026, 3, 4), datetime(9999, 12, 31, 23, 59, 59, tzinfo=_WEST)),
            _goal_row(),
            id="goal-created-within-its-offset-of-the-end",
        ),
        pytest.param(
            "America/Vancouver", _event_row(date(9999, 12, 31)), _event_row(), id="event-last-day"
        ),
        pytest.param(
            "America/Vancouver",
            _event_row(datetime(1, 1, 1, tzinfo=_EAST)),
            _event_row(),
            id="event-within-its-offset-of-the-start",
        ),
        pytest.param(
            "America/Vancouver",
            _event_row(datetime(1, 1, 1)),
            _event_row(),
            id="event-first-moment-west-of-utc",
        ),
        pytest.param(
            "Asia/Bangkok",
            _event_row(datetime(9999, 12, 31, 23, 59, 59)),
            _event_row(),
            id="event-last-moment-east-of-utc",
        ),
    ],
)
def test_a_row_at_the_calendars_edge_costs_that_entity_its_event(
    zone: str, at_the_edge: CompletionRow, beside_it: CompletionRow
) -> None:
    """The moment the event would carry is outside the calendar. That entity is
    answered beside the events, and the entities before and after it are built."""
    rows = {"x.before": beside_it, "x.edge": at_the_edge, "x.after": beside_it}

    with zone_scope(ZoneInfo(zone)):
        events, beyond_the_calendar = build_completion_events(
            ("x.before", "x.edge", "x.after"), rows
        )

    assert len(events) == 2
    assert beyond_the_calendar == ("x.edge",)


def test_the_last_day_the_calendar_can_end_is_announced() -> None:
    """December 30 of year 9999 has an end the calendar holds; only the 31st has none."""
    with zone_scope(ZoneInfo("America/Vancouver")):
        events, beyond_the_calendar = build_completion_events(
            ("task.late",), {"task.late": _task_row(date(9999, 12, 30))}
        )

    assert _task_uids(events) == ["task.late"]
    assert beyond_the_calendar == ()


def test_an_entity_at_the_edge_named_twice_is_answered_once() -> None:
    rows = {"task.edge": _task_row(date(9999, 12, 31))}

    events, beyond_the_calendar = build_completion_events(("task.edge", "task.edge"), rows)

    assert events == ()
    assert beyond_the_calendar == ("task.edge",)


def test_each_row_names_fields_of_its_domain_model() -> None:
    """A row's field names are the read's projection and are read as the model's
    fields of those names — a field added to a row that the model does not declare
    would fail every read of that row."""
    assert set(COMPLETION_ROWS) == {EntityType.TASK, EntityType.GOAL, EntityType.EVENT}
    assert set(REOPEN_ROWS) == {EntityType.TASK, EntityType.GOAL}
    for rows in (COMPLETION_ROWS, REOPEN_ROWS):
        for entity_type, row_class in rows.items():
            declared = {f.name for f in fields(ENTITY_TYPE_CLASS_MAP[entity_type])}
            named = {f.name for f in fields(row_class)}
            assert "user_uid" in named, row_class
            assert named <= declared, (row_class, named - declared)
    assert COMPLETION_FIELDS[EntityType.TASK] in {f.name for f in fields(TaskCompletionRow)}
    assert COMPLETION_FIELDS[EntityType.GOAL] in {f.name for f in fields(GoalAchievementRow)}
    assert COMPLETION_FIELDS[EntityType.EVENT] in {f.name for f in fields(EventCompletionRow)}


# ---------------------------------------------------------------------------
# occurred_at carries the authored stamp
# ---------------------------------------------------------------------------


def test_task_occurred_at_is_the_authored_completion_date() -> None:
    event = _one_event("task.historic", _task_row(completion_date=date(2026, 3, 4)))

    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4))


def test_a_task_with_no_completion_date_occurred_now() -> None:
    before = datetime.now(UTC)
    event = _one_event("task.undated", _task_row())

    assert before <= event.occurred_at <= datetime.now(UTC)
    assert event.was_overdue is False
    assert event.completion_time_seconds is None


def test_task_overdue_is_measured_against_the_completion_moment() -> None:
    """A task completed on time in March is not overdue because March has passed."""
    on_time = _one_event(
        "task.ontime", _task_row(completion_date=date(2026, 3, 4), due_date=date(2026, 3, 10))
    )
    same_day = _one_event(
        "task.sameday", _task_row(completion_date=date(2026, 3, 10), due_date=date(2026, 3, 10))
    )
    late = _one_event(
        "task.late", _task_row(completion_date=date(2026, 3, 14), due_date=date(2026, 3, 10))
    )

    assert on_time.was_overdue is False
    assert same_day.was_overdue is False
    assert late.was_overdue is True


def test_zero_minutes_is_a_duration_not_an_absence() -> None:
    event = _one_event("task.instant", _task_row(actual_minutes=0))

    assert event.completion_time_seconds == 0


# ---------------------------------------------------------------------------
# per-domain shapes
# ---------------------------------------------------------------------------


def test_goal_duration_spans_created_at_to_the_achievement() -> None:
    """Measured to the completion moment, which is what this event's occurred_at says."""
    event = _one_event(
        "goal.spanning",
        _goal_row(achieved_date=date(2026, 3, 2), created_at=datetime(2026, 1, 1)),
    )

    assert isinstance(event, GoalAchieved)
    assert event.goal_uid == "goal.spanning"
    assert event.actual_duration_days == 60
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 2))


@pytest.mark.parametrize(
    "created_at",
    [
        datetime(2026, 1, 1, 0, 0, tzinfo=UTC),  # the preparer's canonical Z form
        datetime(2026, 1, 1, 15, 0, tzinfo=timezone(timedelta(hours=7))),
        date(2026, 1, 1),  # a stored calendar day: its first instant in the zone (08:00Z)
    ],
    ids=["aware-utc", "aware-offset", "calendar-day"],
)
def test_goal_created_at_is_read_as_an_instant_in_every_shape(created_at: datetime | date) -> None:
    """``occurred_at`` is aware UTC and ``created_at`` may hold another offset or a
    day — the subtraction has to normalize."""
    event = _one_event("goal.shapes", _goal_row(date(2026, 3, 2), created_at))

    assert event.actual_duration_days == 60


def test_a_goal_created_on_a_calendar_day_counts_from_that_day_in_the_owners_zone() -> None:
    """East of UTC a day starts before the stored clock's midnight: read as that
    midnight, a goal created and achieved on calendar days would count a day short."""
    with zone_scope(ZoneInfo("Asia/Bangkok")):
        event = _one_event("goal.east", _goal_row(date(2026, 3, 10), date(2026, 3, 4)))

    assert event.actual_duration_days == 6
    assert event.occurred_at == datetime(2026, 3, 9, 17, 0, tzinfo=UTC)


def test_goal_backdated_over_an_ingest_stamped_created_at_floors_at_zero() -> None:
    """A file authoring no created_at is stamped with the ingest moment.

    Without the floor the span would be negative, which the duration-calibration
    handler reads as "ahead of schedule".
    """
    event = _one_event("goal.backdated", _goal_row(date(2026, 3, 4), datetime(2026, 9, 6, 12, 0)))

    assert event.actual_duration_days == 0


def test_a_goal_with_no_achievement_day_is_measured_to_now() -> None:
    """The door stamps no achievement day; the event occurred when it was ingested,
    and the duration runs from the creation moment to then."""
    created = datetime.now(UTC) - timedelta(days=7, hours=1)
    before = datetime.now(UTC)

    event = _one_event("goal.unstamped", _goal_row(created_at=created))

    assert before <= event.occurred_at <= datetime.now(UTC)
    assert event.actual_duration_days == 7


def test_goal_without_created_at_reports_no_duration() -> None:
    """A node that holds no ``created_at`` has none in its row — not the read's own
    clock, which would report a duration of zero."""
    event = _one_event("goal.undated", _goal_row(achieved_date=date(2026, 3, 4)))

    assert isinstance(event, GoalAchieved)
    assert event.actual_duration_days is None


def test_event_completion_date_falls_back_to_the_completion_moment() -> None:
    event = _one_event("event.done", _event_row(completed_at=datetime(2026, 3, 4, 18, 30)))

    assert isinstance(event, CalendarEventCompleted)
    assert event.completion_date == date(2026, 3, 4)
    assert event.quality_score is None
    assert event.occurred_at == datetime(2026, 3, 4, 18, 30, tzinfo=UTC)


def test_event_completion_date_is_the_moments_day_in_the_owners_zone() -> None:
    """02:00 on the stored clock is still the evening before in Vancouver."""
    event = _one_event("event.early", _event_row(completed_at=datetime(2026, 3, 4, 2, 0)))

    assert event.completion_date == date(2026, 3, 3)


@pytest.mark.parametrize(
    ("completed_at", "expected"),
    [
        (
            datetime(2026, 3, 4, 18, 30, tzinfo=timezone(timedelta(hours=7))),
            datetime(2026, 3, 4, 11, 30, tzinfo=UTC),
        ),
        (
            datetime(2026, 3, 4, 18, 30, tzinfo=timezone(timedelta(hours=-8))),
            datetime(2026, 3, 5, 2, 30, tzinfo=UTC),
        ),
        (
            datetime(2026, 3, 4, 18, 30, tzinfo=UTC),
            datetime(2026, 3, 4, 18, 30, tzinfo=UTC),
        ),
        (datetime(2026, 3, 4, 18, 30), datetime(2026, 3, 4, 18, 30, tzinfo=UTC)),
    ],
    ids=["plus-seven", "minus-eight", "utc", "no-offset"],
)
def test_a_completion_moment_is_its_instant_in_utc(
    completed_at: datetime, expected: datetime
) -> None:
    """``occurred_at`` is aware UTC for every event, so an offset the stamp was stored
    with is applied, never handed on, and a stamp stored without one reads as UTC."""
    event = _one_event("event.offset", _event_row(completed_at=completed_at))

    assert event.occurred_at == expected
    assert event.occurred_at.utcoffset() == timedelta(0)
    assert event.completion_date == date(2026, 3, 4)


def test_an_event_completed_on_a_calendar_day_occurred_at_that_days_start_in_the_zone() -> None:
    """``completed_at: 2026-03-04`` is stored as the day it was authored as; the row
    holds a ``date``, and the event's moment is the day's first instant in the owner's
    zone — never the stored clock's midnight, which is the day before in Vancouver."""
    event = _one_event("event.day", _event_row(completed_at=date(2026, 3, 4)))

    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4))
    assert event.completion_date == date(2026, 3, 4)

    with zone_scope(ZoneInfo("Asia/Bangkok")):
        east = _one_event("event.day", _event_row(completed_at=date(2026, 3, 4)))

    assert east.occurred_at == datetime(2026, 3, 3, 17, 0, tzinfo=UTC)
    assert east.completion_date == date(2026, 3, 4)


def test_an_event_with_no_completion_moment_occurred_now() -> None:
    before = datetime.now(UTC)
    event = _one_event("event.unstamped", _event_row())

    assert before <= event.occurred_at <= datetime.now(UTC)


def test_event_prefers_its_authored_event_date() -> None:
    event = _one_event(
        "event.dated",
        _event_row(completed_at=datetime(2026, 3, 4, 18, 30), event_date=date(2026, 2, 14)),
    )

    assert event.completion_date == date(2026, 2, 14)


def test_habit_and_choice_clear_but_never_announce() -> None:
    """Neither domain has an entity-completion event; inventing one would be bloat."""
    for entity_type, uid in ((EntityType.HABIT, "habit.x"), (EntityType.CHOICE, "choice.x")):
        completed = classify_ingest_status_transitions(
            entity_type, [{"uid": uid, "user_uid": OWNER, "status": "completed"}], {}
        )
        reopened = classify_ingest_status_transitions(
            entity_type,
            [{"uid": uid, "user_uid": OWNER, "status": "active"}],
            {uid: "completed"},
        )

        # It IS a transition — it just earns a stamp, never an event.
        assert completed.completed_uids == (uid,), entity_type
        assert entity_type not in COMPLETION_ROWS, entity_type
        assert reopened.stamp_clear_uids == (uid,), entity_type
        assert reopened.completed_uids == (), entity_type
        assert entity_type not in REOPEN_ROWS, entity_type


def test_domains_without_a_completion_field_derive_nothing() -> None:
    """Principle has no COMPLETED status; Ku has no completion field at all."""
    for entity_type in (EntityType.PRINCIPLE, EntityType.KU):
        transitions = classify_ingest_status_transitions(
            entity_type,
            [{"uid": "x", "user_uid": OWNER, "status": "completed"}],
            {"x": "active"},
        )
        assert transitions.completed_uids == (), entity_type
        assert transitions.stamp_clear_uids == (), entity_type
