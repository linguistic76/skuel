"""
A task's prerequisites are what it requires, from the real doors to the daily plan
==================================================================================

    requires   ``(task)-[:REQUIRES_KNOWLEDGE]->(:Ku)``   a prerequisite, met when mastered
    depends    ``(task)-[:DEPENDS_ON]->(:Task)``         a prerequisite, met when completed
    applies    ``(task)-[:APPLIES_KNOWLEDGE]->``         what the task practises: never a
                                                         prerequisite

The daily plan's task read offers a task at ``PrerequisiteReadiness.SHARE_MET_WHEN_READY``
(0.7) of its prerequisites met.

One learner, standing seeded at the real doors (a report's mastery, pathways progress):

    low, high, done-k   mastered (scores 0.4, 0.95, 0.95)      met
    unscored            a ``MASTERED`` edge holding no score    met
    study               in study, progress 0.9                  not met
    none, need          no edge                                 not met

The learner's tasks, each made at a door that writes the edge:

    task                door          applies   requires                  met   the read
    t-free              create                                            0/0   offered at 1.0
    t-app-none          create        none                                0/0   offered at 1.0
    t-app-low           create        low                                 0/0   offered at 1.0
    t-req-low           create                  low                       1/1   offered at 1.0
    t-req-study         create                  study                     0/1   withheld
    t-req-2of3          create                  low high none             2/3   withheld
    t-req-3of4          create                  low high unscored none    3/4   offered at 0.75
    t-both-none         create        none      none                      0/1   withheld
    t-req-low-and-dep   create                  low, and waits on         1/2   withheld
                                                the open ``t-first``
    t-low-and-done      create                  low, and waits on         2/2   offered at 1.0
                                                the completed ``t-done``
    t-none-and-done     create                  none, and waits on        1/2   withheld
                                                the completed ``t-done``
    t-updated           update                  study low                 1/2   withheld
    t-update-cleared    update                  (``study``, cleared)      0/0   offered at 1.0
    Learn: need         goal → tasks  need                                0/0   offered at 1.0
    Learn: study        goal → tasks  study     none                      0/1   withheld

Two of three is 0.667, under the share; three of four is over it. ``t-for-need`` and
``t-for-study`` each contribute to one of the learner's two goals and require nothing.

States no door writes, seeded by hand, each on a task of its own. The required edge is
read to a Ku the learner can open, at or over the confidence floor (0.7):

    t-hand-lowconf      requires ``none`` at confidence 0.5     not read   offered
    t-hand-atfloor      requires ``none`` at confidence 0.7     read       withheld
    t-hand-draft        requires a Ku in draft                  not read   offered
    t-hand-theirs       requires a Ku another user owns         not read   offered
    t-hand-step-done    requires a step the learner mastered    not read   offered
    t-hand-step-idle    requires a step the learner never met   not read   offered
    t-app-under         applies ``none`` at confidence 0.5      not read   offered
    t-app-over          applies ``none`` at confidence 0.9      read       offered

A second learner, who has mastered nothing, holds two tasks: one applies ``none`` and one
requires it. The daily plan offers the first and not the second.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import dataclasses
import json
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any, Literal

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j import user_context_queries
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client, write_edge
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from core.models.context_types import ContextualTask
    from core.services.user import UserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzztreqmix"
USER = seed_user_uid(MARK)
# The second learner: no mastery, two tasks. Also the owner of the Ku ``theirs``.
PLAN_USER = seed_user_uid(MARK + "plan")


def ku(name: str) -> str:
    return f"ku.{MARK}.{name}"


def ps(name: str) -> str:
    return f"ps.{MARK}.{name}"


LP = f"lp.{MARK}.m"

KUS = ["low", "high", "unscored", "study", "none", "draft", "theirs", "need", "done-k", "idle-k"]
# step -> the Kus it composes
STEPS: dict[str, list[str]] = {"s-study": ["study"], "s-done": ["done-k"], "s-idle": ["idle-k"]}

# task -> the Kus the statement reads as required (by name), for every task the fixture names
REQUIRED: dict[str, list[str]] = {
    "t-free": [],
    "t-app-none": [],
    "t-app-low": [],
    "t-req-low": ["low"],
    "t-req-study": ["study"],
    "t-req-2of3": ["low", "high", "none"],
    "t-req-3of4": ["low", "high", "unscored", "none"],
    "t-both-none": ["none"],
    "t-first": [],
    "t-req-low-and-dep": ["low"],
    "t-low-and-done": ["low"],
    "t-none-and-done": ["none"],
    "t-for-need": [],
    "t-for-study": [],
    "t-updated": ["study", "low"],
    "t-update-cleared": [],
    "learn-need": [],
    "learn-study": ["none"],
    "t-door-draft": [],
    "t-door-theirs": [],
    "t-door-step": [],
    "t-door-never": [],
    "t-hand-lowconf": [],
    "t-hand-atfloor": ["none"],
    "t-hand-draft": [],
    "t-hand-theirs": [],
    "t-hand-step-done": [],
    "t-hand-step-idle": [],
    "t-app-under": [],
    "t-app-over": [],
}
# task -> the Kus the statement reads as applied (by name); every other task applies none
APPLIED: dict[str, list[str]] = {
    "t-app-none": ["none"],
    "t-app-low": ["low"],
    "t-both-none": ["none"],
    "learn-need": ["need"],
    "learn-study": ["study"],
    "t-app-over": ["none"],
}
# The share of prerequisites met, by hand, for each task the read offers.
OFFERED: dict[str, float] = {
    "t-free": 1.0,
    "t-app-none": 1.0,
    "t-app-low": 1.0,
    "t-req-low": 1 / 1,
    "t-req-3of4": 3 / 4,
    "t-first": 1.0,
    "t-low-and-done": 2 / 2,
    "t-for-need": 1.0,
    "t-for-study": 1.0,
    "t-update-cleared": 1.0,
    "learn-need": 1.0,
    "t-door-draft": 1.0,
    "t-door-theirs": 1.0,
    "t-door-step": 1.0,
    "t-door-never": 1.0,
    "t-hand-lowconf": 1.0,
    "t-hand-draft": 1.0,
    "t-hand-theirs": 1.0,
    "t-hand-step-done": 1.0,
    "t-hand-step-idle": 1.0,
    "t-app-under": 1.0,
    "t-app-over": 1.0,
}
# study 0/1; 2of3 2/3; both-none 0/1; low-and-dep 1/2 (the open task); none-and-done 1/2
# (the completed task); updated 1/2; learn-study 0/1; atfloor 0/1
WITHHELD = {
    "t-none-and-done",
    "t-req-study",
    "t-req-2of3",
    "t-both-none",
    "t-req-low-and-dep",
    "t-updated",
    "learn-study",
    "t-hand-atfloor",
}


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        client: httpx.AsyncClient,
        made: dict[str, str],
        plan_made: dict[str, str],
        done_task: str,
        goals: dict[str, str],
    ) -> None:
        self.services = services
        self.driver = services.neo4j_driver
        self.client = client
        self.made = made
        self.plan_made = plan_made
        self.done_task = done_task
        self.goals = goals


async def _run(
    driver: Any,  # boundary: the app's driver
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: a record's columns
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _remove_plan_user(driver: Any) -> None:  # boundary: the app's driver
    await _run(
        driver,
        "MATCH (n) WHERE n.uid = $user OR n.user_uid = $user DETACH DELETE n",
        user=PLAN_USER,
    )


async def _seed_curriculum(driver: Any) -> None:  # boundary: the app's driver
    for label, entity_type, uids in (
        ("Ku", "ku", [ku(k) for k in KUS]),
        ("PathStep", "path_step", [ps(s) for s in STEPS]),
        ("LearningPath", "learning_path", [LP]),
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
    await _run(driver, "MATCH (k {uid: $uid}) SET k.publication_state = 'draft'", uid=ku("draft"))
    await _run(
        driver,
        "MATCH (o:User {uid: $owner}), (k {uid: $uid}) MERGE (o)-[:OWNS]->(k)",
        owner=PLAN_USER,
        uid=ku("theirs"),
    )
    for step, kus in STEPS.items():
        for k in kus:
            await write_edge(driver, ps(step), "USES_KU", ku(k))
    await write_edge(driver, LP, "HAS_STEP", ps("s-study"), {"sequence": 0})
    # ``study`` requires ``none``: the goal → tasks door writes a learning task's required
    # edge from the unmet prerequisites of a Ku the learner holds an edge to.
    for dependent in ("need", "study"):
        await write_edge(
            driver, ku(dependent), "REQUIRES_KNOWLEDGE", ku("none"), {"confidence": 1.0}
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(signed_in_client(skuel_app, USER, MARK))
        await _remove_plan_user(driver)
        stack.push_async_callback(_remove_plan_user, driver)
        await _run(driver, "MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=PLAN_USER)
        # after the client: it removes every node carrying its mark as it opens
        await _seed_curriculum(driver)

        # ---- the learner's standing ----
        enrolled = await client.post(f"/api/pathways/enroll/{LP}")
        assert enrolled.status_code == 200, enrolled.text[:300]
        started = await client.post(
            f"/explore/ps/{ps('s-study')}/progress", data={"state": "learning"}
        )
        assert started.status_code == 200, started.text[:300]
        progressed = await client.post(
            "/api/pathways/progress",
            json={"step_uid": ps("s-study"), "mastery_level": 0.9, "completed": False},
        )
        assert progressed.status_code == 201, progressed.text[:300]
        for name, score in (("low", 0.4), ("high", 0.95), ("done-k", 0.95)):
            # The writer a report's mastery goes through, called as the pipeline calls it.
            written = await services.ps.mastery.mark_mastered(USER, ku(name), score, "ku_approval")
            assert written.is_ok, written
        await _run(
            driver,
            "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku}) CREATE (u)-[:MASTERED]->(k)",
            user=USER,
            ku=ku("unscored"),
        )

        made: dict[str, str] = {}

        async def task(name: str, **fields: Any) -> None:  # boundary: JSON body fields
            made[name] = await create(client, "tasks", f"{MARK} {name}", **fields)

        # ---- the create door ----
        await task("t-free")
        await task("t-app-none", applies_knowledge_uids=[ku("none")])
        await task("t-app-low", applies_knowledge_uids=[ku("low")])
        await task("t-req-low", prerequisite_knowledge_uids=[ku("low")])
        await task("t-req-study", prerequisite_knowledge_uids=[ku("study")])
        await task("t-req-2of3", prerequisite_knowledge_uids=[ku("low"), ku("high"), ku("none")])
        await task(
            "t-req-3of4",
            prerequisite_knowledge_uids=[ku("low"), ku("high"), ku("unscored"), ku("none")],
        )
        await task(
            "t-both-none",
            applies_knowledge_uids=[ku("none")],
            prerequisite_knowledge_uids=[ku("none")],
        )
        await task("t-first")
        await task("t-req-low-and-dep", prerequisite_knowledge_uids=[ku("low")])
        await write_edge(
            driver, made["t-req-low-and-dep"], "DEPENDS_ON", made["t-first"], {"confidence": 1.0}
        )
        # a completed task, and two tasks that wait on it
        done_task = await create(client, "tasks", f"{MARK} t-done")
        completed = await client.post(
            f"/api/tasks/{done_task}/status", data={"status": "completed"}
        )
        assert completed.status_code == 200, completed.text[:300]
        await task("t-low-and-done", prerequisite_knowledge_uids=[ku("low")])
        await task("t-none-and-done", prerequisite_knowledge_uids=[ku("none")])
        for name in ("t-low-and-done", "t-none-and-done"):
            await write_edge(driver, made[name], "DEPENDS_ON", done_task, {"confidence": 1.0})
        # what the create door does not admit as a required Ku: the task is made, no edge
        await task("t-door-draft", prerequisite_knowledge_uids=[ku("draft")])
        await task("t-door-theirs", prerequisite_knowledge_uids=[ku("theirs")])
        await task("t-door-step", prerequisite_knowledge_uids=[ps("s-done")])
        await task("t-door-never", prerequisite_knowledge_uids=[ku("never")])

        # ---- the update door: a replace, and a clear ----
        await task("t-updated")
        replaced = await client.post(
            f"/api/tasks/update?uid={made['t-updated']}",
            json={"prerequisite_knowledge_uids": [ku("study"), ku("low")]},
        )
        assert replaced.status_code == 200, replaced.text[:300]
        await task("t-update-cleared", prerequisite_knowledge_uids=[ku("study")])
        cleared = await client.post(
            f"/api/tasks/update?uid={made['t-update-cleared']}",
            json={"prerequisite_knowledge_uids": []},
        )
        assert cleared.status_code == 200, cleared.text[:300]

        # ---- states no door writes, by hand ----
        for name, edge, target, properties in (
            ("t-hand-lowconf", "REQUIRES_KNOWLEDGE", ku("none"), {"confidence": 0.5}),
            ("t-hand-atfloor", "REQUIRES_KNOWLEDGE", ku("none"), {"confidence": 0.7}),
            ("t-hand-draft", "REQUIRES_KNOWLEDGE", ku("draft"), None),
            ("t-hand-theirs", "REQUIRES_KNOWLEDGE", ku("theirs"), None),
            ("t-hand-step-done", "REQUIRES_KNOWLEDGE", ps("s-done"), None),
            ("t-hand-step-idle", "REQUIRES_KNOWLEDGE", ps("s-idle"), None),
            ("t-app-under", "APPLIES_KNOWLEDGE", ku("none"), {"confidence": 0.5}),
            ("t-app-over", "APPLIES_KNOWLEDGE", ku("none"), {"confidence": 0.9}),
        ):
            await task(name)
            await write_edge(driver, made[name], edge, target, properties)

        # ---- the goal → tasks door: one learning task per Ku the goal requires ----
        goals: dict[str, str] = {}
        for name, required in (("learn-need", "need"), ("learn-study", "study")):
            goal = await create(
                client, "goals", f"{MARK} g-{required}", required_knowledge_uids=[ku(required)]
            )
            await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
            await services.user.activity.invalidate_context(USER, immediate=True)
            generated = await client.post(
                f"/api/context/goal/tasks?goal_uid={goal}", json={"auto_create": True}
            )
            assert generated.status_code == 201, generated.text[:300]
            (learning,) = [
                row["uid"] for row in generated.json() if row["title"] == f"Learn: {ku(required)}"
            ]
            made[name] = learning
            goals[required] = goal
        # a task of the learner's own under each goal
        for required, goal in goals.items():
            await task(f"t-for-{required}", contributes_to_goal_uids=[goal])

        # ---- the second learner: one task applies ``none``, one requires it ----
        switched = await client.get(f"/sign-in/{PLAN_USER}")
        assert switched.status_code == 200
        plan_made = {
            "p-applies": await create(
                client, "tasks", f"{MARK} p-applies", applies_knowledge_uids=[ku("none")]
            ),
            "p-requires": await create(
                client, "tasks", f"{MARK} p-requires", prerequisite_knowledge_uids=[ku("none")]
            ),
        }
        back = await client.get(f"/sign-in/{USER}")
        assert back.status_code == 200

        await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
        for user in (USER, PLAN_USER):
            await services.user.activity.invalidate_context(user, immediate=True)

        yield Env(services, client, made, plan_made, done_task, goals)


async def _rich(env: Env, user: str = USER) -> Any:  # boundary: a RichUserContext
    built = await env.services.context.context_builder.build_rich(user)
    assert built.is_ok, built
    return built.value


async def _standard(env: Env) -> UserContext:
    built = await env.services.context.context_builder.build(USER)
    assert built.is_ok, built
    return built.value


async def _offered(env: Env) -> dict[str, ContextualTask]:
    """The read's answer for the tasks the fixture names, by name."""
    read = await env.services.tasks.get_actionable_tasks_for_user(await _rich(env), limit=200)
    assert read.is_ok, read
    by_uid = {task.uid: task for task in read.value}
    return {name: by_uid[uid] for name, uid in env.made.items() if uid in by_uid}


