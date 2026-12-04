"""A revision is found by its keys, and an exchange's reports and revisions by their edges
=========================================================================================

A revised exercise names the entry it answers (``submission_uid``) and the student it is
addressed to (``student_uid``). The schema manager indexes a revision on both, beside its ``uid``
and its teacher's ``user_uid``, and each read below looks a revision up by one of them with a
seek:

- the entry's newer revision, in the revision's standing (the revision page, both readers, and
  the report page's revision box);
- the teacher's Waiting queue, whose rows each ask whether a revision answers the entry
  (the queue page in its Waiting view, the review-queue API, the teacher's student page);
- the revisions addressed to a student (the student's own list, and the teacher's list for one
  student, which reaches them from the student rather than from everything the teacher owns);
- the user context's pending revisions (its submission statement, sent by a cold context build:
  the next-action door);
- the search scope of a revision, its teacher or its addressee (the search results and the
  unified search).

The exchange thread reaches the reports on the student's entries, and the revisions answering
those reports, from the entries it holds, never by testing every report and every revision on
the platform for membership in its lists.

The world is the shared exercise world (``_exercise_world_rig``), with a classroom: T owns a
group Sam is a member of, so the teacher's student page reads Sam. Each door's statements are
captured once, then planned afresh (``db.prepareForReplanning()``, ``CYPHER replan=force``) and
profiled three times: before, after another teacher (T2) sends forty revisions to another
student (Zed) on another exercise (EX2), and after she sends him forty more. The teacher's list
for one student is profiled the same way around T's own revisions to Zed on EX1, twenty and
twenty more. What a read costs for its own teacher's requests or its own exercise's revisions
is not measured here. Every test here reads the world after both volumes: the module adds them
once.

A statement grows when it reads more after EACH volume, by at least a quarter of the volume's
size at both steps; a door's figure is the most any one of its statements grew that way, so a
statement that got cheaper never hides one that grew. One step is not enough: two fresh plans
of the same statement can differ by a constant the volume did not give, while a read whose
cost follows other people's revisions reads more after every volume. What the rule does not
see: a statement whose plan turns into a growing one only at the last step.

From the first profile to the last the graph also holds twenty users who own nothing. A
planner given a statement it may start from a teacher or from a revision index weighs the
revisions one user owns on average (every revision owned, over every user) against the
revisions one student is addressed to; users who own nothing lower the first, so starting from
the teacher looks cheaper than it is for a teacher who owns every revision she sent. The world
alone (22 users) does not tip it; once the teacher has sent her twenty, six more users tip it
(eight before), and six is what the whole suite's graph holds by this module's turn (users
earlier modules leave). Twenty puts the module, run alone, past that edge on every profile, so
the teacher's list for one student is pinned under the statistics a graph whose users mostly
own no revision gives the planner.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import (
    Profile,
    SentStatement,
    profiles_from_fresh_statistics,
    statements_sent_by,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzrevisionkeys"
CAST = Cast(MARK)

#: revisions another teacher sends another student on another exercise, before each of the two
#: profiles after the first
MORE_REVISIONS = 40
#: revisions the teacher sends another student, before each of the two profiles of the teacher's
#: list for one student after its first
MORE_OF_HER_OWN = 20
#: users who own nothing, in the graph from the first profile to the last (the module docstring)
USERS_OWNING_NOTHING = 20


@dataclass(frozen=True)
class Door:
    """A page, fragment or API a reader opens: who opens it, and how."""

    who: str
    request: Callable[[World], Awaitable[httpx.Response]]


def _get(who: str, path: str, **params: str) -> Door:
    async def opened(w: World) -> httpx.Response:
        resolved = {key: _resolve(w, value) for key, value in params.items()}
        return await w.clients[who].get(_resolve(w, path), params=resolved or None)

    return Door(who, opened)


def _resolve(w: World, value: str) -> str:
    """``{R1}`` names a revision, ``{S1}`` a user and ``{EX1}`` the exercise."""
    names = {**w.revisions, **CAST.uids, "EX1": CAST.ex1}
    return re.sub(r"\{([^}]+)\}", lambda m: names[m.group(1)], value)


def _report_page(who: str, entry: str) -> Door:
    async def opened(w: World) -> httpx.Response:
        report = await w.report_on(entry)
        return await w.clients[who].get("/entry-reports/detail", params={"uid": report})

    return Door(who, opened)


async def _unified(w: World) -> httpx.Response:
    return await w.clients["S1"].post(
        "/api/search/unified", data={"query": MARK, "entity_types": "revised_exercise"}
    )


async def _next_action(w: World) -> httpx.Response:
    await w.services.user.activity.invalidate_context(CAST.uids["S1"], immediate=True)
    return await w.clients["S1"].get("/api/context/next-action")


#: Every door that sends a read of a revision by its keys, or the exchange read.
DOORS: dict[str, Door] = {
    "revision page, the student, a revision to do": _get("S2", "/revised-exercises/detail", uid="{R2}"),
    "revision page, the student, a revision answered": _get("S1", "/revised-exercises/detail", uid="{R1}"),
    "revision page, the teacher, a revision answered": _get("T", "/revised-exercises/detail", uid="{R1}"),
    "revision page, the teacher, a closed revision": _get("T", "/revised-exercises/detail", uid="{R6}"),
    "report page with a revision box": _report_page("S1", "S1/EX1"),
    "the teacher's queue, waiting": _get("T", "/teaching/queue", view="waiting"),
    "the review-queue API, revision requested": _get("T", "/api/teaching/review-queue", status="revision_requested"),
    "the teacher's student page": _get("T", "/teaching/students/{S1}/submissions"),
    "the student's revisions": _get("S1", "/api/revised-exercises/my-revisions"),
    "the next action (a cold user context)": Door("S1", _next_action),
    "search results, revisions": _get("S1", "/search/results", entity_type="revised_exercise"),
    "search results, revisions to do": _get("S1", "/search/results", entity_type="revised_exercise", revision_state="to_do"),
    "unified search, revisions": Door("S1", _unified),
    "the exchange, the student": _get("S1", "/exchange", exercise="{EX1}"),
    "the exchange, the teacher": _get("T", "/exchange", exercise="{EX1}", student="{S1}"),
}  # fmt: skip

#: The teacher's list for one student, measured again after her own revisions to another student.
FOR_STUDENT = _get("T", "/api/revised-exercises/for-student", student_uid="{S1}")

#: The text that names the user context's submission statement, and the exchange read.
_CONTEXT_REVISIONS = "pending_revised_exercises"
_EXCHANGE_READ = "AS exercise_removed"


@dataclass(frozen=True)
class Measured:
    """A door's statements and what each cost before the volume, after it, and after as much
    again."""

    sent: list[SentStatement]
    before: list[Profile]
    after: list[Profile]
    after_more: list[Profile]

    def grew(self) -> int:
        """The most any one statement grew: per statement the smaller of what it read more at
        each step, so it grows only if it reads more after both; then the largest over the
        door's statements, so a statement that reads more is not hidden by another that the
        fresh plan made cheaper."""
        return max(
            min(a.db_hits - b.db_hits, m.db_hits - a.db_hits)
            for b, a, m in zip(self.before, self.after, self.after_more, strict=True)
        )

    def table(self) -> list[tuple[str, int, int, int, tuple[str, ...]]]:
        return [
            (" ".join(text.split())[:90], b.db_hits, a.db_hits, m.db_hits, a.leaves)
            for (text, _), b, a, m in zip(
                self.sent, self.before, self.after, self.after_more, strict=True
            )
        ]


@dataclass
class Costs:
    doors: dict[str, Measured]
    for_student: Measured
    scan_control: tuple[Profile, Profile, Profile]
    revisions: tuple[int, int, int]


async def _more(w: World, teacher: str, exercise: str, count: int, name: str) -> None:
    """Zed hands in ``exercise`` and takes ``count`` revisions from ``teacher``, turning in
    against each."""
    newest = await w.hand_in("S10", exercise, f"S10/{name}-0")
    for i in range(1, count + 1):
        revision = await send_revision(w.driver, w.clients[teacher], newest, f"{MARK} {name} {i}")
        newest = await w.hand_in("S10", revision, f"S10/{name}-{i}")


_SCAN_CONTROL: SentStatement = (
    "MATCH (r:RevisedExercise) WHERE r.revision_number = $n RETURN count(r) AS n",
    {"n": -1},
)


async def _revision_count(w: World) -> int:
    return int((await run(w.driver, "MATCH (r:RevisedExercise) RETURN count(r) AS n"))[0]["n"])


async def _seed_users_owning_nothing(w: World) -> list[str]:
    users: list[str] = [seed_user_uid(f"{MARK}idle{i}") for i in range(USERS_OWNING_NOTHING)]
    await run(w.driver, "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid})", users=users)
    return users


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def costs(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Costs]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        created = await w.clients["T"].post("/api/groups/create", json={"name": f"{MARK} class"})
        assert created.status_code == 201, created.text
        group = str(created.json()["uid"])
        try:
            added = await w.clients["T"].post(
                f"/api/groups/{group}/members/add", json={"user_uid": CAST.uids["S1"]}
            )
            assert added.status_code == 200, added.text
            sent: dict[str, list[SentStatement]] = {}
            for name, door in DOORS.items():
                response, sent[name] = await statements_sent_by(lambda door=door: door.request(w))
                assert response.status_code == 200, (name, response.text[:300])
            _, for_student = await statements_sent_by(lambda: FOR_STUDENT.request(w))
            idle = await _seed_users_owning_nothing(w)
            try:
                counted = [await _revision_count(w)]
                flat = [*(s for statements in sent.values() for s in statements), _SCAN_CONTROL]
                door_profiles = [await profiles_from_fresh_statistics(w.driver, flat)]
                for step in ("ex2", "ex2-more"):
                    await _more(w, "T2", CAST.ex2, MORE_REVISIONS, step)
                    counted.append(await _revision_count(w))
                    door_profiles.append(await profiles_from_fresh_statistics(w.driver, flat))
                student = [await profiles_from_fresh_statistics(w.driver, for_student)]
                for step in ("ex1", "ex1-more"):
                    await _more(w, "T", CAST.ex1, MORE_OF_HER_OWN, step)
                    student.append(await profiles_from_fresh_statistics(w.driver, for_student))
            finally:
                await run(w.driver, "MATCH (u:User) WHERE u.uid IN $users DELETE u", users=idle)
            before, after, after_more = door_profiles
            doors: dict[str, Measured] = {}
            at = 0
            for name, statements in sent.items():
                end = at + len(statements)
                doors[name] = Measured(
                    statements, before[at:end], after[at:end], after_more[at:end]
                )
                at = end
            yield Costs(
                doors=doors,
                for_student=Measured(for_student, *student),
                scan_control=(before[-1], after[-1], after_more[-1]),
                revisions=(counted[0], counted[1], counted[2]),
            )
        finally:
            await run(w.driver, "MATCH (g:Group {uid: $uid}) DETACH DELETE g", uid=group)


async def test_the_app_starts_the_graph_with_both_keys_indexed(skuel_app: FastHTMLApp) -> None:
    """The app's own startup (the schema manager's domain indexes) gives the graph these
    tests read its two indexes: the cost below is measured on the graph the app runs on."""
    indexes = await run(
        skuel_app.state.services.neo4j_driver,
        "SHOW INDEXES YIELD labelsOrTypes, properties, type, state "
        "WHERE labelsOrTypes = ['RevisedExercise'] AND type = 'RANGE' "
        "RETURN properties, state",
    )

    keys = {tuple(index["properties"]): index["state"] for index in indexes}
    assert keys[("submission_uid",)] == "ONLINE", keys
    assert keys[("student_uid",)] == "ONLINE", keys


async def test_the_volume_is_there_and_the_instrument_sees_a_scan_grow(costs: Costs) -> None:
    """The instrument's control: forty revisions were added at each step, and a read that scans
    every revision (by a property no index covers) reads at least one more row for each of
    them, after each step."""
    first, second, third = costs.revisions
    assert (second - first, third - second) == (MORE_REVISIONS, MORE_REVISIONS), costs.revisions
    before, after, after_more = (cost.db_hits for cost in costs.scan_control)
    assert min(after - before, after_more - after) >= MORE_REVISIONS, costs.scan_control


@pytest.mark.parametrize("door", list(DOORS))
async def test_a_door_reads_no_more_for_another_teachers_revisions(costs: Costs, door: str) -> None:
    """No statement the door sends reads more after each forty revisions another teacher sends."""
    measured = costs.doors[door]

    assert measured.grew() < MORE_REVISIONS // 4, measured.table()


async def test_the_teachers_list_for_a_student_reads_no_more_for_her_revisions_to_others(
    costs: Costs,
) -> None:
    """Planned among the users who own nothing, the list starts from the student's revisions:
    the twenty, and twenty more, that the teacher sends another student are never read."""
    measured = costs.for_student

    assert measured.grew() < MORE_OF_HER_OWN // 4, measured.table()


def _scans_a_revision(leaf: str) -> bool:
    return leaf.startswith(("NodeByLabelScan", "AllNodesScan")) and "RevisedExercise" in leaf


@pytest.mark.parametrize("door", list(DOORS))
async def test_no_read_of_a_revision_starts_from_every_revision(costs: Costs, door: str) -> None:
    measured = costs.doors[door]
    revision_reads = [i for i, (text, _) in enumerate(measured.sent) if "RevisedExercise" in text]

    assert revision_reads, "the door sent no read of a revision"
    for i in revision_reads:
        leaves = measured.after[i].leaves
        assert not [leaf for leaf in leaves if _scans_a_revision(leaf)], measured.table()[i]


@pytest.mark.parametrize("door", ["the exchange, the student", "the exchange, the teacher"])
async def test_the_exchange_reads_no_label_scan_and_not_every_report(
    costs: Costs, door: str
) -> None:
    measured = costs.doors[door]
    (read,) = [i for i, (text, _) in enumerate(measured.sent) if _EXCHANGE_READ in text]
    leaves = measured.after[read].leaves

    assert not [leaf for leaf in leaves if leaf.startswith(("NodeByLabelScan", "AllNodesScan"))], (
        leaves
    )
    assert not [leaf for leaf in leaves if "(entity_type)" in leaf], leaves


async def test_the_next_action_was_a_cold_context_build(costs: Costs) -> None:
    """The user context's submission statement is the one sent by a cold build: the door was
    opened with the context invalidated, so the pin above measured it."""
    sent = costs.doors["the next action (a cold user context)"].sent

    assert [text for text, _ in sent if _CONTEXT_REVISIONS in text]


async def test_the_instruments_patterns_match_what_they_must(costs: Costs) -> None:
    """The revision-scan pattern catches the control's own scan of every revision, and none of
    the seeks on a revision's index the doors' plans start from."""
    control_leaves = costs.scan_control[1].leaves
    seeks = [
        leaf
        for measured in costs.doors.values()
        for cost in measured.after
        for leaf in cost.leaves
        if leaf.startswith("NodeIndexSeek") and ":RevisedExercise(" in leaf
    ]

    assert [leaf for leaf in control_leaves if _scans_a_revision(leaf)], control_leaves
    assert seeks
    assert not [leaf for leaf in seeks if _scans_a_revision(leaf)], seeks
