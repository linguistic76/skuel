"""
Vector Search Backend
======================

Backend for Neo4j vector index queries and full-text search — the persistence
half of Neo4jVectorSearchService. Does NOT extend UniversalNeo4jBackend — takes a
Neo4jQueryExecutor directly.

See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    log_refusal,
)
from adapters.persistence.neo4j.query.cypher import (
    build_addressee_fragment,
    build_search_visibility_clause,
)
from adapters.persistence.neo4j.query.cypher.semantic_queries import build_readings_or_edge_type
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import IndexReadAudience, SearchVisibility
from core.models.enums.neo_labels import NeoLabel
from core.ports.query_types import IndexHit
from core.utils.error_boundary import safe_backend_operation
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.type_converters import read_enum_value

logger = get_logger(__name__)

if TYPE_CHECKING:
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from core.models.type_hints import FilterParams
    from core.ports.query_types import SemanticSearchChunkResult
    from core.utils.result_simplified import ErrorContext


# A scoped vector read post-filters AFTER the index ranks by score — the index
# answers its k nearest nodes, then the audience predicate drops the rows that
# are not the reader's — so higher-scoring out-of-scope nodes can crowd out
# in-scope ones. Widen the candidate pool through this schedule (multiples of
# `limit`) until `limit` in-scope rows survive: early exit for a well-populated
# scope, the last step the ceiling for a narrow one. Every chunk query is scoped,
# and so is every entity read whose audience filters rows
# (`IndexReadAudience.filters_rows`). Superseded by pre-filtered vector search
# at scale.
_CANDIDATE_SCHEDULE: tuple[int, ...] = (10, 40, 160)

# The chunk index mixes parents of two audiences: shared curriculum (Ku /
# PathStep bodies — `chunks_body_content`) and user-owned notes (non-private
# knowledge UserEntries — canon P3). The split is read off the EntityType
# authority, never a hand-kept list, so a future chunked type is scoped by
# construction: user-owned → needs the viewer, anything else → needs to be
# published. Sorted for a stable parameter (query-cache friendly).
_USER_OWNED_ENTITY_TYPE_VALUES: tuple[str, ...] = tuple(
    sorted(entity_type.value for entity_type in EntityType if entity_type.is_user_owned())
)
# The user-owned types addressed to a user who does not own them (a RevisedExercise and
# the student it answers): the split reads such a row for its addressee too. Read off
# the same authority (`EntityType.is_addressed`).
_ADDRESSED_ENTITY_TYPE_VALUES: tuple[str, ...] = tuple(
    sorted(entity_type.value for entity_type in EntityType if entity_type.is_addressed())
)


class VectorSearchBackend:
    """Backend for vector search persistence operations."""

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self._executor = executor

    @safe_backend_operation("query_vector_index")
    async def query_vector_index(
        self,
        label: NeoLabel,
        limit: int,
        embedding: list[float],
        min_score: float,
        *,
        audience: IndexReadAudience,
        viewer_uid: str | None,
    ) -> Result[list[IndexHit]]:
        """Query ``label``'s vector index for the nodes nearest ``embedding`` that the reader may see.

        Each node is answered as its model, with its score: a node of a domain label is
        read as that domain's class, a node of the ``Entity`` index as the class its
        ``entity_type`` names. A node its class refuses fails the read.

        THE entity vector-discovery chokepoint: every similarity surface over an
        entity label reads through here, so the audience is composed once
        (``_audience_clause``, from ``build_search_visibility_clause``):

        - ``SHARED`` (Ku, PathStep, LearningPath): published nodes —
          ``build_search_visibility_clause(PUBLIC)``, the publication predicate.
          A draft-marked node is withheld (the related-concepts chips on
          /explore/{ku,ps}/{uid} are one surface this keeps a draft off). One
          pass of ``k = limit``.
        - ``OWNER_ONLY`` (Task, Goal, ...): the reader's own nodes —
          ``build_search_visibility_clause(OWNER_ONLY)`` with ``viewer_uid``.
          A ``None`` viewer is a null predicate and matches nothing.
        - ``OWNER_OR_ADDRESSEE`` (RevisedExercise): the reader's own nodes and
          the nodes addressed to the reader —
          ``build_search_visibility_clause(OWNER_OR_ADDRESSEE)``, null-safe the
          same way.
        - ``PER_ROW`` (Entity): each node by its ``entity_type`` — published
          shared content, the viewer's own user-owned nodes, and the addressed
          nodes addressed to the viewer (``_per_row_audience_clause``, the rule
          the chunk read applies).
        - ``CHUNK`` (the two chunk labels): refused before any query — each has
          its own walled reader.

        A read whose audience filters rows (``filters_rows``) asks the index for
        a widening pool (``_CANDIDATE_SCHEDULE`` x ``limit``) until ``limit``
        rows survive, since the index answers its nearest nodes before the
        filter.
        """
        index_name = f"{label.lower()}_embedding_idx"
        if audience.has_own_reader():
            return Result.fail(_own_reader_refusal(index_name))
        # boundary: Cypher parameters — a name, numbers, a vector, the clause's own
        params: dict[str, Any] = {
            "index_name": index_name,
            "limit": limit,
            "embedding": embedding,
            "min_score": min_score,
        }
        predicate = _audience_clause(audience, params, viewer_uid, alias="node")
        if not audience.filters_rows():
            return _index_hits(
                await self._executor.execute_query(
                    f"""
            // Vector similarity search using native index
            CALL db.index.vector.queryNodes($index_name, $limit, $embedding)
            YIELD node, score
            WHERE score >= $min_score AND {predicate}
            RETURN node, score
            ORDER BY score DESC
            """,
                    params,
                ),
                label,
            )
        cypher = f"""
            // Vector similarity search over a widening candidate pool, scoped to its reader
            CALL db.index.vector.queryNodes($index_name, $candidate_limit, $embedding)
            YIELD node, score
            WHERE score >= $min_score AND {predicate}
            RETURN node, score
            ORDER BY score DESC
            LIMIT $limit
            """
        last: Result[list[dict[str, Any]]] = Result.ok([])  # boundary: raw Neo4j rows
        for multiplier in _CANDIDATE_SCHEDULE:
            params["candidate_limit"] = limit * multiplier
            last = await self._executor.execute_query(cypher, params)
            if last.is_error or len(last.value) >= limit:
                break
        return _index_hits(last, label)

    async def get_node_embedding(
        self,
        label: NeoLabel,
        uid: str,
        *,
        audience: IndexReadAudience,
        viewer_uid: str | None,
    ) -> Result[list[dict[str, Any]]]:
        """The stored embedding of the node ``uid`` names, when the reader may read it by uid.

        The anchor of a similar-to-this-node read: a by-uid read, so the
        publication gate is not applied (ADR-085 §2 — a draft is unlisted, not
        forbidden by uid) and a shared label's node is read for anyone. An
        owner-only label's node is read only for its owner, an addressed label's
        for its owner and its addressee; ``Entity`` reads each node by its
        ``entity_type``. A node the reader may not read answers no
        row, as a uid that names nothing does. ``CHUNK`` is refused before any
        query.
        """
        if audience.has_own_reader():
            return Result.fail(_own_reader_refusal(str(label)))
        # Label is validated by the service layer (comes from config, not user input)
        # boundary: Cypher parameters — the uid and the clause's own
        params: dict[str, Any] = {"uid": uid}
        predicate = _anchor_audience_clause(audience, params, viewer_uid)
        where = f"\n            WHERE {predicate}" if predicate else ""
        return await self._executor.execute_query(
            f"""
            MATCH (source:{label} {{uid: $uid}}){where}
            RETURN source.embedding as embedding
            """,
            params,
        )

    @safe_backend_operation("query_fulltext_index")
    async def query_fulltext_index(
        self,
        label: NeoLabel,
        query_text: str,
        limit: int,
        *,
        audience: IndexReadAudience,
        viewer_uid: str | None,
    ) -> Result[list[IndexHit]]:
        """Query ``label``'s full-text index for the matching nodes the reader may see.

        The fulltext twin of ``query_vector_index``, with the same audience
        decision (``_audience_clause``): published nodes of a shared label, the
        reader's own nodes of an owner-only label, the reader's own and those
        addressed to the reader of an addressed label, ``Entity`` per row;
        ``CHUNK`` refused before any query. Hybrid search reads both doors, so an ungated
        fulltext path would resurface what the vector door withholds. Each node is
        answered as its model, read as ``query_vector_index`` reads it.

        One pass: the fulltext procedure answers every matching node, so the
        audience predicate filters all of them before ``LIMIT`` and no reader's
        match is crowded out.
        """
        index_name = NeoLabel.fulltext_index_name(label)
        if audience.has_own_reader():
            return Result.fail(_own_reader_refusal(index_name))
        # boundary: Cypher parameters — a name, the query, a number, the clause's own
        params: dict[str, Any] = {
            "index_name": index_name,
            "query_text": query_text,
            "limit": limit,
        }
        predicate = _audience_clause(audience, params, viewer_uid, alias="node")
        return _index_hits(
            await self._executor.execute_query(
                f"""
            CALL db.index.fulltext.queryNodes($index_name, $query_text)
            YIELD node, score
            WHERE {predicate}
            RETURN node, score
            ORDER BY score DESC
            LIMIT $limit
            """,
                params,
            ),
            label,
        )

    async def get_semantic_relationships(
        self, entity_uid: str, context_uids: list[str]
    ) -> Result[list[dict[str, Any]]]:
        """What each link from the entity to a context node means, with its confidence and strength.

        One row per reading of each confident link (``semantic_types``), each carrying the
        link's confidence and strength; a link holding no reading is one row named by its
        edge type.
        """
        meanings = build_readings_or_edge_type("r")
        return await self._executor.execute_query(
            f"""
            MATCH (entity:Entity {{uid: $entity_uid}})
            MATCH (context:Entity)
            WHERE context.uid IN $context_uids
            MATCH (entity)-[r]->(context)
            WHERE r.confidence IS NOT NULL
            UNWIND {meanings} AS relationship_type
            RETURN
                relationship_type,
                r.confidence as confidence,
                COALESCE(r.strength, 1.0) as strength
            """,
            {"entity_uid": entity_uid, "context_uids": context_uids},
        )

    async def semantic_search_chunks(
        self,
        query_embedding: list[float],
        limit: int,
        threshold: float,
        chunk_types: list[str] | None = None,
        parent_uid: str | None = None,
        parent_filters: FilterParams | None = None,
        owner_uid: str | None = None,
        viewer_uid: str | None = None,
    ) -> Result[list[SemanticSearchChunkResult]]:
        """Vector search across :ContentChunk nodes for precise RAG retrieval.

        Targets `contentchunk_embedding_idx` and joins back through
        :HAS_CHUNK / :HAS_CONTENT to surface the owning Entity (typically a
        PathStep) so callers can cite the parent in responses.

        ``parent_filters`` scopes results to chunks whose owning Entity matches
        the active facets (e.g. ``{"nous": "body", "learning_level": "beginner"}``)
        — the same facet→property mapping faceted search applies to entities, now
        applied to the chunk's parent so body hits honor the facets instead of
        leaking across topics. List-vs-scalar membership matches `_search_raw_mixin`.

        ``owner_uid`` is the canon-P3 vault scope: only chunks whose parent the
        given user OWNS and that is not marked ``private: true`` survive. The
        owner rides the parent's OWNS edge — chunks never carry an owner
        property — and the private gate is belt-and-suspenders (a private note
        structurally has no chunks; the WHERE guarantees it anyway). Scoped
        rows additionally return ``parent_metadata`` (the raw metadata JSON,
        carrying ``vault_file_path`` for citations).

        ``viewer_uid`` is the AUDIENCE scope (ADR-085), applied to EVERY query —
        there is no unscoped chunk read. The chunk index mixes shared curriculum
        with user-owned notes, and the parent decides which half a chunk is on
        (``_USER_OWNED_ENTITY_TYPE_VALUES``): a curriculum parent must be
        published (``build_publication_clause``); a user-owned parent must be
        the viewer's own (``build_search_visibility_clause(OWNER_ONLY)``, the
        same predicate every entity search strategy composes), or addressed to
        the viewer (``build_addressee_fragment``; no addressed type is chunked),
        and not ``private``. With ``viewer_uid=None`` only the curriculum half is
        emitted — an anonymous reader sees no user's notes, and a caller that
        forgets the viewer fails CLOSED rather than open. ``owner_uid`` narrows
        further (vault-only); it does not replace the viewer.
        """
        parts = [
            """CALL db.index.vector.queryNodes(
            'contentchunk_embedding_idx',
            $candidate_limit,
            $query_embedding
        ) YIELD node AS chunk, score
        WHERE score >= $threshold"""
        ]
        if chunk_types:
            parts.append("AND chunk.chunk_type IN $chunk_types")
        if parent_uid:
            parts.append(
                """AND EXISTS {
                MATCH (chunk)<-[:HAS_CHUNK]-(:Content)<-[:HAS_CONTENT]-(:Entity {uid: $parent_uid})
            }"""
            )
        parts.append(
            """MATCH (chunk)<-[:HAS_CHUNK]-(content:Content)<-[:HAS_CONTENT]-(parent:Entity)"""
        )
        params: dict[str, Any] = {
            "query_embedding": query_embedding,
            "limit": limit,
            "threshold": threshold,
            "chunk_types": chunk_types,
            "parent_uid": parent_uid,
        }
        scope_clauses: list[str] = [_per_row_audience_clause("parent", params, viewer_uid)]
        # Owner scope (canon P3): OWNS edge on the parent + the hard private
        # exclusion. Ordered ahead of the facet clauses so the cheap edge
        # check prunes before property comparisons.
        if owner_uid:
            scope_clauses.append("EXISTS { MATCH (parent)<-[:OWNS]-(:User {uid: $owner_uid}) }")
            scope_clauses.append("coalesce(parent.private, false) = false")
            params["owner_uid"] = owner_uid
        # Parent-facet scope on the owning Entity — mirrors the list-vs-scalar
        # membership `_search_raw_mixin` applies to entity property filters, so
        # `nous` (array) and scalar facets behave identically across both paths.
        if parent_filters:
            for field, value in parent_filters.items():
                pname = f"pf_{field}"
                if isinstance(value, list):
                    scope_clauses.append(f"parent.{field} = ${pname}")
                else:
                    scope_clauses.append(
                        f"(CASE WHEN parent.{field} IS :: LIST<ANY> "
                        f"THEN ${pname} IN parent.{field} "
                        f"ELSE parent.{field} = ${pname} END)"
                    )
                params[pname] = value
        parts.append("WHERE " + " AND ".join(scope_clauses))
        metadata_return = ",\n            parent.metadata as parent_metadata" if owner_uid else ""
        parts.append(
            f"""RETURN
            chunk.uid as chunk_uid,
            chunk.chunk_type as chunk_type,
            chunk.text as text,
            chunk.context_window as context_window,
            score as similarity_score,
            parent.uid as parent_uid,
            parent.title as parent_title,
            parent.entity_type as parent_entity_type{metadata_return}
        ORDER BY score DESC
        LIMIT $limit"""
        )
        cypher = "\n".join(parts)

        # Escalate the candidate pool until `limit` in-scope chunks survive the
        # scope filter. Each pass is a strict superset of the last, so the
        # final result stands alone.
        # boundary: query_executor returns dict rows; the Cypher's RETURN
        # clause matches SemanticSearchChunkResult by construction.
        last: Result[list[Any]] = Result.ok([])
        for multiplier in _CANDIDATE_SCHEDULE:
            params["candidate_limit"] = limit * multiplier
            last = await self._executor.execute_query(cypher, params)
            if last.is_error or len(last.value) >= limit:
                break
        if last.is_ok:
            # Growth tripwire: when the ceiling pass still under-fills, the
            # corpus has outgrown the schedule — time for pre-filtered search.
            logger.debug(
                "Scoped chunk search: %d candidates → %d in-scope (limit=%d)",
                params["candidate_limit"],
                len(last.value),
                limit,
            )
        return cast("Result[list[SemanticSearchChunkResult]]", last)

    async def get_learning_states_batch(
        self, user_uid: str, ku_uids: list[str]
    ) -> Result[list[dict[str, Any]]]:
        """Batch fetch learning states (VIEWED/IN_PROGRESS/MASTERED) for KU UIDs."""
        return await self._executor.execute_query(
            """
            UNWIND $ku_uids as ku_uid
            MATCH (ku:Entity {uid: ku_uid})
            MATCH (u:User {uid: $user_uid})
            OPTIONAL MATCH (u)-[v:VIEWED]->(ku)
            OPTIONAL MATCH (u)-[p:IN_PROGRESS]->(ku)
            OPTIONAL MATCH (u)-[m:MASTERED]->(ku)
            RETURN
                ku.uid as ku_uid,
                v IS NOT NULL as has_viewed,
                p IS NOT NULL as has_in_progress,
                m IS NOT NULL as has_mastered
            """,
            {"user_uid": user_uid, "ku_uids": ku_uids},
        )


def _index_hits(
    rows: Result[list[dict[str, Any]]],  # boundary: raw Neo4j rows, a node map and its score
    label: NeoLabel,
) -> Result[list[IndexHit]]:
    """An index read's rows, each node as its model with its score.

    The class is ``label``'s; a node of the mixed ``Entity`` index is read as the class
    its ``entity_type`` names (``_named_class``). A node its class refuses raises
    (``UnreadableStoredValueError``), and the read answers that failure.
    """
    if rows.is_error:
        return Result.fail(rows)
    entity_class = _label_class(label)
    hits: list[IndexHit] = []
    for row in rows.value:
        props = dict(row["node"])
        read_as = entity_class if entity_class is not None else _named_class(props)
        hits.append(IndexHit(entity=from_neo4j_node(props, read_as), score=float(row["score"])))
    return Result.ok(hits)


def _named_class(props: dict[str, Any]) -> type[Entity]:  # boundary: a node's properties
    """The class an ``Entity`` index node's ``entity_type`` names, by the mapper's rule.

    The stored value is read as the mapper reads an enum field (``read_enum_value``: a
    value, a name, an alias). A node whose ``entity_type`` names no type has no class to
    be read as: it is refused, named and logged at ERROR, as the mapper refuses a value.
    """
    stored = props.get("entity_type")
    try:
        kind = (
            read_enum_value(stored, EntityType, may_be_absent=False)
            if isinstance(stored, str)
            else None
        )
    except ValueError:
        kind = None
    if kind is None:
        refusal = UnreadableStoredValueError(
            Entity, props.get("uid"), "entity_type", stored, "names no entity type"
        )
        log_refusal(refusal)
        raise refusal
    return ENTITY_TYPE_CLASS_MAP[kind]


def _label_class(label: NeoLabel) -> type[Entity] | None:
    """The class a node of ``label``'s indexes is read as; ``None`` for ``Entity`` (per row)."""
    if label is NeoLabel.ENTITY:
        return None
    for entity_type, entity_class in ENTITY_TYPE_CLASS_MAP.items():
        if NeoLabel.from_entity_type(entity_type) is label:
            return entity_class
    raise ValueError(f"{label.value} names no entity type an index read reads")


