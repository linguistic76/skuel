"""An analytics service that needs a relationship service holds one by its type.

``BaseRelationshipAnalyticsService`` takes ``relationship_service`` with no default and a
type that admits no ``None``, and declares ``relationships`` the same way. MyPy therefore
refuses a typed caller that leaves the service out or passes ``None``, and checks every
read of ``self.relationships`` in a class built on that base against the service itself.
That type is the one mechanism: no read asserts the attribute, and no class flag asks the
base to refuse a construction.

Held here:

- no ``assert self.relationships is not None`` and no ``_require_relationships`` under
  ``core/``;
- the relationship base and every service built on it take the parameter with no default
  and a type admitting no ``None``, and the base's attribute admits no ``None``;
- the shared mechanism-B mixin declares no ``relationships`` attribute. It sits ahead of
  every analytics base in its hosts' MRO, so a declaration there would be the one MyPy
  reads at every host, and a ``| None`` one would clash with the relationship base's;
- ``TaskKnowledgeAnalyzer`` takes its relationship service the same way;
- the factory slot that builds Principles intelligence names the service's type.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from annotationlib import Format, get_annotations
from collections.abc import Mapping
from operator import attrgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock

import core.services
from core.services.activity_domain_config import _IntelligenceFactory
from core.services.base_analytics_service import (
    BaseAnalyticsService,
    BaseRelationshipAnalyticsService,
)
from core.services.intelligence._core_intelligence_mixin import _CoreIntelligenceMixin
from core.services.tasks.task_knowledge_analyzer import TaskKnowledgeAnalyzer

if TYPE_CHECKING:
    from core.services.relationships import UnifiedRelationshipService

APP_ROOT = Path(__file__).resolve().parents[3]

RETIRED = ("assert self.relationships is not None", "_require_relationships")

# The intelligence services whose reads need a relationship service.
REQUIRING = {
    "ChoicesIntelligenceService",
    "GoalsIntelligenceService",
    "HabitsIntelligenceService",
    "PrinciplesIntelligenceService",
    "TasksIntelligenceService",
}

_ADMITS_NONE = re.compile(r"\bNone\b|\bOptional\[")


def core_sources() -> dict[str, str]:
    """Every Python source under ``core/``, keyed by its path from the app root."""
    return {
        str(path.relative_to(APP_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted((APP_ROOT / "core").rglob("*.py"))
    }


def retired_mechanisms(sources: Mapping[str, str]) -> list[str]:
    """``path:line`` of every line that spells a retired mechanism."""
    return [
        f"{path}:{number}"
        for path, text in sources.items()
        for number, line in enumerate(text.splitlines(), start=1)
        if any(spelling in line for spelling in RETIRED)
    ]


def _subclasses(cls: type) -> set[type]:
    found: set[type] = set()
    subclass: type
    for subclass in cls.__subclasses__():
        found |= {subclass} | _subclasses(subclass)
    return found


def relationship_services() -> list[type]:
    """Every service built on the relationship base in ``core/services/``, mixins left out."""
    for module in pkgutil.walk_packages(core.services.__path__, "core.services."):
        importlib.import_module(module.name)
    services = [
        cls
        for cls in _subclasses(BaseRelationshipAnalyticsService)
        if cls.__module__.startswith("core.services.") and not cls.__name__.startswith("_")
    ]
    return sorted(services, key=attrgetter("__qualname__"))


def _parameters(cls: type) -> dict[str, inspect.Parameter]:
    # STRING never evaluates an annotation, so a TYPE_CHECKING-only name stays readable.
    return dict(inspect.signature(cls.__init__, annotation_format=Format.STRING).parameters)


def optional_for_the_caller(classes: list[type]) -> list[str]:
    """The classes whose constructor lets a caller leave the relationship service out or
    pass ``None``."""
    named = []
    for cls in classes:
        parameter = _parameters(cls).get("relationship_service")
        if (
            parameter is None
            or parameter.default is not inspect.Parameter.empty
            or parameter.annotation is inspect.Parameter.empty
            or _ADMITS_NONE.search(str(parameter.annotation))
        ):
            named.append(cls.__name__)
    return named


def optional_attribute(classes: list[type]) -> list[str]:
    """The classes that do not declare ``relationships`` with a type admitting no ``None``."""
    named = []
    for cls in classes:
        annotation = get_annotations(cls, format=Format.STRING).get("relationships")
        if annotation is None or _ADMITS_NONE.search(str(annotation)):
            named.append(cls.__name__)
    return named


def declaring_relationships(classes: list[type]) -> list[str]:
    """The classes whose own body declares or sets ``relationships``."""
    return [
        cls.__name__
        for cls in classes
        if "relationships" in get_annotations(cls, format=Format.STRING)
        or "relationships" in vars(cls)
    ]


def test_no_read_asserts_the_service_and_no_class_flag_asks_for_it() -> None:
    sources = core_sources()
    assert sources, "found no source under core/"
    assert retired_mechanisms(sources) == []


def test_the_services_that_need_one_are_built_on_the_relationship_base() -> None:
    assert {cls.__name__ for cls in relationship_services()} >= REQUIRING


def test_the_base_and_every_service_on_it_take_the_service_with_no_default() -> None:
    services = relationship_services()
    assert services, "found no service on the relationship base"
    assert optional_for_the_caller([BaseRelationshipAnalyticsService, *services]) == []


def test_the_base_declares_a_relationships_attribute_that_admits_no_none() -> None:
    assert optional_attribute([BaseRelationshipAnalyticsService]) == []


def test_the_shared_mechanism_b_mixin_declares_no_relationships_attribute() -> None:
    assert declaring_relationships([_CoreIntelligenceMixin]) == []


def test_the_task_knowledge_analyzer_takes_the_service_with_no_default() -> None:
    assert optional_for_the_caller([TaskKnowledgeAnalyzer]) == []


def test_the_factory_slot_types_the_relationship_service_it_passes() -> None:
    """``create_common_sub_services`` builds Principles intelligence through this slot: an
    ``Any`` here would leave that one writer's argument unchecked."""
    parameter = inspect.signature(
        _IntelligenceFactory.__call__, annotation_format=Format.STRING
    ).parameters["relationship_service"]
    assert parameter.annotation == "UnifiedRelationshipService[Any, Any, Any]"


