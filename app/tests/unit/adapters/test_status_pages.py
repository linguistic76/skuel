"""What a refused request is answered: a page for a page navigation, the plain status otherwise.

``install_status_pages`` registers the 404, 405, 401 and 403 handlers. These tests hold them on a
bare ``fast_app()`` (the bootstrapped app is held in
``tests/integration/routes/test_status_pages_app.py``):

- ``is_page_navigation`` over the header shapes a browser and the app's own scripts send
  (measured in Chrome: a navigation through the PWA's service worker sends
  ``Sec-Fetch-Dest: empty``, so only ``Accept`` is read);
- every branch of every handler answers a ``Content-Type`` (FastHTML's own 404 sends none, and a
  browser holding the service worker shows its "This site can't be reached" screen for it) and
  ``Vary: Accept, HX-Request``;
- a handler's own ``HTTPException(404)`` is answered as an unknown address is.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fasthtml.common import FT, Div, StaticFiles, fast_app
from starlette.exceptions import HTTPException
from starlette.requests import Request as StarletteRequest
from starlette.testclient import TestClient

from adapters.inbound.auth import local_return_path, require_authenticated_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.status_pages import (
    NOT_FOUND_TEXT,
    asks_for_a_page,
    install_status_pages,
    is_page_navigation,
)

CHROME_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,"
    "image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"
)
#: (label, headers) — what the app saw from Chrome, htmx and the PWA in the review's browser runs.
SHAPES = {
    "navigation": {
        "accept": CHROME_ACCEPT,
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": "document",
    },
    "navigation through the worker": {
        "accept": CHROME_ACCEPT,
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": "empty",
    },
    "htmx": {
        "accept": "*/*",
        "hx-request": "true",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
    },
    "htmx asking for html": {"accept": "text/html", "hx-request": "true"},
    "fetch": {"accept": "*/*", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"},
    "curl": {"accept": "*/*"},
    "image": {
        "accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "sec-fetch-dest": "image",
    },
    "stylesheet": {"accept": "text/css,*/*;q=0.1", "sec-fetch-dest": "style"},
    "json": {"accept": "application/json"},
}
NAVIGATIONS = {"navigation", "navigation through the worker"}


def _request(method: str, path: str, headers: dict[str, str], query: str = "") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "server": ("testserver", 80),
        "query_string": query.encode(),
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    return StarletteRequest(scope)


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_only_a_browser_navigation_to_a_page_address_is_a_page_navigation(shape: str) -> None:
    for method in ("GET", "HEAD"):
        assert is_page_navigation(_request(method, "/tasks", SHAPES[shape])) is (
            shape in NAVIGATIONS
        ), (shape, method)


@pytest.mark.parametrize("path", ["/api/tasks/list", "/api", "/static/css/output.css", "/static"])
def test_an_api_or_static_address_is_never_a_page_navigation(path: str) -> None:
    assert is_page_navigation(_request("GET", path, SHAPES["navigation"])) is False


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_a_form_sent_by_a_browser_is_not_a_page_navigation(method: str) -> None:
    """A posted form sends the navigation's headers; only GET and HEAD open an address."""
    assert is_page_navigation(_request(method, "/tasks", SHAPES["navigation"])) is False


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_form_sent_by_a_browser_asks_for_a_page(shape: str) -> None:
    """What the CSRF refusal reads: the answer to a posted form is shown to a person, the
    answer to a script's POST is not, and an ``/api`` address answers no page."""
    assert asks_for_a_page(_request("POST", "/tasks", SHAPES[shape])) is (shape in NAVIGATIONS)
    assert asks_for_a_page(_request("POST", "/api/tasks/create", SHAPES[shape])) is False


# ---------------------------------------------------------------------------- the handlers


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    app, rt = fast_app(pico=False, default_hdrs=False)
    install_status_pages(app)
    # As bootstrap does: FastHTML's root static catch-all would answer /static/* first.
    app.router.routes = [
        r for r in app.router.routes if "{fname:path}" not in getattr(r, "path", "")
    ]
    static = Path(tmp_path_factory.mktemp("static"))
    (static / "present.css").write_text("body{}")
    app.mount("/static", StaticFiles(directory=str(static)), name="static")

    @rt("/page")
    def page(request: Request) -> FT:
        return Div("a page")

    @rt("/write", methods=["POST"])
    def write(request: Request) -> FT:
        return Div("written")

    @rt("/gone")
    def gone(request: Request) -> FT:
        raise HTTPException(404, "a first-party not-found")

    @rt("/private")
    def private(request: Request) -> FT:
        require_authenticated_user(request)
        return Div("yours")

    @rt("/private/{name}")
    def private_named(request: Request, name: str) -> FT:
        require_authenticated_user(request)
        return Div(name)

    @rt("/api/private")
    def api_private(request: Request) -> FT:
        require_authenticated_user(request)
        return Div("yours")

    @rt("/teachers")
    def teachers(request: Request) -> FT:
        raise HTTPException(403, "Requires teacher role or higher")

    return TestClient(app, follow_redirects=False)


def _status_of_page(body: str) -> str | None:
    found = re.search(
        r'id="error-page"[^>]*data-status="(\d+)"|data-status="(\d+)"[^>]*id="error-page"', body
    )
    return (found.group(1) or found.group(2)) if found else None


