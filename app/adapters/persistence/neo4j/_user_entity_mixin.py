"""
User Entity Mixin
=================

Generic user-entity relationship tracking for all UniversalNeo4jBackend instances.

Provides:
    get_user_entities: Get user's entities via relationship traversal
    list_by_user: Flat (unpaginated) user-entity list
    count_user_entities: Count user's entities
    rank_owned_by_similarity: Rank the owner's nodes by stored-vector similarity to one of them
    update_relationship_access: Increment access_count + last_accessed

This mixin reads and annotates the ownership edge; it writes none.
(User)-[:OWNS]-> is composed by the door that persists the owned node, alongside
the node itself (ADR-086 § 1; the rule is stated at RelationshipName.OWNS).

Requires on concrete class:
    driver, logger, label, entity_class, _inject_default_filters
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from adapters.persistence.neo4j.query.cypher import comparable_property
from core.models.protocols import DomainModelProtocol
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, UserUID
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import now_utc
from core.utils.validation_helpers import validate_field_name

if TYPE_CHECKING:
    import builtins
    from collections.abc import Sequence

    from neo4j import AsyncDriver, Record
    from structlog.typing import FilteringBoundLogger

    from core.models.enums.neo_labels import NeoLabel


class _UserEntityMixin[T: DomainModelProtocol]:
    """
    Generic user-entity relationship tracking for all entity backends.

    Provides the core user-entity relationship reads (plus access-metadata
    upkeep) that belong on every UniversalNeo4jBackend[T] instance,
    regardless of domain.

    Requires on concrete class:
        driver: AsyncDriver
        logger: FilteringBoundLogger
        label: NeoLabel
        entity_class: type[T]
        _inject_default_filters: method (from shell)
    """

    if TYPE_CHECKING:
        driver: AsyncDriver

        # Session-run chokepoint (Neo4jSessionRunner)
        async def _run_single(
            self, query: str, params: dict[str, Any] | None = None
        ) -> Record | None: ...

        async def _run_records(
            self, query: str, params: dict[str, Any] | None = None
        ) -> list[dict[str, Any]]: ...

        logger: FilteringBoundLogger
        label: NeoLabel
        entity_class: type[T]

        def _inject_default_filters(
            self,
            where_clauses: builtins.list[str],
            params: dict[str, Any],
            node_var: str = "n",
        ) -> None: ...

        async def get(self, uid: str) -> Result[T | None]: ...

        async def create(self, entity: T) -> Result[T]: ...

        async def update(self, uid: str, updates: dict[str, Any]) -> Result[T]: ...

        async def delete(self, uid: str, cascade: bool = False) -> Result[bool]: ...

    # ============================================================================
    # USER-ENTITY RELATIONSHIP TRACKING (October 16, 2025)
    # ============================================================================
    # Query methods for user-specific entity filtering and statistics across ALL
    # domains, traversing the universal (User)-[:OWNS]->(Entity) edge that the
    # create doors write (ADR-086).

    def _build_user_entity_filters(
        self,
        user_uid: UserUID,
        filters: dict[str, Any] | None,
        base_params: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """
        Build the WHERE clause + params shared by get_user_entities and
        count_user_entities: default filters (Ku-type discrimination) plus
        identifier-validated caller filters on the ``e`` node variable.
        """
        filter_clauses: builtins.list[str] = []
        params: dict[str, Any] = {"user_uid": user_uid, **(base_params or {})}

        # Inject default_filters for Ku-type discrimination
        self._inject_default_filters(filter_clauses, params, node_var="e")

        if filters:
            for key, value in filters.items():
                if not validate_field_name(key):
                    self.logger.warning(f"Skipping invalid filter key: {key!r}")
                    continue
                filter_clauses.append(f"e.{key} = ${key}")
                params[key] = value

        where_clause = f"WHERE {' AND '.join(filter_clauses)}" if filter_clauses else ""
        return where_clause, params

    @safe_backend_operation("get_user_entities")
    async def get_user_entities(
        self,
        user_uid: UserUID,
        relationship_type: RelationshipName | None = None,
        filters: dict[str, Any] | None = None,
        limit: int = 100,
        offset: int = 0,
        sort_by: str | None = None,
        sort_order: str = "desc",
    ) -> Result[tuple[builtins.list[T], int]]:
        """
        Get all entities for a user via relationship traversal.

        This is the PRIMARY method for user-specific entity queries.
        Replaces property-based filtering with graph relationship traversal.

        Args:
            user_uid: User UID,
            relationship_type: Optional relationship type filter.
                              If None, defaults to OWNS (the universal ownership edge, ADR-086)
            filters: Optional filters on entity properties (status, priority, etc.),
            limit: Max results,
            offset: Pagination offset,
            sort_by: Field to sort by (default: created_at),
            sort_order: "asc" or "desc" (default: desc)

        Returns:
            Result[tuple[list[T], int]]: Tuple of (entities, total_count) for pagination

        Example:
            # Get all user's tasks
            result = await tasks_backend.get_user_entities("user_5f2c8e1a9b3d7046")

            # Get only active tasks, sorted by due date
            result = await tasks_backend.get_user_entities(
                "user_5f2c8e1a9b3d7046",
                filters={"status": "active"},
                sort_by="due_date",
                sort_order="asc"
            )

            # Get user's high-priority goals
            result = await goals_backend.get_user_entities(
                "user_5f2c8e1a9b3d7046",
                filters={"priority": "high"}, limit=QueryLimit.PREVIEW
            )
        """
        # Default relationship type: OWNS (domain-first architecture). The
        # RelationshipName type is the injection-safety guarantee — no runtime
        # validation needed before interpolation.
        if relationship_type is None:
            relationship_type = RelationshipName.OWNS

        where_clause, params = self._build_user_entity_filters(
            user_uid, filters, base_params={"limit": limit, "offset": offset}
        )

        # Default sort field — validate to prevent injection
        if not sort_by or not validate_field_name(sort_by):
            if sort_by:
                self.logger.warning(
                    f"Invalid sort_by rejected, falling back to created_at: {sort_by!r}"
                )
            sort_by = "created_at"

        # Sort direction
        order_direction = "DESC" if sort_order.lower() == "desc" else "ASC"

        order_key = comparable_property("e", sort_by, self.entity_class)
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[:{relationship_type}]->(e:{self.label})
        {where_clause}
        RETURN e
        ORDER BY {order_key} {order_direction}
        SKIP $offset
        LIMIT $limit
        """

        async with self.driver.session() as session:
            result = await session.run(query, params)
            records = [record async for record in result]

        entities = [from_neo4j_node(record["e"], self.entity_class) for record in records]

        # Get total count for pagination
        count_result = await self.count_user_entities(user_uid, relationship_type, filters)
        if count_result.is_error:
            return Result.fail(count_result)

        total_count = count_result.value

        self.logger.debug(
            f"Found {len(entities)} entities for user {user_uid} (total: {total_count})"
        )
        return Result.ok((entities, total_count))

    async def list_by_user(self, user_uid: UserUID, limit: int = 100) -> Result[builtins.list[T]]:
        """
        List a user's entities as a flat list (not a paginated tuple).

        THE generic body behind the domain backends' list_by_user /
        get_user_{tasks,goals,...} wrappers. Callers read the list as the user's
        whole set, so a list that ``limit`` cut short is logged as a warning.
        """
        page_result = await self.get_user_entities(user_uid, limit=limit)
        if page_result.is_error:
            return Result.fail(page_result)
        entities, total_count = page_result.value
        if total_count > len(entities):
            self.logger.warning(
                "list_by_user returned %d of %d %s nodes for %s — the list is truncated",
                len(entities),
                total_count,
                self.label,
                user_uid,
            )
        return Result.ok(entities)

    @safe_backend_operation("count_user_entities")
    async def count_user_entities(
        self,
        user_uid: UserUID,
        relationship_type: RelationshipName | None = None,
        filters: dict[str, Any] | None = None,
    ) -> Result[int]:
        """
        Count entities for a user.

        Args:
            user_uid: User UID,
            relationship_type: Optional relationship type filter,
            filters: Optional filters on entity properties

        Returns:
            Result[int] count of entities

        Example:
            # Count all user's tasks
            count_result = await tasks_backend.count_user_entities("user_5f2c8e1a9b3d7046")

            # Count completed tasks
            count_result = await tasks_backend.count_user_entities(
                "user_5f2c8e1a9b3d7046",
                filters={"status": "completed"}
            )
        """
        # Default relationship type: OWNS (domain-first architecture). The
        # RelationshipName type is the injection-safety guarantee — no runtime
        # validation needed before interpolation.
        if relationship_type is None:
            relationship_type = RelationshipName.OWNS

        where_clause, params = self._build_user_entity_filters(user_uid, filters)

        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[:{relationship_type}]->(e:{self.label})
        {where_clause}
        RETURN count(e) as count
        """

        record = await self._run_single(query, params)

        count = record["count"] if record else 0
        return Result.ok(count)

    @safe_backend_operation("rank_owned_by_similarity")
    async def rank_owned_by_similarity(
        self,
        user_uid: UserUID,
        source_uid: str,
        limit: int,
        *,
        vector: Sequence[float] | None = None,
    ) -> Result[builtins.list[tuple[EntityUID, float]] | None]:
        """Rank the owner's other nodes of this label by similarity to one of them.

        One statement, an exhaustive scan of the owner's nodes with
        ``vector.similarity.cosine``: exact, and it needs no vector index (four of
        the six Activity labels have none). The Cypher manual gives this form for a
        small set ("exact rather than approximate and does not require an existing
        index"), and one user's nodes of one label are a small set. The source is
        matched through ``(:User)-[:OWNS]->``, so another user's node ranks nothing,
        and each candidate through the same edge.

        The function refuses a zero vector and two vectors of different lengths,
        failing the statement, so a candidate storing either is left out, and a
        source storing a zero vector counts as storing none. The query vector is
        ``$vector`` when given, otherwise the source's stored one; the answer names
        only uids and scores.

        Returns ``None`` when there is no query vector and at least one candidate.
        """
        filter_clauses: builtins.list[str] = []
        # boundary: Cypher parameters — two uids, a limit, a vector, the default filters' own
        params: dict[str, Any] = {
            "user_uid": user_uid,
            "source_uid": source_uid,
            "limit": limit,
            "vector": None if vector is None else [float(value) for value in vector],
        }
        self._inject_default_filters(filter_clauses, params, node_var="n")
        default_filters = "".join(f" AND {clause}" for clause in filter_clauses)
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[:OWNS]->(source:{self.label} {{uid: $source_uid}})
        WITH u, source,
             CASE WHEN $vector IS NOT NULL THEN $vector
                  WHEN any(x IN source.embedding WHERE x <> 0) THEN source.embedding
             END AS query_vector
        CALL (u, source, query_vector) {{
            MATCH (u)-[:OWNS]->(n:{self.label})
            WHERE n.uid <> source.uid AND n.embedding IS NOT NULL{default_filters}
              AND any(x IN n.embedding WHERE x <> 0)
              AND (query_vector IS NULL OR size(n.embedding) = size(query_vector))
            WITH n, CASE WHEN query_vector IS NULL THEN null
                         ELSE vector.similarity.cosine(n.embedding, query_vector) END AS score
            ORDER BY score DESC, n.uid ASC
            LIMIT $limit
            RETURN collect({{uid: n.uid, score: score}}) AS ranked
        }}
        RETURN query_vector IS NULL AS needs_vector, ranked
        """
        record = await self._run_single(query, params)
        if not record or not record["ranked"]:
            return Result.ok([])
        if record["needs_vector"]:
            return Result.ok(None)
        return Result.ok([(EntityUID(row["uid"]), float(row["score"])) for row in record["ranked"]])

    @safe_backend_operation("update_relationship_access")
    async def update_relationship_access(
        self,
        user_uid: UserUID,
        entity_uid: EntityUID,
        relationship_type: RelationshipName | None = None,
    ) -> Result[bool]:
        """
        Update relationship metadata when user accesses an entity.

        Increments access_count and updates last_accessed timestamp.
        Use this to track user engagement with entities.

        Args:
            user_uid: User UID,
            entity_uid: Entity UID,
            relationship_type: Optional relationship type

        Returns:
            Result[bool] indicating success

        Example:
            # Track when user views a task
            await backend.update_relationship_access(
                user_uid="user_5f2c8e1a9b3d7046",
                entity_uid="task_8b21d4e6a0f7c359"
            )
        """
        # Default relationship type: OWNS; the RelationshipName type is the
        # injection-safety guarantee (no runtime validation needed).
        if relationship_type is None:
            relationship_type = RelationshipName.OWNS

        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[r:{relationship_type}]->(e:{self.label} {{uid: $entity_uid}})
        SET r.access_count = coalesce(r.access_count, 0) + 1,
            r.last_accessed = $now
        RETURN r.access_count as count
        """

        record = await self._run_single(
            query,
            {
                "user_uid": user_uid,
                "entity_uid": entity_uid,
                "now": now_utc().isoformat(),
            },
        )

        if not record:
            return Result.fail(
                Errors.not_found(
                    "relationship",
                    f"User {user_uid} --[{relationship_type}]-> {self.label} {entity_uid}",
                )
            )

        self.logger.debug(
            f"Updated access for {user_uid} -> {entity_uid} (count: {record['count']})"
        )
        return Result.ok(True)
