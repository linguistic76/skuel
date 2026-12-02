"""A search that names one domain answers that domain or its failure — over a real graph.

The failures here are the database's own. One of the reader's tasks, and one published
Ku, store an instant the statement's ``datetime()`` cannot read (``'not-an-instant'``), so
the server refuses every date-ordered search whose WHERE admits that row
(``Neo.ClientError.Statement.SyntaxError: Text cannot be parsed to a DateTime``). Nothing
is patched: backend, service, router and routes run as the app wires them. The stranger's
search reads only the stranger's rows and answers, so the failure is the reader's alone.

What is held:

- ``faceted_search`` naming the tasks domain — by ``domain`` or by one entity type, with
  a query, a filter, both or neither — answers the DATABASE error, and no statement
  searches any other label (a statement recorder windowed to the one call);
- ``domain=knowledge`` with the Ku text search refused answers that error, unswept;
- ``intelligent_search`` leaves the failed kinds out of its rows (tasks, and Ku, whose
  text search meets the unreadable Ku), names them in ``failed_domains``, and files every
  row under its own kind, for a plain, a priority and a status query;
- a signed-out ``domain=tasks`` answers no rows and sends no statement;
- the doors: ``/search/results`` with a Type renders its error banner, the library with a
  type its "Search is unavailable right now." state, and ``GET /api/search/intelligent``
  answers 200 without the failed kind's rows and names it in ``failed_domains``.

The unit half, over doubles, is ``tests/unit/test_named_domain_search_answers_its_failure.py``.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, TypedDict

import httpx
import pytest
import pytest_asyncio
from neo4j import AsyncSession
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from core.models.enums.activity_enums import Priority
from core.models.enums.entity_enums import Domain, EntityType
from core.models.search.filter_enums import SearchSortOrder
from core.models.search_request import SearchRequest
from core.orchestrator.search_router import SearchRouter
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, seed_published_path_step, wipe
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
    pytest.mark.stores_unreadable_value(
        "the reader's task and a published Ku store an instant no read accepts: "
        "the server's own refusal is the failure under test"
    ),
]

MARK = "zzqnameddomain"
READER = seed_user_uid(f"{MARK}r")
STRANGER = seed_user_uid(f"{MARK}s")
KU = f"ku.{MARK}.unreadable"
STEP = f"ps.{MARK}.sound"

#: The refusal the server answers a statement that orders by an unreadable instant.
REFUSED = "cannot be parsed"
#: The display message of a DATABASE error, as the search page's banner shows it.
SEARCH_PAGE_BANNER = "Search error: A database error occurred. Please try again later."
LIBRARY_UNAVAILABLE = "Search is unavailable right now. Please try again."


# --------------------------------------------------------------------------- the recorder

#: The statements one call sends, None outside ``_searched_labels``. asyncio copies the
#: context into a task when the task is created, so only the call's own tasks append.
_WINDOW: ContextVar[list[str] | None] = ContextVar("failed_search_statements", default=None)
#: A search statement's head names the label it searches: ``MATCH (entity:Task)`` for the
#: graph-aware search, ``MATCH (n:Task)`` for the text search.
_SEARCHED_LABEL = re.compile(r"^\s*MATCH \((?:entity|n):(\w+)\)")


@pytest.fixture
def recording(monkeypatch: pytest.MonkeyPatch) -> None:
    """Note each statement the driver sends, in the sending task, before it is sent."""
    send = AsyncSession.run

    # boundary: neo4j's run — the query, parameters and options, forwarded verbatim
    async def run(self: AsyncSession, query: Any, *args: Any, **kwargs: Any) -> Any:
        window = _WINDOW.get()
        if window is not None:
            window.append(str(getattr(query, "text", query)))
        return await send(self, query, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "run", run)


async def _searched_labels[T](read: Callable[[], Awaitable[T]]) -> tuple[T, set[str]]:
    """Run ``read``; return its result and every label a statement it sent searched."""
    sent: list[str] = []
    token = _WINDOW.set(sent)
    try:
        result = await read()
    finally:
        _WINDOW.reset(token)
    return result, {match.group(1) for text in sent if (match := _SEARCHED_LABEL.match(text))}


# --------------------------------------------------------------------------- the world


class _World(TypedDict):
    """What the module's fixture seeds, and hands each test."""

    router: SearchRouter
    anonymous: httpx.AsyncClient
    reader: httpx.AsyncClient
    stranger: httpx.AsyncClient
    own: dict[str, str]
    strangers_task: str


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


