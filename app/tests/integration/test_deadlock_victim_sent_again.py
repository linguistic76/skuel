"""A student's act the server ended with a deadlock is sent again, and lands as it would after the review
==========================================================================================================

A teacher's review write and the student's own act on the same work can each hold a lock the
other waits for; the server then ends one of them with ``DeadlockDetected`` — the side holding
fewer locks, which is the student's act. The act's statement is auto-commit, so the kill leaves
nothing of it; ``TimedSession.run`` sends it again (``adapters/persistence/neo4j/timed_driver.py``)
and it lands once the review write has committed.

Four acts, each with the review write it deadlocks against:

=========  ===============  ====================================================================
act        review write     the cycle
=========  ===============  ====================================================================
share      revision         the share holds the entry, waits on the teacher's edge group; the
                            revision holds the teacher's edge group, waits on the entry
unshare    revision         the unshare holds the teacher's edge group (shared), waits on the
                            entry's; the revision holds the entry's, waits on the teacher's
delete     report           the delete holds the entry's edge group, waits on the entry; the
                            report holds the entry, waits on its edge group
turn-in    revision         the turn-in holds the exercise's edge group (shared), waits on the
                            student's; the revision holds the student's, waits on the exercise's
=========  ===============  ====================================================================

The kill is made, not hoped for. A write transaction (the holder) takes seven locks no act
needs, then the lock the act waits on; the act is sent and the test waits until the server shows
its statement waiting on a lock (``SHOW TRANSACTIONS``: ``Blocked``); then the review write's
statement runs in the holder and asks for a lock the act holds. The server ends the act (the
holder holds more locks), the review write runs to its end, the holder commits, and the act,
sent again, lands. The test reads the retry's log line: a case with no retry was not a kill.

Each case has its control: the same review write and act one after the other, by a student
with the same history. The act must answer what it answers there, the graph must hold what it
holds there (the act's writes once, the review write's beside them), and the events published
must be the control's.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

import pytest
import pytest_asyncio
from neo4j import WRITE_ACCESS
from structlog.testing import capture_logs
from structlog.typing import EventDict

from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from core.ports.base_protocols import QueryExecutor
from core.utils.result_simplified import Result
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx
    from neo4j import AsyncSession, AsyncTransaction

    from adapters.inbound.fasthtml_types import FastHTMLApp
    from core.events.base import BaseEvent

pytestmark = [NEEDS_THE_APP]

#: A statement's parameters and rows, as `QueryExecutor.execute_query` takes and answers them.
type _Params = dict[str, Any]  # boundary: Cypher parameters, any value the driver takes
type _Rows = list[dict[str, Any]]  # boundary: Cypher rows, any value the driver answers

MARK = "zzdeadlockagain"
#: Each case's two students: the kill's, and the control's. Neither hands anything in before
#: this module does.
STUDENTS = {
    "share": ("S20", "S21"),
    "unshare": ("S22", "S23"),
    "delete": ("S24", "S25"),
    "turn-in": ("S26", "S27"),
}
CAST = Cast(
    MARK,
    extra={
        "S20": "Fay", "S21": "Gus", "S22": "Hal", "S23": "Ida",
        "S24": "Jan", "S25": "Kit", "S26": "Lou", "S27": "Max",
    },
)  # fmt: skip
#: The learners whose user nodes the holder locks: seven locks no act takes.
BYSTANDERS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
#: The events either side publishes.
COUNTED_EVENTS = (
    "ReportSubmitted",
    "UserEntryRevisionRequested",
    "RevisedExerciseCreated",
    "EntryShared",
    "UserEntryCreated",
)


class _Holds(TypedDict):
    """What the graph holds around a case (``_holds``)."""

    stands: bool
    shares: int
    reports: list[str]
    revisions: int
    turn_ins: int
    asks: list[int]
    sentinels: list[str]


class _SentAgain(TypedDict):
    """One retry log line, as ``TimedSession.run`` writes it."""

    statement: str
    attempts: int
    outcome: str
    seconds: float


class _Run(TypedDict):
    """One case run: the review write's answer and the act's, what the graph holds after, the
    events published, and each statement sent again."""

    answers: list[str]
    holds: _Holds
    events: Counter[str]
    sent_again: list[_SentAgain]


_GENERATED_UID = re.compile(r"\b[a-z]+_[0-9a-f]{16}\b")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?")


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        created = await w.clients["T"].post("/api/groups/create", json={"name": f"{MARK} T"})
        assert created.status_code == 201, created.text
        group = str(created.json()["uid"])
        for student in (s for pair in STUDENTS.values() for s in pair):
            added = await w.clients["T"].post(
                f"/api/groups/{group}/members/add", json={"user_uid": CAST.uids[student]}
            )
            assert added.status_code == 200, added.text
        yield w


@dataclass(frozen=True)
class _Case:
    """One act and the review write it deadlocks against."""

    act: str
    writer: str
    #: a phrase only the act's statement holds
    phrase: str
    #: the holder's statement taking the lock the act waits on
    wait_on: str


CASES = {
    "share": _Case(
        "share",
        "revision",
        "MERGE (recipient)-[r:SHARES_WITH]",
        "MATCH (t:User {uid: $teacher}) MERGE (t)-[r:HELD_BY_TEST]->(t) DELETE r",
    ),
    "unshare": _Case(
        "unshare",
        "revision",
        "recipient:User {title: $username}",
        "MATCH (e:Entity {uid: $entry}) MERGE (e)-[r:HELD_BY_TEST]->(e) DELETE r",
    ),
    "delete": _Case(
        "delete",
        "report",
        "DETACH DELETE n",
        "MATCH (e:Entity {uid: $entry}) SET e.`_held` = true REMOVE e.`_held`",
    ),
    "turn-in": _Case(
        "turn-in",
        "revision",
        "_turn_in_lock",
        "MATCH (s:User {uid: $student}) CREATE (s)-[r:HELD_BY_TEST]->(s) DELETE r",
    ),
}
#: Each review write's statement, by a phrase only its text holds.
WRITER_STATEMENT = {"report": "report_title", "revision": "revised_exercise_uid"}


def _answer[T](result: Result[T]) -> str:
    """A service call's answer in words: ``ok``, or the error's category and message."""
    if result.is_ok:
        return "ok"
    error = result.expect_error()
    return f"{error.category.value}: {error.message}"


def _said(response: httpx.Response, *known: tuple[str, str]) -> str:
    """A door's answer: its status and body, each ``(value, name)`` in ``known`` named, and
    every generated uid and instant written as a placeholder."""
    text = response.text
    for value, name in known:
        text = text.replace(value, name)
    return f"{response.status_code} {_INSTANT.sub('<instant>', _GENERATED_UID.sub('<uid>', text))}"


async def _teacher_name(w: World) -> str:
    rows = await run(w.driver, "MATCH (u:User {uid: $u}) RETURN u.title AS t", u=CAST.uids["T"])
    return str(rows[0]["t"])


def _acts(
    w: World, student: str, teacher: str
) -> dict[str, Callable[[str], Coroutine[None, None, str]]]:
    """act -> the student's door call on an entry, answered in words."""
    client = w.clients[student]
    known = ((CAST.uids[student], "<student>"), (CAST.names[student], "<name>"))

    async def share(entry: str) -> str:
        sent = await client.post(
            f"/api/user-entries/{entry}/share", data={"audience": f"user:{teacher}"}
        )
        return _said(sent, (entry, "<entry>"), *known)

    async def unshare(entry: str) -> str:
        sent = await client.post(
            f"/api/user-entries/{entry}/unshare", data={"audience": f"user:{teacher}"}
        )
        return _said(sent, (entry, "<entry>"), *known)

    async def delete(entry: str) -> str:
        sent = await client.post("/api/user-entries/delete", params={"uid": entry})
        return _said(sent, (entry, "<entry>"), *known)

    async def turn_in(entry: str) -> str:
        sent = await client.post(
            "/api/user-entries/upload",
            files={"file": ("again.md", f"{MARK} again".encode(), "text/markdown")},
            data={
                "fulfills_exercise_uid": CAST.ex1,
                "pipeline": "teacher_review",
                "audience": "teachers",
            },
        )
        return _said(sent, (entry, "<entry>"), *known)

    return {"share": share, "unshare": unshare, "delete": delete, "turn-in": turn_in}


