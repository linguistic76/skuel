"""What the teacher's reads of the review queue's rows cost: the student page's two reads, and
the supersede check in every statement that composes it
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

The supersede check (``SUPERSEDED_COPY``) asks of a copy whether a newer copy in its lineage, one
this teacher can see, retires it. Eight texts compose it, and the module holds that count. On
the same world, after the volumes above, every statement that composes it is captured once: from
its door, the dashboard's from its service call (no door reaches it), and each review writer's
from its door's service call with the backend answering no row. Each is then planned afresh and
profiled (a writer in a write transaction rolled back) before and after each of two steps of
Sam's own requests to T2 on EX2: one lineage, and in no lineage T's reads ask about (each of
T's list reads holds Sam's pending request on EX4, so each asks the check of a row of his). None
of T's reads, single-row or list, nor any writer, reads more (the Waiting reads and the revision
page are not measured so: beside the check they read every node the student owns, in the
revision state's later-version arm), and T2's review page of the copy before Sam's newest on EX2
reads no more as his copies there grow. At the last size, where the plan holds the check's
operators, each of its three reads seeks the composite it names; in no plan does an operator
seek the newer copies by another index, scan them or walk to them from the student's ``OWNS``
edges.

What the module cannot see: wall time and CPU (db hits only); concurrent writers and lock waits;
an entry whose ``user_uid`` names someone other than its owner (no door writes one:
``user_entry/test_user_entry_doors_name_their_owner.py``); another server, runtime or the live
graph's statistics (the plans are read in the app's container, whose indexes the app synced);
the planner's choice past the volumes run here; and the check's operators where a plan evaluates
it as an expression (the dashboard, the revision page), whose cost shows only on the operator
that evaluates it.

From the first profile to the last the graph also holds twenty users who own nothing (a planner
weighs averages over every user; see ``test_revision_reads_cost.py``).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j import READ_ACCESS, WRITE_ACCESS

from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import SUPERSEDED_COPY
from core.utils.result_simplified import Result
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


# ------------------------------------------------------------------ the supersede check

#: The function whose text composes the check, at each composing site.
COMPOSERS = (
    "_review_queue_tail",
    "approve_and_get_linked_kus",
    "get_students_summary",
    "get_entry_detail_for_teacher",
    "get_dashboard_stats",
    "get_revision_standing",
    "create_report_node",
    "create_report_and_revised_exercise",
)

#: Every statement that composes the check, by its door (or service call), as the module names it.
CHECK_SOURCES = (
    "the queue, T", "the queue's Waiting view, T", "the students list, T",
    "the student page, T on Sam: Needs Review", "the student page, T on Sam: Revision Requested",
    "the review page, T on Sam's R5", "the revision page, Sam on R13", "the dashboard, T",
    "the report, T on Sam's R5", "the revision request, T on Sam's R5",
    "the approval, T on Sam's R5",
)  # fmt: skip

#: Where the plan evaluates the check as an expression: no operator of it in the profile.
CHECK_AS_EXPRESSION = frozenset({"the dashboard, T", "the revision page, Sam on R13"})

#: Statements that also read every node the student owns, outside the check: the revision
#: state's later-version arm (``build_revision_state``), in the Waiting reads and the revision
#: page's standing. They grow with his entries whatever the check reads, so they are held by
#: the plan's leaves and the site count, not by growth.
READS_EVERYTHING_HE_OWNS = frozenset(
    {
        "the queue's Waiting view, T",
        "the student page, T on Sam: Revision Requested",
        "the revision page, Sam on R13",
    }
)

#: The sources profiled before and after each step of Sam's requests to T2.
OUTSIDE_SOURCES = tuple(name for name in CHECK_SOURCES if name not in READS_EVERYTHING_HE_OWNS)

#: The composites the check's three reads name.
CHECK_INDEXES = (
    "user_entry_user_lineage_revision_idx",
    "user_entry_user_lineage_idx",
    "user_entry_user_note_idx",
)


@dataclass(frozen=True)
class CheckSource:
    """One statement that composes the check, as its door (or service call) sent it."""

    composer: str
    statement: str
    parameters: dict[str, Any]  # boundary: whatever parameters the door sent
    writes: bool = False


def _composing(sent: list[SentStatement]) -> list[SentStatement]:
    return [(text, params) for text, params in sent if SUPERSEDED_COPY in text]


async def _writer(
    backend: Any,  # boundary: the review service's backend, whose execute_query is replaced
    phrase: str,
    call: Callable[[], Awaitable[object]],
) -> SentStatement:
    """The writer's statement as its door's service call sends it; the backend answers no row,
    so nothing is written."""
    sent: list[SentStatement] = []
    original = backend.execute_query

    async def execute_query(
        query: str,
        params: dict[str, Any] | None = None,  # boundary: whatever parameters the writer sends
    ) -> Result[Any]:  # boundary: the backend's rows, as the driver answers them
        if phrase in query:
            sent.append((query, dict(params or {})))
            return Result.ok([])
        return await original(query, params)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "execute_query", execute_query)
        await call()
    assert len(sent) == 1, (phrase, len(sent))
    return sent[0]


async def _check_sources(w: World) -> dict[str, CheckSource]:
    e, r, review = w.entries, w.revisions, w.services.teacher_review
    sam_r5, teacher = e["S1/R5"], UIDS["T"]
    gets = {
        "the queue, T": ("_review_queue_tail", "T", "/teaching/queue"),
        "the queue's Waiting view, T": ("_review_queue_tail", "T", "/teaching/queue?view=waiting"),
        "the students list, T": ("get_students_summary", "T", "/teaching/students/content"),
        "the review page, T on Sam's R5": (
            "get_entry_detail_for_teacher", "T", f"/teaching/review/{sam_r5}/content",
        ),
        "the revision page, Sam on R13": (
            "get_revision_standing", "S1", f"/revised-exercises/detail?uid={r['R13']}",
        ),
    }  # fmt: skip
    sources: dict[str, CheckSource] = {}
    for name, (composer, who, path) in gets.items():
        response, sent = await statements_sent_by(partial(w.clients[who].get, path))
        assert response.status_code == 200, (name, response.text[:300])
        [(text, params)] = _composing(sent)
        sources[name] = CheckSource(composer, text, params)
    page = f"/api/teaching/students/{UIDS['S1']}/submissions/preview"
    response, sent = await statements_sent_by(partial(w.clients["T"].get, page))
    assert response.status_code == 200, response.text[:300]
    needs_review, waiting = _composing(sent)
    sources["the student page, T on Sam: Needs Review"] = CheckSource(
        "_review_queue_tail", *needs_review
    )
    sources["the student page, T on Sam: Revision Requested"] = CheckSource(
        "_review_queue_tail", *waiting
    )
    stats, sent = await statements_sent_by(partial(review.get_dashboard_stats, teacher))
    assert stats.is_ok, stats
    [(text, params)] = _composing(sent)
    sources["the dashboard, T"] = CheckSource("get_dashboard_stats", text, params)
    writers = {
        "the report, T on Sam's R5": (
            "create_report_node", review.report_backend, "report_title",
            partial(review.submit_report, sam_r5, teacher, f"{MARK} report"),
        ),
        "the revision request, T on Sam's R5": (
            "create_report_and_revised_exercise", review.report_backend, "revised_exercise_uid",
            partial(review.request_revision, sam_r5, teacher, f"{MARK} revise", [], None),
        ),
        "the approval, T on Sam's R5": (
            "approve_and_get_linked_kus", review.user_entry_backend, "linked_ku_uids",
            partial(review.approve_report, sam_r5, teacher),
        ),
    }  # fmt: skip
    for name, (composer, backend, phrase, call) in writers.items():
        text, params = await _writer(backend, phrase, call)
        sources[name] = CheckSource(composer, text, params, writes=True)
    return sources


#: Sam's own requests to T2 on EX2: one lineage, and in no lineage of the copies T's reads ask
#: about.
CHECK_VOLUME = "Sam's requests to T2 on EX2"


async def _sams_requests_to_t2(w: World, step: str, count: int) -> str:
    """Sam hands in EX2 ``count`` times; the copy before his newest, by revision."""
    for i in range(count):
        await w.hand_in("S1", CAST.ex2, f"S1/to-t2-{step}-{i}", from_step=True)
    rows = await run(
        w.driver,
        """
        MATCH (:User {uid: $sam})-[:OWNS]->(copy:Entity:UserEntry {turn_in_exercise_uid: $ex2})
        RETURN copy.uid AS uid ORDER BY copy.turn_in_revision DESC SKIP 1 LIMIT 1
        """,
        sam=UIDS["S1"],
        ex2=CAST.ex2,
    )
    return str(rows[0]["uid"])


#: Reads of what the check volume adds, by a test no index can answer.
CHECK_CONTROLS: dict[str, SentStatement] = {
    "every node Sam owns": (
        "MATCH (:User {uid: $sam})-[:OWNS]->(n) WHERE n.uid + '#' = $t RETURN count(n) AS n",
        {"sam": UIDS["S1"], "t": "-"},
    ),
    "Sam's copies on EX2": (
        "MATCH (copy:UserEntry {user_uid: $sam, turn_in_exercise_uid: $ex2}) "
        "WHERE copy.uid + '#' = $t RETURN count(copy) AS n",
        {"sam": UIDS["S1"], "ex2": CAST.ex2, "t": "-"},
    ),
}


@dataclass
class CheckCosts:
    sources: dict[str, CheckSource]
    outside: dict[str, Measured]
    copy_before_newest: Measured
    controls: dict[str, tuple[Profile, Profile, Profile]]
    plans: dict[str, list[Any]]  # boundary: each source's profiled plan, as operators
    index_keys: dict[str, tuple[str, tuple[str, ...]]]


async def _profiled(
    driver: AsyncDriver,
    statement: str,
    parameters: dict[str, Any],  # boundary: whatever parameters the read sent
    *,
    write: bool = False,
) -> tuple[Profile, list[Any]]:  # boundary: the plan's operators, as the driver answers them
    """``profile``'s reading (planned afresh, run under ``PROFILE``, rolled back), with every
    operator of the plan it ran."""
    async with driver.session(default_access_mode=WRITE_ACCESS if write else READ_ACCESS) as s:
        transaction = await s.begin_transaction()
        try:
            result = await transaction.run("CYPHER replan=force PROFILE " + statement, parameters)
            rows = await result.data()
            operators = _operators((await result.consume()).profile)
        finally:
            await transaction.close()
    leaves = tuple(f"{_kind(op)}[{_details(op)}]" for op in operators if not op.get("children"))
    hits = sum(int(op.get("dbHits", 0)) for op in operators)
    return Profile(db_hits=hits, leaves=leaves, rows=len(rows)), operators


@dataclass(frozen=True)
class CheckSize:
    """What the check's statements read at one size of the check volume."""

    sources: dict[str, Profile]
    plans: dict[str, list[Any]]  # boundary: each source's plan, as operators
    copy_before_newest: Profile
    controls: dict[str, Profile]


