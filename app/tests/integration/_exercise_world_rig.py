"""The exercise world: one PathStep and its learners' work, written through the app's own doors.

Shared by the tests of the step page's exercise pill (``test_exercise_pill.py``) and of its
Submissions & Feedback section (``test_step_submissions_section.py``). A ``Cast`` names the
world from a mark, so two modules build two worlds that never meet; ``exercise_world`` writes
it and deletes every node carrying the mark when the module is done.

One PathStep whose exercises EX1 and EX3 name T and EX2 names T2, synced from a content vault.
Each case is one learner's row:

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
C08   Lee     EX1   R2 to do; T's own turn-in against R2 stands, asking no one (the control)
C09   Sam     EX2   R3 to do (T2's)
C10   Sam     EX1   the chain R1 -> R5 -> R13; R13 to do
C11   Lee     EX2   turned in against R4, awaiting review
C12   Ravi    EX1   R7, then a later version of EX1, awaiting review
C13   Noor    EX1   R8, then a later version, reported
C14   Mia     EX1   turned in against R10 asking no reviewer
C15   Ana     EX1   R6, then T approved the entry
C16   Ivo     EX1   R9, turned in against while open, the approval landing before its request
C17   Eva     EX1   R12, approved, then Eva deleted the entry it answers
C18   Ola     EX3   R11; EX3 then removed from the content vault
C19   Kim     EX1   a member not on the step
C20   Pia     EX1   a draft first, then a turn-in
C21   Rex     EX1   a vault note flipped to ``status: submitted`` (the vault door files the copy)
C22   Dee     EX1   T's revision R16, then an AI report on the same turn-in
C23   T       EX1   the exercise's teacher: her own turn-in against R2
====  ======  ====  ===========================================================================

The production writers below the door's rule write C16 and C23 (``_revision_rig``): C16's
order is the tie, an approval committing while the turn-in is in flight (its state, a revision
turned in on an approved entry, the doors also make one at a time: a turn-in asking no one, then
the approval); C23 is a turn-in the turn-in door does not make, the sender's own.
"""

from __future__ import annotations

import asyncio
import html
import re
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from adapters.inbound import teaching_api
from core.models.enums.user_enums import UserRole
from core.services.ingestion.user_entry_ingestion import ingest_user_entry
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    signed_in_client,
    sync_vault,
    sync_vault_exercises,
    touch_forward,
)
from tests.integration._revision_rig import (
    request_after_approval,
    send_revision,
    turn_in_as_its_sender,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx
    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

TEACHERS = ("T", "T2")
NAMES = {
    "T": "Ms Rivera", "T2": "Mr Okafor", "S1": "Sam", "S2": "Lee", "S3": "Ana", "S4": "Ravi",
    "S5": "Noor", "S6": "Ivo", "S7": "Mia", "S8": "Eva", "S9": "Ola", "S10": "Zed", "S11": "Uma",
    "S12": "Kai", "S13": "Bo", "S14": "Jo", "S15": "Cy", "S16": "Al", "S17": "Pia", "S18": "Rex",
    "S19": "Dee", "X": "Kim",
}  # fmt: skip


@dataclass(frozen=True)
class Cast:
    """Everyone and everything in one world, named from ``mark``.

    ``extra`` names learners beyond the base nineteen (``{"S20": "Fay"}``): they start the step
    with the others and hand nothing in until the module that names them does.
    """

    mark: str
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def learners(self) -> tuple[str, ...]:
        return (*(f"S{n}" for n in range(1, 20)), *self.extra)

    @property
    def who(self) -> tuple[str, ...]:
        return (*TEACHERS, *self.learners, "X")

    @property
    def names(self) -> dict[str, str]:
        return {**NAMES, **self.extra}

    @property
    def marks(self) -> dict[str, str]:
        return {who: f"{self.mark}{who.lower()}" for who in self.who}

    @property
    def uids(self) -> dict[str, str]:
        return {who: seed_user_uid(mark) for who, mark in self.marks.items()}

    @property
    def step(self) -> str:
        return f"ps.{self.mark}.step"

    @property
    def ex1(self) -> str:
        return f"ex.{self.mark}.kestrel"

    @property
    def ex2(self) -> str:
        return f"ex.{self.mark}.hedgerow"

    @property
    def ex3(self) -> str:
        return f"ex.{self.mark}.swallows"

    @property
    def ex4(self) -> str:
        """Another exercise T teaches, on no step until a module adds it (``World.add_ex4``)."""
        return f"ex.{self.mark}.owl-pellets"

    @property
    def titles(self) -> dict[str, str]:
        return {
            self.ex1: "Field notes on the kestrel",
            self.ex2: "Map the hedgerow",
            self.ex3: "Count the swallows",
        }


class _CannedLlm:
    """The AI reviewer's stand-in: one canned feedback text; nothing leaves the machine."""

    def __init__(self, mark: str) -> None:
        self.mark = mark

    # boundary: the LLM caller's keyword arguments, forwarded and ignored
    async def generate(self, **_kwargs: Any) -> Result[str]:
        return Result.ok(f"{self.mark} the notes read clearly")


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


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text))).strip()


