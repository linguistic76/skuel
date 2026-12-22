"""A nested value reads back through the mapper as its declared type.

A model's records — a goal's milestones, a choice's options, a principle's
expressions and alignment history, a template's offsets — are written by
``to_neo4j_node`` and read by ``from_neo4j_node``.

The round trip is held for every type in ``ENTITY_TYPE_CLASS_MAP``, with every field
that holds records populated from the class's own annotations
(``tests/helpers/entity_samples.py``): every field of the model equals the field it
was built with. So a new entity type, record type or record field is covered without
a new test. ``NOT_COMPARED`` names the fields the comparison leaves out, each with why.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from typing import Any

import pytest

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    to_neo4j_node,
)
from core.models.choice.choice import Choice
from core.models.choice.choice_option import ChoiceOption
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import FeedbackCategory
from core.models.exercises.revised_exercise import FeedbackPoint, RevisedExercise
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from tests.helpers.entity_samples import (
    OWNER,
    fields_holding_records,
    record_field_values,
    required_fields,
)
from tests.helpers.stored_node import STAMPS

#: Fields the round trip does not compare, each with why.
NOT_COMPARED: dict[tuple[type[Entity], str], str] = {}


def _through_the_mapper(entity: Entity) -> Entity:
    model = type(entity)
    return from_neo4j_node(to_neo4j_node(entity, model), model)


_PATHS: dict[str, Callable[[Entity], Entity]] = {
    "mapper": _through_the_mapper,
}

_EVERY_TYPE_AND_PATH = pytest.mark.parametrize(
    ("model", "path"),
    [(model, path) for model in ENTITY_TYPE_CLASS_MAP.values() for path in _PATHS],
    ids=[f"{et.value}-{path}" for et in ENTITY_TYPE_CLASS_MAP for path in _PATHS],
)


def _entity(model: type[Entity], records: dict[str, Any]) -> Entity:  # boundary: kwargs
    entity_type = next(et for et, cls in ENTITY_TYPE_CLASS_MAP.items() if cls is model)
    return model(**required_fields(entity_type, model), **records)


def _differing_fields(  # boundary: each field's two values, of the field's own type
    built: Entity, back: Entity
) -> dict[str, tuple[Any, Any]]:
    """Each compared field ``back`` holds another value for, with both values."""
    return {
        field.name: (getattr(built, field.name), getattr(back, field.name))
        for field in dataclasses.fields(built)
        if (type(built), field.name) not in NOT_COMPARED
        and getattr(built, field.name) != getattr(back, field.name)
    }


def test_the_class_map_names_every_entity_type() -> None:
    assert set(ENTITY_TYPE_CLASS_MAP) == set(EntityType)


def test_some_types_hold_records() -> None:
    """The parametrisation below is not vacuous: these types populate a record field."""
    holding = {
        model.__name__ for model in ENTITY_TYPE_CLASS_MAP.values() if fields_holding_records(model)
    }
    assert {"Goal", "Choice", "Principle", "GoalTemplate", "ChoiceTemplate"} <= holding
    assert {"PrincipleTemplate", "TaskTemplate", "RevisedExercise"} <= holding


@_EVERY_TYPE_AND_PATH
def test_every_field_survives_with_each_record_field_populated(
    model: type[Entity], path: str
) -> None:
    built = _entity(model, record_field_values(model))

    back = _PATHS[path](built)

    assert type(back) is model
    assert _differing_fields(built, back) == {}


@_EVERY_TYPE_AND_PATH
def test_a_record_given_only_what_it_requires_survives(model: type[Entity], path: str) -> None:
    """Its dates are ``None`` and its collections empty, before and after."""
    built = _entity(model, record_field_values(model, sparse=True))

    back = _PATHS[path](built)

    assert _differing_fields(built, back) == {}


@_EVERY_TYPE_AND_PATH
def test_empty_record_fields_survive(model: type[Entity], path: str) -> None:
    built = _entity(model, {})

    back = _PATHS[path](built)

    assert _differing_fields(built, back) == {}
    for name in fields_holding_records(model):
        assert getattr(back, name) in ((), None)


@pytest.mark.parametrize("path", _PATHS)
def test_a_milestones_dates_and_knowledge_uids_survive(path: str) -> None:
    milestone = Milestone(
        uid="m1",
        title="First",
        required_knowledge_uids=("ku.a.one", "ku.a.two"),
        unlocked_knowledge_uids=("ku.b.one", "ku.b.two", "ku.b.three"),
    )
    undated = dataclasses.replace(milestone, uid="m2")
    goal = Goal(uid="goal.probe", title="Probe", user_uid=OWNER, milestones=(milestone, undated))

    back = _PATHS[path](goal)

    assert isinstance(back, Goal)
    assert back.milestones == (milestone, undated)
    for read in back.milestones:
        assert type(read) is Milestone
        assert read.target_date is None
        assert read.achieved_date is None
        assert read.required_knowledge_uids == ("ku.a.one", "ku.a.two")
        assert read.unlocked_knowledge_uids == ("ku.b.one", "ku.b.two", "ku.b.three")


@pytest.mark.parametrize("path", _PATHS)
def test_an_options_dependencies_and_tags_survive(path: str) -> None:
    option = ChoiceOption(
        uid="o1", title="Stay", dependencies=("goal.a", "goal.b"), tags=("near", "cheap")
    )
    bare = ChoiceOption(uid="o2", title="Go")
    choice = Choice(uid="choice.probe", title="Probe", user_uid=OWNER, options=(option, bare))

    back = _PATHS[path](choice)

    assert isinstance(back, Choice)
    assert back.options == (option, bare)
    assert type(back.options[0]) is ChoiceOption
    assert back.options[0].dependencies == ("goal.a", "goal.b")
    assert back.options[0].tags == ("near", "cheap")
    assert back.options[1].dependencies == ()
    assert back.options[1].tags == ()


def test_revised_exercise_empty_feedback_points_reads_as_tuple() -> None:
    stored = {
        "uid": "re.probe",
        "title": "Probe",
        "user_uid": OWNER,
        "entity_type": EntityType.REVISED_EXERCISE.value,
        "feedback_points": [],
        **STAMPS,
    }

    read = from_neo4j_node(stored, RevisedExercise)

    assert read.feedback_points == ()
    assert isinstance(read.feedback_points, tuple)


def test_revised_exercise_feedback_points_reads_typed_json_and_refuses_plain_strings() -> None:
    base = {
        "uid": "re.probe",
        "title": "Probe",
        "user_uid": OWNER,
        "entity_type": EntityType.REVISED_EXERCISE.value,
        **STAMPS,
    }
    typed_stored = {
        **base,
        "feedback_points": json.dumps([{"category": "depth", "detail": "Explore further."}]),
    }

    read = from_neo4j_node(typed_stored, RevisedExercise)

    assert read.feedback_points == (
        FeedbackPoint(category=FeedbackCategory.DEPTH, detail="Explore further."),
    )
    assert read.feedback_points[0].category is FeedbackCategory.DEPTH

    plain_stored = {**base, "feedback_points": json.dumps(["Plain text feedback"])}
    with pytest.raises(UnreadableStoredValueError):
        from_neo4j_node(plain_stored, RevisedExercise)
