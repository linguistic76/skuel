"""An entity owns its nested data — independent of its sources and its exports.

Every plain mutable structure an entity holds (``metadata``, ``progress_history``,
``dual_track_checkins``, ``form_schema``, ``scoring_rubric``, ``form_data``,
``structured_learning_objectives``, and any future field whose annotation can
hold plain mutable data) is copied on construction in ``Entity.__post_init__``
and copied again on export in ``domain_to_dto``.

The contract is independence, not deep immutability: nothing a caller holds, and
nothing an exported DTO holds, shares a mutable container with the entity.
``Entity.metadata`` keeps a read-only top-level ``MappingProxyType`` view.
"""

from __future__ import annotations

import dataclasses
import json
import typing
from collections import UserDict
from collections.abc import Mapping
from datetime import date, datetime, time
from types import MappingProxyType, UnionType
from typing import Any, NamedTuple, Union

import pytest
from pydantic_core import to_jsonable_python

from adapters.inbound.boundary import ENTITY_EMBEDDING_FIELDS, jsonable_content
from core.models.askesis.learning_objective import StructuredLearningObjective
from core.models.declared_types import copy_plain_data, plain_data_fields, without_none
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.forms.form_template import FormTemplate
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.models.goal.milestone import Milestone
from core.models.pathways.path_step import PathStep
from tests.helpers.entity_samples import OWNER, required_fields


class _NamedSpan(NamedTuple):
    start: date
    end: date


class _AgeRange(NamedTuple):
    low: int
    high: int


class _TaggedRecord(NamedTuple):
    label: str
    items: list[str]


def _entity_type_of(model: type[Entity]) -> EntityType:
    return next(et for et, cls in ENTITY_TYPE_CLASS_MAP.items() if cls is model)


def _model_and_plain_fields() -> list[tuple[type[Entity], str]]:
    return [
        (model, field_name)
        for model in ENTITY_TYPE_CLASS_MAP.values()
        for field_name in plain_data_fields(model)
    ]


def _pair_id(pair: tuple[type[Entity], str]) -> str:
    return f"{pair[0].__name__}.{pair[1]}"


def _is_tuple_field(model: type[Entity], field_name: str) -> bool:
    hints = typing.get_type_hints(model)
    target, _ = without_none(hints[field_name])
    return typing.get_origin(target) is tuple


def _nested_dict() -> dict[str, Any]:  # boundary: arbitrary nested plain data
    return {
        "k": [1, {"inner": ["a"]}],
        "top": "orig",
    }


def _sample_for_entity(model: type[Entity], field_name: str) -> Any:  # boundary: plain field value
    if _is_tuple_field(model, field_name):
        return (_nested_dict(),)
    return _nested_dict()


def _sample_for_dto(model: type[Entity], field_name: str) -> Any:  # boundary: plain field value
    if _is_tuple_field(model, field_name):
        return [_nested_dict()]
    return _nested_dict()


def _mutate_plain(value: Any) -> None:  # boundary: arbitrary nested plain data
    """Mutate ``value`` at both the top level and every nested dict/list."""
    if isinstance(value, dict):
        value["top"] = "changed"
        value["added"] = True
        value["k"].append(99)
        value["k"][1]["inner"].append("z")
        value["k"][1]["extra"] = 1
    elif isinstance(value, list):
        entry = value[0]
        _mutate_plain(entry)
        value.append({"top": "appended"})
    elif isinstance(value, tuple):
        _mutate_plain(value[0])
    else:
        raise AssertionError(f"Unexpected mutable sample type: {type(value).__name__}")


def _build_entity(model: type[Entity], **extra: Any) -> Entity:  # boundary: kwargs
    return model(**required_fields(_entity_type_of(model), model), **extra)


# ============================================================================
# copy_plain_data
# ============================================================================


