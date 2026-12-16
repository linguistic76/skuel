"""``GoalTaskGenerator`` persists through the Tasks entity door, never a backend.

``TasksCoreService.create`` is the one create path for Tasks: the creation rule
(``Task.with_creation_due_date``), the entity-carried link edges (CONTRIBUTES_TO_GOAL,
REINFORCES_HABIT), ``TaskCreated`` and the ADR-074 embedding request all happen
there — so a task that reaches the graph any other way reaches it undated (absent
from Today and the calendar), un-announced and un-embedded. Pinned here with a
fake Tasks facade:

- every generated task reaches ``tasks_service.create`` as a ``Task`` that contributes
  to the goal it was generated for (``contributes_to_goal_uids`` — the edges' INPUT on
  create);
- a habit-reinforcement task carries its habit as ``reinforces_habit_uid`` — the
  edge's INPUT on create — so the primitive writes the edge, not the generator;
- ``auto_create=False`` persists nothing;
- the generator answers ``Task``: the tasks the entity door created, the templates, the next
  critical tasks and the template library;
- a failed create is skipped, the rest still land;
- a created knowledge task is linked through the facade's knowledge link methods —
  its subject as APPLIES_KNOWLEDGE (a learning opportunity), its unmet prerequisites
  as REQUIRES_KNOWLEDGE — and a refused link leaves the task created;
- the generator cannot be built without the Goals relationship service it generates
  the knowledge and habit tasks from.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from core.models.enums import EntityStatus, Priority, RecurrencePattern
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.models.task.task import Task
from core.services.goal_task_generator import GoalTaskGenerator, TaskGenerationConfig
from core.services.goals.goal_relationships import GoalRelationships
from core.services.user import UserContext
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

GOAL_UID = "goal_gen_fixture"
USER = "user_gen"


class _FakeTasksFacade:
    """Records what reaches the entity door and the knowledge link methods; echoes the
    task back as persisted. A link to a uid in ``refuse_links`` is refused, as the
    facade's far-end admission refuses one."""

    def __init__(
        self,
        *,
        refuse_titles: frozenset[str] = frozenset(),
        refuse_links: frozenset[str] = frozenset(),
    ) -> None:
        self.created: list[Task] = []
        self.links: list[tuple[str, str, str, bool]] = []
        self.refuse_titles = refuse_titles
        self.refuse_links = refuse_links

    async def create(self, entity: Task) -> Result[Task]:
        if entity.title in self.refuse_titles:
            return Result.fail(Errors.database("create", "refused by the fixture"))
        self.created.append(entity)
        return Result.ok(entity)

    def _link(self, edge: str, task_uid: str, knowledge_uid: str, learning: bool) -> Result[bool]:
        if knowledge_uid in self.refuse_links:
            return Result.fail(Errors.not_found("Ku"))
        self.links.append((task_uid, edge, knowledge_uid, learning))
        return Result.ok(True)

    async def link_task_to_knowledge(
        self, task_uid: str, knowledge_uid: str, *, is_learning_opportunity: bool
    ) -> Result[bool]:
        return self._link("APPLIES_KNOWLEDGE", task_uid, knowledge_uid, is_learning_opportunity)

    async def link_task_to_prerequisite_knowledge(
        self, task_uid: str, knowledge_uid: str
    ) -> Result[bool]:
        return self._link("REQUIRES_KNOWLEDGE", task_uid, knowledge_uid, False)


class _FakeGoalsBackend:
    """The two reads the generator makes, in ``GoalsOperations``' shape."""

    def __init__(self, goal: Goal) -> None:
        self._goal = goal

    async def get_goal(self, goal_id: str) -> Result[Goal]:
        assert goal_id == self._goal.uid
        return Result.ok(self._goal)

    async def get_many(self, goal_ids: list[str]) -> Result[list[Goal | None]]:
        return Result.ok([self._goal if uid == self._goal.uid else None for uid in goal_ids])


def _goal() -> Goal:
    return Goal(uid=GOAL_UID, user_uid=USER, title="Ship it", status=EntityStatus.ACTIVE)


def _context(**overrides: Any) -> UserContext:
    return UserContext(user_uid=USER, **overrides)


@pytest.fixture
def rels(monkeypatch: pytest.MonkeyPatch) -> GoalRelationships:
    fixed = GoalRelationships(
        required_knowledge_uids=["ku.python.basics"],
        supporting_habit_uids=["habit_daily_read"],
    )

    async def fetch(cls: Any, goal_uid: str, service: Any) -> GoalRelationships:
        return fixed

    monkeypatch.setattr(GoalRelationships, "fetch", classmethod(fetch))
    return fixed


