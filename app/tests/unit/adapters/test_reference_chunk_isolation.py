"""Isolation guard: canon :ReferenceChunk is invisible to SearchRouter.

Freezes the Phase-2 invariant that the reference vector index
(``referencechunk_embedding_idx``) is reachable ONLY through the reference
ingest/retrieval door — never through the curriculum `/search` path. DB-free
and introspective (mirrors ``tests/unit/models/test_search_router_registry.py``):
it reads the source of the two files that MUST NOT know about canon and asserts
the index name is absent, and that the chunk vector query still targets only
``contentchunk_embedding_idx``.

If a future edit wires canon into SearchRouter or the shared chunk query, one of
these assertions fails — the deliberate omission is the isolation guarantee.

A name search cannot see an index name the code COMPUTES: the entity door
(``VectorSearchBackend.query_vector_index``) derives ``{label}_embedding_idx`` from
whatever label it is handed, so the canon index is one label away from it. That
door refuses the label instead (``IndexReadAudience.CHUNK``), and the last two
tests hold the refusal at the service and at the backend.
"""

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

import adapters.persistence.neo4j.vector_search_backend as vsb_module
import core.orchestrator.search_router as router_module
from core.models.enums.metadata_enums import IndexReadAudience
from core.models.enums.neo_labels import NeoLabel
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.production_backends import build_production_backends

REFERENCE_INDEX = "referencechunk_embedding_idx"
CONTENT_INDEX = "contentchunk_embedding_idx"


def _source(module) -> str:
    return Path(module.__file__).read_text(encoding="utf-8")


def test_search_router_never_names_reference_index() -> None:
    """SearchRouter must not reference the canon index in any form."""
    source = _source(router_module)
    assert REFERENCE_INDEX not in source, (
        "SearchRouter references the canon reference index "
        f"({REFERENCE_INDEX!r}) — canon must stay invisible to /search."
    )


def test_vector_search_backend_never_names_reference_index() -> None:
    """The shared vector-search backend must not reference the canon index."""
    source = _source(vsb_module)
    assert REFERENCE_INDEX not in source, (
        f"vector_search_backend references the canon reference index "
        f"({REFERENCE_INDEX!r}) — the chunk query must target ContentChunk only."
    )


def test_semantic_search_chunks_targets_only_content_index() -> None:
    """`semantic_search_chunks` still hardcodes contentchunk_embedding_idx alone."""
    import inspect

    source = inspect.getsource(vsb_module.VectorSearchBackend.semantic_search_chunks)
    assert CONTENT_INDEX in source, (
        f"semantic_search_chunks no longer targets {CONTENT_INDEX!r} — "
        "the curriculum chunk retrieval path changed unexpectedly."
    )
    assert REFERENCE_INDEX not in source, (
        f"semantic_search_chunks now targets {REFERENCE_INDEX!r} — canon chunks "
        "must never be reachable through the curriculum chunk query."
    )


def test_reference_adapter_never_queries_content_index() -> None:
    """Symmetric wall (canon P3): the reference adapter must not READ ContentChunk.

    The vault scope made the content index the owner-scoped retrieval substrate;
    a reference-adapter read of it would be the same wall breach in the other
    direction (one Cypher across the two corpora). The adapter legitimately
    *mentions* ContentChunk in docstrings (documenting the wall) and reuses the
    ``ContentChunk`` dataclass as its in-memory chunk shape — so the assert
    targets the QUOTED index literal (what a Cypher/queryNodes call would use)
    and the Cypher label form, never prose.
    """
    import adapters.persistence.neo4j.neo4j_reference_chunk_adapter as adapter_module

    source = _source(adapter_module)
    for query_form in (f"'{CONTENT_INDEX}'", f'"{CONTENT_INDEX}"', "(chunk:ContentChunk"):
        assert query_form not in source, (
            f"The reference chunk adapter contains {query_form!r} — the two corpora "
            "share a contract, never a query (ADR-077)."
        )


def test_scoped_branch_stays_adapter_only() -> None:
    """The scoped exact-cosine scan lives ONLY in the reference chunk adapter.

    The PS-scoped branch (ADR-077) reads :ReferenceChunk via
    ``vector.similarity.cosine`` instead of the index — a second read path that
    must stay behind the same wall. SearchRouter and the shared vector backend
    must not gain a :ReferenceChunk read of either shape.
    """
    import adapters.persistence.neo4j.neo4j_reference_chunk_adapter as adapter_module

    adapter_source = _source(adapter_module)
    assert "vector.similarity.cosine" in adapter_source, (
        "The scoped exact-cosine branch left the reference chunk adapter — "
        "the ADR-077 scoped read must live behind the canon wall."
    )
    for module, name in ((router_module, "SearchRouter"), (vsb_module, "vector_search_backend")):
        source = _source(module)
        assert ":ReferenceChunk" not in source and "ReferenceChunk" not in source, (
            f"{name} now references ReferenceChunk — canon chunks must stay "
            "invisible outside the reference adapter."
        )


@pytest.mark.asyncio
async def test_the_entity_door_refuses_the_reference_label_before_any_query() -> None:
    """Through the service: every read that reaches the entity door refuses the label."""
    backend = MagicMock()
    for name in ("query_vector_index", "query_fulltext_index", "get_node_embedding"):
        setattr(backend, name, AsyncMock(return_value=Result.ok([])))
    embed = AsyncMock(return_value=Result.ok([0.1]))
    embeddings = MagicMock()
    embeddings.create_embedding = embed
    service = Neo4jVectorSearchService(backend, embeddings)
    label = NeoLabel.REFERENCE_CHUNK.value

    refusals = [
        await service.find_similar_by_vector(label, [0.1]),
        await service.find_similar_by_text(label, "q"),
        await service.find_similar_to_node(label, "refchunk.any"),
    ]
    hybrid = await service.hybrid_search(label, "q")

    assert {r.expect_error().category for r in refusals} == {ErrorCategory.VALIDATION}
    assert hybrid.expect_error().category is ErrorCategory.VALIDATION
    assert (await service.find_cross_domain_similar([0.1], [label])).value == {label: []}
    for name in ("query_vector_index", "query_fulltext_index", "get_node_embedding"):
        getattr(backend, name).assert_not_awaited()
    embed.assert_not_awaited()


class _RecordingExecutor:
    def __init__(self) -> None:
        self.queries: list[str] = []

    # boundary: cypher-params — mirrors the executor's own signature
    async def execute_query(self, query: str, params: dict[str, Any] | None = None) -> Result[Any]:
        self.queries.append(query)
        return Result.ok([])


@pytest.mark.asyncio
async def test_the_backend_door_refuses_the_reference_label_before_any_query() -> None:
    """At the backend: handed the reference label, each door refuses it and no query runs."""
    executor = _RecordingExecutor()
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    audience = IndexReadAudience.for_label(NeoLabel.REFERENCE_CHUNK.value)
    assert audience is IndexReadAudience.CHUNK

    vector = await backend.query_vector_index(
        NeoLabel.REFERENCE_CHUNK, 5, [0.1], 0.0, audience=audience, viewer_uid=None
    )
    fulltext = await backend.query_fulltext_index(
        NeoLabel.REFERENCE_CHUNK, "q", 5, audience=audience, viewer_uid=None
    )
    anchor = await backend.get_node_embedding(
        NeoLabel.REFERENCE_CHUNK, "refchunk.any", audience=audience, viewer_uid=None
    )

    assert [r.expect_error().category for r in (vector, fulltext, anchor)] == [
        ErrorCategory.VALIDATION
    ] * 3
    assert executor.queries == []
