"""A teacher's review write sent twice at once for one entry: the second reads what the first committed
==================================================================================================

Three writers decide by an entry's status: the report (``submit_report``, from ``submitted`` or
``active``), the revision request (``request_revision``, the same) and the approval
(``approve_report``, from ``revision_requested``). Each statement reads the entry's status under
the entry's write lock (``lock_entry``, taken at the statement's first write), so of two writes
sent at once for one entry the second waits for the first to commit, reads the status the first
wrote, and is refused as a second write sent after it is: one report, one revision, one
approval, one event of each kind, mastery written once. Two teachers an entry asks (the
exercise's teacher, and a group's owner) are held to it too: what serializes them is the
entry's lock, not the teacher's.

"At once" is made, not hoped for. The first write's statement runs in a write transaction held
open (``_Held``); the second is started, and the test waits until the server shows the second's
statement waiting on a lock (``SHOW TRANSACTIONS``: ``Blocked``); then the first commits. A pair
whose second never waits fails the test: it was not at once.

Each pair has its control: the same two writes sent one after the other, measured on a fresh
turn-in in the same test. The pair at once must leave what its control leaves, and the second
must be refused in the control's words. The control holds with the lock and without it.

The two AI reports at once are the writer with no status to decide: both write, as they do one
after the other. An entry deleted while a review write waits on it takes nothing from that
write: no report, no revision, no approval, no event, no mastery.

Each statement's plan is pinned too, before the pairs run, on a learner who has handed nothing
in, and again after forty of her own cycles (a revision and a turn-in against it: the work the
supersession guard reads). No operator before the one that takes the lock reads the entry's
status, whatever the planner caches: on the world as it stands before the pairs add their work,
the planner reads a once-matched entry's status into a cache above the lock. And what runs
while the lock is held, before the statement writes the entry's first edge, reads no more for
the student's own work. The reads stay before the lock because the student's share, unshare
and delete of the entry take its locks in the other order, and the longer the review writer
holds the entry first, the more often the two deadlock.
"""

from __future__ import annotations

import asyncio
import html
import re
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

import pytest
import pytest_asyncio
from neo4j import WRITE_ACCESS

from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.models.enums.learning_enums import MasteryImpact
from core.models.enums.user_enums import UserRole
from core.models.type_hints import UserUID
from core.ports.base_protocols import QueryExecutor
from core.utils.result_simplified import Result
from tests.integration._activity_link_rig import sync_vault, touch_forward
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine
    from contextlib import AbstractAsyncContextManager

    from neo4j import AsyncResult, AsyncSession, ResultSummary

    from adapters.inbound.fasthtml_types import FastHTMLApp
    from core.events.base import BaseEvent

pytestmark = [NEEDS_THE_APP]

#: A statement's parameters and rows, as `QueryExecutor.execute_query` takes and answers them.
type _Params = dict[str, Any]  # boundary: Cypher parameters, any value the driver takes
type _Rows = list[dict[str, Any]]  # boundary: Cypher rows, any value the driver answers

MARK = "zzreviewonce"
CAST = Cast(MARK, extra={"S20": "Fay"})
#: Zed: on the step, nothing handed in before this module hands his turn-ins in
STUDENT = "S10"
#: Fay: on the step, nothing handed in before the plan pins hand hers in
PLANNED = "S20"

#: The report from T2, asked through a group T2 owns: the second teacher an entry can ask.
_TWO = "group teacher's report"
#: Each writer's statement, by a phrase only its text holds.
STATEMENT = {
    "report": "report_title",
    "group teacher's report": "report_title",
    "revision": "revised_exercise_uid",
    "approval": "linked_ku_uids",
    "ai report": "report_title",
}
#: The events a review write publishes (a handler's own events are not counted).
COUNTED_EVENTS = (
    "ReportSubmitted",
    "UserEntryRevisionRequested",
    "RevisedExerciseCreated",
    "UserEntryApproved",
    "KnowledgeMastered",
    "EntryReportGenerated",
)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        yield w


class _Canned:
    """The AI report's LLM, answering at once."""

    async def generate(self, **_kwargs: object) -> Result[str]:
        return Result.ok(f"{MARK} canned feedback")


