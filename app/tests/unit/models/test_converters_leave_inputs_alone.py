"""Every ``from_dict`` reads its input and leaves it as it found it.

A census reads the source of every ``from_dict`` in the first-party trees and
refuses one that writes into the dictionary it is given before it holds its own
copy on every path, so a reader that does not go through ``dto_from_dict`` is
held too. Three such readers are also run.
"""

from __future__ import annotations

import ast
import copy
import inspect
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from core.models import dto_helpers
from core.models.habit.completion_dto import HabitCompletionDTO
from core.models.ps_content.content import CurriculumContent
from core.models.user.user_dto import UserDTO
from tests.helpers.entity_samples import OWNER

# ============================================================================
# Every from_dict in the first-party trees
# ============================================================================
#
# The census reads source, so its reach is what a function's own body shows:
# a write into the dictionary parameter, a call that hands it to one of the
# ``dto_helpers`` that parse in place, and a write into a value read out of it.
# It does not follow another name bound to the dictionary or to one of its
# values, nor a callee outside ``dto_helpers``; the readers run below are what
# see those.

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
    assert len(_FROM_DICTS) >= 16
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
                "user_uid": OWNER,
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
                "uid": OWNER,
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