def _kus(names: list[str]) -> list[str]:
    return sorted(ku(name) for name in names)


def _requirements(
    task: ContextualTask,
    block: Literal["required_knowledge", "mastered_knowledge", "knowledge_gaps"],
) -> list[str]:
    assert task.learning_requirements is not None
    return sorted(row["uid"] for row in task.learning_requirements["knowledge_requirements"][block])


# --------------------------------------------------------------------------------------
# what the doors left
# --------------------------------------------------------------------------------------


async def test_the_doors_left_the_edges_the_table_needs(env: Env) -> None:
    rows = await _run(
        env.driver,
        """
        MATCH (:User {uid: $user})-[:OWNS]->(t:Task)-[r:REQUIRES_KNOWLEDGE|APPLIES_KNOWLEDGE]->(k)
        RETURN t.uid AS task, type(r) AS edge, k.uid AS target
        """,
        user=USER,
    )
    names = {uid: name for name, uid in env.made.items()}
    written: dict[str, set[tuple[str, str]]] = {name: set() for name in env.made}
    for row in rows:
        written[names[row["task"]]].add((row["edge"], row["target"]))

    def requires(*targets: str) -> set[tuple[str, str]]:
        return {("REQUIRES_KNOWLEDGE", target) for target in targets}

    def applies(*targets: str) -> set[tuple[str, str]]:
        return {("APPLIES_KNOWLEDGE", target) for target in targets}

    assert written == {
        "t-free": set(),
        "t-app-none": applies(ku("none")),
        "t-app-low": applies(ku("low")),
        "t-req-low": requires(ku("low")),
        "t-req-study": requires(ku("study")),
        "t-req-2of3": requires(ku("low"), ku("high"), ku("none")),
        "t-req-3of4": requires(ku("low"), ku("high"), ku("unscored"), ku("none")),
        "t-both-none": applies(ku("none")) | requires(ku("none")),
        "t-first": set(),
        "t-req-low-and-dep": requires(ku("low")),
        "t-low-and-done": requires(ku("low")),
        "t-none-and-done": requires(ku("none")),
        "t-for-need": set(),
        "t-for-study": set(),
        # the create door admits a published Ku the learner can open, and nothing else
        "t-door-draft": set(),
        "t-door-theirs": set(),
        "t-door-step": set(),
        "t-door-never": set(),
        # the update door replaces the set, and clears it
        "t-updated": requires(ku("study"), ku("low")),
        "t-update-cleared": set(),
        "t-hand-lowconf": requires(ku("none")),
        "t-hand-atfloor": requires(ku("none")),
        "t-hand-draft": requires(ku("draft")),
        "t-hand-theirs": requires(ku("theirs")),
        "t-hand-step-done": requires(ps("s-done")),
        "t-hand-step-idle": requires(ps("s-idle")),
        "t-app-under": applies(ku("none")),
        "t-app-over": applies(ku("none")),
        # the goal → tasks door: the learner holds an edge to ``study`` and none to ``need``
        "learn-need": applies(ku("need")),
        "learn-study": applies(ku("study")) | requires(ku("none")),
    }


