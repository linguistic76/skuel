"""Every MASTERED writer reports whether its write was the transition — atomically.

Three backends write ``(User)-[:MASTERED]->(…)`` — ``_LearningStateMixin.mark_mastered``
(report approval and the derived step), ``KuBackend.mark_mastered`` (the Ku page's
"understood") and ``UserBackend.record_knowledge_mastery`` (the pathways progress
route). Each reads the edge's prior existence in the same statement and returns it as
``was_mastered``: False for the write that created the edge, True for every repeat.
The publishers hang on that flag, so it is pinned against real Neo4j for all three —
including under concurrency: the flag is set inside the ``MERGE``, under its lock, so
N simultaneous first writes report exactly one transition and leave one edge. Neo4j may
refuse one of the N with a transient ``DeadlockDetected`` (node-vs-relationship lock
cycle between two MERGEs of the same pair); on this test's raw driver (``neo4j_driver``)
that write fails loudly — the app's driver sends it again (``TimedSession.run``) — so the
probe counts transitions among the writes that landed.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio

from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

USER = seed_user_uid("transition_flag")
KU_A = "ku.flag.a"
KU_B = "ku.flag.b"
KU_C = "ku.flag.c"
KU_DRAFT = "ku.flag.draft"


@pytest_asyncio.fixture
async def graph(neo4j_driver, clean_neo4j) -> None:
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $u}) ON CREATE SET u.title = $u", u=USER)
        await session.run(
            """
            CREATE (:Entity:Ku {uid: $a, entity_type: 'ku', title: 'A', created_at: datetime(), updated_at: datetime()})
            CREATE (:Entity:Ku {uid: $b, entity_type: 'ku', title: 'B', created_at: datetime(), updated_at: datetime()})
            CREATE (:Entity:Ku {uid: $c, entity_type: 'ku', title: 'C', created_at: datetime(), updated_at: datetime()})
            CREATE (:Entity:Ku {uid: $d, entity_type: 'ku', title: 'D',
                                publication_state: 'draft', created_at: datetime(), updated_at: datetime()})
            """,
            a=KU_A,
            b=KU_B,
            c=KU_C,
            d=KU_DRAFT,
        )


@pytest.mark.asyncio
async def test_learning_state_writer(neo4j_driver, graph) -> None:
    backend = build_production_backends(neo4j_driver)["ps_backend"]
    now = datetime.now(UTC).isoformat()

    first = await backend.mark_mastered(USER, KU_A, now, 0.8, "report_approval")
    assert first.is_ok and first.value == [{"mastery_score": 0.8, "was_mastered": False}]

    repeat = await backend.mark_mastered(USER, KU_A, now, 0.95, "report_approval")
    assert repeat.is_ok and repeat.value == [{"mastery_score": 0.95, "was_mastered": True}]

    missing = await backend.mark_mastered(USER, "ku.flag.nope", now, 0.8, "report_approval")
    assert missing.is_ok and missing.value == [], "no entity, no row — never a false transition"


@pytest.mark.asyncio
async def test_ku_backend_writer(neo4j_driver, graph) -> None:
    backend = build_production_backends(neo4j_driver)["ku_backend"]

    first = await backend.mark_mastered(USER, KU_B, mastery_score=0.7, method="self_report")
    assert first.is_ok and first.value == [{"mastery_score": 0.7, "was_mastered": False}]

    repeat = await backend.mark_mastered(USER, KU_B, mastery_score=0.7, method="self_report")
    assert repeat.is_ok and repeat.value == [{"mastery_score": 0.7, "was_mastered": True}]

    draft = await backend.mark_mastered(USER, KU_DRAFT, mastery_score=0.7, method="self_report")
    assert draft.is_ok and draft.value == [], "a draft Ku is admitted by no learner write"
    assert await _edge_count(neo4j_driver, KU_DRAFT) == 0


@pytest.mark.asyncio
async def test_user_backend_writer(neo4j_driver, graph) -> None:
    backend = build_production_backends(neo4j_driver)["users_backend"]

    first = await backend.record_knowledge_mastery(USER, KU_C, 0.85)
    assert first.is_ok and first.value == {"mastery_score": 0.85, "was_mastered": False}

    repeat = await backend.record_knowledge_mastery(USER, KU_C, 0.9)
    assert repeat.is_ok and repeat.value == {"mastery_score": 0.9, "was_mastered": True}


def _first_row_flag(write) -> bool:
    """``was_mastered`` of a list-returning writer's one row."""
    return bool(write.value[0]["was_mastered"])


def _single_row_flag(write) -> bool:
    """``was_mastered`` of the single-row writer."""
    return bool(write.value["was_mastered"])


async def _edge_count(neo4j_driver, ku_uid: str) -> int:
    async with neo4j_driver.session() as session:
        result = await session.run(
            "MATCH (:User {uid: $u})-[m:MASTERED]->(:Entity {uid: $k}) RETURN count(m) AS n",
            u=USER,
            k=ku_uid,
        )
        return int((await result.single())["n"])


@pytest.mark.asyncio
async def test_concurrent_first_writes_report_one_transition(neo4j_driver, graph) -> None:
    backends = build_production_backends(neo4j_driver)
    ps = backends["ps_backend"]
    ku = backends["ku_backend"]
    user = backends["users_backend"]
    now = datetime.now(UTC).isoformat()

    learning_state = await asyncio.gather(
        *(ps.mark_mastered(USER, KU_A, now, 0.8, "report_approval") for _ in range(6))
    )
    ku_page = await asyncio.gather(
        *(ku.mark_mastered(USER, KU_B, mastery_score=0.7, method="self_report") for _ in range(6))
    )
    pathways = await asyncio.gather(
        *(user.record_knowledge_mastery(USER, KU_C, 0.85) for _ in range(6))
    )

    for label, writes, flag_of in (
        ("learning-state", learning_state, _first_row_flag),
        ("ku-page", ku_page, _first_row_flag),
        ("pathways", pathways, _single_row_flag),
    ):
        landed = [w for w in writes if w.is_ok]
        refused = [w for w in writes if w.is_error]
        assert all("DeadlockDetected" in str(w.error) for w in refused), (
            f"{label}: a concurrent write failed for a reason other than lock contention"
        )
        assert landed, f"{label}: no write landed"
        flags = [flag_of(w) for w in landed]
        assert flags.count(False) == 1, f"{label}: {flags.count(False)} transitions reported"
    for ku_uid in (KU_A, KU_B, KU_C):
        assert await _edge_count(neo4j_driver, ku_uid) == 1
