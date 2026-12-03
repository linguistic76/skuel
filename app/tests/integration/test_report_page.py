"""The report page says where the revision it asked for stands, and who wrote it
=================================================================================

``/entry-reports/detail?uid=`` is read by the student the report was written for, alone. Its
header names who wrote it ("From <display name>", else the username, else "your teacher" once
the account is gone; an AI report names no person: its date alone), the entry it answers ("For
your turn-in v<N> of <date>. View it →", or a line saying it was deleted), and what it did in
the step page section's words ("Asked for a revision", "Approved the work", "AI feedback"). A
report that asked for a revision carries that revision's box, read through the revision page's
own standing read and worded from the same table, lines and turn-in decision: the box and the
revision page it links cannot disagree. No raw uid reaches the reader. The revision is reached
from the report through its ``RESPONDS_TO_REPORT`` edge, so the page's cost does not grow with
the revisions on other reports.

The world is ``tests/integration/_exercise_world_rig.py``'s, plus a second step whose exercises
are EX4 (a long title, T), EX5 (T3, a teacher with no display name: her username only) and EX6
(T4, whose account the admin then erases: her revision goes with it, its report stays), and
Ida's AI reflection on a journal entry. Every user is given a username and each step a title,
as production stores them, so a raw id on the page is one the page prints. Each case is one
report its student opens:

====  =====  =====================================================================================
case  who    the report
====  =====  =====================================================================================
Q01   Lee    asked for R2, to do (T turned in against R2 herself, asking no one: the control)
Q02   Sam    asked for R3 (T2's), to do
Q03   Sam    asked for R1, turned in; T sent R5 on that turn-in
Q04   Sam    asked for R5, turned in; T sent R13 on that turn-in
Q05   Sam    asked for R13, to do
Q06   Lee    asked for R4 (T2's), turned in, awaiting review
Q07   Ravi   asked for R7: a later version of the exercise turned in
Q08   Noor   asked for R8: a later version, which T then reported on
Q09   Noor   T's report on that later version (approves; no revision)
Q10   Mia    asked for R10, turned in asking no reviewer
Q11   Ana    asked for R6, closed: T approved the entry it answers
Q12   Ivo    asked for R9, approved and then turned in anyway
Q13   Eva    asked for R12, approved; then Eva deleted the entry it answers
Q14   Ola    asked for R11, to do; its exercise then removed from the content vault
Q15   Cy     asked for R15, to do; an AI report came before it on the same turn-in
Q16   Cy     that AI report
Q17   Dee    asked for R16, to do; an AI report came after it on the same turn-in
Q18   Dee    that AI report
Q19   Bo     an AI report
Q20   Jo     T's report approving the work
Q21   Fay    asked for R21 on EX4 (a long title), to do
Q22   Gus    asked for R22 (T3, no display name), to do
Q23   Hal    asked for R23 (T4, account erased: the revision is gone)
Q24   Ida    an AI reflection on a journal entry
====  =====  =====================================================================================

Q13 reads "To do" and offers "Submit Revision", on this page as on the revision page: the rule
reads a revision whose answered entry is deleted as to do, a residual whose remedy is decided
elsewhere; that test says so, and turns red when that remedy lands.
"""

from __future__ import annotations

import html
import re
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j import AsyncManagedTransaction, AsyncSession, AsyncTransaction

from core.services.ingestion.user_entry_ingestion import ingest_user_entry
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._activity_link_rig import signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, plain, run
from tests.integration._revision_rig import send_revision
from ui.learning_loop.report import (
    TO_DO_SENTENCE,
    TURN_IN_DELETED,
    VIEW_IT_LABEL,
    VIEW_REVISION_INSTRUCTIONS_LABEL,
    YOUR_TEACHER,
)
from ui.learning_loop.report_words import REPORT_OUTCOME_WORDS
from ui.learning_loop.revised_exercise import SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL
from ui.learning_loop.revision_badge import REVISION_BADGE

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzreportpage"
CAST = Cast(MARK, extra={"S20": "Fay", "S21": "Gus", "S22": "Hal", "S23": "Ida"})
#: users beyond the cast: (role, display name or None, username stored as title)
EXTRA = {
    "T3": ("teacher", None, "rhoward"),
    "T4": ("teacher", "Mr Bell", "tbell"),
    "A": ("admin", "Ada", "ada"),
}
MARKS = {**CAST.marks, **{who: f"{MARK}{who.lower()}" for who in EXTRA}}
UIDS = {who: seed_user_uid(mark) for who, mark in MARKS.items()}
STEP2 = f"ps.{MARK}.step2"
EX4, EX5, EX6 = f"ex.{MARK}.hedgerow-survey", f"ex.{MARK}.oak", f"ex.{MARK}.brook"
LONG_TITLE = (
    "Hedgerow survey — hawthorn, blackthorn and field maple counted stem by stem along the "
    "whole north boundary of the parish, with notes on every gap"
)