def test_copy_plain_data_copies_mappings_lists_sets_and_tuples_recursively() -> None:
    inner_list = ["a"]
    inner_dict = {"deep": inner_list}
    proxy = MappingProxyType({"nested": [1, inner_dict]})
    user_mapping = UserDict({"items": [1, 2]})
    labels = {"alpha", "beta"}
    source: dict[str, Any] = {  # boundary: heterogeneous nested plain-data fixture
        "proxy": proxy,
        "user_mapping": user_mapping,
        "labels": labels,
        "tuple": ({"items": [10, 20]}, MappingProxyType({"flag": [True]})),
        "list": [{"k": [1]}],
    }

    copied = copy_plain_data(source)

    assert copied == {
        "proxy": {"nested": [1, {"deep": ["a"]}]},
        "user_mapping": {"items": [1, 2]},
        "labels": {"alpha", "beta"},
        "tuple": ({"items": [10, 20]}, {"flag": [True]}),
        "list": [{"k": [1]}],
    }
    assert type(copied["proxy"]) is dict
    assert type(copied["user_mapping"]) is dict
    assert type(copied["labels"]) is set
    assert type(copied["tuple"][1]) is dict
    assert copied is not source
    assert copied["proxy"]["nested"] is not proxy["nested"]
    assert copied["proxy"]["nested"][1] is not inner_dict
    assert copied["proxy"]["nested"][1]["deep"] is not inner_list
    assert copied["user_mapping"]["items"] is not user_mapping["items"]
    assert copied["labels"] is not labels
    assert copied["tuple"][0] is not source["tuple"][0]
    assert copied["tuple"][0]["items"] is not source["tuple"][0]["items"]
    assert copied["list"] is not source["list"]
    assert copied["list"][0] is not source["list"][0]

    inner_list.append("mutated")
    user_mapping["extra"] = [99]
    user_mapping["items"].append(3)
    labels.add("gamma")
    source["tuple"][0]["items"].append(30)
    source["list"].append({"k": [2]})

    assert copied["proxy"]["nested"][1]["deep"] == ["a"]
    assert copied["user_mapping"] == {"items": [1, 2]}
    assert copied["labels"] == {"alpha", "beta"}
    assert copied["tuple"][0]["items"] == [10, 20]
    assert copied["list"] == [{"k": [1]}]


def test_copy_plain_data_leaves_dates_enums_dataclasses_and_namedtuples_unchanged() -> None:
    day = date(2026, 12, 1)
    instant = datetime(2026, 12, 1, 9, 30)
    hour = time(9, 30)
    status = EntityStatus.ACTIVE
    milestone = Milestone(uid="m1", title="First", target_date=day)
    span = _NamedSpan(start=day, end=date(2026, 12, 2))
    source = {
        "day": day,
        "instant": instant,
        "hour": hour,
        "status": status,
        "milestone": milestone,
        "span": span,
        "tuple": (milestone, day, status),
    }

    copied = copy_plain_data(source)

    assert copied is not source
    assert copied["day"] is day
    assert copied["instant"] is instant
    assert copied["hour"] is hour
    assert copied["status"] is status
    assert copied["milestone"] is milestone
    assert copied["span"] is span
    assert copied["tuple"][0] is milestone
    assert copied["tuple"][1] is day
    assert copied["tuple"][2] is status


# ============================================================================
# Structural coverage over ENTITY_TYPE_CLASS_MAP
# ============================================================================


def _annotation_may_hold_mutable(declared: Any) -> bool:  # boundary: resolved field annotation
    """Independent check of whether an annotation names a mutable container or Any/object."""
    if declared in (Any, object, dict, list, set):
        return True
    if isinstance(declared, type) and issubclass(declared, Mapping):
        return True
    origin = typing.get_origin(declared)
    if origin in (dict, list, set) or (isinstance(origin, type) and issubclass(origin, Mapping)):
        return True
    if origin in (Union, UnionType, tuple):
        args = typing.get_args(declared)
        if origin is tuple and not args:
            return True
        return any(_annotation_may_hold_mutable(arg) for arg in args if arg is not ...)
    return False


def test_plain_data_fields_names_every_expected_mutable_field() -> None:
    """The parametrisation covers metadata on every entity plus the exact complete mutable set."""
    expected_non_metadata: dict[str, set[str]] = {
        "Goal": {"progress_history", "dual_track_checkins"},
        "Habit": {"dual_track_checkins"},
        "Principle": {"dual_track_checkins"},
        "PathStep": {"structured_learning_objectives"},
        "LearningPath": {"structured_learning_objectives"},
        "Exercise": {"structured_learning_objectives", "form_schema", "scoring_rubric"},
        "FormTemplate": {"form_schema"},
        "FormSubmission": {"form_data"},
    }
    observed_non_metadata: dict[str, set[str]] = {}
    for model in ENTITY_TYPE_CLASS_MAP.values():
        selected = set(plain_data_fields(model))
        hints = typing.get_type_hints(model)
        independent = {
            field.name
            for field in dataclasses.fields(model)
            if _annotation_may_hold_mutable(hints[field.name])
        }
        assert "metadata" in selected
        assert selected == independent, f"{model.__name__}: {selected} != {independent}"
        others = selected - {"metadata"}
        if others:
            observed_non_metadata[model.__name__] = others

    assert observed_non_metadata == expected_non_metadata


@pytest.mark.parametrize(
    ("model", "field_name"),
    _model_and_plain_fields(),
    ids=[_pair_id(pair) for pair in _model_and_plain_fields()],
)
def test_source_edits_at_construction_do_not_change_entity(
    model: type[Entity], field_name: str
) -> None:
    source = _sample_for_entity(model, field_name)
    expected = copy_plain_data(source)

    entity = _build_entity(model, **{field_name: source})
    _mutate_plain(source)

    assert copy_plain_data(getattr(entity, field_name)) == expected