def _writers(w: World) -> dict[str, Callable[[str], Awaitable[str]]]:
    """review write -> the teacher's service call on an entry, answered in words."""
    review, teacher = w.services.teacher_review, CAST.uids["T"]

    async def report(entry: str) -> str:
        return _answer(await review.submit_report(entry, teacher, f"{MARK} report"))

    async def revision(entry: str) -> str:
        return _answer(await review.request_revision(entry, teacher, f"{MARK} revision", [], None))

    return {"report": report, "revision": revision}


class _Events:
    """The counted events the bus publishes while ``recording``."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.seen: Counter[str] = Counter()

    @asynccontextmanager
    async def recording(self) -> AsyncIterator[None]:
        bus = self.w.services.event_bus
        publish = bus.publish_async

        async def publish_async(event: BaseEvent) -> None:
            if type(event).__name__ in COUNTED_EVENTS:
                self.seen[type(event).__name__] += 1
            await publish(event)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(bus, "publish_async", publish_async)
            yield


class _Holder:
    """A write transaction holding seven locks no act needs and the one the act waits on; the
    review write's statement runs in it and it commits."""

    def __init__(self, w: World, writer: str) -> None:
        self.w, self.writer = w, writer
        self.session: AsyncSession | None = None
        self.tx: AsyncTransaction | None = None
        self.taken = False

    @asynccontextmanager
    async def holding(self, wait_on: str, **params: str) -> AsyncIterator[None]:
        async with self.w.driver.session(default_access_mode=WRITE_ACCESS) as session:
            self.tx = await session.begin_transaction()
            try:
                await (
                    await self.tx.run(
                        "MATCH (u:User) WHERE u.uid IN $uids SET u.`_held` = true REMOVE u.`_held`",
                        uids=[CAST.uids[who] for who in BYSTANDERS],
                    )
                ).consume()
                await (await self.tx.run(wait_on, params)).consume()
                yield
            finally:
                if not self.tx.closed():
                    await self.tx.rollback()

    @asynccontextmanager
    async def writer_statement_runs_here(self) -> AsyncIterator[None]:
        """The review write's statement runs in the holder, which then commits; every other
        statement passes through."""
        backend = self.w.services.teacher_review.report_backend
        assert isinstance(backend, QueryExecutor), backend
        original, phrase = backend.execute_query, WRITER_STATEMENT[self.writer]

        async def execute_query(query: str, params: _Params | None = None) -> Result[_Rows]:
            if phrase not in query or self.taken:
                return await original(query, params)
            self.taken = True
            assert self.tx is not None
            rows = await (await self.tx.run(query, params or {})).data()
            await self.tx.commit()
            return Result.ok(rows)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(backend, "execute_query", execute_query)
            yield