def _own_reader_refusal(index: str) -> ErrorContext:
    """The refusal of a chunk index read through the entity door."""
    return Errors.validation(
        f"{index} is read through its own walled reader, not the entity door",
        field="label",
        value=index,
    )


def _audience_clause(
    audience: IndexReadAudience,
    params: dict[str, Any],  # boundary: Cypher parameters, added to in place
    viewer_uid: str | None,
    *,
    alias: str,
) -> str:
    """Compose the WHERE fragment on ``alias`` that scopes an index read to ``audience``.

    A discovery read, so a shared label's draft is withheld. Every branch is a
    shared builder's output — this function decides which applies, it authors no
    predicate of its own. Adds the parameters the fragment references to
    ``params``. ``CHUNK`` has no audience here — its reads are refused first.
    """
    if audience.has_own_reader():
        raise ValueError(f"{audience!r} is read through its own walled reader")
    if audience is IndexReadAudience.PER_ROW:
        return _per_row_audience_clause(alias, params, viewer_uid)
    clause = build_search_visibility_clause(
        audience.search_visibility(), entity_alias=alias, has_user=True
    )
    if clause is None:
        raise RuntimeError(f"{audience!r} produced no audience predicate")
    fragment, clause_params = clause
    params.update(clause_params)
    if audience.requires_viewer():
        params["user_uid"] = viewer_uid
    return fragment


