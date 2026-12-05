"""The step page's exercise rows, the people one may share with, and an interaction's record cost
what their reader reaches, never what other learners hand in or own
=================================================================================================

The three reads, and where each is entered:

- a learner's turn-ins on one exercise — the step page's exercise rows (its learning-loop
  fragment), the enrolled list, and the learner's turn-in count and first turn-in the learning
  loop reads on every turn-in and approval — are read from whichever end holds fewer edges:
  the learner's owned nodes or the exercise's turn-ins (``learner_turn_ins_subquery``);
- the people one may share with — the Submit page with an exercise, with a revision and with
  no target, and the share panel — are listed from the owner's own groups
  (``co_members_subquery``, the enumerating twin of the R8 predicate), never by testing
  every user;
- the Interaction recording a turn-in, which the feedback request and every review door move
  by the entry's uid, is sought on the schema manager's ``source_entity_uid`` index.

The world is the shared exercise world (``_exercise_world_rig``) with a classroom (T owns a
group Sam and Lee are members of) and a default group (T2 owns it; every learner is a member).
Each door's statements are captured once, then planned afresh (``db.prepareForReplanning()``,
``CYPHER replan=force``) and profiled before the volumes and after each of two steps of each
volume, in order: another learner (Zed) hands in the step's first exercise, then its second;
users in no group of anyone's join the graph, then users who join the default group; Lee (a
co-member of Sam's) creates tasks, then Zed (no co-member of any reader's) does; and records of
other learners' turn-ins join the graph. A statement grows when it reads more after EACH step,
by at least a quarter of the step at both; a door's figure is the most any one of its
statements grew that way (``Measured.grew``). What the rule does not see: a statement whose
plan turns into a growing one only at the last step.

Before the first profile Zed hands in each of the step's exercises until it holds more turn-ins
than any reader owns nodes: the turn-in read reads other learners' turn-ins only until they
outnumber the reader's own owned nodes, so the volumes are measured past that point, where it
reads them no more. What a read costs below it, and for its reader's own work, is not pinned
flat here; two tests state what the shapes follow instead: the turn-in read follows other
learners' turn-ins on the exercise only until they outnumber the learner's owned nodes; the
list of people follows what the owner herself owns.

From the first profile to the last the graph also holds twenty users who own nothing (a
planner weighs averages over every user; see ``test_revision_reads_cost.py``).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
import pytest_asyncio
from neo4j import READ_ACCESS

from core.models.enums.interaction_enums import InteractionResult
from core.models.type_hints import Neo4jProperties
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

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzstepsharecost"
CAST = Cast(MARK)
UIDS = CAST.uids

#: what one step of a volume adds
STEP = 20
#: users who own nothing, in the graph from the first profile to the last
USERS_OWNING_NOTHING = 20

#: (volume, what it adds), in the order they are added
VOLUMES: tuple[tuple[str, str], ...] = (
    ("same exercise", "another learner's turn-ins on the step's first exercise"),
    ("other exercise", "another learner's turn-ins on the step's second exercise"),
    ("users", "users in no group of anyone's"),
    ("default group", "users who join the default group"),
    ("co-member's work", "tasks a co-member of Sam's creates"),
    ("other user's work", "tasks a user who is no reader's co-member creates"),
    ("records", "Interactions recording other learners' turn-ins"),
)

#: the text that names the turn-in read as this source writes it (its two degree counts)
_TURN_INS_TEXT = ":FULFILLS_EXERCISE]-() }"
#: the text that names the step page's exercise rows, and the list of people, on any source
_STATUS_ROWS_TEXT = "has_in_progress"
_CO_MEMBERS_TEXT = "recipient.uid <> owner.uid"
#: the title the records volume's Interactions carry, by which the module removes them
_RECORDS = f"{MARK} record"


@dataclass(frozen=True)
class Door:
    """A page, fragment, or backend read a door sends: how it is opened, and whether its
    statements write (profiled in a write transaction that is rolled back)."""

    open: Callable[[World], Awaitable[list[SentStatement]]]
    write: bool = False


def _page(who: str, path: str, *, hx: bool = False, **params: str) -> Door:
    async def opened(w: World) -> list[SentStatement]:
        resolved = {key: _resolve(w, value) for key, value in params.items()}
        headers = {"HX-Request": "true"} if hx else None
        response, sent = await statements_sent_by(
            partial(w.clients[who].get, _resolve(w, path), params=resolved or None, headers=headers)
        )
        assert response.status_code == 200, (who, path, response.text[:300])
        return sent

    return Door(opened)


def _resolve(w: World, value: str) -> str:
    """``{R13}`` names a revision, ``{S1/EX1}`` an entry, ``{EX1}`` an exercise."""
    names = {**w.revisions, **w.entries, "EX1": CAST.ex1, "STEP": CAST.step}

    def named(match: re.Match[str]) -> str:
        return names[match.group(1)]

    return re.sub(r"\{([^}]+)\}", named, value)


def _backend_read(read: Callable[[World], Awaitable[object]]) -> Door:
    async def opened(w: World) -> list[SentStatement]:
        _, sent = await statements_sent_by(partial(read, w))
        return sent

    return Door(opened)


async def _count(w: World) -> Result[int]:
    return await w.services.user_entry.backend.count_entries_for_exercise(UIDS["S1"], CAST.ex1)


async def _first(w: World) -> Result[Neo4jProperties | None]:
    return await w.services.user_entry.backend.get_first_entry_for_exercise(UIDS["S1"], CAST.ex1)


def _interaction_lookup(entry: str | None) -> Door:
    """The statement ``record_result`` sends, captured unsent (the backend answers no row), for
    an entry with a record, or for a uid no node holds."""

    async def opened(w: World) -> list[SentStatement]:
        service = w.services.interaction_service
        backend = service.backend
        sent: list[SentStatement] = []
        original = backend.execute_query

        async def execute_query(
            query: str,
            params: dict[str, Any] | None = None,  # boundary: the backend's own parameter type
        ) -> Result[list[dict[str, Any]]]:  # boundary: the backend's own row type
            if "_sg_lock" in query and not sent:
                sent.append((query, dict(params or {})))
                return Result.ok([])
            return await original(query, params)

        uid = w.entries[entry] if entry else f"ue_{uuid4().hex[:16]}"
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(backend, "execute_query", execute_query)
            await service.record_result(uid, InteractionResult.REPORT_GENERATED)
        assert len(sent) == 1, sent
        return sent

    return Door(opened, write=True)


#: Every door that sends a read of the three.
DOORS: dict[str, Door] = {
    "the step page's exercises, Sam (turn-ins, revisions)": _page("S1", "/learning-loop/ps/{STEP}/exercises"),
    "the step page's exercises, Uma (a draft only)": _page("S11", "/learning-loop/ps/{STEP}/exercises"),
    "the step page's exercises, Kim (not on the step)": _page("X", "/learning-loop/ps/{STEP}/exercises"),
    "the step page's exercises, the teacher": _page("T", "/learning-loop/ps/{STEP}/exercises"),
    "the enrolled list, Sam": _page("S1", "/library/exercises", hx=True),
    "the enrolled list, Uma": _page("S11", "/library/exercises", hx=True),
    "the Submit page, an exercise": _page("S1", "/submissions/submit", exercise_uid="{EX1}"),
    "the Submit page, a revision": _page("S1", "/submissions/submit", exercise_uid="{R13}"),
    "the Submit page, no target": _page("S1", "/submissions/submit"),
    "the Submit page, Kim": _page("X", "/submissions/submit"),
    "the share panel": _page("S1", "/gradebook/{S1/EX1}/share-panel"),
    "the learner's turn-in count": _backend_read(_count),
    "the learner's first turn-in": _backend_read(_first),
    "the interaction lookup, an entry with a record": _interaction_lookup("S1/EX1"),
    "the interaction lookup, an entry with none": _interaction_lookup(None),
}  # fmt: skip


def _scan(label: str) -> SentStatement:
    """A read of every node under ``label``, by a test no index can answer."""
    return (f"MATCH (n:{label}) WHERE n.uid + '#' = $t RETURN count(n) AS n", {"t": "-"})


#: A statement per volume that scans what the volume adds.
_CONTROLS: dict[str, SentStatement] = {
    "same exercise": _scan("UserEntry"),
    "other exercise": _scan("UserEntry"),
    "users": _scan("User"),
    "default group": _scan("User"),
    "co-member's work": _scan("Task"),
    "other user's work": _scan("Task"),
    "records": _scan("Interaction"),
}


@dataclass
class Costs:
    doors: dict[str, dict[str, Measured]]
    controls: dict[str, tuple[Profile, Profile, Profile]]
    plans: dict[str, list[Any]]  # boundary: the driver's profiled plan trees, per door


async def _profile_all(
    driver: AsyncDriver, sent: dict[str, list[SentStatement]]
) -> tuple[dict[str, list[Profile]], dict[str, Profile]]:
    async with driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    doors = {
        name: [await profile(driver, s, p, write=DOORS[name].write) for s, p in statements]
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
    """What the world adds beside the exercise world: the default group, and the users in no
    group of anyone's (the idle ones and each step of the two user volumes)."""

    default: str
    users: list[str]


