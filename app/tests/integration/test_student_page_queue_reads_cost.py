"""The teacher's page for one student reads the review queue's rows for that student's entries,
never every request the teacher holds
================================================================================================

The page (``/teaching/students/{uid}/submissions``) and the hub's preview of it
(``/api/teaching/students/{uid}/submissions/preview``) list the student's ``teacher_review``
entries that ask the teacher, then bucket them by two reads of the review queue's rows: Needs
Review and Revision Requested. Each of the two reads starts from the entries the list returned,
sought by uid, and asks of each whether the student owns it and whether it asks this teacher; it
never enumerates the teacher's requests and then keeps the student's. A student with no entry
asking the teacher is read once, by the list, and the two reads are not sent.

The world is the shared exercise world (``_exercise_world_rig``) with EX4 (T's) on the step, T's
classroom (Sam, Lee, Fay, Uma) and T2's (Sam). Each door's two queue-row statements are
captured once, then planned afresh (``db.prepareForReplanning()``, ``CYPHER replan=force``) and
profiled before the volumes and after each of two steps of each volume, in order: Zed (in no
classroom of T's) hands in EX4, each a request filed with T directly; Zed takes revisions from T
on EX4 and turns in against each; Fay hands in EX4 to T's classroom (``teacher:<group>``), for
two volumes, the second past the store's dense-node threshold for the classroom. A statement
grows when it reads more after EACH step, by at least a quarter of the step at both; a door's
figure is the most either of its two statements grew that way (``Measured.grew``).

What the module does not measure: the cost of the supersede check (``SUPERSEDED_COPY``). It
reads the entries the student owns for each row it checks, so its cost follows his own
entries, and no volume here adds any.

From the first profile to the last the graph also holds twenty users who own nothing (a planner
weighs averages over every user; see ``test_revision_reads_cost.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j import READ_ACCESS

from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import (
    Measured,
    Profile,
    SentStatement,
    profile,
    statements_sent_by,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzstudentqueuecost"
CAST = Cast(MARK, extra={"S20": "Fay"})
UIDS = CAST.uids

#: what one step of a volume adds
STEP = 20
#: users who own nothing, in the graph from the first profile to the last
USERS_OWNING_NOTHING = 20

#: (volume, what it adds), in the order they are added
VOLUMES: tuple[tuple[str, str], ...] = (
    ("t-direct", "requests another learner files with T directly"),
    ("t-cycles", "revisions T sends another learner, each turned in against"),
    ("t-group", "requests another learner files with T's classroom"),
    ("t-group2", "as many again, past the dense-node threshold"),
)

#: the text that names a statement reading the review queue's rows, on any source
_QUEUE_ROWS_TEXT = "AS copy_lineage"


def _uid_of(match: re.Match[str]) -> str:
    """``{S1}`` names a user of the cast."""
    return UIDS[match.group(1)]


@dataclass(frozen=True)
class Door:
    """A page or fragment, opened by ``who`` at ``path``."""

    who: str
    path: str

    async def open(self, w: World) -> list[SentStatement]:
        path = re.sub(r"\{(\w+)\}", _uid_of, self.path)
        response, sent = await statements_sent_by(partial(w.clients[self.who].get, path))
        assert response.status_code == 200, (self.who, path, response.text[:300])
        return sent


def _queue_rows(sent: list[SentStatement]) -> list[SentStatement]:
    return [(text, params) for text, params in sent if _QUEUE_ROWS_TEXT in text]


#: Every door that buckets a student's entries, for a student with entries asking the teacher.
DOORS: dict[str, Door] = {
    "the submissions page, T on Sam": Door("T", "/teaching/students/{S1}/submissions"),
    "the hub preview, T on Sam": Door("T", "/api/teaching/students/{S1}/submissions/preview"),
    "the submissions page, T on Lee": Door("T", "/teaching/students/{S2}/submissions"),
    "the hub preview, T on Lee": Door("T", "/api/teaching/students/{S2}/submissions/preview"),
    "the submissions page, T2 on Sam": Door("T2", "/teaching/students/{S1}/submissions"),
    "the hub preview, T2 on Sam": Door("T2", "/api/teaching/students/{S1}/submissions/preview"),
}

#: The same doors for Uma, in T's classroom with no entry asking T (a draft only).
NOTHING_ASKS: dict[str, tuple[Door, str]] = {
    "the submissions page, T on Uma": (
        Door("T", "/teaching/students/{S11}/submissions"),
        "the submissions page, T on Sam",
    ),
    "the hub preview, T on Uma": (
        Door("T", "/api/teaching/students/{S11}/submissions/preview"),
        "the hub preview, T on Sam",
    ),
}


def _scan(label: str) -> SentStatement:
    """A read of every node under ``label``, by a test no index can answer."""
    return (f"MATCH (n:{label}) WHERE n.uid + '#' = $t RETURN count(n) AS n", {"t": "-"})


#: A statement per volume that scans what the volume adds.
_CONTROLS: dict[str, SentStatement] = {
    "t-direct": _scan("UserEntry"),
    "t-cycles": _scan("RevisedExercise"),
    "t-group": _scan("UserEntry"),
    "t-group2": _scan("UserEntry"),
}


@dataclass
class Costs:
    controls: dict[str, tuple[Profile, Profile, Profile]]
    plans: dict[str, list[Any]]  # boundary: the driver's profiled plan trees, per door
    by_volume: dict[str, dict[str, Measured]]


async def _profile_all(
    driver: AsyncDriver, sent: dict[str, list[SentStatement]]
) -> tuple[dict[str, list[Profile]], dict[str, Profile]]:
    async with driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    doors = {
        name: [await profile(driver, s, p) for s, p in statements]
        for name, statements in sent.items()
    }
    controls = {name: await profile(driver, s, p) for name, (s, p) in _CONTROLS.items()}
    return doors, controls


async def plan_of(
    driver: AsyncDriver,
    statement: str,
    parameters: dict[str, Any],  # boundary: whatever parameters a read sends
) -> Any:  # boundary: the driver's plan tree
    """The statement's profiled plan, planned afresh, in a read transaction rolled back."""
    async with driver.session(default_access_mode=READ_ACCESS) as session:
        transaction = await session.begin_transaction()
        try:
            result = await transaction.run("CYPHER replan=force PROFILE " + statement, parameters)
            await result.data()
            return (await result.consume()).profile
        finally:
            await transaction.close()


