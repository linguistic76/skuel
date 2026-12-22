"""Unit tests for VectorSearchBackend.semantic_search_chunks facet scoping.

PR1 of the Search+Askesis merge: chunk retrieval honors the active facets
(nous/level/...) on the chunk's owning Entity, mirroring `_search_raw_mixin`'s
list-vs-scalar membership so `nous` (an array property) and scalar facets
behave identically across the frontmatter and body-chunk paths.

The vector index ranks by score, not facet, so a scoped query post-filters and
escalates its candidate pool until `limit` in-scope chunks survive. These tests
capture the emitted query/params through a fake executor and assert the
load-bearing scope clauses + escalation — no Neo4j required (in the style of
test_content_adapter_chunk_persistence.py).

Audience (ADR-085, 2026-08-30): EVERY chunk query carries the visibility clause —
a curriculum parent must be published, a user-owned parent must be the viewer's.
There is no unscoped variant any more; the "viewer-less" tests below pin that a
missing viewer yields the curriculum half alone (fail-closed), never everything.
"""

from typing import Any
from unittest.mock import Mock

import pytest

from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import IndexReadAudience
from core.models.enums.neo_labels import NeoLabel
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.production_backends import build_production_backends
from tests.helpers.stored_node import STAMPS

_CURRICULUM_HALF = "NOT parent.entity_type IN $user_owned_types"
_PUBLISHED = "parent.publication_state IS NULL OR parent.publication_state <> $publication_draft"
_OWNED_HALF = "parent.entity_type IN $user_owned_types AND (parent.user_uid = $user_uid)"
_PRIVATE_GATE = "coalesce(parent.private, false) = false"


class _FakeExecutor:
    """Captures (query, params) and returns a fixed count of stub rows.

    ``rows`` controls how many in-scope rows each call yields — enough to
    satisfy ``limit`` (early exit) or too few (drives the escalation schedule).
    Each row is both a chunk read's row and an index read's: a Ku node and its score.
    """

    def __init__(self, rows: int = 0) -> None:
        self.rows = rows
        self.queries: list[tuple[str, dict[str, Any]]] = []

    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        self.queries.append((query, dict(params or {})))
        return Result.ok(
            [
                {
                    "chunk_uid": f"c{i}",
                    "node": {
                        "uid": f"ku.scope.c{i}",
                        "title": f"c{i}",
                        "entity_type": "ku",
                        **STAMPS,
                    },
                    "score": 0.9,
                }
                for i in range(self.rows)
            ]
        )


@pytest.mark.asyncio
async def test_viewerless_query_is_curriculum_only_and_published() -> None:
    # No viewer → the curriculum half alone: published Ku/PS bodies, no owner
    # predicate, no $user_uid. This is the shape /search's body-chunk fold
    # emits, and what any caller that forgets the viewer gets (fail-closed).
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(query_embedding=[0.1, 0.2], limit=5, threshold=0.6)

    assert len(executor.queries) == 1  # filled on the first tier
    cypher, params = executor.queries[-1]
    assert params["candidate_limit"] == 50  # 5 * 10 — every query is scoped now
    assert _CURRICULUM_HALF in cypher
    assert _PUBLISHED in cypher
    assert params["publication_draft"] == "draft"
    assert "$user_uid" not in cypher
    assert "user_uid" not in params
    assert "pf_" not in cypher
    assert "CASE WHEN parent." not in cypher


@pytest.mark.asyncio
async def test_viewer_scope_adds_the_owned_half() -> None:
    # A viewer widens the audience by exactly their own user-owned parents:
    # the OWNER_ONLY predicate every entity strategy composes, plus the
    # private gate. Curriculum stays in through the published half.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=5, threshold=0.6, viewer_uid="user_1"
    )

    cypher, params = executor.queries[-1]
    assert params["user_uid"] == "user_1"
    assert _CURRICULUM_HALF in cypher
    assert _OWNED_HALF in cypher
    assert _PRIVATE_GATE in cypher
    assert f"({_CURRICULUM_HALF} AND ({_PUBLISHED})) OR ({_OWNED_HALF}" in cypher
    # Audience is not the vault scope: no OWNS edge, no parent_metadata.
    assert ":OWNS" not in cypher
    assert "parent_metadata" not in cypher


