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

The world is written through the app's own doors: one PathStep whose exercises EX1 and EX3
name T and EX2 names T2, synced from a content vault. Each case is one learner's row:

====  ======  ====  ===========================================================================
case  who     ex    the case
====  ======  ====  ===========================================================================
C01   Zed     EX1   started the step, nothing else
C02   Uma     EX1   a draft in progress only (the personal-vault door)
C03   Kai     EX1   a first turn-in awaiting review, then a newer draft beside it
C04   Al      EX1   a first turn-in asking no reviewer
C05   Bo      EX1   a turn-in with an AI report
C06   Jo      EX1   a turn-in with the teacher's report
C07   Cy      EX1   an AI report, then T's revision R15 on the same turn-in
C08   Lee     EX1   R2 to do; T turned in against R2 herself, asking no one (the control)
C09   Sam     EX2   R3 to do (T2's)
C10   Sam     EX1   the chain R1 -> R5 -> R13; R13 to do
C11   Lee     EX2   turned in against R4, awaiting review
C12   Ravi    EX1   R7, then a later version of EX1, awaiting review
C13   Noor    EX1   R8, then a later version, reported
C14   Mia     EX1   turned in against R10 asking no reviewer
C15   Ana     EX1   R6, then T approved the entry
C16   Ivo     EX1   R9, approved, then turned in against R9 anyway
C17   Eva     EX1   R12, approved, then Eva deleted the entry it answers
C18   Ola     EX3   R11; EX3 then removed from the content vault
C19   Kim     EX1   a member not on the step
C20   Pia     EX1   a draft first, then a turn-in
C21   Rex     EX1   a vault note flipped to ``status: submitted`` (the vault door files the copy)
C22   Dee     EX1   T's revision R16, then an AI report on the same turn-in
C23   T       EX1   the exercise's teacher: her own turn-in against R2
====  ======  ====  ===========================================================================
"""

from __future__ import annotations

import asyncio
import html
import re
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from core.models.enums.pipeline import ExerciseStanding
from core.models.enums.user_enums import UserRole
from core.services.ingestion.user_entry_ingestion import ingest_user_entry
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import StatementRecorder, record_statements
from tests.integration._activity_link_rig import (
    signed_in_client,
    sync_vault,
    sync_vault_exercises,
    touch_forward,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision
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

    import httpx
    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzexercisepill"
TEACHERS = ("T", "T2")
LEARNERS = tuple(f"S{n}" for n in range(1, 20))
WHO = (*TEACHERS, *LEARNERS, "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {
    "T": "Ms Rivera", "T2": "Mr Okafor", "S1": "Sam", "S2": "Lee", "S3": "Ana", "S4": "Ravi",
    "S5": "Noor", "S6": "Ivo", "S7": "Mia", "S8": "Eva", "S9": "Ola", "S10": "Zed", "S11": "Uma",
    "S12": "Kai", "S13": "Bo", "S14": "Jo", "S15": "Cy", "S16": "Al", "S17": "Pia", "S18": "Rex",
    "S19": "Dee", "X": "Kim",
}  # fmt: skip
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
EX2 = f"ex.{MARK}.hedgerow"
EX3 = f"ex.{MARK}.swallows"
TITLES = {EX1: "Field notes on the kestrel", EX2: "Map the hedgerow", EX3: "Count the swallows"}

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


class _CannedLlm:
    """The AI reviewer's stand-in: one canned feedback text; nothing leaves the machine."""

    # boundary: the LLM caller's keyword arguments, forwarded and ignored
    async def generate(self, **_kwargs: Any) -> Result[str]:
        return Result.ok(f"{MARK} the notes read clearly")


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

    async def step_rows(self, who: str) -> dict[str, Row]:
        page = await self.clients[who].get(f"/learning-loop/ps/{STEP}/exercises")
        assert page.status_code == 200, page.text[:300]
        return _rows(page.text)

    async def library_rows(self, who: str) -> tuple[str, dict[str, Row]]:
        page = await self.clients[who].get("/library/exercises", headers={"HX-Request": "true"})
        assert page.status_code == 200, page.text[:300]
        return page.text, _rows(page.text)

    async def gradebook(self, who: str) -> dict[str, str]:
        """The student's GradeBook line per exercise: its status word."""
        page = (await self.clients[who].get("/gradebook")).text
        lines: dict[str, str] = {}
        for href, body in _GRADEBOOK_LINE.findall(page):
            words = re.findall(r">(Waiting|Feedback received|Revision requested)</span>", body)
            lines[html.unescape(href).split("exercise=")[1].split("&")[0]] = words[-1]
        return lines

    async def report_on(self, entry: str) -> str:
        rows = await _run(
            self.driver,
            """
            MATCH (r:Entity:EntryReport)-[:REPORT_FOR]->(:Entity {uid: $uid})
            RETURN r.uid AS uid ORDER BY r.created_at DESC LIMIT 1
            """,
            uid=self.entries[entry],
        )
        return str(rows[0]["uid"])

    async def href_for(self, target: str, exercise: str) -> str:
        kind, _, name = target.partition(":")
        if kind == "submit":
            return f"/submissions/submit?exercise_uid={exercise}"
        if kind == "entry":
            return f"/gradebook/{self.entries[name]}"
        if kind == "report":
            return f"/entry-reports/detail?uid={await self.report_on(name)}"
        return f"/revised-exercises/detail?uid={self.revisions[name]}"


class Row:
    """One exercise row: its pill's standing and words, and its action link."""

    def __init__(self, standing: str, words: str, links: list[tuple[str, str]]) -> None:
        self.standing = standing
        self.words = words
        self.links = links

    @property
    def action(self) -> tuple[str, str]:
        (link,) = [(label, href) for label, href in self.links if label != "Download"]
        return link


_ROW = re.compile(r'data-exercise-uid="([^"]+)"(.*?)(?=data-exercise-uid="|\Z)', re.DOTALL)
_PILL = re.compile(r'<span[^>]*data-exercise-standing="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)
_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)
_GRADEBOOK_LINE = re.compile(r'<a[^>]*href="(/exchange\?exercise=[^"]+)"[^>]*>(.*?)</a>', re.DOTALL)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text))).strip()


