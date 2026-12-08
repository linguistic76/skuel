"""A revision outlives the entry it answers
=========================================

A revision answers one entry (``submission_uid``). The student can delete that entry (the API
door) and so can the teacher it asks (the student page's row delete); neither touches the
revision, which the teacher owns. The revision's state (``build_revision_state``) reads nothing
of the entry it answers: closed is the revision's own stamp (``answer_approved_at``, written by
the approval under the entry's lock), and a later version is sought by the revision's own
exercise and time. So a deleted answered entry leaves the state as it was, and deleting the
work a state rests on (a turn-in against the revision, a later version) re-opens it, since
nothing that answers the revision is left.

The world is written through the app's doors: one PathStep whose exercise EX1 names T, synced
from a content vault. Each learner is a case:

====  ==============================================================  ============  ===========
case  what happened                                                   deleted       reads
====  ==============================================================  ============  ===========
ApS   T approved v1                                                   v1, by S      closed
ApT   T approved v1                                                   v1, by T      closed
LvS   v2 (a later version of EX1) handed in after the revision        v1, by S      turned in
LvT   the same                                                        v1, by T      turned in
TxS   t1 turned in against the revision                               t1, by S      to do
TxT   the same                                                        t1, by T      to do
LxS   v2 handed in after the revision                                 v2, by S      to do
LxT   the same                                                        v2, by T      to do
H7    nothing turned in; v1 deleted, then EX1 handed in afresh (v2)  v1, by S      turned in
St    T approved v1                                                   nothing       closed
Rf    t1 turned in against the revision; then T's approval refused    nothing       turned in
====  ==============================================================  ============  ===========

Then the approval with what can race it: a turn-in against the revision, and the delete of the
entry it answers. Each mix has its control: the same rounds with the stamp taken out of the
approval's statement.

- One after the other, each order leaves its state. Approval then delete: closed, and to do
  without the stamp. Delete then approval: the approval is refused, to do. Approval then turn-in:
  the turn-in is refused and the revision closed, and without the stamp the turn-in lands.
  Turn-in then approval: the approval is refused (a newer version was handed in), turned in.
- At once, the second request held back a little, not at all, or the first: no round answers a
  server error, its two answers agree with each other and with the state it leaves, and that
  state is one an order leaves (or both landing, for the turn-in). No round is required to have
  sampled a given order.
"""

from __future__ import annotations

import asyncio
import html
import re
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from neo4j.time import DateTime