async def _volume(w: World, name: str, step: str, extra: Seeded) -> None:
    driver = w.driver
    if name in ("same exercise", "other exercise"):
        exercise = CAST.ex1 if name == "same exercise" else CAST.ex2
        for i in range(STEP):
            await w.hand_in("S10", exercise, f"S10/{name}-{step}-{i}", from_step=True)
    elif name in ("users", "default group"):
        users = [seed_user_uid(f"{MARK}{name.split()[0]}{step}{i}") for i in range(STEP)]
        extra.users += users
        await run(driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=users)
        if name == "default group":
            for uid in users:
                joined = await w.services.groups.backend.ensure_group_member(
                    uid, extra.default, "2026-01-01T00:00:00+00:00"
                )
                assert joined.is_ok, joined
    elif name in ("co-member's work", "other user's work"):
        who = "S2" if name == "co-member's work" else "S10"
        for i in range(STEP):
            made = await w.clients[who].post(
                "/api/tasks/create", json={"title": f"{MARK} {name} {step} {i}"}
            )
            assert made.status_code == 201, made.text
    elif name == "records":
        # Zed's records of turn-ins on another exercise, each of an entry no node holds
        await run(
            driver,
            """
            UNWIND range(1, $n) AS k
            CREATE (i:Entity:Interaction {
                uid: 'ia_' + substring(replace(randomUUID(), '-', ''), 0, 16),
                title: $title, entity_type: 'interaction', user_uid: $owner,
                interaction_type: 'exercise_submission', target_uid: $exercise,
                source_entity_uid: 'ue_' + substring(replace(randomUUID(), '-', ''), 0, 16),
                result_status: 'pending', status: 'active',
                created_at: datetime(), updated_at: datetime()})
            """,
            n=STEP, owner=UIDS["S10"], exercise=CAST.ex2, title=_RECORDS,
        )  # fmt: skip
    else:
        raise AssertionError(name)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[tuple[World, Seeded]]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        created = await w.clients["T"].post("/api/groups/create", json={"name": f"{MARK} class"})
        assert created.status_code == 201, created.text
        group = str(created.json()["uid"])
        groups = w.services.groups.backend
        made = await groups.get_or_create_default_group(UIDS["T2"], "2026-01-01T00:00:00+00:00")
        assert made.is_ok, made
        default = str(made.value[0]["group_uid"])
        idle = [seed_user_uid(f"{MARK}idle{i}") for i in range(USERS_OWNING_NOTHING)]
        extra = Seeded(default=default, users=list(idle))
        try:
            for who in ("S1", "S2"):
                added = await w.clients["T"].post(
                    f"/api/groups/{group}/members/add", json={"user_uid": UIDS[who]}
                )
                assert added.status_code == 200, added.text
            for learner in CAST.learners:
                joined = await groups.ensure_group_member(
                    UIDS[learner], default, "2026-01-01T00:00:00+00:00"
                )
                assert joined.is_ok, joined
            await run(
                w.driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=idle
            )
            yield w, extra
        finally:
            await run(
                w.driver,
                "MATCH (u:User) WHERE u.uid IN $users DETACH DELETE u",
                users=extra.users,
            )
            await run(
                w.driver, "MATCH (g:Group) WHERE g.uid IN $g DETACH DELETE g", g=[group, default]
            )
            await run(w.driver, "MATCH (i:Interaction {title: $t}) DETACH DELETE i", t=_RECORDS)


