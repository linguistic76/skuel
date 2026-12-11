"""
Entity - Common Fields and Methods for All Knowledge Types
==========================================================

Base frozen dataclass shared by all 25 EntityType domain subclasses.
Contains ~19 fields genuinely common to every manifestation of knowledge:
Identity (5), Content (4), Status (1), Sharing (1), Meta (6), Embedding (3).

User ownership fields (user_uid, priority) live on UserOwnedEntity — the
intermediate class for user-owned types (Activity Domains, Submissions, LifePath).

Learning metadata, substance tracking, and curriculum-specific methods live
on Curriculum (the intermediate class for curriculum-carrying types).

Hierarchy:
    Entity (~19 fields)
    ├── UserOwnedEntity(Entity) +2 fields (user_uid, priority)
    │   ├── Task, Goal, Habit, Event, Choice, Principle
    │   ├── UserEntry (ADR-054), EntryReport, ActivityReport
    │   └── LifePath
    ├── Curriculum(Entity) → PathStep, LearningPath, Exercise
    └── Resource(Entity)

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

import annotationlib
import dataclasses
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

if TYPE_CHECKING:
    from core.models.entity_dto import EntityDTO

from core.models.declared_types import copy_plain_data, plain_data_fields, read_as, record_fields
from core.models.enums import Domain
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.node_state import EMBEDDING_STAMPS
from core.models.type_hints import EntityUID
from core.utils.timestamp_helpers import as_utc, now_utc

# What ``_from_dto`` reads for a field the DTO does not carry.
_ABSENT: Final = object()


def _set_leaf_entity_type_default(cls: type[Entity], entity_type: EntityType) -> None:
    """Declare a leaf's ``entity_type`` dataclass field default before ``@dataclass`` runs."""
    orig_annotate = annotationlib.get_annotate_from_class_namespace(cls.__dict__)
    if orig_annotate is not None:

        def _annotate(fmt: annotationlib.Format) -> dict[str, Any]:  # boundary: Python annotations
            ann = dict(annotationlib.call_annotate_function(orig_annotate, fmt, owner=cls))
            ann.setdefault(
                "entity_type",
                "EntityType" if fmt == annotationlib.Format.STRING else EntityType,
            )
            return ann

        cls.__annotate__ = _annotate
    else:
        existing_annotations = dict(annotationlib.get_annotations(cls))
        existing_annotations.setdefault("entity_type", EntityType)
        cls.__annotations__ = existing_annotations
    cls.entity_type = field(default=entity_type, kw_only=True)


