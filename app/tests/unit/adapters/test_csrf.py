"""Tests for the CSRF token's operations and the decorator.

The requests here passed no middleware, so the token each should carry is its cookie's
(``get_csrf_token``). What the middleware sets is ``tests/integration/test_csrf_end_to_end.py``'s,
and the bootstrapped app's order of middleware is
``tests/integration/routes/test_csrf_token_of_the_session_app.py``'s.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from starlette.datastructures import State

from adapters.inbound.csrf import (
    _VISITOR_FORM_PATHS,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    csrf_protected,
    mint_token,
    session_csrf_token,
    verify_csrf,
)
from core.utils.csrf_token_context import CSRF_FORM_FIELD, current_csrf_token
from tests.helpers.session_doors import BEGINS, server_doors
from ui.patterns.csrf import csrf_hidden_input


def _make_request(
    *,
    method: str = "POST",
    cookies: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    form_data: dict[str, str] | None = None,
    content_type: str | None = None,
    path: str = "/api/test",
) -> MagicMock:
    """Build a minimal Request-shaped mock for decorator/verify tests."""
    request = MagicMock()
    request.state = State()  # a real one, empty: a mock's attribute would stand in for a token
    request.method = method
    request.cookies = cookies or {}
    hdrs = dict(headers or {})
    if content_type and "content-type" not in {k.lower() for k in hdrs}:
        hdrs["content-type"] = content_type
    # headers.get is case-insensitive in Starlette; our test harness uses dict
    request.headers = _CaseInsensitiveDict(hdrs)
    request.url = MagicMock()
    request.url.path = path

    if form_data is not None:

        async def _form():
            return form_data

        request.form = _form
    else:

        async def _form_empty():
            return {}

        request.form = _form_empty

    return request


class _CaseInsensitiveDict(dict):
    """Minimal case-insensitive header dict for testing."""

    def get(self, key, default=None):  # type: ignore[override]
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


# ============================================================================
# Token minting
# ============================================================================


class TestTokenMinting:
    def test_mint_token_returns_urlsafe_string(self):
        token = mint_token()
        assert isinstance(token, str)
        assert len(token) >= 32

    def test_mint_token_is_random(self):
        assert mint_token() != mint_token()


class TestSessionToken:
    def test_a_session_has_one_token(self):
        assert session_csrf_token("session-a", "secret") == session_csrf_token(
            "session-a", "secret"
        )

    def test_another_session_or_another_secret_has_another(self):
        token = session_csrf_token("session-a", "secret")
        assert session_csrf_token("session-b", "secret") != token
        assert session_csrf_token("session-a", "another") != token

    def test_the_token_does_not_hold_the_session_token(self):
        # The cookie is readable by scripts; the session token is what signs a request in.
        assert "session-a" not in session_csrf_token("session-a", "secret")


# ============================================================================
# verify_csrf
# ============================================================================


class TestVerifyCsrf:
    @pytest.mark.asyncio
    async def test_missing_cookie_fails(self):
        request = _make_request(cookies={}, headers={CSRF_HEADER_NAME: "whatever"})
        assert await verify_csrf(request) == (False, "token_mismatch")

    @pytest.mark.asyncio
    async def test_the_middlewares_token_decides_and_not_the_cookie(self):
        # A cookie another host planted agrees with the field it posts; the session does not.
        planted = _make_request(
            cookies={CSRF_COOKIE_NAME: "planted"}, headers={CSRF_HEADER_NAME: "planted"}
        )
        planted.state.csrf_token = "the-sessions"
        assert await verify_csrf(planted) == (False, "token_mismatch")

        no_cookie = _make_request(cookies={}, headers={CSRF_HEADER_NAME: "the-sessions"})
        no_cookie.state.csrf_token = "the-sessions"
        assert await verify_csrf(no_cookie) == (True, "ok")

    @pytest.mark.asyncio
    async def test_a_token_that_is_not_ascii_is_refused(self):
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: "t"},
            content_type="application/x-www-form-urlencoded",
            form_data={CSRF_FORM_FIELD: "é"},
        )
        assert await verify_csrf(request) == (False, "token_mismatch")

    @pytest.mark.asyncio
    async def test_missing_submitted_token_fails(self):
        request = _make_request(cookies={CSRF_COOKIE_NAME: "t"})
        assert await verify_csrf(request) == (False, "no_submitted_token")

    @pytest.mark.asyncio
    async def test_mismatched_token_fails(self):
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: "cookie-token"},
            headers={CSRF_HEADER_NAME: "different-token"},
        )
        assert await verify_csrf(request) == (False, "token_mismatch")

    @pytest.mark.asyncio
    async def test_matching_header_token_passes(self):
        token = mint_token()
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: token},
            headers={CSRF_HEADER_NAME: token},
        )
        assert await verify_csrf(request) == (True, "ok")

    @pytest.mark.asyncio
    async def test_matching_form_field_passes(self):
        token = mint_token()
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: token},
            content_type="application/x-www-form-urlencoded",
            form_data={CSRF_FORM_FIELD: token},
        )
        assert await verify_csrf(request) == (True, "ok")

    @pytest.mark.asyncio
    async def test_multipart_form_field_passes(self):
        token = mint_token()
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: token},
            content_type="multipart/form-data; boundary=---x",
            form_data={CSRF_FORM_FIELD: token},
        )
        assert await verify_csrf(request) == (True, "ok")

    @pytest.mark.asyncio
    async def test_header_preferred_over_form(self):
        cookie = mint_token()
        request = _make_request(
            cookies={CSRF_COOKIE_NAME: cookie},
            headers={CSRF_HEADER_NAME: cookie},
            content_type="application/x-www-form-urlencoded",
            form_data={CSRF_FORM_FIELD: "wrong"},
        )
        assert await verify_csrf(request) == (True, "ok")


def test_every_door_a_session_begins_at_takes_a_visitors_form():
    """A sign-in form is drawn for a visitor and can be sent under a live session (a signed-in
    reader who followed a link from another site), so its door reads the browser's own token."""
    begins = {door.path for door in server_doors(BEGINS)}
    assert begins and begins <= _VISITOR_FORM_PATHS


