"""The step page's Submissions & Feedback section lists the learner's turn-ins on the step's exercises
=====================================================================================================

``/learning-loop/ps/{uid}/submissions-and-feedback``, under the exercise pills on
``/explore/ps/{uid}``: one list, one row per turn-in of the learner on an exercise the step
lists, wherever it was handed in from — the set the pill above reads. The exercise's newest
turn-in wears the pill's own badge, every earlier one "Earlier version"; each report is one
plain-text line under its turn-in, saying what it did; at most ten turn-ins per exercise, the
rest counted on a line that opens the exercise's exchange. The section offers no action of its
own: no "Revise →". A removed exercise's turn-ins are not listed. One statement, started from
the learner.

The world is ``tests/integration/_exercise_world_rig.py``'s (its table of cases C01 to C23), plus:

====  ======  ====  ===========================================================================
case  who     ex    the case
====  ======  ====  ===========================================================================
C24   Fay     EX1   v1 from the step, T's revision R17 on it, then v2 from the step
C25   Fay     EX2   v1 from the step reported by T2 (approves), then v2 asking no reviewer
C26   Gus     EX1   one turn-in with three reports: AI, T's revision R18, AI again
C27   Hal     EX2   a turn-in with a long title (one 49-character token), R19 sent
C28   Lim     EX1   a turn-in from the step, R20 to do; then …
C29   Lim     EX2   … 100 newer turn-ins asking no reviewer: past the cap of ten per exercise
====  ======  ====  ===========================================================================

and a second step listing EX1 alone, synced through the content vault.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j import AsyncManagedTransaction, AsyncSession, AsyncTransaction

from core.constants import QueryLimit
from core.models.enums.learning_enums import AssessmentOutcome
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._activity_link_rig import sync_vault, touch_forward
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, plain, run
from tests.integration._revision_rig import send_revision
from ui.learning_loop.report_words import REPORT_OUTCOME_WORDS
from ui.learning_loop.submissions_section import EARLIER_VERSION_LABEL, NOTHING_TURNED_IN

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzstepsection"
CAST = Cast(MARK, extra={"S20": "Fay", "S21": "Gus", "S22": "Hal", "S23": "Lim"})
UIDS = CAST.uids
STEP = CAST.step
SECOND_STEP = f"ps.{MARK}.second"
EX1, EX2, EX3 = CAST.ex1, CAST.ex2, CAST.ex3
LONG_TITLE = (
    "Hedgerow survey: hawthorn, blackthorn and field maple counted stem by stem along the "
    "whole north boundary (hedgerow_north_boundary_survey_final_version.md)"
)
LIM_BULK = 100
CAP = QueryLimit.SMALL

#: case -> (who, exercise)
CASES: dict[str, tuple[str, str]] = {
    "C01": ("S10", EX1), "C02": ("S11", EX1), "C03": ("S12", EX1), "C04": ("S16", EX1),
    "C05": ("S13", EX1), "C06": ("S14", EX1), "C07": ("S15", EX1), "C08": ("S2", EX1),
    "C09": ("S1", EX2), "C10": ("S1", EX1), "C11": ("S2", EX2), "C12": ("S4", EX1),
    "C13": ("S5", EX1), "C14": ("S7", EX1), "C15": ("S3", EX1), "C16": ("S6", EX1),
    "C17": ("S8", EX1), "C18": ("S9", EX3), "C19": ("X", EX1), "C20": ("S17", EX1),
    "C21": ("S18", EX1), "C22": ("S19", EX1), "C23": ("T", EX1), "C24": ("S20", EX1),
    "C25": ("S20", EX2), "C26": ("S21", EX1), "C27": ("S22", EX2), "C28": ("S23", EX1),
    "C29": ("S23", EX2),
}  # fmt: skip
#: every reader with a page: the learners, the exercise's teacher, a member not on the step
READERS = tuple(dict.fromkeys(who for who, _ex in CASES.values()))


# ============================================================================
# Reading the fragment
# ============================================================================


@dataclass
class Turn:
    """One row: the turn-in, its exercise, its badge, its links and its report lines."""

    entry: str
    exercise: str
    standing: str | None
    earlier: bool
    links: list[tuple[str, str]]
    reports: list[tuple[str, str, str]] = field(default_factory=list)  # (uid, words, inner html)


@dataclass
class Section:
    turns: list[Turn]
    more: dict[str, tuple[str, str]]  # exercise -> (text, href)
    count: str | None
    empty: bool
    text: str


_TURN = re.compile(
    r'<div[^>]*data-entry-uid="([^"]+)"[^>]*data-exercise-uid="([^"]+)"[^>]*>(.*?)'
    r'(?=<div[^>]*data-entry-uid="|<p[^>]*data-more-turn-ins="|\Z)',
    re.DOTALL,
)
_REPORT = re.compile(r'<div[^>]*data-report-uid="([^"]+)"[^>]*>(.*?)</div>', re.DOTALL)
_MORE = re.compile(r'<p[^>]*data-more-turn-ins="([^"]+)"[^>]*>(.*?)</p>', re.DOTALL)
_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)
_STANDING = re.compile(r'data-exercise-standing="(\w+)"')


def _links(region: str) -> list[tuple[str, str]]:
    return [(plain(label), html.unescape(href)) for href, label in _ANCHOR.findall(region)]


def read_section(text: str) -> Section:
    """The fragment as the reader sees it: each turn-in row, the cap's lines, the count."""
    turns = []
    for entry, exercise, body in _TURN.findall(text):
        reports = [
            (uid, plain(_ANCHOR.sub("", inner)), inner) for uid, inner in _REPORT.findall(body)
        ]
        row = _REPORT.sub("", body)
        standing = _STANDING.search(row)
        turns.append(
            Turn(
                entry=entry,
                exercise=html.unescape(exercise),
                standing=standing.group(1) if standing else None,
                earlier="data-earlier-version" in row,
                links=_links(row),
                reports=reports,
            )
        )
    more = {
        html.unescape(key): (plain(body), _links(body)[0][1]) for key, body in _MORE.findall(text)
    }
    count = re.search(r">(\d+ submissions?)<", text)
    return Section(
        turns=turns,
        more=more,
        count=count.group(1) if count else None,
        empty=NOTHING_TURNED_IN in html.unescape(text),
        text=text,
    )