async def test_the_learner_stands_as_the_table_says(env: Env) -> None:
    rich = await _rich(env)
    mine = {ku(name) for name in KUS}
    assert rich.mastered_knowledge_uids & mine == {
        ku("low"),
        ku("high"),
        ku("unscored"),
        ku("done-k"),
    }
    assert rich.in_progress_knowledge_uids & mine == {ku("study")}
    # the step whose one Ku is mastered is mastered too, and a step is no Ku
    held = await _run(
        env.driver,
        "MATCH (:User {uid: $user})-[:MASTERED]->(s:PathStep) RETURN s.uid AS uid",
        user=USER,
    )
    assert [row["uid"] for row in held] == [ps("s-done")]
    assert ps("s-done") not in rich.mastered_knowledge_uids

    other = await _rich(env, PLAN_USER)
    assert other.mastered_knowledge_uids == set()


# --------------------------------------------------------------------------------------
# where the read gets a task's required Kus: its row in the rich context
# --------------------------------------------------------------------------------------


async def test_a_task_row_carries_the_kus_the_task_requires(env: Env) -> None:
    rich = await _rich(env)
    rows = {row["entity"].uid: row["graph_context"] for row in rich.entities_rich["tasks"]}

    required = {
        name: sorted(ref["uid"] for ref in rows[uid]["required_knowledge"])
        for name, uid in env.made.items()
    }
    assert required == {name: _kus(names) for name, names in REQUIRED.items()}
    assert set(REQUIRED) == set(env.made)

    applied = {
        name: sorted(ref["uid"] for ref in rows[uid]["applied_knowledge"])
        for name, uid in env.made.items()
    }
    assert applied == {name: _kus(APPLIED.get(name, [])) for name in env.made}

    # a reference is the Ku's uid and title
    assert rows[env.made["t-req-low"]]["required_knowledge"] == [
        {"uid": ku("low"), "title": ku("low")}
    ]
    # every task row carries the key, the generated check-ins too
    assert all("required_knowledge" in context for context in rows.values())


