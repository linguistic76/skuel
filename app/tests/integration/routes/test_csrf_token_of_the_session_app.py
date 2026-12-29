"""The CSRF token of the bootstrapped app belongs to the session, not to the browser.

A signed-in request is held to the token of its own session, so a form drawn under an earlier
session, or a token another host planted in the cookie, is refused. The forms a visitor sends
(sign-in, registration, the two password forms) are held to the token of the browser's cookie.

Over ``skuel_app`` itself, because the rule rests on the order ``bootstrap_skuel()`` gives the
middleware: the token is read from the session, so ``CSRFMiddleware`` runs inside the session
middleware and after the graph has said the session is live. Each reader goes through the real
doors, as a browser with scripting off does: the token travels only in the form's hidden field.

See: /docs/security/COOKIES_AND_CSRF.md
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from neo4j import AsyncDriver

from adapters.inbound import auth_ui
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from adapters.inbound.rate_limit import reset_buckets_for_testing
from core.utils.csrf_token_context import CSRF_FORM_FIELD
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzcsrfsession"
PASSWORD = "Csrf-session-pass-123!"
BROWSER = {"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
VISION = "/lifepath/vision"
PLANTED = "planted-by-another-host-0000000000000000000"
#: The random token a browser holds that has not signed in yet, or was signed in before the
#: token followed the session.
VISITORS = "a-visitors-token-0000000000000000000000000"


# boundary: Cypher parameters and record values are whatever the query names
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


@dataclass
class World:
    """The bootstrapped app and its three accounts' uids."""

    app: FastHTMLApp
    uids: dict[str, str]

    def browser(self) -> httpx.AsyncClient:
        """A browser that has never been here: no cookie, and no script to add a header."""
        reset_buckets_for_testing()
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers=BROWSER,
            timeout=60,
            follow_redirects=False,
        )

    async def vision_of(self, who: str) -> str | None:
        rows = await _run(
            self.app.state.services.neo4j_driver,
            "MATCH (u:User {uid: $uid}) RETURN u.vision_statement AS vision",
            uid=self.uids[who],
        )
        return rows[0]["vision"]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[World]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    assert driver is not None

    async def wipe() -> None:
        rows = await _run(
            driver, "MATCH (u:User) WHERE u.title STARTS WITH $m RETURN u.uid AS uid", m=MARK
        )
        await _run(
            driver,
            "MATCH (n) WHERE n.uid IN $u OR n.user_uid IN $u DETACH DELETE n",
            u=[row["uid"] for row in rows],
        )
        await _run(
            driver, "MATCH (e:AuthEvent) WHERE e.email STARTS WITH $m DETACH DELETE e", m=MARK
        )

    await wipe()
    uids: dict[str, str] = {}
    for who in ("first", "second", "admin"):
        made = await services.graph_auth.sign_up(
            email=f"{MARK}{who}@example.com", password=PASSWORD, username=f"{MARK}{who}"
        )
        assert made.is_ok, made
        uids[who] = made.value["user_uid"]
    await _run(driver, "MATCH (u:User {uid: $uid}) SET u.role = 'admin'", uid=uids["admin"])
    try:
        yield World(app=skuel_app, uids=uids)
    finally:
        await wipe()
        # The admin above all: a later test's learners would join the default group of one left here.
        left = await _run(
            driver, "MATCH (u:User) WHERE u.uid IN $u RETURN u.uid AS uid", u=list(uids.values())
        )
        assert left == []


