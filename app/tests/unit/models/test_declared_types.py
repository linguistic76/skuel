"""``field_types`` resolves a dataclass's annotations, and ``without_none`` splits a union.

``field_types`` (``core/models/declared_types.py``) is the one resolution of a
dataclass's annotations, used by the persistence mapper. Every class the mapper is
handed, and every dataclass its fields reach, resolves; a class that does not is
refused by name. The mapper's reads of each type are held in
``tests/unit/adapters/test_mapper_reads_every_type.py`` and
``test_nested_values_round_trip.py``.
"""

from __future__ import annotations

import dataclasses
import typing
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from typing import Any, NamedTuple

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from adapters.persistence.neo4j.stored_value_census_backend import mapper_readers
from core.models.choice.choice_option import ChoiceOption
from core.models.declared_types import UnresolvedAnnotationError, field_types, without_none
from core.models.dto_helpers import dto_to_dict
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.models.principle.principle_types import AlignmentAssessment, PrincipleExpression
from core.models.templates.relative_offset import RelativeOffset
from tests.helpers.production_backends import build_production_backends

# ============================================================================
# Annotations resolve
# ============================================================================


def _classes_the_mapper_is_handed() -> list[type]:
    """Every class a backend reads nodes as, every entity type's class, and the base."""
    readers = {cls for _, cls in mapper_readers(build_production_backends(object()).values())}
    return sorted(readers | set(ENTITY_TYPE_CLASS_MAP.values()) | {Entity}, key=_name)


def _name(cls: type) -> str:
    return cls.__name__


def _dataclasses_in(declared: Any) -> set[type]:  # boundary: an annotation
    if isinstance(declared, type) and dataclasses.is_dataclass(declared):
        return {declared}
    return {found for arg in typing.get_args(declared) for found in _dataclasses_in(arg)}


def _reached_from(cls: type, seen: set[type]) -> set[type]:
    """``cls`` and every dataclass its field annotations reach, to any depth."""
    if cls in seen:
        return seen
    seen.add(cls)
    for declared in typing.get_type_hints(cls).values():
        for nested in _dataclasses_in(declared):
            _reached_from(nested, seen)
    return seen


def _every_class_the_mapper_reads() -> list[type]:
    reached: set[type] = set()
    for cls in _classes_the_mapper_is_handed():
        try:
            _reached_from(cls, reached)
        except NameError:
            reached.add(cls)  # the parametrised test below names it
    return sorted(reached, key=_name)


def test_the_mapper_is_handed_classes_that_hold_records() -> None:
    """The census below is not vacuous: it reaches the nested record types."""
    handed = set(_classes_the_mapper_is_handed())
    reached = set(_every_class_the_mapper_reads())

    assert {Goal, Entity} <= handed
    assert len(handed) >= 30
    assert {Milestone, ChoiceOption, AlignmentAssessment, PrincipleExpression} <= reached - handed
    assert RelativeOffset in reached


@pytest.mark.parametrize("cls", _every_class_the_mapper_reads(), ids=_name)
def test_every_class_the_mapper_reads_resolves_its_annotations(cls: type) -> None:
    hints = typing.get_type_hints(cls)

    assert {field.name for field in dataclasses.fields(cls)} <= set(hints)
    assert field_types(cls) == hints


def _unresolved_class() -> type:
    """A dataclass whose annotation names something its module does not hold."""
    return dataclasses.make_dataclass(
        "Unresolved", [("uid", str), ("when", "NotImportedAtRuntime | None", None)]
    )


def test_a_class_whose_annotations_do_not_resolve_is_refused_by_name() -> None:
    cls = _unresolved_class()

    with pytest.raises(UnresolvedAnnotationError) as refusal:
        field_types(cls)

    assert refusal.value.cls is cls
    assert refusal.value.name == "NotImportedAtRuntime"
    assert "Unresolved" in str(refusal.value)
    assert "NotImportedAtRuntime" in str(refusal.value)


def test_the_mapper_refuses_a_class_whose_annotations_do_not_resolve() -> None:
    """Neither read nor write treats its fields as untyped."""
    cls = _unresolved_class()

    with pytest.raises(UnresolvedAnnotationError, match="NotImportedAtRuntime"):
        from_neo4j_node({"uid": "u1", "when": "2027-01-02"}, cls)
    with pytest.raises(UnresolvedAnnotationError, match="NotImportedAtRuntime"):
        to_neo4j_node(cls(uid="u1"), cls)


def test_an_unresolved_annotation_is_no_data_conversion_error() -> None:
    """A reader that answers a conversion error as an unreadable value lets this one past."""
    assert not issubclass(UnresolvedAnnotationError, ValueError | TypeError | AttributeError)


# ============================================================================
# without_none
# ============================================================================


class _Colour(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass(frozen=True)
class _Leaf:
    uid: str


def test_without_none_takes_none_out_of_a_union_and_says_whether_it_was_there() -> None:
    assert without_none(int | str) == (int | str, False)
    assert without_none(int | str | None) == (int | str | None, True)
    assert without_none(_Leaf | None) == (_Leaf, True)
    assert without_none(_Leaf) == (_Leaf, False)


# ============================================================================
# dto_to_dict
# ============================================================================


class _Span(NamedTuple):
    start: date
    end: date


@dataclass
class _Holder:
    uid: str
    spans: list[_Span]
    notes: dict[str, Any]  # boundary: a free-form dictionary
    pair: tuple[_Colour, time]


def test_a_dictionary_writes_what_its_collections_hold_in_json_form() -> None:
    holder = _Holder(
        uid="h1",
        spans=[_Span(date(2027, 1, 2), date(2027, 1, 3))],
        notes={
            "seen": datetime(2027, 1, 2, 3, 4, 5),
            "kind": _Colour.BLUE,
            "depth": [{"on": date(2027, 2, 1)}],
        },
        pair=(_Colour.RED, time(9, 30)),
    )

    assert dto_to_dict(holder, enum_fields=[]) == {
        "uid": "h1",
        "spans": [("2027-01-02", "2027-01-03")],
        "notes": {"seen": "2027-01-02T03:04:05", "kind": "blue", "depth": [{"on": "2027-02-01"}]},
        "pair": ("red", "09:30:00"),
    }
    assert holder.spans == [_Span(date(2027, 1, 2), date(2027, 1, 3))]
    assert holder.notes["kind"] is _Colour.BLUE