# ============================================================================
# @csrf_protected decorator
# ============================================================================


class TestCsrfProtectedDecorator:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
    async def test_safe_methods_pass_through(self, method):
        @csrf_protected
        async def handler(request):
            return "ok"

        request = _make_request(method=method)
        assert await handler(request) == "ok"

    @pytest.mark.asyncio
    async def test_missing_token_returns_403(self):
        @csrf_protected
        async def handler(request):
            return "ok"

        request = _make_request(method="POST")
        response = await handler(request)
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_valid_token_runs_handler(self):
        token = mint_token()

        @csrf_protected
        async def handler(request):
            return "ran"

        request = _make_request(
            method="POST",
            cookies={CSRF_COOKIE_NAME: token},
            headers={CSRF_HEADER_NAME: token},
        )
        assert await handler(request) == "ran"

    @pytest.mark.asyncio
    async def test_decorator_preserves_kwargs(self):
        token = mint_token()

        @csrf_protected
        async def handler(request, *, uid: str):
            return f"ran-{uid}"

        request = _make_request(
            method="POST",
            cookies={CSRF_COOKIE_NAME: token},
            headers={CSRF_HEADER_NAME: token},
        )
        assert await handler(request, uid="abc") == "ran-abc"


class TestRefusal:
    """Who is shown a page is ``asks_for_a_page``'s, held in ``test_status_pages.py``."""

    @staticmethod
    async def _refused(**request):
        @csrf_protected
        async def handler(request):
            return "ok"

        return await handler(_make_request(**request))

    @pytest.mark.asyncio
    async def test_a_form_the_browser_sent_is_answered_with_a_page(self):
        response = await self._refused(path="/lifepath/vision", headers={"accept": "text/html"})
        assert response.status_code == 403
        assert response.media_type == "text/html"
        assert "This form was not sent" in response.body.decode()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("path", "headers"),
        [
            ("/lifepath/vision", {"hx-request": "true", "accept": "*/*"}),
            ("/lifepath/vision", {"accept": "*/*"}),
            ("/api/user/pins", {"accept": "text/html"}),
        ],
        ids=["htmx", "fetch", "api"],
    )
    async def test_everything_else_is_answered_with_json_and_a_toast(self, path, headers):
        response = await self._refused(path=path, headers=headers)
        assert response.status_code == 403
        assert json.loads(response.body)["error"] == {
            "category": "forbidden",
            "code": "CSRF_INVALID",
            "message": "Not sent. Please try again.",
            "reason": "no_submitted_token",
        }
        assert response.headers["x-toast-message"] == "Not sent. Please try again."
        assert response.headers["x-toast-type"] == "error"


# ============================================================================
# Enforcement is unconditional
# ============================================================================


class TestEnforcementIsUnconditional:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("environment", ["local", "staging", "production"])
    async def test_no_environment_bypasses_verification(self, monkeypatch, environment):
        # Regression guard: the SKUEL_CSRF_ENFORCE revert lever is deleted —
        # no environment may reintroduce an unverified path for unsafe methods.
        monkeypatch.setenv("SKUEL_ENVIRONMENT", environment)

        @csrf_protected
        async def handler(request):
            return "ok"

        request = _make_request(method="POST")
        response = await handler(request)
        assert response.status_code == 403


# ============================================================================
# csrf_hidden_input helper
# ============================================================================


class TestCsrfHiddenInput:
    def test_renders_empty_when_no_contextvar(self):
        # No middleware in play — contextvar defaults to None.
        component = csrf_hidden_input()
        rendered = str(component)
        assert 'name="csrf_token"' in rendered
        assert 'type="hidden"' in rendered
        assert 'value=""' in rendered

    def test_uses_contextvar_token(self):
        from core.utils.csrf_token_context import csrf_token_var

        token = mint_token()
        reset = csrf_token_var.set(token)
        try:
            assert current_csrf_token() == token
            rendered = str(csrf_hidden_input())
            assert f'value="{token}"' in rendered
        finally:
            csrf_token_var.reset(reset)