#: the readers of the turn-in read, among the doors
_TURN_IN_READERS = ("S1", "S11", "X", "T")
_OWNED_BY = "MATCH (u:User {uid: $uid}) RETURN COUNT { (u)-[:OWNS]->() } AS n"
_HANDED_ON = "MATCH (x:Entity {uid: $uid}) RETURN COUNT { (x)<-[:FULFILLS_EXERCISE]-() } AS n"


async def _degree(driver: AsyncDriver, cypher: str, uid: str) -> int:
    return int((await run(driver, cypher, uid=uid))[0]["n"])


async def _past_every_readers_own(w: World) -> None:
    """Zed hands in each of the step's exercises until it holds more turn-ins than any reader
    of the turn-in read owns nodes."""
    owned = [await _degree(w.driver, _OWNED_BY, UIDS[who]) for who in _TURN_IN_READERS]
    for exercise in (CAST.ex1, CAST.ex2):
        held = await _degree(w.driver, _HANDED_ON, exercise)
        for i in range(max(owned) + 1 - held):
            await w.hand_in("S10", exercise, f"S10/past-{exercise}-{i}", from_step=True)
        assert await _degree(w.driver, _HANDED_ON, exercise) > max(owned)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def costs(world: tuple[World, Seeded]) -> Costs:
    w, extra = world
    await _past_every_readers_own(w)
    sent = {name: await door.open(w) for name, door in DOORS.items()}
    profiles = [await _profile_all(w.driver, sent)]
    for volume, _ in VOLUMES:
        for step in ("a", "b"):
            await _volume(w, volume, step, extra)
            profiles.append(await _profile_all(w.driver, sent))
    doors: dict[str, dict[str, Measured]] = {name: {} for name in DOORS}
    controls: dict[str, tuple[Profile, Profile, Profile]] = {}
    for k, (volume, _) in enumerate(VOLUMES):
        (b, cb), (a, ca), (m, cm) = profiles[2 * k], profiles[2 * k + 1], profiles[2 * k + 2]
        for name in DOORS:
            doors[name][volume] = Measured(sent[name], b[name], a[name], m[name])
        controls[volume] = (cb[volume], ca[volume], cm[volume])
    plans = {
        name: [await plan_of(w.driver, s, p) for s, p in statements if _TURN_INS_TEXT in s]
        for name, statements in sent.items()
        if not DOORS[name].write
    }
    return Costs(doors=doors, controls=controls, plans=plans)


