"""The search box on /teaching/forms, through the app's routes, over a real graph.

`GET /teaching/forms/list-fragment?q=` answers the list the box swaps in as the teacher
types; `GET /teaching/forms?q=` answers the same list inside the page, so a reload, a
bookmark and an Enter without JS agree with the box. A blank query lists the templates; any
other query is `FormTemplateService.search` (title and instructions, case-insensitive); a
failed search is the error banner; no match is its own sentence.

The world: every route the bootstrap wires, on a `fast_app` with real session middleware
and a sign-in door; two teachers whose classrooms differ (A owns a group with student 1,
B a group with student 2), an admin, a member, a registered user and a signed-out caller.
Templates come through the admin create door (`POST /api/form-templates/create`), and
submissions through `FormSubmissionService.submit_form` to each teacher's group: student 1
answers the weekly template twice (A's classroom), student 2 once (B's).

The failure is the database's own: a template whose stored `created_at` no read accepts makes
the server refuse the text search that orders by it (`datetime()` cannot parse it), so nothing
is patched. Its premise and its control are asserted in the same test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, TypedDict

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from core.models.group.group import Group
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzqftsearch"
TEACHER_A = seed_user_uid(f"{MARK}ta")
TEACHER_B = seed_user_uid(f"{MARK}tb")
ADMIN = seed_user_uid(f"{MARK}ad")
MEMBER = seed_user_uid(f"{MARK}me")
REGISTERED = seed_user_uid(f"{MARK}re")
STUDENT_1 = seed_user_uid(f"{MARK}s1")
STUDENT_2 = seed_user_uid(f"{MARK}s2")
ROLES = {
    TEACHER_A: "teacher",
    TEACHER_B: "teacher",
    ADMIN: "admin",
    MEMBER: "member",
    REGISTERED: "registered",
    STUDENT_1: "member",
    STUDENT_2: "member",
}
GROUP_A = f"group.{MARK}-a"
GROUP_B = f"group.{MARK}-b"

PAGE = "/teaching/forms"
FRAGMENT = "/teaching/forms/list-fragment"
#: Instructions longer than the 200-character cap, so a query can match in its first 200
#: characters and not in the rest.
LONG = (
    "Before you hand in a lab report, tick each part you included: the question, the "
    "hypothesis, the method, the results table, the graph, the discussion and the "
    "conclusion. Ask in class if you are unsure which part a paragraph belongs to."
)
TEMPLATES = {
    "weekly": (f"{MARK} weekly reflection", "Write a few lines about what you learned this week."),
    "lab": (f"{MARK} lab safety check-in", "Confirm the safety steps before the practical."),
    "report": (f"{MARK} lab report checklist", LONG),
}
BANNER = "Could not search form templates. Please try again."
#: The server's refusal of a stored instant `datetime()` cannot read.
REFUSED = "cannot be parsed"


class _World(TypedDict):
    services: Any  # boundary: the composed Services container
    driver: AsyncDriver
    clients: dict[str, httpx.AsyncClient]
    templates: dict[str, str]


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


async def _run(
    driver: AsyncDriver,
    query: str,
    **params: Any,  # boundary: Cypher parameters, each its own type
) -> None:
    async with driver.session() as session:
        await session.run(query, **params)


async def _wipe(driver: AsyncDriver) -> None:
    """What this module writes: its users, what they own, its groups, its templates and the
    submissions answering them."""
    await _run(
        driver,
        """
        MATCH (n)
        WHERE n.uid IN $users OR n.user_uid IN $users OR n.uid CONTAINS $mark
           OR ((n:FormTemplate OR n:FormSubmission) AND n.title STARTS WITH $mark)
        DETACH DELETE n
        """,
        users=list(ROLES),
        mark=MARK,
    )


async def _create_template(admin: httpx.AsyncClient, title: str, instructions: str) -> str:
    created = await admin.post(
        "/api/form-templates/create",
        json={
            "title": title,
            "instructions": instructions,
            "form_schema": [{"name": "answer", "type": "textarea", "label": "Answer"}],
        },
    )
    assert created.status_code == 201, created.text
    return str(created.json()["uid"])


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[_World]:
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe(driver)
    for uid, role in ROLES.items():
        await _run(
            driver,
            """
            MERGE (u:User {uid: $uid})
            SET u.title = $uid, u.display_name = $uid, u.email = $uid + '@example.com',
                u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
            """,
            uid=uid,
            role=role,
        )
    for group_uid, teacher, student in (
        (GROUP_A, TEACHER_A, STUDENT_1),
        (GROUP_B, TEACHER_B, STUDENT_2),
    ):
        made = await services.groups.create(
            Group(uid=group_uid, name=f"{MARK} {group_uid}", owner_uid=teacher)
        )
        assert made.is_ok, made
        joined = await services.groups.add_member(group_uid, student)
        assert joined.is_ok, joined

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="forms-search-door-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    callers = {
        "teacher_a": TEACHER_A,
        "teacher_b": TEACHER_B,
        "admin": ADMIN,
        "member": MEMBER,
        "registered": REGISTERED,
        "signed_out": None,
    }
    clients = {name: _client(app) for name in callers}
    try:
        for name, caller_uid in callers.items():
            if caller_uid is not None:
                assert (await clients[name].get(f"/sign-in/{caller_uid}")).status_code == 200
        templates = {
            key: await _create_template(clients["admin"], title, instructions)
            for key, (title, instructions) in TEMPLATES.items()
        }
        for student, group_uid, times in ((STUDENT_1, GROUP_A, 2), (STUDENT_2, GROUP_B, 1)):
            for n in range(times):
                sent = await services.form_submissions.submit_form(
                    user_uid=student,
                    form_template_uid=templates["weekly"],
                    form_data={"answer": f"answer {n}"},
                    title=f"{MARK} weekly answer {n}",
                    group_uid=group_uid,
                )
                assert sent.is_ok, sent
        yield {"services": services, "driver": driver, "clients": clients, "templates": templates}
    finally:
        for client in clients.values():
            await client.aclose()
        await _wipe(driver)


def _cards(html: str, world: _World) -> set[str]:
    """Which of this module's templates the answer draws, by the uid in its card's link
    (the query echo carries a title, never a uid)."""
    return {key for key, uid in world["templates"].items() if f"detail?uid={uid}" in html}


async def _get(world: _World, caller: str, door: str, q: str | None = None) -> httpx.Response:
    params = {} if q is None else {"q": q}
    return await world["clients"][caller].get(door, params=params)


# --------------------------------------------------------------------------- matches


@pytest.mark.parametrize("door", [PAGE, FRAGMENT])
async def test_a_teachers_search_draws_only_the_matching_templates(
    world: _World, door: str
) -> None:
    """The same query through the box's fragment and the page draws the template whose
    title matches, in any case, and leaves the others out; the blank page draws all three
    (the control: the instrument sees every card it could miss)."""
    everything = await _get(world, "teacher_a", PAGE)
    assert everything.status_code == 200
    assert _cards(everything.text, world) == {"weekly", "lab", "report"}

    answer = await _get(world, "teacher_a", door, f"{MARK} WEEKLY")

    assert answer.status_code == 200
    assert _cards(answer.text, world) == {"weekly"}
    assert f"1 template matches “{MARK} WEEKLY”" in answer.text


async def test_the_search_reads_instructions_as_well_as_titles(world: _World) -> None:
    """`hypothesis` is in one template's instructions and in no title."""
    answer = await _get(world, "teacher_a", FRAGMENT, "HYPOTHESIS")

    assert _cards(answer.text, world) == {"report"}


