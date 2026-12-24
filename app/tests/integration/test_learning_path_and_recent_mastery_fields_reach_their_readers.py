"""
Three context fields about learning, from the real doors to their readers
=========================================================================

    recently_mastered_uids      the Kus of ``mastered_knowledge_uids`` whose mastery is
                                dated inside the rich build's window (rich build)
    completed_path_uids         the enrolled paths whose enrollment is marked completed
    current_learning_path_uid   the enrolled, uncompleted path holding the step most
                                recently put in progress; with none, the most recently
                                enrolled

Eleven learners over one shared curriculum (``PATHS``, ``STEPS``), each seeded at the
real doors: the learning path page's Enroll button, the step page's start control, the
Ku page's Understood button, the pathways progress door and the writer the report
pipeline calls. The doors stamp with the server's clock, so each stamp is then moved
back by a raw write (``_backdate``):

    main     four enrollments, one completed through the mastery chain; two held steps,
             the newer in the older enrollment; six mastered Kus, one per state of
             "recently mastered" (``MASTERIES``)
    other    one enrollment and one Ku mastered today: nothing of theirs is main's
    free     the newest held step is in no path
    guest    the newest held step is in a path the learner is not enrolled in
    done     the newest held step is in a completed path, the next in an open one
    none     two enrollments, no held step
    alldone  one enrollment, completed
    shared   one held step that two of three enrolled paths hold
    tie      two paths enrolled at the same instant
    owner    owns a path and holds a step of it, enrolled in none (no door makes this)
    empty    nothing

The readers are the context dashboard and its prediction door, the adaptive path door,
Askesis' context for a question about where the learner is, its suggested actions and
its state summary, the Insights card "Am I living toward my life path?" and the profile
hub's count of completed paths.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import re
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.query_types import QueryIntent
from core.services.askesis.context_retriever import ContextRetriever
from core.services.askesis.response_generator import ResponseGenerator
from core.services.askesis.user_state_analyzer import UserStateAnalyzer
from core.services.llm_service import LLMService
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    seed_published_learning_path,
    signed_in_client,
    write_edge,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx

    from core.ports.query_types import CurrentPathStepItem
    from core.services.user import UserContext
    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

USERS = [
    "main",
    "other",
    "free",
    "guest",
    "done",
    "none",
    "alldone",
    "shared",
    "tie",
    "owner",
    "empty",
]
MARKS = {name: f"zzzlrm{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}
# Every curriculum uid carries main's mark: main's client removes them on exit.
CUR = MARKS["main"]


def ku(name: str) -> str:
    return f"ku.{CUR}.{name}"


def ps(name: str) -> str:
    return f"ps.{CUR}.{name}"


def lp(name: str) -> str:
    return f"lp.{CUR}.{name}"


# step -> the Kus it composes
STEPS: dict[str, list[str]] = {
    "late-a": ["late-a-k"],
    "early-b": ["early-b-k"],
    "c1": ["path-recent"],
    "d1": ["d1-k"],
    "x1": ["x1-k"],
    "y1": ["y1-k"],
    "free1": ["free1-k"],
    "g1": ["g1-k"],
    "else1": ["else1-k"],
    "p1": ["p1-k"],
    "p-noku": [],
    "q1": ["q1-k"],
    "r1": ["r1-k"],
    "s1": ["s1-k"],
    "t1": ["t1-k"],
    "u1": ["u1-k"],
    "sh1": ["sh1-k"],
    "z1": ["z1-k"],
    "m1": ["m1-k"],
    "n1": ["n1-k"],
    "own1": ["own1-k"],
}
# path -> its steps (``free1`` is in none)
PATHS: dict[str, list[str]] = {
    "a": ["late-a"],
    "b": ["early-b"],
    "c": ["c1"],
    "d": ["d1"],
    "x": ["x1"],
    "y": ["y1"],
    "g": ["g1"],
    "elsewhere": ["else1"],
    "p": ["p1", "p-noku"],
    "q": ["q1"],
    "r": ["r1"],
    "s": ["s1"],
    "t": ["t1"],
    "u": ["u1"],
    "v": ["sh1"],
    "w": ["sh1"],
    "z": ["z1"],
    "m": ["m1"],
    "n": ["n1"],
    "owned": ["own1"],
}
# main's masteries beside the path's: name -> (the score the report writer is given, or
# None for the Ku page's Understood button, which writes 0.7; days since)
MASTERIES: dict[str, tuple[float | None, float]] = {
    "report-high-recent": (0.95, 5),
    "report-cert-recent": (0.8, 12),
    "report-high-old": (0.95, 45),
    "report-low-recent": (0.4, 5),
    "under-recent": (None, 5),
}
LIFE_PATH = lp("live-well")

# learner -> (the completed paths, the current path) the module's seed makes
STANDING: dict[str, tuple[set[str], str | None]] = {
    "main": ({"c"}, "a"),
    "other": (set(), "d"),
    "free": (set(), "x"),
    "guest": (set(), "g"),
    "done": ({"p"}, "q"),
    "none": (set(), "t"),
    "alldone": ({"u"}, None),
    "shared": (set(), "w"),
    "tie": (set(), "m"),
    "owner": (set(), None),
    "empty": (set(), None),
}


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
    ) -> None:
        self.services = services
        self.driver = services.neo4j_driver
        self.clients = clients


async def _run(
    env_or_driver: Any,  # boundary: the module's environment, or the driver it holds
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: a record's columns
    driver = getattr(env_or_driver, "driver", env_or_driver)
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _backdate(
    driver: Any,  # boundary: the app's driver
    user: str,
    edge: str,
    target: str,
    prop: str,
    days: float,
) -> None:
    """Move one stamp a door just wrote ``days`` back, on the server's clock."""
    rows = await _run(
        driver,
        f"""
        MATCH (u:User {{uid: $user}})-[r:{edge}]->(n {{uid: $target}})
        SET r.{prop} = datetime() - duration({{seconds: $seconds}})
        RETURN count(r) AS n
        """,
        user=UIDS[user],
        target=target,
        seconds=int(days * 86400),
    )
    assert rows[0]["n"] == 1, (user, edge, target, prop)


