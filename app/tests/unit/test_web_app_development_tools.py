"""Only a local or development build answers a crash with its traceback; none serves live reload.

``_create_web_app`` builds the app, and its ``fast_app(...)`` call sets Starlette's ``debug``
(an unhandled exception answered with its traceback, its message and the source lines around
it) from the configured environment: on in the local and development environments, off in
every other. FastHTML's ``live`` (a ``/live-reload`` websocket, and its script in the documents
FastHTML builds) is on in no environment. These tests build the app through that function, from
the config a boot builds for the environment (``UnifiedConfig.from_environment``), add a route
that raises an exception nothing catches, and ask it the way a browser, htmx and a script do.

The production image names its environment itself, so a bare run of it is not a local boot.
"""

import secrets
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fasthtml.common import FT, Div
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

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


@pytest.mark.parametrize("environment", list(Environment), ids=str)
def test_no_environment_serves_live_reload(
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


def test_the_production_image_names_its_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset ``SKUEL_ENVIRONMENT`` is a local boot, so the image sets it: a bare run is production."""
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "env")
    monkeypatch.delenv("SKUEL_ENVIRONMENT", raising=False)
    assert UnifiedConfig.from_environment().environment is Environment.LOCAL

    dockerfile = Path(__file__).parents[2] / "Dockerfile.production"
    production_stage = dockerfile.read_text(encoding="utf-8").split(" AS production", 1)[1]
    assert "\nENV SKUEL_ENVIRONMENT=production\n" in production_stage
