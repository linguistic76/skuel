"""
Hierarchy Mixin
===============

Generic sub-entity hierarchy operations for domain backends.

Provides parent-child hierarchy management (get children, get parent, get full
hierarchy, create/remove bidirectional relationships, cycle detection) that all
6 Activity Domain backends share.

Each domain backend sets a ``_hierarchy_config`` class attribute to parameterize
the relationship names and node labels. The mixin reads that config to build
Cypher queries.

The reads answer the backend's models, read by the mapper.

Requires on concrete class:
    execute_query, logger, entity_class  (provided by UniversalNeo4jBackend)

See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.protocols import DomainModelProtocol
from core.models.type_hints import EntityUID, Neo4jProperties
from core.ports.base_protocols import HierarchyContext
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    import builtins

    from structlog.typing import FilteringBoundLogger

    from core.models.enums.entity_enums import EntityType
    from core.models.enums.neo_labels import NeoLabel


@dataclass(frozen=True)
class HierarchyConfig:
    """Configuration for a domain's parent-child hierarchy.

    Attributes:
        forward_rel: Forward relationship name, e.g. ``"HAS_SUBTASK"``.
        inverse_rel: Inverse relationship name, e.g. ``"SUBTASK_OF"``.
        node_label: Neo4j node label for MATCH clauses, e.g. ``"Entity"``.
        domain_name: Human-readable child name for error messages, e.g. ``"subtask"``.
        entity_type: The one entity type the hierarchy's nodes hold, when
            ``node_label`` alone does not say it (Choices match on ``:Entity``).
            ``None`` adds no filter.
    """

    forward_rel: str
    inverse_rel: str
    node_label: NeoLabel
    domain_name: str
    entity_type: EntityType | None = None

    @property
    def node_filter(self) -> str:
        """The ``entity_type`` entry to append inside a MATCH property map, or ``""``."""
        if self.entity_type is None:
            return ""
        return f", entity_type: '{self.entity_type.value}'"


class _HierarchyMixin[T: DomainModelProtocol]:
    """Generic sub-entity hierarchy operations.

    Domain backends that support parent-child hierarchies should:
    1. Add ``_HierarchyMixin[Model]`` to their class bases.
    2. Set ``_hierarchy_config`` as a class attribute.

    The reads answer the backend's models: every node they reach is read as
    ``entity_class``, since the forward relationship joins one domain's nodes.

    Requires on concrete class:
        execute_query: async (query, params) -> Result[list[dict]]
        logger: FilteringBoundLogger
        entity_class: type[T]
    """

    if TYPE_CHECKING:
        logger: FilteringBoundLogger
        _hierarchy_config: HierarchyConfig
        entity_class: type[T]

        async def execute_query(
            self, query: str, params: dict[str, Any] | None = None
        ) -> Result[builtins.list[dict[str, Any]]]: ...

    # ========================================================================
    # READ OPERATIONS
    # ========================================================================

    @safe_backend_operation("get_children")
    async def get_children(self, parent_uid: str, depth: int = 1) -> Result[list[T]]:
        """Get the child entities at the given traversal depth.

        Args:
            parent_uid: Parent entity UID.
            depth: Traversal depth (1 = direct children, 2 = + grandchildren, etc.).

        Returns:
            Result containing the child entities, ordered by created_at.
        """
        cfg = self._hierarchy_config
        query = f"""
        MATCH (parent:{cfg.node_label} {{uid: $parent_uid{cfg.node_filter}}})
        MATCH (parent)-[:{cfg.forward_rel}*1..{depth}]->(child:{cfg.node_label})
        RETURN child
        ORDER BY datetime(child.created_at)
        """
        result = await self.execute_query(query, {"parent_uid": parent_uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(record["child"], self.entity_class) for record in (result.value or [])]
        )

    @safe_backend_operation("get_parent")
    async def get_parent(self, child_uid: str) -> Result[T | None]:
        """Get the immediate parent entity, or None if root-level.

        Args:
            child_uid: Child entity UID.

        Returns:
            Result containing the parent entity, or None if no parent.
        """
        cfg = self._hierarchy_config
        query = f"""
        MATCH (child:{cfg.node_label} {{uid: $child_uid{cfg.node_filter}}})
        MATCH (parent:{cfg.node_label})-[:{cfg.forward_rel}]->(child)
        RETURN parent
        LIMIT 1
        """
        result = await self.execute_query(query, {"child_uid": child_uid})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok(None)
        return Result.ok(from_neo4j_node(result.value[0]["parent"], self.entity_class))

    @safe_backend_operation("get_hierarchy")
    async def get_hierarchy(self, entity_uid: EntityUID) -> Result[HierarchyContext[T]]:
        """Get full hierarchy context: ancestors, siblings, children.

        Args:
            entity_uid: Entity UID to get hierarchy context for.

        Returns:
            Result[HierarchyContext[T]] with keys: ancestors, siblings, children.
        """
        cfg = self._hierarchy_config
        uid_param = "entity_uid"
        params: dict[str, Any] = {uid_param: entity_uid}

        ancestors_query = f"""
        MATCH path = (root:{cfg.node_label})-[:{cfg.forward_rel}*]->(current:{cfg.node_label} {{uid: $entity_uid{cfg.node_filter}}})
        WHERE NOT EXISTS((root)<-[:{cfg.forward_rel}]-())
        RETURN nodes(path) as ancestors
        """

        siblings_query = f"""
        MATCH (current:{cfg.node_label} {{uid: $entity_uid{cfg.node_filter}}})
        OPTIONAL MATCH (parent:{cfg.node_label})-[:{cfg.forward_rel}]->(current)
        OPTIONAL MATCH (parent)-[:{cfg.forward_rel}]->(sibling:{cfg.node_label})
        WHERE sibling.uid <> $entity_uid
        RETURN collect(sibling) as siblings
        """

        children_query = f"""
        MATCH (current:{cfg.node_label} {{uid: $entity_uid{cfg.node_filter}}})
        OPTIONAL MATCH (current)-[:{cfg.forward_rel}]->(child:{cfg.node_label})
        RETURN collect(child) as children
        """

        ancestors_result = await self.execute_query(ancestors_query, params)
        siblings_result = await self.execute_query(siblings_query, params)
        children_result = await self.execute_query(children_query, params)

        # Process ancestors (exclude current node = last in path)
        ancestors: list[Neo4jProperties] = []
        if (
            not ancestors_result.is_error
            and ancestors_result.value
            and ancestors_result.value[0]["ancestors"]
        ):
            ancestors.extend(ancestors_result.value[0]["ancestors"][:-1])

        # Process siblings
        siblings: list[Neo4jProperties] = []
        if (
            not siblings_result.is_error
            and siblings_result.value
            and siblings_result.value[0]["siblings"]
        ):
            siblings.extend(node for node in siblings_result.value[0]["siblings"] if node)

        # Process children
        children: list[Neo4jProperties] = []
        if (
            not children_result.is_error
            and children_result.value
            and children_result.value[0]["children"]
        ):
            children.extend(node for node in children_result.value[0]["children"] if node)

        cls = self.entity_class
        return Result.ok(
            {
                "ancestors": [from_neo4j_node(node, cls) for node in ancestors],
                "siblings": [from_neo4j_node(node, cls) for node in siblings],
                "children": [from_neo4j_node(node, cls) for node in children],
            }
        )

    async def get_descendant_uids(self, uid: str) -> Result[set[str]]:
        """Get all descendant UIDs reachable from ``uid`` via the forward relationship.

        Used by the entity-picker to filter cycle-prone candidates from
        self-referential pickers (e.g., a Task's ``parent_uid`` cannot point to
        any of its own subtasks).

        Args:
            uid: Source entity UID.

        Returns:
            Result containing the set of descendant UIDs (does NOT include
            ``uid`` itself — caller adds if it wants self excluded too).
        """
        cfg = self._hierarchy_config
        query = f"""
        MATCH (root:{cfg.node_label} {{uid: $uid{cfg.node_filter}}})
        MATCH (root)-[:{cfg.forward_rel}*]->(descendant:{cfg.node_label})
        RETURN DISTINCT descendant.uid AS uid
        """
        result = await self.execute_query(query, {"uid": uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok({record["uid"] for record in (result.value or []) if record.get("uid")})

    # ========================================================================
    # WRITE OPERATIONS
    # ========================================================================

    async def create_hierarchy_relationship(
        self,
        parent_uid: str,
        child_uid: str,
        forward_props: Neo4jProperties | None = None,
    ) -> Result[bool]:
        """Create bidirectional parent-child relationship with cycle detection.

        Creates both forward (parent→child) and inverse (child→parent)
        relationships atomically. Rejects if the relationship would create a cycle.

        Args:
            parent_uid: Parent entity UID.
            child_uid: Child entity UID.
            forward_props: Properties for the forward relationship
                (e.g. ``{"progress_weight": 1.0}``). ``created_at`` is always added.

        Returns:
            Result[bool] — True on success, validation error on cycle.
        """
        # Check for cycles first
        cycle_result = await self.would_create_cycle(parent_uid, child_uid)
        if cycle_result.is_error:
            return Result.fail(cycle_result)
        if cycle_result.value:
            cfg = self._hierarchy_config
            return Result.fail(
                Errors.validation(
                    f"Cannot create {cfg.domain_name} relationship: would create cycle "
                    f"({child_uid} is ancestor of {parent_uid})"
                )
            )

        cfg = self._hierarchy_config

        query = f"""
        MATCH (parent:{cfg.node_label} {{uid: $parent_uid{cfg.node_filter}}})
        MATCH (child:{cfg.node_label} {{uid: $child_uid{cfg.node_filter}}})

        MERGE (parent)-[fwd:{cfg.forward_rel}]->(child)
        ON CREATE SET fwd.created_at = datetime(){", " + ", ".join(f"fwd.{k} = ${k}" for k in forward_props) if forward_props else ""}

        MERGE (child)-[inv:{cfg.inverse_rel}]->(parent)
        ON CREATE SET inv.created_at = datetime()

        RETURN true as success
        """

        params: dict[str, Any] = {"parent_uid": parent_uid, "child_uid": child_uid}
        if forward_props:
            params.update(forward_props)

        result = await self.execute_query(query, params)

        if result.is_error:
            return Result.fail(
                Errors.database(
                    operation="create",
                    message=f"Failed to create {cfg.domain_name} relationship",
                )
            )
        if result.value:
            self.logger.info(f"Created {cfg.domain_name} relationship: {parent_uid} -> {child_uid}")
            return Result.ok(True)

        return Result.fail(
            Errors.database(
                operation="create",
                message=f"Failed to create {cfg.domain_name} relationship",
            )
        )

    async def remove_hierarchy_relationship(self, parent_uid: str, child_uid: str) -> Result[bool]:
        """Remove bidirectional parent-child relationship.

        Deletes both the forward and inverse relationship edges.

        Args:
            parent_uid: Parent entity UID.
            child_uid: Child entity UID.

        Returns:
            Result[bool] — True if relationships were deleted.
        """
        cfg = self._hierarchy_config
        query = f"""
        MATCH (parent:{cfg.node_label} {{uid: $parent_uid{cfg.node_filter}}})-[r1:{cfg.forward_rel}]->(child:{cfg.node_label} {{uid: $child_uid{cfg.node_filter}}})
        MATCH (child)-[r2:{cfg.inverse_rel}]->(parent)
        DELETE r1, r2
        RETURN count(r1) + count(r2) as deleted_count
        """

        result = await self.execute_query(query, {"parent_uid": parent_uid, "child_uid": child_uid})

        if result.is_error:
            return Result.fail(
                Errors.database(
                    operation="delete",
                    message=f"Failed to remove {cfg.domain_name} relationship",
                )
            )

        deleted = result.value[0]["deleted_count"] > 0 if result.value else False
        if deleted:
            self.logger.info(f"Removed {cfg.domain_name} relationship: {parent_uid} -> {child_uid}")
        return Result.ok(deleted)

    async def would_create_cycle(self, parent_uid: str, child_uid: str) -> Result[bool]:
        """Check if adding parent→child would create a cycle.

        Args:
            parent_uid: Proposed parent UID.
            child_uid: Proposed child UID.

        Returns:
            Result[bool] — True if a cycle would be created.
        """
        cfg = self._hierarchy_config
        query = f"""
        MATCH (child:{cfg.node_label} {{uid: $child_uid{cfg.node_filter}}})
        MATCH path = (child)-[:{cfg.forward_rel}*]->(parent:{cfg.node_label} {{uid: $parent_uid{cfg.node_filter}}})
        RETURN count(path) > 0 as would_create_cycle
        """

        result = await self.execute_query(query, {"parent_uid": parent_uid, "child_uid": child_uid})

        if result.is_error:
            # On error, assume no cycle (fail-open for reads)
            return Result.ok(False)
        if result.value:
            return Result.ok(result.value[0]["would_create_cycle"])
        return Result.ok(False)
