"""``HabitEventScheduler`` persists through the Events entity door, never a backend.

``EventsCoreService.create`` is the one create path for Events: the duration
rule, the entity-carried REINFORCES_HABIT edge, ``CalendarEventCreated`` and the
ADR-074 embedding request all happen there — so an event that reaches the graph
any other way reaches it unchecked, un-announced, un-embedded and unlinked.
Pinned here with a fake Events facade:

- every scheduled event reaches ``events_service.create`` as an ``Event``
  carrying the habit as ``reinforces_habit_uid`` — the edge's INPUT on create —
  so the primitive writes the edge, not the scheduler;
- the streak-maintenance door does the same;
- ``auto_create=False`` persists nothing;
- the scheduler answers ``Event``: the events the entity door created, the templates, the
  streak maintenance, the routine and the template library;
- a refused create is skipped, the rest still land;
- both doors also carry every goal the habit supports as
  ``contributes_to_goal_uids`` — the CONTRIBUTES_TO_GOAL edges' INPUT on create — so
  the primitive writes one edge per goal before it announces the event.
"""

from __future__ import annotations

from datetime import time

import pytest

from core.models.enums import EntityStatus, Priority, RecurrencePattern
from core.models.event.event import Event
from core.models.habit.habit import Habit
from core.services.habit_event_scheduler import EventSchedulingConfig, HabitEventScheduler
from core.services.user import UserContext
from core.utils.result_simplified import Errors, Result

HABIT_UID = "habit_read_daily"
USER = "user_sched"
GOALS = ("goal_fluency", "goal_reading_list")


class _FakeEventsFacade:
    """Records what reaches the entity door; echoes the event back as persisted."""

    def __init__(self, *, refuse_after: int | None = None) -> None:
        self.created: list[Event] = []
        self.refuse_after = refuse_after
        self._seen = 0

    async def create(self, entity: Event) -> Result[Event]:
        self._seen += 1
        if self.refuse_after is not None and self._seen > self.refuse_after:
            return Result.fail(Errors.database("create", "refused by the fixture"))
        self.created.append(entity)
        return Result.ok(entity)


class _FakeHabitsBackend:
    """The one read the scheduler makes, in ``HabitsOperations.get_habit``'s shape."""

    def __init__(self, habit: Habit) -> None:
        self._habit = habit

    async def get_habit(self, habit_id: str) -> Result[Habit]:
        assert habit_id == self._habit.uid
        return Result.ok(self._habit)


class _FakeHabitRelationships:
    """The one relationship read the scheduler makes: the goals a habit supports."""

    def __init__(self, goals: tuple[str, ...] = GOALS, *, fails: bool = False) -> None:
        self._goals = goals
        self._fails = fails
        self.reads: list[tuple[str, str]] = []

    async def get_related_uids(self, relationship_key: str, entity_uid: str) -> Result[list[str]]:
        self.reads.append((relationship_key, entity_uid))
        if self._fails:
            return Result.fail(Errors.database("get_related_uids", "refused by the fixture"))
        return Result.ok(list(self._goals))


def _habit() -> Habit:
    return Habit(
        uid=HABIT_UID,
        user_uid=USER,
        title="Read daily",
        status=EntityStatus.ACTIVE,
        duration_minutes=30,
        recurrence_pattern=RecurrencePattern.DAILY,
    )


def _scheduler(
    facade: _FakeEventsFacade, relationships: _FakeHabitRelationships | None = None
) -> HabitEventScheduler:
    return HabitEventScheduler(
        habits_backend=_FakeHabitsBackend(_habit()),  # type: ignore[arg-type]  # one method of the protocol
        events_service=facade,  # type: ignore[arg-type]
        relationship_service=relationships or _FakeHabitRelationships(),  # type: ignore[arg-type]  # one method of the protocol
        config=EventSchedulingConfig(schedule_ahead_days=3),
    )


@pytest.mark.asyncio
async def test_every_scheduled_event_reaches_the_entity_door_linked_to_its_habit() -> None:
    facade = _FakeEventsFacade()
    result = await _scheduler(facade).schedule_events_for_habit(
        HABIT_UID, UserContext(user_uid=USER), auto_create=True
    )

    assert result.is_ok
    assert facade.created, "nothing reached the entity door"
    assert all(isinstance(e, Event) for e in facade.created)
    assert all(e.reinforces_habit_uid == HABIT_UID for e in facade.created)
    # The answer is what the door created, each the door's own model.
    assert result.value == facade.created
    assert all(type(event) is Event for event in result.value)


@pytest.mark.asyncio
async def test_streak_maintenance_reaches_the_entity_door_linked_to_its_habit() -> None:
    facade = _FakeEventsFacade()
    # ``at_risk_habits`` is a rich-context field; the scheduler reads it through
    # ``at_risk_habits_or_empty`` (standard depth → nothing to maintain).
    context = UserContext(user_uid=USER, habit_streaks={HABIT_UID: 3}, at_risk_habits=[HABIT_UID])
    result = await _scheduler(facade).schedule_streak_maintenance(context, auto_create=True)

    assert result.is_ok
    assert facade.created, "no maintenance event reached the entity door"
    maintenance = facade.created[0]
    assert maintenance.title.startswith("MAINTAIN STREAK")
    assert maintenance.reinforces_habit_uid == HABIT_UID
    assert result.value == facade.created