# ============================================================================
# The world
# ============================================================================


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        c, e, r = w.clients, w.entries, w.revisions
        # Fay: several turn-ins from the step on two exercises
        await w.hand_in("S20", EX1, "S20/EX1", from_step=True)
        r["R17"] = await send_revision(w.driver, c["T"], e["S20/EX1"], f"{MARK} R17")
        await w.hand_in("S20", EX1, "S20/EX1-v2", from_step=True)
        await w.hand_in("S20", EX2, "S20/EX2", from_step=True)
        reported = await c["T2"].post(
            f"/api/teaching/review/{e['S20/EX2']}/report",
            files={"feedback_file": ("fb.md", f"{MARK} good map".encode(), "text/markdown")},
        )
        assert "Feedback submitted successfully." in reported.text, reported.text
        await w.hand_in("S20", EX2, "S20/EX2-v2", review=False, from_step=True)
        # Gus: three reports on one turn-in
        await w.hand_in("S21", EX1, "S21/EX1", from_step=True)
        await w.ai_report("S21", "S21/EX1")
        r["R18"] = await send_revision(w.driver, c["T"], e["S21/EX1"], f"{MARK} R18")
        await w.ai_report("S21", "S21/EX1")
        # Hal: a long title
        await w.hand_in("S22", EX2, "S22/EX2", from_step=True, title=LONG_TITLE)
        r["R19"] = await send_revision(w.driver, c["T2"], e["S22/EX2"], f"{MARK} R19")
        # Lim: EX1 first, then more turn-ins on EX2 than the cap shows
        await w.hand_in("S23", EX1, "S23/EX1", from_step=True)
        r["R20"] = await send_revision(w.driver, c["T"], e["S23/EX1"], f"{MARK} R20")
        for i in range(LIM_BULK):
            await w.hand_in("S23", EX2, f"S23/EX2-{i:03d}", review=False, from_step=True)
        # a second step lists EX1 alone (the content-vault door)
        second = w.vault / f"{SECOND_STEP}.md"
        second.write_text(
            f"---\ntype: ps\nuid: {SECOND_STEP}\ntitle: {SECOND_STEP}\n"
            f"exercise_uids:\n  - {EX1}\n---\nAnother lesson.\n"
        )
        touch_forward(second)
        await sync_vault(w.driver, w.vault)
        yield w


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    return record_statements(monkeypatch)


async def _section(world: World, who: str, step: str = STEP) -> Section:
    page = await world.clients[who].get(f"/learning-loop/ps/{step}/submissions-and-feedback")
    assert page.status_code == 200, page.text[:300]
    return read_section(page.text)