@pytest.fixture(autouse=True)
def _this_machines_settings_left_out(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Registration is open and no mail leaves, whatever the machine is set to: the sign-up
    door reads an invite code from its credential store, and the forgotten-password door sends
    through the mail provider where one is switched on."""

    def _no_credential(key: str, fallback_to_env: bool = True) -> None:
        return None

    monkeypatch.setattr(auth_ui, "get_credential", _no_credential)
    monkeypatch.setattr(world.app.state.services.graph_auth, "email_service", None)


def _field(html: str, action: str) -> str:
    """The hidden token of the form that posts to ``action``, as the server drew it."""
    form = re.search(rf'<form[^>]*action="{re.escape(action)}"[^>]*>.*?</form>', html, re.DOTALL)
    assert form, f"no form posts to {action}"
    field = re.search(rf'<input[^>]*name="{CSRF_FORM_FIELD}"[^>]*>', form[0])
    assert field, f"the form that posts to {action} has no hidden token"
    value = re.search(r'value="([^"]*)"', field[0])
    assert value
    return value[1]


async def _sign_in(browser: httpx.AsyncClient, who: str, page: str = "/login") -> httpx.Response:
    drawn = await browser.get(page)
    signed = await browser.post(
        "/login/submit",
        data={
            CSRF_FORM_FIELD: _field(drawn.text, "/login/submit"),
            "username": f"{MARK}{who}",
            "password": PASSWORD,
        },
    )
    assert (signed.status_code, signed.headers.get("location")) == (303, "/today"), signed.text[
        :200
    ]
    return signed


async def _drawn_vision_token(browser: httpx.AsyncClient) -> str:
    return _field((await browser.get(VISION)).text, VISION)


async def _send_vision(browser: httpx.AsyncClient, token: str, words: str) -> httpx.Response:
    return await browser.post(VISION, data={CSRF_FORM_FIELD: token, "vision_statement": words})


async def test_a_form_of_the_session_is_accepted(world: World) -> None:
    """The control: the vision form, sent as it was drawn, is saved."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        words = "I want to be a patient teacher of small and careful things"
        sent = await _send_vision(browser, await _drawn_vision_token(browser), words)
        assert sent.status_code == 303, sent.text[:200]
        assert await world.vision_of("first") == words


@pytest.mark.parametrize("next_account", ["second", "first"])
async def test_a_form_of_an_earlier_session_is_refused_under_the_next(
    world: World, next_account: str
) -> None:
    """The same browser: the first account's form, sent after a sign-out and another sign-in.
    It is refused whoever signed in, the same account included: the token is one session's."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        kept = await _drawn_vision_token(browser)
        await browser.get("/logout")
        await _sign_in(browser, next_account)
        before = await world.vision_of(next_account)
        sent = await _send_vision(browser, kept, "words the first session typed and never sent")
        assert sent.status_code == 403
        assert await world.vision_of(next_account) == before


async def test_a_planted_cookie_with_a_matching_field_is_refused(world: World) -> None:
    """A page on another host of the same domain can write a cookie for the domain and post a
    field equal to it. The two agree with each other and not with the session."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        before = await world.vision_of("first")
        browser.cookies.delete(CSRF_COOKIE_NAME)
        browser.cookies.set(CSRF_COOKIE_NAME, PLANTED)
        assert (await _send_vision(browser, PLANTED, "words another host wrote")).status_code == 403
        header = await browser.post(
            "/api/user/pins",
            json={"entity_uid": "ku.zz.none"},
            headers={CSRF_HEADER_NAME: PLANTED, "accept": "*/*"},
        )
        assert header.status_code == 403
        assert await world.vision_of("first") == before


async def test_the_token_of_a_session_the_graph_ended_opens_nothing(world: World) -> None:
    """A session can end where no door of this browser is passed (a role change, a reset).
    Its token goes with it: 401 while no session is live, 403 under the next one."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        kept = await _drawn_vision_token(browser)
        await _run(
            world.app.state.services.neo4j_driver,
            "MATCH (:User {uid: $uid})-[:HAS_SESSION]->(s:Session) SET s.is_valid = false",
            uid=world.uids["first"],
        )
        ended = await _send_vision(browser, kept, "words sent after the session ended")
        assert ended.status_code == 401
        await _sign_in(browser, "first")
        assert (await _send_vision(browser, kept, "words of the ended one")).status_code == 403


async def test_the_request_that_finds_the_session_ended_is_a_visitors(world: World) -> None:
    """The browser still sends the ended session's cookie; the graph's word comes first, so the
    page drawn holds the browser's own token and not one worked out from the ended session."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        await _run(
            world.app.state.services.neo4j_driver,
            "MATCH (:User {uid: $uid})-[:HAS_SESSION]->(s:Session) SET s.is_valid = false",
            uid=world.uids["first"],
        )
        browser.cookies.delete(CSRF_COOKIE_NAME)
        browser.cookies.set(CSRF_COOKIE_NAME, VISITORS)
        assert _field((await browser.get("/login")).text, "/login/submit") == VISITORS


async def test_the_answer_to_a_sign_in_carries_the_new_sessions_token(world: World) -> None:
    """One response sets both cookies, so no page is drawn between them: the token the next page
    draws is the one the browser already holds, and it is not the visitor's."""
    async with world.browser() as browser:
        await browser.get("/login")
        visitors = browser.cookies[CSRF_COOKIE_NAME]
        signed = await _sign_in(browser, "first")
        given = signed.cookies[CSRF_COOKIE_NAME]
        assert given != visitors
        page = await browser.get(VISION)
        assert CSRF_COOKIE_NAME not in page.cookies
        assert _field(page.text, VISION) == given


async def test_a_signed_in_page_puts_the_cookie_right(world: World) -> None:
    """A browser signed in with another token in its cookie (one signed in before the token
    followed the session, or one a link from another site gave a visitor's) is put right by any
    page, and by the refusal itself."""
    async with world.browser() as browser:
        signed = await _sign_in(browser, "first")
        own = signed.cookies[CSRF_COOKIE_NAME]
        for method, address in (("GET", VISION), ("POST", "/api/user/pins")):
            browser.cookies.delete(CSRF_COOKIE_NAME)
            browser.cookies.set(CSRF_COOKIE_NAME, VISITORS)
            answer = await browser.request(method, address, headers={CSRF_HEADER_NAME: VISITORS})
            assert answer.status_code == (200 if method == "GET" else 403)
            assert answer.cookies[CSRF_COOKIE_NAME] == own


