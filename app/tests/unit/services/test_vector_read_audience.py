"""A vector read's audience is decided by its label, and the reader rides every index query.

- **The pin.** Every label that carries a vector index (``EmbeddingGeometry.INDEX_LABELS``)
  has a decided audience (``VectorIndexAudience.for_label``), and a label that is a
  domain's agrees with that domain's declared ``DomainConfig.search_visibility``: the
  audience comes from the ``EntityType`` authority, the declaration from the services,
  and this holds the two together. A label added to the tuple with no decided audience,
  or one whose domain declares otherwise, fails it.
- **The refusal.** An owner-only label read with no reader is refused before the text
  is embedded and before any query, as ``SearchRouter.search()`` refuses an unscoped
  search of an owner-only domain.
- **The threading.** Each public read hands the reader to the vector-index chokepoint
  (``VectorSearchBackend.query_vector_index``), and the search rung hands it the
  request's user.

The reads over a real index, with two users, are ``tests/integration/test_vector_read_audience.py``.
"""

from __future__ import annotations

import dataclasses
import importlib
import pkgutil
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import core.services
from core.config.unified_config import VectorSearchConfig
from core.constants import EmbeddingGeometry
from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import SearchVisibility, VectorIndexAudience
from core.models.enums.neo_labels import NeoLabel
from core.models.search_request import SearchRequest
from core.orchestrator.search_router import SearchRouter
from core.services.base_service import BaseService
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.utils.result_simplified import ErrorCategory, Result
from tests.fixtures.llm_doubles import embeddings_double

READER = "user_0123456789abcdef"
# boundary: the service's raw vector hits — {node: Neo4j property map, score}
Hits = Result[list[dict[str, Any]]]

# ---------------------------------------------------------------------------
# The pin
# ---------------------------------------------------------------------------


def _subclasses(cls: type) -> Iterator[type]:
    sub: type
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def _declarations() -> dict[EntityType, set[tuple[SearchVisibility, str]]]:
    """Every search declaration a service makes — its visibility and the property its
    owner clause filters on — by the EntityType its model is."""
    for module in pkgutil.walk_packages(core.services.__path__, "core.services."):
        importlib.import_module(module.name)
    declared: dict[EntityType, set[tuple[SearchVisibility, str]]] = {}
    for cls in set(_subclasses(BaseService)):
        # The services' own declarations — not a test's subclass of one.
        if not cls.__module__.startswith("core."):
            continue
        config = cls.__dict__.get("_config")
        # The Entity base carries a placeholder entity_type, not a domain's.
        if config is None or config.model_class is Entity:
            continue
        if not dataclasses.is_dataclass(config.model_class):
            continue
        fields = {field.name: field for field in dataclasses.fields(config.model_class)}
        entity_type = fields["entity_type"].default if "entity_type" in fields else None
        if not isinstance(entity_type, EntityType):
            continue
        declared.setdefault(entity_type, set()).add(
            (config.get_search_visibility(), config.ownership_property)
        )
    return declared


def _audience_findings() -> list[str]:
    """Each indexed label with no decided audience, or one its domain declares otherwise.

    An owner-only label's owner clause is ``build_search_visibility_clause``'s default
    property, ``user_uid``; a domain that scopes on another property disagrees too.
    """
    declared = _declarations()
    domain_of = {NeoLabel.from_entity_type(t).value: t for t in EntityType}
    findings: list[str] = []
    for label in EmbeddingGeometry.INDEX_LABELS:
        audience = VectorIndexAudience.for_label(label)
        if audience is None:
            findings.append(f"{label}: no audience is decided for its vector index")
            continue
        entity_type = domain_of.get(label)
        if entity_type is None:
            continue
        declarations = declared.get(entity_type, set())
        if not declarations:
            findings.append(f"{label}: no service declares a search visibility for it")
        elif declarations != {(audience.search_visibility(), "user_uid")}:
            findings.append(
                f"{label}: its vector audience is {audience.value} on user_uid, its domain "
                f"declares {sorted(f'{v.value} on {p}' for v, p in declarations)}"
            )
    return findings


