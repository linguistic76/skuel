"""A semantic predicate is a reading of the one link between a pair, and readings accumulate.

Driven through the writer the staged ``create_semantic_*`` facade methods call
(``SemanticRelationshipLinker`` → ``merge_semantic_edge`` → ``build_semantic_merge``), and read
back through the readers that would see it: the predicate filter (``find_by_semantic_filter``),
the keyed and batched link reads, the lateral reader and the vector boost read. Two predicates
of one edge type between one pair are one edge, both found; the plain readers answer the far
end once. An edge with no readings — a link no semantic write reached — is no answer to a
predicate filter, and a reader with no filter reads it by its edge type.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from structlog.testing import capture_logs
from structlog.typing import EventDict

from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType as S
from core.models.goal.goal_request import GoalCreateRequest
from core.models.habit.habit_request import HabitCreateRequest
from core.models.relationship_names import RelationshipName
from core.models.task.task_request import TaskCreateRequest
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import seed_published_path_step, wipe
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp
    from services_bootstrap._container import Services

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "semwriterlink"
USER = seed_user_uid(MARK)
KU = f"ku.{MARK}.functions"
KU_PEER = f"ku.{MARK}.peer"
STEP = f"ps.{MARK}.step"
CURRICULUM = (KU, KU_PEER, STEP)
THEORY = S.REQUIRES_THEORETICAL_UNDERSTANDING
PRACTICE = S.REQUIRES_PRACTICAL_APPLICATION


async def _run(
    services: Services,
    cypher: str,
    **params: Any,  # boundary: cypher parameters
) -> list[dict[str, Any]]:  # boundary: cypher rows
    driver = services.neo4j_driver
    assert driver is not None
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


async def _edges(
    services: Services, src: str, rel: RelationshipName, dst: str
) -> list[dict[str, Any]]:  # boundary: edge property maps
    rows = await _run(
        services,
        f"MATCH (:Entity {{uid: $s}})-[r:{rel.value}]->(:Entity {{uid: $d}}) RETURN properties(r) AS p",
        s=src,
        d=dst,
    )
    return [dict(row["p"]) for row in rows]


@pytest_asyncio.fixture(loop_scope="session")
async def services(skuel_app: FastHTMLApp) -> AsyncIterator[Services]:
    services: Services = skuel_app.state.services
    driver = services.neo4j_driver

    async def clean() -> None:
        await wipe(driver, USER, MARK)
        await _run(
            services, "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=list(CURRICULUM)
        )

    await clean()
    await _run(services, "MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=USER)
    for uid in (KU, KU_PEER):
        await _run(
            services,
            "MERGE (k:Entity:Ku {uid: $uid}) ON CREATE SET k.updated_at = datetime() SET k.title = $uid, k.entity_type = 'ku', "
            "k.status = 'active', k.created_at = '2000-01-01T00:00:00+00:00'",
            uid=uid,
        )
    await seed_published_path_step(driver, STEP, "step")
    yield services
    await clean()


async def _goal(services: Services) -> str:
    assert services.goals is not None
    created = await services.goals.create_goal(GoalCreateRequest(title="Two readings"), USER)
    assert created.is_ok, created
    return created.value.uid


async def _habit(services: Services, title: str) -> str:
    assert services.habits is not None
    created = await services.habits.create_habit(HabitCreateRequest(title=title), USER)
    assert created.is_ok, created
    return created.value.uid


async def test_two_readings_of_one_edge_type_are_one_link_holding_both(services: Services) -> None:
    """No predicate is lost to the many-to-one collapse — held at the writer the doors would use."""
    goals = services.goals
    assert goals is not None
    goal = await _goal(services)
    assert (await goals.link_goal_to_knowledge(goal, KU)).is_ok
    for predicate in (THEORY, PRACTICE):
        written = await goals.create_semantic_goal_relationship(goal, KU, predicate, 0.9)
        assert written.is_ok, written

    rels = goals.relationships
    for asked in ([THEORY], [PRACTICE], [THEORY, PRACTICE]):
        found = await rels.find_by_semantic_filter(KU, USER, semantic_types=asked)
        assert found.is_ok, found
        assert [g.uid for g in found.value] == [goal], asked

    edges = await _edges(services, goal, RelationshipName.REQUIRES_KNOWLEDGE, KU)
    assert len(edges) == 1
    assert edges[0]["semantic_types"] == [THEORY.value, PRACTICE.value]
    assert edges[0]["proficiency_required"] == "intermediate"  # the owner's link, kept

    related = await rels.get_related_uids("knowledge", goal)
    batch = await rels.batch_get_related_uids("knowledge", [goal])
    assert related.is_ok and related.value == [KU]
    assert batch.is_ok and batch.value == {goal: [KU]}


async def test_two_readings_between_two_habits_show_once_to_the_lateral_reader(
    services: Services,
) -> None:
    habits = services.habits
    assert habits is not None and services.lateral_orchestrator is not None
    first = await _habit(services, f"{MARK} first")
    second = await _habit(services, f"{MARK} second")
    rels = habits.relationships
    for predicate in (S.DEVELOPS_SKILL, S.PRACTICES_SKILL):
        written = await rels.create_semantic_relationship(first, second, predicate, 0.9)
        assert written.is_ok, written

    for predicate in (S.DEVELOPS_SKILL, S.PRACTICES_SKILL):
        found = await rels.find_by_semantic_filter(second, USER, semantic_types=[predicate])
        assert found.is_ok and [h.uid for h in found.value] == [first], predicate
    edges = await _edges(services, first, RelationshipName.RELATED_TO, second)
    assert [edge["semantic_types"] for edge in edges] == [
        [S.DEVELOPS_SKILL.value, S.PRACTICES_SKILL.value]
    ]
    keyed = await rels.get_related_uids("related_habits", first)
    assert keyed.is_ok and keyed.value == [second]
    lateral = await services.lateral_orchestrator.lateral_service.get_lateral_relationships(
        first, user_uid=USER, domain_service=habits
    )
    assert lateral.is_ok and len(lateral.value) == 1


async def test_a_link_with_no_readings_answers_no_predicate_filter(services: Services) -> None:
    """A confident link that holds no reading — one grounding inferred — is no answer to a filter.

    Seeded by the grounding writer itself, which stores a confidence (the vector similarity)
    and no reading; the owner's link stores no confidence, so it would be dropped by the
    confidence floor before its readings were read.
    """
    tasks = services.tasks
    assert tasks is not None
    task = (await tasks.create_task(TaskCreateRequest(title="Inferred only"), USER)).value.uid
    grounding = build_production_backends(services.neo4j_driver)["task_grounding_backend"]
    inferred = await grounding.write_applies_knowledge(task, KU, 0.7)
    assert inferred.is_ok and inferred.value is True, inferred
    [edge] = await _edges(services, task, RelationshipName.APPLIES_KNOWLEDGE, KU)
    assert edge["confidence"] == 0.7 and "semantic_types" not in edge

    found = await tasks.relationships.find_by_semantic_filter(
        KU, USER, min_confidence=0.5, semantic_types=[S.APPLIES_KNOWLEDGE_TO]
    )
    assert found.is_ok and found.value == []


# Concurrency. The semantic writer locks the pair's two nodes — the lower uid first — before
# it reads the link, so its writes onto one pair run one at a time in either direction.
# Without the locks concurrent writes deadlock (each MERGE takes shared locks and upgrades);
# locked subject-then-object, a write a → b and one b → a deadlock the same way. The app's
# driver sends a statement a deadlock ended again (``TimedSession.run``), so a write out of
# order mostly lands all the same, and the order shows only in its log: a race fails on a
# statement sent again, as well as on a write refused once its sends ran out. Rounds repeat
# because a deadlock is likely, not certain, in any one round. The lock orders only semantic
# writes: the owner's link write locks its anchor first and grounding its entity first.
RACE_ROUNDS = 5
RELATED_PREDICATES = [p for p in S if p.to_neo4j_name() is RelationshipName.RELATED_TO]


def _sent_again(logs: list[EventDict]) -> list[str]:
    """The statements the app's driver sent again after a deadlock, by their heads."""
    return [str(line["statement"]) for line in logs if line.get("event") == SENT_AGAIN]


