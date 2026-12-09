"""The converters read their inputs and leave them as they found them.

Three rules, each held for every type in ``ENTITY_TYPE_CLASS_MAP`` so a new
entity type is covered without a new test:

- ``to_domain_model`` returns a domain model as the same object, every field
  still holding the value it held.
- ``DTO.from_dict`` parses its own copy: the caller's dictionary holds the same
  values under the same keys afterwards. Every DTO class in the type's MRO that
  defines ``from_dict`` is read (``GoalDTO``, ``UserOwnedDTO``, ``EntityDTO``).
- ``from_dto`` passes only the fields the DTO carries. A field the DTO lacks
  holds what the class gives a field nobody passed: its declared default, as
  ``__post_init__`` leaves it.

The stored forms a DTO reads through ``field_readers`` are covered where a
registry names them (``TEMPLATE_OFFSET_FIELDS``); the three JSON-text fields no
registry names have their own test.

The second rule reaches past the class map: a census reads the source of every
``from_dict`` in the first-party trees and refuses one that writes into the
dictionary it is given before it holds its own copy on every path, so a reader
that does not go through ``dto_from_dict`` is held too. Three such readers are
also run.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import inspect
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.models import dto_helpers
from core.models.entity import Entity
from core.models.entity_dto import EntityDTO
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.exercises.exercise_dto import ExerciseDTO
from core.models.forms.form_submission_dto import FormSubmissionDTO
from core.models.forms.form_template_dto import FormTemplateDTO
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.models.habit.completion_dto import HabitCompletionDTO
from core.models.ps_content.content import CurriculumContent
from core.models.templates.offset_helpers import TEMPLATE_OFFSET_FIELDS
from core.models.templates.relative_offset import RelativeOffset
from core.models.type_hints import UserUID
from core.models.user.user_dto import UserDTO
from core.models.user_owned_entity import UserOwnedEntity
from core.utils.dto_converters import to_domain_model, to_domain_models

_OWNER = UserUID("user_0123456789abcdef")

_EVERY_TYPE = pytest.mark.parametrize(
    ("entity_type", "model"),
    list(ENTITY_TYPE_CLASS_MAP.items()),
    ids=[entity_type.value for entity_type in ENTITY_TYPE_CLASS_MAP],
)


def test_the_class_map_names_every_entity_type() -> None:
    assert set(ENTITY_TYPE_CLASS_MAP) == set(EntityType)


def _required(entity_type: EntityType, model: type[Entity]) -> dict[str, Any]:  # boundary: kwargs
    owner = {"user_uid": _OWNER} if issubclass(model, UserOwnedEntity) else {}
    return {"uid": f"{entity_type.value}.probe", "title": "Probe", **owner}


def _minimal(entity_type: EntityType, model: type[Entity]) -> Entity:
    """An entity given its required fields and nothing else."""
    return model(**_required(entity_type, model))


def _populated(entity_type: EntityType, model: type[Entity]) -> Entity:
    """An entity whose tuple, dict and offset fields hold values."""
    offsets = dict.fromkeys(TEMPLATE_OFFSET_FIELDS.get(entity_type, ()), RelativeOffset(days=1))
    return model(**_required(entity_type, model), tags=("a", "b"), metadata={"k": [1]}, **offsets)


def _dto_classes(dto: EntityDTO) -> list[type[EntityDTO]]:
    """The DTO's class and each base that defines its own ``from_dict``."""
    return [klass for klass in type(dto).__mro__ if "from_dict" in vars(klass)]


def _as_nearest_base(dto: EntityDTO) -> EntityDTO:
    """The same values in the DTO's nearest base class, which carries fewer fields."""
    base = next(
        klass
        for klass in type(dto).__mro__[1:]
        if dataclasses.is_dataclass(klass) and issubclass(klass, EntityDTO)
    )
    return base(**{f.name: getattr(dto, f.name) for f in dataclasses.fields(base)})


# ============================================================================
# to_domain_model
# ============================================================================


