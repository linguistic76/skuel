"""The Entity base's leftover stored keys, census and removal, against a real Neo4j.

``scripts/migrations/entity_base_stored_keys_2026_12.py`` takes a key off the nodes of
the types that do not declare it, or a value no door accepts. Its first entry:
``domain: "knowledge"`` on any entity, which names a kind and is no category. Then
``content``, ``summary``, ``word_count``, ``parent_entity_uid`` and ``created_by``, each
on the types whose model does not declare it.

Held here: the census counts those nodes by type and writes nothing; the removal takes
the value off them and touches nothing else (a subject area, another key, the same key
on a type that declares it); a second run finds nothing; and a Task created through the
production backend stores none of the six.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from core.models.enums.entity_enums import EntityType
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
            owned = EntityType(entity_type).is_user_owned()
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
        "domain = 'knowledge'": {"goal": 1, "ku": 1, "path_step": 1, "task": 2, "user_entry": 1},
        "content": {},
        "summary": {},
        "word_count": {},
        "parent_entity_uid": {},
        "created_by": {},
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

    assert await migration.census(neo4j_driver) == {
        "domain = 'knowledge'": {},
        "content": {},
        "summary": {},
        "word_count": {},
        "parent_entity_uid": {},
        "created_by": {},
    }
    assert await migration.remove(neo4j_driver) == 0


# uid, label, entity_type, the three keys as stored (None = no key)
BODY_SEEDS: list[tuple[str, str, str, str | None, str | None, int | None]] = [
    # An Activity holding an empty summary and a count of 0.
    ("task_00000000000000b1", "Task", "task", None, "", 0),
    ("goal_00000000000000b1", "Goal", "goal", "a stray body", "a stray summary", 3),
    # Each type keeps the keys its model declares and loses the others.
    ("ue_00000000000000b1", "UserEntry", "user_entry", "what I wrote", "", 3),
    ("res.keys.book", "Resource", "resource", "the descriptor body", "", 0),
    ("lp.keys.path", "LearningPath", "learning_path", None, "a short account", 0),
    ("ps.keys.step", "PathStep", "path_step", "a body left inline", "", 120),
    ("ku.keys.atom", "Ku", "ku", None, "", 45),
]


async def _bodies(driver: AsyncDriver) -> dict[str, tuple[str | None, str | None, int | None]]:
    async with driver.session() as session:
        result = await session.run(
            "MATCH (n:Entity) WHERE n.uid IN $uids "
            "RETURN n.uid AS uid, n.content AS content, n.summary AS summary, "
            "n.word_count AS word_count",
            uids=[uid for uid, *_ in BODY_SEEDS],
        )
        return {
            record["uid"]: (record["content"], record["summary"], record["word_count"])
            async for record in result
        }


@pytest.fixture
async def seeded_bodies(clean_neo4j, neo4j_driver) -> None:
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $owner}) ON CREATE SET u.title = $owner", owner=OWNER
        )
        for uid, label, entity_type, content, summary, word_count in BODY_SEEDS:
            await session.run(
                f"""
                CREATE (n:Entity:{label} {{uid: $uid, title: $uid, entity_type: $entity_type,
                                          created_at: datetime($stamp), updated_at: datetime($stamp),
                                          description: 'kept'}})
                SET n.content = $content, n.summary = $summary, n.word_count = $word_count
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
                content=content,
                summary=summary,
                word_count=word_count,
                stamp=STAMP,
                owner=OWNER,
                owned=EntityType(entity_type).is_user_owned(),
            )


@pytest.mark.stores_undeclared_key("the keys the removal exists to take off, left by a census")
async def test_the_census_counts_each_key_on_the_types_that_do_not_declare_it(
    seeded_bodies, neo4j_driver
) -> None:
    migration = _load()
    before = await _bodies(neo4j_driver)

    counts = await migration.census(neo4j_driver)

    assert counts == {
        "domain = 'knowledge'": {},
        "content": {"goal": 1, "path_step": 1},
        "summary": {"goal": 1, "ku": 1, "path_step": 1, "resource": 1, "task": 1, "user_entry": 1},
        "word_count": {"goal": 1, "learning_path": 1, "resource": 1, "task": 1},
        "parent_entity_uid": {},
        "created_by": {},
    }
    assert await _bodies(neo4j_driver) == before