@pytest.mark.asyncio
async def test_viewer_scope_never_follows_the_share_links() -> None:
    # A UserEntry OPENS for its audience (read_visibility OWNER_OR_AUDIENCE,
    # ADR-088 §5) but its body is grounded for its owner alone: chunk
    # retrieval composes OWNER_ONLY, so a note shared with the viewer never
    # reaches an Askesis answer (ADR-088 §5).
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=5, threshold=0.6, viewer_uid="user_1"
    )

    cypher, _ = executor.queries[-1]
    assert _OWNED_HALF in cypher
    assert "SHARES_WITH" not in cypher
    assert "SHARED_WITH_GROUP" not in cypher
    assert "MEMBER_OF" not in cypher


@pytest.mark.asyncio
async def test_user_owned_types_are_read_off_the_entity_type_authority() -> None:
    # The split between the two halves is derived from EntityType.is_user_owned(),
    # never a hand-kept list — so a newly chunked user-owned type is scoped by
    # construction and a curriculum type never needs registering.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(query_embedding=[0.1], limit=5, threshold=0.6)

    _, params = executor.queries[-1]
    expected = sorted(t.value for t in EntityType if t.is_user_owned())
    assert params["user_owned_types"] == expected
    assert EntityType.USER_ENTRY.value in params["user_owned_types"]
    assert EntityType.KU.value not in params["user_owned_types"]
    assert EntityType.PATH_STEP.value not in params["user_owned_types"]


@pytest.mark.asyncio
async def test_visibility_composes_with_facet_and_vault_scopes_in_one_where() -> None:
    # Audience + facet + vault all land in the ONE parent WHERE, ANDed.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1],
        limit=5,
        threshold=0.6,
        parent_filters={"nous": "body"},
        owner_uid="user_1",
        viewer_uid="user_1",
    )

    cypher, params = executor.queries[-1]
    scope_segment = cypher.split("MATCH (chunk)<-[:HAS_CHUNK]-(content:Content)")[-1]
    assert scope_segment.count("WHERE") == 1
    assert _OWNED_HALF in scope_segment
    assert "$owner_uid" in scope_segment
    assert "$pf_nous IN parent.nous" in scope_segment
    assert params["user_uid"] == "user_1"
    assert params["owner_uid"] == "user_1"


@pytest.mark.asyncio
async def test_nous_facet_scopes_parent_with_membership() -> None:
    # Facet well-populated (executor yields >= limit) → early exit on first pass.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=5, threshold=0.6, parent_filters={"nous": "body"}
    )

    assert len(executor.queries) == 1  # filled on the first candidate tier
    cypher, params = executor.queries[-1]
    assert params["candidate_limit"] == 50  # 5 * 10 (first schedule tier)
    assert params["pf_nous"] == "body"
    # nous is an array property → element membership, same as _search_raw_mixin.
    assert "CASE WHEN parent.nous IS :: LIST<ANY>" in cypher
    assert "$pf_nous IN parent.nous" in cypher


@pytest.mark.asyncio
async def test_underfilled_scope_escalates_candidate_pool() -> None:
    # Narrow facet (executor yields nothing) → widen through the full schedule.
    executor = _FakeExecutor(rows=0)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=5, threshold=0.6, parent_filters={"nous": "obscure"}
    )

    # Schedule (10, 40, 160) x limit 5 -- exhausted because scope never fills.
    candidate_limits = [p["candidate_limit"] for _, p in executor.queries]
    assert candidate_limits == [50, 200, 800]


@pytest.mark.asyncio
async def test_list_valued_filter_uses_whole_value_equality() -> None:
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=3, threshold=0.6, parent_filters={"tags": ["a", "b"]}
    )

    cypher, params = executor.queries[-1]
    assert params["pf_tags"] == ["a", "b"]
    assert "parent.tags = $pf_tags" in cypher
    assert "CASE WHEN parent.tags" not in cypher


@pytest.mark.asyncio
async def test_viewerless_query_never_names_owner_or_vault_scope() -> None:
    # Without a viewer neither the owned half nor the canon-P3 vault branch
    # may appear: no OWNS clause, no private gate, no parent_metadata.
    executor = _FakeExecutor(rows=0)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(query_embedding=[0.1, 0.2], limit=5, threshold=0.6)

    cypher, params = executor.queries[-1]
    assert ":OWNS" not in cypher
    assert "private" not in cypher
    assert "parent_metadata" not in cypher
    assert "owner_uid" not in params