@_EVERY_TYPE
def test_a_domain_model_passes_through_as_the_same_object(
    entity_type: EntityType, model: type[Entity]
) -> None:
    entity = _populated(entity_type, model)
    dto_class = type(entity.to_dto())
    held = dict(vars(entity))

    assert to_domain_model(entity, dto_class, model) is entity
    assert to_domain_model(entity, EntityDTO, Entity) is entity
    assert to_domain_models([entity], dto_class, model)[0] is entity

    assert vars(entity).keys() == held.keys()
    for name, value in held.items():
        now = vars(entity)[name]
        assert now is value, (
            f"{model.__name__}.{name} held {type(value).__name__} {value!r}, "
            f"now {type(now).__name__} {now!r}"
        )


@_EVERY_TYPE
def test_a_dto_and_a_dict_are_read_as_the_model(
    entity_type: EntityType, model: type[Entity]
) -> None:
    dto = _populated(entity_type, model).to_dto()
    payload = dto.to_dict()
    frozen = copy.deepcopy(payload)

    from_dto = to_domain_model(dto, type(dto), model)
    from_dict = to_domain_model(payload, type(dto), model)

    for built in (from_dto, from_dict):
        assert type(built) is model
        assert built.uid == dto.uid
        assert built.tags == ("a", "b")
    assert payload == frozen


@pytest.mark.parametrize(
    "value",
    [None, object(), SimpleNamespace(uid="goal.probe", title="Probe", user_uid=_OWNER)],
    ids=["none", "object", "attribute-bag"],
)
def test_a_value_that_is_no_model_dto_or_dict_is_refused(value: object) -> None:
    with pytest.raises(TypeError, match="reads a Goal, a GoalDTO or a dict"):
        to_domain_model(value, GoalDTO, Goal)


# ============================================================================
# DTO.from_dict
# ============================================================================


@_EVERY_TYPE
def test_from_dict_leaves_the_callers_dict_as_it_was(
    entity_type: EntityType, model: type[Entity]
) -> None:
    dto = _populated(entity_type, model).to_dto()
    payload = dto.to_dict()
    # A tuple where the DTO holds a list, beside the enum values and ISO text
    # ``to_dict`` wrote: every kind of value ``from_dict`` parses.
    payload["tags"] = tuple(payload["tags"])
    held = dict(payload)
    frozen = copy.deepcopy(payload)

    for dto_class in _dto_classes(dto):
        read = dto_class.from_dict(payload)

        assert read.entity_type is entity_type
        assert isinstance(read.created_at, datetime)
        assert read.tags == ["a", "b"]

        assert payload.keys() == held.keys()
        for key, value in held.items():
            assert payload[key] is value, (
                f"{dto_class.__name__}.from_dict replaced the caller's {key!r}: "
                f"{value!r} became {payload[key]!r}"
            )
        assert payload == frozen


@_EVERY_TYPE
def test_from_dict_reads_a_stored_offset_on_its_own_copy(
    entity_type: EntityType, model: type[Entity]
) -> None:
    offset_fields = TEMPLATE_OFFSET_FIELDS.get(entity_type, ())
    dto = _populated(entity_type, model).to_dto()
    payload = dto.to_dict()

    read = type(dto).from_dict(payload)

    for name in offset_fields:
        assert isinstance(payload[name], str), f"{name} is stored as JSON text"
        assert getattr(read, name) == RelativeOffset(days=1)


@pytest.mark.parametrize(
    ("dto_class", "entity_type", "field", "stored"),
    [
        (FormTemplateDTO, EntityType.FORM_TEMPLATE, "form_schema", [{"name": "q1"}]),
        (ExerciseDTO, EntityType.EXERCISE, "form_schema", [{"name": "q1"}]),
        (ExerciseDTO, EntityType.EXERCISE, "scoring_rubric", [{"criterion": "c1"}]),
        (FormSubmissionDTO, EntityType.FORM_SUBMISSION, "form_data", {"q1": "answer"}),
    ],
    ids=["form_template", "exercise-schema", "exercise-rubric", "form_submission"],
)
def test_from_dict_reads_json_text_on_its_own_copy(
    dto_class: type[EntityDTO],
    entity_type: EntityType,
    field: str,
    stored: object,
) -> None:
    text = json.dumps(stored)
    payload = {
        "uid": f"{entity_type.value}.probe",
        "title": "Probe",
        "user_uid": _OWNER,
        "entity_type": entity_type.value,
        field: text,
    }

    read = dto_class.from_dict(payload)

    assert getattr(read, field) == stored
    assert payload[field] is text

    payload[field] = "not json"
    assert not getattr(dto_class.from_dict(payload), field)
    assert payload[field] == "not json"


