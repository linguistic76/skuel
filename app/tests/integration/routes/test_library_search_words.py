"""``/api/explore/search`` lists the library's catalog, and each word it reads names
something in that word's vocabulary.

The library (``/explore/library``) is the Ku + PathStep catalog, open to anonymous
visitors. Its panel sends three words from ``<select>`` options: ``type`` (a catalog
type; blank is both), ``sort`` (one of the four sorts the panel offers; blank is newest
first) and ``learning_level`` (a ``LearningLevel``; blank is every level). A word outside
its vocabulary is a bare 400 — plain text, no refusal header, so HTMX leaves the grid as
it was — and no search runs: ``type`` naming any other entity type or none, a ``sort``
the panel does not offer (``relevance`` included), a level ``LearningLevel`` does not
name. Every word the panel mints lists the catalog rows it names (a level narrows them).

Measured over real HTTP against the whole wired route tree, anonymous and signed in.
The graph holds a row of each kind a wider ``type`` would reach: a published learning
path, an exercise from the content-vault sync, and the signed-in reader's own task and
entry, each through its own door.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import httpx
import pytest
import pytest_asyncio
from fasthtml.common import to_xml
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER
from core.models.enums.entity_enums import _ENTITY_TYPE_ALIASES, EntityType
from core.models.enums.learning_enums import LearningLevel
from core.models.search.filter_enums import SearchSortOrder
from core.orchestrator.search_router import SearchRouter
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    seed_published_learning_path,
    seed_published_path_step,
    sync_vault_exercises,
    wipe,
)
from tests.integration._app_boot import NEEDS_THE_APP
from ui.explore.cards import render_explore_search_panel

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from neo4j import AsyncDriver

    from core.models.search_request import SearchRequest, SearchResponse
    from core.models.type_hints import UserUID
    from core.utils.result_simplified import Result

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "zzzlibtype"
READER = seed_user_uid(f"{MARK}r")
TEACHER = seed_user_uid(f"{MARK}t")
USERS = (READER, TEACHER)

KU = f"ku.{MARK}.published"
STEP = f"ps.{MARK}.published"
EXERCISE_STEP = f"ps.{MARK}.practised"
PATH = f"lp.{MARK}.path"
EXERCISE = f"ex.{MARK}.practice"

#: The level the published step carries; the other catalog rows carry none.
STEP_LEVEL = LearningLevel.ADVANCED

#: The library's catalog: the two types its card renders (``render_explore_card``).
#: Stated here rather than read from the route, so a wider catalog fails this file.
CATALOG_TYPES = frozenset({EntityType.KU, EntityType.PATH_STEP})

#: Each catalog row, by the type it is.
CATALOG: dict[str, EntityType] = {
    KU: EntityType.KU,
    STEP: EntityType.PATH_STEP,
    EXERCISE_STEP: EntityType.PATH_STEP,
}

#: Every word in ``EntityType.from_string``'s alias table that names a type outside the catalog.
OUTSIDE_WORDS = sorted(
    word for word, entity_type in _ENTITY_TYPE_ALIASES.items() if entity_type not in CATALOG_TYPES
)
#: Words that name no type at all.
UNKNOWN_WORDS = ["ex", "kus", "nonsense"]
#: Every word in that table that names a catalog type, and other spellings of them.
CATALOG_WORDS = [
    *sorted(
        word for word, entity_type in _ENTITY_TYPE_ALIASES.items() if entity_type in CATALOG_TYPES
    ),
    "KU",
    "Path-Step",
    "path step",
    " ps ",
]


async def _set_teacher(driver: AsyncDriver, uid: str) -> None:
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $uid})
            SET u.display_name = $uid, u.email = $uid + '@example.com',
                u.role = 'teacher', u.created_at = datetime(), u.updated_at = datetime()
            """,
            uid=uid,
        )


