"""
Relationship CRUD Mixin
=======================

Graph-native relationship creation, deletion, validation, and private helpers.

Provides:
    _validate_relationship_pair: Shared registry-validation pipeline (single + batch)
    _build_direction_pattern: Build directional Cypher patterns
    _get_node_labels: Query node labels from database
    _edge_property_filter: An edge-property filter as Cypher predicates
    create_relationship: Create/update a graph relationship (with validation)
    delete_relationship: Delete a relationship
    delete_relationships_batch: Batch relationship deletion
    has_relationship: Check relationship existence
    count_related: Count related entities without loading them
    create_relationships_batch: Batch relationship creation (with validation)
    write_guarded_links: A link door's write, re-asserting the link-edge guard's rule
    batch_get_related_uids: Related UIDs for many anchors in one query

Requires on concrete class:
    driver, logger, label, entity_class, default_filters
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Required, TypedDict, cast

from adapters.persistence.neo4j._backend_helpers import direction_clause
from adapters.persistence.neo4j.endpoint_queries import (
    NODE_LABELS_BATCH_QUERY,
    OWNER_UIDS_BATCH_QUERY,
    PUBLISHED_UIDS_BATCH_PARAMS,
    PUBLISHED_UIDS_BATCH_QUERY,
    build_guarded_link_query,
    build_reverse_delete,
    build_uid_anchor,
    build_uid_ordered_lock,
)
from adapters.persistence.neo4j.query.cypher._helpers import validate_identifier
from adapters.persistence.neo4j.query.cypher.crud_queries import (
    build_link_far_node_clause,
    build_owner_uids_expression,
)
from core.models.enums.neo_labels import NeoLabel
from core.models.link_write_contracts import GuardedLinkOutcome
from core.models.protocols import DomainModelProtocol
from core.models.relationship_names import RelationshipName
from core.models.type_hints import FilterParams, Neo4jProperties, UserUID
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, ErrorSeverity, Result

if TYPE_CHECKING:
    import builtins

    from neo4j import AsyncDriver, AsyncManagedTransaction, Record
    from structlog.typing import FilteringBoundLogger

    from core.infrastructure.relationships.semantic_relationships import SemanticTriple
    from core.models.link_write_contracts import GuardedLinkWrite
    from core.ports.base_protocols import Direction
    from core.ports.query_types import SemanticLinkRow


class _LinkRefusedError(Exception):
    """A guarded link statement refused ``uid``: raised to roll its transaction back."""

    def __init__(self, uid: str) -> None:
        super().__init__(uid)
        self.uid = uid


def _write_order(indexed: tuple[int, GuardedLinkWrite]) -> tuple[str, bool]:
    """The order a transaction takes its writes in — by edge type, then direction."""
    write = indexed[1]
    return (write.relationship.value, write.anchor_is_source)


class _PairDiagnosis(TypedDict, total=False):
    """Failure diagnosis from _validate_relationship_pair — kind + per-kind context."""

    kind: Required[Literal["no_source_label", "invalid_type", "invalid_target"]]
    source_label: str
    valid_types: list[str]
    actual_target: str
    expected_targets: list[str]


class _RelationshipCrudMixin[T: DomainModelProtocol]:
    """
    Relationship CRUD methods — create, delete, validate, count, check, batch.

    Requires on concrete class:
        driver: AsyncDriver
        logger: FilteringBoundLogger
        label: NeoLabel
        entity_class: type[T]
        default_filters: FilterParams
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
        default_filters: FilterParams

    # ============================================================================
    # GRAPH-NATIVE RELATIONSHIP API (October 26, 2025)
    # ============================================================================
    # Generic relationship methods for pure graph operations.
    # These eliminate the need for denormalized UID lists in domain models.

    @staticmethod
    def _pick_domain_label(labels: builtins.list[str]) -> str | None:
        """
        Pick the domain-specific label from a multi-label node.

        SKUEL domain entities use multi-label CREATE — e.g. ``(n:Entity:Ku)`` —
        and ``labels(n)`` returns them in unspecified order. The relationship
        registry (``LABEL_CONFIGS``) is keyed by domain-specific labels only;
        the universal ``:Entity`` base label has no entry, so the validator
        skips ``"Entity"`` to find the label that actually keys the registry.
        """
        for label in labels:
            if label != NeoLabel.ENTITY.value:
                return label
        return labels[0] if labels else None

    def _validate_relationship_pair(
        self,
        rel_type: RelationshipName | str,
        source_labels: builtins.list[str],
        target_labels: builtins.list[str],
    ) -> _PairDiagnosis | None:
        """
        Registry-validate one (source, target, relationship-type) triple.

        THE shared pipeline behind create_relationship and
        create_relationships_batch — the source label read from the node's
        labels, relationship-type registry check, and target-label check. The
        label *fetch* stays with the callers (single vs batched query); this
        helper only consumes the fetched labels.

        Returns:
            None when the pair is valid, else a diagnosis dict with a
            ``"kind"`` key (``no_source_label`` | ``invalid_type`` |
            ``invalid_target``) plus the context each caller needs to build
            its own error surface.
        """
        from core.models.relationship_registry import (
            get_relationship_metadata,
            get_valid_relationships,
            validate_relationship,
        )

        # Step 1: the source label, from the node's own labels (never its uid)
        source_label = self._pick_domain_label(source_labels)
        if not source_label:
            return {"kind": "no_source_label"}

        # Step 3: Validate relationship type for source domain
        if not validate_relationship(source_label, rel_type):
            return {
                "kind": "invalid_type",
                "source_label": source_label,
                "valid_types": list(get_valid_relationships(source_label).keys()),
            }

        # Step 4: Validate target node label against the registry spec
        spec = get_relationship_metadata(source_label, rel_type)
        if (
            spec
            and spec.target_labels
            and not any(label in spec.target_labels for label in target_labels)
        ):
            return {
                "kind": "invalid_target",
                "source_label": source_label,
                "actual_target": self._pick_domain_label(target_labels) or "Unknown",
                "expected_targets": spec.target_labels,
            }

        return None

    @staticmethod
    def _pair_diagnosis_to_error(
        diagnosis: _PairDiagnosis,
        from_uid: str,
        relationship_type: RelationshipName,
        target_labels: builtins.list[str],
    ) -> ErrorContext:
        """Map a _validate_relationship_pair diagnosis to create_relationship's error surface."""
        if diagnosis["kind"] == "no_source_label":
            return Errors.validation(
                message=f"Unable to determine source label for UID: {from_uid}",
                field="from_uid",
                value=from_uid,
            )

        if diagnosis["kind"] == "invalid_type":
            source_label = diagnosis["source_label"]
            valid_types = diagnosis["valid_types"]
            return ErrorContext(
                category=ErrorCategory.VALIDATION,
                code="VALIDATION_FIELD_RELATIONSHIP_TYPE",
                message=(
                    f"Invalid relationship type '{relationship_type}' for {source_label}. "
                    f"Valid types: {valid_types}"
                ),
                severity=ErrorSeverity.LOW,
                details={
                    "field": "relationship_type",
                    "value": relationship_type,
                    "source_label": source_label,
                    "source_uid": from_uid,
                    "valid_relationship_types": valid_types,
                },
                user_message=f"Invalid relationship type '{relationship_type}'",
                source_location=ErrorContext.capture_current_location(),
            )

        # invalid_target
        return ErrorContext(
            category=ErrorCategory.VALIDATION,
            code="VALIDATION_FIELD_TARGET_LABEL",
            message=(
                f"Invalid target label for relationship: "
                f"{diagnosis['source_label']} --[{relationship_type}]-> "
                f"{diagnosis['actual_target']}. "
                f"Expected target labels: {diagnosis['expected_targets']}"
            ),
            severity=ErrorSeverity.LOW,
            details={
                "field": "target_label",
                "value": diagnosis["actual_target"],
                "source_label": diagnosis["source_label"],
                "target_labels": target_labels,
                "expected_target_labels": diagnosis["expected_targets"],
                "relationship_type": relationship_type,
            },
            user_message=f"Invalid target type for {relationship_type} relationship",
            source_location=ErrorContext.capture_current_location(),
        )

    @staticmethod
    def _link_far_node_scope(
        anchor_label: NeoLabel,
        relationship_type: str,
        anchor_var: str = "n",
        far_var: str = "related",
    ) -> tuple[str, str, dict[str, str]]:
        """The far-node scope a generic edge read composes under a link-edge anchor.

        Returns ``(owners_line, predicate, params)``: a ``WITH`` line that carries the
        anchor and its owner uids, the predicate that keeps a far node only when it is
        the anchor owner's own or published shared content, and the predicate's
        parameters. All three are empty when ``anchor_label`` is not a link-edge anchor
        or ``relationship_type`` joins two users by design
        (``build_link_far_node_clause``) — the read is then unchanged.
        """
        far_node = build_link_far_node_clause(
            anchor_label, far_var, "anchor_owners", relationship_type
        )
        if far_node is None:
            return "", "", {}
        owners_line = (
            f"WITH {anchor_var}, {build_owner_uids_expression(anchor_var)} AS anchor_owners"
        )
        return owners_line, far_node[0], far_node[1]

    @staticmethod
    def _edge_property_filter(
        properties: dict[str, Any] | None, rel_var: str = "r"
    ) -> tuple[builtins.list[str], dict[str, Any]]:
        """An edge-property filter as Cypher predicates and their parameters.

        Each key selects only the edges whose property equals its value
        (``r.essentiality = $prop_essentiality``). A key is interpolated into the
        statement, so it must be a plain identifier; ``ValueError`` otherwise.
        """
        predicates: builtins.list[str] = []
        params: dict[str, Any] = {}
        for key, value in (properties or {}).items():
            validate_identifier(key, "edge property")
            predicates.append(f"{rel_var}.{key} = $prop_{key}")
            params[f"prop_{key}"] = value
        return predicates, params

    def _build_direction_pattern(
        self,
        relationship_type: RelationshipName,
        direction: Direction,
        source_var: str = "n",
        target_var: str = "related",
        rel_var: str | None = None,
        target_label: NeoLabel | None = None,
    ) -> Result[str]:
        """
        Build Cypher pattern for directional relationship traversal.

        Consolidates repeated pattern building across:
        - get_related_entities() (with target label)
        - get_related_uids() (with relationship variable)
        - count_related() (with relationship variable)

        Args:
            relationship_type: The relationship type (RelationshipName enum)
            direction: Traversal direction ("outgoing", "incoming", or "both")
            source_var: Variable name for source node (default: "n")
            target_var: Variable name for target node (default: "related")
            rel_var: Optional relationship variable name (e.g., "r" for property access)
            target_label: Optional label constraint on target node

        Returns:
            Result[str] containing the Cypher pattern or validation error

        Examples:
            >>> backend._build_direction_pattern(RelationshipName.OWNS, "outgoing")
            Result.ok("(n)-[:OWNS]->(related)")

            >>> backend._build_direction_pattern(
            ...     RelationshipName.REQUIRES_PREREQUISITE, "incoming", rel_var="r"
            ... )
            Result.ok("(n)<-[r:REQUIRES_PREREQUISITE]-(related)")

            >>> backend._build_direction_pattern(
            ...     RelationshipName.OWNS, "outgoing", target_label="Task"
            ... )
            Result.ok("(n)-[:OWNS]->(related:Task)")
        """
        from core.utils.validation_helpers import validate_relationship_type

        # Defense-in-depth: the RelationshipName type already guarantees a valid,
        # injection-safe value; this runtime check is a belt-and-suspenders safety net.
        if not validate_relationship_type(relationship_type):
            return Result.fail(
                Errors.validation(
                    message=f"Invalid relationship type: {relationship_type}",
                    field="relationship_type",
                )
            )

        # Build target part: (related) or (related:Label)
        target_part = f"({target_var}:{target_label})" if target_label else f"({target_var})"

        try:
            arrow = direction_clause(direction, rel_var, str(relationship_type))
        except ValueError as e:
            return Result.fail(
                Errors.validation(message=str(e), field="direction", value=direction)
            )
        return Result.ok(f"({source_var}){arrow}{target_part}")

    @safe_backend_operation("get_node_labels")
    async def _get_node_labels(
        self, from_uid: str, to_uid: str
    ) -> Result[tuple[builtins.list[str], builtins.list[str]]]:
        """
        Query database for node labels (single efficient query).

        Gets labels for both source and target nodes in ONE transaction.
        Used for validation when UID pattern matching fails.

        Args:
            from_uid: Source node UID
            to_uid: Target node UID

        Returns:
            Result containing tuple of (source_labels, target_labels)
            Returns error if either node doesn't exist

        Example:
            >>> result = await backend._get_node_labels("task_3f9a0c41d2e87b65", "ku.python")
            >>> source_labels, target_labels = result.value
            >>> print(source_labels)  # ["Entity", "Task"]
            >>> print(target_labels)  # ["Entity", "Ku"]
        """
        # An endpoint may be a User or a Group, outside :Entity: each is bound by
        # build_uid_anchor, an index seek per label it can carry.
        query = f"""
        {build_uid_anchor("a", "$from_uid", self.label)}
        {build_uid_anchor("b", "$to_uid", self.label)}
        RETURN labels(a) as source_labels, labels(b) as target_labels
        """

        record = await self._run_single(query, {"from_uid": from_uid, "to_uid": to_uid})

        if not record:
            return Result.fail(
                Errors.not_found(
                    resource="Node",
                    identifier=f"{from_uid} or {to_uid}",
                )
            )

        source_labels = record.get("source_labels", [])
        target_labels = record.get("target_labels", [])

        return Result.ok((source_labels, target_labels))

    @safe_backend_operation("get_node_labels_batch")
    async def _get_node_labels_batch(
        self, uids: builtins.list[str]
    ) -> Result[dict[str, builtins.list[str]]]:
        """
        Query labels for many nodes in ONE query (batch sibling of _get_node_labels).

        Returns a uid -> labels map; UIDs with no matching node are simply
        absent from the map — callers decide whether that is an error.
        """
        records = await self._run_records(NODE_LABELS_BATCH_QUERY, {"uids": uids})

        return Result.ok({record["uid"]: record["labels"] for record in records})

    async def get_node_labels_batch(
        self, uids: builtins.list[str]
    ) -> Result[dict[str, builtins.list[str]]]:
        """Labels of many nodes in ONE query (uid -> labels); missing UIDs are absent.

        Public face of ``_get_node_labels_batch``, which the batch validator already
        uses internally. Exposed because a create path turning request UIDs into edges
        has to check the KIND of each endpoint itself: the registry validator keys its
        target-label rule off the SOURCE's domain config, so it cannot express "the UIDs
        in this particular request list must be Habits" when the request supplies the
        edge's source.
        """
        return await self._get_node_labels_batch(uids)

    @safe_backend_operation("get_owner_uids_batch")
    async def get_owner_uids_batch(
        self, uids: builtins.list[str]
    ) -> Result[dict[str, builtins.list[str]]]:
        """Owners of each node, for many nodes in ONE query (uid -> owning user UIDs).

        For callers that turn user-supplied UIDs into edges: the other end of an edge is
        request input, so a create path that trusts it will happily link one user's
        entity to another's.

        Ownership is spelled THREE ways in this graph, and reading only one of them is
        how a check like that leaks:

        - ``n.user_uid`` — ``UserOwnedEntity`` (the 6 activity domains, UserEntry, ...)
        - ``n.owner_uid`` — ``Group``, which is NOT a UserOwnedEntity; a group read
          through ``user_uid`` alone looks unowned
        - ``(:User)-[:OWNS]->(n)`` — the canonical edge, written for revised
          exercises, form submissions, feedback and groups

        Only nodes with at least one of the three appear in the map. Genuinely shared
        content — Ku, PathStep, LearningPath — has no ownership property and is reached
        by no OWNS edge, so it is simply absent, the same convention
        ``_get_node_labels_batch`` uses for missing nodes. That absence is meaningful,
        not a gap: it lets a caller express "must match if owned, allowed if shared"
        without hand-listing which entity types are user-owned — a list that would
        silently rot as types are added, which is exactly how the ``owner_uid`` family
        was missed the first time.

        A list rather than one value because ownership is asked as a MEMBERSHIP question:
        the caller must be among the owners, not equal to whichever spelling was read
        first.
        """
        records = await self._run_records(OWNER_UIDS_BATCH_QUERY, {"uids": uids})

        return Result.ok({record["uid"]: list(record["owners"]) for record in records})

    @safe_backend_operation("get_published_uids_batch")
    async def get_published_uids_batch(self, uids: builtins.list[str]) -> Result[frozenset[str]]:
        """The uids that name a published node, for many uids in ONE query.

        Published is ``build_publication_clause`` — no ``publication_state``, or one
        not marked draft — so every node outside curriculum counts as published. A
        uid that names no node, or names a draft, is absent: absence is the refusal,
        so a reader that answers nothing admits nothing. The link-edge guard asks it
        of the far ends nobody owns.
        """
        records = await self._run_records(
            PUBLISHED_UIDS_BATCH_QUERY, {**PUBLISHED_UIDS_BATCH_PARAMS, "uids": uids}
        )

        return Result.ok(frozenset(record["uid"] for record in records))

    @safe_backend_operation("create_relationship")
    async def create_relationship(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        properties: dict[str, Any] | None = None,
    ) -> Result[bool]:
        """
        Create or update a graph relationship between two entities.


        - Validates relationship type for source domain (hard failure)
        - Validates target node label matches registry spec (hard failure)
        - Reads both endpoints' labels from the database (never from the uid)
        - Ensures semantic correctness of graph relationships

        GRAPH-NATIVE: Creates pure Neo4j relationship edges, not node properties.
        This is the foundation for eliminating UID list fields from domain models.

        Uses MERGE to be idempotent - if relationship exists, updates properties.
        This prevents duplicate relationships and allows safe retry logic.

        Args:
            from_uid: Source entity UID (must exist in database)
            to_uid: Target entity UID (must exist in database)
            relationship_type: Neo4j relationship type (RelationshipName enum)
                              MUST match RelationshipRegistry for source domain
            properties: Optional relationship properties (metadata). Common properties:
                       - confidence: float (0.0-1.0) - relationship confidence score
                       - strength: float - relationship strength
                       - created_at: datetime - when relationship was created
                       - Any domain-specific metadata

        Returns:
            Result[bool]: Success with True if created/updated
            Result[Error]: Validation failure or database error

        Validation Errors:
            - Invalid relationship type for source domain
            - Invalid target node label (doesn't match registry spec)
            - Source or target node doesn't exist

        Examples:
            ```python
            backend = UniversalNeo4jBackend[Task](driver, "Task", Task)

            # Valid relationship - passes validation
            result = await backend.create_relationship(
                from_uid="task_3f9a0c41d2e87b65",
                to_uid="ku.python-basics",
                relationship_type=RelationshipName.APPLIES_KNOWLEDGE,
            )
            # ✅ Task -> Knowledge is valid per registry

            # Invalid relationship - fails validation
            result = await backend.create_relationship(
                from_uid="task_3f9a0c41d2e87b65",
                to_uid="habit_9c4e2b7a1d6f0835",
                relationship_type=RelationshipName.APPLIES_KNOWLEDGE,
            )
            # ❌ Error: APPLIES_KNOWLEDGE expects Knowledge target, not Habit
            ```

        Note:
            - Both entities must exist before creating relationship
            - MERGE makes this idempotent (safe to call multiple times)
            - RelationshipRegistry validation is AUTOMATIC (no manual checks needed)
            - For batch operations, use create_relationships_batch() for better performance
            - Relationship properties are optional but recommended for graph analytics
            - A type whose edge takes the place of another link between the same two
              nodes (``RelationshipName.replaces_reverse``) deletes that link in the
              statement that merges its own, after taking both nodes' write locks in
              uid order (``build_uid_ordered_lock``)

        See Also:
            - delete_relationship(): Remove relationships
            - has_relationship(): Check if relationship exists
            - get_relationship_metadata(): Retrieve relationship properties
            - RelationshipRegistry: Valid relationship types per domain
        """
        # ========================================================================
        # C: VALIDATION (Hard Failures)
        # ========================================================================

        # Step 2: Get node labels from database (existence check + validation input)
        labels_result = await self._get_node_labels(from_uid, to_uid)
        if labels_result.is_error:
            return Result.fail(labels_result)  # Nodes don't exist

        source_labels: builtins.list[str]
        target_labels: builtins.list[str]
        source_labels, target_labels = labels_result.value

        # Steps 1/3/4: shared registry-validation pipeline
        diagnosis = self._validate_relationship_pair(
            relationship_type, source_labels, target_labels
        )
        if diagnosis is not None:
            return Result.fail(
                self._pair_diagnosis_to_error(diagnosis, from_uid, relationship_type, target_labels)
            )

        # Note: Property validation and cardinality constraints were removed in January 2026
        # during the RelationshipRegistry migration. The new registry focuses on
        # essential validation (relationship type + target labels). Add cardinality
        # constraints to UnifiedRelationshipDefinition if needed in the future.

        # ========================================================================
        # RELATIONSHIP CREATION (All Validation Passed)
        # ========================================================================

        props = properties or {}

        # A link that takes another's place between the same two nodes deletes it in
        # this statement, under both nodes' locks taken in uid order.
        ordered_lock = reverse_delete = ""
        if RelationshipName(relationship_type).replaces_reverse() is not None:
            ordered_lock = build_uid_ordered_lock("[$from_uid, $to_uid]")
            reverse_delete = build_reverse_delete(RelationshipName(relationship_type), "a", "b")
        query = f"""
        {ordered_lock}
        {build_uid_anchor("a", "$from_uid", self.label)}
        {build_uid_anchor("b", "$to_uid", self.label)}
        MERGE (a)-[r:{relationship_type}]->(b)
        SET r += $properties
        {reverse_delete}
        RETURN r
        """

        async with self.driver.session() as session:
            result = await session.run(
                query, {"from_uid": from_uid, "to_uid": to_uid, "properties": props}
            )
            await result.single()

        self.logger.debug(f"Created relationship: {from_uid} --[{relationship_type}]-> {to_uid}")
        return Result.ok(True)

    @safe_backend_operation("merge_semantic_edge")
    async def merge_semantic_edge(self, triple: SemanticTriple) -> Result[SemanticLinkRow]:
        """Write one semantic reading onto the pair's link, through ``build_semantic_merge``.

        The pair is validated as ``create_relationship`` validates it — both endpoints read
        from the database, the edge type (``to_neo4j_name()``) checked against the registry
        for the source's domain and the target's label against the spec — and then the one
        semantic write runs: the pair's one link of that type, the predicate added to its
        readings. The registry is the whole check: the far end's owner and publication are
        not read here (a door that writes one admits the far end first).

        Returns:
            The link as the write left it, or not-found when an endpoint names nothing
        """
        from adapters.persistence.neo4j.query.cypher.semantic_queries import build_semantic_merge

        relationship_type = triple.predicate.to_neo4j_name()
        labels_result = await self._get_node_labels(triple.subject, triple.object)
        if labels_result.is_error:
            return Result.fail(labels_result)
        source_labels, target_labels = labels_result.value
        diagnosis = self._validate_relationship_pair(
            relationship_type, source_labels, target_labels
        )
        if diagnosis is not None:
            return Result.fail(
                self._pair_diagnosis_to_error(
                    diagnosis, triple.subject, relationship_type, target_labels
                )
            )

        query, params = build_semantic_merge(triple)
        records = await self._run_records(query, params)
        if not records:
            return Result.fail(
                Errors.not_found(
                    "Entity", triple.subject, reason="an endpoint was removed before the write"
                )
            )
        return Result.ok(cast("SemanticLinkRow", records[0]))

    @safe_backend_operation("create_extracted_from_links")
    async def create_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str, str | None, str | None]]
    ) -> Result[int]:
        """
        Batch-write DSL extraction provenance edges (ADR-069, ADR-070).

        Writes ``(created)-[:EXTRACTED_FROM {extracted_at, source_line_hash,
        vault_id, source_line}]->(entry)`` for each ``(entity_uid, line_hash,
        vault_id, source_line)``. ``vault_id`` is the obsidian-tasks 🆔 join
        key (ADR-070); None for @context() DSL lines. ``source_line`` is the
        line verbatim — the base a later sync diffs the vault's line against
        (Decision 3): it is written where the edge has none and KEPT where it
        has one (``coalesce``), because a base that advances before the diff
        is consumed marks every vault edit in between as already seen. The
        digest and 🆔 are written as given on every call. Dedicated writer
        rather than ``create_relationship``: the source label is whichever
        entity the DSL line produced (Task, Habit, Ku, ...), so routing through
        registry validation would force registering provenance into every
        domain config. MERGE keeps re-runs idempotent; ``extracted_at`` is set
        server-side as a native Cypher datetime.

        Args:
            entry_uid: Source UserEntry UID the entities were extracted from
            links: ``(entity_uid, source_line_hash, vault_id, source_line)``

        Returns:
            Result[int]: number of provenance edges now present for the pairs
        """
        if not links:
            return Result.ok(0)

        query = """
        MATCH (entry:UserEntry {uid: $entry_uid})
        UNWIND $links AS link
        MATCH (e:Entity {uid: link.uid})
        MERGE (e)-[r:EXTRACTED_FROM]->(entry)
        ON CREATE SET r.extracted_at = datetime()
        SET r.source_line_hash = link.line_hash,
            r.vault_id = link.vault_id,
            r.source_line = coalesce(r.source_line, link.source_line)
        RETURN count(r) AS link_count
        """
        params = {
            "entry_uid": entry_uid,
            "links": [
                {
                    "uid": uid,
                    "line_hash": line_hash,
                    "vault_id": vault_id,
                    "source_line": source_line,
                }
                for uid, line_hash, vault_id, source_line in links
            ],
        }

        record = await self._run_single(query, params)
        link_count = int(record["link_count"]) if record else 0

        if link_count < len(links):
            self.logger.warning(
                f"EXTRACTED_FROM provenance: wrote {link_count}/{len(links)} edges "
                f"for entry {entry_uid} (missing created nodes?)"
            )
        return Result.ok(link_count)

    @safe_backend_operation("advance_extracted_from_links")
    async def advance_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str, str, str]]
    ) -> Result[int]:
        """Move ``EXTRACTED_FROM`` edges' base and digest to the current line (ADR-070, R4).

        For each ``(entity_uid, source_line_hash, vault_id, source_line)``, the edge
        ``(entity)-[:EXTRACTED_FROM {vault_id}]->(entry)`` takes the given digest and
        ``source_line`` as written — the reconciler has consumed the diff between
        the base the edge held and this line (the write it implied landed, or
        there was nothing to write), so the next sync diffs against this one. The
        counterpart of ``create_extracted_from_links``' seed-and-keep: that write
        never advances a present base, this one always does. Keyed on the 🆔 as
        read, so an edge a concurrent writer re-keyed is left alone; MATCH, not
        MERGE — an edge that is gone is not recreated.

        Args:
            entry_uid: UserEntry UID (target of EXTRACTED_FROM)
            links: ``(entity_uid, source_line_hash, vault_id, source_line)``

        Returns:
            Result[int]: number of edges advanced
        """
        if not links:
            return Result.ok(0)

        query = """
        MATCH (entry:UserEntry {uid: $entry_uid})
        UNWIND $links AS link
        MATCH (e:Entity {uid: link.uid})-[r:EXTRACTED_FROM {vault_id: link.vault_id}]->(entry)
        SET r.source_line_hash = link.line_hash,
            r.source_line = link.source_line
        RETURN count(r) AS advanced_count
        """
        params = {
            "entry_uid": entry_uid,
            "links": [
                {
                    "uid": uid,
                    "line_hash": line_hash,
                    "vault_id": vault_id,
                    "source_line": source_line,
                }
                for uid, line_hash, vault_id, source_line in links
            ],
        }
        record = await self._run_single(query, params)
        advanced_count = int(record["advanced_count"]) if record else 0

        if advanced_count < len(links):
            self.logger.warning(
                f"EXTRACTED_FROM advance: moved {advanced_count}/{len(links)} bases "
                f"for entry {entry_uid} (edge re-keyed or already gone)"
            )
        return Result.ok(advanced_count)

    @safe_backend_operation("update_extracted_from_vault_id")
    async def update_extracted_from_vault_id(
        self, entry_uid: str, entity_uid: str, vault_id: str
    ) -> Result[bool]:
        """Set vault_id on an existing EXTRACTED_FROM edge (ADR-070 ID injection).

        Called by VaultReconciler after injecting a 🆔 token into a vault file
        for a task that was initially created without one.

        Args:
            entry_uid: UserEntry UID (target of EXTRACTED_FROM)
            entity_uid: Extracted entity UID (source of EXTRACTED_FROM)
            vault_id: The injected 🆔 ID (e.g. ``sk_abc123``)

        Returns:
            Result[bool]: whether an edge for the pair existed and was set
        """
        query = """
        MATCH (e:Entity {uid: $entity_uid})-[r:EXTRACTED_FROM]->(entry:UserEntry {uid: $entry_uid})
        SET r.vault_id = $vault_id
        RETURN count(r) AS updated
        """
        record = await self._run_single(
            query,
            {"entity_uid": entity_uid, "entry_uid": entry_uid, "vault_id": vault_id},
        )
        updated = int(record["updated"]) if record else 0
        if updated == 0:
            self.logger.warning(
                f"update_extracted_from_vault_id: no EXTRACTED_FROM edge {entity_uid} → {entry_uid}"
            )
        return Result.ok(updated > 0)

    @safe_backend_operation("retire_extracted_from_links")
    async def retire_extracted_from_links(
        self, entry_uid: str, links: builtins.list[tuple[str, str]]
    ) -> Result[int]:
        """Retire ``EXTRACTED_FROM`` edges whose vault line is gone (ADR-070, R4).

        Deletes ``(entity)-[:EXTRACTED_FROM {vault_id}]->(entry)`` for each
        ``(entity_uid, vault_id)`` pair. The 🆔 is part of the match, not just
        the entity: a pair names the edge as the caller READ it, so an edge
        re-keyed by a concurrent writer (a fresh injection, the cleanup
        script's repair) is left alone rather than retired on a stale
        observation. The entity survives; a Task is stamped in the same
        statement with everything the edge knew — ``retired_vault_id``,
        ``retired_source_line`` (the edge's base, read before the delete) and
        ``vault_line_retired_at`` (``datetime()``, the database clock the
        sweep's cutoff is read from) — the grace record a 🆔 that reappears
        in any note within one sync is found by. The stamp is on the task, not
        a tombstone on the edge, because an edge cannot outlive its note. Only
        Tasks are stamped: the checkbox door mints Tasks, and the lookup and
        sweep that read the record are Task-scoped.

        Args:
            entry_uid: UserEntry UID (target of EXTRACTED_FROM)
            links: ``(entity_uid, vault_id)`` pairs read off the edges

        Returns:
            Result[int]: number of edges retired
        """
        if not links:
            return Result.ok(0)

        query = """
        MATCH (entry:UserEntry {uid: $entry_uid})
        UNWIND $links AS link
        MATCH (e:Entity {uid: link.uid})-[r:EXTRACTED_FROM {vault_id: link.vault_id}]->(entry)
        WITH link, e, r, r.source_line AS base
        FOREACH (_ IN CASE WHEN e:Task THEN [1] ELSE [] END |
            SET e.retired_vault_id = link.vault_id,
                e.retired_source_line = base,
                e.vault_line_retired_at = datetime()
        )
        DELETE r
        RETURN count(r) AS retired_count
        """
        params = {
            "entry_uid": entry_uid,
            "links": [{"uid": uid, "vault_id": vault_id} for uid, vault_id in links],
        }
        record = await self._run_single(query, params)
        retired_count = int(record["retired_count"]) if record else 0

        if retired_count < len(links):
            self.logger.warning(
                f"EXTRACTED_FROM retirement: retired {retired_count}/{len(links)} edges "
                f"for entry {entry_uid} (edge re-keyed or already gone)"
            )
        return Result.ok(retired_count)

    @safe_backend_operation("repoint_extracted_from_link")
    async def repoint_extracted_from_link(
        self, entity_uid: str, vault_id: str, from_entry_uid: str, to_entry_uid: str
    ) -> Result[bool]:
        """Move one 🆔 edge from ``from_entry`` to ``to_entry`` in one statement (R4).

        A line cut from one note and pasted into another keeps its task: the
        old edge, keyed on ``(task, vault_id)`` as read, is deleted and the new
        one MERGEd onto ``to_entry`` carrying the old edge's digest, base and
        ``extracted_at`` UNCHANGED — the base is what SKUEL last saw, and a
        line edited or checked during the move must still diff against it.
        One transaction: two service calls would leave a window in which the
        task's only identity edge is gone and a retry mints a twin.

        A task already tracked from ``to_entry`` under another 🆔 (a second
        line of it there) keeps that edge: there is one provenance edge per
        (task, entry), and overwriting it would silently drop the first
        line's identity. The move is refused, the source edge left alone —
        the source note's re-ingest retires it, and the sweep sees a task
        still tracked.

        Returns:
            Result[bool]: whether an edge for ``(task, vault_id, from_entry)``
            existed and was moved
        """
        query = """
        MATCH (t:Task {uid: $entity_uid})
              -[old:EXTRACTED_FROM {vault_id: $vault_id}]->(:UserEntry {uid: $from_entry_uid})
        MATCH (to:UserEntry {uid: $to_entry_uid})
        WHERE NOT EXISTS { (t)-[:EXTRACTED_FROM]->(to) }
        WITH t, old, to,
             old.source_line_hash AS line_hash,
             old.source_line AS base,
             old.extracted_at AS extracted_at
        DELETE old
        MERGE (t)-[r:EXTRACTED_FROM]->(to)
        ON CREATE SET r.extracted_at = coalesce(extracted_at, datetime())
        SET r.vault_id = $vault_id,
            r.source_line_hash = line_hash,
            r.source_line = base
        RETURN count(r) AS repointed
        """
        record = await self._run_single(
            query,
            {
                "entity_uid": entity_uid,
                "vault_id": vault_id,
                "from_entry_uid": from_entry_uid,
                "to_entry_uid": to_entry_uid,
            },
        )
        repointed = int(record["repointed"]) if record else 0
        if repointed == 0:
            self.logger.info(
                f"repoint_extracted_from_link: EXTRACTED_FROM {{vault_id: {vault_id}}} "
                f"{entity_uid} → {from_entry_uid} not moved to {to_entry_uid} "
                "(re-keyed, already moved, or the task is already tracked there)"
            )
        return Result.ok(repointed > 0)

    @safe_backend_operation("revive_extracted_from_link")
    async def revive_extracted_from_link(
        self,
        user_uid: UserUID,
        entity_uid: str,
        vault_id: str,
        entry_uid: str,
        source_line_hash: str | None,
    ) -> Result[bool]:
        """Re-link a stamped Task to the entry its 🆔 reappeared in, in one statement (R4).

        The task is matched on its stamp as read (``retired_vault_id =
        vault_id``, owned by ``user_uid``) — a task re-stamped or cleared
        meanwhile is left alone. The new edge carries the stamp's base as
        ``source_line`` and the caller's digest (the base's own, or none when
        the stamp held no base — the identity guard then refreshes it), and
        the three stamps are cleared in the same statement. A task already
        tracked from ``entry`` under another 🆔 keeps that edge and its stamp
        (the sweep clears a still-tracked task's stamp): one provenance edge
        per (task, entry), never overwritten.

        Returns:
            Result[bool]: whether a task carrying the stamp existed and was re-linked
        """
        query = """
        MATCH (:User {uid: $user_uid})-[:OWNS]->(t:Task {uid: $entity_uid, retired_vault_id: $vault_id})
        MATCH (to:UserEntry {uid: $entry_uid})
        WHERE NOT EXISTS { (t)-[:EXTRACTED_FROM]->(to) }
        WITH t, to, t.retired_source_line AS base
        MERGE (t)-[r:EXTRACTED_FROM]->(to)
        ON CREATE SET r.extracted_at = datetime()
        SET r.vault_id = $vault_id,
            r.source_line = base,
            r.source_line_hash = $source_line_hash
        REMOVE t.retired_vault_id, t.retired_source_line, t.vault_line_retired_at
        RETURN count(r) AS revived
        """
        record = await self._run_single(
            query,
            {
                "user_uid": user_uid,
                "entity_uid": entity_uid,
                "vault_id": vault_id,
                "entry_uid": entry_uid,
                "source_line_hash": source_line_hash,
            },
        )
        revived = int(record["revived"]) if record else 0
        if revived == 0:
            self.logger.info(
                f"revive_extracted_from_link: Task {entity_uid} not re-linked to {entry_uid} "
                f"by 🆔 {vault_id} (stamp cleared or re-stamped, or already tracked there)"
            )
        return Result.ok(revived > 0)

    @safe_backend_operation("delete_relationship")
    async def delete_relationship(
        self,
        from_uid: str,
        to_uid: str,
        relationship_type: RelationshipName,
        *,
        from_label: NeoLabel | None = None,
        to_label: NeoLabel | None = None,
    ) -> Result[bool]:
        """
        Delete a graph relationship between two entities.

        Args:
            from_uid: Source entity UID
            to_uid: Target entity UID
            relationship_type: Neo4j relationship type
            from_label: The kind the source must be; an edge from another kind is kept
            to_label: The kind the target must be; an edge to another kind is kept

        Returns:
            Result[bool] indicating success (True even if relationship didn't exist)

        Example:
            await backend.delete_relationship(
                from_uid="task_3f9a0c41d2e87b65",
                to_uid="ku.python-basics",
                relationship_type=RelationshipName.APPLIES_KNOWLEDGE
            )
        """
        rel_type = relationship_type.value
        from_kind = f"WITH a WHERE a:{from_label.value}" if from_label else ""
        to_kind = f":{to_label.value}" if to_label else ""
        query = f"""
        {build_uid_anchor("a", "$from_uid", self.label)}
        {from_kind}
        MATCH (a)-[r:{rel_type}]->(b{to_kind} {{uid: $to_uid}})
        DELETE r
        RETURN count(r) as deleted_count
        """

        record = await self._run_single(query, {"from_uid": from_uid, "to_uid": to_uid})
        deleted_count = record["deleted_count"] if record else 0

        self.logger.debug(
            f"Deleted {deleted_count} relationship(s): {from_uid} --[{rel_type}]-> {to_uid}"
        )
        return Result.ok(True)

    @safe_backend_operation("delete_relationships_batch")
    async def delete_relationships_batch(
        self, relationships: builtins.list[tuple[str, str, str]]
    ) -> Result[int]:
        """
        Delete multiple relationships in a single transaction.

        Symmetric with create_relationships_batch() for efficient bulk deletion.
        Idempotent - no error if relationships don't exist.

        Args:
            relationships: List of (from_uid, to_uid, rel_type) tuples

        Returns:
            Result[int] with count of relationships deleted

        Example:
            relationships = [
                ("task_3f9a0c41d2e87b65", "ku.python", "APPLIES_KNOWLEDGE"),
                ("task_3f9a0c41d2e87b65", "ku.algorithms", "REQUIRES_KNOWLEDGE"),
            ]
            result = await backend.delete_relationships_batch(relationships)
            print(f"Deleted {result.value} relationships")
        """
        from adapters.persistence.neo4j.batch_cypher_builder import BatchCypherBuilder

        if not relationships:
            return Result.ok(0)

        # Use BatchCypherBuilder for query generation
        query_result = BatchCypherBuilder.build_relationship_delete_query(relationships)

        record = await self._run_single(query_result.query, query_result.params)
        deleted_count = record["deleted_count"] if record else 0

        self.logger.debug(
            f"Batch deleted {deleted_count} relationships ({len(relationships)} requested)"
        )
        return Result.ok(deleted_count)

    @safe_backend_operation("has_relationship")
    async def has_relationship(
        self, from_uid: str, to_uid: str, relationship_type: RelationshipName
    ) -> Result[bool]:
        """
        Check if a graph relationship exists between two entities.

        Efficient existence check - returns True/False without loading properties or entities.
        Much faster than get_relationship_metadata() when you only need to check existence.

        Args:
            from_uid: Source entity UID (must exist)
            to_uid: Target entity UID (must exist)
            relationship_type: Neo4j relationship type (exact match, case-sensitive)

        Returns:
            Result[bool]: Success with True if relationship exists, False if not,
                         or Failure if database error

        Example:
            ```python
            backend = UniversalNeo4jBackend[Task](driver, "Task", Task)

            # Check before creating to avoid duplicates
            exists = await backend.has_relationship(
                from_uid="task_3f9a0c41d2e87b65",
                to_uid="ku.python-basics",
                relationship_type=RelationshipName.APPLIES_KNOWLEDGE,
            )

            if not exists.value:
                await backend.create_relationship(
                    from_uid="task_3f9a0c41d2e87b65",
                    to_uid="ku.python-basics",
                    relationship_type=RelationshipName.APPLIES_KNOWLEDGE,
                )
            ```

        Performance:
            - O(1) lookup using relationship index
            - No property loading (very fast)
            - Use for existence checks before mutations

        Note:
            - Checks exact relationship type (case-sensitive)
            - Direction matters: (from)-[:TYPE]->(to) is different from (to)-[:TYPE]->(from)
            - For bidirectional check, call twice with swapped UIDs
            - Returns False if either entity doesn't exist

        See Also:
            - create_relationship(): Create new relationships
            - get_relationship_metadata(): Get relationship properties
            - count_related(): Count all relationships of a type
        """
        rel_type = relationship_type.value
        query = f"""
        {build_uid_anchor("a", "$from_uid", self.label)}
        MATCH (a)-[r:{rel_type}]->(b {{uid: $to_uid}})
        RETURN count(r) > 0 as exists
        """

        record = await self._run_single(query, {"from_uid": from_uid, "to_uid": to_uid})
        exists = record["exists"] if record else False

        return Result.ok(exists)

    @safe_backend_operation("count_related")
    async def count_related(
        self,
        uid: str,
        relationship_type: RelationshipName,
        direction: Direction = "outgoing",
        properties: dict[str, Any] | None = None,
        target_label: NeoLabel | None = None,
    ) -> Result[int]:
        """
        Count related entities without loading them.

        Efficient for checking relationship counts (e.g., "How many prerequisites?").
        Use this instead of `len(await get_related_uids())` for better performance.
        A count is arithmetic: it sees every edge, the far ends the far-node scope
        withholds from ``get_related_uids`` included.

        Args:
            uid: Entity UID
            relationship_type: Neo4j relationship type
            direction: "outgoing", "incoming", or "both"
            properties: Optional dict of relationship properties to filter by
            target_label: Count only far ends carrying this label (``None`` counts
                every far end)

        Returns:
            Result[int] with relationship count

        Examples:
            # Count how many knowledge units this task applies
            count_result = await backend.count_related(
                uid="task_3f9a0c41d2e87b65",
                relationship_type=RelationshipName.APPLIES_KNOWLEDGE,
                direction="outgoing"
            )

            # Count a goal's essential habits (incoming SUPPORTS_GOAL from Habits,
            # filtered by tier)
            essential_count = await backend.count_related(
                uid="goal_5d7e1a9c3b2f8064",
                relationship_type=RelationshipName.SUPPORTS_GOAL,
                direction="incoming",
                properties={"essentiality": "essential"},
                target_label=NeoLabel.HABIT,
            )
        """
        pattern_result = self._build_direction_pattern(
            relationship_type=relationship_type,
            direction=direction,
            rel_var="r",
            target_label=target_label,
        )
        if pattern_result.is_error:
            return Result.fail(pattern_result)
        pattern = pattern_result.value

        where_clauses, property_params = self._edge_property_filter(properties)
        params: dict[str, Any] = {"uid": uid, **property_params}
        where_clause = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        # build_uid_anchor binds the anchor by index seeks, one per label it can carry.
        query = f"""
        {build_uid_anchor("n", "$uid", self.label)}
        MATCH {pattern}
        {where_clause}
        RETURN count(related) as count
        """

        record = await self._run_single(query, params)
        count = record["count"] if record else 0

        return Result.ok(count)

    @safe_backend_operation("create_relationships_batch")
    async def create_relationships_batch(
        self, relationships: builtins.list[tuple[str, str, str, dict[str, Any] | None]]
    ) -> Result[int]:
        """
        Create multiple relationships in a single transaction.


        - Validates ALL relationships BEFORE creating ANY (transaction integrity)
        - Returns detailed errors for invalid relationships
        - Uses efficient batch validation with single DB query

        Efficient batch operation for creating many relationships at once.
        Uses UNWIND for optimal performance.

        Args:
            relationships: List of (from_uid, to_uid, rel_type, properties) tuples

        Returns:
            Result[int] with count of relationships created
            Result[Error] if ANY relationship fails validation (creates NONE)

        Validation:
            - All relationship types must be valid for their source domains
            - All target labels must match registry specs
            - Validates ALL before creating ANY (transaction integrity)

        Example:
            # Create multiple task -> knowledge relationships
            rels = [
                ("task_3f9a0c41d2e87b65", "ku.python-basics", "APPLIES_KNOWLEDGE", {"confidence": 0.9}),
                ("task_3f9a0c41d2e87b65", "ku.functions", "APPLIES_KNOWLEDGE", {"confidence": 0.8}),
                ("task_3f9a0c41d2e87b65", "ku.loops", "APPLIES_KNOWLEDGE", {"confidence": 0.7})
            ]
            result = await backend.create_relationships_batch(rels)
            print(f"Created {result.value} relationships") # All or nothing
        """
        if not relationships:
            return Result.ok(0)

        # ========================================================================
        # C: BATCH VALIDATION (Validate ALL before creating ANY)
        # ========================================================================

        validation_errors = []

        # Step 2 (batched): labels for every endpoint in ONE query
        all_uids = sorted(
            {uid for from_uid, to_uid, _rel, _props in relationships for uid in (from_uid, to_uid)}
        )
        labels_map_result = await self._get_node_labels_batch(all_uids)
        if labels_map_result.is_error:
            return Result.fail(labels_map_result)
        labels_map = labels_map_result.value

        for idx, (from_uid, to_uid, rel_type, _props) in enumerate(relationships):
            # Note: _props intentionally unused - property validation not yet implemented
            # Step 2: Look up node labels from the batched map
            source_labels = labels_map.get(from_uid)
            target_labels = labels_map.get(to_uid)
            if source_labels is None or target_labels is None:
                missing = [uid for uid in (from_uid, to_uid) if uid not in labels_map]
                validation_errors.append(
                    {
                        "index": idx,
                        "from_uid": from_uid,
                        "to_uid": to_uid,
                        "relationship_type": rel_type,
                        "error": "Nodes not found",
                        "details": f"Node(s) not found: {', '.join(missing)}",
                    }
                )
                continue

            # Steps 1/3/4: shared registry-validation pipeline
            diagnosis = self._validate_relationship_pair(rel_type, source_labels, target_labels)
            if diagnosis is None:
                continue

            entry: dict[str, Any] = {"index": idx, "from_uid": from_uid}
            if diagnosis["kind"] == "no_source_label":
                entry["error"] = "Unable to determine source label"
            elif diagnosis["kind"] == "invalid_type":
                entry.update(
                    {
                        "to_uid": to_uid,
                        "relationship_type": rel_type,
                        "error": (
                            f"Invalid relationship type '{rel_type}' "
                            f"for {diagnosis['source_label']}"
                        ),
                        "valid_types": diagnosis["valid_types"],
                    }
                )
            else:  # invalid_target
                entry.update(
                    {
                        "to_uid": to_uid,
                        "relationship_type": rel_type,
                        "error": (
                            f"Invalid target: {diagnosis['source_label']} "
                            f"--[{rel_type}]-> {diagnosis['actual_target']}"
                        ),
                        "expected_targets": diagnosis["expected_targets"],
                        "actual_target": diagnosis["actual_target"],
                    }
                )
            validation_errors.append(entry)

        # If ANY validation failed, return errors without creating relationships
        if validation_errors:
            from core.utils.result_simplified import ErrorCategory, ErrorContext, ErrorSeverity

            return Result.fail(
                ErrorContext(
                    category=ErrorCategory.VALIDATION,
                    code="VALIDATION_FIELD_RELATIONSHIPS",
                    message=f"Batch validation failed: {len(validation_errors)} invalid relationships",
                    severity=ErrorSeverity.LOW,
                    details={
                        "field": "relationships",
                        "total_relationships": len(relationships),
                        "validation_errors": validation_errors,
                        "error_count": len(validation_errors),
                    },
                    user_message="Invalid relationships in batch",
                    source_location=ErrorContext.capture_current_location(),
                )
            )

        # ========================================================================
        # BATCH CREATION (All validations passed)
        # ========================================================================
        # Uses BatchCypherBuilder for pure Cypher query generation
        from adapters.persistence.neo4j.batch_cypher_builder import BatchCypherBuilder

        # Generate queries grouped by relationship type
        queries = BatchCypherBuilder.build_relationship_create_queries(relationships)

        total_created = 0
        async with self.driver.session() as session:
            for query, rels_data in queries:
                result = await session.run(query, {"rels": rels_data})
                record = await result.single()
                total_created += record["created_count"] if record else 0

        self.logger.info(f"Created {total_created} relationships in batch")
        return Result.ok(total_created)

    @safe_backend_operation("write_guarded_links")
    async def write_guarded_links(
        self,
        anchor_uid: str,
        writes: builtins.list[GuardedLinkWrite],
        *,
        anchor_owners: frozenset[str],
    ) -> Result[GuardedLinkOutcome]:
        """Write an anchor's links, each statement re-asserting the link-edge guard's rule.

        One transaction for every write: a far end the statement refuses — deleted,
        re-owned, unpublished or of the wrong kind since it was admitted — rolls back
        the writes before it, so the anchor's links are all written or none is (the
        rule and the statement: ``build_guarded_link_query``). ``anchor_owners`` is who
        owned the anchor when the caller admitted the links: an anchor owned by anyone
        else at the write is refused as the anchor's own uid. The outcome names, per
        write, the edges it created.
        """
        # A stable lock order — writes by edge type, far ends sorted — so two writes over
        # overlapping far ends take their locks in the same order; a deadlock the order
        # cannot prevent is retried by the managed transaction (the work is idempotent).
        ordered = sorted(enumerate(writes), key=_write_order)

        async def write_all(
            tx: AsyncManagedTransaction,
        ) -> tuple[frozenset[str], tuple[frozenset[str], ...]]:
            written_owners: frozenset[str] = frozenset()
            created: list[frozenset[str]] = [frozenset()] * len(writes)
            for index, write in ordered:
                far_uids = sorted(set(write.far_uids))
                query = build_guarded_link_query(
                    write.relationship,
                    anchor_is_source=write.anchor_is_source,
                    replace=write.replace,
                    replace_label=write.replace_label,
                )
                result = await tx.run(
                    query,
                    {
                        **PUBLISHED_UIDS_BATCH_PARAMS,
                        "anchor_uid": anchor_uid,
                        "expected_owners": sorted(anchor_owners),
                        "far_uids": far_uids,
                        "far_labels": sorted(write.far_labels),
                        "properties": dict(write.properties or {}),
                    },
                )
                record = await result.single()
                if record is None:
                    raise _LinkRefusedError(anchor_uid)
                admitted = set(record["admitted"])
                refused = next((uid for uid in far_uids if uid not in admitted), None)
                if refused is not None:
                    raise _LinkRefusedError(refused)
                written_owners = frozenset(record["anchor_owners"])
                created[index] = frozenset(record["created"])
            return written_owners, tuple(created)

        try:
            async with self.driver.session() as session:
                owners, created = await session.execute_write(write_all)
        except _LinkRefusedError as refusal:
            # Raised inside the unit of work, so the managed transaction rolled back.
            return Result.ok(GuardedLinkOutcome(refusal.uid, frozenset(), ()))
        return Result.ok(GuardedLinkOutcome(None, owners, created))

    # ============================================================================
    # CONFIG-DRIVEN BATCH RELATIONSHIP QUERIES
    # ============================================================================
    # Used by UnifiedRelationshipService's BatchOperationsMixin.

    @safe_backend_operation("batch_get_related_uids")
    async def batch_get_related_uids(
        self,
        entity_uids: builtins.list[str],
        relationship_type: RelationshipName,
        direction: Direction,
        properties: dict[str, Any] | None = None,
        target_label: NeoLabel | None = None,
    ) -> Result[dict[str, builtins.list[str]]]:
        """
        Get related entity UIDs for multiple entities in a single query.

        The anchors are this backend's own nodes. Under a link-edge anchor label a
        related entity is the anchor owner's own or published shared content
        (``_link_far_node_scope``), as in ``get_related_uids``.

        Args:
            entity_uids: UIDs of this backend's entities to query
            relationship_type: The relationship type
            direction: "outgoing", "incoming", or "both"
            properties: Optional dict of relationship properties to filter by
            target_label: Return only far ends carrying this label (``None``
                returns every far end)

        Returns:
            Result[dict[str, list[str]]] mapping entity_uid -> list of related UIDs
        """
        if not entity_uids:
            return Result.ok({})

        pattern_result = self._build_direction_pattern(
            relationship_type=relationship_type,
            direction=direction,
            source_var="e",
            rel_var="r",
            target_label=target_label,
        )
        if pattern_result.is_error:
            return Result.fail(pattern_result)

        where_clauses, params = self._edge_property_filter(properties)
        owners_line, far_node, far_node_params = self._link_far_node_scope(
            self.label, relationship_type, "e"
        )
        if owners_line:
            owners_line += ", entity_uid"
        if far_node:
            where_clauses.append(far_node)
            params.update(far_node_params)
        where_clause = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        query = f"""
        UNWIND $entity_uids AS entity_uid
        MATCH (e:{self.label} {{uid: entity_uid}})
        {owners_line}
        OPTIONAL MATCH {pattern_result.value}
        {where_clause}
        RETURN entity_uid, collect(related.uid) AS related_uids
        """

        records = await self._run_records(query, {"entity_uids": entity_uids, **params})
        return Result.ok(
            {
                str(r["entity_uid"]): [
                    uid for uid in (r.get("related_uids") or []) if uid is not None
                ]
                for r in records
            }
        )

    @safe_backend_operation("batch_count_related")
    async def batch_count_related(
        self,
        entity_uids: builtins.list[str],
        relationship_type: RelationshipName,
        direction: Direction,
        properties: Neo4jProperties | None = None,
        target_label: NeoLabel | None = None,
    ) -> Result[dict[str, int]]:
        """
        Count related entities for many of this backend's entities in one query.

        The batch form of ``count_related``: a count is arithmetic, so it sees every
        edge, the far ends the far-node scope withholds from ``get_related_uids``
        included. An entity with no such edge maps to 0; a uid that names none of
        this backend's entities is absent from the mapping.

        Args:
            entity_uids: UIDs of this backend's entities to count for
            relationship_type: The relationship type
            direction: "outgoing", "incoming", or "both"
            properties: Optional dict of relationship properties to filter by
            target_label: Count only far ends carrying this label (``None`` counts
                every far end)

        Returns:
            Result[dict[str, int]] mapping entity_uid -> count
        """
        if not entity_uids:
            return Result.ok({})

        pattern_result = self._build_direction_pattern(
            relationship_type=relationship_type,
            direction=direction,
            source_var="e",
            rel_var="r",
            target_label=target_label,
        )
        if pattern_result.is_error:
            return Result.fail(pattern_result)

        where_clauses, params = self._edge_property_filter(properties)
        where_clause = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        query = f"""
        UNWIND $entity_uids AS entity_uid
        MATCH (e:{self.label} {{uid: entity_uid}})
        OPTIONAL MATCH {pattern_result.value}
        {where_clause}
        RETURN entity_uid, count(related) AS count
        """

        records = await self._run_records(query, {"entity_uids": entity_uids, **params})
        return Result.ok({str(r["entity_uid"]): int(r["count"]) for r in records})