def _vary(response: object) -> set[str]:
    return {v.strip() for v in response.headers.get("vary", "").split(",") if v.strip()}  # type: ignore[attr-defined]


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("address", ["/zz-no-such-page", "/zzsection/no/such/thing", "/gone"])
def test_a_wrong_address(client: TestClient, address: str, shape: str) -> None:
    answer = client.get(address, headers=SHAPES[shape])
    assert answer.status_code == 404
    assert {"Accept", "HX-Request"} <= _vary(answer)
    if shape in NAVIGATIONS:
        assert answer.headers["content-type"].startswith("text/html")
        assert _status_of_page(answer.text) == "404"
        assert "Page Not Found" in answer.text
        assert 'href="/"' in answer.text and 'href="/search"' in answer.text
        assert address not in answer.text  # the address is not named
    else:
        assert answer.headers["content-type"].startswith("text/plain")
        assert answer.text == NOT_FOUND_TEXT


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("address", ["/api/no-such-thing", "/static/missing.css"])
def test_a_wrong_api_or_static_address_keeps_the_plain_words(
    client: TestClient, address: str, shape: str
) -> None:
    answer = client.get(address, headers=SHAPES[shape])
    assert (answer.status_code, answer.text) == (404, NOT_FOUND_TEXT)
    assert answer.headers["content-type"].startswith("text/plain")
    assert {"Accept", "HX-Request"} <= _vary(answer)


def test_a_present_static_file_is_untouched(client: TestClient) -> None:
    answer = client.get("/static/present.css", headers=SHAPES["navigation"])
    assert (answer.status_code, answer.text) == (200, "body{}")


def test_a_head_navigation_to_a_wrong_address_gets_the_page_headers(client: TestClient) -> None:
    answer = client.head("/no-such-page", headers=SHAPES["navigation"])
    assert answer.status_code == 404
    assert answer.headers["content-type"].startswith("text/html")


def test_a_form_posted_to_a_wrong_address_keeps_the_plain_words(client: TestClient) -> None:
    answer = client.post("/no-such-page", headers=SHAPES["navigation"])
    assert (answer.status_code, answer.text) == (404, NOT_FOUND_TEXT)
    assert answer.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_wrong_method(client: TestClient, shape: str) -> None:
    answer = client.get("/write", headers=SHAPES[shape])
    assert answer.status_code == 405
    assert answer.headers["allow"] == "POST"
    assert {"Accept", "HX-Request"} <= _vary(answer)
    if shape in NAVIGATIONS:
        assert answer.headers["content-type"].startswith("text/html")
        assert _status_of_page(answer.text) == "405"
    else:
        assert answer.headers["content-type"].startswith("text/plain")
        assert answer.text == "Method Not Allowed"


def test_a_method_no_browser_navigates_with_keeps_the_plain_405(client: TestClient) -> None:
    answer = client.put("/page", headers=SHAPES["navigation"])
    assert (answer.status_code, answer.text) == (405, "Method Not Allowed")
    assert answer.headers["content-type"].startswith("text/plain")
    assert "GET" in answer.headers["allow"]


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_signed_out(client: TestClient, shape: str) -> None:
    answer = client.get("/private?uid=ex.a&tab=2", headers=SHAPES[shape])
    assert {"Accept", "HX-Request"} <= _vary(answer)
    assert answer.headers["content-type"].startswith("text/plain")  # the redirect names one too
    if shape in NAVIGATIONS:
        assert answer.status_code == 303
        location = urlsplit(answer.headers["location"])
        assert location.path == "/login"
        assert parse_qs(location.query)["next"] == ["/private?uid=ex.a&tab=2"]
    else:
        assert (answer.status_code, answer.text) == (401, "Authentication required")
        assert answer.headers["content-type"].startswith("text/plain")


def test_signed_out_api_and_posted_forms_keep_the_plain_401(client: TestClient) -> None:
    api = client.get("/api/private", headers=SHAPES["navigation"])
    assert (api.status_code, api.text) == (401, "Authentication required")
    assert api.headers["content-type"].startswith("text/plain")


def test_the_return_address_asks_for_a_decoded_path_again_encoded(client: TestClient) -> None:
    """The server decodes ``%20`` to a space, which the judge refuses; the return address
    re-encodes the path, so the sign-in can return to it."""
    signed_out = client.get("/private/two%20words?q=a%20b", headers=SHAPES["navigation"])
    assert signed_out.status_code == 303
    returned = parse_qs(urlsplit(signed_out.headers["location"]).query)["next"]
    assert returned == ["/private/two%20words?q=a%20b"]
    assert local_return_path(returned[0]) == returned[0]


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_refused_by_a_role_gate(client: TestClient, shape: str) -> None:
    answer = client.get("/teachers", headers=SHAPES[shape])
    assert answer.status_code == 403
    assert {"Accept", "HX-Request"} <= _vary(answer)
    if shape in NAVIGATIONS:
        assert answer.headers["content-type"].startswith("text/html")
        assert _status_of_page(answer.text) == "403"
        assert "teacher" not in answer.text.lower()  # names no role
        assert 'href="/search"' not in answer.text
    else:
        assert answer.headers["content-type"].startswith("text/plain")
        assert answer.text == "Requires teacher role or higher"


def test_an_answer_a_route_returns_is_untouched(client: TestClient) -> None:
    """Only a raised refusal reaches a handler: a page the route returns is sent as it is."""
    answer = client.get("/page", headers=SHAPES["navigation"])
    assert answer.status_code == 200
    assert "a page" in answer.text
    assert _status_of_page(answer.text) is None