async def _check_size(
    driver: AsyncDriver, sources: dict[str, CheckSource], copy_before_newest: str, *, every: bool
) -> CheckSize:
    """At one size: each source outside the lineage (``every``: each source), T2's review page
    of the copy before Sam's newest on EX2, and the controls."""
    async with driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    profiled = {
        name: await _profiled(driver, s.statement, s.parameters, write=s.writes)
        for name, s in sources.items()
        if every or name in OUTSIDE_SOURCES
    }
    review_page = sources["the review page, T on Sam's R5"]
    t2s = {**review_page.parameters, "entry_uid": copy_before_newest, "teacher_uid": UIDS["T2"]}
    return CheckSize(
        sources={name: cost for name, (cost, _) in profiled.items()},
        plans={name: plan for name, (_, plan) in profiled.items()},
        copy_before_newest=await profile(driver, review_page.statement, t2s),
        controls={name: await profile(driver, *read) for name, read in CHECK_CONTROLS.items()},
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def check_costs(world: tuple[World, Seeded], costs: Costs) -> CheckCosts:
    """After the student page's volumes (``costs``), on the same world: each source at three
    sizes, a step of Sam's requests to T2 between each; every source's plan at the last."""
    w, _ = world
    review, teacher = w.services.teacher_review, UIDS["T"]
    before = await review.get_dashboard_stats(teacher)
    # Sam's one pending request to T: each of T's reads of pending requests asks the check of a
    # row of his, so a check that read all he owns would grow there with his copies on EX2.
    sams_pending = await w.hand_in("S1", CAST.ex4, "S1/EX4", from_step=True)
    after = await review.get_dashboard_stats(teacher)
    assert before.is_ok and after.is_ok, (before, after)
    assert after.value["pending_count"] == before.value["pending_count"] + 1, (before, after)
    sources = await _check_sources(w)
    for name in ("the queue, T", "the student page, T on Sam: Needs Review"):
        listed = await run(w.driver, sources[name].statement, **sources[name].parameters)
        assert sams_pending in [row["entry_uid"] for row in listed], (name, listed)
    sizes = [
        await _check_size(w.driver, sources, await _sams_requests_to_t2(w, "0", 1), every=False)
    ]
    for step in ("a", "b"):
        copy_before_newest = await _sams_requests_to_t2(w, step, STEP)
        sizes.append(await _check_size(w.driver, sources, copy_before_newest, every=step == "b"))
    index_keys = {
        str(row["name"]): (str(row["labels"][0]), tuple(row["properties"]))
        for row in await run(
            w.driver,
            "SHOW INDEXES YIELD name, labelsOrTypes AS labels, properties WHERE name IN $names "
            "RETURN name, labels, properties",
            names=list(CHECK_INDEXES),
        )
    }
    review_page = sources["the review page, T on Sam's R5"]
    return CheckCosts(
        sources=sources,
        outside={
            name: Measured(
                [(sources[name].statement, sources[name].parameters)],
                *([size.sources[name]] for size in sizes),
            )
            for name in OUTSIDE_SOURCES
        },
        copy_before_newest=Measured(
            [(review_page.statement, review_page.parameters)],
            *([size.copy_before_newest] for size in sizes),
        ),
        controls={
            name: (sizes[0].controls[name], sizes[1].controls[name], sizes[2].controls[name])
            for name in CHECK_CONTROLS
        },
        plans=sizes[2].plans,
        index_keys=index_keys,
    )


def _composers_in_the_source() -> list[str]:
    """The function enclosing each f-string that composes ``SUPERSEDED_COPY``, in the app's
    source trees."""
    found: list[str] = []
    for tree in ("adapters", "core", "ui", "services_bootstrap", "scripts"):
        for path in sorted((_APP / tree).rglob("*.py")):
            text = path.read_text()
            if "SUPERSEDED_COPY" in text:
                found.extend(_composing_functions(ast.parse(text)))
    return sorted(found)


class _ComposingFunctions(ast.NodeVisitor):
    """The innermost function enclosing each ``{SUPERSEDED_COPY}`` in an f-string."""

    def __init__(self) -> None:
        self.enclosing: list[str] = []
        self.found: list[str] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.enclosing.append(node.name)
        self.generic_visit(node)
        self.enclosing.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node)

    def visit_FormattedValue(self, node: ast.FormattedValue) -> None:
        if isinstance(node.value, ast.Name) and node.value.id == "SUPERSEDED_COPY":
            self.found.append(self.enclosing[-1] if self.enclosing else "<module>")
        self.generic_visit(node)


