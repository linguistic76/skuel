"""A search over several kinds names each kind whose search failed — over a real graph.

The partial failures here are the database's own. Two of the reader's tasks, and one
published PathStep, store an instant the statement's ``datetime()`` cannot read
(``'not-an-instant'``), so the server refuses every date-ordered search whose WHERE
admits one of them (``Text cannot be parsed to a DateTime``): the reader's task search,
and the library's path-step search. Nothing is patched for those; the stranger's search
reads only sound rows and answers. A search where EVERY kind fails uses the driver's own
timeout error, raised at ``TimedSession.run`` for every search statement of the labels a
test names (``failing``): the graph-aware and text searches, and on the FULL tier the
hybrid rung's index reads, so the premise holds in both tiers.

What is held:

- ``/search`` with no Type: the polite warning naming Tasks (``#search-unsearched``,
  ``role="status"``) above the other kinds' rows; "Nothing found in the kinds that could
  be searched." when the rest found nothing; the page's error banner when every kind
  failed. The stranger's same searches: no notice, the usual advice.
- the library with both types: the warning naming Path steps at the head of the Ku cards
  and NO Load more although the Ku fill a page (the same search by type draws one); the
  same on the first page (the same page with the step made readable draws one); "Nothing
  found in the kinds that could be searched." in place of "No results match your
  search."; "Search is unavailable right now." when every kind failed, the first page
  included; "More could not be loaded just now." with Try again on page two, for both
  types and for one.
- ``POST /api/search/unified`` and ``GET /api/search/intelligent``: ``failed_domains``
  (sorted canonical values) on every 200, a 503 when every kind failed.
- ``search.executed``: none for a partial or a failed search; the admin's gap list reads
  only the complete one.
- the ``/search`` sweep sends one statement per kind, partial or not (the shared statement
  recorder, ``tests/helpers/statement_recorder.py``).

The unit half, over doubles, is ``tests/unit/test_multi_kind_search_names_failed_kinds.py``.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, TypedDict

import httpx
import pytest
import pytest_asyncio
from neo4j.exceptions import Neo4jError
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from adapters.inbound.search_routes import scope_to_search_page
from adapters.persistence.neo4j.timed_driver import TimedSession
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.search.filter_enums import SearchSortOrder
from core.models.search.query_parser import SearchQueryParser
from core.models.search_request import SearchRequest, SearchResponse
from core.orchestrator.search_router import SearchRouter
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._activity_link_rig import create, wipe
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
    pytest.mark.stores_unreadable_value(
        "two of the reader's tasks and one published PathStep store an instant no read "
        "accepts: the server's own refusal is the partial failure under test"
    ),
]

MARK = "zzqmk"
PAGE = "zzqmkpage"  # the reader's and the stranger's activities, and one Ku
SOLO = "zzqmksolo"  # one of the reader's tasks, nothing else
SHELF = "zzqmkshelf"  # the library's 25 Ku and its one unreadable PathStep
LONE = "zzqmklone"  # the unreadable PathStep alone
NONE = "zzqmknone"  # nothing
WORDS = (PAGE, SOLO, SHELF, LONE, NONE)
READER = seed_user_uid(f"{MARK}reader")
STRANGER = seed_user_uid(f"{MARK}stranger")
ADMIN = seed_user_uid(f"{MARK}admin")
PAGE_KU = f"ku.{MARK}.page"
BAD_STEP = f"ps.{MARK}.shelf-unreadable"
SHELF_KUS = [f"ku.{MARK}.shelf-{n:02d}" for n in range(25)]

PAGE_KINDS = ("Task", "Goal", "Habit", "Event", "Choice", "Principle", "Ku")
REFUSED = "cannot be parsed"
SEARCH_ERROR = "Search error: A database error occurred. Please try again later."
UNAVAILABLE = "Search is unavailable right now. Please try again."
NOTHING_IN_SEARCHED = "Nothing found in the kinds that could be searched."
TRY_ADJUSTING = "Try adjusting your filters or search terms"
MORE_FAILED = "More could not be loaded just now."
UNREADABLE = "not-an-instant"


# --------------------------------------------------------------------------- every kind failing

_TIMEOUT = "Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration"
#: A search statement's head names the label it searches: ``MATCH (entity:Task)`` for the
#: graph-aware search, ``MATCH (n:Task)`` for the text search.
_SEARCHED_LABEL = re.compile(r"^\s*MATCH \((?:entity|n):(\w+)\)")


def _index_names(labels: tuple[str, ...]) -> frozenset[str]:
    """The indexes the hybrid rung reads for ``labels``: each one's fulltext index and the
    vector index ``Neo4jVectorSearchService`` names (``<label>_embedding_idx``)."""
    return frozenset(
        {NeoLabel.fulltext_index_name(label) for label in labels}
        | {f"{label.lower()}_embedding_idx" for label in labels}
    )


@contextmanager
def failing(*labels: str) -> Iterator[list[str]]:
    """While open, every search statement of a named label raises the driver's timeout error.

    A search statement is the graph-aware or text search (its head ``MATCH (entity:<Label>)`` /
    ``MATCH (n:<Label>)``) or an index procedure the FULL tier's hybrid rung calls (its
    ``index_name`` parameter one of the label's indexes). Yields the list of what it refused
    — the label, or the index name — so a test can hold which statements it reached.
    """
    indexes = _index_names(labels)
    refused: list[str] = []
    send = TimedSession.run

    # boundary: neo4j's run — the query, parameters and options, forwarded verbatim
    async def run(self: TimedSession, query: Any, *args: Any, **kwargs: Any) -> Any:
        match = _SEARCHED_LABEL.match(str(getattr(query, "text", query)))
        params = args[0] if args and isinstance(args[0], dict) else kwargs
        index_name = params.get("index_name")
        if (match and match.group(1) in labels) or index_name in indexes:
            refused.append(match.group(1) if match else str(index_name))
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                raise Neo4jError.hydrate(code=_TIMEOUT, message="transaction timed out")
        return await send(self, query, *args, **kwargs)

    TimedSession.run = run  # type: ignore[method-assign]
    try:
        yield refused
    finally:
        TimedSession.run = send  # type: ignore[method-assign]


# --------------------------------------------------------------------------- the world


class _World(TypedDict):
    router: SearchRouter
    driver: AsyncDriver
    anonymous: httpx.AsyncClient
    reader: httpx.AsyncClient
    stranger: httpx.AsyncClient
    admin: httpx.AsyncClient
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


async def _clear_search_events(driver: AsyncDriver) -> None:
    async with driver.session() as session:
        await session.run(
            "MATCH (e:SearchEvent) WHERE e.query_text IN $words DETACH DELETE e", words=list(WORDS)
        )


async def _wipe_all(driver: AsyncDriver) -> None:
    for uid in (READER, STRANGER, ADMIN):
        await wipe(driver, uid, MARK)
    await _clear_search_events(driver)


async def _set_step_instant(driver: AsyncDriver, value: str) -> None:
    async with driver.session() as session:
        await session.run(
            "MATCH (s:PathStep {uid: $uid}) SET s.created_at = $value, s.updated_at = $value",
            uid=BAD_STEP,
            value=value,
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[_World]:
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    for word in WORDS:
        assert not SearchQueryParser().parse(word).has_filters(), word
    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    await _wipe_all(driver)
    async with driver.session() as session:
        await session.run(
            """
            UNWIND $users AS user
            MERGE (u:User {uid: user.uid})
            SET u.title = user.uid, u.display_name = user.name, u.email = user.uid + '@example.com',
                u.role = user.role, u.created_at = datetime(), u.updated_at = datetime()
            """,
            users=[
                {"uid": READER, "name": "Reader", "role": "registered"},
                {"uid": STRANGER, "name": "Stranger", "role": "registered"},
                {"uid": ADMIN, "name": "Admin", "role": "admin"},
            ],
        )
        await session.run(
            """
            UNWIND $kus AS ku
            MERGE (k:Entity:Ku {uid: ku.uid})
            SET k.title = ku.title, k.entity_type = 'ku', k.status = 'active',
                k.publication_state = 'published', k.created_at = ku.created,
                k.updated_at = ku.created
            """,
            kus=[{"uid": PAGE_KU, "title": f"{PAGE} ku", "created": "2001-01-01T00:00:00+00:00"}]
            + [
                {
                    "uid": uid,
                    "title": f"{SHELF} idea {n:02d}",
                    "created": f"2010-01-{n + 1:02d}T00:00:00+00:00",
                }
                for n, uid in enumerate(SHELF_KUS)
            ],
        )
        await session.run(
            """
            MERGE (s:Entity:PathStep {uid: $uid}) ON CREATE SET s.created_at = datetime(), s.updated_at = datetime()
            SET s.title = $title, s.entity_type = 'path_step', s.status = 'active',
                s.publication_state = 'published'
            """,
            uid=BAD_STEP,
            title=f"{SHELF} {LONE} step",
        )
    await _set_step_instant(driver, UNREADABLE)

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="multi-kind-search-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    async with (
        _client(app) as anonymous,
        _client(app) as reader,
        _client(app) as stranger,
        _client(app) as admin,
    ):
        for client, uid in ((reader, READER), (stranger, STRANGER), (admin, ADMIN)):
            assert (await client.get(f"/sign-in/{uid}")).status_code == 200
        high = {"priority": "high"}
        own = {
            "task": await create(reader, "tasks", f"{PAGE} task", **high),
            "solo": await create(reader, "tasks", f"{SOLO} task", **high),
            "goal": await create(reader, "goals", f"{PAGE} goal", **high),
            "habit": await create(reader, "habits", f"{PAGE} habit", **high),
        }
        strangers_task = await create(stranger, "tasks", f"{PAGE} stranger task", **high)
        async with driver.session() as session:
            await session.run(
                "MATCH (t:Task) WHERE t.uid IN $uids SET t.created_at = $value",
                uids=[own["task"], own["solo"]],
                value=UNREADABLE,
            )
        yield {
            "router": skuel_app.state.services.search_router,
            "driver": driver,
            "anonymous": anonymous,
            "reader": reader,
            "stranger": stranger,
            "admin": admin,
            "own": own,
            "strangers_task": strangers_task,
        }
    await _wipe_all(driver)


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    return record_statements(monkeypatch)


# --------------------------------------------------------------------------- the control


async def test_the_partial_failures_are_the_servers_own(world: _World) -> None:
    """The instrument: the reader's task searches and the library's step search fail at
    the server; the stranger's task search and the Ku search answer."""
    router = world["router"]
    tasks = router._resolve_graph_aware_service("tasks")
    steps = router._resolve_graph_aware_service("ps")
    assert tasks is not None and steps is not None

    readers = await tasks.graph_aware_faceted_search(SearchRequest(query_text=PAGE), READER)
    assert readers.is_error, f"the reader's tasks search answered {readers.value!r}"
    assert REFUSED in readers.expect_error().message
    text = await router.search(EntityType.TASK, PAGE, user_uid=READER)
    assert text.is_error, f"the reader's tasks text search answered {text.value!r}"
    assert REFUSED in text.expect_error().message

    strangers = await tasks.graph_aware_faceted_search(SearchRequest(query_text=PAGE), STRANGER)
    assert [row.uid for row in strangers.value] == [world["strangers_task"]]

    shelf = SearchRequest(query_text=SHELF, sort_order=SearchSortOrder.CREATED_DESC)
    stepped = await steps.graph_aware_faceted_search(shelf, None)
    assert stepped.is_error, f"the library's step search answered {stepped.value!r}"
    assert REFUSED in stepped.expect_error().message


