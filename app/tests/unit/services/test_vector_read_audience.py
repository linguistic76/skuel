"""An index read's audience is decided by its label, and the reader rides every index query.

- **The pin.** Every label a vector or fulltext index is built over
  (``EmbeddingGeometry.INDEX_LABELS``, ``FULLTEXT_INDEX_DEFINITIONS``) has a decided
  audience (``IndexReadAudience.for_label``), and a label that is a domain's agrees with
  that domain's declared ``DomainConfig.search_visibility``: the audience comes from the
  ``EntityType`` authority, the declaration from the services, and this holds the two
  together. A label added with no decided audience, or one whose domain declares
  otherwise, fails it; there is no exemption.
- **The refusal.** An owner-only or addressed label read with no reader, and any read of
  a chunk label, is refused before the text is embedded and before any query, as
  ``SearchRouter.search()`` refuses an unscoped search of an owner-only domain.
- **The threading.** Each public read hands the reader to the entity index doors
  (``VectorSearchBackend.query_vector_index``, ``query_fulltext_index``,
  ``get_node_embedding``), and the search rung hands it the request's user.

The reads over real indexes, with two users, are ``tests/integration/test_vector_read_audience.py``.
"""

from __future__ import annotations

import dataclasses
import importlib
import pkgutil
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest

import core.services
from adapters.persistence.neo4j import neo4j_schema_manager as schema_manager
from core.config.unified_config import VectorSearchConfig
from core.constants import EmbeddingGeometry
from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import IndexReadAudience, SearchVisibility
from core.models.enums.neo_labels import NeoLabel
from core.models.search_request import SearchRequest
from core.orchestrator.search_router import SearchRouter
from core.ports.query_types import HybridSearchHit, IndexHit
from core.services.base_service import BaseService
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.utils.result_simplified import ErrorCategory, Result
from tests.fixtures.llm_doubles import embeddings_double

READER = "user_0123456789abcdef"
# boundary: the service's raw vector hits — {node: Neo4j property map, score}
Hits = Result[list[IndexHit]] | Result[list[HybridSearchHit]]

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
        # The Entity base names no type, so it is no domain's declaration.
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


def _indexed_labels() -> list[tuple[str, str]]:
    """Every label a search index is built over, with the kind of index — read live."""
    vector = [(label, "vector") for label in EmbeddingGeometry.INDEX_LABELS]
    fulltext = [(label.value, "fulltext") for label, _ in schema_manager.FULLTEXT_INDEX_DEFINITIONS]
    return vector + fulltext