async def _blocked(w: World, phrase: str, act: asyncio.Task[str]) -> bool:
    """Whether the server shows a statement holding ``phrase`` waiting on a lock before ``act``
    finishes (polled for up to ten seconds)."""
    for _ in range(200):
        if act.done():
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


async def _entry_for(w: World, case: _Case, student: str, teacher: str) -> str:
    """A fresh turn-in by ``student``: the review write's entry, shared with the teacher first
    when the act is to stop sharing it."""
    n = len(w.entries)
    entry = await w.hand_in(student, CAST.ex1, f"{student}/again-{n}")
    if case.act == "unshare":
        shared = await _acts(w, student, teacher)["share"](entry)
        assert shared.startswith("200 "), shared
    return entry


async def _holds(w: World, entry: str, student: str) -> _Holds:
    """What the graph holds around the case: whether the entry stands, the teacher's shares of
    it, its reports and revisions, and the student's turn-ins of the exercise with the
    requests each makes of its teacher."""
    rows = await run(
        w.driver,
        """
        OPTIONAL MATCH (e:Entity {uid: $entry})
        WITH e
        OPTIONAL MATCH (s:User {uid: $student})-[:OWNS]->(own:Entity)-[:FULFILLS_EXERCISE]->(:Entity {uid: $ex})
        WITH e, collect(DISTINCT own) AS owned
        RETURN e IS NOT NULL AS stands,
               COUNT { (:User {uid: $teacher})-[:SHARES_WITH]->(e) } AS shares,
               [(r:EntryReport)-[:REPORT_FOR]->(e) | r.assessment_outcome] AS reports,
               COUNT { MATCH (x:RevisedExercise) WHERE x.submission_uid = $entry } AS revisions,
               size(owned) AS turn_ins,
               [o IN owned | COUNT { (o)-[:SUBMITTED_TO_TEACHER]->(:User {uid: $teacher}) }] AS asks,
               CASE WHEN e IS NULL THEN [] ELSE [k IN keys(e) WHERE k STARTS WITH '_'] END AS sentinels
        """,
        entry=entry,
        student=CAST.uids[student],
        teacher=CAST.uids["T"],
        ex=CAST.ex1,
    )
    row = rows[0]
    return {
        "stands": bool(row["stands"]),
        "shares": int(row["shares"]),
        "reports": sorted(str(outcome) for outcome in row["reports"] or []),
        "revisions": int(row["revisions"]),
        "turn_ins": int(row["turn_ins"]),
        "asks": sorted(int(n) for n in row["asks"]),
        "sentinels": [str(key) for key in row["sentinels"]],
    }


