"""The revision page says where a revision stands, for each of its two readers
===============================================================================

``/revised-exercises/detail`` is read by the student a revision is addressed to and by the
teacher who sent it. It names the revision's state in the words the `/search` card gives the
same reader (one rule, ``build_revision_state``; one table of words, ``REVISION_BADGE``) —
none once its exercise is removed — and says in one line what that state rests on, linking the one entry that reader can open. The
student is offered "Submit Revision" while it is to do, "Turn in again" once turned in, and no
turn-in once it is closed, once a newer revision was sent on its turn-in or once its exercise
is removed; the teacher no turn-in and no report. The page is headed by the exercise's title;
its way back is the exchange it belongs to; the teacher reads it under the Teaching sidebar.

The world is written through the app's own doors (``_revision_rig``): one PathStep whose
exercises EX1 and EX3 name T and EX4 names D, synced from a content vault. Each revision is a
case:

====  =====  ====  ===============================================================================
rev   to     from  the case
====  =====  ====  ===============================================================================
R2    S2     T     open; T's own turn-in against R2 stands, asking no one — the control
R1    S      T     S turned in against it; T sent R5 on that turn-in
R5    S      T     S turned in against it; T sent R13 on that turn-in — the chain of three
R13   S      T     open
R7    S4     T     S4 handed in a later version of EX1, awaiting review
R8    S5     T     S5 handed in a later version of EX1 and T reported on it
R10   S7     T     S7 turned in against it asking no reviewer
R6    S3     T     T approved the entry it answers (closed)
R9    S6     T     S6 turned in against it, T's approval landing before its request (turned in wins)
R11   S9     T     open; its exercise EX3 then removed from the content vault
R12   S8     T     approved, then S8 deleted the entry it answers: still closed (its own stamp)
R14   S2     D     S2 turned in against it for review; D is later demoted to member
====  =====  ====  ===============================================================================

T2 is another teacher and X a member; neither may read a revision of T's. A is the admin who
changes D's role. The writers below the turn-in door's rule write R2's and R9's cases
(``_revision_rig``): R2's, the sender's own turn-in, the door does not make; R9's order is the
tie (its state, turned in on an approved entry, a turn-in asking no one and then the approval
also make).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.inbound.fasthtml_types import FastHTMLApp
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._activity_link_rig import (
    signed_in_client,
    sync_vault,
    sync_vault_exercises,
    touch_forward,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import (
    request_after_approval,
    send_revision,
    turn_in,
    turn_in_as_its_sender,
)
from ui.learning_loop.revised_exercise import (
    ALL_YOUR_REVISIONS_LABEL,
    BACK_TO_GRADEBOOK_LABEL,
    BACK_TO_THE_EXCHANGE_LABEL,
    BACK_TO_THE_REVIEW_QUEUE_LABEL,
    REVIEW_IT_LABEL,
    SUBMIT_REVISION_LABEL,
    TURN_IN_AGAIN_LABEL,
    VIEW_ORIGINAL_EXERCISE_LABEL,
    VIEW_REPORT_LABEL,
    VIEW_THE_WORK_LABEL,
)

if TYPE_CHECKING:
    from pathlib import Path

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzrevisionpage"
TEACHERS = ("T", "T2", "D")
STUDENTS = ("S", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9")
WHO = (*TEACHERS, *STUDENTS, "A", "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {
    "T": "Ms Rivera", "T2": "Mr Okafor", "D": "Mr Dube", "A": "Ada", "S": "Sam", "S2": "Lee",
    "S3": "Ana", "S4": "Ravi", "S5": "Noor", "S6": "Ivo", "S7": "Mia", "S8": "Eva", "S9": "Ola", "X": "Kim",
}  # fmt: skip
ROLES = {who: "teacher" if who in TEACHERS else "admin" if who == "A" else "member" for who in WHO}
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
EX3 = f"ex.{MARK}.swallows"
EX4 = f"ex.{MARK}.fern"
TITLES = {EX1: "Field notes on the kestrel", EX3: "Count the swallows", EX4: "Press a fern"}

#: rev -> (its student, its teacher, its exercise)
CASES: dict[str, tuple[str, str, str]] = {
    "R2": ("S2", "T", EX1), "R1": ("S", "T", EX1), "R5": ("S", "T", EX1),
    "R13": ("S", "T", EX1), "R7": ("S4", "T", EX1), "R8": ("S5", "T", EX1),
    "R10": ("S7", "T", EX1), "R6": ("S3", "T", EX1), "R9": ("S6", "T", EX1), "R11": ("S9", "T", EX3),
    "R12": ("S8", "T", EX1), "R14": ("S2", "D", EX4),
}  # fmt: skip
READERS = ("student", "teacher")

#: rev -> the one rule's state for it (both readers read the same state).
STATE = {
    "R2": "to_do", "R1": "turned_in", "R5": "turned_in", "R13": "to_do", "R7": "turned_in",
    "R8": "turned_in", "R10": "turned_in", "R6": "closed", "R9": "turned_in", "R11": "to_do", "R12": "closed",
    "R14": "turned_in",
}  # fmt: skip

#: (rev, reader) -> (the line's kind, the label of its link, the entry it opens) — None: no line.
LINES: dict[tuple[str, str], tuple[str, str | None, str | None] | None] = {
    ("R2", "student"): None,
    ("R2", "teacher"): ("to_do", None, None),
    ("R1", "student"): ("turn_in", "View what you turned in →", "S/R1"),
    ("R1", "teacher"): ("turn_in", VIEW_THE_WORK_LABEL, "S/R1"),
    ("R5", "student"): ("turn_in", "View what you turned in →", "S/R5"),
    ("R5", "teacher"): ("turn_in", VIEW_THE_WORK_LABEL, "S/R5"),
    ("R13", "student"): None,
    ("R13", "teacher"): ("to_do", None, None),
    ("R7", "student"): ("later_version", "View it →", "S4/EX1-again"),
    ("R7", "teacher"): ("later_version", REVIEW_IT_LABEL, "S4/EX1-again"),
    ("R8", "student"): ("later_version", "View it →", "S5/EX1-again"),
    ("R8", "teacher"): ("later_version", VIEW_THE_WORK_LABEL, "S5/EX1-again"),
    ("R10", "student"): ("turn_in", "View what you turned in →", "S7/R10"),
    ("R10", "teacher"): ("turn_in", None, None),
    ("R6", "student"): ("approved", "View the approved work →", "S3/EX1"),
    ("R6", "teacher"): ("approved", VIEW_THE_WORK_LABEL, "S3/EX1"),
    ("R9", "student"): ("turn_in", "View what you turned in \u2192", "S6/R9"),
    ("R9", "teacher"): ("turn_in", REVIEW_IT_LABEL, "S6/R9"),
    ("R11", "student"): None,
    ("R11", "teacher"): ("to_do", None, None),
    # the approved entry deleted: the line keeps its state and links nothing
    ("R12", "student"): ("approved", None, None),
    ("R12", "teacher"): ("approved", None, None),
    ("R14", "student"): ("turn_in", "View what you turned in →", "S2/R14"),
    ("R14", "teacher"): ("turn_in", REVIEW_IT_LABEL, "S2/R14"),
}

#: rev -> the student's turn-in button (None: no turn-in).
STUDENT_BUTTON = {
    "R2": SUBMIT_REVISION_LABEL, "R1": None, "R5": None, "R13": SUBMIT_REVISION_LABEL,
    "R7": TURN_IN_AGAIN_LABEL, "R8": TURN_IN_AGAIN_LABEL, "R10": TURN_IN_AGAIN_LABEL,
    "R6": None, "R9": TURN_IN_AGAIN_LABEL, "R11": None, "R12": None, "R14": TURN_IN_AGAIN_LABEL,
}  # fmt: skip

#: rev -> the revision sent on the turn-in its state rests on.
SUCCESSOR = {"R1": "R5", "R5": "R13"}

_TURN_INS = (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        revisions: dict[str, str],
        entries: dict[str, str],
    ) -> None:
        self.driver = driver
        self.clients = clients
        self.revisions = revisions
        self.entries = entries
        self.name_of = {uid: name for name, uid in (*revisions.items(), *entries.items())}

    def reader(self, rev: str, role: str) -> str:
        student, teacher, _exercise = CASES[rev]
        return student if role == "student" else teacher

    async def page(self, who: str, rev: str) -> httpx.Response:
        return await self.clients[who].get(
            "/revised-exercises/detail", params={"uid": self.revisions[rev]}
        )

    async def card(self, who: str, rev: str) -> tuple[str, str]:
        """The state word and badge text the `/search` card gives ``who`` for ``rev``."""
        page = (
            await self.clients[who].get(
                "/search/results", params={"entity_type": "revised_exercise"}
            )
        ).text
        for uid, body in _CARD.findall(page):
            if uid == self.revisions[rev]:
                return _state(body)
        raise AssertionError(f"no card for {rev} on {who}'s search")


_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_STATE = re.compile(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)
_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text))).strip()


def _state(markup: str) -> tuple[str, str]:
    found = _STATE.search(markup)
    assert found, "no state badge"
    return found.group(1), _plain(found.group(2))


def _content(page: str) -> str:
    """The revision page's own content: from its heading to the end of the main region."""
    start = page.index('data-revision-heading="1"')
    return page[start : page.index("</main>", start)]


