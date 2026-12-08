"""What the revision rule reads as the student a revision is addressed to owns more
=================================================================================

A revision's state (``build_revision_state``) and its standing (``build_revision_standing``)
are one rule, composed by every reader of it and by the turn-in door's write. Its later-version
arm asks whether the student handed in a later version of the exercise after the revision was
sent; it seeks his entries in the revision's own lineage (its exercise) on the composite it names,
and holds each to his ``OWNS`` edge. This module holds that no
statement composing the rule reads more for the rule as the student owns more that has nothing
to do with the exercise.

The world is the shared exercise world (``_exercise_world_rig``) with EX4 (T's) on the step and
a classroom (T owns a group Sam is a member of, so the teacher's student page reads Sam). Sam
holds R13 of EX1 from T, to do (the chain R1 -> R5 -> R13), and R3 of EX2 from T2, to do.
Each of the seven texts that compose the rule is captured from a door that sends it, ten doors
in all: the ``/search`` card, both Progress choices, the revision page, the report page's box,
the Submit page's refusal read, all as Sam; the Waiting view and the student page, as T; the
pending revisions, from a cold build of Sam's context; and the turn-in statement, captured from
Lee's turn-in against R2 and aimed at Sam's R13 (his uid, R13, an entry uid no node holds), run
in a write transaction rolled back. Each is then planned afresh (``db.prepareForReplanning()``,
``CYPHER replan=force``) and profiled before and after each of two steps in which Sam creates
ten tasks and hands in EX4 ten times, asking no one: twenty nodes he owns, none on EX1's lineage
or EX2's.

What is held:

1. the instrument sees growth: the later-version arm as it read before it was sought (an
   expand from every node the student owns), composed in the same ``EXISTS`` on the same
   world, reads at least one more row for each node a step added, and the reader of plans
   reports its expand from his ``OWNS`` edges;
2. the rule adds no growth: each statement as sent, less the same statement with the rule
   replaced by a constant, reads no more after each step; and the statement as sent reads no
   more, except where a read beside the rule starts from what the student owns
   (``READS_WHAT_HE_OWNS_BESIDE_THE_RULE``);
3. the arm reads flat in the plan: in every source's plan an operator's details name the
   arm's later version (the operator that evaluates the rule as an expression, or one of the
   arm's own), and those operators read no more after each step; where an operator finds a
   later version, it is a seek of the composite the arm names, never a scan, a seek of
   another index or an expand to it from the student's ``OWNS`` edges.

That the hint names a declared index is
``tests/unit/adapters/test_supersede_index_declarations.py``.
A statement grows when it reads more after EACH step, by at least a quarter of the step at both
(``Measured.grew``): two fresh plans of one statement can differ by a constant the volume did
not give.

What the module cannot see: wall time and CPU (db hits only); concurrent writers and lock
waits; an entry whose ``user_uid`` names someone other than its owner, which the arm does not
find (no door writes one: ``user_entry/test_user_entry_doors_name_their_owner.py``); the
planner's choice past the volumes run here, or on another server or the live graph's
statistics; and what a reader costs for the student's own entries on the revision's lineage.

From the first profile to the last the graph also holds twenty users who own nothing (a
planner weighs averages over every user; see ``test_revision_reads_cost.py``).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
import pytest_asyncio
from neo4j import READ_ACCESS, WRITE_ACCESS

from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_standing,
    build_revision_state,
)
from core.models.type_hints import UserUID
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import Measured, Profile, SentStatement, statements_sent_by
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzrevisionrulecost"
CAST = Cast(MARK)
UIDS = CAST.uids

#: what one step of the volume adds to what Sam owns: half tasks, half entries on EX4
STEP = 20
#: users who own nothing, in the graph from the first profile to the last
USERS_OWNING_NOTHING = 20

#: the composite the arm names
LINEAGE_INDEX = "user_entry_user_lineage_revision_idx"
LINEAGE_KEYS = ("UserEntry", ("user_uid", "turn_in_exercise_uid", "turn_in_revision"))

#: the arm's own alias, in every text of the rule
ARM = "later_version"

#: Each source of a statement composing the rule, and the text that composes it there.
COMPOSER_OF = {
    "the card, Sam": "_faceted_row_facts",
    "Progress to do, Sam": "_REVISION_TO_DO",
    "Progress turned in, Sam": "_REVISION_TURNED_IN",
    "the revision page, Sam on R13": "get_revision_standing",
    "the report page's box, Sam on R13's report": "get_revision_standing",
    "the Submit page, Sam on R13": "_TURN_IN_STANDING",
    "the Waiting view, T": "_WAITING_FOR_A_REVISION",
    "the student page, T on Sam": "_WAITING_FOR_A_REVISION",
    "the pending revisions, Sam's cold context": "SUBMISSION_STATS_QUERY",
    "the turn-in, Sam on R13": "_TURN_IN_STANDING",
}

#: The texts that compose the rule, by the function or the module-level name that holds each.
COMPOSERS = (
    "_faceted_row_facts", "get_revision_standing", "_WAITING_FOR_A_REVISION",
    "_REVISION_TO_DO", "_REVISION_TURNED_IN", "SUBMISSION_STATS_QUERY", "_TURN_IN_STANDING",
)  # fmt: skip

#: Statements with reads beside the rule that start from what the student owns: the revision
#: page's standing read (the report page's box sends the same statement), whose exchange gates
#: and last-title fallback read from his ``OWNS`` edges, and the user context's submission
#: statement, which reads every entity he owns for its counts. Held by the rule's own share
#: (assertion 2) and by the plan (assertion 3), not by what the whole statement reads.
READS_WHAT_HE_OWNS_BESIDE_THE_RULE = frozenset(
    {
        "the revision page, Sam on R13",
        "the report page's box, Sam on R13's report",
        "the pending revisions, Sam's cold context",
    }
)

#: The rule's place in a statement, by the alias the arm reads the revision through: the arm's
#: own test of time, which holds however the arm finds a later version.
_ARM_ON = re.compile(r"datetime\(later_version\.created_at\) > datetime\((\w+)\.created_at\)")
#: What the rule is replaced by, to read what the statement reads without it.
_STANDING_TO_DO = "{state: 'to_do', basis: null, entry_uid: null}"
_STATE_TO_DO = "'to_do'"


def without_the_rule(statement: str) -> str:
    """``statement`` with every composition of the rule replaced by the state to do."""
    aliases = set(_ARM_ON.findall(statement))
    assert aliases, statement[:200]
    for alias in aliases:
        statement = statement.replace(build_revision_standing(alias), _STANDING_TO_DO)
        statement = statement.replace(build_revision_state(alias), _STATE_TO_DO)
    assert ARM not in statement, statement
    return statement


#: The later-version arm as it read before it was sought: an expand from every node the
#: student owns. Composed in the same ``EXISTS`` as the rule, for the instrument's control.
_THE_ARM_FROM_EVERYTHING_HE_OWNS = """
    MATCH (r:Entity:RevisedExercise {uid: $revision})
    RETURN EXISTS {
        MATCH (answered_entry:Entity:UserEntry {uid: r.submission_uid})
        MATCH (:User {uid: r.student_uid})-[:OWNS]->(later_version:Entity:UserEntry)
        WHERE later_version.turn_in_exercise_uid = answered_entry.turn_in_exercise_uid
          AND later_version.turn_in_revision > answered_entry.turn_in_revision
          AND datetime(later_version.created_at) > datetime(r.created_at)
    } AS later