# ------------------------------------------------------------------ the index


@pytest.mark.asyncio(loop_scope="session")
async def test_the_app_starts_the_graph_with_the_records_source_indexed(
    skuel_app: FastHTMLApp,
) -> None:
    """The app's own startup (the schema manager's domain indexes) gives the graph these tests
    read the index the interaction lookup seeks."""
    indexes = await run(
        skuel_app.state.services.neo4j_driver,
        "SHOW INDEXES YIELD labelsOrTypes, properties, type, state "
        "WHERE labelsOrTypes = ['Interaction'] AND type = 'RANGE' RETURN properties, state",
    )

    keys = {tuple(index["properties"]): index["state"] for index in indexes}
    assert keys.get(("source_entity_uid",)) == "ONLINE", keys


@pytest.mark.parametrize("door", [d for d in DOORS if d.startswith("the interaction lookup")])
def test_the_interaction_lookup_seeks_its_record(costs: Costs, door: str) -> None:
    """The record is found by a seek on its source's index, never by a scan of every record or
    every entity."""
    measured = costs.doors[door]["records"]
    (leaves,) = [cost.leaves for cost in measured.after]

    assert any(
        leaf.startswith("NodeIndexSeek") and "Interaction(source_entity_uid)" in leaf
        for leaf in leaves
    ), leaves
    assert not [leaf for leaf in leaves if leaf.startswith(("NodeByLabelScan", "AllNodesScan"))], (
        leaves
    )


# ------------------------------------------------------------------ the volumes


