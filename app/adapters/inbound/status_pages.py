"""
Status pages: what a refused request is answered
================================================

Starlette hands an ``HTTPException`` to the handler registered for its status code. This
module holds four, entered once beside the 400 guard in ``_create_web_app``
(``install_status_pages``):

- **404**: an address no route owns, a missing ``/static`` file, a path parameter FastHTML
  cannot cast, and any handler's own ``HTTPException(404)``. It replaces FastHTML's built-in
  handler, which answers ``404 Not Found`` with no ``Content-Type`` (a browser holding the
  PWA's service worker shows its own "This site can't be reached" screen for that).
- **405**: a method the route does not take. ``Allow`` is kept.
- **401**: ``require_authenticated_user``, which the role gates call first.
- **403**: the role gates.

A page navigation (``is_page_navigation``) is shown a page: the designed Page Not Found page at
404, a page at 405, the sign-in page at 401 (a 303 to ``/login?next=<the address>``, so the
sign-in returns there), and a page at 403. Every other request (an htmx fragment, a script's
``fetch``, an API client, curl, a stylesheet, a posted form) keeps the plain status text, as
``text/plain``. Each answer names the request headers it depends on in ``Vary``.

Only a RAISED ``HTTPException`` reaches these. An answer a handler returns
(``refuse_not_found``'s rendered 404, a bare ``Response("…", 404)``) is sent as it is, and so is
the CSRF check's 403 (``adapters/inbound/csrf.py``), which reads the same rule for who is shown a
page (``asks_for_a_page``) and answers a posted form with ``form_not_sent_answer``. Who may
open what is the guards' to decide, by what they raise; these handlers decide only how a refusal
is shown.

See: /docs/patterns/ERROR_HANDLING.md § Status handlers, /docs/patterns/AUTH_PATTERNS.md
"""

from collections.abc import Mapping
from urllib.parse import quote

from fasthtml.common import to_xml
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from adapters.inbound.auth.return_path import sign_in_address
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from ui.layouts.base_page import HtmlDocument
from ui.system import (
    render_403_page,
    render_404_page,
    render_405_page,
    render_form_not_sent_page,
)

#: What every request that is not a page navigation is answered for an address no route owns.
NOT_FOUND_TEXT = "404 Not Found"

#: The request headers ``asks_for_a_page`` reads: every answer here varies by them.
VARY = "Accept, HX-Request"

#: A redirect has no body; it still names a type, as every answer here does.
_PLAIN_TYPE = {"Content-Type": "text/plain; charset=utf-8"}

_NOT_PAGES_PREFIXES = ("/api/", "/static/")
_NOT_PAGES_PATHS = frozenset({"/api", "/static"})


def asks_for_a_page(request: Request) -> bool:
    """Is the answer to this request shown to a person as a page?

    A request that asks for HTML (``Accept`` names ``text/html``, as a browser's navigation and
    a form it sends do, through the PWA's service worker too), sent by no htmx request, to an
    address outside ``/api`` and ``/static``. ``Sec-Fetch-Dest`` is not read: through the
    service worker it is ``empty``.
    """
    if "hx-request" in request.headers:
        return False
    path = request.url.path
    if path in _NOT_PAGES_PATHS or path.startswith(_NOT_PAGES_PREFIXES):
        return False
    return "text/html" in request.headers.get("accept", "")


def is_page_navigation(request: Request) -> bool:
    """Is this a person's browser opening an address (not a fragment, an API call or an asset)?

    A GET or HEAD that ``asks_for_a_page``: a posted form is no navigation.
    """
    return request.method in ("GET", "HEAD") and asks_for_a_page(request)


def _headers(extra: Mapping[str, str] | None) -> dict[str, str]:
    headers = dict(extra or {})
    headers["Vary"] = VARY
    return headers


def _page(
    document: HtmlDocument, status_code: int, headers: Mapping[str, str] | None = None
) -> Response:
    return HTMLResponse(to_xml(document), status_code=status_code, headers=_headers(headers))


def _plain(text: str, status_code: int, headers: Mapping[str, str] | None = None) -> Response:
    return PlainTextResponse(text, status_code=status_code, headers=_headers(headers))


def _http_exception(exc: Exception) -> HTTPException:
    if not isinstance(exc, HTTPException):
        raise exc  # a status-keyed handler is only handed HTTPExceptions
    return exc


def _this_address(request: Request) -> str:
    """The address the request asked for, path and query, as the browser can ask for it again."""
    path = quote(request.url.path)
    query = request.url.query
    return f"{path}?{query}" if query else path


def not_found_handler(request: Request, exc: Exception) -> Response:
    """404: the designed Page Not Found page for a page navigation, else ``404 Not Found``."""
    refusal = _http_exception(exc)
    if is_page_navigation(request):
        return _page(render_404_page(request), 404, refusal.headers)
    return _plain(NOT_FOUND_TEXT, 404, refusal.headers)


def method_not_allowed_handler(request: Request, exc: Exception) -> Response:
    """405: a page for a page navigation, else the plain status; ``Allow`` kept on both."""
    refusal = _http_exception(exc)
    if is_page_navigation(request):
        return _page(render_405_page(request), 405, refusal.headers)
    return _plain(refusal.detail, 405, refusal.headers)


def unauthenticated_handler(request: Request, exc: Exception) -> Response:
    """401: a page navigation goes to sign in and back; every other request the plain 401."""
    refusal = _http_exception(exc)
    if is_page_navigation(request):
        return RedirectResponse(
            sign_in_address(_this_address(request)), status_code=303, headers=_headers(_PLAIN_TYPE)
        )
    return _plain(refusal.detail, 401, refusal.headers)


def forbidden_handler(request: Request, exc: Exception) -> Response:
    """403: a page that names no role for a page navigation, else the plain 403."""
    refusal = _http_exception(exc)
    if is_page_navigation(request):
        return _page(render_403_page(request), 403, refusal.headers)
    return _plain(refusal.detail, 403, refusal.headers)


def form_not_sent_answer() -> Response:
    """403: what a person is shown for a posted form the CSRF check refused."""
    return _page(render_form_not_sent_page(), 403)


def install_status_pages(app: FastHTMLApp) -> None:
    """Register the 404, 405, 401 and 403 handlers on a FastHTML/Starlette app.

    The 404 handler replaces the one FastHTML registers. The handlers are sync: Starlette runs
    them in its thread pool, which carries the request's context, so a page's chrome reads the
    signed-in reader as every page does.
    """
    app.add_exception_handler(404, not_found_handler)
    app.add_exception_handler(405, method_not_allowed_handler)
    app.add_exception_handler(401, unauthenticated_handler)
    app.add_exception_handler(403, forbidden_handler)


__all__ = [
    "NOT_FOUND_TEXT",
    "VARY",
    "asks_for_a_page",
    "forbidden_handler",
    "form_not_sent_answer",
    "install_status_pages",
    "is_page_navigation",
    "method_not_allowed_handler",
    "not_found_handler",
    "unauthenticated_handler",
]
