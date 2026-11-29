"""An analytics service that needs a relationship service cannot be built without one.

``assert self.relationships is not None  # _require_relationships = True`` narrows the
base's optional ``relationships`` at a read. The assert holds only because the service sets
``_require_relationships = True``, and that flag is held from both sides:

- its constructor takes ``relationship_service`` with no default and a type that admits no
  ``None``, so MyPy refuses a typed caller that leaves it out or passes ``None``;
- ``BaseAnalyticsService.__init__`` refuses the ``None`` an untyped caller can still pass.

Every analytics service whose own class or mixins hold that assert is held here to setting
the flag, and every service that sets the flag to that constructor and that refusal.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from annotationlib import Format
from operator import attrgetter
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock

import core.services
from core.services.activity_domain_config import _IntelligenceFactory
from core.services.base_analytics_service import BaseAnalyticsService

if TYPE_CHECKING:
    from core.services.relationships import UnifiedRelationshipService

ASSERT = "assert self.relationships is not None  # _require_relationships = True"

# boundary: service-registry — the services differ in their (Ops, Model) parameters.
AnalyticsClass = type[BaseAnalyticsService[Any, Any]]

_ADMITS_NONE = re.compile(r"\bNone\b|\bOptional\[")


def _subclasses(cls: AnalyticsClass) -> set[AnalyticsClass]:
    found: set[AnalyticsClass] = set()
    for sub in cls.__subclasses__():
        found |= {sub} | _subclasses(sub)
    return found


def analytics_services() -> list[AnalyticsClass]:
    """Every service built on ``BaseAnalyticsService`` in ``core/services/``, mixins left out."""
    for module in pkgutil.walk_packages(core.services.__path__, "core.services."):
        importlib.import_module(module.name)
    services = [
        cls
        for cls in _subclasses(BaseAnalyticsService)
        if cls.__module__.startswith("core.services.") and not cls.__name__.startswith("_")
    ]
    return sorted(services, key=attrgetter("__qualname__"))


def requiring_services() -> list[AnalyticsClass]:
    """The analytics services that set ``_require_relationships = True``."""
    return [service for service in analytics_services() if service._require_relationships]


def _source(cls: type) -> str:
    try:
        return inspect.getsource(cls)
    except OSError, TypeError:  # a built-in class has no source
        return ""


def _parameters(service: AnalyticsClass) -> dict[str, inspect.Parameter]:
    # STRING never evaluates an annotation, so a TYPE_CHECKING-only name stays readable.
    return dict(inspect.signature(service.__init__, annotation_format=Format.STRING).parameters)


def asserting_without_the_flag(services: list[AnalyticsClass]) -> list[str]:
    """The services one of whose classes asserts the relationship service, flag unset."""
    return [
        service.__name__
        for service in services
        if not service._require_relationships
        and any(ASSERT in _source(cls) for cls in service.__mro__)
    ]


def optional_for_the_caller(services: list[AnalyticsClass]) -> list[str]:
    """The flagged services whose constructor lets a caller leave the service out or pass None."""
    named = []
    for service in services:
        if not service._require_relationships:
            continue
        parameter = _parameters(service).get("relationship_service")
        if (
            parameter is None
            or parameter.default is not inspect.Parameter.empty
            or parameter.annotation is inspect.Parameter.empty
            or _ADMITS_NONE.search(str(parameter.annotation))
        ):
            named.append(service.__name__)
    return named


def built_with_none(services: list[AnalyticsClass]) -> list[str]:
    """The services that construct with ``relationship_service=None`` and every other
    required argument a stand-in."""
    named = []
    for service in services:
        arguments: dict[str, object] = {
            name: Mock()
            for name, parameter in _parameters(service).items()
            if name != "self"
            and parameter.default is inspect.Parameter.empty
            and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
        }
        arguments["relationship_service"] = None
        try:
            service(**arguments)
        except ValueError as refusal:
            assert "requires relationship_service" in str(refusal), refusal
            continue
        named.append(service.__name__)
    return named


def test_a_service_whose_reads_assert_a_relationship_service_requires_one() -> None:
    services = analytics_services()
    assert services, "found no analytics service"
    assert asserting_without_the_flag(services) == []


def test_a_service_that_requires_one_takes_it_with_no_default() -> None:
    services = requiring_services()
    assert services, "found no analytics service that requires a relationship service"
    assert optional_for_the_caller(services) == []


def test_a_service_that_requires_one_refuses_an_explicit_none() -> None:
    services = requiring_services()
    assert services, "found no analytics service that requires a relationship service"
    assert built_with_none(services) == []


def test_the_factory_slot_types_the_relationship_service_it_passes() -> None:
    """``create_common_sub_services`` builds Principles intelligence through this slot: an
    ``Any`` here would leave that one writer's argument unchecked."""
    parameter = inspect.signature(
        _IntelligenceFactory.__call__, annotation_format=Format.STRING
    ).parameters["relationship_service"]
    assert parameter.annotation == "UnifiedRelationshipService[Any, Any, Any]"


# ---------------------------------------------------------------------------
# Controls: each check names exactly the classes built to fail it
# ---------------------------------------------------------------------------


class _ReadsWithoutTheFlag(BaseAnalyticsService[object, object]):
    async def read(self) -> None:
        assert self.relationships is not None  # _require_relationships = True


class _ReadsWithTheFlag(BaseAnalyticsService[object, object]):
    _require_relationships = True

    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any],
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)

    async def read(self) -> None:
        assert self.relationships is not None  # _require_relationships = True


class _FlagOverTheBaseConstructor(BaseAnalyticsService[object, object]):
    _require_relationships = True


class _FlagWithAnOptionalType(BaseAnalyticsService[object, object]):
    _require_relationships = True

    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any] | None,
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


# boundary: service-registry
_A_DEFAULT_SERVICE = cast("UnifiedRelationshipService[Any, Any, Any]", Mock())


class _FlagWithADefault(BaseAnalyticsService[object, object]):
    _require_relationships = True

    def __init__(
        self,
        backend: object,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any] = _A_DEFAULT_SERVICE,
    ) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


class _FlagWithoutTheParameter(BaseAnalyticsService[object, object]):
    _require_relationships = True

    def __init__(self, backend: object) -> None:
        super().__init__(backend=backend, relationship_service=_A_DEFAULT_SERVICE)


class _FlagWithAnUntypedParameter(BaseAnalyticsService[object, object]):
    _require_relationships = True

    def __init__(self, backend: object, relationship_service) -> None:
        super().__init__(backend=backend, relationship_service=relationship_service)


def test_control_a_service_asserting_without_the_flag_is_named() -> None:
    assert asserting_without_the_flag([_ReadsWithoutTheFlag, _ReadsWithTheFlag]) == [
        "_ReadsWithoutTheFlag"
    ]


def test_control_a_flagged_constructor_a_caller_can_skip_is_named() -> None:
    assert optional_for_the_caller(
        [
            _FlagOverTheBaseConstructor,
            _FlagWithAnOptionalType,
            _FlagWithADefault,
            _FlagWithoutTheParameter,
            _FlagWithAnUntypedParameter,
            _ReadsWithTheFlag,
            _ReadsWithoutTheFlag,
        ]
    ) == [
        "_FlagOverTheBaseConstructor",
        "_FlagWithAnOptionalType",
        "_FlagWithADefault",
        "_FlagWithoutTheParameter",
        "_FlagWithAnUntypedParameter",
    ]


def test_control_a_service_without_the_flag_builds_with_none() -> None:
    assert built_with_none([_ReadsWithoutTheFlag, _ReadsWithTheFlag]) == ["_ReadsWithoutTheFlag"]