async def test_a_right_field_passes_with_no_cookie(world: World) -> None:
    """The session says which token is right, so a form drawn for it needs no cookie beside it."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        token = await _drawn_vision_token(browser)
        browser.cookies.delete(CSRF_COOKIE_NAME)
        words = "I want to finish what I begin and rest when it is done"
        assert (await _send_vision(browser, token, words)).status_code == 303
        assert await world.vision_of("first") == words


# ----------------------------------------------------------------------------- the visitor's forms


@pytest.mark.parametrize("page", ["/login", "/"])
async def test_a_visitor_signs_in_with_the_hidden_field_alone(world: World, page: str) -> None:
    async with world.browser() as browser:
        await _sign_in(browser, "first", page)


async def test_a_visitor_registers_with_the_hidden_field_alone(world: World) -> None:
    async with world.browser() as browser:
        token = _field((await browser.get("/register")).text, "/register/submit")
        name = f"{MARK}third"
        sent = await browser.post(
            "/register/submit",
            data={
                CSRF_FORM_FIELD: token,
                "username": name,
                "email": f"{name}@example.com",
                "display_name": "Third",
                "password": PASSWORD,
                "confirm_password": PASSWORD,
                "accept_terms": "1",
            },
        )
        assert (sent.status_code, sent.headers.get("location")) == (303, "/today"), sent.text[:300]
        assert await _drawn_vision_token(browser) == browser.cookies[CSRF_COOKIE_NAME]


async def test_a_visitor_resets_a_password_with_the_hidden_field_alone(world: World) -> None:
    async with world.browser() as browser:
        token = _field((await browser.get("/forgot-password")).text, "/forgot-password")
        asked = await browser.post(
            "/forgot-password",
            data={CSRF_FORM_FIELD: token, "email": f"{MARK}second@example.com"},
        )
        assert asked.status_code == 200
        reset = await world.app.state.services.graph_auth.admin_generate_reset_token(
            world.uids["second"], world.uids["admin"]
        )
        assert reset.is_ok, reset
        drawn = await browser.get("/reset-password", params={"token": reset.value})
        done = await browser.post(
            "/reset-password/submit",
            data={
                CSRF_FORM_FIELD: _field(drawn.text, "/reset-password/submit"),
                "token": reset.value,
                "password": PASSWORD,
                "confirm_password": PASSWORD,
            },
        )
        assert done.status_code == 200
        await _sign_in(browser, "second")


async def test_a_sign_in_form_reached_by_an_outside_link_is_accepted(world: World) -> None:
    """A browser withholds both cookies from a link on another site, so a signed-in reader is
    shown the sign-in page with a visitor's token, which the answer puts in the cookie. What
    they then send carries the live session again. That form is a visitor's and is accepted."""
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        async with world.browser() as as_the_link_arrives:
            drawn = await as_the_link_arrives.get("/login")
            token = _field(drawn.text, "/login/submit")
            assert drawn.cookies[CSRF_COOKIE_NAME] == token
        browser.cookies.delete(CSRF_COOKIE_NAME)
        browser.cookies.set(CSRF_COOKIE_NAME, token)
        wrong = await browser.post(
            "/login/submit",
            data={CSRF_FORM_FIELD: token, "username": f"{MARK}first", "password": "not-it-1!"},
        )
        assert wrong.status_code == 200
        assert _field(wrong.text, "/login/submit") == browser.cookies[CSRF_COOKIE_NAME]
        signed = await browser.post(
            "/login/submit",
            data={CSRF_FORM_FIELD: token, "username": f"{MARK}first", "password": PASSWORD},
        )
        assert signed.status_code == 303, signed.text[:200]


async def test_a_visitors_form_with_another_browsers_token_is_refused(world: World) -> None:
    async with world.browser() as browser:
        await browser.get("/login")
        sent = await browser.post(
            "/login/submit",
            data={CSRF_FORM_FIELD: VISITORS, "username": f"{MARK}first", "password": PASSWORD},
        )
        assert sent.status_code == 403
        assert "skuel_session" not in browser.cookies


# ----------------------------------------------------------------------------- what a refusal shows


async def test_a_refused_form_is_answered_with_a_page_that_names_no_one(world: World) -> None:
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        sent = await _send_vision(browser, VISITORS, "words of a form that is refused")
        assert sent.status_code == 403
        assert sent.headers["content-type"].startswith("text/html")
        assert "This form was not sent" in sent.text and "Nothing was saved" in sent.text
        assert MARK not in sent.text and "words of a form" not in sent.text
        assert "/logout" in (await browser.get(VISION)).text  # a signed-in page's navigation
        assert "/logout" not in sent.text


@pytest.mark.parametrize(
    "headers", [{"hx-request": "true", "accept": "*/*"}, {"accept": "*/*"}], ids=["htmx", "fetch"]
)
async def test_a_refused_script_is_answered_with_json_and_a_toast(
    world: World, headers: dict[str, str]
) -> None:
    async with world.browser() as browser:
        await _sign_in(browser, "first")
        sent = await browser.post(VISION, headers={**headers, CSRF_HEADER_NAME: VISITORS})
        assert sent.status_code == 403
        assert sent.json()["error"]["code"] == "CSRF_INVALID"
        assert sent.json()["error"]["message"] == "Not sent. Please try again."
        assert sent.headers["x-toast-message"] == "Not sent. Please try again."