@dataclass(frozen=True, kw_only=True)
class Entity:
    """
    Base frozen dataclass for all knowledge types.

    Contains ~19 fields shared by every EntityType manifestation:
    Identity (5), Content (4), Status (1), Sharing (1), Meta (6), Embedding (3).

    User ownership (user_uid, priority) lives on UserOwnedEntity.
    Learning metadata and substance tracking live on Curriculum.

    Domain-specific subclasses inherit from Entity (shared types) or
    UserOwnedEntity (user-owned types) and add their own fields. A concrete
    leaf names its type on its class header
    (``class Task(UserOwnedEntity, entity_type=EntityType.TASK)``); a subclass
    that names none is an intermediate, registered for no type.
    """

    # Neo4j node label — all EntityType subclasses share the :Entity label
    _neo4j_label: ClassVar[str] = "Entity"

    # Declared EntityType on concrete leaf subclasses (None on base/intermediate classes).
    ENTITY_TYPE: ClassVar[EntityType | None] = None

    # Concrete EntityType → subclass registry populated by __init_subclass__.
    _entity_registry: ClassVar[dict[EntityType, type[Entity]]] = {}

    # Node state: properties the node carries that the class does not declare
    # (core/models/node_state.py): the embedding writer's freshness stamps.
    NODE_STATE: ClassVar[frozenset[str]] = EMBEDDING_STAMPS

    def __init_subclass__(
        cls,
        *,
        entity_type: EntityType | None = None,
        **kwargs: object,
    ) -> None:
        """Register concrete leaf models and derive their ``entity_type`` default.

        A subclass that passes no ``entity_type`` is an intermediate: it registers
        nothing and keeps the default it inherits. No subclass declares
        ``entity_type`` in its body, with or without the header keyword.
        """
        super().__init_subclass__(**kwargs)
        own_annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)
        if "entity_type" in cls.__dict__ or "entity_type" in own_annotations:
            raise TypeError(
                f"{cls.__name__} declares entity_type in its class body; "
                "declare entity_type=EntityType.<TYPE> on the class header only"
            )
        if entity_type is None:
            return
        if not isinstance(entity_type, EntityType):
            raise TypeError(
                f"{cls.__name__} entity_type must be an EntityType member, got {entity_type!r}"
            )
        existing = Entity._entity_registry.get(entity_type)
        if existing is not None and existing is not cls:
            is_module_level = "<locals>" not in existing.__qualname__
            same_class_reload = (
                is_module_level
                and cls.__module__ == existing.__module__
                and cls.__qualname__ == existing.__qualname__
            )
            stale_failed_import = is_module_level and existing.__module__ not in sys.modules
            if not (same_class_reload or stale_failed_import):
                raise TypeError(
                    f"EntityType.{entity_type.name} is already registered to {existing.__name__}; "
                    f"cannot also register {cls.__name__}"
                )
        _set_leaf_entity_type_default(cls, entity_type)
        cls.ENTITY_TYPE = entity_type
        Entity._entity_registry[entity_type] = cls

    @classmethod
    def registered_types(cls) -> Mapping[EntityType, type[Entity]]:
        """Read-only view of concrete EntityType → leaf subclass registrations."""
        return MappingProxyType(cls._entity_registry)

    # =========================================================================
    # IDENTITY
    # =========================================================================
    uid: EntityUID
    title: str
    # Base default is Ku-flavored for direct Entity/Curriculum construction only
    # (tests, seed scripts, the from_dto fallback). Concrete leaf models declare
    # ``entity_type=EntityType.<X>`` on the class header; __init_subclass__ derives
    # the field default and __post_init__ rejects a mismatch.
    entity_type: EntityType = EntityType.KU
    parent_entity_uid: EntityUID | None = None  # Derivation chain — what Entity this was based on
    domain: Domain = Domain.KNOWLEDGE
    created_by: str | None = None

    # =========================================================================
    # CONTENT
    # =========================================================================
    content: str | None = None  # Body text (submissions, AI output, feedback)
    summary: str = ""  # Brief description
    description: str | None = None  # Extended description (used by all activity domains)
    word_count: int = 0

    # =========================================================================
    # STATUS
    # =========================================================================
    status: EntityStatus = None  # type: ignore[assignment]  # Set in __post_init__ (depends on entity_type)

    # =========================================================================
    # SHARING
    # =========================================================================
    visibility: Visibility = Visibility.PUBLIC

    # =========================================================================
    # META
    # =========================================================================
    tags: tuple[str, ...] = ()
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)

    # Embedding fields — Python-side generation, Neo4j vector indexes (ADR-068)
    embedding: tuple[float, ...] | None = None
    embedding_model: str | None = None
    embedding_updated_at: datetime | None = None

    # =========================================================================
    # INITIALIZATION
    # =========================================================================

    def __post_init__(self) -> None:
        """Validate declared leaf identity and set conditional defaults."""
        expected_type = type(self).ENTITY_TYPE
        if expected_type is not None and self.entity_type != expected_type:
            raise ValueError(
                f"{type(self).__name__} constructed with entity_type={self.entity_type!r} "
                f"(uid={self.uid!r}) — expected {expected_type!r}"
            )

        # Default status from EntityType (type-aware)
        if self.status is None:
            object.__setattr__(self, "status", self.entity_type.default_status())

        # Defensive fallback if an unvalidated dict/DTO passed visibility=None.
        if self.visibility is None:
            default_vis = type(self).__dataclass_fields__["visibility"].default
            object.__setattr__(self, "visibility", default_vis)

        # Compute word_count from content if not set
        if self.word_count == 0 and self.content:
            object.__setattr__(self, "word_count", len(self.content.split()))

        # Own every plain nested structure so caller edits cannot reach the entity.
        # Keep a read-only top-level view of metadata (nested containers read from
        # an entity remain plain Python lists and dicts).
        for field_name in plain_data_fields(type(self)):
            value = getattr(self, field_name)
            if value is None:
                continue
            copied = copy_plain_data(value)
            if field_name == "metadata" and isinstance(copied, dict):
                copied = MappingProxyType(copied)
            object.__setattr__(self, field_name, copied)

    # =========================================================================
    # USER OWNERSHIP
    # user_uid / priority live on UserOwnedEntity as real fields. Callers
    # accessing them on a bare Entity should gate with isinstance(e, UserOwnedEntity).
    # =========================================================================

    @property
    def is_user_owned(self) -> bool:
        """Check if this entity has an owner. Overridden by UserOwnedEntity."""
        return False

    @property
    def is_derived(self) -> bool:
        """Check if this entity was derived from another entity."""
        return self.parent_entity_uid is not None

    # =========================================================================
    # STATUS / PROCESSING
    # =========================================================================

    @property
    def is_completed(self) -> bool:
        return self.status == EntityStatus.COMPLETED

    @property
    def is_processing(self) -> bool:
        return self.status == EntityStatus.PROCESSING

    @property
    def is_failed(self) -> bool:
        return self.status == EntityStatus.FAILED

    @property
    def is_draft(self) -> bool:
        return self.status == EntityStatus.DRAFT

    @property
    def is_archived(self) -> bool:
        return self.status == EntityStatus.ARCHIVED

    # =========================================================================
    # SHARING
    # =========================================================================

    def is_shareable(self) -> bool:
        """Only completed entities can be shared (quality control)."""
        return self.status == EntityStatus.COMPLETED

    # =========================================================================
    # KNOWLEDGE CARRIER PROTOCOL
    # =========================================================================

    def knowledge_relevance(self) -> float:
        """Entity IS knowledge — always returns 1.0."""
        return 1.0

    def get_knowledge_uids(self) -> tuple[str, ...]:
        """Entity IS knowledge — returns its own UID."""
        return (self.uid,)

    # =========================================================================
    # GENERIC BUSINESS LOGIC (applies to all entity types)
    # =========================================================================

    def has_tag(self, tag: str) -> bool:
        return tag.lower() in [t.lower() for t in self.tags]

    def matches_domain(self, domain: Domain) -> bool:
        return self.domain == domain

    def is_recent(self, days: int = 7) -> bool:
        if not self.created_at:
            return False
        return (now_utc() - as_utc(self.created_at)).days <= days

    def is_updated(self) -> bool:
        if not self.created_at or not self.updated_at:
            return False
        return as_utc(self.updated_at) > as_utc(self.created_at)

    # =========================================================================
    # SUBSTANCE / REVIEW STUBS
    # Non-curriculum types carry no substance and never need review.
    # Curriculum overrides these with real implementations.
    # =========================================================================

    def substance_score(self, _force_recalculate: bool = False) -> float:
        """Non-curriculum types carry no substance. Override on Curriculum."""
        return 0.0

    def needs_review(self) -> bool:
        """Non-curriculum types never need spaced repetition review."""
        return False

    # =========================================================================
    # CONVERSION — DISPATCHER + GENERIC EXTRACTION
    # =========================================================================

    @classmethod
    def from_dto(cls, dto: EntityDTO) -> Entity:
        """
        Dispatch to appropriate domain subclass based on dto.entity_type.

        Routes EntityType.TASK → Task, EntityType.GOAL → Goal, etc.
        Falls back to Curriculum for unmapped types.
        """
        from core.models.entity_types import ENTITY_TYPE_CLASS_MAP

        target_class = ENTITY_TYPE_CLASS_MAP.get(dto.entity_type)
        if target_class is None:
            from core.models.curriculum import Curriculum

            target_class = Curriculum
        return target_class._from_dto(dto)

    @classmethod
    def _from_dto(cls, dto: EntityDTO) -> Self:
        """
        Generic: extract only fields defined on THIS class from the unified DTO.

        Uses dataclasses.fields(cls) to determine which fields to extract,
        ensuring each subclass only gets its own fields + inherited Entity fields.
        A field the DTO does not carry is not passed, so it takes its declared
        default. A field that declares records (a dataclass, an optional
        dataclass, a tuple of dataclasses) is read as its declared type by
        ``read_as``, so a DTO holding the plain form (dicts, ISO dates) builds
        the same model as one holding the records. Any other list becomes a
        tuple.

        Raises:
            ValueError: the DTO has no owner for a user-owned type, or holds a
                value its field's declared records cannot be read from.
        """
        from core.models.user_owned_entity import UserOwnedEntity

        # Fail-fast at the DTO→Entity boundary: a user-owned entity cannot exist
        # without an owner. Every create path (services, ingestion, bulk upload)
        # sets user_uid; a None here means a caller built the DTO partially.
        if issubclass(cls, UserOwnedEntity) and getattr(dto, "user_uid", None) is None:
            raise ValueError(
                f"{cls.__name__}._from_dto: dto.user_uid is None — user-owned "
                f"entities require an owner (uid={getattr(dto, 'uid', '?')})"
            )

        field_names = {f.name for f in dataclasses.fields(cls) if not f.name.startswith("_")}
        records = record_fields(cls)
        kwargs: dict[str, Any] = {}
        for name in field_names:
            value = getattr(dto, name, _ABSENT)
            if value is _ABSENT:
                continue
            if name in records and value is not None:
                try:
                    value = read_as(value, records[name])
                except ValueError as error:
                    raise ValueError(f"{cls.__name__}.{name}: {error}") from error
            elif isinstance(value, list):
                value = tuple(value)
            kwargs[name] = value
        # Wrap uid as EntityUID at the DTO→Entity boundary (DTOs store uid as str).
        if "uid" in kwargs and kwargs["uid"] is not None:
            kwargs["uid"] = EntityUID(str(kwargs["uid"]))
        return cls(**kwargs)

    def to_dto(self) -> EntityDTO:
        """
        Convert Entity to EntityDTO with common fields.

        Per-domain subclasses override this to return their specific DTOs
        (TaskDTO, GoalDTO, etc.) with full domain-specific fields.
        This base implementation returns EntityDTO with ~18 common fields.

        Converts tuples back to lists for DTO mutability.
        """
        from core.models.dto_helpers import domain_to_dto
        from core.models.entity_dto import EntityDTO

        return domain_to_dto(self, EntityDTO)

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return f"Entity(uid={self.uid}, type={self.entity_type.value}, title='{self.title}')"

    def __repr__(self) -> str:
        return (
            f"Entity(uid='{self.uid}', entity_type={self.entity_type}, "
            f"title='{self.title}', domain={self.domain}, "
            f"status={self.status})"
        )