def _answer[T](result: Result[T], entry: str) -> str:
    """A service call's answer in words: ``ok``, or the error's category and message."""
    if result.is_ok:
        return "ok"
    error = result.expect_error()
    return f"{error.category.value}: {error.message.replace(entry, '<entry>')}"


def _queries(backend: object) -> QueryExecutor:
    """The backend a writer's statement goes through: the pairs hold its ``execute_query``."""
    assert isinstance(backend, QueryExecutor), backend
    return backend


def _sends(
    w: World,
) -> dict[str, tuple[QueryExecutor, Callable[[str], Coroutine[None, None, str]]]]:
    """writer -> (the backend its statement goes through, the service call a door makes,
    answered in words). T is EX1's teacher; T2 is asked by the turn-in's request to a group
    T2 owns."""
    review, reports = w.services.teacher_review, w.services.entry_report
    teacher = CAST.uids["T"]

    async def report(entry: str) -> str:
        return _answer(await review.submit_report(entry, teacher, f"{MARK} report"), entry)

    async def group_teachers_report(entry: str) -> str:
        sent = await review.submit_report(entry, CAST.uids["T2"], f"{MARK} group report")
        return _answer(sent, entry)

    async def revision(entry: str) -> str:
        sent = await review.request_revision(entry, teacher, f"{MARK} revision", [], None)
        return _answer(sent, entry)

    async def approval(entry: str) -> str:
        return _answer(await review.approve_report(entry, teacher), entry)

    async def ai_report(entry: str) -> str:
        admitted = await reports.admit_report(
            entry, CAST.ex1, caller_uid=CAST.uids[STUDENT], caller_role=UserRole.MEMBER
        )
        if admitted.is_error:
            return _answer(admitted, entry)
        return _answer(await reports.generate_report(admitted.value), entry)

    return {
        "report": (_queries(review.report_backend), report),
        "group teacher's report": (_queries(review.report_backend), group_teachers_report),
        "revision": (_queries(review.report_backend), revision),
        "approval": (_queries(review.user_entry_backend), approval),
        "ai report": (_queries(reports.backend), ai_report),
    }


class _Held:
    """The first statement holding ``phrase`` runs in a write transaction kept open until
    ``release`` is set; every other statement passes through."""

    def __init__(self, w: World, backend: QueryExecutor, phrase: str) -> None:
        self.w, self.backend, self.phrase = w, backend, phrase
        self.ran = asyncio.Event()
        self.release = asyncio.Event()
        self.taken = False

    @asynccontextmanager
    async def patched(self) -> AsyncIterator[None]:
        original = self.backend.execute_query

        async def execute_query(query: str, params: _Params | None = None) -> Result[_Rows]:
            if self.phrase not in query or self.taken:
                return await original(query, params)
            self.taken = True
            async with self.w.driver.session(default_access_mode=WRITE_ACCESS) as session:
                tx = await session.begin_transaction()
                try:
                    rows = await (await tx.run(query, params or {})).data()
                finally:
                    self.ran.set()
                await self.release.wait()
                await tx.commit()
            return Result.ok(rows)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(self.backend, "execute_query", execute_query)
            yield


class _HeldDelete:
    """The entry backend's delete statement runs in a write transaction kept open until
    ``release`` is set (the delete runs through ``self.driver.session()``, not
    ``execute_query``)."""

    def __init__(self, backend: object) -> None:
        assert isinstance(backend, UniversalNeo4jBackend), backend
        self.backend = backend
        self.ran = asyncio.Event()
        self.release = asyncio.Event()

    @asynccontextmanager
    async def patched(self) -> AsyncIterator[None]:
        real, held = self.backend.driver, self

        class _Summary:
            """The held delete's result: the delete reads only its summary."""

            def __init__(self, summary: ResultSummary) -> None:
                self.summary = summary

            async def consume(self) -> ResultSummary:
                return self.summary

        class _Session:
            def __init__(self, inner: AsyncSession) -> None:
                self.inner = inner

            async def run(
                self,
                query: str,
                params: _Params | None = None,
                **kw: Any,  # boundary: forwarded to the driver's `run` as it takes them
            ) -> AsyncResult | _Summary:
                if "DETACH DELETE n" not in query or held.ran.is_set():
                    return await self.inner.run(query, params, **kw)
                tx = await self.inner.begin_transaction()
                try:
                    summary = await (await tx.run(query, params or {})).consume()
                finally:
                    held.ran.set()
                await held.release.wait()
                await tx.commit()
                return _Summary(summary)

            def __getattr__(self, name: str) -> object:
                return getattr(self.inner, name)

        class _Driver:
            def session(
                self,
                **kwargs: Any,  # boundary: forwarded to the driver's `session` as it takes them
            ) -> AbstractAsyncContextManager[_Session]:
                @asynccontextmanager
                async def opened() -> AsyncIterator[_Session]:
                    async with real.session(**kwargs) as inner:
                        yield _Session(inner)

                return opened()

            def __getattr__(self, name: str) -> object:
                return getattr(real, name)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(self.backend, "driver", _Driver())
            yield