def _anchor_audience_clause(
    audience: IndexReadAudience,
    params: dict[str, Any],  # boundary: Cypher parameters, added to in place
    viewer_uid: str | None,
) -> str | None:
    """Compose the WHERE fragment on ``source`` for the anchor of a similar-to-this-node read.

    A by-uid read (ADR-085 §2): the caller named the node, so no publication gate
    — a shared label's node needs no predicate (``None``), and a draft anchor is
    read. An owner-only label's node is read for its owner alone, an addressed
    label's for its owner and its addressee — each the label's own search
    declaration; on ``Entity``, a shared row for anyone, a user-owned row for its
    owner and an addressed row for its addressee too. ``CHUNK`` has no audience
    here — its reads are refused first.
    """
    if audience.has_own_reader():
        raise ValueError(f"{audience!r} is read through its own walled reader")
    if audience is IndexReadAudience.SHARED:
        return None
    if audience is IndexReadAudience.PER_ROW:
        owned = build_search_visibility_clause(
            SearchVisibility.OWNER_ONLY, entity_alias="source", has_user=True
        )
        if owned is None:
            raise RuntimeError("OWNER_ONLY visibility with a user produced no predicate")
        owner_predicate, owner_params = owned
        params.update(owner_params)
        return _split_rows(
            "source", params, viewer_uid, shared_predicate=None, owner_predicate=owner_predicate
        )
    scoped = build_search_visibility_clause(
        audience.search_visibility(), entity_alias="source", has_user=True
    )
    if scoped is None:
        raise RuntimeError(f"{audience!r} produced no audience predicate")
    predicate, scope_params = scoped
    params.update(scope_params)
    params["user_uid"] = viewer_uid
    return predicate