async def _seed_curriculum(driver: Any) -> None:  # boundary: the app's driver
    all_kus = sorted({k for kus in STEPS.values() for k in kus} | set(MASTERIES))
    for label, entity_type, uids in (
        ("Ku", "ku", [ku(k) for k in all_kus]),
        ("PathStep", "path_step", [ps(s) for s in STEPS]),
        ("LearningPath", "learning_path", [lp(p) for p in PATHS]),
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
    for path, steps in PATHS.items():
        for sequence, step in enumerate(steps):
            await write_edge(driver, lp(path), "HAS_STEP", ps(step), {"sequence": sequence})
    await seed_published_learning_path(driver, LIFE_PATH, "Live well")


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with AsyncExitStack() as stack:
        clients = {
            name: await stack.enter_async_context(
                signed_in_client(skuel_app, UIDS[name], MARKS[name])
            )
            for name in USERS
        }
        await _seed_curriculum(driver)

        async def enroll(user: str, path: str, days: float) -> None:
            enrolled = await clients[user].post(f"/api/pathways/enroll/{lp(path)}")
            assert enrolled.status_code == 200, (user, path, enrolled.text[:300])
            await _backdate(driver, user, "ENROLLED_IN", lp(path), "enrolled_at", days)

        async def start(user: str, step: str, days: float) -> None:
            started = await clients[user].post(
                f"/explore/ps/{ps(step)}/progress", data={"state": "learning"}
            )
            assert started.status_code == 200, (user, step, started.text[:300])
            await _backdate(driver, user, "IN_PROGRESS", ps(step), "started_at", days)

        async def understood(user: str, name: str, days: float) -> None:
            marked = await clients[user].post(f"/api/ku/{ku(name)}/mark-understood")
            assert marked.status_code == 200, (user, name, marked.text[:300])
            await _backdate(driver, user, "MASTERED", ku(name), "mastered_at", days)

        async def reported(user: str, name: str, score: float, days: float) -> None:
            # The writer a report's mastery goes through, called as the pipeline calls it.
            written = await services.ps.mastery.mark_mastered(
                UIDS[user], ku(name), score, "ku_approval"
            )
            assert written.is_ok, written
            await _backdate(driver, user, "MASTERED", ku(name), "mastered_at", days)

        async def settle() -> None:
            await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)

        # main: path c completed through the chain, by its one Ku mastered at the
        # pathways progress door (which stamps no ``mastered_at``)
        for path, days in (("a", 60), ("b", 50), ("c", 45), ("d", 40)):
            await enroll("main", path, days)
        await start("main", "c1", 46)
        progressed = await clients["main"].post(
            "/api/pathways/progress",
            json={"step_uid": ps("c1"), "mastery_level": 0.85, "completed": True},
        )
        assert progressed.status_code == 201, progressed.text[:300]
        await settle()
        await start("main", "early-b", 30)
        await start("main", "late-a", 10)
        for name, (score, since) in MASTERIES.items():
            if score is None:
                await understood("main", name, since)
            else:
                await reported("main", name, score, since)
        await settle()
        designated = await services.lifepath.core.designate_life_path(UIDS["main"], LIFE_PATH)
        assert designated.is_ok, designated

        await enroll("other", "d", 3)
        await reported("other", "report-high-old", 0.95, 0)

        await enroll("free", "x", 40)
        await enroll("free", "y", 5)
        await start("free", "x1", 20)
        await start("free", "free1", 2)

        await enroll("guest", "g", 40)
        await enroll("guest", "y", 5)
        await start("guest", "g1", 20)
        await start("guest", "else1", 2)

        await enroll("done", "p", 50)
        await enroll("done", "q", 30)
        await enroll("done", "r", 10)
        await start("done", "p-noku", 2)
        await start("done", "q1", 8)
        await understood("done", "p1-k", 1)  # p's one Ku: the chain completes the enrollment

        await enroll("none", "s", 40)
        await enroll("none", "t", 5)

        await enroll("alldone", "u", 20)
        await understood("alldone", "u1-k", 1)

        await enroll("shared", "v", 40)
        await enroll("shared", "w", 20)
        await enroll("shared", "z", 5)
        await start("shared", "sh1", 3)

        await enroll("tie", "n", 7)
        await enroll("tie", "m", 7)
        await _run(
            driver,
            """
            MATCH (u:User {uid: $user})-[r:ENROLLED_IN]->(:LearningPath)
            SET r.enrolled_at = datetime($instant)
            """,
            user=UIDS["tie"],
            instant="2026-06-01T12:00:00Z",
        )

        await write_edge(driver, UIDS["owner"], "OWNS", lp("owned"))
        await start("owner", "own1", 2)

        await settle()
        for name in USERS:
            await services.user.activity.invalidate_context(UIDS[name], immediate=True)
        yield Env(services, clients)
        await _run(driver, "MATCH (n) WHERE n.uid CONTAINS $mark DETACH DELETE n", mark=CUR)