def test_every_indexed_label_has_the_audience_its_domain_declares() -> None:
    assert _audience_findings() == []


def test_the_pin_reads_a_label_added_to_the_index_tuple_with_no_audience(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        EmbeddingGeometry, "INDEX_LABELS", (*EmbeddingGeometry.INDEX_LABELS, "Invoice")
    )

    assert _audience_findings() == ["Invoice: no audience is decided for its vector index"]


def test_the_pin_reads_a_label_whose_domain_declares_another_audience(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FormTemplate is not user-owned by the EntityType authority, while its service
    # declares OWNER_ONLY: given a vector index, the two would disagree.
    monkeypatch.setattr(
        EmbeddingGeometry, "INDEX_LABELS", (*EmbeddingGeometry.INDEX_LABELS, "FormTemplate")
    )

    findings = _audience_findings()

    assert len(findings) == 1
    assert findings[0].startswith("FormTemplate: its vector audience is shared on user_uid")


def test_the_indexed_labels_have_the_audiences_this_pr_rests_on() -> None:
    audiences = {
        label: VectorIndexAudience.for_label(label) for label in EmbeddingGeometry.INDEX_LABELS
    }

    assert audiences == {
        "Entity": VectorIndexAudience.PER_ROW,
        "ContentChunk": VectorIndexAudience.CHUNK,
        "ReferenceChunk": VectorIndexAudience.CHUNK,
        "Ku": VectorIndexAudience.SHARED,
        "PathStep": VectorIndexAudience.SHARED,
        "LearningPath": VectorIndexAudience.SHARED,
        "Task": VectorIndexAudience.OWNER_ONLY,
        "Goal": VectorIndexAudience.OWNER_ONLY,
    }


# ---------------------------------------------------------------------------
# The refusal and the threading
# ---------------------------------------------------------------------------


def _service() -> tuple[Neo4jVectorSearchService, MagicMock, AsyncMock]:
    backend = MagicMock()
    backend.query_vector_index = AsyncMock(return_value=Result.ok([]))
    backend.query_fulltext_index = AsyncMock(return_value=Result.ok([]))
    backend.get_node_embedding = AsyncMock(return_value=Result.ok([{"embedding": [0.1]}]))
    backend.get_semantic_relationships = AsyncMock(return_value=Result.ok([]))
    backend.get_learning_states_batch = AsyncMock(return_value=Result.ok([]))
    embed = AsyncMock(return_value=Result.ok([0.1]))
    service = Neo4jVectorSearchService(backend, embeddings_double(embed), VectorSearchConfig())
    return service, backend, embed


async def _call(
    service: Neo4jVectorSearchService, method: str, label: str, viewer: str | None
) -> Hits:
    """One public read of ``label`` as ``viewer`` — the reads that take a viewer."""
    if method == "find_similar_by_vector":
        return await service.find_similar_by_vector(label, [0.1], viewer_uid=viewer)
    if method == "find_similar_by_text":
        return await service.find_similar_by_text(label, "q", viewer_uid=viewer)
    if method == "semantic_enhanced_search":
        return await service.semantic_enhanced_search(label, "q", viewer_uid=viewer)
    if method == "semantic_enhanced_search(context)":
        return await service.semantic_enhanced_search(
            label, "q", context_uids=["task.a.one"], viewer_uid=viewer
        )
    if method == "find_similar_to_node":
        return await service.find_similar_to_node(label, "task.a.one", viewer_uid=viewer)
    if method == "find_similar_by_text_with_metrics":
        result, _ = await service.find_similar_by_text_with_metrics(label, "q", viewer_uid=viewer)
        return result
    raise AssertionError(method)


_REFUSABLE = (
    "find_similar_by_vector",
    "find_similar_by_text",
    "semantic_enhanced_search",
    "semantic_enhanced_search(context)",
    "find_similar_to_node",
    "find_similar_by_text_with_metrics",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Task", "Goal"])
@pytest.mark.parametrize("method", _REFUSABLE)
async def test_an_owner_only_read_with_no_reader_is_refused_before_any_query(
    method: str, label: str
) -> None:
    service, backend, embed = _service()

    result = await _call(service, method, label, None)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.VALIDATION
    backend.query_vector_index.assert_not_awaited()
    backend.get_node_embedding.assert_not_awaited()
    embed.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_label_with_no_decided_audience_is_refused() -> None:
    service, backend, _ = _service()

    result = await service.find_similar_by_vector("Invoice", [0.1], viewer_uid=READER)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.VALIDATION
    backend.query_vector_index.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", _REFUSABLE)
@pytest.mark.parametrize(
    ("label", "audience"),
    [
        ("Task", VectorIndexAudience.OWNER_ONLY),
        ("Entity", VectorIndexAudience.PER_ROW),
        ("Ku", VectorIndexAudience.SHARED),
    ],
)
async def test_every_read_hands_its_reader_and_its_labels_audience_to_the_chokepoint(
    method: str, label: str, audience: VectorIndexAudience
) -> None:
    service, backend, _ = _service()

    result = await _call(service, method, label, READER)

    assert result.is_ok, result
    kwargs = backend.query_vector_index.await_args.kwargs
    assert kwargs == {"audience": audience, "viewer_uid": READER}


@pytest.mark.asyncio
async def test_a_shared_label_needs_no_reader() -> None:
    service, backend, _ = _service()

    result = await service.find_similar_by_vector("PathStep", [0.1])

    assert result.is_ok
    assert backend.query_vector_index.await_args.kwargs == {
        "audience": VectorIndexAudience.SHARED,
        "viewer_uid": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Task", "Ku"])
async def test_learning_aware_search_reads_as_its_user(label: str) -> None:
    service, backend, _ = _service()

    result = await service.learning_aware_search(label, "q", user_uid=READER)

    assert result.is_ok
    assert backend.query_vector_index.await_args.kwargs["viewer_uid"] == READER


@pytest.mark.asyncio
async def test_hybrid_search_hands_its_reader_to_the_vector_half() -> None:
    service, backend, _ = _service()

    await service.hybrid_search("Task", "q", viewer_uid=READER)
    await service.hybrid_search("Task", "q", query_embedding=[0.1], viewer_uid=READER)

    assert [c.kwargs["viewer_uid"] for c in backend.query_vector_index.await_args_list] == [
        READER,
        READER,
    ]


@pytest.mark.asyncio
async def test_a_cross_domain_read_answers_a_refused_label_with_nothing() -> None:
    service, backend, _ = _service()

    result = await service.find_cross_domain_similar([0.1], ["Task", "Ku"])

    assert result.is_ok
    assert result.value == {"Task": [], "Ku": []}
    assert [c.kwargs["audience"] for c in backend.query_vector_index.await_args_list] == [
        VectorIndexAudience.SHARED
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("flags", "method"),
    [
        (
            {"enable_semantic_boost": True, "context_uids": ["task.a.one"]},
            "semantic_enhanced_search",
        ),
        ({"enable_learning_aware": True}, "learning_aware_search"),
    ],
)
async def test_the_search_rung_reads_as_the_requests_user(
    flags: dict[str, bool | list[str]], method: str
) -> None:
    # Not a spec'd mock: the service annotates its constructor with a type imported
    # for type-checking only. The method is name-checked instead.
    assert callable(getattr(Neo4jVectorSearchService, method))
    vector_search = MagicMock()
    setattr(vector_search, method, AsyncMock(return_value=Result.ok([])))
    router = SearchRouter(vector_search_service=vector_search)
    request = SearchRequest(
        query_text="q", entity_types=[EntityType.TASK], user_uid=READER, **flags
    )

    await router._semantic_or_learning_search(EntityType.TASK, request, limit=10)

    call = getattr(vector_search, method).await_args
    reader = call.kwargs.get("viewer_uid", call.kwargs.get("user_uid"))
    assert reader == READER
    assert call.kwargs["label"] == NeoLabel.TASK.value
