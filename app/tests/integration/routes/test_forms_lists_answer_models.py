"""The two form-submission lists answer models, through their three doors
======================================================================

``FormSubmissionBackend.list_by_user`` and ``get_submissions_for_template`` build
``FormSubmission`` in the backend. Measured here against a graph, through the doors that
read them:

- ``GET /api/form-submissions`` answers each submission as ``GET /api/form-submissions/get``
  answers it: the model's fields, ``form_data`` an object, no vector and no property the
  model does not declare;
- ``/my-forms/content`` and the teacher's ``/teaching/forms/detail`` show a stored
  submission's title, date, sender and answers;
- the sender on the teacher's list is the user who owns the submission (the ``OWNS``
  edge), not the uid stored on it;
- a read that fails is shown as one at each door, and the submit door stores no answer
  the JSON list could not send back.

Each submission is made through ``FormSubmissionService.submit_form``; a shape no door
writes is then set on it by Cypher.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import fields
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.boundary import ENTITY_EMBEDDING_FIELDS
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from core.models.forms.form_submission import FormSubmission
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from services_bootstrap import Services

# The pages show a stamp on the viewer's day: these are a Vancouver viewer's.
pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
    pytest.mark.usefixtures("laptop_zone"),
]

MARK = "fmlists"
ADMIN = seed_user_uid(f"{MARK}_admin")
STAMP = "2026-03-05T07:30:00+00:00"
# A submission's `updated_at`: another day than any `created_at` here, so a list ordered or
# dated by it reads differently.
UPDATED = "2026-05-09T10:00:00+00:00"


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


async def _run(driver: AsyncDriver, query: str, **params: object) -> None:
    async with driver.session() as session:
        await (await session.run(query, **params)).consume()


async def _wipe(driver: AsyncDriver) -> None:
    await _run(driver, "MATCH (n) WHERE n.title STARTS WITH $mark DETACH DELETE n", mark=MARK)


def _text(html: str) -> str:
    """A page's visible words, single-spaced."""
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.DOTALL)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()


class _World:
    def __init__(
        self, app: FastHTMLApp, services: Services, driver: AsyncDriver, admin: httpx.AsyncClient
    ) -> None:
        self.app = app
        self.services = services
        self.driver = driver
        self.admin = admin
        self.student = _client(app)

    async def a_student(self, name: str, display_name: str | None = None) -> str:
        """A member with ``name``, signed in on ``self.student``."""
        uid = seed_user_uid(f"{MARK}_{name}")
        await _run(
            self.driver,
            """
            MERGE (u:User {uid: $uid})
            SET u.title = $title, u.display_name = $display_name,
                u.email = $uid + '@example.com', u.role = 'member',
                u.created_at = datetime(), u.updated_at = datetime()
            """,
            uid=uid,
            title=f"{MARK} {name}",
            display_name=display_name or f"Student {name}",
        )
        assert (await self.student.get(f"/sign-in/{uid}")).status_code == 200
        return uid

    async def a_template(self, name: str) -> str:
        created = await self.admin.post(
            "/api/form-templates/create",
            json={
                "title": f"{MARK} template {name}",
                "instructions": "Answer.",
                "form_schema": [{"name": "answer", "type": "textarea", "label": "Answer"}],
            },
        )
        assert created.status_code == 201, created.text
        return str(created.json()["uid"])

    async def a_submission(
        self,
        student: str,
        template: str,
        name: str,
        answers: dict[str, Any],  # boundary: a form's answers are any JSON value
        stamp: str = STAMP,
        updated: str = UPDATED,
    ) -> str:
        """A submission through the service, created at ``stamp`` and updated at ``updated``."""
        forms = self.services.form_submissions
        assert forms is not None
        sent = await forms.submit_form(
            user_uid=student,
            form_template_uid=template,
            form_data=answers,
            title=f"{MARK} submission {name}",
        )
        assert sent.is_ok, sent
        await _run(
            self.driver,
            "MATCH (fs:Entity {uid: $uid}) SET fs.created_at = $stamp, fs.updated_at = $updated",
            uid=sent.value.uid,
            stamp=stamp,
            updated=updated,
        )
        return str(sent.value.uid)

    async def my_list(self, query: str = "") -> httpx.Response:
        return await self.student.get(f"/api/form-submissions{query}")

    async def my_page(self) -> str:
        page = await self.student.get("/my-forms/content")
        assert page.status_code == 200
        return _text(page.text)

    async def my_failed_page(self, status: int) -> str:
        """The learner's page for a read that failed: at the failure's status, and marked
        as a rendered refusal, without which the browser swaps no 5xx into the page."""
        page = await self.student.get("/my-forms/content")
        assert page.status_code == status
        assert page.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
        return _text(page.text)

    async def teacher_page(self, template: str) -> str:
        page = await self.admin.get("/teaching/forms/detail", params={"uid": template})
        assert page.status_code == 200
        return _text(page.text)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[_World]:
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe(driver)
    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="forms-lists-test-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    await _run(
        driver,
        """
        MERGE (u:User {uid: $uid})
        SET u.title = $title, u.display_name = 'The Admin', u.email = $uid + '@example.com',
            u.role = 'admin', u.created_at = datetime(), u.updated_at = datetime()
        """,
        uid=ADMIN,
        title=f"{MARK} admin",
    )
    admin = _client(app)
    assert (await admin.get(f"/sign-in/{ADMIN}")).status_code == 200
    made = _World(app, services, driver, admin)
    try:
        yield made
    finally:
        await admin.aclose()
        await made.student.aclose()
        await _wipe(driver)