@pytest.mark.stores_undeclared_key("the keys the removal exists to take off, seeded for it")
async def test_the_removal_leaves_each_key_on_the_types_that_declare_it(
    seeded_bodies, neo4j_driver
) -> None:
    migration = _load()

    removed = await migration.remove(neo4j_driver)

    assert removed == 12
    assert await _bodies(neo4j_driver) == {
        "task_00000000000000b1": (None, None, None),
        "goal_00000000000000b1": (None, None, None),
        "ue_00000000000000b1": ("what I wrote", None, 3),
        "res.keys.book": ("the descriptor body", None, None),
        "lp.keys.path": (None, "a short account", None),
        "ps.keys.step": (None, None, 120),
        "ku.keys.atom": (None, None, 45),
    }
    assert await migration.census(neo4j_driver) == {
        "domain = 'knowledge'": {},
        "content": {},
        "summary": {},
        "word_count": {},
        "parent_entity_uid": {},
        "created_by": {},
    }


async def test_a_created_task_stores_none_of_the_removed_keys(clean_neo4j, neo4j_driver) -> None:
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
    assert not {
        "domain",
        "content",
        "summary",
        "word_count",
        "parent_entity_uid",
        "created_by",
    } & set(node["keys"])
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


# uid, label, entity_type, the two provenance keys as stored (None = no key)
PROVENANCE_SEEDS: list[tuple[str, str, str, str | None, str | None]] = [
    # Types that declare neither: both leave.
    ("task_00000000000000c1", "Task", "task", "task_00000000000000c0", "user_stray"),
    ("ku.keys.made", "Ku", "ku", "ku.keys.source", "system"),
    # An entry names who wrote it and was made from nothing.
    ("ue_00000000000000c1", "UserEntry", "user_entry", "ue_00000000000000c0", OWNER),
    # A path keeps the author its vault file names.
    ("lp.keys.made", "LearningPath", "learning_path", None, "system"),
    # A revised exercise keeps both.
    ("re_00000000000000c1", "RevisedExercise", "revised_exercise", "er_00000000000000c1", OWNER),
]


async def _provenance(driver: AsyncDriver) -> dict[str, tuple[str | None, str | None]]:
    async with driver.session() as session:
        result = await session.run(
            "MATCH (n:Entity) WHERE n.uid IN $uids "
            "RETURN n.uid AS uid, n.parent_entity_uid AS made_from, n.created_by AS created_by",
            uids=[uid for uid, *_ in PROVENANCE_SEEDS],
        )
        return {
            record["uid"]: (record["made_from"], record["created_by"]) async for record in result
        }


@pytest.fixture
async def seeded_provenance(clean_neo4j, neo4j_driver) -> None:
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $owner}) ON CREATE SET u.title = $owner", owner=OWNER
        )
        for uid, label, entity_type, made_from, created_by in PROVENANCE_SEEDS:
            await session.run(
                f"""
                CREATE (n:Entity:{label} {{uid: $uid, title: $uid, entity_type: $entity_type,
                                          created_at: datetime($stamp), updated_at: datetime($stamp),
                                          description: 'kept'}})
                SET n.parent_entity_uid = $made_from, n.created_by = $created_by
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
                made_from=made_from,
                created_by=created_by,
                stamp=STAMP,
                owner=OWNER,
                owned=EntityType(entity_type).is_user_owned(),
            )


@pytest.mark.stores_undeclared_key("the keys the removal exists to take off, seeded for it")
async def test_the_removal_leaves_who_wrote_a_thing_on_the_types_that_record_it(
    seeded_provenance, neo4j_driver
) -> None:
    migration = _load()

    counts = await migration.census(neo4j_driver)
    removed = await migration.remove(neo4j_driver)

    assert counts["parent_entity_uid"] == {"ku": 1, "task": 1, "user_entry": 1}
    assert counts["created_by"] == {"ku": 1, "task": 1}
    assert removed == 5
    assert await _provenance(neo4j_driver) == {
        "task_00000000000000c1": (None, None),
        "ku.keys.made": (None, None),
        "ue_00000000000000c1": (None, OWNER),
        "lp.keys.made": (None, "system"),
        "re_00000000000000c1": ("er_00000000000000c1", OWNER),
    }


def test_a_key_a_type_holds_as_node_state_is_not_taken_off_it() -> None:
    """A Ku carries the substance counters as node state: its Cypher reads them."""
    migration = _load()

    spared = set(EntityType) - set(migration.types_not_holding("times_applied_in_tasks"))

    assert spared == {EntityType.KU, EntityType.PATH_STEP}
    assert EntityType.KU in migration.types_not_holding("content")