# ---------------------------------------------------------------------------
# Controls: each check names exactly the cases built to fail it
# ---------------------------------------------------------------------------

# boundary: service-registry
_A_DEFAULT_SERVICE = cast("UnifiedRelationshipService[Any, Any, Any]", Mock())


class _TakesIt(BaseRelationshipAnalyticsService[object, object]):
    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any],
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


class _InheritsTheBaseConstructor(BaseRelationshipAnalyticsService[object, object]):
    pass


class _OnTheOptionalBase(BaseAnalyticsService[object, object]):
    pass


class _WithAnOptionalType(BaseRelationshipAnalyticsService[object, object]):
    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any] | None,
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


class _WithADefault(BaseRelationshipAnalyticsService[object, object]):
    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any] = _A_DEFAULT_SERVICE,
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


class _WithoutTheParameter(BaseRelationshipAnalyticsService[object, object]):
    def __init__(self, backend: object) -> None:
        super().__init__(backend=backend, relationship_service=_A_DEFAULT_SERVICE)


class _WithAnUntypedParameter(BaseRelationshipAnalyticsService[object, object]):
    def __init__(self, backend: object, relationship_service) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


class _NarrowsTheAttribute:
    # boundary: service-registry
    relationships: UnifiedRelationshipService[Any, Any, Any]


class _WidensTheAttribute:
    # boundary: service-registry
    relationships: UnifiedRelationshipService[Any, Any, Any] | None


class _SetsTheAttribute:
    relationships = None


class _DeclaresNothing:
    pass


def test_control_a_retired_spelling_is_named_by_path_and_line() -> None:
    sources = {
        "core/a.py": "x = 1\n        assert self.relationships is not None  # flagged\n",
        "core/b.py": "    _require_relationships = True\n",
        "core/c.py": "assert self.relationships\nrelationships = None\n",
    }
    assert retired_mechanisms(sources) == ["core/a.py:2", "core/b.py:1"]


def test_control_a_constructor_a_caller_can_skip_is_named() -> None:
    assert optional_for_the_caller(
        [
            _TakesIt,
            _InheritsTheBaseConstructor,
            _OnTheOptionalBase,
            _WithAnOptionalType,
            _WithADefault,
            _WithoutTheParameter,
            _WithAnUntypedParameter,
        ]
    ) == [
        "_OnTheOptionalBase",
        "_WithAnOptionalType",
        "_WithADefault",
        "_WithoutTheParameter",
        "_WithAnUntypedParameter",
    ]


def test_control_an_attribute_that_admits_none_or_is_missing_is_named() -> None:
    assert optional_attribute([_NarrowsTheAttribute, _WidensTheAttribute, _DeclaresNothing]) == [
        "_WidensTheAttribute",
        "_DeclaresNothing",
    ]


def test_control_a_class_that_declares_or_sets_the_attribute_is_named() -> None:
    assert declaring_relationships(
        [_NarrowsTheAttribute, _WidensTheAttribute, _SetsTheAttribute, _DeclaresNothing]
    ) == ["_NarrowsTheAttribute", "_WidensTheAttribute", "_SetsTheAttribute"]