# ---------------------------------------------------------------------------
# GET /api/form-submissions
# ---------------------------------------------------------------------------


async def test_the_list_answers_a_submission_as_the_get_route_does(world: _World) -> None:
    """One submission, one shape: the list's item is the by-uid route's answer."""
    student = await world.a_student("shape")
    template = await world.a_template("shape")
    uid = await world.a_submission(student, template, "shape", {"answer": "hello"})

    listed = await world.my_list()
    one = await world.student.get("/api/form-submissions/get", params={"uid": uid})

    assert listed.status_code == 200, listed.text
    assert one.status_code == 200, one.text
    assert listed.json() == [one.json()]
    item = listed.json()[0]
    assert set(item) == {field.name for field in fields(FormSubmission)} - ENTITY_EMBEDDING_FIELDS
    assert item["created_at"] == "2026-03-05T07:30:00Z"
    assert item["updated_at"] == "2026-05-09T10:00:00Z"
    assert item["form_data"] == {"answer": "hello"}
    assert item["form_template_uid"] == template
    assert item["user_uid"] == student
    assert item["metadata"] == {}


async def test_a_submission_with_no_answers_lists_null_form_data(world: _World) -> None:
    """Empty answers are stored with no ``form_data`` property and read back as none."""
    student = await world.a_student("empty")
    template = await world.a_template("empty")
    await world.a_submission(student, template, "empty", {})

    listed = await world.my_list()

    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["form_data"] is None
    assert "No data" in await world.teacher_page(template)


async def test_a_stored_vector_does_not_reach_the_list(world: _World) -> None:
    """An embedded submission lists without its vector, its model name or its stamp."""
    student = await world.a_student("vector")
    template = await world.a_template("vector")
    uid = await world.a_submission(student, template, "vector", {"answer": "x"})
    await _run(
        world.driver,
        """
        MATCH (fs:Entity {uid: $uid})
        SET fs.embedding = [0.1, 0.2, 0.3], fs.embedding_model = 'a-model',
            fs.embedding_updated_at = datetime()
        """,
        uid=uid,
    )

    listed = await world.my_list()

    assert listed.status_code == 200, listed.text
    item = listed.json()[0]
    assert item["uid"] == uid
    assert not [key for key in item if key.startswith("embedding")]