# The builder itself, past the context cache: the module seeds after the app may build.
async def _standard(env: Env, user: str) -> UserContext:
    built = await env.services.context.context_builder.build(UIDS[user])
    assert built.is_ok, built
    return built.value


async def _rich(env: Env, user: str, window: str = "30d") -> RichUserContext:
    built = await env.services.context.context_builder.build_rich(UIDS[user], window=window)
    assert built.is_ok, built
    return built.value


if TYPE_CHECKING:
    Build = Callable[[Env, str], Awaitable[UserContext]]

BOTH_DEPTHS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


def _kus(*names: str) -> set[str]:
    return {ku(name) for name in names}


def _paths(names: set[str]) -> set[str]:
    return {lp(name) for name in names}


# --------------------------------------------------------------------------------------
# The premise
# --------------------------------------------------------------------------------------


async def test_the_premise_each_edge_is_stored_as_the_module_says(env: Env) -> None:
    rows = await _run(
        env,
        """
        MATCH (u:User)-[r:MASTERED|IN_PROGRESS|ENROLLED_IN|OWNS]->(n:Entity)
        WHERE u.uid IN $users AND (n:Ku OR n:PathStep OR n:LearningPath)
        RETURN u.uid AS user, type(r) AS edge, n.uid AS target, labels(n) AS labels,
               r.status AS status,
               r.mastery_score AS score, r.mastered_at IS NOT NULL AS has_mastered_at
        """,
        users=list(UIDS.values()),
    )

    def of(
        user: str, edge: str, label: str
    ) -> dict[str, dict[str, Any]]:  # boundary: a record's columns
        return {
            row["target"]: row
            for row in rows
            if row["user"] == UIDS[user] and row["edge"] == edge and label in row["labels"]
        }

    # the chain marked each completed enrollment, and no other
    for user, (completed, _current) in STANDING.items():
        statuses = {
            uid: row["status"] for uid, row in of(user, "ENROLLED_IN", "LearningPath").items()
        }
        assert {uid for uid, s in statuses.items() if s == "completed"} == _paths(completed)
    assert set(of("owner", "ENROLLED_IN", "LearningPath")) == set()
    assert set(of("owner", "OWNS", "LearningPath")) == {lp("owned")}

    # main's Kus: the scores the doors wrote, and the one mastery with no ``mastered_at``
    mastered = of("main", "MASTERED", "Ku")
    assert {uid: row["score"] for uid, row in mastered.items()} == {
        ku("path-recent"): 0.85,
        ku("report-high-recent"): 0.95,
        ku("report-cert-recent"): 0.8,
        ku("report-high-old"): 0.95,
        ku("report-low-recent"): 0.4,
        ku("under-recent"): 0.7,
    }
    assert {uid for uid, row in mastered.items() if not row["has_mastered_at"]} == _kus(
        "path-recent"
    )

    # the held steps: a mastered step is held no more
    assert set(of("main", "IN_PROGRESS", "PathStep")) == {ps("late-a"), ps("early-b")}
    assert set(of("main", "MASTERED", "PathStep")) == {ps("c1")}
    # done's path p is completed while its step ``p-noku`` is held and not mastered
    assert set(of("done", "IN_PROGRESS", "PathStep")) == {ps("p-noku"), ps("q1")}
    assert ps("p-noku") not in of("done", "MASTERED", "PathStep")


