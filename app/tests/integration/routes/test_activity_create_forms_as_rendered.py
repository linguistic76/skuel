"""Each Activity create form, posted as its page renders it, creates the entity.

A learner opens ``GET /{domain}/create``, fills in the controls the page marks
``required`` and leaves every other control as it rendered: each select at its
selected option (``-- Select --``, blank, on an optional one), each number box empty,
each unchecked box posting only its hidden ``"false"``. htmx posts every
successful control at that value, as the form's ``hx-post`` has it. The create door
must redirect it to the new entity's page, and a control left blank whose request field has a default that does
not take ``None`` must hold that default on the entity (a task left at ``-- Select
--`` has priority ``medium``), wherever a field of the entity holds it.

The controls, their rendered values and which are required are read from the
page's own HTML, so a control the form gains is posted the way a browser posts it;
the body is multipart, the form's ``enctype``. The routes are the bootstrap's own,
over the composed app's services and its private graph.
"""

from __future__ import annotations

import re
from dataclasses import fields
from datetime import date, time
from html import unescape
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from core.models.choice.choice_request import ChoiceCreateRequest
from core.models.enums.entity_enums import EntityType
from core.models.event.event_request import EventCreateRequest
from core.models.goal.goal_request import GoalCreateRequest
from core.models.habit.habit_request import HabitCreateRequest
from core.models.principle.principle_request import PrincipleCreateRequest
from core.models.task.task_request import TaskCreateRequest
from core.models.type_hints import UserUID
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "asrendered"
CALLER = seed_user_uid(f"{MARK}_caller")

#: The request each Activity create form validates into.
CREATE_REQUESTS: dict[EntityType, type[BaseModel]] = {
    EntityType.TASK: TaskCreateRequest,
    EntityType.GOAL: GoalCreateRequest,
    EntityType.HABIT: HabitCreateRequest,
    EntityType.EVENT: EventCreateRequest,
    EntityType.CHOICE: ChoiceCreateRequest,
    EntityType.PRINCIPLE: PrincipleCreateRequest,
}

#: Request fields a create form renders that no field of the entity holds: a goal's
#: ``progress_weight`` is a property of the edge to its parent goal, written only when
#: the goal has one.
NOT_ON_THE_ENTITY: dict[EntityType, set[str]] = {EntityType.GOAL: {"progress_weight"}}

# Input types that post no text field: a button posts only as the submitter, a file a file.
_NOT_POSTED = frozenset({"submit", "button", "reset", "image", "file"})


class _SubmittedForm(HTMLParser):
    """The successful controls of the one form whose ``action`` is ``action``.

    What a browser posts for it, in document order: an input at its ``value`` (a
    checkbox or radio only when ``checked``), a select at its selected option or else
    its first, a textarea at its text. A disabled control posts nothing. ``required``
    holds the names of the controls the page marks required.
    """

    def __init__(self, action: str) -> None:
        super().__init__()
        self.action = action
        self.found = False
        self.enctype = ""
        self.sent_by_htmx_to = ""
        self.posted: list[tuple[str, str]] = []
        self.required: set[str] = set()
        self._inside = False
        self._select: str | None = None
        self._options: list[tuple[str, bool]] = []
        self._option: dict[str, str] | None = None
        self._option_text = ""
        self._textarea: str | None = None
        self._text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {key: value or "" for key, value in attrs}
        if tag == "form" and a.get("action") == self.action:
            assert not self.found, f"two forms post {self.action}"
            self.found = self._inside = True
            self.enctype = a.get("enctype", "")
            self.sent_by_htmx_to = a.get("hx-post", "")
            return
        if not self._inside:
            return
        name = a.get("name")
        if tag == "option" and self._select is not None:
            self._option, self._option_text = a, ""
            return
        if not name or "disabled" in a:
            return
        if "required" in a:
            self.required.add(name)
        if tag == "input":
            kind = a.get("type", "text").lower()
            if kind in _NOT_POSTED:
                return
            if kind in ("checkbox", "radio") and "checked" not in a:
                return
            self.posted.append((name, a.get("value", "on" if kind == "checkbox" else "")))
        elif tag == "select":
            self._select, self._options = name, []
        elif tag == "textarea":
            self._textarea, self._text = name, ""

    def handle_data(self, data: str) -> None:
        if self._option is not None:
            self._option_text += data
        if self._textarea is not None:
            self._text += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self._inside:
            self._inside = False
        elif tag == "option" and self._option is not None:
            value = self._option.get("value", self._option_text)
            self._options.append((value, "selected" in self._option))
            self._option = None
        elif tag == "select" and self._select is not None:
            chosen = next((v for v, selected in self._options if selected), None)
            if chosen is None and self._options:
                chosen = self._options[0][0]
            if chosen is not None:
                self.posted.append((self._select, chosen))
            self._select = None
        elif tag == "textarea" and self._textarea is not None:
            # The HTML parser drops one newline straight after <textarea>.
            self.posted.append((self._textarea, self._text.removeprefix("\n")))
            self._textarea = None


