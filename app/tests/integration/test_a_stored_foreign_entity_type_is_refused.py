"""A node storing another kind's ``entity_type`` fails the mapper's read, naming the field.

One learner owns two open tasks, written by a raw statement the way a node written before
the write gate holds a value: one stores ``entity_type: 'task'``, the other ``'goal'``.
Each test reads one thing:

- the misfiled task's backend read, alone and in a list, answers SYSTEM with the mapper's
  refusal, naming the field and both kinds, and logs it once; its sibling reads;
- the rich context builds, holds the sibling, and names the misfiled task in
  ``unread_rich_nodes`` with the same refusal;
- the stored-value census names it.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from adapters.persistence.neo4j.backends.activity_backends import TasksBackend
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.persistence.neo4j.user_context_queries import UserContextQueryExecutor
from core.models.enums.entity_enums import EntityType
from core.models.type_hints import UserUID
from core.models.user.user import User
from core.services.user.user_context_builder import UserContextBuilder
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.stores_unreadable_value("a task stored with entity_type 'goal', refused"),
]

_OWNER = seed_user_uid("foreign_kind")
_MISFILED = "task.misfiled-as-goal"
_SIBLING = "task.filed-as-task"
_REFUSAL = f"Task {_MISFILED!r}: stored entity_type='goal' is unreadable (names the kind 'goal', not 'task')"


@pytest_asyncio.fixture
async def tasks(neo4j_driver, clean_neo4j, production_backends) -> TasksBackend:
    """The owner, the two tasks and their ownership edges; the Tasks backend."""
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $owner}) ON CREATE SET u.title = $owner "
            "WITH u UNWIND $tasks AS task "
            "CREATE (t:Entity:Task {uid: task.uid, title: task.title, user_uid: $owner, "
            "entity_type: task.entity_type, status: 'active', created_at: datetime(), updated_at: datetime()}) "
            "CREATE (u)-[:OWNS]->(t)",
            owner=_OWNER,
            tasks=[
                {"uid": _SIBLING, "title": "Filed", "entity_type": "task"},
                {"uid": _MISFILED, "title": "Misfiled", "entity_type": "goal"},
            ],
        )
    return production_backends["tasks_backend"]


async def test_the_backend_read_answers_the_mappers_refusal(tasks: TasksBackend) -> None:
    with capture_logs() as logs:
        read = await tasks.get(_MISFILED)

    assert read.is_error
    assert read.expect_error().category is ErrorCategory.SYSTEM
    assert read.expect_error().message == _REFUSAL
    assert [
        (line["event"], line.get("field"))
        for line in logs
        if line.get("event") == "Unreadable stored value"
    ] == [("Unreadable stored value", "entity_type")]


async def test_a_list_holding_it_answers_the_same_refusal(tasks: TasksBackend) -> None:
    listed = await tasks.find_by(user_uid=_OWNER)

    assert listed.is_error
    assert listed.expect_error().message == _REFUSAL


async def test_its_sibling_of_its_own_kind_reads(tasks: TasksBackend) -> None:
    read = await tasks.get(_SIBLING)

    assert read.is_ok, read.error
    assert read.value is not None
    assert read.value.entity_type is EntityType.TASK


async def test_the_rich_context_names_it_and_holds_its_sibling(
    tasks: TasksBackend, neo4j_driver
) -> None:
    builder = UserContextBuilder(UserContextQueryExecutor(Neo4jQueryExecutor(neo4j_driver)))
    user = User(uid=_OWNER, title="foreign kind", email="foreign-kind@test.com")

    built = await builder.build_rich_user_context(UserUID(_OWNER), user)

    assert built.is_ok, built.error
    assert [
        (node.kind, node.uid, node.title, node.reason) for node in built.value.unread_rich_nodes
    ] == [(EntityType.TASK, _MISFILED, "Misfiled", _REFUSAL)]
    assert set(built.value.active_task_uids) == {_SIBLING, _MISFILED}
    assert [item["entity"].uid for item in built.value.entities_rich["tasks"]] == [_SIBLING]


async def test_the_stored_value_census_names_it(tasks: TasksBackend, production_backends) -> None:
    census = await production_backends["stored_value_census_backend"].read_unreadable()

    assert census.is_ok, census.error
    assert [(found.entity_class, found.uid, found.field) for found in census.value] == [
        ("Task", _MISFILED, "entity_type")
    ]
