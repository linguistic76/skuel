"""A rejected request body is 400 at every route that validates one itself.

Why this exists
---------------
``boundary_handler`` ends in a catch-all that logs and returns 500, so a
``ValidationError`` raised *inside* a decorated handler is indistinguishable
from a crash: the client is told "server bug" about its own bad input.

``parse_json_body`` is the seam that keeps the two apart, so the routes that
validate a body themselves go through it. These tests drive the real registered
routes, because the failure they guard against is invisible at the call site:
the code reads fine and the status is wrong.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app
from httpx import Response
from pydantic import BaseModel, Field
from starlette.testclient import TestClient

import adapters.inbound.pathways_api as pathways_api
import adapters.inbound.route_factories.crud_route_factory as crud_module
from adapters.inbound.boundary import install_malformed_body_guard
from adapters.inbound.route_factories.crud_route_factory import CRUDRouteFactory
from core.models.event.event_request import EventCreateRequest, EventUpdateRequest
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.utils.result_simplified import Result

_CSRF = {"X-CSRF-Token": "tok", "content-type": "application/json"}
_COOKIES = {"csrf_token": "tok"}


def _fake_authenticated_user(request: object) -> str:
    """Stand in for the session lookup — these tests are about the body."""
    return "user_mike"


class _Schema(BaseModel):
    """Rejects an empty title, so a request can be bad in exactly one way."""

    title: str = Field(min_length=1)


def _to_entity(schema: _Schema, uid: str, user_uid: str) -> dict[str, str]:
    """Stand in for the domain's registered converter."""
    return {"uid": uid, "title": schema.title, "user_uid": user_uid}


def _crud_client(
    monkeypatch: pytest.MonkeyPatch, *, signed_in: bool = True, guarded: bool = False
) -> TestClient:
    app, rt = fast_app(pico=False, default_hdrs=False)
    if guarded:
        install_malformed_body_guard(app)
    if signed_in:
        monkeypatch.setattr(crud_module, "require_authenticated_user", _fake_authenticated_user)

    service = MagicMock()
    service.create = AsyncMock(return_value=Result.ok({"uid": "task_1"}))
    service.update_for_user = AsyncMock(return_value=Result.ok({"uid": "task_1"}))
    service.verify_ownership = AsyncMock(return_value=Result.ok(True))

    CRUDRouteFactory(
        service=service,
        domain_name="tasks",
        create_schema=_Schema,
        update_schema=_Schema,
        entity_converter=_to_entity,
    ).register_routes(rt)
    return TestClient(app, cookies=_COOKIES)


def _assert_validation_400(response: Response) -> None:
    """The status AND the envelope — a 400 with a crash body is still a crash."""
    assert response.status_code == 400, response.text
    payload = json.loads(response.text)
    assert payload["category"] == "validation"
    assert "title" in payload["message"].lower(), "the message names no field the caller can fix"
    assert "errors.pydantic.dev" not in payload["message"]
    assert "input_value=" not in payload["message"]