#: case -> (its student, how its report is found: "rev:<revision>", "ai:<entry>",
#: "feedback:<entry>", "erased:<revision>", "reflection:<entry>")
CASES: dict[str, tuple[str, str]] = {
    "Q01": ("S2", "rev:R2"), "Q02": ("S1", "rev:R3"), "Q03": ("S1", "rev:R1"),
    "Q04": ("S1", "rev:R5"), "Q05": ("S1", "rev:R13"), "Q06": ("S2", "rev:R4"),
    "Q07": ("S4", "rev:R7"), "Q08": ("S5", "rev:R8"), "Q09": ("S5", "feedback:S5/EX1-again"),
    "Q10": ("S7", "rev:R10"), "Q11": ("S3", "rev:R6"), "Q12": ("S6", "rev:R9"),
    "Q13": ("S8", "rev:R12"), "Q14": ("S9", "rev:R11"), "Q15": ("S15", "rev:R15"),
    "Q16": ("S15", "ai:S15/EX1"), "Q17": ("S19", "rev:R16"), "Q18": ("S19", "ai:S19/EX1"),
    "Q19": ("S13", "ai:S13/EX1"), "Q20": ("S14", "feedback:S14/EX1"), "Q21": ("S20", "rev:R21"),
    "Q22": ("S21", "rev:R22"), "Q23": ("S22", "erased:R23"), "Q24": ("S23", "reflection:S23/journal"),
}  # fmt: skip
WITH_A_REVISION = sorted(c for c, (_who, how) in CASES.items() if how.startswith("rev:"))
WITHOUT_A_REVISION = sorted(set(CASES) - set(WITH_A_REVISION))
AI_REPORTS = ("Q16", "Q18", "Q19", "Q24")
#: the case whose exercise was removed
REMOVED = ("Q14",)

#: case -> the revision's state (the one rule's word; the student's words are REVISION_BADGE's)
STATE = {
    "Q01": "to_do", "Q02": "to_do", "Q03": "turned_in", "Q04": "turned_in", "Q05": "to_do",
    "Q06": "turned_in", "Q07": "turned_in", "Q08": "turned_in", "Q10": "turned_in",
    "Q11": "closed", "Q12": "turned_in", "Q13": "to_do", "Q14": "to_do", "Q15": "to_do",
    "Q17": "to_do", "Q21": "to_do", "Q22": "to_do",
}  # fmt: skip
#: case -> the turn-in the box offers (None: none — a newer revision sent, closed, removed)
TURN_IN = {
    **{case: SUBMIT_REVISION_LABEL for case, state in STATE.items() if state == "to_do"},
    **{case: TURN_IN_AGAIN_LABEL for case, state in STATE.items() if state == "turned_in"},
    "Q03": None, "Q04": None, "Q11": None, "Q14": None,
}  # fmt: skip
#: case -> the author line's lead ("" for an AI report: no person, its date alone)
AUTHOR = {
    **{case: "From Ms Rivera" for case in CASES},
    "Q02": "From Mr Okafor", "Q06": "From Mr Okafor", "Q22": "From rhoward",
    "Q23": f"From {YOUR_TEACHER}", **dict.fromkeys(AI_REPORTS, ""),
}  # fmt: skip

_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)
_STATE = re.compile(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)
_USER_UID = re.compile(r"\buser_[0-9a-f]{16}\b")
_ENTITY_UID = re.compile(r"\b(?!user_)[a-z]{2,12}_[0-9a-f]{16}\b")
_CURRICULUM_UID = re.compile(r"\b(?:ex|ps|ku|lp)\." + MARK + r"\.[a-z0-9-]+")