from adapters.inbound import teaching_api
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_state,
)
from core.models.exercises.revision_turn_in import REVISION_CLOSED_FOR_STUDENT
from core.ports.base_protocols import QueryExecutor
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision
from ui.learning_loop.revised_exercise import (
    REVIEW_IT_LABEL,
    SUBMIT_REVISION_LABEL,
    TURN_IN_AGAIN_LABEL,
    VIEW_THE_WORK_LABEL,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzrevisionoutlives"
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
CASES = ("ApS", "ApT", "LvS", "LvT", "TxS", "TxT", "LxS", "LxT", "H7", "St", "Rf")
#: the learners of the approval at once: (mix, arm)
AT_ONCE = {
    ("delete", "stamp"): "Od1", ("delete", "control"): "Od0",
    ("turn-in", "stamp"): "Ot1", ("turn-in", "control"): "Ot0",
}  # fmt: skip
WHO = ("T", *CASES, *AT_ONCE.values())
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {who: "Ms Rivera" if who == "T" else f"Pupil {who}" for who in WHO}

#: case -> the one rule's state for its revision, after what happened
STATE = {
    "ApS": "closed", "ApT": "closed", "LvS": "turned_in", "LvT": "turned_in", "TxS": "to_do",
    "TxT": "to_do", "LxS": "to_do", "LxT": "to_do", "H7": "turned_in", "St": "closed",
    "Rf": "turned_in",
}  # fmt: skip

#: (case, reader) -> (the line's kind, how its text starts, its link: (label, the entry) or
#: None); None: no line
type Line = tuple[str, str, tuple[str, str] | None] | None


def _lines(case: str) -> dict[str, Line]:
    name = NAMES[case]
    approved_and_kept: dict[str, Line] = {
        "student": (
            "approved",
            "Your teacher approved your work: there is nothing more to turn in.",
            ("View the approved work →", "v1"),
        ),
        "teacher": ("approved", f"You approved {name}'s work.", (VIEW_THE_WORK_LABEL, "v1")),
    }
    approved_and_deleted: dict[str, Line] = {
        "student": (
            "approved",
            "Your teacher approved your work: there is nothing more to turn in.",
            None,
        ),
        "teacher": ("approved", f"You approved {name}'s work. It has since been deleted.", None),
    }
    later_version: dict[str, Line] = {
        "student": (
            "later_version",
            "You turned in a newer version of this exercise on ",
            ("View it →", "v2"),
        ),
        "teacher": (
            "later_version",
            f"{name} turned in a newer version of the exercise on ",
            (REVIEW_IT_LABEL, "v2"),
        ),
    }
    to_do: dict[str, Line] = {
        "student": None,
        "teacher": ("to_do", f"{name} has not turned this in yet.", None),
    }
    turned_in: dict[str, Line] = {
        "student": ("turn_in", "You turned this in on ", ("View what you turned in →", "t1")),
        "teacher": ("turn_in", f"{name} turned this in on ", (REVIEW_IT_LABEL, "t1")),
    }
    return {
        "ApS": approved_and_deleted, "ApT": approved_and_deleted, "LvS": later_version,
        "LvT": later_version, "TxS": to_do, "TxT": to_do, "LxS": to_do, "LxT": to_do,
        "H7": later_version, "St": approved_and_kept, "Rf": turned_in,
    }[case]  # fmt: skip


#: case -> the turn-in the student's page offers (None: none)
STUDENT_BUTTON = {
    "ApS": None, "ApT": None, "LvS": TURN_IN_AGAIN_LABEL, "LvT": TURN_IN_AGAIN_LABEL,
    "TxS": SUBMIT_REVISION_LABEL, "TxT": SUBMIT_REVISION_LABEL, "LxS": SUBMIT_REVISION_LABEL,
    "LxT": SUBMIT_REVISION_LABEL, "H7": TURN_IN_AGAIN_LABEL, "St": None, "Rf": TURN_IN_AGAIN_LABEL,
}  # fmt: skip

#: the approval's answer once it is refused for a newer version, and once its status is not
#: approvable (the entry approved already, or deleted under it)
APPROVAL_REFUSED = ("A newer version of this work has been handed in", "approvable status")
#: the approval's answer once the entry is deleted: before its reads, or under its lock
APPROVAL_OF_A_DELETED_ENTRY = ("could not be found", "approvable status")
APPROVED = "Submission approved."
#: how many times each mix is sent at once, per arm
SENDS = 12
#: how long one request of a pair waits before it is sent (seconds; negative: the approval
#: waits), so that either order can come first; no round requires one
OFFSETS = (0.0, 0.03, -0.03, 0.0, 0.01, -0.01)
#: rounds per order and arm, one request awaited before the other is sent
ROUNDS_IN_ORDER = 2


class World:
    """The graph the doors wrote, the signed-in clients, and each case's entries and revision."""

    def __init__(
        self,
        *,
        services: Any,  # boundary: the composed app's Services container
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
    ) -> None:
        self.services = services
        self.driver = driver
        self.clients = clients
        #: (case, "v1" | "v2" | "t1") -> entry uid
        self.entries: dict[tuple[str, str], str] = {}
        #: case -> the revision's uid
        self.revisions: dict[str, str] = {}
        #: case -> what the approval answered, where the world sends one
        self.approvals: dict[str, str] = {}

    async def hand_in(self, who: str, target: str, key: str, *, review: bool = True) -> str:
        data = {"fulfills_exercise_uid": target}
        if review:
            data |= {"pipeline": "teacher_review", "audience": "teachers"}
        sent = await self.clients[who].post(
            "/api/user-entries/upload",
            files={"file": (f"{who}-{key}.md", f"{MARK} {who} {key}".encode(), "text/markdown")},
            data=data,
        )
        assert sent.status_code == 201, (who, key, sent.text)
        self.entries[(who, key)] = str(sent.json()["user_entry"]["uid"])
        return self.entries[(who, key)]

    async def approve(self, entry_uid: str) -> httpx.Response:
        return await self.clients["T"].post(f"/api/teaching/review/{entry_uid}/approve")

    async def delete(self, deleter: str, who: str, entry_uid: str) -> httpx.Response:
        """``deleter`` "S": the student's API door; "T": the teacher's row delete."""
        if deleter == "S":
            return await self.clients[who].post(
                "/api/user-entries/delete", params={"uid": entry_uid}
            )
        return await self.clients["T"].post(f"/api/teaching/submissions/{entry_uid}/delete")

    async def state(self, revision_uid: str) -> str:
        """The one rule's state for the revision, read as every reader composes it."""
        rows = await _run(
            self.driver,
            f"MATCH (r:Entity:RevisedExercise {{uid: $uid}}) RETURN {build_revision_state('r')} AS s",
            uid=revision_uid,
        )
        return str(rows[0]["s"])

    async def page(self, who: str, case: str) -> str:
        page = await self.clients[who].get(
            "/revised-exercises/detail", params={"uid": self.revisions[case]}
        )
        assert page.status_code == 200, page.text[:300]
        start = page.text.index('data-revision-heading="1"')
        return page.text[start : page.text.index("</main>", start)]

    async def card(self, who: str, case: str) -> str:
        """The state word the `/search` card gives ``who`` for the case's revision."""
        page = (
            await self.clients[who].get(
                "/search/results", params={"entity_type": "revised_exercise"}
            )
        ).text
        for uid, body in _CARD.findall(page):
            if uid == self.revisions[case]:
                found = _STATE.search(body)
                assert found, body[:300]
                return found.group(1)
        raise AssertionError(f"no card for {case} on {who}'s search")


_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_STATE = re.compile(r'data-revision-state="(\w+)"')
_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)
_LINE = re.compile(r'<p[^>]*data-revision-line="(\w+)"[^>]*>(.*?)</p>', re.DOTALL)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text))).strip()


