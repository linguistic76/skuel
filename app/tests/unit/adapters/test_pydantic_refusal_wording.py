"""Plain-English Pydantic refusal wording at HTTP and form boundaries.

Verifies ``format_validation_error`` and ``validation_error_to_context`` in
``adapters/inbound/form_helpers.py`` plus the Activity form banner, Choice
refusal toasts, and sibling validation boundaries:

- Plain-English prose with readable field labels and clean reasons
- Zero leakage of Pydantic model class names, ``[type=...]``, ``input_value=``,
  ``errors.pydantic.dev`` URLs, or submitted user text
- Unchanged HTTP 400 status and ``ErrorCategory.VALIDATION``
- Error banner flex/word-wrap classes so long messages never overrun at 375px
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Literal
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app, to_xml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.testclient import TestClient

from adapters.inbound.choices_api import create_choices_api_routes
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.device_routes import create_device_routes
from adapters.inbound.events_ui import create_events_ui_routes
from adapters.inbound.form_helpers import (
    format_validation_error,
    parse_body,
    parse_form_body,
    parse_json_body,
    validation_error_to_context,
)
from adapters.inbound.form_submissions_api import create_form_submissions_api_routes
from adapters.inbound.goals_ui import create_goals_ui_routes
from adapters.inbound.ingestion_api import create_ingestion_api_routes
from adapters.inbound.tasks_ui import create_tasks_ui_routes
from adapters.inbound.vault_routes import create_vault_routes
from core.models.choice.choice_request import (
    ChoiceCreateRequest,
    ChoiceDecisionRequest,
    ChoiceEvaluationRequest,
    ChoicePrincipleLinkRequest,
    ChoiceReviewRequest,
)
from core.models.enums import UserRole
from core.models.event.event_request import EventCreateRequest
from core.models.goal.goal_request import GoalCreateRequest
from core.models.habit.habit_request import HabitCreateRequest
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.page_links_fake import FakePageLinks
from ui.patterns.error_banner import render_error_banner, render_inline_error

_USER_UID = "user_owner"
_CHOICE_UID = "choice_1"


def _fake_auth(request: object) -> str:
    return _USER_UID


def _assert_no_pydantic_jargon(text: str, *forbidden_tokens: str) -> None:
    """No raw Pydantic diagnostics or model class names reach a user."""
    for marker in (
        "errors.pydantic.dev",
        "input_value=",
        "input_type=",
        "[type=",
        "validation error for",
        "validation errors for",
        "Value error, ",
        *forbidden_tokens,
    ):
        assert marker not in text, f"Unexpected marker {marker!r} in {text!r}"


def _alert_banner_html(html: str) -> str:
    """Extract the top-level error banner ``<div role="alert">...</div>`` before ``<form``."""
    before_form = html.split("<form", 1)[0]
    match = re.search(r'<div role="alert"[^>]*>.*</div>', before_form, re.DOTALL)
    assert match is not None, f"No alert banner found before <form in: {before_form!r}"
    return match.group(0)


def _validation_error(schema: type[BaseModel], payload: object) -> ValidationError:
    with pytest.raises(ValidationError) as exc_info:
        schema.model_validate(payload)
    return exc_info.value


# ============================================================================
# format_validation_error — unit matrix
# ============================================================================


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=10)
    count: int = Field(default=1, gt=0, lt=100)
    score: float = Field(default=0.5, ge=0.0, le=1.0)
    direction: Literal["outgoing", "incoming", "both"] = "outgoing"
    items: list[str] = Field(default_factory=list, min_length=0, max_length=2)
    secret: SecretStr | None = Field(default=None, min_length=1)
    active: bool = True
    when: datetime | None = None
    day: date | None = None
    meta: dict[str, str] = Field(default_factory=dict)


class _NestedItem(BaseModel):
    title: str = Field(min_length=1)


class _ParentModel(BaseModel):
    options: list[_NestedItem]


class TestFormatValidationError:
    def test_missing_and_blank_required_fields(self) -> None:
        missing = _validation_error(TaskCreateRequest, {})
        blank_str = _validation_error(TaskCreateRequest, {"title": ""})
        blank_none = _validation_error(TaskCreateRequest, {"title": None})

        assert format_validation_error(missing) == "Title is required"
        assert format_validation_error(blank_str) == "Title is required"
        assert format_validation_error(blank_none) == "Title is required"

    def test_string_and_list_length_bounds(self) -> None:
        short = _validation_error(_StrictModel, {"title": "ab"})
        long_str = _validation_error(_StrictModel, {"title": "a" * 20})
        long_list = _validation_error(_StrictModel, {"title": "valid", "items": ["a", "b", "c"]})

        assert format_validation_error(short) == "Title must be at least 3 characters"
        assert format_validation_error(long_str) == "Title must be at most 10 characters"
        assert format_validation_error(long_list) == "Items must have at most 2 items"

    def test_numeric_bounds_and_types(self) -> None:
        bad_int = _validation_error(TaskCreateRequest, {"title": "T", "duration_minutes": "abc"})
        low_int = _validation_error(TaskCreateRequest, {"title": "T", "duration_minutes": 1})
        gt_zero = _validation_error(_StrictModel, {"title": "valid", "count": 0})
        lt_cap = _validation_error(_StrictModel, {"title": "valid", "count": 100})
        bad_float = _validation_error(_StrictModel, {"title": "valid", "score": "nope"})
        high_score = _validation_error(
            ChoiceEvaluationRequest, {"satisfaction_score": 99, "actual_outcome": "ok"}
        )

        assert format_validation_error(bad_int) == "Duration minutes must be a whole number"
        assert format_validation_error(low_int) == "Duration minutes must be at least 5"
        assert format_validation_error(gt_zero) == "Count must be greater than 0"
        assert format_validation_error(lt_cap) == "Count must be less than 100"
        assert format_validation_error(bad_float) == "Score must be a number"
        assert format_validation_error(high_score) == "Satisfaction score must be at most 5"

    def test_date_time_datetime_bool_list_dict_types(self) -> None:
        bad_date = _validation_error(TaskCreateRequest, {"title": "T", "due_date": "not-a-date"})
        bad_time = _validation_error(
            EventCreateRequest,
            {"title": "E", "event_date": "2099-01-05", "start_time": "xx", "end_time": "10:00"},
        )
        bad_dt = _validation_error(_StrictModel, {"title": "valid", "when": "not-a-dt"})
        bad_bool = _validation_error(_StrictModel, {"title": "valid", "active": ["x"]})
        bad_list = _validation_error(TaskCreateRequest, {"title": "T", "tags": "not-a-list"})
        bad_dict = _validation_error(_StrictModel, {"title": "valid", "meta": "not-a-dict"})

        assert format_validation_error(bad_date) == "Due date must be a valid date"
        assert format_validation_error(bad_time) == "Start time must be a valid time"
        assert format_validation_error(bad_dt) == "When must be a valid date and time"
        assert format_validation_error(bad_bool) == "Active must be true or false"
        assert format_validation_error(bad_list) == "Tags must be a list"
        assert format_validation_error(bad_dict) == "Meta must be an object"

    def test_enum_and_literal_values(self) -> None:
        bad_priority = _validation_error(TaskCreateRequest, {"title": "T", "priority": "evil"})
        bad_rel = _validation_error(
            ChoicePrincipleLinkRequest, {"principle_uid": "p1", "relation": "bogus"}
        )
        bad_lit = _validation_error(_StrictModel, {"title": "valid", "direction": "sideways"})

        assert format_validation_error(bad_priority) == "Priority must be 'low', 'medium' or 'high'"
        assert (
            format_validation_error(bad_rel) == "Relation must be 'informed_by' or 'went_against'"
        )
        assert (
            format_validation_error(bad_lit) == "Direction must be 'outgoing', 'incoming' or 'both'"
        )

    def test_custom_field_and_model_validators(self) -> None:
        past_due = _validation_error(TaskCreateRequest, {"title": "T", "due_date": "2020-01-01"})
        past_target = _validation_error(
            GoalCreateRequest, {"title": "G", "target_date": "2020-01-01"}
        )
        online_url = _validation_error(
            EventCreateRequest,
            {
                "title": "E",
                "event_date": "2099-01-05",
                "start_time": "09:00",
                "end_time": "10:00",
                "is_online": True,
            },
        )
        end_before_start = _validation_error(
            EventCreateRequest,
            {
                "title": "E",
                "event_date": "2099-01-05",
                "start_time": "10:00",
                "end_time": "09:00",
            },
        )
        weekly_habit = _validation_error(
            HabitCreateRequest,
            {"title": "H", "recurrence_pattern": "weekly", "target_days_per_week": 7},
        )

        assert format_validation_error(past_due) == "Due date: Date cannot be in the past"
        assert format_validation_error(past_target) == "Target date must be in the future"
        assert format_validation_error(online_url) == "URL is required for online events"
        assert format_validation_error(end_before_start) == "End Time must be after start time"
        assert (
            format_validation_error(weekly_habit)
            == "Target days per week: Weekly habits should target 1 day per week"
        )

    def test_non_object_body_and_extra_forbidden_never_leak_model_name(self) -> None:
        non_dict = _validation_error(TaskCreateRequest, [1, 2])
        extra = _validation_error(_StrictModel, {"title": "valid", "unknown_field": 1})

        msg_non_dict = format_validation_error(non_dict)
        msg_extra = format_validation_error(extra)

        assert msg_non_dict == "Request body must be an object"
        assert msg_extra == "Unknown field is not an allowed field"
        _assert_no_pydantic_jargon(msg_non_dict, "TaskCreateRequest")
        _assert_no_pydantic_jargon(msg_extra, "_StrictModel")

    def test_acronyms_and_nested_locations(self) -> None:
        overlong_url = _validation_error(
            EventCreateRequest,
            {
                "title": "E",
                "event_date": "2099-01-05",
                "start_time": "09:00",
                "end_time": "10:00",
                "meeting_url": "https://example.com/" + "a" * 2000,
            },
        )
        empty_decision = _validation_error(ChoiceDecisionRequest, {"selected_option_uid": ""})
        nested = _validation_error(_ParentModel, {"options": [{"title": ""}]})

        assert (
            format_validation_error(overlong_url) == "Meeting URL must be at most 2000 characters"
        )
        assert format_validation_error(empty_decision) == "Selected option UID is required"
        assert format_validation_error(nested) == "Options #1 title is required"

    def test_multiple_errors_joined_and_capped(self) -> None:
        two = _validation_error(ChoiceCreateRequest, {"title": None, "description": None})
        four = _validation_error(
            EventCreateRequest,
            {"title": None, "event_date": None, "start_time": None, "end_time": None},
        )

        assert format_validation_error(two) == "Title is required; Description is required"
        assert (
            format_validation_error(four)
            == "Title is required; Event date is required; Start time is required (+1 more)"
        )

    def test_submitted_user_text_and_secrets_never_appear_in_formatted_error(self) -> None:
        private_note = "SUPER-PRIVATE-JOURNAL-TEXT-" + ("x" * 1100)
        too_long = _validation_error(ChoiceReviewRequest, {"note": private_note})
        with_nul = _validation_error(ChoiceReviewRequest, {"note": "SECRET-NOTE\x00tail"})
        blank_secret = _validation_error(_StrictModel, {"title": "valid", "secret": SecretStr("")})

        assert format_validation_error(too_long) == "Note must be at most 1000 characters"
        assert "SUPER-PRIVATE-JOURNAL-TEXT" not in format_validation_error(too_long)
        assert format_validation_error(with_nul) == "Note: a note holds no NUL character"
        assert "SECRET-NOTE" not in format_validation_error(with_nul)
        assert format_validation_error(blank_secret) == "Secret is required"


class TestValidationErrorToContext:
    def test_field_error_sets_field_name_and_plain_display_message(self) -> None:
        exc = _validation_error(TaskUpdateRequest, {"description": "x" * 2001})
        ctx = validation_error_to_context(exc)

        assert ctx.category == ErrorCategory.VALIDATION
        assert ctx.details["field"] == "description"
        assert ctx.code == "VALIDATION_FIELD_DESCRIPTION"
        assert ctx.display_message == "Description must be at most 2000 characters"
        assert ctx.to_client_dict()["message"] == "Description must be at most 2000 characters"
        _assert_no_pydantic_jargon(ctx.display_message, "TaskUpdateRequest")

    def test_model_level_error_falls_back_to_body_field(self) -> None:
        exc = _validation_error(GoalCreateRequest, {"title": "G", "target_date": "2020-01-01"})
        ctx = validation_error_to_context(exc)

        assert ctx.details["field"] == "body"
        assert ctx.code == "VALIDATION_FIELD_BODY"
        assert ctx.display_message == "Target date must be in the future"
        _assert_no_pydantic_jargon(ctx.display_message, "GoalCreateRequest")


@pytest.mark.asyncio
class TestBodyParsersReturnPlainUserMessage:
    async def test_parse_json_body_and_parse_body_and_parse_form_body(self) -> None:
        from starlette.datastructures import FormData

        json_req = MagicMock()
        json_req.headers = {"content-type": "application/json"}
        json_req.body = AsyncMock(return_value=json.dumps({"title": ""}).encode())

        r_json = await parse_json_body(json_req, TaskCreateRequest)
        r_body = await parse_body(json_req, TaskCreateRequest)

        form_req = MagicMock()
        form_req.headers = {"content-type": "application/x-www-form-urlencoded"}
        form_req.form = AsyncMock(return_value=FormData([("title", ""), ("due_date", "bad")]))
        r_form = await parse_form_body(form_req, TaskCreateRequest)

        for res in (r_json, r_body):
            assert res.is_error
            err = res.expect_error()
            assert err.display_message == "Title is required"
            assert err.to_client_dict()["message"] == "Title is required"
            _assert_no_pydantic_jargon(err.display_message, "TaskCreateRequest")

        assert r_form.is_error
        form_err = r_form.expect_error()
        assert form_err.display_message == "Title is required; Due date must be a valid date"
        _assert_no_pydantic_jargon(form_err.display_message, "TaskCreateRequest")


# ============================================================================
# Activity form refusal banners — plain English + 375px wrap classes
# ============================================================================


class TestActivityFormRefusalBanner:
    def _post_form(self, client: TestClient, path: str, data: dict[str, str]):
        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)
        return client.post(
            path,
            data=data,
            headers={CSRF_HEADER_NAME: token, "HX-Request": "true"},
            follow_redirects=False,
        )

    def test_task_form_refusals_render_plain_english_banner_at_400(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "adapters.inbound.activity_ui_factory.require_authenticated_user", _fake_auth
        )
        app, rt = fast_app(pico=False, default_hdrs=False)
        tasks_svc = MagicMock()
        tasks_svc.create_task = AsyncMock()
        backend = MagicMock()
        backend.fetch_entity_connections = AsyncMock(return_value={})
        create_tasks_ui_routes(rt, tasks_svc, backend, MagicMock(), MagicMock())
        client = TestClient(app)

        empty_title = self._post_form(client, "/tasks/create", {"title": ""})
        past_due = self._post_form(
            client, "/tasks/create", {"title": "Ship PR", "due_date": "2020-01-01"}
        )
        bad_priority = self._post_form(
            client, "/tasks/create", {"title": "Ship PR", "priority": "bogus"}
        )

        assert empty_title.status_code == 400
        empty_banner = _alert_banner_html(empty_title.text)
        assert "Title is required" in empty_banner
        _assert_no_pydantic_jargon(empty_banner, "TaskCreateRequest")

        assert past_due.status_code == 400
        past_banner = _alert_banner_html(past_due.text)
        assert "Due date: Date cannot be in the past" in past_banner
        _assert_no_pydantic_jargon(past_banner, "TaskCreateRequest")

        assert bad_priority.status_code == 400
        priority_banner = _alert_banner_html(bad_priority.text)
        assert "Priority must be" in priority_banner
        _assert_no_pydantic_jargon(priority_banner, "TaskCreateRequest")
        tasks_svc.create_task.assert_not_awaited()

    def test_goal_and_event_model_validator_refusals_render_plain_english(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "adapters.inbound.activity_ui_factory.require_authenticated_user", _fake_auth
        )
        app, rt = fast_app(pico=False, default_hdrs=False)
        goals_svc = MagicMock()
        goals_svc.create_goal = AsyncMock()
        events_svc = MagicMock()
        events_svc.create_event = AsyncMock()
        backend = MagicMock()
        backend.fetch_entity_connections = AsyncMock(return_value={})
        create_goals_ui_routes(rt, goals_svc, backend)
        create_events_ui_routes(rt, events_svc, backend, MagicMock(), MagicMock())
        client = TestClient(app)

        goal_resp = self._post_form(
            client, "/goals/create", {"title": "Run", "target_date": "2020-01-01"}
        )
        event_resp = self._post_form(
            client,
            "/events/create",
            {
                "title": "Standup",
                "event_date": "2099-01-05",
                "start_time": "09:00",
                "end_time": "10:00",
                "is_online": "true",
            },
        )

        assert goal_resp.status_code == 400
        goal_banner = _alert_banner_html(goal_resp.text)
        assert "Target date must be in the future" in goal_banner
        _assert_no_pydantic_jargon(goal_banner, "GoalCreateRequest")

        assert event_resp.status_code == 400
        event_banner = _alert_banner_html(event_resp.text)
        assert "URL is required for online events" in event_banner
        _assert_no_pydantic_jargon(event_banner, "EventCreateRequest")

    def test_error_banner_has_flex_shrink_and_word_wrap_classes(self) -> None:
        banner_html = to_xml(render_error_banner("A" * 120))
        inline_html = to_xml(render_inline_error("B" * 120))

        assert "min-w-0" in banner_html
        assert "flex-1" in banner_html
        assert "shrink-0" in banner_html
        assert "break-words" in banner_html
        assert "break-words" in inline_html


# ============================================================================
# Choice refusal toasts — X-Toast-Message + JSON message
# ============================================================================


class TestChoiceRefusalToasts:
    def _make_client(self, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, MagicMock]:
        app, rt = fast_app(pico=False, default_hdrs=False)
        monkeypatch.setattr("adapters.inbound.auth.session.get_current_user", _fake_auth)

        choices = MagicMock()
        choices.verify_ownership = AsyncMock(return_value=Result.ok(True))
        choices.add_option = AsyncMock()
        choices.make_decision = AsyncMock()
        choices.evaluate_choice_outcome = AsyncMock()
        choices.add_review = AsyncMock()
        choices.link_choice_to_principle = AsyncMock()
        goals = MagicMock()
        principles = MagicMock()
        principles.verify_ownership = AsyncMock(return_value=Result.ok(True))

        create_choices_api_routes(
            rt, choices, goals, principles, connection_fetch_backend=FakePageLinks()
        )
        return TestClient(app), choices

    def _post(self, client: TestClient, path: str, payload: dict[str, object]):
        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)
        return client.post(path, json=payload, headers={CSRF_HEADER_NAME: token})

    @pytest.mark.parametrize(
        ("path", "payload", "expected_toast", "forbidden_model"),
        [
            (
                f"/api/choices/{_CHOICE_UID}/options",
                {"title": ""},
                "Title is required",
                "ChoiceOptionRequest",
            ),
            (
                f"/api/choices/{_CHOICE_UID}/decide",
                {"selected_option_uid": ""},
                "Selected option UID is required",
                "ChoiceDecisionRequest",
            ),
            (
                f"/api/choices/{_CHOICE_UID}/outcome",
                {"satisfaction_score": 99, "actual_outcome": "Went well"},
                "Satisfaction score must be at most 5",
                "ChoiceEvaluationRequest",
            ),
            (
                f"/api/choices/{_CHOICE_UID}/principles",
                {"principle_uid": "principle_1", "relation": "bogus"},
                "Relation must be 'informed_by' or 'went_against'",
                "ChoicePrincipleLinkRequest",
            ),
            (
                f"/api/choices/{_CHOICE_UID}/reviews",
                {"note": "   "},
                "Note is required",
                "ChoiceReviewRequest",
            ),
            (
                f"/api/choices/{_CHOICE_UID}/reviews",
                {"note": "PRIVATE-WORDS\x00bad"},
                "Note: a note holds no NUL character",
                "ChoiceReviewRequest",
            ),
        ],
    )
    def test_choice_doors_send_plain_english_toast_at_400(
        self,
        monkeypatch: pytest.MonkeyPatch,
        path: str,
        payload: dict[str, object],
        expected_toast: str,
        forbidden_model: str,
    ) -> None:
        client, _ = self._make_client(monkeypatch)

        response = self._post(client, path, payload)

        assert response.status_code == 400
        toast = response.headers["X-Toast-Message"]
        body = response.json()
        assert response.headers["X-Toast-Type"] == "error"
        assert toast == expected_toast
        assert body["category"] == "validation"
        assert body["message"] == expected_toast
        _assert_no_pydantic_jargon(toast, forbidden_model, "PRIVATE-WORDS")
        _assert_no_pydantic_jargon(body["message"], forbidden_model, "PRIVATE-WORDS")


# ============================================================================
# Sibling ValidationError boundaries across adapters/inbound
# ============================================================================


class TestSiblingValidationBoundaries:
    def _post_json(self, client: TestClient, path: str, payload: dict[str, object]):
        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)
        return client.post(path, json=payload, headers={CSRF_HEADER_NAME: token})

    def test_form_submissions_submit_and_share_use_plain_english(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app, rt = fast_app(pico=False, default_hdrs=False)
        monkeypatch.setattr(
            "adapters.inbound.form_submissions_api.require_authenticated_user", _fake_auth
        )
        service = MagicMock()
        service.submit_form = AsyncMock()
        service.share_submission = AsyncMock()
        create_form_submissions_api_routes(rt, service)
        client = TestClient(app)

        submit_resp = self._post_json(
            client, "/api/form-submissions/submit", {"form_data": {"q1": "a"}}
        )
        share_resp = self._post_json(
            client, "/api/form-submissions/share", {"group_uid": "group_1"}
        )

        assert submit_resp.status_code == 400
        assert submit_resp.json()["message"] == "Form template UID is required"
        assert submit_resp.headers["X-Toast-Message"] == "Form template UID is required"
        _assert_no_pydantic_jargon(submit_resp.text, "FormSubmissionCreateRequest")

        assert share_resp.status_code == 400
        assert share_resp.json()["message"] == "UID is required"
        assert share_resp.headers["X-Toast-Message"] == "UID is required"
        _assert_no_pydantic_jargon(share_resp.text, "FormSubmissionShareRequest")

    def test_form_submissions_deeply_nested_json_returns_400_not_500(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``RecursionError`` raised by ``json.loads`` on excessively nested JSON
        surfaces as a validation 400, not a 500."""
        app, rt = fast_app(pico=False, default_hdrs=False)
        monkeypatch.setattr(
            "adapters.inbound.form_submissions_api.require_authenticated_user", _fake_auth
        )

        monkeypatch.setattr(
            "adapters.inbound.form_helpers.read_json_body",
            AsyncMock(side_effect=RecursionError("maximum recursion depth exceeded")),
        )
        service = MagicMock()
        service.submit_form = AsyncMock()
        service.share_submission = AsyncMock()
        create_form_submissions_api_routes(rt, service)
        client = TestClient(app, raise_server_exceptions=False)

        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)
        headers = {
            CSRF_HEADER_NAME: token,
            "content-type": "application/json; charset=utf-8",
        }

        submit_resp = client.post(
            "/api/form-submissions/submit", content=b'{"a":1}', headers=headers
        )
        share_resp = client.post("/api/form-submissions/share", content=b'{"a":1}', headers=headers)

        assert submit_resp.status_code == 400
        assert submit_resp.json()["category"] == "validation"
        assert submit_resp.json()["message"] == "Invalid JSON body"
        service.submit_form.assert_not_awaited()

        assert share_resp.status_code == 400
        assert share_resp.json()["category"] == "validation"
        assert share_resp.json()["message"] == "Invalid JSON body"
        service.share_submission.assert_not_awaited()

    def test_form_submissions_multipart_with_form_csrf_returns_400_not_500(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A multipart post carrying its CSRF token in a form field consumes
        Starlette's stream during CSRF check; JSON-only doors reject it as 400."""
        app, rt = fast_app(pico=False, default_hdrs=False)
        monkeypatch.setattr(
            "adapters.inbound.form_submissions_api.require_authenticated_user", _fake_auth
        )
        service = MagicMock()
        service.submit_form = AsyncMock()
        service.share_submission = AsyncMock()
        create_form_submissions_api_routes(rt, service)
        client = TestClient(app, raise_server_exceptions=False)

        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)

        submit_resp = client.post(
            "/api/form-submissions/submit",
            files={"csrf_token": (None, token), "title": (None, "Hello")},
        )
        share_resp = client.post(
            "/api/form-submissions/share",
            files={"csrf_token": (None, token), "uid": (None, "sub_1")},
        )

        assert submit_resp.status_code == 400
        assert submit_resp.json()["category"] == "validation"
        assert submit_resp.json()["message"] == "Invalid JSON body"
        service.submit_form.assert_not_awaited()

        assert share_resp.status_code == 400
        assert share_resp.json()["category"] == "validation"
        assert share_resp.json()["message"] == "Invalid JSON body"
        service.share_submission.assert_not_awaited()

    def test_device_enroll_and_vault_sync_and_chunks_regenerate_use_plain_english(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _allow_all(_required: object) -> bool:
            return True

        def _fake_admin(_request: object) -> str:
            return "user_admin"

        app, rt = fast_app(pico=False, default_hdrs=False)
        admin_user = MagicMock()
        admin_user.uid = "user_admin"
        admin_user.role = UserRole.ADMIN
        admin_user.has_permission = _allow_all
        user_service = MagicMock()
        user_service.get_user = AsyncMock(return_value=Result.ok(admin_user))
        user_service.enroll_device = AsyncMock()

        monkeypatch.setattr("adapters.inbound.auth.session.get_current_user", _fake_admin)
        create_device_routes(app, rt, user_service)
        create_vault_routes(rt, MagicMock(), user_service=user_service)
        create_ingestion_api_routes(
            rt, MagicMock(), user_service=user_service, batch_chunking_service=MagicMock()
        )
        client = TestClient(app)

        enroll_resp = client.post("/api/devices/enroll", json={"code": "X"})
        vault_resp = self._post_json(client, "/api/vault/sync/content", {"force": ["bad"]})
        chunks_resp = self._post_json(client, "/api/chunks/regenerate", {"force": ["bad"]})

        assert enroll_resp.status_code == 400
        assert enroll_resp.json()["message"] == "Device pubkey is required; Device name is required"
        _assert_no_pydantic_jargon(enroll_resp.text, "DeviceEnrollRequest")

        assert vault_resp.status_code == 400
        assert vault_resp.json()["message"] == "Force must be true or false"
        _assert_no_pydantic_jargon(vault_resp.text, "ContentVaultSyncRequest")

        assert chunks_resp.status_code == 400
        assert chunks_resp.json()["message"] == "Force must be true or false"
        _assert_no_pydantic_jargon(chunks_resp.text, "RegenerateChunksRequest")