class _CannedLlm:
    """The AI's stand-in: one canned reflection; nothing leaves the machine."""

    # boundary: the LLM caller's keyword arguments, forwarded and ignored
    async def generate(self, **_kwargs: Any) -> Result[str]:
        return Result.ok(f"{MARK} a reflection on the kestrel")


class ReportWorld:
    """The rig's world, the second step's cases, and the reads over the report page."""

    def __init__(self, w: World, reports: dict[str, str]) -> None:
        self.w = w
        self.driver = w.driver
        self.clients = w.clients
        self.reports = reports

    async def page(self, case: str, who: str | None = None) -> httpx.Response:
        reader = who or CASES[case][0]
        return await self.clients[reader].get(
            "/entry-reports/detail", params={"uid": self.reports[case]}
        )

    def revision_uid(self, case: str) -> str:
        return self.w.revisions[CASES[case][1].split(":", 1)[1]]


def _links(markup: str) -> list[tuple[str, str]]:
    return [(plain(label), html.unescape(href)) for href, label in _ANCHOR.findall(markup)]


def _main(page: str) -> str:
    start = page.index('<p class="text-xl font-bold mb-1">')
    return page[start : page.index("</main>", start)]


def _header(page: str) -> str:
    main = _main(page)
    return main[: main.index("Report Content")]


def _box(page: str) -> str | None:
    """The revision box's markup, from its opening tag to the back link; None when it has none."""
    main = _main(page)
    at = main.find("data-revision-box=")
    if at < 0:
        return None
    start = main.rfind("<div", 0, at)
    end = main.rfind("<a", start, main.index('href="/gradebook"', start))
    return main[start:end]


def _box_tag(box: str) -> str:
    return box[: box.index(">") + 1]


def _text_links(markup: str) -> list[str]:
    """The hrefs of the underlined text links in ``markup`` (a button is not underlined)."""
    return [
        html.unescape(href)
        for tag in re.findall(r"<a\b[^>]*>", markup)
        if re.search(r'class="[^"]*\bunderline\b', tag)
        for href in re.findall(r'href="([^"]*)"', tag)
    ]


def _meta(page: str, kind: str) -> str | None:
    found = re.search(rf'<p[^>]*data-report-meta="{kind}"[^>]*>(.*?)</p>', _header(page), re.DOTALL)
    return found.group(1) if found else None


def _revision_page_offer(page: str) -> tuple[tuple[str, str] | None, list[tuple[str, str]]]:
    """The revision page's state badge and its turn-in links (label, href)."""
    start = page.index('data-revision-heading="1"')
    content = page[start : page.index("</main>", start)]
    found = _STATE.search(content)
    state = (found.group(1), plain(found.group(2))) if found else None
    turn_ins = [
        (label, href)
        for label, href in _links(content)
        if label in (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)
    ]
    return state, turn_ins


