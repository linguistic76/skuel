"""The tasks and goals planners pass over an active node the mapper refused, and only that one.

Each planner walks the active uids and reads each one's rich item. An active uid the
context names in ``unread_rich_nodes`` (its node held a value its type cannot read) is
left out of the answer; an active uid missing from the rich list for any other reason
fails the call, as an inconsistent context.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from core.models.enums.entity_enums import EntityType
from core.models.goal.goal import Goal
from core.models.task.task import Task
from core.ports.query_types import UnreadRichNode
from core.services.goals.goals_planning_service import GoalsPlanningService
from core.services.tasks.tasks_planning_service import TasksPlanningService
from core.services.user.unified_user_context import RichUserContext

_USER = "user_0123456789abcdef"
_READ_TASK = "task_0000000000000001"
_UNREAD_TASK = "task_0000000000000002"
_READ_GOAL = "goal_0000000000000001"
_UNREAD_GOAL = "goal_0000000000000002"


def _unread(kind: EntityType, uid: str) -> UnreadRichNode:
    return UnreadRichNode(
        kind=kind, uid=uid, title="Unreadable", reason="a value its type refuses", position=1
    )


def _tasks_context(*, unread: tuple[UnreadRichNode, ...]) -> RichUserContext:
    context = RichUserContext(user_uid=_USER)
    context.active_task_uids = [_READ_TASK, _UNREAD_TASK]
    context.entities_rich = {
        "tasks": [
            {
                "entity": Task(uid=_READ_TASK, title="Write the plan", user_uid=_USER),
                "graph_context": {},
            }
        ]
    }
    context.unread_rich_nodes = unread
    return context


def _goals_context(*, unread: tuple[UnreadRichNode, ...]) -> RichUserContext:
    context = RichUserContext(user_uid=_USER)
    context.active_goal_uids = [_READ_GOAL, _UNREAD_GOAL]
    context.goal_progress = {_READ_GOAL: 0.5, _UNREAD_GOAL: 0.5}
    context.entities_rich = {
        "goals": [
            {
                "entity": Goal(uid=_READ_GOAL, title="Feel steadier", user_uid=_USER),
                "graph_context": {},
            }
        ]
    }
    context.unread_rich_nodes = unread
    return context


def _tasks_planner() -> TasksPlanningService:
    return TasksPlanningService(backend=MagicMock(), cross_domain_query=MagicMock())


def _goals_planner() -> GoalsPlanningService:
    return GoalsPlanningService(backend=MagicMock())


async def test_the_tasks_planner_passes_over_an_active_task_whose_node_is_unread() -> None:
    context = _tasks_context(unread=(_unread(EntityType.TASK, _UNREAD_TASK),))

    result = await _tasks_planner().get_actionable_tasks_for_user(context)

    assert result.is_ok, result
    assert [task.uid for task in result.value] == [_READ_TASK]


async def test_the_tasks_planner_fails_on_an_active_task_missing_for_any_other_reason() -> None:
    # The missing task is not named as unread; an unread node of another kind, or an
    # unread task with another uid, does not excuse it.
    context = _tasks_context(
        unread=(
            _unread(EntityType.GOAL, _UNREAD_TASK),
            _unread(EntityType.TASK, "task_00000000000000ff"),
        )
    )

    result = await _tasks_planner().get_actionable_tasks_for_user(context)

    assert result.is_error
    assert _UNREAD_TASK in result.expect_error().message


async def test_the_goals_planner_passes_over_an_active_goal_whose_node_is_unread() -> None:
    context = _goals_context(unread=(_unread(EntityType.GOAL, _UNREAD_GOAL),))

    result = await _goals_planner().get_advancing_goals_for_user(context)

    assert result.is_ok, result
    assert [goal.uid for goal in result.value] == [_READ_GOAL]


async def test_the_goals_planner_fails_on_an_active_goal_missing_for_any_other_reason() -> None:
    context = _goals_context(
        unread=(
            _unread(EntityType.TASK, _UNREAD_GOAL),
            _unread(EntityType.GOAL, "goal_00000000000000ff"),
        )
    )

    result = await _goals_planner().get_advancing_goals_for_user(context)

    assert result.is_error
    assert _UNREAD_GOAL in result.expect_error().message
