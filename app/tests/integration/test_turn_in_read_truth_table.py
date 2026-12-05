"""A learner's turn-ins read the same from either end
=====================================================

``learner_turn_ins_subquery`` reads a learner's turn-ins on an exercise from her owned nodes
when she owns no more nodes than the exercise holds turn-ins, and from the exercise's turn-ins
otherwise. Its four composers answer the table below in three regimes: every reader owns
FEWER nodes than each of the step's exercises holds turn-ins, EXACTLY AS MANY, and MORE.

- the step page's exercise rows (``get_ps_exercises_with_status``), for every member of the
  world on both of the step's exercises;
- the enrolled list (``get_enrolled_ps_exercises_with_status``), for every learner on the step;
- the learner's turn-in count (``count_entries_for_exercise``) and her first turn-in
  (``get_first_entry_for_exercise``), for every member on both exercises and for five learners
  on a revision (a revision counts as the exercise it revises).

A row is told by the names of what it carries: the newest turn-in and its status, that
turn-in's newest report with an outcome and the outcome, the newest revision answering it,
and the newest draft in progress. The world is the shared exercise world (cases C01 to C23,
``_exercise_world_rig``), and Zed's turn-in on EX2 with a report that has no outcome (a copy
of Bo's AI report with its outcome removed, the shape a journal reflection has). The regimes
are set with nodes no row reads: copies of a real turn-in, owned by a learner who is no
reader, raise what each exercise holds to one figure, ``held``; then copies of a real task
raise what each reader owns to ``held``, then to one more.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from tests.helpers.seed_uids import seed_user_uid
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzturnintruth"
CAST = Cast(MARK)
UIDS = CAST.uids
EXERCISES = {"EX1": CAST.ex1, "EX2": CAST.ex2}
#: every member of the world; the learners are the readers of the enrolled list
READERS = CAST.who
#: (reader, revision): a turn-in count and first turn-in on a revision's target
ON_A_REVISION = (("S1", "R13"), ("S2", "R4"), ("S6", "R9"), ("S7", "R10"), ("T", "R2"))
REGIMES = ("fewer", "equal", "more")
FILLER = seed_user_uid(f"{MARK}filler")

#: (newest turn-in, its status, its newest report with an outcome, the outcome, the newest
#: revision answering it, the newest draft in progress)
type StatusRow = tuple[str | None, str | None, str | None, str | None, str | None, str | None]

#: (reader, exercise) -> the step page's row; the enrolled list draws the same row for a learner
STATUS_ROWS: dict[tuple[str, str], StatusRow] = {
    ("T", "EX1"): ("T/R2", "active", None, None, None, None),
    ("T", "EX2"): (None, None, None, None, None, None),
    ("T2", "EX1"): (None, None, None, None, None, None),
    ("T2", "EX2"): (None, None, None, None, None, None),
    ("S1", "EX1"): ("S1/R5", "revision_requested", "report 1 on S1/R5", "needs_revision", "R13", None),
    ("S1", "EX2"): ("S1/EX2", "revision_requested", "report 1 on S1/EX2", "needs_revision", "R3", None),
    ("S2", "EX1"): ("S2/EX1", "revision_requested", "report 1 on S2/EX1", "needs_revision", "R2", None),
    ("S2", "EX2"): ("S2/R4", "submitted", None, None, None, None),
    ("S3", "EX1"): ("S3/EX1", "completed", "report 1 on S3/EX1", "needs_revision", "R6", None),
    ("S3", "EX2"): (None, None, None, None, None, None),
    ("S4", "EX1"): ("S4/EX1-again", "submitted", None, None, None, None),
    ("S4", "EX2"): (None, None, None, None, None, None),
    ("S5", "EX1"): ("S5/EX1-again", "completed", "report 1 on S5/EX1-again", "approved", None, None),
    ("S5", "EX2"): (None, None, None, None, None, None),
    ("S6", "EX1"): ("S6/R9", "submitted", None, None, None, None),
    ("S6", "EX2"): (None, None, None, None, None, None),
    ("S7", "EX1"): ("S7/R10", "active", None, None, None, None),
    ("S7", "EX2"): (None, None, None, None, None, None),
    ("S8", "EX1"): (None, None, None, None, None, None),
    ("S8", "EX2"): (None, None, None, None, None, None),
    ("S9", "EX1"): (None, None, None, None, None, None),
    ("S9", "EX2"): (None, None, None, None, None, None),
    ("S10", "EX1"): (None, None, None, None, None, None),
    ("S10", "EX2"): ("S10/EX2", "submitted", None, None, None, None),
    ("S11", "EX1"): (None, None, None, None, None, "S11/draft"),
    ("S11", "EX2"): (None, None, None, None, None, None),
    ("S12", "EX1"): ("S12/EX1", "submitted", None, None, None, "S12/draft"),
    ("S12", "EX2"): (None, None, None, None, None, None),
    ("S13", "EX1"): ("S13/EX1", "submitted", "report 1 on S13/EX1", "ai_evaluated", None, None),
    ("S13", "EX2"): (None, None, None, None, None, None),
    ("S14", "EX1"): ("S14/EX1", "completed", "report 1 on S14/EX1", "approved", None, None),
    ("S14", "EX2"): (None, None, None, None, None, None),
    ("S15", "EX1"): ("S15/EX1", "revision_requested", "report 2 on S15/EX1", "needs_revision", "R15", None),
    ("S15", "EX2"): (None, None, None, None, None, None),
    ("S16", "EX1"): ("S16/EX1", "active", None, None, None, None),
    ("S16", "EX2"): (None, None, None, None, None, None),
    ("S17", "EX1"): ("S17/EX1", "submitted", None, None, None, "S17/draft"),
    ("S17", "EX2"): (None, None, None, None, None, None),
    ("S18", "EX1"): ("S18/copy", "submitted", None, None, None, "titled rex draft"),
    ("S18", "EX2"): (None, None, None, None, None, None),
    ("S19", "EX1"): ("S19/EX1", "revision_requested", "report 2 on S19/EX1", "ai_evaluated", "R16", None),
    ("S19", "EX2"): (None, None, None, None, None, None),
    ("X", "EX1"): (None, None, None, None, None, None),
    ("X", "EX2"): (None, None, None, None, None, None),
}  # fmt: skip

#: (reader, exercise or revision) -> (turn-in count, first turn-in)
TURN_IN_COUNTS: dict[tuple[str, str], tuple[int, str | None]] = {
    ("T", "EX1"): (1, "T/R2"),
    ("T", "EX2"): (0, None),
    ("T", "R2"): (1, "T/R2"),
    ("T2", "EX1"): (0, None),
    ("T2", "EX2"): (0, None),
    ("S1", "EX1"): (3, "S1/EX1"),
    ("S1", "EX2"): (1, "S1/EX2"),
    ("S1", "R13"): (3, "S1/EX1"),
    ("S2", "EX1"): (1, "S2/EX1"),
    ("S2", "EX2"): (2, "S2/EX2"),
    ("S2", "R4"): (2, "S2/EX2"),
    ("S3", "EX1"): (1, "S3/EX1"),
    ("S3", "EX2"): (0, None),
    ("S4", "EX1"): (2, "S4/EX1"),
    ("S4", "EX2"): (0, None),
    ("S5", "EX1"): (2, "S5/EX1"),
    ("S5", "EX2"): (0, None),
    ("S6", "EX1"): (2, "S6/EX1"),
    ("S6", "EX2"): (0, None),
    ("S6", "R9"): (2, "S6/EX1"),
    ("S7", "EX1"): (2, "S7/EX1"),
    ("S7", "EX2"): (0, None),
    ("S7", "R10"): (2, "S7/EX1"),
    ("S8", "EX1"): (0, None),
    ("S8", "EX2"): (0, None),
    ("S9", "EX1"): (0, None),
    ("S9", "EX2"): (0, None),
    ("S10", "EX1"): (0, None),
    ("S10", "EX2"): (1, "S10/EX2"),
    ("S11", "EX1"): (0, None),
    ("S11", "EX2"): (0, None),
    ("S12", "EX1"): (1, "S12/EX1"),
    ("S12", "EX2"): (0, None),
    ("S13", "EX1"): (1, "S13/EX1"),
    ("S13", "EX2"): (0, None),
    ("S14", "EX1"): (1, "S14/EX1"),
    ("S14", "EX2"): (0, None),
    ("S15", "EX1"): (1, "S15/EX1"),
    ("S15", "EX2"): (0, None),
    ("S16", "EX1"): (1, "S16/EX1"),
    ("S16", "EX2"): (0, None),
    ("S17", "EX1"): (1, "S17/EX1"),
    ("S17", "EX2"): (0, None),
    ("S18", "EX1"): (1, "S18/copy"),
    ("S18", "EX2"): (0, None),
    ("S19", "EX1"): (1, "S19/EX1"),
    ("S19", "EX2"): (0, None),
    ("X", "EX1"): (0, None),
    ("X", "EX2"): (0, None),
}  # fmt: skip


async def _degree(w: World, cypher: str, uid: str) -> int:
    return int((await run(w.driver, cypher, uid=uid))[0]["n"])


async def _owned(w: World, who: str) -> int:
    return await _degree(
        w, "MATCH (u:User {uid: $uid}) RETURN COUNT { (u)-[:OWNS]->() } AS n", UIDS[who]
    )


async def _held(w: World, exercise: str) -> int:
    return await _degree(
        w,
        "MATCH (x:Entity {uid: $uid}) RETURN COUNT { (x)<-[:FULFILLS_EXERCISE]-() } AS n",
        exercise,
    )


async def _copy(w: World, source: str, owners: list[str], to: str | None = None) -> None:
    """Copy the node ``source`` once per uid in ``owners``, each copy owned by that user (and a
    turn-in on ``to``, if given): same labels and properties, its own uid and owner."""
    fulfils = "CREATE (copy)-[:FULFILLS_EXERCISE]->(x)" if to else ""
    rows = await run(
        w.driver,
        f"""
        MATCH (source:Entity {{uid: $source}})
        OPTIONAL MATCH (x:Entity {{uid: $to}})
        UNWIND $owners AS owner_uid
        MATCH (owner:User {{uid: owner_uid}})
        WITH source, x, owner, source {{
            .*,
            uid: split(source.uid, '_')[0] + '_' + substring(replace(randomUUID(), '-', ''), 0, 16),
            user_uid: owner.uid,
            fulfills_exercise_uid: coalesce(x.uid, source.fulfills_exercise_uid)
        }} AS fields
        CALL (source, owner, x, fields) {{
            WITH source, owner, x, fields WHERE source:UserEntry
            CREATE (owner)-[:OWNS]->(copy:Entity:UserEntry)
            SET copy = fields
            {fulfils}
            RETURN copy
          UNION
            WITH source, owner, fields WHERE source:Task
            CREATE (owner)-[:OWNS]->(copy:Entity:Task)
            SET copy = fields {{.*, fulfills_exercise_uid: null}}
            RETURN copy
        }}
        RETURN count(copy) AS n
        """,
        source=source, owners=owners, to=to,
    )  # fmt: skip
    assert rows[0]["n"] == len(owners), (rows, len(owners))


async def _report_without_an_outcome(w: World, *, on: str, like: str) -> None:
    """A report on the entry ``on``, owned by its learner: a copy of the newest report on
    ``like``, with no outcome."""
    rows = await run(
        w.driver,
        """
        MATCH (source:Entity:EntryReport)-[:REPORT_FOR]->(:Entity {uid: $like})
        WITH source ORDER BY source.created_at DESC LIMIT 1
        MATCH (learner:User)-[:OWNS]->(entry:Entity {uid: $on})
        CREATE (learner)-[:OWNS]->(copy:Entity:EntryReport)-[:REPORT_FOR]->(entry)
        SET copy = source {
            .*,
            uid: split(source.uid, '_')[0] + '_' + substring(replace(randomUUID(), '-', ''), 0, 16),
            user_uid: learner.uid, subject_uid: entry.uid, assessment_outcome: null
        }
        RETURN copy.uid AS uid
        """,
        like=w.entries[like], on=w.entries[on],
    )  # fmt: skip
    assert len(rows) == 1, rows


async def _names(w: World) -> dict[str, str]:
    """Every uid a row may carry, by name: the world's entries and revisions, each report as
    ``report <k> on <entry>`` (k by creation), any other node by its title."""
    names = {uid: name for name, uid in (*w.entries.items(), *w.revisions.items())}
    reports = await run(
        w.driver,
        """
        MATCH (r:Entity:EntryReport)-[:REPORT_FOR]->(e:Entity)
        WHERE e.uid IN $uids
        RETURN r.uid AS uid, e.uid AS entry ORDER BY r.created_at, r.uid
        """,
        uids=list(w.entries.values()),
    )
    seen: Counter[str] = Counter()
    for report in reports:
        seen[report["entry"]] += 1
        names[report["uid"]] = f"report {seen[report['entry']]} on {names[report['entry']]}"
    titled = await run(
        w.driver,
        "MATCH (u:User)-[:OWNS]->(n:Entity:UserEntry) WHERE u.uid IN $users RETURN n.uid AS uid, n.title AS title",
        users=list(UIDS.values()),
    )
    for node in titled:
        names.setdefault(node["uid"], f"titled {node['title']}")
    return names


def _status_row(row: dict[str, Any], names: dict[str, str]) -> StatusRow:  # boundary: a raw row
    def named(uid: object) -> str | None:
        return None if uid is None else names.get(str(uid), f"unnamed {uid}")

    assert row["has_submission"] is (row["submission_uid"] is not None), row
    assert row["has_report"] is (row["report_uid"] is not None), row
    assert row["has_in_progress"] is (row["in_progress_uid"] is not None), row
    return (
        named(row["submission_uid"]),
        row["submission_status"],
        named(row["report_uid"]),
        row["report_outcome"],
        named(row["revision_uid"]),
        named(row["in_progress_uid"]),
    )


@dataclass(frozen=True)
class Observed:
    """What the four composers answer in one regime, by name, with what each reader owns and
    each exercise holds."""

    step: dict[tuple[str, str], StatusRow]
    enrolled: dict[tuple[str, str], StatusRow]
    counts: dict[tuple[str, str], tuple[int, str | None]]
    owned: dict[str, int]
    held: dict[str, int]


async def _observe(w: World) -> Observed:
    """What the four composers answer, by name."""
    names = await _names(w)
    exercises = w.services.exercises.backend
    entries = w.services.user_entry.backend
    by_uid = {uid: name for name, uid in EXERCISES.items()}
    step: dict[tuple[str, str], StatusRow] = {}
    enrolled: dict[tuple[str, str], StatusRow] = {}
    counts: dict[tuple[str, str], tuple[int, str | None]] = {}
    for who in READERS:
        rows = await exercises.get_ps_exercises_with_status(CAST.step, UIDS[who])
        assert rows.is_ok, rows
        for row in rows.value:
            step[(who, by_uid[row["exercise"]["uid"]])] = _status_row(row, names)
        listed = await exercises.get_enrolled_ps_exercises_with_status(UIDS[who])
        assert listed.is_ok, listed
        for row in listed.value:
            enrolled[(who, by_uid[row["exercise"]["uid"]])] = _status_row(row, names)
        targets = [*EXERCISES.items(), *((r, w.revisions[r]) for x, r in ON_A_REVISION if x == who)]
        for name, uid in targets:
            counted = await entries.count_entries_for_exercise(UIDS[who], uid)
            first = await entries.get_first_entry_for_exercise(UIDS[who], uid)
            assert counted.is_ok and first.is_ok, (counted, first)
            counts[(who, name)] = (
                counted.value,
                None if first.value is None else names.get(first.value["uid"], "unnamed"),
            )
    return Observed(
        step=step,
        enrolled=enrolled,
        counts=counts,
        owned={who: await _owned(w, who) for who in READERS},
        held={x: await _held(w, uid) for x, uid in EXERCISES.items()},
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def regimes(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[dict[str, Observed]]:
    """The world observed in each regime, with what each reader owned and each exercise held."""
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        await run(w.driver, "CREATE (:User {uid: $uid, title: $uid})", uid=FILLER)
        try:
            await w.hand_in("S10", CAST.ex2, "S10/EX2", from_step=True)
            await _report_without_an_outcome(w, on="S10/EX2", like="S13/EX1")
            made = await w.clients["S10"].post("/api/tasks/create", json={"title": f"{MARK} task"})
            assert made.status_code == 201, made.text
            task = str(made.json()["uid"])
            owned = {who: await _owned(w, who) for who in READERS}
            held = max(max(owned.values()) + 1, *[await _held(w, x) for x in EXERCISES.values()])
            for exercise in EXERCISES.values():
                more = held - await _held(w, exercise)
                await _copy(w, w.entries["S16/EX1"], [FILLER] * more, to=exercise)
            observed: dict[str, Observed] = {}
            for regime in REGIMES:
                if regime != "fewer":
                    target = held if regime == "equal" else held + 1
                    owners = [
                        UIDS[who] for who in READERS for _ in range(target - await _owned(w, who))
                    ]
                    await _copy(w, task, owners)
                observed[regime] = await _observe(w)
            yield observed
        finally:
            await run(
                w.driver,
                "MATCH (u:User {uid: $uid}) OPTIONAL MATCH (u)-[:OWNS]->(n) DETACH DELETE u, n",
                uid=FILLER,
            )


@pytest.mark.parametrize("regime", REGIMES)
def test_the_regime_holds_for_every_reader_on_every_exercise(
    regimes: dict[str, Observed], regime: str
) -> None:
    owned, held = regimes[regime].owned, regimes[regime].held
    decide = {"fewer": int.__lt__, "equal": int.__eq__, "more": int.__gt__}[regime]

    assert len(set(held.values())) == 1, held
    assert all(decide(owned[who], count) for who in READERS for count in held.values()), (
        owned,
        held,
    )


@pytest.mark.parametrize("regime", REGIMES)
def test_the_step_page_rows_are_the_table(regimes: dict[str, Observed], regime: str) -> None:
    assert regimes[regime].step == STATUS_ROWS


@pytest.mark.parametrize("regime", REGIMES)
def test_the_enrolled_list_draws_the_step_pages_rows_for_its_learners(
    regimes: dict[str, Observed], regime: str
) -> None:
    expected = {key: row for key, row in STATUS_ROWS.items() if key[0] in CAST.learners}

    assert regimes[regime].enrolled == expected


@pytest.mark.parametrize("regime", REGIMES)
def test_the_turn_in_count_and_first_turn_in_are_the_table(
    regimes: dict[str, Observed], regime: str
) -> None:
    assert regimes[regime].counts == TURN_IN_COUNTS


def test_each_cell_of_the_table_is_once_set_and_once_not() -> None:
    """Every column of the rows is somewhere a name and somewhere none, the count is somewhere
    0, 1 and more, and the first turn-in somewhere none: each regime answers them all."""
    for column in range(6):
        values = {row[column] is None for row in STATUS_ROWS.values()}
        assert values == {True, False}, column
    assert {min(count, 2) for count, _ in TURN_IN_COUNTS.values()} == {0, 1, 2}
    assert {first is None for _, first in TURN_IN_COUNTS.values()} == {True, False}
