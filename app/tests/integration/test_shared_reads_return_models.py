"""The shared search, temporal and hierarchy reads hand a service the model the mapper reads.

Held against a real graph, through the service methods the app calls, for the reads every
domain's ``BaseService`` inherits (ADR-092 D2, D8):

- three reads no other integration test reaches answer the user's stored entities as
  models: ``search_array_field``, ``get_overdue`` and ``TimeQueryMixin.get_active``;
- a result read from a node that stores a vector carries none of it, so no JSON answer
  does (the vector is node state);
- ``visibility`` is the node's, never the model's default, a Ku's included (D8.3);
- a node the mapper refuses fails the list, and the read answers that as a ``Result``
  — the backend's SYSTEM error, from a decorated read and from an undecorated one — never
  an exception out of the service (D8.1, D8.4);
- a stored ``metadata`` reaches the reader parsed and frozen.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING

import pytest

from adapters.inbound.boundary import jsonable_content
from core.models.enums import EntityStatus
from core.models.enums.metadata_enums import Visibility
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.services.ku.ku_search_service import KuSearchService
from core.services.tasks.tasks_search_service import TasksSearchService
from core.utils.result_simplified import ErrorCategory
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID

pytestmark = pytest.mark.asyncio

MARK = "sharedreads"
VECTOR = tuple([0.25] * 1024)


def _today() -> date:
    return today_in(current_zone())


async def _user(driver: AsyncDriver, name: str) -> UserUID:
    uid = seed_user_uid(name)
    async with driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid, u.created_at = datetime()",
            uid=uid,
        )
    return uid


async def _set(driver: AsyncDriver, uid: str, key: str, value: object) -> None:
    """Store ``value`` under ``key`` on the node, as a raw-Cypher writer would."""
    async with driver.session() as session:
        await session.run(
            f"MATCH (n:Entity {{uid: $uid}}) SET n.{key} = $value", uid=uid, value=value
        )


async def _task(tasks_backend, user: UserUID, slug: str, **fields: object) -> Task:
    created = await tasks_backend.create(
        Task(uid=f"task.{MARK}.{slug}", title=f"{MARK} {slug}", user_uid=user, **fields)
    )
    assert created.is_ok, created
    return created.value


async def test_the_three_unreached_reads_answer_the_users_entities_as_models(
    tasks_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_unreached")
    overdue = await _task(
        tasks_backend, user, "overdue", due_date=_today() - timedelta(days=3), tags=(f"{MARK}tag",)
    )
    later = await _task(tasks_backend, user, "later", due_date=_today() + timedelta(days=3))
    await _task(tasks_backend, user, "done", status=EntityStatus.COMPLETED)
    search = TasksSearchService(backend=tasks_backend)

    by_array = await search.search_array_field("tags", f"{MARK}tag", user_uid=user)
    past_due = await search.get_overdue(user_uid=user)
    active = await search.get_active(user)

    for result in (by_array, past_due, active):
        assert result.is_ok, result
        assert all(type(task) is Task for task in result.value)
    assert [task.uid for task in by_array.value] == [overdue.uid]
    assert [task.uid for task in past_due.value] == [overdue.uid]
    assert {task.uid for task in active.value} == {overdue.uid, later.uid}
    assert by_array.value[0].due_date == overdue.due_date
    assert by_array.value[0].tags == (f"{MARK}tag",)


async def test_a_search_result_of_an_embedded_node_carries_no_vector(
    tasks_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_vector")
    task = await _task(tasks_backend, user, "vector")
    await _set(neo4j_driver, task.uid, "embedding", list(VECTOR))

    found = await TasksSearchService(backend=tasks_backend).search(MARK, user_uid=user)

    assert found.is_ok, found
    (result,) = found.value
    assert "embedding" not in vars(result)
    (answer,) = jsonable_content(found.value)
    assert answer["uid"] == task.uid
    assert "embedding" not in answer


async def test_visibility_is_the_nodes_for_a_type_whose_dto_never_carried_it(
    ku_backend, neo4j_driver, clean_neo4j
) -> None:
    created = await ku_backend.create(
        Ku(uid=f"ku.{MARK}.private", title=f"{MARK} private", visibility=Visibility.PRIVATE)
    )
    assert created.is_ok, created

    found = await KuSearchService(backend=ku_backend).search(MARK)

    assert found.is_ok, found
    (ku,) = found.value
    assert ku.uid == f"ku.{MARK}.private"
    assert ku.visibility is Visibility.PRIVATE


@pytest.mark.stores_unreadable_value(
    "a Ku stores a visibility no Visibility names: the mapper's refusal is under test"
)
async def test_a_node_the_mapper_refuses_fails_the_list_as_a_result(
    ku_backend, neo4j_driver, clean_neo4j
) -> None:
    for slug in ("sound", "stray"):
        created = await ku_backend.create(Ku(uid=f"ku.{MARK}.{slug}", title=f"{MARK} {slug}"))
        assert created.is_ok, created
    await _set(neo4j_driver, f"ku.{MARK}.stray", "visibility", f"{MARK}-stray")

    found = await KuSearchService(backend=ku_backend).search(MARK)

    assert found.is_error
    assert found.expect_error().category is ErrorCategory.SYSTEM
    assert "visibility" in found.expect_error().message


@pytest.mark.stores_unreadable_value(
    "a task stores a status no EntityStatus names: the backend's refusal is under test"
)
async def test_a_failed_read_is_the_backends_result_on_a_decorated_and_a_bare_read(
    tasks_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_failed")
    task = await _task(tasks_backend, user, "stray")
    await _set(neo4j_driver, task.uid, "status", f"{MARK}-stray")
    search = TasksSearchService(backend=tasks_backend)

    # search is decorated by with_error_handling; TimeQueryMixin.get_active is not.
    for found in (await search.search(MARK, user_uid=user), await search.get_active(user)):
        assert found.is_error
        assert found.expect_error().category is ErrorCategory.SYSTEM
        assert "status" in found.expect_error().message


async def test_a_stored_metadata_comes_back_parsed_and_frozen(
    tasks_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_metadata")
    metadata = {"source": "probe", "counts": {"read": 2}, "seen": ["a", "b"]}
    task = await _task(tasks_backend, user, "metadata", metadata=metadata)
    search = TasksSearchService(backend=tasks_backend)

    for found in (await search.search(MARK, user_uid=user), await search.get_active(user)):
        assert found.is_ok, found
        (read,) = found.value
        assert read.uid == task.uid
        assert isinstance(read.metadata, MappingProxyType)
        assert dict(read.metadata) == metadata