def _composing_functions(module: ast.Module) -> list[str]:
    visitor = _ComposingFunctions()
    visitor.visit(module)
    return visitor.found


_APP = Path(__file__).resolve().parents[2]


def test_eight_texts_compose_the_check() -> None:
    """Each site composes the fragment once, in one of the eight functions the module measures."""
    assert _composers_in_the_source() == sorted(COMPOSERS)


def test_the_check_volume_is_there_and_the_instrument_sees_a_read_of_it_grow(
    check_costs: CheckCosts,
) -> None:
    """The instrument's control: a read of every node Sam owns, and of his copies on EX2, reads
    at least one more row for each copy the step added, after each step."""
    grew = {
        name: min(after.db_hits - before.db_hits, more.db_hits - after.db_hits)
        for name, (before, after, more) in check_costs.controls.items()
    }

    assert all(growth >= STEP for growth in grew.values()), (grew, check_costs.controls)


def test_every_composer_is_measured_and_each_statement_holds_the_check_once(
    check_costs: CheckCosts,
) -> None:
    sources = check_costs.sources.values()

    assert sorted(check_costs.sources) == sorted(CHECK_SOURCES)
    assert {source.composer for source in sources} == set(COMPOSERS)
    assert [source.statement.count(SUPERSEDED_COPY) for source in sources] == [1] * len(
        check_costs.sources
    )


