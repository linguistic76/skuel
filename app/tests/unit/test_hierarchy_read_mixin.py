"""Unit tests for HierarchyReadMixin (DRY arc #3).

Exercises the shared typed-hierarchy reads through a real ``TasksCoreService`` host
(so the mixin MRO — HierarchyReadMixin + BaseService/ConversionHelpersMixin — and the
DomainConfig-sourced dto/model classes are all in play), with a mocked backend.

The fakes answer what the backend answers: ``get`` a model, the three ``*_raw`` reads a
node's property map (``_stored`` writes one with the mapper's own serializer).
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from adapters.persistence.neo4j.neo4j_mapper import to_neo4j_node
from core.models.task.task import Task
from core.services.choices.choices_core_service import ChoicesCoreService
from core.services.events.events_core_service import EventsCoreService
from core.services.goals.goals_core_service import GoalsCoreService
from core.services.habits.habits_core_service import HabitsCoreService
from core.services.principles.principles_core_service import PrinciplesCoreService
from core.services.tasks.tasks_core_service import TasksCoreService
from core.utils.result_simplified import ErrorCategory, Errors, Result

type _HierarchyCoreService = (
    TasksCoreService
    | GoalsCoreService
    | HabitsCoreService
    | EventsCoreService
    | ChoicesCoreService
    | PrinciplesCoreService
)


def _stored(task: Task) -> dict[str, object]:
    """The task's node properties, as a write stores them."""
    return to_neo4j_node(task, Task)


@pytest.fixture
def service() -> TasksCoreService:
    return TasksCoreService(backend=AsyncMock())


@pytest.mark.asyncio
async def test_get_subentities_converts_children(service: TasksCoreService) -> None:
    child = Task(uid="task.2", title="Child", user_uid="user_1")
    service.backend.get_children_raw = AsyncMock(return_value=Result.ok([_stored(child)]))

    result = await service.get_subentities("task.1", depth=2)

    assert result.is_ok
    # _to_domain_model round-trips through the DTO, so compare by identity key, not ==.
    assert [t.uid for t in result.value] == ["task.2"]
    service.backend.get_children_raw.assert_awaited_once_with("task.1", 2)


@pytest.mark.asyncio
async def test_get_parent_entity_returns_none_when_root(service: TasksCoreService) -> None:
    service.backend.get_parent_raw = AsyncMock(return_value=Result.ok(None))

    result = await service.get_parent_entity("task.2")

    assert result.is_ok
    assert result.value is None


@pytest.mark.asyncio
async def test_get_parent_entity_converts_parent(service: TasksCoreService) -> None:
    parent = Task(uid="task.1", title="Parent", user_uid="user_1")
    service.backend.get_parent_raw = AsyncMock(return_value=Result.ok(_stored(parent)))

    result = await service.get_parent_entity("task.2")

    assert result.is_ok
    assert result.value is not None
    assert result.value.uid == "task.1"


@pytest.mark.asyncio
async def test_get_entity_hierarchy_shape(service: TasksCoreService) -> None:
    current = Task(uid="task.1", title="Current", user_uid="user_1")
    ancestor = Task(uid="task.0", title="Ancestor", user_uid="user_1")
    sibling = Task(uid="task.9", title="Sibling", user_uid="user_1")
    child = Task(uid="task.2", title="Child", user_uid="user_1")
    service.backend.get = AsyncMock(return_value=Result.ok(current))
    service.backend.get_hierarchy_raw = AsyncMock(
        return_value=Result.ok(
            {
                "ancestors": [_stored(ancestor)],
                "siblings": [_stored(sibling)],
                "children": [_stored(child)],
            }
        )
    )

    result = await service.get_entity_hierarchy("task.1")

    assert result.is_ok
    hierarchy = result.value
    assert hierarchy["current"].uid == "task.1"
    assert [t.uid for t in hierarchy["ancestors"]] == ["task.0"]
    assert [t.uid for t in hierarchy["siblings"]] == ["task.9"]
    assert [t.uid for t in hierarchy["children"]] == ["task.2"]
    assert hierarchy["depth"] == 1  # len(ancestors)


@pytest.mark.asyncio
async def test_get_subentities_propagates_backend_error(service: TasksCoreService) -> None:
    service.backend.get_children_raw = AsyncMock(
        return_value=Result.fail(Errors.database(message="boom", operation="get_children_raw"))
    )

    result = await service.get_subentities("task.1")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.DATABASE
    assert err.code == "DB_GET_CHILDREN_RAW"
    assert err.message == "boom"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_cls", "resource", "expected_code"),
    [
        (TasksCoreService, "Task", "NOT_FOUND_TASK"),
        (GoalsCoreService, "Goal", "NOT_FOUND_GOAL"),
        (HabitsCoreService, "Habit", "NOT_FOUND_HABIT"),
        (EventsCoreService, "Event", "NOT_FOUND_EVENT"),
        (ChoicesCoreService, "Choice", "NOT_FOUND_CHOICE"),
        (PrinciplesCoreService, "Principle", "NOT_FOUND_PRINCIPLE"),
    ],
)
async def test_get_entity_hierarchy_missing_uid_returns_not_found(
    service_cls: type[_HierarchyCoreService],
    resource: str,
    expected_code: str,
) -> None:
    backend = AsyncMock()
    backend.get = AsyncMock(return_value=Result.ok(None))
    backend.get_hierarchy_raw = AsyncMock()
    service = service_cls(backend=backend)

    result = await service.get_entity_hierarchy("missing.uid")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.NOT_FOUND
    assert err.code == expected_code
    assert err.details["resource"] == resource
    assert err.details["identifier"] == "missing.uid"
    backend.get.assert_awaited_once_with("missing.uid")
    backend.get_hierarchy_raw.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_entity_hierarchy_empty_uid_returns_validation_error(
    service: TasksCoreService,
) -> None:
    service.backend.get = AsyncMock()
    service.backend.get_hierarchy_raw = AsyncMock()

    result = await service.get_entity_hierarchy("")

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.VALIDATION
    service.backend.get.assert_not_awaited()
    service.backend.get_hierarchy_raw.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_entity_hierarchy_propagates_get_backend_error(
    service: TasksCoreService,
) -> None:
    service.backend.get = AsyncMock(
        return_value=Result.fail(Errors.database(message="boom", operation="get"))
    )
    service.backend.get_hierarchy_raw = AsyncMock()

    result = await service.get_entity_hierarchy("task.1")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.DATABASE
    assert err.code == "DB_GET"
    assert err.message == "boom"
    service.backend.get_hierarchy_raw.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_entity_hierarchy_propagates_hierarchy_raw_error(
    service: TasksCoreService,
) -> None:
    current = Task(uid="task.1", title="Current", user_uid="user_1")
    service.backend.get = AsyncMock(return_value=Result.ok(current))
    service.backend.get_hierarchy_raw = AsyncMock(
        return_value=Result.fail(Errors.database(message="boom", operation="get_hierarchy_raw"))
    )

    result = await service.get_entity_hierarchy("task.1")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.DATABASE
    assert err.code == "DB_GET_HIERARCHY_RAW"
    assert err.message == "boom"