def raw_ids(page: str) -> list[str]:
    """Every user uid, generated entity uid or curriculum uid in what the page shows a reader:
    its visible text and its labels (aria-label, title, alt, placeholder) — never its hrefs."""
    body = re.sub(r"<(script|style|head)[^>]*>.*?</\1>", " ", page, flags=re.DOTALL)
    labels = " ".join(re.findall(r'(?:aria-label|title|alt|placeholder)="([^"]*)"', body))
    shown = html.unescape(re.sub(r"<[^>]+>", " ", body) + " " + labels)
    return [
        m.group(0) for p in (_USER_UID, _ENTITY_UID, _CURRICULUM_UID) for m in p.finditer(shown)
    ]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[ReportWorld]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w, AsyncExitStack() as stack:
        for who in EXTRA:
            w.clients[who] = await stack.enter_async_context(
                signed_in_client(skuel_app, UIDS[who], MARKS[who])
            )
        for who, (role, name, username) in EXTRA.items():
            await run(
                driver,
                """
                MATCH (u:User {uid: $uid})
                SET u.role = $role, u.email = $uid + '@example.com', u.title = $username,
                    u.created_at = datetime(), u.updated_at = datetime()
                FOREACH (_ IN CASE WHEN $name IS NULL THEN [] ELSE [1] END | SET u.display_name = $name)
                FOREACH (_ IN CASE WHEN $name IS NULL THEN [1] ELSE [] END | REMOVE u.display_name)
                """,
                uid=UIDS[who], role=role, name=name, username=username,
            )  # fmt: skip
        await sync_vault_exercises(
            driver, w.vault, step_uid=STEP2,
            exercises={EX4: LONG_TITLE, EX5: "Sketch the oak", EX6: "Trace the brook"},
            teacher_uid=UIDS["T"], teacher_of={EX5: UIDS["T3"], EX6: UIDS["T4"]},
        )  # fmt: skip
        for learner in ("S20", "S21", "S22"):
            joined = await w.clients[learner].post(
                f"/explore/ps/{STEP2}/progress", data={"state": "learning", "review": "false"}
            )
            assert joined.status_code == 200, joined.text
        e, r = w.entries, w.revisions
        await w.hand_in("S20", EX4, "S20/EX4")
        r["R21"] = await send_revision(driver, w.clients["T"], e["S20/EX4"], f"{MARK} R21")
        await w.hand_in("S21", EX5, "S21/EX5")
        r["R22"] = await send_revision(driver, w.clients["T3"], e["S21/EX5"], f"{MARK} R22")
        await w.hand_in("S22", EX6, "S22/EX6")
        r["R23"] = await send_revision(driver, w.clients["T4"], e["S22/EX6"], f"{MARK} R23")
        reports: dict[str, str] = {}
        erased_report = await run(
            driver, "MATCH (x:RevisedExercise {uid: $u}) RETURN x.report_uid AS r", u=r["R23"]
        )
        erased = await w.clients["A"].post(
            "/api/admin/users/hard-delete",
            params={"uid": UIDS["T4"]},
            json={"confirm": "erase", "reason": "the report page's erased-teacher case"},
        )
        assert erased.status_code == 200, erased.text
        journal = await ingest_user_entry(
            data={"pipeline": "extract_activities", "title": "Kestrel morning",
                  "status": "completed", "content": f"{MARK} I watched the kestrel hover."},
            file_path=Path(f"/vault/{MARKS['S23']}/kestrel-morning.md"), user_uid=UIDS["S23"],
            user_entry_service=services.user_entry,
        )  # fmt: skip
        assert journal.is_ok, journal
        e["S23/journal"] = str(journal.value["uid"])
        with pytest.MonkeyPatch.context() as llm:
            llm.setattr(services.entry_report, "llm_caller", _CannedLlm())
            reflection = await services.entry_report.generate_entry_response(
                e["S23/journal"], UIDS["S23"]
            )
        assert reflection.is_ok, reflection
        for case, (_who, how) in CASES.items():
            kind, key = how.split(":", 1)
            if kind == "rev":
                rows = await run(
                    driver, "MATCH (x:RevisedExercise {uid: $u}) RETURN x.report_uid AS r", u=r[key]
                )
                reports[case] = str(rows[0]["r"])
            elif kind in ("ai", "feedback"):
                rows = await run(
                    driver,
                    """
                    MATCH (x:Entity:EntryReport)-[:REPORT_FOR]->(:Entity {uid: $e})
                    WHERE x.processor_type = $source
                      AND ($source = 'llm' OR x.assessment_outcome = 'approved')
                    RETURN x.uid AS r
                    """,
                    e=e[key], source="llm" if kind == "ai" else "human",
                )  # fmt: skip
                assert len(rows) == 1, (case, rows)
                reports[case] = str(rows[0]["r"])
            elif kind == "erased":
                reports[case] = str(erased_report[0]["r"])
            else:
                reports[case] = reflection.value.uid
        # Usernames and step titles as production stores them (the rig stores each uid there).
        for who, uid in UIDS.items():
            if who not in EXTRA:
                await run(
                    driver,
                    "MATCH (u:User {uid: $u}) SET u.title = $name",
                    u=uid, name=re.sub(r"[^a-z]", "", CAST.names.get(who, who).lower()),
                )  # fmt: skip
        for step, title in ((CAST.step, "Kestrel step"), (STEP2, "Hedgerow step")):
            await run(driver, "MATCH (s:Entity {uid: $u}) SET s.title = $t", u=step, t=title)
        yield ReportWorld(w, reports)


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    return record_statements(monkeypatch)


# ============================================================================
# The world
# ============================================================================