def _read_form(page: str, action: str) -> _SubmittedForm:
    form = _SubmittedForm(action)
    form.feed(page)
    assert form.found, f"the page has no form posting {action}"
    return form


def _refusal(page: str) -> str:
    """The refusal a refused form's block shows, for the failure message."""
    text = " ".join(unescape(re.sub(r"<[^>]+>", " ", page)).split())
    found = re.search(r"\d+ validation errors? for .{0,300}", text)
    return found.group(0) if found else text[:300]


def _takes_none(schema: type[BaseModel], name: str) -> bool:
    try:
        TypeAdapter(schema.model_fields[name].annotation).validate_python(None)
    except ValidationError:
        return False
    return True


def _as_held(value: Any) -> Any:  # boundary: any field value
    """A list default as the frozen entity holds it, a tuple."""
    return tuple(value) if isinstance(value, list) else value


def _base_type(annotation: Any) -> Any:  # boundary: any field annotation
    args = [arg for arg in getattr(annotation, "__args__", ()) if arg is not type(None)]
    return args[0] if len(args) == 1 else annotation


def _filled(schema: type[BaseModel], form: _SubmittedForm, segment: str) -> list[tuple[str, str]]:
    """The posted controls, each required one left blank typed in as a learner would."""
    hour = 9
    body: list[tuple[str, str]] = []
    for name, value in form.posted:
        if name in form.required and not value.strip():
            kind = _base_type(schema.model_fields[name].annotation)
            if kind is str:
                value = f"{MARK} {segment} {name}"
            elif kind is date:
                value = date.today().isoformat()
            elif kind is time:
                # Each time a later hour than the one before: an end after its start.
                value, hour = f"{hour:02d}:00", hour + 1
            else:
                pytest.fail(f"{segment}: required control {name} of a kind this test cannot fill")
        body.append((name, value))
    return body


@pytest.mark.parametrize("entity_type", EntityType.activity_types(), ids=EntityType.plural_slug)
async def test_the_create_form_posted_as_rendered_creates_the_entity(
    skuel_app: FastHTMLApp, entity_type: EntityType
) -> None:
    assert set(CREATE_REQUESTS) == set(EntityType.activity_types())
    schema = CREATE_REQUESTS[entity_type]
    segment = entity_type.plural_slug()
    service = getattr(skuel_app.state.services, segment)

    async with signed_in_client(skuel_app, CALLER, MARK) as client:
        page = await client.get(f"/{segment}/create")
        assert page.status_code == 200, page.text[:300]
        form = _read_form(page.text, f"/{segment}/create")
        assert form.enctype == "multipart/form-data", form.enctype
        body = _filled(schema, form, segment)
        blank = {name for name, value in body if not value.strip()}
        defaulted = {
            name: schema.model_fields[name].get_default(call_default_factory=True)
            for name in blank
            if name in schema.model_fields
            and not schema.model_fields[name].is_required()
            and not _takes_none(schema, name)
        }
        assert defaulted, f"{segment}: no blank control has a default, so nothing is held to one"

        assert form.sent_by_htmx_to == f"/{segment}/create"

        answer = await client.post(
            f"/{segment}/create",
            files=[(name, (None, value)) for name, value in body],
            headers={"HX-Request": "true"},
            follow_redirects=False,
        )

        assert answer.status_code == 200, (
            f"{segment}: posted as rendered, refused: {_refusal(answer.text)}"
        )
        location = answer.headers["HX-Redirect"]
        assert location.startswith(f"/{segment}/detail?uid="), location
        uid = location.split("uid=", 1)[1]

        owned = await service.verify_ownership(uid, UserUID(CALLER))
        assert owned.is_ok, owned.error
        entity = owned.value
        carried = {f.name for f in fields(entity)}
        assert set(defaulted) - carried == NOT_ON_THE_ENTITY.get(entity_type, set())
        held = {name: _as_held(getattr(entity, name)) for name in defaulted if name in carried}
        expected = {name: _as_held(value) for name, value in defaulted.items() if name in carried}
        assert held == expected, f"{segment}: a blank control did not hold its default"
