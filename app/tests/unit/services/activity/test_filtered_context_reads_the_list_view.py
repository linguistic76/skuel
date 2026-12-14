"""A facade's ``get_filtered_context`` answers in the list page's words.

Each Activity facade selects through its domain's ``ListView`` — the declaration the
list page reads — so "my active tasks", asked through the facade, is the list the
Tasks page shows under Active, and the ``active`` it counts is that list's length.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.models.choice.choice import Choice
from core.models.enums import EntityStatus, EntityType
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.services.choices_service import ChoicesService
from core.services.events_service import EventsService
from core.services.goals_service import GoalsService
from core.services.habits_service import HabitsService
from core.services.principles_service import PrinciplesService
from core.services.tasks_service import TasksService
from core.utils.activity_list_views import (
    CHOICE_LIST_VIEW,
    EVENT_LIST_VIEW,
    GOAL_LIST_VIEW,
    HABIT_LIST_VIEW,
    PRINCIPLE_LIST_VIEW,
    TASK_LIST_VIEW,
)
from core.utils.list_view import ALL, ListView
from core.utils.result_simplified import Result

USER = "user_test"

type _Facade = (
    TasksService | GoalsService | HabitsService | EventsService | ChoicesService | PrinciplesService
)

# (facade class, model, entity type, the list's declaration)
_FACADES = [
    (TasksService, Task, EntityType.TASK, TASK_LIST_VIEW),
    (GoalsService, Goal, EntityType.GOAL, GOAL_LIST_VIEW),
    (HabitsService, Habit, EntityType.HABIT, HABIT_LIST_VIEW),
    (EventsService, Event, EntityType.EVENT, EVENT_LIST_VIEW),
    (ChoicesService, Choice, EntityType.CHOICE, CHOICE_LIST_VIEW),
    (PrinciplesService, Principle, EntityType.PRINCIPLE, PRINCIPLE_LIST_VIEW),
]
_IDS = [row[2].value for row in _FACADES]


def _one_per_status(model: type, entity_type: EntityType) -> list:
    statuses = sorted(entity_type.valid_statuses(), key=lambda status: status.value)
    return [
        model(uid=f"x_{status.value}", title=status.value, user_uid=USER, status=status)
        for status in statuses
    ]


async def _as_given(result: Result[list]) -> Result[list]:
    return result


def _facade[F: _Facade](facade_class: type[F], items: list) -> F:
    """The real facade over a core that hands back ``items`` for any owner."""
    facade = object.__new__(facade_class)
    facade.core = SimpleNamespace(  # type: ignore[assignment]  # one-method stand-in for the core
        get_all_for_user=AsyncMock(return_value=Result.ok(items))
    )
    if isinstance(facade, HabitsService):
        # Adherence hydration reads the graph; the list's words do not depend on it.
        facade._list_with_adherence = _as_given  # type: ignore[method-assign]
    return facade


def _uids(items: list) -> list[str]:
    return [item.uid for item in items]


@pytest.mark.parametrize(("facade_class", "model", "entity_type", "view"), _FACADES, ids=_IDS)
async def test_each_group_is_the_one_the_list_page_shows(
    facade_class: type[_Facade], model: type, entity_type: EntityType, view: ListView
) -> None:
    items = _one_per_status(model, entity_type)
    facade = _facade(facade_class, items)

    for group in [*view.groups, ALL]:
        answered = await facade.get_filtered_context(USER, status_filter=group)

        assert answered.is_ok, group
        assert _uids(answered.value["entities"]) == _uids(view.select(items, group=group)), group


@pytest.mark.parametrize(("facade_class", "model", "entity_type", "view"), _FACADES, ids=_IDS)
async def test_no_words_asks_for_the_pages_default_view(
    facade_class: type[_Facade], model: type, entity_type: EntityType, view: ListView
) -> None:
    items = _one_per_status(model, entity_type)

    answered = await _facade(facade_class, items).get_filtered_context(USER)

    assert _uids(answered.value["entities"]) == _uids(view.select(items))


@pytest.mark.parametrize(("facade_class", "model", "entity_type", "view"), _FACADES, ids=_IDS)
async def test_every_declared_order_is_answered(
    facade_class: type[_Facade], model: type, entity_type: EntityType, view: ListView
) -> None:
    items = _one_per_status(model, entity_type)
    facade = _facade(facade_class, items)

    for order in view.sorts:
        answered = await facade.get_filtered_context(USER, status_filter=ALL, sort_by=order)

        assert _uids(answered.value["entities"]) == _uids(view.sort(items, order)), order


async def test_active_tasks_through_the_facade_are_the_active_tab_and_its_count() -> None:
    """The lens, the tab and the count hold one set: every task not in a terminal
    status. A cancelled or failed task is in none of the three."""
    items = _one_per_status(Task, EntityType.TASK)

    answered = await _facade(TasksService, items).get_filtered_context(USER, status_filter="active")

    active = {task.status for task in answered.value["entities"]}
    assert active == {
        status for status in EntityType.TASK.valid_statuses() if not status.is_terminal()
    }
    assert EntityStatus.PAUSED in active
    assert EntityStatus.CANCELLED not in active
    assert answered.value["stats"]["active"] == len(active)


async def test_the_task_facets_narrow_through_the_facade() -> None:
    tasks = [
        Task(uid="task_a", title="a", user_uid=USER, project="alpha", assignee="sam"),
        Task(uid="task_b", title="b", user_uid=USER, project="beta"),
    ]
    facade = _facade(TasksService, tasks)

    by_project = await facade.get_filtered_context(USER, status_filter=ALL, project="alpha")
    by_assignee = await facade.get_filtered_context(USER, status_filter=ALL, assignee="sam")
    unnarrowed = await facade.get_filtered_context(USER, status_filter=ALL)

    assert _uids(by_project.value["entities"]) == ["task_a"]
    assert _uids(by_assignee.value["entities"]) == ["task_a"]
    assert len(unnarrowed.value["entities"]) == 2


async def test_the_principle_facets_narrow_through_the_facade() -> None:
    from core.models.enums.principle_enums import PrincipleStrength

    principles = [
        Principle(uid="p_core", title="a", user_uid=USER, strength=PrincipleStrength.CORE),
        Principle(uid="p_strong", title="b", user_uid=USER, strength=PrincipleStrength.STRONG),
    ]

    answered = await _facade(PrinciplesService, principles).get_filtered_context(
        USER, status_filter=ALL, strength_filter="core"
    )

    assert _uids(answered.value["entities"]) == ["p_core"]