@pytest.mark.asyncio
async def test_owner_scope_adds_owns_and_private_clauses() -> None:
    # Canon P3 vault branch: OWNS edge on the parent + hard private exclusion,
    # scoped candidate schedule, parent_metadata in the RETURN.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=5, threshold=0.6, owner_uid="user_1", viewer_uid="user_1"
    )

    assert len(executor.queries) == 1  # filled on the first scoped tier
    cypher, params = executor.queries[-1]
    assert params["owner_uid"] == "user_1"
    assert params["candidate_limit"] == 50  # 5 * 10 — the scoped schedule
    assert "EXISTS { MATCH (parent)<-[:OWNS]-(:User {uid: $owner_uid}) }" in cypher
    assert "coalesce(parent.private, false) = false" in cypher
    assert "parent.metadata as parent_metadata" in cypher


@pytest.mark.asyncio
async def test_owner_scope_composes_with_pipeline_filter() -> None:
    # retrieve_vault's exact call shape: owner + {"pipeline": "knowledge"} —
    # both clauses land in the ONE parent WHERE, joined by AND.
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1],
        limit=4,
        threshold=0.3,
        parent_filters={"pipeline": "knowledge"},
        owner_uid="user_1",
        viewer_uid="user_1",
    )

    cypher, params = executor.queries[-1]
    assert params["owner_uid"] == "user_1"
    assert params["pf_pipeline"] == "knowledge"
    scope_segment = cypher.split("MATCH (chunk)<-[:HAS_CHUNK]-(content:Content)")[-1]
    assert scope_segment.count("WHERE") == 1
    assert "$owner_uid" in scope_segment
    assert "coalesce(parent.private, false) = false" in scope_segment
    assert "parent.pipeline" in scope_segment


@pytest.mark.asyncio
async def test_underfilled_owner_scope_escalates_candidate_pool() -> None:
    # A sparse vault behaves like a narrow facet: widen through the schedule.
    executor = _FakeExecutor(rows=0)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1], limit=4, threshold=0.3, owner_uid="user_1"
    )

    candidate_limits = [p["candidate_limit"] for _, p in executor.queries]
    assert candidate_limits == [40, 160, 640]


@pytest.mark.asyncio
async def test_multiple_facets_are_anded() -> None:
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.semantic_search_chunks(
        query_embedding=[0.1],
        limit=5,
        threshold=0.6,
        parent_filters={"nous": "body", "learning_level": "beginner"},
    )

    cypher, params = executor.queries[-1]
    assert params["pf_nous"] == "body"
    assert params["pf_learning_level"] == "beginner"
    # Both facets land in the parent-scope WHERE, joined by AND.
    scope_segment = cypher.split("MATCH (chunk)<-[:HAS_CHUNK]-(content:Content)")[-1]
    assert "$pf_nous IN parent.nous" in scope_segment
    assert "parent.learning_level" in scope_segment
    assert " AND " in scope_segment


# ---------------------------------------------------------------------------
# The entity vector read (`query_vector_index`): its audience, decided by label
# ---------------------------------------------------------------------------

_ENTITY_SHARED_HALF = "NOT node.entity_type IN $user_owned_types"
_ENTITY_OWNED_HALF = "node.entity_type IN $user_owned_types AND (node.user_uid = $user_uid)"
_NODE_PUBLISHED = "node.publication_state IS NULL OR node.publication_state <> $publication_draft"


async def _entity_read(
    audience: IndexReadAudience, viewer_uid: str | None, rows: int = 5
) -> _FakeExecutor:
    executor = _FakeExecutor(rows=rows)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    result = await backend.query_vector_index(
        NeoLabel.KU, 5, [0.1], 0.7, audience=audience, viewer_uid=viewer_uid
    )
    assert result.is_ok, result
    assert [hit.entity.uid for hit in result.value] == [f"ku.scope.c{i}" for i in range(rows)][:5]
    return executor


@pytest.mark.asyncio
async def test_a_shared_read_is_the_publication_gate_in_one_pass() -> None:
    # Shared content is read for any reader: the publication predicate, no owner
    # predicate, one pass of k = limit — whoever the viewer is.
    executor = await _entity_read(IndexReadAudience.SHARED, viewer_uid="user_1", rows=0)

    assert len(executor.queries) == 1
    cypher, params = executor.queries[-1]
    assert "queryNodes($index_name, $limit, $embedding)" in cypher
    assert params["index_name"] == "ku_embedding_idx"
    assert _NODE_PUBLISHED in cypher
    assert "$user_uid" not in cypher
    assert "user_uid" not in params
    assert set(params) == {"index_name", "limit", "embedding", "min_score", "publication_draft"}


