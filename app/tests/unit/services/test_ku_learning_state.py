"""Unit tests for Ku learning-state transitions, cap enforcement, events, and UI routes."""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fasthtml.common import fast_app
from starlette.testclient import TestClient

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.ku_ui import create_ku_ui_routes
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from core.events.learning_events import KnowledgeStudyingStarted
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import KuStudyStartRow
from core.services.ku_service import (
    KU_ALREADY_MASTERED_RULE,
    KU_STUDYING_CAP,
    KU_STUDYING_CAP_RULE,
    KuService,
)
from core.utils.result_simplified import ErrorCategory, Errors, Result

USER = UserUID("user_ku_learning_unit_1")


@dataclass
class _Bus:
    published: list[object] = field(default_factory=list)

    async def publish_async(self, event: object) -> None:
        self.published.append(event)


def _ku_service(
    *,
    mark_in_progress: Result[list[KuStudyStartRow]] | None = None,
    learning_state: Result[list[Neo4jProperties]] | None = None,
    bus: _Bus | None = None,
) -> tuple[KuService, MagicMock, _Bus]:
    event_bus = bus if bus is not None else _Bus()
    with patch("core.services.curriculum_domain_config.create_curriculum_sub_services") as factory:
        factory.return_value = MagicMock()
        backend = MagicMock()
        if mark_in_progress is not None:
            backend.mark_in_progress = AsyncMock(return_value=mark_in_progress)
        if learning_state is not None:
            backend.get_ku_learning_state = AsyncMock(return_value=learning_state)
        service = KuService(backend=backend, graph_intel=MagicMock(), event_bus=event_bus)
        return service, backend, event_bus


# ---------------------------------------------------------------------------
# KuService.mark_as_studying
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mark_as_studying_publishes_event_on_new_transition() -> None:
    service, backend, bus = _ku_service(
        mark_in_progress=Result.ok(
            [{"mastered": False, "held": False, "started": True, "capped": False}]
        )
    )

    result = await service.mark_as_studying(USER, "ku.test.one")

    assert result.is_ok and result.value is True
    backend.mark_in_progress.assert_awaited_once_with(USER, "ku.test.one", cap=KU_STUDYING_CAP)
    assert len(bus.published) == 1
    event = bus.published[0]
    assert isinstance(event, KnowledgeStudyingStarted)
    assert (event.ku_uid, event.user_uid) == ("ku.test.one", USER)


@pytest.mark.asyncio
async def test_mark_as_studying_is_idempotent_and_silent_when_already_held() -> None:
    service, _, bus = _ku_service(
        mark_in_progress=Result.ok(
            [{"mastered": False, "held": True, "started": False, "capped": False}]
        )
    )

    result = await service.mark_as_studying(USER, "ku.test.one")

    assert result.is_ok and result.value is True
    assert bus.published == []


@pytest.mark.asyncio
async def test_mark_as_studying_refuses_already_mastered_ku_without_event() -> None:
    service, _, bus = _ku_service(
        mark_in_progress=Result.ok(
            [{"mastered": True, "held": False, "started": False, "capped": False}]
        )
    )

    result = await service.mark_as_studying(USER, "ku.test.mastered")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.BUSINESS
    assert err.details.get("rule") == KU_ALREADY_MASTERED_RULE
    assert bus.published == []


@pytest.mark.asyncio
async def test_mark_as_studying_refuses_when_studying_cap_reached() -> None:
    service, _, bus = _ku_service(
        mark_in_progress=Result.ok(
            [{"mastered": False, "held": False, "started": False, "capped": True}]
        )
    )

    result = await service.mark_as_studying(USER, "ku.test.sixth")

    assert result.is_error
    err = result.expect_error()
    assert err.category == ErrorCategory.BUSINESS
    assert err.details.get("rule") == KU_STUDYING_CAP_RULE
    assert str(KU_STUDYING_CAP) in err.display_message
    assert bus.published == []


@pytest.mark.asyncio
async def test_mark_as_studying_returns_not_found_for_unadmitted_uid() -> None:
    service, _, bus = _ku_service(mark_in_progress=Result.ok([]))

    result = await service.mark_as_studying(USER, "ku.test.missing")

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.NOT_FOUND
    assert bus.published == []


@pytest.mark.asyncio
async def test_mark_as_studying_propagates_database_error_without_event() -> None:
    service, _, bus = _ku_service(
        mark_in_progress=Result.fail(Errors.database("mark_in_progress", "db down"))
    )

    result = await service.mark_as_studying(USER, "ku.test.one")

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.DATABASE
    assert bus.published == []