async def test_the_world_holds_each_case(world: ReportWorld) -> None:
    rows = await run(
        world.driver,
        """
        UNWIND $uids AS uid
        MATCH (x:Entity:EntryReport {uid: uid})
        RETURN x.uid AS uid, x.processor_type AS source,
               EXISTS { MATCH (:RevisedExercise)-[:RESPONDS_TO_REPORT]->(x) } AS has_revision,
               EXISTS { MATCH (x)-[:REPORT_FOR]->() } AS has_subject,
               EXISTS { MATCH (:User {uid: x.author_uid}) } AS has_author
        """,
        uids=list(world.reports.values()),
    )
    by_case = {
        case: next(r for r in rows if r["uid"] == uid) for case, uid in world.reports.items()
    }

    assert {c for c, r in by_case.items() if r["has_revision"]} == set(WITH_A_REVISION)
    assert {c for c, r in by_case.items() if r["source"] == "llm"} == set(AI_REPORTS)
    assert {c for c, r in by_case.items() if not r["has_subject"]} == {"Q13"}
    assert {c for c, r in by_case.items() if not r["has_author"]} == {*AI_REPORTS, "Q23"}


# ============================================================================
# The box: the revision page's state, lines and turn-in
# ============================================================================


@pytest.mark.parametrize("case", WITH_A_REVISION)
async def test_the_box_names_the_state_and_offers_the_turn_in_the_revision_page_does(
    world: ReportWorld, case: str
) -> None:
    who = CASES[case][0]
    box = _box((await world.page(case)).text)
    revision = await world.clients[who].get(
        "/revised-exercises/detail", params={"uid": world.revision_uid(case)}
    )

    assert box is not None
    found = _STATE.search(box)
    assert found is not None
    box_state = (found.group(1), plain(found.group(2)))
    page_state, page_turn_ins = _revision_page_offer(revision.text)
    box_turn_ins = [
        (label, href)
        for label, href in _links(box)
        if label in (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)
    ]
    assert box_state == page_state
    assert box_state == (STATE[case], REVISION_BADGE[(False, STATE[case])][0])
    assert box_turn_ins == page_turn_ins
    expected = TURN_IN[case]
    assert [label for label, _href in box_turn_ins] == ([expected] if expected else [])


@pytest.mark.parametrize("case", WITH_A_REVISION)
async def test_every_link_in_the_box_opens_for_its_reader(world: ReportWorld, case: str) -> None:
    who = CASES[case][0]
    box = _box((await world.page(case)).text)
    assert box is not None
    links = _links(box)

    assert (
        VIEW_REVISION_INSTRUCTIONS_LABEL,
        f"/revised-exercises/detail?uid={world.revision_uid(case)}",
    ) in links
    for _label, href in links:
        followed = await world.clients[who].get(href)
        assert followed.status_code == 200, href


@pytest.mark.parametrize("case", WITH_A_REVISION)
async def test_the_box_is_amber_only_while_something_is_to_do_and_carries_no_text_link_there(
    world: ReportWorld, case: str
) -> None:
    box = _box((await world.page(case)).text)
    assert box is not None
    amber = "bg-amber-50" in _box_tag(box)

    to_do = STATE[case] == "to_do" and case not in REMOVED
    assert amber == to_do
    if amber:
        assert TO_DO_SENTENCE in plain(box)
        assert _text_links(box) == []
    elif STATE[case] in ("turned_in", "closed"):
        # the control: the neutral box carries the revision page's line, and its link
        assert _text_links(box) != []


async def test_a_newer_revision_and_a_removed_exercise_are_said_and_offer_no_turn_in(
    world: ReportWorld,
) -> None:
    successor = _box((await world.page("Q03")).text)
    removed = _box((await world.page("Q14")).text)

    assert successor is not None and removed is not None
    assert 'data-revision-note="successor"' in successor
    assert (
        "Open revision 2 →",
        f"/revised-exercises/detail?uid={world.w.revisions['R5']}",
    ) in _links(successor)
    assert 'data-revision-note="exercise-removed"' in removed
    assert TO_DO_SENTENCE not in plain(removed)


async def test_the_answered_entry_deleted_reads_the_rule_as_it_is(world: ReportWorld) -> None:
    """A revision whose answered entry is deleted reads "To do" under the one rule and is
    offered "Submit Revision", on the report page as on the revision page. Not the intended
    behaviour: the remedy for a revision outliving its answered entry is decided elsewhere, and
    this test turns red when it lands."""
    box = _box((await world.page("Q13")).text)

    assert box is not None
    found = _STATE.search(box)
    assert found is not None and found.group(1) == "to_do"
    assert SUBMIT_REVISION_LABEL in [label for label, _href in _links(box)]


