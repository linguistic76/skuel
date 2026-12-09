"""A nested value reads as its declared type whichever path builds the model.

A model's records — a goal's milestones, a choice's options, a principle's
expressions and alignment history, a template's offsets — reach it five ways:

- the mapper: ``to_neo4j_node`` then ``from_neo4j_node``;
- the DTO: ``to_dto`` then ``from_dto``;
- the DTO's dictionary through JSON: ``to_dto``, ``to_dict``, a JSON encode and
  decode, ``from_dict``, ``from_dto``;
- the ``Entity.from_dto`` dispatch;
- a node's stored properties through the DTO: ``to_neo4j_node``, ``from_dict``,
  ``from_dto`` — what a search or a date-range read hands a service.

Each path is held for every type in ``ENTITY_TYPE_CLASS_MAP``, with every field
that holds records populated from the class's own annotations
(``tests/helpers/entity_samples.py``): every field of the model equals the field
it was built with. So a new entity type, record type or record field is covered
without a new test. ``Entity._from_dto`` reads a record field through ``read_as``
(``core/models/declared_types.py``); a field whose declared type holds a
dataclass that ``read_as`` is not applied to is named in ``NOT_READ_AS_RECORDS``
with why, and no other may exist. ``NOT_COMPARED`` names the fields the
comparison leaves out, each with why.
"""

from __future__ import annotations

import copy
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
from core.models.declared_types import record_fields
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

#: Fields whose declared type holds a dataclass but is no record type ``read_as``
#: reads (a dataclass, an optional dataclass, a tuple of dataclasses), each with why.
NOT_READ_AS_RECORDS: dict[tuple[type[Entity], str], str] = {}

#: Fields the round trip does not compare, each with why.
NOT_COMPARED: dict[tuple[type[Entity], str], str] = {
    **NOT_READ_AS_RECORDS,
}


def _through_the_mapper(entity: Entity) -> Entity:
    model = type(entity)
    return from_neo4j_node(to_neo4j_node(entity, model), model)


def _through_the_dto(entity: Entity) -> Entity:
    return type(entity).from_dto(entity.to_dto())


def _through_the_dictionary_and_json(entity: Entity) -> Entity:
    dto = entity.to_dto()
    decoded = json.loads(json.dumps(dto.to_dict()))
    return type(entity).from_dto(type(dto).from_dict(decoded))


def _through_the_dispatch(entity: Entity) -> Entity:
    return Entity.from_dto(entity.to_dto())


def _through_stored_properties_and_the_dto(entity: Entity) -> Entity:
    model = type(entity)
    stored = to_neo4j_node(entity, model)
    return model.from_dto(type(entity.to_dto()).from_dict(stored))


_PATHS: dict[str, Callable[[Entity], Entity]] = {
    "mapper": _through_the_mapper,
    "dto": _through_the_dto,
    "dictionary-and-json": _through_the_dictionary_and_json,
    "dispatch": _through_the_dispatch,
    "stored-properties-and-dto": _through_stored_properties_and_the_dto,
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


@pytest.mark.parametrize("model", ENTITY_TYPE_CLASS_MAP.values(), ids=lambda m: m.__name__)
def test_every_field_holding_a_dataclass_is_read_as_its_records(model: type[Entity]) -> None:
    unread = set(fields_holding_records(model)) - set(record_fields(model))
    named = {name for (cls, name) in NOT_READ_AS_RECORDS if cls is model}

    assert unread == named, (
        f"{model.__name__}: {sorted(unread - named)} hold a dataclass that read_as is not "
        f"applied to; {sorted(named - unread)} are named in NOT_READ_AS_RECORDS and are read"
    )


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
    for name in record_fields(model):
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


@pytest.mark.parametrize("model", ENTITY_TYPE_CLASS_MAP.values(), ids=lambda m: m.__name__)
def test_from_dto_leaves_the_dto_holding_what_it_held(model: type[Entity]) -> None:
    built = _entity(model, record_field_values(model))
    dto = type(built.to_dto()).from_dict(json.loads(json.dumps(built.to_dto().to_dict())))
    held = copy.deepcopy(vars(dto))

    model.from_dto(dto)

    assert vars(dto) == held


@pytest.mark.parametrize("model", ENTITY_TYPE_CLASS_MAP.values(), ids=lambda m: m.__name__)
def test_a_populated_dto_dictionary_is_json(model: type[Entity]) -> None:
    built = _entity(model, record_field_values(model))

    payload = built.to_dto().to_dict()

    assert json.loads(json.dumps(payload)).keys() == payload.keys()


def test_revised_exercise_empty_feedback_points_reads_as_tuple() -> None:
    stored = {
        "uid": "re.probe",
        "title": "Probe",
        "user_uid": OWNER,
        "entity_type": EntityType.REVISED_EXERCISE.value,
        "feedback_points": [],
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