def _generator(facade: _FakeTasksFacade, goal: Goal | None = None) -> GoalTaskGenerator:
    return GoalTaskGenerator(
        goals_backend=_FakeGoalsBackend(goal or _goal()),  # type: ignore[arg-type]  # two methods of the protocol
        tasks_service=facade,  # type: ignore[arg-type]
        relationship_service=object(),  # truthy → GoalRelationships.fetch (patched) runs
        config=TaskGenerationConfig(generate_check_in_tasks=False),
    )


@pytest.mark.asyncio
async def test_every_generated_task_reaches_the_entity_door_as_a_task(rels) -> None:
    facade = _FakeTasksFacade()
    result = await _generator(facade).generate_tasks_for_goal(
        GOAL_UID, _context(), auto_create=True
    )

    assert result.is_ok
    assert facade.created, "nothing reached the entity door"
    assert all(isinstance(t, Task) for t in facade.created)
    # The knowledge task is built undated — the shape the door's creation rule
    # exists for — so reaching the door is what puts it on a day.
    knowledge = [t for t in facade.created if t.title == "Learn: ku.python.basics"]
    assert len(knowledge) == 1
    assert all(t.contributes_to_goal_uids == (GOAL_UID,) for t in facade.created)
    # The answer is what the door created, each the door's own model.
    assert result.value == facade.created
    assert all(type(task) is Task for task in result.value)


@pytest.mark.asyncio
async def test_a_habit_task_carries_its_habit_on_the_entity(rels) -> None:
    """The primitive writes REINFORCES_HABIT from ``reinforces_habit_uid`` —
    the generator sets the input, it does not write the edge itself."""
    facade = _FakeTasksFacade()
    await _generator(facade).generate_tasks_for_goal(
        GOAL_UID, _context(habit_streaks={"habit_daily_read": 2}), auto_create=True
    )

    habit_tasks = [t for t in facade.created if t.title == "Practice habit: habit_daily_read"]
    assert len(habit_tasks) == 1
    assert habit_tasks[0].reinforces_habit_uid == "habit_daily_read"
    assert habit_tasks[0].contributes_to_goal_uids == (GOAL_UID,)
    # The link rides only on the habit task.
    others = [t for t in facade.created if t is not habit_tasks[0]]
    assert all(t.reinforces_habit_uid is None for t in others)


@pytest.mark.asyncio
async def test_templates_only_persist_nothing(rels) -> None:
    facade = _FakeTasksFacade()
    result = await _generator(facade).generate_tasks_for_goal(
        GOAL_UID, _context(), auto_create=False
    )
    assert result.is_ok and result.value
    assert facade.created == []
    assert all(type(task) is Task for task in result.value)


@pytest.mark.asyncio
async def test_a_generated_task_holds_what_its_site_set(rels) -> None:
    """Each generator sets its fields at construction: the milestone's share of the
    goal and its knowledge, the knowledge task's block, the habit task's recurrence."""
    goal = Goal(
        uid=GOAL_UID,
        user_uid=USER,
        title="Ship it",
        status=EntityStatus.ACTIVE,
        milestones=(
            Milestone(uid="ms_one", title="Draft", required_knowledge_uids=("ku.a", "ku.b")),
            Milestone(uid="ms_two", title="Publish"),
        ),
    )
    context = _context(
        ku_prerequisites={"ku.python.basics": {"ku.logic"}},
        habit_streaks={"habit_daily_read": 1},
    )
    result = await _generator(_FakeTasksFacade(), goal).generate_tasks_for_goal(
        GOAL_UID, context, auto_create=False
    )

    assert result.is_ok, result
    by_title = {task.title: task for task in result.value}
    draft = by_title["Complete: Draft"]
    assert draft.goal_progress_contribution == 50.0
    assert draft.knowledge_mastery_check is True
    assert dict(draft.metadata) == {
        "milestone_index": 0,
        "milestone_uid": "ms_one",
        "required_knowledge_uids": ("ku.a", "ku.b"),
    }
    assert by_title["Complete: Publish"].knowledge_mastery_check is False
    learn = by_title["Learn: ku.python.basics"]
    assert learn.status is EntityStatus.BLOCKED
    assert dict(learn.metadata) == {
        "required_knowledge_uid": "ku.python.basics",
        "is_learning_opportunity": True,
        "prerequisite_knowledge_uids": ["ku.logic"],
        "blocked_reason": "Prerequisites not met",
    }
    habit = by_title["Practice habit: habit_daily_read"]
    assert habit.habit_streak_maintainer is True
    assert habit.recurrence_pattern is RecurrencePattern.DAILY
    assert dict(habit.metadata) == {"recurring": True}


