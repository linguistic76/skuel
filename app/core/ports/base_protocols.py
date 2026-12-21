"""
Core Protocols for Type Safety
==============================

Protocol-based contracts for dependency injection and type conversion.
ISP-compliant architecture (refactored November 2025).

Protocol Hierarchy
------------------
BackendOperations[T] is THE full backend protocol, composed from 9 sub-protocols:

    BackendOperations[T]  ← UniversalNeo4jBackend implements this
        ├── CrudOperations[T]              (create, get, get_visible_to_user, get_many,
        │                                   update, update_with_status_guard, delete, list)
        ├── EntitySearchOperations[T]      (20 methods: find_by, count, find_by_date_range,
        │                                   get_user_entities + the search and temporal reads)
        ├── RelationshipCrudOperations     (15 methods: add/delete relationships, batch ops)
        ├── RelationshipMetadataOperations (3 methods: get/update edge properties)
        ├── RelationshipQueryOperations    (3 methods: count_related, get_related_uids, batch)
        ├── OrderedRelationshipOperations  (ordered/hierarchical traversal on edge properties)
        ├── BatchRelationshipOperations    (one query answers many entities)
        ├── GraphTraversalOperations       (6 methods: traverse, get_domain_context_raw, …)
        └── LowLevelOperations             (2 methods + driver: execute_query, health_check)

Usage
-----
    # Domain protocols inherit from BackendOperations
    class TasksOperations(BackendOperations["Task"], Protocol):
        async def create_task(self, data: Metadata) -> Result[EntityUID]: ...

    # For focused dependencies (ISP), use sub-protocols
    class SimpleReadService:
        def __init__(self, backend: CrudOperations[Task]) -> None:
            self.backend = backend  # Only needs CRUD

See Also
--------
    /docs/patterns/BACKEND_OPERATIONS_ISP.md - Full architecture documentation
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, runtime_checkable

from core.models.type_hints import EntityUID, Neo4jProperties, Neo4jValue, UserUID

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable, Sequence
    from datetime import date, datetime

    from structlog.typing import FilteringBoundLogger

    from core.infrastructure.relationships.semantic_relationships import SemanticTriple
    from core.models.enums import SearchVisibility
    from core.models.enums.neo_labels import NeoLabel
    from core.models.link_write_contracts import GuardedLinkOutcome, GuardedLinkWrite
    from core.models.protocols.domain_model_protocol import DomainModelProtocol
    from core.models.relationship_filters import RelationshipFilters
    from core.models.relationship_names import RelationshipName
    from core.models.type_hints import FilterParams
    from core.models.update_contracts import (
        GuardedRecompute,
        GuardedWritePlan,
        StatusGuardedOutcome,
        StatusWriteGuard,
    )
    from core.ports.query_types import (
        FacetedRecord,
        PrerequisiteChainRow,
        RelationshipRow,
        SemanticLinkRow,
        TraversalNodeRow,
    )
    from core.utils.result_simplified import Result as ResultType
    # Note: the ``Result`` Protocol in this module is for duck-typing Result-like
    # objects; ``ResultType`` is the actual Result[T] class used in annotations.
    # (Was "defined at line 866" — already 420 lines stale before this change;
    # naming the symbol instead of a line number is what stops it re-rotting.)


# ============================================================================
# Type Aliases for Protocol Signatures
# ============================================================================

# Direction for graph traversal operations
Direction = Literal["outgoing", "incoming", "both"]


class RelationshipMetadata(TypedDict, total=False):
    """
    Type-safe base for relationship edge properties.

    Provides type hints for ~80% of common relationship metadata fields.
    All fields are optional (total=False) since relationships have
    heterogeneous properties depending on type.

    Common patterns in SKUEL relationships:
    - Strength metrics: confidence, strength, *_strength, *_score
    - Timestamps: created_at, updated_at (ISO format strings)
    - Categorization: *_type fields (str)

    Usage:
        metadata: RelationshipMetadata = result.value
        confidence = metadata.get("confidence", 0.0)  # Type-safe access

    Note:
        Additional domain-specific properties (e.g., milestone_uid,
        funding_type) are still accessible via dict access but won't
        have IDE autocomplete. This is an intentional trade-off to
        avoid an explosion of domain-specific TypedDicts.
    """

    # Core confidence/strength metrics (most common)
    confidence: float
    strength: float

    # Timestamps (ISO 8601 format strings)
    created_at: str
    updated_at: str

    # Common domain-specific strength metrics
    alignment_score: float
    contribution_score: float
    enablement_strength: float
    grounding_strength: float
    guidance_strength: float
    influence_strength: float
    inspiration_strength: float
    reinforcement_strength: float
    support_strength: float

    # Common type categorizations
    contribution_type: str
    dependency_type: str
    support_type: str
    essentiality: str  # SUPPORTS_GOAL tier: essential / critical / supporting / optional


class HierarchyContext[T: "DomainModelProtocol"](TypedDict):
    """
    Typed result from ``get_hierarchy()`` — an entity's place among its kind.

    Always contains all three keys; each list holds the domain's models.

    Keys:
        ancestors: Root-to-parent path (excludes the entity itself), ordered by depth DESC.
        siblings: Other children of the same parent.
        children: Immediate children of the entity.
    """

    ancestors: list[T]
    siblings: list[T]
    children: list[T]


class GraphContextNode(TypedDict, total=False):
    """
    Typed representation of graph traversal result from get_domain_context_raw().

    Provides ~90% type safety for cross-domain graph queries while preserving
    flexibility via the raw_properties escape hatch.

    The tension: Cross-domain queries inherently return heterogeneous data.
    Full typing would require a union of all 15 domain models (unwieldy).
    This structural type captures the common graph traversal fields that
    ALL entities share, while raw_properties holds domain-specific data.

    Required fields (total=False but always present in practice):
        uid: Entity UID (e.g., "task_3f9a0c41d2e87b65", "goal_5d7e1a9c3b2f8064")
        labels: Neo4j node labels (e.g., ["Task", "Activity"])
        distance: Hops from source entity (1 = direct connection)
        path_strength: Confidence cascade (product of relationship confidences)
        via_relationships: Relationship path with direction markers

    Common optional fields:
        title: Entity title (most entities have this)
        entity_type: EntityType value if available

    Escape hatch:
        raw_properties: Domain-specific data not covered above

    Usage:
        result = await backend.get_domain_context_raw(...)
        for node in result.value:
            uid = node["uid"]  # Type-safe: str
            labels = node["labels"]  # Type-safe: list[str]
            # Domain-specific access still works but without autocomplete:
            domain_data = node.get("raw_properties", {})

    See Also:
        - core/models/graph/path_aware_types.py for domain-specific typed wrappers
        - UnifiedRelationshipService for cross-domain context usage pattern
    """

    # Required graph traversal fields (present in all results)
    uid: str
    labels: list[str]
    distance: int
    path_strength: float
    via_relationships: list[str]

    # Incident-edge attribution (the last hop, the edge incident to this node).
    # Categorization buckets a node by the relationship + orientation of THIS edge,
    # so attribution stays correct at any distance (not just direct connections).
    incident_rel_type: str
    incident_into_related: bool  # True: edge points INTO this node (node is the object)
    # Properties of the incident edge — lets categorization route a node to a
    # property-filtered mapping (e.g. SUPPORTS_GOAL {essentiality} habit tiers).
    incident_rel_properties: Neo4jProperties
    # True when the incident edge's other end is of the center's kind (shares a domain
    # label with it). False for a node reached through another kind's edge of the type.
    incident_other_is_center_kind: bool

    # Common optional fields (present in most entities)
    title: str
    entity_type: str  # EntityType.value when available

    # Escape hatch for domain-specific properties
    raw_properties: dict[str, Any]


# ============================================================================
# Attribute Protocols (USED: type checking in services)
# ============================================================================


@runtime_checkable
class HasTitle(Protocol):
    """Protocol for objects with a readable title.

    Read-only on purpose, unlike the mutable-attribute siblings above: a bare
    ``title: str`` is a *settable* member, which no frozen domain dataclass can
    satisfy — every `Entity` subtype would be rejected. Declare read-only unless
    a consumer genuinely assigns.
    """

    @property
    def title(self) -> str: ...


@runtime_checkable
class MetricsLike(Protocol):
    """Protocol for metrics objects with common attributes."""

    completion_percentage: float
    mastery_level: float
    practice_count: int
    time_spent_minutes: float
    quality_score: float


@runtime_checkable
class HasUpdated(Protocol):
    """Protocol for objects with updated field."""

    updated: datetime | str | None


@runtime_checkable
class HasUpdatedAt(Protocol):
    """Protocol for objects with updated_at timestamp."""

    updated_at: datetime | str | None


@runtime_checkable
class HasScore(Protocol):
    """Protocol for objects with score attribute."""

    score: float


@runtime_checkable
class HasRelevanceScore(Protocol):
    """Protocol for objects with relevance_score attribute."""

    relevance_score: float


@runtime_checkable
class IsMockEndpoint(Protocol):
    """Protocol for functions decorated with @mock_endpoint."""

    _is_mock_endpoint: bool


@runtime_checkable
class IsStubEndpoint(Protocol):
    """Protocol for functions decorated with @stub_endpoint."""

    _is_stub_endpoint: bool


@runtime_checkable
class HasLogger(Protocol):
    """Protocol for objects with a logger attribute."""

    logger: FilteringBoundLogger


@runtime_checkable
class HasCreatedAt(Protocol):
    """Protocol for objects with created_at timestamp."""

    created_at: datetime | str | None


@runtime_checkable
class HasStrategy(Protocol):
    """Protocol for objects with strategy attribute."""

    strategy: Any


@runtime_checkable
class HasSeverity(Protocol):
    """Protocol for objects with severity attribute."""

    severity: str


@runtime_checkable
class HasUsage(Protocol):
    """Protocol for objects with usage attribute."""

    usage: str


# ============================================================================
# Graph Relationship Query Operations Protocol (DRY consolidation)
# ============================================================================


@runtime_checkable
class GraphRelationshipOperations(Protocol):
    """
    Protocol for graph relationship query operations.

    Consolidates the get_related_uids() and count_related() methods that were
    duplicated across 6 domain protocols (Tasks, Events, Habits, Goals, Choices,
    Principles).

    These methods query graph edges without retrieving full entity data - useful
    for relationship counting, UID collection, and lightweight graph traversal.

    Domain protocols that need these operations should inherit from this protocol:
        class TasksOperations(BackendOperations["Task"], GraphRelationshipOperations, Protocol):
            ...

    Date Added: November 29, 2025 (DRY consolidation)
    """

    async def get_related_uids(
        self,
        uid: str,
        relationship_type: RelationshipName,
        direction: Direction = "outgoing",
        limit: int = 100,
        properties: Neo4jProperties | None = None,
        include_withheld: bool = False,
        target_label: NeoLabel | None = None,
    ) -> ResultType[builtins.list[str]]:
        """Get UIDs of related entities via specific relationship type.

        Args:
            uid: Entity UID
            relationship_type: Neo4j relationship type (e.g., RelationshipName.APPLIES_KNOWLEDGE)
            direction: "outgoing", "incoming", or "both"
            limit: Max results to return (default 100)
            properties: Optional dict of relationship properties to filter by
            include_withheld: Also return the related entities a reader may not be
                shown (another user's, or draft curriculum, across an edge from the
                caller's own activity). For arithmetic only: a caller that passes it
                names none of the withheld uids in what it returns.
            target_label: Return only related entities carrying this label (``None``
                returns every related entity)

        Returns:
            Result[list[str]] - List of related entity UIDs
        """
        ...

    async def count_related(
        self,
        uid: str,
        relationship_type: RelationshipName,
        direction: Direction = "outgoing",
        properties: Neo4jProperties | None = None,
        target_label: NeoLabel | None = None,
    ) -> ResultType[int]:
        """Count related entities via specific relationship type.

        Args:
            uid: Entity UID
            relationship_type: Neo4j relationship type (e.g., RelationshipName.APPLIES_KNOWLEDGE)
            direction: "outgoing", "incoming", or "both"
            properties: Optional dict of relationship properties to filter by

        Returns:
            Result[int] - Count of related entities
        """
        ...

    async def create_relationship(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        properties: Neo4jProperties | None = None,
    ) -> ResultType[bool]:
        """Attach a registry-validated edge between two entities, idempotently.

        Safe to retry: a repeat call updates the one edge of this type between
        this pair rather than adding a second, and merges ``properties`` into
        whatever the edge already carries — keys absent from this call survive,
        keys present win. Edge identity is (source, type, target) only, so
        properties never fork it.

        Both entities must ALREADY exist; this creates the edge, never the
        endpoints. Invalid pairs fail hard rather than silently no-op: the
        relationship type must be legal for the source's domain and the target's
        label must match the registry's spec for it.

        Args:
            from_uid: Source entity UID
            to_uid: Target entity UID
            relationship_type: Neo4j relationship type (validated against the registry)
            properties: Optional edge properties

        Returns:
            Result[bool] - True if created/updated
        """
        ...


# ============================================================================
# Composable Backend Protocols (ISP-compliant decomposition)
# ============================================================================
#
# BackendOperations was a "god protocol" with 25+ methods. These smaller
# protocols follow the Interface Segregation Principle (ISP):
#
# 1. CrudOperations[T] - Basic CRUD (create, get, update, delete, list)
# 2. EntitySearchOperations[T] - Entity search (find_by, count, the search and temporal reads)
# 3. RelationshipCrudOperations - Relationship CRUD (add, delete, batch)
# 4. RelationshipMetadataOperations - Edge properties (get/update metadata)
# 5. RelationshipQueryOperations - Relationship queries (count_related, get_related_uids)
# 6. GraphTraversalOperations - Graph traversal (traverse, get_domain_context_raw)
# 7. LowLevelOperations - Infrastructure (execute_query, health_check)
#
# BackendOperations composes all of these for backward compatibility.
# Services can depend on just the protocols they need for better testability.
# ============================================================================


@runtime_checkable
class CrudOperations[T: "DomainModelProtocol"](Protocol):
    """
    Core CRUD operations for domain entities.

    The fundamental operations every backend must support.
    This is the minimal protocol for entity persistence.

    Type Parameter:
        T: Domain model type (must implement DomainModelProtocol)
    """

    async def create(self, entity: T) -> ResultType[T]:
        """Create a new entity."""
        ...

    async def get(self, uid: str) -> ResultType[T | None]:
        """Get entity by UID."""
        ...

    async def entity_exists(self, uid: str) -> ResultType[bool]:
        """Whether an ``:Entity`` node carries this uid — any domain label, never a shadow."""
        ...

    async def get_visible_to_user(
        self,
        uid: str,
        user_uid: UserUID,
        visibility: SearchVisibility | None,
        ownership_property: str = "user_uid",
    ) -> ResultType[T | None]:
        """Fetch one entity by UID only when this user is in its audience.

        Not-found and not-visible are deliberately the SAME outcome
        (``Result.ok(None)``) — see OWNERSHIP_VERIFICATION.md. Pass the domain's
        own ``read_visibility`` declaration (``DomainConfig.get_read_visibility``,
        the search declaration unless declared apart — ADR-088 §5), never a
        literal chosen at the call site; a ``PUBLIC`` domain yields no predicate
        and this read is as open as ``get()``.

        Backend: ``_CrudMixin.get_visible_to_user`` — carried by every
        ``UniversalNeo4jBackend``.
        """
        ...

    async def get_many(self, uids: builtins.list[str]) -> ResultType[builtins.list[T | None]]:
        """Get multiple entities by UIDs in a single batched query."""
        ...

    async def update(self, uid: str, updates: Neo4jProperties) -> ResultType[T]:
        """Update an existing entity."""
        ...

    async def update_with_status_guard(
        self, uid: str, updates: Neo4jProperties, guard: StatusWriteGuard
    ) -> ResultType[StatusGuardedOutcome[T]]:
        """Update an entity with the guard evaluated at write time, under the node lock.

        The write-side peer of :meth:`update` and the one way a status-bearing write is
        done (ADR-087): the statement captures the node's prior status under its
        write-lock, applies the guard's prior-conditional patches, and returns that
        prior so the caller derives its transition verdicts exactly rather than from a
        read another writer may already have invalidated.

        Guarded out (prior in ``guard.refuse_if_prior_in``) is ``Result.ok`` with
        ``applied=False`` and an untouched node; not-found is the error.

        Backend: ``_CrudMixin.update_with_status_guard`` — carried by every
        ``UniversalNeo4jBackend``.
        """
        ...

    async def rewrite_under_lock[P: GuardedWritePlan](
        self, uid: str, plan: Callable[[T], P | None]
    ) -> ResultType[GuardedRecompute[T, P] | None]:
        """Rewrite an entity from the entity as it stands under its lock.

        For a field on the node whose new value is derived from its current one: lock,
        read, ``plan`` and the guarded write run in one transaction, so two rewrites of
        one entity (two items appended at once, an append racing a status change)
        serialize, and the write carries only the fields ``plan`` names.
        ``Result.ok(None)`` when ``plan`` declines to write; not-found is the error.

        Backend: ``_CrudMixin.rewrite_under_lock`` — carried by every
        ``UniversalNeo4jBackend``.
        """
        ...

    async def delete(self, uid: str, cascade: bool = False) -> ResultType[bool]:
        """Delete an entity."""
        ...

    async def list(
        self,
        limit: int = 100,
        offset: int = 0,
        filters: FilterParams | None = None,
        sort_by: str | None = None,
        sort_order: str = "asc",
    ) -> ResultType[tuple[builtins.list[T], int]]:
        """List entities with pagination and filtering."""
        ...


@runtime_checkable
class OwnedSimilarityOperations(Protocol):
    """The owner-scoped similarity ranking, on its own.

    The one backend read the Activity ``find_similar_*`` methods need
    (``BaseAIService._rank_similar_entities``). ``EntitySearchOperations`` extends
    it, so every domain backend satisfies it.
    """

    async def rank_owned_by_similarity(
        self,
        user_uid: UserUID,
        source_uid: str,
        limit: int,
        *,
        vector: Sequence[float] | None = None,
    ) -> ResultType[builtins.list[tuple[EntityUID, float]] | None]:
        """Rank the owner's other nodes of this backend's label by similarity to one of them.

        The query vector is ``vector`` when given, otherwise the vector stored on the
        node ``source_uid`` names. Every other node of the label that ``user_uid``
        owns and that stores a vector is scored against it, exactly (no index, so no
        approximation and no threshold), on the ``[0, 1]`` cosine scale the vector
        indexes answer on. The answer is the top ``limit`` as ``(uid, score)``, best
        first, ties in uid order. A node whose stored vector cannot be scored (all
        zeros, or another length than the query) is left out. No vector leaves the
        graph.

        ``None`` means the source stores no vector, none was given, and there is at
        least one node to rank: the caller embeds the source's text and asks again
        with ``vector``. An empty list means there is nothing to rank, whatever the
        source stores, or that ``user_uid`` does not own ``source_uid``.
        """
        ...


@runtime_checkable
class EntitySearchOperations[T: "DomainModelProtocol"](OwnedSimilarityOperations, Protocol):
    """
    Search and query operations for entities.

    Used by services that need to search/filter entities.
    """

    async def find_by(
        self, limit: int = 100, **filters: Neo4jValue
    ) -> ResultType[builtins.list[T]]:
        """Find entities matching dynamic filters.

        Filter values reach the driver as query parameters, so they are
        Neo4j scalars — ``Neo4jValue``, not ``FilterValue``: real call sites
        pass ``date``/``datetime`` (``due_date__gte=today_in(current_zone())``).
        A range on an instant field (a ``datetime`` on the model) compares
        instants on both sides; on any other field it compares as stored.
        """
        ...

    async def count(self, **filters: Neo4jValue) -> ResultType[int]:
        """Count entities matching filters."""
        ...

    async def find_by_date_range(
        self,
        start_date: date | str | None,
        end_date: date | str | None,
        date_field: str = "occurred_at",
        additional_filters: FilterParams | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> ResultType[builtins.list[T]]:
        """Find entities whose ``date_field`` falls on a day in [start_date, end_date], newest first.

        It takes days, where ``find_by(field__gte=...)`` takes a moment, and the
        days are the current zone's: an instant field (a ``datetime`` on the
        model) is on the day it falls on in that zone, a calendar field on its
        own date. The stored value is coerced before comparing, so this matches a
        field held as an ISO string, an ISO datetime string, or a native temporal
        alike. Prefer this for any window of days.

        Rows are ordered by the instant the field parses to, then ``uid``: one
        chronological sequence across storage shapes and UTC offsets (a value with
        no zone reads in the server's default zone), and a total order, so
        consecutive ``offset`` pages neither overlap nor skip. ``limit`` caps
        silently — a caller that needs the whole window walks the pages.
        """
        ...

    async def get_user_entities(
        self,
        user_uid: UserUID,
        relationship_type: RelationshipName | None = None,
        filters: FilterParams | None = None,
        limit: int = 100,
        offset: int = 0,
        sort_by: str | None = None,
        sort_order: str = "desc",
    ) -> ResultType[tuple[builtins.list[T], int]]:
        """
        Get all entities for a user via relationship traversal.

        Args:
            user_uid: User UID
            relationship_type: Optional relationship type filter
            filters: Optional filters on entity properties
            limit: Max results
            offset: Pagination offset
            sort_by: Field to sort by
            sort_order: 'asc' or 'desc'

        Returns:
            Result[tuple[list[T], int]]: Tuple of (entities, total_count)
        """
        ...

    # ========================================================================
    # Search Operations
    # Backend methods that build the query and run it; the service mixins call
    # these instead of importing query builders. The node reads answer models;
    # distinct_values_raw and faceted_search_raw answer rows.
    # ========================================================================

    async def text_search(
        self,
        query_text: str,
        search_fields: tuple[str, ...],
        *,
        limit: int = 50,
        order_by: str = "created_at",
        order_desc: bool = True,
        user_uid: UserUID | None = None,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[T]]:
        """Text search across specified fields."""
        ...

    async def relationship_traversal(
        self,
        source_uid: str,
        relationship_type: str,
        target_label: NeoLabel,
        direction: Direction = "outgoing",
        *,
        user_uid: UserUID | None = None,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[T]]:
        """Traverse a graph relationship and return the target nodes.

        Targets are scoped to the requesting user's audience via the domain's
        visibility declaration (ADR-085 G3).
        """
        ...

    async def graph_aware_search(
        self,
        query_text: str,
        source_uid: str,
        relationship_type: str,
        search_fields: tuple[str, ...],
        *,
        direction: Direction = "outgoing",
        limit: int = 50,
        order_by: str = "created_at",
        order_desc: bool = True,
        user_uid: UserUID | None = None,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[T]]:
        """Combined text search + relationship traversal in one query."""
        ...

    async def array_any_match(
        self,
        field: str,
        values: builtins.list[str],
        *,
        match_all: bool = False,
        limit: int = 50,
        order_by: str = "created_at",
        order_desc: bool = True,
        user_uid: UserUID | None = None,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[T]]:
        """Search array field for ANY/ALL of the given values."""
        ...

    async def array_contains(
        self,
        field: str,
        value: str,
        *,
        limit: int = 50,
        order_by: str = "created_at",
        order_desc: bool = True,
        user_uid: UserUID | None = None,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[T]]:
        """Search array field for a single value, scoped to the user's audience (ADR-085 G5)."""
        ...

    async def distinct_values_raw(
        self,
        field: str,
        user_uid: UserUID | None = None,
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Get distinct values (with occurrence counts) for a field, optionally user-scoped."""
        ...

    async def faceted_search_raw(
        self,
        user_uid: UserUID | None,
        *,
        search_fields: tuple[str, ...],
        search_order_by: str,
        graph_enrichment_patterns: tuple[tuple[str, ...], ...],
        property_filters: dict[str, Any],
        query_text: str | None = None,
        relationship_filters: RelationshipFilters | None = None,
        tags_contain: builtins.list[str] | None = None,
        tags_match_all: bool = False,
        order_by: str | None = None,
        order_desc: bool = True,
        limit: int = 50,
        offset: int = 0,
        visibility: SearchVisibility | None = None,
        ownership_property: str = "user_uid",
    ) -> ResultType[builtins.list[FacetedRecord[T]]]:
        """Graph-aware faceted search with ownership, filters, and enrichment.

        Ownership is expressed entirely by ``visibility`` — the adapter composes
        it through the same clause builder every other strategy uses, so the
        caller declares WHO may see the rows, never HOW that is matched.

        The Cypher for ``relationship_filters`` is authored below the boundary
        (ADR-044); callers pass only the active-flag intent. ``user_uid`` may
        be None for PUBLIC-visibility domains (anonymous browse); the service
        layer fails closed before reaching here for OWNER_ONLY domains.
        ``order_by``/``order_desc`` override the domain's ``search_order_by``
        DESC default (SearchSortOrder plumbing). Each row holds its node as the
        backend's model; a node its model refuses fails the search.
        """
        ...

    async def user_activity_range(
        self,
        user_uid: UserUID,
        date_field: str | builtins.list[str],
        start_date: date,
        end_date: date,
        exclude_statuses: builtins.list[str] | None = None,
    ) -> ResultType[builtins.list[T]]:
        """Query user entities within a date range.

        A list of date fields uses OR semantics: an entity matches when ANY
        of the fields falls inside the range.
        """
        ...

    async def upcoming(
        self,
        date_field: str,
        days_ahead: int = 7,
        *,
        exclude_statuses: builtins.list[str] | None = None,
        user_uid: UserUID | None = None,
        limit: int = 100,
        secondary_sort_field: str | None = None,
    ) -> ResultType[builtins.list[T]]:
        """Query entities upcoming within N days."""
        ...

    async def overdue(
        self,
        date_field: str,
        *,
        exclude_statuses: builtins.list[str] | None = None,
        user_uid: UserUID | None = None,
        limit: int = 100,
        secondary_sort_field: str | None = None,
    ) -> ResultType[builtins.list[T]]:
        """Query entities past their due date."""
        ...

    async def active(
        self,
        user_uid: UserUID,
        *,
        exclude_statuses: builtins.list[str] | None = None,
        limit: int = 100,
    ) -> ResultType[builtins.list[T]]:
        """Query user's active (non-terminal) entities."""
        ...

    async def prerequisite_traversal(
        self,
        uid: str,
        relationship_types: Sequence[RelationshipName],
        depth: int = 3,
        direction: Direction = "outgoing",
    ) -> ResultType[builtins.list[T]]:
        """Traverse prerequisite relationships and return typed domain models."""
        ...

    async def prerequisite_chain_with_distance(
        self,
        uid: str,
        relationship_types: Sequence[RelationshipName],
        depth: int = 3,
    ) -> ResultType[builtins.list[PrerequisiteChainRow]]:
        """Traverse the prerequisite chain, returning projected distance-annotated rows.

        Heterogeneous by design (Ku and PathStep), so rows are projected fields
        (uid/title/domain/entity_type/distance), not single-type domain models.
        A draft is withheld, and so is a prerequisite reached only through one.
        """
        ...

    async def hierarchy_query_raw(
        self,
        uid: str,
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Get hierarchical structure for an entity."""
        ...


@runtime_checkable
class RelationshipCrudOperations(Protocol):
    """
    CRUD operations for graph relationships (edges).

    Used by relationship services that create/delete edges.
    """

    async def add_relationship(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        properties: Neo4jProperties | None = None,
    ) -> ResultType[bool]:
        """
        Add a relationship between two entities.

        Args:
            from_uid: Source entity UID
            to_uid: Target entity UID
            relationship_type: Type of relationship (from RelationshipName enum)
            properties: Optional relationship properties (e.g., confidence, strength)

        Returns:
            Result[bool]: True if relationship was created/updated
        """
        ...

    async def merge_semantic_edge(self, triple: SemanticTriple) -> ResultType[SemanticLinkRow]:
        """Write one semantic reading onto the pair's link of the predicate's edge type.

        One link per pair and edge type: the predicate joins the link's readings once (the
        owner's link, when there is one, keeps its own properties; ``confidence`` is the
        latest write's). The pair is registry-validated as ``add_relationship`` validates it.
        Returns the link as the write left it.
        """
        ...

    async def get_relationships(
        self, uid: str, rel_type: RelationshipName | None = None, direction: Direction = "both"
    ) -> ResultType[builtins.list[RelationshipRow]]:
        """Get relationships for an entity — raw edge rows, not domain models."""
        ...

    async def has_relationship(
        self, from_uid: str, to_uid: str, relationship_type: RelationshipName
    ) -> ResultType[bool]:
        """Check if a relationship exists between two entities."""
        ...

    async def create_relationships_batch(
        self, relationships: builtins.list[tuple[str, str, str, Neo4jProperties | None]]
    ) -> ResultType[int]:
        """Create multiple relationships in a single transaction."""
        ...

    async def write_guarded_links(
        self,
        anchor_uid: str,
        writes: builtins.list[GuardedLinkWrite],
        *,
        anchor_owners: frozenset[str],
    ) -> ResultType[GuardedLinkOutcome]:
        """Write an anchor's links, each statement re-asserting the link-edge guard's rule.

        Every far end must still be an entity of an allowed kind, owned by one of the
        anchor's owners or by nobody and published, when the edge is merged — one that
        changed since its admission refuses the whole write, as does an anchor whose
        owners are no longer ``anchor_owners`` (the owners the admission read). The
        writes share one transaction: all land, or none does. The outcome names, per
        write, the links it created (``GuardedLinkOutcome.created``).
        Backend: ``_RelationshipCrudMixin.write_guarded_links``.
        """
        ...

    async def get_node_labels_batch(
        self, uids: builtins.list[str]
    ) -> ResultType[dict[str, builtins.list[str]]]:
        """Labels of many nodes in one query (uid -> labels); missing UIDs are absent.

        Create paths that turn request-supplied UIDs into edges use this to check the
        KIND of each endpoint, which the registry validator cannot do for them when the
        request supplies the edge's source.
        """
        ...

    async def get_owner_uids_batch(
        self, uids: builtins.list[str]
    ) -> ResultType[dict[str, builtins.list[str]]]:
        """Owners of each node, for many nodes in one query (uid -> owning user UIDs).

        Resolves all three spellings of ownership — ``user_uid`` (UserOwnedEntity),
        ``owner_uid`` (Group) and the ``OWNS`` edge. Only owned nodes appear:
        shared content (Ku, PathStep, LearningPath) has none of the three and is absent.
        Callers turning request-supplied UIDs into edges use this to refuse cross-user
        endpoints, asking whether the caller is AMONG the owners.
        """
        ...

    async def get_published_uids_batch(
        self, uids: builtins.list[str]
    ) -> ResultType[frozenset[str]]:
        """The uids that name a published node, for many uids in one query.

        Published is the one publication predicate: no ``publication_state``, or one
        not marked draft. A uid that names no node, or a draft, is absent. The
        link-edge guard refuses an unowned far end this read leaves out.
        """
        ...

    async def create_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str, str | None, str | None]]
    ) -> ResultType[int]:
        """Batch-write ``(created)-[:EXTRACTED_FROM]->(entry)`` provenance edges.

        ``links`` is ``(entity_uid, source_line_hash, vault_id, source_line)`` (ADR-070).
        The digest and 🆔 are written as given; ``source_line`` — the line verbatim, the
        base a later sync diffs the vault against — is written where the edge has none
        and kept where it has one (a present base advances only with its consumer).
        Backend: ``_RelationshipCrudMixin.create_extracted_from_links``.
        """
        ...

    async def advance_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str, str, str]]
    ) -> ResultType[int]:
        """Move ``(entity)-[:EXTRACTED_FROM {vault_id}]->(entry)`` edges' base and digest to the current line.

        ``links`` is ``(entity_uid, source_line_hash, vault_id, source_line)``. The
        reconciler consumed the diff between the base the edge held and this line —
        the write it implied landed, or there was nothing to write — so both are
        written as given; the seed-and-keep write never advances a present base, this
        one always does (ADR-070 Decision 3, R4 C1). Keyed on the 🆔 as read; an edge
        that is gone is not recreated.
        Backend: ``_RelationshipCrudMixin.advance_extracted_from_links``.
        """
        ...

    async def retire_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str]]
    ) -> ResultType[int]:
        """Retire ``(entity)-[:EXTRACTED_FROM {vault_id}]->(entry)`` edges whose vault line is gone.

        ``links`` is ``(entity_uid, vault_id)`` pairs as read off the edges; the 🆔 is part of
        the match, so a re-keyed edge is not retired on a stale read. The entity survives;
        a Task is stamped with the edge's 🆔 and base (``retired_vault_id``,
        ``retired_source_line``, ``vault_line_retired_at``) in the same statement — the
        grace record a 🆔 that reappears within one sync is found by.
        Backend: ``_RelationshipCrudMixin.retire_extracted_from_links``.
        """
        ...

    async def repoint_extracted_from_link(
        self, entity_uid: str, vault_id: str, from_entry_uid: str, to_entry_uid: str
    ) -> ResultType[bool]:
        """Move one 🆔 edge from ``from_entry`` to ``to_entry`` in a single statement.

        A vault line cut from one note and pasted into another keeps its task: the edge
        follows the line, carrying its digest, base and ``extracted_at`` unchanged — the
        base is what SKUEL last saw, and an edit made during the move must still diff
        against it. One statement, so no retry ever finds the task edge-less. Refused
        (False, nothing written) when the task is already tracked from ``to_entry``
        under another 🆔 — one provenance edge per (task, entry), never overwritten.
        Backend: ``_RelationshipCrudMixin.repoint_extracted_from_link``.
        """
        ...

    async def revive_extracted_from_link(
        self,
        user_uid: UserUID,
        entity_uid: str,
        vault_id: str,
        entry_uid: str,
        source_line_hash: str | None,
    ) -> ResultType[bool]:
        """Re-link a Task stamped ``retired_vault_id = vault_id`` to ``entry`` in a single statement.

        The 🆔 reappeared within the grace: the new edge carries the stamp's base as
        ``source_line`` and the given digest (the base's own, or none when the stamp
        held no base), and all three stamps are cleared. Keyed on the stamp as read;
        refused (False, stamp kept) when the task is already tracked from ``entry``.
        Backend: ``_RelationshipCrudMixin.revive_extracted_from_link``.
        """
        ...

    async def delete_relationship(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        *,
        from_label: NeoLabel | None = None,
        to_label: NeoLabel | None = None,
    ) -> ResultType[bool]:
        """Delete a single relationship between two entities.

        A label, when given, is the kind that end must be: an edge whose end is of
        another kind is kept.
        """
        ...

    async def delete_relationships_batch(
        self, relationships: builtins.list[tuple[str, str, str]]
    ) -> ResultType[int]:
        """Delete multiple relationships in a single transaction."""
        ...


@runtime_checkable
class RelationshipMetadataOperations(Protocol):
    """
    Operations for relationship edge properties/metadata.

    Used by services that need to read/update relationship properties
    (confidence scores, timestamps, etc.).
    """

    async def get_relationship_metadata(
        self, from_uid: str, to_uid: str, relationship_type: RelationshipName
    ) -> ResultType[RelationshipMetadata | None]:
        """Get properties stored on a relationship edge."""
        ...

    async def update_relationship_properties(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        properties: Neo4jProperties,
        *,
        from_label: NeoLabel | None = None,
        to_label: NeoLabel | None = None,
    ) -> ResultType[bool]:
        """Set properties on an existing edge, leaving its others; not found when no edge
        of the type joins the two (with ``from_label`` / ``to_label``, none from / to a
        node of that kind)."""
        ...

    async def get_relationships_batch(
        self, relationships: builtins.list[tuple[str, str, str]]
    ) -> ResultType[builtins.list[RelationshipMetadata]]:
        """Get metadata for multiple relationships in a single query."""
        ...


@runtime_checkable
class RelationshipQueryOperations(Protocol):
    """
    Query operations for graph relationships.

    Used by services that need to count or list related entities
    without loading full entity data.
    """

    async def count_related(
        self,
        uid: str,
        relationship_type: RelationshipName,
        direction: Direction = "outgoing",
        properties: Neo4jProperties | None = None,
        target_label: NeoLabel | None = None,
    ) -> ResultType[int]:
        """Count related entities via relationship pattern."""
        ...

    async def get_related_uids(
        self,
        uid: str,
        relationship_type: RelationshipName,
        direction: Direction = "outgoing",
        limit: int = 100,
        properties: Neo4jProperties | None = None,
        include_withheld: bool = False,
        target_label: NeoLabel | None = None,
    ) -> ResultType[builtins.list[str]]:
        """Get UIDs of related entities via graph edge traversal."""
        ...

    async def count_relationships_batch(
        self, requests: builtins.list[tuple[str, str, str | None]]
    ) -> ResultType[dict[tuple[str, str, str], int]]:
        """Count multiple relationship patterns in a single query."""
        ...


@runtime_checkable
class OrderedRelationshipOperations(Protocol):
    """
    Ordered and hierarchical relationship traversal on edge properties.

    The curriculum shape: edges carry a sequence property, so "the steps of this
    path" is an ORDER, not a set. Implemented by ``_RelationshipOrderedMixin``,
    which every ``UniversalNeo4jBackend`` inherits.

    Consumer: ``OrderedRelationshipsMixin`` on ``UnifiedRelationshipService``.

    See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
    """

    async def reorder_relationships(
        self,
        entity_label: NeoLabel,
        entity_uid: str,
        relationship_type: str,
        direction: Direction,
        target_uid_sequence: builtins.list[str],
        sequence_property: str = "sequence",
    ) -> ResultType[int]:
        """Rewrite the edge sequence property so the targets hold the given order."""
        ...

    async def create_relationship_with_properties(
        self,
        entity_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
        direction: Direction,
        edge_properties: dict[str, Any],
    ) -> ResultType[bool]:
        """Upsert one edge carrying the given properties (idempotent per endpoint pair)."""
        ...

    async def get_hierarchical_children_single(
        self,
        entity_label: NeoLabel,
        entity_uid: str,
        relationship_type: str,
        direction: Direction,
        target_label: NeoLabel,
        order_by_property: str | None = None,
        order_direction: str = "ASC",
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """One hop of hierarchy, children returned with their edge metadata."""
        ...

    async def get_hierarchical_children_two_level(
        self,
        entity_label: NeoLabel,
        entity_uid: str,
        rel_type1: str,
        dir1: Direction,
        target_label1: NeoLabel,
        rel_type2: str,
        dir2: Direction,
        target_label2: NeoLabel,
        order_by_property1: str | None = None,
        order_direction1: str = "ASC",
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Two hops of hierarchy in one round trip (the LP -> PS -> KU shape)."""
        ...

    async def get_hierarchical_children_deep(
        self,
        entity_label: NeoLabel,
        entity_uid: str,
        match_pattern: str,
        rel_type_params: dict[str, str],
        return_parts: builtins.list[str],
        order_expression: str | None = None,
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Three or more hops, the shape supplied by the caller rather than by arity."""
        ...


@runtime_checkable
class BatchRelationshipOperations(Protocol):
    """
    N+1 elimination: one query answers a relationship question for many entities.

    It takes a LIST of source UIDs and returns a mapping keyed by UID.
    Implemented by ``_RelationshipCrudMixin``, which every
    ``UniversalNeo4jBackend`` inherits.

    Consumer: ``BatchOperationsMixin`` on ``UnifiedRelationshipService``.
    """

    async def batch_get_related_uids(
        self,
        entity_uids: builtins.list[str],
        relationship_type: RelationshipName,
        direction: Direction,
        properties: Neo4jProperties | None = None,
        target_label: NeoLabel | None = None,
    ) -> ResultType[dict[str, builtins.list[str]]]:
        """Which entities each of this backend's entities reaches over this relationship.

        Maps uid -> related uids. ``properties`` keeps only the edges carrying those
        values; ``target_label`` only the far ends carrying that label.
        """
        ...

    async def batch_count_related(
        self,
        entity_uids: builtins.list[str],
        relationship_type: RelationshipName,
        direction: Direction,
        properties: Neo4jProperties | None = None,
        target_label: NeoLabel | None = None,
    ) -> ResultType[dict[str, int]]:
        """How many entities each of this backend's entities reaches over this relationship.

        Maps uid -> count (0 for none); every edge counts, as in ``count_related``.
        """
        ...


@runtime_checkable
class GraphTraversalOperations(Protocol):
    """
    Graph traversal operations for path finding and context queries.

    Used by intelligence services that need to traverse the graph
    to find related context across domains.
    """

    async def traverse(
        self, start_uid: str, rel_pattern: str, max_depth: int = 3
    ) -> ResultType[builtins.list[TraversalNodeRow]]:
        """Traverse the graph following a relationship pattern.

        Returns the flat set of nodes reached — ``uid``/``labels``/``depth`` — not paths.
        """
        ...

    async def get_domain_context_raw(
        self,
        entity_uid: EntityUID,
        entity_label: NeoLabel,
        relationship_types: builtins.list[str],
        depth: int = 2,
        min_confidence: float = 0.7,
        bidirectional: bool = False,
    ) -> ResultType[builtins.list[GraphContextNode]]:
        """Get raw graph context for cross-domain intelligence analysis.

        The rows are the entity's owner's nodes and shared content: no node of
        another user is returned, and no path runs through one.
        """
        ...

    async def find_uids_by_semantic_filter(
        self,
        pattern: str,
        target_uid: str,
        min_confidence: float,
        user_uid: str,
        semantic_type_values: builtins.list[str] | None = None,
    ) -> ResultType[builtins.list[str]]:
        """Find the user's entity UIDs matching a semantic relationship pattern."""
        ...

    async def get_citation_export(
        self,
        node_uid: str,
        node_label: NeoLabel,
        relationship_type: str,
        depth: int,
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Execute a citation/provenance export query."""
        ...


@runtime_checkable
class QueryExecutor(Protocol):
    """
    Port for executing raw Cypher queries against the graph database.

    Use this for services that need direct query access without a typed
    BackendOperations[T] entity backend. Any BackendOperations[T] also
    satisfies this protocol (via LowLevelOperations).

    Implementations:
    - Neo4jQueryExecutor (adapters/persistence/neo4j/) - standalone executor
    - UniversalNeo4jBackend[T] (via LowLevelOperations) - entity backend

    See: /docs/patterns/protocol_architecture.md
    """

    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Execute a Cypher query, returning records as dicts wrapped in Result."""
        ...


@runtime_checkable
class LowLevelOperations(QueryExecutor, Protocol):
    """
    Low-level infrastructure operations.

    Used by services that need direct database access or health monitoring.
    Use sparingly - prefer higher-level protocols.

    Inherits from QueryExecutor - any LowLevelOperations also satisfies QueryExecutor.
    """

    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> ResultType[builtins.list[dict[str, Any]]]:
        """Execute a low-level Cypher query."""
        ...

    async def health_check(self) -> ResultType[bool]:
        """Check backend health."""
        ...


# ============================================================================
# BackendOperations - THE Full Backend Protocol
# ============================================================================


@runtime_checkable
class BackendOperations[T: "DomainModelProtocol"](
    CrudOperations[T],
    EntitySearchOperations[T],
    RelationshipCrudOperations,
    RelationshipMetadataOperations,
    RelationshipQueryOperations,
    OrderedRelationshipOperations,
    BatchRelationshipOperations,
    GraphTraversalOperations,
    LowLevelOperations,
    Protocol,
):
    """
    Full backend operations protocol for SKUEL domain backends.

    This is THE protocol that UniversalNeo4jBackend implements.
    Domain protocols (TasksOperations, GoalsOperations, etc.) inherit from this.

    Composed from 9 focused sub-protocols (ISP-compliant):
    - CrudOperations[T]: create, get, get_visible_to_user, get_many, update, delete, list
    - EntitySearchOperations[T]: find_by, count, get_user_entities, the search and temporal reads
    - RelationshipCrudOperations: add/delete relationships, batch ops
    - RelationshipMetadataOperations: edge properties
    - RelationshipQueryOperations: count_related, get_related_uids
    - OrderedRelationshipOperations: ordered/hierarchical traversal on edge properties
    - BatchRelationshipOperations: one query answers many entities (N+1 elimination)
    - GraphTraversalOperations: traverse, get_domain_context_raw
    - LowLevelOperations: execute_query, health_check, driver

    Usage:
        # Domain protocols inherit from BackendOperations
        class TasksOperations(BackendOperations["Task"], Protocol):
            async def create_task(self, data: Metadata) -> Result[EntityUID]: ...

        # Services use domain protocols or BackendOperations directly
        class TasksService(BaseService[BackendOperations[Task], Task]):
            pass

        # For focused dependencies, use sub-protocols directly
        class SimpleReadService:
            def __init__(self, backend: CrudOperations[Task]) -> None:
                self.backend = backend  # Only needs CRUD

    Type Parameter:
        T: Domain model type (must implement DomainModelProtocol)
    """

    # All methods inherited from composed protocols
    pass


# ============================================================================
# Hierarchy Operations Protocol (sub-entity parent-child relationships)
# ============================================================================


@runtime_checkable
class HierarchyOperations[T: "DomainModelProtocol"](Protocol):
    """Protocol for backends that support sub-entity hierarchy operations.

    Provides generic parent-child hierarchy management (get children, get parent,
    get full hierarchy, create/remove bidirectional relationships, cycle detection).

    Implemented by ``_HierarchyMixin`` on domain backends. The reads answer the
    domain's models, built by the backend.

    See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
    """

    async def get_children(self, parent_uid: str, depth: int = 1) -> ResultType[builtins.list[T]]:
        """Get the child entities at the given traversal depth."""
        ...

    async def get_parent(self, child_uid: str) -> ResultType[T | None]:
        """Get the immediate parent entity, or None if root-level."""
        ...

    async def get_hierarchy(self, entity_uid: EntityUID) -> ResultType[HierarchyContext[T]]:
        """Get full hierarchy context: ancestors, siblings, children."""
        ...

    async def create_hierarchy_relationship(
        self,
        parent_uid: str,
        child_uid: str,
        forward_props: Neo4jProperties | None = None,
    ) -> ResultType[bool]:
        """Create bidirectional parent-child relationship with cycle detection."""
        ...

    async def remove_hierarchy_relationship(
        self, parent_uid: str, child_uid: str
    ) -> ResultType[bool]:
        """Remove bidirectional parent-child relationship."""
        ...

    async def would_create_cycle(self, parent_uid: str, child_uid: str) -> ResultType[bool]:
        """Check if adding parent→child would create a cycle."""
        ...

    async def get_descendant_uids(self, uid: str) -> ResultType[builtins.set[str]]:
        """Get all descendant UIDs reachable via the forward relationship."""
        ...


@runtime_checkable
class HierarchicalBackendOperations[T: "DomainModelProtocol"](
    BackendOperations[T], HierarchyOperations[T], Protocol
):
    """``BackendOperations`` plus sub-entity ``HierarchyOperations``.

    The type bound for the shared typed-hierarchy service reads (``HierarchyReadMixin``):
    ``get_entity_hierarchy`` needs both ``get`` (CRUD) and the hierarchy reads. The
    6 activity domain protocols (TasksOperations, GoalsOperations, …) already compose
    exactly ``BackendOperations`` + ``HierarchyOperations``, so they satisfy this
    structurally; plain ``BackendOperations`` lacks the hierarchy reads and cannot be
    the bound.
    """


# ============================================================================
# Duck-typing Protocols
#
# The generic capability-check tier that once lived here (SupportsPathfinding,
# SupportsSearch, SupportsCount, SupportsHealthCheck, SupportsInsights,
# SupportsRelatedSearch, SupportsSearchWithFilters) plus Repository,
# EventHandler and Service were deleted: zero imports, zero annotations and
# zero isinstance checks anywhere in the tree. (``EventHandler`` now names the
# callable alias in core/ports/infrastructure_protocols.py — real handlers are
# plain functions, never classes with a ``.handle()`` method, which is why the
# protocol had no implementers.) The capability-protocol idiom
# itself is alive and correct — it is served by the domain-specific tier in
# core/ports/search_protocols.py (SupportsGraphAwareSearch,
# SupportsGraphTraversalSearch, SupportsTagSearch), which SearchRouter really
# does isinstance against. The generic tier was superseded, not needed.
# ============================================================================


@runtime_checkable
class Result(Protocol):
    """Protocol for Result-like objects (duck-typing for Result[T])."""

    is_ok: bool
    is_error: bool
    value: Any
    error: Any


# ============================================================================
# Pydantic Field Constraint Protocols (USED: validators)
# ============================================================================


@runtime_checkable
class PydanticFieldInfo(Protocol):
    """Protocol for Pydantic v2 FieldInfo with metadata list."""

    description: str | None
    metadata: list[Any]  # List of constraint objects (annotated_types)


@runtime_checkable
class MinLenConstraint(Protocol):
    """Protocol for Pydantic MinLen constraint."""

    min_length: int


@runtime_checkable
class MaxLenConstraint(Protocol):
    """Protocol for Pydantic MaxLen constraint."""

    max_length: int


@runtime_checkable
class GeConstraint(Protocol):
    """Protocol for Pydantic Ge (greater than or equal) constraint."""

    ge: float


@runtime_checkable
class LeConstraint(Protocol):
    """Protocol for Pydantic Le (less than or equal) constraint."""

    le: float


@runtime_checkable
class GtConstraint(Protocol):
    """Protocol for Pydantic Gt (greater than) constraint."""

    gt: float


@runtime_checkable
class LtConstraint(Protocol):
    """Protocol for Pydantic Lt (less than) constraint."""

    lt: float


@runtime_checkable
class MaxItemsConstraint(Protocol):
    """Protocol for Pydantic MaxItems constraint (array/list size limit)."""

    max_items: int


# ============================================================================
# EXPLICIT EXPORTS - ISP-compliant protocols (streamlined Nov 2025)
# NOTE: Deepgram protocols moved to adapters/external/deepgram/
# NOTE: Conversion protocols + helpers live in core.utils.type_converters
# ============================================================================

__all__ = [
    # ========== COMPOSED BACKEND PROTOCOL (1 - backward compatible) ==========
    "BackendOperations",  # Composes all 10 above
    # ========== COMPOSABLE BACKEND PROTOCOLS (10 - ISP-compliant) ==========
    "BatchRelationshipOperations",  # N+1 elimination
    "CrudOperations",  # Basic CRUD
    # Type Aliases (3)
    "Direction",
    "EntitySearchOperations",  # Search/filter
    # Base Service Protocols (4)
    # Pydantic Field Constraint Protocols (7)
    "GeConstraint",
    "GraphContextNode",
    # Graph Relationship Operations Protocol (1)
    "GraphRelationshipOperations",
    # Hierarchy Operations (1 TypedDict + 1 Protocol)
    "HierarchyContext",
    "GraphTraversalOperations",  # Graph traversal
    "GtConstraint",
    # Timestamp Protocols (3)
    "HasCreatedAt",
    "HasLogger",
    # Priority/Sorting Protocols (3)
    "HasRelevanceScore",
    # Score/Metrics Protocols (6)
    "HasScore",
    # Query/Optimizer Protocols (3)
    "HasSeverity",
    "HasStrategy",
    # Entity Attribute Protocols - Core (6)
    "HasUpdated",
    "HasUpdatedAt",
    "HasUsage",
    # Mock/Stub Endpoint Protocols (2)
    "IsMockEndpoint",
    "IsStubEndpoint",
    "LeConstraint",
    "LowLevelOperations",  # Direct DB access
    "LtConstraint",
    "MaxLenConstraint",
    "MetricsLike",
    "MinLenConstraint",
    "OrderedRelationshipOperations",  # Ordered/hierarchical traversal
    "PydanticFieldInfo",
    "RelationshipCrudOperations",  # Edge CRUD
    "RelationshipMetadata",
    "RelationshipMetadataOperations",  # Edge properties
    "RelationshipQueryOperations",  # Relationship queries
    "Result",
    # Backend Capability Protocols (7 - kept used ones)
]
