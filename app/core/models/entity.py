"""
Entity - Common Fields and Methods for Every Entity Type
========================================================

An Entity is a thing a user or the curriculum authors, or a record made for a
user (a report, an interaction). It has a type, a status and a visibility, and
it is stored as an ``:Entity`` node with its type's label. A Ku is one of the 25
types. A User owns Entities, a Group is a set of users, and an Askesis record is
a user's settings: each has a frozen model of its own and is no Entity.

``Entity`` is the base frozen dataclass of the 25 EntityType leaf models. It
declares 19 fields: Identity (6), Content (4), Status (1), Sharing (1), Meta (4),
Embedding (3).

User ownership fields (user_uid, priority) live on UserOwnedEntity — the
intermediate class for user-owned types.

Learning metadata, substance tracking, and curriculum-specific methods live
on Curriculum (the intermediate class for curriculum-carrying types).

Hierarchy:
    Entity (19 fields)
    ├── UserOwnedEntity(Entity) +2 fields (user_uid, priority)
    │   ├── Task, Goal, Habit, Event, Choice, Principle
    │   ├── UserEntry (ADR-054), EntryReport, ActivityReport
    │   ├── RevisedExercise, FormSubmission, Interaction
    │   └── LifePath
    ├── Curriculum(Entity) → PathStep, LearningPath, Exercise
    ├── Ku(Entity)
    ├── Resource(Entity), FormTemplate(Entity)
    └── the six Activity Templates (TaskTemplate, GoalTemplate, ...)

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, cast

from core.models.declared_types import copy_plain_data, plain_data_fields
from core.models.entity_type_declaration import declare_leaf_entity_type
from core.models.enums import Domain
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.node_state import EMBEDDING_STAMPS
from core.models.type_hints import EntityUID
from core.utils.timestamp_helpers import as_utc, now_utc


@dataclass(frozen=True, kw_only=True)
class Entity:
    """
    Base frozen dataclass of every entity type.

    An Entity is a thing a user or the curriculum authors, or a record made
    for a user: it has a type, a status and a visibility. A Ku is one type
    among 25.

    Declares the 19 fields every leaf inherits:
    Identity (6), Content (4), Status (1), Sharing (1), Meta (4), Embedding (3).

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
        nothing and, like the base, has no default type. No subclass declares
        ``entity_type`` in its body, with or without the header keyword.
        """
        super().__init_subclass__(**kwargs)
        declare_leaf_entity_type(cls, entity_type, Entity._entity_registry)

    @classmethod
    def registered_types(cls) -> Mapping[EntityType, type[Entity]]:
        """Read-only view of concrete EntityType → leaf subclass registrations."""
        return MappingProxyType(cls._entity_registry)

    # =========================================================================
    # IDENTITY
    # =========================================================================
    uid: EntityUID
    title: str
    # A concrete leaf declares ``entity_type=EntityType.<X>`` on its class header;
    # __init_subclass__ derives its field default and __post_init__ rejects a
    # mismatch. The base has no default: Entity, UserOwnedEntity or Curriculum
    # built with no type is refused. A type checker cannot see the default a
    # class header sets, and with none declared it asks every ``Task(...)`` for
    # ``entity_type=``, so it is shown a default that names no member and is
    # never evaluated.
    if TYPE_CHECKING:
        entity_type: EntityType = cast("EntityType", None)
    else:
        entity_type: EntityType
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
        """Validate declared leaf identity and set conditional defaults.

        A leaf holds the member its class header names and nothing else. The type
        is compared by identity: ``EntityType`` is a ``StrEnum``, so the string
        ``"task"`` and any other enum's ``"task"`` member equal ``EntityType.TASK``
        without being it.

        Raises:
            ValueError: a leaf model given anything but the member its class
                header names.
        """
        expected_type = type(self).ENTITY_TYPE
        if expected_type is not None and self.entity_type is not expected_type:
            raise ValueError(
                f"{type(self).__name__} constructed with entity_type={self.entity_type!r} "
                f"(uid={self.uid!r}) — expected {expected_type!r}"
            )

        # Default status from EntityType (type-aware)
        if self.status is None:
            object.__setattr__(self, "status", self.entity_type.default_status())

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
