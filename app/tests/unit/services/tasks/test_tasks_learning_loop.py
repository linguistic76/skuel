"""
Unit tests for Tasks adaptive learning loop (ADR-048).

Tests duration calibration via exponential moving average:
- EMA calculation correctness
- Cold-start defaults
- Ratio clamping at bounds
- Skip when missing duration data
- Performance analytics includes learned fields
- Convergence over multiple completions
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.constants import LearningLoop
from core.events.task_events import TaskCompleted
from core.models.task.task import Task
from core.services.tasks.task_event_handler_service import TaskEventHandlerService
from core.services.tasks.tasks_intelligence_service import TasksIntelligenceService
from core.utils.result_simplified import Result


def _make_task(uid="task_test_abc", duration_minutes=30, actual_minutes=45, **kwargs):
    """Create a minimal Task for testing."""
    return MagicMock(
        spec=Task,
        uid=uid,
        duration_minutes=duration_minutes,
        actual_minutes=actual_minutes,
        **kwargs,
    )


def _make_event(task_uid="task_test_abc", user_uid="user_123"):
    """Create a TaskCompleted event."""
    return TaskCompleted(
        task_uid=task_uid,
        user_uid=user_uid,
        occurred_at=datetime.now(),
    )


def _make_backend():
    """Create a mock backend with learning methods."""
    backend = AsyncMock()
    backend.get = AsyncMock()
    backend.update = AsyncMock(return_value=Result.ok(True))
    backend.find_by = AsyncMock(return_value=Result.ok([]))
    backend.get_user_learning_state = AsyncMock(return_value=Result.ok({}))
    backend.update_user_learning_state = AsyncMock(return_value=Result.ok(True))
    backend.set_predicted_duration = AsyncMock(return_value=Result.ok(True))
    return backend


def _make_event_handler(backend=None):
    """Create TaskEventHandlerService with mocked backend."""
    if backend is None:
        backend = _make_backend()
    return TaskEventHandlerService(backend=backend)


def _make_intelligence_service(backend=None):
    """Create TasksIntelligenceService with a mocked backend and relationship service.

    TasksIntelligenceService declares _require_relationships = True, so construction
    refuses without a relationship service.
    """
    if backend is None:
        backend = _make_backend()
    return TasksIntelligenceService(backend=backend, relationship_service=MagicMock())


class TestLearnFromCompletion:
    """Test duration calibration in TaskEventHandlerService.handle_task_completed."""

    @pytest.mark.asyncio
    async def test_ema_calculation_cold_start(self):
        """First completion uses EMA against default ratio of 1.0."""
        backend = _make_backend()
        task = _make_task(duration_minutes=30, actual_minutes=45)
        backend.get.return_value = Result.ok(task)
        backend.get_user_learning_state.return_value = Result.ok({})

        handler = _make_event_handler(backend)
        event = _make_event()

        await handler.handle_task_completed(event)

        # ratio = 45/30 = 1.5, EMA = 0.3 * 1.5 + 0.7 * 1.0 = 1.15
        call_args = backend.update_user_learning_state.call_args[0]
        assert call_args[0] == "user_123"
        props = call_args[1]
        assert abs(props["task_duration_ratio"] - 1.15) < 0.01
        assert props["task_completion_count"] == 1

    @pytest.mark.asyncio
    async def test_ema_calculation_with_existing_state(self):
        """Subsequent completions build on existing EMA."""
        backend = _make_backend()
        task = _make_task(duration_minutes=60, actual_minutes=60)
        backend.get.return_value = Result.ok(task)
        backend.get_user_learning_state.return_value = Result.ok(
            {"task_duration_ratio": 1.5, "task_completion_count": 5}
        )

        handler = _make_event_handler(backend)
        event = _make_event()

        await handler.handle_task_completed(event)

        # ratio = 60/60 = 1.0, EMA = 0.3 * 1.0 + 0.7 * 1.5 = 1.35
        props = backend.update_user_learning_state.call_args[0][1]
        assert abs(props["task_duration_ratio"] - 1.35) < 0.01
        assert props["task_completion_count"] == 6

    @pytest.mark.asyncio
    async def test_ratio_clamped_at_max(self):
        """Ratio is clamped to MAX_DURATION_RATIO."""
        backend = _make_backend()
        task = _make_task(duration_minutes=10, actual_minutes=100)
        backend.get.return_value = Result.ok(task)
        backend.get_user_learning_state.return_value = Result.ok({})

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        # ratio = 100/10 = 10.0 -> clamped to 3.0
        # EMA = 0.3 * 3.0 + 0.7 * 1.0 = 1.6
        props = backend.update_user_learning_state.call_args[0][1]
        assert abs(props["task_duration_ratio"] - 1.6) < 0.01

    @pytest.mark.asyncio
    async def test_ratio_clamped_at_min(self):
        """Ratio is clamped to MIN_DURATION_RATIO."""
        backend = _make_backend()
        task = _make_task(duration_minutes=100, actual_minutes=1)
        backend.get.return_value = Result.ok(task)
        backend.get_user_learning_state.return_value = Result.ok({})

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        # ratio = 1/100 = 0.01 -> clamped to 0.2
        # EMA = 0.3 * 0.2 + 0.7 * 1.0 = 0.76
        props = backend.update_user_learning_state.call_args[0][1]
        assert abs(props["task_duration_ratio"] - 0.76) < 0.01

    @pytest.mark.asyncio
    async def test_skip_when_no_estimated_duration(self):
        """Skip learning when task has no duration_minutes."""
        backend = _make_backend()
        task = _make_task(duration_minutes=None, actual_minutes=45)
        backend.get.return_value = Result.ok(task)

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        backend.update_user_learning_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_skip_when_no_actual_duration(self):
        """Skip learning when task has no actual_minutes."""
        backend = _make_backend()
        task = _make_task(duration_minutes=30, actual_minutes=None)
        backend.get.return_value = Result.ok(task)

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        backend.update_user_learning_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_skip_when_task_not_found(self):
        """Skip learning when task lookup fails."""
        backend = _make_backend()
        backend.get.return_value = Result.ok(None)

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        backend.update_user_learning_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_writes_predicted_duration_to_task(self):
        """Predicted duration is written back to the task node, outside the model's write."""
        backend = _make_backend()
        task = _make_task(duration_minutes=30, actual_minutes=45)
        backend.get.return_value = Result.ok(task)
        backend.get_user_learning_state.return_value = Result.ok({})

        handler = _make_event_handler(backend)
        await handler.handle_task_completed(_make_event())

        # predicted = round(30 * 1.15) = 34 or 35
        (task_uid, predicted), _ = backend.set_predicted_duration.call_args
        assert task_uid == "task_test_abc"
        assert 34 <= predicted <= 35
        # Learning state the Task model does not declare: the model's write would refuse it.
        backend.update.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_error_is_swallowed(self):
        """Neo4j errors in handle_task_completed don't propagate."""
        from neo4j.exceptions import ServiceUnavailable

        backend = _make_backend()
        backend.get.side_effect = ServiceUnavailable("DB down")

        handler = _make_event_handler(backend)
        # Should not raise
        await handler.handle_task_completed(_make_event())

    @pytest.mark.asyncio
    async def test_convergence_over_multiple_completions(self):
        """EMA converges toward consistent ratio over repeated completions."""
        backend = _make_backend()
        handler = _make_event_handler(backend)

        # Simulate 10 completions where actual is always 1.5x estimated
        current_ratio = LearningLoop.DEFAULT_DURATION_RATIO
        for i in range(10):
            task = _make_task(duration_minutes=60, actual_minutes=90)
            backend.get.return_value = Result.ok(task)
            backend.get_user_learning_state.return_value = Result.ok(
                {"task_duration_ratio": current_ratio, "task_completion_count": i}
            )

            await handler.handle_task_completed(_make_event())

            props = backend.update_user_learning_state.call_args[0][1]
            current_ratio = props["task_duration_ratio"]

        # After 10 samples at 1.5x, EMA should be close to 1.5
        assert abs(current_ratio - 1.5) < 0.05


