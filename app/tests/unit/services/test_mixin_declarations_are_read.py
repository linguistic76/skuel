"""A mixin in ``core/services/`` declares only the attributes its own methods read.

A class-body annotation with no value in a mixin states what the host must supply for
the mixin's methods. A declaration none of them reads states nothing the mixin needs:
it is dead, and its type still binds the host through the MRO. The census reads the
syntax tree of every ``*Mixin`` class under ``core/services/`` and lists each
declaration with no ``self.<name>`` or ``cls.<name>`` read in that class.

``ADR_031_UNREAD`` names the five such declarations in the ``BaseService`` mixin family,
which declares its required attributes by ADR-031; whether an unread one goes is a
ruling for that family. Any other site is a failure.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[3]
CORE_SERVICES = APP / "core" / "services"

ADR_031_UNREAD = frozenset(
    {
        "core/services/mixins/conversion_helpers_mixin.py::ConversionHelpersMixin.backend",
        "core/services/mixins/conversion_helpers_mixin.py::ConversionHelpersMixin._model_class",
        "core/services/mixins/conversion_helpers_mixin.py::ConversionHelpersMixin._dto_class",
        "core/services/mixins/time_query_mixin.py::TimeQueryMixin._date_field",
        "core/services/mixins/time_query_mixin.py::TimeQueryMixin._completed_statuses",
    }
)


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


def census(root: Path = CORE_SERVICES) -> set[str]:
    sites: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        sites |= unread_declarations(module.read_text(), module.relative_to(APP).as_posix())
    return sites


def test_a_mixin_declares_only_what_its_methods_read() -> None:
    found = census()
    assert sorted(found - ADR_031_UNREAD) == []
    assert sorted(ADR_031_UNREAD - found) == [], "read now — delete the entry"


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
