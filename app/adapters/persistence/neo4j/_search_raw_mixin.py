"""
Search Raw Mixin
================

Search operations that build a query and run it as typed backend methods.
Service mixins call these instead of importing query builders directly. The
five node reads answer the backend's models, read by the mapper; the faceted
read answers each model in a typed row with its neighbours and facts; the
distinct-values read answers rows.

Provides:
    text_search: Text search across multiple fields
    relationship_traversal: Graph traversal to the related entities
    graph_aware_search: Combined text search + traversal
    array_any_match: Array field ANY/ALL matching
    array_contains: Array field contains single value
    distinct_values_raw: Distinct values for a field (rows)
    faceted_search_raw: Graph-aware faceted search (typed rows holding the models)

Requires on concrete class:
    driver, label, entity_class
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.enums import SearchVisibility
from core.models.protocols import DomainModelProtocol
from core.models.type_hints import UserUID
from core.ports.query_types import FacetedRecord, GraphNeighbour
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    import builtins

    from neo4j import AsyncDriver, Record

    from core.models.enums.neo_labels import NeoLabel
    from core.models.relationship_filters import RelationshipFilters
    from core.ports.base_protocols import Direction


class _SearchRawMixin[T: DomainModelProtocol]:
    """
    Typed search operations: the node reads answer models, the faceted read typed rows
    holding them, the distinct-values read rows.

    Requires on concrete class:
        driver: AsyncDriver
        label: NeoLabel
        entity_class: type[T]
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

        label: NeoLabel
        entity_class: type[T]

    @safe_backend_operation("text_search")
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
    ) -> Result[builtins.list[T]]:
        """
        Text search across specified fields.

        Builds and executes a text search Cypher query with OR semantics
        across multiple fields (case-insensitive CONTAINS).

        Args:
            query_text: Search string
            search_fields: Fields to search (e.g., ("title", "description"))
            limit: Maximum results
            order_by: Sort field
            order_desc: Sort descending
            user_uid: Requesting user for the visibility clause
            visibility: Domain search-visibility declaration
                (build_search_visibility_clause composes the WHERE fragment)
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        Returns:
            Result[list[T]]: The matching entities, read by the mapper
        """
        from adapters.persistence.neo4j.query import build_text_search_query

        cypher_query, params = build_text_search_query(
            self.entity_class,
            query_text,
            search_fields=search_fields,
            label=self.label,
            limit=limit,
            order_by=order_by,
            order_desc=order_desc,
            visibility=visibility,
            user_uid=user_uid,
            ownership_property=ownership_property,
        )

        data = await self._run_records(cypher_query, params)
        return Result.ok([from_neo4j_node(record["n"], self.entity_class) for record in data])

    @safe_backend_operation("relationship_traversal")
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
    ) -> Result[builtins.list[T]]:
        """
        Traverse a graph relationship and return the target entities.

        The targets are read as this backend's entity class: the caller names
        this backend's own label as ``target_label``.

        Args:
            source_uid: UID of the source entity
            relationship_type: Relationship type string
            target_label: Neo4j label of target nodes
            direction: Traversal direction
            user_uid: Requesting user for the visibility clause
            visibility: Domain search-visibility declaration
                (build_search_visibility_clause composes the WHERE fragment
                on the traversal targets — ADR-085 G3)
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        Returns:
            Result[list[T]]: The related entities, read by the mapper
        """
        from adapters.persistence.neo4j.query import build_relationship_traversal_query

        cypher_query, params = build_relationship_traversal_query(
            source_uid=source_uid,
            relationship_type=relationship_type,
            target_label=target_label,
            direction=direction,
            visibility=visibility,
            user_uid=user_uid,
            ownership_property=ownership_property,
        )

        data = await self._run_records(cypher_query, params)
        return Result.ok([from_neo4j_node(record["target"], self.entity_class) for record in data])

    @safe_backend_operation("graph_aware_search")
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
    ) -> Result[builtins.list[T]]:
        """
        Combined text search + relationship traversal in one query.

        Args:
            query_text: Search string
            source_uid: UID to traverse from
            relationship_type: Relationship type string
            search_fields: Fields to search
            direction: Traversal direction
            limit: Maximum results
            order_by: Sort field
            order_desc: Sort descending
            user_uid: Requesting user for the visibility clause
            visibility: Domain search-visibility declaration
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        Returns:
            Result[list[T]]: The matching entities, read by the mapper
        """
        from adapters.persistence.neo4j.query.cypher import build_graph_aware_search_query

        cypher_query, params = build_graph_aware_search_query(
            self.entity_class,
            query=query_text,
            source_uid=source_uid,
            relationship_type=relationship_type,
            search_fields=search_fields,
            label=self.label,
            direction=direction,
            limit=limit,
            order_by=order_by,
            order_desc=order_desc,
            visibility=visibility,
            user_uid=user_uid,
            ownership_property=ownership_property,
        )

        data = await self._run_records(cypher_query, params)
        return Result.ok([from_neo4j_node(record["target"], self.entity_class) for record in data])

    @safe_backend_operation("array_any_match")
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
    ) -> Result[builtins.list[T]]:
        """
        Search array field for ANY/ALL of the given values.

        Args:
            field: Array field name (e.g., "tags")
            values: Values to match
            match_all: Require ALL values (True) or ANY value (False)
            limit: Maximum results
            order_by: Sort field
            order_desc: Sort descending
            user_uid: Requesting user for the visibility clause
            visibility: Domain search-visibility declaration
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        Returns:
            Result[list[T]]: The matching entities, read by the mapper
        """
        from adapters.persistence.neo4j.query.cypher import build_array_any_match_query

        cypher_query, params = build_array_any_match_query(
            self.entity_class,
            label=self.label,
            field=field,
            values=values,
            match_all=match_all,
            limit=limit,
            order_by=order_by,
            order_desc=order_desc,
            visibility=visibility,
            user_uid=user_uid,
            ownership_property=ownership_property,
        )

        data = await self._run_records(cypher_query, params)
        return Result.ok([from_neo4j_node(record["n"], self.entity_class) for record in data])

    @safe_backend_operation("array_contains")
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
    ) -> Result[builtins.list[T]]:
        """
        Search array field for a single value (case-insensitive contains).

        Args:
            field: Array field name
            value: Value to search for
            limit: Maximum results
            order_by: Sort field
            order_desc: Sort descending
            user_uid: Requesting user for the visibility clause
            visibility: Domain search-visibility declaration (ADR-085 G5 —
                the shape its sibling array_any_match already has)
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        Returns:
            Result[list[T]]: The matching entities, read by the mapper
        """
        from adapters.persistence.neo4j.query.cypher import build_array_contains_query

        cypher_query, params = build_array_contains_query(
            self.entity_class,
            label=self.label,
            field=field,
            value=value,
            limit=limit,
            order_by=order_by,
            order_desc=order_desc,
            visibility=visibility,
            user_uid=user_uid,
            ownership_property=ownership_property,
        )

        data = await self._run_records(cypher_query, params)
        return Result.ok([from_neo4j_node(record["n"], self.entity_class) for record in data])

    @safe_backend_operation("distinct_values_raw")
    async def distinct_values_raw(
        self,
        field: str,
        user_uid: UserUID | None = None,
    ) -> Result[builtins.list[dict[str, Any]]]:
        """
        Get distinct values for a field, optionally scoped to a user.

        Args:
            field: Field to get distinct values for
            user_uid: Optional user scope (None = all users)

        Returns:
            Result[list[dict]]: Records with "value" and occurrence "count" keys
        """
        from adapters.persistence.neo4j.query.cypher import build_distinct_values_query

        cypher_query, params = build_distinct_values_query(
            label=self.label,
            field=field,
            user_uid=user_uid,
        )

        async with self.driver.session() as session:
            result = await session.run(cypher_query, params)
            return Result.ok(await result.data())

    def _faceted_row_facts(self, entity_alias: str) -> str | None:  # noqa: ARG002 — the hook a backend overrides
        """A map expression of facts about each row, read in the faceted statement.

        ``faceted_search_raw`` returns it as ``row_facts`` beside each entity. None —
        every backend but the one that overrides it — returns none.
        """
        return None

    def _faceted_text_match(self, entity_alias: str) -> str | None:  # noqa: ARG002 — the hook a backend overrides
        """One more boolean the query text may match, ORed with the search fields.

        It reads ``$query_text`` (lower-cased). None adds none.
        """
        return None

    @safe_backend_operation("faceted_search_raw")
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
    ) -> Result[builtins.list[FacetedRecord[T]]]:
        """
        Graph-aware faceted search combining ownership, filters, text,
        and graph enrichment in a single Cypher query.

        Args:
            user_uid: User identifier for ownership patterns; None is valid for
                PUBLIC-visibility domains (anonymous browse — the service layer
                fails closed before reaching here for OWNER_ONLY domains, and
                a null value fails closed again at the WHERE clause below)
            search_fields: Fields for text search
            search_order_by: Default sort field (from DomainConfig)
            graph_enrichment_patterns: Tuples of (rel_type, target_label, context_name[, direction])
            property_filters: Exact-match property filters
            query_text: Optional text search
            relationship_filters: Optional graph-aware relationship-filter intent;
                its Cypher WHERE-clause fragments are authored below the boundary
            tags_contain: Exact tag values for array-membership filtering
            tags_match_all: True = every tag must be present (ALL), False = any (ANY)
            order_by: Explicit sort field overriding search_order_by (SearchSortOrder)
            order_desc: Sort direction for the effective sort field
            limit: Maximum results
            offset: Rows to SKIP before the LIMIT window (pagination)
            visibility: The domain's scoping declaration. Every value composes
                its scope through ``build_search_visibility_clause`` — this
                path carries no ownership predicate of its own
            ownership_property: The domain's declared ownership property
                (DomainConfig.ownership_property) for the OWNER_ONLY clause

        The query text also matches ``_faceted_text_match`` when the backend names one,
        and each record carries ``row_facts`` when the backend reads any
        (``_faceted_row_facts``) — both in this same statement.

        Returns:
            Result[list[FacetedRecord]]: Each row's entity as the backend's model, its
            neighbours per pattern's context name (a neighbour the statement matched
            none for left out) and, for a backend that reads them, its ``row_facts``.
            A node its model refuses fails the search.
        """
        from adapters.persistence.neo4j.query.cypher import (
            build_relationship_filter_fragments,
            build_search_visibility_clause,
            comparable_property,
        )
        from adapters.persistence.neo4j.query.cypher._helpers import validate_identifier

        cypher_parts: builtins.list[str] = []
        params: dict[str, Any] = {"user_uid": user_uid}

        # 1. Base MATCH. No ownership pattern: EVERY visibility — OWNER_ONLY
        # included — scopes through the one WHERE-clause composition point
        # below. OWNER_ONLY used to anchor on (User)-[:OWNS]->(entity) here,
        # which made this the only strategy reading the edge instead of the
        # denormalized `user_uid` property, and the only one that could return
        # a different row set on a graph where the two disagreed.
        cypher_parts.append(f"MATCH (entity:{self.label})")

        # 2. WHERE clause: visibility scope first, then property filters.
        #
        # ⚠ ``has_user=True`` is deliberate and load-bearing — do NOT "fix" it
        # to ``user_uid is not None``. OWNER_ONLY with ``has_user=False``
        # returns NO predicate at all (see build_search_visibility_clause),
        # so a null ``user_uid`` would return every user's rows. Passing True
        # unconditionally emits ``entity.user_uid = $user_uid``, which on a
        # null parameter is a null predicate and drops every row — fail-closed.
        # Guarded by test_faceted_null_user_fails_closed.
        #
        # PUBLIC composes here too: it has no ownership predicate but still
        # carries the publication gate, and this is the FACETED path behind
        # /api/explore/search for Ku/PathStep. Skipping it listed
        # draft curriculum in the primary catalogue while search and the
        # listing withheld it (Codex #1006).
        where_clauses = ["1=1"]
        visibility_scope = build_search_visibility_clause(
            visibility, entity_alias="entity", has_user=True, ownership_property=ownership_property
        )
        if visibility_scope:
            scope_clause, scope_params = visibility_scope
            where_clauses.append(scope_clause)
            params.update(scope_params)
        for field, value in property_filters.items():
            param_name = f"filter_{field}"
            if isinstance(value, list):
                # List param: whole-value equality (unchanged semantics)
                where_clauses.append(f"entity.{field} = ${param_name}")
            else:
                # Scalar param: exact match on scalar properties, element
                # membership on array properties (e.g. the `nous` topic list
                # on Ku/PathStep). CASE guards the IN from type errors on
                # non-list properties.
                where_clauses.append(
                    f"(CASE WHEN entity.{field} IS :: LIST<ANY> "
                    f"THEN ${param_name} IN entity.{field} "
                    f"ELSE entity.{field} = ${param_name} END)"
                )
            params[param_name] = value

        # 3. Text search on search_fields
        if query_text:
            params["query_text"] = query_text.lower()
            text_conditions = [
                f"toLower(entity.{field}) CONTAINS $query_text" for field in search_fields
            ]
            text_match = self._faceted_text_match("entity")
            if text_match:
                text_conditions.append(text_match)
            if text_conditions:
                where_clauses.append(f"({' OR '.join(text_conditions)})")

        # 4. Tag facet — element membership with ANY/ALL semantics. Distinct
        # from property_filters, whose list branch is whole-array equality.
        # Entities with no tags property yield NULL predicates → filtered out.
        if tags_contain:
            op = "ALL" if tags_match_all else "ANY"
            where_clauses.append(f"{op}(t IN $tags_contain WHERE t IN entity.tags)")
            params["tags_contain"] = tags_contain

        # 5. Relationship filters from request (Cypher authored below the boundary)
        if relationship_filters is not None:
            where_clauses.extend(build_relationship_filter_fragments(relationship_filters))

        cypher_parts.append(f"WHERE {' AND '.join(where_clauses)}")

        # 6. Graph enrichment via OPTIONAL MATCHes
        enrichment_returns = []
        for pattern in graph_enrichment_patterns:
            if len(pattern) == 4:
                rel_type, target_label, context_name, direction = pattern
            else:
                rel_type, target_label, context_name = pattern[0], pattern[1], pattern[2]
                direction = "outgoing"

            if direction == "incoming":
                rel_pattern = f"({context_name}:{target_label})-[:{rel_type}]->(entity)"
            elif direction == "both":
                rel_pattern = f"(entity)-[:{rel_type}]-({context_name}:{target_label})"
            else:
                rel_pattern = f"(entity)-[:{rel_type}]->({context_name}:{target_label})"

            cypher_parts.append(f"OPTIONAL MATCH {rel_pattern}")
            enrichment_returns.append(
                f"collect(DISTINCT {{{context_name}_uid: {context_name}.uid, "
                f"{context_name}_title: {context_name}.title}}) as {context_name}_list"
            )

        # 7. RETURN clause
        return_fields = ["entity"]
        return_fields.extend(enrichment_returns)
        row_facts = self._faceted_row_facts("entity")
        if row_facts:
            return_fields.append(f"{row_facts} AS row_facts")
        cypher_parts.append(f"RETURN {', '.join(return_fields)}")

        # 8. Ordering + pagination window. The sort field is interpolated, so
        # both the explicit override and the config default pass the query
        # layer's identifier guard — never raw user input.
        sort_field = order_by or search_order_by
        validate_identifier(sort_field, context="sort field")
        direction = "DESC" if order_desc else "ASC"
        order_key = comparable_property("entity", sort_field, self.entity_class)
        cypher_parts.append(f"ORDER BY {order_key} {direction}")
        if offset > 0:
            cypher_parts.append(f"SKIP {int(offset)}")
        cypher_parts.append(f"LIMIT {int(limit)}")

        cypher_query = "\n".join(cypher_parts)

        async with self.driver.session() as session:
            result = await session.run(cypher_query, params)
            rows = await result.data()
        context_names = tuple(pattern[2] for pattern in graph_enrichment_patterns)
        return Result.ok(
            [
                FacetedRecord(
                    entity=from_neo4j_node(dict(row["entity"]), self.entity_class),
                    neighbours={name: _neighbours(row, name) for name in context_names},
                    row_facts=_row_facts(row.get("row_facts")),
                )
                for row in rows
            ]
        )


def _neighbours(
    row: dict[str, Any],  # boundary: one faceted row — a node map and collected lists
    context_name: str,
) -> tuple[GraphNeighbour, ...]:
    """The neighbours a faceted row collected under ``context_name``.

    An item with no uid is the OPTIONAL MATCH that found none, and is left out; a
    title that is not text is ``None``.
    """
    neighbours: list[GraphNeighbour] = []
    for item in row.get(f"{context_name}_list") or ():
        if item.get(f"{context_name}_uid") is None:
            continue
        title = item.get(f"{context_name}_title")
        neighbours.append(GraphNeighbour(title=title if isinstance(title, str) else None))
    return tuple(neighbours)


def _row_facts(
    facts: object,
) -> dict[str, str | None] | None:
    """The facts a backend read about a faceted row, each as text; ``None`` when it read none."""
    if not isinstance(facts, dict):
        return None
    return {str(key): None if value is None else str(value) for key, value in facts.items()}
