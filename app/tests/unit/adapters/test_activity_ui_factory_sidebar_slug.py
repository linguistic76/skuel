"""The generated page shells light the domain's own sidebar row.

Every Activity Domain has a Tasks+ row named by its slug — Events included —
so the shared factory's list and detail shells (the missing-uid banner too)
light ``domain_name`` and nothing else: a successful create lands on a detail
page whose own row is lit.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import FT, Div, fast_app
from starlette.testclient import TestClient

from adapters.inbound.activity_ui_factory import ActivityUIConfig, create_activity_ui_routes
from core.models.enums.neo_labels import NeoLabel
from core.utils.list_view import ALL, ListView
from core.utils.result_simplified import Result
from ui.activities.filter_bar import FilterBarConfig


@dataclass(frozen=True)
class _Item:
    uid: str
    status: str


def _fake_authenticated_user(request: object) -> str:
    return "user_test"


def _by_uid(item: _Item) -> str:
    return item.uid


_LIST_VIEW: ListView[_Item] = ListView(
    groups={}, sorts={"uid": (_by_uid, False)}, default_group=ALL, default_sort="uid"
)


def _list_component(filtered: list[_Item], connections_map: dict[str, Any]) -> FT:
    return Div(id="event-list")


def _stats_component(all_items: list[_Item]) -> FT:
    return Div()


def _detail_component(entity: _Item, connections: list[Any]) -> FT:
    return Div("detail")


def _client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[str]]:
    seen: list[str] = []

    def fake_sidebar_page(content: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["active"])
        return content

    monkeypatch.setattr(
        "adapters.inbound.activity_ui_factory.require_authenticated_user",
        _fake_authenticated_user,
    )
    monkeypatch.setattr(
        "adapters.inbound.activity_ui_factory.render_activity_sidebar_page", fake_sidebar_page
    )
    app, rt = fast_app(pico=False, default_hdrs=False)
    backend = MagicMock()
    backend.fetch_entity_connections = AsyncMock(return_value={})

    async def get_all(user_uid: str) -> Result[list[_Item]]:
        return Result.ok([])

    async def get_owned(uid: str, user_uid: str) -> Result[_Item]:
        return Result.ok(_Item(uid=uid, status="active"))

    config = ActivityUIConfig(
        domain_name="events",
        domain_singular="event",
        page_title="Events",
        list_view=_LIST_VIEW,
        get_all=get_all,
        get_owned=get_owned,
        backend=backend,
        link_label=NeoLabel.TASK,
        filter_config=FilterBarConfig(
            fragment_url="/events/list-fragment", list_target_id="event-list", filters=[]
        ),
        list_component=_list_component,
        stats_component=_stats_component,
        detail_component=_detail_component,
    )
    create_activity_ui_routes(rt, config)
    return TestClient(app), seen


def test_every_shell_lights_the_domain_row(monkeypatch: pytest.MonkeyPatch) -> None:
    client, seen = _client(monkeypatch)
    client.get("/events")
    client.get("/events/detail?uid=event_1")
    client.get("/events/detail")  # the missing-uid banner is a shell too
    assert seen == ["events", "events", "events"]


def test_the_config_names_no_other_row() -> None:
    """The row is the domain's slug, never a per-domain override."""
    assert "sidebar_active" not in {f.name for f in fields(ActivityUIConfig)}
