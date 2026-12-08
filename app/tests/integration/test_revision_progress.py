"""A revised exercise's progress, one rule for every reader, and the Waiting view that follows it
=================================================================================================

A revision is in one of three states (``build_revision_state``): **turned in** — its student
turned in against it, or handed in a later version of the same exercise after it was sent,
whatever reviewer that turn-in asks; **closed** — its teacher approved the entry it answers
instead of waiting for a resubmission; **to do** — neither. Every reader composes the one rule:
the `/search` card ("To do" / "Turned in" / "Closed: work approved" to the student, "Not turned
in" / "Turned in" / "Closed: you approved" to the teacher), the Progress choices (a closed
revision is under "All" only), the user context's pending revisions (newest first, cut at
five) and so the daily plan and the next-action alert, and the review queue's Waiting view,
which keeps an entry only while it has no revision or a revision answering it is still to do —
on the queue page, on the student page's Revision Requested bucket and on the review-queue API.

The world is written through the app's own doors (``_revision_rig``): one PathStep whose two
exercises name teachers T (EX1) and T2 (EX2), synced from a content vault. Each revision is a
case:

====  =====  ====  ===============================================================================
rev   to     from  the case
====  =====  ====  ===============================================================================
R1    S      T     S turned in against it (then T sent R5 on that turn-in)
R2    S2     T     open; T's own turn-in against R2 stands — the control: never counts
R3    S      T2    open, the second teacher's
R4    S2     T2    S2 turned in against it
R5    S      T     open, sent on S's R1 turn-in
R6    S3     T     T approved the entry after sending R6
R7    S4     T     S4 handed in a later version of EX1 (for review)
R8    S5     T     S5 handed in a later version of EX1, and T reported on it
R9    S6     T     S6 turned in against R9, T's approval landing before its request
R10   S7     T     S7 turned in against R10 asking no reviewer
R11   S8     T     S8 handed in a later version of EX1 asking no reviewer
R12   S9     T     T approved the entry, then S9 handed in a later version of EX1
R13   S10    T     S10 handed in v2 asking no reviewer BEFORE R13 was sent on v1; then v3
R14   S11    T     sent back to back with R15 (the pending revisions' order)
R15   S11    T2    sent back to back with R14
====  =====  ====  ===============================================================================

S12's entry is ``revision_requested`` with no revision answering it (no door writes one; the
fixture sets the status on a turned-in entry). Other students' later versions of EX1 never
close R2. X is a member with nothing; T3 a teacher who sent nothing. After every turn-in T's
classroom takes S3, S4, S7, S8, S10 and S12, so their student pages open. The writers below
the turn-in door's rule write R2's and R9's cases (``_revision_rig``): R2's, the sender's own
turn-in, the door does not make; R9's order is the tie (its state, turned in on an approved
entry, a turn-in asking no one and then the approval also make).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.inbound.fasthtml_types import FastHTMLApp
from core.config.intelligence_tier import IntelligenceTier
from core.models.enums.entity_enums import EntityStatus
from core.models.type_hints import UserUID
from core.orchestrator.teacher_orchestrator import TeacherOrchestrator
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import record_statements
from tests.integration._activity_link_rig import create, signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import (
    request_after_approval,
    send_revision,
    turn_in,
    turn_in_as_its_sender,
)

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzrevisionprogress"
TEACHERS = ("T", "T2", "T3")
STUDENTS = ("S", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11", "S12")
WHO = (*TEACHERS, *STUDENTS, "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {
    "T": "Ms Rivera", "T2": "Mr Okafor", "T3": "Ms Haddad", "S": "Sam", "S2": "Lee",
    "S3": "Ana", "S4": "Ravi", "S5": "Noor", "S6": "Ivo", "S7": "Mia", "S8": "Zoe",
    "S9": "Omar", "S10": "Bea", "S11": "Cal", "S12": "Dee", "X": "Kim",
}  # fmt: skip
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
EX2 = f"ex.{MARK}.hedgerow"
CLASSROOM = ("S3", "S4", "S7", "S8", "S10", "S12")
REVISED = {"entity_type": "revised_exercise"}

#: Each reader's revisions on `/search` and the badge each card carries.
CARDS: dict[str, dict[str, str]] = {
    "T": {
        "R1": "Turned in", "R2": "Not turned in", "R5": "Not turned in",
        "R6": "Closed: you approved", "R7": "Turned in", "R8": "Turned in", "R9": "Turned in",
        "R10": "Turned in", "R11": "Turned in", "R12": "Closed: you approved",
        "R13": "Turned in", "R14": "Not turned in",
    },
    "T2": {"R3": "Not turned in", "R4": "Turned in", "R15": "Not turned in"},
    "T3": {},
    "S": {"R1": "Turned in", "R3": "To do", "R5": "To do"},
    "S2": {"R2": "To do", "R4": "Turned in"},
    "S3": {"R6": "Closed: work approved"},
    "S4": {"R7": "Turned in"},
    "S5": {"R8": "Turned in"},
    "S6": {"R9": "Turned in"},
    "S7": {"R10": "Turned in"},
    "S8": {"R11": "Turned in"},
    "S9": {"R12": "Closed: work approved"},
    "S10": {"R13": "Turned in"},
    "S11": {"R14": "To do", "R15": "To do"},
    "S12": {},
    "X": {},
}  # fmt: skip
_TO_DO = ("To do", "Not turned in")

#: Each student's pending revisions, newest first.
PENDING: dict[str, list[str]] = {
    "S": ["R5", "R3"], "S2": ["R2"], "S3": [], "S4": [], "S5": [], "S6": [], "S7": [],
    "S8": [], "S9": [], "S10": [], "S11": ["R15", "R14"], "S12": [], "X": [],
}  # fmt: skip

#: Each teacher's Waiting view (the entries, by name) — the queue page and the API alike.
WAITING: dict[str, set[str]] = {
    "T": {"S/R1", "S11/EX1", "S2/EX1", "S12/EX1"},
    "T2": {"S/EX2", "S11/EX2"},
    "T3": set(),
}

#: Each classroom student's page: section -> the entries in it.
BUCKETS: dict[str, dict[str, set[str]]] = {
    "S3": {"pending": set(), "revision": set(), "completed": {"S3/EX1"}},
    "S4": {"pending": {"S4/EX1-again"}, "revision": set(), "completed": {"S4/EX1"}},
    "S7": {"pending": set(), "revision": set(), "completed": {"S7/EX1"}},
    "S8": {"pending": set(), "revision": set(), "completed": {"S8/EX1"}},
    "S10": {"pending": {"S10/EX1-v3"}, "revision": set(), "completed": {"S10/EX1"}},
    "S12": {"pending": set(), "revision": {"S12/EX1"}, "completed": set()},
}


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        skuel_app: FastHTMLApp,
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        revisions: dict[str, str],
        entries: dict[str, str],
        doors: dict[str, str],
        before: dict[str, Any],  # boundary: the readings the fixture took before Bea's v3
    ) -> None:
        self.skuel_app = skuel_app
        self.driver = driver
        self.clients = clients
        self.revisions = revisions
        self.entries = entries
        self.doors = doors
        self.before = before
        self.name_of = {uid: name for name, uid in (*revisions.items(), *entries.items())}

    async def cards(self, who: str, **params: str) -> dict[str, str]:
        """The revision cards `/search/results` draws for ``who``: name -> badge text."""
        page = (await self.clients[who].get("/search/results", params={**REVISED, **params})).text
        return _cards(page, self.name_of)

    async def waiting(self, who: str) -> set[str]:
        page = (await self.clients[who].get("/teaching/queue", params={"view": "waiting"})).text
        return {self.name_of[uid] for uid in re.findall(r'href="/teaching/review/([^"]+)"', page)}

    async def pending(self, who: str) -> list[str]:
        services = self.skuel_app.state.services
        user = UserUID(UIDS[who])
        await services.user.activity.invalidate_context(user, immediate=True)
        context = await services.user.get_rich_unified_context(user)
        assert context.is_ok, context
        return [self.name_of[row["uid"]] for row in context.value.pending_revised_exercises]


_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_BADGE = re.compile(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)


def _cards(page: str, name_of: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for uid, body in _CARD.findall(page):
        badge = _BADGE.search(body)
        out[name_of[uid]] = html.unescape(badge.group(2)).strip() if badge else "-"
    return out


def _sections(page: str, name_of: dict[str, str]) -> dict[str, set[str]]:
    """The student page's three submission sections: slug -> the entries in it."""
    parts = re.split(r"x-show=\"section === '(\w+)'\"", page)
    return {
        slug: {name_of[uid] for uid in re.findall(r"/api/teaching/review/([^/\"]+)/panel", body)}
        for slug, body in zip(parts[1::2], parts[2::2], strict=False)
        if slug in ("pending", "revision", "completed")
    }


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text))).strip()


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    from contextlib import AsyncExitStack

    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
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
                    SET u.display_name = $name, u.email = $uid + '@example.com',
                        u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                    """,
                    uid=UIDS[who],
                    name=NAMES[who],
                    role="teacher" if who in TEACHERS else "member",
                )
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: "Field notes on the kestrel", EX2: "Map the hedgerow"},
                teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )
            for learner in STUDENTS:
                started = await c[learner].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text

            async def hand_in(who: str, exercise: str, name: str, *, review: bool = True) -> str:
                return await turn_in(
                    c[who], exercise, name, body=f"{MARK} work {name}", for_review=review
                )

            e: dict[str, str] = {}
            for who, exercise in (
                ("S", EX1), ("S", EX2), ("S2", EX1), ("S2", EX2), ("S3", EX1), ("S4", EX1),
                ("S5", EX1), ("S6", EX1), ("S7", EX1), ("S8", EX1), ("S9", EX1), ("S10", EX1),
                ("S11", EX1), ("S11", EX2), ("S12", EX1),
            ):  # fmt: skip
                key = f"{who}/{'EX1' if exercise == EX1 else 'EX2'}"
                e[key] = await hand_in(who, exercise, key.lower().replace("/", "-"))
            e["S10/EX1-v2"] = await hand_in("S10", EX1, "s10-ex1-v2", review=False)
            needs_review = (await c["T"].get("/teaching/queue")).text
            doors = {"v1 in Needs review after v2": str(e["S10/EX1"] in needs_review)}
            r: dict[str, str] = {}
            for rev, teacher, entry in (
                ("R1", "T", "S/EX1"), ("R2", "T", "S2/EX1"), ("R3", "T2", "S/EX2"),
                ("R4", "T2", "S2/EX2"), ("R6", "T", "S3/EX1"), ("R7", "T", "S4/EX1"),
                ("R8", "T", "S5/EX1"), ("R9", "T", "S6/EX1"), ("R10", "T", "S7/EX1"),
                ("R11", "T", "S8/EX1"), ("R12", "T", "S9/EX1"), ("R13", "T", "S10/EX1"),
                ("R14", "T", "S11/EX1"), ("R15", "T2", "S11/EX2"),
            ):  # fmt: skip
                r[rev] = await send_revision(driver, c[teacher], e[entry], f"{MARK} {rev} kestrel")
            second = await c["T2"].post(
                f"/api/teaching/review/{e['S/EX2']}/revision",
                data={"instructions": f"{MARK} a second revision", "fp_count": "0"},
            )
            doors["second revision"] = _plain(second.text)
            e["S/R1"] = await hand_in("S", r["R1"], "s-r1")
            e["S2/R4"] = await hand_in("S2", r["R4"], "s2-r4")
            r["R5"] = await send_revision(driver, c["T"], e["S/R1"], f"{MARK} R5 kestrel")
            e["T/R2"] = await turn_in_as_its_sender(
                services, UIDS["T"], r["R2"], "t-own-r2", body=f"{MARK} teacher answer"
            )
            unrevised = await c["T2"].post(f"/api/teaching/review/{e['S2/R4']}/approve")
            doors["approve with no revision"] = _plain(unrevised.text)
            for entry in ("S3/EX1", "S9/EX1"):
                approved = await c["T"].post(f"/api/teaching/review/{e[entry]}/approve")
                assert "Submission approved." in approved.text, approved.text
            e["S4/EX1-again"] = await hand_in("S4", EX1, "s4-ex1-again")
            e["S5/EX1-again"] = await hand_in("S5", EX1, "s5-ex1-again")
            reported = await c["T"].post(
                f"/api/teaching/review/{e['S5/EX1-again']}/report",
                files={"feedback_file": ("fb.md", f"{MARK} feedback".encode(), "text/markdown")},
            )
            assert "Feedback submitted successfully." in reported.text, reported.text

            async def approve_s6() -> None:
                approved = await c["T"].post(f"/api/teaching/review/{e['S6/EX1']}/approve")
                assert "Submission approved." in approved.text, approved.text

            # R9 turned in while open, the approval landing before the turn-in's request.
            async with request_after_approval(services, approve_s6):
                e["S6/R9"] = await hand_in("S6", r["R9"], "s6-r9")
            e["S7/R10"] = await hand_in("S7", r["R10"], "s7-r10", review=False)
            e["S8/EX1-again"] = await hand_in("S8", EX1, "s8-ex1-again", review=False)
            e["S9/EX1-again"] = await hand_in("S9", EX1, "s9-ex1-again")
            # S12's entry waits with no revision answering it: no door writes one.
            await _run(
                driver,
                "MATCH (n:Entity:UserEntry {uid: $uid}) SET n.status = $status",
                uid=e["S12/EX1"],
                status=EntityStatus.REVISION_REQUESTED.value,
            )
            world = World(
                skuel_app=skuel_app,
                driver=driver,
                clients=c,
                revisions=r,
                entries=e,
                doors=doors,
                before={},
            )
            # Bea's revision before she hands in v3: her v2 predates it.
            world.before = {
                "S10": await world.cards("S10"),
                "T": (await world.cards("T"))["R13"],
                "pending": await world.pending("S10"),
                "waiting": await world.waiting("T"),
            }
            e["S10/EX1-v3"] = await hand_in("S10", EX1, "s10-ex1-v3")
            world.name_of[e["S10/EX1-v3"]] = "S10/EX1-v3"
            group = await create(c["T"], "groups", f"{MARK}-class", name=f"{MARK}-class")
            for who in CLASSROOM:
                added = await c["T"].post(
                    f"/api/groups/{group}/members/add", json={"user_uid": UIDS[who]}
                )
                assert added.status_code == 200, added.text
            yield world
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $mark OR n.entity_uid CONTAINS $mark DETACH DELETE n",
                mark=MARK,
            )
            await _run(
                driver, "MATCH (g:Group) WHERE g.name CONTAINS $mark DETACH DELETE g", mark=MARK
            )


# =============================================================================
# The instrument
# =============================================================================


async def test_the_world_holds_each_case(world: World) -> None:
    """What the doors wrote: whose turn-in reaches each revision, and each answered entry's status."""
    rows = await _run(
        world.driver,
        """
        UNWIND $uids AS uid
        MATCH (r:Entity:RevisedExercise {uid: uid})
        OPTIONAL MATCH (answered:Entity:UserEntry {uid: r.submission_uid})
        RETURN r.uid AS uid, answered.status AS answered,
               [(t:Entity)-[:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(r) | t.user_uid] AS by
        """,
        uids=list(world.revisions.values()),
    )
    who_of = {uid: who for who, uid in UIDS.items()}
    facts = {
        world.name_of[row["uid"]]: (row["answered"], sorted(who_of[u] for u in row["by"]))
        for row in rows
    }
    assert facts["R2"] == ("revision_requested", ["T"])
    assert facts["R6"] == ("completed", [])
    assert facts["R7"] == ("revision_requested", [])
    assert facts["R9"] == ("completed", ["S6"])
    assert facts["R10"] == ("revision_requested", ["S7"])
    assert facts["R11"] == ("revision_requested", [])
    assert facts["R12"] == ("completed", [])
    assert facts["R13"] == ("revision_requested", [])
    pipelines = await _run(
        world.driver,
        "UNWIND $uids AS uid MATCH (n:Entity {uid: uid}) RETURN n.uid AS uid, n.pipeline AS p",
        uids=[world.entries[k] for k in ("S7/R10", "S8/EX1-again", "S10/EX1-v2")],
    )
    assert {row["p"] for row in pipelines} == {"none"}
    revision_less = await _run(
        world.driver,
        "MATCH (r:Entity:RevisedExercise {submission_uid: $uid}) RETURN count(r) AS n",
        uid=world.entries["S12/EX1"],
    )
    assert revision_less == [{"n": 0}]


