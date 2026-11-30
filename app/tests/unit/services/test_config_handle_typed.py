"""A service reads its ``DomainConfig`` as typed attributes, never by a field's name.

``BaseService._config`` and ``_get_config_cls()`` are ``DomainConfig | None``, so a read such
as ``config.date_field`` is checked by mypy: a misspelt or retired field name is a type error.
A lookup by name is not. ``getattr(config, "date_field", None)``, or a helper that takes the
name as a string, is a string to mypy, and a name that is no field answers the lookup's
default, which reads the same as "not configured".

The census scans every module under ``core/`` for the shapes such a lookup takes, each held
by a planted sample below:

1. a method named ``_get_config_value`` (the accessor that took a field's name);
2. ``getattr`` / ``hasattr`` / ``setattr`` / ``delattr`` with a string constant naming a
   ``DomainConfig`` field, on any object;
3. a call to a function or method whose name contains ``config`` or ``cfg``, with a positional
   string constant naming a ``DomainConfig`` field;
4. one of the four builtins with a name computed at run time, on an object whose expression
   contains ``config`` or ``cfg``.

The field names come from ``DomainConfig`` itself, so a new field is covered when it is added.
The values each read answers are pinned beside the census: a relationship service answers
its relationship config's two classes, and a service with no config answers the values the
reads give when there is none.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
from datetime import date
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import Mock

import pytest

import core.services.base_service as base_service_module
from core.models import relationship_registry
from core.models.relationship_registry import DomainRelationshipConfig
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig
from core.services.relationships.unified_relationship_service import (
    UnifiedRelationshipService,
)
from core.utils.result_simplified import Result

CORE = Path(__file__).resolve().parents[3] / "core"
FIELDS = frozenset(field.name for field in dataclasses.fields(DomainConfig))
_NAME_BUILTINS = frozenset({"getattr", "hasattr", "setattr", "delattr"})
_CONFIG_NAMED = re.compile(r"config|cfg", re.IGNORECASE)


def _callee_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def lookups_by_name(source: str) -> list[str]:
    """Each lookup of a ``DomainConfig`` field by name in ``source``, as ``line: shape``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name == "_get_config_value":
                found.append(f"{node.lineno}: def {node.name}")
            continue
        if not isinstance(node, ast.Call):
            continue
        callee = _callee_name(node)
        if callee in _NAME_BUILTINS and len(node.args) >= 2:
            target, name = node.args[0], node.args[1]
            if isinstance(name, ast.Constant):
                if name.value in FIELDS:
                    found.append(f"{node.lineno}: {callee}(..., {name.value!r})")
            elif _CONFIG_NAMED.search(ast.unparse(target)):
                found.append(f"{node.lineno}: {callee}({ast.unparse(target)}, <computed>)")
        elif _CONFIG_NAMED.search(callee):
            found.extend(
                f"{node.lineno}: {callee}({arg.value!r})"
                for arg in node.args
                if isinstance(arg, ast.Constant) and arg.value in FIELDS
            )
    return found


# ============================================================================
# THE HANDLE
# ============================================================================


def test_the_config_handle_is_typed() -> None:
    """``_config`` and ``_get_config_cls()`` name ``DomainConfig``, resolved at run time."""
    namespace = vars(base_service_module)
    handle = eval(inspect.get_annotations(BaseService)["_config"], namespace)
    accessor = eval(inspect.signature(BaseService._get_config_cls).return_annotation, namespace)

    assert handle == ClassVar[DomainConfig | None]
    assert accessor == DomainConfig | None


# ============================================================================
# THE CENSUS
# ============================================================================


def test_no_module_under_core_looks_a_config_field_up_by_name() -> None:
    found = {
        str(path.relative_to(CORE.parent)): hits
        for path in sorted(CORE.rglob("*.py"))
        if (hits := lookups_by_name(path.read_text()))
    }

    assert found == {}, (
        "Read a DomainConfig field as an attribute of the typed handle "
        "(`config = self._get_config_cls()`, then `config.date_field`), so mypy checks the name"
    )


def test_the_census_reads_every_module_under_core() -> None:
    """Control: the scan's root is the package, and it holds the modules that read the config."""
    scanned = {str(path.relative_to(CORE.parent)) for path in CORE.rglob("*.py")}

    assert {
        "core/services/base_service.py",
        "core/services/mixins/time_query_mixin.py",
        "core/services/relationships/unified_relationship_service.py",
    } <= scanned


def test_the_field_names_are_the_config_s_own() -> None:
    """Control: the names the census matches are ``DomainConfig``'s fields, read from it."""
    assert {
        "dto_class",
        "model_class",
        "search_fields",
        "search_order_by",
        "category_field",
        "graph_enrichment_patterns",
        "completed_statuses",
        "date_field",
        "temporal_exclude_statuses",
        "temporal_secondary_sort",
    } <= FIELDS