@dataclass
class Seeded:
    classroom: str
    newest: dict[str, str]
    turns: int = 0


async def _to_classroom(w: World, who: str, exercise: str, name: str, group: str) -> None:
    sent = await w.clients[who].post(
        "/api/user-entries/upload",
        files={"file": (f"{name.replace('/', '-')}.md", f"{MARK} {name}".encode(), "text/markdown")},
        data={"fulfills_exercise_uid": exercise, "pipeline": "teacher_review",
              "audience": f"teacher:{group}", "about_path_step_uid": CAST.step},
    )  # fmt: skip
    assert sent.status_code == 201, sent.text
    w.entries[name] = str(sent.json()["user_entry"]["uid"])


async def _volume(w: World, name: str, step: str, seeded: Seeded) -> None:
    ex4 = CAST.ex4
    if name == "t-direct":
        for i in range(STEP):
            await w.hand_in("S10", ex4, f"S10/{name}-{step}-{i}", from_step=True)
    elif name == "t-cycles":
        newest = seeded.newest.get(name) or await w.hand_in("S10", ex4, f"S10/{name}-0")
        for _ in range(STEP):
            seeded.turns += 1
            revision = await send_revision(
                w.driver, w.clients["T"], newest, f"{MARK} {name} {seeded.turns}"
            )
            newest = await w.hand_in("S10", revision, f"S10/{name}-{seeded.turns}")
        seeded.newest[name] = newest
    elif name in ("t-group", "t-group2"):
        for i in range(STEP):
            await _to_classroom(w, "S20", ex4, f"S20/{name}-{step}-{i}", seeded.classroom)
    else:
        raise AssertionError(name)


async def _group(w: World, owner: str, name: str, members: tuple[str, ...]) -> str:
    created = await w.clients[owner].post("/api/groups/create", json={"name": f"{MARK} {name}"})
    assert created.status_code == 201, created.text
    group = str(created.json()["uid"])
    for who in members:
        added = await w.clients[owner].post(
            f"/api/groups/{group}/members/add", json={"user_uid": UIDS[who]}
        )
        assert added.status_code == 200, added.text
    return group


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[tuple[World, Seeded]]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        idle = [seed_user_uid(f"{MARK}idle{i}") for i in range(USERS_OWNING_NOTHING)]
        groups: list[str] = []
        try:
            await w.add_ex4()
            groups.append(await _group(w, "T", "class", ("S1", "S2", "S20", "S11")))
            groups.append(await _group(w, "T2", "class two", ("S1",)))
            await run(
                w.driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=idle
            )
            yield w, Seeded(classroom=groups[0], newest={})
        finally:
            await run(w.driver, "MATCH (u:User) WHERE u.uid IN $users DETACH DELETE u", users=idle)
            await run(w.driver, "MATCH (g:Group) WHERE g.uid IN $g DETACH DELETE g", g=groups)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def costs(world: tuple[World, Seeded]) -> Costs:
    w, seeded = world
    sent = {name: _queue_rows(await door.open(w)) for name, door in DOORS.items()}
    profiles = [await _profile_all(w.driver, sent)]
    for volume, _ in VOLUMES:
        for step in ("a", "b"):
            await _volume(w, volume, step, seeded)
            profiles.append(await _profile_all(w.driver, sent))
    by_volume: dict[str, dict[str, Measured]] = {name: {} for name in DOORS}
    controls: dict[str, tuple[Profile, Profile, Profile]] = {}
    for k, (volume, _) in enumerate(VOLUMES):
        (b, cb), (a, ca), (m, cm) = profiles[2 * k], profiles[2 * k + 1], profiles[2 * k + 2]
        for name in DOORS:
            by_volume[name][volume] = Measured(sent[name], b[name], a[name], m[name])
        controls[volume] = (cb[volume], ca[volume], cm[volume])
    plans = {
        name: [await plan_of(w.driver, s, p) for s, p in statements]
        for name, statements in sent.items()
    }
    return Costs(controls=controls, plans=plans, by_volume=by_volume)


