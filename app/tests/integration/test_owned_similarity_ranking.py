"""
The owner's similarity ranking, in the graph
============================================

``rank_owned_by_similarity`` ranks one user's nodes of a label by the vectors stored on
them, in one Cypher statement (``vector.similarity.cosine``, an exhaustive scan). It is
what the six Activity ``find_similar_*`` methods answer with; no vector is read into a
model. Measured here over a real graph with two users:

- the answer is the ranking Python computes from the same vectors
  (``normalized_cosine_similarity``, the ``[0, 1]`` scale), order and scores;
- the source, a node with no vector, another user's nodes (though nearer), a node of
  another label, a vector of another length and a zero vector are all left out (the
  server refuses the last two as arguments, which would fail the whole statement);
- ``limit`` keeps the top, and a tie is in uid order;
- a source with no stored vector answers ``None`` (ask again with a vector) when there
  is something to rank, and ``[]`` when there is nothing;
- a source the user does not own ranks nothing;
- ``TasksAIService.find_similar_tasks``, the door's method, answers that ranking, and
  embeds the source's text once only when the source stores no vector.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from core.constants import EmbeddingGeometry
from core.models.enums.entity_enums import EntityType
from core.models.type_hints import EntityUID, UserUID
from core.services.tasks.tasks_ai_service import TasksAIService
from core.utils.embedding_text_builder import build_embedding_text
from core.utils.result_simplified import Result
from core.utils.vector_math import normalized_cosine_similarity
from tests.fixtures.llm_doubles import embeddings_double, scripted_llm
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from services_bootstrap._backends import Backends

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

OWNER = seed_user_uid("osr_owner")
OTHER = seed_user_uid("osr_other")
DIM = EmbeddingGeometry.DIMENSION


def _vector(second: float, third: float = 0.0) -> list[float]:
    vector = [0.0] * DIM
    vector[0], vector[1], vector[2] = 1.0, second, third
    return vector


SOURCE = "task.osr.source"
BARE_SOURCE = "task.osr.bare-source"

# uid, label, entity_type, owner, stored vector (None: the node stores none)
SEEDS: list[tuple[str, str, str, UserUID, list[float] | None]] = [
    (SOURCE, "Task", "task", OWNER, _vector(0.0)),
    (BARE_SOURCE, "Task", "task", OWNER, None),
    ("task.osr.near", "Task", "task", OWNER, _vector(0.1)),
    ("task.osr.mid", "Task", "task", OWNER, _vector(0.6)),
    ("task.osr.far", "Task", "task", OWNER, _vector(3.0)),
    # opposite the source: the bottom of the scale, 0.0, not a negative cosine
    ("task.osr.opposite", "Task", "task", OWNER, [-1.0] + [0.0] * (DIM - 1)),
    # two nodes at one distance: the tie is in uid order
    ("task.osr.tie-a", "Task", "task", OWNER, _vector(0.3)),
    ("task.osr.tie-b", "Task", "task", OWNER, _vector(0.0, 0.3)),
    ("task.osr.no-vector", "Task", "task", OWNER, None),
    ("task.osr.short-vector", "Task", "task", OWNER, [1.0, 0.0, 0.0]),
    # the server refuses a zero vector as an argument: left out, the ranking still answers
    ("task.osr.zero-vector", "Task", "task", OWNER, [0.0] * DIM),
    ("goal.osr.owned", "Goal", "goal", OWNER, _vector(0.0)),
    ("task.osr.others-nearest", "Task", "task", OTHER, _vector(0.0)),
    ("task.osr.others-source", "Task", "task", OTHER, _vector(0.2)),
]
VECTORS = {uid: vector for uid, _, _, _, vector in SEEDS}
RANKABLE = [
    "task.osr.near",
    "task.osr.mid",
    "task.osr.far",
    "task.osr.opposite",
    "task.osr.tie-a",
    "task.osr.tie-b",
]


def _python_ranking(query: list[float], exclude: str) -> list[tuple[EntityUID, float]]:
    """What ranking the stored vectors in Python answers: score descending, then uid."""
    scored = [
        (EntityUID(uid), normalized_cosine_similarity(query, VECTORS[uid] or []))
        for uid in RANKABLE
        if uid != exclude
    ]
    return sorted(scored, key=_by_score_then_uid)


def _by_score_then_uid(row: tuple[EntityUID, float]) -> tuple[float, str]:
    return (-row[1], row[0])


def _assert_same_ranking(
    answered: list[tuple[EntityUID, float]], expected: list[tuple[EntityUID, float]]
) -> None:
    assert [uid for uid, _ in answered] == [uid for uid, _ in expected]
    assert [score for _, score in answered] == pytest.approx(
        [score for _, score in expected], abs=1e-6
    )


@pytest_asyncio.fixture
async def seeded(neo4j_driver: AsyncDriver, clean_neo4j: None) -> AsyncIterator[None]:
    async with neo4j_driver.session() as session:
        await session.run(
            "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
            users=[OWNER, OTHER],
        )
        for uid, label, entity_type, owner, vector in SEEDS:
            await session.run(
                f"""
                MATCH (u:User {{uid: $owner}})
                CREATE (u)-[:OWNS]->(n:Entity:{label} {{uid: $uid, created_at: datetime(), updated_at: datetime()}})
                SET n.title = $uid, n.description = 'what ' + $uid + ' is',
                    n.entity_type = $entity_type, n.status = 'active', n.user_uid = $owner
                FOREACH (_ IN CASE WHEN $vector IS NULL THEN [] ELSE [1] END |
                    SET n.embedding = $vector)
                """,
                uid=uid,
                entity_type=entity_type,
                owner=owner,
                vector=vector,
            )
    yield
    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (u:User) WHERE u.uid IN $users DETACH DELETE u", users=[OWNER, OTHER]
        )


async def test_the_ranking_is_the_one_python_computes_from_the_same_vectors(
    seeded: None, production_backends: Backends
) -> None:
    backend = production_backends["tasks_backend"]

    result = await backend.rank_owned_by_similarity(OWNER, SOURCE, 50)

    assert result.is_ok, result
    expected = _python_ranking(VECTORS[SOURCE] or [], exclude=SOURCE)
    assert result.value is not None
    _assert_same_ranking(result.value, expected)
    # Six of the thirteen other nodes: the two with no vector, the short vector, the
    # zero vector, the goal and both of the other user's tasks are left out.
    assert [uid for uid, _ in result.value] == [
        "task.osr.near",
        "task.osr.tie-a",
        "task.osr.tie-b",
        "task.osr.mid",
        "task.osr.far",
        "task.osr.opposite",
    ]
    assert result.value[-1][1] == pytest.approx(0.0, abs=1e-6)


async def test_limit_keeps_the_top_of_the_ranking(
    seeded: None, production_backends: Backends
) -> None:
    result = await production_backends["tasks_backend"].rank_owned_by_similarity(OWNER, SOURCE, 2)

    assert result.is_ok, result
    assert [uid for uid, _ in result.value or []] == ["task.osr.near", "task.osr.tie-a"]


async def test_a_source_with_no_stored_vector_asks_for_one_then_ranks_by_it(
    seeded: None, production_backends: Backends
) -> None:
    backend = production_backends["tasks_backend"]

    asked = await backend.rank_owned_by_similarity(OWNER, BARE_SOURCE, 50)
    assert asked.is_ok, asked
    assert asked.value is None

    query = _vector(0.6)
    given = await backend.rank_owned_by_similarity(OWNER, BARE_SOURCE, 50, vector=query)
    assert given.is_ok, given
    assert given.value is not None
    # the source ranks too now: it is another node of the owner's, with a vector
    expected = sorted(
        [
            *_python_ranking(query, exclude=BARE_SOURCE),
            (
                EntityUID(SOURCE),
                normalized_cosine_similarity(query, VECTORS[SOURCE] or []),
            ),
        ],
        key=_by_score_then_uid,
    )
    _assert_same_ranking(given.value, expected)
    assert given.value[0][0] == "task.osr.mid"


async def test_a_given_vector_outranks_the_stored_one(
    seeded: None, production_backends: Backends
) -> None:
    query = _vector(3.0)

    result = await production_backends["tasks_backend"].rank_owned_by_similarity(
        OWNER, SOURCE, 1, vector=query
    )

    assert result.is_ok, result
    assert [uid for uid, _ in result.value or []] == ["task.osr.far"]


async def test_nothing_to_rank_answers_empty_whatever_the_source_stores(
    seeded: None, production_backends: Backends
) -> None:
    """The owner's one goal has no other goal to rank against; nor has an unowned source."""
    goals = production_backends["goals_backend"]
    tasks = production_backends["tasks_backend"]

    alone = await goals.rank_owned_by_similarity(OWNER, "goal.osr.owned", 5)
    not_owned = await tasks.rank_owned_by_similarity(OWNER, "task.osr.others-source", 5)
    missing = await tasks.rank_owned_by_similarity(OWNER, "task.osr.no-such-task", 5)

    for result in (alone, not_owned, missing):
        assert result.is_ok, result
        assert result.value == []


