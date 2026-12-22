"""The map a ``ContextualTask`` serializes to.

``ContextualTask.to_dict`` is the base ``ContextualEntity`` map plus the task's own keys.
The own keys are held exactly, so one added or dropped fails here.
"""

from core.models.context_types import ContextualEntity, ContextualTask
from core.services.user.unified_user_context import UserContext


def _task(context: UserContext) -> ContextualTask:
    return ContextualTask.from_entity_and_context(
        uid="task_test",
        title="Ship feature",
        context=context,
        goal_uids=["goal_test"],
        knowledge_uids=["ku_a"],
        prerequisite_tasks=["task_before"],
        estimated_time_minutes=25,
    )


def test_a_contextual_task_adds_its_own_keys_to_the_base_map() -> None:
    task = _task(UserContext(user_uid="user_test", completed_task_uids={"task_before"}))

    base = ContextualEntity.to_dict(task)
    own = {key: value for key, value in task.to_dict().items() if key not in base}

    assert own == {
        "can_start": True,
        "estimated_time_minutes": 25,
        "contributes_to_goals": ["goal_test"],
        "applies_knowledge": ["ku_a"],
        "is_overdue": False,
        "dependency_count": 1,
        "dependent_count": 0,
        "learning_requirements": task.learning_requirements,
    }


def test_an_overdue_task_serializes_as_overdue() -> None:
    task = _task(UserContext(user_uid="user_test", overdue_task_uids=["task_test"]))

    assert task.to_dict()["is_overdue"] is True