def _links(markup: str) -> list[tuple[str, str]]:
    return [(_plain(label), html.unescape(href)) for href, label in _ANCHOR.findall(markup)]


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


async def _set_up(w: World, case: str) -> None:
    """v1 handed in for review and the revision sent on it; then what the case does."""
    v1 = await w.hand_in(case, EX1, "v1")
    w.revisions[case] = await send_revision(w.driver, w.clients["T"], v1, f"{MARK} {case}")
    deleter = case[-1] if case[:2] in ("Ap", "Lv", "Tx", "Lx") else "S"
    match case[:2]:
        case "Ap" | "St":
            approved = await w.approve(v1)
            assert APPROVED in approved.text, approved.text[:300]
            if case == "St":
                return
            deleted = await w.delete(deleter, case, v1)
        case "Lv":
            await w.hand_in(case, EX1, "v2")
            deleted = await w.delete(deleter, case, v1)
        case "Tx":
            t1 = await w.hand_in(case, w.revisions[case], "t1")
            deleted = await w.delete(deleter, case, t1)
        case "Lx":
            v2 = await w.hand_in(case, EX1, "v2")
            deleted = await w.delete(deleter, case, v2)
        case "H7":
            deleted = await w.delete(deleter, case, v1)
            assert deleted.status_code == 200, deleted.text
            assert await w.state(w.revisions[case]) == "to_do"
            await w.hand_in(case, EX1, "v2")
            return
        case "Rf":
            await w.hand_in(case, w.revisions[case], "t1")
            w.approvals[case] = html.unescape((await w.approve(v1)).text)
            return
        case _:
            raise AssertionError(case)
    assert deleted.status_code == 200, deleted.text


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", tmp_path_factory.mktemp("reports"))
    async with AsyncExitStack() as stack:
        clients = {
            who: await stack.enter_async_context(signed_in_client(skuel_app, UIDS[who], MARKS[who]))
            for who in WHO
        }
        try:
            for who in WHO:
                await _run(
                    driver,
                    """
                    MATCH (u:User {uid: $uid})
                    SET u.display_name = $name, u.email = $uid + '@example.com',
                        u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                    """,
                    uid=UIDS[who],
                    name=NAMES[who],
                    role="teacher" if who == "T" else "member",
                )
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: "Field notes on the kestrel"},
                teacher_uid=UIDS["T"],
            )
            for learner in (*CASES, *AT_ONCE.values()):
                started = await clients[learner].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text
            w = World(services=skuel_app.state.services, driver=driver, clients=clients)
            for case in CASES:
                await _set_up(w, case)
            yield w
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $m OR n.entity_uid CONTAINS $m DETACH DELETE n",
                m=MARK,
            )