def test_the_check_reads_nothing_more_for_the_students_entries_outside_its_lineage(
    check_costs: CheckCosts,
) -> None:
    """T's reads, single-row and list, and the review writers, before and after each step of
    Sam's requests to T2: the check reads his copies in each copy's lineage, never all he owns.
    Each of T's list reads holds Sam's pending request on EX4, so each asks the check of a row
    of his (``check_costs``)."""
    grew = {
        name: measured.table()
        for name, measured in check_costs.outside.items()
        if measured.grew() >= STEP // 4
    }

    assert sorted(check_costs.outside) == sorted(OUTSIDE_SOURCES)
    assert not grew, grew


def test_the_copy_before_the_newest_reads_no_more_as_its_lineage_grows(
    check_costs: CheckCosts,
) -> None:
    """T2's review page of the copy before Sam's newest on EX2, as his copies there grow by twenty
    and twenty again: the read from the copy's own revision up finds the next hand-in first,
    whatever lies below."""
    measured = check_costs.copy_before_newest

    assert measured.grew() < STEP // 4, measured.table()


#: the seek of a composite for the newer copies, its label and keys
_NEWER_SEEK = re.compile(r"\bINDEX newer:(\w+)\(([^)]*)\)")
#: an operator that finds a newer copy: a seek or a scan of it, or an expand arriving at it
_FINDS_NEWER = re.compile(r"\bnewer:|->\(newer\)|\(newer\)<-")
#: the walk the check must not take: every node the student owns, expanded to from him
_WALKS_TO_NEWER = re.compile(r"\(student\)-\[[^\]]*:OWNS\]->\(newer\)")