async def test_bea_handed_in_v2_before_her_revision_was_sent(world: World) -> None:
    """The door took R13 on v1 though v2 existed: v2 asks no reviewer, so v1 stayed in Needs review."""
    assert world.doors["v1 in Needs review after v2"] == "True"
    rows = await _run(
        world.driver,
        """
        MATCH (r:Entity:RevisedExercise {uid: $rev}), (v2:Entity:UserEntry {uid: $v2})
        RETURN datetime(v2.created_at) < r.created_at AS before,
               valueType(v2.created_at) AS entry_stamp, valueType(r.created_at) AS revision_stamp
        """,
        rev=world.revisions["R13"],
        v2=world.entries["S10/EX1-v2"],
    )
    assert rows == [
        {
            "before": True,
            "entry_stamp": "STRING NOT NULL",
            "revision_stamp": "ZONED DATETIME NOT NULL",
        }
    ]


# =============================================================================
# The doors this rule leans on
# =============================================================================


async def test_a_second_revision_on_a_waiting_entry_is_refused(world: World) -> None:
    """One revision answers an entry: the door sends none while it is ``revision_requested``."""
    assert "Cannot request revision" in world.doors["second revision"]
    assert "not in a revisable status" in world.doors["second revision"]


async def test_the_approve_door_refuses_an_entry_no_revision_was_sent_on(world: World) -> None:
    """Approval exists only after a revision: a ``closed`` revision always has one."""
    assert "Cannot approve" in world.doors["approve with no revision"]
    assert "['revision_requested']" in world.doors["approve with no revision"]