# --------------------------------------------------------------------------- /search


def _notice(text: str, notice_id: str) -> str:
    """The notice element's markup, from its id to the end of its banner."""
    start = text.index(f'id="{notice_id}"')
    return text[start : text.index("</div>", text.index("could not be searched", start))]


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"query": PAGE}, id="text-sweep"),
        pytest.param({"query": PAGE, "priority": "high"}, id="faceted-sweep"),
    ],
)
async def test_the_search_page_names_the_kind_it_could_not_search(
    world: _World, params: dict[str, str]
) -> None:
    response = await world["reader"].get("/search/results", params=params)

    assert response.status_code == 200, response.text[:300]
    notice = _notice(response.text, "search-unsearched")
    assert "Tasks could not be searched just now." in notice
    assert 'role="status"' in notice and 'role="alert"' not in notice
    assert world["own"]["goal"] in response.text
    assert world["own"]["task"] not in response.text

    # Control: the stranger's same search searched every kind and names none.
    control = await world["stranger"].get("/search/results", params=params)
    assert world["strangers_task"] in control.text
    assert 'id="search-unsearched"' not in control.text
    assert "could not be searched" not in control.text


async def test_the_search_page_says_nothing_was_found_in_what_it_searched(world: _World) -> None:
    response = await world["reader"].get("/search/results", params={"query": SOLO})

    assert "Tasks could not be searched just now." in response.text
    assert "No results found for" in response.text
    assert NOTHING_IN_SEARCHED in response.text
    assert TRY_ADJUSTING not in response.text

    # Control: the stranger has no such task, searched every kind, and is advised as usual.
    control = await world["stranger"].get("/search/results", params={"query": SOLO})
    assert TRY_ADJUSTING in control.text
    assert NOTHING_IN_SEARCHED not in control.text