@pytest.mark.parametrize(
    ("source", "shape"),
    [
        (
            "class S:\n    def _get_config_value(self, name, default=None):\n        return default\n",
            "def _get_config_value",
        ),
        (
            "x = self._get_config_value('date_field', 'created_at')\n",
            "_get_config_value('date_field')",
        ),
        ("x = getattr(config, 'search_fields', ())\n", "getattr(..., 'search_fields')"),
        ("x = getattr(service, 'model_class', None)\n", "getattr(..., 'model_class')"),
        ("ok = hasattr(cfg, 'completed_statuses')\n", "hasattr(..., 'completed_statuses')"),
        (
            "x = read_config_field(cfg, 'temporal_secondary_sort')\n",
            "read_config_field('temporal_secondary_sort')",
        ),
        ("x = getattr(self.config, attr_name, None)\n", "getattr(self.config, <computed>)"),
        ("x = getattr(cls._config, name)\n", "getattr(cls._config, <computed>)"),
        (
            "x = getattr(self._get_config_cls(), name)\n",
            "getattr(self._get_config_cls(), <computed>)",
        ),
    ],
)
def test_the_census_finds_each_shape_of_a_lookup_by_name(source: str, shape: str) -> None:
    found = lookups_by_name(source)

    assert len(found) == 1
    assert found[0].endswith(shape)


@pytest.mark.parametrize(
    "source",
    [
        "config = self._get_config_cls()\nx = config.date_field if config is not None else 'created_at'\n",
        "x = getattr(entity, 'title', None)\n",
        "raise ValueError(field='date_field')\n",
        "x = getattr(row, name, None)\n",
    ],
)
def test_the_census_passes_what_is_not_a_lookup_of_a_config_field(source: str) -> None:
    assert lookups_by_name(source) == []


# ============================================================================
# THE VALUES THE READS ANSWER
# ============================================================================

RELATIONSHIP_CONFIGS = sorted(
    (
        (name, value)
        for name, value in vars(relationship_registry).items()
        if isinstance(value, DomainRelationshipConfig)
    ),
    key=lambda item: item[0],
)


def _typed(value: object) -> tuple[type, object]:
    """A value with its type: a list where a tuple was is a different answer."""
    return type(value), value


def test_the_registry_holds_the_relationship_configs() -> None:
    assert len(RELATIONSHIP_CONFIGS) == 16


@pytest.mark.parametrize(
    "config",
    [config for _, config in RELATIONSHIP_CONFIGS],
    ids=[name for name, _ in RELATIONSHIP_CONFIGS],
)
def test_a_relationship_service_answers_its_relationship_config_s_classes(
    config: DomainRelationshipConfig,
) -> None:
    """A relationship service has no ``DomainConfig``: its two classes come from the
    relationship config it is built with, and its search properties are the no-config values."""
    # boundary: the service's type parameters are whatever the registry config names
    service: UnifiedRelationshipService[Any, Any, Any] = UnifiedRelationshipService(
        backend=Mock(), config=config
    )

    assert service._get_config_cls() is None
    assert service.dto_class is config.dto_class
    assert service.model_class is config.model_class
    assert _typed(service.search_fields) == (tuple, ("title", "description"))
    assert _typed(service.search_order_by) == (str, "created_at")
    assert _typed(service.category_field) == (str, "category")
    assert _typed(service.graph_enrichment_patterns) == (tuple, ())


class _NoConfigService(BaseService[Any, Task]):  # boundary: the recording backend has no protocol
    """No ``DomainConfig``; the instance carries the two classes, as a relationship service's does."""


class _RecordingTimeBackend:
    """Answers each time-query read with no rows and records the arguments it was sent."""

    def __init__(self) -> None:
        self.calls: dict[str, dict[str, object]] = {}

    async def user_activity_range_raw(self, **kwargs: object) -> Result[list[object]]:
        self.calls["range"] = kwargs
        return Result.ok([])

    async def upcoming_raw(self, **kwargs: object) -> Result[list[object]]:
        self.calls["upcoming"] = kwargs
        return Result.ok([])

    async def overdue_raw(self, **kwargs: object) -> Result[list[object]]:
        self.calls["overdue"] = kwargs
        return Result.ok([])

    async def active_raw(self, **kwargs: object) -> Result[list[object]]:
        self.calls["active"] = kwargs
        return Result.ok([])


def test_a_service_with_no_config_answers_the_no_config_properties() -> None:
    service = _NoConfigService(backend=_RecordingTimeBackend())

    assert service._get_config_cls() is None
    assert service.dto_class is None
    assert service.model_class is None
    assert _typed(service.search_fields) == (tuple, ("title", "description"))
    assert _typed(service.search_order_by) == (str, "created_at")
    assert _typed(service.category_field) == (str, "category")
    assert _typed(service.graph_enrichment_patterns) == (tuple, ())


@pytest.mark.asyncio
async def test_a_service_with_no_config_sends_the_no_config_time_query_arguments() -> None:
    """With no config the date field is ``created_at`` and nothing is excluded, which
    is not ``DomainConfig``'s default: a configured service leaves its terminal
    statuses out of the temporal reads unless its config says otherwise."""
    backend = _RecordingTimeBackend()
    service = _NoConfigService(backend=backend)
    service._dto_class = TaskDTO
    service._model_class = Task

    await service.get_user_items_in_range("user_probe", date(2026, 1, 1), date(2026, 2, 1))
    upcoming = await service.get_upcoming(7, "user_probe")
    overdue = await service.get_overdue("user_probe")
    await service.get_active("user_probe")

    assert _typed(backend.calls["range"]["date_field"]) == (str, "created_at")
    assert _typed(backend.calls["range"]["exclude_statuses"]) == (list, [])
    assert upcoming.value == [] and overdue.value == []
    assert "upcoming" not in backend.calls and "overdue" not in backend.calls
    assert backend.calls["active"]["exclude_statuses"] is None
    assert DomainConfig(dto_class=TaskDTO, model_class=Task).temporal_exclude_statuses
