"""
Unified Relationship Service - Configuration-Driven Generic Relationship Service
==================================================================================

A single generic service that handles ALL domain relationship operations through
configuration. One UnifiedRelationshipService + RelationshipConfig objects per domain.

**What This Service Provides:**
1. Graph-native relationship queries (get_entity_*, has_entity_*)
2. Existence checks (has_*, is_*)
3. Batch operations
4. Cross-domain context retrieval
5. Semantic relationship operations
6. Relationship creation (batch edge creation)
7. Intent-based graph intelligence queries

**Usage:**
```python
from core.models.relationship_registry import TASKS_CONFIG
from core.models.type_hints import EntityUID
from core.services.relationships import UnifiedRelationshipService

tasks_relationship_service = UnifiedRelationshipService(
    backend=tasks_backend,
    graph_intel=graph_intel,
    config=TASKS_CONFIG,
)

# All methods now available:
await tasks_relationship_service.get_related_uids("subtasks", task_uid)
await tasks_relationship_service.has_relationship("knowledge", task_uid)
await tasks_relationship_service.get_cross_domain_context(task_uid)
await tasks_relationship_service.get_with_context(task_uid)
```

**File Structure (decomposed 2026-03-01):**
```
core/services/relationships/
├── unified_relationship_service.py   (shell: constructor + core CRUD)
├── _batch_operations_mixin.py        (N+1 elimination batch queries)
├── _ordered_relationships_mixin.py   (curriculum ordering + hierarchy traversal)
└── _intelligence_mixin.py            (graph intelligence + semantic + cross-domain)
```
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from core.events import EntityLinksChanged, publish_event
from core.models.link_write_contracts import GuardedLinkWrite
from core.models.protocols import DomainModelProtocol, DTOProtocol
from core.models.relationship_registry import (
    DomainRelationshipConfig,
    UnifiedRelationshipDefinition,
)
from core.models.type_hints import EntityUID, Neo4jProperties, UserUID
from core.ports.base_protocols import BackendOperations
from core.services.base_service import BaseService
from core.services.infrastructure import SemanticRelationshipLinker
from core.services.mixins.link_edge_guard import (
    AdmittedFarEnds,
    LinkFarEnd,
    admit_far_ends_for_source,
)
from core.services.relationships._batch_operations_mixin import BatchOperationsMixin
from core.services.relationships._intelligence_mixin import IntelligenceMixin
from core.services.relationships._keyed_read import far_end_label, resolve_keyed_read
from core.services.relationships._ordered_relationships_mixin import OrderedRelationshipsMixin
from core.utils.decorators import with_error_handling
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from core.ports.infrastructure_protocols import EventBusOperations
    from core.services.infrastructure.graph_intelligence_service import GraphIntelligenceService
    from core.services.user.unified_user_context import UserContext


@dataclass(frozen=True)
class _Admission:
    """One key's admission: the far end the write re-asserts, and the source's owners
    as the admission read them (``None`` when nothing was admitted — a cleared key)."""

    far_end: LinkFarEnd
    owners: frozenset[str] | None


# Type variables
T = TypeVar("T")  # Domain model type
D = TypeVar("D")  # DTO type


class UnifiedRelationshipService[
    Ops: BackendOperations,
    Model: DomainModelProtocol,
    DtoType: DTOProtocol,
](
    IntelligenceMixin[Ops],
    OrderedRelationshipsMixin[Ops],
    BatchOperationsMixin[Ops],
    BaseService[Ops, Model],
):
    """
    Configuration-driven generic relationship service for all domains.

    Type Parameters:
        Ops: Backend operations protocol
        Model: Domain model type
        DtoType: DTO type

    This single service replaces per-entity-type relationship services by using
    RelationshipConfig to capture all domain-specific behavior.

    **Key Design Principles:**
    1. Configuration over code - domain nuances captured in RelationshipConfig
    2. Generic methods with config-driven behavior
    3. Composable helpers (semantic, creation) for specialized operations
    4. Backward-compatible method names via dynamic generation

    **Architecture:**
    ```
    UnifiedRelationshipService
    ├── DomainRelationshipConfig (from relationship registry — single source of truth)
    ├── SemanticRelationshipLinker (semantic relationship operations)
    └── GraphIntelligenceService (intent-based graph queries)
    ```
    """

    def __init__(
        self,
        backend: Ops,
        config: DomainRelationshipConfig,
        graph_intel: GraphIntelligenceService | None = None,
        event_bus: EventBusOperations | None = None,
    ) -> None:
        """
        Initialize unified relationship service with configuration.

        Args:
            backend: Protocol-based backend for operations (REQUIRED)
            config: DomainRelationshipConfig from relationship registry (REQUIRED)
            graph_intel: GraphIntelligenceService for intent-based queries (optional)
            event_bus: Carries ``EntityLinksChanged`` after every link write and
                removal — the owner's cached context reads those edges. Without one
                the event is dropped with a warning (``publish_event``).
        """
        if not backend:
            raise ValueError(f"{config.entity_label} backend is required")

        # Store configuration BEFORE calling super().__init__()
        # (needed by entity_label property during validation)
        self.config = config

        logger_name = f"{config.domain.value}.relationships"
        super().__init__(backend, logger_name)

        # Store graph_intel
        self.graph_intel = graph_intel
        self.event_bus = event_bus

        # Store commonly accessed config values for convenience
        self._domain = config.domain
        self._dto_class = config.dto_class
        self._model_class = config.model_class

        # Initialize SemanticRelationshipLinker (optional)
        if config.use_semantic_helper:
            self.semantic_helper = SemanticRelationshipLinker[Model, DtoType](
                service=self,
                dto_class=config.dto_class,
                model_class=config.model_class,
                domain=config.domain,
                source_tag=f"{config.domain.value}_service_explicit",
            )
        else:
            self.semantic_helper = None

        self.logger.debug(
            f"Initialized UnifiedRelationshipService for {config.entity_label}: "
            f"domain={config.domain.value}, "
            f"semantic_helper={'enabled' if config.use_semantic_helper else 'disabled'}, "
            f"graph_intel={'enabled' if graph_intel else 'disabled'}"
        )

    @property
    def entity_label(self) -> str:
        """Return the graph label for this domain's entities."""
        return self.config.entity_label

    def _get_config_value(self, attr_name: str, default: Any = None) -> Any:
        """
        Get configuration value from DomainRelationshipConfig.

        Overrides BaseService._get_config_value() to use DomainRelationshipConfig
        instead of DomainConfig.

        Args:
            attr_name: Attribute name (e.g., "dto_class", "model_class")
            default: Default value if not found

        Returns:
            Configuration value from RelationshipConfig or default
        """
        # Check RelationshipConfig (instance config)
        if getattr(self, "config", None):
            value = getattr(self.config, attr_name, None)
            if value is not None:
                return value

        # Fallback to parent implementation (checks class-level _config)
        return super()._get_config_value(attr_name, default)

    # =========================================================================
    # ENTITY CONVERSION
    # =========================================================================

    def _context_to_domain_model(self, data: dict | DtoType | Model) -> Model:
        """Convert raw data to domain model for context queries."""
        # Guard: ensure classes are configured (always true for properly configured service)
        if self._model_class is None or self._dto_class is None:
            raise ValueError(f"{self.service_name} requires _model_class and _dto_class")

        if isinstance(data, self._model_class):
            return data
        if isinstance(data, self._dto_class):
            return self._model_class.from_dto(data)
        # dict case - convert via DTO
        dto = self._dto_class(**data) if isinstance(data, dict) else data
        return self._model_class.from_dto(dto)

    # =========================================================================
    # GENERIC RELATIONSHIP QUERIES
    # =========================================================================

    async def get_related_uids(
        self,
        relationship_key: str,
        entity_uid: EntityUID,
    ) -> Result[list[str]]:
        """
        Get UIDs of related entities by relationship key.

        The key's definition decides the edge type, the direction, the tier and the
        far end's kind (``resolve_keyed_read``). Through an Activity backend a related
        entity is the anchor owner's own or published shared content.

        Args:
            relationship_key: Key from config (e.g., "knowledge", "principles", "subtasks")
            entity_uid: Entity UID

        Returns:
            Result[list[str]] of related UIDs
        """
        read = resolve_keyed_read(self.config, relationship_key)
        if read.is_error:
            return Result.fail(read)

        return await self.backend.get_related_uids(
            uid=entity_uid,
            relationship_type=read.value.spec.relationship,
            direction=read.value.spec.direction,
            properties=read.value.properties,
            target_label=read.value.target_label,
        )

    async def has_relationship(
        self,
        relationship_key: str,
        entity_uid: EntityUID,
    ) -> Result[bool]:
        """
        Check if entity has any related entities for a relationship key.

        A cheap existence check over the key's definition (edge type, direction, tier,
        far end's kind). It counts every edge, the far ends ``get_related_uids``
        withholds included.

        Args:
            relationship_key: Key from config (e.g., "knowledge", "prerequisites")
            entity_uid: Entity UID

        Returns:
            Result[bool] indicating if any relationships exist
        """
        read = resolve_keyed_read(self.config, relationship_key)
        if read.is_error:
            return Result.fail(read)

        count_result = await self.backend.count_related(
            uid=entity_uid,
            relationship_type=read.value.spec.relationship,
            direction=read.value.spec.direction,
            properties=read.value.properties,
            target_label=read.value.target_label,
        )

        if count_result.is_error:
            return Result.fail(count_result)

        return Result.ok(count_result.value > 0)

    # =========================================================================
    # RELATIONSHIP CREATION
    # =========================================================================
    # Ownership is not a relationship this service writes: (User)-[:OWNS]-> is
    # composed by the door that persists the owned node, alongside the node
    # itself (ADR-086 § 1; the rule is stated at RelationshipName.OWNS).

    async def admit_far_ends(
        self, from_uid: str, to_uids: Sequence[str], far_end: LinkFarEnd
    ) -> Result[AdmittedFarEnds]:
        """Whether ``from_uid`` may be linked to each of ``to_uids``.

        Every edge this service writes is admitted here first: the far end exists,
        is one of ``far_end.labels``, and is shared content or owned by ``from_uid``'s
        owner — read from the node, so the rule holds for a caller that verified
        nothing. A UID that names nothing, another user's node and a node of the
        wrong kind are refused alike, as ``not_found(far_end.resource)``.

        A door that writes anything else alongside the edge calls this BEFORE its
        first write and hands the returned ``AdmittedFarEnds`` to
        ``create_relationship`` / ``replace_relationships`` as its far end: a refused
        link leaves nothing half-applied, and the write after it reads no endpoint
        again — its statement re-asserts the rule as it merges the edge.

        See: core/services/mixins/link_edge_guard.py
        """
        owners = await admit_far_ends_for_source(
            self.backend,
            source_uid=from_uid,
            source_resource=self.config.entity_label,
            far_uids=to_uids,
            far_end=far_end,
        )
        if owners.is_error:
            return Result.fail(owners)
        return Result.ok(
            AdmittedFarEnds(
                source_uid=from_uid,
                far_uids=frozenset(to_uids),
                owner_uids=owners.value,
                far_end=far_end,
            )
        )

    async def links_changed(
        self, admitted: AdmittedFarEnds
    ) -> None:  # skuel-lint: disable=SKUEL005 -- an announcement after the write landed; publish_event cannot fail the write
        """Announce a link written on ``admitted`` by a door that wrote it itself.

        ``create_relationship``, ``create_relationships_batch``,
        ``replace_relationships`` and ``delete_relationship`` announce their own
        writes; a door that admits here and writes the edge through its own backend
        statement (the life-path link) calls this once the write lands.
        """
        await self._publish_links_changed(admitted.owner_uids, admitted.source_uid)

    async def _publish_links_changed(self, owner_uids: Iterable[str], entity_uid: str) -> None:
        """One ``EntityLinksChanged`` per owner of the entity the link starts from."""
        for owner_uid in sorted(owner_uids):
            await publish_event(
                self.event_bus,
                EntityLinksChanged(user_uid=UserUID(owner_uid), entity_uid=entity_uid),
                self.logger,
            )

    def _spec(self, relationship_key: str) -> Result[UnifiedRelationshipDefinition]:
        """The registry definition for ``relationship_key``; a key the config lacks fails."""
        spec = self.config.get_relationship_by_method(relationship_key)
        if not spec:
            return Result.fail(
                Errors.validation(
                    f"Unknown relationship key '{relationship_key}' for {self.config.entity_label}"
                )
            )
        return Result.ok(spec)

    async def _admitted(
        self, from_uid: str, to_uids: Sequence[str], far_end: LinkFarEnd | AdmittedFarEnds
    ) -> Result[_Admission]:
        """Admit ``to_uids`` — or check a prior admission covers them — before a write.

        Returns the far end the write re-asserts and the source's owners as the
        admission read them. An empty ``to_uids`` (a cleared key) admits nothing and
        reads nothing: its owners are ``None``.
        """
        if isinstance(far_end, AdmittedFarEnds):
            if not all(far_end.covers(from_uid, uid) for uid in to_uids):
                return Result.fail(
                    Errors.validation("The admission handed to this write is for another link")
                )
            return Result.ok(_Admission(far_end.far_end, far_end.owner_uids))
        if not to_uids:
            return Result.ok(_Admission(far_end, None))
        admitted = await self.admit_far_ends(from_uid, to_uids, far_end)
        if admitted.is_error:
            return Result.fail(admitted)
        return Result.ok(_Admission(far_end, admitted.value.owner_uids))

    @classmethod
    def _guarded_write(
        cls,
        spec: UnifiedRelationshipDefinition,
        far_uids: Sequence[str],
        far_end: LinkFarEnd,
        properties: Neo4jProperties | None,
        *,
        replace: bool,
    ) -> GuardedLinkWrite:
        """One key's links as the guarded write takes them, oriented per the registry.

        The registry read paths are direction-aware, so an ``incoming`` spec (stored
        related→owner, e.g. goals ``supporting_habits`` =
        ``(Habit)-[:SUPPORTS_GOAL]->(Goal)``) is written with the related entity as the
        edge's source — otherwise the direction-aware reader never sees it. A replace
        removes the key's own kind only (``far_end_label``), as ``delete_relationship``
        does.
        """
        return GuardedLinkWrite(
            far_uids=tuple(dict.fromkeys(far_uids)),
            relationship=spec.relationship,
            anchor_is_source=spec.direction != "incoming",
            far_labels=far_end.labels,
            properties=cls._stamp_spec_filter(spec, properties),
            replace=replace,
            replace_label=far_end_label(spec) if replace else None,
        )

    async def _write_links(
        self,
        anchor_uid: str,
        writes: Sequence[tuple[GuardedLinkWrite, _Admission]],
    ) -> Result[tuple[frozenset[str], ...]]:
        """Write ``writes`` in one transaction and announce the change.

        Returns, per write in the order given, the far ends whose edge it created — no
        edge of its type already joined them to the anchor (``GuardedLinkOutcome.created``).

        The statement re-asserts each far end's admission (``write_guarded_links``): one
        that changed since it was admitted — deleted, re-owned, unpublished — refuses
        the whole write as ``not_found`` of its far end, exactly as the admission
        refuses, and nothing is written. The anchor must still be owned by exactly the
        owners its admissions read (read here when no write admitted anything — a
        replace that only clears); an anchor that changed hands is refused as not found.
        """
        read_owners = {admission.owners for _, admission in writes if admission.owners is not None}
        if not read_owners:
            owners = await self.backend.get_owner_uids_batch([anchor_uid])
            if owners.is_error:
                return Result.fail(owners)
            read_owners = {frozenset(owners.value.get(anchor_uid, ()))}
        if len(read_owners) > 1:
            return Result.fail(
                Errors.not_found(
                    self.config.entity_label, anchor_uid, reason="owners changed between admissions"
                )
            )
        outcome = await self.backend.write_guarded_links(
            anchor_uid, [write for write, _ in writes], anchor_owners=read_owners.pop()
        )
        if outcome.is_error:
            return Result.fail(outcome)
        refused = outcome.value.refused_uid
        if refused == anchor_uid:
            return Result.fail(
                Errors.not_found(
                    self.config.entity_label,
                    anchor_uid,
                    reason="gone or changed hands at the write",
                )
            )
        if refused is not None:
            resource = next(
                admission.far_end.resource
                for write, admission in writes
                if refused in write.far_uids
            )
            return Result.fail(
                Errors.not_found(resource, refused, reason="changed since its admission")
            )
        await self._publish_links_changed(outcome.value.anchor_owners, anchor_uid)
        return Result.ok(outcome.value.created)

    async def create_relationship(
        self,
        relationship_key: str,
        from_uid: str,
        to_uid: str,
        properties: Neo4jProperties | None = None,
        *,
        far_end: LinkFarEnd | AdmittedFarEnds,
    ) -> Result[bool]:
        """
        Create a single relationship edge between entities.

        The far end is admitted first (``admit_far_ends``), unless ``far_end`` is the
        ``AdmittedFarEnds`` an earlier admission of this same link returned; the edge
        type is taken from the registry ``spec`` for ``relationship_key`` and written
        through ``backend.write_guarded_links``, whose statement re-asserts the
        admission as it merges the edge.

        Args:
            relationship_key: Key from config
            from_uid: The entity this domain config belongs to
            to_uid: The related entity — the far end, whatever the edge's direction
            properties: Optional edge properties (persisted on the relationship)
            far_end: The kinds ``to_uid`` may be and the name a refusal answers with,
                or the proof that this link was already admitted

        Returns:
            Result[bool] — True once the edge is in place, whether this write created it
            or it was there already. ``write_link`` answers which.
        """
        written = await self.write_link(
            relationship_key, from_uid, to_uid, properties, far_end=far_end
        )
        if written.is_error:
            return Result.fail(written)
        return Result.ok(True)

    async def write_link(
        self,
        relationship_key: str,
        from_uid: str,
        to_uid: str,
        properties: Neo4jProperties | None = None,
        *,
        far_end: LinkFarEnd | AdmittedFarEnds,
    ) -> Result[bool]:
        """Write one link, as ``create_relationship`` does, and answer whether it created it.

        True when no edge of the key's type joined the pair before this write (the
        statement reads that under the anchor's write lock, ``build_guarded_link_query``);
        False when one already did — the owner's, or one a grounding pass inferred,
        which the write makes the owner's. A door that credits what a link adds reads
        this, never a separate read of the prior set, which would race with grounding.
        """
        spec = self._spec(relationship_key)
        if spec.is_error:
            return Result.fail(spec)
        admitted = await self._admitted(from_uid, [to_uid], far_end)
        if admitted.is_error:
            return Result.fail(admitted)
        write = self._guarded_write(
            spec.value, [to_uid], admitted.value.far_end, properties, replace=False
        )
        written = await self._write_links(from_uid, [(write, admitted.value)])
        if written.is_error:
            return Result.fail(written)
        return Result.ok(to_uid in written.value[0])

    @staticmethod
    def _orient(spec: UnifiedRelationshipDefinition, from_uid: str, to_uid: str) -> tuple[str, str]:
        """Orient ``(owner, related)`` → ``(edge_from, edge_to)`` per the registry direction.

        ``from_uid`` is the entity that owns this domain config, ``to_uid`` the related
        entity. An ``incoming`` spec (stored related→owner) has its endpoints swapped on
        delete, as ``_guarded_write`` swaps them on write — otherwise the edge is
        matched backwards and the direction-aware reader still sees it.
        """
        if spec.direction == "incoming":
            return (to_uid, from_uid)
        return (from_uid, to_uid)

    @staticmethod
    def _stamp_spec_filter(
        spec: UnifiedRelationshipDefinition, properties: Neo4jProperties | None
    ) -> Neo4jProperties | None:
        """Merge a filtered spec's ``filter_property=filter_value`` into write properties.

        A *filtered* spec (e.g. ``essential_habits`` = SUPPORTS_GOAL with
        ``essentiality="essential"``) defines edges by an edge property. Writing through
        that key must stamp the property, or the read side — which requires
        ``r.essentiality = "essential"`` — would never see the edge back (create
        succeeds, read returns empty). The stamp uses ``setdefault`` so an explicit
        caller value wins. No-op for unfiltered specs.
        """
        if spec.filter_property is None:
            return properties
        stamped = dict(properties or {})
        stamped.setdefault(spec.filter_property, spec.filter_value)
        return stamped

    async def delete_relationship(
        self,
        relationship_key: str,
        from_uid: str,
        to_uid: str,
    ) -> Result[bool]:
        """
        Delete a relationship between entities.

        The definition is read whole, as a keyed read reads it: when it names the far
        end's kind, only an edge to a node of that kind is deleted. Two kinds can share
        an edge type and a direction (a goal's supporting habits and supporting
        principles), and a key removes only its own kind's link.

        Args:
            relationship_key: Key from config
            from_uid: The entity this domain config belongs to
            to_uid: The related entity — the far end, whatever the edge's direction

        Returns:
            Result[bool] indicating success
        """
        spec = self.config.get_relationship_by_method(relationship_key)
        if not spec:
            return Result.fail(
                Errors.validation(
                    f"Unknown relationship key '{relationship_key}' for {self.config.entity_label}"
                )
            )

        # Whose context the removal changes, read before anything is deleted: a
        # failed read leaves the link in place rather than a stale context behind.
        owners = await self.backend.get_owner_uids_batch([from_uid])
        if owners.is_error:
            return Result.fail(owners)

        edge_from, edge_to = self._orient(spec, from_uid, to_uid)
        far_label = far_end_label(spec)
        far_is_source = spec.direction == "incoming"
        deleted = await self.backend.delete_relationship(
            from_uid=edge_from,
            to_uid=edge_to,
            relationship_type=spec.relationship,
            from_label=far_label if far_is_source else None,
            to_label=None if far_is_source else far_label,
        )
        if deleted.is_error:
            return Result.fail(deleted)
        await self._publish_links_changed(owners.value.get(from_uid, ()), from_uid)
        return deleted

    async def set_link_properties(
        self,
        relationship_key: str,
        from_uid: str,
        to_uid: str,
        properties: Neo4jProperties,
    ) -> Result[bool]:
        """Set properties on a link that is already there, leaving its others.

        The edge is matched as ``delete_relationship`` matches it: oriented per the
        registry, and to the key's own kind only when its definition names one, so a
        key never touches a sibling kind's edge of the same type (a goal's supporting
        principle, under ``supporting_habits``). No such link is not found, and nothing
        is created: a property write is never a link door. A key whose definition
        filters on an edge property is refused, since setting that property would move
        the link out of the key.

        Returns:
            Result[bool] — True once the properties are set.
        """
        spec = self._spec(relationship_key)
        if spec.is_error:
            return Result.fail(spec)
        if spec.value.filter_property is not None:
            return Result.fail(
                Errors.validation(
                    f"Relationship key '{relationship_key}' filters on an edge property "
                    "and cannot set properties"
                )
            )
        owners = await self.backend.get_owner_uids_batch([from_uid])
        if owners.is_error:
            return Result.fail(owners)

        edge_from, edge_to = self._orient(spec.value, from_uid, to_uid)
        far_label = far_end_label(spec.value)
        far_is_source = spec.value.direction == "incoming"
        updated = await self.backend.update_relationship_properties(
            edge_from,
            edge_to,
            spec.value.relationship,
            dict(properties),
            from_label=far_label if far_is_source else None,
            to_label=None if far_is_source else far_label,
        )
        if updated.is_error:
            return Result.fail(updated)
        await self._publish_links_changed(owners.value.get(from_uid, ()), from_uid)
        return Result.ok(True)

    async def replace_links_with_properties(
        self,
        entity_uid: str,
        relationship_key: str,
        links: Mapping[str, Neo4jProperties],
        *,
        far_end: LinkFarEnd,
    ) -> Result[frozenset[str]]:
        """Make the key's links exactly ``links``' far ends, each edge given its own
        properties — an empty mapping clears the key.

        ``replace_relationships`` for one key whose edges differ by a property (a goal's
        habits, each at its tier). Every far end is admitted once, before anything is
        written; then ONE transaction removes the key's other edges and merges each
        link with its own properties. A refused far end leaves the links as they were.
        Properties a link already carries and ``links`` does not name are kept.

        A key whose definition filters on an edge property is refused, as
        ``replace_relationships`` refuses one.

        Returns:
            Result[frozenset[str]] — the far ends this replace created a link to.
        """
        spec = self._spec(relationship_key)
        if spec.is_error:
            return Result.fail(spec)
        if spec.value.filter_property is not None:
            return Result.fail(
                Errors.validation(
                    f"Relationship key '{relationship_key}' filters on an edge property "
                    "and cannot be replaced"
                )
            )
        far_uids = list(links)
        admitted = await self._admitted(entity_uid, far_uids, far_end)
        if admitted.is_error:
            return Result.fail(admitted)
        admission = admitted.value

        # The replace sets no property; each link is then merged with its own. Every
        # write names only far ends the replace keeps, so their order inside the
        # transaction does not change what lands.
        writes = [
            (self._guarded_write(spec.value, far_uids, far_end, None, replace=True), admission)
        ]
        writes.extend(
            (
                self._guarded_write(spec.value, [far_uid], far_end, properties, replace=False),
                admission,
            )
            for far_uid, properties in links.items()
            if properties
        )
        written = await self._write_links(entity_uid, writes)
        if written.is_error:
            return Result.fail(written)
        return Result.ok(frozenset().union(*written.value))

    async def create_relationships_batch(
        self,
        entity_uid: EntityUID,
        relationships: dict[str, list[str]],
        *,
        far_ends: Mapping[str, LinkFarEnd],
    ) -> Result[int]:
        """
        Create multiple relationships for an entity in a single batch.

        Every far end is admitted before the first edge is written
        (``admit_far_ends``), so a refused UID writes nothing; the edges are then
        written in one transaction whose statements re-assert each admission.

        Args:
            entity_uid: Entity UID
            relationships: Dict mapping relationship_key → list of target UIDs
                Example: {"knowledge": ["ku.a", "ku.b"], "principles": ["principle_x"]}
            far_ends: What each relationship key links to. A key with targets and no
                entry here is a validation error — there is no "any kind" default.

        Returns:
            Result[int] — the far ends linked, whether this write created each edge or
            it was there already.
        """
        writes: list[tuple[GuardedLinkWrite, _Admission]] = []

        for relationship_key, target_uids in relationships.items():
            if not target_uids:
                continue

            spec = self.config.get_relationship_by_method(relationship_key)
            if not spec:
                self.logger.warning(f"Unknown relationship key '{relationship_key}', skipping")
                continue

            far_end = far_ends.get(relationship_key)
            if far_end is None:
                return Result.fail(
                    Errors.validation(
                        f"No far end declared for relationship key '{relationship_key}'"
                    )
                )
            admitted = await self.admit_far_ends(entity_uid, target_uids, far_end)
            if admitted.is_error:
                return Result.fail(admitted)
            writes.append(
                (
                    self._guarded_write(spec, target_uids, far_end, None, replace=False),
                    _Admission(far_end, admitted.value.owner_uids),
                )
            )

        if not writes:
            return Result.ok(0)
        written = await self._write_links(entity_uid, writes)
        if written.is_error:
            return Result.fail(written)
        return Result.ok(sum(len(write.far_uids) for write, _ in writes))

    async def replace_relationships(
        self,
        entity_uid: str,
        relationships: Mapping[str, Sequence[str]],
        *,
        far_ends: Mapping[str, LinkFarEnd | AdmittedFarEnds],
    ) -> Result[dict[str, frozenset[str]]]:
        """Make each key's links exactly the uids given — an empty list clears the key.

        Every far end is admitted before anything is written (or covered by the
        ``AdmittedFarEnds`` an earlier admission returned). Then ONE transaction, a
        statement per key, deletes the key's other edges and merges the new ones — the
        same kind ``delete_relationship`` removes (``far_end_label``) — re-asserting
        each admission as it writes: a refused far end leaves every key's links as they
        were, so a replacement never loses the old link without writing the new one.

        A key whose definition filters on an edge property (``essential_habits``) is
        refused: a replace would remove its sibling keys' edges of the same type.

        Returns:
            Result[dict[str, frozenset[str]]] — per key, the far ends this replace
            created a link to: no edge of the key's type already joined them to the
            entity. A link already there is not in it — the owner's, or one a grounding pass inferred, which the
            replace makes the owner's (``build_guarded_link_query``).
        """
        writes: list[tuple[GuardedLinkWrite, _Admission]] = []
        keys: list[str] = []
        for relationship_key, target_uids in relationships.items():
            spec = self._spec(relationship_key)
            if spec.is_error:
                return Result.fail(spec)
            if spec.value.filter_property is not None:
                return Result.fail(
                    Errors.validation(
                        f"Relationship key '{relationship_key}' filters on an edge property "
                        "and cannot be replaced"
                    )
                )
            far_end = far_ends.get(relationship_key)
            if far_end is None:
                return Result.fail(
                    Errors.validation(
                        f"No far end declared for relationship key '{relationship_key}'"
                    )
                )
            admitted = await self._admitted(entity_uid, target_uids, far_end)
            if admitted.is_error:
                return Result.fail(admitted)
            write = self._guarded_write(
                spec.value, target_uids, admitted.value.far_end, None, replace=True
            )
            writes.append((write, admitted.value))
            keys.append(relationship_key)

        if not writes:
            return Result.ok({})
        written = await self._write_links(entity_uid, writes)
        if written.is_error:
            return Result.fail(written)
        return Result.ok(dict(zip(keys, written.value, strict=True)))

    # =========================================================================
    # USER CONTEXT PLANNING METHODS
    # =========================================================================
    # These methods leverage UserContext for personalized queries.

    @with_error_handling("get_blocked_for_user", error_type="database")
    async def get_blocked_for_user(
        self,
        context: UserContext,
        limit: int = 10,
    ) -> Result[list[dict[str, Any]]]:
        """
        Get entities blocked by unmet prerequisites.

        Returns entities with their blocking reasons, helping users
        understand what they need to do to unblock progress.

        Args:
            context: User's complete context
            limit: Maximum number of items to return

        Returns:
            Result containing list of dicts with entity and blocking_reasons
        """
        domain_name = self.config.domain.value.rstrip("s")
        user_uid = context.user_uid

        list_result = await self.backend.list(filters={"user_uid": user_uid}, limit=limit * 2)

        if list_result.is_error:
            return Result.fail(list_result)

        # list() returns tuple[list, int]
        entities_list, _ = list_result.value
        entities = entities_list or []
        blocked = []

        for entity in entities:
            entity_model = self._context_to_domain_model(entity)

            if self._is_completed(entity_model, context):
                continue

            readiness = await self._calculate_readiness_score(entity_model, context)
            if readiness >= 0.5:  # Not blocked
                continue

            # Get blocking reasons
            reasons = await self._identify_blocking_reasons(entity_model, context)
            if reasons:
                blocked.append(
                    {
                        domain_name: entity_model,
                        "blocking_reasons": reasons,
                        "readiness_score": readiness,
                    }
                )

        return Result.ok(blocked[:limit])

    # =========================================================================
    # SCORING HELPERS (for UserContext methods)
    # =========================================================================

    async def _calculate_readiness_score(
        self,
        entity: Model,
        context: UserContext,
    ) -> float:
        """Calculate readiness score (0-1) based on prerequisites met."""
        try:
            entity_uid = getattr(entity, "uid", None)
            if not entity_uid:
                return 0.0

            # Get prerequisites via configured relationship keys
            prereq_tasks: list[str] = []
            prereq_knowledge: list[str] = []

            # Try to get prerequisite relationships
            for key in ["prerequisite_tasks", "prerequisites"]:
                if self.config.get_relationship_by_method(key):
                    result = await self.get_related_uids(key, entity_uid)
                    if result.is_ok:
                        prereq_tasks.extend(result.value)
                        break

            for key in ["prerequisite_knowledge", "required_knowledge"]:
                if self.config.get_relationship_by_method(key):
                    result = await self.get_related_uids(key, entity_uid)
                    if result.is_ok:
                        prereq_knowledge.extend(result.value)
                        break

            if not prereq_tasks and not prereq_knowledge:
                return 1.0  # No prerequisites = fully ready

            # Check task prerequisites
            completed_tasks = set(getattr(context, "completed_task_uids", []) or [])
            tasks_met = sum(1 for t in prereq_tasks if t in completed_tasks)
            task_score = tasks_met / len(prereq_tasks) if prereq_tasks else 1.0

            # Check knowledge prerequisites
            mastery = getattr(context, "knowledge_mastery", {}) or {}
            knowledge_met = sum(1 for k in prereq_knowledge if mastery.get(k, 0) >= 0.7)
            knowledge_score = knowledge_met / len(prereq_knowledge) if prereq_knowledge else 1.0

            # Weighted average
            return task_score * 0.5 + knowledge_score * 0.5

        except (ValueError, TypeError, AttributeError, KeyError):  # fmt: skip
            return 0.5  # Default to uncertain
        except Exception:  # safety-net: catch unexpected errors
            return 0.5  # Default to uncertain

    def _calculate_relevance_score(
        self,
        entity: Model,
        context: UserContext,
    ) -> float:
        """Calculate relevance score (0-1) based on goal alignment."""
        try:
            score = 0.5  # Base score

            # Priority boost
            priority = getattr(entity, "priority", None)
            if priority:
                priority_scores = {"urgent": 0.3, "high": 0.2, "medium": 0.1, "low": 0.0}
                score += priority_scores.get(str(priority).lower(), 0.0)

            # Goal alignment boost
            goal_uid = getattr(entity, "contributes_to_goal_uid", None) or getattr(
                entity, "supports_goal_uid", None
            )
            active_goals = set(getattr(context, "active_goal_uids", []) or [])
            if goal_uid and goal_uid in active_goals:
                score += 0.2

            return min(score, 1.0)

        except (ValueError, TypeError, AttributeError, KeyError):  # fmt: skip
            return 0.5
        except Exception:  # safety-net: catch unexpected errors
            return 0.5

    def _is_completed(self, entity: Model, context: UserContext) -> bool:
        """Check if entity is completed based on context."""
        entity_uid = getattr(entity, "uid", None)
        status = getattr(entity, "status", None)

        # Check status
        if status and str(status).lower() in ("completed", "done"):
            return True

        # Check context completed lists
        domain_name = self.config.domain.value.rstrip("s")
        completed_field = f"completed_{domain_name}_uids"
        completed_uids = set(getattr(context, completed_field, []) or [])

        return entity_uid in completed_uids

    async def _identify_blocking_reasons(
        self,
        entity: Model,
        context: UserContext,
    ) -> list[str]:
        """Identify what's blocking this entity."""
        reasons: list[str] = []
        entity_uid = getattr(entity, "uid", None)
        if not entity_uid:
            return reasons

        try:
            # Check prerequisite tasks
            for key in ["prerequisite_tasks", "prerequisites"]:
                if self.config.get_relationship_by_method(key):
                    result = await self.get_related_uids(key, entity_uid)
                    if result.is_ok:
                        completed_tasks = set(getattr(context, "completed_task_uids", []) or [])
                        for task_uid in result.value:
                            if task_uid not in completed_tasks:
                                reasons.append(f"Requires completion of task: {task_uid}")
                        break

            # Check knowledge prerequisites
            for key in ["prerequisite_knowledge", "required_knowledge"]:
                if self.config.get_relationship_by_method(key):
                    result = await self.get_related_uids(key, entity_uid)
                    if result.is_ok:
                        mastery = getattr(context, "knowledge_mastery", {}) or {}
                        for ku_uid in result.value:
                            current_mastery = mastery.get(ku_uid, 0)
                            if current_mastery < 0.7:
                                reasons.append(
                                    f"Requires knowledge mastery: {ku_uid} "
                                    f"(70% needed, you have {int(current_mastery * 100)}%)"
                                )
                        break

        except (ValueError, TypeError, AttributeError, KeyError) as e:
            self.logger.warning(f"Error identifying blocking reasons: {e}")
        except Exception as e:  # safety-net: catch unexpected errors
            self.logger.warning(f"Error identifying blocking reasons: {e}")

        return reasons

    # =========================================================================
    # CROSS-DOMAIN LINKING
    # =========================================================================
    # Activity/Curriculum facades link into the semantic graph via
    # ``create_relationship("<explicit method_key>", ..., far_end=...)`` — the registry
    # validates the key (fails closed on a typo), the far end is admitted (existence,
    # owner, kind), direction is oriented via ``_guarded_write``, and the edge is written
    # through ``write_guarded_links``, whose statement re-asserts the admission. The facade is where domain intent lives
    # (``link_task_to_goal`` knows it means ``contributes_to_goal``), so the key is
    # named explicitly there rather than guessed from a candidate list here.
    # Coverage is guarded by tests/test_cross_domain_link_keys.py.
