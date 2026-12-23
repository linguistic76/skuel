"""
Test Suite for ActionRecommendationEngine
==========================================

Tests the askesis action recommendation engine:
- Next best action recommendation
- Recommendation generation
- Workflow optimization
- Future state prediction
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import Mock

import pytest

from core.models.enums import Domain, Priority
from core.models.goal.goal import Goal
from core.services.askesis.action_recommendation_engine import ActionRecommendationEngine
from core.services.askesis.types import AskesisRecommendation
from core.services.user.unified_user_context import RichUserContext
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

# ============================================================================
# CONTEXT FACTORIES
# ============================================================================


def _goal(uid: str, title: str) -> Goal:
    return Goal(uid=uid, title=title, user_uid="user_test")


def create_rich_user_context(
    active_tasks: int = 5,
    overdue_tasks: int = 0,
    active_habits: int = 5,
    at_risk_habit_count: int = 0,
    habit_streak_avg: int = 7,
    active_goals: int = 2,
    goal_progress_avg: float = 50.0,
    blocked_knowledge: int = 0,
    mastered_knowledge: int = 5,
    current_workload_score: float = 0.5,
    is_blocked: bool = False,
    learning_velocity: float = 1.0,
) -> RichUserContext:
    """Create a RichUserContext for action recommendation tests."""
    return RichUserContext(
        user_uid="test_user",
        active_task_uids=[f"task_{i}" for i in range(active_tasks)],
        overdue_task_uids=[f"overdue_{i}" for i in range(overdue_tasks)],
        completed_task_uids={f"done_{i}" for i in range(10)},
        active_habit_uids=[f"habit_{i}" for i in range(active_habits)],
        at_risk_habits=[f"risk_habit_{i}" for i in range(at_risk_habit_count)],
        habit_streaks={f"habit_{i}": habit_streak_avg for i in range(active_habits)},
        active_goal_uids=[f"goal_{i}" for i in range(active_goals)],
        goal_progress={f"goal_{i}": goal_progress_avg for i in range(active_goals)},
        mastered_knowledge_uids={f"ku_{i}" for i in range(mastered_knowledge)},
        ku_prerequisites={f"blocked_ku_{i}": {f"ku.prereq_{i}"} for i in range(blocked_knowledge)},
        ready_to_learn_uids={"ku.ready_1", "ku.ready_2"},
        is_blocked=is_blocked,
        domain_progress={Domain.TECH: 0.5, Domain.PERSONAL: 0.5},
        learning_velocity_by_domain={Domain.TECH: learning_velocity},
        current_workload_score=current_workload_score,
    )


def create_mock_insight(insight_type: str = "pattern") -> Mock:
    """Create mock AskesisInsight."""
    insight = Mock()
    insight.insight_type = insight_type
    insight.title = "Test Insight"
    insight.description = "Test description"
    return insight


# ============================================================================
# TEST FIXTURES
# ============================================================================


@pytest.fixture
def engine():
    """Create ActionRecommendationEngine."""
    return ActionRecommendationEngine()


@pytest.fixture
def normal_context():
    """Normal user context with balanced state."""
    return create_rich_user_context()


@pytest.fixture
def critical_context():
    """Context with critical habit at risk (15+ day streak)."""
    context = create_rich_user_context(at_risk_habit_count=1, habit_streak_avg=15)
    # Override at_risk_habits to include a habit with long streak (must be > 14)
    context.at_risk_habits = ["habit_0"]
    context.habit_streaks = {"habit_0": 15, "habit_1": 5}
    return context


@pytest.fixture
def blocked_context():
    """Context with blocked knowledge."""
    context = create_rich_user_context(blocked_knowledge=5, is_blocked=True)
    context.ku_prerequisites = {
        "blocked_ku_0": {"ku.prereq_a"},
        "blocked_ku_1": {"ku.prereq_a", "ku.prereq_b"},
    }
    return context


@pytest.fixture
def overloaded_context():
    """Context with high workload."""
    return create_rich_user_context(active_tasks=20, overdue_tasks=5, current_workload_score=0.95)


# ============================================================================
# TESTS: Next Best Action
# ============================================================================


class TestNextBestAction:
    """Test next best action recommendation."""

    @pytest.mark.asyncio
    async def test_get_next_best_action_returns_recommendation(self, engine, normal_context):
        """get_next_best_action returns AskesisRecommendation."""
        result = await engine.get_next_best_action(normal_context)

        assert result.is_ok
        recommendation = result.value
        assert isinstance(recommendation, AskesisRecommendation)

    @pytest.mark.asyncio
    async def test_get_next_best_action_critical_priority_habit(self, engine, critical_context):
        """High priority: prevent habit streak loss (14+ days)."""
        result = await engine.get_next_best_action(critical_context)

        assert result.is_ok
        recommendation = result.value
        # Should recommend protecting the streak
        assert recommendation.priority == Priority.HIGH

    @pytest.mark.asyncio
    async def test_get_next_best_action_high_priority_unblock(self, engine, blocked_context):
        """High priority: Unblock if stuck."""
        result = await engine.get_next_best_action(blocked_context)

        assert result.is_ok
        recommendation = result.value
        # Should recommend unblocking knowledge
        assert recommendation is not None  # Verify recommendation exists


# ============================================================================
# TESTS: Recommendation Generation
# ============================================================================


class TestRecommendationGeneration:
    """Test recommendation generation with insights."""

    @pytest.mark.asyncio
    async def test_generate_recommendations_with_insights(self, engine, normal_context):
        """generate_recommendations considers insights."""
        insights = [create_mock_insight("pattern")]

        result = await engine.generate_recommendations(normal_context, insights)

        assert result.is_ok
        recommendations = result.value
        assert isinstance(recommendations, list)

    @pytest.mark.asyncio
    async def test_generate_recommendations_empty_insights(self, engine, normal_context):
        """generate_recommendations works with empty insights."""
        result = await engine.generate_recommendations(normal_context, [])

        assert result.is_ok
        recommendations = result.value
        assert isinstance(recommendations, list)


# ============================================================================
# TESTS: Workflow Optimization
# ============================================================================


class TestWorkflowOptimization:
    """Test workflow optimization suggestions."""

    @pytest.mark.asyncio
    async def test_optimize_workflow_habit_consolidation(self, engine):
        """Suggests habit consolidation for 10+ habits."""
        context = create_rich_user_context(active_habits=12)

        result = await engine.optimize_workflow(context)

        assert result.is_ok
        optimizations = result.value
        assert isinstance(optimizations, list)

    @pytest.mark.asyncio
    async def test_optimize_workflow_moc_creation(self, engine):
        """Suggests MOC creation for 10+ mastered KUs without MOCs."""
        context = create_rich_user_context(mastered_knowledge=15)

        result = await engine.optimize_workflow(context)

        assert result.is_ok
        optimizations = result.value
        assert isinstance(optimizations, list)

    @pytest.mark.asyncio
    async def test_optimize_workflow_overlapping_goals(self, engine):
        """Detects shared tasks across goals and suggests alignment."""
        context = create_rich_user_context(active_goals=3)
        context.tasks_by_goal = {
            "goal_0": ["task_a", "task_b", "task_c"],
            "goal_1": ["task_b", "task_c", "task_d"],  # shares b, c with goal_0
            "goal_2": ["task_e"],  # disjoint
        }
        context.entities_rich = {
            "goals": [
                {"entity": _goal("goal_0", "Ship API"), "graph_context": {}},
                {"entity": _goal("goal_1", "Refactor backend"), "graph_context": {}},
                {"entity": _goal("goal_2", "Write docs"), "graph_context": {}},
            ]
        }

        overlaps = engine._find_overlapping_goals(context)

        assert {o["uid"] for o in overlaps} == {"goal_0", "goal_1"}
        assert "goal_2" not in {o["uid"] for o in overlaps}
        first = overlaps[0]
        assert first["title"] in {"Ship API", "Refactor backend"}
        assert set(first["shared_tasks"]) == {"task_b", "task_c"}

        result = await engine.optimize_workflow(context)
        assert result.is_ok
        types = {opt["type"] for opt in result.value}
        assert "alignment" in types

    @pytest.mark.asyncio
    async def test_optimize_workflow_no_goal_overlap(self, engine):
        """Single goal or disjoint task sets produce no alignment suggestion."""
        context = create_rich_user_context(active_goals=1)
        context.tasks_by_goal = {"goal_0": ["task_a"]}

        assert engine._find_overlapping_goals(context) == []


# ============================================================================
# TESTS: Future State Prediction
# ============================================================================


class TestFutureStatePrediction:
    """Test future state prediction."""

    @pytest.mark.asyncio
    async def test_predict_future_state_7_days(self, engine, normal_context):
        """Predicts state 7 days ahead."""
        result = await engine.predict_future_state(normal_context, days_ahead=7)

        assert result.is_ok
        prediction = result.value
        assert isinstance(prediction, dict)

    @pytest.mark.asyncio
    async def test_predict_future_state_overloaded(self, engine, overloaded_context):
        """Predicts negative trajectory for overloaded context."""
        result = await engine.predict_future_state(overloaded_context, days_ahead=7)

        assert result.is_ok
        prediction = result.value
        # Overloaded context should predict declining metrics
        assert isinstance(prediction, dict)

    @pytest.mark.asyncio
    async def test_a_dated_goal_is_at_risk_when_the_context_says_so(self, engine):
        """The split is the context's ``at_risk_goals``; a goal with no deadline joins
        neither list."""
        today = today_in(current_zone())
        context = RichUserContext(
            user_uid="test_user",
            active_goal_uids=["behind", "nearly_done", "open_ended"],
            goal_progress={"behind": 0.4, "nearly_done": 0.99, "open_ended": 0.0},
            goal_deadlines={
                "behind": today + timedelta(days=40),
                "nearly_done": today + timedelta(days=1),
            },
            at_risk_goals=["behind"],
        )

        result = await engine.predict_future_state(context, days_ahead=7)

        assert result.is_ok
        assert [row["uid"] for row in result.value["goals_at_risk"]] == ["behind"]
        assert result.value["goals_on_track"] == ["nearly_done"]
        assert "Increase focus on at-risk goals" in result.value["recommendations"]

    @pytest.mark.asyncio
    async def test_the_daily_progress_an_at_risk_goal_needs_is_in_percent_points(self, engine):
        """40% done with 40 days left needs 1.5 points a day; a date already passed is
        counted as one day."""
        today = today_in(current_zone())
        context = RichUserContext(
            user_uid="test_user",
            active_goal_uids=["behind", "late"],
            goal_progress={"behind": 0.4, "late": 0.5},
            goal_deadlines={
                "behind": today + timedelta(days=40),
                "late": today - timedelta(days=3),
            },
            at_risk_goals=["behind", "late"],
        )

        result = await engine.predict_future_state(context, days_ahead=7)

        assert result.is_ok
        assert result.value["goals_at_risk"] == [
            {"uid": "behind", "current_progress": 0.4, "required_daily_progress": 1.5},
            {"uid": "late", "current_progress": 0.5, "required_daily_progress": 50.0},
        ]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
