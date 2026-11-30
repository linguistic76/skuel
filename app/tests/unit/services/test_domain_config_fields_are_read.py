"""Every ``DomainConfig`` field is read by ``BaseService`` when its public surface runs.

A config field no method reads is configuration that never reaches its reader: a
service sets it, a doc describes it, and nothing it does changes. The census builds one
service whose config records every field read (a ``DomainConfig`` subclass, so its own
methods count as readers too), drives ``BaseService.__init__`` and every public method of
the six mixins on a recording backend, and lists each field nothing read. The
config-resolved properties are not read directly: a field only a property reads, and no
method reads through it, is unread.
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

#: Fields no ``BaseService`` method reads, each with why it stays.
UNREAD_BY_METHODS: dict[str, str] = {
    "entity_label": (
        "No BaseService method reads it: what a domain's Cypher matches is its backend's own "
        "label, set where the backend is built. ADR-056 defines this field as the label the "
        "mixin layer matches on; it stays while that decision stands."
    ),
}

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


def _recording_config(reads: set[str]) -> DomainConfig:
    """A config whose values take every branch that reads a field."""

    class _Recording(DomainConfig):
        def __getattribute__(self, name: str) -> Any:  # boundary: every attribute, any type
            if name in FIELDS and object.__getattribute__(self, "__dict__").get("_recording"):
                reads.add(name)
            return object.__getattribute__(self, name)

    config = _Recording(
        dto_class=TaskDTO,
        model_class=Task,
        entity_label="Entity",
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
    """Every public method of the six BaseService mixins, called once."""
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
    """Build a service configured by ``config`` and run its whole public surface once."""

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

    assert sorted(set(FIELDS) - reads - set(UNREAD_BY_METHODS)) == []


@pytest.mark.asyncio
async def test_the_exemption_is_exact() -> None:
    """Control: without the exemption, the census names exactly the exempt fields."""
    reads: set[str] = set()
    await _drive(_recording_config(reads))

    assert sorted(set(FIELDS) - reads) == sorted(UNREAD_BY_METHODS)


@pytest.mark.asyncio
async def test_the_census_sees_a_read() -> None:
    """Control: the recorder hears a field read, and only once recording is on."""
    reads: set[str] = set()
    config = _recording_config(reads)
    assert reads == set()

    _ = config.temporal_secondary_sort

    assert reads == {"temporal_secondary_sort"}