def _audience_findings() -> list[str]:
    """Each indexed label with no decided audience, or one its domain declares otherwise.

    Both populations are read: the vector index labels and the fulltext index
    labels. An owner-only label's owner clause is ``build_search_visibility_clause``'s
    default property, ``user_uid``; a domain that scopes on another property
    disagrees too.
    """
    declared = _declarations()
    domain_of = {NeoLabel.from_entity_type(t).value: t for t in EntityType}
    findings: list[str] = []
    for label, index in _indexed_labels():
        audience = IndexReadAudience.for_label(label)
        if audience is None:
            findings.append(f"{label}: no audience is decided for its {index} index")
            continue
        entity_type = domain_of.get(label)
        if entity_type is None:
            continue
        declarations = declared.get(entity_type, set())
        agrees = declarations == {(audience.search_visibility(), "user_uid")}
        if not declarations:
            findings.append(f"{label}: no service declares a search visibility for it")
        elif not agrees:
            findings.append(
                f"{label}: its {index} audience is {audience.value} on user_uid, its domain "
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


def test_the_pin_reads_the_fulltext_population(monkeypatch: pytest.MonkeyPatch) -> None:
    # FormTemplate has a fulltext index and no vector index: a disagreement on it can
    # only be seen through the fulltext population.
    real = IndexReadAudience.for_label

    def form_template_owner_only(label: str) -> IndexReadAudience | None:
        return IndexReadAudience.OWNER_ONLY if label == "FormTemplate" else real(label)

    monkeypatch.setattr(IndexReadAudience, "for_label", form_template_owner_only)

    assert _audience_findings() == [
        "FormTemplate: its fulltext audience is owner_only on user_uid, "
        "its domain declares ['public on user_uid']"
    ]


def test_the_vector_index_labels_have_exactly_these_audiences() -> None:
    audiences = {
        label: IndexReadAudience.for_label(label) for label in EmbeddingGeometry.INDEX_LABELS
    }

    assert audiences == {
        "Entity": IndexReadAudience.PER_ROW,
        "ContentChunk": IndexReadAudience.CHUNK,
        "ReferenceChunk": IndexReadAudience.CHUNK,
        "Ku": IndexReadAudience.SHARED,
        "PathStep": IndexReadAudience.SHARED,
        "LearningPath": IndexReadAudience.SHARED,
        "Task": IndexReadAudience.OWNER_ONLY,
        "Goal": IndexReadAudience.OWNER_ONLY,
    }


def test_a_fulltext_label_is_shared_for_curriculum_addressed_for_revisions_else_owner_only() -> (
    None
):
    audiences = {
        label.value: IndexReadAudience.for_label(label.value)
        for label, _ in schema_manager.FULLTEXT_INDEX_DEFINITIONS
    }

    shared = {"Ku", "PathStep", "LearningPath", "Exercise", "FormTemplate"}
    addressed = {"RevisedExercise"}
    assert {
        label for label, audience in audiences.items() if audience is IndexReadAudience.SHARED
    } == shared
    assert {
        label
        for label, audience in audiences.items()
        if audience is IndexReadAudience.OWNER_OR_ADDRESSEE
    } == addressed
    assert {
        label for label, audience in audiences.items() if audience is IndexReadAudience.OWNER_ONLY
    } == set(audiences) - shared - addressed


def test_a_revised_exercise_is_the_one_addressed_type() -> None:
    # Owned by the teacher who sent it, addressed to the student it answers
    # (ADR-091 S1); every other type's reader is its owner, or anyone.
    addressed = {t for t in EntityType if t.is_addressed()}

    assert addressed == {EntityType.REVISED_EXERCISE}
    assert all(t.is_user_owned() for t in addressed)


def test_an_addressed_label_is_read_by_its_owner_or_its_addressee() -> None:
    audience = IndexReadAudience.for_label("RevisedExercise")

    assert audience is IndexReadAudience.OWNER_OR_ADDRESSEE
    assert audience.search_visibility() is SearchVisibility.OWNER_OR_ADDRESSEE
    assert audience.requires_viewer()
    assert audience.filters_rows()
    assert not audience.has_own_reader()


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
    if method == "hybrid_search":
        hybrid = await service.hybrid_search(label, "q", viewer_uid=viewer)
        return Result.fail(hybrid) if hybrid.is_error else Result.ok(list(hybrid.value))
    raise AssertionError(method)


_REFUSABLE = (
    "find_similar_by_vector",
    "find_similar_by_text",
    "semantic_enhanced_search",
    "semantic_enhanced_search(context)",
    "find_similar_to_node",
    "find_similar_by_text_with_metrics",
    "hybrid_search",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Task", "Goal", "RevisedExercise"])
@pytest.mark.parametrize("method", _REFUSABLE)
async def test_an_owner_only_read_with_no_reader_is_refused_before_any_query(
    method: str, label: str
) -> None:
    service, backend, embed = _service()

    result = await _call(service, method, label, None)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.VALIDATION
    backend.query_vector_index.assert_not_awaited()
    backend.query_fulltext_index.assert_not_awaited()
    backend.get_node_embedding.assert_not_awaited()
    embed.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["ContentChunk", "ReferenceChunk"])
@pytest.mark.parametrize("method", _REFUSABLE)
async def test_a_chunk_label_is_refused_at_the_entity_door_before_any_query(
    method: str, label: str
) -> None:
    # Each chunk index has its own walled reader; the entity door refuses both,
    # whoever the reader is.
    service, backend, embed = _service()

    result = await _call(service, method, label, READER)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.VALIDATION
    backend.query_vector_index.assert_not_awaited()
    backend.query_fulltext_index.assert_not_awaited()
    backend.get_node_embedding.assert_not_awaited()
    embed.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_cross_domain_read_answers_a_chunk_label_with_nothing() -> None:
    service, backend, _ = _service()

    result = await service.find_cross_domain_similar(
        [0.1], ["ContentChunk", "ReferenceChunk"], viewer_uid=READER
    )

    assert result.value == {"ContentChunk": [], "ReferenceChunk": []}
    backend.query_vector_index.assert_not_awaited()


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
        ("Task", IndexReadAudience.OWNER_ONLY),
        ("RevisedExercise", IndexReadAudience.OWNER_OR_ADDRESSEE),
        ("Entity", IndexReadAudience.PER_ROW),
        ("Ku", IndexReadAudience.SHARED),
    ],
)
async def test_every_read_hands_its_reader_and_its_labels_audience_to_the_chokepoint(
    method: str, label: str, audience: IndexReadAudience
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
        "audience": IndexReadAudience.SHARED,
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
async def test_hybrid_search_hands_its_reader_to_both_halves() -> None:
    service, backend, _ = _service()

    await service.hybrid_search("Task", "q", viewer_uid=READER)
    await service.hybrid_search("Task", "q", query_embedding=[0.1], viewer_uid=READER)

    reader = {"audience": IndexReadAudience.OWNER_ONLY, "viewer_uid": READER}
    assert [c.kwargs for c in backend.query_fulltext_index.await_args_list] == [reader, reader]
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
        IndexReadAudience.SHARED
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "audience"),
    [
        ("Task", IndexReadAudience.OWNER_ONLY),
        ("RevisedExercise", IndexReadAudience.OWNER_OR_ADDRESSEE),
        ("Entity", IndexReadAudience.PER_ROW),
        ("Ku", IndexReadAudience.SHARED),
    ],
)
async def test_the_anchor_is_read_as_its_reader(label: str, audience: IndexReadAudience) -> None:
    service, backend, _ = _service()

    await service.find_similar_to_node(label, "task.a.one", viewer_uid=READER)

    assert backend.get_node_embedding.await_args.kwargs == {
        "audience": audience,
        "viewer_uid": READER,
    }


