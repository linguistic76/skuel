"""The two form-submission lists answer models, through their three doors
======================================================================

``FormSubmissionBackend.list_by_user`` and ``get_submissions_for_template`` build
``FormSubmission`` in the backend. Measured here against a graph, through the doors that
read them:

- ``GET /api/form-submissions`` answers each submission as ``GET /api/form-submissions/get``
  answers it: the model's fields, ``form_data`` an object, no vector and no property the
  model does not declare;
- ``/my-forms/content`` and the teacher's ``/teaching/forms/detail`` show the same title,
  date, sender and answers a stored submission showed before the lists held models;
- the sender on the teacher's list is the user who owns the submission (the ``OWNS``
  edge), not the uid stored on it.

Each submission is made through ``FormSubmissionService.submit_form``; a shape no door
writes is then set on it by Cypher.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "fmlists"
ADMIN = seed_user_uid(f"{MARK}_admin")
STAMP = "2026-03-05T07:30:00+00:00"


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


async def _run(driver: AsyncDriver, query: str, **params: Any) -> None:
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
        self, app: FastHTMLApp, services: Any, driver: AsyncDriver, admin: httpx.AsyncClient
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
        self, student: str, template: str, name: str, answers: dict[str, Any], stamp: str = STAMP
    ) -> str:
        """A submission through the service, its stamps set to ``stamp``."""
        sent = await self.services.form_submissions.submit_form(
            user_uid=student,
            form_template_uid=template,
            form_data=answers,
            title=f"{MARK} submission {name}",
        )
        assert sent.is_ok, sent
        await _run(
            self.driver,
            "MATCH (fs:Entity {uid: $uid}) SET fs.created_at = $stamp, fs.updated_at = $stamp",
            uid=sent.value.uid,
            stamp=stamp,
        )
        return str(sent.value.uid)

    async def my_list(self, query: str = "") -> httpx.Response:
        return await self.student.get(f"/api/form-submissions{query}")

    async def my_page(self) -> str:
        page = await self.student.get("/my-forms/content")
        assert page.status_code == 200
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


async def test_the_list_is_newest_first_and_cut_by_its_limit(world: _World) -> None:
    student = await world.a_student("order")
    template = await world.a_template("order")
    older = await world.a_submission(student, template, "older", {"answer": "1"})
    newer = await world.a_submission(
        student, template, "newer", {"answer": "2"}, stamp="2026-03-06T07:30:00+00:00"
    )

    everything = await world.my_list()
    first = await world.my_list("?limit=1")

    assert [item["uid"] for item in everything.json()] == [newer, older]
    assert [item["uid"] for item in first.json()] == [newer]
    assert (await world.my_list("?limit=0")).status_code == 400
    page = await world.my_page()
    assert page.index(f"{MARK} submission newer") < page.index(f"{MARK} submission older")


# ---------------------------------------------------------------------------
# /my-forms/content and /teaching/forms/detail
# ---------------------------------------------------------------------------


async def test_the_pages_show_title_template_date_sender_and_answers(world: _World) -> None:
    """The stamp is 23:30 on 4 March in the viewer's zone, 5 March in UTC."""
    student = await world.a_student("pages", display_name="Ada Pages")
    template = await world.a_template("pages")
    await world.a_submission(student, template, "pages", {"answer": "hello"})

    mine = await world.my_page()
    teacher = await world.teacher_page(template)

    assert f"{MARK} submission pages Template: {template} 2026-03-04" in mine
    assert "1 submission" in teacher
    assert f"{MARK} submission pages by Ada Pages · 04 Mar 2026 View answer: hello" in teacher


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


async def test_a_submission_the_model_refuses_fails_its_lists_and_says_so(world: _World) -> None:
    """One submission holding a value its model refuses, in a field no page shows, fails
    the lists it is in: a system error from the API, an error banner on both pages.
    Neither page says there are no submissions."""
    student = await world.a_student("refused")
    template = await world.a_template("refused")
    await world.a_submission(student, template, "refused good", {"answer": "x"})
    bad = await world.a_submission(student, template, "refused bad", {"answer": "y"})
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) SET fs.priority = 7", uid=bad)

    listed = await world.my_list()
    mine = await world.student.get("/my-forms/content")
    teacher = await world.teacher_page(template)

    assert listed.status_code == 500
    assert listed.json()["category"] == "system"
    assert mine.status_code == 500
    assert "Could not load your submissions. Please try again." in _text(mine.text)
    assert "You haven't submitted any forms yet." not in mine.text
    assert f"{MARK} submission refused good" not in mine.text
    assert "Failed to load submissions" in teacher
    assert "No submissions yet" not in teacher

    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) SET fs.priority = null", uid=bad)
    assert bad in {item["uid"] for item in (await world.my_list()).json()}, "the control"


async def test_a_stamp_the_statement_cannot_order_fails_the_lists(world: _World) -> None:
    """The lists are ordered by ``datetime(created_at)`` in the statement: a stamp it cannot
    read fails the query, a database error at every door."""
    student = await world.a_student("stamp")
    template = await world.a_template("stamp")
    uid = await world.a_submission(student, template, "stamp", {"answer": "x"})
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) SET fs.created_at = 'garbage'", uid=uid)

    listed = await world.my_list()
    mine = await world.student.get("/my-forms/content")
    teacher = await world.teacher_page(template)
    # Removed here and not at teardown: one such stamp fails every template's list.
    await _run(world.driver, "MATCH (fs:Entity {uid: $uid}) DETACH DELETE fs", uid=uid)

    assert listed.status_code == 503
    assert listed.json()["category"] == "database"
    assert mine.status_code == 503
    assert "Could not load your submissions. Please try again." in _text(mine.text)
    assert "Failed to load submissions" in teacher


async def test_an_answer_json_cannot_carry_is_refused_at_the_door(world: _World) -> None:
    """``NaN`` is no JSON number: a client that sends one is answered 400 and nothing is
    stored, so no list or by-uid read meets an answer it cannot send back."""
    await world.a_student("nan")
    template = await world.a_template("nan")

    for answer in ("NaN", "Infinity", "1e400"):
        posted = await world.student.post(
            "/api/form-submissions/submit",
            content=f'{{"form_template_uid": "{template}", "form_data": {{"answer": {answer}}}}}',
            headers={"Content-Type": "application/json"},
        )
        assert posted.status_code == 400, (answer, posted.text)
        assert "not finite" in posted.json()["message"]

    assert (await world.my_list()).json() == []
