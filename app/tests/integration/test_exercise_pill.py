"""The exercise pill says where the learner's work on an exercise stands
=====================================================================

The step page's exercise list (``/learning-loop/ps/{uid}/exercises``) and ``/library/exercises``
draw one row per exercise with a pill and an action link. The pill reads the learner's NEWEST
turn-in on the exercise and decides by the GradeBook line's own rule
(``ExchangeStatus.derive`` over that turn-in's status and whether a report stands on it):
"Revision Requested" while it waits on the student, "Feedback Available" once reported,
"Submitted" otherwise; "Approved" once the teacher approved the work a revision answers.
The report it carries is that turn-in's own — never another turn-in's. "Revision Requested"
opens the revision page; "Approved" and "Submitted" open the work; a turn-in outranks a
draft. So the pill and the GradeBook line agree on every exercise both draw, but the
approved one: "Approved" beside the GradeBook's "Feedback received".

The world is written through the app's own doors (``tests/integration/_exercise_world_rig.py``,
which holds its table of cases): one PathStep whose exercises EX1 and EX3 name T and EX2 names
T2, synced from a content vault. Each case is one learner's row.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from core.models.enums.pipeline import ExerciseStanding
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world
from tests.integration._exercise_world_rig import run as _run
from ui.learning_loop.exercise_status import (
    EXERCISE_STANDING_WORDS,
    SUBMIT_LABEL,
    VIEW_ENTRY_LABEL,
    VIEW_REPORT_LABEL,
    VIEW_REVISION_LABEL,
    VIEW_SUBMISSION_LABEL,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzexercisepill"
CAST = Cast(MARK)
UIDS = CAST.uids
STEP = CAST.step
EX1, EX2, EX3 = CAST.ex1, CAST.ex2, CAST.ex3

N, P, S, F, R, A = (
    ExerciseStanding.NOT_SUBMITTED,
    ExerciseStanding.IN_PROGRESS,
    ExerciseStanding.SUBMITTED,
    ExerciseStanding.FEEDBACK_AVAILABLE,
    ExerciseStanding.REVISION_REQUESTED,
    ExerciseStanding.APPROVED,
)

#: case -> (who, exercise, the standing, what its link opens: submit | entry:<e> |
#: report:<e> (the newest report on entry e) | revision:<r>)
CASES: dict[str, tuple[str, str, ExerciseStanding, str]] = {
    "C01": ("S10", EX1, N, "submit"),
    "C02": ("S11", EX1, P, "entry:S11/draft"),
    "C03": ("S12", EX1, S, "entry:S12/EX1"),
    "C04": ("S16", EX1, S, "entry:S16/EX1"),
    "C05": ("S13", EX1, F, "report:S13/EX1"),
    "C06": ("S14", EX1, F, "report:S14/EX1"),
    "C07": ("S15", EX1, R, "revision:R15"),
    "C08": ("S2", EX1, R, "revision:R2"),
    "C09": ("S1", EX2, R, "revision:R3"),
    "C10": ("S1", EX1, R, "revision:R13"),
    "C11": ("S2", EX2, S, "entry:S2/R4"),
    "C12": ("S4", EX1, S, "entry:S4/EX1-again"),
    "C13": ("S5", EX1, F, "report:S5/EX1-again"),
    "C14": ("S7", EX1, S, "entry:S7/R10"),
    "C15": ("S3", EX1, A, "entry:S3/EX1"),
    "C16": ("S6", EX1, S, "entry:S6/R9"),
    "C17": ("S8", EX1, N, "submit"),
    "C19": ("X", EX1, N, "submit"),
    "C20": ("S17", EX1, S, "entry:S17/EX1"),
    "C21": ("S18", EX1, S, "entry:S18/copy"),
    "C22": ("S19", EX1, R, "revision:R16"),
    "C23": ("T", EX1, S, "entry:T/R2"),
}
#: the readers not on the step: the library lists nothing for them
NOT_ON_THE_STEP = ("X", "T")
#: the GradeBook line each pill agrees with (ExchangeStatus's words)
GRADEBOOK_WORD = {S: "Waiting", F: "Feedback received", R: "Revision requested"}
LINK_LABEL = {
    "submit": SUBMIT_LABEL,
    "entry": VIEW_SUBMISSION_LABEL,
    "report": VIEW_REPORT_LABEL,
    "revision": VIEW_REVISION_LABEL,
}


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as built:
        yield built


@pytest.fixture
def statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    return record_statements(monkeypatch)


# ============================================================================
# The world
# ============================================================================


async def test_the_world_holds_each_case(world: World) -> None:
    """A turn-in against a revision carries both edges; an approved entry has no report of
    its own beyond the revision's; two cases carry two reports on one turn-in."""
    rows = await _run(
        world.driver,
        """
        UNWIND $uids AS uid
        MATCH (e:Entity:UserEntry {uid: uid})
        RETURN e.uid AS uid, e.status AS status,
               [(e)-[f:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(t) | type(f) + ':' + t.uid] AS edges,
               COUNT { (:Entity:EntryReport)-[:REPORT_FOR]->(e) } AS reports
        """,
        uids=list(world.entries.values()),
    )
    by_name = {
        name: row for row in rows for name, uid in world.entries.items() if uid == row["uid"]
    }
    for name, revision in (("S1/R1", "R1"), ("S2/R4", "R4"), ("S6/R9", "R9"), ("S7/R10", "R10")):
        assert sorted(by_name[name]["edges"]) == sorted(
            [
                f"FULFILLS_EXERCISE:{EX2 if name == 'S2/R4' else EX1}",
                f"FULFILLS_REVISED_EXERCISE:{world.revisions[revision]}",
            ]
        ), name
    assert (by_name["S3/EX1"]["status"], by_name["S3/EX1"]["reports"]) == ("completed", 1)
    assert by_name["S15/EX1"]["reports"] == by_name["S19/EX1"]["reports"] == 2
    assert "S8/EX1" not in by_name  # Eva deleted it


