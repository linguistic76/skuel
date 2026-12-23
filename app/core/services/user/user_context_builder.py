"""
User Context Builder - Unified Context Building Orchestration
==============================================================

**REFACTORED (December 2025):** Decomposed from 2,102 lines to ~200 lines.

This module orchestrates context building by composing:
- user_context_queries.py - Cypher query definitions and execution
- user_context_extractor.py - Parse query results into structured data
- user_context_populator.py - Populate UserContext fields

Previous Architecture (single file, 2,100+ lines):
- All queries inline
- All extraction logic inline
- All population logic inline
- ~440 lines of deprecated methods

Current Architecture (4 files, ~1,600 lines total):
- user_context_builder.py (THIS FILE) - Orchestration only (~200 lines)
- user_context_queries.py - Query definitions (~700 lines)
- user_context_extractor.py - Data extraction (~400 lines)
- user_context_populator.py - Context population (~300 lines)

Responsibilities:
- Orchestrating context building across modules
- User resolution via UserService
- Error handling and Result[T] wrapping
- Public API surface (build, build_rich, build_user_context, build_rich_user_context)
"""

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING

from core.constants import KnowledgeLinkConfidence
from core.models.type_hints import UserUID
from core.models.user import User
from core.services.user import UserContext
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_extractor import UserContextExtractor
from core.services.user.user_context_populator import UserContextPopulator
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.report_periods import UnknownReportPeriodError, resolve_report_period
from core.utils.result_simplified import Errors, Result
from core.utils.zone_context import current_zone, zone_scope

if TYPE_CHECKING:
    from core.ports.query_types import CurrentPathStepItem, MasteredPathStepItem
    from core.ports.user_context_protocols import UserContextQueryOperations
    from core.services.ps_engagement import PsEngagementService
    from core.services.ps_engagement.engagement import Engagement
    from core.services.user_service import UserService
    from core.services.zpd.zpd_service import ZPDService

logger = get_logger(__name__)