async def test_the_search_page_shows_its_error_banner_when_every_kind_failed(
    world: _World,
) -> None:
    with failing(*PAGE_KINDS):
        response = await world["stranger"].get("/search/results", params={"query": PAGE})

    assert response.status_code == 200, response.text[:300]
    assert SEARCH_ERROR in response.text
    assert "No results found" not in response.text

    # Control: the same search with nothing failing lists the stranger's task.
    control = await world["stranger"].get("/search/results", params={"query": PAGE})
    assert world["strangers_task"] in control.text and SEARCH_ERROR not in control.text


# --------------------------------------------------------------------------- the library


async def test_the_library_names_the_kind_and_draws_no_load_more(world: _World) -> None:
    response = await world["anonymous"].get("/api/explore/search", params={"q": SHELF})

    assert response.status_code == 200, response.text[:300]
    notice = _notice(response.text, "library-unsearched")
    assert "Path steps could not be searched just now." in notice
    assert 'role="status"' in notice
    shown = [uid for uid in SHELF_KUS if uid in response.text]
    assert len(shown) == 24, shown
    assert "Load more" not in response.text

    # Control: the sound kind alone, by type, fills the same page and draws Load more.
    control = await world["anonymous"].get("/api/explore/search", params={"q": SHELF, "type": "ku"})
    assert len([uid for uid in SHELF_KUS if uid in control.text]) == 24
    assert "Load more" in control.text
    assert 'id="library-unsearched"' not in control.text


