"""A stat tile that links to a tab counts exactly the rows that tab lists.

Every tile on an Activity list page that carries a link is read back from the
rendered stats bar, its link is followed, and the two numbers are held equal — once
through the list's own selection (``ListView.select_page``), once through the real
pages (the six registrars over a stand-in service: the tile from ``/{domain}/content``,
the rows from ``/{domain}/list-fragment``). The filter bar is held to the same
declaration: it offers no word the list does not answer, and the page reads every
parameter it offers.

A tile that counts one set while its tab lists another is the failure this file
exists for (Tasks' "Active" once counted every task not completed and linked to a
tab of three statuses).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from itertools import product
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
import time_machine
from fasthtml.common import fast_app, to_xml
from starlette.testclient import TestClient

from adapters.inbound.choices_ui import create_choices_ui_routes
from adapters.inbound.events_ui import create_events_ui_routes
from adapters.inbound.goals_ui import create_goals_ui_routes
from adapters.inbound.habits_ui import create_habits_ui_routes
from adapters.inbound.principles_ui import create_principles_ui_routes
from adapters.inbound.tasks_ui import create_tasks_ui_routes
from core.models.choice.choice import Choice
from core.models.enums import EntityStatus, EntityType, Priority
from core.models.enums.principle_enums import PrincipleStrength
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.utils.activity_list_views import (
    CHOICE_LIST_VIEW,
    EVENT_LIST_VIEW,
    GOAL_LIST_VIEW,
    HABIT_LIST_VIEW,
    PRINCIPLE_LIST_VIEW,
    TASK_LIST_VIEW,
)
from core.utils.list_view import ALL, ListView
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from ui.activities.choices_views import ChoiceStatsBar
from ui.activities.events_views import EventStatsBar
from ui.activities.filter_bar import FILTER_CONFIGS, FilterBarConfig
from ui.activities.goals_views import GoalStatsBar
from ui.activities.habits_views import HabitStatsBar
from ui.activities.principles_views import PrincipleStatsBar
from ui.activities.tasks_views import TaskStatsBar

USER = "user_test"

# domain -> (the list's declaration, its stats bar, the facets its page reads)
_DOMAINS: dict[str, tuple[ListView, object, tuple[str, ...]]] = {
    "tasks": (TASK_LIST_VIEW, TaskStatsBar, ("priority",)),
    "goals": (GOAL_LIST_VIEW, GoalStatsBar, ("category",)),
    "habits": (HABIT_LIST_VIEW, HabitStatsBar, ("category",)),
    "events": (EVENT_LIST_VIEW, EventStatsBar, ()),
    "choices": (CHOICE_LIST_VIEW, ChoiceStatsBar, ()),
    "principles": (PRINCIPLE_LIST_VIEW, PrincipleStatsBar, ("category", "strength")),
}


def _filter_bar(domain: str) -> FilterBarConfig:
    """The domain's filter bar — ``FILTER_CONFIGS`` is keyed by the domain's EntityType."""
    (entity_type,) = (t for t in EntityType.activity_types() if t.plural_slug() == domain)
    return FILTER_CONFIGS[entity_type]


# A linked tile: an anchor whose own content holds the tile's figure.
_TILE = re.compile(r'<a href="([^"]+)"[^>]*>(?:(?!</a>).)*?text-3xl[^>]*>([^<]*)</span>', re.DOTALL)


@pytest.fixture(autouse=True)
def _at_noon() -> object:
    with time_machine.travel(datetime(2026, 12, 14, 12, tzinfo=UTC), tick=False):
        yield


def _days() -> list[date | None]:
    today = today_in(current_zone())
    return [None, today - timedelta(days=9), today, today + timedelta(days=9)]


def _statuses(entity_type: EntityType) -> list[EntityStatus]:
    return sorted(entity_type.valid_statuses(), key=lambda status: status.value)


def _corpus(domain: str) -> list:
    """Every legal status of the domain, crossed with what else its groups read."""
    days = _days()
    if domain == "tasks":
        return [
            Task(uid=f"task_{i}", title="t", user_uid=USER, status=status, due_date=day)
            for i, (status, day) in enumerate(product(_statuses(EntityType.TASK), days))
        ]
    if domain == "goals":
        start = today_in(current_zone()) - timedelta(days=30)
        return [
            Goal(
                uid=f"goal_{i}",
                title="g",
                user_uid=USER,
                status=status,
                start_date=start,
                target_date=day,
                progress_percentage=progress,
                priority=Priority.MEDIUM,
            )
            for i, (status, day, progress) in enumerate(
                product(_statuses(EntityType.GOAL), days, [0.0, 100.0])
            )
        ]
    if domain == "habits":
        return [
            Habit(
                uid=f"habit_{i}",
                title="h",
                user_uid=USER,
                status=status,
                is_identity_habit=identity,
                current_streak=i % 4,
            )
            for i, (status, identity) in enumerate(
                product(_statuses(EntityType.HABIT), [True, False])
            )
        ]
    if domain == "events":
        return [
            Event(uid=f"event_{i}", title="e", user_uid=USER, status=status, event_date=day)
            for i, (status, day) in enumerate(product(_statuses(EntityType.EVENT), days))
        ]
    if domain == "choices":
        decided_at = datetime(2026, 9, 1, 12, tzinfo=UTC)
        return [
            Choice(uid=f"choice_{i}", title="c", user_uid=USER, status=status, decided_at=when)
            for i, (status, when) in enumerate(
                product(_statuses(EntityType.CHOICE), [None, decided_at])
            )
        ]
    return [
        Principle(
            uid=f"principle_{i}",
            title="p",
            user_uid=USER,
            status=status,
            strength=strength,
        )
        for i, (status, strength) in enumerate(
            product(_statuses(EntityType.PRINCIPLE), [None, *PrincipleStrength])
        )
    ]


def _tiles_in(domain: str, html: str) -> list[tuple[dict[str, str], int]]:
    """(the link's query parameters, the number shown) for each tile linking to the list."""
    tiles = []
    for href, shown in _TILE.findall(html):
        link = urlsplit(href.replace("&amp;", "&"))
        if link.path == f"/{domain}":
            tiles.append((dict(parse_qsl(link.query)), int(shown)))
    return tiles


def _linked_tiles(domain: str, items: list) -> list[tuple[dict[str, str], int]]:
    _view, stats_bar, _facets = _DOMAINS[domain]
    return _tiles_in(domain, to_xml(stats_bar(items)))  # type: ignore[operator]


def _page_lists(domain: str, items: list, query: dict[str, str]) -> list:
    """What the list page shows for a query string: its defaults, then the link's words."""
    view, _stats_bar, facets = _DOMAINS[domain]
    params = {**dict(view.page_params(*facets)), **query}
    return view.select_page(items, params)


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_a_linked_tile_counts_what_its_tab_lists(domain: str) -> None:
    items = _corpus(domain)
    tiles = _linked_tiles(domain, items)

    assert len(tiles) >= 3, f"{domain}: expected its linked tiles, read {tiles}"
    for query, shown in tiles:
        assert shown == len(_page_lists(domain, items, query)), (domain, query)


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_the_corpus_tells_the_groups_apart(domain: str) -> None:
    """The check above is only as good as its corpus: a tile that shows the total,
    or nothing, for every link would pass it."""
    items = _corpus(domain)
    shown = {tuple(sorted(query.items())): number for query, number in _linked_tiles(domain, items)}

    total = shown.pop((("status", ALL),))
    assert total == len(items)
    assert shown, domain
    for query, number in shown.items():
        assert 0 < number < total, (domain, query, number)


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_a_tiles_link_names_words_the_page_reads(domain: str) -> None:
    view, _stats_bar, facets = _DOMAINS[domain]

    for query, _shown in _linked_tiles(domain, []):
        for name, word in query.items():
            if name == "status":
                assert word == ALL or word in view.groups, (domain, query)
            else:
                assert name in facets, (domain, query)


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_the_filter_bar_offers_only_words_the_list_answers(domain: str) -> None:
    view, _stats_bar, facets = _DOMAINS[domain]
    bar = _filter_bar(domain)

    for select in bar.filters:
        if select.name == "status":
            words = {word for _label, word in select.options}
            assert words <= set(view.groups) | {ALL}, (domain, words - set(view.groups))
            assert select.default == view.default_group
        else:
            assert select.name in facets, (domain, select.name)
            assert select.default == ALL
    assert {word for _label, word in bar.sort_options} <= set(view.sorts), domain
    assert bar.sort_default == view.default_sort


# =============================================================================
# Through the real pages
# =============================================================================

# Each registrar is (rt, service, connection_fetch_backend, ...): the six differ in
# their optional tail, so the map is typed at the three positionals they share.
_REGISTRARS: dict[str, Callable[..., Any]] = {  # boundary: six registrar signatures, one call shape
    "tasks": create_tasks_ui_routes,
    "goals": create_goals_ui_routes,
    "habits": create_habits_ui_routes,
    "events": create_events_ui_routes,
    "choices": create_choices_ui_routes,
    "principles": create_principles_ui_routes,
}


def _fake_auth(request: object) -> str:
    return USER


def _page(domain: str, items: list, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The domain's real list routes over a service that hands back ``items``."""
    monkeypatch.setattr(
        "adapters.inbound.activity_ui_factory.require_authenticated_user", _fake_auth
    )
    service = MagicMock()
    setattr(service, f"get_user_{domain}", AsyncMock(return_value=Result.ok(items)))
    service.search.list_user_categories = AsyncMock(return_value=Result.ok([]))
    backend = MagicMock()
    backend.fetch_entity_connections = AsyncMock(return_value={})
    app, rt = fast_app(pico=False, default_hdrs=False)
    # Tasks and Events take the goals and habits facades their form pickers read.
    extras = (MagicMock(), MagicMock()) if domain in {"tasks", "events"} else ()
    _REGISTRARS[domain](rt, service, backend, *extras)
    return TestClient(app)


def _rows_listed(html: str, items: list) -> int:
    return sum(1 for item in items if re.search(rf"{re.escape(item.uid)}\b", html))


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_on_the_real_page_a_tile_counts_the_rows_its_link_lists(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = _corpus(domain)
    client = _page(domain, items, monkeypatch)

    content = client.get(f"/{domain}/content")
    assert content.status_code == 200
    tiles = _tiles_in(domain, content.text)

    assert len(tiles) >= 3, f"{domain}: expected its linked tiles, read {tiles}"
    assert ({"status": ALL}, len(items)) in tiles
    for query, shown in tiles:
        listed = client.get(f"/{domain}/list-fragment?{urlencode(query)}")
        assert listed.status_code == 200
        assert _rows_listed(listed.text, items) == shown, (domain, query)


@pytest.mark.parametrize("domain", list(_DOMAINS))
def test_the_real_page_reads_every_parameter_its_filter_bar_offers(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A select the page does not read would change nothing when it is used."""
    bar = _filter_bar(domain)
    client = _page(domain, [], monkeypatch)
    offered = {select.name: "probe" for select in bar.filters} | {"sort_by": "probe"}

    shell = client.get(f"/{domain}?{urlencode(offered)}&unread=probe")

    assert shell.status_code == 200
    fragment_urls = re.findall(rf'hx-get="(/{domain}/content[^"]*)"', shell.text)
    assert len(fragment_urls) == 1
    forwarded = dict(parse_qsl(urlsplit(fragment_urls[0].replace("&amp;", "&")).query))
    assert forwarded == offered