# ============================================================================
# Every from_dict in the first-party trees
# ============================================================================
#
# The census reads source, so its reach is what a function's own body shows:
# a write into the dictionary parameter, a call that hands it to one of the
# ``dto_helpers`` that parse in place, and a write into a value read out of it.
# It does not follow another name bound to the dictionary or to one of its
# values, nor a callee outside ``dto_helpers``; the readers run below and the
# class-map tests above are what see those.

_APP = Path(__file__).resolve().parents[3]
_TREES = ("core", "adapters", "ui", "services_bootstrap")

# The helpers that parse the dictionary they are handed: every function in
# ``dto_helpers`` whose first parameter is the dictionary.
_IN_PLACE_HELPERS = frozenset(
    name
    for name, helper in vars(dto_helpers).items()
    if inspect.isfunction(helper)
    and helper.__module__ == dto_helpers.__name__
    and next(iter(inspect.signature(helper).parameters), None) in {"data", "changes"}
)
_DICT_WRITERS = frozenset(
    {"pop", "popitem", "setdefault", "update", "clear", "__setitem__", "__delitem__", "__ior__"}
)
_VALUE_WRITERS = _DICT_WRITERS | {
    "append",
    "extend",
    "insert",
    "remove",
    "sort",
    "reverse",
    "add",
    "discard",
}


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _is_value_held_in(node: ast.AST, param: str) -> bool:
    """``param[...]`` at any depth, or ``param.get(...)``: a value the caller's dict holds."""
    if isinstance(node, ast.Subscript):
        return _is_name(node.value, param) or _is_value_held_in(node.value, param)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and _is_name(node.func.value, param)
    )


def _is_copy_of(value: ast.expr, param: str) -> bool:
    """``dict(param)``, ``param.copy()``, ``copy.copy(param)``, ``copy.deepcopy(param)``, ``{**param}``."""
    if isinstance(value, ast.Dict):
        return any(
            key is None and _is_name(held, param)
            for key, held in zip(value.keys, value.values, strict=True)
        )
    if not isinstance(value, ast.Call):
        return False
    func = value.func
    if isinstance(func, ast.Attribute) and func.attr == "copy" and _is_name(func.value, param):
        return True
    callee = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    return (
        callee in {"dict", "copy", "deepcopy"}
        and len(value.args) == 1
        and _is_name(value.args[0], param)
    )


def _owned_from(function: ast.FunctionDef, param: str) -> int | None:
    """The line from which the function holds its own copy on every path.

    Only a statement of the function's own body counts: a copy taken inside a
    branch, a loop or a ``try`` does not run on every path to a later write.
    """
    for statement in function.body:
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and _is_name(statement.targets[0], param)
            and _is_copy_of(statement.value, param)
        ):
            return statement.lineno
    return None


def _write(node: ast.AST, param: str) -> tuple[str, bool] | None:
    """What the node writes, and whether the function's own copy would take the write."""
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign | ast.Delete):
        targets = node.targets
    elif isinstance(node, ast.AugAssign | ast.AnnAssign):
        targets = [node.target]
    if isinstance(node, ast.AugAssign) and _is_name(node.target, param):
        return f"{param} is merged into in place", True
    for target in targets:
        if not isinstance(target, ast.Subscript):
            continue
        if _is_name(target.value, param):
            return f"{param}[...] is assigned or deleted", True
        if _is_value_held_in(target.value, param):
            return f"a value held in {param} is assigned into", False
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            if _is_name(func.value, param) and func.attr in _DICT_WRITERS:
                return f"{param}.{func.attr}()", True
            if _is_value_held_in(func.value, param) and func.attr in _VALUE_WRITERS:
                return f"a value held in {param} has {func.attr}() called on it", False
        callee = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        handed = [*node.args, *(keyword.value for keyword in node.keywords)]
        if callee in _IN_PLACE_HELPERS and any(_is_name(arg, param) for arg in handed):
            return f"{callee}({param}) parses in place", True
    return None


def _dict_parameter(function: ast.FunctionDef) -> str | None:
    """The dictionary parameter: the first after ``cls``, or the first of a staticmethod."""
    static = any(_is_name(decorator, "staticmethod") for decorator in function.decorator_list)
    names = [argument.arg for argument in function.args.args]
    index = 0 if static else 1
    return names[index] if len(names) > index else None