@pytest.mark.parametrize("case", WITHOUT_A_REVISION)
async def test_a_report_without_a_revision_draws_no_box(world: ReportWorld, case: str) -> None:
    page = (await world.page(case)).text

    assert _box(page) is None
    assert SUBMIT_REVISION_LABEL not in plain(_main(page))


# ============================================================================
# The header: who wrote it, the turn-in it answers, what it did
# ============================================================================


@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_author_line_names_the_teacher_and_no_one_for_an_ai_report(
    world: ReportWorld, case: str
) -> None:
    author = _meta((await world.page(case)).text, "author")

    assert author is not None
    if AUTHOR[case]:
        assert plain(author).startswith(f"{AUTHOR[case]} · ")
    else:
        assert "From" not in plain(author)
        assert re.fullmatch(r"\d{2} [A-Z][a-z]{2} \d{4}", plain(author))


@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_turn_in_line_opens_the_entry_the_report_answers(
    world: ReportWorld, case: str
) -> None:
    who = CASES[case][0]
    line = _meta((await world.page(case)).text, "turn-in")

    assert line is not None
    if case == "Q13":
        assert plain(line) == TURN_IN_DELETED
        return
    ((label, href),) = _links(line)
    assert label == VIEW_IT_LABEL
    subject = await run(
        world.driver,
        "MATCH (:EntryReport {uid: $r})-[:REPORT_FOR]->(s) RETURN s.uid AS uid",
        r=world.reports[case],
    )
    assert href == f"/gradebook/{subject[0]['uid']}"
    assert plain(line).startswith("For your entry of " if case == "Q24" else "For your turn-in v")
    assert (await world.clients[who].get(href)).status_code == 200


@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_header_says_what_the_report_did(world: ReportWorld, case: str) -> None:
    header = _header((await world.page(case)).text)
    outcome = await run(
        world.driver,
        "MATCH (x:EntryReport {uid: $r}) RETURN x.assessment_outcome AS o",
        r=world.reports[case],
    )
    found = re.search(r'data-report-outcome="(\w+)"[^>]*>(.*?)</span>', header, re.DOTALL)

    if outcome[0]["o"] is None:
        assert found is None
        return
    assert found is not None
    words = {o.value: w for o, w in REPORT_OUTCOME_WORDS.items()}
    assert (found.group(1), plain(found.group(2))) == (outcome[0]["o"], words[outcome[0]["o"]])


@pytest.mark.parametrize("case", sorted(CASES))
async def test_no_raw_id_reaches_the_reader(world: ReportWorld, case: str) -> None:
    page = await world.page(case)

    assert page.status_code == 200
    assert raw_ids(page.text) == []


async def test_the_raw_id_reader_sees_each_kind_of_id() -> None:
    """The instrument's control: each kind of id it must catch, in text and in a label."""
    shown = (
        f"<p>From: {seed_user_uid('x')} (Teacher)</p><p>Subject: ue_0123456789abcdef</p>"
        f'<span aria-label="ex.{MARK}.kestrel">x</span>'
    )
    assert len(raw_ids(shown)) == 3
    assert raw_ids('<a href="/gradebook/ue_0123456789abcdef">View it</a>') == []


# ============================================================================
# Who reads it, and what it costs
# ============================================================================


@pytest.mark.parametrize(
    ("case", "sent"), [("Q01", 2), ("Q03", 2), ("Q11", 2), ("Q20", 1), ("Q19", 1)]
)
async def test_a_page_sends_two_statements_with_a_revision_and_one_without(
    world: ReportWorld, statements: StatementRecorder, case: str, sent: int
) -> None:
    response, count = await statements.measure(lambda: world.page(case))

    assert response.status_code == 200
    assert count == sent