async def _related(services: Services, a: str, b: str) -> list[list[str]]:
    edges = await _edges(services, a, RelationshipName.RELATED_TO, b)
    return [edge.get("semantic_types", []) for edge in edges]


async def test_concurrent_readings_onto_one_pair_are_all_held(services: Services) -> None:
    habits = services.habits
    assert habits is not None
    rels = habits.relationships
    predicates = RELATED_PREDICATES[:20]
    for round_ in range(RACE_ROUNDS):
        a = await _habit(services, f"{MARK} race {round_} a")
        b = await _habit(services, f"{MARK} race {round_} b")
        with capture_logs() as logs:
            written = await asyncio.gather(
                *(rels.create_semantic_relationship(a, b, p, 0.9) for p in predicates)
            )
        refused = [w.expect_error().message for w in written if w.is_error]
        assert not refused, (round_, refused[:2])
        assert not _sent_again(logs), (round_, _sent_again(logs)[:2])
        [readings] = await _related(services, a, b)
        assert len(readings) == len(set(readings)) == len(predicates), (round_, readings)
        assert set(readings) == {p.value for p in predicates}


async def test_opposite_direction_writes_onto_one_pair_do_not_deadlock(
    services: Services,
) -> None:
    habits = services.habits
    assert habits is not None
    rels = habits.relationships
    forward, backward = RELATED_PREDICATES[:5], RELATED_PREDICATES[5:10]
    for round_ in range(RACE_ROUNDS):
        a = await _habit(services, f"{MARK} both ways {round_} a")
        b = await _habit(services, f"{MARK} both ways {round_} b")
        with capture_logs() as logs:
            written = await asyncio.gather(
                *(rels.create_semantic_relationship(a, b, p, 0.9) for p in forward),
                *(rels.create_semantic_relationship(b, a, p, 0.9) for p in backward),
            )
        refused = [w.expect_error().message for w in written if w.is_error]
        assert not refused, (round_, refused[:2])
        assert not _sent_again(logs), (round_, _sent_again(logs)[:2])
        assert [set(r) for r in await _related(services, a, b)] == [{p.value for p in forward}]
        assert [set(r) for r in await _related(services, b, a)] == [{p.value for p in backward}]