@pytest.mark.asyncio
async def test_the_next_critical_tasks_are_tasks() -> None:
    soon = Goal(
        uid=GOAL_UID,
        user_uid=USER,
        title="Ship it",
        status=EntityStatus.ACTIVE,
        target_date=today_in(current_zone()) + timedelta(days=10),
        milestones=(Milestone(uid="ms_one", title="Draft"), Milestone(uid="ms_two", title="Go")),
    )
    result = await _generator(_FakeTasksFacade(), soon).generate_next_critical_tasks(
        _context(active_goal_uids=[GOAL_UID])
    )

    assert result.is_ok, result
    (urgent,) = result.value
    assert type(urgent) is Task
    assert (urgent.title, urgent.priority, urgent.duration_minutes) == (
        "URGENT: Draft",
        Priority.HIGH,
        120,
    )
    assert urgent.goal_progress_contribution == 50.0
    assert dict(urgent.metadata) == {"is_urgent": True}


def test_the_template_library_holds_tasks() -> None:
    templates = _generator(_FakeTasksFacade()).get_task_templates(_goal())

    assert sorted(templates) == [
        "learn_knowledge",
        "milestone",
        "practice_habit",
        "progress_review",
    ]
    assert all(type(task) is Task for task in templates.values())
    assert templates["milestone"].tags == ("milestone", "goal")
    assert {task.user_uid for task in templates.values()} == {USER}


@pytest.mark.asyncio
async def test_a_refused_create_is_skipped_and_the_rest_land(rels) -> None:
    facade = _FakeTasksFacade(refuse_titles=frozenset({"Learn: ku.python.basics"}))
    result = await _generator(facade).generate_tasks_for_goal(
        GOAL_UID, _context(habit_streaks={"habit_daily_read": 0}), auto_create=True
    )
    assert result.is_ok
    titles = {task.title for task in result.value}
    assert "Learn: ku.python.basics" not in titles
    assert "Practice habit: habit_daily_read" in titles


@pytest.mark.asyncio
async def test_a_knowledge_task_is_linked_to_its_subject_and_prerequisites(rels) -> None:
    """The subject is the Ku the task applies, as a learning opportunity; each unmet
    prerequisite is a Ku it requires — the edge its prerequisite check reads."""
    facade = _FakeTasksFacade()
    context = _context(ku_prerequisites={"ku.python.basics": {"ku.logic", "ku.syntax"}})
    await _generator(facade).generate_tasks_for_goal(GOAL_UID, context, auto_create=True)

    (learn,) = [t for t in facade.created if t.title == "Learn: ku.python.basics"]
    assert learn.status == EntityStatus.BLOCKED
    assert sorted(link for link in facade.links if link[0] == learn.uid) == [
        (learn.uid, "APPLIES_KNOWLEDGE", "ku.python.basics", True),
        (learn.uid, "REQUIRES_KNOWLEDGE", "ku.logic", False),
        (learn.uid, "REQUIRES_KNOWLEDGE", "ku.syntax", False),
    ]
    # No other generated task names knowledge, so none is linked.
    assert {link[0] for link in facade.links} == {learn.uid}


@pytest.mark.asyncio
async def test_a_refused_link_leaves_the_task_created(rels) -> None:
    facade = _FakeTasksFacade(refuse_links=frozenset({"ku.python.basics"}))
    result = await _generator(facade).generate_tasks_for_goal(
        GOAL_UID, _context(), auto_create=True
    )

    assert result.is_ok
    assert "Learn: ku.python.basics" in {task.title for task in result.value}
    assert facade.links == []


def test_the_generator_requires_the_goals_relationship_service() -> None:
    with pytest.raises(ValueError, match="relationship service"):
        GoalTaskGenerator(
            goals_backend=_FakeGoalsBackend(_goal()),  # type: ignore[arg-type]
            tasks_service=_FakeTasksFacade(),  # type: ignore[arg-type]
            relationship_service=None,  # type: ignore[arg-type]
        )
