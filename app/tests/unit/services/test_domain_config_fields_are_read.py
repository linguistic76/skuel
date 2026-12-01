"""Every ``DomainConfig`` field is read by ``BaseService`` when the census's reads run.

A config field no method reads is configuration that never reaches its reader: a
service sets it, a doc describes it, and nothing it does changes. The census builds one
service whose config records every field read (a ``DomainConfig`` subclass, so its own
methods count as readers too), drives ``BaseService.__init__`` and the reads ``_surface``
names on a recording backend, and lists each field nothing read. Those reads are every
public method of the search and time-query mixins (``get_user_items_in_range_base``
through ``get_user_items_in_range``), the context mixin's ``get_with_content``, the CRUD
mixin's ``get`` and ``list``, the relationship mixin's ``get_prerequisites``,
``get_enables`` and ``get_hierarchy``, and ``get_visible_to_user``; no create, update or
delete runs. The config-resolved properties are not read directly: a field only a
property reads, and no method reads through it, is unread. No field is exempt.
"""

from __future__ import annotations

import dataclasses
import types
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest

from core.models.relationship_names import RelationshipName
from core.models.search_request import SearchRequest
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig
from core.utils.result_simplified import Result

FIELDS = tuple(field.name for field in dataclasses.fields(DomainConfig))


@dataclasses.dataclass(frozen=True)
class _ConfigWithAnUnreadField(DomainConfig):
    """The control's config: one field more than ``DomainConfig``, which no method reads."""

    unread: str = "set, and read by nothing"


UID = "task_00000000000000a1"
USER = "user_00000000000000aa"


class _RecordingBackend:
    """Answers every backend method with an empty ok Result."""

    def __bool__(self) -> bool:
        return True

    # boundary: stands in for every backend method, each with its own arguments and rows
    def __getattr__(self, name: str) -> Callable[..., Awaitable[Result[Any]]]:
        async def method(*_args: Any, **_kwargs: Any) -> Result[Any]:
            if name == "get_user_entities":
                return Result.ok(([], 0))
            if name in ("get", "get_visible_to_user", "get_content"):
                return Result.ok(None)
            if name == "count":
                return Result.ok(0)
            return Result.ok([])

        return method


def _recording_config(
    reads: set[str], config_class: type[DomainConfig] = DomainConfig
) -> DomainConfig:
    """A ``config_class`` whose values take every branch that reads a field."""
    fields = {field.name for field in dataclasses.fields(config_class)}

    def recorded_read(self: DomainConfig, name: str) -> Any:  # boundary: any attribute
        if name in fields and object.__getattribute__(self, "__dict__").get("_recording"):
            reads.add(name)
        return object.__getattribute__(self, name)

    recording = type("_Recording", (config_class,), {"__getattribute__": recorded_read})
    config = recording(
        dto_class=TaskDTO,
        model_class=Task,
        config_lookup_label="Task",
        date_field="due_date",
        completed_statuses=("completed",),
        search_fields=("title", "description"),
        search_order_by="updated_at",
        category_field="category",
        graph_enrichment_patterns=(("APPLIES_KNOWLEDGE", "Entity", "applied_knowledge"),),
        user_ownership_relationship=RelationshipName.OWNS,
        # search_visibility / read_visibility stay None: the derivation then reads
        # them and the ownership relationship both.
        ownership_property="user_uid",
        temporal_exclude_statuses=("completed",),
        temporal_secondary_sort="created_at",
        prerequisite_relationships=(RelationshipName.REQUIRES_KNOWLEDGE,),
    )
    object.__setattr__(config, "_recording", True)
    return config


# boundary: the probe service runs on a stand-in backend; each method returns its own Result
def _surface(service: BaseService[Any, Any]) -> dict[str, Callable[[], Awaitable[Any]]]:
    """The reads the census drives (the module docstring names them), each called once."""
    start, end = date(2026, 1, 1), date(2026, 2, 1)
    return {
        "search": lambda: service.search("x", user_uid=USER),
        "search_for_user": lambda: service.search_for_user("x", USER),
        "list_recent_for_user": lambda: service.list_recent_for_user(USER),
        "get_by_relationship": lambda: service.get_by_relationship(
            UID, RelationshipName.APPLIES_KNOWLEDGE, user_uid=USER
        ),
        "search_connected_to": lambda: service.search_connected_to(
            "x", UID, RelationshipName.APPLIES_KNOWLEDGE, user_uid=USER
        ),
        "search_by_tags": lambda: service.search_by_tags(["a"], user_uid=USER),
        "search_array_field": lambda: service.search_array_field("tags", "a", user_uid=USER),
        "graph_aware_faceted_search": lambda: service.graph_aware_faceted_search(
            SearchRequest(query_text="x"), USER
        ),
        "get_by_status": lambda: service.get_by_status("active", user_uid=USER),
        "get_all_for_user": lambda: service.get_all_for_user(USER),
        "get_by_category": lambda: service.get_by_category("c", user_uid=USER),
        "list_user_categories": lambda: service.list_user_categories(USER),
        "list_all_categories": lambda: service.list_all_categories(),
        "tag_frequencies": lambda: service.tag_frequencies(USER),
        "count": lambda: service.count(),
        "get_user_items_in_range": lambda: service.get_user_items_in_range(USER, start, end),
        "get_upcoming": lambda: service.get_upcoming(user_uid=USER),
        "get_overdue": lambda: service.get_overdue(user_uid=USER),
        "get_active": lambda: service.get_active(USER),
        "get_with_content": lambda: service.get_with_content(UID),
        "get_prerequisites": lambda: service.get_prerequisites(UID),
        "get_enables": lambda: service.get_enables(UID),
        "get_hierarchy": lambda: service.get_hierarchy(UID),
        "get": lambda: service.get(UID),
        "list": lambda: service.list(),
        "get_visible_to_user": lambda: service.get_visible_to_user(UID, USER),
    }


async def _drive(config: DomainConfig) -> None:
    """Build a service configured by ``config`` and call each method ``_surface`` names once."""

    class _Probe(BaseService[Any, Task]):  # boundary: the stand-in backend has no protocol
        _config = config

    service = _Probe(_RecordingBackend())

    async def _an_entity(uid: str) -> Result[Any]:  # boundary: a stand-in entity namespace
        return Result.ok(types.SimpleNamespace(uid=uid, content=None, description="d"))

    for name, call in _surface(service).items():
        if name == "get_with_content":
            service.get = _an_entity  # type: ignore[method-assign]
        await call()


@pytest.mark.asyncio
async def test_every_domain_config_field_has_a_reader() -> None:
    reads: set[str] = set()
    await _drive(_recording_config(reads))

    assert sorted(set(FIELDS) - reads) == []


@pytest.mark.asyncio
async def test_the_census_names_a_field_nothing_reads() -> None:
    """Control: on a config with one field no method reads, the census names that field
    alone, and stops naming it once something reads it."""
    reads: set[str] = set()
    config = _recording_config(reads, _ConfigWithAnUnreadField)
    assert isinstance(config, _ConfigWithAnUnreadField)
    await _drive(config)

    every_field = {field.name for field in dataclasses.fields(_ConfigWithAnUnreadField)}
    assert sorted(every_field - reads) == ["unread"]

    _ = config.unread
    assert sorted(every_field - reads) == []


@pytest.mark.asyncio
async def test_the_census_sees_a_read() -> None:
    """Control: the recorder hears a field read, and only once recording is on."""
    reads: set[str] = set()
    config = _recording_config(reads)
    assert reads == set()

    _ = config.temporal_secondary_sort

    assert reads == {"temporal_secondary_sort"}
