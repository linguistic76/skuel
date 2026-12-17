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
from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from adapters.persistence.neo4j.query.cypher import (
    build_far_node_clause,
    build_knowledge_read_clause,
    build_publication_clause,
)
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    import builtins

    from structlog.typing import FilteringBoundLogger

    from core.infrastructure.relationships.semantic_relationships import (
        SemanticRelationshipType,
    )
    from core.models.entity import Entity
    from core.models.pathways.path_step import PathStep
    from core.models.type_hints import Neo4jProperties
    from core.ports.query_types import LinkOfTypeRow, SemanticBridgeRow, TransitiveInferenceRow


class _SemanticMixin:
    """Semantic relationship and graph analysis operations.

    Domain backends that manage semantic relationships should add
    ``_SemanticMixin`` to their class bases.

    Requires on concrete class:
        execute_query: async (query, params) -> Result[list[dict]]
        logger: FilteringBoundLogger
        entity_class: the PathStep model the backend reads
    """

    if TYPE_CHECKING:
        logger: FilteringBoundLogger
        entity_class: type[PathStep]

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

    @safe_backend_operation("query_relationships_by_type")
    async def query_relationships_by_type(
        self,
        uid: str,
        rel_name: str,
        direction: Literal["outgoing", "incoming", "both"] = "both",
        predicate: str | None = None,
    ) -> Result[list[LinkOfTypeRow]]:
        """The links of a curriculum node of one edge type, narrowed to one reading when given.

        ``rel_name`` is the coarse ``RelationshipName`` edge type; pass ``predicate`` to keep
        only the links holding that reading among their ``semantic_types`` (a link holding
        none is no answer then). The far end is published shared content: a user's entity
        and a draft are not named. One ``LinkOfTypeRow`` per link: its ends, the far end's
        title, and the link's confidence, strength and notes.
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
        RETURN startNode(r).uid AS subject_uid,
               endNode(r).uid AS object_uid,
               target.title AS target_title,
               coalesce(r.confidence, 1.0) AS confidence,
               coalesce(r.strength, 1.0) AS strength,
               r.notes AS notes
        ORDER BY target.title, target.uid
        """
        result = await self.execute_query(
            query, {"uid": uid, "predicate": predicate, **shared_params, **published_params}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                {
                    "subject_uid": row["subject_uid"],
                    "object_uid": row["object_uid"],
                    "target_title": row["target_title"],
                    "confidence": float(row["confidence"]),
                    "strength": float(row["strength"]),
                    "notes": row["notes"],
                }
                for row in result.value or []
            ]
        )

    @safe_backend_operation("discover_semantic_bridges")
    async def discover_semantic_bridges(
        self, uid: str, target_domain: str | None, limit: int
    ) -> Result[list[SemanticBridgeRow]]:
        """The nodes in other domains that meet ``uid`` at a shared concept by one edge type.

        Strongest first (the two links' confidences summed, 1.0 when either link holds
        none), at most ``limit``; the far node and the shared concept are both published
        shared content, so no user's entity is named.
        """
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
        shared_target, _ = build_far_node_clause("target", "[]")
        shared_concept, _ = build_far_node_clause("shared", "[]")
        query = f"""
        MATCH (source:Entity {{uid: $uid}})
        MATCH (source)-[r1]->(shared)
        MATCH (target:Entity)-[r2]->(shared)
        WHERE source.domain <> target.domain
        AND ($target_domain IS NULL OR target.domain = $target_domain)
        AND type(r1) = type(r2)
        AND {published_target}
        AND {published_shared}
        AND {shared_target}
        AND {shared_concept}
        RETURN DISTINCT target.uid AS target_uid,
               target.title AS target_title,
               target.domain AS target_domain,
               type(r1) as bridge_type,
               shared.uid as shared_concept,
               coalesce(r1.confidence + r2.confidence, 1.0) as combined_confidence
        ORDER BY combined_confidence DESC
        LIMIT $limit
        """
        result = await self.execute_query(
            query,
            {
                "uid": uid,
                "target_domain": target_domain,
                "limit": limit,
                **target_params,
                **shared_params,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                {
                    "target_uid": row["target_uid"],
                    "target_title": row["target_title"],
                    "target_domain": row["target_domain"],
                    "bridge_type": row["bridge_type"],
                    "shared_concept": row["shared_concept"],
                    "combined_confidence": float(row["combined_confidence"]),
                }
                for row in result.value or []
            ]
        )

    @safe_backend_operation("infer_transitive_relationships")
    async def infer_transitive_relationships(
        self, uid: str, limit: int
    ) -> Result[list[TransitiveInferenceRow]]:
        """The nodes two links of one edge type from ``uid`` that ``uid`` does not link to.

        A->B->C => A->C, strongest first (the two links' confidences multiplied, 0.0 when
        either link holds none), at most ``limit``; the node between and the target are both
        published shared content, so no user's entity and no draft is named.
        """
        published_target, target_params = build_publication_clause("target")
        published_via, via_params = build_publication_clause("intermediate")
        shared_target, _ = build_far_node_clause("target", "[]")
        shared_via, _ = build_far_node_clause("intermediate", "[]")
        query = f"""
        MATCH (source:Entity {{uid: $uid}})-[r1]->(intermediate)
        WHERE {published_via}
        AND {shared_via}
        MATCH (intermediate)-[r2]->(target:Entity)
        WHERE type(r2) = type(r1)
        AND {published_target}
        AND {shared_target}
        // Behind a horizon: planned in one query graph with the scope's subqueries, the
        // server fails the statement (ExecutionFailed) when a scope predicate is `true`.
        WITH DISTINCT source, r1, intermediate, r2, target
        WHERE NOT (source)-[]->(target)
        RETURN DISTINCT target.uid AS target_uid,
               target.title AS target_title,
               type(r1) as inferred_type,
               intermediate.uid as via_uid,
               coalesce(r1.confidence * r2.confidence, 0.0) as confidence
        ORDER BY confidence DESC
        LIMIT $limit
        """
        result = await self.execute_query(
            query, {"uid": uid, "limit": limit, **target_params, **via_params}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                {
                    "target_uid": row["target_uid"],
                    "target_title": row["target_title"],
                    "inferred_type": row["inferred_type"],
                    "via_uid": row["via_uid"],
                    "confidence": float(row["confidence"]),
                }
                for row in result.value or []
            ]
        )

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

    @safe_backend_operation("query_foundational_knowledge")
    async def query_foundational_knowledge(
        self, domain: str | None, min_hub_score: int, limit: int
    ) -> Result[list[PathStep]]:
        """The published path steps with the highest hub scores (foundational concepts).

        Highest first, at most ``limit``, each at least ``min_hub_score``; ``domain`` narrows
        to one domain. Only the backend's own type is read, so the ``limit`` counts path steps.
        """
        # Discovery: an unanchored ranking of "foundational concepts" — a browse
        # surface. Type + audience + publication come from the one knowledge-read
        # composition point, narrowed to the type this backend reads.
        knowledge, knowledge_params = build_knowledge_read_clause("step")
        where_clauses = [
            "step.entity_type = $step_type",
            "step.hub_score >= $min_hub_score",
            knowledge,
        ]
        if domain:
            where_clauses.append("step.domain = $domain")
        where_clause = " AND ".join(where_clauses)

        query = f"""
        MATCH (step:Entity)
        WHERE {where_clause}
        RETURN step
        ORDER BY step.hub_score DESC
        LIMIT $limit
        """
        params: dict[str, Any] = {
            "limit": limit,
            "min_hub_score": min_hub_score,
            "step_type": EntityType.PATH_STEP.value,
            **knowledge_params,
        }
        if domain:
            params["domain"] = domain
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["step"]), self.entity_class) for row in result.value or []]
        )

    @safe_backend_operation("find_prerequisite_chain")
    async def find_prerequisite_chain(
        self, uid: str, depth: int, min_confidence: float
    ) -> Result[list[Entity]]:
        """The ends of a node's REQUIRES_KNOWLEDGE chains, drafts included, deepest first.

        Each end is the model its stored ``entity_type`` names (a step or a Ku), once per
        depth it is reached at. Staged: no route reaches this (PLANNED_METHODS). The
        prerequisites door reads ``prerequisite_chain_with_distance``.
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
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        ends: list[Entity] = []
        for row in result.value or []:
            props = dict(row["prereq"])
            ends.append(
                from_neo4j_node(props, ENTITY_TYPE_CLASS_MAP[EntityType(props["entity_type"])])
            )
        return Result.ok(ends)