# =============================================================================
# The one rule, read by each reader
# =============================================================================


@pytest.mark.parametrize("who", list(CARDS))
async def test_each_reader_s_cards(world: World, who: str) -> None:
    assert await world.cards(who) == CARDS[who]


@pytest.mark.parametrize("who", list(CARDS))
async def test_the_progress_choices_split_the_cards_and_leave_a_closed_one_under_all(
    world: World, who: str
) -> None:
    to_do = await world.cards(who, revision_state="to_do")
    turned_in = await world.cards(who, revision_state="turned_in")

    assert set(to_do) == {rev for rev, badge in CARDS[who].items() if badge in _TO_DO}
    assert set(turned_in) == {rev for rev, badge in CARDS[who].items() if badge == "Turned in"}
    closed = {rev for rev, badge in CARDS[who].items() if badge.startswith("Closed")}
    assert not closed & (set(to_do) | set(turned_in))


@pytest.mark.parametrize("who", list(PENDING))
async def test_each_student_s_pending_revisions_are_the_cards_still_to_do_newest_first(
    world: World, who: str
) -> None:
    pending = await world.pending(who)

    assert pending == PENDING[who]
    assert set(pending) == {rev for rev, badge in CARDS[who].items() if badge == "To do"}


async def test_a_signed_out_caller_is_refused(world: World) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=world.skuel_app), base_url="http://test"
    ) as anonymous:
        for path in (
            "/search/results?entity_type=revised_exercise",
            "/teaching/queue?view=waiting",
            "/api/teaching/review-queue?status=revision_requested",
        ):
            assert (await anonymous.get(path)).status_code == 401, path


