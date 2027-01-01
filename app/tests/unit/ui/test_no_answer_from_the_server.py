"""The markup half of a send that gets no answer from the server, plus mobile touch targets.

``static/js/skuel.js`` says it on the page and hides the refusal or status note of an
earlier send (``tests/js/no-answer.test.js``). Held here: the container that shows the
toast, the inline ``after-request`` handlers, the ``role="alert"`` / ``role="status"``
markup across the refusal and save surfaces, and 44px mobile touch targets on the
Analytics result card and Choice review fold summaries.
"""

import re
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import Div, fast_app, to_xml
from starlette.middleware.sessions import SessionMiddleware
from starlette.testclient import TestClient

import adapters.inbound.device_routes as device_routes_mod
import adapters.inbound.journals_routes as journals_routes_mod
import adapters.inbound.settings_routes as settings_routes_mod
import adapters.inbound.teaching_api as teaching_api_mod
from adapters.inbound.activity_reports_ui import _status_note
from adapters.inbound.activity_ui_factory import _bare_banner
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CSRFMiddleware
from adapters.inbound.device_routes import _devices_error, create_device_routes
from adapters.inbound.teaching_ui import _new_group_modal
from core.models.analytics.analytics import AnalyticsSummary
from core.models.choice.choice import Choice, ChoiceReview
from core.models.enums import AnalyticsDomain, EntityType, Priority
from core.utils.result_simplified import Errors, Result
from ui.activities.choices_views import REVIEWS_SHOWN, ReviewsSection
from ui.analytics.dashboard import render_analytics_result
from ui.askesis.chat import _composer_form
from ui.calendar.components import reschedule_form
from ui.journals import _Composer
from ui.layouts.base_page import BasePage
from ui.self_checkin import render_checkin_results
from ui.settings.account import render_account_card
from ui.teaching.forms import render_waiting_actions


def _fake_user(_request: object) -> str:
    return "user_x"


def _fake_teacher(_request: object) -> str:
    return "teacher_1"


def _allow_all_roles(_role: object) -> bool:
    return True


def _csrf_client(app: object) -> tuple[TestClient, dict[str, str]]:
    """Build a TestClient with Session + CSRF middleware and a matching token."""
    app.add_middleware(CSRFMiddleware, secret_key="test-secret")  # type: ignore[attr-defined]
    app.add_middleware(SessionMiddleware, secret_key="test-secret")  # type: ignore[attr-defined]
    client = TestClient(app)  # type: ignore[arg-type]
    client.cookies.set(CSRF_COOKIE_NAME, "test-csrf-token")
    return client, {CSRF_HEADER_NAME: "test-csrf-token"}


def _after_request(html: str) -> str:
    found = re.search(r'hx-on(?:::|--)after-request="([^"]*)"', html)
    assert found is not None
    return found.group(1)


def test_the_toast_is_above_every_modal() -> None:
    html = to_xml(BasePage(Div("content"), title="A page"))

    container = re.search(r'<div[^>]*x-data="toastManager"[^>]*>', html)
    assert container is not None
    assert "z-9999" in container.group(0)


@pytest.mark.parametrize(
    "composer",
    [_composer_form([], {}), _Composer("A title", "general")],
    ids=["askesis", "journals"],
)
def test_a_composer_empties_its_text_only_when_an_answer_came(composer: object) -> None:
    handler = _after_request(to_xml(composer))

    condition, separator, _ = handler.partition(".value='';")
    assert separator
    assert "event.detail.xhr.status" in condition


def test_the_new_group_form_writes_no_failure_of_its_own() -> None:
    handler = _after_request(to_xml(_new_group_modal()))

    assert re.search(r"event\.detail\.xhr\.status \? 'Failed to create group: .* : ''}$", handler)


def test_a_refused_reschedule_is_an_alert() -> None:
    """``role="alert"`` is what the script hides when the next send gets no answer."""
    refused = reschedule_form(
        "event-1", with_time=True, date_value="2027-01-04", error="Choose an earlier start time"
    )

    assert re.search(r'<p[^>]*role="alert"[^>]*>Choose an earlier start time</p>', to_xml(refused))


