"""A mixin in ``core/services/`` declares only the attributes its own methods read.

A class-body annotation with no value in a mixin states what the host must supply for
the mixin's methods. A declaration none of them reads states nothing the mixin needs:
it is dead, and its type still binds the host through the MRO. The census reads the
syntax tree of every ``*Mixin`` class under ``core/services/`` and lists each
declaration with no ``self.<name>`` or ``cls.<name>`` read in that class. No site is
exempt: the ``BaseService`` mixins, which declare their required attributes by
ADR-031, are held to the same rule.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

from core.services.base_service import BaseService

APP = Path(__file__).resolve().parents[3]
CORE_SERVICES = APP / "core" / "services"

BASE_SERVICE_MIXINS = [base for base in BaseService.__bases__ if base.__name__.endswith("Mixin")]


def unread_declarations(source: str, path: str) -> set[str]:
    """``path::Class.attribute`` for each ``*Mixin`` declaration its class never reads."""
    sites: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.ClassDef) and node.name.endswith("Mixin")):
            continue
        read = {
            sub.attr
            for sub in ast.walk(node)
            if isinstance(sub, ast.Attribute)
            and isinstance(sub.value, ast.Name)
            and sub.value.id in ("self", "cls")
        }
        for statement in node.body:
            if (
                isinstance(statement, ast.AnnAssign)
                and statement.value is None
                and isinstance(statement.target, ast.Name)
                and statement.target.id not in read
            ):
                sites.add(f"{path}::{node.name}.{statement.target.id}")
    return sites


def census(root: Path = CORE_SERVICES, read: Callable[[Path], str] = Path.read_text) -> set[str]:
    sites: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        sites |= unread_declarations(read(module), module.relative_to(APP).as_posix())
    return sites


@cache
def _live_census() -> frozenset[str]:
    return frozenset(census())


def test_a_mixin_declares_only_what_its_methods_read() -> None:
    assert sorted(_live_census()) == []


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

_MIXINS = """
from typing import Any, ClassVar

class _ReadsMixin:
    by_self: int
    by_cls: ClassVar[int]
    unread: str
    unread_classvar: ClassVar[str]
    with_value: int = 0

    def method(self) -> int:
        return self.by_self

    @classmethod
    def other(cls) -> int:
        return cls.by_cls


class NotAMixinHost:
    unread: str
"""


def test_control_an_unread_declaration_is_found_and_a_read_one_is_not() -> None:
    assert unread_declarations(_MIXINS, "control.py") == {
        "control.py::_ReadsMixin.unread",
        "control.py::_ReadsMixin.unread_classvar",
    }


def _with_probe_declaration(source: str, class_name: str) -> str:
    """``source`` with ``_census_probe: int`` as the first statement of ``class_name``."""
    node = next(
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.ClassDef) and n.name == class_name
    )
    first = node.body[0]
    line = min([first.lineno, *(d.lineno for d in getattr(first, "decorator_list", []))])
    lines = source.splitlines(keepends=True)
    lines.insert(line - 1, " " * first.col_offset + "_census_probe: int\n")
    return "".join(lines)


def test_control_base_service_has_mixins_to_census() -> None:
    assert len(BASE_SERVICE_MIXINS) >= 6


def _mixin_name(mixin: type) -> str:
    return mixin.__name__


@pytest.mark.parametrize("mixin", BASE_SERVICE_MIXINS, ids=_mixin_name)
def test_control_a_dead_declaration_in_a_base_service_mixin_is_found(mixin: type) -> None:
    """The census, run over the live tree with a dead declaration added to one mixin, names it."""
    module = Path(inspect.getsourcefile(mixin) or "").resolve()

    def read_with_probe(path: Path) -> str:
        source = path.read_text()
        return (
            _with_probe_declaration(source, mixin.__name__) if path.resolve() == module else source
        )

    found = census(read=read_with_probe) - _live_census()
    assert found == {f"{module.relative_to(APP).as_posix()}::{mixin.__name__}._census_probe"}
