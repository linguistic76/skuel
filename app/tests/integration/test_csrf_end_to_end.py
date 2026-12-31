"""End-to-end CSRF tests.

Spins up a minimal Starlette app with the session middleware, ``CSRFMiddleware`` inside it as in
the bootstrapped app, and routes that are safe (GET), ``@csrf_protected`` (POST), or begin and
end a session. Exercises the full double-submit cookie flow over ``TestClient``, for a visitor
and for a session. Avoids the SKUEL bootstrap so these tests run without Neo4j/LLM dependencies.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fasthtml.common import to_xml
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import HTMLResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from adapters.inbound.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    CSRFMiddleware,
    csrf_protected,
    session_csrf_token,
)
from ui.patterns.csrf import csrf_hidden_input

if TYPE_CHECKING:
    from starlette.requests import Request

SECRET = "a-test-secret"


def _build_app() -> Starlette:
    def read(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    def form(request: Request) -> HTMLResponse:
        return HTMLResponse(to_xml(csrf_hidden_input()))

    @csrf_protected
    async def write(request: Request) -> PlainTextResponse:
        return PlainTextResponse("written")

    def begin(request: Request) -> PlainTextResponse:
        """Stands in for a sign-in: a session begins, with the token the query names."""
        request.session["session_token"] = request.query_params["session"]
        return PlainTextResponse("begun")

    def end(request: Request) -> PlainTextResponse:
        request.session.clear()
        return PlainTextResponse("ended")

    def static_asset(request: Request) -> PlainTextResponse:
        return PlainTextResponse("body {}")

    def manifest(request: Request) -> PlainTextResponse:
        return PlainTextResponse("{}")

    return Starlette(
        routes=[
            Route("/read", read, methods=["GET"]),
            Route("/form", form, methods=["GET"]),
            Route("/write", write, methods=["POST"]),
            Route("/login/submit", write, methods=["POST"]),
            Route("/register/submit", write, methods=["POST"]),
            Route("/forgot-password", write, methods=["POST"]),
            Route("/reset-password/submit", write, methods=["POST"]),
            Route("/begin", begin, methods=["GET"]),
            Route("/end", end, methods=["GET"]),
            Route("/static/css/main.css", static_asset, methods=["GET"]),
            Route("/manifest.json", manifest, methods=["GET"]),
        ],
        middleware=[
            Middleware(SessionMiddleware, secret_key=SECRET),
            Middleware(CSRFMiddleware, secret_key=SECRET),
        ],
    )


@pytest.fixture
def client() -> TestClient:
    return TestClient(_build_app())


class TestMiddlewareIssuance:
    def test_first_get_sets_cookie(self, client: TestClient):
        response = client.get("/read")
        assert response.status_code == 200
        assert CSRF_COOKIE_NAME in response.cookies
        assert len(response.cookies[CSRF_COOKIE_NAME]) >= 32

    def test_cookie_is_stable_across_requests(self, client: TestClient):
        r1 = client.get("/read")
        token = r1.cookies[CSRF_COOKIE_NAME]
        r2 = client.get("/read")
        # TestClient carries cookies forward — middleware must not re-mint.
        assert r2.cookies.get(CSRF_COOKIE_NAME) in (None, token)
        # Ensure subsequent verifications can succeed with this token.
        assert token


class TestProtectedWrites:
    def test_post_without_token_is_forbidden(self, client: TestClient):
        # Fresh client has no cookie yet; jump straight to POST.
        response = client.post("/write")
        assert response.status_code == 403

    def test_post_with_cookie_but_no_header_is_forbidden(self, client: TestClient):
        client.get("/read")  # mint cookie
        response = client.post("/write")
        assert response.status_code == 403

    def test_post_with_matching_header_succeeds(self, client: TestClient):
        client.get("/read")  # mint cookie
        token = client.cookies[CSRF_COOKIE_NAME]
        response = client.post("/write", headers={CSRF_HEADER_NAME: token})
        assert response.status_code == 200
        assert response.text == "written"

    def test_post_with_matching_form_field_succeeds(self, client: TestClient):
        client.get("/read")
        token = client.cookies[CSRF_COOKIE_NAME]
        response = client.post("/write", data={"csrf_token": token})
        assert response.status_code == 200
        assert response.text == "written"

    def test_post_with_mismatched_header_is_forbidden(self, client: TestClient):
        client.get("/read")
        response = client.post("/write", headers={CSRF_HEADER_NAME: "nope"})
        assert response.status_code == 403


class TestSessionToken:
    """A signed-in request is held to its session's token, whatever the cookie says."""

    def test_the_answer_that_begins_a_session_carries_its_token(self, client: TestClient):
        client.get("/read")
        begun = client.get("/begin?session=one")
        assert begun.cookies[CSRF_COOKIE_NAME] == session_csrf_token("one", SECRET)
        assert CSRF_COOKIE_NAME not in client.get("/read").cookies

    def test_an_earlier_sessions_token_is_refused(self, client: TestClient):
        client.get("/begin?session=one")
        earlier = client.cookies[CSRF_COOKIE_NAME]
        assert client.post("/write", headers={CSRF_HEADER_NAME: earlier}).status_code == 200
        client.get("/end")
        client.get("/begin?session=two")
        assert client.post("/write", data={"csrf_token": earlier}).status_code == 403

    def test_a_cookie_that_is_not_the_sessions_is_refused_and_put_right(self, client: TestClient):
        client.get("/begin?session=one")
        client.cookies.delete(CSRF_COOKIE_NAME)
        client.cookies.set(CSRF_COOKIE_NAME, "planted")
        refused = client.post("/write", headers={CSRF_HEADER_NAME: "planted"})
        assert refused.status_code == 403
        assert refused.cookies[CSRF_COOKIE_NAME] == session_csrf_token("one", SECRET)

    def test_the_sessions_token_passes_with_no_cookie(self, client: TestClient):
        client.get("/begin?session=one")
        token = client.cookies[CSRF_COOKIE_NAME]
        client.cookies.delete(CSRF_COOKIE_NAME)
        assert client.post("/write", data={"csrf_token": token}).status_code == 200

    def test_a_browser_keeps_its_token_when_the_session_ends(self, client: TestClient):
        # It is a visitor's from here on, and the forms already open hold the same one.
        client.get("/begin?session=one")
        token = client.cookies[CSRF_COOKIE_NAME]
        assert CSRF_COOKIE_NAME not in client.get("/end").cookies
        assert client.post("/write", headers={CSRF_HEADER_NAME: token}).status_code == 200

    def test_a_forms_hidden_field_holds_the_sessions_token_whatever_the_cookie_says(
        self, client: TestClient
    ):
        client.get("/begin?session=one")
        client.cookies.delete(CSRF_COOKIE_NAME)
        client.cookies.set(CSRF_COOKIE_NAME, "planted")
        page = client.get("/form")
        assert page.status_code == 200
        assert f'value="{session_csrf_token("one", SECRET)}"' in page.text
        assert "planted" not in page.text

    def test_signing_in_over_a_live_session_answers_with_the_new_sessions_token(
        self, client: TestClient
    ):
        client.get("/begin?session=one")
        second = client.get("/begin?session=two")
        assert second.cookies[CSRF_COOKIE_NAME] == session_csrf_token("two", SECRET)

    @pytest.mark.parametrize(
        "path",
        ["/login/submit", "/register/submit", "/forgot-password", "/reset-password/submit"],
    )
    def test_a_visitors_form_is_held_to_the_cookie_while_a_session_is_live(
        self, client: TestClient, path: str
    ):
        client.get("/begin?session=one")
        client.cookies.delete(CSRF_COOKIE_NAME)
        client.cookies.set(CSRF_COOKIE_NAME, "a-visitors")
        sent = client.post(path, data={"csrf_token": "a-visitors"})
        assert sent.status_code == 200
        assert CSRF_COOKIE_NAME not in sent.cookies
        assert client.post(path, data={"csrf_token": "another"}).status_code == 403


class TestMintExemption:
    """Static assets and PWA subresources must not mint a new token — see
    the comment on `_MINT_EXEMPT_PREFIXES` in `adapters/inbound/csrf.py`."""

    def test_cookieless_static_fetch_does_not_set_cookie(self, client: TestClient):
        response = client.get("/static/css/main.css")
        assert response.status_code == 200
        assert CSRF_COOKIE_NAME not in response.cookies

    def test_cookieless_manifest_fetch_does_not_set_cookie(self, client: TestClient):
        response = client.get("/manifest.json")
        assert response.status_code == 200
        assert CSRF_COOKIE_NAME not in response.cookies

    def test_static_fetch_does_not_overwrite_existing_cookie(self, client: TestClient):
        client.get("/read")
        token = client.cookies[CSRF_COOKIE_NAME]
        # Simulate a cookieless parallel subresource fetch (preload scanner,
        # service worker install). Must not mint a replacement cookie.
        bare = TestClient(_build_app())
        bare.get("/static/css/main.css")
        assert CSRF_COOKIE_NAME not in bare.cookies
        # Original client's cookie survives and the form-POST flow still works.
        response = client.post("/write", headers={CSRF_HEADER_NAME: token})
        assert response.status_code == 200