# boundary: the rows a raw read returns
async def _turn_ins(driver: AsyncDriver, who: str, exercise: str) -> list[dict[str, Any]]:
    """The learner's turn-ins on ``exercise``, newest first (a tie broken by uid), and the
    outcome of each report on them, newest first — read here, not by the section's read."""
    return await run(
        driver,
        """
        MATCH (:User {uid: $u})-[:OWNS]->(t:Entity:UserEntry)-[:FULFILLS_EXERCISE]->(:Entity {uid: $ex})
        WITH t ORDER BY datetime(t.created_at) DESC, t.uid
        RETURN t.uid AS uid,
               [(r:Entity:EntryReport)-[:REPORT_FOR]->(t) | [toString(datetime(r.created_at)), r.uid]] AS reports
        """,
        u=UIDS[who],
        ex=exercise,
    )


async def test_the_world_holds_each_case(world: World) -> None:
    gus = await _turn_ins(world.driver, "S21", EX1)
    assert len(gus) == 1 and len(gus[0]["reports"]) == 3
    assert len(await _turn_ins(world.driver, "S23", EX2)) == LIM_BULK
    assert (
        len(await _turn_ins(world.driver, "S20", EX1))
        == len(await _turn_ins(world.driver, "S20", EX2))
        == 2
    )
    second = await run(
        world.driver,
        "MATCH (:Entity {uid: $ps})-[:HAS_EXERCISE]->(ex) RETURN collect(ex.uid) AS listed",
        ps=SECOND_STEP,
    )
    assert second[0]["listed"] == [EX1]


# ============================================================================
# 1. One row per turn-in; the newest wears the pill, the others "Earlier version"
# ============================================================================


@pytest.mark.parametrize("case", sorted(CASES))
async def test_each_turn_in_is_one_row_and_the_newest_wears_the_pill(
    world: World, case: str
) -> None:
    """The rows for the case's exercise are the learner's turn-ins on it, newest first, at most
    ten; the first wears the pill read off the same page's exercise list, every other row
    "Earlier version"; each row carries each of its reports once, newest first."""
    who, exercise = CASES[case]
    expected = await _turn_ins(world.driver, who, exercise)
    section = await _section(world, who)
    rows = [t for t in section.turns if t.exercise == exercise]
    pills = await world.step_rows(who)

    if exercise == EX3:  # removed from the step: no pill and no row, though she turned it in
        held = await run(
            world.driver,
            "MATCH (:User {uid: $u})-[:OWNS]->(t:Entity:UserEntry {turn_in_exercise_uid: $ex}) RETURN count(t) AS n",
            u=UIDS[who], ex=exercise,
        )  # fmt: skip
        assert exercise not in pills and rows == [] and held[0]["n"] == 1
        return
    assert [t.entry for t in rows] == [t["uid"] for t in expected][:CAP]
    if rows:
        assert rows[0].standing == pills[exercise].standing
        assert not rows[0].earlier
    for row in rows[1:]:
        assert row.earlier and row.standing is None
        assert EARLIER_VERSION_LABEL in plain(section.text)
    for row, turn_in in zip(rows, expected, strict=False):
        newest_first = [uid for _at, uid in sorted(turn_in["reports"], reverse=True)]
        assert [uid for uid, _w, _inner in row.reports] == newest_first, case


async def test_one_turn_in_with_three_reports_is_one_row_with_three_lines(world: World) -> None:
    """Gus: one row, its three reports under it in the order written — AI feedback, the
    revision request, AI feedback — and the count counts turn-ins."""
    section = await _section(world, "S21")

    (row,) = section.turns
    assert [words for _uid, words, _inner in row.reports] == [
        REPORT_OUTCOME_WORDS[AssessmentOutcome.AI_EVALUATED],
        REPORT_OUTCOME_WORDS[AssessmentOutcome.NEEDS_REVISION],
        REPORT_OUTCOME_WORDS[AssessmentOutcome.AI_EVALUATED],
    ]
    assert section.count == "1 submission"


async def test_approved_work_wears_approved_and_its_report_line_says_what_it_asked(
    world: World,
) -> None:
    """Ana: the row reads "Approved" as the pill does; under it, in plain text, the report
    that asked for the revision says it asked — not a status badge."""
    (row,) = (await _section(world, "S3")).turns

    assert row.standing == "approved"
    ((_uid, words, inner),) = row.reports
    assert words == REPORT_OUTCOME_WORDS[AssessmentOutcome.NEEDS_REVISION]
    assert "rounded-full" not in inner