# ============================================================================
# 1. What each case reads, for both readers
# ============================================================================


@pytest.mark.parametrize("case", CASES)
async def test_the_card_and_the_page_read_the_state_the_case_leaves(
    world: World, case: str
) -> None:
    for who in (case, "T"):
        assert await world.card(who, case) == STATE[case], who
        found = _STATE.search(await world.page(who, case))
        assert found is not None and found.group(1) == STATE[case], who


@pytest.mark.parametrize("reader", ["student", "teacher"])
@pytest.mark.parametrize("case", CASES)
async def test_the_line_keeps_the_state_and_opens_only_an_entry_that_is_there(
    world: World, case: str, reader: str
) -> None:
    who = case if reader == "student" else "T"
    found = _LINE.search(await world.page(who, case))

    expected = _lines(case)[reader]
    if expected is None:
        assert found is None
        return
    kind, lead, link = expected
    assert found is not None and found.group(1) == kind
    assert _plain(found.group(2)).startswith(lead), _plain(found.group(2))
    links = _links(found.group(2))
    if link is None:
        assert links == []
        return
    label, key = link
    page = "/gradebook/{}" if reader == "student" else "/teaching/review/{}"
    assert links == [(label, page.format(world.entries[(case, key)]))]
    assert (await world.clients[who].get(links[0][1])).status_code == 200


@pytest.mark.parametrize("case", CASES)
async def test_the_student_is_offered_the_turn_in_the_state_allows(world: World, case: str) -> None:
    offered = [
        label
        for label, _href in _links(await world.page(case, case))
        if label in (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)
    ]

    assert offered == ([STUDENT_BUTTON[case]] if STUDENT_BUTTON[case] else [])


@pytest.mark.parametrize("case", ["ApS", "ApT"])
async def test_the_turn_in_door_refuses_a_revision_whose_approved_work_is_deleted(
    world: World, case: str
) -> None:
    submit = await world.clients[case].get(
        "/submissions/submit", params={"exercise_uid": world.revisions[case]}
    )
    refused = await world.clients[case].post(
        "/api/user-entries/upload",
        files={"file": ("again.md", f"{MARK} again".encode(), "text/markdown")},
        data={
            "fulfills_exercise_uid": world.revisions[case],
            "pipeline": "teacher_review",
            "audience": "teachers",
        },
    )

    assert submit.status_code == 200
    assert 'name="fulfills_exercise_uid"' not in submit.text
    assert REVISION_CLOSED_FOR_STUDENT in _plain(submit.text)
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "BUSINESS_REVISION_CLOSED"
    assert await world.state(world.revisions[case]) == "closed"


# ============================================================================
# 2. The stamp
# ============================================================================


async def test_the_approval_stamps_each_revision_answering_the_entry_and_no_other(
    world: World,
) -> None:
    """The stamp is the approval's own: a typed instant equal to the entry's ``updated_at`` the
    same statement writes, on the revisions that answer the approved entry and on no other."""
    rows = await _run(
        world.driver,
        """
        UNWIND $revisions AS revision
        MATCH (r:Entity:RevisedExercise {uid: revision})
        OPTIONAL MATCH (answered:Entity:UserEntry {uid: r.submission_uid})
        RETURN r.uid AS uid, r.answer_approved_at AS stamp, answered.updated_at AS approved_at,
               answered.status AS status
        """,
        revisions=list(world.revisions.values()),
    )
    by_case = {
        case: row for row in rows for case, uid in world.revisions.items() if uid == row["uid"]
    }

    assert {case for case, row in by_case.items() if row["stamp"] is not None} == {
        "ApS", "ApT", "St"
    }  # fmt: skip
    kept = by_case["St"]
    assert isinstance(kept["stamp"], DateTime)
    assert kept["status"] == "completed" and kept["stamp"] == kept["approved_at"]