@pytest.mark.parametrize("path", ["/api/tasks/create", "/api/tasks/update?uid=task_1"])
def test_crud_factory_rejects_a_bad_body_with_400(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Both CRUD write routes validate the body themselves — and answer 400."""
    response = _crud_client(monkeypatch).post(path, json={"title": ""}, headers=_CSRF)

    _assert_validation_400(response)


@pytest.mark.parametrize("path", ["/api/tasks/create", "/api/tasks/update?uid=task_1"])
def test_an_anonymous_bad_body_is_401_before_it_is_read(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Both CRUD write routes authenticate first: a caller with no session learns
    nothing about the schema."""
    response = _crud_client(monkeypatch, signed_in=False).post(
        path, json={"title": ""}, headers=_CSRF
    )

    assert response.status_code == 401, response.text


_ANONYMOUS_NO_TOKEN = {"content-type": "application/json"}


@pytest.mark.parametrize("path", ["/api/tasks/create", "/api/tasks/update?uid=task_1"])
@pytest.mark.parametrize(
    ("raw", "detail"),
    [("{bad", "Invalid JSON body"), ("[1]", "JSON body must be an object")],
)
def test_a_body_fasthtml_cannot_parse_is_400_before_any_door_check(
    monkeypatch: pytest.MonkeyPatch, path: str, raw: str, detail: str
) -> None:
    """FastHTML parses the body before the handler, so the door's own checks never
    run: an anonymous caller with no CSRF token is answered the parse's 400, not
    CSRF's 403 or authentication's 401. ``API_VALIDATION_PATTERNS.md`` states the
    order this test and the two below hold."""
    client = _crud_client(monkeypatch, signed_in=False, guarded=True)
    response = client.post(path, content=raw, headers=_ANONYMOUS_NO_TOKEN)

    assert response.status_code == 400, response.text
    payload = json.loads(response.text)
    assert payload["category"] == "validation"
    assert payload["message"] == detail


@pytest.mark.parametrize("path", ["/api/tasks/create", "/api/tasks/update?uid=task_1"])
def test_a_parsed_body_meets_csrf_before_authentication(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Once the body parses, the door's checks run in order: CSRF (403) first."""
    client = _crud_client(monkeypatch, signed_in=False, guarded=True)
    response = client.post(path, json={"title": ""}, headers=_ANONYMOUS_NO_TOKEN)

    assert response.status_code == 403, response.text


_CHARSET_JSON = "application/json; charset=utf-8"


@pytest.mark.parametrize("path", ["/api/tasks/create", "/api/tasks/update?uid=task_1"])
def test_a_content_type_fasthtml_does_not_match_meets_the_door_checks_first(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """FastHTML pre-parses ``application/json`` exactly. With a charset the same bad
    body reaches the door: CSRF (403), then authentication (401), then the route's
    own reader (400)."""
    anonymous = _crud_client(monkeypatch, signed_in=False, guarded=True)
    no_token = anonymous.post(path, content="{bad", headers={"content-type": _CHARSET_JSON})
    assert no_token.status_code == 403, no_token.text
    with_token = anonymous.post(
        path, content="{bad", headers={**_CSRF, "content-type": _CHARSET_JSON}
    )
    assert with_token.status_code == 401, with_token.text

    signed_in = _crud_client(monkeypatch, guarded=True)
    read = signed_in.post(path, content="{bad", headers={**_CSRF, "content-type": _CHARSET_JSON})
    assert read.status_code == 400, read.text
    assert json.loads(read.text)["category"] == "validation"


def test_pathways_progress_rejects_a_bad_body_with_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """`mastery_level` is bounded to 0..1; 5.0 is the caller's error, not ours."""
    app, rt = fast_app(pico=False, default_hdrs=False)
    monkeypatch.setattr(pathways_api, "require_authenticated_user", _fake_authenticated_user)
    pathways_api.create_pathways_api_routes(
        rt, MagicMock(), MagicMock(), MagicMock(), ps_service=MagicMock()
    )

    response = TestClient(app, cookies=_COOKIES).post(
        "/api/pathways/progress",
        json={"step_uid": "ps.demo.step", "mastery_level": 5.0},
        headers=_CSRF,
    )

    assert response.status_code == 400, response.text
    assert json.loads(response.text)["category"] == "validation"


def test_a_valid_body_still_reaches_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard rejects bad input without swallowing good input."""
    response = _crud_client(monkeypatch).post(
        "/api/tasks/create", json={"title": "a real task"}, headers=_CSRF
    )

    assert response.status_code == 201, response.text


# ---------------------------------------------------------------------------
# Task and Event text fields — capped by the real request models
# ---------------------------------------------------------------------------

_EVENT_TIMES = {"event_date": "2099-01-05", "start_time": "09:00", "end_time": "10:00"}

#: domain → (create schema, update schema, the fields a create body must carry)
_TEXT_DOORS: dict[str, tuple[type[BaseModel], type[BaseModel], dict[str, str]]] = {
    "tasks": (TaskCreateRequest, TaskUpdateRequest, {"title": "a real task"}),
    "events": (EventCreateRequest, EventUpdateRequest, {"title": "a real event", **_EVENT_TIMES}),
}

#: domain → the free-text fields both its doors cap, with the cap
_TEXT_CAPS: dict[str, dict[str, int]] = {
    "tasks": {"description": 2000, "project": 200, "assignee": 200},
    "events": {"description": 2000, "location": 500, "meeting_url": 2000},
}

_TEXT_CASES = [
    pytest.param(domain, door, field, cap, id=f"{domain}-{door}-{field}")
    for domain, caps in _TEXT_CAPS.items()
    for door in ("create", "update")
    for field, cap in caps.items()
]


def _to_dict_entity(schema: BaseModel, uid: str, user_uid: str) -> dict[str, object]:
    """Stand in for the domain's registered converter."""
    return {"uid": uid, "user_uid": user_uid, **schema.model_dump(mode="json")}


def _post_text(
    monkeypatch: pytest.MonkeyPatch, domain: str, door: str, field: str, value: str
) -> tuple[int, str]:
    """POST one text field through the real schemas; answer (status, body text)."""
    create_schema, update_schema, required = _TEXT_DOORS[domain]
    app, rt = fast_app(pico=False, default_hdrs=False)
    monkeypatch.setattr(crud_module, "require_authenticated_user", _fake_authenticated_user)

    service = MagicMock()
    service.create = AsyncMock(return_value=Result.ok({"uid": "entity_1"}))
    service.update_for_user = AsyncMock(return_value=Result.ok({"uid": "entity_1"}))
    service.verify_ownership = AsyncMock(return_value=Result.ok(True))

    CRUDRouteFactory(
        service=service,
        domain_name=domain,
        create_schema=create_schema,
        update_schema=update_schema,
        entity_converter=_to_dict_entity,
    ).register_routes(rt)

    if door == "create":
        path, body = f"/api/{domain}/create", {**required, field: value}
    else:
        path, body = f"/api/{domain}/update?uid=entity_1", {field: value}
    response = TestClient(app, cookies=_COOKIES).post(path, json=body, headers=_CSRF)
    return response.status_code, response.text


@pytest.mark.parametrize(("domain", "door", "field", "cap"), _TEXT_CASES)
def test_an_over_length_text_field_is_400(
    monkeypatch: pytest.MonkeyPatch, domain: str, door: str, field: str, cap: int
) -> None:
    """One character past the cap is the caller's error, named by field."""
    status, text = _post_text(monkeypatch, domain, door, field, "x" * (cap + 1))

    assert status == 400, text
    payload = json.loads(text)
    assert payload["category"] == "validation"
    assert field.replace("_", " ") in payload["message"].lower()
    assert "errors.pydantic.dev" not in payload["message"]


@pytest.mark.parametrize(("domain", "door", "field", "cap"), _TEXT_CASES)
def test_a_text_field_at_the_cap_reaches_the_service(
    monkeypatch: pytest.MonkeyPatch, domain: str, door: str, field: str, cap: int
) -> None:
    status, text = _post_text(monkeypatch, domain, door, field, "x" * cap)

    assert status == (201 if door == "create" else 200), text
