"""Only a local or development build answers a crash with its traceback and serves live reload.

``_create_web_app`` builds the app, and its ``fast_app(...)`` call sets Starlette's ``debug``
(an unhandled exception answered with its traceback, its message and the source lines around
it) and FastHTML's ``live`` (a ``/live-reload`` websocket, and its script in the documents
FastHTML builds, for development only by FastHTML's documentation). Both are on in the local
and development environments and off in every other environment. These tests build the
app through that function, from the config a boot builds for the environment
(``UnifiedConfig.from_environment``), add a route that raises an exception nothing catches,
and ask it the way a browser, htmx and a script do.
"""

import contextlib
import secrets
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fasthtml.common import FT, Div
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from core.config import Environment, UnifiedConfig
from scripts.dev.bootstrap import _create_web_app

CRASH = "/development-tools-probe/crash"
FRAGMENT = "/development-tools-probe/fragment"
LIVE_RELOAD = "/live-reload"
MESSAGE = "development-tools-probe-message"

NAVIGATION = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
HTMX = {"accept": "*/*", "hx-request": "true"}
SCRIPT = {"accept": "*/*"}
ASKERS = {"navigation": NAVIGATION, "htmx": HTMX, "script": SCRIPT}

DEVELOPING = {Environment.LOCAL, Environment.DEVELOPMENT}
NOT_DEVELOPING = [environment for environment in Environment if environment not in DEVELOPING]


def _client(
    environment: Environment, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> TestClient:
    """The web app as a boot in ``environment`` builds it, with a crashing route and a fragment.

    The credential store is the environment, which holds a generated session secret (staging
    and production refuse to start without one), so no keychain is opened. The client runs no
    lifespan: the lifespan starts the composed services, which this app does not have.
    """
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "env")
    monkeypatch.setenv("SKUEL_ENVIRONMENT", environment.value)
    monkeypatch.setenv("SESSION_SECRET_KEY", secrets.token_urlsafe(32))
    config = UnifiedConfig.from_environment(environment)
    app, rt = _create_web_app(config, MagicMock(), static_directory=str(tmp_path))

    @rt(CRASH)
    def crash() -> FT:
        raise RuntimeError(MESSAGE)

    @rt(FRAGMENT)
    def fragment() -> FT:
        return Div("probe", id="probe")

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("asker", ASKERS)
@pytest.mark.parametrize("environment", NOT_DEVELOPING, ids=str)
def test_outside_local_and_development_a_crash_is_answered_500_with_no_detail(
    environment: Environment, asker: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answer = _client(environment, monkeypatch, tmp_path).get(CRASH, headers=ASKERS[asker])

    assert answer.status_code == 500
    assert MESSAGE not in answer.text
    assert "Traceback" not in answer.text
    assert "RuntimeError" not in answer.text
    assert Path(__file__).name not in answer.text


@pytest.mark.parametrize("environment", NOT_DEVELOPING, ids=str)
def test_outside_local_and_development_no_live_reload_is_served(
    environment: Environment, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = _client(environment, monkeypatch, tmp_path)

    document = client.get(FRAGMENT, headers=NAVIGATION)
    assert document.status_code == 200
    assert document.text.lstrip().lower().startswith("<!doctype html>"), "no document was built"
    assert LIVE_RELOAD not in document.text

    with pytest.raises(WebSocketDisconnect), client.websocket_connect(LIVE_RELOAD):
        pass


@pytest.mark.parametrize("environment", sorted(DEVELOPING), ids=str)
def test_in_local_and_development_a_crash_is_answered_with_its_traceback(
    environment: Environment, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = _client(environment, monkeypatch, tmp_path)

    page = client.get(CRASH, headers=NAVIGATION)
    assert page.status_code == 500
    assert page.headers["content-type"].startswith("text/html")
    assert MESSAGE in page.text
    assert Path(__file__).name in page.text

    for headers in (HTMX, SCRIPT):
        text = client.get(CRASH, headers=headers)
        assert text.status_code == 500
        assert text.headers["content-type"].startswith("text/plain")
        assert "Traceback" in text.text
        assert MESSAGE in text.text


@pytest.mark.parametrize("environment", sorted(DEVELOPING), ids=str)
def test_in_local_and_development_live_reload_is_served(
    environment: Environment, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = _client(environment, monkeypatch, tmp_path)

    document = client.get(FRAGMENT, headers=NAVIGATION)
    assert document.status_code == 200
    assert LIVE_RELOAD in document.text

    # The handshake is the question. FastHTML's handler calls receive again after the
    # disconnect message, which Starlette refuses with WebSocketDisconnected, and TestClient
    # raises that when the block exits: the block's exit is not part of the question.
    accepted = False
    with contextlib.suppress(WebSocketDisconnected), client.websocket_connect(LIVE_RELOAD):
        accepted = True
    assert accepted
