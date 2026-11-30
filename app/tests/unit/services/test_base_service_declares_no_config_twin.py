"""No class attribute stands in for a ``DomainConfig`` field.

A service's settings live in its ``DomainConfig``. A class attribute named for a config
field (``_search_order_by`` beside ``search_order_by``) is a second place to set the same
thing, and the reader is on one of the two: whoever sets the other changes nothing. The
three instance copies ``BaseService.__init__`` writes from the config — ``_dto_class``,
``_model_class``, ``_prerequisite_relationships`` — are the only ones.

Two reads of the same rule: the runtime MRO of ``BaseService`` (every declaration and
default it and its mixins carry), and the syntax tree of every class under ``core/``
(a class-body assignment or annotation, or a ``self.`` / ``cls.`` write, of a twin name).
"""

from __future__ import annotations

import ast
import dataclasses
from annotationlib import Format, get_annotations
from pathlib import Path

from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig

APP = Path(__file__).resolve().parents[3]
CORE = APP / "core"

FIELDS = frozenset(field.name for field in dataclasses.fields(DomainConfig))

#: The config values ``BaseService.__init__`` copies onto the instance for the mixins.
INIT_COPIES = frozenset({"_dto_class", "_model_class", "_prerequisite_relationships"})

TWINS = frozenset(f"_{name}" for name in FIELDS) - INIT_COPIES


def runtime_twins(cls: type = BaseService) -> set[str]:
    """``Class.name`` for each twin a class in ``cls``'s MRO declares or defaults."""
    found: set[str] = set()
    for klass in cls.__mro__:
        names = set(get_annotations(klass, format=Format.FORWARDREF)) | set(vars(klass))
        found |= {f"{klass.__name__}.{name}" for name in names & TWINS}
    return found


def source_twins(source: str, path: str) -> set[str]:
    """``path::Class.name`` for each twin a class body sets or declares, or a method writes."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            targets: list[ast.expr] = []
            if isinstance(statement, ast.Assign):
                targets = list(statement.targets)
            elif isinstance(statement, ast.AnnAssign):
                targets = [statement.target]
            found |= {
                f"{path}::{node.name}.{target.id}"
                for target in targets
                if isinstance(target, ast.Name) and target.id in TWINS
            }
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Attribute)
                and isinstance(sub.ctx, ast.Store)
                and isinstance(sub.value, ast.Name)
                and sub.value.id in ("self", "cls")
                and sub.attr in TWINS
            ):
                found.add(f"{path}::{node.name}.{sub.attr}")
    return found


def census(root: Path = CORE) -> set[str]:
    found: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        found |= source_twins(module.read_text(), module.relative_to(APP).as_posix())
    return found


def test_base_service_carries_no_config_twin() -> None:
    assert sorted(runtime_twins()) == []


def test_no_class_under_core_sets_a_config_twin() -> None:
    assert sorted(census()) == []


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------


def test_the_twin_set_names_every_field_but_the_three_copies() -> None:
    assert "_search_order_by" in TWINS
    assert "_graph_enrichment_patterns" in TWINS
    assert not INIT_COPIES & TWINS
    assert {f"_{name}" for name in FIELDS} == TWINS | INIT_COPIES


def test_the_runtime_read_sees_a_declaration_and_a_default() -> None:
    class _Declared(BaseService):  # type: ignore[type-arg]
        _search_order_by: str

    class _Defaulted(BaseService):  # type: ignore[type-arg]
        _date_field = "due_date"

    assert runtime_twins(_Declared) == {"_Declared._search_order_by"}
    assert runtime_twins(_Defaulted) == {"_Defaulted._date_field"}


def test_the_source_read_sees_a_body_and_an_init_write() -> None:
    source = """
class Body:
    _category_field = "domain"
    _search_fields: tuple[str, ...] = ("title",)
    _dto_class = None

class Init:
    def __init__(self):
        self._graph_enrichment_patterns = ()
        self._model_class = None
"""
    assert source_twins(source, "x.py") == {
        "x.py::Body._category_field",
        "x.py::Body._search_fields",
        "x.py::Init._graph_enrichment_patterns",
    }
