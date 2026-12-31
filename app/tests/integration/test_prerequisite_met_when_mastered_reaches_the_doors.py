"""
A prerequisite is met when the learner has mastered it, from the real doors to its readers
==========================================================================================

    met       the learner holds a ``MASTERED`` edge to the required Ku
    not met   anything else: an ``IN_PROGRESS`` edge at any score, no edge, no such Ku

The score on an edge says how well, never whether
(``core/models/pathways/knowledge_standing.py``).

One learner over one curriculum, seeded at the real doors: the writer the report pipeline
calls, the pathways progress door, the Ku page's Understood button and the goal and task
create doors.

    low        a report's mastery scored 0.4                    MASTERED        met
    high       a report's mastery scored 0.95                   MASTERED        met
    unscored   a ``MASTERED`` edge holding no score             MASTERED        met
               (no door writes one)
    both       pathways progress at 0.9, then Understood        both edges      met
    study      pathways progress at 0.9                         IN_PROGRESS     not met
    early      pathways progress at 0.3                         IN_PROGRESS     not met
    none       a Ku the learner holds no edge to                neither         not met
    never      a uid no node holds                              never seen      not met

A cut of the score at 0.7 answers ``low`` and ``study`` the other way round, and at the
standard depth of the user context, where a Ku in study holds no score, it answers
``study`` a third way.

The readers are the prerequisite check under the task, goal and exercise readers, the
daily plan's task read, the two goal doors that carry a readiness, the rows of the
Insights card "What should I learn next?", the prerequisite reading of a pending
revision, the gap analysis on a target step and the staged read of what is blocked.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import dataclasses
import re
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from fasthtml.common import to_xml

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.services.infrastructure.prerequisite_checker import PrerequisiteChecker
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client, write_edge
from tests.integration._app_boot import NEEDS_THE_APP
from ui.insights.hub_cards import render_learn_next_card

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from core.services.user import UserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzpmmmix"
USER = seed_user_uid(MARK)


def ku(name: str) -> str:
    return f"ku.{MARK}.{name}"


def ps(name: str) -> str:
    return f"ps.{MARK}.{name}"


LP = f"lp.{MARK}.m"
EXERCISE = f"ex.{MARK}.essay"

# The table above, in its order. ``never`` is a uid no node holds.
TABLE = ["low", "high", "unscored", "both", "study", "early", "none", "never"]
MET = ["low", "high", "unscored", "both"]
NOT_MET = ["study", "early", "none", "never"]

# step -> the Kus it composes. The learner studies the first two through the path.
STEPS: dict[str, list[str]] = {
    "s-early": ["early"],
    "s-study": ["study", "both"],
    "g-both": ["g-both-k"],
    "g-far": ["g-far-k"],
    "g-done": ["g-done-k"],
    "g-low": ["g-low-k"],
    "g-never": ["g-never-k"],
    "g-target": [],
}
PATH = ["s-early", "s-study"]
# The steps the target step requires, and how the learner stands to each:
#   s-early, s-study   studied through the path                      IN_PROGRESS
#   g-both             its one Ku mastered at 0.9, and an            both edges
#                      IN_PROGRESS edge at 0.5 beside it (no door
#                      leaves both on a step: mastering a step
#                      retires its IN_PROGRESS edge)
#   g-far              an IN_PROGRESS edge at 0.9, written by hand   IN_PROGRESS
#                      (the door that puts a step in study stores
#                      no progress on the edge; a cut of the score
#                      reads this one as completed)
#   g-done             its one Ku mastered at 0.95                   MASTERED
#   g-low              its one Ku mastered at 0.4                    MASTERED
#   g-never            untouched                                     neither
TARGET_REQUIRES = ["s-early", "s-study", "g-both", "g-far", "g-done", "g-low", "g-never"]

# dependent Ku -> its prerequisites
NEEDS: dict[str, list[str]] = {
    # its one prerequisite is mastered at 0.4
    "need-low": ["low"],
    # three of its four are mastered; the fourth is studied to 0.9
    "need-study": ["high", "unscored", "both", "study"],
}
EXERCISE_REQUIRES = ["low", "high", "study", "none"]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        client: httpx.AsyncClient,
        made: dict[str, str],
    ) -> None:
        self.services = services
        self.driver = services.neo4j_driver
        self.client = client
        self.made = made


async def _run(
    driver: Any,  # boundary: the app's driver
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: a record's columns
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _seed_curriculum(driver: Any) -> None:  # boundary: the app's driver
    all_kus = sorted(
        {k for kus in STEPS.values() for k in kus} | (set(TABLE) - {"never"}) | set(NEEDS)
    )
    for label, entity_type, uids in (
        ("Ku", "ku", [ku(k) for k in all_kus]),
        ("PathStep", "path_step", [ps(s) for s in STEPS]),
        ("LearningPath", "learning_path", [LP]),
        ("Exercise", "exercise", [EXERCISE]),
    ):
        await _run(
            driver,
            f"""
            UNWIND $uids AS uid
            CREATE (:Entity:{label} {{uid: uid, entity_type: $entity_type, title: uid,
                                     status: 'active', publication_state: 'published',
                                     created_at: datetime(), updated_at: datetime()}})
            """,
            uids=uids,
            entity_type=entity_type,
        )
    for step, kus in STEPS.items():
        for k in kus:
            await write_edge(driver, ps(step), "USES_KU", ku(k))
    for sequence, step in enumerate(PATH):
        await write_edge(driver, LP, "HAS_STEP", ps(step), {"sequence": sequence})
    for dependent, prerequisites in NEEDS.items():
        for prerequisite in prerequisites:
            await write_edge(
                driver, ku(dependent), "REQUIRES_KNOWLEDGE", ku(prerequisite), {"confidence": 1.0}
            )
    for step in TARGET_REQUIRES:
        await write_edge(
            driver, ps("g-target"), "REQUIRES_KNOWLEDGE", ps(step), {"confidence": 1.0}
        )
    for k in EXERCISE_REQUIRES:
        await write_edge(driver, EXERCISE, "REQUIRES_KNOWLEDGE", ku(k), {"confidence": 1.0})


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(signed_in_client(skuel_app, USER, MARK))
        # after the client: it removes every node carrying its mark as it opens
        await _seed_curriculum(driver)

        async def progress(step: str, level: float) -> None:
            started = await client.post(
                f"/explore/ps/{ps(step)}/progress", data={"state": "learning"}
            )
            assert started.status_code == 200, (step, started.text[:300])
            progressed = await client.post(
                "/api/pathways/progress",
                json={"step_uid": ps(step), "mastery_level": level, "completed": False},
            )
            assert progressed.status_code == 201, (step, progressed.text[:300])

        async def reported(name: str, score: float) -> None:
            # The writer a report's mastery goes through, called as the pipeline calls it.
            written = await services.ps.mastery.mark_mastered(USER, ku(name), score, "ku_approval")
            assert written.is_ok, written

        enrolled = await client.post(f"/api/pathways/enroll/{LP}")
        assert enrolled.status_code == 200, enrolled.text[:300]
        await progress("s-early", 0.3)
        await progress("s-study", 0.9)
        understood = await client.post(f"/api/ku/{ku('both')}/mark-understood")
        assert understood.status_code == 200, understood.text[:300]
        # Seed a legacy IN_PROGRESS edge beside MASTERED (mark-understood retires it)
        # so the two-edge case stays pinned for pre-existing graphs.
        await _run(
            driver,
            "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku}) "
            "CREATE (u)-[:IN_PROGRESS {progress: 0.9}]->(k)",
            user=USER,
            ku=ku("both"),
        )
        await reported("low", 0.4)
        await reported("high", 0.95)
        await reported("g-both-k", 0.9)
        await reported("g-done-k", 0.95)
        await reported("g-low-k", 0.4)
        await _run(
            driver,
            "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku}) CREATE (u)-[:MASTERED]->(k)",
            user=USER,
            ku=ku("unscored"),
        )
        for step, level in (("g-both", 0.5), ("g-far", 0.9)):
            await _run(
                driver,
                """
                MATCH (u:User {uid: $user}), (s:PathStep {uid: $step})
                CREATE (u)-[:IN_PROGRESS {progress: $level}]->(s)
                """,
                user=USER,
                step=ps(step),
                level=level,
            )

        made: dict[str, str] = {}
        made["t-free"] = await create(client, "tasks", f"{MARK} t-free")
        made["t-app-low"] = await create(
            client, "tasks", f"{MARK} t-app-low", applies_knowledge_uids=[ku("low")]
        )
        made["t-app-study"] = await create(
            client, "tasks", f"{MARK} t-app-study", applies_knowledge_uids=[ku("study")]
        )
        # three tasks that wait on an unfinished task: two require one Ku each, the third
        # one Ku mastered and one in study
        made["t-first"] = await create(client, "tasks", f"{MARK} t-first")
        made["t-waits-low"] = await create(
            client, "tasks", f"{MARK} t-waits-low", prerequisite_knowledge_uids=[ku("low")]
        )
        made["t-waits-study"] = await create(
            client, "tasks", f"{MARK} t-waits-study", prerequisite_knowledge_uids=[ku("study")]
        )
        made["t-waits-mixed"] = await create(
            client,
            "tasks",
            f"{MARK} t-waits-mixed",
            prerequisite_knowledge_uids=[ku("low"), ku("study")],
        )
        for name in ("t-waits-low", "t-waits-study", "t-waits-mixed"):
            await write_edge(driver, made[name], "DEPENDS_ON", made["t-first"], {"confidence": 1.0})
        made["g-three"] = await create(
            client,
            "goals",
            f"{MARK} g-three",
            required_knowledge_uids=[ku("low"), ku("study"), ku("none")],
        )
        made["g-met"] = await create(
            client,
            "goals",
            f"{MARK} g-met",
            required_knowledge_uids=[ku("low"), ku("unscored")],
        )
        made["g-unmet"] = await create(
            client, "goals", f"{MARK} g-unmet", required_knowledge_uids=[ku("study")]
        )
        await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
        await services.user.activity.invalidate_context(USER, immediate=True)

        yield Env(services, client, made)


async def _standard(env: Env) -> UserContext:
    built = await env.services.context.context_builder.build(USER)
    assert built.is_ok, built
    return built.value


async def _rich(env: Env) -> UserContext:
    built = await env.services.context.context_builder.build_rich(USER)
    assert built.is_ok, built
    return built.value


def _kus(names: list[str]) -> list[str]:
    return [ku(name) for name in names]


# --------------------------------------------------------------------------------------
# what the doors left
# --------------------------------------------------------------------------------------


async def test_the_doors_left_the_edges_the_table_needs(env: Env) -> None:
    rows = await _run(
        env.driver,
        """
        MATCH (u:User {uid: $user})-[r:MASTERED|IN_PROGRESS]->(n:Entity)
        WHERE n.entity_type IN ['ku', 'path_step']
        RETURN n.uid AS uid, type(r) AS edge, r.mastery_score AS mastery_score,
               r.progress AS progress
        """,
        user=USER,
    )
    held: dict[str, dict[str, dict[str, Any]]] = {}  # boundary: raw edge properties
    for row in rows:
        held.setdefault(row["uid"], {})[row["edge"]] = row

    assert set(held[ku("low")]) == {"MASTERED"}
    assert held[ku("low")]["MASTERED"]["mastery_score"] == 0.4
    assert set(held[ku("high")]) == {"MASTERED"}
    assert held[ku("high")]["MASTERED"]["mastery_score"] == 0.95
    assert set(held[ku("unscored")]) == {"MASTERED"}
    assert held[ku("unscored")]["MASTERED"]["mastery_score"] is None
    assert set(held[ku("both")]) == {"MASTERED", "IN_PROGRESS"}
    assert held[ku("both")]["MASTERED"]["mastery_score"] == 0.7
    assert held[ku("both")]["IN_PROGRESS"]["progress"] == 0.9
    assert set(held[ku("study")]) == {"IN_PROGRESS"}
    assert held[ku("study")]["IN_PROGRESS"]["progress"] == 0.9
    assert set(held[ku("early")]) == {"IN_PROGRESS"}
    assert held[ku("early")]["IN_PROGRESS"]["progress"] == 0.3
    assert ku("none") not in held
    assert ku("never") not in held
    never = await _run(env.driver, "MATCH (n {uid: $uid}) RETURN n.uid AS uid", uid=ku("never"))
    assert never == []

    # the steps the target requires
    assert set(held[ps("s-early")]) == {"IN_PROGRESS"}
    assert set(held[ps("s-study")]) == {"IN_PROGRESS"}
    assert set(held[ps("g-both")]) == {"MASTERED", "IN_PROGRESS"}
    assert held[ps("g-both")]["IN_PROGRESS"]["progress"] == 0.5
    assert set(held[ps("g-far")]) == {"IN_PROGRESS"}
    assert held[ps("g-far")]["IN_PROGRESS"]["progress"] == 0.9
    assert set(held[ps("g-done")]) == {"MASTERED"}
    assert set(held[ps("g-low")]) == {"MASTERED"}
    assert ps("g-never") not in held


async def test_the_context_holds_the_table_at_both_depths(env: Env) -> None:
    """The set the readers ask is the same at both depths; the score map is not."""
    standard, rich = await _standard(env), await _rich(env)
    mine = set(_kus(TABLE))
    for context in (standard, rich):
        assert context.mastered_knowledge_uids & mine == set(_kus(MET))
    # the score a cut at 0.7 would read: under it for a mastered Ku, over it for one in study
    assert rich.knowledge_mastery[ku("low")] == 0.4
    assert rich.knowledge_mastery[ku("study")] == 0.9
    assert ku("study") not in standard.knowledge_mastery


# --------------------------------------------------------------------------------------
# the prerequisite check
# --------------------------------------------------------------------------------------


async def test_the_check_reads_the_edge_and_both_depths_agree(env: Env) -> None:
    standard, rich = await _standard(env), await _rich(env)
    answers = [
        PrerequisiteChecker.check_prerequisites(_kus(TABLE), [], context)
        for context in (standard, rich)
    ]
    assert answers[0] == answers[1]
    answer = answers[1]
    # four of the eight are mastered
    assert answer.score == 4 / 8
    assert answer.is_ready is False
    assert answer.missing_knowledge == tuple(_kus(NOT_MET))
    # the first three, and no score in the reason
    assert answer.blocking_reasons == (
        f"Missing knowledge: {ku('study')}",
        f"Missing knowledge: {ku('early')}",
        f"Missing knowledge: {ku('none')}",
    )


@pytest.mark.parametrize(("name", "met"), [(n, True) for n in MET] + [(n, False) for n in NOT_MET])
async def test_each_row_of_the_table_at_both_depths(env: Env, name: str, met: bool) -> None:
    for context in (await _standard(env), await _rich(env)):
        answer = PrerequisiteChecker.check_prerequisites([ku(name)], [], context)
        assert answer.score == (1.0 if met else 0.0)
        assert answer.missing_knowledge == (() if met else (ku(name),))


# --------------------------------------------------------------------------------------
# the daily plan's task read
# --------------------------------------------------------------------------------------


async def test_the_plans_task_read_offers_by_the_edge(env: Env) -> None:
    """The read takes the Kus a task requires as its knowledge prerequisites.

    ``t-app-low`` applies a Ku mastered at 0.4 and ``t-app-study`` one studied to 0.9:
    neither requires a Ku, both are offered. ``t-free`` applies nothing: offered.
    The three ``t-waits`` tasks wait on the unfinished ``t-first``, with one required Ku
    met of one (one of two prerequisites), none of one (none of two) and one of two
    (one of three): each under the share, withheld.
    """
    rich = await _rich(env)
    read = await env.services.tasks.get_actionable_tasks_for_user(rich, limit=50)
    assert read.is_ok, read
    by_uid = {task.uid: task for task in read.value}
    made = env.made
    tasks = {name: uid for name, uid in made.items() if name.startswith("t-")}
    offered = {name for name, uid in tasks.items() if uid in by_uid}
    assert offered == {"t-free", "t-app-low", "t-app-study", "t-first"}

    for name, applied in (("t-app-low", "low"), ("t-app-study", "study")):
        task = by_uid[made[name]]
        assert task.readiness_score == 1.0
        assert task.can_start is True
        assert task.learning_gaps == ()
        assert task.blocking_reasons == ()
        assert task.applies_knowledge == (ku(applied),)

    hub = env.services.context_intelligence.create(rich)
    plan = await hub.get_ready_to_work_on_today(respect_capacity=False)
    assert plan.is_ok, plan
    # the plan takes three of the four offered, and none of the withheld
    assert len(plan.value.tasks) == 3
    assert set(plan.value.tasks) <= {made[name] for name in offered}


# --------------------------------------------------------------------------------------
# the goal doors
# --------------------------------------------------------------------------------------


def _goal(payload: list[dict[str, Any]], uid: str) -> dict[str, Any]:  # boundary: JSON
    (found,) = [goal for goal in payload if goal["uid"] == uid]
    return found


def _uids(rows: list[dict[str, str]]) -> list[str]:
    return sorted(row["uid"] for row in rows)


@pytest.mark.parametrize(
    "url",
    ["/api/goals/stalled?max_progress=1&limit=10", "/api/goals/achievable?min_progress=0&limit=10"],
)
async def test_a_goal_door_counts_what_the_learner_mastered(env: Env, url: str) -> None:
    """Both doors build the standard depth, where a Ku in study holds no score at all.

    ``g-three`` requires ``low`` (mastered at 0.4), ``study`` and ``none``: one of three
    met, two gaps at two hours each.
    """
    response = await env.client.get(url)
    assert response.status_code == 200, response.text[:300]
    payload = response.json()

    three = _goal(payload, env.made["g-three"])
    assert sorted(three["learning_gaps"]) == [ku("none"), ku("study")]
    knowledge = three["learning_requirements"]["knowledge_requirements"]
    assert _uids(knowledge["mastered_knowledge"]) == [ku("low")]
    assert _uids(knowledge["knowledge_gaps"]) == [ku("none"), ku("study")]
    assert knowledge["total_mastered"] == 1
    assert knowledge["mastery_percentage"] == 1 / 3 * 100
    assert three["learning_requirements"]["learning_paths"]["estimated_learning_time"] == 4
    assert three["learning_requirements"]["learning_analysis"]["ready_to_start"] is False

    met = _goal(payload, env.made["g-met"])
    assert met["learning_gaps"] == []
    assert met["learning_requirements"]["knowledge_requirements"]["mastery_percentage"] == 100.0
    assert met["learning_requirements"]["learning_paths"]["estimated_learning_time"] == 0
    assert met["learning_requirements"]["learning_analysis"]["ready_to_start"] is True

    unmet = _goal(payload, env.made["g-unmet"])
    assert unmet["learning_gaps"] == [ku("study")]
    assert unmet["learning_requirements"]["knowledge_requirements"]["mastery_percentage"] == 0.0
    assert unmet["learning_requirements"]["learning_paths"]["estimated_learning_time"] == 2


async def test_the_stalled_door_carries_the_share_met_as_its_readiness(env: Env) -> None:
    response = await env.client.get("/api/goals/stalled?max_progress=1&limit=10")
    assert response.status_code == 200, response.text[:300]
    payload = response.json()
    assert _goal(payload, env.made["g-three"])["readiness_score"] == 1 / 3
    assert _goal(payload, env.made["g-met"])["readiness_score"] == 1.0
    assert _goal(payload, env.made["g-unmet"])["readiness_score"] == 0.0


async def test_the_stalled_read_agrees_at_both_depths(env: Env) -> None:
    answers = []
    for context in (await _standard(env), await _rich(env)):
        read = await env.services.goals.get_stalled_goals_for_user(context, 1.0, 10)
        assert read.is_ok, read
        answers.append(
            {
                goal.uid: (
                    goal.readiness_score,
                    tuple(sorted(goal.learning_gaps)),
                    goal.is_ready(),
                )
                for goal in read.value
            }
        )
    assert answers[0] == answers[1]
    made = env.made
    assert answers[1][made["g-three"]] == (1 / 3, (ku("none"), ku("study")), False)
    assert answers[1][made["g-met"]] == (1.0, (), True)
    assert answers[1][made["g-unmet"]] == (0.0, (ku("study"),), False)


# --------------------------------------------------------------------------------------
# the Insights card "What should I learn next?"
# --------------------------------------------------------------------------------------


async def test_learn_next_marks_prerequisites_pending_by_the_edge(env: Env) -> None:
    """``need-low``'s one prerequisite is mastered at 0.4: nothing pending.

    ``need-study`` has three of four mastered, enough to be listed, and the fourth
    studied to 0.9: prerequisites pending.
    """
    rich = await _rich(env)
    hub = env.services.context_intelligence.create(rich)
    # past the capacity cut and the card's five rows: this curriculum's two rows
    steps = await hub.get_optimal_next_path_steps(max_steps=80, consider_capacity=False)
    assert steps.is_ok, steps
    by_uid = {step.ku_uid: step for step in steps.value}
    assert by_uid[ku("need-low")].prerequisites_met is True
    assert by_uid[ku("need-study")].prerequisites_met is False

    def card(name: str) -> str:
        html = to_xml(render_learn_next_card([by_uid[ku(name)]]))
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    assert "prerequisites pending" not in card("need-low")
    assert "prerequisites pending" in card("need-study")

    ready = await env.services.ps.get_ready_to_learn_for_user(rich, limit=160)
    assert ready.is_ok, ready
    reasons = {item.uid: item.blocking_reasons for item in ready.value}
    assert reasons[ku("need-low")] == ()
    assert reasons[ku("need-study")] == (f"Missing prerequisite: {ku('study')}",)


# --------------------------------------------------------------------------------------
# a pending revision's prerequisites
# --------------------------------------------------------------------------------------


async def test_a_pending_revision_is_blocked_by_what_is_not_mastered(env: Env) -> None:
    """The exercise requires ``low``, ``high``, ``study`` and ``none``: two of four met.

    The revision is set on the context by hand, pointing at the seeded exercise; the
    prerequisites are read from the graph.
    """
    rich = await _rich(env)
    with_revision = dataclasses.replace(
        rich,
        pending_revised_exercises=[
            {"uid": f"re.{MARK}.r", "title": "revision", "original_exercise_uid": EXERCISE}
        ],
    )
    read = await env.services.exercises.get_pending_revisions_for_user(with_revision)
    assert read.is_ok, read
    (revision,) = read.value
    assert set(revision.blocking_kus) == {ku("study"), ku("none")}
    assert revision.readiness_score == 2 / 4
    assert revision.is_ready is False


# --------------------------------------------------------------------------------------
# the gap analysis on a target step (staged: no route)
# --------------------------------------------------------------------------------------


async def test_the_gap_analysis_sorts_by_the_edge(env: Env) -> None:
    """Of the seven steps the target requires: three mastered (one of them studied too),
    three in study (one of them to 0.9), one untouched. Three of seven are completed."""
    read = await env.services.ps.analyze_knowledge_gaps(ps("g-target"), USER)
    assert read.is_ok, read
    analysis = read.value
    assert analysis["total_prerequisites"] == 7
    assert {row["uid"] for row in analysis["completed"]} == {
        ps("g-both"),
        ps("g-done"),
        ps("g-low"),
    }
    assert {row["uid"]: row["progress"] for row in analysis["in_progress"]} == {
        ps("s-early"): None,
        ps("s-study"): None,
        ps("g-far"): 0.9,
    }
    assert {row["uid"] for row in analysis["gaps"]} == {ps("g-never")}
    assert analysis["readiness_score"] == 3 / 7
    # under a half completed
    assert analysis["status"] == "not_ready"


# --------------------------------------------------------------------------------------
# what is blocked (staged: no caller)
# --------------------------------------------------------------------------------------


async def test_the_staged_blocked_read_reads_the_edge(env: Env) -> None:
    """Each task waits on an unfinished task, which is half of the read's readiness.

    ``t-waits-low`` requires a Ku mastered at 0.4: its knowledge half is met, 0.5, not
    blocked. ``t-waits-study`` requires a Ku studied to 0.9: 0.0, blocked.
    ``t-waits-mixed`` requires both: a quarter, blocked, and its reasons name the Ku in
    study and not the mastered one.
    """
    made = env.made
    answers = []
    for context in (await _standard(env), await _rich(env)):
        read = await env.services.tasks.relationships.get_blocked_for_user(context, limit=20)
        assert read.is_ok, read
        answers.append(
            {
                row["task"].uid: (row["readiness_score"], row["blocking_reasons"])
                for row in read.value
            }
        )
    assert answers[0] == answers[1]
    assert answers[1] == {
        made["t-waits-study"]: (
            0.0,
            [
                f"Requires completion of task: {made['t-first']}",
                f"Requires knowledge mastery: {ku('study')}",
            ],
        ),
        made["t-waits-mixed"]: (
            0.25,
            [
                f"Requires completion of task: {made['t-first']}",
                f"Requires knowledge mastery: {ku('study')}",
            ],
        ),
    }
