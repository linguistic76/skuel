"""No statement that merges an edge of a type it is handed can write a focus edge.

A user holds one ``FOCUSES_ON`` edge to a task and one to a goal, and one statement
keeps it so: ``UserBackend.move_focus`` deletes the older edge as it merges the new.
Any other writer that merged the type would leave a user with two. Each writer that
takes its type as an argument is handed ``FOCUSES_ON`` here, on a real graph, between
a user and that user's own task, in both directions: it refuses the type, or its
statement binds no user and matches nothing. The census of those writers is
``tests/unit/test_choice_principle_one_link.py`` (``VARIABLE_TYPED_MERGES``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.persistence.neo4j.bulk_upsert_backend import (
    build_relationship_template,
    relationship_template_params,
)
from adapters.persistence.neo4j.endpoint_queries import (
    PUBLISHED_UIDS_BATCH_PARAMS,
    build_guarded_link_query,
)
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from core.models.relationship_names import RelationshipName
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

pytestmark = pytest.mark.asyncio(loop_scope="session")

FOCUSES_ON = RelationshipName.FOCUSES_ON
USER = seed_user_uid("zzzfocuswriter")
TASK = "task_00000000f0c05001"
NOW = "2026-01-01T00:00:00+00:00"


async def _focus_edges(driver: AsyncDriver) -> list[tuple[str, str]]:
    async with driver.session() as session:
        result = await session.run(
            f"MATCH (a)-[:{FOCUSES_ON.value}]-(b) WHERE a.uid IN $uids "
            "RETURN a.uid AS a, b.uid AS b",
            uids=[USER, TASK],
        )
        return [(row["a"], row["b"]) async for row in result]


async def _wipe(driver: AsyncDriver) -> None:
    async with driver.session() as session:
        await (
            await session.run("MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=[USER, TASK])
        ).consume()


@pytest_asyncio.fixture(loop_scope="session")
async def owned_task(neo4j_driver: AsyncDriver) -> AsyncIterator[AsyncDriver]:
    await _wipe(neo4j_driver)
    async with neo4j_driver.session() as session:
        await (
            await session.run(
                """
                CREATE (u:User {uid: $user, title: $user})
                CREATE (t:Entity:Task {uid: $task, entity_type: 'task', title: 'focus writer task',
                        user_uid: $user, status: 'active', created_at: $now, updated_at: $now})
                CREATE (u)-[:OWNS]->(t)
                """,
                user=USER,
                task=TASK,
                now=NOW,
            )
        ).consume()
    yield neo4j_driver
    await _wipe(neo4j_driver)


# (source, target): the edge as the focus is written, and its reverse.
BOTH_WAYS = [(USER, TASK), (TASK, USER)]


@pytest.mark.parametrize(("source", "target"), BOTH_WAYS, ids=["user-to-task", "task-to-user"])
async def test_the_generic_relationship_writers_refuse_the_type(
    owned_task: AsyncDriver,
    production_backends: dict[str, Any],  # boundary: the backends by name
    source: str,
    target: str,
) -> None:
    """The universal backend's three: one edge, a batch, and an edge with properties."""
    backend = production_backends["tasks_backend"]

    one = await backend.create_relationship(source, target, FOCUSES_ON)
    batch = await backend.create_relationships_batch([(source, target, FOCUSES_ON.value, None)])
    with_properties = await backend.create_relationship_with_properties(
        entity_uid=source,
        target_uid=target,
        relationship_type=FOCUSES_ON,
        direction="outgoing",
        edge_properties={},
    )

    assert one.is_error, one
    assert batch.is_error, batch
    assert with_properties.is_error, with_properties
    assert await _focus_edges(owned_task) == []


async def test_the_executors_batch_is_refused_the_type_by_the_builder(
    owned_task: AsyncDriver,
) -> None:
    """The one batch writer that binds a user end and validates no type."""
    executor = Neo4jQueryExecutor(owned_task)

    with pytest.raises(ValueError, match="FOCUSES_ON is written only by"):
        await executor.create_relationships_batch([(USER, TASK, FOCUSES_ON.value, None)])

    assert await _focus_edges(owned_task) == []


@pytest.mark.parametrize(("source", "target"), BOTH_WAYS, ids=["user-to-task", "task-to-user"])
async def test_an_edge_file_binds_no_user(
    owned_task: AsyncDriver,
    production_backends: dict[str, Any],  # boundary: the backends by name
    source: str,
    target: str,
) -> None:
    rows = await production_backends["ingestion_write_backend"].ingest_edge(
        source, target, FOCUSES_ON, {"created_at": NOW}
    )

    assert rows == []
    assert await _focus_edges(owned_task) == []


@pytest.mark.parametrize("anchor_is_source", [True, False], ids=["anchor-source", "anchor-target"])
@pytest.mark.parametrize(("anchor", "far"), BOTH_WAYS, ids=["user-anchor", "task-anchor"])
async def test_the_guarded_link_binds_no_user(
    owned_task: AsyncDriver, anchor: str, far: str, anchor_is_source: bool
) -> None:
    """The statement behind every link door, handed the type: its anchor and its far
    end are entities, so a user at either end matches nothing."""
    query = build_guarded_link_query(
        FOCUSES_ON, anchor_is_source=anchor_is_source, replace=False, replace_label=None
    )

    async with owned_task.session() as session:
        result = await session.run(
            query,
            {
                **PUBLISHED_UIDS_BATCH_PARAMS,
                "anchor_uid": anchor,
                "expected_owners": [USER],
                "far_uids": [far],
                "far_labels": ["Task", "User"],
                "properties": {},
            },
        )
        rows = [dict(row) async for row in result]

    assert [row for row in rows if row.get("created")] == []
    assert await _focus_edges(owned_task) == []


@pytest.mark.parametrize("direction", ["outgoing", "incoming"])
async def test_a_files_link_field_binds_no_user(owned_task: AsyncDriver, direction: str) -> None:
    """The statement a vault file's link fields are written by, handed the type as a
    field between entities: the file's node is an entity of its own label and the
    target an entity, so a user is neither. (No registered field names the type, and
    the one field that reaches a user is an exercise's teacher:
    ``tests/unit/test_task_and_goal_focus.py``.)"""
    config: dict[str, Any] = {  # boundary: an ingestion relationship config
        "focus": {"rel_type": FOCUSES_ON.value, "target_label": "Entity", "direction": direction}
    }
    as_the_file = build_relationship_template("User", "Entity", config).template
    as_a_target = build_relationship_template("Task", "Entity", config).template

    async with owned_task.session() as session:
        for statement, file_uid, named in ((as_the_file, USER, TASK), (as_a_target, TASK, USER)):
            await (
                await session.run(
                    statement,
                    {
                        "items": [{"uid": file_uid, "focus": [named]}],
                        **relationship_template_params(config),
                    },
                )
            ).consume()

    assert await _focus_edges(owned_task) == []