# ---------------------------------------------------------------------------
# Seven refusal surfaces + stale "Saved" notices carry role="alert" / role="status"
# ---------------------------------------------------------------------------


def test_dual_track_refusals_carry_role_alert() -> None:
    bare = to_xml(_bare_banner("Could not assess"))
    assert re.match(r'^<div[^>]*role="alert"', bare)

    checkin_html = to_xml(render_checkin_results([], ["Productivity: unavailable"], {}))
    assert re.search(
        r'<div[^>]*role="alert"[^>]*>.*Productivity: unavailable', checkin_html, re.DOTALL
    )


def test_devices_refusals_carry_role_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    assert re.search(
        r'<p[^>]*role="alert"[^>]*>Failed to revoke', to_xml(_devices_error("Failed to revoke"))
    )

    app, rt = fast_app(pico=False, default_hdrs=False)
    monkeypatch.setattr(device_routes_mod, "require_authenticated_user", _fake_user)
    user_service = MagicMock()
    user_service.create_device_pairing_code = AsyncMock(
        return_value=Result.fail(Errors.database("mint", "boom"))
    )
    create_device_routes(app, rt, user_service)
    client, headers = _csrf_client(app)
    resp = client.post("/settings/devices/pairing-code", headers=headers)
    assert resp.status_code == 200
    assert re.search(r'<p[^>]*role="alert"[^>]*>Failed to generate a pairing code\.</p>', resp.text)


def test_journal_start_and_note_save_carry_alert_and_saved_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, rt = fast_app(pico=False, default_hdrs=False)
    monkeypatch.setattr(journals_routes_mod, "require_authenticated_user", _fake_user)
    entry = MagicMock()
    entry.is_periodic_note.return_value = True
    user_entry_service = MagicMock()
    user_entry_service.get_entry = AsyncMock(return_value=Result.ok(entry))
    user_entry_service.update_entry = AsyncMock(
        return_value=Result.fail(Errors.database("save", "db down"))
    )
    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=Result.fail(Errors.not_found("user")))
    services = MagicMock()
    services.journal = None
    services.user_entry = user_entry_service
    services.user = user_service
    journals_routes_mod.create_journals_routes(rt, services)
    client, headers = _csrf_client(app)

    start_resp = client.post("/journals/start", data={"raw_entry": "hello"}, headers=headers)
    assert start_resp.status_code == 200
    assert 'id="start-status"' in start_resp.text
    assert 'role="alert"' in start_resp.text

    note_fail = client.post("/journals/ue_1/note", data={"content": "hello"}, headers=headers)
    assert note_fail.status_code == 200
    fail_tag = re.search(r"<p[^>]*>Could not save</p>", note_fail.text)
    assert fail_tag is not None
    assert 'id="note-save-status"' in fail_tag.group(0)
    assert 'role="alert"' in fail_tag.group(0)

    user_entry_service.update_entry = AsyncMock(return_value=Result.ok(entry))
    note_ok = client.post("/journals/ue_1/note", data={"content": "hello"}, headers=headers)
    assert note_ok.status_code == 200
    ok_tag = re.search(r"<p[^>]*>Saved[^<]*</p>", note_ok.text)
    assert ok_tag is not None
    assert 'id="note-save-status"' in ok_tag.group(0)
    assert 'role="status"' in ok_tag.group(0)