"""

#: A read of every node Sam owns, by a test no index can answer: the volume's own control.
_EVERY_NODE_SAM_OWNS: SentStatement = (
    "MATCH (:User {uid: $sam})-[:OWNS]->(n) WHERE n.uid + '#' = $t RETURN count(n) AS n",
    {"sam": UIDS["S1"], "t": "-"},
)


@dataclass(frozen=True)
class Source:
    """One statement that composes the rule, as its door sent it."""

    statement: str
    parameters: dict[str, Any]  # boundary: whatever parameters the door sent
    writes: bool = False


async def _composing(name: str, read: Callable[[], Awaitable[object]]) -> SentStatement:
    """The one statement ``read`` sends that composes the rule."""
    _, sent = await statements_sent_by(read)
    composing = [(text, params) for text, params in sent if ARM in text]
    assert len(composing) == 1, (name, [" ".join(text.split())[:90] for text, _ in sent])
    return composing[0]


async def _get(w: World, who: str, path: str, **params: str) -> object:
    response = await w.clients[who].get(path, params=params or None)
    assert response.status_code == 200, (who, path, response.text[:300])
    return response


def _aimed(value: Any, pairs: dict[str, str]) -> Any:  # boundary: the statement's parameters
    """``value`` with each string of ``pairs`` replaced, through dicts and lists."""
    if isinstance(value, str):
        for old, new in pairs.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, dict):
        return {key: _aimed(item, pairs) for key, item in value.items()}
    if isinstance(value, list):
        return [_aimed(item, pairs) for item in value]
    return value


async def _the_turn_in(w: World) -> Source:
    """The turn-in statement, from Lee's turn-in against R2, aimed at Sam's R13: his uid, R13,
    and an entry uid no node holds."""
    lee, sam, r2, r13 = UIDS["S2"], UIDS["S1"], w.revisions["R2"], w.revisions["R13"]
    entry = ""

    async def turn_in() -> None:
        nonlocal entry
        entry = await w.hand_in("S2", r2, "S2/R2")

    _, sent = await statements_sent_by(turn_in)
    [(text, params)] = [(t, p) for t, p in sent if ARM in t and "_turn_in_lock" in t]
    assert entry, "the turn-in wrote no entry"
    fresh = f"ue_{uuid4().hex[:16]}"
    return Source(text, _aimed(params, {lee: sam, r2: r13, entry: fresh}), writes=True)


async def _sources(w: World) -> dict[str, Source]:
    sam, r13 = UIDS["S1"], w.revisions["R13"]
    report = await w.report_on("S1/R5")
    search = partial(_get, w, "S1", "/search/results", entity_type="revised_exercise", limit="100")

    async def cold_context() -> object:
        await w.services.user.activity.invalidate_context(UserUID(sam), immediate=True)
        return await w.services.user.get_rich_unified_context(UserUID(sam))

    reads: dict[str, Callable[[], Awaitable[object]]] = {
        "the card, Sam": search,
        "Progress to do, Sam": partial(search, revision_state="to_do"),
        "Progress turned in, Sam": partial(search, revision_state="turned_in"),
        "the revision page, Sam on R13": partial(
            _get, w, "S1", "/revised-exercises/detail", uid=r13
        ),
        "the report page's box, Sam on R13's report": partial(
            _get, w, "S1", "/entry-reports/detail", uid=report
        ),
        "the Submit page, Sam on R13": partial(
            _get, w, "S1", "/submissions/submit", exercise_uid=r13
        ),
        "the Waiting view, T": partial(_get, w, "T", "/teaching/queue", view="waiting"),
        "the student page, T on Sam": partial(
            _get, w, "T", f"/teaching/students/{sam}/submissions"
        ),
        "the pending revisions, Sam's cold context": cold_context,
    }
    sources = {"the turn-in, Sam on R13": await _the_turn_in(w)}
    for name, read in reads.items():
        sources[name] = Source(*await _composing(name, read))
    return sources


async def _volume(w: World, step: str) -> None:
    """Sam creates ten tasks and hands in EX4 ten times, asking no one."""
    for i in range(STEP // 2):
        made = await w.clients["S1"].post(
            "/api/tasks/create", json={"title": f"{MARK} task {step} {i}"}
        )
        assert made.status_code == 201, made.text
        await w.hand_in("S1", CAST.ex4, f"S1/EX4-{step}-{i}", review=False)


def _operators(plan: Any) -> list[Any]:  # boundary: the driver's plan tree
    return [plan, *(op for child in plan.get("children", []) for op in _operators(child))]


def _kind(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return str(op["operatorType"]).split("@")[0]


def _details(op: Any) -> str:  # boundary: one operator of the driver's plan tree
    return re.sub(r"\s+", " ", str(op.get("args", {}).get("Details", "")))


async def _profiled(
    driver: AsyncDriver,
    statement: str,
    parameters: dict[str, Any],  # boundary: whatever parameters the read sent
    *,
    write: bool = False,
) -> tuple[Profile, list[Any]]:  # boundary: the plan's operators, as the driver answers them
    """Planned afresh, run under ``PROFILE`` in a transaction rolled back: what it read, and
    every operator of the plan it ran."""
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
class Size:
    """What every statement read at one size of the volume."""

    as_sent: dict[str, Profile]
    without_the_rule: dict[str, Profile]
    plans: dict[str, list[Any]]  # boundary: each source's plan, as operators
    controls: dict[str, Profile]
    control_plan: list[Any]  # boundary: the arm-from-everything control's plan, as operators


async def _size(driver: AsyncDriver, sources: dict[str, Source], revision: str) -> Size:
    async with driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    as_sent: dict[str, Profile] = {}
    plans: dict[str, list[Any]] = {}  # boundary: the driver's plan operators
    without: dict[str, Profile] = {}
    for name, source in sources.items():
        as_sent[name], plans[name] = await _profiled(
            driver, source.statement, source.parameters, write=source.writes
        )
        without[name], _ = await _profiled(
            driver, without_the_rule(source.statement), source.parameters, write=source.writes
        )
    arm, arm_plan = await _profiled(
        driver, _THE_ARM_FROM_EVERYTHING_HE_OWNS, {"revision": revision}
    )
    owned, _ = await _profiled(driver, *_EVERY_NODE_SAM_OWNS)
    return Size(
        as_sent=as_sent,
        without_the_rule=without,
        plans=plans,
        controls={"the arm from everything he owns": arm, "every node Sam owns": owned},
        control_plan=arm_plan,
    )


@dataclass(frozen=True)
class Costs:
    sources: dict[str, Source]
    sizes: tuple[Size, Size, Size]
    index_keys: dict[str, tuple[str, tuple[str, ...]]]

    def measured(self, name: str) -> Measured:
        source = self.sources[name]
        return Measured(
            [(source.statement, source.parameters)],
            *([size.as_sent[name]] for size in self.sizes),
        )

    def rules_share(self, name: str) -> tuple[int, int, int]:
        """As sent, less without the rule, at each size."""
        before, after, after_more = (
            size.as_sent[name].db_hits - size.without_the_rule[name].db_hits for size in self.sizes
        )
        return before, after, after_more


def _grew(before: int, after: int, after_more: int) -> int:
    return min(after - before, after_more - after)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def costs(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Costs]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        idle = [seed_user_uid(f"{MARK}idle{i}") for i in range(USERS_OWNING_NOTHING)]
        created = await w.clients["T"].post("/api/groups/create", json={"name": f"{MARK} class"})
        assert created.status_code == 201, created.text
        classroom = str(created.json()["uid"])
        try:
            added = await w.clients["T"].post(
                f"/api/groups/{classroom}/members/add", json={"user_uid": UIDS["S1"]}
            )
            assert added.status_code == 200, added.text
            await w.add_ex4()
            sources = await _sources(w)
            await run(
                w.driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=idle
            )
            r13 = w.revisions["R13"]
            sizes = [await _size(w.driver, sources, r13)]
            for step in ("a", "b"):
                await _volume(w, step)
                sizes.append(await _size(w.driver, sources, r13))
            index_keys = {
                str(row["name"]): (str(row["labels"][0]), tuple(row["properties"]))
                for row in await run(
                    w.driver,
                    "SHOW INDEXES YIELD name, labelsOrTypes AS labels, properties, state "
                    "WHERE name = $name AND state = 'ONLINE' RETURN name, labels, properties",
                    name=LINEAGE_INDEX,
                )
            }
            yield Costs(
                sources=sources, sizes=(sizes[0], sizes[1], sizes[2]), index_keys=index_keys
            )
        finally:
            await run(w.driver, "MATCH (u:User) WHERE u.uid IN $users DETACH DELETE u", users=idle)
            await run(w.driver, "MATCH (g:Group {uid: $uid}) DETACH DELETE g", uid=classroom)


# ------------------------------------------------------------------ the instrument


def test_the_graph_holds_the_composite_the_arm_names(costs: Costs) -> None:
    """The app's own startup gives the graph the composite, online: the cost below is measured
    on the graph the app runs on."""
    assert costs.index_keys == {LINEAGE_INDEX: LINEAGE_KEYS}, costs.index_keys


@pytest.mark.parametrize("control", ["every node Sam owns", "the arm from everything he owns"])
def test_the_volume_is_there_and_the_instrument_sees_a_read_of_it_grow(
    costs: Costs, control: str
) -> None:
    """The instrument's control: a read of every node Sam owns, and the later-version arm as it
    read from everything he owns, read at least one more row for each node a step added."""
    before, after, after_more = (size.controls[control].db_hits for size in costs.sizes)

    assert _grew(before, after, after_more) >= STEP, (before, after, after_more)


def test_the_turn_in_is_admitted_and_nothing_it_wrote_stays(costs: Costs) -> None:
    """The turn-in statement, aimed at Sam's R13, creates its entry (one row) at every size, and
    each run was rolled back."""
    rows = [size.as_sent["the turn-in, Sam on R13"].rows for size in costs.sizes]

    assert rows == [1, 1, 1], rows


# ------------------------------------------------------------------ the sources


def _composers_in_the_source() -> list[str]:
    """The function, else the module-level name, enclosing each call of a rule builder in the
    app's source trees; the builders' own module composes them for its builders, not a reader."""
    builders = {"build_revision_state", "build_revision_standing", "build_turn_in_standing"}
    found: list[str] = []
    for tree in ("adapters", "core", "ui", "services_bootstrap", "scripts"):
        for path in sorted((_APP / tree).rglob("*.py")):
            text = path.read_text()
            if any(builder in text for builder in builders):
                found.extend(_calls_by_enclosing(ast.parse(text), builders))
    return sorted(name for name in found if name not in builders)


class _EnclosingCalls(ast.NodeVisitor):
    def __init__(self, builders: set[str]) -> None:
        self.builders = builders
        self.enclosing: list[str] = []
        self.found: list[str] = []

    def _enter(self, name: str, node: ast.AST) -> None:
        self.enclosing.append(name)
        self.generic_visit(node)
        self.enclosing.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node.name, node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node.name, node)

    def _assigned(self, target: ast.expr, node: ast.AST) -> None:
        if self.enclosing:
            self.generic_visit(node)
            return
        self._enter(target.id if isinstance(target, ast.Name) else "<module>", node)

    def visit_Assign(self, node: ast.Assign) -> None:
        (target,) = node.targets
        self._assigned(target, node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._assigned(node.target, node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in self.builders:
            self.found.append(self.enclosing[-1] if self.enclosing else "<module>")
        self.generic_visit(node)


def _calls_by_enclosing(module: ast.Module, builders: set[str]) -> list[str]:
    visitor = _EnclosingCalls(builders)
    visitor.visit(module)
    return visitor.found


_APP = Path(__file__).resolve().parents[2]


def test_seven_texts_compose_the_rule() -> None:
    """Each text that composes the rule calls a builder once, in one of the seven the module
    measures."""
    assert _composers_in_the_source() == sorted(COMPOSERS)


def test_every_composer_is_measured_and_each_source_holds_the_rule(costs: Costs) -> None:
    assert sorted(costs.sources) == sorted(COMPOSER_OF)
    assert set(COMPOSER_OF.values()) == set(COMPOSERS)
    assert not [name for name, s in costs.sources.items() if ARM not in s.statement]


# ------------------------------------------------------------------ what the rule reads


@pytest.mark.parametrize("source", list(COMPOSER_OF))
def test_the_rule_reads_no_more_as_he_owns_more(costs: Costs, source: str) -> None:
    """The statement as sent, less the same statement with the rule replaced by the state to
    do, reads no more after each step."""
    share = costs.rules_share(source)

    assert _grew(*share) < STEP // 4, (share, costs.measured(source).table())


@pytest.mark.parametrize(
    "source", [name for name in COMPOSER_OF if name not in READS_WHAT_HE_OWNS_BESIDE_THE_RULE]
)
def test_the_statement_reads_no_more_as_he_owns_more(costs: Costs, source: str) -> None:
    measured = costs.measured(source)

    assert measured.grew() < STEP // 4, measured.table()


# ------------------------------------------------------------------ the plan

#: an operator that finds a later version: a seek or a scan of it, or an expand arriving at it
_FINDS_LATER = re.compile(r"\blater_version:|->\(later_version\)|\(later_version\)<-")
#: a seek of the later version, its label and keys
_LATER_SEEK = re.compile(r"\bINDEX later_version:(\w+)\(([^)]*)\)")
#: the walk the arm must not take: an expand to it from the student's ``OWNS`` edges
_WALKS_TO_LATER = re.compile(r"-\[[^\]]*:OWNS\]->\(later_version\)")
_SCANS = ("NodeByLabelScan", "AllNodesScan", "DirectedRelationshipTypeScan",
          "UndirectedRelationshipTypeScan", "NodeIndexScan")  # fmt: skip


def _names_the_arm(op: Any) -> bool:  # boundary: one operator of the driver's plan tree
    return re.search(rf"\b{ARM}\b", _details(op)) is not None


def _finds_later(op: Any) -> bool:  # boundary: one operator of the driver's plan tree
    kind = _kind(op)
    return (
        kind in ("NodeIndexSeek", *_SCANS) or "Expand" in kind or "IndexSeek" in kind
    ) and _FINDS_LATER.search(_details(op)) is not None


def _wrong_finds(operators: list[Any]) -> list[str]:  # boundary: the plan's operators
    """How the plan finds a later version, where it shows it, and is not to: a seek of anything
    but the composite, a scan, an expand to it from the student's ``OWNS`` edges."""
    wrong: list[str] = []
    for op in (op for op in operators if _finds_later(op)):
        line = f"{_kind(op)}[{_details(op)}]"
        seeks = [
            (label, tuple(key.strip() for key in keys.split(",")))
            for label, keys in _LATER_SEEK.findall(_details(op))
        ]
        if _kind(op) in _SCANS:
            wrong.append(f"scans: {line}")
        elif "IndexSeek" in _kind(op) and seeks != [LINEAGE_KEYS]:
            wrong.append(f"seeks: {line}")
        elif _kind(op).endswith("Expand(All)") and _WALKS_TO_LATER.search(_details(op)):
            wrong.append(f"walks: {line}")
    return wrong


