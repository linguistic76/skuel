"""A refused create or edit answers the form block holding what was posted.

The six Activity Domains' form pages are one set of routes
(``create_activity_form_routes``), and htmx sends their forms. A submit the request
model rejects, or a write the service refuses, answers the form block again under the
refusal's banner, at the refusal's status, a fragment htmx swaps in where the block was.
The learner finds in it what they typed, not an empty form (create) or the stored
values (edit):

- a text field holds its posted text, a checkbox its posted state;
- a picker holds the uid it posted, under the title read as the requesting user; one
  posted blank renders empty, whatever the entity's edge holds;
- the edit page's first render still starts each picker from the entity's edge.

No answer to these POSTs is a page. A write is redirected to the detail page; a POST
that htmx did not send (a browser with scripting off) gets a 303 with no body, back to
the form's own address when it is refused.

Harness: real ``fast_app`` + TestClient + the six real registrars over mocked services.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Never
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app
from httpx2 import Response
from starlette.testclient import TestClient

from adapters.inbound.choices_ui import create_choices_ui_routes
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.events_ui import create_events_ui_routes
from adapters.inbound.goals_ui import create_goals_ui_routes
from adapters.inbound.habits_ui import create_habits_ui_routes
from adapters.inbound.principles_ui import create_principles_ui_routes
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from adapters.inbound.tasks_ui import create_tasks_ui_routes
from core.models.choice.choice import Choice
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.utils.result_simplified import Errors, Result
from ui.patterns.activity_form_helper import ACTIVITY_FORM_BLOCK_ID

_USER = "user_owner"
_NOW = datetime(2026, 5, 14, 12, 0, 0)
_REFUSAL = "The service refused this write"
_TYPED = "What the learner typed"

# boundary: six registrar signatures, one call shape
_REGISTRARS: dict[str, Callable[..., Any]] = {
    "tasks": create_tasks_ui_routes,
    "goals": create_goals_ui_routes,
    "habits": create_habits_ui_routes,
    "events": create_events_ui_routes,
    "choices": create_choices_ui_routes,
    "principles": create_principles_ui_routes,
}
_SINGULAR = {
    "tasks": "task",
    "goals": "goal",
    "habits": "habit",
    "events": "event",
    "choices": "choice",
    "principles": "principle",
}
_ENTITIES: dict[str, Any] = {  # boundary: one stored entity per domain model
    "tasks": Task(uid="task_x", user_uid=_USER, title="Stored task", created_at=_NOW),
    "goals": Goal(uid="goal_x", user_uid=_USER, title="Stored goal", created_at=_NOW),
    "habits": Habit(uid="habit_x", user_uid=_USER, title="Stored habit", created_at=_NOW),
    "events": Event(
        uid="event_x",
        user_uid=_USER,
        title="Stored event",
        event_date=date(2026, 5, 15),
        is_online=True,
        created_at=_NOW,
    ),
    "choices": Choice(uid="choice_x", user_uid=_USER, title="Stored choice", created_at=_NOW),
    "principles": Principle(
        uid="principle_x",
        user_uid=_USER,
        title="Stored principle",
        statement="Stored statement",
        created_at=_NOW,
    ),
}
# A body each domain's create request accepts, so the refusal is the service's.
_VALID_CREATE: dict[str, dict[str, str]] = {
    "tasks": {"title": _TYPED},
    "goals": {"title": _TYPED},
    "habits": {"title": _TYPED},
    "events": {
        "title": _TYPED,
        "event_date": "2026-05-15",
        "start_time": "09:00",
        "end_time": "10:00",
    },
    "choices": {"title": _TYPED, "description": "A typed description"},
    "principles": {"title": _TYPED, "statement": "A typed statement"},
}


def _fake_auth(request: object) -> str:
    return _USER


def _titled(title: str) -> MagicMock:
    entity = MagicMock()
    entity.title = title
    return entity


class _Rig:
    """One domain's real UI routes over mocked services, and a client that posts to them."""

    def __init__(self, domain: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "adapters.inbound.activity_ui_factory.require_authenticated_user", _fake_auth
        )
        singular = _SINGULAR[domain]
        self.domain = domain
        self.entity = _ENTITIES[domain]
        self.service = MagicMock()
        self.service.verify_ownership = AsyncMock(return_value=Result.ok(self.entity))
        refusal: Result[Never] = Result.fail(Errors.business("refused", _REFUSAL))
        self.create = AsyncMock(return_value=refusal)
        self.update = AsyncMock(return_value=refusal)
        setattr(self.service, f"create_{singular}", self.create)
        setattr(self.service, f"update_{singular}", self.update)
        self.service.get_visible_to_user = AsyncMock(
            return_value=Result.ok(_titled("A parent's title"))
        )
        self.service.get_reinforced_habit = AsyncMock(return_value=Result.ok("habit_stored"))
        self.service.get_celebrated_goal = AsyncMock(return_value=Result.ok("goal_stored"))
        self.goals = MagicMock()
        self.goals.get_visible_to_user = AsyncMock(return_value=Result.ok(_titled("Run 10k")))
        self.habits = MagicMock()
        self.habits.get_visible_to_user = AsyncMock(
            return_value=Result.ok(_titled("Morning stretch"))
        )
        backend = MagicMock()
        backend.fetch_entity_connections = AsyncMock(return_value={})
        app, rt = fast_app(pico=False, default_hdrs=False)
        extras = (self.goals, self.habits) if domain in {"tasks", "events"} else ()
        _REGISTRARS[domain](rt, self.service, backend, *extras)
        self.client = TestClient(app)

    def send(self, path: str, data: dict[str, str], *, htmx: bool) -> Response:
        token = mint_token()
        self.client.cookies.set(CSRF_COOKIE_NAME, token)
        headers = {CSRF_HEADER_NAME: token, **({"HX-Request": "true"} if htmx else {})}
        return self.client.post(path, data=data, headers=headers, follow_redirects=False)

    def post(self, path: str, data: dict[str, str]) -> str:
        """The form block a refusal answers htmx with, at the refusal's status."""
        response = self.send(path, data, htmx=True)
        assert response.status_code in {400, 422}, response.status_code
        assert response.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
        assert "<html" not in response.text.lower()
        assert f'id="{ACTIVITY_FORM_BLOCK_ID}"' in response.text
        return response.text