async def test_the_step_read_carries_the_start_and_the_paths_holding_each_step(env: Env) -> None:
    executor = env.services.context.context_builder._query_executor

    async def held(user: str) -> dict[str, CurrentPathStepItem]:
        read = await executor.fetch_current_path_steps(UIDS[user])
        assert read.is_ok, read
        return {row["uid"]: row for row in read.value}

    shared = await held("shared")
    assert sorted(shared[ps("sh1")]["path_uids"]) == [lp("v"), lp("w")]
    assert shared[ps("sh1")]["started_at"] is not None
    free = await held("free")
    assert free[ps("free1")]["path_uids"] == []
    assert free[ps("x1")]["path_uids"] == [lp("x")]
    # a path the learner is not enrolled in is named too: the rule reads the enrollments
    assert (await held("guest"))[ps("else1")]["path_uids"] == [lp("elsewhere")]
    assert await held("empty") == {}


@pytest.mark.parametrize("user", USERS)
async def test_both_statements_read_the_same_enrollment_rows(env: Env, user: str) -> None:
    builder = env.services.context.context_builder
    standard = await builder._query_executor.execute_consolidated_query(UIDS[user])
    rich = await builder._query_executor.execute_mega_query(UIDS[user], 0.7)
    assert standard.is_ok, standard
    assert rich.is_ok, rich

    def by_path(
        rows: list[dict[str, Any]],  # boundary: one statement's enrollment rows
    ) -> dict[str, tuple[object, object]]:
        return {row["uid"]: (row["status"], row["enrolled_at"]) for row in rows}

    standard_rows = standard.value["knowledge"]["enrollments"]
    rich_rows = rich.value["uids"]["enrollments"]
    assert by_path(standard_rows) == by_path(rich_rows)
    assert len(standard_rows) == len(rich_rows) == len(by_path(rich_rows))
    # one row per enrollment, each with the stamp the door wrote and its status
    expected = {
        "main": {"a": "active", "b": "active", "c": "completed", "d": "active"},
        "shared": {"v": "active", "w": "active", "z": "active"},
        "owner": {},
        "empty": {},
    }
    if user in expected:
        assert {uid: status for uid, (status, _) in by_path(rich_rows).items()} == {
            lp(name): status for name, status in expected[user].items()
        }
    assert all(enrolled_at is not None for _, enrolled_at in by_path(rich_rows).values())


# --------------------------------------------------------------------------------------
# completed_path_uids and current_learning_path_uid
# --------------------------------------------------------------------------------------