def test_the_arm_s_own_operators_read_no_more_as_he_owns_more(costs: Costs) -> None:
    """Where an operator's details name the arm (the operator that evaluates the rule, or one of
    the arm's own), what those operators read together does not grow after each step."""
    grew = {}
    for name in COMPOSER_OF:
        before, after, after_more = (
            sum(int(op.get("dbHits", 0)) for op in size.plans[name] if _names_the_arm(op))
            for size in costs.sizes
        )
        if _grew(before, after, after_more) >= STEP // 4:
            grew[name] = (before, after, after_more)

    assert not grew, grew


def test_every_plan_names_the_arm_in_an_operator(costs: Costs) -> None:
    """At every size, each source's plan names the arm in an operator's details: no source
    leaves the test above unseen."""
    unnamed = {
        name
        for name in COMPOSER_OF
        for size in costs.sizes
        if not any(_names_the_arm(op) for op in size.plans[name])
    }

    assert not unnamed, unnamed


def test_the_plan_reader_sees_the_walk_in_the_control(costs: Costs) -> None:
    """The control (the arm as it read from everything he owns) is planned as operators: the
    reader of the plans reports its expand to the later version from his ``OWNS`` edges at
    every size, so the test below can fail."""
    found = [_wrong_finds(size.control_plan) for size in costs.sizes]

    assert all(any(line.startswith("walks: ") for line in lines) for lines in found), found


def test_no_plan_finds_a_later_version_by_a_scan_another_index_or_his_owns_edges(
    costs: Costs,
) -> None:
    wrong = {
        name: found
        for name in COMPOSER_OF
        for size in costs.sizes
        if (found := _wrong_finds(size.plans[name]))
    }

    assert not wrong, wrong