async def test_a_report_line_names_each_outcome_in_plain_words(world: World) -> None:
    for who, outcome in (
        ("S14", AssessmentOutcome.APPROVED),
        ("S13", AssessmentOutcome.AI_EVALUATED),
    ):
        (row,) = (await _section(world, who)).turns
        ((_uid, words, inner),) = row.reports
        assert words == REPORT_OUTCOME_WORDS[outcome], who
        assert "rounded-full" not in inner, who


# ============================================================================
# 2. Which turn-ins: every one on the step's exercises, the reader's own only
# ============================================================================


async def test_a_turn_in_from_the_revision_page_or_the_vault_is_listed(world: World) -> None:
    """Lee's turn-in against R4, Mia's against R10, Sam's chain and Rex's vault copy carry no
    step; each is listed, and it is the row the pill reads."""
    for who, exercise, entry in (
        ("S2", EX2, "S2/R4"), ("S7", EX1, "S7/R10"), ("S1", EX1, "S1/R5"), ("S18", EX1, "S18/copy"),
    ):  # fmt: skip
        rows = [t for t in (await _section(world, who)).turns if t.exercise == exercise]
        assert rows[0].entry == world.entries[entry], who
        assert not rows[0].earlier


async def test_each_page_lists_its_readers_turn_ins_and_no_one_elses(world: World) -> None:
    """Every row on every reader's page is that reader's own turn-in, while other readers'
    turn-ins sit on the same exercises; the teacher's own turn-in against R2 is on her page."""
    owners = {
        row["uid"]: row["owner"]
        for row in await run(
            world.driver,
            "MATCH (u:User)-[:OWNS]->(t:Entity:UserEntry)-[:FULFILLS_EXERCISE]->(:Entity) "
            "RETURN t.uid AS uid, u.uid AS owner",
        )
    }
    listed = 0
    for who in READERS:
        section = await _section(world, who)
        for turn in section.turns:
            assert owners[turn.entry] == UIDS[who], (who, turn.entry)
            listed += 1
    assert listed > 40
    teacher = await _section(world, "T")
    assert [t.entry for t in teacher.turns] == [world.entries["T/R2"]]
    lee = await _section(world, "S2")
    assert world.entries["T/R2"] not in {t.entry for t in lee.turns}


async def test_a_removed_exercise_is_not_listed_and_the_empty_line_says_so(world: World) -> None:
    """Ola turned in only on EX3, now off the step: her section draws the empty line and no
    row, while her GradeBook still carries the exercise."""
    section = await _section(world, "S9")

    assert section.turns == [] and section.empty
    assert EX3 in await world.gradebook("S9")


async def test_nothing_turned_in_reads_the_empty_line(world: World) -> None:
    for who in ("S10", "X", "S11"):  # nothing at all, not on the step, a draft only
        section = await _section(world, who)
        assert section.turns == [] and section.empty and section.count is None, who


async def test_a_second_step_listing_the_exercise_lists_the_same_turn_ins(world: World) -> None:
    """Sam's EX1 turn-ins appear under the second step too, and his EX2 ones do not."""
    first = [t.entry for t in (await _section(world, "S1")).turns if t.exercise == EX1]
    second = await _section(world, "S1", SECOND_STEP)

    assert [t.entry for t in second.turns] == first
    assert {t.exercise for t in second.turns} == {EX1}


# ============================================================================
# 3. The cap: ten per exercise, the rest on the exchange
# ============================================================================


async def test_ten_per_exercise_then_a_line_opening_the_exchange(world: World) -> None:
    """Lim: EX2's newest ten and a line counting the other ninety, opening EX2's exchange;
    her EX1 turn-in, older than all of them, is still listed."""
    section = await _section(world, "S23")

    ex2 = [t for t in section.turns if t.exercise == EX2]
    ex1 = [t for t in section.turns if t.exercise == EX1]
    assert len(ex2) == CAP and len(ex1) == 1
    assert ex1[0].entry == world.entries["S23/EX1"]
    text, href = section.more[EX2]
    assert f"{LIM_BULK - CAP} earlier turn-ins" in text
    assert href == f"/exchange?exercise={EX2}"
    assert EX1 not in section.more
    opened = await world.clients["S23"].get(href)
    assert opened.status_code == 200, opened.text[:300]
    assert section.count == f"{CAP + 1} submissions"