async def test_the_vector_boost_reads_each_reading_and_an_unread_edge_by_its_type(
    services: Services,
) -> None:
    """One row per reading, each carrying the link's confidence; no readings → the edge type."""
    assert services.ps is not None
    rels = services.ps.relationships
    for predicate in (THEORY, S.BUILDS_ON_FOUNDATION):
        written = await rels.create_semantic_relationship(STEP, KU, predicate, 0.8)
        assert written.is_ok, written
    # A content-vault edge (``prepare_edge_data``'s shape): confidence and provenance, no readings.
    await _run(
        services,
        "MATCH (s:Entity {uid: $s}), (k:Entity {uid: $k}) "
        "CREATE (s)-[:RELATED_TO {confidence: 0.7, source: 'research', "
        "created_at: '2000-01-01T00:00:00', updated_at: '2000-01-01T00:00:00'}]->(k)",
        s=STEP,
        k=KU_PEER,
    )
    backend = build_production_backends(services.neo4j_driver)["vector_search_backend"]
    rows = await backend.get_semantic_relationships(STEP, [KU, KU_PEER])
    assert rows.is_ok, rows
    assert sorted((row["relationship_type"], row["confidence"]) for row in rows.value) == [
        ("RELATED_TO", 0.7),
        (S.BUILDS_ON_FOUNDATION.value, 0.8),
        (THEORY.value, 0.8),
    ]