def _links(markup: str) -> list[tuple[str, str]]:
    """(label, href) of each link in ``markup``."""
    return [(_plain(label), html.unescape(href)) for href, label in _ANCHOR.findall(markup)]


def _line(page: str) -> tuple[str, list[tuple[str, str]]] | None:
    """The state line's kind and its links; None when the page draws none."""
    found = re.search(r'<p[^>]*data-revision-line="(\w+)"[^>]*>(.*?)</p>', page, re.DOTALL)
    return (found.group(1), _links(found.group(2))) if found else None


def _note(page: str, kind: str) -> str | None:
    found = re.search(rf'<p[^>]*data-revision-note="{kind}"[^>]*>(.*?)</p>', page, re.DOTALL)
    return found.group(1) if found else None


def _lit(page: str) -> list[str]:
    """The labels of the sidebar items lit as the current page."""
    return [
        _plain(label)
        for label in re.findall(r'aria-current="page"[^>]*>(.*?)</a>', page, re.DOTALL)
    ]


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


def _remove_exercise(vault: Path, exercise_uid: str, keep: tuple[str, ...]) -> None:
    """Delete an exercise's file from the content vault and drop it from the step."""
    (vault / f"{exercise_uid}.md").unlink()
    step = vault / f"{STEP}.md"
    step.write_text(
        "---\n"
        f"type: ps\nuid: {STEP}\ntitle: {STEP}\n"
        "exercise_uids:\n" + "".join(f"  - {uid}\n" for uid in keep) + "---\nA lesson.\n"
    )
    touch_forward(step)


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
                    SET u.display_name = $name, u.email = $uid + '@example.com',
                        u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                    """,
                    uid=UIDS[who],
                    name=NAMES[who],
                    role=ROLES[who],
                )
            vault = tmp_path_factory.mktemp("content_vault")
            await sync_vault_exercises(
                driver,
                vault,
                step_uid=STEP,
                exercises=TITLES,
                teacher_uid=UIDS["T"],
                teacher_of={EX4: UIDS["D"]},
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
            for who, exercise, key in (
                ("S", EX1, "S/EX1"), ("S2", EX1, "S2/EX1"), ("S3", EX1, "S3/EX1"),
                ("S4", EX1, "S4/EX1"), ("S5", EX1, "S5/EX1"), ("S6", EX1, "S6/EX1"), ("S7", EX1, "S7/EX1"),
                ("S8", EX1, "S8/EX1"), ("S9", EX3, "S9/EX3"), ("S2", EX4, "S2/EX4"),
            ):  # fmt: skip
                e[key] = await hand_in(who, exercise, key.lower().replace("/", "-"))
            r: dict[str, str] = {}
            for rev, teacher, entry in (
                ("R1", "T", "S/EX1"), ("R2", "T", "S2/EX1"), ("R6", "T", "S3/EX1"),
                ("R7", "T", "S4/EX1"), ("R8", "T", "S5/EX1"), ("R9", "T", "S6/EX1"), ("R10", "T", "S7/EX1"),
                ("R12", "T", "S8/EX1"), ("R11", "T", "S9/EX3"), ("R14", "D", "S2/EX4"),
            ):  # fmt: skip
                r[rev] = await send_revision(driver, c[teacher], e[entry], f"{MARK} {rev} kestrel")
            # The chain of three: R1 -> R5 -> R13, each sent on the turn-in against the one before.
            e["S/R1"] = await hand_in("S", r["R1"], "s-r1")
            r["R5"] = await send_revision(driver, c["T"], e["S/R1"], f"{MARK} R5 kestrel")
            e["S/R5"] = await hand_in("S", r["R5"], "s-r5")
            r["R13"] = await send_revision(driver, c["T"], e["S/R5"], f"{MARK} R13 kestrel")
            e["T/R2"] = await turn_in_as_its_sender(
                skuel_app.state.services,
                UIDS["T"],
                r["R2"],
                "t-own-r2",
                body=f"{MARK} teacher answer",
            )
            for entry in ("S3/EX1", "S8/EX1"):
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
            async with request_after_approval(skuel_app.state.services, approve_s6):
                e["S6/R9"] = await hand_in("S6", r["R9"], "s6-r9")
            e["S7/R10"] = await hand_in("S7", r["R10"], "s7-r10", review=False)
            e["S2/R14"] = await hand_in("S2", r["R14"], "s2-r14")
            deleted = await c["S8"].post("/api/user-entries/delete", params={"uid": e["S8/EX1"]})
            assert deleted.status_code == 200, deleted.text
            _remove_exercise(vault, EX3, keep=(EX1, EX4))
            await sync_vault(driver, vault)
            yield World(driver=driver, clients=c, revisions=r, entries=e)
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $m OR n.entity_uid CONTAINS $m DETACH DELETE n",
                m=MARK,
            )


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    return record_statements(monkeypatch)


# ============================================================================
# The world
# ============================================================================


async def test_the_world_holds_each_case(world: World) -> None:
    rows = await _run(
        world.driver,
        """
        UNWIND $uids AS uid
        MATCH (r:Entity:RevisedExercise {uid: uid})
        RETURN r.uid AS uid, r.submission_uid AS answers,
               EXISTS { MATCH (r)-[:REVISES_EXERCISE]->(:Entity) } AS has_exercise
        """,
        uids=list(world.revisions.values()),
    )
    by_name = {world.name_of[row["uid"]]: row for row in rows}

    assert {name for name, row in by_name.items() if not row["has_exercise"]} == {"R11"}
    assert world.name_of.get(by_name["R5"]["answers"]) == "S/R1"
    assert world.name_of.get(by_name["R13"]["answers"]) == "S/R5"
    assert by_name["R12"]["answers"] == world.entries["S8/EX1"]
    assert not await _run(
        world.driver, "MATCH (n {uid: $uid}) RETURN n", uid=world.entries["S8/EX1"]
    )


# ============================================================================
# 1. The state, in the card's words, and what it rests on
# ============================================================================


@pytest.mark.parametrize("role", READERS)
@pytest.mark.parametrize("rev", sorted(CASES))
async def test_the_page_names_the_state_the_card_gives_its_reader(
    world: World, rev: str, role: str
) -> None:
    who = world.reader(rev, role)

    page = await world.page(who, rev)

    assert page.status_code == 200, page.text[:300]
    if rev == "R11":
        # A removed exercise's revision names no state on its page; its card still does.
        assert _STATE.search(_content(page.text)) is None
        assert (await world.card(who, rev))[0] == STATE[rev]
        return
    page_state = _state(_content(page.text))
    assert page_state == await world.card(who, rev)
    assert page_state[0] == STATE[rev]


@pytest.mark.parametrize(("rev", "role"), sorted(LINES))
async def test_the_line_says_what_the_state_rests_on_and_opens_it(
    world: World, rev: str, role: str
) -> None:
    who = world.reader(rev, role)
    content = _content((await world.page(who, rev)).text)

    expected = LINES[(rev, role)]
    line = _line(content)
    if expected is None:
        assert line is None
        return
    kind, label, entry = expected
    assert line is not None and line[0] == kind
    if label is None or entry is None:
        assert line[1] == []
        return
    ((text, href),) = line[1]
    opens = (
        f"/gradebook/{world.entries[entry]}"
        if role == "student"
        else f"/teaching/review/{world.entries[entry]}"
    )
    assert (text, href) == (label, opens)
    followed = await world.clients[who].get(href)
    assert followed.status_code == 200, href


async def test_a_turn_in_that_asks_no_one_is_named_without_a_link_the_teacher_cannot_open(
    world: World,
) -> None:
    content = _content((await world.page("T", "R10")).text)
    line = _line(content)

    assert line == ("turn_in", [])
    assert "without asking you for a review" in content
    review = await world.clients["T"].get(f"/teaching/review/{world.entries['S7/R10']}/content")
    assert "Submission not found." in html.unescape(review.text)


async def test_the_teachers_link_reads_review_it_only_while_the_entry_awaits_her_review(
    world: World,
) -> None:
    awaiting = await world.clients["T"].get(
        f"/teaching/review/{world.entries['S4/EX1-again']}/content"
    )
    reported = await world.clients["T"].get(
        f"/teaching/review/{world.entries['S5/EX1-again']}/content"
    )

    r7 = _line(_content((await world.page("T", "R7")).text))
    r8 = _line(_content((await world.page("T", "R8")).text))

    assert "Request Revision" in awaiting.text
    assert "This submission is not awaiting review." in html.unescape(reported.text)
    assert r7 is not None and [label for label, _href in r7[1]] == [REVIEW_IT_LABEL]
    assert r8 is not None and [label for label, _href in r8[1]] == [VIEW_THE_WORK_LABEL]


#: R12's line for each reader once the approved entry is deleted: its state, no link
APPROVED_AND_DELETED = {
    "S8": "Your teacher approved your work: there is nothing more to turn in.",
    "T": "You approved Eva's work. It has since been deleted.",
}


async def test_the_answered_entry_deleted_keeps_the_approval(world: World) -> None:
    """The approval is the revision's own stamp, so deleting the entry it approved leaves it
    closed: the page agrees with the card for both readers, each line keeps the state and links
    nothing, and the student is offered no turn-in."""
    for who, words in APPROVED_AND_DELETED.items():
        page = _content((await world.page(who, "R12")).text)
        line = re.search(r'<p[^>]*data-revision-line="approved"[^>]*>(.*?)</p>', page, re.DOTALL)

        assert _state(page) == await world.card(who, "R12")
        assert _state(page)[0] == "closed"
        assert line is not None and _plain(line.group(1)) == words
        assert not {SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL} & {
            label for label, _href in _links(page)
        }


# ============================================================================
# 2-3. The turn-in buttons and the report
# ============================================================================


@pytest.mark.parametrize("rev", sorted(CASES))
async def test_the_student_is_offered_the_turn_in_the_state_allows_and_the_teacher_none(
    world: World, rev: str
) -> None:
    student, teacher, _exercise = CASES[rev]
    for_student = [
        label for label, _href in _links(_content((await world.page(student, rev)).text))
    ]
    for_teacher = [
        label for label, _href in _links(_content((await world.page(teacher, rev)).text))
    ]

    expected = STUDENT_BUTTON[rev]
    assert [label for label in for_student if label in _TURN_INS] == (
        [expected] if expected else []
    )
    assert VIEW_REPORT_LABEL in for_student
    assert not set(for_teacher) & {*_TURN_INS, VIEW_REPORT_LABEL}


async def test_the_turn_in_button_opens_the_submit_page_on_this_revision(world: World) -> None:
    content = _content((await world.page("S2", "R2")).text)
    (href,) = [href for label, href in _links(content) if label == SUBMIT_REVISION_LABEL]

    submit = await world.clients["S2"].get(href)

    assert href == f"/submissions/submit?exercise_uid={world.revisions['R2']}"
    assert submit.status_code == 200


# ============================================================================
# 8. A newer revision sent on this revision's turn-in
# ============================================================================


@pytest.mark.parametrize("role", READERS)
@pytest.mark.parametrize("rev", sorted(CASES))
async def test_each_page_links_the_revision_sent_on_its_turn_in_and_no_other(
    world: World, rev: str, role: str
) -> None:
    who = world.reader(rev, role)
    content = _content((await world.page(who, rev)).text)
    note = _note(content, "successor")

    if rev not in SUCCESSOR:
        assert note is None
        return
    assert note is not None
    ((_label, href),) = _links(note)
    assert href == f"/revised-exercises/detail?uid={world.revisions[SUCCESSOR[rev]]}"
    assert (await world.clients[who].get(href)).status_code == 200


# ============================================================================
# 4. The way back and the chrome
# ============================================================================


@pytest.mark.parametrize("rev", sorted(set(CASES) - {"R14"}))
async def test_both_readers_go_back_to_the_exchange_while_it_has_something_to_show(
    world: World, rev: str
) -> None:
    student, teacher, exercise = CASES[rev]
    student_page = (await world.page(student, rev)).text
    teacher_page = (await world.page(teacher, rev)).text
    student_back = [href for label, href in _links(_content(student_page)) if label.startswith("←")]
    teacher_back = [href for label, href in _links(_content(teacher_page)) if label.startswith("←")]

    if rev == "R12":
        # The student's only entry in that exchange is deleted: there is no exchange to open.
        assert student_back == ["/gradebook"]
        assert teacher_back == ["/teaching/queue"]
    else:
        assert student_back == [f"/exchange?exercise={exercise}"]
        assert teacher_back == [f"/exchange?exercise={exercise}&student={UIDS[student]}"]
    for who, back in ((student, student_back), (teacher, teacher_back)):
        assert (await world.clients[who].get(back[0])).status_code == 200, back
    assert "GradeBook" in _lit(student_page)
    assert "Review Queue" in _lit(teacher_page)
    assert "GradeBook" not in _lit(teacher_page)


async def test_the_fallback_labels(world: World) -> None:
    student = _links(_content((await world.page("S8", "R12")).text))
    teacher = _links(_content((await world.page("T", "R12")).text))
    exchange = _links(_content((await world.page("S2", "R2")).text))

    assert (BACK_TO_GRADEBOOK_LABEL, "/gradebook") in student
    assert (BACK_TO_THE_REVIEW_QUEUE_LABEL, "/teaching/queue") in teacher
    assert BACK_TO_THE_EXCHANGE_LABEL in [label for label, _href in exchange]
    for links in (student, teacher, exchange):
        assert (ALL_YOUR_REVISIONS_LABEL, "/search?entity_type=revised_exercise") in links


async def test_an_owner_without_the_teaching_role_reads_it_under_the_tasks_sidebar(
    world: World,
) -> None:
    """D sent R14 holding the role; demoted, the teaching pages refuse her, so the page draws
    none of their links and the Tasks+ sidebar."""
    admin = world.clients["A"]
    review_href = f"/teaching/review/{world.entries['S2/R14']}"
    exchange_href = f"/exchange?exercise={EX4}&student={UIDS['S2']}"

    teaching = (await world.page("D", "R14")).text
    demoted = await admin.post(
        "/api/admin/users/role", params={"uid": UIDS["D"]}, json={"role": "member"}
    )
    try:
        assert demoted.status_code == 200, demoted.text
        member = (await world.page("D", "R14")).text
        refusals = {
            path: (await world.clients["D"].get(path)).status_code
            for path in (review_href, exchange_href, "/teaching/queue")
        }
    finally:
        restored = await admin.post(
            "/api/admin/users/role", params={"uid": UIDS["D"]}, json={"role": "teacher"}
        )
        assert restored.status_code == 200, restored.text

    assert "Review Queue" in _lit(teaching)
    assert (REVIEW_IT_LABEL, review_href) in _links(_content(teaching))
    assert (BACK_TO_THE_EXCHANGE_LABEL, exchange_href) in _links(_content(teaching))
    assert "GradeBook" in _lit(member) and "Review Queue" not in _lit(member)
    assert _links(_content(member)) == [
        (VIEW_ORIGINAL_EXERCISE_LABEL, f"/exercises/get?uid={EX4}"),
        (ALL_YOUR_REVISIONS_LABEL, "/search?entity_type=revised_exercise"),
    ]
    assert _state(_content(member)) == ("turned_in", "Turned in")
    assert refusals == {review_href: 403, exchange_href: 404, "/teaching/queue": 403}


# ============================================================================
# 5, 7. The exercise
# ============================================================================


@pytest.mark.parametrize("role", READERS)
async def test_the_exercises_title_heads_the_page_with_the_cards_line(
    world: World, role: str
) -> None:
    who = world.reader("R2", role)
    content = _content((await world.page(who, "R2")).text)
    heading = re.search(r'data-revision-heading="1"[^>]*>(.*?)</p>', content, re.DOTALL)

    assert heading and _plain(heading.group(1)) == TITLES[EX1]
    line = "Revision 1 · to Lee" if role == "teacher" else "Revision 1 · from Ms Rivera"
    assert line in _plain(content)
    assert "Revision #1" not in content and EX1 not in _plain(content)
    assert (VIEW_ORIGINAL_EXERCISE_LABEL, f"/exercises/get?uid={EX1}") in _links(content)


@pytest.mark.parametrize("role", READERS)
async def test_a_removed_exercise_is_named_by_its_last_title_and_takes_no_turn_in(
    world: World, role: str
) -> None:
    who = world.reader("R11", role)
    content = _content((await world.page(who, "R11")).text)
    labels = [label for label, _href in _links(content)]

    heading = re.search(r'data-revision-heading="1"[^>]*>(.*?)</p>', content, re.DOTALL)
    assert heading and _plain(heading.group(1)) == TITLES[EX3]
    assert 'data-exercise-removed="1"' in content
    assert _note(content, "exercise-removed") is not None
    assert _STATE.search(content) is None  # no state badge, for either reader
    assert VIEW_ORIGINAL_EXERCISE_LABEL not in labels
    assert not set(labels) & set(_TURN_INS)


# ============================================================================
# 6. What it costs
# ============================================================================


@pytest.mark.parametrize("role", READERS)
@pytest.mark.parametrize("rev", ["R2", "R1", "R6", "R10", "R11", "R12"])
async def test_a_page_sends_two_statements(
    world: World, statements: StatementRecorder, rev: str, role: str
) -> None:
    who = world.reader(rev, role)

    response, sent = await statements.measure(lambda: world.page(who, rev))

    assert response.status_code == 200
    assert sent == 2


async def test_a_refusal_sends_one_statement_and_reads_as_a_uid_that_names_nothing(
    world: World, statements: StatementRecorder
) -> None:
    echoes = re.compile(r"re_[0-9a-f]{16}|\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?")
    other, other_sent = await statements.measure(lambda: world.page("T2", "R1"))
    stranger, stranger_sent = await statements.measure(lambda: world.page("X", "R1"))
    absent, absent_sent = await statements.measure(
        lambda: world.clients["X"].get(
            "/revised-exercises/detail", params={"uid": "re_00000000deadbeef"}
        )
    )

    assert (other.status_code, stranger.status_code, absent.status_code) == (404, 404, 404)
    assert (other_sent, stranger_sent, absent_sent) == (1, 1, 1)
    assert echoes.sub("<e>", other.text) == echoes.sub("<e>", absent.text)
    assert echoes.sub("<e>", stranger.text) == echoes.sub("<e>", absent.text)