async def test_a_query_past_the_cap_is_searched_as_its_first_200_characters(world: _World) -> None:
    """The first 200 characters match the lab report's instructions; the 50 after them
    match nothing. Searched whole, the query would find no template."""
    query = LONG[:200] + "x" * 50
    whole = await world["services"].form_templates.search(query, limit=200)
    assert whole.is_ok and whole.value == [], "the premise: the whole query matches nothing"

    answer = await _get(world, "teacher_a", FRAGMENT, query)

    assert _cards(answer.text, world) == {"report"}


async def test_the_fragment_replaces_the_address(world: _World) -> None:
    typed = await _get(world, "teacher_a", FRAGMENT, f" {MARK} lab ")
    cleared = await _get(world, "teacher_a", FRAGMENT, "")

    assert typed.headers.get("hx-replace-url") == f"/teaching/forms?q={MARK}+lab"
    assert cleared.headers.get("hx-replace-url") == "/teaching/forms"
    assert _cards(typed.text, world) == {"lab", "report"}
    assert {"weekly", "lab", "report"} <= _cards(cleared.text, world)


async def test_no_match_is_said_and_draws_no_card(world: _World) -> None:
    """No match is its own sentence, not the empty corpus's state; the blank query in the
    same world draws cards (the counter-case for "no card")."""
    answer = await _get(world, "teacher_a", FRAGMENT, f"{MARK} zebra")

    assert answer.status_code == 200
    assert f"No form templates match “{MARK} zebra”." in answer.text
    assert "Create form templates to see them here." not in answer.text
    assert "View Submissions" not in answer.text
    assert _cards((await _get(world, "teacher_a", FRAGMENT, "")).text, world)


