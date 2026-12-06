"""
Group Domain Model
===================

Three-tier type system for Groups.

A Group represents a teacher-student class (e.g., "Physics 101 - Spring 2026").
Teachers create groups and add students. Groups mediate all teacher-student
relationships — no direct TEACHES relationship.

See: /docs/decisions/ADR-040-teacher-exercise-workflow.md
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from core.utils.uid_grammar import hashed_uid


# The default group: one per teacher (the enrollment handler MERGEs the oldest
# admin's), joined by every student who marks a PathStep in progress. Its uid is
# derived from its teacher, so the MERGE finds it again; it is recognised by its
# ``is_default`` property, never by its uid (ADR-088 §7). Its OWNER is read from
# the ``:OWNS`` edge (ADR-013).
def default_group_uid(teacher_uid: str) -> str:
    """The uid of ``teacher_uid``'s default group."""
    return hashed_uid("group", "default", teacher_uid)


# ============================================================================
# TIER 2 - DTO (Transfer Layer)
# ============================================================================


@dataclass
class GroupDTO:
    """
    Mutable data transfer object for groups.

    Used for:
    - Moving data between service and persistence layers
    - Constructing groups before freezing into domain models
    - Database serialization/deserialization
    """

    uid: str
    name: str
    description: str | None = None
    owner_uid: str = ""
    is_active: bool = True
    max_members: int | None = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for storage."""
        return {
            "uid": self.uid,
            "name": self.name,
            "description": self.description,
            "owner_uid": self.owner_uid,
            "is_active": self.is_active,
            "max_members": self.max_members,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GroupDTO:
        """Create GroupDTO from dictionary (from database).

        Completes the DTOProtocol contract (``metadata`` + ``to_dict`` + ``from_dict``)
        so GroupDTO is structurally accepted as ``type[DTOProtocol]`` by DomainConfig.
        """
        from core.models.dto_helpers import dto_from_dict
        from core.models.enum_field_registry import enum_fields_for

        return dto_from_dict(
            cls,
            data,
            enum_fields=enum_fields_for(),
            datetime_fields=["created_at", "updated_at"],
            dict_fields=["metadata"],
        )


# ============================================================================
# TIER 3 - Domain Model (Core Business Logic)
# ============================================================================


@dataclass(frozen=True, kw_only=True)
class Group:
    """
    Immutable domain model for groups.

    A Group is a container for teacher-student relationships:
    - One teacher (owner) creates and manages the group
    - Students are added via MEMBER_OF relationship
    - Curriculum (Exercises, PathSteps, LearningPaths) is shared to groups
      via SHARED_WITH_GROUP (ADR-053, supersedes the retired FOR_GROUP edge)
    """

    # Node state: properties the node carries that the class does not declare
    # (core/models/node_state.py):
    # ``is_default``, set on the default group ``get_or_create_default_group`` makes,
    # read by the co-membership rule (the predicate and its enumerating twin) that
    # leaves its roster out.
    NODE_STATE: ClassVar[frozenset[str]] = frozenset({"is_default"})

    uid: str
    name: str
    description: str | None = None
    owner_uid: str = ""
    is_active: bool = True
    max_members: int | None = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_valid(self) -> bool:
        """Check if group has minimum required fields."""
        return bool(self.name and self.owner_uid)

    def get_summary(self) -> str:
        """Get one-line summary of group."""
        status = "active" if self.is_active else "inactive"
        return f"{self.name} ({status})"

    @classmethod
    def from_dto(cls, dto: GroupDTO) -> Group:
        """Create Group from GroupDTO — delegates to group_dto_to_pure."""
        return group_dto_to_pure(dto)

    def to_dto(self) -> GroupDTO:
        """Convert Group to GroupDTO — delegates to group_pure_to_dto."""
        return group_pure_to_dto(self)


# ============================================================================
# CONVERSION FUNCTIONS
# ============================================================================


def group_dto_to_pure(dto: GroupDTO) -> Group:
    """Convert GroupDTO (Tier 2) to Group (Tier 3)."""
    return Group(
        uid=dto.uid,
        name=dto.name,
        description=dto.description,
        owner_uid=dto.owner_uid,
        is_active=dto.is_active,
        max_members=dto.max_members,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
        metadata=dto.metadata.copy() if dto.metadata else {},
    )


def group_pure_to_dto(pure: Group) -> GroupDTO:
    """Convert Group (Tier 3) to GroupDTO (Tier 2)."""
    return GroupDTO(
        uid=pure.uid,
        name=pure.name,
        description=pure.description,
        owner_uid=pure.owner_uid,
        is_active=pure.is_active,
        max_members=pure.max_members,
        created_at=pure.created_at,
        updated_at=pure.updated_at,
        metadata=dict(pure.metadata),
    )


# ============================================================================
# FACTORY FUNCTIONS
# ============================================================================


def create_group(
    uid: str,
    name: str,
    owner_uid: str,
    description: str | None = None,
    max_members: int | None = None,
) -> Group:
    """
    Factory function to create a new group.

    Args:
        uid: Unique identifier (e.g., "group_6a0e4c8b2f7d1953")
        name: Display name (e.g., "Physics 101 - Spring 2026")
        owner_uid: Teacher who owns this group
        description: Optional description
        max_members: Optional member cap

    Returns:
        Immutable Group instance
    """
    return Group(
        uid=uid,
        name=name,
        description=description,
        owner_uid=owner_uid,
        is_active=True,
        max_members=max_members,
        created_at=datetime.now(),
        updated_at=datetime.now(),
        metadata={},
    )