async def test_the_library_first_page_names_the_kind_and_draws_no_load_more(
    world: _World,
) -> None:
    response = await world["anonymous"].get("/explore/library/content")

    assert response.status_code == 200, response.text[:300]
    assert "Path steps could not be searched just now." in response.text
    assert "Load more" not in response.text
    assert "No content yet" not in response.text

    # Control: the same first page with the step made readable searches both kinds and
    # draws Load more.
    driver = world["driver"]
    await _set_step_instant(driver, "2001-01-02T00:00:00+00:00")
    try:
        control = await world["anonymous"].get("/explore/library/content")
    finally:
        await _set_step_instant(driver, UNREADABLE)
    assert "Load more" in control.text
    assert "could not be searched" not in control.text


async def test_the_library_says_nothing_was_found_in_what_it_searched(world: _World) -> None:
    response = await world["anonymous"].get("/api/explore/search", params={"q": LONE})

    assert "Path steps could not be searched just now." in response.text
    assert NOTHING_IN_SEARCHED in response.text
    assert "No results match your search." not in response.text

    # Control: a search that matches no step searched both kinds and found nothing.
    control = await world["anonymous"].get("/api/explore/search", params={"q": NONE})
    assert "No results match your search." in control.text
    assert NOTHING_IN_SEARCHED not in control.text


@pytest.mark.parametrize(
    ("path", "params"),
    [
        pytest.param("/api/explore/search", {"q": SHELF}, id="search"),
        pytest.param("/explore/library/content", {}, id="first-page"),
    ],
)
async def test_the_library_is_unavailable_when_every_kind_failed(
    world: _World, path: str, params: dict[str, str]
) -> None:
    with failing("Ku", "PathStep"):
        response = await world["anonymous"].get(path, params=params)

    assert response.status_code == 200, response.text[:300]
    assert UNAVAILABLE in response.text
    assert "No results match" not in response.text
    assert "No content yet" not in response.text


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"q": SHELF, "offset": "24"}, id="both-types"),
        pytest.param({"q": SHELF, "type": "path_step", "offset": "24"}, id="one-type"),
    ],
)
async def test_a_failed_load_more_says_so_and_offers_the_same_page(
    world: _World, params: dict[str, str]
) -> None:
    response = await world["anonymous"].get("/api/explore/search", params=params)

    assert response.status_code == 200, response.text[:300]
    assert 'id="library-load-more-failed"' in response.text
    assert MORE_FAILED in response.text
    assert "Try again" in response.text
    assert re.search(r"hx-vals=[^>]*offset[^>]*24", response.text), "Try again asks for page two"
    assert not [uid for uid in SHELF_KUS if uid in response.text]

    # Control: the sound kind's own page two answers its 25th card.
    control = await world["anonymous"].get(
        "/api/explore/search", params={"q": SHELF, "type": "ku", "offset": "24"}
    )
    assert SHELF_KUS[0] in control.text and MORE_FAILED not in control.text


# --------------------------------------------------------------------------- the JSON doors