async def test_each_owner_ranks_only_their_own(seeded: None, production_backends: Backends) -> None:
    result = await production_backends["tasks_backend"].rank_owned_by_similarity(
        OTHER, "task.osr.others-source", 50
    )

    assert result.is_ok, result
    assert [uid for uid, _ in result.value or []] == ["task.osr.others-nearest"]


async def test_find_similar_tasks_answers_the_graphs_ranking(
    seeded: None, production_backends: Backends
) -> None:
    create_embedding = AsyncMock(return_value=Result.ok(_vector(0.6)))
    service = TasksAIService(
        backend=production_backends["tasks_backend"],
        llm_service=scripted_llm(""),
        embeddings_service=embeddings_double(create_embedding),
    )

    stored = await service.find_similar_tasks(SOURCE, limit=3)

    assert stored.is_ok, stored
    _assert_same_ranking(stored.value, _python_ranking(VECTORS[SOURCE] or [], exclude=SOURCE)[:3])
    create_embedding.assert_not_awaited()

    embedded = await service.find_similar_tasks(BARE_SOURCE, limit=1)

    assert embedded.is_ok, embedded
    assert [uid for uid, _ in embedded.value] == ["task.osr.mid"]
    source = await production_backends["tasks_backend"].get(BARE_SOURCE)
    create_embedding.assert_awaited_once_with(build_embedding_text(EntityType.TASK, source.value))