# =============================================================================
# The later version: after the revision was sent
# =============================================================================


async def test_a_version_handed_in_before_the_revision_leaves_it_to_do(world: World) -> None:
    """Bea's v2 predates R13: R13 was to do on her card, her teacher's, her pending revisions
    and the Waiting view until she handed in v3."""
    assert world.before == {
        "S10": {"R13": "To do"},
        "T": "Not turned in",
        "pending": ["R13"],
        "waiting": WAITING["T"] | {"S10/EX1"},
    }


async def test_the_version_handed_in_after_it_turns_it_in_everywhere(world: World) -> None:
    assert (await world.cards("S10"))["R13"] == "Turned in"
    assert (await world.cards("T"))["R13"] == "Turned in"
    assert await world.pending("S10") == []
    assert "S10/EX1" not in await world.waiting("T")


async def test_a_version_stamped_at_the_revision_s_own_instant_is_not_after_it(
    world: World,
) -> None:
    """Strictly later: v3 restamped at R13's instant reads "To do"; one microsecond on, "Turned in".

    The two stamps are different types — an entry's an ISO string written without an
    offset, a revision's a zoned datetime — and the rule reads both through ``datetime()``.
    """
    rows = await _run(
        world.driver,
        "MATCH (r:Entity {uid: $rev}), (v3:Entity {uid: $v3}) "
        "RETURN r.created_at AS sent, v3.created_at AS stamp",
        rev=world.revisions["R13"],
        v3=world.entries["S10/EX1-v3"],
    )
    sent = rows[0]["sent"].to_native()
    original = rows[0]["stamp"]
    try:
        for stamp, badge in (
            (sent.replace(tzinfo=None).isoformat(), "To do"),
            ((sent + timedelta(microseconds=1)).replace(tzinfo=None).isoformat(), "Turned in"),
        ):
            await _run(
                world.driver,
                "MATCH (v3:Entity {uid: $v3}) SET v3.created_at = $stamp",
                v3=world.entries["S10/EX1-v3"],
                stamp=stamp,
            )
            assert (await world.cards("S10"))["R13"] == badge, stamp
    finally:
        await _run(
            world.driver,
            "MATCH (v3:Entity {uid: $v3}) SET v3.created_at = $stamp",
            v3=world.entries["S10/EX1-v3"],
            stamp=original,
        )