@pytest.mark.parametrize("volume", [v for v, _ in VOLUMES])
def test_the_volume_is_there_and_the_instrument_sees_a_scan_grow(costs: Costs, volume: str) -> None:
    """The instrument's control: a read that scans what the volume adds (by a property no index
    covers) reads at least one more row for each node it added, after each step."""
    before, after, after_more = (cost.db_hits for cost in costs.controls[volume])

    assert min(after - before, after_more - after) >= STEP, costs.controls[volume]


@pytest.mark.parametrize("volume", [v for v, _ in VOLUMES])
@pytest.mark.parametrize("door", list(DOORS))
def test_a_door_reads_no_more_for_other_peoples_work(costs: Costs, door: str, volume: str) -> None:
    """No statement the door sends reads more after each step of the volume."""
    measured = costs.doors[door][volume]

    assert measured.grew() < STEP // 4, measured.table()


# ------------------------------------------------------------------ the turn-in read's plan


def _operators(plan: Any) -> list[tuple[Any, Any]]:  # boundary: the driver's plan tree
    """Every operator with its parent (None for the root)."""
    out: list[tuple[Any, Any]] = [(plan, None)]  # boundary: the driver's plan tree
    stack = [plan]
    while stack:
        op = stack.pop()
        for child in op.get("children", []):
            out.append((child, op))
            stack.append(child)
    return out