@pytest.mark.asyncio
async def test_an_owner_only_read_is_the_viewers_own_rows() -> None:
    executor = await _entity_read(IndexReadAudience.OWNER_ONLY, viewer_uid="user_1")

    cypher, params = executor.queries[-1]
    assert "(node.user_uid = $user_uid)" in cypher
    assert params["user_uid"] == "user_1"
    assert "publication_state" not in cypher
    assert "LIMIT $limit" in cypher


@pytest.mark.asyncio
async def test_an_owner_only_read_with_no_viewer_matches_nothing() -> None:
    # The fail-closed convention: the predicate is emitted on a null parameter.
    executor = await _entity_read(IndexReadAudience.OWNER_ONLY, viewer_uid=None)

    cypher, params = executor.queries[-1]
    assert "(node.user_uid = $user_uid)" in cypher
    assert params["user_uid"] is None


@pytest.mark.asyncio
async def test_the_entity_index_is_read_per_row_like_the_chunk_index() -> None:
    with_viewer = await _entity_read(IndexReadAudience.PER_ROW, viewer_uid="user_1")
    cypher, params = with_viewer.queries[-1]
    assert f"({_ENTITY_SHARED_HALF} AND ({_NODE_PUBLISHED})) OR ({_ENTITY_OWNED_HALF}" in cypher
    assert params["user_uid"] == "user_1"
    assert params["user_owned_types"] == sorted(t.value for t in EntityType if t.is_user_owned())

    without_viewer = await _entity_read(IndexReadAudience.PER_ROW, viewer_uid=None)
    cypher, params = without_viewer.queries[-1]
    assert _ENTITY_SHARED_HALF in cypher
    assert "$user_uid" not in cypher
    assert "user_uid" not in params


_ENTITY_ADDRESSED_HALF = (
    "node.entity_type IN $addressed_types AND (node.student_uid = $user_uid)"
    " AND coalesce(node.private, false) = false"
)
_OWNER_OR_ADDRESSEE = "(node.user_uid = $user_uid OR (node.student_uid = $user_uid))"


@pytest.mark.asyncio
async def test_the_entity_split_reads_an_addressed_row_for_its_addressee_too() -> None:
    # A RevisedExercise is its teacher's and addressed to its student (ADR-091 S1): the
    # split reads it for its owner (the owned half) and for the user its `student_uid`
    # names (the addressed half) — the addressee fragment, never a share link.
    with_viewer = await _entity_read(IndexReadAudience.PER_ROW, viewer_uid="user_1")
    cypher, params = with_viewer.queries[-1]
    assert f"({_ENTITY_OWNED_HALF}" in cypher
    assert f"({_ENTITY_ADDRESSED_HALF})" in cypher
    assert params["addressed_types"] == [EntityType.REVISED_EXERCISE.value]
    assert params["addressed_types"] == sorted(t.value for t in EntityType if t.is_addressed())
    assert "SHARES_WITH" not in cypher

    without_viewer = await _entity_read(IndexReadAudience.PER_ROW, viewer_uid=None)
    cypher, params = without_viewer.queries[-1]
    assert "student_uid" not in cypher
    assert "addressed_types" not in params


@pytest.mark.asyncio
async def test_an_addressed_label_read_is_its_owners_and_its_addressees() -> None:
    executor = await _entity_read(IndexReadAudience.OWNER_OR_ADDRESSEE, viewer_uid="user_1")

    cypher, params = executor.queries[-1]
    assert _OWNER_OR_ADDRESSEE in cypher
    assert params["user_uid"] == "user_1"
    assert "publication_state" not in cypher
    assert "SHARES_WITH" not in cypher
    assert "LIMIT $limit" in cypher


@pytest.mark.asyncio
async def test_an_addressed_label_read_with_no_viewer_matches_nothing() -> None:
    executor = await _entity_read(IndexReadAudience.OWNER_OR_ADDRESSEE, viewer_uid=None)

    cypher, params = executor.queries[-1]
    assert _OWNER_OR_ADDRESSEE in cypher
    assert params["user_uid"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "audience",
    [IndexReadAudience.OWNER_ONLY, IndexReadAudience.OWNER_OR_ADDRESSEE, IndexReadAudience.PER_ROW],
)
async def test_a_filtering_read_widens_its_candidate_pool_until_limit_survive(
    audience: IndexReadAudience,
) -> None:
    underfilled = await _entity_read(audience, viewer_uid="user_1", rows=0)
    assert [p["candidate_limit"] for _, p in underfilled.queries] == [50, 200, 800]

    filled = await _entity_read(audience, viewer_uid="user_1", rows=5)
    assert [p["candidate_limit"] for _, p in filled.queries] == [50]


