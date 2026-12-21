"""``BaseAIService._rank_similar_entities`` asks the backend for the ranking.

The shared tail of the six Activity ``find_similar_*`` methods. The ranking is
the backend's (``rank_owned_by_similarity``, over the vectors stored on the
nodes); the helper states the owner, embeds the source's canonical text once
when the backend says the source stores no vector, and asks again with it. An
embedding failure is the ranking's failure, and with nothing to rank nothing is
embedded. The Cypher half, against a real graph, is
``tests/integration/test_owned_similarity_ranking.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, call

import pytest

from core.constants import QueryLimit
from core.models.enums.entity_enums import EntityType
from core.models.task.task import Task
from core.models.type_hints import EntityUID, UserUID
from core.services.base_ai_service import BaseAIService
from core.utils.embedding_text_builder import build_embedding_text
from core.utils.result_simplified import ErrorCategory, Errors, Result
from tests.fixtures.llm_doubles import embeddings_double

OWNER = UserUID("user_1")
SOURCE = Task(uid="task.src", title="Source", description="what it is", user_uid=OWNER)
RANKED = [(EntityUID("task.near"), 0.99), (EntityUID("task.far"), 0.5)]


class _StubAIService(BaseAIService[object, Task]):
    _service_name = "test.ai"


def _service(create_embedding: AsyncMock | None = None) -> _StubAIService:
    return _StubAIService(backend=object(), embeddings_service=embeddings_double(create_embedding))


def _ranker(*answers: Result[list[tuple[EntityUID, float]] | None]) -> AsyncMock:
    ranker = AsyncMock()
    ranker.rank_owned_by_similarity = AsyncMock(side_effect=list(answers))
    return ranker


@pytest.mark.asyncio
async def test_the_backends_ranking_is_the_answer_and_nothing_is_embedded() -> None:
    create_embedding = AsyncMock()
    ranker = _ranker(Result.ok(RANKED))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER, limit=2
    )

    assert result.is_ok
    assert result.value == RANKED
    ranker.rank_owned_by_similarity.assert_awaited_once_with(OWNER, "task.src", 2)
    create_embedding.assert_not_awaited()


@pytest.mark.asyncio
async def test_source_without_a_vector_is_embedded_once_from_its_canonical_text() -> None:
    create_embedding = AsyncMock(return_value=Result.ok([0.0, 1.0]))
    ranker = _ranker(Result.ok(None), Result.ok(RANKED))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER, limit=5
    )

    assert result.is_ok
    assert result.value == RANKED
    create_embedding.assert_awaited_once_with(build_embedding_text(EntityType.TASK, SOURCE))
    assert ranker.rank_owned_by_similarity.await_args_list == [
        call(OWNER, "task.src", 5),
        call(OWNER, "task.src", 5, vector=[0.0, 1.0]),
    ]


@pytest.mark.asyncio
async def test_embedding_failure_is_the_rankings_failure() -> None:
    create_embedding = AsyncMock(
        return_value=Result.fail(Errors.integration(message="quota", service="embeddings"))
    )
    ranker = _ranker(Result.ok(None))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER
    )

    assert result.is_error
    error = result.expect_error()
    assert error.category == ErrorCategory.INTEGRATION
    # the embedding client's own failure, not one the ranking manufactured
    assert "quota" in error.message
    assert ranker.rank_owned_by_similarity.await_count == 1


@pytest.mark.asyncio
async def test_nothing_to_rank_answers_empty_before_any_embedding() -> None:
    create_embedding = AsyncMock()
    ranker = _ranker(Result.ok([]))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER
    )

    assert result.is_ok
    assert result.value == []
    create_embedding.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_embeddings_service_and_no_source_vector_is_unavailable() -> None:
    service = _StubAIService(backend=object())
    ranker = _ranker(Result.ok(None))

    result = await service._rank_similar_entities(ranker, SOURCE, EntityType.TASK, user_uid=OWNER)

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.SYSTEM


@pytest.mark.asyncio
@pytest.mark.parametrize("failing_call", [0, 1])
async def test_a_failed_backend_read_is_the_rankings_failure(failing_call: int) -> None:
    failure: Result[list[tuple[EntityUID, float]] | None] = Result.fail(
        Errors.database(operation="rank_owned_by_similarity", message="graph gone")
    )
    answers = [failure] if failing_call == 0 else [Result.ok(None), failure]
    ranker = _ranker(*answers)
    create_embedding = AsyncMock(return_value=Result.ok([0.0, 1.0]))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER
    )

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.DATABASE


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, -1])
async def test_a_limit_below_one_is_refused_before_the_backend_is_asked(limit: int) -> None:
    ranker = _ranker(Result.ok(RANKED))

    result = await _service()._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER, limit=limit
    )

    assert result.is_error
    error = result.expect_error()
    assert error.category == ErrorCategory.VALIDATION
    assert error.details["field"] == "limit"
    ranker.rank_owned_by_similarity.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_all_zero_embedding_of_the_source_is_an_integration_failure() -> None:
    """The server refuses a zero vector as a query: the ranking is not asked with one."""
    create_embedding = AsyncMock(return_value=Result.ok([0.0, 0.0, 0.0]))
    ranker = _ranker(Result.ok(None))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER
    )

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.INTEGRATION
    assert ranker.rank_owned_by_similarity.await_count == 1


@pytest.mark.asyncio
async def test_a_limit_above_the_cap_is_the_cap_on_both_asks() -> None:
    create_embedding = AsyncMock(return_value=Result.ok([0.0, 1.0]))
    ranker = _ranker(Result.ok(None), Result.ok(RANKED))

    result = await _service(create_embedding)._rank_similar_entities(
        ranker, SOURCE, EntityType.TASK, user_uid=OWNER, limit=2**70
    )

    assert result.is_ok
    assert ranker.rank_owned_by_similarity.await_args_list == [
        call(OWNER, "task.src", QueryLimit.MAXIMUM),
        call(OWNER, "task.src", QueryLimit.MAXIMUM, vector=[0.0, 1.0]),
    ]