async def test_a_refused_approval_stamps_nothing(world: World) -> None:
    assert any(why in world.approvals["Rf"] for why in APPROVAL_REFUSED), world.approvals["Rf"]
    rows = await _run(
        world.driver,
        "MATCH (r:Entity:RevisedExercise {uid: $uid}) RETURN r.answer_approved_at AS stamp",
        uid=world.revisions["Rf"],
    )
    assert rows == [{"stamp": None}]


# ============================================================================
# 3. The approval with what can race it: one after the other, and at once
# ============================================================================


def _without_the_stamp(backend: QueryExecutor, patch: pytest.MonkeyPatch) -> list[int]:
    """The approval's statement sent with its stamp taken out; answers how many it was taken
    from (the control's own check that it took something out)."""
    from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import (
        stamp_answering_revisions,
    )

    stamp = stamp_answering_revisions("ku")
    original = backend.execute_query
    taken: list[int] = []

    # boundary: a statement's parameters and rows, as the driver takes and answers them
    async def execute_query(
        query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        if stamp in query:
            taken.append(1)
            query = query.replace(stamp, "")
        return await original(query, params)

    patch.setattr(backend, "execute_query", execute_query)
    return taken


async def _paired(
    first: Awaitable[httpx.Response], second: Awaitable[httpx.Response], offset: float
) -> tuple[httpx.Response, httpx.Response]:
    """Both sent at once; a positive offset holds the second back, a negative one the first."""

    async def later(send: Awaitable[httpx.Response], wait: float) -> httpx.Response:
        await asyncio.sleep(wait)
        return await send

    return await asyncio.gather(later(first, max(-offset, 0.0)), later(second, max(offset, 0.0)))


async def _round(w: World, who: str) -> tuple[str, str]:
    """A fresh hand-in for review and a revision on it: (the entry, the revision)."""
    entry = await w.hand_in(who, EX1, f"v{len(w.entries)}")
    return entry, await send_revision(w.driver, w.clients["T"], entry, f"{MARK} {who}")


def _other(
    w: World, mix: str, who: str, entry: str, revision: str, i: int, key: str
) -> Awaitable[httpx.Response]:
    """The request that races the approval: the delete of its entry (round ``i`` even, the
    student's door; odd, the teacher's), or a turn-in against the revision asking for review."""
    if mix == "delete":
        return w.delete("ST"[i % 2], who, entry)
    return w.clients[who].post(
        "/api/user-entries/upload",
        files={"file": (f"{key}.md", f"{MARK} {who} {key}".encode(), "text/markdown")},
        data={
            "fulfills_exercise_uid": revision,
            "pipeline": "teacher_review",
            "audience": "teachers",
        },
    )


#: (mix, the request sent first, arm) -> (the approval lands, the other request's status, the
#: revision's state): one awaited before the other is sent, so each order is the one asked for
IN_ORDER = {
    ("delete", "approval", "stamp"): (True, 200, "closed"),
    ("delete", "approval", "control"): (True, 200, "to_do"),
    ("delete", "other", "stamp"): (False, 200, "to_do"),
    ("delete", "other", "control"): (False, 200, "to_do"),
    ("turn-in", "approval", "stamp"): (True, 422, "closed"),
    ("turn-in", "approval", "control"): (True, 201, "turned_in"),
    ("turn-in", "other", "stamp"): (False, 201, "turned_in"),
    ("turn-in", "other", "control"): (False, 201, "turned_in"),
}  # fmt: skip


@pytest.mark.parametrize(("mix", "first", "arm"), list(IN_ORDER))
async def test_one_after_the_other_each_order_leaves_its_state(
    world: World, mix: str, first: str, arm: str
) -> None:
    """Approval then delete: closed, and to do without the stamp. Delete then approval: the
    approval refused, to do. Approval then turn-in: the turn-in refused and the revision closed,
    and the turn-in landing without the stamp. Turn-in then approval: the approval refused (a
    newer version was handed in), turned in."""
    w, who = world, AT_ONCE[(mix, arm)]
    lands, status, state = IN_ORDER[(mix, first, arm)]
    with pytest.MonkeyPatch.context() as patch:
        taken = (
            _without_the_stamp(w.services.teacher_review.user_entry_backend, patch)
            if arm == "control"
            else []
        )
        for i in range(ROUNDS_IN_ORDER):
            entry, revision = await _round(w, who)
            key = f"in-order-{first}-{i}"
            if first == "approval":
                approved = await w.approve(entry)
                other = await _other(w, mix, who, entry, revision, i, key)
            else:
                other = await _other(w, mix, who, entry, revision, i, key)
                approved = await w.approve(entry)
            words = html.unescape(approved.text)

            assert approved.status_code < 500, words[:300]
            assert (APPROVED in words) is lands, words[:300]
            if not lands:
                refusals = APPROVAL_OF_A_DELETED_ENTRY if mix == "delete" else APPROVAL_REFUSED
                assert any(why in words for why in refusals), words[:300]
            assert other.status_code == status, other.text[:300]
            if status == 422:
                assert other.json()["code"] == "BUSINESS_REVISION_CLOSED", other.text
            if mix == "delete":
                assert not await _run(w.driver, "MATCH (e {uid: $u}) RETURN e", u=entry)
            assert await w.state(revision) == state

    if arm == "control" and first == "approval":
        assert taken, "the control took no stamp out"


#: (mix, arm) -> what an at-once round may leave: which write came first, and the state
AT_ONCE_LEAVES = {
    ("delete", "stamp"): {"approval first: closed", "delete first: to_do"},
    ("delete", "control"): {"approval first: to_do", "delete first: to_do"},
    ("turn-in", "stamp"): {
        "approval first: closed", "turn-in first: turned_in", "both landed: turned_in"
    },
    ("turn-in", "control"): {"turn-in first: turned_in", "both landed: turned_in"},
}  # fmt: skip


@pytest.mark.parametrize("arm", ["stamp", "control"])
@pytest.mark.parametrize("mix", ["delete", "turn-in"])
async def test_at_once_each_round_answers_no_server_error_and_leaves_what_an_order_leaves(
    world: World, mix: str, arm: str
) -> None:
    """Whatever order the schedule gives: no server error, the two answers agree with each other
    and with the state the round leaves, and that state is one an order leaves. Without the
    stamp no round is closed and the turn-in door refuses nothing."""
    w, who = world, AT_ONCE[(mix, arm)]
    with pytest.MonkeyPatch.context() as patch:
        if arm == "control":
            _without_the_stamp(w.services.teacher_review.user_entry_backend, patch)
        for i in range(SENDS):
            entry, revision = await _round(w, who)
            approved, other = await _paired(
                w.approve(entry),
                _other(w, mix, who, entry, revision, i, f"at-once-{i}"),
                OFFSETS[i % len(OFFSETS)],
            )
            words = html.unescape(approved.text)

            assert approved.status_code < 500 and other.status_code < 500, (
                i,
                words[:300],
                other.text[:300],
            )
            landed = APPROVED in words
            if mix == "delete":
                assert other.status_code == 200, other.text
                assert not await _run(w.driver, "MATCH (e {uid: $u}) RETURN e", u=entry)
                if not landed:
                    assert any(why in words for why in APPROVAL_OF_A_DELETED_ENTRY), words[:300]
                first = "approval first" if landed else "delete first"
            else:
                if other.status_code == 422:
                    assert landed and other.json()["code"] == "BUSINESS_REVISION_CLOSED", other.text
                else:
                    assert other.status_code == 201, other.text
                if not landed:
                    assert any(why in words for why in APPROVAL_REFUSED), words[:300]
                first = (
                    "approval first" if other.status_code == 422
                    else "both landed" if landed
                    else "turn-in first"
                )  # fmt: skip
            outcome = f"{first}: {await w.state(revision)}"
            assert outcome in AT_ONCE_LEAVES[(mix, arm)], (i, outcome)
