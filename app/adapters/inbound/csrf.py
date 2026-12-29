"""
CSRF Protection: Defense-in-Depth Double-Submit Token
=====================================================

The primary CSRF defense is `SameSite=Strict` on the session cookie
(`get_session_middleware_config`, `adapters/inbound/auth/session.py`). This module adds a
second line, so the app stays safe if `SameSite` is ever loosened (cross-subdomain SSO, OAuth
embeds). It is no defense against a script running on this origin: that script can read the
token as the app's own does.

**The token belongs to the session.** While a session is live it is an HMAC of the session's
own token under the app's session secret (`session_csrf_token`), so nothing is stored, the
check reads no graph, and a session that ends anywhere takes its token with it. The session
token cannot be worked out from it. A browser with no live session has a random token instead,
kept in its cookie: the forms a visitor sends are held to that one.

State-changing handlers wrapped with `@csrf_protected` compare the token this request should
carry (`request.state.csrf_token`) with the one it submitted, in constant time, and answer 403
on a mismatch. Safe methods (GET/HEAD/OPTIONS) always pass.

The `csrf_token` cookie hands the token to the page's scripts. Three layers put it into the
request:

1. **Server-render** — `csrf_hidden_input()` (ui/patterns/csrf.py) emits a
   hidden form field seeded from a ContextVar this middleware sets per request
   (core/utils/csrf_token_context.py). Works with JS disabled.
2. **HTMX header** — `static/js/skuel.js` attaches `X-CSRF-Token` to every
   mutating HTMX request via the `htmx:configRequest` hook.
3. **Native form sync** — the same JS file also re-injects/refreshes the
   hidden input from the cookie on the capture-phase `submit` event. Covers
   native `<form method="POST">` when the server-rendered input went stale
   (service-worker-cached HTML, extension-mutated DOM, etc).

Mint exemption
--------------
Static assets, manifest, service worker, and favicon never set the cookie
— the preload scanner and SW install race the HTML response, and a cookieless
subresource minting a replacement would desync a visitor's form/cookie pair.

See: /docs/security/COOKIES_AND_CSRF.md
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from functools import wraps
from typing import TYPE_CHECKING, Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from adapters.inbound.auth.session import get_session_token
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.status_pages import asks_for_a_page, form_not_sent_answer
from core.utils.csrf_token_context import CSRF_FORM_FIELD, csrf_token_var
from core.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.middleware.base import RequestResponseEndpoint
    from starlette.types import ASGIApp

logger = get_logger("skuel.security.csrf")

# ============================================================================
# CONFIGURATION
# ============================================================================

CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
# CSRF_FORM_FIELD lives in core/utils/csrf_token_context.py (the render
# surface UI form builders read) — imported above so verify stays in sync.
CSRF_TOKEN_BYTES = 32
CSRF_COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # match session max_age

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Paths that must NEVER mint a token. Static assets, PWA manifest, service
# worker, and favicon are fetched by the browser in parallel with the HTML
# response — the preload scanner and service worker install can race the
# page's own Set-Cookie. If any of those subresource fetches arrives before
# the browser has stored the token, minting here would overwrite the cookie
# the HTML form was rendered with, causing a form/cookie mismatch on POST.
_MINT_EXEMPT_PREFIXES: tuple[str, ...] = ("/static/",)
_MINT_EXEMPT_PATHS: frozenset[str] = frozenset(
    {"/manifest.json", "/service-worker.js", "/favicon.ico", "/robots.txt"}
)

# Where a visitor's forms post to: they begin a session, or set a password without one. They are
# held to the browser's own token even while a session is live, because a browser withholds both
# cookies from a link on another site: a signed-in reader who follows one is shown the sign-in
# form as a visitor, and what they then send carries the live session.
_VISITOR_FORM_PATHS: frozenset[str] = frozenset(
    {"/login/submit", "/register/submit", "/forgot-password", "/reset-password/submit"}
)


def _is_mint_exempt(path: str) -> bool:
    return path in _MINT_EXEMPT_PATHS or path.startswith(_MINT_EXEMPT_PREFIXES)


def _is_production() -> bool:
    return os.getenv("SKUEL_ENVIRONMENT", "local") == "production"


# ============================================================================
# TOKEN OPERATIONS
# ============================================================================


def mint_token() -> str:
    """Generate a cryptographically random CSRF token, for a browser with no live session."""
    return secrets.token_urlsafe(CSRF_TOKEN_BYTES)


def session_csrf_token(session_token: str, secret_key: str) -> str:
    """The CSRF token of one session: an HMAC of its session token under the app's secret.

    The same session always gives the same token, so requests in flight together cannot
    give the browser different ones.
    """
    return hmac.new(
        secret_key.encode(), f"csrf:{session_token}".encode(), hashlib.sha256
    ).hexdigest()


def get_csrf_token(request: Request) -> str | None:
    """The token this request should carry: the one ``CSRFMiddleware`` set for it. A request
    that passed no middleware (a route test's own app) has its cookie's, or None."""
    token = getattr(getattr(request, "state", None), "csrf_token", None)
    if token:
        return str(token)
    return request.cookies.get(CSRF_COOKIE_NAME)


async def _read_submitted_token(request: Request) -> str | None:
    """Pull the client-side token from the header first, then form field."""
    header_value = request.headers.get(CSRF_HEADER_NAME)
    if header_value:
        return header_value

    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
        except Exception as exc:  # safety-net: malformed body must not crash verify
            logger.warning("Failed to parse form for CSRF field: %s", exc)
            return None
        field_value = form.get(CSRF_FORM_FIELD)
        return str(field_value) if field_value else None

    return None


async def verify_csrf(request: Request) -> tuple[bool, str]:
    """Constant-time compare the submitted token against the one this request should carry.

    Returns ``(ok, reason)``. ``reason`` is a short diagnostic string that
    identifies which check failed — useful for surfacing the specific failure
    in the 403 response and for log correlation.
    """
    submitted = await _read_submitted_token(request)
    if not submitted:
        logger.warning(
            "CSRF verify failed: no %s header or %s field on %s",
            CSRF_HEADER_NAME,
            CSRF_FORM_FIELD,
            request.url.path,
        )
        return False, "no_submitted_token"

    expected = get_csrf_token(request) or ""
    if not hmac.compare_digest(expected.encode(), submitted.encode()):
        logger.warning("CSRF verify failed: token mismatch on %s", request.url.path)
        return False, "token_mismatch"
    return True, "ok"


# ============================================================================
# MIDDLEWARE
# ============================================================================


class CSRFMiddleware(BaseHTTPMiddleware):
    """Give each request its CSRF token, and the browser the cookie that holds it.

    The token is the live session's; with no live session, the browser's cookie's, or a new
    random one. The cookie is set only when the browser does not hold that token already.

    Ordering constraint: it reads the session, and must read it after ``AuthContextMiddleware``
    has cleared one the graph no longer honours, so it runs inside both. The bootstrap appends
    it to ``app.user_middleware`` after them; ``add_middleware()`` would place it outside.
    """

    def __init__(self, app: ASGIApp, secret_key: str) -> None:
        super().__init__(app)
        self._secret_key = secret_key

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        # Static assets and PWA subresources must never mint — see comment on
        # _MINT_EXEMPT_PREFIXES. Pass straight through with no Set-Cookie.
        if _is_mint_exempt(path):
            return await call_next(request)

        incoming = request.cookies.get(CSRF_COOKIE_NAME)
        session_token = get_session_token(request)
        if session_token and path not in _VISITOR_FORM_PATHS:
            token = session_csrf_token(session_token, self._secret_key)
        else:
            token = incoming or mint_token()
        request.state.csrf_token = token
        ctx_token = csrf_token_var.set(token)
        try:
            response = await call_next(request)
        finally:
            csrf_token_var.reset(ctx_token)

        # The handler may have begun a session: its answer gives the browser that session's token.
        begun = get_session_token(request)
        if begun and begun != session_token:
            token = session_csrf_token(begun, self._secret_key)
        if token != incoming:
            response.set_cookie(
                key=CSRF_COOKIE_NAME,
                value=token,
                max_age=CSRF_COOKIE_MAX_AGE,
                httponly=False,
                samesite="strict",
                secure=_is_production(),
                path="/",
            )
        return response


# ============================================================================
# DECORATOR
# ============================================================================


#: What every refusal says to a script's reader. It names no cause: a page of an earlier session
#: and a cookie a link from another site replaced are refused alike. Sending again works, because
#: the refusal's own answer puts the cookie right.
NOT_SENT_MESSAGE = "Not sent. Please try again."


def _forbidden_response(request: Request, reason: str) -> Response:
    """The 403: a page for a form the browser itself sent, else JSON and a toast."""
    if asks_for_a_page(request):
        return form_not_sent_answer()
    return JSONResponse(
        content={
            "error": {
                "category": "forbidden",
                "code": "CSRF_INVALID",
                "message": NOT_SENT_MESSAGE,
                "reason": reason,
            }
        },
        status_code=403,
        headers={"X-Toast-Message": NOT_SENT_MESSAGE, "X-Toast-Type": "error"},
    )


def csrf_protected(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Reject state-changing requests that lack a matching CSRF token.

    GET/HEAD/OPTIONS pass through unchecked; every other method is verified
    unconditionally, in every environment.
    """

    @wraps(func)
    async def wrapper(request: Request, *args: Any, **kwargs: Any) -> Any:
        if request.method in _SAFE_METHODS:
            return await func(request, *args, **kwargs)
        ok, reason = await verify_csrf(request)
        if not ok:
            return _forbidden_response(request, reason)
        return await func(request, *args, **kwargs)

    return wrapper


# ============================================================================
# EXPORTS
# ============================================================================

__all__ = [
    "CSRF_COOKIE_NAME",
    "CSRF_HEADER_NAME",
    "CSRFMiddleware",
    "csrf_protected",
    "get_csrf_token",
    "mint_token",
    "session_csrf_token",
    "verify_csrf",
]