@pytest.mark.parametrize(
    ("model", "field_name"),
    _model_and_plain_fields(),
    ids=[_pair_id(pair) for pair in _model_and_plain_fields()],
)
def test_dto_source_edits_after_from_dto_do_not_change_entity(
    model: type[Entity], field_name: str
) -> None:
    dto_class = type(_build_entity(model).to_dto())
    source = _sample_for_dto(model, field_name)
    expected = copy_plain_data(tuple(source) if isinstance(source, list) else source)
    dto_kwargs = {
        **required_fields(_entity_type_of(model), model),
        "entity_type": _entity_type_of(model),
        field_name: source,
    }
    dto = dto_class(**dto_kwargs)

    entity = model.from_dto(dto)
    _mutate_plain(getattr(dto, field_name))

    assert copy_plain_data(getattr(entity, field_name)) == expected


@pytest.mark.parametrize(
    ("model", "field_name"),
    _model_and_plain_fields(),
    ids=[_pair_id(pair) for pair in _model_and_plain_fields()],
)
def test_exported_dto_edits_do_not_change_entity(model: type[Entity], field_name: str) -> None:
    source = _sample_for_entity(model, field_name)
    entity = _build_entity(model, **{field_name: source})
    before = copy_plain_data(getattr(entity, field_name))

    dto = entity.to_dto()
    _mutate_plain(getattr(dto, field_name))

    assert copy_plain_data(getattr(entity, field_name)) == before


# ============================================================================
# Metadata view, FormTemplate list input, dataclasses.replace
# ============================================================================


def test_metadata_keeps_read_only_top_level_view_and_replace_copies_independently() -> None:
    source = {"k": [1, 2]}
    goal = Goal(uid="goal.meta", title="Meta", user_uid=OWNER, metadata=source)

    assert isinstance(goal.metadata, MappingProxyType)
    with pytest.raises(TypeError):
        goal.metadata["new"] = 1  # type: ignore[index]

    cloned = dataclasses.replace(goal, title="Cloned")
    assert isinstance(cloned.metadata, MappingProxyType)
    assert cloned.metadata["k"] is not goal.metadata["k"]


def test_form_template_owns_list_form_schema_input() -> None:
    options = ["a", "b"]
    spec = {"name": "q1", "type": "select", "label": "Q1", "options": options}
    schema_list = [spec]

    template = FormTemplate(uid="ft.own", title="Owned", form_schema=schema_list)  # type: ignore[arg-type]
    options.append("c")
    spec["label"] = "Mutated"
    schema_list.append({"name": "q2", "type": "text"})

    assert template.form_schema == (
        {"name": "q1", "type": "select", "label": "Q1", "options": ["a", "b"]},
    )


def test_structured_learning_objective_rubric_is_isolated_on_construction_and_export() -> None:
    rubric = {"surface": "recall", "deep": "apply"}
    objective = StructuredLearningObjective(statement="Explain", depth_levels=rubric)
    step = PathStep(
        uid="ps.rubric",
        title="Rubric Step",
        structured_learning_objectives=(objective,),
    )

    rubric["deep"] = "mutated-source"
    objective.depth_levels["deep"] = "mutated-objective"
    assert step.structured_learning_objectives[0].depth_levels == {
        "surface": "recall",
        "deep": "apply",
    }

    dto = step.to_dto()
    dto.structured_learning_objectives[0].depth_levels["deep"] = "mutated-dto"
    assert step.structured_learning_objectives[0].depth_levels == {
        "surface": "recall",
        "deep": "apply",
    }
    assert json.loads(json.dumps(step.to_dto().to_dict()))["structured_learning_objectives"] == [
        {
            "statement": "Explain",
            "assessment_type": "conceptual",
            "evidence_markers": [],
            "depth_levels": {"surface": "recall", "deep": "apply"},
            "ku_uid": None,
        }
    ]


def test_goal_metadata_detaches_sets_and_non_dict_mappings() -> None:
    labels = {"focus", "health"}
    nested_mapping = UserDict({"notes": ["a"]})
    goal = Goal(
        uid="goal.containers",
        title="Containers",
        user_uid=OWNER,
        metadata={"labels": labels, "nested": nested_mapping},
    )

    labels.add("mutated")
    nested_mapping["notes"].append("b")
    nested_mapping["extra"] = ["z"]
    assert goal.metadata["labels"] == {"focus", "health"}
    assert goal.metadata["nested"] == {"notes": ["a"]}

    dto = goal.to_dto()
    dto.metadata["labels"].add("from-dto")
    dto.metadata["nested"]["notes"].append("c")
    assert goal.metadata["labels"] == {"focus", "health"}
    assert goal.metadata["nested"] == {"notes": ["a"]}