@BOTH_DEPTHS
@pytest.mark.parametrize("user", USERS)
async def test_completed_is_every_enrollment_marked_completed(
    env: Env, build: Build, user: str
) -> None:
    context = await build(env, user)

    assert context.completed_path_uids == _paths(STANDING[user][0])
    # a completed enrollment is still an enrollment
    assert context.completed_path_uids <= set(context.enrolled_path_uids)


@BOTH_DEPTHS
@pytest.mark.parametrize("user", USERS)
async def test_the_current_path_is_the_rules(env: Env, build: Build, user: str) -> None:
    """Each learner is one line of the rule (the module's docstring): the newest held
    step decides over the newest enrollment (main); a held step in no path (free), in a
    path not enrolled in (guest) or in a completed path (done) is passed over for the
    next; with no held step the newest enrollment (none); a step two paths hold names
    the more recently enrolled of the two, which is not the newest enrollment (shared);
    the uid order decides between two paths enrolled at one instant (tie); a completed
    path (alldone) and an owned one (owner) are never current."""
    context = await build(env, user)

    current = STANDING[user][1]
    assert context.current_learning_path_uid == (lp(current) if current else None)


async def test_an_owned_path_is_no_enrollment_at_either_depth(env: Env) -> None:
    standard, rich = await _standard(env, "owner"), await _rich(env, "owner")

    # the rich statement lists a path the user owns among the enrolled; the row does not
    assert rich.enrolled_path_uids == [lp("owned")]
    assert standard.enrolled_path_uids == []
    for context in (standard, rich):
        assert context.current_ps_uids == {ps("own1")}
        assert context.completed_path_uids == set()
        assert context.current_learning_path_uid is None


# --------------------------------------------------------------------------------------
# recently_mastered_uids
# --------------------------------------------------------------------------------------


async def test_recently_mastered_is_the_mastered_set_dated_inside_the_window(env: Env) -> None:
    context = await _rich(env, "main")

    assert context.mastered_knowledge_uids == _kus("path-recent", *MASTERIES)
    # the score does not decide: the Ku page's Understood (0.7) and a report's low
    # score (0.4) are mastered, and recently
    assert context.recently_mastered_uids == _kus(
        "report-high-recent", "report-cert-recent", "report-low-recent", "under-recent"
    )
    # in the mastered set with no ``mastered_at``: the pathways progress door's mastery
    assert ku("path-recent") not in context.mastery_timestamps


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        ("7d", {"report-high-recent", "report-low-recent", "under-recent"}),
        ("14d", {"report-high-recent", "report-low-recent", "under-recent", "report-cert-recent"}),
        ("30d", {"report-high-recent", "report-low-recent", "under-recent", "report-cert-recent"}),
        ("90d", set(MASTERIES)),
    ],
)
async def test_the_window_is_the_one_the_rich_build_was_asked_for(
    env: Env, window: str, expected: set[str]
) -> None:
    context = await _rich(env, "main", window)

    assert context.recently_mastered_uids == _kus(*expected)


async def test_the_standard_build_writes_no_recently_mastered(env: Env) -> None:
    context = await _standard(env, "main")

    # every MASTERED edge is in the standard set, the Understood Ku among them
    assert context.mastered_knowledge_uids == _kus("path-recent", *MASTERIES)
    assert context.recently_mastered_uids == set()


async def test_each_learner_has_only_their_own_recent_mastery(env: Env) -> None:
    assert (await _rich(env, "other")).recently_mastered_uids == _kus("report-high-old")
    assert ku("report-high-old") not in (await _rich(env, "main")).recently_mastered_uids
    # the Understood click that completes a path is a recent mastery
    assert (await _rich(env, "done")).recently_mastered_uids == _kus("p1-k")
    assert (await _rich(env, "alldone")).recently_mastered_uids == _kus("u1-k")
    for user in ("empty", "owner"):
        assert (await _rich(env, user)).recently_mastered_uids == set()


# --------------------------------------------------------------------------------------
# The readers
# --------------------------------------------------------------------------------------


async def _fresh(env: Env, user: str) -> httpx.AsyncClient:
    await env.services.user.activity.invalidate_context(UIDS[user], immediate=True)
    return env.clients[user]