# ------------------------------------------------------------------ the volumes


@pytest.mark.parametrize("volume", [v for v, _ in VOLUMES])
def test_the_volume_is_there_and_the_instrument_sees_a_scan_grow(costs: Costs, volume: str) -> None:
    """The instrument's control: a read that scans what the volume adds (by a property no index
    covers) reads at least one more row for each node it added, after each step."""
    before, after, after_more = (cost.db_hits for cost in costs.controls[volume])

    assert min(after - before, after_more - after) >= STEP, costs.controls[volume]


@pytest.mark.parametrize("door", list(DOORS))
def test_the_door_sends_the_two_queue_reads(costs: Costs, door: str) -> None:
    """Needs Review and Revision Requested: the two statements every test below measures."""
    assert len(costs.plans[door]) == 2, costs.by_volume[door]["t-direct"].table()


@pytest.mark.parametrize("volume", [v for v, _ in VOLUMES])
@pytest.mark.parametrize("door", list(DOORS))
def test_a_queue_read_reads_no_more_for_other_learners_requests(
    costs: Costs, door: str, volume: str
) -> None:
    """Neither of the door's two queue reads reads more after each step of the volume."""
    measured = costs.by_volume[door][volume]

    assert measured.grew() < STEP // 4, measured.table()


# ------------------------------------------------------------------ the plan


def _operators(plan: Any) -> list[Any]:  # boundary: the driver's plan tree
    return [plan, *(op for child in plan.get("children", []) for op in _operators(child))]


def _kind(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return str(op["operatorType"]).split("@")[0]


def _details(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return re.sub(r"\s+", " ", str(op.get("args", {}).get("Details", "")))


#: an index seek binding ``entry`` by its uid, on either index the graph holds for it
_SEEKS_ENTRY = re.compile(r"\bentry:(Entity|UserEntry)\(uid\)")
#: an expand that arrives at ``entry`` (the plan writes the node it expands from first)
_ARRIVES_AT_ENTRY = re.compile(r"-\(entry(:[\w:]+)?\)$")
_SCANS = ("NodeByLabelScan", "AllNodesScan", "DirectedRelationshipTypeScan",
          "UndirectedRelationshipTypeScan", "NodeIndexScan")  # fmt: skip


@pytest.mark.parametrize("door", list(DOORS))
def test_a_queue_read_seeks_each_entry_by_its_uid(costs: Costs, door: str) -> None:
    """Each entry is found by an index seek on its uid, never reached by an expand from the
    teacher or the student, and nothing in the plan scans a label or an edge type."""
    for plan in costs.plans[door]:
        operators = _operators(plan)
        seeks = [
            _details(op)
            for op in operators
            if _kind(op) in ("NodeUniqueIndexSeek", "NodeIndexSeek")
            and _SEEKS_ENTRY.search(_details(op))
        ]
        arrivals = [
            f"{_kind(op)}[{_details(op)}]"
            for op in operators
            if "Expand" in _kind(op) and _ARRIVES_AT_ENTRY.search(_details(op))
        ]
        scans = [f"{_kind(op)}[{_details(op)}]" for op in operators if _kind(op) in _SCANS]

        assert seeks, [f"{_kind(op)}[{_details(op)}]" for op in operators]
        assert not arrivals, arrivals
        assert not scans, scans


# ------------------------------------------------------------------ what is sent


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("door", list(NOTHING_ASKS))
async def test_a_student_nothing_asks_her_about_is_read_by_the_list_alone(
    world: tuple[World, Seeded], door: str
) -> None:
    """Uma is in T's classroom and no entry of hers asks T: the door sends no queue read, two
    statements fewer than the same door for Sam."""
    w, _ = world
    nothing, beside = NOTHING_ASKS[door]
    sent = await nothing.open(w)
    sent_for_sam = await DOORS[beside].open(w)

    assert not _queue_rows(sent), [" ".join(text.split())[:90] for text, _ in sent]
    assert len(_queue_rows(sent_for_sam)) == 2
    assert len(sent) == len(sent_for_sam) - 2, (len(sent), len(sent_for_sam))
