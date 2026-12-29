"""Route tests for the Today surface — the day view.

Covers the endpoints registered by ``create_today_routes``:
- GET  /today                              — authed vs. 401, 500-on-context-error
- GET  /today/{date_str}                    — day-lens nav, bad date → today
- POST /today/tasks/quick-add              — C6: scheduled-only create, HX-Redirect
- POST /today/tasks/{uid}/defer            — source-aware (day|triage), view-date-anchored
  (C7): field selection per surface, fresh-membership guard, refusals, HX-Redirect

Completing a task is not a Today route (the day's TaskCard posts to the one
door, ``POST /api/tasks/{uid}/status``).

No Neo4j required: services are mocked. BasePage is monkey-patched to an
async identity stub so we can inspect what the route hands it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastcore.xml import to_xml
from starlette.exceptions import HTTPException

from core.models.enums import EntityStatus
from core.models.event.calendar_models import CalendarItem, CalendarItemType
from core.models.task.task_update_intent import TaskUpdateIntent
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.fixtures.csrf import attach_csrf
from tests.helpers.route_collector import RegisteredHandlers, route_collector
from tests.helpers.seed_uids import seed_user_uid


def _today() -> date:
    """Today as the routes read it — in the current zone (outside a request, the default)."""
    return today_in(current_zone())


def _make_request(
    user_uid: str | None = seed_user_uid("mike"),
    form: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    method: str = "POST",
    csrf: bool = True,
) -> Any:
    """Build a minimal request-like object for session-backed auth.

    Carries ``method`` because the POST routes are ``@csrf_protected`` and the
    wrapper reads ``request.method``. The stub carries a real minted CSRF
    cookie+header pair (attach_csrf), so verification runs for real before
    the 401/404/204 assertions below. ``csrf=False`` leaves the stub without either —
    for ``TestCsrfProtection``'s tokenless 403 assertions.
    """
    session = {"user_uid": user_uid} if user_uid is not None else {}
    form_data = form or {}

    async def _form() -> dict[str, str]:
        return form_data

    request = SimpleNamespace(
        method=method,
        session=session,
        url=SimpleNamespace(path="/today"),
        query_params=query or {},
        form=_form,
        cookies={},
        headers={},
    )
    return attach_csrf(request) if csrf else request


def _make_task(
    uid: str = "task.001",
    due: date | None = None,
    scheduled: date | None = None,
    status: EntityStatus = EntityStatus.ACTIVE,
    recurrence_end: date | None = None,
) -> Any:
    """Build a mock Task with the minimal surface the routes read.

    The defer guard reads due/scheduled/status/recurrence_end_date off the
    FRESH task — set them explicitly so MagicMock auto-attributes (always
    truthy) can't satisfy the membership predicate by accident.
    """
    t = MagicMock()
    t.uid = uid
    t.user_uid = seed_user_uid("mike")
    t.title = "Ship Today surface"
    t.description = "Translate handoff into production."
    t.due_date = due
    t.scheduled_date = scheduled
    t.status = status
    t.recurrence_end_date = recurrence_end
    return t


def _habit_chip(day: str = "2027-04-23") -> CalendarItem:
    return CalendarItem(
        uid="habit-h1",
        source_uid="h1",
        item_type=CalendarItemType.HABIT,
        title="Meditate",
        start_time=datetime.fromisoformat(f"{day}T09:00"),
        end_time=datetime.fromisoformat(f"{day}T09:20"),
        occurrence_data={"date": day, "status": "pending"},
    )


@pytest.fixture
def mock_services() -> Any:
    services = MagicMock()

    services.tasks = MagicMock()
    services.tasks.core = MagicMock()
    services.tasks.core.verify_ownership = AsyncMock(return_value=Result.ok(_make_task()))
    services.tasks.core.create_task = AsyncMock(return_value=Result.ok(_make_task()))
    services.tasks.get_task = AsyncMock(return_value=Result.ok(_make_task()))
    services.tasks.update_task = AsyncMock(return_value=Result.ok(_make_task()))

    services.calendar = MagicMock()
    services.calendar.habit_items_for_day = AsyncMock(return_value=Result.ok([_habit_chip()]))

    services.today_orchestrator = MagicMock()
    services.today_orchestrator.build_context = AsyncMock(
        return_value=Result.ok(
            {
                "today_iso": "2027-04-23",
                "date_label": "Saturday · April 23",
                "heading": "Today",
                "is_today": True,
                "can_quick_add": True,
                "overdue": [],
                "tasks": [],
                "events": [],
                "habits": [],
                "milestones": [],
                "choices": [],
            }
        )
    )
    return services


@pytest.fixture
def handlers(mock_services: Any, monkeypatch: pytest.MonkeyPatch) -> RegisteredHandlers:
    """Register /today routes and return path → handler."""

    def fake_base_page(**kwargs: Any) -> dict[str, Any]:
        return {"__base_page__": True, **kwargs}

    import ui.patterns.sidebar as sidebar_module

    monkeypatch.setattr(sidebar_module, "BasePage", fake_base_page)

    from adapters.inbound.today_routes import create_today_routes

    rt, registered = route_collector()

    create_today_routes(rt, mock_services)
    return registered


# ============================================================================
# GET /today
# ============================================================================


class TestTodayPage:
    async def test_unauthenticated_raises_401(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(user_uid=None)
        with pytest.raises(HTTPException) as exc:
            await handlers["/today", "GET"](request=request)
        assert exc.value.status_code == 401

    async def test_authenticated_renders_page(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        request = _make_request()
        response = await handlers["/today", "GET"](request=request)
        assert response["__base_page__"] is True
        assert response["title"] == "Today"
        # Every Tasks+ page lights the Tasks+ door by its section key.
        assert response["active_page"] == "activity"
        mock_services.today_orchestrator.build_context.assert_awaited_once_with(
            seed_user_uid("mike")
        )

    async def test_context_error_returns_500(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        mock_services.today_orchestrator.build_context = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="build_today_context", message="boom")
            )
        )
        request = _make_request()
        response = await handlers["/today", "GET"](request=request)
        assert response.status_code == 500


class TestTodayDatedPage:
    async def test_valid_date_builds_context_for_that_day(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        from datetime import date

        request = _make_request()
        response = await handlers["/today/{date_str}", "GET"](
            request=request, date_str="2026-07-21"
        )
        assert response["__base_page__"] is True
        # Every Tasks+ page lights the Tasks+ door by its section key.
        assert response["active_page"] == "activity"
        mock_services.today_orchestrator.build_context.assert_awaited_once_with(
            seed_user_uid("mike"), date(2026, 7, 21)
        )

    async def test_bad_date_degrades_to_today(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        request = _make_request()
        response = await handlers["/today/{date_str}", "GET"](
            request=request, date_str="not-a-date"
        )
        assert response["__base_page__"] is True
        # Unparseable → current day rather than 404.
        mock_services.today_orchestrator.build_context.assert_awaited_once_with(
            seed_user_uid("mike"), _today()
        )

    async def test_unauthenticated_raises_401(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(user_uid=None)
        with pytest.raises(HTTPException) as exc:
            await handlers["/today/{date_str}", "GET"](request=request, date_str="2026-07-21")
        assert exc.value.status_code == 401


# ============================================================================
# GET /today/{date_str}/habits
# ============================================================================


class TestTodayHabitsFragment:
    """The ``calendar-refresh`` re-fetch: the same container shape the page
    renders, built from one calendar read for the requested day."""

    async def test_unauthenticated_raises_401(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(user_uid=None, method="GET")
        with pytest.raises(HTTPException) as exc:
            await handlers["/today/{date_str}/habits", "GET"](
                request=request, date_str="2027-04-23"
            )
        assert exc.value.status_code == 401

    async def test_renders_the_days_chips_with_the_listener(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        request = _make_request(method="GET")
        fragment = await handlers["/today/{date_str}/habits", "GET"](
            request=request, date_str="2027-04-23"
        )
        html = to_xml(fragment)
        assert 'id="day-habits"' in html
        assert "Meditate" in html
        # The swapped-in container keeps listening, so a second completion refreshes too.
        assert 'hx-trigger="calendar-refresh from:body"' in html
        assert 'hx-get="/today/2027-04-23/habits"' in html
        mock_services.calendar.habit_items_for_day.assert_awaited_once_with(
            seed_user_uid("mike"), date(2027, 4, 23)
        )

    async def test_bad_date_returns_400(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(method="GET")
        response = await handlers["/today/{date_str}/habits", "GET"](
            request=request, date_str="not-a-date"
        )
        assert response.status_code == 400

    async def test_calendar_read_failure_returns_500(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        mock_services.calendar.habit_items_for_day = AsyncMock(
            return_value=Result.fail(Errors.database(operation="habits", message="boom"))
        )
        request = _make_request(method="GET")
        response = await handlers["/today/{date_str}/habits", "GET"](
            request=request, date_str="2027-04-23"
        )
        # A 5xx is not swapped by HTMX: the page's chips stay put, listener included.
        assert response.status_code == 500


# ============================================================================
# POST /today/tasks/quick-add
# ============================================================================


class TestTaskQuickAdd:
    """C6: day-lens quick-add — scheduled_date only, no due_date, past refused."""

    async def test_unauthenticated_raises_401(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(
            user_uid=None, form={"title": "x", "view_date": _today().isoformat()}
        )
        with pytest.raises(HTTPException) as exc:
            await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert exc.value.status_code == 401

    async def test_creates_task_scheduled_on_view_date_without_due(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        view = _today() + timedelta(days=5)
        request = _make_request(form={"title": "  Draft memo  ", "view_date": view.isoformat()})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 204
        # HX-Redirect reloads the day's lens so the new work chip renders.
        assert response.headers["HX-Redirect"] == f"/today/{view.isoformat()}"
        call = mock_services.tasks.core.create_task.await_args
        req = call.args[0]
        assert req.title == "Draft memo"  # trimmed
        assert req.scheduled_date == view
        assert req.due_date is None  # a work chip, never a deadline
        assert req.status == EntityStatus.SCHEDULED
        assert call.args[1] == seed_user_uid("mike")

    async def test_today_is_allowed(self, handlers: RegisteredHandlers, mock_services: Any) -> None:
        request = _make_request(form={"title": "x", "view_date": _today().isoformat()})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 204

    async def test_blank_title_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        request = _make_request(form={"title": "   ", "view_date": _today().isoformat()})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 400
        mock_services.tasks.core.create_task.assert_not_called()

    async def test_past_view_date_refused_400(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """The affordance is hidden on past days; the POST is the backstop against
        a forged/stale past-date request."""
        past = _today() - timedelta(days=1)
        request = _make_request(form={"title": "late", "view_date": past.isoformat()})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 400
        mock_services.tasks.core.create_task.assert_not_called()

    @pytest.mark.parametrize("view_date", ["", "not-a-date", "2026-13-40"])
    async def test_bad_view_date_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any, view_date: str
    ) -> None:
        request = _make_request(form={"title": "x", "view_date": view_date})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 400
        mock_services.tasks.core.create_task.assert_not_called()

    async def test_create_failure_returns_500(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        mock_services.tasks.core.create_task = AsyncMock(
            return_value=Result.fail(Errors.database(operation="create_task", message="boom"))
        )
        view = _today() + timedelta(days=1)
        request = _make_request(form={"title": "x", "view_date": view.isoformat()})
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 500


# ============================================================================
# POST /today/tasks/{uid}/defer
# ============================================================================


def _defer_form(
    span: str = "1d", source: str | None = "day", view_date: date | str | None = None
) -> dict[str, str]:
    """C7 defer form: span + source + view_date (view_date defaults to today)."""
    form = {"span": span}
    if source is not None:
        form["source"] = source
    if view_date is not None:
        form["view_date"] = view_date if isinstance(view_date, str) else view_date.isoformat()
    else:
        form["view_date"] = _today().isoformat()
    return form


class TestTaskDefer:
    """C7: source-aware, view-date-anchored defer with the full guard set."""

    # ---- field selection -----------------------------------------------------

    async def test_success_redirects_back_to_the_day(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """The day is server-rendered: a successful defer replies 204 with
        HX-Redirect to the day it was asked from, so the moved task leaves the
        list on the reload."""
        view = _today()
        mock_services.tasks.get_task = AsyncMock(return_value=Result.ok(_make_task(scheduled=view)))
        request = _make_request(form=_defer_form(span="1d", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        assert response.headers["HX-Redirect"] == f"/today/{view.isoformat()}"

    async def test_triage_defer_anchors_due_to_view_date_not_old_due(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """A 7-days-overdue 'Defer tomorrow' lands TOMORROW, never six-days-ago."""
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today - timedelta(days=7)))
        )
        request = _make_request(form=_defer_form(span="1d", source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[0] == "task.001"
        assert call.args[1] == TaskUpdateIntent(due_date=today + timedelta(days=1))

    async def test_triage_defer_1w_anchors_to_view_date(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today - timedelta(days=2)))
        )
        request = _make_request(form=_defer_form(span="1w", source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(due_date=today + timedelta(days=7))

    async def test_day_scheduled_only_moves_scheduled_never_invents_due(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """Ribbon defer of a scheduled-only task moves scheduled_date to
        view_date + span; due_date stays UNSET — no deadline is invented."""
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(return_value=Result.ok(_make_task(scheduled=view)))
        request = _make_request(form=_defer_form(span="1d", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(scheduled_date=view + timedelta(days=1))

    async def test_day_due_match_moves_due(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(return_value=Result.ok(_make_task(due=view)))
        request = _make_request(form=_defer_form(span="1w", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(due_date=view + timedelta(days=7))

    async def test_day_both_fields_match_moves_both(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=view, scheduled=view))
        )
        request = _make_request(form=_defer_form(span="1d", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(
            due_date=view + timedelta(days=1), scheduled_date=view + timedelta(days=1)
        )

    async def test_triage_defer_on_dual_membership_task_moves_only_due(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """Overdue AND scheduled today: triage speaks deadline language — the
        work date must NOT move (view-date matching alone would move it and
        bounce the task back into triage on refresh)."""
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today - timedelta(days=3), scheduled=today))
        )
        request = _make_request(form=_defer_form(span="1d", source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(due_date=today + timedelta(days=1))

    # ---- request validation ----------------------------------------------------

    async def test_invalid_span_returns_400(self, handlers: RegisteredHandlers) -> None:
        request = _make_request(form=_defer_form(span="forever"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400

    @pytest.mark.parametrize("source", [None, "", "drawer", "RIBBON"])
    async def test_missing_or_unknown_source_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any, source: str | None
    ) -> None:
        request = _make_request(form=_defer_form(source=source))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    @pytest.mark.parametrize("view_date", ["", "not-a-date", "2026-13-40"])
    async def test_missing_or_bad_view_date_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any, view_date: str
    ) -> None:
        request = _make_request(form=_defer_form(view_date=view_date))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    async def test_non_owner_returns_404(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        mock_services.tasks.core.verify_ownership = AsyncMock(
            return_value=Result.fail(Errors.not_found(resource="Task", identifier="task.999"))
        )
        request = _make_request(form=_defer_form())
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.999"
        )
        assert response.status_code == 404
        mock_services.tasks.update_task.assert_not_called()

    # ---- fresh-membership guard (server does not trust the label) --------------

    async def test_triage_defer_with_stale_view_date_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """A stale tab (yesterday's lens) must not anchor a deadline to an
        arbitrary day — triage requires view_date == the current day."""
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today - timedelta(days=7)))
        )
        request = _make_request(
            form=_defer_form(source="triage", view_date=today - timedelta(days=1))
        )
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    async def test_triage_defer_for_non_overdue_task_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """A forged 'triage' defer on a task with a future deadline is refused —
        the fresh task must satisfy triage's full membership predicate."""
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today + timedelta(days=3)))
        )
        request = _make_request(form=_defer_form(source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    @pytest.mark.parametrize("status", [EntityStatus.COMPLETED, EntityStatus.CANCELLED])
    @pytest.mark.parametrize("source", ["day", "triage"])
    async def test_task_finished_after_page_load_returns_400(
        self,
        handlers: RegisteredHandlers,
        mock_services: Any,
        source: str,
        status: EntityStatus,
    ) -> None:
        """A finished task's dates still pass the date checks — the shared
        status predicate must refuse the defer on EITHER surface. A cancelled
        task is finished, like a completed one."""
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(
                _make_task(
                    due=today - timedelta(days=2),
                    scheduled=today,
                    status=status,
                )
            )
        )
        request = _make_request(form=_defer_form(source=source))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    async def test_day_defer_with_no_field_match_returns_400(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """Defensive: a day card exists via a field match by construction;
        if the fresh task no longer matches the claimed view_date, refuse."""
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=view + timedelta(days=5)))
        )
        request = _make_request(form=_defer_form(source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    async def test_defer_at_date_max_boundary_returns_400_not_500(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """The day lens supports date.max (its nav arrows clamp there), so a
        day card can exist on the boundary day — view_date + span must be
        refused controlled, not raise OverflowError."""
        boundary = date.max
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(scheduled=boundary))
        )
        request = _make_request(form=_defer_form(span="1d", source="day", view_date=boundary))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        mock_services.tasks.update_task.assert_not_called()

    # ---- date-ordering refusals (C4's guard family) -----------------------------

    async def test_day_defer_pushing_scheduled_past_due_is_refused(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=view + timedelta(days=2), scheduled=view))
        )
        request = _make_request(form=_defer_form(span="1w", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        assert "deadline" in response.body.decode()
        mock_services.tasks.update_task.assert_not_called()

    async def test_day_defer_landing_scheduled_on_due_is_allowed(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        """Work ON the deadline day is legal — creation forbids only
        due < scheduled (strict), mirroring C4's `>` comparison."""
        view = date(2026, 8, 10)
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=view + timedelta(days=1), scheduled=view))
        )
        request = _make_request(form=_defer_form(span="1d", source="day", view_date=view))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 204
        call = mock_services.tasks.update_task.await_args
        assert call.args[1] == TaskUpdateIntent(scheduled_date=view + timedelta(days=1))

    @pytest.mark.parametrize("days_to_end", [1, 3])  # onto (==) and past (>)
    async def test_due_defer_onto_or_past_recurrence_end_is_refused(
        self, handlers: RegisteredHandlers, mock_services: Any, days_to_end: int
    ) -> None:
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(
                _make_task(
                    due=today - timedelta(days=1),
                    recurrence_end=today + timedelta(days=days_to_end),
                )
            )
        )
        # 1w defer → new due = today + 7, on/after both parametrized ends.
        request = _make_request(form=_defer_form(span="1w", source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 400
        assert "recurrence end" in response.body.decode()
        mock_services.tasks.update_task.assert_not_called()

    # ---- failure propagation ----------------------------------------------------

    async def test_update_failure_returns_500(
        self, handlers: RegisteredHandlers, mock_services: Any
    ) -> None:
        today = _today()
        mock_services.tasks.get_task = AsyncMock(
            return_value=Result.ok(_make_task(due=today - timedelta(days=1)))
        )
        mock_services.tasks.update_task = AsyncMock(
            return_value=Result.fail(Errors.database(operation="update_task", message="boom"))
        )
        request = _make_request(form=_defer_form(source="triage"))
        response = await handlers["/today/tasks/{uid}/defer", "POST"](
            request=request, uid="task.001"
        )
        assert response.status_code == 500


# ============================================================================
# CSRF protection (Finding 2 — Codex P2)
# ============================================================================


class TestCsrfProtection:
    """The mutating Today POST routes must reject tokenless requests when CSRF
    enforcement is on. Guards against the ``@csrf_protected`` decorator being
    dropped (the other tests carry a real minted pair via ``attach_csrf``)."""

    @pytest.mark.parametrize(
        "path",
        [
            "/today/tasks/{uid}/defer",
        ],
    )
    async def test_post_without_csrf_token_is_forbidden(
        self, handlers: RegisteredHandlers, path: str
    ) -> None:
        request = _make_request(csrf=False)  # authenticated, but no CSRF cookie/token
        response = await handlers[path, "POST"](request=request, uid="task.001")
        assert response.status_code == 403

    async def test_quick_add_without_csrf_token_is_forbidden(
        self, handlers: RegisteredHandlers
    ) -> None:
        # quick-add takes no uid path param — verify its own CSRF guard.
        request = _make_request(form={"title": "x", "view_date": _today().isoformat()}, csrf=False)
        response = await handlers["/today/tasks/quick-add", "POST"](request=request)
        assert response.status_code == 403