async def test_the_dashboard_names_the_current_path(env: Env) -> None:
    dashboard = await (await _fresh(env, "main")).get("/api/context/dashboard")
    assert dashboard.status_code == 200, dashboard.text[:300]
    assert dashboard.json()["learning"]["current_path"] == lp("a")

    future = await (await _fresh(env, "main")).get("/api/context/prediction/future-state")
    assert future.status_code == 200, future.text[:300]
    assert future.json()["current_state"]["learning"]["current_path"] == lp("a")

    for user in ("alldone", "empty"):
        nothing = await (await _fresh(env, user)).get("/api/context/dashboard")
        assert nothing.json()["learning"]["current_path"] == ""


async def test_the_adaptive_path_names_the_current_path(env: Env) -> None:
    adaptive = await (await _fresh(env, "done")).get("/api/context/learning/adaptive-path")
    assert adaptive.status_code == 200, adaptive.text[:300]
    assert adaptive.json()["current_path"] == lp("q")

    nothing = await (await _fresh(env, "empty")).get("/api/context/learning/adaptive-path")
    assert nothing.json()["current_path"] is None


async def test_askesis_reads_the_current_path(env: Env) -> None:
    """A question about where the learner is: the retrieved context names the path, the
    block the model reads carries it, and one suggested action continues it."""

    async def reads(
        user: str,
    ) -> tuple[dict[str, Any], list[str], list[dict[str, Any]], object]:  # boundary: Askesis' maps
        context = await _rich(env, user)
        retrieved = await ContextRetriever().retrieve_relevant_context(
            context, "Where am I in my learning path?", QueryIntent.HIERARCHICAL, None
        )
        block = LLMService._format_additional_context(None, retrieved)  # type: ignore[arg-type]
        actions = ResponseGenerator().generate_actions(context, QueryIntent.HIERARCHICAL, retrieved)
        summary = UserStateAnalyzer()._summarize_context(context)
        return (
            retrieved,
            [line.strip() for line in block.splitlines() if "Path" in line],
            [action for action in actions if action["action"] == "continue_learning_path"],
            summary["knowledge"].get("current_learning_path"),
        )

    retrieved, lines, actions, summarized = await reads("main")
    assert retrieved["current_path"] == lp("a")
    assert retrieved["enrolled_paths"] == 4
    assert f"Current Path: {lp('a')}" in lines
    assert [action["entity_uid"] for action in actions] == [lp("a")]
    assert summarized == lp("a")

    retrieved, lines, actions, summarized = await reads("alldone")
    assert "current_path" not in retrieved
    assert retrieved["enrolled_paths"] == 1
    assert not any(line.startswith("Current Path") for line in lines)
    assert actions == []
    assert summarized is None


async def test_the_life_path_card_reads_the_recently_mastered(env: Env) -> None:
    """main has no habit and no task: the other factors are the workload factor alone,
    0.75. The learning factor is 0.2 for each recently mastered Ku, and is averaged in
    only when it is at or above that 0.75."""
    context = await _rich(env, "main")
    assert len(context.recently_mastered_uids) == 4
    hub = env.services.context_intelligence.create(context)
    alignment = await hub.calculate_life_path_alignment()
    assert alignment.is_ok, alignment
    # four Kus are 0.8, above 0.75: averaged in
    assert alignment.value.momentum_score == pytest.approx((0.75 + 4 * 0.2) / 2)

    card = await (await _fresh(env, "main")).get("/insights/hub/alignment")
    assert card.status_code == 200, card.text[:300]
    assert re.search(r"Momentum\s*(<[^>]+>\s*)*78%", card.text), card.text[:1500]

    # a week's window holds three of the four: 0.6 is under 0.75 and is left out
    week_context = await _rich(env, "main", "7d")
    assert len(week_context.recently_mastered_uids) == 3
    week = env.services.context_intelligence.create(week_context)
    week_alignment = await week.calculate_life_path_alignment()
    assert week_alignment.is_ok, week_alignment
    assert week_alignment.value.momentum_score == pytest.approx(0.75)


async def test_the_profile_hub_counts_the_completed_paths(env: Env) -> None:
    hub = await env.services.user.get_profile_hub_data(UIDS["main"])
    assert hub.is_ok, hub
    learning = hub.value.domain_stats.learning
    assert learning.paths_completed == 1
    assert learning.paths_active == 4  # every enrollment, the completed one too

    nothing = (await env.services.user.get_profile_hub_data(UIDS["empty"])).value.domain_stats
    assert (nothing.learning.paths_completed, nothing.learning.paths_active) == (0, 0)
