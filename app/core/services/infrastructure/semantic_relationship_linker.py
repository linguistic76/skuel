"""
Semantic Relationship Linker - Generic Semantic Operations Pattern
===================================================================

One generic implementation of the two semantic relationship operations every
relationship service offers — the write (``create_semantic_relationship``) and the
predicate filter (``find_by_semantic_filter``) — so each domain's semantic methods are
thin delegations to it.

A semantic predicate is a reading of the link it maps onto: the pair's one edge of the
predicate's ``RelationshipName``, the owner's link when there is one. The write adds the
predicate to that link's readings (``semantic_types``); the filter finds the entities whose
link holds one of the asked predicates.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from core.infrastructure.relationships.semantic_relationships import (
    RelationshipMetadata,
    SemanticRelationshipType,
    SemanticTriple,
)
from core.models.enums import Domain
from core.models.enums.neo_labels import NeoLabel
from core.models.protocols.domain_model_protocol import DomainModelProtocol, DTOProtocol
from core.models.type_hints import UserUID
from core.ports.base_protocols import BackendOperations
from core.services.base_service import BaseService
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result


class SemanticRelationshipLinker[T: DomainModelProtocol, DTO: DTOProtocol]:
    """
    Generic helper for semantic relationship operations across all domains.

    Consolidates the per-domain semantic write/filter methods into one
    generic implementation:

    **Pattern (Using Helper):**
    ```python
    async def create_semantic_X_relationship(
        self, from_uid: str, to_uid: str, semantic_type, confidence: float = 0.9
    ):
        return await self.semantic_helper.create_semantic_relationship(
            from_uid, to_uid, semantic_type, confidence
        )
    ```

    SKUEL Architecture:
    - Leverages BaseService._to_domain_model() from
    """

    def __init__(
        self,
        service: BaseService,
        dto_class: type[DTO],
        model_class: type[T],
        domain: Domain,
        source_tag: str,
    ) -> None:
        """
        Initialize semantic relationship helper with service-specific configuration.

        Args:
            service: The relationship service (provides backend, BaseService helpers),
            dto_class: DTO class for conversion (e.g., HabitDTO),
            model_class: Domain model class (e.g., Habit),
            domain: Domain enum for categorization (e.g., Domain.HABITS),
            source_tag: Source tag for relationships (e.g., "habits_service_explicit")
        """
        self.service = service
        self.backend: BackendOperations[T] = service.backend
        self.dto_class = dto_class
        self.model_class = model_class
        self.domain = domain
        self.source_tag = source_tag
        self.logger = get_logger(f"skuel.services.infrastructure.semantic_helper.{domain.value}")

    async def create_semantic_relationship(
        self,
        from_uid: str,
        to_uid: str,
        semantic_type: SemanticRelationshipType,
        confidence: float = 0.9,
        notes: str | None = None,
    ) -> Result[dict[str, Any]]:
        """
        Write one semantic reading: the predicate onto the pair's link of its edge type.

        The link is the pair's one edge of ``semantic_type.to_neo4j_name()`` — the owner's
        link when there is one, created otherwise — and the predicate joins its readings once.
        On an existing link the write sets the readings and the confidence (one per link,
        the latest write's) and leaves its other properties; a new link takes this write's
        metadata (``source`` is this service's tag).

        Backend: ``merge_semantic_edge`` (``build_semantic_merge``), which validates the pair
        against the registry as ``create_relationship`` does. The far end's owner and
        publication are not checked here: a door that reaches this admits the far end first.

        Args:
            from_uid: Source entity UID,
            to_uid: Target entity UID (usually Knowledge UID),
            semantic_type: Type of semantic relationship,
            confidence: Confidence score (0.0-1.0, default 0.9),
            notes: Optional explanation/notes

        Returns:
            Result containing:
            - from_uid: Source entity UID
            - to_uid: Target entity UID
            - semantic_type: The predicate this call wrote
            - semantic_types: The link's readings after the write
            - confidence: The link's confidence (this write's)
            - source: The source tag of the write that created the link (None when the
              link was another writer's)
            - notes: The notes the link holds (the creating write's)

        Example:
            ```python
            # Usage example:
            async def create_semantic_skill_relationship(
                self, habit_uid, knowledge_uid, semantic_type, confidence=0.9, notes=None
            ):
                return await self.semantic_helper.create_semantic_relationship(
                    from_uid=habit_uid,
                    to_uid=knowledge_uid,
                    semantic_type=semantic_type,
                    confidence=confidence,
                    notes=notes,
                )
            ```
        """
        self.logger.debug(
            f"Creating semantic relationship: {from_uid} -> {to_uid} "
            f"(type={semantic_type.value}, confidence={confidence})"
        )

        metadata = RelationshipMetadata(
            confidence=confidence,
            source=self.source_tag,
            strength=1.0,
            notes=notes,
            created_at=datetime.now(),
        )
        written = await self.backend.merge_semantic_edge(
            SemanticTriple(
                subject=from_uid, predicate=semantic_type, object=to_uid, metadata=metadata
            )
        )
        if written.is_error:
            return Result.fail(written)
        link = written.value

        self.logger.info(
            f"Wrote semantic reading: {from_uid} -[{semantic_type.value}]-> {to_uid} "
            f"(readings={link['semantic_types']})"
        )
        return Result.ok(
            {
                "from_uid": from_uid,
                "to_uid": to_uid,
                "semantic_type": semantic_type.value,
                "semantic_types": link["semantic_types"],
                "confidence": link["confidence"],
                "source": link["source"],
                "notes": link["notes"],
            }
        )

    async def find_by_semantic_filter(
        self,
        target_uid: str,
        semantic_types: Sequence[SemanticRelationshipType],
        user_uid: UserUID,
        min_confidence: float = 0.8,
        direction: str = "incoming",
    ) -> Result[list[T]]:
        """
        Generic implementation of find_X_by_semantic_filter() pattern.

        Handles the complete semantic filter flow:
        1. Build semantic filter query
        2. Execute query to get entity UIDs
        3. Batch fetch full domain objects
        4. Convert each DTO → Domain model
        5. Return list of domain objects

        Generic implementation for all domains via UnifiedRelationshipService.

        Args:
            target_uid: Target entity UID to filter by (usually Knowledge UID),
            semantic_types: The semantic relationship types to match,
            user_uid: The viewer — the target may be shared content, so only
                entities this user owns are returned,
            min_confidence: Minimum confidence threshold (0.0-1.0),
            direction: Relationship direction ('incoming' or 'outgoing')

        Returns:
            Result containing list of domain model objects (Habit, Goal, Task, etc.),

        Example:
            ```python
            # Usage example:
            async def find_habits_developing_knowledge(
                self, knowledge_uid, user_uid, min_confidence
            ):
                return await self.semantic_helper.find_by_semantic_filter(
                    target_uid=knowledge_uid,
                    semantic_types=[
                        SemanticRelationshipType.DEVELOPS_SKILL,
                        SemanticRelationshipType.STRENGTHENS_PRACTICE,
                    ],
                    user_uid=user_uid,
                    min_confidence=min_confidence,
                    direction="incoming",
                )
            ```
        """
        self.logger.debug(
            f"Finding {self.model_class.__name__} by semantic filter: target={target_uid}, "
            f"types={[t.value for t in semantic_types]}, direction={direction}"
        )

        # Step 1: Build semantic filter query.
        # The pattern carries the coarse RelationshipName edge type(s) (deduped —
        # many predicates map onto one); the precise predicates are passed
        # separately so the backend reads them among each link's readings and does
        # not return a link that holds only other predicates of the same edge type.
        rel_types = "|".join(sorted({str(st.to_neo4j_name()) for st in semantic_types}))
        semantic_type_values = [st.value for st in semantic_types]
        label = self.model_class.__name__

        # Build direction pattern. The target carries its label so the backend's
        # ``target.uid`` anchor is an index seek.
        target = f"(target:{NeoLabel.ENTITY.value})"
        if direction == "incoming":
            pattern = f"(n:{label})-[r:{rel_types}]->{target}"
        elif direction == "outgoing":
            pattern = f"(n:{label})<-[r:{rel_types}]-{target}"
        else:  # both
            pattern = f"(n:{label})-[r:{rel_types}]-{target}"

        # Step 2: Execute query to get entity UIDs via typed backend method
        result = await self.backend.find_uids_by_semantic_filter(
            pattern=pattern,
            target_uid=target_uid,
            min_confidence=min_confidence,
            user_uid=user_uid,
            semantic_type_values=semantic_type_values,
        )
        if result.is_error:
            return Result.fail(result)

        entity_uids = result.value

        self.logger.debug(f"Found {len(entity_uids)} matching {self.model_class.__name__} UIDs")

        # Step 3: Batch fetch full domain objects
        entities = []
        for uid in entity_uids:
            entity_result = await self._fetch_single_entity(uid)
            if entity_result.is_ok and entity_result.value:
                entities.append(entity_result.value)

        self.logger.info(
            f"Found {len(entities)} {self.model_class.__name__} matching semantic filter for {target_uid}"
        )

        return Result.ok(entities)

    # ========================================================================
    # HELPER METHODS
    # ========================================================================

    async def _fetch_single_entity(self, uid: str) -> Result[T]:
        """
        Fetch a single entity and convert to domain model.

        Args:
            uid: Entity UID

        Returns:
            Result containing domain model object
        """
        entity_result = await self.backend.get(uid)
        if entity_result.is_error:
            return Result.fail(entity_result)

        if not entity_result.value:
            return Result.fail(Errors.not_found(resource=self.model_class.__name__, identifier=uid))

        # Convert using BaseService helper
        entity = self.service._to_domain_model(
            entity_result.value, self.dto_class, self.model_class
        )

        return Result.ok(entity)