def _input(html: str, name: str) -> str:
    """The visible (non-hidden) ``<input>`` named ``name``."""
    tags = [
        tag
        for tag in re.findall(r"<input[^>]*>", html)
        if f'name="{name}"' in tag and 'type="hidden"' not in tag
    ]
    assert len(tags) == 1, (name, tags)
    return tags[0]


def _picker(html: str, name: str) -> tuple[str, str]:
    """A picker's (posted uid, shown title): its hidden input and the search box after it."""
    match = re.search(rf'<input[^>]*name="{name}"[^>]*>\s*(<input[^>]*role="combobox"[^>]*>)', html)
    assert match, f"no picker named {name}"
    uid = re.search(r'value="([^"]*)"', match.group(0).split(">")[0])
    title = re.search(r'value="([^"]*)"', match.group(1))
    return (uid.group(1) if uid else "", title.group(1) if title else "")


# ============================================================================
# Create
# ============================================================================


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_a_create_the_service_refuses_keeps_the_typed_title(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(domain, monkeypatch)

    html = rig.post(f"/{domain}/create", _VALID_CREATE[domain])

    rig.create.assert_awaited_once()  # the body validated: the refusal is the service's
    assert _REFUSAL in html
    assert f'value="{_TYPED}"' in _input(html, "title")


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_a_create_the_request_model_rejects_keeps_what_was_typed(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No title: the model rejects the body before any write, and the description the
    learner typed is still in its textarea."""
    rig = _Rig(domain, monkeypatch)

    html = rig.post(f"/{domain}/create", {"title": "", "description": _TYPED})

    rig.create.assert_not_awaited()
    assert re.search(rf'<textarea[^>]*name="description"[^>]*>{_TYPED}</textarea>', html)


def test_the_first_render_of_a_create_form_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control for the two above: nothing posted, nothing shown."""
    rig = _Rig("tasks", monkeypatch)

    html = rig.client.get("/tasks/create").text

    assert "value=" not in _input(html, "title")
    assert _picker(html, "reinforces_habit_uid") == ("", "")


def test_a_refused_create_keeps_each_picker_under_its_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig("tasks", monkeypatch)

    html = rig.post(
        "/tasks/create",
        {
            "title": _TYPED,
            "parent_uid": "task_parent",
            "contributes_to_goal_uids": "goal_1",
            "reinforces_habit_uid": "habit_1",
        },
    )

    assert _picker(html, "parent_uid") == ("task_parent", "A parent's title")
    assert _picker(html, "contributes_to_goal_uids") == ("goal_1", "Run 10k")
    assert _picker(html, "reinforces_habit_uid") == ("habit_1", "Morning stretch")
    # Each title is read as the requesting user.
    rig.goals.get_visible_to_user.assert_awaited_once_with("goal_1", _USER)
    rig.habits.get_visible_to_user.assert_awaited_once_with("habit_1", _USER)


def test_a_picked_uid_the_user_cannot_read_keeps_its_uid_and_shows_no_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig("tasks", monkeypatch)
    rig.habits.get_visible_to_user.return_value = Result.fail(
        Errors.not_found(resource="Habit", identifier="habit_foreign")
    )

    html = rig.post("/tasks/create", {"title": _TYPED, "reinforces_habit_uid": "habit_foreign"})

    assert _picker(html, "reinforces_habit_uid") == ("habit_foreign", "")


# ============================================================================
# Edit
# ============================================================================


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_an_edit_the_service_refuses_keeps_the_typed_title_over_the_stored_one(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(domain, monkeypatch)
    uid = rig.entity.uid

    html = rig.post(f"/{domain}/edit?uid={uid}", {"title": _TYPED})

    rig.update.assert_awaited_once()
    assert _REFUSAL in html
    title = _input(html, "title")
    assert f'value="{_TYPED}"' in title
    assert rig.entity.title not in title
    # The page's heading sits outside the block, so the swap leaves it as it was.
    assert f"Edit: {rig.entity.title}" not in html


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_the_first_render_of_an_edit_form_shows_the_stored_title(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(domain, monkeypatch)

    html = rig.client.get(f"/{domain}/edit?uid={rig.entity.uid}").text

    assert f'value="{rig.entity.title}"' in _input(html, "title")


def test_the_edit_page_starts_each_picker_from_the_entitys_edge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig("events", monkeypatch)

    html = rig.client.get("/events/edit?uid=event_x").text

    assert _picker(html, "reinforces_habit_uid") == ("habit_stored", "Morning stretch")
    assert _picker(html, "milestone_celebration_for_goal") == ("goal_stored", "Run 10k")


def test_a_refused_edit_shows_the_pickers_as_posted_not_as_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The learner cleared the habit and picked another goal; the refusal shows that."""
    rig = _Rig("events", monkeypatch)

    html = rig.post(
        "/events/edit?uid=event_x",
        {
            "title": _TYPED,
            "reinforces_habit_uid": "",
            "milestone_celebration_for_goal": "goal_other",
        },
    )

    assert _picker(html, "reinforces_habit_uid") == ("", "")
    assert _picker(html, "milestone_celebration_for_goal") == ("goal_other", "Run 10k")
    # Every edit picker was posted: no edge is read.
    rig.service.get_reinforced_habit.assert_not_awaited()
    rig.service.get_celebrated_goal.assert_not_awaited()


def test_a_refused_task_edit_that_posts_its_habit_picker_reads_no_edge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Tasks create form has pickers its edit form does not (parent, goal); their
    absence from an edit body is not an omitted edit picker. A failing edge read cannot
    cost the learner the form: it is never made."""
    rig = _Rig("tasks", monkeypatch)
    rig.service.get_reinforced_habit.return_value = Result.fail(
        Errors.database("get_reinforced_habit", "connection reset")
    )

    html = rig.post("/tasks/edit?uid=task_x", {"title": _TYPED, "reinforces_habit_uid": ""})

    assert _REFUSAL in html
    assert f'value="{_TYPED}"' in _input(html, "title")
    assert _picker(html, "reinforces_habit_uid") == ("", "")
    rig.service.get_reinforced_habit.assert_not_awaited()


def test_a_refused_edit_keeps_the_stored_pick_of_a_picker_the_body_did_not_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A body with no habit field at all (a partial post) is not a clear: the picker
    still holds the habit the event's edge names, so the retry does not unlink it.
    The goal picker, posted blank, is the explicit clear and stays empty."""
    rig = _Rig("events", monkeypatch)

    html = rig.post(
        "/events/edit?uid=event_x", {"title": _TYPED, "milestone_celebration_for_goal": ""}
    )

    assert _picker(html, "reinforces_habit_uid") == ("habit_stored", "Morning stretch")
    assert _picker(html, "milestone_celebration_for_goal") == ("", "")
    # Only the omitted picker's edge is read.
    rig.service.get_reinforced_habit.assert_awaited_once_with("event_x")
    rig.service.get_celebrated_goal.assert_not_awaited()


def test_an_edit_page_that_cannot_read_its_stored_picks_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed edge read is not "no edge": an empty picker would post an explicit clear
    on save, so the page answers the fault instead of a form."""
    rig = _Rig("events", monkeypatch)
    rig.service.get_reinforced_habit.return_value = Result.fail(
        Errors.database("get_reinforced_habit", "connection reset")
    )

    response = rig.client.get("/events/edit?uid=event_x")

    assert response.status_code == 503
    assert "Could not load event" in response.text
    assert "<form" not in response.text


def test_a_refused_partial_edit_that_cannot_read_its_stored_picks_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same on the retry render: the body names no habit, the edge cannot be read,
    and no form with an empty habit picker is handed back."""
    rig = _Rig("events", monkeypatch)
    rig.service.get_reinforced_habit.return_value = Result.fail(
        Errors.database("get_reinforced_habit", "connection reset")
    )

    response = rig.send("/events/edit?uid=event_x", {"title": _TYPED}, htmx=True)

    assert response.status_code == 503
    assert response.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    assert "Could not load event" in response.text
    assert "<form" not in response.text and "<html" not in response.text.lower()


def test_a_refused_edit_keeps_an_unchecked_box_unchecked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stored event is online; the learner unchecked the box, which posts its hidden
    ``false`` companion alone."""
    rig = _Rig("events", monkeypatch)
    stored = rig.client.get("/events/edit?uid=event_x").text
    assert "checked" in _input(stored, "is_online")

    html = rig.post("/events/edit?uid=event_x", {"title": _TYPED, "is_online": "false"})

    assert "checked" not in _input(html, "is_online")


def test_a_refused_edit_keeps_a_blanked_field_blank(monkeypatch: pytest.MonkeyPatch) -> None:
    """A field posted blank is an explicit clear; the refusal does not put the stored
    value back in it."""
    rig = _Rig("goals", monkeypatch)

    html = rig.post("/goals/edit?uid=goal_x", {"title": ""})

    assert rig.entity.title not in _input(html, "title")


# ============================================================================
# No answer is a page
# ============================================================================


def _written(rig: _Rig) -> None:
    rig.create.return_value = Result.ok(rig.entity)
    rig.update.return_value = Result.ok(rig.entity)


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_a_create_that_wrote_is_redirected_to_the_detail_page(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(domain, monkeypatch)
    _written(rig)
    landing = f"/{domain}/detail?uid={rig.entity.uid}"

    by_htmx = rig.send(f"/{domain}/create", _VALID_CREATE[domain], htmx=True)
    plain = rig.send(f"/{domain}/create", _VALID_CREATE[domain], htmx=False)

    assert (by_htmx.status_code, by_htmx.headers["HX-Redirect"], by_htmx.text) == (200, landing, "")
    assert (plain.status_code, plain.headers["location"], plain.text) == (303, landing, "")


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_an_edit_that_wrote_is_redirected_to_the_detail_page(
    domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(domain, monkeypatch)
    _written(rig)
    uid = rig.entity.uid
    landing = f"/{domain}/detail?uid={uid}"

    by_htmx = rig.send(f"/{domain}/edit?uid={uid}", {"title": _TYPED}, htmx=True)
    plain = rig.send(f"/{domain}/edit?uid={uid}", {"title": _TYPED}, htmx=False)

    assert (by_htmx.status_code, by_htmx.headers["HX-Redirect"], by_htmx.text) == (200, landing, "")
    assert (plain.status_code, plain.headers["location"], plain.text) == (303, landing, "")


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
@pytest.mark.parametrize("body", ["service-refuses", "model-rejects"])
def test_a_refused_post_htmx_did_not_send_goes_back_to_the_form_with_no_body(
    domain: str, body: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing typed is in the answer: the browser has no page of it to keep."""
    rig = _Rig(domain, monkeypatch)
    uid = rig.entity.uid
    create_body = _VALID_CREATE[domain] if body == "service-refuses" else {"title": ""}
    edit_body = {"title": _TYPED} if body == "service-refuses" else {"title": "", "priority": "x"}

    created = rig.send(f"/{domain}/create", create_body, htmx=False)
    edited = rig.send(f"/{domain}/edit?uid={uid}", edit_body, htmx=False)

    assert (created.status_code, created.headers["location"], created.text) == (
        303,
        f"/{domain}/create",
        "",
    )
    assert (edited.status_code, edited.headers["location"], edited.text) == (
        303,
        f"/{domain}/edit?uid={uid}",
        "",
    )


@pytest.mark.parametrize("domain", sorted(_REGISTRARS))
def test_an_edit_post_with_no_uid_is_no_page(domain: str, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(domain, monkeypatch)

    by_htmx = rig.send(f"/{domain}/edit", {"title": _TYPED}, htmx=True)
    plain = rig.send(f"/{domain}/edit", {"title": _TYPED}, htmx=False)

    assert by_htmx.status_code == 404
    assert by_htmx.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    assert "<html" not in by_htmx.text.lower() and _TYPED not in by_htmx.text
    assert (plain.status_code, plain.headers["location"], plain.text) == (
        303,
        f"/{domain}/edit",
        "",
    )
    rig.update.assert_not_awaited()
