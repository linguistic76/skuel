"""How the two index reads read their rows back: each node as its model, with its score.

``VectorSearchBackend.query_vector_index`` and ``query_fulltext_index`` answer
``IndexHit``s. A node of a domain label is read as that domain's class, a node of the
mixed ``Entity`` index as the class its ``entity_type`` names. A node its class refuses
fails the read (ADR-092 D8.1): the read answers a system failure, never the other nodes
without it. The faceted read's twin is ``tests/unit/adapters/test_faceted_search_rows.py``.
"""

from __future__ import annotations

from typing import Any, Protocol
from unittest.mock import Mock

import pytest

from core.models.enums.metadata_enums import IndexReadAudience
from core.models.enums.neo_labels import NeoLabel
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.models.task.task import Task
from core.ports.query_types import IndexHit
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.production_backends import build_production_backends
from tests.helpers.stored_node import STAMPS

READABLE = {"uid": "ku.hits.one", "title": "One", "entity_type": "ku", **STAMPS}


class _RowsExecutor:
    """Answers every statement with the same index rows: a node map and its score."""

    def __init__(self, *nodes: dict[str, Any]) -> None:  # boundary: stored property maps
        self.nodes = nodes

    async def execute_query(
        self,
        _query: str,
        _params: dict[str, Any] | None = None,  # boundary: Cypher parameters
    ) -> Result[list[dict[str, Any]]]:  # boundary: raw rows, a node map and its score
        return Result.ok([{"node": dict(node), "score": 0.5} for node in self.nodes])


class _IndexRead(Protocol):
    """``_vector`` or ``_fulltext``: one index read over the given stored nodes."""

    async def __call__(
        self,
        label: NeoLabel,
        *nodes: dict[str, Any],  # boundary: stored property maps of any shape
        audience: IndexReadAudience,
    ) -> Result[list[IndexHit]]: ...


async def _vector(
    label: NeoLabel,
    *nodes: dict[str, Any],  # boundary: stored property maps of any shape
    audience: IndexReadAudience,
) -> Result[list[IndexHit]]:
    backend = build_production_backends(Mock(), _RowsExecutor(*nodes))["vector_search_backend"]
    return await backend.query_vector_index(
        label, len(nodes), [0.1, 0.2], 0.0, audience=audience, viewer_uid="user_hits"
    )


async def _fulltext(
    label: NeoLabel,
    *nodes: dict[str, Any],  # boundary: stored property maps of any shape
    audience: IndexReadAudience,
) -> Result[list[IndexHit]]:
    backend = build_production_backends(Mock(), _RowsExecutor(*nodes))["vector_search_backend"]
    return await backend.query_fulltext_index(
        label, "one", len(nodes), audience=audience, viewer_uid="user_hits"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
async def test_a_domain_label_reads_each_node_as_its_class(read: _IndexRead) -> None:
    result = await read(NeoLabel.KU, READABLE, audience=IndexReadAudience.SHARED)

    assert result.is_ok, result
    (hit,) = result.value
    assert isinstance(hit.entity, Ku)
    assert (hit.entity.uid, hit.entity.title, hit.score) == ("ku.hits.one", "One", 0.5)
    assert (hit.vector_score, hit.semantic_boost, hit.learning_state) == (None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
async def test_the_entity_index_reads_each_node_as_the_class_its_type_names(
    read: _IndexRead,
) -> None:
    step = {"uid": "ps.hits.step", "title": "Step", "entity_type": "path_step", **STAMPS}
    task = {
        "uid": "task_0123456789abcdef",
        "title": "Task",
        "entity_type": "task",
        "user_uid": "u",
        **STAMPS,
    }

    result = await read(NeoLabel.ENTITY, READABLE, step, task, audience=IndexReadAudience.PER_ROW)

    assert result.is_ok, result
    assert [type(hit.entity) for hit in result.value] == [Ku, PathStep, Task]


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
@pytest.mark.parametrize(
    "refused",
    [
        {"uid": "ku.hits.two", "entity_type": "ku"},
        {"uid": "ku.hits.two", "title": 7, "entity_type": "ku"},
        {"uid": 7, "title": "Two", "entity_type": "ku"},
    ],
    ids=["title-absent", "title-a-number", "uid-a-number"],
)
async def test_a_node_its_class_refuses_fails_the_read(
    read: _IndexRead,
    refused: dict[str, Any],  # boundary: a stored property map
) -> None:
    result = await read(NeoLabel.KU, READABLE, refused, audience=IndexReadAudience.SHARED)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.SYSTEM


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
async def test_the_entity_index_reads_a_type_by_the_mappers_rule(read: _IndexRead) -> None:
    step = {"uid": "ps.hits.step", "title": "Step", "entity_type": "PATH_STEP", **STAMPS}

    result = await read(NeoLabel.ENTITY, step, audience=IndexReadAudience.PER_ROW)

    assert result.is_ok, result
    assert [type(hit.entity) for hit in result.value] == [PathStep]


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
@pytest.mark.parametrize("stored", ["bogus", None, 7], ids=["no-such-type", "absent", "a-number"])
async def test_an_entity_index_node_naming_no_type_fails_the_read_named(
    read: _IndexRead, stored: object
) -> None:
    node: dict[str, Any] = {
        "uid": "ps.hits.nameless",
        "title": "Nameless",
    }  # boundary: stored
    if stored is not None:
        node["entity_type"] = stored

    result = await read(NeoLabel.ENTITY, READABLE, node, audience=IndexReadAudience.PER_ROW)

    assert result.is_error
    error = result.expect_error()
    assert error.category is ErrorCategory.SYSTEM
    assert "ps.hits.nameless" in error.message
    assert "entity_type" in error.message
    assert "names no entity type" in error.message


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [_vector, _fulltext], ids=["vector", "fulltext"])
async def test_a_domain_label_reads_its_class_whatever_a_node_says_it_is(read: _IndexRead) -> None:
    step = {"uid": "ps.hits.step", "title": "Step", "entity_type": "path_step"}

    result = await read(NeoLabel.KU, READABLE, step, audience=IndexReadAudience.SHARED)

    assert result.is_error