def _kind(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return str(op["operatorType"]).split("@")[0]


def _details(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return re.sub(r"\s+", " ", str(op.get("args", {}).get("Details", "")))


def turn_in_arms(plan: Any) -> list[tuple[str, str]]:  # boundary: the driver's plan tree
    """For each arm's guard in the plan: the comparison it decides by, and the first operator
    above it (where the arm starts). A guard is a filter comparing two degrees read on the
    bound nodes, with nothing under it but its arguments."""
    arms = []
    for op, parent in _operators(plan):
        details = _details(op)
        if _kind(op) != "Filter" or details.count("getDegree(") != 2:
            continue
        below = [_kind(child) for child in op.get("children", [])]
        assert below == ["Argument"], (details, below)
        arms.append((details, f"{_kind(parent)}[{_details(parent)}]"))
    return arms


@pytest.mark.parametrize(
    "door",
    [d for d in DOORS if d.startswith(("the step page", "the enrolled list", "the learner's"))],
)
def test_each_end_is_counted_by_its_degree_and_each_arm_starts_where_it_is_written(
    costs: Costs, door: str
) -> None:
    """The two counts that choose the arm are degree reads on the bound nodes, never an
    expansion; the learner's arm, taken while she owns no more nodes than the exercise holds
    turn-ins, starts by expanding her owned nodes, and the exercise's arm, taken otherwise, by
    expanding its turn-ins."""
    (plan,) = costs.plans[door]
    arms = dict((start, guard) for guard, start in turn_in_arms(plan))
    owned = r"getDegree\(\(\w+\)-\[:OWNS\]->\(\)\)"
    handed = r"getDegree\(\(\w+\)<-\[:FULFILLS_EXERCISE\]-\(\)\)"
    guards = {re.sub(r"\[\(\w+\)", "[(x)", start, count=1): guard for start, guard in arms.items()}

    assert len(arms) == 2, arms
    assert set(guards) == {
        "Expand(All)[(x)-[:OWNS]->(owned)]",
        "Expand(All)[(x)<-[:FULFILLS_EXERCISE]-(handed)]",
    }, arms
    assert re.search(f"{owned} <= {handed}", guards["Expand(All)[(x)-[:OWNS]->(owned)]"]), arms
    assert re.search(
        f"{owned} > {handed}", guards["Expand(All)[(x)<-[:FULFILLS_EXERCISE]-(handed)]"]
    ), arms


@pytest.mark.asyncio(loop_scope="session")
async def test_the_arm_reader_sees_an_expansion_under_a_count(
    costs: Costs, skuel_app: FastHTMLApp
) -> None:
    """The instrument's counter-case: a count the planner cannot answer by a degree (its far
    end carries a label) is an expansion under the comparison, and the reader refuses it."""
    driver = skuel_app.state.services.neo4j_driver
    plan = await plan_of(
        driver,
        "MATCH (u:User {uid: $u}) MATCH (x:Entity {uid: $x}) "
        "WITH u, x WHERE COUNT { (u)-[:OWNS]->(:Task) } <= COUNT { (x)<-[:FULFILLS_EXERCISE]-() } "
        "RETURN u",
        {"u": UIDS["S1"], "x": CAST.ex1},
    )

    assert turn_in_arms(plan) == [], [_details(op) for op, _ in _operators(plan)]


# ------------------------------------------------------------------ what the shapes follow


@dataclass
class Follows:
    #: the learner's turn-in count and her step page's exercises, profiled as other learners
    #: hand in the exercise: (turn-ins on it, db hits of each)
    turn_ins: list[tuple[int, int, int]]
    #: the learner's own owned nodes while they were measured
    owned: int
    #: the list of people, profiled before and after each step of the owner's own tasks
    co_members: tuple[Profile, Profile, Profile]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def follows(costs: Costs, world: tuple[World, Seeded]) -> Follows:
    """Kim, not on the step, with her own owned nodes fixed above the second exercise's
    turn-ins; Zed then hands it in, ten at a time, past her count."""
    w, _ = world
    driver = w.driver
    co_members = [
        s for s in await DOORS["the Submit page, Kim"].open(w) if _CO_MEMBERS_TEXT in s[0]
    ]
    assert len(co_members) == 1, co_members
    (statement, parameters) = co_members[0]
    measured = [await profile(driver, statement, parameters)]
    for batch in ("a", "b"):
        for i in range(STEP):
            made = await w.clients["X"].post(
                "/api/tasks/create", json={"title": f"{MARK} kim {batch} {i}"}
            )
            assert made.status_code == 201, made.text
        measured.append(await profile(driver, statement, parameters))
    # her own count fixed twenty above the exercise's turn-ins
    target = await _degree(driver, _HANDED_ON, CAST.ex2) + 20
    while (owned := await _degree(driver, _OWNED_BY, UIDS["X"])) < target:
        made = await w.clients["X"].post("/api/tasks/create", json={"title": f"{MARK} kim {owned}"})
        assert made.status_code == 201, made.text
    count = await statements_sent_by(
        partial(w.services.user_entry.backend.count_entries_for_exercise, UIDS["X"], CAST.ex2)
    )
    page = await DOORS["the step page's exercises, Kim (not on the step)"].open(w)
    (fragment,) = [s for s in page if _STATUS_ROWS_TEXT in s[0]]
    turn_ins: list[tuple[int, int, int]] = []
    for round_ in range(5):
        if round_:
            for i in range(10):
                await w.hand_in("S10", CAST.ex2, f"S10/follows-{round_}-{i}", from_step=True)
        async with driver.session() as session:
            await (await session.run("CALL db.prepareForReplanning()")).consume()
        handed = await _degree(driver, _HANDED_ON, CAST.ex2)
        counted = await profile(driver, *count[1][0])
        listed = await profile(driver, *fragment)
        turn_ins.append((handed, counted.db_hits, listed.db_hits))
    assert await _degree(driver, _OWNED_BY, UIDS["X"]) == owned
    return Follows(
        turn_ins=turn_ins, owned=owned, co_members=(measured[0], measured[1], measured[2])
    )


def test_the_turn_in_read_follows_other_learners_turn_ins_only_until_they_pass_her_own(
    follows: Follows,
) -> None:
    """With the learner's own owned nodes fixed, the count and her step page's exercises read
    more for each ten turn-ins other learners add while the exercise holds fewer than she owns,
    and no more once it holds more."""
    rows = follows.turn_ins
    below = [row for row in rows if row[0] < follows.owned]
    above = [row for row in rows if row[0] > follows.owned]
    assert len(below) >= 2 and len(above) >= 2, (follows.owned, rows)

    for column in (1, 2):
        rising = [b[column] - a[column] for a, b in pairwise(below)]
        level = [b[column] - a[column] for a, b in pairwise(above)]
        assert min(rising) >= 10, (column, follows.owned, rows)
        assert max(level) < 10 // 4, (column, follows.owned, rows)


def test_the_list_of_people_follows_what_the_owner_herself_owns(follows: Follows) -> None:
    """The list is read from the owner's reach, so it reads at least one more db hit for each
    node she owns: twenty tasks of her own, and twenty more."""
    before, after, after_more = (cost.db_hits for cost in follows.co_members)

    assert min(after - before, after_more - after) >= STEP, follows.co_members