def _writes_into_its_argument(function: ast.FunctionDef) -> list[str]:
    """Each write into the caller's dictionary, or into a value it holds.

    A write into the dictionary itself is the function's own business once it
    holds a copy on every path; a write into a held value never is, because the
    copy is one level deep.
    """
    param = _dict_parameter(function)
    if param is None:
        return []
    owned_from = _owned_from(function, param)
    found = []
    for node in ast.walk(function):
        if not isinstance(node, ast.stmt | ast.expr):
            continue
        write = _write(node, param)
        if write is None:
            continue
        what, a_copy_takes_it = write
        if a_copy_takes_it and owned_from is not None and node.lineno > owned_from:
            continue
        found.append(f"line {node.lineno}: {what}")
    return found


def _from_dict_functions() -> list[tuple[str, ast.FunctionDef]]:
    found: list[tuple[str, ast.FunctionDef]] = []
    for tree in _TREES:
        for path in sorted((_APP / tree).rglob("*.py")):
            classes = [
                n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.ClassDef)
            ]
            found.extend(
                (f"{path.relative_to(_APP)}::{klass.name}", member)
                for klass in classes
                for member in klass.body
                if isinstance(member, ast.FunctionDef) and member.name == "from_dict"
            )
    return found


_FROM_DICTS = _from_dict_functions()


def _flagged(body: str) -> list[str]:
    """What the census reports for a ``from_dict(cls, data)`` with this body."""
    lines = "".join(f"    {line}\n" for line in body.strip().splitlines())
    function = ast.parse(f"def from_dict(cls, data):\n{lines}").body[0]
    assert isinstance(function, ast.FunctionDef)
    return _writes_into_its_argument(function)


def test_the_census_reads_the_readers_and_names_the_in_place_helpers() -> None:
    assert "parse_datetime_fields" in _IN_PLACE_HELPERS
    assert "ensure_dict_field" in _IN_PLACE_HELPERS
    assert "dto_from_dict" not in _IN_PLACE_HELPERS
    assert len(_FROM_DICTS) > 40
    assert _dict_parameter(_FROM_DICTS[0][1]) is not None


@pytest.mark.parametrize(
    ("body", "writes"),
    [
        ("data['chunks'] = ()", 1),
        ("data['count'] += 1", 1),
        ("del data['extra']", 1),
        ("data.pop('extra')", 1),
        ("data.update(extra=1)", 1),
        ("data |= {'metadata': {}}", 1),
        ("parse_datetime_fields(data, ['created_at'])", 1),
        ("parse_datetime_fields(field_names=['created_at'], data=data)", 1),
        ("dto_helpers.ensure_dict_field(data, 'metadata')", 1),
        ("data['metadata']['k'] = 1", 1),
        ("data['chunks'].append(1)", 1),
        ("data.get('chunks').sort()", 1),
        ("value = data.get('k')\nitems = sorted(data['chunks'])\nreturn cls(**data)", 0),
        ("return dto_from_dict(cls, data, enum_fields={})", 0),
    ],
)
def test_the_census_sees_each_kind_of_write(body: str, writes: int) -> None:
    assert len(_flagged(body)) == writes


@pytest.mark.parametrize(
    ("body", "writes"),
    [
        # Owned on every path: the copy is a statement of the function's body.
        ("data = dict(data)\nparse_datetime_fields(data, ['created_at'])\ndata['k'] = 1", 0),
        ("data = data.copy()\ndata |= {'k': 1}", 0),
        ("data = {**data, 'k': 1}\ndata.pop('k')", 0),
        ("data = copy.deepcopy(data)\ndata['k'] = 1", 0),
        # Written before the copy.
        ("data['k'] = 1\ndata = dict(data)", 1),
        # The copy is skipped on some path to the write.
        ("if 'preferences' in data:\n    data = dict(data)\nparse_datetime_fields(data, ['k'])", 1),
        ("for _ in range(1):\n    data = dict(data)\ndata['k'] = 1", 1),
        ("try:\n    data = dict(data)\nexcept KeyError:\n    pass\ndata['k'] = 1", 1),
        # Rebinding to something that is no copy of the parameter.
        ("data = other\ndata['k'] = 1", 1),
        # The copy is one level deep: a held value is still the caller's.
        ("data = dict(data)\ndata['metadata']['k'] = 1", 1),
        ("data = dict(data)\ndata['chunks'].append(1)", 1),
    ],
)
def test_the_census_credits_only_a_copy_taken_on_every_path(body: str, writes: int) -> None:
    assert len(_flagged(body)) == writes