# =============================================================================
# The order of the pending revisions
# =============================================================================


async def test_two_revisions_sent_back_to_back_are_newest_first(world: World) -> None:
    rows = await _run(
        world.driver,
        "UNWIND $uids AS uid MATCH (r:Entity {uid: uid}) RETURN r.created_at AS sent",
        uids=[world.revisions["R14"], world.revisions["R15"]],
    )
    first, second = (row["sent"].to_native() for row in rows)
    assert first < second

    assert await world.pending("S11") == ["R15", "R14"]


async def test_two_revisions_in_one_second_are_ordered_by_their_fraction(world: World) -> None:
    """R14 and R15 restamped into one second, R15 the later fraction of it: R15 first."""
    rows = await _run(
        world.driver,
        "MATCH (a:Entity {uid: $r14}), (b:Entity {uid: $r15}) "
        "RETURN a.created_at AS a, b.created_at AS b",
        r14=world.revisions["R14"],
        r15=world.revisions["R15"],
    )
    originals = (rows[0]["a"], rows[0]["b"])
    second = rows[0]["b"].to_native().replace(microsecond=0)
    try:
        await _run(
            world.driver,
            "MATCH (a:Entity {uid: $r14}), (b:Entity {uid: $r15}) "
            "SET a.created_at = $early, b.created_at = $late",
            r14=world.revisions["R14"],
            r15=world.revisions["R15"],
            early=second + timedelta(microseconds=300_000),
            late=second + timedelta(microseconds=600_000),
        )
        assert await world.pending("S11") == ["R15", "R14"]
    finally:
        await _run(
            world.driver,
            "MATCH (a:Entity {uid: $r14}), (b:Entity {uid: $r15}) SET a.created_at = $a, b.created_at = $b",
            r14=world.revisions["R14"],
            r15=world.revisions["R15"],
            a=originals[0],
            b=originals[1],
        )