@pytest.mark.asyncio
async def test_an_anchor_the_reader_may_not_read_answers_as_a_missing_one() -> None:
    # The backend answers no row for both: a uid that names nothing, and another
    # user's node — the service cannot tell them apart, and says not-found.
    service, backend, _ = _service()
    backend.get_node_embedding = AsyncMock(return_value=Result.ok([]))

    result = await service.find_similar_to_node("Task", "task.b.one", viewer_uid=READER)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.NOT_FOUND


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        pytest.param([{"embedding": [1, 0.5]}], [1.0, 0.5], id="a-vector"),
        pytest.param([{"embedding": None}], None, id="no-vector"),
        pytest.param([{"embedding": []}], None, id="an-empty-one"),
        pytest.param([], None, id="no-row"),
    ],
)
async def test_stored_vector_answers_the_nodes_vector_or_none(
    rows: list[dict[str, object]], expected: list[float] | None
) -> None:
    service, backend, _ = _service()
    backend.get_node_embedding = AsyncMock(return_value=Result.ok(rows))

    result = await service.stored_vector("PathStep", "ps.a.one")

    assert result.is_ok, result
    assert result.value == expected
    assert backend.get_node_embedding.await_args.kwargs == {
        "audience": IndexReadAudience.SHARED,
        "viewer_uid": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored", [["bad"], [0.1, None], "0.1,0.2", [True, False], False, 0, "", {}]
)
async def test_a_stored_vector_that_is_no_list_of_numbers_is_a_failed_result(
    stored: object,
) -> None:
    """A value the property should never hold fails the read as a ``Result``, for the
    curriculum ranking and ``find_similar_to_node`` alike; nothing is raised."""
    service, backend, _ = _service()
    backend.get_node_embedding = AsyncMock(return_value=Result.ok([{"embedding": stored}]))

    direct = await service.stored_vector("PathStep", "ps.a.one")
    through = await service.find_similar_to_node("PathStep", "ps.a.one")

    for result in (direct, through):
        assert result.is_error
        assert result.expect_error().category is ErrorCategory.DATABASE
    backend.query_vector_index.assert_not_awaited()


@pytest.mark.asyncio
async def test_stored_vector_of_an_owner_only_label_with_no_reader_is_refused() -> None:
    service, backend, _ = _service()

    result = await service.stored_vector("Task", "task.a.one")

    assert result.is_error
    backend.get_node_embedding.assert_not_awaited()