async def _waits(w: World, phrase: str, second: asyncio.Task[str]) -> bool:
    """Whether the server shows a statement holding ``phrase`` waiting on a lock before
    ``second`` finishes (polled for up to ten seconds)."""
    for _ in range(200):
        if second.done():
            return False
        rows = await run(
            w.driver,
            "SHOW TRANSACTIONS YIELD currentQuery, status "
            "WHERE currentQuery CONTAINS $phrase RETURN status",
            phrase=phrase,
        )
        if any(str(row["status"]).startswith("Blocked") for row in rows):
            return True
        await asyncio.sleep(0.05)
    return False


class _Calls:
    """The events the bus publishes and the mastery calls, while ``recording``."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.events: Counter[str] = Counter()
        self.mastery = 0

    @asynccontextmanager
    async def recording(self) -> AsyncIterator[None]:
        bus = self.w.services.teacher_review.event_bus
        mastery = self.w.services.teacher_review.report_mastery_service
        publish, propagate = bus.publish_async, mastery.propagate_mastery

        async def publish_async(event: BaseEvent) -> None:
            if type(event).__name__ in COUNTED_EVENTS:
                self.events[type(event).__name__] += 1
            await publish(event)

        async def propagate_mastery(
            submission_uid: str,
            user_uid: UserUID,
            linked_ku_uids: list[str],
            mastery_impact: MasteryImpact,
            method: str,
        ) -> Result[int]:
            self.mastery += 1
            return await propagate(
                submission_uid=submission_uid,
                user_uid=user_uid,
                linked_ku_uids=linked_ku_uids,
                mastery_impact=mastery_impact,
                method=method,
            )

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(bus, "publish_async", publish_async)
            patch.setattr(mastery, "propagate_mastery", propagate_mastery)
            patch.setattr(self.w.services.entry_report, "llm_caller", _Canned())
            yield


_turn_ins = iter(range(1, 1000))
_groups: dict[str, str] = {}


async def _t2_group(w: World) -> str:
    """A group T2 owns with the student in it (made once)."""
    if "T2" not in _groups:
        created = await w.clients["T2"].post("/api/groups/create", json={"name": f"{MARK} T2"})
        assert created.status_code == 201, created.text
        _groups["T2"] = str(created.json()["uid"])
        added = await w.clients["T2"].post(
            f"/api/groups/{_groups['T2']}/members/add", json={"user_uid": CAST.uids[STUDENT]}
        )
        assert added.status_code == 200, added.text
    return _groups["T2"]


@dataclass(frozen=True)
class _TurnIn:
    entry: str
    #: the fresh Ku the turn-in applies: an approval masters it
    ku: str
    #: the student's highest revision number on EX1 before the writes under test
    base: int


async def _turn_in(
    w: World, revision_requested: bool, two_teachers: bool = False, student: str = STUDENT
) -> _TurnIn:
    """A fresh turn-in of EX1 by ``student`` applying a fresh Ku; with ``revision_requested``, T
    has sent a revision on it; with ``two_teachers``, it asks T2's group as well as T."""
    n = next(_turn_ins)
    ku = f"ku.{MARK}.applied-{n}"
    (w.vault / f"{ku}.md").write_text(
        f"---\ntype: ku\nuid: {ku}\ntitle: {MARK} applied {n}\n---\nA Ku.\n"
    )
    touch_forward(w.vault / f"{ku}.md")
    await sync_vault(w.driver, w.vault)
    if two_teachers:
        sent = await w.clients[student].post(
            "/api/user-entries/upload",
            files={"file": (f"once-{n}.md", f"{MARK} once {n}".encode(), "text/markdown")},
            data={
                "fulfills_exercise_uid": CAST.ex1,
                "pipeline": "teacher_review",
                "audience": ["teachers", f"teacher:{await _t2_group(w)}"],
            },
        )
        assert sent.status_code == 201, sent.text
        entry = str(sent.json()["user_entry"]["uid"])
    else:
        entry = await w.hand_in(student, CAST.ex1, f"{student}/once-{n}")
    linked = await w.services.user_entry.link_applied_knowledge(entry, CAST.uids[student], [ku])
    assert linked.is_ok, linked
    if revision_requested:
        await send_revision(w.driver, w.clients["T"], entry, f"{MARK} setup {n}")
    rows = await run(
        w.driver,
        """
        MATCH (x:RevisedExercise {student_uid: $student})-[:REVISES_EXERCISE]->(:Entity {uid: $ex})
        RETURN coalesce(max(x.revision_number), 0) AS base
        """,
        student=CAST.uids[student],
        ex=CAST.ex1,
    )
    return _TurnIn(entry, ku, int(rows[0]["base"]))