@pytest.mark.stores_undeclared_key(
    "a property no FormSubmission field holds, to show it is not sent"
)
async def test_a_property_the_model_does_not_declare_is_not_listed(world: _World) -> None:
    student = await world.a_student("stray")
    template = await world.a_template("stray")
    uid = await world.a_submission(student, template, "stray", {"answer": "x"})
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) SET fs.zz_stray = 'x'", uid=uid)

    listed = await world.my_list()

    assert listed.status_code == 200, listed.text
    assert "zz_stray" not in listed.json()[0]


async def test_the_lists_are_newest_first_and_the_json_is_cut_by_its_limit(world: _World) -> None:
    """Newest by ``created_at``. The three titles sort in no order of their creation, and
    the three ``updated_at`` in the reverse of it."""
    student = await world.a_student("order")
    template = await world.a_template("order")
    oldest = await world.a_submission(
        student, template, "bb oldest", {"answer": "1"}, updated="2026-05-03T00:00:00+00:00"
    )
    middle = await world.a_submission(
        student,
        template,
        "cc middle",
        {"answer": "2"},
        stamp="2026-03-06T07:30:00+00:00",
        updated="2026-05-02T00:00:00+00:00",
    )
    newest = await world.a_submission(
        student,
        template,
        "aa newest",
        {"answer": "3"},
        stamp="2026-03-07T07:30:00+00:00",
        updated="2026-05-01T00:00:00+00:00",
    )

    everything = await world.my_list()
    first = await world.my_list("?limit=1")

    assert [item["uid"] for item in everything.json()] == [newest, middle, oldest]
    assert [item["uid"] for item in first.json()] == [newest]
    assert (await world.my_list("?limit=0")).status_code == 400
    assert (await world.my_list("?limit=two")).status_code == 400
    for page in (await world.my_page(), await world.teacher_page(template)):
        assert (
            page.index(f"{MARK} submission aa newest")
            < page.index(f"{MARK} submission cc middle")
            < page.index(f"{MARK} submission bb oldest")
        )
    assert "3 submissions" in await world.teacher_page(template)


# ---------------------------------------------------------------------------
# /my-forms/content and /teaching/forms/detail
# ---------------------------------------------------------------------------


async def test_the_pages_show_title_template_date_sender_and_answers(world: _World) -> None:
    """The stamp is 23:30 on 4 March in the viewer's zone, 5 March in UTC."""
    student = await world.a_student("pages", display_name="Ada Pages")
    template = await world.a_template("pages")
    uid = await world.a_submission(student, template, "pages", {"answer": "hello"})

    mine = await world.my_page()
    teacher = await world.teacher_page(template)

    assert f"{MARK} submission pages Template: {template} 2026-03-04" in mine
    assert "1 submission" in teacher
    assert f"{MARK} submission pages by Ada Pages · 04 Mar 2026 View answer: hello" in teacher
    opened = await world.student.get("/my-forms/content")
    assert f"/my-forms/detail?uid={uid}" in opened.text
    drawn = await world.admin.get("/teaching/forms/detail", params={"uid": template})
    assert f"/teaching/forms/submission?uid={uid}" in drawn.text


async def test_the_answers_preview_names_three_fields_and_counts_the_rest(world: _World) -> None:
    """A null answer is not shown and still counts as a field."""
    student = await world.a_student("preview")
    template = await world.a_template("preview")
    uid = await world.a_submission(student, template, "preview", {"answer": "x"})
    await _run(
        world.driver,
        "MATCH (fs:Entity {uid: $uid}) SET fs.form_data = $form_data",
        uid=uid,
        form_data='{"a": null, "b": "2", "c": {"d": [1, 2]}, "e": "5"}',
    )

    assert "View b: 2 · c: {'d': [1, 2]} (+1 more)" in await world.teacher_page(template)