def _without_the_required_read(statement: str) -> str:
    """The tasks-and-goals statement with the required-knowledge read taken out."""
    start = statement.index("\n// A task's knowledge prerequisites")
    end = statement.index("\n// A task contributes to any number of goals")
    assert start < end
    assert statement[start:end].count("REQUIRES_KNOWLEDGE") == 1
    without = statement[:start] + statement[end:]
    carried = "task_knowledge, task_required,\n"
    key = "             required_knowledge: task_required,\n"
    assert without.count(carried) == 1
    assert without.count(key) == 1
    without = without.replace(carried, "task_knowledge,\n").replace(key, "")
    assert "task_required" not in without
    assert "REQUIRES_KNOWLEDGE]->(treq" not in without
    return without


def _canon(value: Any) -> Any:  # boundary: a statement's result map
    if isinstance(value, dict):
        return {key: _canon(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return sorted(
            (_canon(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True, default=str),
        )
    return value


async def test_the_required_read_changes_nothing_else_the_statement_answers(env: Env) -> None:
    """Task rows, goal rows, ``uids`` and ``progress_counts``: equal with and without it."""
    statement = user_context_queries.TASKS_AND_GOALS_QUERY
    params = user_context_queries.build_mega_query_params(USER)

    (with_read,) = await _run(env.driver, statement, **params)
    (without_read,) = await _run(env.driver, _without_the_required_read(statement), **params)
    built, bare = with_read["result"], without_read["result"]

    assert sorted(built) == sorted(bare)
    assert {"uids", "progress_counts", "entities"} <= set(built)
    for section in built:
        if section != "entities":
            assert _canon(built[section]) == _canon(bare[section]), section
    assert sorted(built["entities"]) == sorted(bare["entities"]) == ["goals", "tasks"]
    assert _canon(built["entities"]["goals"]) == _canon(bare["entities"]["goals"])
    assert len(built["entities"]["goals"]) == 2

    def stripped(rows: list[dict[str, Any]]) -> Any:  # boundary: rich rows
        return _canon(
            [
                {
                    "entity": row["entity"],
                    "graph_context": {
                        key: value
                        for key, value in row["graph_context"].items()
                        if key != "required_knowledge"
                    },
                }
                for row in rows
            ]
        )

    assert all(
        "required_knowledge" not in row["graph_context"] for row in bare["entities"]["tasks"]
    )
    assert stripped(built["entities"]["tasks"]) == _canon(bare["entities"]["tasks"])
    # every task the fixture made, and the check-ins the goal → tasks door made beside them
    assert len(built["entities"]["tasks"]) >= len(env.made)


# --------------------------------------------------------------------------------------
# the daily plan's task read
# --------------------------------------------------------------------------------------


async def test_the_read_offers_a_task_by_what_it_requires(env: Env) -> None:
    offered = await _offered(env)

    assert {name: task.readiness_score for name, task in offered.items()} == OFFERED
    assert not WITHHELD & set(offered)
    assert set(OFFERED) | WITHHELD == set(env.made)
    assert all(task.can_start for task in offered.values())


async def test_what_a_task_applies_never_withholds_it(env: Env) -> None:
    """``t-app-none`` applies a Ku the learner has no edge to, and requires nothing."""
    offered = await _offered(env)

    task = offered["t-app-none"]
    assert task.readiness_score == 1.0
    assert task.can_start is True
    assert task.learning_gaps == ()
    assert task.blocking_reasons == ()
    assert _requirements(task, "required_knowledge") == []
    assert task.dependency_count == 0
    assert task.applies_knowledge == (ku("none"),)

    # a task applying a mastered Ku: the Ku is practised, and no prerequisite of the task
    low = offered["t-app-low"]
    assert low.applies_knowledge == (ku("low"),)
    assert _requirements(low, "required_knowledge") == []
    assert low.dependency_count == 0

    # the goal → tasks door's learning task for a Ku the learner has not met
    need = offered["learn-need"]
    assert need.readiness_score == 1.0
    assert need.applies_knowledge == (ku("need"),)
    assert need.learning_gaps == ()

    # an applied link is read at the confidence floor and over it, as before
    assert offered["t-app-over"].applies_knowledge == (ku("none"),)
    assert offered["t-app-under"].applies_knowledge == ()


async def test_an_offered_task_speaks_of_the_kus_it_requires(env: Env) -> None:
    """``t-req-3of4``: ``low``, ``high`` and ``unscored`` are mastered, ``none`` is not."""
    offered = await _offered(env)

    task = offered["t-req-3of4"]
    assert task.readiness_score == 0.75
    assert task.can_start is True
    assert task.learning_gaps == (ku("none"),)
    assert task.blocking_reasons == (f"Missing knowledge: {ku('none')}",)
    assert _requirements(task, "required_knowledge") == _kus(["low", "high", "unscored", "none"])
    assert _requirements(task, "mastered_knowledge") == _kus(["low", "high", "unscored"])
    assert _requirements(task, "knowledge_gaps") == [ku("none")]
    # four required Kus, no task it waits on
    assert task.dependency_count == 4
    assert task.applies_knowledge == ()

    met = offered["t-req-low"]
    assert met.learning_gaps == ()
    assert _requirements(met, "required_knowledge") == [ku("low")]
    assert met.dependency_count == 1


async def test_an_offered_task_counts_the_task_it_waits_on_and_names_its_goals(env: Env) -> None:
    rich = await _rich(env)
    assert env.done_task in rich.completed_task_uids
    offered = await _offered(env)

    # one required Ku, mastered, and one task, completed: two of two
    waited = offered["t-low-and-done"]
    assert waited.readiness_score == 1.0
    assert waited.blocking_reasons == ()
    assert waited.dependency_count == 2

    assert offered["t-for-need"].contributes_to_goals == (env.goals["need"],)
    assert offered["t-for-study"].contributes_to_goals == (env.goals["study"],)
    assert offered["t-free"].contributes_to_goals == ()


async def test_a_required_edge_is_read_to_a_ku_the_learner_can_open(env: Env) -> None:
    """Under the confidence floor, to a draft, to another user's Ku, to a step: not read."""
    offered = await _offered(env)

    for name in (
        "t-hand-lowconf",
        "t-hand-draft",
        "t-hand-theirs",
        "t-hand-step-done",
        "t-hand-step-idle",
    ):
        task = offered[name]
        assert task.readiness_score == 1.0, name
        assert _requirements(task, "required_knowledge") == [], name
        assert task.dependency_count == 0, name
    # at the floor the edge is read, and the Ku is not mastered
    assert "t-hand-atfloor" not in offered


async def test_mastering_the_required_ku_offers_the_task(env: Env) -> None:
    """The learner's standing decides: the same rows, read for one who mastered ``none``."""
    rich = await _rich(env)
    taught = dataclasses.replace(
        rich, mastered_knowledge_uids={*rich.mastered_knowledge_uids, ku("none")}
    )

    read = await env.services.tasks.get_actionable_tasks_for_user(taught, limit=200)
    assert read.is_ok, read
    readiness = {task.uid: task.readiness_score for task in read.value}

    made = env.made
    # two of three becomes three of three, three of four becomes four of four
    for name in (
        "t-req-2of3",
        "t-req-3of4",
        "t-both-none",
        "learn-study",
        "t-hand-atfloor",
        "t-none-and-done",
    ):
        assert readiness[made[name]] == 1.0, name
    # ``study`` is still in study, and ``t-first`` still open
    for name in ("t-req-study", "t-updated", "t-req-low-and-dep"):
        assert made[name] not in readiness, name


async def test_a_standard_context_is_refused_by_name(env: Env) -> None:
    standard = await _standard(env)
    assert standard.active_task_uids

    read = await env.services.tasks.get_actionable_tasks_for_user(standard, limit=200)

    assert read.is_error
    message = read.expect_error().message
    assert "requires rich context" in message
    assert "build_rich()" in message


# --------------------------------------------------------------------------------------
# the doors of the daily plan
# --------------------------------------------------------------------------------------


async def test_the_daily_plan_offers_the_task_that_applies_and_not_the_one_that_requires(
    env: Env,
) -> None:
    """The second learner has mastered nothing and holds two tasks."""
    rich = await _rich(env, PLAN_USER)
    assert sorted(rich.active_task_uids) == sorted(env.plan_made.values())

    hub = env.services.context_intelligence.create(rich)
    plan = await hub.get_ready_to_work_on_today(respect_capacity=False)
    assert plan.is_ok, plan
    assert plan.value.tasks == (env.plan_made["p-applies"],)

    switched = await env.client.get(f"/sign-in/{PLAN_USER}")
    assert switched.status_code == 200
    try:
        door = await env.client.get("/api/context/next-action")
    finally:
        back = await env.client.get(f"/sign-in/{USER}")
        assert back.status_code == 200
    assert door.status_code == 200, door.text[:300]
    assert door.json()["recommended_action"]["task_focus"] == env.plan_made["p-applies"]
