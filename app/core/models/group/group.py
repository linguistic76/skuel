"""
Group Domain Model
===================

A Group represents a teacher-student class (e.g., "Physics 101 - Spring 2026").
Teachers create groups and add students. Groups mediate all teacher-student
relationships — no direct TEACHES relationship.

See: /docs/decisions/ADR-040-teacher-exercise-workflow.md
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from core.utils.timestamp_helpers import now_utc
from core.utils.uid_grammar import hashed_uid


# The default group: one per teacher (the enrollment handler MERGEs the oldest
# admin's), joined by every student who marks a PathStep in progress. Its uid is
# derived from its teacher, so the MERGE finds it again; it is recognised by its
# ``is_default`` property, never by its uid (ADR-088 §7). Its OWNER is read from
# the ``:OWNS`` edge (ADR-013).
def default_group_uid(teacher_uid: str) -> str:
    """The uid of ``teacher_uid``'s default group."""
    return hashed_uid("group", "default", teacher_uid)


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
    created_at: datetime = field(default_factory=now_utc)
    updated_at: datetime = field(default_factory=now_utc)
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_valid(self) -> bool:
        """Check if group has minimum required fields."""
        return bool(self.name and self.owner_uid)

    def get_summary(self) -> str:
        """Get one-line summary of group."""
        status = "active" if self.is_active else "inactive"
        return f"{self.name} ({status})"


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
        created_at=now_utc(),
        updated_at=now_utc(),
        metadata={},
    )
