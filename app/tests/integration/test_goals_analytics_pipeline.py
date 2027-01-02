"""Real-Neo4j round-trip for the Goal cross-domain-context analytics pipeline.

End-to-end guard for the Goal→typed-reader migration (PR2 of the typed-reader
convergence phase). The three analytics methods
(``get_goal_progress_dashboard`` / ``get_goal_completion_forecast`` /
``get_goal_learning_requirements``) now run over the CANONICAL typed reader
(``get_cross_domain_context_typed`` → path-aware ``GoalCrossContext``) via
``BaseAnalyticsService._analyze_entity_with_typed_context``, instead of the legacy
UID-family ``from_dict`` path.

These tests seed a real graph, run the migrated methods against it, and assert:
  * the path-aware context populates from the seeded edges (positive lock-in);
  * the rich metric blocks (cascade_impact / path_aware_context) are non-empty;
  * an edge-less goal yields an OK empty context, NOT a failure (negative control);
  * a knowledge unit reachable via two distinct paths counts once (multipath dedup);
  * the returned payloads are JSON-serializable (no PathAware* dataclass leaks —
    the regression that 500'd /api/choices/insights in #246).

Mirrors test_habits_analytics_pipeline.py (PR1). Mocked unit tests cannot catch the
key/shape mismatch (a silent empty list); the guard must run against real Cypher.

The harness runs over the real ``GoalsBackend``: the goal the methods analyse is the
node as stored, and the dashboard's contribution figures are the contribution tally read
from the graph (``GoalsBackend.get_contribution_tally``). The forecast runs through the
real ``GoalsProgressService`` — its velocity helpers read the context the method holds.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from adapters.persistence.neo4j.backends.activity_backends import GoalsBackend
from core.models.enums import RecurrencePattern
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.relationship_registry import GOALS_CONFIG
from core.services.base_analytics_service import BaseRelationshipAnalyticsService
from core.services.goals._analytics_mixin import _AnalyticsMixin
from core.services.goals.goals_progress_service import GoalsProgressService
from core.services.habits.habits_completion_service import HabitsCompletionService
from core.services.infrastructure.graph_intelligence_service import GraphIntelligenceService
from core.services.relationships.unified_relationship_service import UnifiedRelationshipService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

GL = "glctx."  # uid prefix for this module's fixture graph
GL_USER = GL + "user"  # owner of every seeded goal and activity
GL_OTHER_USER = GL + "other-user"
GL_OWNER = (
    seed_user_uid(
        "goal_dashboard"
    )  # a real User node (ensure_test_users): OWNS and MASTERED hang off it
)
GL_GOAL = GL + "goal"
GL_GOAL_BARE = GL + "goal-bare"  # negative control: no cross-domain edges
GL_TASK = GL + "task"  # task -[CONTRIBUTES_TO_GOAL]-> goal (contributing_tasks)
GL_HABIT = GL + "habit"  # habit -[SUPPORTS_GOAL]-> goal (contributing_habits)
GL_KU = GL + "ku"  # goal -[REQUIRES_KNOWLEDGE]-> ku (required_knowledge)
GL_SUBGOAL = GL + "subgoal"  # subgoal -[SUBGOAL_OF]-> goal (sub_goals)
GL_PARENT = GL + "parent"  # goal -[SUBGOAL_OF]-> parent (parent_goal)
GL_PRIN = GL + "principle"  # principle -[SUPPORTS_GOAL]-> goal (supporting_principles)


@pytest.fixture
def rel_backend(neo4j_driver):
    """The real Goals backend, multi-label — registry edge validation requires the
    domain label alongside :Entity, so the single-:Entity form is not used."""
    return build_production_backends(neo4j_driver)["goals_backend"]


class _GoalIntelHarness(_AnalyticsMixin, BaseRelationshipAnalyticsService):
    """Mirrors the real service composition (mixin + BaseRelationshipAnalyticsService) so the
    methods can reach ``_analyze_entity_with_typed_context``. ``graph_intel`` only needs to be
    truthy (the ``@requires_graph_intelligence`` guard is its sole reader)."""

    def __init__(self, backend: GoalsBackend, relationships: Any) -> None:
        self.backend = backend
        self.relationships = relationships
        self.progress = GoalsProgressService(backend=backend)
        self.graph_intel = Mock(spec=GraphIntelligenceService)


def _harness(rel_backend: GoalsBackend) -> _GoalIntelHarness:
    rels: UnifiedRelationshipService[Any, Any] = UnifiedRelationshipService(
        backend=rel_backend, config=GOALS_CONFIG, graph_intel=None
    )
    return _GoalIntelHarness(rel_backend, rels)


async def _seed_goal_graph(neo4j_driver) -> None:
    async with neo4j_driver.session() as s:
        for uid, label, etype in [
            (GL_GOAL, "Goal", "goal"),
            (GL_TASK, "Task", "task"),
            (GL_HABIT, "Habit", "habit"),
            (GL_SUBGOAL, "Goal", "goal"),
            (GL_PARENT, "Goal", "goal"),
            (GL_PRIN, "Principle", "principle"),
        ]:
            await s.run(
                f"CREATE (n:Entity:{label} {{uid:$u, entity_type:$t, title:$u, "
                f"user_uid:$owner, status:'active', created_at:datetime(), updated_at: datetime()}})",
                u=uid,
                t=etype,
                owner=GL_USER,
            )
        await s.run(
            "CREATE (:Entity {uid:$u, entity_type:'ku', title:$u, created_at:datetime(), updated_at: datetime()})",
            u=GL_KU,
        )
        for a, rel, b in [
            (GL_TASK, "CONTRIBUTES_TO_GOAL", GL_GOAL),  # incoming -> contributing_tasks
            (GL_HABIT, "SUPPORTS_GOAL", GL_GOAL),  # incoming -> contributing_habits
            (GL_GOAL, "REQUIRES_KNOWLEDGE", GL_KU),  # outgoing -> required_knowledge
            (GL_SUBGOAL, "SUBGOAL_OF", GL_GOAL),  # incoming -> sub_goals
            (GL_GOAL, "SUBGOAL_OF", GL_PARENT),  # outgoing -> parent_goal
            # The same edge type as the habit's, from a principle: never a habit figure.
            (GL_PRIN, "SUPPORTS_GOAL", GL_GOAL),  # incoming -> supporting_principles
        ]:
            await s.run(
                f"MATCH (a {{uid:$a}}),(b {{uid:$b}}) CREATE (a)-[:{rel} {{confidence:0.95}}]->(b)",
                a=a,
                b=b,
            )


@pytest.mark.asyncio
async def test_goal_progress_dashboard_populates_from_graph(neo4j_driver, rel_backend, clean_neo4j):
    """get_goal_progress_dashboard surfaces seeded tasks/habits and rich path-aware metrics."""
    await _seed_goal_graph(neo4j_driver)
    svc = _harness(rel_backend)

    res = await svc.get_goal_progress_dashboard(GL_GOAL, min_confidence=0.7)
    assert res.is_ok, res
    analysis = res.value

    activities = analysis["supporting_activities"]
    assert [t["uid"] for t in activities["tasks"]] == [GL_TASK]
    assert [h["uid"] for h in activities["habits"]] == [GL_HABIT]
    assert activities["learning_paths"] == []  # 0 LearningPath nodes live
    assert activities["total_contributions"] == 1
    assert activities["completed_contributions"] == 0  # the one contributing task is open
    assert activities["active_habits"] == 1
    assert analysis["contributions"]["contribution_progress"] == 0.0

    # Flat metric keys preserved (payload contract).
    metrics = analysis["metrics"]
    assert metrics["task_support_count"] == 1
    assert metrics["habit_support_count"] == 1
    assert metrics["knowledge_requirement_count"] == 1
    assert metrics["sub_goal_count"] == 1
    assert metrics["principle_guidance_count"] == 1
    assert metrics["has_habit_system"] is True
    assert metrics["has_curriculum_alignment"] is False
    assert metrics["support_coverage"] == 1.0  # tasks + habits + knowledge all present
    assert metrics["is_well_supported"] is True

    # Rich path-aware additions are non-empty.
    assert metrics["cascade_impact"]["total_impact"] > 0.0
    pac = metrics["path_aware_context"]
    assert pac["total_strong_connections"] >= 4
    assert pac["max_path_depth"] == 1
    assert pac["avg_path_strength"] > 0.0


async def _seed_tally_goal(neo4j_driver, goal_uid: str, contributors: list[dict[str, Any]]) -> None:
    """A goal owned by ``GL_USER`` and the contributors joined to it by CONTRIBUTES_TO_GOAL.

    Each contributor: ``uid``, ``status``, and optionally ``kind`` (``task`` — the
    default — or ``event``), ``owner`` (default ``GL_USER``), ``counts``
    (``completion_updates_goal``; omitted leaves the property absent) and ``confidence``
    (the edge's; default 0.95).
    """
    async with neo4j_driver.session() as s:
        await s.run(
            "CREATE (:Entity:Goal {uid:$u, entity_type:'goal', title:$u, "
            "user_uid:$owner, status:'active', created_at:datetime(), updated_at: datetime()})",
            u=goal_uid,
            owner=GL_USER,
        )
        for contributor in contributors:
            kind = contributor.get("kind", "task")
            label = {"task": "Task", "event": "Event"}[kind]
            props: dict[str, Any] = {
                "uid": contributor["uid"],
                "entity_type": kind,
                "title": contributor["uid"],
                "user_uid": contributor.get("owner", GL_USER),
                "status": contributor["status"],
            }
            if "counts" in contributor:
                props["completion_updates_goal"] = contributor["counts"]
            await s.run(
                "MATCH (g:Entity {uid:$g}) "
                f"CREATE (c:Entity:{label})-[:CONTRIBUTES_TO_GOAL {{confidence:$c}}]->(g) "
                "SET c = $props, c.created_at = datetime(), c.updated_at = datetime()",
                g=goal_uid,
                c=contributor.get("confidence", 0.95),
                props=props,
            )


@pytest.mark.asyncio
async def test_goal_dashboard_figures_are_the_contribution_tally(
    neo4j_driver, rel_backend, clean_neo4j
):
    """8 of a goal's 10 contributing tasks completed reads 8 / 10 / 80.0 — computed, not 0 / 0.0."""
    goal_uid = GL + "tally-goal"
    await _seed_tally_goal(
        neo4j_driver,
        goal_uid,
        [
            {"uid": f"{GL}tally-task-{i}", "status": "completed" if i < 8 else "active"}
            for i in range(10)
        ],
    )

    res = await _harness(rel_backend).get_goal_progress_dashboard(goal_uid, min_confidence=0.7)
    assert res.is_ok, res

    activities = res.value["supporting_activities"]
    assert activities["total_contributions"] == 10
    assert activities["completed_contributions"] == 8
    assert res.value["contributions"]["contribution_progress"] == 80.0


@pytest.mark.asyncio
@pytest.mark.stores_undeclared_key(
    "an event carrying completion_updates_goal: the opt-out is a task's, and the tally "
    "reads it on no event"
)
async def test_goal_dashboard_counts_by_the_tally_rule_not_the_neighbourhood(
    neo4j_driver, rel_backend, clean_neo4j
):
    """Both counts follow the progress tally's membership; the uid list stays the neighbourhood.

    Contributors the two readers, and the tally's classes, disagree on:
      * ``counted`` — a completed task: in the neighbourhood, done;
      * ``opted_out`` — ``completion_updates_goal = false``: in the neighbourhood, in
        neither count;
      * ``weak`` — an edge below ``min_confidence``: in both counts, not in the
        neighbourhood;
      * ``foreign`` — another user's task: in neither count, and not in the
        neighbourhood;
      * ``open`` — an active task: counted, not done;
      * ``cancelled`` — out of the tally altogether;
      * ``failed`` — counted, not done (only COMPLETED is done);
      * ``event_done`` — a completed event: counted and done, beside the tasks;
      * ``event_opted`` — an event carrying ``completion_updates_goal = false``: the
        opt-out is a task's, so the event still counts.
    The counts are the pair a recompute of this goal plans its write from.
    """
    goal_uid = GL + "rule-goal"
    counted, opted_out, weak, foreign = (
        GL + "rule-counted",
        GL + "rule-opted-out",
        GL + "rule-weak",
        GL + "rule-foreign",
    )
    await _seed_tally_goal(
        neo4j_driver,
        goal_uid,
        [
            {"uid": counted, "status": "completed"},
            {"uid": opted_out, "status": "completed", "counts": False},
            {"uid": weak, "status": "completed", "confidence": 0.3},
            {"uid": foreign, "status": "completed", "owner": GL_OTHER_USER},
            {"uid": GL + "rule-open", "status": "active"},
            {"uid": GL + "rule-cancelled", "status": "cancelled"},
            {"uid": GL + "rule-failed", "status": "failed"},
            {"uid": GL + "rule-event-done", "status": "completed", "kind": "event"},
            {
                "uid": GL + "rule-event-opted",
                "status": "completed",
                "kind": "event",
                "counts": False,
            },
        ],
    )

    res = await _harness(rel_backend).get_goal_progress_dashboard(goal_uid, min_confidence=0.7)
    assert res.is_ok, res
    activities = res.value["supporting_activities"]

    # counted, weak, open, failed and the two events; opted_out, foreign and cancelled are
    # in neither number. Done: counted, weak and the two events.
    assert activities["total_contributions"] == 6
    assert activities["completed_contributions"] == 4
    assert res.value["contributions"]["contribution_progress"] == pytest.approx(400 / 6)

    neighbourhood = {t["uid"] for t in activities["tasks"]}
    assert opted_out in neighbourhood
    assert weak not in neighbourhood
    assert foreign not in neighbourhood

    # The pair is the one the locked recompute hands its planner.
    planned: list[Any] = []

    def capture(_goal: Goal, tally: Any) -> None:
        planned.append(dict(tally))

    recompute = await rel_backend.recompute_progress_from_contributions(goal_uid, capture)
    assert recompute.is_ok, recompute
    assert planned == [{"total_contributions": 6, "completed_contributions": 4}]


@pytest.mark.asyncio
async def test_needs_more_tasks_reads_the_tally_not_the_neighbourhood(
    neo4j_driver, rel_backend, clean_neo4j
):
    """Three tasks that opt out of counting are three neighbours and zero contributions.

    The insight follows the tally (``GoalDashboard.MIN_COUNTING_CONTRIBUTIONS``): the goal
    with three opted-out tasks needs more tasks, the one with three counting tasks does not.
    """
    opted_goal, counting_goal = GL + "needs-goal", GL + "enough-goal"
    await _seed_tally_goal(
        neo4j_driver,
        opted_goal,
        [{"uid": f"{GL}needs-task-{i}", "status": "active", "counts": False} for i in range(3)],
    )
    await _seed_tally_goal(
        neo4j_driver,
        counting_goal,
        [{"uid": f"{GL}enough-task-{i}", "status": "active"} for i in range(3)],
    )
    svc = _harness(rel_backend)

    opted = await svc.get_goal_progress_dashboard(opted_goal, min_confidence=0.7)
    assert opted.is_ok, opted
    assert opted.value["metrics"]["task_support_count"] == 3  # the neighbourhood sees three
    assert opted.value["supporting_activities"]["total_contributions"] == 0
    assert opted.value["insights"]["needs_more_tasks"] is True

    counting = await svc.get_goal_progress_dashboard(counting_goal, min_confidence=0.7)
    assert counting.is_ok, counting
    assert counting.value["supporting_activities"]["total_contributions"] == 3
    assert counting.value["insights"]["needs_more_tasks"] is False


async def _seed_owned_goal(neo4j_driver, goal_uid: str) -> None:
    """A goal owned by ``GL_OWNER`` — the real User node the habit and knowledge figures read under."""
    async with neo4j_driver.session() as s:
        await s.run(
            "MATCH (owner:User {uid:$owner}) "
            "CREATE (owner)-[:OWNS]->(:Entity:Goal {uid:$u, entity_type:'goal', title:$u, "
            "user_uid:$owner, status:'active', created_at:datetime(), updated_at: datetime()})",
            u=goal_uid,
            owner=GL_OWNER,
        )


async def _seed_supporting_habit(
    neo4j_driver,
    habit_uid: str,
    goal_uid: str,
    *,
    essentiality: str,
    kept_days: int,
    age_days: int = 3,
) -> None:
    """A daily habit of ``GL_OWNER``'s, started ``age_days`` ago, supporting the goal at
    ``essentiality``, kept on each of the last ``kept_days`` days through the real
    completion writer (so its completions hang off the owner via ``OWNS``)."""
    backends = build_production_backends(neo4j_driver)
    habits_backend = backends["habits_backend"]
    created = await habits_backend.create(
        Habit(
            uid=habit_uid,
            user_uid=GL_OWNER,
            title=habit_uid,
            recurrence_pattern=RecurrencePattern.DAILY,
        )
    )
    assert created.is_ok, created
    async with neo4j_driver.session() as s:
        await s.run(
            "MATCH (h:Entity {uid:$h}), (g:Entity {uid:$g}) "
            "SET h.created_at = datetime() - duration({days:$age}) "
            "CREATE (h)-[:SUPPORTS_GOAL {confidence:0.95, essentiality:$e}]->(g)",
            h=habit_uid,
            g=goal_uid,
            age=age_days,
            e=essentiality,
        )
    completions = HabitsCompletionService(
        habits_backend,
        backends["habit_completions_backend"],
    )
    for n in range(kept_days):
        recorded = await completions.record_completion(
            habit_uid, GL_OWNER, completed_at=datetime.now(UTC) - timedelta(days=n)
        )
        assert recorded.is_ok, recorded


@pytest.mark.asyncio
async def test_habit_contribution_is_the_weighted_adherence_of_the_supporting_habits(
    neo4j_driver, rel_backend, clean_neo4j
):
    """One essential habit kept two of its four days reads 50 — its adherence, not the
    neighbourhood's coverage.

    Beside it an optional habit never kept, and another user's habit joined by the same
    edge: the essential one's 0.5 at weight 1 and the optional one's 0.0 at weight 0.25
    make 40; the foreign habit is not the owner's and counts for nothing (it would read
    the pair as 22 if it did; an unweighted mean would read 25).
    """
    goal_uid = GL + "habit-figure-goal"
    await _seed_owned_goal(neo4j_driver, goal_uid)
    await _seed_supporting_habit(
        neo4j_driver, GL + "essential-habit", goal_uid, essentiality="essential", kept_days=2
    )
    svc = _harness(rel_backend)

    alone = await svc.get_goal_progress_dashboard(goal_uid, min_confidence=0.7)
    assert alone.is_ok, alone
    assert alone.value["contributions"]["habit_contribution"] == pytest.approx(50.0)

    await _seed_supporting_habit(
        neo4j_driver, GL + "optional-habit", goal_uid, essentiality="optional", kept_days=0
    )
    async with neo4j_driver.session() as s:
        await s.run(
            "MATCH (g:Entity {uid:$g}) "
            "CREATE (:Entity:Habit {uid:$h, entity_type:'habit', title:$h, user_uid:$other, "
            "recurrence_pattern:'daily', status:'active', "
            "created_at:datetime() - duration({days:3}), updated_at: datetime()})"
            "-[:SUPPORTS_GOAL {confidence:0.95, essentiality:'essential'}]->(g)",
            g=goal_uid,
            h=GL + "foreign-habit",
            other=GL_OTHER_USER,
        )

    weighted = await svc.get_goal_progress_dashboard(goal_uid, min_confidence=0.7)
    assert weighted.is_ok, weighted
    assert weighted.value["contributions"]["habit_contribution"] == pytest.approx(40.0)


@pytest.mark.asyncio
async def test_learning_contribution_is_the_share_of_required_knowledge_mastered(
    neo4j_driver, rel_backend, clean_neo4j
):
    """Two required Kus, one of them mastered by the owner, reads 50 — not a count of
    learning paths. A Ku another user mastered is not the owner's mastery."""
    goal_uid = GL + "knowledge-figure-goal"
    mastered_ku, open_ku = GL + "mastered-ku", GL + "open-ku"
    await _seed_owned_goal(neo4j_driver, goal_uid)
    async with neo4j_driver.session() as s:
        for ku in (mastered_ku, open_ku):
            await s.run(
                "MATCH (g:Entity {uid:$g}) "
                "CREATE (g)-[:REQUIRES_KNOWLEDGE {confidence:0.95}]->"
                "(:Entity:Ku {uid:$k, entity_type:'ku', title:$k, created_at:datetime(), updated_at: datetime()})",
                g=goal_uid,
                k=ku,
            )
        await s.run(
            "MATCH (owner:User {uid:$owner}), (k:Entity {uid:$k}) "
            "CREATE (owner)-[:MASTERED {mastery_score:1.0}]->(k)",
            owner=GL_OWNER,
            k=mastered_ku,
        )
        # Another user's mastery of the open Ku: a MASTERED edge, not the owner's.
        await s.run(
            "MATCH (k:Entity {uid:$k}) "
            "CREATE (:User {uid:$other})-[:MASTERED {mastery_score:1.0}]->(k)",
            other=seed_user_uid("glctx_mastery_other"),
            k=open_ku,
        )
    svc = _harness(rel_backend)

    res = await svc.get_goal_progress_dashboard(goal_uid, min_confidence=0.7)
    assert res.is_ok, res
    assert res.value["supporting_activities"]["learning_paths"] == []
    assert res.value["contributions"]["learning_contribution"] == pytest.approx(50.0)

    tally = await rel_backend.get_required_knowledge_tally(goal_uid)
    assert tally.is_ok, tally
    assert tally.value == {"required_knowledge": 2, "mastered_knowledge": 1}

    # ``clean_neo4j`` keeps User nodes; the other user was this test's alone.
    async with neo4j_driver.session() as s:
        await s.run(
            "MATCH (u:User {uid:$u}) DETACH DELETE u", u=seed_user_uid("glctx_mastery_other")
        )


@pytest.mark.asyncio
async def test_a_contributor_with_two_edges_to_the_goal_counts_once(
    neo4j_driver, rel_backend, clean_neo4j
):
    """The tally counts contributors, not edges: a duplicate edge is one contribution."""
    goal_uid = GL + "dup-goal"
    task_uid = GL + "dup-task"
    await _seed_tally_goal(neo4j_driver, goal_uid, [{"uid": task_uid, "status": "completed"}])
    async with neo4j_driver.session() as s:
        await s.run(
            "MATCH (t:Entity {uid:$t}), (g:Entity {uid:$g}) CREATE (t)-[:CONTRIBUTES_TO_GOAL]->(g)",
            t=task_uid,
            g=goal_uid,
        )

    tally = await rel_backend.get_contribution_tally(goal_uid)

    assert tally.is_ok, tally
    assert tally.value == {"total_contributions": 1, "completed_contributions": 1}


@pytest.mark.asyncio
async def test_goal_completion_forecast_reads_graph_context(neo4j_driver, rel_backend, clean_neo4j):
    """get_goal_completion_forecast's graph_context block reads off the path-aware context."""
    await _seed_goal_graph(neo4j_driver)
    svc = _harness(rel_backend)

    res = await svc.get_goal_completion_forecast(GL_GOAL, depth=1, min_confidence=0.7)
    assert res.is_ok, res
    gc = res.value["graph_context"]
    assert gc["task_support_count"] == 1
    assert gc["habit_support_count"] == 1
    assert res.value["metrics"]["cascade_impact"]["total_impact"] > 0.0


@pytest.mark.asyncio
async def test_goal_completion_forecast_reads_the_goals_tasks_and_habit_adherence(
    neo4j_driver, rel_backend, clean_neo4j
):
    """The forecast's velocity is read through the real progress service: the goal's
    progress tally (two contributing tasks, one completed) and its supporting habits'
    adherence — an essential daily habit kept one of its four days reads 0.25, below the
    0.5 the risk factors hold a habit system to."""
    goal_uid = GL + "forecast-goal"
    await _seed_owned_goal(neo4j_driver, goal_uid)
    async with neo4j_driver.session() as s:
        for task_uid, status in [
            (GL + "forecast-done", "completed"),
            (GL + "forecast-open", "active"),
        ]:
            await s.run(
                "MATCH (owner:User {uid:$owner}), (g:Entity {uid:$g}) "
                "CREATE (owner)-[:OWNS]->(t:Entity:Task {uid:$t, entity_type:'task', title:$t, "
                "user_uid:$owner, status:$status, created_at:datetime(), updated_at: datetime()})"
                "-[:CONTRIBUTES_TO_GOAL {confidence:0.95}]->(g)",
                owner=GL_OWNER,
                g=goal_uid,
                t=task_uid,
                status=status,
            )
    await _seed_supporting_habit(
        neo4j_driver, GL + "forecast-habit", goal_uid, essentiality="essential", kept_days=1
    )

    res = await _harness(rel_backend).get_goal_completion_forecast(
        goal_uid, depth=1, min_confidence=0.7
    )

    assert res.is_ok, res
    velocity = res.value["velocity_metrics"]
    assert velocity["habit_consistency_score"] == pytest.approx(0.25)
    assert velocity["task_completion_velocity"] == pytest.approx(0.25)  # 1 completed / 4 weeks
    assert res.value["graph_context"]["task_support_count"] == 2
    assert (
        "Low habit consistency - supporting routines are inconsistent" in res.value["risk_factors"]
    )
    assert (
        "No supporting habits - progress relies entirely on ad-hoc tasks"
        not in res.value["risk_factors"]
    )
    assert "Create daily/weekly habits to build momentum" in res.value["acceleration_opportunities"]


@pytest.mark.asyncio
async def test_goal_completion_forecast_without_habits_is_neutral_on_consistency(
    neo4j_driver, rel_backend, clean_neo4j
):
    """No supporting habit is no measurement: the consistency reads the neutral 0.5 —
    no "low consistency" risk — and the missing habit system is the risk named."""
    goal_uid = GL + "forecast-bare-goal"
    await _seed_owned_goal(neo4j_driver, goal_uid)

    res = await _harness(rel_backend).get_goal_completion_forecast(
        goal_uid, depth=1, min_confidence=0.7
    )

    assert res.is_ok, res
    assert res.value["velocity_metrics"]["habit_consistency_score"] == pytest.approx(0.5)
    assert res.value["velocity_metrics"]["task_completion_velocity"] == 0
    risks = res.value["risk_factors"]
    assert "No supporting habits - progress relies entirely on ad-hoc tasks" in risks
    assert "Low habit consistency - supporting routines are inconsistent" not in risks
    assert "Too few tasks defined - goal may lack concrete action plan" in risks


@pytest.mark.asyncio
async def test_goal_learning_requirements_populates_from_graph(
    neo4j_driver, rel_backend, clean_neo4j
):
    """get_goal_learning_requirements surfaces the seeded REQUIRES_KNOWLEDGE edge."""
    await _seed_goal_graph(neo4j_driver)
    svc = _harness(rel_backend)

    res = await svc.get_goal_learning_requirements(GL_GOAL, depth=1, min_confidence=0.7)
    assert res.is_ok, res
    kr = res.value["knowledge_requirements"]
    assert [k["uid"] for k in kr["required_knowledge"]] == [GL_KU]
    assert kr["total_required"] == 1
    assert res.value["learning_paths"]["available_paths"] == []  # none live
    assert res.value["metrics"]["knowledge_requirement_count"] == 1


@pytest.mark.asyncio
async def test_goal_learning_requirements_mastery_is_real_with_context(
    neo4j_driver, rel_backend, clean_neo4j
):
    """The depth fix: passing a user context with the required KU mastered closes the gap.

    Same seeded REQUIRES_KNOWLEDGE edge as above; the only difference is whether the lens
    is handed real mastery. Context-free → the KU is an open gap (the pre-fix behaviour);
    with the KU mastered → no gap, ready_to_start flips true. Proves the lens reads the Kus
    the user has mastered (``mastered_knowledge_uids``) end-to-end over the real graph, not
    a stub, and that the score they hold for one decides nothing.
    """
    await _seed_goal_graph(neo4j_driver)
    svc = _harness(rel_backend)

    # Context-free: the required KU is an open gap.
    bare = await svc.get_goal_learning_requirements(GL_GOAL, depth=1, min_confidence=0.7)
    assert bare.is_ok, bare
    assert [g["uid"] for g in bare.value["knowledge_requirements"]["knowledge_gaps"]] == [GL_KU]
    assert bare.value["learning_analysis"]["ready_to_start"] is False

    # Studied to 0.9 and not mastered: still an open gap.
    studying = SimpleNamespace(
        mastered_knowledge_uids=set(), knowledge_mastery={GL_KU: 0.9}, completed_task_uids=set()
    )
    open_gap = await svc.get_goal_learning_requirements(
        GL_GOAL, depth=1, min_confidence=0.7, user_context=studying
    )
    assert open_gap.is_ok, open_gap
    assert [g["uid"] for g in open_gap.value["knowledge_requirements"]["knowledge_gaps"]] == [GL_KU]

    # With the KU mastered in the user's context, at a low score: gap closes,
    # ready_to_start flips true.
    ctx = SimpleNamespace(
        mastered_knowledge_uids={GL_KU}, knowledge_mastery={GL_KU: 0.4}, completed_task_uids=set()
    )
    res = await svc.get_goal_learning_requirements(
        GL_GOAL, depth=1, min_confidence=0.7, user_context=ctx
    )
    assert res.is_ok, res
    kr = res.value["knowledge_requirements"]
    assert kr["knowledge_gaps"] == []
    assert [k["uid"] for k in kr["mastered_knowledge"]] == [GL_KU]
    assert kr["mastery_percentage"] == 100.0
    assert res.value["learning_analysis"]["ready_to_start"] is True


@pytest.mark.asyncio
async def test_goal_intelligence_empty_when_no_edges(neo4j_driver, rel_backend, clean_neo4j):
    """Negative control: an edge-less goal yields an OK empty context, NOT a failure."""
    async with neo4j_driver.session() as s:
        await s.run(
            "CREATE (:Entity:Goal {uid:$u, entity_type:'goal', title:$u, "
            "user_uid:$owner, status:'active', created_at:datetime(), updated_at: datetime()})",
            u=GL_GOAL_BARE,
            owner=GL_USER,
        )
    svc = _harness(rel_backend)

    dash = await svc.get_goal_progress_dashboard(GL_GOAL_BARE, min_confidence=0.7)
    assert dash.is_ok, dash
    assert dash.value["supporting_activities"]["tasks"] == []
    assert dash.value["supporting_activities"]["habits"] == []
    assert dash.value["supporting_activities"]["total_contributions"] == 0
    assert dash.value["supporting_activities"]["completed_contributions"] == 0
    assert dash.value["contributions"]["contribution_progress"] == 0.0
    assert dash.value["contributions"]["habit_contribution"] == 0.0
    assert dash.value["contributions"]["learning_contribution"] == 0.0
    assert dash.value["insights"]["needs_more_tasks"] is True
    assert dash.value["metrics"]["task_support_count"] == 0
    assert dash.value["metrics"]["has_habit_system"] is False
    # Empty context still produces the rich blocks (zeroed), not a crash.
    assert dash.value["metrics"]["cascade_impact"]["total_impact"] == 0.0
    assert dash.value["metrics"]["path_aware_context"]["max_path_depth"] == 0

    lr = await svc.get_goal_learning_requirements(GL_GOAL_BARE, depth=1, min_confidence=0.7)
    assert lr.is_ok, lr
    assert lr.value["knowledge_requirements"]["required_knowledge"] == []


@pytest.mark.asyncio
async def test_goal_dashboard_payload_is_json_serializable(neo4j_driver, rel_backend, clean_neo4j):
    """The returned payload must serialize cleanly — no PathAware* dataclass leaks.

    Guards against the #246 regression where a frozen result/dataclass in the payload
    500'd the /insights route at JSON encode. The domain ``goal`` model is replaced by a
    plain dict before encoding (routes serialize it separately); everything else — metrics,
    supporting_activities, contributions, insights, recommendations, cascade_impact,
    path_aware_context — must already be primitives/dicts (NO PathAware* leaks).
    """
    await _seed_goal_graph(neo4j_driver)
    svc = _harness(rel_backend)

    res = await svc.get_goal_progress_dashboard(GL_GOAL, min_confidence=0.7)
    assert res.is_ok, res
    payload = res.value

    serializable = {
        "supporting_activities": payload["supporting_activities"],
        "metrics": payload["metrics"],
        "contributions": payload["contributions"],
        "insights": payload["insights"],
        "recommendations": payload["recommendations"],
    }
    encoded = json.dumps(serializable, default=str)
    assert GL_TASK in encoded


@pytest.mark.asyncio
async def test_goal_dashboard_dedupes_multipath_knowledge_at_depth2(
    neo4j_driver, rel_backend, clean_neo4j
):
    """A knowledge unit reachable via two distinct REQUIRES_KNOWLEDGE paths must count once.

    The Cypher behind get_cross_domain_context does ``collect(DISTINCT {uid, distance,
    path_strength, ...})`` — DISTINCT over the whole path map, not the uid — so at depth=2
    a KU reached both directly (distance 1) and via a sub-goal (distance 2) surfaces
    twice in the ``required_knowledge`` bucket. _union_path_buckets de-dupes by uid keeping
    the STRONGEST path, so the knowledge set is the one KU, once.
    """
    dup_goal = GL + "dup-goal"
    dup_mid = GL + "dup-mid-goal"  # mid -SUBGOAL_OF-> goal; mid -REQUIRES_KNOWLEDGE-> ku
    dup_ku = GL + "dup-ku"  # also goal -REQUIRES_KNOWLEDGE-> ku (reached twice)
    async with neo4j_driver.session() as s:
        for uid in (dup_goal, dup_mid):
            await s.run(
                "CREATE (:Entity:Goal {uid:$u, entity_type:'goal', title:$u, "
                "user_uid:$owner, status:'active', created_at:datetime(), updated_at: datetime()})",
                u=uid,
                owner=GL_USER,
            )
        await s.run(
            "CREATE (:Entity {uid:$u, entity_type:'ku', title:$u, created_at:datetime(), updated_at: datetime()})",
            u=dup_ku,
        )
        for a, rel, b in [
            (dup_goal, "REQUIRES_KNOWLEDGE", dup_ku),
            (dup_mid, "SUBGOAL_OF", dup_goal),
            (dup_mid, "REQUIRES_KNOWLEDGE", dup_ku),
        ]:
            await s.run(
                f"MATCH (a {{uid:$a}}),(b {{uid:$b}}) CREATE (a)-[:{rel} {{confidence:0.95}}]->(b)",
                a=a,
                b=b,
            )
    svc = _harness(rel_backend)

    # Sanity: the raw bucket DOES carry the duplicate (proves dedup is load-bearing).
    raw = await svc.relationships.get_cross_domain_context(dup_goal, depth=2, min_confidence=0.7)
    assert raw.is_ok, raw
    dup_count = sum(1 for k in raw.value["required_knowledge"] if k["uid"] == dup_ku)
    assert dup_count >= 2, f"expected multipath duplicate, got {dup_count}"

    res = await svc.get_goal_learning_requirements(dup_goal, depth=2, min_confidence=0.7)
    assert res.is_ok, res
    ku_uids = [k["uid"] for k in res.value["knowledge_requirements"]["required_knowledge"]]
    assert ku_uids == [dup_ku]  # once, no inflation
    assert res.value["metrics"]["knowledge_requirement_count"] == 1