# --------------------------------------------------------------------------- who and how


@pytest.mark.parametrize(
    ("caller", "weekly_count"),
    [("teacher_a", "2 submissions"), ("teacher_b", "1 submission"), ("admin", "3 submissions")],
)
async def test_a_search_counts_only_what_the_caller_may_open(
    world: _World, caller: str, weekly_count: str
) -> None:
    """The badge in a search counts the caller's own classrooms: teacher A's two, teacher
    B's one — the other teacher's submissions exist and are not counted — and every
    classroom for the admin."""
    answer = await _get(world, caller, FRAGMENT, f"{MARK} weekly")

    assert _cards(answer.text, world) == {"weekly"}
    assert weekly_count in answer.text


@pytest.mark.parametrize("door", [PAGE, FRAGMENT])
@pytest.mark.parametrize(
    ("caller", "status"),
    [("signed_out", 401), ("registered", 403), ("member", 403), ("teacher_a", 200), ("admin", 200)],
)
async def test_the_door_is_a_teachers(world: _World, door: str, caller: str, status: int) -> None:
    answer = await _get(world, caller, door, f"{MARK} weekly")

    assert answer.status_code == status
    assert (_cards(answer.text, world) == {"weekly"}) is (status == 200)


@pytest.mark.parametrize("door", [PAGE, FRAGMENT])
async def test_both_doors_answer_get_only(world: _World, door: str) -> None:
    posted = await world["clients"]["teacher_a"].post(door, data={"q": f"{MARK} weekly"})
    read = await _get(world, "teacher_a", door, f"{MARK} weekly")

    assert posted.status_code == 405
    assert read.status_code == 200


# --------------------------------------------------------------------------- a failed search


@pytest_asyncio.fixture(loop_scope="session")
async def unreadable_template(world: _World) -> AsyncIterator[str]:
    """A template whose stored `created_at` no read accepts; removed after the test."""
    uid = await _create_template(world["clients"]["admin"], f"{MARK} broken survey", "Any.")
    await _run(
        world["driver"],
        "MATCH (t:FormTemplate {uid: $uid}) SET t.created_at = 'not-an-instant'",
        uid=uid,
    )
    try:
        yield uid
    finally:
        await _run(world["driver"], "MATCH (t:FormTemplate {uid: $uid}) DETACH DELETE t", uid=uid)


@pytest.mark.stores_unreadable_value(
    "a template stores an instant no read accepts: the server's refusal is the failure under test"
)
@pytest.mark.parametrize("door", [PAGE, FRAGMENT])
async def test_a_failed_search_answers_the_banner_and_no_card(
    world: _World, unreadable_template: str, door: str
) -> None:
    """The premise: the search admitting the unreadable template is refused by the server;
    the control: a search that does not admit it answers, and the door draws its card. The
    door answers the refused search with the banner at 200, and with no card, no no-match
    sentence and no empty state."""
    service = world["services"].form_templates
    refused = await service.search(f"{MARK} broken", limit=200)
    assert refused.is_error and REFUSED in refused.expect_error().message, refused
    sound = await service.search(f"{MARK} weekly", limit=200)
    assert sound.is_ok and [t.uid for t in sound.value] == [world["templates"]["weekly"]], sound
    control = await _get(world, "teacher_a", door, f"{MARK} weekly")
    assert _cards(control.text, world) == {"weekly"}

    answer = await _get(world, "teacher_a", door, f"{MARK} broken")

    assert answer.status_code == 200
    assert BANNER in answer.text
    assert "View Submissions" not in answer.text
    assert "No form templates" not in answer.text
    assert unreadable_template not in answer.text