def test_top_level_tuple_subclass_becomes_mutable_list_on_dto_export() -> None:
    step = PathStep(
        uid="ps.age",
        title="Age Range",
        target_age_range=_AgeRange(8, 12),
    )

    dto = step.to_dto()
    assert type(dto.target_age_range) is list
    assert dto.target_age_range == [8, 12]
    dto.target_age_range[0] = 10
    assert step.target_age_range == _AgeRange(8, 12)


def test_nested_named_tuple_with_mutable_field_is_isolated_on_construction_and_export() -> None:
    items = ["a"]
    record = _TaggedRecord(label="one", items=items)
    goal = Goal(
        uid="goal.namedtuple",
        title="NamedTuple",
        user_uid=OWNER,
        metadata={"record": record},
    )

    assert type(goal.metadata["record"]) is _TaggedRecord
    assert goal.metadata["record"] is not record
    items.append("from-source")
    assert goal.metadata["record"] == _TaggedRecord(label="one", items=["a"])

    dto = goal.to_dto()
    assert type(dto.metadata["record"]) is _TaggedRecord
    dto.metadata["record"].items.append("from-dto")
    assert goal.metadata["record"] == _TaggedRecord(label="one", items=["a"])


# ============================================================================
# Goal progress_history serialisation and HTTP boundary (F6, F7)
# ============================================================================


def test_populated_goal_with_history_serialises_through_to_dict_and_json() -> None:
    entry: dict[str, str | float] = {
        "date": "2026-12-01T00:00:00",
        "progress_percentage": 25.0,
        "note": "First check-in",
    }
    goal = Goal(
        uid="goal.hist",
        title="History",
        user_uid=OWNER,
        progress_percentage=25.0,
        progress_history=(entry,),
        milestones=(
            Milestone(
                uid="m1",
                title="Phase 1",
                target_date=date(2027, 1, 1),
                achieved_date=date(2027, 1, 2),
            ),
        ),
        metadata={"tags": ["focus"]},
    )

    # Mutating the source entry after construction does not reach the Goal.
    entry["progress_percentage"] = 99.0
    assert goal.progress_history == (
        {
            "date": "2026-12-01T00:00:00",
            "progress_percentage": 25.0,
            "note": "First check-in",
        },
    )
    assert type(goal.progress_history[0]) is dict

    payload = goal.to_dto().to_dict()
    encoded = json.dumps(payload)
    decoded = json.loads(encoded)
    rebuilt = Goal.from_dto(GoalDTO.from_dict(decoded))

    assert rebuilt.progress_history == goal.progress_history
    assert rebuilt.milestones == goal.milestones
    assert dict(rebuilt.metadata) == {"tags": ["focus"]}


def test_populated_goal_from_mapping_proxy_history_entries_serialises_cleanly() -> None:
    held = (MappingProxyType({"date": "2026-12-01T00:00:00", "progress_percentage": 10.0}),)
    goal = Goal(uid="goal.proxy", title="Proxy", user_uid=OWNER, progress_history=held)  # type: ignore[arg-type]

    assert type(goal.progress_history[0]) is dict
    payload = goal.to_dto().to_dict()
    assert json.loads(json.dumps(payload))["progress_history"] == [
        {"date": "2026-12-01T00:00:00", "progress_percentage": 10.0}
    ]


def test_http_boundary_output_for_populated_goal_is_unchanged() -> None:
    goal = Goal(
        uid="goal.http",
        title="Populated",
        user_uid=OWNER,
        progress_percentage=50.0,
        progress_history=({"date": "2026-12-01T00:00:00", "progress_percentage": 50.0},),
        dual_track_checkins=({"date": "2026-12-02", "self_rated": 0.6, "measured": 0.5},),
        milestones=(
            Milestone(
                uid="m1",
                title="First",
                target_date=date(2027, 1, 1),
                achieved_date=date(2027, 1, 2),
            ),
        ),
        metadata={"k": [1, 2]},
    )

    body = jsonable_content(goal)
    expected = {
        key: value
        for key, value in to_jsonable_python(goal, fallback=dict).items()
        if key not in ENTITY_EMBEDDING_FIELDS
    }

    assert body == expected
    assert body["progress_history"] == [
        {"date": "2026-12-01T00:00:00", "progress_percentage": 50.0}
    ]
    assert body["dual_track_checkins"] == [
        {"date": "2026-12-02", "self_rated": 0.6, "measured": 0.5}
    ]
    assert body["metadata"] == {"k": [1, 2]}
    assert body["milestones"][0]["target_date"] == "2027-01-01"
    assert json.loads(json.dumps(body)) == body