def test_teaching_review_refusals_carry_role_alert_and_approve_is_a_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waiting_html = to_xml(render_waiting_actions("ue_1", "review-result-ue_1"))
    assert re.search(r'<form[^>]*hx-post="/api/teaching/review/ue_1/approve"', waiting_html)

    app, rt = fast_app(pico=False, default_hdrs=False)
    import adapters.inbound.auth.roles as roles_mod

    monkeypatch.setattr(roles_mod, "require_authenticated_user", _fake_teacher)
    teacher = MagicMock()
    teacher.uid = "teacher_1"
    teacher.has_permission = _allow_all_roles
    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=Result.ok(teacher))

    teacher_review = MagicMock()
    teacher_review.submit_report = AsyncMock(
        return_value=Result.fail(Errors.business("submit", "Entry already reviewed"))
    )
    teacher_review.request_revision = AsyncMock(
        return_value=Result.fail(Errors.business("rev", "No exercise linked"))
    )
    teacher_review.approve_report = AsyncMock(
        return_value=Result.fail(Errors.business("approve", "Cannot approve"))
    )
    teaching_api_mod.create_teaching_api_routes(
        rt,
        teacher_review_service=teacher_review,
        user_service=user_service,
        exercises_service=MagicMock(),
    )
    client, headers = _csrf_client(app)

    report_resp = client.post("/api/teaching/review/ue_1/report", headers=headers)
    assert 'role="alert"' in report_resp.text

    rev_resp = client.post(
        "/api/teaching/review/ue_1/revision",
        data={"instructions": "Fix step 2", "fp_count": "0"},
        headers=headers,
    )
    assert 'role="alert"' in rev_resp.text

    approve_resp = client.post("/api/teaching/review/ue_1/approve", headers=headers)
    assert 'role="alert"' in approve_resp.text


def test_settings_save_refusal_and_account_saved_carry_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, rt = fast_app(pico=False, default_hdrs=False)
    monkeypatch.setattr(settings_routes_mod, "require_authenticated_user", _fake_user)
    services = MagicMock()
    services.user.update_preferences = AsyncMock(
        return_value=Result.fail(Errors.database("prefs", "db down"))
    )
    settings_routes_mod.create_settings_routes(rt, services)
    client, headers = _csrf_client(app)
    resp = client.post(
        "/settings/save",
        data={
            "learning_level": "intermediate",
            "preferred_time_of_day": "morning",
            "available_minutes_daily": "60",
            "reminder_minutes_before": "15",
            "daily_summary_time": "09:00",
            "theme": "light",
            "language": "en",
            "timezone": "",
            "weekly_task_goal": "10",
            "daily_habit_goal": "3",
            "monthly_learning_hours": "20",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert 'role="alert"' in resp.text

    account_html = to_xml(render_account_card("Mike", saved=True))
    assert re.search(r'<p[^>]*role="status"[^>]*>Saved</p>', account_html)

    assert 'role="alert"' in to_xml(_status_note("Wait an hour", ok=False))
    assert 'role="status"' in to_xml(_status_note("Saved.", ok=True))


# ---------------------------------------------------------------------------
# Mobile 44px touch targets
# ---------------------------------------------------------------------------


def test_analytics_result_card_controls_meet_44px_mobile_touch_target() -> None:
    report = AnalyticsSummary(
        uid="an_1",
        user_uid="user_x",
        analytics_domain=AnalyticsDomain.TASKS,
        period_start=date(2026, 12, 25),
        period_end=date(2027, 1, 1),
        title="Weekly Tasks Analytics",
        generated_at=datetime(2027, 1, 1, 10, 0, tzinfo=UTC),
        metrics={},
        markdown_content="# Report",
    )
    html = to_xml(render_analytics_result(report))
    md_btn = re.search(r"<button[^>]*>View as Markdown</button>", html)
    dl_link = re.search(r"<a[^>]*>Download \.md</a>", html)
    assert md_btn is not None and "min-h-11" in md_btn.group(0)
    assert dl_link is not None and "min-h-11" in dl_link.group(0)


def test_choice_earlier_reviews_summary_meets_44px_mobile_touch_target() -> None:
    now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    choice = Choice(
        uid="ch_1",
        user_uid="user_x",
        title="Routine",
        entity_type=EntityType.CHOICE,
        priority=Priority.MEDIUM,
        reviews=tuple(
            ChoiceReview(reviewed_at=now - timedelta(days=i), note=f"n{i}")
            for i in range(REVIEWS_SHOWN + 2)
        ),
    )
    html = to_xml(ReviewsSection(choice))
    summary = re.search(r"<summary[^>]*>Show 2 earlier reviews</summary>", html)
    assert summary is not None
    assert "min-h-[44px]" in summary.group(0)
