"""The exchange gate, a student's revision chain and the revision writer read what the student holds
=================================================================================================

Three reads answer a question about one student. Each is entered from the student, so it reads
what that student holds, never the work of everyone a teacher teaches or everyone an exercise
has:

- the exchange gate (``exchange_authority``): the student is in the teacher's classroom, or
  filed a feedback request with her directly. Whether he filed with her is read from his own
  entries, each asked whether it went to her, never from every request she holds. Asked by the
  gate's own read (``verify_teacher_exchange_authority``), which the exchange door sends before
  it opens a student's thread for a teacher, and by the revision's standing (the revision page
  for both readers, and the report page's revision box);
- the revision chain with a student named (``GET /api/revised-exercises/chain`` with
  ``student_uid``): the student once in the teacher's classroom, then his revisions, each asked
  whether it revises the exercise. The whole exercise's chain reads the exercise's revisions,
  its subject, and is held here only to read no more for revisions on another exercise;
- the revision writer: the turn-in, asked whether it fulfils the exercise named, and the next
  number for the (exercise, student) read from the student's revisions.

The world is the shared exercise world (``_exercise_world_rig``) with a classroom (T owns a group
Sam is a member of) and EX4, another exercise T teaches, on the step. Each read's statements are
captured once, then planned afresh (``db.prepareForReplanning()``, ``CYPHER replan=force``) and
profiled seven times: before; after each of two steps of three volumes in turn, each step twenty
revisions T sends a student, who turns in against each: Zed on EX4 (her other students), Zed on
EX1 (the exercise's other students), Sam on EX4 (a classroom student's own work on another
exercise). The writer's statement, captured from a real send, is profiled the same way for two
turn-ins kept for it (Fay's and Sam's), in a write transaction that is rolled back. A statement
grows by the rule of ``test_revision_reads_cost`` (``Measured.grew``): it reads more after EACH
step of a volume, by at least a quarter of the step; the twenty users who own nothing are in the
graph from the first profile to the last, for the reason that module gives. Another teacher's
volume is that module's: its doors include the revision page, the report page and the exchange.

What a read DOES follow is stated too, as growth: the gate follows the student's own entries
(T2 about Zed, who files only with T), a named chain the student's own revisions, and the writer
the student's own work. The gate's own read for a classroom student reads no more for his own
work.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import (
    Measured,
    Profile,
    SentStatement,
    profile,
    profiles_from_fresh_statistics,
    statements_sent_by,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzexchangecost"
CAST = Cast(MARK, extra={"S20": "Fay"})
#: revisions the teacher sends a student, before each profile after the first of a volume
MORE_OF_HER_OWN = 20
#: users who own nothing, in the graph from the first profile to the last
USERS_OWNING_NOTHING = 20

#: The three volumes, in the order they are written: (teacher, student, exercise).
HER_OTHER_STUDENTS = "her other students"
THE_EXERCISES_OTHER_STUDENTS = "the exercise's other students"
A_CLASSROOM_STUDENTS_OTHER_EXERCISE = "a classroom student's own work on another exercise"
VOLUMES: dict[str, tuple[str, str, str]] = {
    HER_OTHER_STUDENTS: ("T", "S10", CAST.ex4),
    THE_EXERCISES_OTHER_STUDENTS: ("T", "S10", CAST.ex1),
    A_CLASSROOM_STUDENTS_OTHER_EXERCISE: ("T", "S1", CAST.ex4),
}


@dataclass(frozen=True)
class Read:
    """A door a reader opens, or a backend read: how it is sent, and what it answers."""

    request: Callable[[World], Awaitable[Any]]  # boundary: a response or a Result
    answers: Callable[[Any], bool]  # boundary: the same


def _status(expected: int) -> Callable[[Any], bool]:
    def answered(response: Any) -> bool:  # boundary: an httpx response
        return bool(response.status_code == expected)

    return answered


def _get(who: str, path: str, status: int = 200, **params: str) -> Read:
    async def opened(w: World) -> Any:  # boundary: an httpx response
        resolved = {key: _resolve(w, value) for key, value in params.items()}
        return await w.clients[who].get(path, params=resolved or None)

    return Read(opened, _status(status))


def _resolve(w: World, value: str) -> str:
    """``{R2}`` names a revision, ``{S1}`` a user and ``{EX1}`` the exercise."""
    names = {**w.revisions, **CAST.uids, "EX1": CAST.ex1}

    def named(match: re.Match[str]) -> str:
        return names[match.group(1)]

    return re.sub(r"\{([^}]+)\}", named, value)


def _report_page(who: str, entry: str) -> Read:
    async def opened(w: World) -> Any:  # boundary: an httpx response
        report = await w.report_on(entry)
        return await w.clients[who].get("/entry-reports/detail", params={"uid": report})

    return Read(opened, _status(200))


def _gate(teacher: str, student: str, admits: bool) -> Read:
    """The gate's own read, as the exchange door's service sends it."""

    async def asked(w: World) -> Any:  # boundary: the backend's Result
        return await w.services.user_entry.backend.verify_teacher_exchange_authority(
            CAST.uids[teacher], CAST.uids[student]
        )

    def answered(result: Any) -> bool:  # boundary: the backend's Result
        return bool(not result.is_error and bool(result.value) == admits)

    return Read(asked, answered)


_REVISION_PAGE = "/revised-exercises/detail"
_CHAIN = "/api/revised-exercises/chain"
_GATE_FOR_SAM = "the gate's own read, the teacher about a classroom student"
_GATE_T2_ZED = "the gate's own read, another teacher about a student who filed only with T"
_CHAIN_SAM = "the chain, a classroom student"
_CHAIN_LEE = "the chain, a student outside her classroom"
_CHAIN_WHOLE = "the chain, the whole exercise"

READS: dict[str, Read] = {
    "revision page, the teacher, a revision on a direct request": _get("T", _REVISION_PAGE, uid="{R2}"),
    "revision page, the student, a revision on a direct request": _get("S2", _REVISION_PAGE, uid="{R2}"),
    "revision page, the teacher, a closed revision": _get("T", _REVISION_PAGE, uid="{R6}"),
    "revision page, the teacher, an exercise gone from the vault": _get("T", _REVISION_PAGE, uid="{R11}"),
    "revision page, the teacher, a classroom student": _get("T", _REVISION_PAGE, uid="{R13}"),
    "report page with a revision box, a direct request": _report_page("S2", "S2/EX1"),
    "the exchange, the teacher, a direct request": _get("T", "/exchange", exercise="{EX1}", student="{S2}"),
    "the exchange, the teacher, a classroom student": _get("T", "/exchange", exercise="{EX1}", student="{S1}"),
    "the exchange refused, a student who asked her nothing": _get("T", "/exchange", 404, exercise="{EX1}", student="{X}"),
    _GATE_FOR_SAM: _gate("T", "S1", admits=True),
    _GATE_T2_ZED: _gate("T2", "S10", admits=False),
    _CHAIN_SAM: _get("T", _CHAIN, exercise_uid="{EX1}", student_uid="{S1}"),
    _CHAIN_LEE: _get("T", _CHAIN, exercise_uid="{EX1}", student_uid="{S2}"),
    _CHAIN_WHOLE: _get("T", _CHAIN, exercise_uid="{EX1}"),
}  # fmt: skip

#: The revision writer, profiled for a turn-in kept for it: the reader's name -> its turn-in.
_WRITER_FOR = {"Fay": "S20/EX1-kept", "Sam": "S1/R13"}
#: The text that names the revision writer's statement.
_WRITER = "AS revised_exercise_uid"

_EVERY_VOLUME = tuple(VOLUMES)
_ZEDS = (HER_OTHER_STUDENTS, THE_EXERCISES_OTHER_STUDENTS)
#: The reads that answer about Sam, the classroom student: his own work is a volume.
_ABOUT_SAM = (
    "revision page, the teacher, a classroom student",
    "the exchange, the teacher, a classroom student",
    _CHAIN_SAM,
    _GATE_FOR_SAM,
)
#: (read, volume): the read reads no more after each step of the volume.
PINNED: list[tuple[str, str]] = [
    *((read, volume) for read in READS if read not in (*_ABOUT_SAM, _GATE_T2_ZED, _CHAIN_WHOLE) for volume in _EVERY_VOLUME),
    *((read, volume) for read in _ABOUT_SAM for volume in _ZEDS),
    (_GATE_FOR_SAM, A_CLASSROOM_STUDENTS_OTHER_EXERCISE),
    (_GATE_T2_ZED, A_CLASSROOM_STUDENTS_OTHER_EXERCISE),
    (_CHAIN_WHOLE, HER_OTHER_STUDENTS),
    (_CHAIN_WHOLE, A_CLASSROOM_STUDENTS_OTHER_EXERCISE),
    *(("writer for Fay", volume) for volume in _EVERY_VOLUME),
    *(("writer for Sam", volume) for volume in _ZEDS),
]  # fmt: skip
#: (read, volume): the read follows the volume, the student's own work, at each step.
FOLLOWS: list[tuple[str, str]] = [
    *((_GATE_T2_ZED, volume) for volume in _ZEDS),
    (_CHAIN_SAM, A_CLASSROOM_STUDENTS_OTHER_EXERCISE),
    ("writer for Sam", A_CLASSROOM_STUDENTS_OTHER_EXERCISE),
]


@dataclass
class Costs:
    measured: dict[str, dict[str, Measured]]  # volume -> read -> measured
    scan_control: dict[str, tuple[Profile, Profile, Profile]]
    revisions: list[int]


_SCAN_CONTROL: SentStatement = (
    "MATCH (r:RevisedExercise) WHERE r.revision_number = $n RETURN count(r) AS n",
    {"n": -1},
)


async def _revision_count(w: World) -> int:
    return int((await run(w.driver, "MATCH (r:RevisedExercise) RETURN count(r) AS n"))[0]["n"])


async def _writers(w: World) -> dict[str, SentStatement]:
    """The writer's statement from a real send on Fay's first turn-in, pointed at each turn-in
    kept for it, with uids of its own (each profile is rolled back)."""
    first = await w.hand_in("S20", CAST.ex1, "S20/EX1", from_step=True)
    _, sent = await statements_sent_by(
        partial(send_revision, w.driver, w.clients["T"], first, f"{MARK} fay")
    )
    (text, parameters) = next((t, p) for t, p in sent if _WRITER in t)
    await w.hand_in("S20", CAST.ex1, "S20/EX1-kept", from_step=True)
    await w.hand_in("S1", w.revisions["R13"], "S1/R13")
    writers: dict[str, SentStatement] = {}
    for n, (reader, entry) in enumerate(_WRITER_FOR.items()):
        revision = f"re_{n:016x}"
        writers[f"writer for {reader}"] = (
            text,
            parameters
            | {
                "report_uid": w.entries[entry],
                "report_entity_uid": f"er_{n:016x}",
                "re_uid": revision,
                "re_props": {**parameters["re_props"], "uid": revision},
            },
        )
    return writers


async def _profiles(
    w: World, reads: list[SentStatement], writers: dict[str, SentStatement]
) -> list[Profile]:
    """Every read planned afresh, then each writer, in a write transaction rolled back."""
    profiled = await profiles_from_fresh_statistics(w.driver, reads)
    for name, (statement, parameters) in writers.items():
        written = await profile(w.driver, statement, parameters, write=True)
        assert written.rows == 1, (name, written)
        profiled.append(written)
    return profiled


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def costs(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Costs]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        created = await w.clients["T"].post("/api/groups/create", json={"name": f"{MARK} class"})
        assert created.status_code == 201, created.text
        group = str(created.json()["uid"])
        idle: list[str] = []
        try:
            added = await w.clients["T"].post(
                f"/api/groups/{group}/members/add", json={"user_uid": CAST.uids["S1"]}
            )
            assert added.status_code == 200, added.text
            await w.add_ex4()
            writers = await _writers(w)
            sent: dict[str, list[SentStatement]] = {}
            for name, read in READS.items():
                answer, sent[name] = await statements_sent_by(partial(read.request, w))
                assert read.answers(answer), (name, getattr(answer, "text", answer))
            idle = [seed_user_uid(f"{MARK}idle{i}") for i in range(USERS_OWNING_NOTHING)]
            await run(
                w.driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=idle
            )
            reads = [*(s for statements in sent.values() for s in statements), _SCAN_CONTROL]
            counted = [await _revision_count(w)]
            profiled = [await _profiles(w, reads, writers)]
            for k, (teacher, student, exercise) in enumerate(VOLUMES.values()):
                for step in ("a", "b"):
                    name = f"volume{k}{step}"
                    await w.revision_volume(teacher, student, exercise, MORE_OF_HER_OWN, name)
                    counted.append(await _revision_count(w))
                    profiled.append(await _profiles(w, reads, writers))
            measured: dict[str, dict[str, Measured]] = {}
            scan: dict[str, tuple[Profile, Profile, Profile]] = {}
            control = len(reads) - 1
            for k, volume in enumerate(VOLUMES):
                before, after, after_more = profiled[2 * k : 2 * k + 3]
                measured[volume] = {}
                at = 0
                for name, statements in sent.items():
                    end = at + len(statements)
                    measured[volume][name] = Measured(
                        statements, before[at:end], after[at:end], after_more[at:end]
                    )
                    at = end
                for n, (name, writer) in enumerate(writers.items()):
                    i = control + 1 + n
                    measured[volume][name] = Measured(
                        [writer], [before[i]], [after[i]], [after_more[i]]
                    )
                scan[volume] = (before[control], after[control], after_more[control])
            yield Costs(measured=measured, scan_control=scan, revisions=counted)
        finally:
            await run(w.driver, "MATCH (u:User) WHERE u.uid IN $users DELETE u", users=idle)
            await run(w.driver, "MATCH (g:Group {uid: $uid}) DETACH DELETE g", uid=group)


@pytest.mark.parametrize("volume", list(VOLUMES))
def test_the_volume_is_there_and_the_instrument_sees_a_scan_grow(costs: Costs, volume: str) -> None:
    """The instrument's control: twenty revisions were added at each step, and a read that
    scans every revision (by a property no index covers) reads at least one more row for each
    of them, after each step of each volume."""
    steps = [b - a for a, b in zip(costs.revisions, costs.revisions[1:], strict=False)]
    assert steps == [MORE_OF_HER_OWN] * 2 * len(VOLUMES), costs.revisions
    before, after, after_more = (cost.db_hits for cost in costs.scan_control[volume])
    assert min(after - before, after_more - after) >= MORE_OF_HER_OWN, costs.scan_control[volume]


@pytest.mark.parametrize(("read", "volume"), PINNED)
def test_a_read_reads_no_more_for_other_students_work(costs: Costs, read: str, volume: str) -> None:
    """No statement the read sends reads more after each twenty revisions the teacher sends a
    student it does not answer about, or sends on an exercise it does not answer about; and the
    gate's own read for a classroom student reads no more after twenty of his own."""
    measured = costs.measured[volume][read]

    assert measured.grew() < MORE_OF_HER_OWN // 4, measured.table()


@pytest.mark.parametrize(("read", "volume"), FOLLOWS)
def test_a_read_follows_the_students_own_work(costs: Costs, read: str, volume: str) -> None:
    """The cost each read keeps: the gate follows the student's own entries, a named chain the
    student's own revisions, the writer the student's own work."""
    measured = costs.measured[volume][read]

    assert measured.grew() >= MORE_OF_HER_OWN // 4, measured.table()


def _seeks_a_students_revisions(leaf: str) -> bool:
    return leaf.startswith("NodeIndexSeek") and ":RevisedExercise(student_uid)" in leaf


@pytest.mark.parametrize("read", [_CHAIN_SAM, _CHAIN_LEE, "writer for Fay", "writer for Sam"])
def test_a_named_chain_and_the_writer_seek_the_students_revisions(costs: Costs, read: str) -> None:
    measured = costs.measured[THE_EXERCISES_OTHER_STUDENTS][read]
    (statement,) = [i for i, (text, _) in enumerate(measured.sent) if "REVISES_EXERCISE" in text]
    leaves = measured.after_more[statement].leaves

    assert [leaf for leaf in leaves if _seeks_a_students_revisions(leaf)], leaves