# ============================================================================
# 4. No action of its own; every link opens
# ============================================================================


@pytest.mark.parametrize("who", READERS)
async def test_the_section_offers_no_revise_and_every_link_opens(world: World, who: str) -> None:
    section = await _section(world, who)
    links = [href for t in section.turns for _label, href in t.links] + [
        href for t in section.turns for _u, _w, inner in t.reports for _l, href in _links(inner)
    ]

    assert "Revise" not in plain(section.text)
    assert "Revision Requested</span>" not in "".join(
        i for t in section.turns for _u, _w, i in t.reports
    )
    for href in dict.fromkeys(links):
        opened = await world.clients[who].get(href)
        assert opened.status_code == 200, (who, href)
    if section.turns:
        assert links


# ============================================================================
# 5. One statement, bounded by what the learner owns
# ============================================================================


@pytest.mark.parametrize("who", ["S1", "S3", "S10", "S23"])
async def test_the_fragment_sends_one_statement(
    world: World, statements: StatementRecorder, who: str
) -> None:
    response, sent = await statements.measure(
        lambda: world.clients[who].get(f"/learning-loop/ps/{STEP}/submissions-and-feedback")
    )

    assert response.status_code == 200
    assert sent == 1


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


#: a few users who each own many notes, seeded after the index statistics were sampled: the
#: counts say a user owns much, the stale ``entity_type`` sample says entries are few. A
#: planner given one pattern from the learner to the step then started it from every
#: learner's entries (that index) instead of from the learner: 40,551 db hits for Zed, measured
NOISE_USERS, NOISE_NOTES = 10, 1000


async def _seed_noise(driver: AsyncDriver) -> list[str]:
    users: list[str] = [seed_user_uid(f"{MARK}noise{i}") for i in range(NOISE_USERS)]
    await run(
        driver,
        """
        UNWIND range(0, size($users) - 1) AS i
        CREATE (u:User {uid: $users[i], title: $users[i]})
        WITH u, i
        UNWIND range(1, $notes) AS n
        CREATE (e:Entity:UserEntry {uid: 'ue.' + $mark + '.noise-' + toString(i) + '-' + toString(n),
                                    entity_type: 'user_entry', pipeline: 'knowledge', title: 'note',
                                    user_uid: u.uid, created_at: '2026-01-03'})
        CREATE (u)-[:OWNS]->(e)
        """,
        users=users, notes=NOISE_NOTES, mark=MARK,
    )  # fmt: skip
    return users


async def test_a_learner_with_nothing_costs_few_db_hits_beside_a_class_full_of_turn_ins(
    world: World,
) -> None:
    """Zed holds no turn-in while the others hold over a hundred on the step's exercises, and
    a few users each own many notes the index sample has not seen: planned afresh from those
    statistics (``CYPHER replan=force``), the read stays under a small bound, because it binds
    what Zed owns before anything else."""
    others = await run(
        world.driver,
        "MATCH (:Entity {uid: $ps})-[:HAS_EXERCISE]->()<-[:FULFILLS_EXERCISE]-(t) RETURN count(t) AS n",
        ps=STEP,
    )
    assert others[0]["n"] > 100

    captured: list[tuple[str, dict[str, Any]]] = []  # boundary: statements and their parameters
    with pytest.MonkeyPatch.context() as patch:
        for cls in (AsyncSession, AsyncTransaction, AsyncManagedTransaction):
            patch.setattr(cls, "run", _capturing(cls.run, captured))
        await _section(world, "S10")
    ((statement, params),) = captured
    await run(
        world.driver, "CALL db.prepareForReplanning()"
    )  # sample the indexes now, before the noise
    noise = await _seed_noise(world.driver)
    try:
        async with world.driver.session() as session:
            result = await session.run("CYPHER replan=force PROFILE " + statement, params)
            await result.data()
            summary = await result.consume()
    finally:
        await run(
            world.driver,
            "MATCH (n) WHERE n.uid IN $users OR n.uid STARTS WITH $notes DETACH DELETE n",
            users=noise, notes=f"ue.{MARK}.noise-",
        )  # fmt: skip

    def hits(plan: Any) -> int:  # boundary: the driver's profiled plan tree
        return int(plan.get("dbHits", 0)) + sum(hits(child) for child in plan.get("children", []))

    assert hits(summary.profile) < 200