@pytest.mark.asyncio
async def test_a_chunk_label_is_refused_at_every_entity_door_before_any_query() -> None:
    executor = _FakeExecutor(rows=5)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    chunk = IndexReadAudience.CHUNK

    results = (
        await backend.query_vector_index(
            NeoLabel.CONTENT_CHUNK, 5, [0.1], 0.7, audience=chunk, viewer_uid="user_1"
        ),
        await backend.query_fulltext_index(
            NeoLabel.CONTENT_CHUNK, "q", 5, audience=chunk, viewer_uid="user_1"
        ),
        await backend.get_node_embedding(
            NeoLabel.CONTENT_CHUNK, "chunk.a", audience=chunk, viewer_uid="user_1"
        ),
    )

    assert [r.expect_error().category for r in results] == [ErrorCategory.VALIDATION] * 3
    assert executor.queries == []


async def _fulltext_read(audience: IndexReadAudience, viewer_uid: str | None) -> _FakeExecutor:
    executor = _FakeExecutor(rows=0)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    result = await backend.query_fulltext_index(
        NeoLabel.KU, "q", 5, audience=audience, viewer_uid=viewer_uid
    )
    assert result.is_ok, result
    return executor


@pytest.mark.asyncio
async def test_the_fulltext_door_reads_the_same_audience_in_one_pass() -> None:
    shared = await _fulltext_read(IndexReadAudience.SHARED, viewer_uid="user_1")
    cypher, params = shared.queries[-1]
    assert f"WHERE ({_NODE_PUBLISHED})" in cypher
    assert set(params) == {"index_name", "query_text", "limit", "publication_draft"}
    assert params["index_name"] == NeoLabel.fulltext_index_name(NeoLabel.KU)

    owner = await _fulltext_read(IndexReadAudience.OWNER_ONLY, viewer_uid="user_1")
    cypher, params = owner.queries[-1]
    assert "WHERE (node.user_uid = $user_uid)" in cypher
    assert params["user_uid"] == "user_1"
    assert len(owner.queries) == 1  # the procedure answers every match: no widening

    per_row = await _fulltext_read(IndexReadAudience.PER_ROW, viewer_uid=None)
    cypher, params = per_row.queries[-1]
    assert _ENTITY_SHARED_HALF in cypher
    assert "$user_uid" not in cypher

    addressed = await _fulltext_read(IndexReadAudience.OWNER_OR_ADDRESSEE, viewer_uid="user_1")
    cypher, params = addressed.queries[-1]
    assert f"WHERE {_OWNER_OR_ADDRESSEE}" in cypher
    assert params["user_uid"] == "user_1"
    assert len(addressed.queries) == 1


async def _anchor_read(audience: IndexReadAudience, viewer_uid: str | None) -> _FakeExecutor:
    executor = _FakeExecutor(rows=1)
    backend = build_production_backends(Mock(), executor)["vector_search_backend"]
    await backend.get_node_embedding(
        NeoLabel.TASK, "task.a.one", audience=audience, viewer_uid=viewer_uid
    )
    return executor


@pytest.mark.asyncio
async def test_the_anchor_is_a_by_uid_read_of_the_readers_audience() -> None:
    # Shared: no predicate at all — a draft anchor is read (ADR-085 §2).
    shared = await _anchor_read(IndexReadAudience.SHARED, viewer_uid="user_1")
    cypher, params = shared.queries[-1]
    assert "WHERE" not in cypher
    assert params == {"uid": "task.a.one"}

    owner = await _anchor_read(IndexReadAudience.OWNER_ONLY, viewer_uid="user_1")
    cypher, params = owner.queries[-1]
    assert "WHERE (source.user_uid = $user_uid)" in cypher
    assert params["user_uid"] == "user_1"

    per_row = await _anchor_read(IndexReadAudience.PER_ROW, viewer_uid="user_1")
    cypher, _ = per_row.queries[-1]
    assert "(NOT source.entity_type IN $user_owned_types) OR" in cypher
    assert "publication_state" not in cypher
    assert "(source.entity_type IN $addressed_types AND (source.student_uid = $user_uid)" in cypher

    addressed = await _anchor_read(IndexReadAudience.OWNER_OR_ADDRESSEE, viewer_uid="user_1")
    cypher, params = addressed.queries[-1]
    assert "WHERE (source.user_uid = $user_uid OR (source.student_uid = $user_uid))" in cypher
    assert params["user_uid"] == "user_1"
    assert "publication_state" not in cypher