async def test_the_sender_is_the_user_who_owns_the_submission(world: _World) -> None:
    """The teacher's list names the ``OWNS`` edge's user: their display name, else their
    uid, and "Unknown" for a submission nobody owns, whatever uid it stores."""
    student = await world.a_student("sender", display_name="Ada Sender")
    template = await world.a_template("sender")
    uid = await world.a_submission(student, template, "sender", {"answer": "x"})
    assert "by Ada Sender ·" in await world.teacher_page(template)

    await _run(world.driver, "MATCH (u:User {uid: $uid}) REMOVE u.display_name", uid=student)
    assert f"by {student} ·" in await world.teacher_page(template)

    await _run(
        world.driver,
        """
        MATCH (:User)-[owns:OWNS]->(fs:Entity {uid: $uid}) DELETE owns
        WITH fs MATCH (admin:User {uid: $admin}) CREATE (admin)-[:OWNS]->(fs)
        """,
        uid=uid,
        admin=ADMIN,
    )
    assert "by The Admin ·" in await world.teacher_page(template)
    assert f"{MARK} submission sender" in await world.my_page(), "still its sender's own"

    await _run(
        world.driver, "MATCH (:User)-[owns:OWNS]->(:Entity {uid: $uid}) DELETE owns", uid=uid
    )
    assert "by Unknown ·" in await world.teacher_page(template)


async def test_no_submissions_is_said_on_each_door(world: _World) -> None:
    await world.a_student("nothing")
    template = await world.a_template("nothing")

    assert (await world.my_list()).json() == []
    assert "You haven't submitted any forms yet." in await world.my_page()
    assert "No submissions yet" in await world.teacher_page(template)


# ---------------------------------------------------------------------------
# A read that fails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("shape", "refuse", "restore"),
    [
        ("priority", "SET fs.priority = 7", "SET fs.priority = null"),
        ("answers", "SET fs.form_data = '[1, 2]'", "SET fs.form_data = '{}'"),
        ("title", "REMOVE fs.title", "SET fs.title = $title"),
    ],
    ids=["priority", "answers", "title"],
)
async def test_a_submission_the_model_refuses_fails_its_lists_and_says_so(
    world: _World, shape: str, refuse: str, restore: str
) -> None:
    """One submission holding a value its model refuses (a priority no ``Priority`` holds,
    answers that are no object, no title) fails the lists it is in: a system error from the
    API, an error banner on both pages. Neither page says there are no submissions, and the
    lists answer again once the value is readable."""
    student = await world.a_student(f"refused {shape}")
    template = await world.a_template(f"refused {shape}")
    await world.a_submission(student, template, f"refused good {shape}", {"answer": "x"})
    bad = await world.a_submission(student, template, f"refused bad {shape}", {"answer": "y"})
    match = "MATCH (fs:Entity {uid: $uid}) "
    await _run(world.driver, match + refuse, uid=bad, title=f"{MARK} submission restored")

    try:
        listed = await world.my_list()
        mine = await world.my_failed_page(500)
        teacher = await world.teacher_page(template)
    finally:
        await _run(world.driver, match + restore, uid=bad, title=f"{MARK} submission restored")

    assert listed.status_code == 500
    assert listed.json()["category"] == "system"
    assert "Could not load your submissions. Please try again." in mine
    assert "You haven't submitted any forms yet." not in mine
    assert f"{MARK} submission refused good" not in mine
    assert "Failed to load submissions" in teacher
    assert "No submissions yet" not in teacher

    assert bad in {item["uid"] for item in (await world.my_list()).json()}, "the control"
    assert "2 submissions" in await world.teacher_page(template), "the control"


async def test_a_submission_storing_no_sender_fails_its_teachers_list(world: _World) -> None:
    """``user_uid`` is required of the model. The teacher's list finds the submission by its
    template and fails on it; the learner's list, matched on that uid, never holds it."""
    student = await world.a_student("senderless")
    template = await world.a_template("senderless")
    uid = await world.a_submission(student, template, "senderless", {"answer": "x"})
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) REMOVE fs.user_uid", uid=uid)

    try:
        listed = await world.my_list()
        teacher = await world.teacher_page(template)
    finally:
        await _run(
            world.driver,
            "MATCH (fs:Entity {uid: $uid}) SET fs.user_uid = $student",
            uid=uid,
            student=student,
        )

    assert listed.json() == []
    assert "Failed to load submissions" in teacher
    assert "by Student senderless ·" in await world.teacher_page(template), "the control"


