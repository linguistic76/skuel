"""
Domain Model Protocol - Generic Backend Type Safety
===================================================

Protocol defining the structural contract for all domain models (Tier 3).

Purpose:
- Enables type-safe generic operations in UniversalNeo4jBackend
- Defines minimum requirements for all domain models
- Allows MyPy to verify domain model operations without concrete types

Design Philosophy (from CLAUDE.md):
"Type errors as teachers, showing us where components don't flow together properly.
By listening to them, we strengthen the core."

This protocol emerged from 700+ MyPy errors in UniversalNeo4jBackend where the
unconstrained generic type T had no guaranteed attributes. Rather than suppressing
errors with type: ignore, we define the actual contract all domain models follow.

Architecture:
    All domain models must:
    1. Have a unique identifier (uid)
    2. Track creation/update timestamps
    3. Provide Neo4j node label via entity_label()
    4. Support DTO conversion (from_dto, to_dto)

Usage:
    # Before (unconstrained generic)
    class UniversalNeo4jBackend(Generic[T]):
        async def create(self, entity: T) -> Result[T]:
            entity_uid = entity.uid  # ❌ Error: "T" has no attribute "uid"

    # After (protocol-constrained generic)
    class UniversalNeo4jBackend(Generic[T: DomainModelProtocol]):
        async def create(self, entity: T) -> Result[T]:
            entity_uid = entity.uid  # ✅ Type-safe!

Implementation Note:
- This is a structural protocol (duck typing)
- Existing domain models automatically satisfy it
- No changes needed to existing models
- Protocol only makes implicit contract explicit

See Also:
- conversion_protocols.py - DTO/Model conversion protocols
- CLAUDE.md §2.4 - Three-Tier Type System
"""

from datetime import datetime
from typing import Any, Protocol, Self


class DomainModelProtocol(Protocol):
    """
    Structural protocol for all domain models (Tier 3).

    Domain models are immutable frozen dataclasses with business logic.
    This protocol defines the minimum contract for generic backend operations.

    Required Attributes:
        uid: Unique identifier (e.g., "task.123", "ku.python.basics")
        created_at: Entity creation timestamp (non-optional; defaulted via field factory)
        updated_at: Last modification timestamp (non-optional; defaulted via field factory)

    Required Class Methods:
        from_dto: Creates domain model from DTO

    Required Instance Methods:
        to_dto: Converts domain model to DTO

    Implementations:
        ALL domain models in core/models/*/
        - Task (task.py)
        - Event (event.py)
        - Habit (habit.py)
        - Goal (goal.py)
        - KnowledgeUnit (ku.py)
        - PathStep (ls.py)
        - LearningPath (lp.py)
        - Expense, Budget, JournalEntry, Choice, Principle, etc.
        Total: ~20 domain models

    Frozen Dataclass Pattern (from CLAUDE.md):
        SKUEL uses frozen dataclasses with kw_only=True to avoid MRO
        field-ordering issues. Timestamps are defaulted via field factory,
        so the fields are non-optional at both static and runtime layers:

        @dataclass(frozen=True, kw_only=True)
        class Entity:
            uid: str
            created_at: datetime = field(default_factory=datetime.now)
            updated_at: datetime = field(default_factory=datetime.now)

        kw_only=True keeps defaulted fields out of the positional-arg order
        across the Entity → UserOwnedEntity/Curriculum hierarchy.

    Example:
        # Type-safe generic backend operation
        def process_entity[T: DomainModelProtocol](entity: T) -> str:
            uid = entity.uid              # ✅ Always present
            timestamp = entity.created_at  # ✅ datetime, never None
            dto = entity.to_dto()          # ✅ Type-safe
            return uid
    """

    # Required attributes (all domain models have these).
    # Declared as read-only properties so frozen dataclasses (which have
    # read-only attributes) qualify as structural subtypes. A bare
    # `uid: str` on a Protocol implies a settable variable, which frozen
    # dataclasses cannot satisfy.
    @property
    def uid(self) -> str: ...

    @property
    def created_at(self) -> datetime: ...

    @property
    def updated_at(self) -> datetime: ...

    # Optional but common attributes
    # Note: Not all models have user_uid (e.g., User itself doesn't)
    # user_uid: UserUID | None

    @classmethod
    def from_dto(cls, dto: Any) -> Self:
        """
        Create immutable domain model from mutable DTO.

        Args:
            dto: DTO instance (any type - typically {EntityName}DTO)

        Returns:
            Immutable domain model instance

        Example:
            task_dto = TaskDTO(uid="task.123", title="Deploy", ...)
            task = Task.from_dto(task_dto)
            # → Task(frozen=True, with business logic)

        See Also:
            DomainModelConvertible protocol in conversion_protocols.py
        """
        ...

    def to_dto(self) -> Any:
        """
        Convert immutable domain model to mutable DTO.

        Returns:
            Mutable DTO instance

        Example:
            task = Task(uid="task.123", ...)
            dto = task.to_dto()  # Returns TaskDTO (mutable)
            dto.title = "Updated"  # ✅ Can modify

        See Also:
            DomainModelConvertible protocol in conversion_protocols.py
        """
        ...
