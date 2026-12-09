"""``read_as`` reads plain data as a declared type, and ``field_types`` resolves it.

``read_as`` (``core/models/declared_types.py``) is the one reader of plain data
— what ``asdict`` and a JSON decode produce — into the type a dataclass field
declares. These hold its rules one at a time; the every-type round trip is
``test_nested_values_round_trip.py``.

``field_types`` is the one resolution of a dataclass's annotations, shared with
the persistence mapper. Every class the mapper is handed, and every dataclass
its fields reach, resolves; a class that does not is refused by name.
"""

from __future__ import annotations

import copy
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
from core.models.declared_types import (
    UnresolvedAnnotationError,
    field_types,
    read_as,
    record_fields,
    without_none,
)
from core.models.dto_helpers import dto_to_dict, ensure_list_field
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.principle_enums import AlignmentLevel
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.models.goal.milestone import Milestone
from core.models.principle.principle_types import AlignmentAssessment, PrincipleExpression
from core.models.templates.relative_offset import RelativeOffset
from tests.helpers.entity_samples import OWNER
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
# read_as
# ============================================================================


class _Colour(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass(frozen=True)
class _Leaf:
    uid: str
    day: date | None = None
    at: datetime | None = None
    hour: time | None = None
    colour: _Colour = _Colour.RED
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Tree:
    uid: str
    leaves: tuple[_Leaf, ...] = ()
    first: _Leaf | None = None
    pair: tuple[int, _Colour] | None = None
    either: int | str = 0


def test_a_mapping_is_read_as_its_dataclass_with_every_value_typed() -> None:
    plain = {
        "uid": "t1",
        "leaves": [
            {
                "uid": "l1",
                "day": "2027-01-02",
                "at": "2027-01-02T03:04:05",
                "hour": "09:30:00",
                "colour": "blue",
                "labels": ["a", "b"],
            }
        ],
        "first": {"uid": "l2"},
        "pair": [3, "BLUE"],
    }
    held = copy.deepcopy(plain)

    tree = read_as(plain, _Tree)

    assert tree == _Tree(
        uid="t1",
        leaves=(
            _Leaf(
                uid="l1",
                day=date(2027, 1, 2),
                at=datetime(2027, 1, 2, 3, 4, 5),
                hour=time(9, 30),
                colour=_Colour.BLUE,
                labels=("a", "b"),
            ),
        ),
        first=_Leaf(uid="l2"),
        pair=(3, _Colour.BLUE),
    )
    assert type(tree.leaves) is tuple
    assert type(tree.leaves[0].labels) is tuple
    assert plain == held


def test_the_input_holds_the_same_objects_afterwards() -> None:
    labels = ["a"]
    leaf = {"uid": "l1", "labels": labels}
    leaves = [leaf]
    plain = {"uid": "t1", "leaves": leaves}

    read_as(plain, _Tree)

    assert plain == {"uid": "t1", "leaves": [{"uid": "l1", "labels": ["a"]}]}
    assert plain["leaves"] is leaves
    assert leaves[0] is leaf
    assert leaf["labels"] is labels


def test_a_value_that_is_already_the_declared_type_is_the_same_object() -> None:
    leaf = _Leaf(uid="l1", day=date(2027, 1, 2))
    day = date(2027, 1, 2)

    assert read_as(leaf, _Leaf) is leaf
    assert read_as(leaf, _Leaf | None) is leaf
    assert read_as((leaf,), tuple[_Leaf, ...])[0] is leaf
    assert read_as(day, date) is day
    assert read_as(_Colour.BLUE, _Colour) is _Colour.BLUE


def test_none_is_read_where_the_type_allows_it() -> None:
    assert read_as(None, _Leaf | None) is None
    assert read_as(None, date | None) is None
    with pytest.raises(ValueError, match="NoneType is not a _Leaf"):
        read_as(None, _Leaf)
    with pytest.raises(ValueError, match="item 0: NoneType is not a _Leaf"):
        read_as([None], tuple[_Leaf, ...])


def test_an_absent_key_takes_the_fields_default_and_a_required_one_is_refused() -> None:
    assert read_as({"uid": "l1"}, _Leaf) == _Leaf(uid="l1")
    with pytest.raises(ValueError, match=r"_Leaf\.uid: absent, and the field requires a value"):
        read_as({"day": "2027-01-02"}, _Leaf)


def test_a_none_the_field_cannot_hold_takes_the_default() -> None:
    read = read_as({"uid": "l1", "colour": None, "labels": None, "day": None}, _Leaf)

    assert read == _Leaf(uid="l1")
    with pytest.raises(ValueError, match=r"_Leaf\.uid: None, and the field requires a value"):
        read_as({"uid": None}, _Leaf)


def test_a_key_that_names_no_field_is_not_read() -> None:
    assert read_as({"uid": "l1", "retired_key": 1}, _Leaf) == _Leaf(uid="l1")


@pytest.mark.parametrize("spelling", ["blue", "BLUE", "Blue"])
def test_an_enum_is_read_by_the_shared_enum_rule(spelling: str) -> None:
    assert read_as(spelling, _Colour) is _Colour.BLUE


def test_a_value_that_names_no_member_is_refused() -> None:
    with pytest.raises(ValueError, match="'green' is not a _Colour value"):
        read_as("green", _Colour)


def test_a_date_field_takes_the_day_of_a_datetime() -> None:
    assert read_as("2027-01-02T09:00:00", date) == date(2027, 1, 2)
    assert type(read_as(datetime(2027, 1, 2, 9), date)) is date
    assert read_as(datetime(2027, 1, 2, 9), date) == date(2027, 1, 2)


def test_text_is_never_read_as_a_tuple_of_its_characters() -> None:
    with pytest.raises(ValueError, match="str is not a tuple"):
        read_as('[{"uid": "l1"}]', tuple[_Leaf, ...])
    with pytest.raises(ValueError, match=r"_Leaf\.labels: str is not a tuple"):
        read_as({"uid": "l1", "labels": "ab"}, _Leaf)


def test_a_value_that_is_no_record_is_refused_naming_where() -> None:
    with pytest.raises(ValueError, match=r"_Tree\.leaves: item 1: str is not a _Leaf"):
        read_as({"uid": "t1", "leaves": [{"uid": "l1"}, "["]}, _Tree)
    with pytest.raises(ValueError, match=r"_Tree\.leaves: item 0: _Leaf\.day: Invalid isoformat"):
        read_as({"uid": "t1", "leaves": [{"uid": "l1", "day": "soon"}]}, _Tree)


def test_a_tuple_of_fixed_length_is_read_by_position() -> None:
    assert read_as([1, "red"], tuple[int, _Colour]) == (1, _Colour.RED)
    with pytest.raises(ValueError, match="3 items are not the 2 the tuple declares"):
        read_as([1, "red", 2], tuple[int, _Colour])


def test_a_union_of_several_types_reads_its_value_as_it_is() -> None:
    assert read_as({"uid": "t1", "either": "seven"}, _Tree).either == "seven"
    assert without_none(int | str) == (int | str, False)
    assert without_none(int | str | None) == (int | str | None, True)
    assert without_none(_Leaf | None) == (_Leaf, True)
    assert without_none(_Leaf) == (_Leaf, False)


def test_record_fields_are_the_fields_that_declare_records() -> None:
    assert set(record_fields(_Tree)) == {"leaves", "first"}
    assert record_fields(_Leaf) == {}
    assert set(record_fields(Goal)) == {"milestones"}


def test_principles_stored_record_reads_as_its_assessment() -> None:
    entry = AlignmentAssessment(
        assessed_date=date(2026, 9, 12),
        alignment_level=AlignmentLevel.ALIGNED,
        evidence="Held the line",
        kind="reflection",
    )

    assert read_as(entry.to_record(), AlignmentAssessment) == entry
    assert read_as({"context": "work", "behavior": "listen"}, PrincipleExpression) == (
        PrincipleExpression(context="work", behavior="listen")
    )


# ============================================================================
# from_dto and a node's stored list
# ============================================================================


def test_from_dto_refuses_a_value_no_record_can_be_read_from() -> None:
    dto = GoalDTO(uid="goal.probe", title="Probe", user_uid=OWNER, milestones=["[", "{"])  # type: ignore[list-item]  # the refused shape

    with pytest.raises(ValueError, match=r"Goal\.milestones: item 0: str is not a Milestone"):
        Goal.from_dto(dto)


def test_a_stored_json_list_is_decoded_and_never_split_into_characters() -> None:
    data: dict[str, object] = {
        "records": '[{"uid": "m1"}]',
        "lone": '{"uid": "m1"}',
        "empty": "",
        "absent": None,
        "held": ("a", "b"),
    }
    for name in [*data, "missing"]:
        ensure_list_field(data, name)

    assert data == {
        "records": [{"uid": "m1"}],
        "lone": [{"uid": "m1"}],
        "empty": [],
        "absent": [],
        "held": ["a", "b"],
    }


def test_stored_text_that_is_not_json_is_refused() -> None:
    with pytest.raises(ValueError, match="Field 'milestones': stored text is not JSON"):
        ensure_list_field({"milestones": "[{"}, "milestones")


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
