"""
Semantic Queries - Knowledge Graph Semantic Relationships
==========================================================

Cypher query builders for semantic relationship writes and reads: the one semantic
writer, traversal, prerequisite chains and cross-domain knowledge bridges.

A semantic predicate (``SemanticRelationshipType``) is a reading of a link. The link is the
pair's one edge of the predicate's ``RelationshipName`` (``to_neo4j_name()``) — the owner's
link when there is one — and its readings are the edge's ``semantic_types``: every predicate
written onto it, each once, in the order first written. Many predicates map onto one edge
type, so a read that narrows by predicate reads the readings, never the edge type alone; an
edge holding no reading (a link no semantic write reached) matches no predicate.

Methods:
- build_semantic_merge: THE semantic writer — one link per pair and edge type, readings added
- build_holds_any_reading / build_holds_reading: the predicate a narrowed read composes
- build_readings_or_edge_type: a link's readings, or its edge type when it holds none
- build_semantic_context: Semantic neighbourhood with confidence filtering
- build_domain_context_with_paths: Cross-domain context with path metadata
- build_prerequisite_chain: Transitive prerequisite discovery
- build_semantic_traversal: Shortest path using semantic relationships
- build_hierarchical_context: Parents and children in knowledge hierarchy
- build_cross_domain_bridges: Find concepts connecting two domains
- build_semantic_filter_query: Filter nodes by semantic relationship presence
"""

from typing import TYPE_CHECKING, Final

from adapters.persistence.neo4j._backend_helpers import direction_clause
from core.models.enums.neo_labels import NeoLabel
from core.models.type_hints import Neo4jValue

from ._helpers import validate_identifier, validate_label
from .crud_queries import build_far_node_clause, build_owner_uids_expression

if TYPE_CHECKING:
    from core.infrastructure.relationships.semantic_relationships import (
        SemanticRelationshipType,
        SemanticTriple,
    )

SEMANTIC_TYPES_PROPERTY: Final = "semantic_types"
"""The edge property holding a link's readings: each predicate written onto it, once, in write order."""


def build_holds_any_reading(rel_alias: str, values_param: str) -> str:
    """The predicate that the link ``rel_alias`` holds one of the readings in ``$values_param``.

    An edge with no readings holds none, so it is no answer to a narrowed read.
    """
    validate_identifier(rel_alias, context="relationship alias")
    validate_identifier(values_param, context="parameter name")
    return (
        f"any(reading IN coalesce({rel_alias}.{SEMANTIC_TYPES_PROPERTY}, []) "
        f"WHERE reading IN ${values_param})"
    )


def build_holds_reading(rel_alias: str, value_param: str) -> str:
    """The predicate that the link ``rel_alias`` holds the one reading ``$value_param``."""
    validate_identifier(rel_alias, context="relationship alias")
    validate_identifier(value_param, context="parameter name")
    return f"${value_param} IN coalesce({rel_alias}.{SEMANTIC_TYPES_PROPERTY}, [])"


def build_readings_or_edge_type(rel_alias: str) -> str:
    """A list expression: the link's readings, or ``[type(rel)]`` when it holds none.

    For a reader with no predicate filter that reports what each link means — a link no
    semantic write reached is read by its edge type.
    """
    validate_identifier(rel_alias, context="relationship alias")
    readings = f"{rel_alias}.{SEMANTIC_TYPES_PROPERTY}"
    return (
        f"CASE WHEN size(coalesce({readings}, [])) = 0 THEN [type({rel_alias})] ELSE {readings} END"
    )


def _coarse_alternation(semantic_types: list[SemanticRelationshipType]) -> str:
    """Deduped RelationshipName alternation for the edge pattern (the coarse bucket).

    Many semantic predicates map onto one RelationshipName, so the raw join would repeat
    names (``RELATED_TO|RELATED_TO``); dedupe them. Precision comes from
    ``_semantic_values`` read against the link's readings (``build_holds_any_reading``),
    NOT from the edge type alone.
    """
    return "|".join(sorted({st.to_neo4j_name() for st in semantic_types}))