def _sent_again(logs: list[EventDict]) -> list[_SentAgain]:
    """The retry log lines among the captured ones."""
    return [
        {
            "statement": str(line["statement"]),
            "attempts": int(line["attempts"]),
            "outcome": str(line["outcome"]),
            "seconds": float(line["seconds"]),
        }
        for line in logs
        if line.get("event") == SENT_AGAIN
    ]


async def _one_after_the_other(w: World, case: _Case, student: str) -> _Run:
    teacher = await _teacher_name(w)
    entry = await _entry_for(w, case, student, teacher)
    events = _Events(w)
    with capture_logs() as logs:
        async with events.recording():
            wrote = await _writers(w)[case.writer](entry)
            act = await _acts(w, student, teacher)[case.act](entry)
    return {
        "answers": [wrote, act],
        "holds": await _holds(w, entry, student),
        "events": events.seen,
        "sent_again": _sent_again(logs),
    }


async def _killed(w: World, case: _Case, student: str) -> _Run:
    teacher = await _teacher_name(w)
    entry = await _entry_for(w, case, student, teacher)
    events, holder = _Events(w), _Holder(w, case.writer)
    with capture_logs() as logs:
        async with (
            events.recording(),
            holder.holding(
                case.wait_on,
                entry=entry,
                student=CAST.uids[student],
                teacher=CAST.uids["T"],
            ),
            holder.writer_statement_runs_here(),
        ):
            act = asyncio.create_task(_acts(w, student, teacher)[case.act](entry))
            blocked = await _blocked(w, case.phrase, act)
            wrote = await _writers(w)[case.writer](entry)
            said = await act
    assert blocked, f"the {case.act} never waited on the holder: no kill was arranged"
    return {
        "answers": [wrote, said],
        "holds": await _holds(w, entry, student),
        "events": events.seen,
        "sent_again": _sent_again(logs),
    }


def _assert_the_control_landed(case: _Case, control: _Run) -> None:
    """The control each case is held to: the review write committed, and the act landed once
    beside it."""
    wrote, said = control["answers"]
    holds, events = control["holds"], control["events"]
    assert wrote == "ok", wrote
    assert said.startswith(("200 ", "201 ")), said
    assert holds["sentinels"] == [], holds
    assert control["sent_again"] == [], control["sent_again"]
    if case.writer == "report":
        assert events["ReportSubmitted"] == 1, events
    else:
        assert holds["revisions"] == 1, holds
        assert events["UserEntryRevisionRequested"] == 1, events
    if case.act == "share":
        assert holds["reports"] == ["needs_revision"], holds
        assert holds["shares"] == 1 and events["EntryShared"] == 1, (holds, events)
    elif case.act == "unshare":
        assert holds["shares"] == 0, holds
    elif case.act == "delete":
        assert not holds["stands"], holds
    else:
        assert holds["turn_ins"] == 2 and holds["asks"] == [1, 1], holds
        assert events["UserEntryCreated"] == 1, events


@pytest.mark.parametrize("act", list(CASES))
async def test_an_act_a_deadlock_ended_lands_as_it_does_after_the_review_write(
    world: World, act: str
) -> None:
    case = CASES[act]
    killed_student, control_student = STUDENTS[act]
    control = await _one_after_the_other(world, case, control_student)
    _assert_the_control_landed(case, control)
    killed = await _killed(world, case, killed_student)

    # one comparison, so a case that differs shows every difference at once: the review
    # write's answer and the act's, what the graph holds, the events published
    assert {**killed, "sent_again": []} == control
    retried = killed["sent_again"]
    assert retried, f"the {act} was never sent again: the server ended nothing"
    assert all(line["outcome"] == "landed" for line in retried), retried
