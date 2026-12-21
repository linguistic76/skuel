"""``POST /api/search/unified`` reads each ``entity_types`` word as an entity type, or refuses it.

``entity_types`` is a comma-separated list. Each word is read through
``EntityType.from_string`` or ``NonEntityDomain.from_string`` — any spelling either accepts,
aliases included (``ps``, ``knowledge``, ``lp``) — and the router receives its canonical
value. A word that names no type (``tasks``, plural) is a 400 that names it, and no
search runs; one such word in a list refuses the list. A blank list is no filter: the
router runs its cross-domain sweep.

Measured over real HTTP against the whole wired route tree, signed in, through the
JSON, form and query-string encodings. The graph holds the reader's own task and goal and
a published Ku, PathStep and LearningPath.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from core.models.enums.entity_enums import _ENTITY_TYPE_ALIASES, EntityType, NonEntityDomain
from core.orchestrator.search_router import SearchRouter, UnifiedSearchResult
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    seed_published_learning_path,
    seed_published_path_step,
    wipe,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from core.models.search_request import SearchRequest
    from core.services.user import UserContext
    from core.utils.result_simplified import Result

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "zzzunifiedwords"
READER = seed_user_uid(f"{MARK}r")

KU = f"ku.{MARK}.published"
STEP = f"ps.{MARK}.published"
PATH = f"lp.{MARK}.path"

#: Every word in ``EntityType.from_string``'s alias table, every ``NonEntityDomain`` value, and
#: other spellings of them.
ACCEPTED_WORDS = [
    *sorted(_ENTITY_TYPE_ALIASES),
    *(domain.value for domain in NonEntityDomain),
    "Task",
    " task ",
    "Path-Step",
    "path step",
]
#: Lists holding a word that names no type, with the words the refusal names.
OUTSIDE_LISTS: list[tuple[str, list[str]]] = [
    ("tasks", ["tasks"]),
    ("bogus", ["bogus"]),
    ("kus", ["kus"]),
    ("ex", ["ex"]),
    ("task,tasks", ["tasks"]),
    ("tasks,goalz", ["tasks", "goalz"]),
    ("ku, goalz ,ps", ["goalz"]),
]


def _named(word: str) -> EntityType | NonEntityDomain:
    named = EntityType.from_string(word) or NonEntityDomain.from_string(word)
    assert named is not None, word
    return named


async def _wipe(driver: AsyncDriver) -> None:
    await wipe(driver, READER, MARK)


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
async def reader(skuel_app: FastHTMLApp) -> AsyncIterator[httpx.AsyncClient]:
    """A signed-in reader over the whole wired route tree, with a row in five domains."""
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    await _wipe(driver)
    async with driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=READER)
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
    await seed_published_path_step(driver, STEP, f"{MARK} step")
    await seed_published_learning_path(driver, PATH, f"{MARK} path")

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="unified-words-test-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    async with _client(app) as client:
        assert (await client.get(f"/sign-in/{READER}")).status_code == 200
        await create(client, "tasks", f"{MARK} own task")
        await create(client, "goals", f"{MARK} own goal")
        yield client
    await _wipe(driver)


@pytest.fixture
def searches(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The ``entity_types`` of every advanced search the door runs, in order."""
    seen: list[list[str]] = []
    original = SearchRouter.advanced_search

    async def recording(
        self: SearchRouter, request: SearchRequest, user_context: UserContext | None = None
    ) -> Result[UnifiedSearchResult]:
        seen.append([str(entity_type) for entity_type in request.entity_types])
        return await original(self, request, user_context)

    monkeypatch.setattr(SearchRouter, "advanced_search", recording)
    return seen


@pytest.mark.parametrize("word", ACCEPTED_WORDS)
async def test_every_word_naming_a_type_reaches_the_router_as_its_canonical_value(
    reader: httpx.AsyncClient, searches: list[list[str]], word: str
) -> None:
    response = await reader.post("/api/search/unified", json={"query": MARK, "entity_types": word})

    assert response.status_code == 200, response.text[:300]
    assert searches == [[_named(word).value]]


@pytest.mark.parametrize(
    ("words", "listed"),
    [
        ("task", {"task"}),
        ("ku,task", {"ku", "task"}),
        ("ps,lp,knowledge", {"path_step", "learning_path", "ku"}),
        ("task,goal,habit,event,choice,principle", {"task", "goal"}),
    ],
)
async def test_a_list_of_types_lists_their_rows(
    reader: httpx.AsyncClient, searches: list[list[str]], words: str, listed: set[str]
) -> None:
    response = await reader.post("/api/search/unified", json={"query": MARK, "entity_types": words})

    assert response.status_code == 200, response.text[:300]
    assert set(response.json()["results_by_domain"]) == listed
    assert searches == [[_named(word).value for word in words.split(",")]]


@pytest.mark.parametrize("words", ["", "  ", ","])
async def test_a_blank_list_is_no_filter(
    reader: httpx.AsyncClient, searches: list[list[str]], words: str
) -> None:
    response = await reader.post("/api/search/unified", json={"query": MARK, "entity_types": words})

    assert response.status_code == 200, response.text[:300]
    assert searches == [[]]
    assert set(response.json()["results_by_domain"]) == {
        "ku",
        "path_step",
        "learning_path",
        "task",
        "goal",
    }


async def _refused(
    response: httpx.Response,
    reader: httpx.AsyncClient,
    searches: list[list[str]],
    outside: list[str],
) -> None:
    """A 400 naming exactly the words that name no type, and no search; the control runs one."""
    assert response.status_code == 400, response.text[:300]
    body = response.json()
    assert body["category"] == "validation"
    assert body["message"] == "entity_types names no entity type: " + ", ".join(outside)
    assert searches == [], "a refused list runs no search"

    control = await reader.post("/api/search/unified", json={"query": MARK})
    assert control.status_code == 200, control.text[:300]
    assert searches == [[]], "the recorder sees the search the control runs"


@pytest.mark.parametrize(("words", "outside"), OUTSIDE_LISTS)
async def test_a_word_naming_no_type_refuses_the_list(
    reader: httpx.AsyncClient, searches: list[list[str]], words: str, outside: list[str]
) -> None:
    response = await reader.post("/api/search/unified", json={"query": MARK, "entity_types": words})

    await _refused(response, reader, searches, outside)


@pytest.mark.parametrize("encoding", ["form", "query"])
async def test_the_refusal_holds_in_every_encoding(
    reader: httpx.AsyncClient, searches: list[list[str]], encoding: str
) -> None:
    fields = {"query": MARK, "entity_types": "task,tasks"}
    response = (
        await reader.post("/api/search/unified", data=fields)
        if encoding == "form"
        else await reader.post("/api/search/unified", params=fields)
    )

    await _refused(response, reader, searches, ["tasks"])