def _semantic_values(
    semantic_types: list[SemanticRelationshipType],
) -> list[str | int | float]:
    """The precise namespaced predicate values a narrowed read looks for among the readings.

    Without them, a request for one semantic type would match every link of the edge type
    it maps onto. Typed as the ``Neo4jValue`` list member so the param dicts stay
    ``Neo4jValue``.
    """
    values: list[str | int | float] = [st.value for st in semantic_types]
    return values


def build_semantic_context(
    node_uid: str,
    semantic_types: list[SemanticRelationshipType],
    depth: int = 2,
    min_confidence: float = 0.0,
    *,
    hop_scope: str,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build the semantic neighbourhood of a node: what its readings reach, ``depth`` hops out.

    A path runs only over links holding one of ``semantic_types`` among their readings, each
    at least ``min_confidence``, and only through nodes ``hop_scope`` admits: the caller's
    WHERE fragment over the variable ``hop``, applied to every node on the path past the
    center (the node the caller named is exempt). The center is excluded from its own
    neighbourhood. One row, ``center_uid`` and ``semantic_context`` — one entry per path to a
    neighbour, with the depth it was reached at, its links' mean confidence, their edge types
    and their readings — or no row when nothing is reached.

    Args:
        node_uid: Starting node UID
        semantic_types: List of semantic relationship types to traverse
        depth: Maximum traversal depth (default 2)
        min_confidence: Minimum confidence score filter (default 0.0)
        hop_scope: WHERE fragment over ``hop`` that every node past the center must pass

    Returns:
        Tuple of (cypher_query, parameters)
    """
    rel_pattern = _coarse_alternation(semantic_types)
    holds = build_holds_any_reading("rel", "semantic_type_values")

    cypher = f"""
    MATCH (center:Entity {{uid: $uid}})
    MATCH path = (center)-[:{rel_pattern}*1..{depth}]-(related)
    WHERE related <> center
      AND all(rel IN relationships(path) WHERE rel.confidence >= $min_confidence AND {holds})
      AND all(hop IN nodes(path)[1..] WHERE {hop_scope})
    WITH center, related, path, relationships(path) AS rels
    RETURN
        center.uid AS center_uid,
        collect(DISTINCT {{
            uid: related.uid,
            title: related.title,
            depth: length(path),
            avg_confidence: reduce(sum = 0.0, rel IN rels | sum + rel.confidence) / size(rels),
            relationship_types: [rel IN rels | type(rel)],
            readings: [rel IN rels | rel.{SEMANTIC_TYPES_PROPERTY}]
        }}) AS semantic_context
    """

    parameters: dict[str, Neo4jValue] = {
        "uid": node_uid,
        "min_confidence": min_confidence,
        "semantic_type_values": _semantic_values(semantic_types),
    }

    return cypher, parameters


def build_semantic_merge(
    triple: SemanticTriple,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build THE semantic write: the pair's one link of the predicate's type, the predicate added.

    The merge identity is the pair and the edge type (``to_neo4j_name()``), so a predicate
    written between a pair that already has a link of that type — the owner's link, or one an
    earlier predicate made — is a reading of that link, not a second edge beside it. The
    predicate joins the link's ``semantic_types`` once: written again it keeps its first place,
    so the readings are the predicates in the order first written, each once.

    When the write creates the link, the triple's metadata is its properties (confidence,
    strength, created_at, and source / temporal validity / evidence / notes when given). On a
    link that already exists it sets the readings and ``confidence`` — one confidence per link,
    the latest write's — and leaves every other property as it was.

    Both endpoints are ``MATCH``ed as ``:Entity`` and their write locks taken before the link is
    read (``SET n.uid = n.uid``) — the lower uid first, whichever way the link runs — so
    semantic writes onto one pair run one at a time, in either direction. Without the locks,
    each write's ``MERGE`` takes shared locks on the pair and upgrades them, and concurrent
    writes deadlock; locked in subject-then-object order, a write ``a → b`` and one ``b → a``
    take the two locks in opposite orders and deadlock the same way. The app's driver sends a
    statement a deadlock ended again (``TimedSession.run``) and answers it as an error once
    its sends run out, so either can lose a write's readings. The order is this writer's own:
    the owner's link write locks its anchor first
    (``build_guarded_link_query``) and grounding the entity it grounds
    (``KnowledgeGroundingBackend``), so a semantic write running beside one of those on the
    same pair is not ordered by it. A triple whose endpoint is absent writes nothing and
    returns no row; the caller reads the empty result as not found. The edge type and the
    metadata keys are validated identifiers before interpolation.

    Args:
        triple: The semantic triple (subject-predicate-object + metadata)

    Returns:
        Tuple of (cypher_query, parameters). The row is the link's ``semantic_types``,
        ``confidence``, ``source`` and ``notes`` after the write.
    """
    rel_label = triple.predicate.to_neo4j_name()
    validate_identifier(rel_label, "relationship type")

    props = triple.metadata.to_neo4j_properties()
    for key in props:
        validate_identifier(key, "edge property")
    created = ", ".join(f"{key}: $meta_{key}" for key in props)

    cypher = f"""
    MATCH (s:Entity {{uid: $subject}})
    MATCH (o:Entity {{uid: $object}})
    FOREACH (n IN CASE WHEN s.uid < o.uid THEN [s, o] ELSE [o, s] END | SET n.uid = n.uid)
    MERGE (s)-[r:{rel_label}]->(o)
    ON CREATE SET r += {{{created}}}
    SET r.confidence = $meta_confidence,
        r.semantic_types = CASE WHEN $predicate IN coalesce(r.semantic_types, [])
                                THEN r.semantic_types
                                ELSE coalesce(r.semantic_types, []) + $predicate END
    RETURN r.semantic_types AS semantic_types, r.confidence AS confidence,
           r.source AS source, r.notes AS notes
    """

    parameters: dict[str, Neo4jValue] = {
        "subject": triple.subject,
        "object": triple.object,
        "predicate": triple.predicate.value,
    }
    parameters.update({f"meta_{key}": value for key, value in props.items()})

    return cypher, parameters


def build_domain_context_with_paths(
    node_uid: str,
    node_label: NeoLabel | None = None,
    relationship_types: list[str] | None = None,
    depth: int = 2,
    min_confidence: float = 0.0,
    bidirectional: bool = False,
    limit: int | None = None,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build query for cross-domain context with path-aware intelligence.

    Accepts LITERAL relationship type strings instead of SemanticRelationshipType enum.
    Essential for domain-specific relationships like "INFORMS_CHOICE", "SUPPORTS_GOAL".

    THE single producer for path-aware graph context. Feeds BOTH the bucketed
    cross-domain-context reader (``get_cross_domain_context`` → incident-edge attribution)
    AND the intent-traversal reader (``query_with_intent`` → ``GraphContext``), so both go
    through one incident-edge-attributed + strongest-path-dedupable Cypher path rather than
    parallel queries (Convergence Phase 2, direction-aware bucketing).
    See: /docs/roadmap/intent-traversal-registry-convergence.md

    The source node is excluded from its own context (``related.uid <> center.uid``),
    so a cycle back to the center never lands the entity in its own result buckets.

    The neighbourhood is tied to the center's owner. Every node on a path past the
    center is the center's owner's or shared content (``build_far_node_clause``): another
    user's node is not returned, and no path runs through one — so a node of the
    owner's reachable only across another user's is absent too, and a path's strength
    never carries another user's edge. The owner is read from the center in the
    statement; no caller passes a user. A center that is itself shared content (a Ku, a
    PathStep) has no owner, and its neighbourhood is shared content only — the reader is
    not told who is asking. Under an owned center, shared content on a path is published:
    a draft is left out, with the paths that run through it. The center's own access is the caller's question: a route
    verifies it, this statement does not.

    A path stops at a ``User`` node: the owner may be a neighbour (the center's ``OWNS``
    edge), but no path runs through a ``User`` to what that user owns, viewed or
    enrolled in. The neighbourhood is the center's own links, not its owner's graph.
    See: /docs/decisions/ADR-085-ownership-read-enforcement-contract.md § 4 (G9)

    Returns path metadata for each related entity:
    - properties: the related node's full property map — so intent-traversal consumers that
      read ``node.properties`` (e.g. ``get_entity_context`` → ``intelligence_queries``,
      ``activity_knowledge_intelligence_service``) keep their contract under the fold; the
      bucketed reader ignores it.
    - distance: Number of hops from source
    - path_strength: Confidence cascade (product of relationship confidences)
    - via_relationships: Sequence of relationship types in path
    - incident_rel_type: Type of the edge INCIDENT to the related node (the last hop),
      i.e. the edge that determines which cross-domain bucket the node belongs to.
    - incident_into_related: True if that last edge points INTO the related node
      (``related`` is its DB endNode → the node is the object of the relationship),
      False if it points OUT (``related`` is the subject). Lets categorization match a
      mapping's direction at ANY distance, not just distance 1.
    - incident_rel_properties: the incident edge's properties map (e.g.
      ``{"essentiality": "essential"}``). Lets categorization route a node to a
      property-filtered mapping (``filter_property``/``filter_value``) — e.g. a goal's
      essential vs critical vs optional supporting habits, which all share the
      SUPPORTS_GOAL relationship and differ only by this edge property.
    - incident_other_is_center_kind: True when the incident edge's OTHER end (the node
      before ``related`` on the path; the center itself at distance 1) shares a
      non-``Entity`` label with the center. Categorization requires it of a direct
      mapping, so a node reached through another kind's edge of the same type (a goal
      two hops from a habit through a principle's SUPPORTS_GOAL) is not bucketed as the
      center's own link.

    Args:
        node_uid: Starting node UID
        node_label: Starting node label (e.g., "Choice", "Goal", "Task"). ``None`` matches
            on ``uid`` alone — the intent-traversal path has only the domain, not the label.
        relationship_types: Literal relationship type names to traverse. Empty/``None``
            traverses EVERY edge type (the generic ``RELATIONSHIP``/``EXPLORATORY`` lens).
        depth: Maximum traversal depth (default 2)
        min_confidence: Minimum confidence filter (default 0.0)
        bidirectional: Include both incoming and outgoing (default False)
        limit: Optional cap on matched (center, related, path) rows BEFORE the ``collect``
            aggregation — genuinely bounds the materialized node set on dense graphs (the
            intent path passes 100, preserving the old filtered-branch ``LIMIT``; the
            bucketed reader passes ``None`` to keep its depth/registry-bounded behavior).

    Returns:
        Tuple of (cypher_query, parameters)
    """
    # Build relationship pattern. An empty type list means "any relationship type" —
    # the generic intent lens — so omit the `:TYPE|TYPE` filter entirely (a bare
    # `[r:*1..n]` is a Cypher syntax error).
    rel_types = relationship_types or []
    rel_segment = f"[r:{'|'.join(rel_types)}*1..{depth}]" if rel_types else f"[r*1..{depth}]"

    # Build direction pattern
    direction_pattern = "" if bidirectional else ">"

    # Match on the domain label when supplied; else on the universal :Entity
    # label. Either is an index seek on the uid.
    center_pattern = (
        f"(center:{node_label} {{uid: $uid}})" if node_label else "(center:Entity {uid: $uid})"
    )

    # Optional pre-aggregation row cap (genuinely bounds the result on dense graphs).
    limit_clause = ""
    if limit is not None:
        limit_clause = """
    WITH center, related, rels, confidences, path_length, path_nodes
    LIMIT $limit"""

    # The center row is kept even when no edge matches (``related IS NULL``) — the null is
    # excluded INSIDE the collect, not by a row-dropping WHERE — so an edge-less entity
    # yields one record with an empty ``domain_context`` rather than zero records. That
    # distinction matters: ``query_with_intent`` reads zero records as NOT-FOUND (node
    # absent), so a present-but-unconnected node must still produce a record. (A null row
    # exists ONLY when the OPTIONAL MATCH finds nothing, so it never coexists with real
    # rows.)
    far_node, far_node_params = build_far_node_clause("n", "center_owners")
    cypher = f"""
    MATCH {center_pattern}
    OPTIONAL MATCH (center_owner:User)-[:OWNS]->(center)
    WITH center, {build_owner_uids_expression("center", "collect(DISTINCT center_owner.uid)")} AS center_owners
    OPTIONAL MATCH path = (center)-{rel_segment}-{direction_pattern}(related)
    WHERE related.uid <> center.uid
      AND all(n IN nodes(path)[1..] WHERE {far_node})
      AND none(n IN nodes(path)[1..-1] WHERE n:User)
    WITH center, related, relationships(path) as rels,
         [rel in relationships(path) | coalesce(rel.confidence, 0.8)] as confidences,
         length(path) as path_length,
         nodes(path) as path_nodes
    WHERE related IS NULL OR all(c in confidences WHERE c >= $min_confidence){limit_clause}
    WITH center, collect(DISTINCT
        CASE WHEN related IS NULL THEN null ELSE {{
            uid: related.uid,
            title: coalesce(related.title, related.name, related.uid),
            labels: labels(related),
            properties: properties(related),
            distance: path_length,
            path_strength: reduce(product = 1.0, c in confidences | product * c),
            via_relationships: [
                rel in rels |
                CASE
                    WHEN startNode(rel) = path_nodes[0] THEN '->' + type(rel)
                    WHEN endNode(rel) = path_nodes[0] THEN '<-' + type(rel)
                    ELSE type(rel)
                END
            ],
            incident_rel_type: type(last(rels)),
            incident_into_related: endNode(last(rels)) = related,
            incident_rel_properties: properties(last(rels)),
            incident_other_is_center_kind: any(
                l IN labels(path_nodes[-2])
                WHERE l <> 'Entity' AND l IN labels(center)
            )
        }} END
    ) as ctx
    RETURN center.uid as center_uid,
           [x in ctx WHERE x IS NOT NULL] as domain_context
    """

    parameters: dict[str, Neo4jValue] = {
        "uid": node_uid,
        "min_confidence": min_confidence,
        **far_node_params,
    }
    if limit is not None:
        parameters["limit"] = limit

    return cypher, parameters


def build_prerequisite_chain(
    node_uid: str,
    semantic_types: list[SemanticRelationshipType],
    depth: int = 3,
    min_confidence: float = 0.7,
    min_strength: float = 0.0,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build pure Cypher query for prerequisite chain.

    Finds all prerequisites transitively up to specified depth.
    Essential for learning path construction and dependency analysis.

    Args:
        node_uid: Target node UID
        semantic_types: List of semantic relationship types for prerequisites
        depth: Maximum chain depth (default 3)
        min_confidence: Minimum relationship confidence threshold (default 0.7)
        min_strength: Minimum relationship strength threshold (default 0.0)

    Returns:
        Tuple of (cypher_query, parameters)
    """
    rel_pattern = _coarse_alternation(semantic_types)

    # The root check and the per-edge filter both narrow to the exact requested
    # predicates among each link's readings, not just the edge type.
    cypher = f"""
    MATCH (target:Entity {{uid: $uid}})
    MATCH path = (target)<-[rs:{rel_pattern}*1..{depth}]-(prereq)
    WHERE NOT EXISTS {{
          MATCH (prereq)<-[rp:{rel_pattern}]-()
          WHERE {build_holds_any_reading("rp", "semantic_type_values")}
      }}
      AND all(r IN rs WHERE
          coalesce(r.confidence, 1.0) >= $min_confidence
          AND coalesce(r.strength, 1.0) >= $min_strength
          AND {build_holds_any_reading("r", "semantic_type_values")}
      )
    WITH prereq, path, relationships(path) as chain
    RETURN
        prereq.uid as uid,
        prereq.title as title,
        length(path) as depth,
        [rel in chain | {{
            type: type(rel),
            confidence: coalesce(rel.confidence, 0.8),
            strength: coalesce(rel.strength, 1.0)
        }}] as relationship_chain
    ORDER BY depth ASC
    """

    parameters: dict[str, Neo4jValue] = {
        "uid": node_uid,
        "min_confidence": min_confidence,
        "min_strength": min_strength,
        "semantic_type_values": _semantic_values(semantic_types),
    }
    return cypher, parameters