# ============================================================================
# 1. The pill and its link, on both pages
# ============================================================================


@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_step_page_names_where_the_work_stands_and_opens_it(
    world: World, case: str
) -> None:
    who, exercise, standing, target = CASES[case]

    row = (await world.step_rows(who))[exercise]

    assert (row.standing, row.words) == (standing.value, EXERCISE_STANDING_WORDS[standing][0])
    label, href = row.action
    kind = target.partition(":")[0]
    assert label == (VIEW_ENTRY_LABEL if standing is P else LINK_LABEL[kind])
    expected = await world.href_for(target, exercise)
    assert href == (f"{expected}&from_ps={STEP}" if kind == "submit" else expected)


@pytest.mark.parametrize("case", sorted(c for c in CASES if CASES[c][0] not in NOT_ON_THE_STEP))
async def test_the_library_draws_the_same_pill_and_link(world: World, case: str) -> None:
    who, exercise, _standing, _target = CASES[case]

    step = (await world.step_rows(who))[exercise]
    _page, library = await world.library_rows(who)

    assert (library[exercise].standing, library[exercise].words) == (step.standing, step.words)
    assert library[exercise].action[0] == step.action[0]
    assert library[exercise].action[1] == step.action[1].replace(f"&from_ps={STEP}", "")


@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_link_opens_what_it_names(world: World, case: str) -> None:
    who, exercise, standing, _target = CASES[case]
    _label, href = (await world.step_rows(who))[exercise].action

    opened = await world.clients[who].get(href)

    assert opened.status_code == 200, (href, opened.text[:300])
    if standing is R:
        assert 'data-revision-state="to_do"' in opened.text
        assert "Submit Revision" in html.unescape(opened.text)


# ============================================================================
# 2. The pill agrees with the GradeBook line — the approved work the one exception
# ============================================================================