async def _wipe_all(driver: AsyncDriver) -> None:
    for uid in (READER, STRANGER):
        await wipe(driver, uid, MARK)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[_World]:
    """The reader's sound goal and habit and unreadable task, the stranger's sound task, a
    published Ku that stores an unreadable instant and a sound published PathStep."""
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    await _wipe_all(driver)
    async with driver.session() as session:
        for uid in (READER, STRANGER):
            await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=uid)
        await session.run(
            """
            MERGE (k:Entity:Ku {uid: $uid})
            SET k.title = $title, k.entity_type = 'ku', k.publication_state = 'published',
                k.created_at = 'not-an-instant', k.updated_at = 'not-an-instant'
            """,
            uid=KU,
            title=f"{MARK} ku",
        )
    await seed_published_path_step(driver, STEP, f"{MARK} step")

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="failed-named-search-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    async with _client(app) as anonymous, _client(app) as reader, _client(app) as stranger:
        assert (await reader.get(f"/sign-in/{READER}")).status_code == 200
        assert (await stranger.get(f"/sign-in/{STRANGER}")).status_code == 200
        high = {"priority": "high"}
        own = {
            "task": await create(reader, "tasks", f"{MARK} task", status="active", **high),
            "goal": await create(reader, "goals", f"{MARK} goal", **high),
            "habit": await create(reader, "habits", f"{MARK} habit", **high),
        }
        strangers_task = await create(stranger, "tasks", f"{MARK} stranger task", **high)
        async with driver.session() as session:
            await session.run(
                "MATCH (t:Task {uid: $uid}) SET t.created_at = 'not-an-instant'",
                uid=own["task"],
            )
        yield {
            "router": skuel_app.state.services.search_router,
            "anonymous": anonymous,
            "reader": reader,
            "stranger": stranger,
            "own": own,
            "strangers_task": strangers_task,
        }
    await _wipe_all(driver)


# --------------------------------------------------------------------------- the control


async def test_the_failures_are_the_servers_own(world: _World) -> None:
    """The instrument: each search this file names fails at the server, and only for the
    rows that store the unreadable instant."""
    router: SearchRouter = world["router"]
    tasks = router._resolve_graph_aware_service("tasks")
    ku = router._resolve_graph_aware_service("ku")
    assert tasks is not None and ku is not None

    readers = await tasks.graph_aware_faceted_search(SearchRequest(query_text=MARK), READER)
    assert readers.is_error, f"the reader's tasks search answered {readers.value!r}"
    assert readers.expect_error().category is ErrorCategory.DATABASE
    assert REFUSED in readers.expect_error().message

    strangers = await tasks.graph_aware_faceted_search(SearchRequest(query_text=MARK), STRANGER)
    assert strangers.is_ok, strangers.expect_error()
    assert [row["uid"] for row in strangers.value] == [world["strangers_task"]]

    library = SearchRequest(query_text=MARK, sort_order=SearchSortOrder.CREATED_DESC)
    ku_faceted = await ku.graph_aware_faceted_search(library, None)
    assert ku_faceted.is_error, f"the Ku faceted search answered {ku_faceted.value!r}"
    assert REFUSED in ku_faceted.expect_error().message

    ku_text = await router.search(EntityType.KU, MARK)
    assert ku_text.is_error, f"the Ku text search answered {ku_text.value!r}"
    assert REFUSED in ku_text.expect_error().message


# --------------------------------------------------------------------------- the router


@pytest.mark.parametrize(
    "request_",
    [
        pytest.param(SearchRequest(query_text=MARK, domain=Domain.TASKS), id="domain-query"),
        pytest.param(
            SearchRequest(query_text=MARK, domain=Domain.TASKS, priority=Priority.HIGH),
            id="domain-query-priority",
        ),
        pytest.param(
            SearchRequest(domain=Domain.TASKS, priority=Priority.HIGH), id="domain-priority"
        ),
        pytest.param(SearchRequest(domain=Domain.TASKS), id="domain-alone"),
        pytest.param(
            SearchRequest(query_text=MARK, entity_types=[EntityType.TASK]), id="one-type-query"
        ),
        pytest.param(
            SearchRequest(query_text=MARK, entity_types=[EntityType.TASK], priority=Priority.HIGH),
            id="one-type-query-priority",
        ),
    ],
)
async def test_a_named_tasks_search_answers_the_failure(
    world: _World, recording: None, request_: SearchRequest
) -> None:
    router: SearchRouter = world["router"]

    result, searched = await _searched_labels(
        lambda: router.faceted_search(request_, READER, log_event=False)
    )

    assert result.is_error, f"a failed tasks search answered {result.value!r}"
    assert result.expect_error().category is ErrorCategory.DATABASE
    assert REFUSED in result.expect_error().message
    assert searched == {"Task"}, f"a search that named tasks searched {sorted(searched)}"


async def test_a_named_knowledge_search_answers_the_failure(world: _World, recording: None) -> None:
    router: SearchRouter = world["router"]

    result, searched = await _searched_labels(
        lambda: router.faceted_search(
            SearchRequest(query_text=MARK, domain=Domain.KNOWLEDGE), READER, log_event=False
        )
    )

    assert result.is_error, f"a failed knowledge search answered {result.value!r}"
    assert REFUSED in result.expect_error().message
    assert searched == {"Ku"}, f"a search that named knowledge searched {sorted(searched)}"