class _Holds(TypedDict, total=False):
    """What the graph holds for a turn-in; a deleted one holds no sentinel and no mastery."""

    status: str
    sentinels: list[str]
    reports: list[str]
    revisions: list[int]
    mastered: int


class _Outcome(TypedDict):
    """Two review writes: their answers in words, what the graph then holds for the turn-in,
    the events published and the mastery calls made."""

    answers: list[str]
    holds: _Holds
    events: Counter[str]
    mastery: int


async def _holds(w: World, turn_in: _TurnIn) -> _Holds:
    """What the graph holds for the turn-in: its status, its reports' outcomes, the revisions
    the writes under test sent on it (numbered from the student's highest before them), the
    student's mastery of its Ku, and any property of the entry whose name starts with an
    underscore."""
    rows = await run(
        w.driver,
        """
        MATCH (s:Entity {uid: $entry})
        RETURN s.status AS status,
               [k IN keys(s) WHERE k STARTS WITH '_'] AS sentinels,
               [(r:EntryReport)-[:REPORT_FOR]->(s) | r.assessment_outcome] AS reports,
               COLLECT {
                   MATCH (x:RevisedExercise {submission_uid: s.uid})
                   WHERE x.revision_number > $base
                   RETURN x.revision_number - $base
               } AS revisions,
               COUNT { (:User {uid: $student})-[:MASTERED]->(:Entity {uid: $ku}) } AS mastered
        """,
        entry=turn_in.entry,
        base=turn_in.base,
        student=CAST.uids[STUDENT],
        ku=turn_in.ku,
    )
    if not rows:
        return {"status": "<deleted>", "reports": [], "revisions": []}
    row = rows[0]
    return {
        "status": str(row["status"]),
        "sentinels": [str(key) for key in row["sentinels"]],
        "reports": sorted(str(outcome) for outcome in row["reports"] or []),
        "revisions": sorted(int(number) for number in row["revisions"] or []),
        "mastered": int(row["mastered"]),
    }


async def _one_after_the_other(
    w: World, first: str, second: str, revision_requested: bool
) -> _Outcome:
    sends = _sends(w)
    turn_in = await _turn_in(w, revision_requested, _TWO in (first, second))
    entry = turn_in.entry
    calls = _Calls(w)
    async with calls.recording():
        answers = [await sends[first][1](entry), await sends[second][1](entry)]
    return {
        "answers": answers,
        "holds": await _holds(w, turn_in),
        "events": calls.events,
        "mastery": calls.mastery,
    }


async def _at_once(w: World, first: str, second: str, revision_requested: bool) -> _Outcome:
    sends = _sends(w)
    turn_in = await _turn_in(w, revision_requested, _TWO in (first, second))
    entry = turn_in.entry
    calls = _Calls(w)
    held = _Held(w, sends[first][0], STATEMENT[first])
    async with calls.recording(), held.patched():
        one = asyncio.create_task(sends[first][1](entry))
        await asyncio.wait_for(held.ran.wait(), 30)
        two = asyncio.create_task(sends[second][1](entry))
        waited = await _waits(w, STATEMENT[second], two)
        held.release.set()
        answers = [await one, await two]
    assert waited, (
        f"the second {second} did not wait on the first {first}: the pair was not at once"
    )
    return {
        "answers": answers,
        "holds": await _holds(w, turn_in),
        "events": calls.events,
        "mastery": calls.mastery,
    }