async def test_the_json_doors_name_the_failed_kind(world: _World) -> None:
    unified = await world["reader"].post("/api/search/unified", json={"query": PAGE})
    intelligent = await world["reader"].get("/api/search/intelligent", params={"q": PAGE})

    for response in (unified, intelligent):
        assert response.status_code == 200, response.text[:300]
        body = response.json()
        assert body["failed_domains"] == ["task"]
        assert "task" not in body["results_by_domain"]
        assert {item["uid"] for item in body["results_by_domain"]["goal"]} == {world["own"]["goal"]}

    # Control: the stranger's searches searched every kind.
    for response in (
        await world["stranger"].post("/api/search/unified", json={"query": PAGE}),
        await world["stranger"].get("/api/search/intelligent", params={"q": PAGE}),
    ):
        assert response.json()["failed_domains"] == []


async def test_the_json_doors_answer_503_when_every_kind_failed(world: _World) -> None:
    every = (*PAGE_KINDS, "PathStep", "LearningPath", "Exercise", "RevisedExercise")
    with failing(*every) as refused:
        unified = await world["stranger"].post("/api/search/unified", json={"query": PAGE})
        intelligent = await world["stranger"].get("/api/search/intelligent", params={"q": PAGE})

    for response in (unified, intelligent):
        assert response.status_code == 503, response.text[:300]
        assert response.json()["category"] == ErrorCategory.DATABASE.value

    # The premise, in each tier: on FULL the unified door's hybrid rung reads the curriculum
    # kinds' fulltext indexes, and the seam refused those too; on CORE no rung runs.
    rung = {NeoLabel.fulltext_index_name(label) for label in ("Ku", "PathStep", "LearningPath")}
    if world["router"]._vector_search is None:
        assert not rung & set(refused), f"a hybrid rung ran on the CORE tier: {refused}"
    else:
        assert rung <= set(refused), f"the rung's fulltext reads were not refused: {refused}"


# --------------------------------------------------------------------------- events and gaps


async def _gap_queries(world: _World) -> list[str]:
    """The queries of this file that the admin's gap list shows."""
    response = await world["admin"].get("/admin/analytics")
    assert response.status_code == 200, response.text[:300]
    cells = [
        re.sub(r"<[^>]+>|\s+", "", cell)
        for cell in re.findall(r"<td[^>]*>(.*?)</td>", response.text, re.DOTALL)
    ]
    return sorted({cell for cell in cells if cell.startswith(MARK)})


async def test_the_gap_list_reads_only_the_complete_search(world: _World) -> None:
    driver = world["driver"]
    await _clear_search_events(driver)

    # A complete search that found nothing: a gap (the control).
    await world["reader"].get("/search/results", params={"query": NONE})
    # A partial search: tasks could not be searched.
    await world["reader"].get("/search/results", params={"query": PAGE})
    await world["reader"].get("/api/search/intelligent", params={"q": PAGE})
    # Every kind failed.
    with failing(*PAGE_KINDS):
        await world["stranger"].get("/search/results", params={"query": SOLO})
    with failing("Ku", "PathStep"):
        await world["anonymous"].get("/api/explore/search", params={"q": SHELF})

    async with driver.session() as session:
        written = await (
            await session.run(
                "MATCH (e:SearchEvent) WHERE e.query_text IN $words RETURN e.query_text AS q",
                words=list(WORDS),
            )
        ).data()
    assert [row["q"] for row in written] == [NONE]
    assert await _gap_queries(world) == [NONE]


# --------------------------------------------------------------------------- statements


async def test_the_search_page_sweep_sends_one_statement_per_kind(
    world: _World, statements: StatementRecorder
) -> None:
    """A partial search sends what a complete one sends: one search per kind."""
    router = world["router"]
    request = scope_to_search_page(SearchRequest(query_text=PAGE))

    partial, partial_count = await statements.measure(
        lambda: router.faceted_search(request, READER, log_event=False)
    )
    complete, complete_count = await statements.measure(
        lambda: router.faceted_search(request, STRANGER, log_event=False)
    )

    assert partial.is_ok and partial.value.failed_domains == ["task"]
    assert complete.is_ok and complete.value.failed_domains == []
    assert partial_count == complete_count == len(PAGE_KINDS)

    # Control: the recorder counts one statement more when one more is sent.
    async def search_and_one_more() -> Result[SearchResponse]:
        result = await router.faceted_search(request, STRANGER, log_event=False)
        async with world["driver"].session() as session:
            await session.run("RETURN 1")
        return result

    _, with_one_more = await statements.measure(search_and_one_more)
    assert with_one_more == len(PAGE_KINDS) + 1