def pill_rows(page: str) -> dict[str, Row]:
    """The exercise list's rows, exercise uid -> its pill and links."""
    rows: dict[str, Row] = {}
    for uid, body in _ROW.findall(page):
        pill = _PILL.search(body)
        assert pill, f"no pill on the row of {uid}"
        links = [
            (plain(label), html.unescape(href))
            for href, label in _ANCHOR.findall(body)
            if not href.startswith("/exercises/get")
        ]
        rows[uid] = Row(pill.group(1), plain(pill.group(2)), links)
    return rows


# boundary: neo4j query parameters and the rows a raw read returns
async def run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        cast: Cast,
        services: Any,  # boundary: the composed app's Services container
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        revisions: dict[str, str],
        entries: dict[str, str],
        vault: Path,
    ) -> None:
        self.cast = cast
        self.services = services
        self.driver = driver
        self.clients = clients
        self.revisions = revisions
        self.entries = entries
        self.vault = vault

    async def step_rows(self, who: str) -> dict[str, Row]:
        page = await self.clients[who].get(f"/learning-loop/ps/{self.cast.step}/exercises")
        assert page.status_code == 200, page.text[:300]
        return pill_rows(page.text)

    async def library_rows(self, who: str) -> tuple[str, dict[str, Row]]:
        page = await self.clients[who].get("/library/exercises", headers={"HX-Request": "true"})
        assert page.status_code == 200, page.text[:300]
        return page.text, pill_rows(page.text)

    async def gradebook(self, who: str) -> dict[str, str]:
        """The student's GradeBook line per exercise: its status word."""
        page = (await self.clients[who].get("/gradebook")).text
        lines: dict[str, str] = {}
        for href, body in _GRADEBOOK_LINE.findall(page):
            words = re.findall(r">(Waiting|Feedback received|Revision requested)</span>", body)
            lines[html.unescape(href).split("exercise=")[1].split("&")[0]] = words[-1]
        return lines

    async def report_on(self, entry: str) -> str:
        rows = await run(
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

    async def hand_in(
        self,
        who: str,
        target: str,
        name: str,
        *,
        review: bool = True,
        from_step: bool = False,
        title: str | None = None,
    ) -> str:
        """The upload door, as the Submit page posts it (from the step, with the step)."""
        data = {"fulfills_exercise_uid": target}
        if review:
            data |= {"pipeline": "teacher_review", "audience": "teachers"}
        if from_step:
            data["about_path_step_uid"] = self.cast.step
        if title:
            data["title"] = title
        sent = await self.clients[who].post(
            "/api/user-entries/upload",
            files={"file": (f"{name.replace('/', '-')}.md", f"{self.cast.mark} {name}".encode(), "text/markdown")},
            data=data,
        )  # fmt: skip
        assert sent.status_code == 201, sent.text
        self.entries[name] = str(sent.json()["user_entry"]["uid"])
        return self.entries[name]

    async def revision_volume(
        self, teacher: str, student: str, exercise: str, count: int, name: str
    ) -> None:
        """``student`` hands in ``exercise`` and takes ``count`` revisions from ``teacher``,
        turning in against each: the volume a cost test measures a read around."""
        newest = await self.hand_in(student, exercise, f"{student}/{name}-0")
        for i in range(1, count + 1):
            revision = await send_revision(
                self.driver, self.clients[teacher], newest, f"{self.cast.mark} {name} {i}"
            )
            newest = await self.hand_in(student, revision, f"{student}/{name}-{i}")

    async def add_ex4(self) -> None:
        """EX4 joins the step, its file naming T: the content vault, the one curriculum door."""
        ex4 = self.cast.ex4
        (self.vault / f"{ex4}.md").write_text(
            "---\n"
            f"type: exercise\nuid: {ex4}\ntitle: Dissect the owl pellets\nscope: curriculum\n"
            "instructions: Dissect the owl pellets instructions\n"
            f"teacher: {self.cast.uids['T']}\n---\n"
        )
        touch_forward(self.vault / f"{ex4}.md")
        _write_step(self.vault, self.cast.step, (self.cast.ex1, self.cast.ex2, ex4))
        await sync_vault(self.driver, self.vault)

    async def remove_ex4(self) -> None:
        """EX4 leaves the step and the content vault: the sync deletes it, its edges with it."""
        (self.vault / f"{self.cast.ex4}.md").unlink()
        _write_step(self.vault, self.cast.step, (self.cast.ex1, self.cast.ex2))
        await sync_vault(self.driver, self.vault)

    async def ai_report(self, who: str, entry: str) -> None:
        """The AI door's own service, admission then generation, with a stand-in LLM."""
        report_service = self.services.entry_report
        with pytest.MonkeyPatch.context() as llm:
            llm.setattr(report_service, "llm_caller", _CannedLlm(self.cast.mark))
            admitted = await report_service.admit_report(
                self.entries[entry], self.cast.ex1, caller_uid=self.cast.uids[who],
                caller_role=UserRole.MEMBER,
            )  # fmt: skip
            assert admitted.is_ok, admitted
            generated = await report_service.generate_report(admitted.value)
            assert generated.is_ok, generated

    async def draft(
        self,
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
                "content": f"{self.cast.mark} {name}",
            },
            file_path=Path(f"/vault/{self.cast.marks[who]}/{name}.md"),
            user_uid=self.cast.uids[who],
            user_entry_service=self.services.user_entry,
            prior_uid=prior_uid,
        )
        assert result.is_ok, result
        return dict(result.value)