def _kind_of(entity: object) -> str | None:
    """The kind a filed row says it is: a faceted row's ``_domain`` stamp, a text-search
    model's ``entity_type``."""
    if isinstance(entity, dict):
        return str(entity.get("_domain"))
    entity_type = getattr(entity, "entity_type", None)
    return entity_type.value if isinstance(entity_type, EntityType) else None


@pytest.mark.parametrize("query", [MARK, f"urgent {MARK}", f"active {MARK}"])
async def test_intelligent_search_leaves_the_failed_kind_out(world: _World, query: str) -> None:
    router: SearchRouter = world["router"]

    result = await router.intelligent_search(query, user_uid=READER)

    assert result.is_ok, result.expect_error()
    filed = result.value.results_by_domain
    assert EntityType.TASK not in filed, (
        f"the failed tasks search filed {[item.uid for item in filed[EntityType.TASK]]}"
    )
    # The published Ku stores the unreadable instant too, so its text search fails beside
    # the tasks search; both are named.
    assert result.value.failed_domains == (EntityType.KU, EntityType.TASK)
    misfiled = [
        (key.value, item.uid, _kind_of(item.entity))
        for key, items in filed.items()
        for item in items
        if _kind_of(item.entity) != key.value
    ]
    assert not misfiled, f"rows filed under another kind: {misfiled}"
    # Positive control: the sound kinds answer, each under its own key.
    assert [item.uid for item in filed[EntityType.GOAL]] == [world["own"]["goal"]]
    assert [item.uid for item in filed[EntityType.HABIT]] == [world["own"]["habit"]]


@pytest.mark.parametrize(
    "request_",
    [
        pytest.param(SearchRequest(query_text=MARK, domain=Domain.TASKS), id="query"),
        pytest.param(SearchRequest(domain=Domain.TASKS), id="alone"),
    ],
)
async def test_a_signed_out_search_naming_tasks_answers_nothing(
    world: _World, recording: None, request_: SearchRequest
) -> None:
    """No rows and no statement: the published step this file seeds would answer any
    sweep of the catalog."""
    router: SearchRouter = world["router"]

    result, searched = await _searched_labels(
        lambda: router.faceted_search(request_, None, log_event=False)
    )

    assert result.is_ok, result.expect_error()
    assert result.value.results == []
    assert searched == set(), f"a signed-out tasks search searched {sorted(searched)}"

    # Control: the recorder sees a search when one is sent — the reader's goals.
    _, signed_in = await _searched_labels(
        lambda: router.faceted_search(
            SearchRequest(query_text=MARK, domain=Domain.GOALS), READER, log_event=False
        )
    )
    assert signed_in == {"Goal"}, signed_in


# --------------------------------------------------------------------------- the doors


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"query": MARK, "entity_type": "task"}, id="type"),
        pytest.param(
            {"query": MARK, "entity_type": "task", "priority": "high"}, id="type-priority"
        ),
    ],
)
async def test_the_search_page_renders_its_error_banner(
    world: _World, params: dict[str, str]
) -> None:
    response = await world["reader"].get("/search/results", params=params)

    assert response.status_code == 200, response.text[:300]
    assert SEARCH_PAGE_BANNER in response.text
    assert "No results found" not in response.text

    # Control: the stranger's same search reads only sound rows and lists them.
    control = await world["stranger"].get("/search/results", params=params)
    assert control.status_code == 200, control.text[:300]
    assert world["strangers_task"] in control.text
    assert SEARCH_PAGE_BANNER not in control.text


async def test_the_library_renders_search_unavailable(world: _World) -> None:
    response = await world["anonymous"].get("/api/explore/search", params={"q": MARK, "type": "ku"})

    assert response.status_code == 200, response.text[:300]
    assert LIBRARY_UNAVAILABLE in response.text
    assert "No results match" not in response.text

    # Control: the sound step's type lists it.
    control = await world["anonymous"].get(
        "/api/explore/search", params={"q": MARK, "type": "path_step"}
    )
    assert control.status_code == 200, control.text[:300]
    assert STEP in control.text


async def test_the_intelligent_door_answers_without_the_failed_kind(
    world: _World,
) -> None:
    response = await world["reader"].get("/api/search/intelligent", params={"q": MARK})

    assert response.status_code == 200, response.text[:300]
    by_kind = response.json()["results_by_domain"]
    assert "task" not in by_kind, f"the failed tasks search answered {by_kind.get('task')}"
    assert response.json()["failed_domains"] == ["ku", "task"]
    filed_under = {
        kind
        for kind, items in by_kind.items()
        for item in items
        if item["uid"] == world["own"]["goal"]
    }
    assert filed_under == {"goal"}