class UserContextBuilder:
    """
    Build rich UserContext from Neo4j graph queries.

    This service orchestrates context building across all domains:
    - Tasks: Active, completed, overdue, today's tasks
    - Habits: Active habits, streaks, completion rates
    - Goals: Active, completed goals, progress tracking
    - Learning: Mastered knowledge, enrolled paths, mastery scores
    - Events: Upcoming events, today's events

    The resulting UserContext carries UIDs,
    relationships, and computed metrics.

    Architecture:
    - Composes QueryExecutor, Extractor, and Populator
    - Returns UserContext (read-only aggregate - mutations via domain services)
    - Used by ProfileHubData generation (Pattern 3C)
    """

    def __init__(
        self,
        query_executor: UserContextQueryOperations,
        user_service: UserService | None = None,
    ) -> None:
        """
        Initialize context builder with composed modules.

        Args:
            query_executor: MEGA / CONSOLIDATED query execution. Built at the
                composition root and injected so this central module never
                imports the adapter (ADR-044 / SKUEL022 / SKUEL023).
            user_service: UserService for user resolution (enables simplified build() API)

        Raises:
            ValueError: If query_executor is None

        Note:
            user_service can be wired post-construction to resolve circular dependencies.
            When user_service is available, use build(user_uid) for the simplified API.
            When user_service is None, use build_user_context(user_uid, user) instead.
        """
        if query_executor is None:
            raise ValueError("UserContextQueryExecutor is required for context building")

        self.user_service = user_service
        self.zpd_service: ZPDService | None = None
        # PsEngagementService is post-wired by services_bootstrap/_intelligence_hub.py
        # alongside zpd_service. ps_engagement is core-tier, but UserContextBuilder
        # is constructed before template_services run, so it can't be a ctor arg.
        self.ps_engagement_service: PsEngagementService | None = None

        # Compose modules for separation of concerns. The query executor (whose
        # MEGA / CONSOLIDATED Cypher lives below the boundary, ADR-044) is injected.
        self._query_executor = query_executor
        self._extractor = UserContextExtractor()
        self._populator = UserContextPopulator()

    async def _resolve_user(self, user_uid: UserUID, operation: str) -> Result[User]:
        """
        Resolve user from UserService.

        Internal helper that encapsulates user lookup and error handling,
        eliminating duplication between build() and build_rich().
        """
        if not self.user_service:
            return Result.fail(
                Errors.system(
                    message="UserContextBuilder.user_service not configured. "
                    "Wire user_service post-construction or call the build_* methods "
                    "that accept a User instance.",
                    operation=operation,
                )
            )

        user_result = await self.user_service.get_user(user_uid)
        if user_result.is_error:
            return Result.fail(user_result)

        user = user_result.value
        if not user:
            return Result.fail(Errors.not_found(resource="User", identifier=user_uid))

        return Result.ok(user)

    def _finalize_context(self, context: UserContext) -> None:
        """
        Apply final derived calculations to context.

        Single choke point for all derived field computation,
        preventing "derived field drift" between standard/rich paths.

        WORKLOAD AUTHORITY: UserContext.calculate_current_workload() is the
        single authority for workload calculation. This method delegates to it
        rather than duplicating the logic. If workload calculation needs to change,
        modify UserContext.calculate_current_workload(), not here.

        STATE FLAGS: ``is_overwhelmed`` is the score at its cap, so it follows the
        score at both depths. ``is_blocked`` is ``blocked_knowledge_uids`` not
        empty; the prerequisite map behind it is the rich build's, so the flag is
        False on every standard context.
        """
        # Delegate workload calculation to UserContext (single authority)
        context.current_workload_score = context.calculate_current_workload()
        context.is_overwhelmed = context.current_workload_score >= 1.0
        context.is_blocked = bool(context.blocked_knowledge_uids)

    # ========================================================================
    # SIMPLIFIED API - Builder Owns User Resolution (Preferred)
    # ========================================================================

    async def build(self, user_uid: UserUID) -> Result[UserContext]:
        """
        Build UserContext for user - handles user resolution internally.

        **ARCHITECTURE (November 26, 2025): Builder Owns User Resolution**

        This is the PRIMARY method for building context. It encapsulates:
        1. User resolution (fetching User from UserService)
        2. Context building (graph queries)
        3. Error handling (returns Result[UserContext])

        Benefits:
        - Single responsibility: Builder builds, consumers use
        - No repetitive user lookup in every service method
        - Clean API: Just pass user_uid, get context

        Args:
            user_uid: User identifier

        Returns:
            Result[UserContext] with complete domain awareness

        Raises:
            Result.fail if user_service not configured or user not found

        Example:
            context_result = await context_builder.build(user_uid)
            if context_result.is_error:
                return context_result
            context = context_result.value
        """
        user_result = await self._resolve_user(user_uid, "build")
        if user_result.is_error:
            return Result.fail(user_result)
        return await self.build_user_context(user_uid, user_result.value)

    async def build_rich(
        self,
        user_uid: UserUID,
        min_confidence: float = KnowledgeLinkConfidence.FLOOR,
        window: str = "30d",
    ) -> Result[RichUserContext]:
        """
        Build COMPLETE UserContext with rich fields - handles user resolution internally.

        **ARCHITECTURE (November 26, 2025): Builder Owns User Resolution**

        This is the simplified API for build_rich_user_context(). It encapsulates:
        1. User resolution (fetching User from UserService)
        2. Rich context building (the MEGA-QUERY — one statement per read family, graph neighborhoods)
        3. Error handling (returns Result[UserContext])

        Use this when you need full entities + graph neighborhoods, not just UIDs.

        Args:
            user_uid: User identifier
            min_confidence: Minimum relationship confidence (default
                ``KnowledgeLinkConfidence.FLOOR``)
            window: The report-period token the touched-entity window starts at — a
                trailing window ("7d", "14d", "30d", "90d") or a calendar period
                ("2026-W37", "2026-09"; ``core/utils/report_periods.py``). Active
                entities are always included; completed entities from the period's
                start on. Default "30d"; an unknown token is a validation failure.

        Returns:
            Result[UserContext] with the rich fields filled.
            context.entities_rich["tasks"], context.entities_rich["goals"], etc.

        Example:
            context_result = await context_builder.build_rich(user_uid)
            if context_result.is_error:
                return context_result
            context = context_result.value
            # Access rich data: context.entities_rich["tasks"], context.entities_rich["goals"], etc.
        """
        user_result = await self._resolve_user(user_uid, "build_rich")
        if user_result.is_error:
            return Result.fail(user_result)
        return await self.build_rich_user_context(
            user_uid, user_result.value, min_confidence, window=window
        )

    # ========================================================================
    # FULL API - Caller Provides User (Backward Compatibility)
    # ========================================================================

    @with_error_handling("build_user_context", error_type="system", uid_param="user_uid")
    async def build_user_context(self, user_uid: UserUID, user: User) -> Result[UserContext]:
        """
        Build UserContext from domain queries (standard path).

        **PERFORMANCE OPTIMIZATION (November 17, 2025):**
        Uses consolidated single-query approach instead of 5 separate sequential queries.
        This reduces database round trips from 5-9 to 1-2 (3-5x performance improvement).

        This is THE source of truth - contains all UIDs, relationships, and domain awareness.
        ProfileHubData stats are computed FROM this context.

        Args:
            user_uid: User's unique identifier
            user: User entity

        Returns:
            Result[UserContext] with complete domain awareness

        Process:
            1. Initialize context with user identity
            2. Fetch ALL domain data in single consolidated query (optimized)
            3. Calculate derived fields (workload score, etc.)
        """
        # The context's calendar values are the user's, whoever asked for them.
        with zone_scope(user.zone()):
            return await self._user_context_in_zone(user_uid, user)

    async def _user_context_in_zone(self, user_uid: UserUID, user: User) -> Result[UserContext]:
        """The standard build, run in the context user's zone (``build_user_context``)."""
        # User.title stores the username (inherited from BaseEntity, see user.py line 101-102)
        # This mapping is intentional: User uses title for username, UserContext exposes it as username
        # Initialize context with user identity
        context = UserContext(
            user_uid=user_uid,
            username=user.title,
            email=user.email,
            display_name=user.display_name or user.title,
            user_role=user.role,
            dual_track_checkins=user.dual_track_checkins or {},
            knowledge_checkins=user.knowledge_checkins or {},
        )

        # Populate preferences from the parsed User model — the :User node
        # stores them as a JSON-string blob, so the resolved User (not node
        # properties) is the authoritative source.
        self._populator.populate_user_preferences(context, user.preferences)

        # Execute consolidated query
        query_result = await self._query_executor.execute_consolidated_query(user_uid)
        if query_result.is_error:
            return Result.fail(query_result)

        # Populate context from query results
        self._populator.populate_from_consolidated_data(context, query_result.value)

        # Fetch current and mastered path steps (lightweight secondary queries)
        ps_result = await self._query_executor.fetch_current_path_steps(user_uid)
        if ps_result.is_ok:
            context.current_path_steps = ps_result.value
            context.current_ps_uids = {item["uid"] for item in ps_result.value}
        # The completed paths and the current one: the enrollments against the held steps
        self._populator.populate_path_standing(
            context, query_result.value.get("knowledge", {}).get("enrollments", [])
        )
        mastered_ps_result = await self._query_executor.fetch_mastered_path_steps(user_uid)
        if mastered_ps_result.is_ok:
            context.mastered_path_steps = mastered_ps_result.value
            context.mastered_ps_uids = {item["uid"] for item in mastered_ps_result.value}

        # Fetch group memberships, ownerships, and assigned curriculum
        groups_result = await self._query_executor.fetch_user_groups(user_uid)
        if groups_result.is_ok:
            self._populator.populate_group_awareness(context, groups_result.value)

        # Calculate derived fields
        self._finalize_context(context)

        return Result.ok(context)

    @with_error_handling("build_rich_user_context", error_type="system", uid_param="user_uid")
    async def build_rich_user_context(
        self,
        user_uid: UserUID,
        user: User,
        min_confidence: float = KnowledgeLinkConfidence.FLOOR,
        window: str = "30d",
    ) -> Result[RichUserContext]:
        """
        Build COMPLETE UserContext with BOTH standard AND rich fields — one
        concurrent round-trip.

        **ARCHITECTURE:** The MEGA-QUERY — the name, throughout ``core/``, for the
        rich context's graph read — fetches BOTH standard context (UIDs) AND
        rich context (full entities with graph neighborhoods). It is one
        statement per read family (``RICH_CONTEXT_STATEMENTS`` — tasks & goals,
        habits & events, habit adherence, principles & choices, principle
        support, principle choice outcomes, knowledge, curriculum, learner
        state, life-path knowledge), run concurrently by
        ``execute_mega_query`` and merged into one map. The reads beside it —
        current and mastered path steps, engagements, groups, the submission &
        feedback stats, the entry→Ku applied-knowledge rows — go out in the same
        ``asyncio.gather``, so the wall cost is the slowest statement, not the
        sum. Every statement is far under the size past which the server
        re-plans it on every execution, and a new read is a statement of its own (a registry entry),
        never a section appended to an existing one.

        The MEGA-QUERY fetches:
        1. **Standard context fields** (UIDs, relationships, metadata)
           - active_task_uids, active_goal_uids, active_habit_uids
           - habit_streaks, knowledge_mastery, goal_progress
           - tasks_by_goal, overdue_task_uids, etc.

        2. **Rich context fields** (full entities + graph neighborhoods)
           - entities_rich: {tasks, goals, habits, events, choices, principles,
             learning_paths, path_steps, ku}
             Each item: {"entity": <the node's model>, "graph_context": {...}}
           - knowledge_units_rich, enrolled_paths_rich, active_path_steps_rich
           - unread_rich_nodes: the nodes the mapper refused, named once each

        Args:
            user_uid: User's unique identifier
            user: User entity
            min_confidence: Minimum relationship confidence (default
                ``KnowledgeLinkConfidence.FLOOR``)
            window: The report-period token (trailing "7d" … "90d" or calendar
                "2026-W37" / "2026-09"). Active entities always included. Default
                "30d"; an unknown token is a validation failure, never a default.

        Returns:
            Result[UserContext] with the rich fields populated

        Performance:
            - 6 rich-context statements + 5 reads beside them, all in flight at
              once; each is plan-cached after its first execution on a server.
        """
        # The context's calendar values — its window's days, today, overdue — are
        # the user's, whoever asked for them (an admin's review of a subject).
        with zone_scope(user.zone()):
            return await self._rich_user_context_in_zone(
                user_uid, user, min_confidence, window=window
            )

    async def _rich_user_context_in_zone(
        self,
        user_uid: UserUID,
        user: User,
        min_confidence: float,
        window: str,
    ) -> Result[RichUserContext]:
        """The rich build, run in the context user's zone (``build_rich_user_context``)."""
        # Validate min_confidence bounds
        if not (0.0 <= min_confidence <= 1.0):
            return Result.fail(
                Errors.validation(
                    message=f"min_confidence must be between 0.0 and 1.0, got {min_confidence}",
                    field="min_confidence",
                )
            )

        # User.title stores the username (inherited from BaseEntity, see user.py line 101-102)
        # This mapping is intentional: User uses title for username, UserContext exposes it as username
        # Initialize RICH context with user identity — rich-only fields start as
        # empty containers (narrowed from `X | None`) and get populated below.
        context = RichUserContext(
            user_uid=user_uid,
            username=user.title,
            email=user.email,
            display_name=user.display_name or user.title,
            user_role=user.role,
            dual_track_checkins=user.dual_track_checkins or {},
            knowledge_checkins=user.knowledge_checkins or {},
        )

        # Populate preferences from the parsed User model — the :User node
        # stores them as a JSON-string blob, so the resolved User (not node
        # properties) is the authoritative source.
        self._populator.populate_user_preferences(context, user.preferences)

        # The activity window — always passed to the MEGA-QUERY. Active entities
        # are included regardless; completed / touched entities from the period's
        # start on (no upper bound — the report mapper's stamps are the bound).
        # One vocabulary with the report generator: a token it does not know is
        # a validation failure here too, never a silently substituted default.
        try:
            period = resolve_report_period(window, datetime.now(), current_zone())
        except UnknownReportPeriodError as e:
            return Result.fail(Errors.validation(message=str(e), field="window"))
        window_start = period.start
        window_end = period.end

        # The MEGA-QUERY and the six reads beside it share nothing but user_uid,
        # so they go out together — the wall cost is the slowest statement.
        async def _engaged() -> Result[list[Engagement]] | None:
            if self.ps_engagement_service is None:
                return None
            return await self.ps_engagement_service.list_engaged(user_uid)

        async def _path_steps() -> tuple[
            Result[list[CurrentPathStepItem]], Result[list[MasteredPathStepItem]]
        ]:
            # The two step reads, side by side (keeps the outer gather at the
            # arity its typing overloads cover).
            return await asyncio.gather(
                self._query_executor.fetch_current_path_steps(user_uid),
                self._query_executor.fetch_mastered_path_steps(user_uid),
            )

        (
            mega_result,
            (ps_result, mastered_ps_result),
            engaged_result,
            groups_result,
            submission_result,
            entry_result,
        ) = await asyncio.gather(
            self._query_executor.execute_mega_query(
                user_uid, min_confidence, window_start=window_start, window_end=window_end
            ),
            _path_steps(),
            _engaged(),
            self._query_executor.fetch_user_groups(user_uid),
            self._query_executor.fetch_submission_stats(user_uid, window_start),
            self._query_executor.fetch_entry_knowledge_applied(user_uid, min_confidence),
        )
        if mega_result.is_error:
            return Result.fail(mega_result)
        # The submission stats and the applied-knowledge rows are the rich
        # context's own reads in separate statements; a failed read still fails the build
        # rather than silently zeroing the learning-loop fields, the substance
        # "entries" channel and the ZPD entry_application signal.
        if submission_result.is_error:
            return Result.fail(submission_result)
        if entry_result.is_error:
            return Result.fail(entry_result)

        mega_data = mega_result.value

        # The merged shape (see user_context_queries.py RICH_CONTEXT_STATEMENTS —
        # each statement returns the partial it owns; execute_mega_query merges them):
        # {
        #     "uids": {active_task_uids, completed_task_uids, goal_progress, knowledge_mastery, ...},
        #     "entities": {tasks, goals, habits, events, choices, principles,
        #                  learning_paths, path_steps},  <- LP/PS normalized here
        #     "rich": {knowledge, learning_paths, path_steps, principle_support,
        #              life_path_knowledge, life_path_goal_uids},
        #     "unread_rich_nodes": (UnreadRichNode, ...),  <- the nodes not read
        # Every node in "entities" and in rich's knowledge / learning_paths / path_steps
        # is its model already (read_rich_context_nodes, in the executor).
        #     "life_path": {uid, alignment_score, dimensions},
        #     "progress_counts": {tasks_completed, habits_maintained, goals_achieved, ...},
        #     "activity_report": {uid, period, period_end, content, user_annotation} or null,
        #     "active_insights_raw": [{uid, type, title, impact, confidence}, ...] (up to 10),
        # }
        # Fetched beside them, in statements of their own: the submission_stats map
        # ({total_submission_count, submissions_in_window, last_submission_date,
        # feedback_received_count, feedback_in_window, pending_feedback_count,
        # assigned_exercise_count, completed_exercise_count, unsubmitted_exercises,
        # pending_revised_exercises}, SUBMISSION_STATS_QUERY) and the entry→Ku
        # applied-knowledge rows ([{uid, ku_uids}, ...], ADR-069,
        # ENTRY_KNOWLEDGE_APPLIED_QUERY).
        # entities_rich["ku"] is derived Python-side from mastery_timestamps + ku_view_data
        uids_data = mega_data.get("uids", {})
        entities_data = mega_data.get("entities", {})
        rich_data = mega_data.get("rich", {})

        # Populate standard context fields (UIDs, relationships, metadata)
        self._populator.populate_standard_fields(context, uids_data)

        # Current and mastered path steps (fetched beside the MEGA-QUERY)
        if ps_result.is_ok:
            context.current_path_steps = ps_result.value
            context.current_ps_uids = {item["uid"] for item in ps_result.value}
        # The completed paths and the current one: the enrollments against the held steps
        self._populator.populate_path_standing(context, uids_data.get("enrollments", []))
        if mastered_ps_result.is_ok:
            context.mastered_path_steps = mastered_ps_result.value
            context.mastered_ps_uids = {item["uid"] for item in mastered_ps_result.value}

        # Active PS engagements (per ADR-059 — engagement-aware planning).
        # Failure of the engagement read must not kill context build — the daily
        # plan still works without bucketing, it just won't have engaged_ps_groups.
        if engaged_result is not None:
            if engaged_result.is_ok:
                context.active_ps_engagements = {eng.ps_uid: eng for eng in engaged_result.value}
                context.spawned_uid_to_ps_uid = {
                    instance_uid: eng.ps_uid
                    for eng in engaged_result.value
                    for instance_uid in eng.spawned_instance_uids
                }
            else:
                logger.warning(
                    f"list_engaged failed for {user_uid}: {engaged_result.expect_error()} "
                    "— context.active_ps_engagements left as None"
                )

        # Group memberships, ownerships, and assigned curriculum (fetched beside the MEGA-QUERY)
        if groups_result.is_ok:
            self._populator.populate_group_awareness(context, groups_result.value)

        # Populate activity domain entities (all 6 domains, unified shape); the nodes
        # the executor could not read as their models are named once
        self._populator.populate_entities_rich(context, entities_data)
        context.unread_rich_nodes = mega_data.get("unread_rich_nodes", ())

        # Populate curriculum rich fields (KU, LP, PS)
        self._populator.populate_curriculum_rich(context, rich_data)

        # Derive window-engaged KU entities (Python-side, no extra query)
        self._populator.populate_ku_window_entities(context, uids_data, rich_data, window_start)
        self._populator.populate_recently_mastered(context, window_start)

        # Populate MOC fields from uids section (Priority 3)
        self._populator.populate_moc_fields(context, uids_data)

        # Populate life path fields (Priority 2)
        self._populator.populate_life_path(context, mega_data.get("life_path", {}))
        self._populator.populate_life_path_knowledge(context, rich_data)

        # Populate activity report + insights from the learner-state statement
        self._populator.populate_activity_report(context, mega_data.get("activity_report"))
        self._populator.populate_cross_domain_insights(
            context, mega_data.get("active_insights_raw")
        )

        # Populate submission & feedback stats (learning loop engagement) from the
        # statement fetched beside the MEGA-QUERY
        self._populator.populate_submission_stats(context, submission_result.value)

        # Populate entry→Ku applied-knowledge map (ADR-069 — substance + ZPD read
        # side) from the statement fetched beside the MEGA-QUERY
        self._populator.populate_entry_knowledge_applied(context, entry_result.value)

        # Populate progress metrics (Priority 6)
        self._populator.populate_progress_metrics(context, mega_data.get("progress_counts", {}))

        # Extract and populate graph-sourced relationship data
        # This replaces 4 database round-trips with pure Python extraction
        graph_data = self._extractor.extract_graph_sourced_data(
            context.entities_rich, rich_data, context.mastered_knowledge_uids
        )
        self._populator.populate_graph_sourced_fields(context, graph_data)

        # Populate derived fields (Priority 4: tasks_by_goal, habits_by_goal, etc.)
        self._populator.populate_derived_fields(
            context,
            context.entities_rich.get("tasks", []),
            context.entities_rich.get("habits", []),
            # The unknown-user sentinel is an empty section; any other carries the rows.
            uids_data["habit_adherence"] if uids_data else [],
        )

        # Populate principle-choice integration (Priority 5)
        self._populator.populate_principle_choice_integration(
            context, context.entities_rich.get("principles", []), rich_data
        )

        # Calculate derived fields
        self._finalize_context(context)

        # ── ZPD capstone — reads all prior fields ────────────────────────
        if self.zpd_service is not None:
            zpd_result = await self.zpd_service.assess_zone(user_uid, context=context)
            if not zpd_result.is_error:
                context.zpd_assessment = zpd_result.value

        return Result.ok(context)