async def test_a_tie_on_the_instant_reads_the_same_order_twice(world: World) -> None:
    """R14 restamped at R15's instant: the uid breaks the tie, and two reads agree."""
    rows = await _run(
        world.driver,
        "MATCH (a:Entity {uid: $r14}), (b:Entity {uid: $r15}) "
        "RETURN a.created_at AS a, b.created_at AS b",
        r14=world.revisions["R14"],
        r15=world.revisions["R15"],
    )
    original = rows[0]["a"]
    expected = [
        world.name_of[uid]
        for uid in sorted((world.revisions["R14"], world.revisions["R15"]), reverse=True)
    ]
    try:
        await _run(
            world.driver,
            "MATCH (a:Entity {uid: $r14}), (b:Entity {uid: $r15}) SET a.created_at = b.created_at",
            r14=world.revisions["R14"],
            r15=world.revisions["R15"],
        )
        assert await world.pending("S11") == expected
        assert await world.pending("S11") == expected
    finally:
        await _run(
            world.driver,
            "MATCH (a:Entity {uid: $r14}) SET a.created_at = $sent",
            r14=world.revisions["R14"],
            sent=original,
        )


async def test_sam_s_plan_names_his_newest_revision(world: World) -> None:
    """Sam has two revisions to do and the day holds one: the newest, R5."""
    services = world.skuel_app.state.services
    user = UserUID(UIDS["S"])
    await services.user.activity.invalidate_context(user, immediate=True)
    plan = await services.user.get_daily_work_plan(user)
    assert plan.is_ok, plan
    revisions = [e.uid for e in plan.value.contextual_exercises if e.subtype == "revision"]

    assert revisions == [world.revisions["R5"]]
    assert "2 pending revisions from teacher feedback" in plan.value.warnings
    await services.user.activity.invalidate_context(user, immediate=True)
    alerts = (await world.clients["S"].get("/api/context/next-action")).json()
    assert "2 pending revisions from teacher feedback" in str(alerts)


