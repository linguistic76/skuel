"""A stamp an answer carries names its moment, in aware UTC, whatever zone the process runs in.

Each case runs one real producer with the process's clock on ``Asia/Bangkok`` and held at one
instant. Its stamp must be that instant with UTC's offset written on it: text that ends in
``+00:00``, or an aware ``datetime``. The stamps of the analytics and transcription
routes are held beside those routes' other tests in ``tests/unit/adapters/``.

Beside them, an elapsed time: how long a call took is read from a clock that is not the wall
clock, so moving the wall clock during the call does not change the answer.

See: /docs/decisions/ADR-089-instants-utc-days-in-a-zone.md
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
import time_machine

from core.infrastructure.monitoring.metrics_cache import (
    CachedContextMetrics,
    CachedEventMetrics,
    CachedHandlerMetrics,
)
from core.models.enums import Domain
from core.models.enums.entity_enums import AnalyticsDomain
from core.models.graph_context import create_graph_context, create_intelligence_insight
from core.models.pathways.lp_position import create_lp_position
from core.models.query_types import QueryIntent
from core.models.type_hints import UserUID
from core.services.analytics_service import AnalyticsService
from core.services.askesis.user_state_analyzer import UserStateAnalyzer
from core.services.content_enrichment_service import ContentEnrichmentService
from core.services.infrastructure.graph_record_transformer import (
    build_graph_context_from_domain_context,
)
from core.services.lp.lp_intelligence_service import LpIntelligenceService
from core.services.lp_intelligence.learning_state_analyzer import LearningStateAnalyzer
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.services.system_service import SystemService
from core.services.tasks.tasks_intelligence_service import TasksIntelligenceService
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_service import UserContextService
from core.utils.result_simplified import Errors, Result
from tests.helpers.forced_zone import forced_zone

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core.services.user.user_context_builder import UserContextBuilder
    from core.services.user_service import UserService

USER = UserUID("user_0123456789abcdef")
PATH = "lp.stamps.path"
#: 20:30 UTC is 03:30 on the next day in Bangkok: a stamp on the process's clock differs
#: from this one in its day as well as its hour.
HELD = datetime(2027, 1, 2, 20, 30, 15, tzinfo=UTC)


async def _metrics_cache() -> list[object]:
    handler = CachedHandlerMetrics(handler_name="h", event_type="task.completed")
    handler.record_execution(1.0)
    event = CachedEventMetrics(event_type="task.completed")
    event.record_publication(1.0, handlers_called=1)
    context = CachedContextMetrics(user_uid=USER)
    context.record_invalidation(1.0, "test", [])
    return [
        handler.to_dict()["first_call_at"],
        handler.to_dict()["last_call_at"],
        handler.recent_executions[0]["timestamp"],
        event.to_dict()["first_published_at"],
        event.to_dict()["last_published_at"],
        event.recent_publications[0]["timestamp"],
        context.to_dict()["first_invalidation_at"],
        context.to_dict()["last_invalidation_at"],
        context.recent_invalidations[0]["timestamp"],
    ]


async def _graph_contexts() -> list[object]:
    return [
        create_graph_context("task_a", Domain.TASKS, "relationship", [], []).query_timestamp,
        build_graph_context_from_domain_context(
            [], "task_a", Domain.TASKS, QueryIntent.RELATIONSHIP, 1
        ).query_timestamp,
        create_intelligence_insight("pattern", "t", "d", 0.5, [], []).discovered_at,
    ]


async def _learner_position() -> list[object]:
    return [create_lp_position(USER, [], set()).generated_at]


async def _analytics_report() -> list[object]:
    service = AnalyticsService()
    metrics = AsyncMock(return_value=Result.ok({"total_count": 1}))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(service, "_calculate_metrics", metrics)
        report = await service.generate_report(
            USER, AnalyticsDomain.TASKS, date(2027, 1, 1), date(2027, 1, 2)
        )
    return [report.value.generated_at]


async def _state_analyses() -> list[object]:
    context = RichUserContext(user_uid=USER)
    askesis = await UserStateAnalyzer().analyze_user_state(context)
    progress = MagicMock()
    progress.get_user_progress_summary = AsyncMock(
        return_value=Result.fail(Errors.database(operation="read", message="down"))
    )
    learning = await LearningStateAnalyzer(progress_backend=progress).analyze_learning_state(
        context
    )
    return [askesis.value.generated_at, learning.value.timestamp]


async def _enrichment_contexts() -> list[object]:
    backend = MagicMock()
    backend.get_journal_processing_context = AsyncMock(return_value=Result.ok([]))
    gathered = await ContentEnrichmentService(backend=backend)._gather_context(USER)
    backend.get_journal_processing_context = AsyncMock(
        return_value=Result.fail(Errors.database(operation="read", message="down"))
    )
    empty = await ContentEnrichmentService(backend=backend)._gather_context(USER)
    return [gathered.gathered_at, empty.gathered_at]


async def _path_analyses() -> list[object]:
    backend = MagicMock()
    backend.get = AsyncMock(return_value=Result.ok(MagicMock()))
    backend.validate_path_prerequisites = AsyncMock(return_value=Result.ok([]))
    backend.identify_path_blockers = AsyncMock(return_value=Result.ok([]))
    backend.get_steps_raw = AsyncMock(return_value=Result.ok([]))
    backend.get_all_knowledge_uids = AsyncMock(return_value=Result.ok(set()))
    backend.get_knowledge_scope_summary = AsyncMock(
        return_value=Result.ok(
            {"total_steps": 0, "total_unique_kus": 0, "max_prerequisite_depth": 0}
        )
    )
    path = {
        "path": {"uid": PATH, "name": "Breath"},
        "readiness_score": 1.0,
        "estimated_hours": 2,
        "reason": "ready",
    }
    backend.get_optimal_path_recommendations = AsyncMock(
        return_value=Result.ok([{"recommendations": {"recommended_paths": [path]}}])
    )
    service = LpIntelligenceService(backend=backend, ps_intelligence=MagicMock())

    validation = await service.validate_path_prerequisites(PATH)
    no_steps = await service.identify_path_blockers(PATH, USER)
    backend.identify_path_blockers = AsyncMock(
        return_value=Result.ok([{"blocker_analysis": {"blocked_steps": []}}])
    )
    blockers = await service.identify_path_blockers(PATH, USER)
    recommended = await service.get_optimal_path_recommendation(USER)
    scope = await service.analyze_path_knowledge_scope(PATH)
    gaps = await service.identify_practice_gaps(PATH)
    return [
        validation.value["validated_at"],
        no_steps.value["analyzed_at"],
        blockers.value["analyzed_at"],
        recommended.value["recommended_at"],
        scope.value["analysis_timestamp"],
        gaps.value["analysis_timestamp"],
    ]


async def _search_metrics() -> list[object]:
    service = Neo4jVectorSearchService(backend=MagicMock())
    return [service._create_metrics("breath", "vector", "Ku", [0.5], 1.0).timestamp]


async def _system_answers() -> list[object]:
    service = SystemService()
    return [
        (await service.get_health_status()).value["timestamp"],
        (await service.get_system_info()).value["timestamp"],
        (await service.validate_health_checkers()).value["timestamp"],
        (await service.check_alerts()).value["timestamp"],
    ]


async def _task_analytics() -> list[object]:
    backend = MagicMock()
    backend.find_by = AsyncMock(return_value=Result.ok([]))
    backend.get_user_learning_state = AsyncMock(return_value=Result.ok({}))
    service = TasksIntelligenceService(backend=backend, relationship_service=MagicMock())
    return [
        (await service.get_behavioral_insights(USER)).value["metadata"]["generated_at"],
        (await service.get_performance_analytics(USER)).value["metadata"]["generated_at"],
    ]


async def _context_summary() -> list[object]:
    builder = MagicMock()
    builder.build_rich = AsyncMock(return_value=Result.ok(RichUserContext(user_uid=USER)))
    service = UserContextService(
        context_builder=cast("UserContextBuilder", builder),
        user_service=cast("UserService", object()),
    )
    return [(await service.get_context_summary(USER)).value["generated_at"]]


@pytest.mark.parametrize(
    "produce",
    [
        _metrics_cache,
        _graph_contexts,
        _learner_position,
        _analytics_report,
        _state_analyses,
        _enrichment_contexts,
        _path_analyses,
        _search_metrics,
        _system_answers,
        _task_analytics,
        _context_summary,
    ],
)
@pytest.mark.asyncio
async def test_each_stamp_is_the_held_instant_in_aware_utc(
    produce: Callable[[], Awaitable[list[object]]],
) -> None:
    with forced_zone("Asia/Bangkok"), time_machine.travel(HELD.timestamp(), tick=False):
        # The premise: on this process's clock the held instant reads seven hours later.
        assert datetime.now() == HELD.replace(tzinfo=None) + timedelta(hours=7)
        stamps = await produce()

    assert stamps
    for stamp in stamps:
        if isinstance(stamp, datetime):
            assert stamp.utcoffset() == timedelta(0), stamp
            assert stamp == HELD
        else:
            assert stamp == HELD.isoformat()


@pytest.mark.asyncio
async def test_a_checkers_response_time_is_not_read_from_the_wall_clock() -> None:
    service = SystemService()

    with time_machine.travel(HELD.timestamp(), tick=False) as clock:

        async def set_the_clock_back() -> bool:
            clock.shift(timedelta(hours=-1))
            return True

        service.register_component_checker("graph", set_the_clock_back)
        answer = await service.validate_health_checkers()

    assert 0 <= answer.value["results"]["graph"]["response_time_ms"] < 60_000