async def _wipe_all(driver: AsyncDriver) -> None:
    for uid in USERS:
        await wipe(driver, uid, MARK)


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def clients(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    """An anonymous client and a signed-in reader over the whole wired route tree."""
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    await _wipe_all(driver)
    async with driver.session() as session:
        for uid in USERS:
            await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=uid)
        await session.run(
            """
            MERGE (k:Entity:Ku {uid: $uid})
            SET k.title = $title, k.entity_type = 'ku', k.publication_state = 'published',
                k.created_at = '2000-01-01T00:00:00+00:00',
                k.updated_at = '2000-01-01T00:00:00+00:00'
            """,
            uid=KU,
            title=f"{MARK} ku",
        )
    await _set_teacher(driver, TEACHER)
    await seed_published_path_step(driver, STEP, f"{MARK} step")
    async with driver.session() as session:
        await session.run(
            "MATCH (s:PathStep {uid: $uid}) SET s.learning_level = $level",
            uid=STEP,
            level=STEP_LEVEL.value,
        )
    await seed_published_learning_path(driver, PATH, f"{MARK} path")
    vault: Path = tmp_path_factory.mktemp("library_type_vault")
    await sync_vault_exercises(
        driver,
        vault,
        step_uid=EXERCISE_STEP,
        exercises={EXERCISE: f"{MARK} exercise"},
        teacher_uid=TEACHER,
    )

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="library-type-test-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    async with _client(app) as anonymous, _client(app) as reader:
        assert (await reader.get(f"/sign-in/{READER}")).status_code == 200
        await create(reader, "tasks", f"{MARK} own task")
        entry = await reader.post(
            "/api/user-entries", json={"title": f"{MARK} own entry", "content": "notes"}
        )
        assert entry.status_code == 201, entry.text
        yield {"anonymous": anonymous, "reader": reader}
    await _wipe_all(driver)


