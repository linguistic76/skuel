"""
Field storage — per-field Neo4j persistence roles on domain dataclasses.
=========================================================================

Most dataclass fields on domain models are stored as Neo4j node properties
(``FieldStorage.STORED``, the default when a field carries no ``storage``
metadata). Some fields live on a model for create-time edge authoring or
read-time graph projection and must never be serialized as node properties:

- ``FieldStorage.CREATE_INPUT`` — create-only input read off the input entity
  so the create primitive writes graph edges; never persisted, never populated
  on read (e.g., ``Task.contributes_to_goal_uids``, ``Task.parent_uid``).
- ``FieldStorage.PROJECTION`` — read-time projection derived from graph edges
  or computed after fetch; never persisted (e.g., ``Task.contributes_to_goal_uid``,
  ``Habit.success_rate``, ``Habit.supports_goal_uid``, ``EntryReport.subject_uid``).
- ``FieldStorage.EDGE_CARRIER`` — dual-role edge-backed field: create-time
  input and read-time projection for the same graph edge; never persisted
  (e.g., ``Task.reinforces_habit_uid``, ``Event.reinforces_habit_uid``).

Declaring the role on the field itself keeps persistence semantics beside the
field declaration and allows per-class distinctions (e.g., ``EntryReport.subject_uid``
is a ``PROJECTION`` while ``ActivityReport.subject_uid`` is ``STORED``).

``Neo4jGenericMapper`` reads these declarations via ``field_storage()`` and
``non_stored_fields()`` on both whole-model writes (``to_neo4j_node``) and
partial updates (``to_neo4j_patch``). The role governs the writers only: a read
builds every field from the row its statement returns, which is how a projection
reaches the model, so a non-stored field declares a default.

See: /docs/architecture/CROSS_DOMAIN_UID_PATTERNS.md
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from enum import StrEnum
from functools import cache
from types import MappingProxyType
from typing import Any, Final

STORAGE_METADATA_KEY: Final = "storage"


class FieldStorage(StrEnum):
    """Persistence role of a dataclass field with respect to Neo4j node properties."""

    STORED = "stored"
    CREATE_INPUT = "create_input"
    PROJECTION = "projection"
    EDGE_CARRIER = "edge_carrier"


CREATE_INPUT_META: Final[Mapping[str, FieldStorage]] = MappingProxyType(
    {STORAGE_METADATA_KEY: FieldStorage.CREATE_INPUT}
)
PROJECTION_META: Final[Mapping[str, FieldStorage]] = MappingProxyType(
    {STORAGE_METADATA_KEY: FieldStorage.PROJECTION}
)
EDGE_CARRIER_META: Final[Mapping[str, FieldStorage]] = MappingProxyType(
    {STORAGE_METADATA_KEY: FieldStorage.EDGE_CARRIER}
)

STAMPED_AT_CREATE_KEY: Final = "stamped_at_create"

#: A stored field whose default is what a create stamps, never what a read answers
#: (``Entity.created_at``, ``Entity.updated_at``). A dataclass default serves both
#: constructing a new model and reading a node that lacks the property; this says the
#: second is no reading: every stored node holds the property, and a node without it
#: is refused by its read and named by the stored-value census.
STAMPED_AT_CREATE_META: Final[Mapping[str, bool]] = MappingProxyType({STAMPED_AT_CREATE_KEY: True})


def is_stamped_at_create(
    dc_field: dataclasses.Field[Any],  # boundary: any dataclass field
) -> bool:
    """Whether a read refuses a node that lacks this field, whatever its default."""
    return dc_field.metadata.get(STAMPED_AT_CREATE_KEY) is True


def field_storage(
    dc_field: dataclasses.Field[Any],  # boundary: any dataclass field
) -> FieldStorage:
    """Return the declared ``FieldStorage`` role of a dataclass field."""
    raw = dc_field.metadata.get(STORAGE_METADATA_KEY, FieldStorage.STORED)
    if not isinstance(raw, FieldStorage):
        raise TypeError(
            f"Field {dc_field.name!r} has invalid {STORAGE_METADATA_KEY!r} metadata "
            f"{raw!r}; expected a FieldStorage member"
        )
    return raw


@cache
def non_stored_fields(entity_class: type) -> frozenset[str]:
    """Field names on ``entity_class`` whose storage role is not ``FieldStorage.STORED``."""
    if not dataclasses.is_dataclass(entity_class):
        raise TypeError(f"{entity_class.__name__} is not a dataclass")
    return frozenset(
        dc_field.name
        for dc_field in dataclasses.fields(entity_class)
        if field_storage(dc_field) is not FieldStorage.STORED
    )


def fields_with_storage(entity_class: type, storage: FieldStorage) -> frozenset[str]:
    """Field names on ``entity_class`` carrying the exact ``storage`` role."""
    if not dataclasses.is_dataclass(entity_class):
        raise TypeError(f"{entity_class.__name__} is not a dataclass")
    return frozenset(
        dc_field.name
        for dc_field in dataclasses.fields(entity_class)
        if field_storage(dc_field) is storage
    )
