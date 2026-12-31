"""Event bus subscription wiring — 45+ event handler subscriptions."""

from typing import TYPE_CHECKING

from core.ports import EventBusOperations
from core.utils.logging import get_logger

if TYPE_CHECKING:
    from adapters.persistence.neo4j.backends.collab_backends import GroupBackend
    from adapters.persistence.neo4j.backends.user_entry_backend import UserEntryBackend
    from core.services.activity_services import ActivityServices
    from core.services.analytics_service import AnalyticsService
    from core.services.insight.insight_store import InsightStore
    from core.services.interaction.interaction_service import InteractionService
    from core.services.learning_services import LearningServices
    from core.services.notifications.notification_service import NotificationService
    from core.services.ps_engagement.ps_engagement_service import PsEngagementService
    from core.services.search_event_recorder import SearchEventRecorder
    from core.services.tasks.task_grounding_service import TaskGroundingService
    from core.services.user_entry.exercise_linker import UserEntryExerciseLinker
    from core.services.user_service import UserService

logger = get_logger("skuel.bootstrap")


def _wire_event_subscribers(
    event_bus: EventBusOperations,
    user_service: UserService,
    activity_services: ActivityServices,
    learning_services: LearningServices,
    user_entry_exercise_linker: UserEntryExerciseLinker,
    notification_service: NotificationService,
    analytics_service: AnalyticsService,
    user_entry_backend: UserEntryBackend,
    insight_store: InsightStore,
    group_backend: GroupBackend,
    ps_engagement: PsEngagementService,
    search_event_recorder: SearchEventRecorder,
    interaction_service: InteractionService,
    task_grounding: TaskGroundingService,
) -> None:
    """Wire all event subscribers for context invalidation, cross-domain, and intelligence.

    Pure side-effects: subscribes handlers to the event bus. No return value.
    All dependencies are required — compose_services passes them unconditionally.
    """
    import functools

    # ── Import all event types ──────────────────────────────────────────────
    from core.events import (
        CalendarEventCompleted,
        CalendarEventCreated,
        CalendarEventDeleted,
        CalendarEventRescheduled,
        CalendarEventUpdated,
        ChoiceCreated,
        ChoiceDeleted,
        ChoiceMade,
        ChoiceOutcomeRecorded,
        ChoiceUpdated,
        EmbeddingStored,
        GoalAbandoned,
        GoalAchieved,
        GoalContributionsChanged,
        GoalCreated,
        GoalHabitsChanged,
        GoalMilestoneReached,
        GoalProgressUpdated,
        GoalReopened,
        GoalUpdated,
        HabitCompleted,
        HabitCompletionBulk,
        HabitCreated,
        HabitMissed,
        HabitStreakBroken,
        HabitStreakMilestone,
        HabitUpdated,
        KnowledgeCreated,
        KnowledgeMastered,
        KnowledgeStudyingStarted,
        LearningPathCompleted,
        LearningPathProgressUpdated,
        LearningPathStarted,
        PathStepCompleted,
        PrincipleAlignmentAssessed,
        PrincipleCreated,
        PrincipleDeleted,
        PrincipleStrengthChanged,
        PrincipleUpdated,
        TaskCompleted,
        TaskCreated,
        TaskDeleted,
        TaskPriorityChanged,
        TaskReopened,
        TasksBulkCompleted,
        TaskUpdated,
    )
    from core.events.curriculum_events import PathStepEnrolled
    from core.events.handlers.exercise_handler import handle_exercise_submission
    from core.events.handlers.report_notification_handler import (
        handle_activity_report_written,
        handle_report_submitted,
        handle_revised_exercise_created,
        handle_revision_requested,
        handle_submission_approved,
    )
    from core.events.knowledge_substance_events import (
        KnowledgeAppliedInTask,
        KnowledgeBuiltIntoHabit,
        KnowledgeBulkAppliedInTask,
        KnowledgeBulkBuiltIntoHabit,
        KnowledgeBulkInformedChoice,
        KnowledgeInformedChoice,
        KnowledgePracticedInEvent,
        KnowledgeReflectedInEntry,
    )
    from core.events.learning_loop_events import (
        ActivityReportWritten,
        EntryReportGenerated,
        ReportSubmitted,
        RevisedExerciseCreated,
        UserEntryApproved,
        UserEntryRevisionRequested,
    )
    from core.events.link_events import EntityLinksChanged
    from core.events.principle_events import (
        PrincipleConflictRevealed,
        PrincipleReflectionRecorded,
    )
    from core.events.user_entry_events import (
        EntryShared,
        UserEntryCreated,
        UserEntryProcessingCompleted,
        UserEntryProcessingFailed,
        UserEntryProcessingStarted,
    )

    # ── Context invalidation handlers ───────────────────────────────────────
    # Two handlers: one for events that guarantee user_uid, one for events
    # where user_uid may be absent (curriculum/learning events).

    async def invalidate_context(event) -> None:
        """Invalidate user context cache when any domain event with user_uid fires."""
        logger.debug(f"Context invalidation: {event.__class__.__name__} for user {event.user_uid}")
        await user_service.invalidate_context(event.user_uid)

    async def invalidate_context_if_user(event) -> None:
        """Invalidate user context for events that may lack user_uid (curriculum events)."""
        user_uid = getattr(event, "user_uid", None)
        if user_uid:
            logger.debug(f"Context invalidation: {event.__class__.__name__} for user {user_uid}")
            await user_service.invalidate_context(user_uid)

    # ── Context invalidation subscriptions ──────────────────────────────────
    # All user-owned domain events guarantee user_uid on the event object.

    # Activity Domain events (user_uid guaranteed)
    activity_context_events = [
        # Tasks
        TaskCreated,
        TaskCompleted,
        TaskReopened,  # the vault door's reopen publishes no TaskUpdated
        TaskUpdated,
        TaskDeleted,
        TaskPriorityChanged,
        # Goals
        GoalCreated,
        GoalUpdated,
        GoalAchieved,
        GoalReopened,  # the vault door's reopen publishes no GoalUpdated
        GoalAbandoned,
        GoalMilestoneReached,
        GoalProgressUpdated,
        # Habits
        HabitCreated,
        HabitUpdated,
        HabitCompleted,
        HabitCompletionBulk,
        HabitMissed,
        HabitStreakBroken,
        HabitStreakMilestone,
        # Principles
        PrincipleCreated,
        PrincipleUpdated,
        PrincipleDeleted,
        PrincipleStrengthChanged,
        PrincipleAlignmentAssessed,
        # Choices
        ChoiceCreated,
        ChoiceUpdated,
        ChoiceDeleted,
        ChoiceMade,
        ChoiceOutcomeRecorded,
        # Calendar Events
        CalendarEventCreated,
        CalendarEventUpdated,
        CalendarEventCompleted,
        CalendarEventDeleted,
        CalendarEventRescheduled,
        # UserEntry processing lifecycle
        UserEntryProcessingStarted,
        UserEntryProcessingCompleted,
        UserEntryProcessingFailed,
    ]
    for event_type in activity_context_events:
        event_bus.subscribe(event_type, invalidate_context)

    async def invalidate_context_now(
        event: EntityLinksChanged | KnowledgeStudyingStarted,
    ) -> None:
        """Invalidate the owner's context before the door answers.

        A link or Ku studying write is made from a page that may read the context
        right back (a card, a list, another tab), so the debounce would let that
        read serve the context from before the write.
        """
        await user_service.invalidate_context(event.user_uid, immediate=True)

    # A link written or removed through any link door (UnifiedRelationshipService) —
    # every link-derived context field reads those edges.
    event_bus.subscribe(EntityLinksChanged, invalidate_context_now)
    # A Ku marked as studying — drop the warm context before the POST returns so
    # ``in_progress_knowledge_uids`` reflects the write immediately.
    event_bus.subscribe(KnowledgeStudyingStarted, invalidate_context_now)
    logger.info(
        f"✅ UserService subscribed to {len(activity_context_events)} activity/domain context events"
    )

    # Subscribe to UserEntryCreated for exercise linking (ADR-040 / ADR-054)
    exercise_handler = functools.partial(
        handle_exercise_submission,
        exercise_linker=user_entry_exercise_linker,
    )
    event_bus.subscribe(UserEntryCreated, exercise_handler)
    logger.info(
        "✅ Exercise handler subscribed to UserEntryCreated "
        "(exercise scope + group-membership validation)"
    )

    # Subscribe to PathStepEnrolled for auto default-group enrolment (ADR-040)
    from core.events.handlers.path_step_enrollment_handler import handle_path_step_enrolled

    enrollment_handler = functools.partial(
        handle_path_step_enrolled,
        user_entry_backend=user_entry_backend,
        group_backend=group_backend,
    )
    event_bus.subscribe(PathStepEnrolled, enrollment_handler)
    logger.info(
        "✅ Enrollment handler subscribed to PathStepEnrolled "
        "(auto student enrolment in admin default group)"
    )

    # Subscribe to report events for student notifications
    report_submitted_handler = functools.partial(
        handle_report_submitted,
        notification_service=notification_service,
    )
    submission_approved_handler = functools.partial(
        handle_submission_approved,
        notification_service=notification_service,
    )
    revision_requested_handler = functools.partial(
        handle_revision_requested,
        notification_service=notification_service,
    )
    revised_exercise_handler = functools.partial(
        handle_revised_exercise_created,
        notification_service=notification_service,
    )
    activity_report_written_handler = functools.partial(
        handle_activity_report_written,
        notification_service=notification_service,
    )
    event_bus.subscribe(ReportSubmitted, report_submitted_handler)
    event_bus.subscribe(UserEntryApproved, submission_approved_handler)
    event_bus.subscribe(UserEntryRevisionRequested, revision_requested_handler)
    event_bus.subscribe(RevisedExerciseCreated, revised_exercise_handler)
    event_bus.subscribe(ActivityReportWritten, activity_report_written_handler)
    logger.info(
        "✅ Learning loop notification handlers subscribed to ReportSubmitted + "
        "UserEntryApproved + UserEntryRevisionRequested + RevisedExerciseCreated + "
        "ActivityReportWritten (student notifications)"
    )

    # A person share rings its recipient (Submit & Share arc R10)
    from core.events.handlers.share_notification_handler import handle_entry_shared

    entry_shared_handler = functools.partial(
        handle_entry_shared,
        notification_service=notification_service,
    )
    event_bus.subscribe(EntryShared, entry_shared_handler)
    logger.info("✅ Share notification handler subscribed to EntryShared (recipient bell)")

    # A student's feedback request rings the owning teachers (Submit & Share arc R10)
    from core.events.handlers.submission_notification_handler import (
        handle_submission_for_review,
    )

    submission_for_review_handler = functools.partial(
        handle_submission_for_review,
        notification_service=notification_service,
        backend=user_entry_backend,
    )
    event_bus.subscribe(UserEntryCreated, submission_for_review_handler)
    logger.info("✅ Submission notification handler subscribed to UserEntryCreated (teacher bell)")

    # Learning loop intelligence handlers — iteration tracking, feedback turnaround, mastery velocity
    from core.services.user_entry.learning_loop_handler import LearningLoopEventHandlerService

    learning_loop_handler = LearningLoopEventHandlerService(
        backend=user_entry_backend,
        insight_store=insight_store,
    )
    event_bus.subscribe(UserEntryCreated, learning_loop_handler.handle_submission_created)
    event_bus.subscribe(ReportSubmitted, learning_loop_handler.handle_report_submitted)
    event_bus.subscribe(UserEntryApproved, learning_loop_handler.handle_submission_approved)
    logger.info(
        "✅ LearningLoopEventHandlerService subscribed to UserEntryCreated, "
        "ReportSubmitted, UserEntryApproved (iteration tracking + feedback turnaround + mastery velocity)"
    )

    # Interaction result-status transitions (ADR-051 Phase 2) — the audit
    # record moves PENDING → SHARED_WITH_TEACHER → REPORT_GENERATED →
    # COMPLETED (or FAILED) as the report pipeline progresses.
    # SHARED_WITH_TEACHER is recorded directly by UserEntryService.create_entry
    # (only it knows the share outcome).
    from core.events.handlers import interaction_result_handler

    event_bus.subscribe(
        ReportSubmitted,
        functools.partial(
            interaction_result_handler.handle_report_submitted,
            interaction_service=interaction_service,
        ),
    )
    event_bus.subscribe(
        EntryReportGenerated,
        functools.partial(
            interaction_result_handler.handle_entry_report_generated,
            interaction_service=interaction_service,
        ),
    )
    event_bus.subscribe(
        UserEntryRevisionRequested,
        functools.partial(
            interaction_result_handler.handle_revision_requested,
            interaction_service=interaction_service,
        ),
    )
    event_bus.subscribe(
        UserEntryApproved,
        functools.partial(
            interaction_result_handler.handle_entry_approved,
            interaction_service=interaction_service,
        ),
    )
    event_bus.subscribe(
        UserEntryProcessingFailed,
        functools.partial(
            interaction_result_handler.handle_processing_failed,
            interaction_service=interaction_service,
        ),
    )
    logger.info(
        "✅ Interaction result handler subscribed to ReportSubmitted, "
        "EntryReportGenerated, UserEntryRevisionRequested, UserEntryApproved, "
        "UserEntryProcessingFailed (ADR-051 Phase 2 result_status transitions)"
    )

    # Learning events (user_uid may be absent on curriculum-level events)
    learning_context_events = [
        KnowledgeCreated,
        KnowledgeMastered,
        LearningPathStarted,
        LearningPathCompleted,
        LearningPathProgressUpdated,
        PathStepEnrolled,
        PathStepCompleted,
    ]
    for event_type in learning_context_events:
        event_bus.subscribe(event_type, invalidate_context_if_user)
    logger.info(
        f"✅ UserService subscribed to {len(learning_context_events)} learning context events"
    )

    # ── Cross-domain event subscriptions ────────────────────────────────────
    # "Events over dependencies" - Eliminate service-to-service coupling

    # A goal's contributions changed (a task or event moved between done / not done /
    # out, or a goal gained or lost one) → recompute each goal named. The one trigger of
    # a TASK_BASED goal's progress; every door that changes a contribution publishes it.
    goals_service = activity_services["goals"]  # Use unified activity service
    event_bus.subscribe(
        GoalContributionsChanged, goals_service.progress.handle_goal_contributions_changed
    )
    logger.info("✅ GoalsProgressService subscribed to GoalContributionsChanged (goal tally)")

    # A goal's supporting habits changed (a goal or habit door, a habit delete, the
    # vault, an engagement's discard or abandon) → recompute each HABIT_BASED goal named.
    event_bus.subscribe(GoalHabitsChanged, goals_service.progress.handle_goal_habits_changed)
    logger.info("✅ GoalsProgressService subscribed to GoalHabitsChanged (habit-based figure)")

    # A goal reopened (app or vault door) → its figure from the measure its type names,
    # so a goal completed by hand is not left at the 100% its completion wrote.
    event_bus.subscribe(GoalReopened, goals_service.progress.handle_goal_reopened)
    logger.info("✅ GoalsProgressService subscribed to GoalReopened (figure from its measure)")

    # Habit completion → Goal progress update
    event_bus.subscribe(HabitCompleted, goals_service.progress.handle_habit_completed)
    logger.info("✅ GoalsProgressService subscribed to HabitCompleted (automatic progress updates)")

    # Goal achievement → Event handler (recommendations, duration calibration, alignment)
    event_bus.subscribe(GoalAchieved, goals_service.event_handler.handle_goal_achieved)
    # Goal abandonment → Event handler (classification, structured logging)
    event_bus.subscribe(GoalAbandoned, goals_service.event_handler.handle_goal_abandoned)
    # Goal progress → Event handler (stall detection, milestone proximity)
    event_bus.subscribe(
        GoalProgressUpdated, goals_service.event_handler.handle_goal_progress_updated
    )
    logger.info(
        "✅ GoalEventHandlerService subscribed to GoalAchieved, GoalAbandoned, GoalProgressUpdated"
    )

    # ── PS engagement auto-completion ───────────────────────────────────────
    # When an Activity instance reaches engagement-terminal status, check
    # whether its parent PS engagement is now fully done and auto-complete
    # if so. See: core/services/ps_engagement/_auto_completion_handler.py
    # and core/services/ps_engagement/_terminal_status_rules.py.
    from core.services.ps_engagement._auto_completion_handler import _AutoCompletionHandler

    auto_complete = _AutoCompletionHandler(ps_engagement)
    event_bus.subscribe(TaskCompleted, auto_complete.on_task_completed)
    event_bus.subscribe(GoalAchieved, auto_complete.on_goal_achieved)
    event_bus.subscribe(CalendarEventCompleted, auto_complete.on_calendar_event_completed)
    event_bus.subscribe(ChoiceMade, auto_complete.on_choice_made)
    logger.info(
        "✅ PsEngagementService auto-complete subscribed to TaskCompleted, "
        "GoalAchieved, CalendarEventCompleted, ChoiceMade"
    )

    # Knowledge mastery → Learning Path progress update
    lp_service = learning_services["learning_paths"]
    ps_service = learning_services["ps"]
    ku_service_for_mastery = learning_services["ps"]

    event_bus.subscribe(KnowledgeMastered, lp_service.progress.handle_knowledge_mastered)
    logger.info(
        "✅ LpProgressService subscribed to KnowledgeMastered (automatic LP progress updates)"
    )

    # Enrollment created → initialize its progress from the Kus already mastered
    event_bus.subscribe(LearningPathStarted, lp_service.progress.handle_path_started)
    logger.info("✅ LpProgressService subscribed to LearningPathStarted (enrollment progress init)")

    # Knowledge mastery → PathStep completion detection
    event_bus.subscribe(KnowledgeMastered, ku_service_for_mastery.mastery.handle_knowledge_mastered)
    logger.info(
        "✅ PsMasteryService subscribed to KnowledgeMastered (path step completion detection)"
    )

    # Knowledge mastery → PathStep progress update
    event_bus.subscribe(KnowledgeMastered, ps_service.progress.handle_knowledge_mastered)
    logger.info(
        "✅ PsProgressService subscribed to KnowledgeMastered (automatic PS progress updates)"
    )

    # PS completion → LP progress update (chain: PS→LP)
    event_bus.subscribe(PathStepCompleted, lp_service.progress.handle_step_completed)
    logger.info("✅ LpProgressService subscribed to PathStepCompleted (PS→LP progress chain)")

    # Event completion → Knowledge practice tracking
    ku_service = learning_services["ps"]
    event_bus.subscribe(CalendarEventCompleted, ku_service.practice.handle_event_completed)
    logger.info(
        "✅ PsPracticeService subscribed to CalendarEventCompleted (automatic practice tracking)"
    )

    # Habit streak milestone → Achievement badges
    habits_service = activity_services["habits"]
    event_bus.subscribe(
        HabitStreakMilestone, habits_service.event_handler.handle_habit_streak_milestone
    )
    logger.info("✅ HabitEventHandlerService subscribed to HabitStreakMilestone (badge awarding)")

    # Learning path completion & knowledge mastery → Learning recommendations
    learning_intelligence = learning_services["learning_intelligence"]
    event_bus.subscribe(
        LearningPathCompleted,
        learning_intelligence.recommendation_engine.handle_learning_path_completed,
    )
    event_bus.subscribe(
        KnowledgeMastered, learning_intelligence.recommendation_engine.handle_knowledge_mastered
    )
    logger.info(
        "✅ LearningRecommendationEngine subscribed to LearningPathCompleted & KnowledgeMastered "
        "(intelligent next-step recommendations)"
    )

    # Milestones → the analytics service's three staged handlers, which generate and
    # save nothing: a milestone report waits for a place its learner can open one.
    event_bus.subscribe(GoalAchieved, analytics_service.handle_goal_achieved)
    event_bus.subscribe(LearningPathCompleted, analytics_service.handle_learning_path_completed)
    event_bus.subscribe(HabitStreakMilestone, analytics_service.handle_habit_streak_milestone)
    logger.info(
        "✅ AnalyticsService subscribed to 3 milestone events "
        "(GoalAchieved, LearningPathCompleted, HabitStreakMilestone); its handlers are staged"
    )

    # ── Substance tracking event subscriptions ──────────────────────────────
    # "Applied knowledge, not pure theory" - Track real-world knowledge application

    # Subscribe to substance tracking events (single-entity)
    event_bus.subscribe(KnowledgeAppliedInTask, ku_service.handle_knowledge_applied_in_task)
    event_bus.subscribe(KnowledgePracticedInEvent, ku_service.handle_knowledge_practiced_in_event)
    event_bus.subscribe(KnowledgeBuiltIntoHabit, ku_service.handle_knowledge_built_into_habit)
    event_bus.subscribe(KnowledgeInformedChoice, ku_service.handle_knowledge_informed_choice)
    event_bus.subscribe(KnowledgeReflectedInEntry, ku_service.handle_knowledge_reflected_in_entry)

    # Subscribe to BATCH substance tracking events (O(1) vs O(n))
    event_bus.subscribe(
        KnowledgeBulkAppliedInTask, ku_service.handle_knowledge_bulk_applied_in_task
    )
    event_bus.subscribe(
        KnowledgeBulkBuiltIntoHabit, ku_service.handle_knowledge_bulk_built_into_habit
    )
    event_bus.subscribe(
        KnowledgeBulkInformedChoice, ku_service.handle_knowledge_bulk_informed_choice
    )

    logger.info("✅ PsService subscribed to substance tracking events:")
    logger.info("   - KnowledgeAppliedInTask (weight: 0.05)")
    logger.info("   - KnowledgePracticedInEvent (weight: 0.05)")
    logger.info("   - KnowledgeBuiltIntoHabit (weight: 0.10, lifestyle integration)")
    logger.info("   - KnowledgeInformedChoice (weight: 0.07, decision-making)")
    logger.info("   - KnowledgeReflectedInEntry (weight: 0.07, metacognition)")
    logger.info(
        "   - Bulk events: KnowledgeBulkAppliedInTask, KnowledgeBulkBuiltIntoHabit, KnowledgeBulkInformedChoice"
    )

    # ── Task→Ku grounding ───────────────────────────────────────────────────
    # The embedding worker (FULL only) announces each stored vector; a task's grounds
    # it to the Kus it applies. In CORE nothing announces, so a task carries only the
    # knowledge its owner links.
    event_bus.subscribe(EmbeddingStored, task_grounding.handle_embedding_stored)
    logger.info("✅ TaskGroundingService subscribed to EmbeddingStored")

    # ── Domain intelligence event subscriptions ─────────────────────────────
    # "Events enable cross-domain intelligence"

    # ---- Adaptive Learning Loop (ADR-048) ----

    # Task event handlers - dependent scheduling (its own subscriber, so an optional
    # intelligence step failing cannot pre-empt it), duration calibration, priority
    # analysis, batch patterns
    tasks_service = activity_services["tasks"]
    event_bus.subscribe(TaskCompleted, tasks_service.event_handler.handle_dependent_scheduling)
    event_bus.subscribe(TaskCompleted, tasks_service.event_handler.handle_task_completed)
    event_bus.subscribe(
        TaskPriorityChanged, tasks_service.event_handler.handle_task_priority_changed
    )
    event_bus.subscribe(TasksBulkCompleted, tasks_service.event_handler.handle_tasks_bulk_completed)
    logger.info(
        "✅ TaskEventHandlerService subscribed to TaskCompleted (dependents + intelligence), "
        "TaskPriorityChanged, TasksBulkCompleted"
    )

    # Events event handlers - attendance patterns, rescheduling detection, scheduling density
    events_service = activity_services["events"]
    event_bus.subscribe(CalendarEventCompleted, events_service.event_handler.handle_event_completed)
    event_bus.subscribe(
        CalendarEventRescheduled, events_service.event_handler.handle_event_rescheduled
    )
    event_bus.subscribe(CalendarEventCreated, events_service.event_handler.handle_event_created)
    logger.info(
        "✅ EventEventHandlerService subscribed to "
        "CalendarEventCompleted, CalendarEventRescheduled, CalendarEventCreated"
    )

    # Habit event handlers - timing learning, recovery insights, difficulty tracking
    habits_service = activity_services["habits"]
    event_bus.subscribe(HabitCompleted, habits_service.event_handler.handle_habit_completed)
    event_bus.subscribe(HabitStreakBroken, habits_service.event_handler.handle_habit_streak_broken)
    logger.info("✅ HabitEventHandlerService subscribed to HabitCompleted, HabitStreakBroken")

    # Choice event handlers - decision learning when outcomes are recorded
    choices_service = activity_services["choices"]
    event_bus.subscribe(
        ChoiceOutcomeRecorded, choices_service.event_handler.handle_choice_outcome_recorded
    )
    logger.info("✅ ChoiceEventHandlerService subscribed to ChoiceOutcomeRecorded")

    # Principle event handlers - cascade analysis, reflection insights, conflict detection
    principles_service = activity_services["principles"]
    event_bus.subscribe(
        PrincipleStrengthChanged,
        principles_service.event_handler.handle_principle_strength_changed,
    )
    logger.info("✅ PrincipleEventHandlerService subscribed to PrincipleStrengthChanged")

    # ── Tier 1 handlers: Quick-win event intelligence ───────────────────────

    # Habit event handler - difficulty tracking when habits are missed
    event_bus.subscribe(HabitMissed, habits_service.event_handler.handle_habit_missed)
    logger.info("✅ HabitEventHandlerService subscribed to HabitMissed")

    # Choice event handler - decision pattern tracking when choice is made
    event_bus.subscribe(ChoiceMade, choices_service.event_handler.handle_choice_made)
    logger.info("✅ ChoiceEventHandlerService subscribed to ChoiceMade")

    # ── Tier 2 handlers: Pattern-based event intelligence ───────────────────

    # Principle event handler - cross-domain insights from reflections
    event_bus.subscribe(
        PrincipleReflectionRecorded,
        principles_service.event_handler.handle_reflection_recorded,
    )
    logger.info("✅ PrincipleEventHandlerService subscribed to PrincipleReflectionRecorded")

    # Principle event handler - conflict detection and resolution guidance
    event_bus.subscribe(
        PrincipleConflictRevealed,
        principles_service.event_handler.handle_conflict_revealed,
    )
    logger.info("✅ PrincipleEventHandlerService subscribed to PrincipleConflictRevealed")

    # No MOC subscription: a MOC is any Entity with ORGANIZES edges, not a type of
    # its own, so there is no MOC event to subscribe to.

    logger.info(
        "✅ Domain intelligence event subscriptions wired (8 handlers): "
        "Tier 1: HabitStreakBroken, ChoiceOutcomeRecorded, PrincipleStrengthChanged, "
        "HabitMissed, ChoiceMade, PathStepCompleted | "
        "Tier 2: PrincipleReflectionRecorded, PrincipleConflictRevealed"
    )

    # ── Search behavioral log (discovery analytics) ─────────────────────────
    from core.events.search_events import SearchExecuted

    event_bus.subscribe(SearchExecuted, search_event_recorder.handle_search_executed)
    logger.info("✅ SearchEventRecorder subscribed to SearchExecuted (:SearchEvent log)")

    logger.info("✅ Event-driven architecture wired (45+ event types subscribed)")
