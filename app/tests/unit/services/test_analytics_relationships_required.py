"""An analytics service whose reads assert a relationship service refuses to be built without one.

``assert self.relationships is not None  # _require_relationships = True`` narrows the
base's optional ``relationships`` at a read. The assert holds only because the service sets
``_require_relationships = True``: ``BaseAnalyticsService.__init__`` then refuses a missing
relationship service. Every analytics service whose own class or mixins hold that assert is
held here to setting the flag.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from operator import attrgetter
from typing import Any
from unittest.mock import Mock

import pytest

import core.services
from core.services.base_analytics_service import BaseAnalyticsService
from core.services.principles.principles_intelligence_service import (
    PrinciplesIntelligenceService,
)
from core.services.tasks.tasks_intelligence_service import TasksIntelligenceService

ASSERT = "assert self.relationships is not None  # _require_relationships = True"

# boundary: service-registry — the services differ in their (Ops, Model) parameters.
AnalyticsClass = type[BaseAnalyticsService[Any, Any]]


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


def _source(cls: type) -> str:
    try:
        return inspect.getsource(cls)
    except OSError, TypeError:  # a built-in class has no source
        return ""


def asserting_without_the_flag(services: list[AnalyticsClass]) -> list[str]:
    """The services one of whose classes asserts the relationship service, flag unset."""
    return [
        service.__name__
        for service in services
        if not service._require_relationships
        and any(ASSERT in _source(cls) for cls in service.__mro__)
    ]


def test_a_service_whose_reads_assert_a_relationship_service_requires_one() -> None:
    services = analytics_services()
    assert services, "found no analytics service"
    assert asserting_without_the_flag(services) == []


@pytest.mark.parametrize("service_class", [TasksIntelligenceService, PrinciplesIntelligenceService])
def test_construction_without_a_relationship_service_is_refused(
    service_class: AnalyticsClass,
) -> None:
    with pytest.raises(ValueError, match="requires relationship_service"):
        service_class(backend=Mock())


# ---------------------------------------------------------------------------
# Control: a service that asserts without the flag is named
# ---------------------------------------------------------------------------


class _ReadsWithoutTheFlag(BaseAnalyticsService[object, object]):
    async def read(self) -> None:
        assert self.relationships is not None  # _require_relationships = True


class _ReadsWithTheFlag(BaseAnalyticsService[object, object]):
    _require_relationships = True

    async def read(self) -> None:
        assert self.relationships is not None  # _require_relationships = True


def test_control_a_service_asserting_without_the_flag_is_named() -> None:
    assert asserting_without_the_flag([_ReadsWithoutTheFlag, _ReadsWithTheFlag]) == [
        "_ReadsWithoutTheFlag"
    ]