# The plan pins run first: the planner chooses a plan from the graph's statistics, and the
# once-matched status read into a cache above the lock is chosen on the world before this
# module's pairs have added their work to it.

#: writer -> the entry's name in its statement
_ENTRY = {"report": "submission", "revision": "submission", "approval": "ku"}
#: the student's own cycles the volume adds: a revision from T, and a turn-in against it
_OWN_CYCLES = 40
_SIZES = ("world", "volume")


@dataclass(frozen=True)
class _LockPlan:
    """One writer's statement, profiled on its own entry: the rows it answered, whether an
    operator takes the entry's lock, the operators that run before that one and read the entry's
    status, the db hits run while the lock is held before the statement writes the entry's first
    edge (to the plan's end if it writes none), and the statement's db hits in all."""

    rows: int
    locked: bool
    status_read_first: tuple[str, ...]
    held: int
    whole: int


def _in_order(plan: Any) -> list[tuple[str, str, int]]:  # boundary: the driver's plan tree
    """The plan's operators in the order they run: each child before its parent, the left
    before the right."""
    ran = [op for child in plan.get("children", []) for op in _in_order(child)]
    kind = str(plan["operatorType"]).split("@")[0]
    details = re.sub(r"\s+", " ", str(plan.get("args", {}).get("Details", "")))
    return [*ran, (kind, details, int(plan.get("dbHits", 0)))]


async def _statement(w: World, writer: str, entry: str) -> tuple[str, _Params]:
    """The writer's statement and parameters as its door's service call sends them; the
    backend answers no row, so nothing is written."""
    backend, call = _sends(w)[writer]
    sent: list[tuple[str, _Params]] = []
    original = backend.execute_query

    async def execute_query(query: str, params: _Params | None = None) -> Result[_Rows]:
        if STATEMENT[writer] in query:
            sent.append((query, dict(params or {})))
            return Result.ok([])
        return await original(query, params)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "execute_query", execute_query)
        await call(entry)
    assert len(sent) == 1, (writer, len(sent))
    return sent[0]