@pytest.mark.asyncio
async def test_a_maintenance_template_holds_what_its_site_set() -> None:
    context = UserContext(user_uid=USER, habit_streaks={HABIT_UID: 3}, at_risk_habits=[HABIT_UID])
    result = await _scheduler(_FakeEventsFacade()).schedule_streak_maintenance(context)

    assert result.is_ok, result
    (template,) = result.value
    assert type(template) is Event
    assert (template.priority, template.start_time, template.end_time) == (
        Priority.HIGH,
        time(10, 0),
        time(10, 30),
    )
    assert template.recurrence_maintains_habit is True
    assert template.skip_breaks_habit_streak is True
    assert dict(template.metadata) == {"is_urgent": True}


@pytest.mark.asyncio
async def test_templates_only_persist_nothing() -> None:
    facade = _FakeEventsFacade()
    result = await _scheduler(facade).schedule_events_for_habit(
        HABIT_UID, UserContext(user_uid=USER), auto_create=False
    )
    assert result.is_ok and result.value
    assert facade.created == []
    for template in result.value:
        assert type(template) is Event
        assert template.description == "Practice Read daily"
        assert template.priority is Priority.MEDIUM
        assert template.recurrence_maintains_habit is True
        assert template.skip_breaks_habit_streak is True
        assert template.reinforces_habit_uid is None


@pytest.mark.asyncio
async def test_a_routine_template_holds_its_place_in_the_routine() -> None:
    result = await _scheduler(_FakeEventsFacade()).create_habit_routine(
        UserContext(user_uid=USER), routine_type="evening", habit_uids=[HABIT_UID]
    )

    assert result.is_ok, result
    (step,) = result.value
    assert type(step) is Event
    assert step.title == "Evening Routine: Read daily"
    assert (step.start_time, step.end_time) == (time(19, 0), time(19, 30))
    assert dict(step.metadata) == {"part_of_routine": "evening", "routine_order": 1}


def test_the_template_library_holds_events() -> None:
    templates = _scheduler(_FakeEventsFacade()).get_event_templates()

    assert sorted(templates) == [
        "daily_habit",
        "learning_session",
        "morning_routine",
        "streak_maintenance",
    ]
    assert all(type(event) is Event for event in templates.values())
    assert templates["daily_habit"].tags == ("habit", "daily")
    assert templates["streak_maintenance"].priority is Priority.HIGH


@pytest.mark.asyncio
async def test_a_refused_create_is_skipped_and_the_rest_land() -> None:
    facade = _FakeEventsFacade(refuse_after=1)
    result = await _scheduler(facade).schedule_events_for_habit(
        HABIT_UID, UserContext(user_uid=USER), auto_create=True
    )
    assert result.is_ok
    assert len(result.value) == 1
    assert len(facade.created) == 1


@pytest.mark.asyncio
async def test_every_scheduled_event_carries_every_goal_the_habit_supports() -> None:
    relationships = _FakeHabitRelationships()
    facade = _FakeEventsFacade()
    result = await _scheduler(facade, relationships).schedule_events_for_habit(
        HABIT_UID, UserContext(user_uid=USER), auto_create=True
    )

    assert result.is_ok
    assert facade.created
    assert all(e.contributes_to_goal_uids == GOALS for e in facade.created), (
        "a scheduled event lost a goal its habit supports"
    )
    assert relationships.reads == [("supported_goals", HABIT_UID)], (
        "the habit's goals are read once per habit, not once per event"
    )


@pytest.mark.asyncio
async def test_streak_maintenance_carries_every_goal_the_habit_supports() -> None:
    facade = _FakeEventsFacade()
    context = UserContext(user_uid=USER, habit_streaks={HABIT_UID: 3}, at_risk_habits=[HABIT_UID])
    result = await _scheduler(facade).schedule_streak_maintenance(context, auto_create=True)

    assert result.is_ok
    assert facade.created
    assert facade.created[0].contributes_to_goal_uids == GOALS


@pytest.mark.asyncio
async def test_an_unreadable_goal_list_still_schedules_the_events() -> None:
    """The goals decorate the event; they do not gate it."""
    facade = _FakeEventsFacade()
    result = await _scheduler(
        facade, _FakeHabitRelationships(fails=True)
    ).schedule_events_for_habit(HABIT_UID, UserContext(user_uid=USER), auto_create=True)

    assert result.is_ok
    assert facade.created
    assert all(e.contributes_to_goal_uids == () for e in facade.created)
    assert all(e.reinforces_habit_uid == HABIT_UID for e in facade.created)


@pytest.mark.asyncio
async def test_templates_carry_no_goal_metadata() -> None:
    """The goals live on the edge alone — the templates carry no goal or knowledge
    metadata keys."""
    facade = _FakeEventsFacade()
    result = await _scheduler(facade).schedule_events_for_habit(
        HABIT_UID, UserContext(user_uid=USER), auto_create=False
    )

    assert result.is_ok and result.value
    for template in result.value:
        assert "supports_goals" not in template.metadata
        assert "practices_knowledge_uids" not in template.metadata