@pytest.fixture
def searches(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The ``entity_types`` of every faceted search the door runs, in order."""
    seen: list[list[str]] = []
    original = SearchRouter.faceted_search

    async def recording(
        self: SearchRouter,
        request: SearchRequest,
        user_uid: UserUID | None = None,
        *,
        log_event: bool = True,
        entry_point: str = "faceted",
    ) -> Result[SearchResponse]:
        seen.append([str(entity_type) for entity_type in request.entity_types])
        return await original(self, request, user_uid, log_event=log_event, entry_point=entry_point)

    monkeypatch.setattr(SearchRouter, "faceted_search", recording)
    return seen


def _card_links(html: str) -> set[str]:
    """The uid each rendered library card links to."""
    return set(re.findall(r'href="/explore/(?:ku|ps)/([^"]+)"', html))


def _minted_words(name: str) -> list[str]:
    """The ``value`` of every option of the panel's ``name`` select, as the page renders it.

    The Load-more sentinel and the tag chips send the same form, so this select is the
    one source of the word the page puts on a request.
    """
    return re.findall(r'<option[^>]*value="([^"]*)"', _select_html(name))


def _select_html(name: str) -> str:
    """The options markup of the panel's ``name`` select."""
    html = to_xml(render_explore_search_panel([]))
    select = re.search(rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', html, re.DOTALL)
    assert select is not None, f"the panel renders no {name} select"
    return select.group(1)


def _expected(word: str) -> set[str]:
    """The catalog rows a word lists: its type's rows, or every row for a blank word."""
    named = EntityType.from_string(word) if word.strip() else None
    return {uid for uid, entity_type in CATALOG.items() if named in (None, entity_type)}


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
async def test_every_word_the_panel_mints_lists_the_catalog(
    clients: dict[str, httpx.AsyncClient], searches: list[list[str]], caller: str
) -> None:
    words = _minted_words("type")
    # The instrument: a parse that found no words would pass the loop below vacuously.
    assert "" in words
    # An option value is a machine channel: the canonical value, never an alias.
    assert {word for word in words if word} == {entity_type.value for entity_type in CATALOG_TYPES}

    for word in words:
        response = await clients[caller].get(
            "/api/explore/search", params={"q": MARK, "type": word}
        )

        assert response.status_code == 200, (word, response.text[:300])
        assert _card_links(response.text) == _expected(word), word
    assert len(searches) == len(words)


@pytest.mark.parametrize("word", CATALOG_WORDS)
async def test_every_spelling_of_a_catalog_type_lists_that_type(
    clients: dict[str, httpx.AsyncClient], searches: list[list[str]], word: str
) -> None:
    response = await clients["anonymous"].get(
        "/api/explore/search", params={"q": MARK, "type": word}
    )

    assert response.status_code == 200, response.text[:300]
    assert _card_links(response.text) == _expected(word)
    named = EntityType.from_string(word)
    assert named is not None
    assert searches == [[named.value]], "the request carries the canonical value"


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
@pytest.mark.parametrize("word", OUTSIDE_WORDS + UNKNOWN_WORDS)
async def test_a_type_outside_the_catalog_is_refused(
    clients: dict[str, httpx.AsyncClient], searches: list[list[str]], caller: str, word: str
) -> None:
    client = clients[caller]

    response = await client.get("/api/explore/search", params={"q": MARK, "type": word})

    assert response.status_code == 400, response.text[:300]
    assert response.headers["content-type"].startswith("text/plain")
    assert REFUSAL_HEADER not in response.headers
    assert "type must be one of: ku, path_step" in response.text
    assert searches == [], "a refused type runs no search"

    # The control: the same request with no type lists the catalog.
    control = await client.get("/api/explore/search", params={"q": MARK})
    assert control.status_code == 200
    assert _card_links(control.text) == set(CATALOG)


# =============================================================================
# sort and learning_level
# =============================================================================

#: The sorts the panel offers, as it renders them.
MINTED_SORTS = [word for word in _minted_words("sort") if word]
#: Every ``SearchSortOrder`` the panel does not offer, and words that name no sort.
OUTSIDE_SORTS = [
    *sorted(member.value for member in SearchSortOrder if member.value not in MINTED_SORTS),
    "bogus",
    "newest",
    "CREATED_DESC",
    " created_desc",
]
#: The levels the panel offers, as it renders them.
MINTED_LEVELS = [word for word in _minted_words("learning_level") if word]
#: Words that name no ``LearningLevel`` value.
OUTSIDE_LEVELS = ["bogus", "novice", "all", "BEGINNER", " beginner"]


@pytest.fixture
def faceted_requests(monkeypatch: pytest.MonkeyPatch) -> list[SearchRequest]:
    """Every request the door hands the faceted search, in order."""
    seen: list[SearchRequest] = []
    original = SearchRouter.faceted_search

    async def recording(
        self: SearchRouter,
        request: SearchRequest,
        user_uid: UserUID | None = None,
        *,
        log_event: bool = True,
        entry_point: str = "faceted",
    ) -> Result[SearchResponse]:
        seen.append(request)
        return await original(self, request, user_uid, log_event=log_event, entry_point=entry_point)

    monkeypatch.setattr(SearchRouter, "faceted_search", recording)
    return seen


async def _refused(
    client: httpx.AsyncClient,
    faceted_requests: list[SearchRequest],
    params: dict[str, str],
    message: str,
) -> None:
    """The door answers ``params`` with a bare 400 carrying ``message``, and searches nothing.

    The control is the same request without its word: it lists the catalog, and the
    recorder that saw no search for the refusal sees this one.
    """
    response = await client.get("/api/explore/search", params={"q": MARK, **params})

    assert response.status_code == 400, response.text[:300]
    assert response.headers["content-type"].startswith("text/plain")
    assert REFUSAL_HEADER not in response.headers
    assert message in response.text
    assert faceted_requests == [], "a refused word runs no search"

    control = await client.get("/api/explore/search", params={"q": MARK})
    assert control.status_code == 200
    assert _card_links(control.text) == set(CATALOG)
    assert len(faceted_requests) == 1, "the recorder sees the search the control runs"


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
async def test_every_sort_the_panel_mints_lists_the_catalog(
    clients: dict[str, httpx.AsyncClient], faceted_requests: list[SearchRequest], caller: str
) -> None:
    # The instrument: the panel offers sorts, and relevance is not among them.
    assert MINTED_SORTS
    assert SearchSortOrder.RELEVANCE.value not in MINTED_SORTS

    for word in MINTED_SORTS:
        response = await clients[caller].get(
            "/api/explore/search", params={"q": MARK, "sort": word}
        )

        assert response.status_code == 200, (word, response.text[:300])
        assert _card_links(response.text) == set(CATALOG), word
    assert [request.sort_order for request in faceted_requests] == MINTED_SORTS


@pytest.mark.parametrize("params", [{}, {"sort": ""}, {"sort": "  "}])
async def test_a_missing_or_blank_sort_is_the_sort_the_panel_selects(
    clients: dict[str, httpx.AsyncClient],
    faceted_requests: list[SearchRequest],
    params: dict[str, str],
) -> None:
    selected = re.findall(r'<option[^>]*value="([^"]*)"[^>]*\bselected\b', _select_html("sort"))
    assert len(selected) == 1, f"the panel pre-selects {selected!r}"

    response = await clients["anonymous"].get("/api/explore/search", params={"q": MARK, **params})

    assert response.status_code == 200, response.text[:300]
    assert _card_links(response.text) == set(CATALOG)
    assert [request.sort_order for request in faceted_requests] == selected


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
@pytest.mark.parametrize("word", OUTSIDE_SORTS)
async def test_a_sort_the_panel_does_not_offer_is_refused(
    clients: dict[str, httpx.AsyncClient],
    faceted_requests: list[SearchRequest],
    caller: str,
    word: str,
) -> None:
    await _refused(
        clients[caller],
        faceted_requests,
        {"sort": word},
        "sort must be one of: " + ", ".join(MINTED_SORTS),
    )


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
async def test_every_level_the_panel_mints_narrows_the_catalog(
    clients: dict[str, httpx.AsyncClient], faceted_requests: list[SearchRequest], caller: str
) -> None:
    # The instrument: the panel offers every level, and the seeded one is among them.
    assert [level.value for level in LearningLevel] == MINTED_LEVELS
    assert STEP_LEVEL.value in MINTED_LEVELS

    for word in MINTED_LEVELS:
        response = await clients[caller].get(
            "/api/explore/search", params={"q": MARK, "learning_level": word}
        )

        assert response.status_code == 200, (word, response.text[:300])
        assert _card_links(response.text) == ({STEP} if word == STEP_LEVEL.value else set()), word
    assert [request.learning_level for request in faceted_requests] == MINTED_LEVELS


@pytest.mark.parametrize("params", [{}, {"learning_level": ""}, {"learning_level": "  "}])
async def test_a_missing_or_blank_level_is_every_level(
    clients: dict[str, httpx.AsyncClient],
    faceted_requests: list[SearchRequest],
    params: dict[str, str],
) -> None:
    response = await clients["anonymous"].get("/api/explore/search", params={"q": MARK, **params})

    assert response.status_code == 200, response.text[:300]
    assert _card_links(response.text) == set(CATALOG)
    assert [request.learning_level for request in faceted_requests] == [None]


@pytest.mark.parametrize("caller", ["anonymous", "reader"])
@pytest.mark.parametrize("word", OUTSIDE_LEVELS)
async def test_a_level_outside_learning_level_is_refused(
    clients: dict[str, httpx.AsyncClient],
    faceted_requests: list[SearchRequest],
    caller: str,
    word: str,
) -> None:
    await _refused(
        clients[caller],
        faceted_requests,
        {"learning_level": word},
        "learning_level must be one of: " + ", ".join(MINTED_LEVELS),
    )