async def _lock_plan(w: World, writer: str) -> _LockPlan:
    entry = (await _turn_in(w, writer == "approval", student=PLANNED)).entry
    statement, parameters = await _statement(w, writer, entry)
    async with w.driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    async with w.driver.session(default_access_mode=WRITE_ACCESS) as session:
        transaction = await session.begin_transaction()
        try:
            result = await transaction.run("CYPHER replan=force PROFILE " + statement, parameters)
            rows = await result.data()
            plan = (await result.consume()).profile
        finally:
            await transaction.rollback()
    ran = _in_order(plan)
    alias = _ENTRY[writer]
    lock = next(
        (
            i
            for i, (_, details, _) in enumerate(ran)
            if f"{alias}._sg_lock = $lock_token" in details
        ),
        None,
    )
    # Without a lock, every read of the status runs before one: the pins read it per writer.
    first = len(ran) if lock is None else lock
    edge = next(
        (
            i
            for i, (kind, details, _) in enumerate(ran)
            if i > first
            and kind.startswith(("Create", "Merge", "LockingMerge"))
            and (f"]->({alias})" in details or f"({alias})-[" in details)
        ),
        len(ran),
    )
    return _LockPlan(
        rows=len(rows),
        locked=lock is not None,
        status_read_first=tuple(
            f"{kind}[{details}]"
            for kind, details, _ in ran[:first]
            if f"{alias}.status" in details or "locked.status" in details
        ),
        held=sum(hits for _, _, hits in ran[first + 1 : edge]),
        whole=sum(hits for _, _, hits in ran),
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def lock_plans(world: World) -> dict[tuple[str, str], _LockPlan]:
    """Each writer's plan on a learner with no work before it, then after her own cycles."""
    plans = {(writer, "world"): await _lock_plan(world, writer) for writer in _ENTRY}
    await world.revision_volume("T", PLANNED, CAST.ex1, _OWN_CYCLES, "lockplan")
    plans |= {(writer, "volume"): await _lock_plan(world, writer) for writer in _ENTRY}
    return plans


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("writer", list(_ENTRY))
def test_no_operator_reads_the_entrys_status_before_the_one_that_takes_its_lock(
    lock_plans: dict[tuple[str, str], _LockPlan], writer: str, size: str
) -> None:
    """The status is read once, from the entry matched again after the lock: no plan reads it
    first, by a filter, a cached property or a seek."""
    plan = lock_plans[(writer, size)]
    assert plan.rows == 1, (writer, size, "the statement refused its own entry", plan)
    assert plan.locked, (writer, size, "no operator takes the entry's lock", plan)
    assert plan.status_read_first == (), (writer, size, plan)


@pytest.mark.parametrize("writer", list(_ENTRY))
def test_the_lock_is_held_no_longer_for_the_students_own_work(
    lock_plans: dict[tuple[str, str], _LockPlan], writer: str
) -> None:
    """The statement reads more for the student's own work (the supersession guard), but none
    of it while it holds the entry's lock: what runs under the lock before the entry's first
    edge grows by less than one db hit per cycle the volume added."""
    world_size, volume = lock_plans[(writer, "world")], lock_plans[(writer, "volume")]
    assert world_size.locked and volume.locked, (writer, "no operator takes the entry's lock")
    assert volume.whole - world_size.whole >= _OWN_CYCLES, (world_size, volume)
    assert volume.held - world_size.held < _OWN_CYCLES, (world_size, volume)


#: (first, second, the turn-in's status before them): every pair of review writers that can
#: both be sent for one turn-in, and the AI report with itself.
PAIRS = [
    pytest.param("report", "report", False, id="report twice"),
    pytest.param("revision", "revision", False, id="revision request twice"),
    pytest.param("approval", "approval", True, id="approval twice"),
    pytest.param("report", "revision", False, id="report then revision request"),
    pytest.param("revision", "report", False, id="revision request then report"),
    pytest.param("report", _TWO, False, id="a report from each of two teachers"),
    pytest.param("ai report", "ai report", False, id="AI report twice"),
]


@pytest.mark.parametrize(("first", "second", "revision_requested"), PAIRS)
async def test_two_writes_at_once_leave_what_one_after_the_other_leaves(
    world: World, first: str, second: str, revision_requested: bool
) -> None:
    control = await _one_after_the_other(world, first, second, revision_requested)
    once = await _at_once(world, first, second, revision_requested)
    # one comparison, so a pair that differs shows every difference at once: the answers, what
    # the graph holds, the events published and the mastery calls
    assert once == control


@pytest.mark.parametrize(("first", "second", "revision_requested"), PAIRS)
async def test_the_control_one_after_the_other(
    world: World, first: str, second: str, revision_requested: bool
) -> None:
    """The control the pair at once is held to: what two writes one after the other leave,
    with the lock and without it."""
    control = await _one_after_the_other(world, first, second, revision_requested)
    first_ok, second_answer = control["answers"]
    assert first_ok == "ok"
    events, holds = control["events"], control["holds"]
    assert holds["sentinels"] == []
    if first == second == "ai report":
        assert second_answer == "ok"
        assert holds["reports"] == ["ai_evaluated", "ai_evaluated"]
        assert events["EntryReportGenerated"] == 2
        return
    assert second_answer.startswith("validation: Cannot "), second_answer
    if first == "report":
        assert holds == {**holds, "status": "completed", "reports": ["approved"], "revisions": []}
        assert events == Counter({"ReportSubmitted": 1})
    elif first == "revision":
        assert holds == {
            **holds,
            "status": "revision_requested",
            "reports": ["needs_revision"],
            "revisions": [1],
        }
        assert events == Counter({"UserEntryRevisionRequested": 1, "RevisedExerciseCreated": 1})
    else:
        assert holds == {**holds, "status": "completed", "mastered": 1}
        assert events == Counter({"UserEntryApproved": 1, "KnowledgeMastered": 1})
        assert control["mastery"] == 1


async def test_an_approval_sent_twice_at_once_is_published_once_and_masters_once(
    world: World,
) -> None:
    """The callers' half of the approval pair, named on its own: of two approvals at once, one
    publishes ``UserEntryApproved`` and calls ``propagate_mastery``, the other is refused."""
    once = await _at_once(world, "approval", "approval", True)
    assert once["answers"][0] == "ok"
    assert once["answers"][1].startswith("validation: Cannot approve"), once["answers"]
    assert once["events"]["UserEntryApproved"] == 1
    assert once["mastery"] == 1


#: door -> (the form it posts, the words a success answers)
DOORS = {
    "report": ({"files": {"feedback_file": ("fb.md", f"{MARK} feedback".encode(), "text/markdown")}}, "Feedback submitted successfully."),
    "revision": ({"data": {"instructions": f"{MARK} door revision", "fp_count": "0"}}, "Revision requested."),
    "approve": ({}, "Submission approved."),
}  # fmt: skip
DOOR_STATEMENT = {"report": "report", "revision": "revision", "approve": "approval"}


def _words(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


@pytest.mark.parametrize("door", list(DOORS))
async def test_the_door_sent_twice_at_once_answers_what_one_after_the_other_answers(
    world: World, door: str
) -> None:
    w, teacher = world, world.clients["T"]
    form, success = DOORS[door]
    writer = DOOR_STATEMENT[door]

    async def post(entry: str) -> str:
        sent = await teacher.post(f"/api/teaching/review/{entry}/{door}", **form)
        assert sent.status_code == 200, sent.text
        return _words(sent.text).replace(entry, "<entry>")

    entry = (await _turn_in(w, door == "approve")).entry
    then = [await post(entry), await post(entry)]
    assert success in then[0]
    assert success not in then[1]

    entry = (await _turn_in(w, door == "approve")).entry
    held = _Held(w, _sends(w)[writer][0], STATEMENT[writer])
    async with held.patched():
        one = asyncio.create_task(post(entry))
        await asyncio.wait_for(held.ran.wait(), 30)
        two = asyncio.create_task(post(entry))
        waited = await _waits(w, STATEMENT[writer], two)
        held.release.set()
        now = [await one, await two]
    assert waited, "the second request did not wait on the first: the pair was not at once"
    assert now == then


@pytest.mark.parametrize("writer", ["report", "revision", "approval"])
async def test_a_write_waiting_on_an_entry_its_student_deletes_takes_nothing(
    world: World, writer: str
) -> None:
    """The student deletes the turn-in while the review write waits on it: the write leaves
    no report, no revision and no approval, publishes nothing and masters nothing."""
    w = world
    turn_in = await _turn_in(w, writer == "approval")
    entry = turn_in.entry
    entry_backend = w.services.user_entry.backend
    reports_before, revisions_before = await _student_reports(w), await _revisions_on(w, entry)
    calls, held = _Calls(w), _HeldDelete(entry_backend)
    async with calls.recording(), held.patched():
        deleting = asyncio.create_task(
            w.services.user_entry.delete_entry(entry, CAST.uids[STUDENT])
        )
        await asyncio.wait_for(held.ran.wait(), 30)
        writing = asyncio.create_task(_sends(w)[writer][1](entry))
        waited = await _waits(w, STATEMENT[writer], writing)
        held.release.set()
        deleted = await deleting
        await writing
    assert waited, f"the {writer} did not wait on the delete: the pair was not at once"
    assert deleted.is_ok, deleted
    assert await _holds(w, turn_in) == {"status": "<deleted>", "reports": [], "revisions": []}
    assert await _student_reports(w) == reports_before
    assert await _revisions_on(w, entry) == revisions_before
    assert calls.events == Counter()
    assert calls.mastery == 0


async def _revisions_on(w: World, entry: str) -> list[str]:
    rows = await run(
        w.driver, "MATCH (x:RevisedExercise {submission_uid: $e}) RETURN x.uid AS uid", e=entry
    )
    return sorted(str(row["uid"]) for row in rows)


async def _student_reports(w: World) -> int:
    rows = await run(
        w.driver,
        "RETURN COUNT { (:User {uid: $uid})-[:OWNS]->(:EntryReport) } AS n",
        uid=CAST.uids[STUDENT],
    )
    return int(rows[0]["n"])
