"""Every service of an Activity Domain reads the domain's ONE ``DomainConfig``.

A range, search or category read answers by its service's config. When the facade and
each sub-service built their own copy, the copies drifted: Goals' core left a cancelled
goal in "not finished" range reads while its facade and search did not, and that is the
copy the calendar and the goal metrics read. So every ``BaseService`` whose config
configures an Activity Domain's model must hold the very object its facade holds —
identity, not equal values: two equal copies are still two places to change.

The services are enumerated, not listed: every module under ``core/services`` is
imported and every ``BaseService`` subclass defined there is read, so a sub-service added
later is covered, and so is one that lives outside its domain's package. The domains are
``ACTIVITY_DOMAIN_CONFIGS``' keys; each facade is ``core.services.<domain>_service``.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator
from typing import Any

import pytest

import core.services
from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.activity_domain_config import ACTIVITY_DOMAIN_CONFIGS
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig, create_activity_domain_config
from core.services.tasks.tasks_domain_config import TASKS_DOMAIN_CONFIG

PACKAGE = "core.services."


def _facade_class(domain: str) -> type[BaseService[Any, Any]]:
    module = importlib.import_module(f"{PACKAGE}{domain}_service")
    facades = [
        cls
        for cls in vars(module).values()
        if isinstance(cls, type)
        and issubclass(cls, BaseService)
        and cls.__module__ == module.__name__
        and cls.__name__.lower() == f"{domain}service"
    ]
    assert len(facades) == 1, f"{module.__name__}: expected one facade, found {facades}"
    return facades[0]


def _subclasses(cls: type) -> Iterator[type]:
    sub: type
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def _service_classes() -> set[type[BaseService[Any, Any]]]:
    """Every ``BaseService`` subclass defined in a module under ``core/services``."""
    for module in pkgutil.walk_packages(core.services.__path__, PACKAGE):
        importlib.import_module(module.name)
    return {cls for cls in _subclasses(BaseService) if cls.__module__.startswith(PACKAGE)}


def divergent(classes: set[type[BaseService[Any, Any]]], facade_config: DomainConfig) -> list[str]:
    """The classes configuring ``facade_config``'s model with any other config object."""
    found = []
    for cls in classes:
        config = cls._get_config_cls()
        if config is None or config.model_class is not facade_config.model_class:
            continue
        if config is not facade_config:
            found.append(f"{cls.__module__}.{cls.__qualname__}")
    return sorted(found)


SERVICES = _service_classes()


@pytest.mark.parametrize("domain", sorted(ACTIVITY_DOMAIN_CONFIGS))
def test_every_service_of_the_domain_holds_the_facades_config(domain: str) -> None:
    facade_config = _facade_class(domain)._get_config_cls()
    assert facade_config is not None
    assert divergent(SERVICES, facade_config) == []


@pytest.mark.parametrize("domain", sorted(ACTIVITY_DOMAIN_CONFIGS))
def test_the_enumeration_reaches_the_registered_sub_services(domain: str) -> None:
    """The walk found the domain's services: its core, search and learning classes, and
    at least the facade beside them — so an empty walk cannot pass the test above."""
    facade = _facade_class(domain)
    registered = ACTIVITY_DOMAIN_CONFIGS[domain]
    expected = {facade, registered.core_class, registered.search_class, registered.learning_class}
    assert expected <= SERVICES


def test_a_service_with_its_own_equal_copy_is_divergent() -> None:
    """Control: a class holding a config equal to the Tasks config but built separately
    is reported — the check is identity, so a re-declared copy fails it."""

    class _TasksCopyService(BaseService[Any, Task]):
        _config = create_activity_domain_config(
            dto_class=TaskDTO,
            model_class=Task,
            date_field="due_date",
            completed_statuses=(EntityStatus.COMPLETED.value, EntityStatus.CANCELLED.value),
        )

    assert _TasksCopyService._config == TASKS_DOMAIN_CONFIG
    assert divergent(SERVICES | {_TasksCopyService}, TASKS_DOMAIN_CONFIG) == [
        f"{__name__}.{_TasksCopyService.__qualname__}"
    ]


@pytest.mark.parametrize(
    ("domain", "finished"),
    [
        ("tasks", {EntityStatus.COMPLETED, EntityStatus.CANCELLED}),
        ("goals", {EntityStatus.COMPLETED, EntityStatus.CANCELLED}),
        ("habits", {EntityStatus.ARCHIVED}),
        ("events", {EntityStatus.COMPLETED}),
        ("choices", {EntityStatus.COMPLETED}),
        ("principles", {EntityStatus.ARCHIVED}),
    ],
)
def test_the_statuses_a_range_read_leaves_out(domain: str, finished: set[EntityStatus]) -> None:
    """What ``include_completed=False`` leaves out, as ruled 2026-12-14: a cancelled task
    and a cancelled goal are finished; FAILED is not ruled finished for either."""
    config = _facade_class(domain)._get_config_cls()
    assert config is not None
    assert {EntityStatus(status) for status in config.completed_statuses} == finished