@pytest.mark.parametrize("who", ["T", "T2", "X"])
async def test_a_refusal_sends_one_statement_and_reads_as_a_uid_that_names_nothing(
    world: ReportWorld, statements: StatementRecorder, who: str
) -> None:
    """The revision's standing is not scoped, so it is read only after the owner read admitted
    the reader: the authoring teacher (T), another teacher and a stranger each get one statement
    and the page a uid that names nothing gets."""
    echoes = re.compile(
        r"\b[a-z]{2,12}_[0-9a-f]{16}\b|\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?"
    )
    refused, refused_sent = await statements.measure(lambda: world.page("Q01", who))
    nothing, nothing_sent = await statements.measure(
        lambda: world.clients[who].get(
            "/entry-reports/detail", params={"uid": "er_00000000deadbeef"}
        )
    )

    assert (refused.status_code, nothing.status_code) == (404, 404)
    assert (refused_sent, nothing_sent) == (1, 1)
    assert echoes.sub("<e>", refused.text) == echoes.sub("<e>", nothing.text)


def _capturing(
    send: Any, captured: list[tuple[str, dict[str, Any]]]
) -> Any:  # boundary: neo4j's run
    # boundary: the query, parameters and options neo4j's run takes, forwarded verbatim
    async def run_and_keep(self: object, query: Any, *args: Any, **kwargs: Any) -> Any:
        # boundary: the statement's parameters, whatever the read sends
        params: dict[str, Any] = dict(args[0]) if args and isinstance(args[0], dict) else {}
        params |= kwargs.get("parameters") or {}
        params |= {
            k: v for k, v in kwargs.items() if k not in ("timeout", "metadata", "parameters")
        }
        captured.append((str(getattr(query, "text", query)), params))
        return await send(self, query, *args, **kwargs)

    return run_and_keep


async def _page_db_hits(world: ReportWorld, case: str) -> dict[str, int]:
    """The db hits of each statement the page sends — keyed "owner read" for the report's own
    read, else by its order — each planned afresh from fresh index statistics
    (``db.prepareForReplanning()``, ``CYPHER replan=force``)."""
    captured: list[tuple[str, dict[str, Any]]] = []  # boundary: statements and their parameters
    with pytest.MonkeyPatch.context() as patch:
        for cls in (AsyncSession, AsyncTransaction, AsyncManagedTransaction):
            patch.setattr(cls, "run", _capturing(cls.run, captured))
        await world.page(case)
    await run(world.driver, "CALL db.prepareForReplanning()")

    def hits(plan: Any) -> int:  # boundary: the driver's profiled plan tree
        return int(plan.get("dbHits", 0)) + sum(hits(child) for child in plan.get("children", []))

    costs: dict[str, int] = {}
    for i, (statement, params) in enumerate(captured):
        async with world.driver.session() as session:
            result = await session.run("CYPHER replan=force PROFILE " + statement, params)
            await result.data()
            key = "owner read" if "MATCH (n:EntryReport" in statement else f"statement {i}"
            costs[key] = hits((await result.consume()).profile)
    return costs


#: revisions sent on other reports before the cost is read again (each a revision and a turn-in)
MORE_REVISIONS = 40


async def test_the_pages_cost_does_not_grow_with_the_revisions_on_other_reports(
    world: ReportWorld,
) -> None:
    """The revision is reached from the report through its ``RESPONDS_TO_REPORT`` edge, in the
    owner read, never by matching every revision's ``report_uid`` (which no index covers). Zed
    then hands in work and takes forty revisions on it: the owner read reads no more for them,
    on a report with a revision or without one, and the page of a report without one sends
    nothing else. (A report with a revision also sends the revision's standing — the revision
    page's own read, held by that page's tests.) Runs last: it adds to the world."""
    before = {case: await _page_db_hits(world, case) for case in ("Q01", "Q20")}
    newest = await world.w.hand_in("S10", CAST.ex1, "S10/more-0")
    for i in range(1, MORE_REVISIONS + 1):
        revision = await send_revision(world.driver, world.clients["T"], newest, f"{MARK} more {i}")
        newest = await world.w.hand_in("S10", revision, f"S10/more-{i}")
    after = {case: await _page_db_hits(world, case) for case in ("Q01", "Q20")}

    for case in ("Q01", "Q20"):
        grew = after[case]["owner read"] - before[case]["owner read"]
        assert grew < MORE_REVISIONS // 4, (case, before, after)
    assert sum(after["Q20"].values()) - sum(before["Q20"].values()) < MORE_REVISIONS // 4, (
        before,
        after,
    )
