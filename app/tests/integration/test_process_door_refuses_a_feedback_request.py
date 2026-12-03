"""The owner's process door takes no pipeline override on an entry sent for review
=================================================================================

``POST /api/user-entries/process`` runs an entry's pipeline, or a per-run ``pipeline``
override. A run ends by writing the entry's status (``completed``, or ``failed`` when it
fails), so on a turn-in sent for review (stored pipeline ``teacher_review``) it would take the
entry off its teacher's queue — out of Needs review, or off the Waiting view with its revision
read as closed. The door refuses that override with a business error (422); the plain call on
such an entry stays the no-op its pipeline is; an override on any other entry still runs. The
ownership read answers first, so a stranger learns nothing about the entry.

The world is written through the app's own doors (``_revision_rig``): one exercise naming
teacher T. W, W2, W3 and W4 turn in for review and T sends each a revision (their entries wait
for a resubmission); A, A2, A3, A4 and A5 turn in for review (their entries await review); P
turns in asking no reviewer. X is a member who takes nothing. Each test acts on entries of its
own, so what one call wrote never decides another test's verdict.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.inbound.user_entry_api import FEEDBACK_REQUEST_NOT_REPROCESSED
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import record_statements
from tests.integration._activity_link_rig import signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision, turn_in

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzprocessdoor"
WAITING = ("W", "W2", "W3", "W4")
AWAITING = ("A", "A2", "A3", "A4", "A5")
STUDENTS = (*WAITING, *AWAITING, "P", "X")
WHO = ("T", *STUDENTS)
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
PROCESS = "/api/user-entries/process"
NO_SUCH_ENTRY_UID = "ue_0000000000000000"


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        skuel_app: FastHTMLApp,
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        entries: dict[str, str],
        revisions: dict[str, str],
    ) -> None:
        self.skuel_app = skuel_app
        self.driver = driver
        self.clients = clients
        self.entries = entries
        self.revisions = revisions

    async def stored(self, who: str) -> tuple[str, str]:
        rows = await _run(
            self.driver,
            "MATCH (e:Entity {uid: $uid}) RETURN e.status AS status, e.pipeline AS pipeline",
            uid=self.entries[who],
        )
        return rows[0]["status"], rows[0]["pipeline"]

    async def queue(self, view: str | None = None) -> set[str]:
        params = {"view": view} if view else {}
        page = (await self.clients["T"].get("/teaching/queue", params=params)).text
        return set(re.findall(r'href="/teaching/review/([^"]+)"', page))

    async def badge(self, viewer: str, student: str) -> str:
        """The badge on the card of the revision sent to ``student``, as ``viewer`` sees it."""
        page = (
            await self.clients[viewer].get(
                "/search/results", params={"entity_type": "revised_exercise"}
            )
        ).text
        for uid, body in _CARD.findall(page):
            if uid == self.revisions[student]:
                found = _BADGE.search(body)
                return html.unescape(found.group(1)).strip() if found else "-"
        return "no card"

    async def process(self, who: str, owner: str, **body: str) -> httpx.Response:
        return await self.clients[who].post(PROCESS, json={"uid": self.entries[owner], **body})


_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_BADGE = re.compile(r'data-revision-state="\w+"[^>]*>(.*?)</span>', re.DOTALL)


# boundary: a JSON error body is heterogeneous
def _answer(response: httpx.Response, uid: str) -> dict[str, Any]:
    """The error body, its uid and the moment it was written taken out."""
    body: dict[str, Any] = response.json()
    body.pop("timestamp", None)
    return json.loads(json.dumps(body).replace(uid, "<uid>"))


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", tmp_path_factory.mktemp("reports"))
    async with AsyncExitStack() as stack:
        c = {
            who: await stack.enter_async_context(signed_in_client(skuel_app, UIDS[who], MARKS[who]))
            for who in WHO
        }
        try:
            for who in WHO:
                await _run(
                    driver,
                    """
                    MATCH (u:User {uid: $uid})
                    SET u.display_name = $who, u.email = $uid + '@example.com',
                        u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                    """,
                    uid=UIDS[who],
                    who=who,
                    role="teacher" if who == "T" else "member",
                )
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: "Field notes on the kestrel"},
                teacher_uid=UIDS["T"],
            )
            entries: dict[str, str] = {}
            for who in STUDENTS:
                if who == "X":
                    continue
                started = await c[who].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text
                entries[who] = await turn_in(
                    c[who],
                    EX1,
                    f"{who.lower()}-v1",
                    body=f"{MARK} work - [ ] fill the kestrel feeder",
                    for_review=who != "P",
                )
            revisions = {
                who: await send_revision(driver, c["T"], entries[who], f"{MARK} revise {who}")
                for who in WAITING
            }
            yield World(
                skuel_app=skuel_app, driver=driver, clients=c, entries=entries, revisions=revisions
            )
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $mark OR n.entity_uid CONTAINS $mark DETACH DELETE n",
                mark=MARK,
            )


# =============================================================================
# The instrument
# =============================================================================


async def test_the_world_holds_waiting_and_awaiting_entries(world: World) -> None:
    assert {who: await world.stored(who) for who in ("W", "A", "P")} == {
        "W": ("revision_requested", "teacher_review"),
        "A": ("submitted", "teacher_review"),
        "P": ("active", "none"),
    }
    assert {world.entries[w] for w in WAITING} <= await world.queue("waiting")
    assert {world.entries[a] for a in AWAITING} <= await world.queue()


# =============================================================================
# The refusal
# =============================================================================


@pytest.mark.parametrize(("who", "pipeline"), [("W", "extract_activities"), ("W2", "llm_summary")])
async def test_an_override_on_an_entry_waiting_for_a_resubmission_is_refused(
    world: World, who: str, pipeline: str
) -> None:
    response = await world.process(who, who, pipeline=pipeline)

    assert {
        "answer": response.status_code,
        "refusal named": FEEDBACK_REQUEST_NOT_REPROCESSED in response.text,
        "stored": await world.stored(who),
        "on the Waiting view": world.entries[who] in await world.queue("waiting"),
        "the student's card": await world.badge(who, who),
        "the teacher's card": await world.badge("T", who),
    } == {
        "answer": 422,
        "refusal named": True,
        "stored": ("revision_requested", "teacher_review"),
        "on the Waiting view": True,
        "the student's card": "To do",
        "the teacher's card": "Not turned in",
    }


@pytest.mark.parametrize(("who", "pipeline"), [("A", "extract_activities"), ("A2", "llm_summary")])
async def test_an_override_on_an_entry_awaiting_review_is_refused(
    world: World, who: str, pipeline: str
) -> None:
    response = await world.process(who, who, pipeline=pipeline)

    assert {
        "answer": response.status_code,
        "refusal named": FEEDBACK_REQUEST_NOT_REPROCESSED in response.text,
        "stored": await world.stored(who),
        "in Needs review": world.entries[who] in await world.queue(),
    } == {
        "answer": 422,
        "refusal named": True,
        "stored": ("submitted", "teacher_review"),
        "in Needs review": True,
    }


async def test_the_teacher_still_acts_on_each_entry_after_a_refused_override(world: World) -> None:
    for who in ("W3", "A3"):
        refused = await world.process(who, who, pipeline="extract_activities")
        assert refused.status_code == 422, who

    approved = await world.clients["T"].post(f"/api/teaching/review/{world.entries['W3']}/approve")
    reported = await world.clients["T"].post(
        f"/api/teaching/review/{world.entries['A3']}/report",
        files={"feedback_file": ("fb.md", f"{MARK} feedback".encode(), "text/markdown")},
    )

    assert "Submission approved." in approved.text
    assert "Feedback submitted successfully." in reported.text
    assert await world.stored("W3") == ("completed", "teacher_review")
    assert await world.stored("A3") == ("completed", "teacher_review")


@pytest.mark.parametrize(
    "body", [{}, {"pipeline": "teacher_review"}], ids=["no override", "its own"]
)
@pytest.mark.parametrize(("who", "stored"), [("W4", "revision_requested"), ("A4", "submitted")])
async def test_the_plain_call_on_a_feedback_request_answers_200_and_changes_nothing(
    world: World, who: str, stored: str, body: dict[str, str]
) -> None:
    response = await world.process(who, who, **body)

    assert response.status_code == 200
    assert await world.stored(who) == (stored, "teacher_review")


async def test_an_override_on_an_entry_not_sent_for_review_still_runs(world: World) -> None:
    response = await world.process("P", "P", pipeline="extract_activities")

    assert response.status_code == 200
    assert (await world.stored("P"))[0] == "completed"


# =============================================================================
# A stranger, and what the door sends
# =============================================================================


@pytest.mark.parametrize("stranger", ["T", "X", "W2"])
async def test_a_stranger_gets_the_not_found_before_the_guard(world: World, stranger: str) -> None:
    """The entry's teacher, a member with nothing and another student: the same answer as a uid
    that names nothing — the refusal never tells a stranger the entry was sent for review."""
    for_someone_elses = await world.process(stranger, "W4", pipeline="extract_activities")
    for_nothing = await world.clients[stranger].post(
        PROCESS, json={"uid": NO_SUCH_ENTRY_UID, "pipeline": "extract_activities"}
    )

    assert for_someone_elses.status_code == for_nothing.status_code == 404
    assert FEEDBACK_REQUEST_NOT_REPROCESSED not in for_someone_elses.text
    assert _answer(for_someone_elses, world.entries["W4"]) == _answer(
        for_nothing, NO_SUCH_ENTRY_UID
    )
    assert await world.stored("W4") == ("revision_requested", "teacher_review")


async def test_the_refused_call_sends_what_the_plain_call_sends(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal answers from the entry the ownership read loaded: one statement, the one the
    plain call sends."""
    statements = record_statements(monkeypatch)

    _refused, refused_sent = await statements.measure(
        lambda: world.process("A5", "A5", pipeline="extract_activities")
    )
    _plain, plain_sent = await statements.measure(lambda: world.process("A5", "A5"))

    assert (refused_sent, plain_sent) == (1, 1)