async def test_a_stamp_the_statement_cannot_order_fails_the_lists(world: _World) -> None:
    """The lists are ordered by ``datetime(created_at)`` in the statement: a stamp it cannot
    read fails the query, a database error at every door."""
    student = await world.a_student("stamp")
    template = await world.a_template("stamp")
    uid = await world.a_submission(student, template, "stamp", {"answer": "x"})
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) SET fs.created_at = 'garbage'", uid=uid)

    try:
        listed = await world.my_list()
        mine = await world.my_failed_page(503)
        teacher = await world.teacher_page(template)
    finally:
        # Removed here and not at teardown: one such stamp fails every template's list.
        await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) DETACH DELETE fs", uid=uid)

    assert listed.status_code == 503
    assert listed.json()["category"] == "database"
    assert "Could not load your submissions. Please try again." in mine
    assert "Failed to load submissions" in teacher


def _nested(depth: int) -> str:
    """JSON text of an answer nested ``depth`` arrays deep."""
    return "[" * depth + '"x"' + "]" * depth


async def test_an_answer_a_response_cannot_carry_is_refused_at_the_door(world: _World) -> None:
    """The answers are stored as JSON text, which holds what a JSON response cannot send:
    ``NaN``, a lone surrogate, arrays nested past the response's serializer. A client that
    posts one is answered 400 and nothing is stored, so the list is never left unable to
    send an answer back. A large finite number, the words themselves typed as an answer,
    and a deeply nested one the serializer reaches are answers like any other."""
    await world.a_student("unsendable")
    template = await world.a_template("unsendable")

    async def post(answer: str) -> httpx.Response:
        body = (
            f'{{"form_template_uid": "{template}", "title": "{MARK} submission posted", '
            f'"form_data": {{"answer": {answer}}}}}'
        )
        return await world.student.post(
            "/api/form-submissions/submit",
            content=body,
            headers={"Content-Type": "application/json"},
        )

    unsendable = (
        "NaN",
        "Infinity",
        "-Infinity",
        "1e400",
        '[1, {"deep": NaN}]',
        '["\\ud800"]',
        '"\\ud800"',
        _nested(300),
    )
    for answer in unsendable:
        refused = await post(answer)
        assert refused.status_code == 400, (answer[:40], refused.text)
        assert "cannot be sent back as JSON" in refused.json()["message"]
    assert (await world.my_list()).json() == []

    for answer in ("1e308", "12345678901234567890123", '"Infinity"', '"NaN"', _nested(100)):
        stored = await post(answer)
        assert stored.status_code == 201, (answer[:40], stored.text)
    listed = await world.my_list()
    assert listed.status_code == 200
    assert [item["form_data"]["answer"] for item in listed.json()][1:] == [
        "NaN",
        "Infinity",
        12345678901234567890123,
        1e308,
    ]


async def test_every_depth_of_answer_the_door_stores_the_list_sends(world: _World) -> None:
    """Around the serializer's depth limit the door turns from storing to refusing, and the
    list still answers: no depth is stored that the list cannot send."""
    await world.a_student("depths")
    template = await world.a_template("depths")

    answers = []
    for depth in range(246, 258):
        body = (
            f'{{"form_template_uid": "{template}", "title": "{MARK} submission depth", '
            f'"form_data": {{"answer": {_nested(depth)}}}}}'
        )
        posted = await world.student.post(
            "/api/form-submissions/submit",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert posted.status_code in (201, 400), (depth, posted.text)
        answers.append(posted.status_code)

    assert answers == sorted(answers), "stored up to one depth, refused past it"
    assert answers[0] == 201
    assert answers[-1] == 400
    listed = await world.my_list()
    assert listed.status_code == 200, listed.text[:200]
    assert len(listed.json()) == answers.count(201)