def _per_row_audience_clause(
    alias: str,
    params: dict[str, Any],  # boundary: Cypher parameters, added to in place
    viewer_uid: str | None,
) -> str:
    """Compose the audience predicate on ``alias`` for an index that mixes two audiences.

    The content-chunk index (on the chunk's owning ``parent``) and the ``Entity``
    index (on the ``node`` itself) each hold shared content beside user-owned rows,
    so the audience is decided per row (``_split_rows``): shared content passes
    when published (``build_search_visibility_clause(PUBLIC)``), a user-owned row
    for its owner (``build_search_visibility_clause(OWNER_ONLY)``), and an
    addressed row for its addressee too (``build_addressee_fragment``). Every
    predicate is a shared builder's — this function authors none of its own.
    """
    shared = build_search_visibility_clause(
        SearchVisibility.PUBLIC, entity_alias=alias, has_user=False
    )
    # PUBLIC with the publication gate always yields a fragment — the None
    # branch is for a domain that declares nothing; raise loudly rather than
    # silently drop the gate if that contract ever changes.
    if shared is None:
        raise RuntimeError("PUBLIC visibility produced no publication predicate")
    published, published_params = shared
    params.update(published_params)
    owned = build_search_visibility_clause(
        SearchVisibility.OWNER_ONLY, entity_alias=alias, has_user=True
    )
    if owned is None:
        raise RuntimeError("OWNER_ONLY visibility with a user produced no predicate")
    owner_predicate, owner_params = owned
    params.update(owner_params)
    return _split_rows(
        alias, params, viewer_uid, shared_predicate=published, owner_predicate=owner_predicate
    )