class TestPerformanceAnalyticsLearningFields:
    """Test that get_performance_analytics includes learned fields."""

    @pytest.mark.asyncio
    async def test_includes_learning_state_when_present(self):
        backend = _make_backend()
        backend.find_by.return_value = Result.ok([])
        backend.get_user_learning_state.return_value = Result.ok(
            {"task_duration_ratio": 1.3, "task_completion_count": 8}
        )

        service = _make_intelligence_service(backend)
        result = await service.get_performance_analytics("user_123")

        assert result.is_ok
        ls = result.value["learning_state"]
        assert ls["learned_duration_ratio"] == 1.3
        assert ls["learning_sample_count"] == 8
        assert ls["has_sufficient_learning_data"] is True

    @pytest.mark.asyncio
    async def test_insufficient_learning_data(self):
        backend = _make_backend()
        backend.find_by.return_value = Result.ok([])
        backend.get_user_learning_state.return_value = Result.ok(
            {"task_duration_ratio": 1.1, "task_completion_count": 3}
        )

        service = _make_intelligence_service(backend)
        result = await service.get_performance_analytics("user_123")

        assert result.is_ok
        ls = result.value["learning_state"]
        assert ls["has_sufficient_learning_data"] is False

    @pytest.mark.asyncio
    async def test_empty_learning_state(self):
        backend = _make_backend()
        backend.find_by.return_value = Result.ok([])
        backend.get_user_learning_state.return_value = Result.ok({})

        service = _make_intelligence_service(backend)
        result = await service.get_performance_analytics("user_123")

        assert result.is_ok
        ls = result.value["learning_state"]
        assert ls["learned_duration_ratio"] is None
        assert ls["learning_sample_count"] == 0
        assert ls["has_sufficient_learning_data"] is False