def _rows(page: str) -> dict[str, Row]:
    rows: dict[str, Row] = {}
    for uid, body in _ROW.findall(page):
        pill = _PILL.search(body)
        assert pill, f"no pill on the row of {uid}"
        links = [
            (_plain(label), html.unescape(href))
            for href, label in _ANCHOR.findall(body)
            if not href.startswith("/exercises/get")
        ]
        rows[uid] = Row(pill.group(1), _plain(pill.group(2)), links)
    return rows


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


async def _draft(
    services: Any,  # boundary: the composed app's Services container
    who: str,
    target: str,
    name: str,
    *,
    status: str = "in process",
    prior_uid: str | None = None,
) -> dict[str, Any]:  # boundary: the vault door's result payload
    """A personal-vault note naming ``target`` — the vault door, as a sync calls it."""
    result = await ingest_user_entry(
        data={
            "pipeline": "knowledge",
            "title": f"{name} draft",
            "fulfills_exercise_uid": target,
            "status": status,
            "content": f"{MARK} {name}",
        },
        file_path=Path(f"/vault/{MARKS[who]}/{name}.md"),
        user_uid=UIDS[who],
        user_entry_service=services.user_entry,
        prior_uid=prior_uid,
    )
    assert result.is_ok, result
    return dict(result.value)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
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
            vault = tmp_path_factory.mktemp("content_vault")
            await sync_vault_exercises(
                driver, vault, step_uid=STEP, exercises=TITLES, teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )  # fmt: skip
            for learner in LEARNERS:
                started = await c[learner].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text

            e: dict[str, str] = {}
            r: dict[str, str] = {}

            async def hand_in(
                who: str, target: str, name: str, *, review: bool = True, from_step: bool = False
            ) -> None:
                """The upload door, as the Submit page posts it (from the step, with the step)."""
                data = {"fulfills_exercise_uid": target}
                if review:
                    data |= {"pipeline": "teacher_review", "audience": "teachers"}
                if from_step:
                    data["about_path_step_uid"] = STEP
                sent = await c[who].post(
                    "/api/user-entries/upload",
                    files={"file": (f"{name.replace('/', '-')}.md", f"{MARK} {name}".encode(), "text/markdown")},
                    data=data,
                )  # fmt: skip
                assert sent.status_code == 201, sent.text
                e[name] = str(sent.json()["user_entry"]["uid"])

            async def ai_report(who: str, entry: str) -> None:
                """The AI door's own service, admission then generation, with a stand-in LLM."""
                report_service = services.entry_report
                with pytest.MonkeyPatch.context() as llm:
                    llm.setattr(report_service, "llm_caller", _CannedLlm())
                    admitted = await report_service.admit_report(
                        e[entry], EX1, caller_uid=UIDS[who], caller_role=UserRole.MEMBER
                    )
                    assert admitted.is_ok, admitted
                    generated = await report_service.generate_report(admitted.value)
                    assert generated.is_ok, generated

            for who, exercise, name, review in (
                ("S1", EX1, "S1/EX1", True), ("S1", EX2, "S1/EX2", True), ("S2", EX1, "S2/EX1", True),
                ("S2", EX2, "S2/EX2", True), ("S3", EX1, "S3/EX1", True), ("S4", EX1, "S4/EX1", True),
                ("S5", EX1, "S5/EX1", True), ("S6", EX1, "S6/EX1", True), ("S7", EX1, "S7/EX1", True),
                ("S8", EX1, "S8/EX1", True), ("S9", EX3, "S9/EX3", True), ("S12", EX1, "S12/EX1", True),
                ("S13", EX1, "S13/EX1", True), ("S14", EX1, "S14/EX1", True), ("S15", EX1, "S15/EX1", True),
                ("S16", EX1, "S16/EX1", False), ("S19", EX1, "S19/EX1", True),
            ):  # fmt: skip
                await hand_in(who, exercise, name, review=review, from_step=True)
            await ai_report("S13", "S13/EX1")
            await ai_report("S15", "S15/EX1")
            for rev, teacher, entry in (
                ("R1", "T", "S1/EX1"), ("R2", "T", "S2/EX1"), ("R3", "T2", "S1/EX2"), ("R4", "T2", "S2/EX2"),
                ("R6", "T", "S3/EX1"), ("R7", "T", "S4/EX1"), ("R8", "T", "S5/EX1"), ("R9", "T", "S6/EX1"),
                ("R10", "T", "S7/EX1"), ("R11", "T", "S9/EX3"), ("R12", "T", "S8/EX1"), ("R15", "T", "S15/EX1"),
                ("R16", "T", "S19/EX1"),
            ):  # fmt: skip
                r[rev] = await send_revision(driver, c[teacher], e[entry], f"{MARK} {rev}")
            await ai_report("S19", "S19/EX1")
            reported = await c["T"].post(
                f"/api/teaching/review/{e['S14/EX1']}/report",
                files={"feedback_file": ("fb.md", f"{MARK} good notes".encode(), "text/markdown")},
            )
            assert "Feedback submitted successfully." in reported.text, reported.text
            await hand_in("S1", r["R1"], "S1/R1")
            r["R5"] = await send_revision(driver, c["T"], e["S1/R1"], f"{MARK} R5")
            await hand_in("S1", r["R5"], "S1/R5")
            r["R13"] = await send_revision(driver, c["T"], e["S1/R5"], f"{MARK} R13")
            await hand_in("S2", r["R4"], "S2/R4")
            await hand_in("T", r["R2"], "T/R2", review=False)
            for entry in ("S3/EX1", "S6/EX1", "S8/EX1"):
                approved = await c["T"].post(f"/api/teaching/review/{e[entry]}/approve")
                assert "Submission approved." in approved.text, approved.text
            await hand_in("S4", EX1, "S4/EX1-again", from_step=True)
            await hand_in("S5", EX1, "S5/EX1-again", from_step=True)
            reported = await c["T"].post(
                f"/api/teaching/review/{e['S5/EX1-again']}/report",
                files={"feedback_file": ("fb.md", f"{MARK} good v2".encode(), "text/markdown")},
            )
            assert "Feedback submitted successfully." in reported.text, reported.text
            await hand_in("S6", r["R9"], "S6/R9")
            await hand_in("S7", r["R10"], "S7/R10", review=False)
            deleted = await c["S8"].post("/api/user-entries/delete", params={"uid": e["S8/EX1"]})
            assert deleted.status_code == 200, deleted.text
            # drafts: Uma's alone, Kai's newer than his turn-in, Pia's older than hers
            e["S11/draft"] = str((await _draft(services, "S11", EX1, "uma"))["uid"])
            e["S12/draft"] = str((await _draft(services, "S12", EX1, "kai"))["uid"])
            e["S17/draft"] = str((await _draft(services, "S17", EX1, "pia"))["uid"])
            await asyncio.sleep(0.05)
            await hand_in("S17", EX1, "S17/EX1", from_step=True)
            # Rex: a vault note flipped to submitted; the vault door files the copy
            note = await _draft(services, "S18", EX1, "rex")
            flipped = await _draft(
                services, "S18", EX1, "rex", status="submitted", prior_uid=str(note["uid"])
            )
            e["S18/copy"] = str(flipped["submitted_copy_uid"])
            # EX3 removed from the content vault (the one curriculum door)
            (vault / f"{EX3}.md").unlink()
            step = vault / f"{STEP}.md"
            step.write_text(
                "---\n"
                f"type: ps\nuid: {STEP}\ntitle: {STEP}\n"
                "exercise_uids:\n"
                + "".join(f"  - {uid}\n" for uid in (EX1, EX2))
                + "---\nA lesson.\n"
            )
            touch_forward(step)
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
