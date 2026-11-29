"""
Semantic Mixin
==============

Semantic relationship and graph analysis operations for domain backends.

Provides semantic relationship reads (neighborhood, query by type, discover
bridges, infer transitive) and graph analysis (hub scores, foundational
knowledge, prerequisite chains, time-aware paths).

Requires on concrete class:
    execute_query, logger  (provided by UniversalNeo4jBackend)

See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from adapters.persistence.neo4j._backend_helpers import _validate_rel_name, direction_clause
from adapters.persistence.neo4j.query.cypher import (
    build_far_node_clause,
    build_knowledge_read_clause,
    build_publication_clause,
)
from core.models.enums.neo_labels import NeoLabel
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    import builtins

    from structlog.typing import FilteringBoundLogger

    from core.infrastructure.relationships.semantic_relationships import (
        SemanticRelationshipType,
    )
    from core.models.type_hints import Neo4jProperties


class _SemanticMixin:
    """Semantic relationship and graph analysis operations.

    Domain backends that manage semantic relationships should add
    ``_SemanticMixin`` to their class bases.

    Requires on concrete class:
        execute_query: async (query, params) -> Result[list[dict]]
        logger: FilteringBoundLogger
    """

    if TYPE_CHECKING:
        logger: FilteringBoundLogger

        async def execute_query(
            self, query: str, params: dict[str, Any] | None = None
        ) -> Result[builtins.list[dict[str, Any]]]: ...

    # ========================================================================
    # SEMANTIC RELATIONSHIP OPERATIONS
    # ========================================================================

    async def query_semantic_neighborhood(
        self,
        uid: str,
        semantic_types: list[SemanticRelationshipType],
        depth: int,
        min_confidence: float,
    ) -> Result[list[Neo4jProperties]]:
        """The semantic neighbourhood of a curriculum node, as ``build_semantic_context`` reads it.

        Every node on a path past the one named is published shared content: a user's entity
        holding a reading onto the node is not curriculum and is not reached, and a draft is
        unnamed, with what is reached only through it. The node named is exempt — the caller
        named it.
        """
        from adapters.persistence.neo4j.query.cypher.semantic_queries import (
            build_semantic_context,
        )

        shared, shared_params = build_far_node_clause("hop", "[]")
        published, published_params = build_publication_clause("hop")
        query, params = build_semantic_context(
            node_uid=uid,
            semantic_types=semantic_types,
            depth=depth,
            min_confidence=min_confidence,
            hop_scope=f"{shared} AND {published}",
        )
        return await self.execute_query(query, {**params, **shared_params, **published_params})

    async def query_relationships_by_type(
        self,
        uid: str,
        rel_name: str,
        direction: Literal["outgoing", "incoming", "both"] = "both",
        predicate: str | None = None,
    ) -> Result[list[Neo4jProperties]]:
        """The links of a curriculum node of one edge type, narrowed to one reading when given.

        ``rel_name`` is the coarse ``RelationshipName`` edge type; pass ``predicate`` to keep
        only the links holding that reading among their ``semantic_types`` (a link holding
        none is no answer then). The far end is published shared content: a user's entity
        and a draft are not named. Each row is ``target`` and ``r`` (both property maps) and
        the link's ``subject_uid`` / ``object_uid``.
        """
        from adapters.persistence.neo4j.query.cypher.semantic_queries import build_holds_reading

        _validate_rel_name(rel_name)
        shared, shared_params = build_far_node_clause("target", "[]")
        published, published_params = build_publication_clause("target")

        query = f"""
        MATCH (source:Entity {{uid: $uid}})
        MATCH (source){direction_clause(direction, "r", rel_name)}(target)
        WHERE ($predicate IS NULL OR {build_holds_reading("r", "predicate")})
          AND {shared}
          AND {published}
        RETURN properties(target) AS target, properties(r) AS r,
               startNode(r).uid AS subject_uid,
               endNode(r).uid AS object_uid
        ORDER BY target.title, target.uid
        """
        return await self.execute_query(
            query, {"uid": uid, "predicate": predicate, **shared_params, **published_params}
        )

    async def discover_semantic_bridges(
        self, uid: str, target_domain: str | None, limit: int
    ) -> Result[list[Neo4jProperties]]:
        """Discover cross-domain semantic bridges via shared concepts."""
        # Discovery: the whole point is to surface entities in OTHER domains
        # that the caller never referenced — draft curriculum must not be one
        # of them. NULL-tolerant (#1006).
        #
        # `shared` is gated too (Codex P2, #1008): its UID is RETURNED as
        # ``shared_concept``, so the bridge node is disclosed just as much as
        # the target. It carries no label in the pattern, which is how it
        # escaped the first pass — the rule is "unanchored AND projected", and
        # being unlabelled does not exempt it.
        published_target, target_params = build_publication_clause("target")
        published_shared, shared_params = build_publication_clause("shared")
        query = f"""
        MATCH (source:Entity {{uid: $uid}})
        MATCH (source)-[r1]->(shared)
        MATCH (target:Entity)-[r2]->(shared)
        WHERE source.domain <> target.domain
        AND ($target_domain IS NULL OR target.domain = $target_domain)
        AND type(r1) = type(r2)
        AND {published_target}
        AND {published_shared}
        RETURN DISTINCT target,
               type(r1) as bridge_type,
               shared.uid as shared_concept,
               r1.confidence + r2.confidence as combined_confidence
        ORDER BY combined_confidence DESC
        LIMIT $limit
        """
        return await self.execute_query(
            query,
            {
                "uid": uid,
                "target_domain": target_domain,
                "limit": limit,
                **target_params,
                **shared_params,
            },
        )

    async def infer_transitive_relationships(
        self, uid: str, limit: int
    ) -> Result[list[Neo4jProperties]]:
        """Infer potential relationships via transitive closure A->B->C => A->C."""
        query = """
        MATCH (source:Entity {uid: $uid})-[r1]->(intermediate)
              -[r2]->(target:Entity)
        WHERE NOT (source)-[]->(target)
        AND type(r1) = type(r2)
        RETURN DISTINCT target,
               type(r1) as inferred_type,
               intermediate.uid as via_uid,
               (r1.confidence * r2.confidence) as confidence
        ORDER BY confidence DESC
        LIMIT $limit
        """
        return await self.execute_query(query, {"uid": uid, "limit": limit})

    # ========================================================================
    # GRAPH ANALYSIS OPERATIONS
    # ========================================================================

    async def compute_hub_scores(self) -> Result[list[Neo4jProperties]]:
        """Compute and cache degree centrality hub scores on knowledge nodes.

        Scoped to knowledge (was: every :Entity). This is the WRITER that feeds
        ``query_foundational_knowledge`` — filtering only the read would leave
        a "foundational knowledge" score stamped on Tasks and UserEntries, so
        the pair has to move together.

        Draft knowledge IS scored (``apply_publication_gate=False``). Publication
        governs what a reader may SEE, which is not a question a cached degree
        count should ask — and nothing recomputes scores on publish, so skipping
        drafts here would leave freshly-published content with a missing or
        stale score until someone recomputed by hand (Codex P2, #1009). The
        reader stays gated; withholding happens there.
        """
        knowledge, knowledge_params = build_knowledge_read_clause(
            "ku", apply_publication_gate=False
        )
        query = f"""
        MATCH (ku:Entity)-[r]-(neighbor)
        WHERE {knowledge}
        WITH ku, count(r) as degree_centrality
        SET ku.hub_score = degree_centrality
        RETURN count(ku) as updated_count
        """
        return await self.execute_query(query, knowledge_params)

    async def query_foundational_knowledge(
        self, domain: str | None, min_hub_score: int, limit: int
    ) -> Result[list[Neo4jProperties]]:
        """Query high-hub-score KUs (foundational concepts)."""
        # Discovery: an unanchored ranking of "foundational concepts" — a browse
        # surface. `MATCH (ku:Entity)` ranked EVERY entity type by hub_score, so
        # a busy Task outranked a real Ku and any node's title/domain was
        # disclosed. Type + audience + publication now come from the one
        # knowledge-read composition point.
        knowledge, knowledge_params = build_knowledge_read_clause("ku")
        where_clauses = ["ku.hub_score >= $min_hub_score", knowledge]
        if domain:
            where_clauses.append("ku.domain = $domain")
        where_clause = " AND ".join(where_clauses)

        query = f"""
        MATCH (ku:Entity)
        WHERE {where_clause}
        RETURN ku
        ORDER BY ku.hub_score DESC
        LIMIT $limit
        """
        params: dict[str, Any] = {
            "limit": limit,
            "min_hub_score": min_hub_score,
            **knowledge_params,
        }
        if domain:
            params["domain"] = domain
        return await self.execute_query(query, params)

    async def find_prerequisite_chain(
        self, uid: str, depth: int, min_confidence: float
    ) -> Result[list[Neo4jProperties]]:
        """The ends of a node's REQUIRES_KNOWLEDGE chains, drafts included.

        Staged: no route reaches this (PLANNED_METHODS). The prerequisites door reads
        ``prerequisite_chain_with_distance``.
        """
        from adapters.persistence.neo4j.query import build_simple_prerequisite_chain
        from core.models.relationship_names import RelationshipName

        query, params = build_simple_prerequisite_chain(
            node_uid=uid,
            node_label=NeoLabel.ENTITY,
            relationship_type=RelationshipName.REQUIRES_KNOWLEDGE.value,
            depth=depth,
            order="DESC",
            include_leaf_only=True,
            min_confidence=min_confidence,
        )
        return await self.execute_query(query, params)