def test_the_census_reads_a_staticmethods_first_parameter() -> None:
    function = ast.parse(
        "@staticmethod\ndef from_dict(data):\n    data['k'] = 1\n    return data\n"
    ).body[0]
    assert isinstance(function, ast.FunctionDef)
    assert len(_writes_into_its_argument(function)) == 1


@pytest.mark.parametrize(
    "function", [f for _, f in _FROM_DICTS], ids=[name for name, _ in _FROM_DICTS]
)
def test_no_from_dict_writes_into_the_dictionary_it_is_given(function: ast.FunctionDef) -> None:
    assert _writes_into_its_argument(function) == []


_STAMP = "2026-12-01T09:00:00"


@pytest.mark.parametrize(
    ("reader", "payload", "parsed_field"),
    [
        (
            HabitCompletionDTO,
            {
                "uid": "completion_0123456789abcdef",
                "habit_uid": "habit_0123456789abcdef",
                "user_uid": _OWNER,
                "completed_at": _STAMP,
                "created_at": _STAMP,
                "updated_at": _STAMP,
                "metadata": None,
            },
            "completed_at",
        ),
        (
            UserDTO,
            {
                "uid": _OWNER,
                "username": "probe",
                "email": "probe@example.com",
                "created_at": _STAMP,
                "metadata": None,
                "preferences": {"timezone": "UTC"},
                "team_uids": ["team_0123456789abcdef"],
            },
            "created_at",
        ),
        (
            CurriculumContent,
            {
                "unit_uid": "ps.probe.step",
                "body": "Body",
                "created_at": _STAMP,
                "updated_at": _STAMP,
                "chunks": [
                    {
                        "parent_uid": "ps.probe.step",
                        "chunk_index": 0,
                        "chunk_type": "definition",
                        "text": "Body",
                    }
                ],
            },
            "created_at",
        ),
    ],
    ids=["habit_completion", "user", "curriculum_content"],
)
def test_a_reader_outside_the_class_map_leaves_the_callers_dict_as_it_was(
    reader: Any,  # boundary: three unrelated classes that share only ``from_dict``
    payload: dict[str, object],
    parsed_field: str,
) -> None:
    held = dict(payload)
    frozen = copy.deepcopy(payload)

    read = reader.from_dict(payload)

    assert isinstance(getattr(read, parsed_field), datetime)
    assert payload.keys() == held.keys()
    for key, value in held.items():
        assert payload[key] is value, f"{reader.__name__}.from_dict replaced the caller's {key!r}"
    assert payload == frozen
    assert json.dumps(payload)


# ============================================================================
# from_dto
# ============================================================================


@_EVERY_TYPE
def test_a_field_the_dto_lacks_takes_its_declared_default(
    entity_type: EntityType, model: type[Entity]
) -> None:
    reference = _minimal(entity_type, model)
    own_dto = reference.to_dto()

    for dto in (own_dto, _as_nearest_base(own_dto)):
        carried = {f.name for f in dataclasses.fields(dto)}
        absent = [
            f.name
            for f in dataclasses.fields(model)
            if f.name not in carried and not f.name.startswith("_")
        ]
        for built in (model.from_dto(dto), Entity.from_dto(dto)):
            assert type(built) is model
            for name in absent:
                assert getattr(built, name) == getattr(reference, name), (
                    f"{model.__name__}.{name} from a {type(dto).__name__}, which lacks it: "
                    f"{getattr(built, name)!r}, where an unpassed field holds "
                    f"{getattr(reference, name)!r}"
                )


@_EVERY_TYPE
def test_a_field_the_dto_carries_is_read_from_it(
    entity_type: EntityType, model: type[Entity]
) -> None:
    entity = _populated(entity_type, model)

    built = model.from_dto(entity.to_dto())

    for f in dataclasses.fields(model):
        if f.name.startswith("_"):
            continue
        assert getattr(built, f.name) == getattr(entity, f.name), f"{model.__name__}.{f.name}"