@pytest.mark.parametrize("case", sorted(c for c, v in CASES.items() if v[2] in GRADEBOOK_WORD))
async def test_the_pill_says_what_the_gradebook_line_says(world: World, case: str) -> None:
    """One assertion per exercise both pages draw: the pill read off the step page against
    the line read off the GradeBook."""
    who, exercise, _standing, _target = CASES[case]

    pill = (await world.step_rows(who))[exercise].standing
    line = (await world.gradebook(who))[exercise]

    assert GRADEBOOK_WORD.get(ExerciseStanding(pill)) == line, (pill, line)


async def test_the_approved_work_reads_approved_beside_the_gradebooks_feedback_received(
    world: World,
) -> None:
    """Ana's pair, by name: the one row where the pill and the GradeBook line differ."""
    row = (await world.step_rows("S3"))[EX1]

    assert (row.standing, row.words) == (A.value, "Approved")
    assert (await world.gradebook("S3"))[EX1] == "Feedback received"
    assert [c for c, v in CASES.items() if v[2] is A] == ["C15"]


# ============================================================================
# 3. The order of one turn-in's reports decides nothing
# ============================================================================


async def test_an_ai_report_before_or_after_the_revision_leaves_revision_requested(
    world: World,
) -> None:
    """Cy's AI report came before T's revision, Dee's after it: both read Revision Requested
    and open the revision."""
    for who, rev in (("S15", "R15"), ("S19", "R16")):
        row = (await world.step_rows(who))[EX1]
        assert row.standing == R.value, who
        assert row.action == (
            VIEW_REVISION_LABEL,
            f"/revised-exercises/detail?uid={world.revisions[rev]}",
        )


async def test_another_students_later_turn_in_does_not_move_a_pill(world: World) -> None:
    """Lee's revision on EX1 is to do while other students turned in on EX1 after her, Ms
    Rivera against Lee's own R2 among them: the pill reads Lee's turn-ins only."""
    newest = await _run(
        world.driver,
        """
        MATCH (u:User)-[:OWNS]->(e:Entity:UserEntry)-[:FULFILLS_EXERCISE]->(:Entity {uid: $ex})
        RETURN u.uid AS owner ORDER BY e.created_at DESC LIMIT 1
        """,
        ex=EX1,
    )
    assert newest[0]["owner"] != UIDS["S2"]

    assert (await world.step_rows("S2"))[EX1].standing == R.value


# ============================================================================
# 4. What draws no pill
# ============================================================================


async def test_a_removed_exercise_draws_no_pill_on_either_page(world: World) -> None:
    """Ola's EX3 is off the step: neither page draws it, while both draw her other two."""
    step = await world.step_rows("S9")
    _page, library = await world.library_rows("S9")

    assert set(step) == set(library) == {EX1, EX2}
    assert EX3 not in step and EX3 not in library
    assert step[EX1].standing == library[EX1].standing == N.value


async def test_a_member_not_on_the_step_has_no_library_row_but_the_step_draws_hers(
    world: World,
) -> None:
    page, library = await world.library_rows("X")
    step = await world.step_rows("X")

    assert library == {}
    assert "No exercises yet" in page
    assert step[EX1].standing == N.value


# ============================================================================
# 5. Statements
# ============================================================================


@pytest.mark.parametrize(
    ("page", "headers"),
    [
        (f"/learning-loop/ps/{STEP}/exercises", {}),
        ("/library/exercises", {"HX-Request": "true"}),
        ("/library/exercises", {}),
    ],
    ids=["step-fragment", "library-fragment", "library-page"],
)
@pytest.mark.parametrize("who", ["S1", "S3", "S10"])
async def test_each_page_sends_one_statement(
    world: World, statements: StatementRecorder, page: str, headers: dict[str, str], who: str
) -> None:
    response, sent = await statements.measure(lambda: world.clients[who].get(page, headers=headers))

    assert response.status_code == 200
    assert sent == 1
