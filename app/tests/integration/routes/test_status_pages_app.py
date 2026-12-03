"""What the bootstrapped app answers a refused request, and the sign-in that returns its reader.

A page navigation (a GET or HEAD asking for HTML, no htmx, outside ``/api`` and ``/static``) is
shown a page: the designed Page Not Found page at 404 for an address no route owns, a page at
405, the sign-in page for a page that needs it (303 to ``/login?next=``, and the sign-in returns
there), a page that names no role at 403. Every other request keeps the plain status, as
``text/plain``. Who may open what is unchanged: the census at the end holds every GET route's
answer to a visitor and to a member, and only what a navigation is shown differs from what
every other request is answered.

Over ``skuel_app`` itself (the object ``bootstrap_skuel()`` builds: its session, auth-context and
CSRF middleware and its status handlers), signed in through the real door
(``POST /login/submit``), every session validated against the graph. The rig in
``_activity_link_rig`` wires the routes onto a fresh ``fast_app()``, which has none of these
handlers. The tests read only what the app answers, so they run against any source.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from html import unescape
from typing import TYPE_CHECKING, Any, TypedDict
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest
import pytest_asyncio
from neo4j import AsyncDriver
from starlette.routing import BaseRoute

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.rate_limit import reset_buckets_for_testing
from tests.helpers.statement_recorder import before_each_statement
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzstatuspages"
PASSWORD = "Status-pages-pass-123!"
ROLES = {"member": "member", "teacher": "teacher"}
UNKNOWN = f"/{MARK}-no-such-page"
SECTION = f"/tasks/{MARK}/nothing"
NOPE = f"{MARK}-nope"

NAV = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,"
    "image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "sec-fetch-mode": "navigate",
    "sec-fetch-dest": "document",
}
HX = {"accept": "*/*", "hx-request": "true", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}
HX_HTML = {"accept": "text/html", "hx-request": "true"}
FETCH = {"accept": "*/*", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}
CURL = {"accept": "*/*"}
API = {"accept": "application/json"}
CSS = {"accept": "text/css,*/*;q=0.1", "sec-fetch-dest": "style"}

PLAIN_404 = "404 Not Found"
PLAIN_401 = "Authentication required"


# ----------------------------------------------------------------------------- the world


# boundary: Cypher parameters and record values are whatever the query names
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


def _client(skuel_app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=skuel_app),
        base_url="http://testserver",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
        follow_redirects=False,
    )


async def _sign_in(
    client: httpx.AsyncClient, who: str, next_value: str | None = None
) -> httpx.Response:
    reset_buckets_for_testing()
    form = {"username": f"{MARK}{who}", "password": PASSWORD}
    if next_value is not None:
        form["next"] = next_value
    return await client.post("/login/submit", data=form, headers=NAV)


class World(TypedDict):
    """The bootstrapped app and one signed-in client per reader (``visitor`` signed out)."""

    app: FastHTMLApp
    clients: dict[str, httpx.AsyncClient]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[World]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    assert driver is not None
    emails = [f"{MARK}{who}@example.com" for who in ROLES]

    async def wipe(uids: list[str]) -> None:
        await _run(
            driver, "MATCH (n) WHERE n.uid IN $u OR n.user_uid IN $u DETACH DELETE n", u=uids
        )
        await _run(driver, "MATCH (e:AuthEvent) WHERE e.email IN $e DETACH DELETE e", e=emails)

    leftover = await _run(
        driver, "MATCH (u:User) WHERE u.username STARTS WITH $m RETURN u.uid AS uid", m=MARK
    )
    await wipe([row["uid"] for row in leftover])
    uids: dict[str, str] = {}
    for who, role in ROLES.items():
        made = await services.graph_auth.sign_up(
            email=f"{MARK}{who}@example.com", password=PASSWORD, username=f"{MARK}{who}"
        )
        assert made.is_ok, made
        uids[who] = made.value["user_uid"]
        await _run(
            driver, "MATCH (u:User {uid: $uid}) SET u.role = $role", uid=uids[who], role=role
        )
    clients: dict[str, httpx.AsyncClient] = {"visitor": _client(skuel_app)}
    for who in ROLES:
        clients[who] = _client(skuel_app)
        signed = await _sign_in(clients[who], who)
        assert (signed.status_code, signed.headers.get("location")) == (303, "/today"), signed.text[
            :200
        ]
    try:
        yield {"app": skuel_app, "clients": clients}
    finally:
        for client in clients.values():
            await client.aclose()
        await wipe(list(uids.values()))


_WINDOW: ContextVar[list[str] | None] = ContextVar("status_pages_window", default=None)


def _note(query: str) -> None:
    window = _WINDOW.get()
    if window is not None:
        window.append(query)


#: ``await statements(send)``: the answer and how many statements its request sent.
Statements = Callable[
    [Callable[[], Awaitable[httpx.Response]]], Awaitable[tuple[httpx.Response, int]]
]


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> Statements:
    """``await statements(send)``: the answer and the statements its request sent (zero allowed)."""
    before_each_statement(monkeypatch, _note)

    async def count(send: Callable[[], Awaitable[httpx.Response]]) -> tuple[httpx.Response, int]:
        sent: list[str] = []
        token = _WINDOW.set(sent)
        try:
            response = await send()
        finally:
            _WINDOW.reset(token)
        return response, len(sent)

    return count


# ----------------------------------------------------------------------------- reading an answer


def _error_page_status(body: str) -> str | None:
    found = re.search(r'<div[^>]*id="error-page"[^>]*>', body)
    if not found:
        return None
    status = re.search(r'data-status="(\d+)"', found.group(0))
    return status.group(1) if status else None


def _vary(response: httpx.Response) -> set[str]:
    return {v.strip() for v in response.headers.get("vary", "").split(",") if v.strip()}


def _type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").split(";")[0]


def _next_of(response: httpx.Response) -> str | None:
    location = urlsplit(response.headers.get("location", ""))
    if location.path != "/login":
        return None
    values = parse_qs(location.query).get("next")
    return values[0] if values else None


def _hidden_next(page: str) -> str | None:
    found = re.search(r"""name="next" value=(["'])(.*?)\1""", page)
    return unescape(found.group(2)) if found else None


# ----------------------------------------------------------------------------- a wrong address


@pytest.mark.parametrize("who", ["visitor", "member"])
async def test_a_wrong_address_opened_as_a_page_is_the_designed_page(
    world: World, statements: Statements, who: str
) -> None:
    client = world["clients"][who]
    for address in (UNKNOWN, SECTION, UNKNOWN + "/", "/cal/month/zz/1", "/404"):
        answer, sent = await statements(lambda a=address: client.get(a, headers=NAV))
        assert answer.status_code == 404, address
        assert _type(answer) == "text/html", address
        assert _error_page_status(answer.text) == "404", address
        assert "Page Not Found" in answer.text
        assert 'href="/"' in answer.text and 'href="/search"' in answer.text
        assert (
            MARK not in answer.text and "/cal/month/zz" not in answer.text
        )  # the address is not named
        # The page carries the reader's chrome: a cache keys it by the session cookie too, so a
        # reader who signs in is never served the visitor's copy.
        assert {"Accept", "HX-Request", "Cookie"} <= _vary(answer)
        if who == "visitor":
            assert 'href="/register"' in answer.text and 'href="/settings"' not in answer.text
            assert sent == 0, address  # a visitor's refusal reads nothing
        else:
            assert 'href="/settings"' in answer.text
            assert sent == 1, address  # the session validation every signed-in request sends


async def test_every_other_request_to_a_wrong_address_keeps_the_plain_words(
    world: World,
) -> None:
    visitor, member = world["clients"]["visitor"], world["clients"]["member"]
    plain = [
        (member, "GET", UNKNOWN, HX),
        (member, "GET", UNKNOWN, HX_HTML),
        (member, "GET", UNKNOWN, FETCH),
        (visitor, "GET", UNKNOWN, CURL),
        (member, "POST", UNKNOWN, NAV),
        (visitor, "GET", f"/api/{MARK}-nothing", API),
        (visitor, "GET", f"/api/{MARK}-nothing", NAV),
        (visitor, "GET", f"/static/css/{MARK}.css", CSS),
        (visitor, "GET", f"/static/{MARK}.png", NAV),
        (member, "GET", "/404", HX),
    ]
    for client, method, address, headers in plain:
        answer = await client.request(method, address, headers=headers)
        assert (answer.status_code, answer.text) == (404, PLAIN_404), (method, address, headers)
        assert _type(answer) == "text/plain", (method, address)
        assert {"Accept", "HX-Request"} <= _vary(answer), (method, address)
    # What did change: the same address, opened as a page.
    page = await visitor.get(UNKNOWN, headers=NAV)
    assert _error_page_status(page.text) == "404"


async def test_a_head_navigation_to_a_wrong_address_gets_the_page(world: World) -> None:
    answer = await world["clients"]["visitor"].head(UNKNOWN, headers=NAV)
    assert answer.status_code == 404
    assert _type(answer) == "text/html"


async def test_no_route_owns_the_404_address(world: World) -> None:
    assert "/404" not in {getattr(route, "path", None) for route in world["app"].router.routes}


async def test_the_per_route_refusals_keep_their_own_page(
    world: World, statements: Statements
) -> None:
    member = world["clients"]["member"]
    for address, banner in (
        (f"/entry-reports/detail?uid={NOPE}", "Report not found"),
        (f"/revised-exercises/detail?uid={NOPE}", "Revision not found"),
    ):
        answer, sent = await statements(lambda a=address: member.get(a, headers=NAV))
        assert answer.status_code == 404
        assert answer.headers.get("x-skuel-refusal") == "rendered"
        assert banner in answer.text
        assert _error_page_status(answer.text) is None  # its own page, not the address page
        assert sent == 2
        fragment = await member.get(address, headers=HX)
        assert (fragment.status_code, fragment.headers.get("x-skuel-refusal")) == (404, "rendered")
    slot = await member.get(f"/tasks/detail/content?uid={NOPE}", headers=HX)
    assert (slot.status_code, slot.headers.get("x-skuel-refusal")) == (404, "rendered")
    assert "Task not found" in slot.text
    # What did change: an address no route owns, in the same reader's hands.
    assert _error_page_status((await member.get(UNKNOWN, headers=NAV)).text) == "404"


# ----------------------------------------------------------------------------- a wrong method


async def test_a_wrong_method_on_a_page_address(world: World) -> None:
    visitor, member, teacher = (world["clients"][w] for w in ("visitor", "member", "teacher"))
    for client in (visitor, member):
        for method in ("GET", "HEAD"):
            answer = await client.request(method, "/login/submit", headers=NAV)
            assert answer.status_code == 405
            assert answer.headers["allow"] == "POST"
            assert _type(answer) == "text/html"
            assert {"Accept", "HX-Request", "Cookie"} <= _vary(answer)
            if method == "GET":
                assert _error_page_status(answer.text) == "405"
    for client, method, address, headers in (
        (member, "GET", "/api/tasks/create", API),
        (member, "GET", "/login/submit", HX),
        (member, "PUT", "/today", NAV),
        (teacher, "POST", "/teaching/forms", NAV),
    ):
        answer = await client.request(method, address, headers=headers)
        assert (answer.status_code, answer.text) == (405, "Method Not Allowed"), (method, address)
        assert _type(answer) == "text/plain"
        assert answer.headers.get("allow"), (method, address)
        assert {"Accept", "HX-Request"} <= _vary(answer), (method, address)


# ----------------------------------------------------------------------------- signed out


PAGES_NEEDING_SIGN_IN = [
    "/today",
    "/tasks",
    f"/revised-exercises/detail?uid={NOPE}",
    "/search?entity_type=revised_exercise",
    "/teaching/forms",
    "/admin",
]


async def test_a_signed_out_page_navigation_is_sent_to_sign_in(
    world: World, statements: Statements
) -> None:
    visitor = world["clients"]["visitor"]
    for address in PAGES_NEEDING_SIGN_IN:
        answer, sent = await statements(lambda a=address: visitor.get(a, headers=NAV))
        assert answer.status_code == 303, address
        assert _next_of(answer) == address
        assert _type(answer) == "text/plain"  # no answer here goes without a type
        assert sent == 0
        assert {"Accept", "HX-Request"} <= _vary(answer)
        for headers in (HX, CURL, API):
            plain = await visitor.get(address, headers=headers)
            assert (plain.status_code, plain.text) == (401, PLAIN_401), (address, headers)
            assert _type(plain) == "text/plain"
    posted = await visitor.post("/tasks/create", data={"title": "x"}, headers=NAV)
    assert (posted.status_code, posted.text) == (401, PLAIN_401)


@pytest.mark.parametrize("who", ["member", "teacher"])
async def test_the_sign_in_returns_its_reader_to_the_page(world: World, who: str) -> None:
    expected = {
        "/tasks": 200,
        f"/revised-exercises/detail?uid={NOPE}": 404,  # the page's own refusal, read signed in
        "/search?entity_type=revised_exercise": 200,
        "/teaching/forms": 200 if who == "teacher" else 403,
    }
    for start, landing in expected.items():
        client = _client(world["app"])
        try:
            sent_to = await client.get(start, headers=NAV)
            login = await client.get(sent_to.headers["location"], headers=NAV)
            assert login.status_code == 200
            assert _hidden_next(login.text) == start
            assert "Sign in to see that page." in login.text
            signed = await _sign_in(client, who, _hidden_next(login.text))
            assert (signed.status_code, signed.headers.get("location")) == (303, start)
            page = await client.get(start, headers=NAV)
            assert page.status_code == landing, (start, page.status_code)
        finally:
            await client.aclose()


async def test_a_failed_sign_in_keeps_the_return_address(world: World) -> None:
    client = _client(world["app"])
    try:
        reset_buckets_for_testing()
        failed = await client.post(
            "/login/submit",
            data={"username": f"{MARK}member", "password": "not-the-pass-1!", "next": "/tasks"},
            headers=NAV,
        )
        assert failed.status_code == 200
        assert _hidden_next(failed.text) == "/tasks"
    finally:
        await client.aclose()


async def test_a_signed_in_reader_on_the_sign_in_page_goes_on(world: World) -> None:
    member = world["clients"]["member"]
    assert (await member.get("/login", params={"next": "/tasks"}, headers=NAV)).headers[
        "location"
    ] == "/tasks"
    assert (await member.get("/login", params={"next": "//evil.example"}, headers=NAV)).headers[
        "location"
    ] == "/today"
    assert (await member.get("/login", headers=NAV)).headers["location"] == "/today"


OUTSIDE = [
    "https://evil.example/x",
    "//evil.example/x",
    "/\\evil.example/x",
    "/\t/evil.example",
    "/\n/evil.example",
    "javascript:alert(1)",
    "http:/evil.example",
    " /tasks",
    "/login?next=/tasks",
    "tasks",
]


@pytest.mark.parametrize("value", OUTSIDE)
async def test_a_return_address_off_this_site_is_refused_at_both_doors(
    world: World, value: str
) -> None:
    client = _client(world["app"])
    try:
        page = await client.get(f"/login?next={quote(value, safe='')}", headers=NAV)
        assert page.status_code == 200
        assert _hidden_next(page.text) is None and "Sign in to see that page." not in page.text
        signed = await _sign_in(client, "member", value)
        assert (signed.status_code, signed.headers.get("location")) == (303, "/today")
    finally:
        await client.aclose()


async def test_the_posted_return_address_is_judged_again(world: World) -> None:
    """The hidden field comes back from the browser: a value changed after the page was drawn
    is judged as it arrives, never trusted for having been drawn."""
    client = _client(world["app"])
    try:
        page = await client.get("/login?next=%2Ftasks", headers=NAV)
        assert _hidden_next(page.text) == "/tasks"
        signed = await _sign_in(client, "member", "//evil.example/x")
        assert signed.headers.get("location") == "/today"
    finally:
        await client.aclose()


# ----------------------------------------------------------------------------- refused by a role gate


async def test_a_reader_a_role_gate_refuses_sees_a_page_that_names_no_role(
    world: World, statements: Statements
) -> None:
    member, teacher = world["clients"]["member"], world["clients"]["teacher"]
    for client, address in ((member, "/teaching/forms"), (member, "/admin"), (teacher, "/admin")):
        answer, sent = await statements(lambda c=client, a=address: c.get(a, headers=NAV))
        assert answer.status_code == 403, address
        assert _type(answer) == "text/html"
        assert _error_page_status(answer.text) == "403"
        assert "role or higher" not in answer.text and "Access denied" not in answer.text
        assert 'href="/search"' not in re.sub(r"<nav.*?</nav>", "", answer.text, flags=re.DOTALL)
        assert sent == 2  # the session validation and the role read, as before
    for client, address, headers, words in (
        (member, "/teaching/forms/list-fragment", HX, "Requires teacher role or higher"),
        (member, "/api/admin/users", API, "Requires admin role or higher"),
        (member, "/teaching/forms", CURL, "Requires teacher role or higher"),
    ):
        plain = await client.get(address, headers=headers)
        assert (plain.status_code, plain.text) == (403, words), address
        assert _type(plain) == "text/plain"
    assert (await teacher.get("/teaching/forms", headers=NAV)).status_code == 200


# ----------------------------------------------------------------------------- the two small ones


async def test_the_journal_download_answers_a_visitor_as_every_page_does(
    world: World,
) -> None:
    visitor = world["clients"]["visitor"]
    address = f"/submit/journals/{NOPE}/download"
    navigation = await visitor.get(address, headers=NAV)
    assert (navigation.status_code, _next_of(navigation)) == (303, address)
    plain = await visitor.get(address, headers=CURL)
    assert (plain.status_code, plain.text) == (401, PLAIN_401)


async def test_the_landing_names_the_app_once(world: World) -> None:
    landing = await world["clients"]["visitor"].get("/", headers=NAV)
    title = re.search(r"<title>(.*?)</title>", landing.text, re.DOTALL)
    assert title is not None
    assert unescape(title.group(1)).strip() == "Personal Knowledge & Productivity - SKUEL"


# ----------------------------------------------------------------------------- the census


def _is_role_gated(route: BaseRoute) -> bool:
    endpoint = getattr(route, "endpoint", None)
    code = getattr(endpoint, "__code__", None)
    closure = getattr(endpoint, "__closure__", None)
    if code is None or closure is None or "f" not in code.co_freevars:
        return False
    handler = dict(zip(code.co_freevars, closure, strict=True))["f"].cell_contents
    while handler is not None:
        if "require_role" in getattr(getattr(handler, "__code__", None), "co_qualname", ""):
            return True
        handler = getattr(handler, "__wrapped__", None)
    return False


def _fill(path: str) -> str:
    def value(found: re.Match[str]) -> str:
        name = found.group(1)
        if name == "year":
            return "2026"
        if name in ("month", "week", "quarter"):
            return "1"
        if "date" in name:
            return "2026-01-05"
        return f"{MARK}-x"

    return re.sub(r"\{([a-zA-Z_]+)(?::[^}]*)?\}", value, path)


async def test_only_what_a_navigation_is_shown_changes(world: World) -> None:
    """Every GET route, opened by a visitor (and every role-gated one by a member), once as a page
    and once by curl: curl keeps the plain status; a navigation is shown a page or the sign-in
    in its place, never a different verdict."""
    from starlette.routing import Mount, Route

    visitor, member = world["clients"]["visitor"], world["clients"]["member"]
    routes = [
        r
        for r in world["app"].router.routes
        if isinstance(r, Route) and not isinstance(r, Mount) and "GET" in (r.methods or set())
    ]
    assert len(routes) > 500  # the census reads the whole table, not a slice of it
    gated = api = 0
    for route in routes:
        address = _fill(route.path)
        plain = await visitor.get(address, headers=CURL)
        page = await visitor.get(address, headers=NAV)
        if address.startswith("/api/"):
            # Not a page address: a navigation there is answered as every other request.
            # (a JSON error carries its own timestamp: status and type, not the text)
            assert (page.status_code, _type(page)) == (plain.status_code, _type(plain)), route.path
            api += 1
        elif plain.status_code == 401:
            assert (plain.text, _type(plain)) == (PLAIN_401, "text/plain"), route.path
            assert (page.status_code, _next_of(page)) == (303, address), route.path
        elif plain.status_code == 404:
            assert page.status_code == 404, route.path
        else:
            assert page.status_code == plain.status_code, (
                route.path,
                plain.status_code,
                page.status_code,
            )
        if _is_role_gated(route):
            gated += 1
            refused = await member.get(address, headers=CURL)
            shown = await member.get(address, headers=NAV)
            if address.startswith("/api/"):
                assert (shown.status_code, _type(shown)) == (refused.status_code, _type(refused)), (
                    route.path
                )
            elif refused.status_code == 403:
                assert refused.text.startswith("Requires ") and _type(refused) == "text/plain", (
                    route.path
                )
                assert (shown.status_code, _error_page_status(shown.text)) == (403, "403"), (
                    route.path
                )
            else:
                assert shown.status_code == refused.status_code, route.path
    assert gated > 50 and api > 200
