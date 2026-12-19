"""The document FastHTML wraps around a fragment loads no HTMX 4.

A handler that returns a fragment to a request without ``HX-Request`` is answered with
FastHTML's own document around it: FastHTML's default headers, then the app's (SKUEL's
vendored HTMX among them). From FastHTML 0.15 the default headers load HTMX 4 unless the
app is built with ``htmx4=False``. ``_create_web_app`` builds the app, and its
``fast_app(...)`` call is where that is set; these tests build the app through that call,
not a copy of it, and request a fragment both ways.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fasthtml.common import FT, Div
from starlette.testclient import TestClient

from scripts.dev.bootstrap import _create_web_app
from ui.theme import HTMX_VERSION

FRAGMENT = "/page-shell-probe"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    """The web app as bootstrap builds it, with one route that answers a fragment.

    The credential store is the environment, so the session secret is read from it (or
    generated) and no keychain is opened. The client runs no lifespan: the lifespan
    starts the composed services, which this app does not have.
    """
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "env")
    app, rt = _create_web_app(MagicMock(), MagicMock(), static_directory=str(tmp_path))

    @rt(FRAGMENT)
    def fragment() -> FT:
        return Div("probe", id="probe")

    return TestClient(app)


def test_a_fragment_opened_as_a_document_loads_no_htmx_4(client: TestClient) -> None:
    page = client.get(FRAGMENT, headers={"accept": "text/html"})

    assert page.status_code == 200
    assert page.text.lstrip().lower().startswith("<!doctype html>"), "no document was built"
    assert f"/static/vendor/htmx.org/htmx.{HTMX_VERSION}.min.js" in page.text
    assert "htmx.org@4" not in page.text
    assert 'name="htmx-config"' not in page.text
    assert "htmx.org@2." in page.text


def test_the_same_fragment_asked_for_by_htmx_is_the_fragment_alone(client: TestClient) -> None:
    fragment = client.get(FRAGMENT, headers={"hx-request": "true"})

    assert fragment.status_code == 200
    assert fragment.text.strip() == '<div id="probe">probe</div>'
