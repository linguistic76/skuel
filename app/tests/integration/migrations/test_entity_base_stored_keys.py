"""The Entity base's leftover stored keys, census and removal, against a real Neo4j.

``scripts/migrations/entity_base_stored_keys_2026_12.py`` takes a key off the nodes of
the types that do not declare it, or a value no door accepts. Its first entry:
``domain: "knowledge"`` on any entity, which names a kind and is no category.

Held here: the census counts those nodes by type and writes nothing; the removal takes
the value off them and touches nothing else (a subject area, another key); a second run
finds nothing; and a Task created through the production backend stores no ``domain``.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from core.models.task.task import Task
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from types import ModuleType

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts/migrations/entity_base_stored_keys_2026_12.py"
)
OWNER = seed_user_uid("stored_keys_owner")
STAMP = "2026-12-01T10:00:00+00:00"

# uid, label, entity_type, stored domain (None = no key)
SEEDS = [
    ("task_00000000000000a1", "Task", "task", "knowledge"),
    ("task_00000000000000a2", "Task", "task", "knowledge"),
    ("task_00000000000000a3", "Task", "task", None),
    ("goal_00000000000000a1", "Goal", "goal", "knowledge"),
    ("goal_00000000000000a2", "Goal", "goal", "health"),
    ("choice_00000000000000a1", "Choice", "choice", "personal"),
    ("ue_00000000000000a1", "UserEntry", "user_entry", "knowledge"),
    ("ku.keys.breath", "Ku", "ku", "knowledge"),
    ("ps.keys.breath", "PathStep", "path_step", "knowledge"),
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("entity_base_stored_keys", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _stored(driver: AsyncDriver) -> dict[str, str | None]:
    async with driver.session() as session:
        result = await session.run(
            "MATCH (n:Entity) WHERE n.uid IN $uids RETURN n.uid AS uid, n.domain AS domain",
            uids=[uid for uid, *_ in SEEDS],
        )
        return {record["uid"]: record["domain"] async for record in result}


@pytest.fixture
async def seeded(clean_neo4j, neo4j_driver) -> None:
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $owner}) ON CREATE SET u.title = $owner", owner=OWNER
        )
        for uid, label, entity_type, domain in SEEDS:
            owned = entity_type not in ("ku", "path_step")
            await session.run(
                f"""
                CREATE (n:Entity:{label} {{uid: $uid, title: $uid, entity_type: $entity_type,
                                          created_at: datetime($stamp), updated_at: datetime($stamp),
                                          description: 'kept'}})
                SET n.domain = $domain
                WITH n
                FOREACH (_ IN CASE WHEN $owned THEN [1] ELSE [] END |
                    SET n.user_uid = $owner)
                WITH n
                MATCH (u:User {{uid: $owner}})
                FOREACH (_ IN CASE WHEN $owned THEN [1] ELSE [] END |
                    MERGE (u)-[:OWNS]->(n))
                """,
                uid=uid,
                entity_type=entity_type,
                domain=domain,
                stamp=STAMP,
                owner=OWNER,
                owned=owned,
            )


async def test_the_census_counts_the_default_by_type_and_writes_nothing(
    seeded, neo4j_driver
) -> None:
    migration = _load()
    before = await _stored(neo4j_driver)

    counts = await migration.census(neo4j_driver)

    assert counts == {
        "domain = 'knowledge'": {"goal": 1, "ku": 1, "path_step": 1, "task": 2, "user_entry": 1}
    }
    assert await _stored(neo4j_driver) == before


async def test_the_removal_takes_knowledge_off_and_leaves_every_subject_area(
    seeded, neo4j_driver
) -> None:
    migration = _load()

    changed = await migration.remove(neo4j_driver)

    assert changed == 6
    assert await _stored(neo4j_driver) == {
        "task_00000000000000a1": None,
        "task_00000000000000a2": None,
        "task_00000000000000a3": None,
        "goal_00000000000000a1": None,
        "goal_00000000000000a2": "health",
        "choice_00000000000000a1": "personal",
        "ue_00000000000000a1": None,
        "ku.keys.breath": None,
        "ps.keys.breath": None,
    }
    async with neo4j_driver.session() as session:
        kept = await (
            await session.run(
                "MATCH (n:Entity) WHERE n.uid IN $uids AND n.description = 'kept' "
                "RETURN count(n) AS kept",
                uids=[uid for uid, *_ in SEEDS],
            )
        ).single()
    assert kept["kept"] == len(SEEDS)


async def test_a_second_run_finds_nothing(seeded, neo4j_driver) -> None:
    migration = _load()
    await migration.remove(neo4j_driver)

    assert await migration.census(neo4j_driver) == {"domain = 'knowledge'": {}}
    assert await migration.remove(neo4j_driver) == 0


async def test_a_created_task_stores_no_domain(clean_neo4j, neo4j_driver) -> None:
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $owner}) ON CREATE SET u.title = $owner", owner=OWNER
        )
    backend = build_production_backends(neo4j_driver)["tasks_backend"]
    task = Task(uid="task_00000000000000b1", title="Write the report", user_uid=OWNER)

    created = await backend.create(task)

    assert created.is_ok, created.expect_error()
    assert created.value.domain is None
    async with neo4j_driver.session() as session:
        node = await (
            await session.run(
                "MATCH (n:Task {uid: $uid}) RETURN n.domain AS domain, keys(n) AS keys",
                uid=task.uid,
            )
        ).single()
    assert node["domain"] is None
    assert "domain" not in node["keys"]
    read = await backend.get(task.uid)
    assert read.is_ok, read.expect_error()
    assert read.value is not None
    assert read.value.domain is None


async def test_a_step_with_no_domain_reads_none_through_its_own_readers(
    seeded, neo4j_driver
) -> None:
    migration = _load()
    await migration.remove(neo4j_driver)
    steps = build_production_backends(neo4j_driver)["ps_backend"]

    one = await steps.get_step_with_knowledge("ps.keys.breath")
    listed = await steps.list_steps_raw(None, 10, 0, "s.created_at", "ASC")

    assert one.is_ok, one.expect_error()
    assert one.value is not None
    assert one.value.domain is None
    assert listed.is_ok, listed.expect_error()
    assert [step.domain for step in listed.value if step.uid == "ps.keys.breath"] == [None]


async def test_a_category_chosen_while_the_removal_waits_is_kept(seeded, neo4j_driver) -> None:
    """The removal reads its condition again once it holds the node's lock."""
    migration = _load()
    edited = "task_00000000000000a1"

    async with neo4j_driver.session() as session:
        editor = await session.begin_transaction()
        await editor.run("MATCH (n:Entity {uid: $uid}) SET n.domain = 'health'", uid=edited)
        removal = asyncio.create_task(migration.remove(neo4j_driver))
        await asyncio.sleep(1.5)
        # The removal matched the committed ``knowledge`` and waits on the editor's lock.
        assert not removal.done()
        await editor.commit()
    changed = await removal

    assert changed == 5
    assert (await _stored(neo4j_driver))[edited] == "health"