@pytest.mark.parametrize("who", ["S3", "S4", "S5", "S8", "S9"])
async def test_a_closed_or_turned_in_revision_leaves_the_plan_and_the_alert(
    world: World, who: str
) -> None:
    services = world.skuel_app.state.services
    user = UserUID(UIDS[who])
    await services.user.activity.invalidate_context(user, immediate=True)
    plan = await services.user.get_daily_work_plan(user)
    assert plan.is_ok, plan
    assert [e for e in plan.value.contextual_exercises if e.subtype == "revision"] == []
    assert not [w for w in plan.value.warnings if "revision" in w]
    await services.user.activity.invalidate_context(user, immediate=True)
    alerts = (await world.clients[who].get("/api/context/next-action")).json()
    assert "pending revision" not in str(alerts)


# =============================================================================
# The Waiting view: its three readers
# =============================================================================


@pytest.mark.parametrize("who", list(WAITING))
async def test_the_waiting_view_lists_what_still_waits_on_a_resubmission(
    world: World, who: str
) -> None:
    page = (await world.clients[who].get("/teaching/queue", params={"view": "waiting"})).text

    assert await world.waiting(who) == WAITING[who]
    assert "Every revision you sent, turned in or not" in html.unescape(page)
    if not WAITING[who]:
        assert "Nothing waiting for resubmit" in page


@pytest.mark.parametrize("who", list(WAITING))
async def test_the_review_queue_api_answers_the_waiting_view_s_list(world: World, who: str) -> None:
    response = await world.clients[who].get(
        "/api/teaching/review-queue", params={"status": "revision_requested"}
    )
    assert response.status_code == 200
    body = response.json()
    rows = body.get("data", body) if isinstance(body, dict) else body
    assert {world.name_of[row["submission_uid"]] for row in rows} == WAITING[who]


@pytest.mark.parametrize("who", list(BUCKETS))
async def test_the_student_page_buckets_an_entry_that_left_the_waiting_view_as_completed(
    world: World, who: str
) -> None:
    page = await world.clients["T"].get(f"/teaching/students/{UIDS[who]}/submissions")

    assert page.status_code == 200
    assert _sections(page.text, world.name_of) == BUCKETS[who]


async def test_needs_review_is_unchanged_and_reads_no_revision(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements = record_statements(monkeypatch)
    response, sent = await statements.statements_of(
        lambda: world.clients["T"].get("/teaching/queue")
    )
    listed = {
        world.name_of[uid] for uid in re.findall(r'href="/teaching/review/([^"]+)"', response.text)
    }

    assert listed == {"S4/EX1-again", "S6/R9", "S9/EX1-again", "S10/EX1-v3"}
    assert not [statement for statement in sent if "RevisedExercise" in statement]


# =============================================================================
# What each page sends
# =============================================================================


async def test_the_statements_each_page_sends(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements = record_statements(monkeypatch)

    async def count(who: str, path: str, **params: str) -> int:
        response, sent = await statements.measure(
            lambda: world.clients[who].get(path, params=params)
        )
        assert response.status_code == 200, path
        return sent

    for who in ("S", "T"):
        for state in (None, "to_do", "turned_in"):
            extra = {"revision_state": state} if state else {}
            assert await count(who, "/search/results", **REVISED, **extra) == 1, (who, state)
    for who in ("T", "T3"):
        assert await count(who, "/teaching/queue", view="waiting") == 2
        assert await count(who, "/teaching/queue") == 2
    assert await count("T", f"/teaching/students/{UIDS['S7']}/submissions") == 7
    services = world.skuel_app.state.services
    user = UserUID(UIDS["S3"])
    await services.user.activity.invalidate_context(user, immediate=True)
    _context, built = await statements.measure(lambda: services.user.get_rich_unified_context(user))
    assert built == (18 if IntelligenceTier.from_env().ai_enabled else 17)


async def test_the_recorder_counts_a_statement_the_waiting_view_would_add(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: one more read on the Waiting view's path is counted."""
    original = TeacherOrchestrator.get_review_queue

    # boundary: the orchestrator method's arguments and Result, forwarded verbatim
    async def queue_and_one_more(self: TeacherOrchestrator, *args: Any, **kwargs: Any) -> Any:
        await _run(world.driver, "RETURN 1 AS one")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(TeacherOrchestrator, "get_review_queue", queue_and_one_more)
    statements = record_statements(monkeypatch)

    _response, sent = await statements.measure(
        lambda: world.clients["T"].get("/teaching/queue", params={"view": "waiting"})
    )

    assert sent == 3