def build_semantic_traversal(
    start_uid: str,
    end_uid: str,
    semantic_types: list[SemanticRelationshipType],
    max_depth: int = 5,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build pure Cypher query for semantic path finding.

    Finds shortest path using only specified semantic relationship types.
    Useful for learning path generation and knowledge gap analysis.

    Args:
        start_uid: Starting node UID
        end_uid: Ending node UID
        semantic_types: List of semantic relationship types to use
        max_depth: Maximum path depth (default 5)

    Returns:
        Tuple of (cypher_query, parameters)
    """
    rel_pattern = _coarse_alternation(semantic_types)

    cypher = f"""
    MATCH (start:Entity {{uid: $start_uid}})
    MATCH (end:Entity {{uid: $end_uid}})
    MATCH path = shortestPath(
        (start)-[r:{rel_pattern}*1..{max_depth}]-(end)
    )
    WHERE all(rel IN relationships(path) WHERE {build_holds_any_reading("rel", "semantic_type_values")})
    WITH path, relationships(path) as rels
    RETURN
        [n in nodes(path) | {{
            uid: n.uid,
            title: n.title
        }}] as path_nodes,
        [rel in rels | {{
            type: type(rel),
            confidence: coalesce(rel.confidence, 0.8),
            strength: coalesce(rel.strength, 1.0)
        }}] as path_relationships,
        length(path) as path_length
    """

    parameters: dict[str, Neo4jValue] = {
        "start_uid": start_uid,
        "end_uid": end_uid,
        "semantic_type_values": _semantic_values(semantic_types),
    }

    return cypher, parameters


def build_hierarchical_context(
    node_uid: str,
    parent_types: list[SemanticRelationshipType],
    child_types: list[SemanticRelationshipType],
    depth: int = 2,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build pure Cypher query for hierarchical context.

    Gets both parents and children using semantic relationship types.
    Essential for understanding position in knowledge hierarchy.

    Args:
        node_uid: Center node UID
        parent_types: List of semantic relationship types for parents
        child_types: List of semantic relationship types for children
        depth: Maximum traversal depth (default 2)

    Returns:
        Tuple of (cypher_query, parameters)
    """
    parent_pattern = _coarse_alternation(parent_types)
    child_pattern = _coarse_alternation(child_types)

    cypher = f"""
    MATCH (center:Entity {{uid: $uid}})

    // Get parents
    OPTIONAL MATCH parent_path = (center)-[pr:{parent_pattern}*1..{depth}]->(parent)
    WHERE all(rel IN relationships(parent_path) WHERE {build_holds_any_reading("rel", "parent_type_values")})
    WITH center, collect(DISTINCT {{
        uid: parent.uid,
        title: parent.title,
        depth: length(parent_path),
        direction: 'parent'
    }}) as parents

    // Get children
    OPTIONAL MATCH child_path = (center)<-[cr:{child_pattern}*1..{depth}]-(child)
    WHERE all(rel IN relationships(child_path) WHERE {build_holds_any_reading("rel", "child_type_values")})
    WITH center, parents, collect(DISTINCT {{
        uid: child.uid,
        title: child.title,
        depth: length(child_path),
        direction: 'child'
    }}) as children

    RETURN
        center.uid as center_uid,
        parents,
        children,
        size(parents) + size(children) as total_related
    """

    parameters: dict[str, Neo4jValue] = {
        "uid": node_uid,
        "parent_type_values": _semantic_values(parent_types),
        "child_type_values": _semantic_values(child_types),
    }
    return cypher, parameters


def build_cross_domain_bridges(
    domain_a: str,
    domain_b: str,
    semantic_types: list[SemanticRelationshipType],
    limit: int = 10,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build pure Cypher query for cross-domain knowledge bridges.

    Finds concepts that connect two domains via semantic relationships.
    Essential for interdisciplinary learning and knowledge transfer.

    Args:
        domain_a: First domain
        domain_b: Second domain
        semantic_types: List of semantic relationship types to traverse
        limit: Maximum number of bridges to return (default 10)

    Returns:
        Tuple of (cypher_query, parameters)
    """
    rel_pattern = _coarse_alternation(semantic_types)

    cypher = f"""
    MATCH (a {{domain: $domain_a}})
    MATCH (b {{domain: $domain_b}})
    MATCH path = shortestPath(
        (a)-[r:{rel_pattern}*1..5]-(b)
    )
    WHERE all(rel IN relationships(path) WHERE {build_holds_any_reading("rel", "semantic_type_values")})
    // Carry a, b through the projection — the RETURN reads them (they were
    // dropped by this WITH before, an unreachable-but-invalid pre-existing bug).
    WITH a, b, path, relationships(path) as rels, nodes(path) as nodes
    RETURN
        a.uid as source_uid,
        a.title as source_title,
        b.uid as target_uid,
        b.title as target_title,
        [n in nodes | {{uid: n.uid, title: n.title, domain: n.domain}}] as bridge_path,
        [rel in rels | type(rel)] as relationship_types,
        length(path) as bridge_length
    ORDER BY bridge_length ASC
    LIMIT $limit
    """

    parameters: dict[str, Neo4jValue] = {
        "domain_a": domain_a,
        "domain_b": domain_b,
        "limit": limit,
        "semantic_type_values": _semantic_values(semantic_types),
    }

    return cypher, parameters


def build_semantic_filter_query(
    label: NeoLabel,
    semantic_type: SemanticRelationshipType,
    min_confidence: float = 0.8,
    direction: str = "outgoing",
    limit: int = 50,
) -> tuple[str, dict[str, Neo4jValue]]:
    """
    Build pure Cypher query to find nodes with semantic relationships.

    Finds all nodes of a given label that have specific semantic relationships,
    filtered by confidence and direction.

    Args:
        label: Node label to search
        semantic_type: Semantic relationship type to filter by
        min_confidence: Minimum confidence score (default 0.8)
        direction: 'outgoing', 'incoming', or 'both' (default 'outgoing')
        limit: Max results (default 50)

    Returns:
        Tuple of (cypher_query, parameters)
    """
    validate_label(label)
    rel_name = semantic_type.to_neo4j_name()

    # Build direction pattern (the connected node is anonymous — RETURN only reads n/r)
    pattern = f"(n:{label}){direction_clause(direction, 'r', rel_name)}(other)"

    # Edge type + the precise predicate among the link's readings: the requested
    # predicate may share its RelationshipName with others.
    cypher = f"""
    MATCH {pattern}
    WHERE r.confidence >= $min_confidence
      AND {build_holds_reading("r", "semantic_type_value")}
    WITH n, r, count(*) as rel_count
    RETURN
        n.uid as uid,
        n.title as title,
        rel_count,
        avg(r.confidence) as avg_confidence,
        max(r.strength) as max_strength
    ORDER BY rel_count DESC, avg_confidence DESC
    LIMIT $limit
    """

    parameters: dict[str, Neo4jValue] = {
        "min_confidence": min_confidence,
        "limit": limit,
        "semantic_type_value": semantic_type.value,
    }

    return cypher, parameters