@pytest.mark.asyncio
async def test_get_ku_learning_state_prefers_understood_over_leftover_in_progress() -> None:
    service, _, _ = _ku_service(
        learning_state=Result.ok(
            [{"is_studying": True, "is_understood": True, "is_marked_as_read": False}]
        )
    )

    result = await service.get_ku_learning_state(USER, "ku.test.legacy")

    assert result.is_ok
    assert result.value == {"is_studying": False, "is_understood": True}


# ---------------------------------------------------------------------------
# Route layer: adapters/inbound/ku_ui.py
# ---------------------------------------------------------------------------


def _route_client(mock_service: MagicMock) -> tuple[TestClient, dict[str, str]]:
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="ku-ui-test")
    create_ku_ui_routes(rt, mock_service)
    token = mint_token()
    client = TestClient(app)
    client.cookies.set(CSRF_COOKIE_NAME, token)
    return client, {CSRF_HEADER_NAME: token}


def test_mark_studying_route_swaps_control_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("adapters.inbound.ku_ui.require_authenticated_user", lambda _req: USER)
    service = MagicMock(spec=KuService)
    service.mark_as_studying = AsyncMock(return_value=Result.ok(True))
    client, headers = _route_client(service)

    resp = client.post("/api/ku/ku.test.one/mark-studying", headers=headers)

    assert resp.status_code == 200
    assert 'id="ku-status-control"' in resp.text
    assert 'hx-sync="this:drop"' in resp.text
    assert 'hx-indicator="#ku-status-control"' in resp.text
    assert 'data-ku-action="studying"' in resp.text
    assert 'aria-checked="true"' in resp.text
    assert 'hx-target="#ku-status-control"' in resp.text
    assert 'hx-swap="outerHTML"' in resp.text
    assert 'hx-disabled-elt="#ku-status-control button:not([disabled])"' in resp.text


def test_mark_studying_route_renders_cap_refusal_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("adapters.inbound.ku_ui.require_authenticated_user", lambda _req: USER)
    service = MagicMock(spec=KuService)
    service.mark_as_studying = AsyncMock(
        return_value=Result.fail(
            Errors.business(
                rule=KU_STUDYING_CAP_RULE,
                message="You can study at most 5 concepts at once.",
            )
        )
    )
    client, headers = _route_client(service)

    resp = client.post("/api/ku/ku.test.sixth/mark-studying", headers=headers)

    assert resp.status_code == 422
    assert resp.headers.get(REFUSAL_HEADER) == REFUSAL_RENDERED
    assert 'role="alert"' in resp.text
    assert "at most 5 concepts" in resp.text
    assert 'aria-checked="true"' not in resp.text


def test_mark_studying_route_keeps_understood_when_already_mastered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("adapters.inbound.ku_ui.require_authenticated_user", lambda _req: USER)
    service = MagicMock(spec=KuService)
    service.mark_as_studying = AsyncMock(
        return_value=Result.fail(
            Errors.business(
                rule=KU_ALREADY_MASTERED_RULE,
                message="You already marked this concept Understood.",
            )
        )
    )
    client, headers = _route_client(service)

    resp = client.post("/api/ku/ku.test.done/mark-studying", headers=headers)

    assert resp.status_code == 422
    assert resp.headers.get(REFUSAL_HEADER) == REFUSAL_RENDERED
    assert 'role="alert"' in resp.text
    assert "already marked this concept Understood" in resp.text
    assert 'aria-checked="true"' in resp.text


def test_mark_studying_route_operational_error_does_not_swap_and_sends_toast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("adapters.inbound.ku_ui.require_authenticated_user", lambda _req: USER)
    service = MagicMock(spec=KuService)
    service.mark_as_studying = AsyncMock(
        return_value=Result.fail(Errors.database("mark_in_progress", "connection refused"))
    )
    client, headers = _route_client(service)

    resp = client.post("/api/ku/ku.test.one/mark-studying", headers=headers)

    assert resp.status_code == 503
    assert REFUSAL_HEADER not in resp.headers
    assert resp.headers.get("X-Toast-Type") == "error"
    assert resp.headers.get("X-Toast-Message")


def test_mark_understood_route_operational_error_does_not_swap_and_sends_toast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("adapters.inbound.ku_ui.require_authenticated_user", lambda _req: USER)
    service = MagicMock(spec=KuService)
    service.mark_as_understood = AsyncMock(
        return_value=Result.fail(Errors.database("mark_mastered", "connection refused"))
    )
    client, headers = _route_client(service)

    resp = client.post("/api/ku/ku.test.one/mark-understood", headers=headers)

    assert resp.status_code == 503
    assert REFUSAL_HEADER not in resp.headers
    assert resp.headers.get("X-Toast-Type") == "error"
    assert resp.headers.get("X-Toast-Message")