def _write_step(vault: Path, step: str, exercises: tuple[str, ...]) -> None:
    """The step's file in the content vault, listing ``exercises``, for the next sync."""
    step_file = vault / f"{step}.md"
    step_file.write_text(
        "---\n"
        f"type: ps\nuid: {step}\ntitle: {step}\n"
        "exercise_uids:\n" + "".join(f"  - {uid}\n" for uid in exercises) + "---\nA lesson.\n"
    )
    touch_forward(step_file)


@asynccontextmanager
async def exercise_world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory, cast: Cast
) -> AsyncIterator[World]:
    """Write the world through the doors, yield it, and delete every node carrying the mark."""
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", tmp_path_factory.mktemp("reports"))
    uids, mark, step = cast.uids, cast.mark, cast.step
    ex1, ex2, ex3 = cast.ex1, cast.ex2, cast.ex3
    async with AsyncExitStack() as stack:
        c = {
            who: await stack.enter_async_context(signed_in_client(skuel_app, uids[who], cast.marks[who]))
            for who in cast.who
        }  # fmt: skip
        try:
            for who in cast.who:
                await run(
                    driver,
                    """
                    MATCH (u:User {uid: $uid})
                    SET u.display_name = $name, u.email = $uid + '@example.com',
                        u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                    """,
                    uid=uids[who],
                    name=cast.names[who],
                    role="teacher" if who in TEACHERS else "member",
                )
            vault = tmp_path_factory.mktemp("content_vault")
            await sync_vault_exercises(
                driver, vault, step_uid=step, exercises=cast.titles, teacher_uid=uids["T"],
                teacher_of={ex2: uids["T2"]},
            )  # fmt: skip
            for learner in cast.learners:
                started = await c[learner].post(
                    f"/explore/ps/{step}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text

            w = World(
                cast=cast, services=services, driver=driver, clients=c, revisions={}, entries={},
                vault=vault,
            )  # fmt: skip
            e, r = w.entries, w.revisions
            for who, exercise, name, review in (
                ("S1", ex1, "S1/EX1", True), ("S1", ex2, "S1/EX2", True), ("S2", ex1, "S2/EX1", True),
                ("S2", ex2, "S2/EX2", True), ("S3", ex1, "S3/EX1", True), ("S4", ex1, "S4/EX1", True),
                ("S5", ex1, "S5/EX1", True), ("S6", ex1, "S6/EX1", True), ("S7", ex1, "S7/EX1", True),
                ("S8", ex1, "S8/EX1", True), ("S9", ex3, "S9/EX3", True), ("S12", ex1, "S12/EX1", True),
                ("S13", ex1, "S13/EX1", True), ("S14", ex1, "S14/EX1", True), ("S15", ex1, "S15/EX1", True),
                ("S16", ex1, "S16/EX1", False), ("S19", ex1, "S19/EX1", True),
            ):  # fmt: skip
                await w.hand_in(who, exercise, name, review=review, from_step=True)
            await w.ai_report("S13", "S13/EX1")
            await w.ai_report("S15", "S15/EX1")
            for rev, teacher, entry in (
                ("R1", "T", "S1/EX1"), ("R2", "T", "S2/EX1"), ("R3", "T2", "S1/EX2"), ("R4", "T2", "S2/EX2"),
                ("R6", "T", "S3/EX1"), ("R7", "T", "S4/EX1"), ("R8", "T", "S5/EX1"), ("R9", "T", "S6/EX1"),
                ("R10", "T", "S7/EX1"), ("R11", "T", "S9/EX3"), ("R12", "T", "S8/EX1"), ("R15", "T", "S15/EX1"),
                ("R16", "T", "S19/EX1"),
            ):  # fmt: skip
                r[rev] = await send_revision(driver, c[teacher], e[entry], f"{mark} {rev}")
            await w.ai_report("S19", "S19/EX1")
            reported = await c["T"].post(
                f"/api/teaching/review/{e['S14/EX1']}/report",
                files={"feedback_file": ("fb.md", f"{mark} good notes".encode(), "text/markdown")},
            )
            assert "Feedback submitted successfully." in reported.text, reported.text
            await w.hand_in("S1", r["R1"], "S1/R1")
            r["R5"] = await send_revision(driver, c["T"], e["S1/R1"], f"{mark} R5")
            await w.hand_in("S1", r["R5"], "S1/R5")
            r["R13"] = await send_revision(driver, c["T"], e["S1/R5"], f"{mark} R13")
            await w.hand_in("S2", r["R4"], "S2/R4")
            e["T/R2"] = await turn_in_as_its_sender(
                services, uids["T"], r["R2"], "T-R2", body=f"{mark} T/R2"
            )
            for entry in ("S3/EX1", "S8/EX1"):
                approved = await c["T"].post(f"/api/teaching/review/{e[entry]}/approve")
                assert "Submission approved." in approved.text, approved.text
            await w.hand_in("S4", ex1, "S4/EX1-again", from_step=True)
            await w.hand_in("S5", ex1, "S5/EX1-again", from_step=True)
            reported = await c["T"].post(
                f"/api/teaching/review/{e['S5/EX1-again']}/report",
                files={"feedback_file": ("fb.md", f"{mark} good v2".encode(), "text/markdown")},
            )
            assert "Feedback submitted successfully." in reported.text, reported.text

            async def approve_s6() -> None:
                approved = await c["T"].post(f"/api/teaching/review/{e['S6/EX1']}/approve")
                assert "Submission approved." in approved.text, approved.text

            async with request_after_approval(services, approve_s6):
                await w.hand_in("S6", r["R9"], "S6/R9")
            await w.hand_in("S7", r["R10"], "S7/R10", review=False)
            deleted = await c["S8"].post("/api/user-entries/delete", params={"uid": e["S8/EX1"]})
            assert deleted.status_code == 200, deleted.text
            # drafts: Uma's alone, Kai's newer than his turn-in, Pia's older than hers
            e["S11/draft"] = str((await w.draft("S11", ex1, "uma"))["uid"])
            e["S12/draft"] = str((await w.draft("S12", ex1, "kai"))["uid"])
            e["S17/draft"] = str((await w.draft("S17", ex1, "pia"))["uid"])
            await asyncio.sleep(0.05)
            await w.hand_in("S17", ex1, "S17/EX1", from_step=True)
            # Rex: a vault note flipped to submitted; the vault door files the copy
            note = await w.draft("S18", ex1, "rex")
            flipped = await w.draft(
                "S18", ex1, "rex", status="submitted", prior_uid=str(note["uid"])
            )
            e["S18/copy"] = str(flipped["submitted_copy_uid"])
            # EX3 removed from the content vault (the one curriculum door)
            (vault / f"{ex3}.md").unlink()
            _write_step(vault, step, (ex1, ex2))
            await sync_vault(driver, vault)
            yield w
        finally:
            patch.undo()
            await run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $m OR n.entity_uid CONTAINS $m DETACH DELETE n",
                m=mark,
            )