def _finds_newer(op: Any) -> bool:  # boundary: one operator of the driver's plan tree
    kind = _kind(op)
    return (kind in ("NodeIndexSeek", *_SCANS) or "Expand" in kind) and _FINDS_NEWER.search(
        _details(op)
    ) is not None


def _what_the_plan_finds_newer_by(check_costs: CheckCosts, source: str) -> list[str]:
    """What is wrong with how the plan finds the newer copies: a seek of anything but the three
    composites, a scan, an expand from the student's ``OWNS``. Where the plan holds the check's
    operators, each of the three must be sought; where it evaluates the check as an expression
    (``CHECK_AS_EXPRESSION``) it shows none of them, and what it does show is held to the same."""
    finds = [op for op in check_costs.plans[source] if _finds_newer(op)]
    shown = [f"{_kind(op)}[{_details(op)}]" for op in finds]
    by_keys = {keys: name for name, keys in check_costs.index_keys.items()}
    seeks = {
        by_keys.get((label, tuple(k.strip() for k in keys.split(","))), f"{label}({keys})")
        for op in finds
        if _kind(op) == "NodeIndexSeek"
        for label, keys in _NEWER_SEEK.findall(_details(op))
    }
    named = set(CHECK_INDEXES)
    if source in CHECK_AS_EXPRESSION:
        wrong = (
            [f"seeks {sorted(seeks - named)}, not one of {sorted(named)}"] if seeks - named else []
        )
    else:
        wrong = [f"seeks {sorted(seeks)}, not {sorted(named)}"] if seeks != named else []
    wrong += [
        f"scans: {line}" for op, line in zip(finds, shown, strict=True) if _kind(op) in _SCANS
    ]
    wrong += [
        f"walks: {line}"
        for op, line in zip(finds, shown, strict=True)
        if _kind(op).endswith("Expand(All)") and _WALKS_TO_NEWER.search(_details(op))
    ]
    return wrong


def test_the_check_seeks_the_composites_it_names(check_costs: CheckCosts) -> None:
    """The newer copies are found by a seek of the three composites, never by a scan, never by
    an expand from the student's ``OWNS``: where the plan holds the check's operators, each of
    the three is sought; where it evaluates the check as an expression, any operator it shows
    is held to the same."""
    wrong = {
        source: found
        for source in CHECK_SOURCES
        if (found := _what_the_plan_finds_newer_by(check_costs, source))
    }

    assert sorted(check_costs.plans) == sorted(CHECK_SOURCES)
    assert not wrong, wrong
