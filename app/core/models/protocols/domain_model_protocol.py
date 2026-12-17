"""
Domain Model Protocol - Generic Backend Type Safety
===================================================

The structural contract every stored model satisfies: a ``uid`` and the two
timestamps. ``UniversalNeo4jBackend[T]``, ``BaseService`` and the service mixins
bound their model type parameter by it, so a generic operation may read
``entity.uid`` or ``entity.created_at`` on any ``T``.

It is a structural protocol: a frozen dataclass with those three attributes
satisfies it without naming it.

Usage:
    class UniversalNeo4jBackend[T: DomainModelProtocol]:
        async def create(self, entity: T) -> Result[T]:
            entity_uid = entity.uid  # every T has one
"""

from datetime import datetime
from typing import Protocol


class DomainModelProtocol(Protocol):
    """
    Structural protocol for every stored model.

    Required Attributes:
        uid: Unique identifier (e.g., "task_6a0e4c8b2f7d1953", "ku.python.basics")
        created_at: Creation timestamp (non-optional; defaulted via field factory)
        updated_at: Last modification timestamp (non-optional; defaulted via field factory)

    Implementations: every ``Entity`` subclass, and the stored models outside
    ``Entity`` that a ``UniversalNeo4jBackend`` reads (``Group``, ``Askesis``,
    ``HabitCompletion``, ``PrincipleReflection``, ``UserProgress``,
    ``Transcription``).
    """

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