def _split_rows(
    alias: str,
    params: dict[str, Any],  # boundary: Cypher parameters, added to in place
    viewer_uid: str | None,
    *,
    shared_predicate: str | None,
    owner_predicate: str,
) -> str:
    """Decide which composed predicate applies to each row, by its ``entity_type``.

    The split is read off the ``EntityType`` authority (``_USER_OWNED_ENTITY_TYPE_VALUES``,
    ``_ADDRESSED_ENTITY_TYPE_VALUES``): a shared row must pass ``shared_predicate``
    (any shared row when it is ``None``); a user-owned row passes
    ``owner_predicate``, and an addressed row also passes for the user it is
    addressed to (``build_addressee_fragment``); neither is ever ``private``. A
    row with no ``entity_type`` passes no half. The owner and addressed halves
    are emitted only with a viewer, so no viewer means the shared half alone.
    """
    params["user_owned_types"] = list(_USER_OWNED_ENTITY_TYPE_VALUES)
    shared_half = (
        f"(NOT {alias}.entity_type IN $user_owned_types AND {shared_predicate})"
        if shared_predicate
        else f"(NOT {alias}.entity_type IN $user_owned_types)"
    )
    if viewer_uid is None:
        return shared_half
    params["user_uid"] = viewer_uid
    params["addressed_types"] = list(_ADDRESSED_ENTITY_TYPE_VALUES)
    not_private = f"coalesce({alias}.private, false) = false"
    owned_half = (
        f"({alias}.entity_type IN $user_owned_types AND {owner_predicate} AND {not_private})"
    )
    addressed_half = (
        f"({alias}.entity_type IN $addressed_types AND {build_addressee_fragment(alias)}"
        f" AND {not_private})"
    )
    return f"({shared_half} OR {owned_half} OR {addressed_half})"
