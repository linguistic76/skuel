"""
Context & Planning Mixin — UserService
========================================

The context/planning bridge: UserContext building, the rich-context cache
orchestration (peek / build-and-cache), the profile-hub statistical view,
and the daily-work-plan intelligence entry point.

Part of user_service.py decomposition (July 2026).
See: /docs/patterns/SERVICE_DECOMPOSITION_RULE.md
"""

from __future__ import annotations

import asyncio
import functools
from typing import TYPE_CHECKING

from core.constants import KnowledgeLinkConfidence
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core.models.context_types import DailyWorkPlan
    from core.models.type_hints import UserUID
    from core.models.user import User
    from core.services.user.intelligence import UserContextIntelligenceFactory
    from core.services.user.unified_user_context import RichUserContext, UserContext
    from core.services.user.user_activity_service import UserActivityService
    from core.services.user.user_context_builder import UserContextBuilder
    from core.services.user.user_stats_aggregator import UserStatsAggregator
    from core.services.user_stats_types import ProfileHubData

logger = get_logger(__name__)


class _ContextPlanningMixin:
    """
    Context building, caching, and planning-intelligence methods for UserService.

    Declares class-level attributes used by these methods so mypy
    resolves them without runtime cost.
    """

    # Populated by UserService.__init__
    stats: UserStatsAggregator | None
    context_builder: UserContextBuilder | None
    activity: UserActivityService
    intelligence_factory: UserContextIntelligenceFactory | None
    # The rich builds in flight, by (user, min_confidence): concurrent readers of one
    # user's context on a cold cache await the one MEGA-QUERY instead of each running it.
    _rich_context_builds: dict[tuple[UserUID, float], asyncio.Task[Result[RichUserContext]]]
    # Delegation method defined on the facade — typed so calls stay checked
    get_user: Callable[[UserUID], Awaitable[Result[User | None]]]

    async def get_user_context(self, user_uid: UserUID) -> Result[UserContext]:
        """
        Get UserContext for a user (public API for Askesis and other services).

        This method exposes the internal _build_user_context() functionality
        for services that need rich user context (like Askesis AI assistant).

        Args:
            user_uid: User's unique identifier

        Returns:
            Result containing UserContext with all domain activity data

        Note:
            For statistical views, use get_profile_hub_data() instead.
            For rich entity details, use get_rich_unified_context() instead.
        """
        # Get user first
        user_result = await self.get_user(user_uid)
        if user_result.is_error:
            return Result.fail(user_result)

        if not user_result.value:
            return Result.fail(Errors.not_found(resource="User", identifier=user_uid))

        user = user_result.value

        # Build and return UserContext
        return await self._build_user_context(user_uid, user)

    async def get_profile_hub_data(self, user_uid: UserUID) -> Result[ProfileHubData]:
        """
        Get aggregated data for user profile hub.

        Pattern 3C + UserContext Integration:
        - Builds UserContext from domain queries (single source of truth)
        - Uses ProfileHubData.from_context() to compute statistical view
        - Returns strongly-typed ProfileHubData with full context

        Args:
            user_uid: User's unique identifier

        Returns:
            Result[ProfileHubData]: Strongly-typed profile hub data with frozen dataclasses

        Raises:
            ValueError: If stats aggregator not initialized (driver required)
        """
        if not self.stats:
            return Result.fail(
                Errors.system(
                    message="ProfileHubData requires Neo4j driver - initialize UserService with driver"
                )
            )

        return await self.stats.get_profile_hub_data(user_uid)

    async def _build_user_context(self, user_uid: UserUID, user: User) -> Result[UserContext]:
        """
        Build UserContext from domain queries.

        INTERNAL METHOD: Used by UserStatsAggregator.

        Args:
            user_uid: User's unique identifier
            user: User entity

        Returns:
            Result[UserContext] with complete domain awareness
        """
        if not self.context_builder:
            return Result.fail(Errors.system(message="Context building requires Neo4j driver"))

        return await self.context_builder.build_user_context(user_uid, user)

    def peek_cached_context(self, user_uid: UserUID) -> RichUserContext | None:
        """Cache-hit-only context access — NEVER builds (no MEGA-QUERY, ever).

        For latency-sensitive surfaces (the keystroke-driven /search path)
        that want to enrich opportunistically when a rich context is already
        warm, and silently do without one when it isn't. Use
        ``get_rich_unified_context`` when you need a context unconditionally.
        """
        if self.activity is None:
            return None
        return self.activity.get_valid_context(user_uid)

    async def get_rich_unified_context(
        self, user_uid: UserUID, min_confidence: float = KnowledgeLinkConfidence.FLOOR
    ) -> Result[RichUserContext]:
        """
        Get COMPLETE UserContext with BOTH standard AND rich fields.

        **CACHE:** served from ``UserContextCache`` (5-minute TTL) with event-driven
        invalidation.
        - Cache hit: returns the cached context without a database query
        - Cache miss: builds the context with the MEGA-QUERY and caches the result
        - Invalidation: domain events (TaskCompleted, GoalAchieved, EntityLinksChanged, …)
          clear the owner's entry

        **ARCHITECTURE:** the MEGA-QUERY (``UserContextBuilder.build_rich``) is
        one concurrent round-trip — one plan-cached statement per read family, merged into one
        map, plus the reads beside them — and it fetches:
        1. **Standard context fields** (UIDs, relationships, metadata)
           - active_task_uids, active_goal_uids, active_habit_uids
           - habit_streaks, knowledge_mastery, goal_progress
           - tasks_by_goal, overdue_task_uids, etc.

        2. **Rich context fields** (full entities + graph neighborhoods)
           - entities_rich: {"tasks": [{entity: Task, graph_context: {...}}, ...], "goals": [...], ...}
           - knowledge_units_rich: {uid: {ku: Ku, graph_context: {prerequisites, dependents}}, ...}

        Args:
            user_uid: User's unique identifier
            min_confidence: Minimum relationship confidence (default
                ``KnowledgeLinkConfidence.FLOOR``)

        Returns:
            Result[UserContext] with the rich fields populated

        Performance:
            - Cache hit: ~1-5ms (no database query)
            - Cache miss: ~800ms-2s (MEGA-QUERY runs)
            - Expected cache hit rate: ~80% during active user sessions

        Usage:
            # Dashboard view - needs full entity data
            context_result = await user_service.get_rich_unified_context(user_uid)
            context = context_result.value

            # Access lightweight UIDs (standard context)
            task_uids = context.active_task_uids # ✅ Populated from MEGA-QUERY

            # Access rich entities with graph neighborhoods
            for task_data in context.entities_rich.get("tasks", []):  # ✅ Populated from MEGA-QUERY
                task = task_data["entity"]  # a Task: task.title, task.status, task.due_date
                graph_context = task_data["graph_context"]

                # Use subtasks, dependencies, required and applied knowledge, etc.
                subtasks = graph_context["subtasks"]
                dependencies = graph_context["dependencies"]
                required = graph_context["required_knowledge"]
                knowledge = graph_context["applied_knowledge"]
        """
        if not self.context_builder:
            return Result.fail(Errors.system(message="Rich context building requires Neo4j driver"))

        # ========================================================================
        # STEP 1: Check cache first (5-minute TTL with event-driven invalidation)
        # ========================================================================
        if self.activity:
            cached_context = self.activity.get_valid_context(user_uid)
            if cached_context:
                logger.debug(
                    "Rich context cache HIT", extra={"user_uid": user_uid, "cache_age_seconds": 0}
                )
                return Result.ok(cached_context)

            logger.debug(
                "Rich context cache MISS - building from database", extra={"user_uid": user_uid}
            )

        # ========================================================================
        # STEP 2: Cache miss - build from database (the MEGA-QUERY), single-flight
        # ========================================================================
        # Use builder-owned user resolution to avoid duplicating lookup/error handling
        # and keep MEGA-QUERY orchestration in a single place. Readers that miss
        # together — the six Insights cards loading one page, the Today surface
        # beside the sidebar — share one build: the first starts it, the rest await
        # it. ``shield`` keeps one reader's cancellation from cancelling the build
        # under the others; the task removes itself when it settles.
        key = (user_uid, min_confidence)
        in_flight = self._rich_context_builds.get(key)
        if in_flight is None:
            in_flight = asyncio.create_task(
                self.context_builder.build_rich(user_uid, min_confidence=min_confidence)
            )
            self._rich_context_builds[key] = in_flight
            in_flight.add_done_callback(functools.partial(self._forget_rich_build, key))
        context_result = await asyncio.shield(in_flight)

        if context_result.is_error:
            return context_result

        # ========================================================================
        # STEP 3: Cache the freshly-built context
        # ========================================================================
        context = context_result.value
        if self.activity:
            self.activity.cache_context(user_uid, context)
            logger.debug(
                "Rich context cached",
                extra={"user_uid": user_uid, "cache_ttl_seconds": 300},  # 5 minutes
            )

        return Result.ok(context)

    def _forget_rich_build(
        self, key: tuple[UserUID, float], _task: asyncio.Task[Result[RichUserContext]]
    ) -> None:
        """Drop a settled build so the next miss starts a fresh one."""
        self._rich_context_builds.pop(key, None)

    async def get_daily_work_plan(
        self,
        user_uid: UserUID,
        prioritize_life_path: bool = True,
        respect_capacity: bool = True,
    ) -> Result[DailyWorkPlan]:
        """
        Get optimal daily work plan for a user.

        🎯 THE FLAGSHIP METHOD - What should I focus on TODAY?

        This synthesizes across ALL domains to create an optimal daily plan:
        - Learning: Knowledge ready to learn + aligned with goals
        - Tasks: Today's tasks + high-impact tasks + overdue tasks
        - Habits: The habits that recur today and are not done today — the
          highest-ranked, then daily habits
        - Goals: Goals nearing deadline + primary goal focus
        - Events: Today's events

        Considers:
        - User capacity (available_minutes_daily)
        - Life path alignment (if prioritize_life_path=True)

        Args:
            user_uid: User's unique identifier
            prioritize_life_path: Weight life path alignment highly
            respect_capacity: Don't exceed available time

        Returns:
            Result[DailyWorkPlan]: Complete daily plan with rationale and priorities
        """
        # Check if intelligence factory is available
        if not self.intelligence_factory:
            return Result.fail(
                Errors.system(
                    message="Intelligence factory not available",
                    operation="get_daily_work_plan",
                )
            )

        # Build rich user context — intelligence methods consume rich-only fields.
        context_result = await self.get_rich_unified_context(user_uid)
        if context_result.is_error:
            return Result.fail(context_result)

        context = context_result.value

        # Create intelligence service from factory and get daily plan
        intelligence = self.intelligence_factory.create(context)
        return await intelligence.get_ready_to_work_on_today(
            prioritize_life_path=prioritize_life_path,
            respect_capacity=respect_capacity,
        )
