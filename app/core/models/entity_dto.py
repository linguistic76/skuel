"""
EntityDTO - Base DTO for All Entity Types (Tier 2 - Transfer)
==============================================================

Mutable data transfer object with ~18 fields common to ALL entity types.
Mirrors the Entity frozen dataclass (Tier 3) fields.

Hierarchy:
    EntityDTO (~18 common fields)
    ├── UserOwnedDTO(EntityDTO) +3 fields (user_uid, visibility, priority)
    │   └── TaskDTO, GoalDTO, HabitDTO, ... (the user-owned leaves)
    ├── CurriculumDTO(EntityDTO) → PathStepDTO, LearningPathDTO, ExerciseDTO
    └── KuDTO, ResourceDTO, FormTemplateDTO, the six Activity template DTOs

See: /docs/patterns/three_tier_type_system.md
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar

from core.models.entity_type_declaration import declare_leaf_entity_type
from core.models.enum_field_registry import enum_fields_for
from core.models.enums import Domain
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.type_hints import EntityUID


@dataclass
class EntityDTO:
    """
    Mutable base DTO for all entity types.

    Contains ~18 fields matching Entity (frozen dataclass):
    Identity (6), Content (4), Status (1), Meta (4+3 embedding).

    Subclasses add domain-specific fields. A leaf DTO names its type on its
    class header (``class TaskDTO(UserOwnedDTO, entity_type=EntityType.TASK)``)
    and is constructed with no other; a subclass that names none is an
    intermediate, registered for no type.
    """

    # Declared EntityType on a leaf DTO (None on the base and the intermediates).
    ENTITY_TYPE: ClassVar[EntityType | None] = None

    # EntityType → leaf DTO registry, filled by __init_subclass__.
    _dto_registry: ClassVar[dict[EntityType, type[EntityDTO]]] = {}

    def __init_subclass__(
        cls,
        *,
        entity_type: EntityType | None = None,
        **kwargs: object,
    ) -> None:
        """Register leaf DTOs and derive their ``entity_type`` default.

        A subclass that passes no ``entity_type`` is an intermediate: it registers
        nothing and, like the base, is constructed with the type it carries. No
        subclass declares ``entity_type`` in its body, with or without the header
        keyword.
        """
        super().__init_subclass__(**kwargs)
        declare_leaf_entity_type(cls, entity_type, EntityDTO._dto_registry)

    @classmethod
    def registered_types(cls) -> Mapping[EntityType, type[EntityDTO]]:
        """Read-only view of the EntityType → leaf DTO registrations.

        It holds the leaf DTOs whose modules have been imported.
        """
        return MappingProxyType(cls._dto_registry)

    # =========================================================================
    # IDENTITY
    # =========================================================================
    uid: str = ""
    title: str = ""
    # Required, with no default: EntityDTO, UserOwnedDTO and CurriculumDTO carry any
    # type, so each construction names the one it carries. A leaf DTO's default is
    # derived from its class header by __init_subclass__, where a type checker
    # cannot see it. The checker is therefore shown a default on every DTO; no DTO
    # takes the member written for it. The checker asks no type of the three that
    # carry any; tests/unit/models/test_entity_type_integrity.py reads every call
    # that names one of them and fails on one that passes none.
    if TYPE_CHECKING:
        entity_type: EntityType = field(default=EntityType.KU, kw_only=True)
    else:
        entity_type: EntityType = field(kw_only=True)
    parent_entity_uid: EntityUID | None = None
    domain: Domain = Domain.KNOWLEDGE
    created_by: str | None = None

    # =========================================================================
    # CONTENT
    # =========================================================================
    content: str | None = None
    summary: str = ""
    description: str | None = None
    word_count: int = 0

    # =========================================================================
    # STATUS
    # =========================================================================
    # None → the type's default (EntityType.default_status()), as on Entity.
    status: EntityStatus = None  # type: ignore[assignment]  # set in __post_init__

    # =========================================================================
    # META
    # =========================================================================
    tags: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)

    # =========================================================================
    # SERIALIZATION
    # =========================================================================

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary using generic helper."""
        from core.models.dto_helpers import dto_to_dict

        return dto_to_dict(
            self,
            enum_fields=["entity_type", "status", "domain"],
            datetime_fields=["created_at", "updated_at"],
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EntityDTO:
        """Create DTO from dictionary (from database)."""
        from core.models.dto_helpers import dto_from_dict

        return dto_from_dict(
            cls,
            data,
            enum_fields=enum_fields_for("entity_type", "status", "domain"),
            datetime_fields=["created_at", "updated_at"],
            list_fields=["tags"],
            dict_fields=["metadata"],
        )

    def __post_init__(self) -> None:
        """Refuse a type that is not the leaf's own, then take the type's default
        status when none is given.

        Both are the rules ``Entity`` follows: a leaf DTO and its model refuse the
        same construction, and a node stored without a status reads the same one
        through the mapper and through ``from_dict``. ``EntityDTO``,
        ``UserOwnedDTO`` and ``CurriculumDTO`` name no type and carry the one
        they are given.

        The type is compared by identity. ``EntityType`` is a ``StrEnum``, so the
        string ``"task"`` and any other enum's ``"task"`` member equal
        ``EntityType.TASK`` without being it.

        Raises:
            ValueError: a leaf DTO given anything but the member its class header names.
        """
        expected_type = type(self).ENTITY_TYPE
        if expected_type is not None and self.entity_type is not expected_type:
            raise ValueError(
                f"{type(self).__name__} constructed with entity_type={self.entity_type!r} "
                f"(uid={self.uid!r}) — expected {expected_type!r}"
            )
        if self.status is None:
            self.status = self.entity_type.default_status()

    def __eq__(self, other: object) -> bool:
        """Equality based on UID within the same DTO class."""
        if type(self) is not type(other) or not isinstance(other, EntityDTO):
            return False
        return self.uid == other.uid
