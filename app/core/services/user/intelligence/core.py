"""
User Context Intelligence - Core Class
=======================================

THE CORE VALUE PROPOSITION: "What should I work on next?"

This service implements the 5+ critical methods that embody SKUEL's core
purpose - helping users understand where they are in their learning journey
and determining what to work on next.

**Architecture:**
UserContextIntelligence = UserContext + Domain Services
                        = User State + Complete Graph Intelligence

**Entity Types:**

    Activity (6): Tasks, Goals, Habits, Events, Choices, Principles
    Curriculum: Ku, PathStep, LearningPath, Exercise
    Curated Content: Resource
    Content processing: Submission, Journal, ActivityReport, EntryReport
    Destination: LifePath
    Cross-cutting: Calendar, Analytics, Report

**The 8 Core Methods (via mixins):**
1. get_optimal_next_path_steps() - What should I learn next?
2. get_learning_path_critical_path() - Fastest route to life path?
3. get_knowledge_application_opportunities() - Where can I apply this?
4. get_unblocking_priority_order() - What unlocks the most?
5. get_ready_to_work_on_today() - THE FLAGSHIP - What's optimal for TODAY?
6. get_cross_domain_synergies() - Cross-domain synergy detection
7. calculate_life_path_alignment() - Life path alignment scoring
8. get_schedule_aware_recommendations() - Schedule-aware recommendations
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.services.user.intelligence.daily_planning import DailyPlanningMixin
from core.services.user.intelligence.learning_intelligence import LearningIntelligenceMixin
from core.services.user.intelligence.life_path_intelligence import LifePathIntelligenceMixin
from core.services.user.intelligence.perception_intelligence import PerceptionIntelligenceMixin
from core.services.user.intelligence.schedule_intelligence import ScheduleIntelligenceMixin
from core.services.user.intelligence.synergy_intelligence import SynergyIntelligenceMixin
from core.services.user.intelligence.temporal_momentum import TemporalMomentumMixin

if TYPE_CHECKING:
    from core.ports.curriculum_protocols import ExerciseOperations
    from core.ports.filtered_context_protocols import FilteredContextProvider
    from core.ports.zpd_protocols import ZPDOperations
    from core.services.calendar_service import CalendarService
    from core.services.choices_service import ChoicesService
    from core.services.events_service import EventsService
    from core.services.goals_service import GoalsService
    from core.services.habits_service import HabitsService
    from core.services.ku_service import KuService
    from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
    from core.services.principles_service import PrinciplesService
    from core.services.ps_service import PsService
    from core.services.relationships import UnifiedRelationshipService
    from core.services.report import ReportRelationshipService
    from core.services.tasks_service import TasksService
    from core.services.user.unified_user_context import RichUserContext


class UserContextIntelligence(
    LearningIntelligenceMixin,
    LifePathIntelligenceMixin,
    SynergyIntelligenceMixin,
    ScheduleIntelligenceMixin,
    TemporalMomentumMixin,
    DailyPlanningMixin,
    PerceptionIntelligenceMixin,
):
    """
    The hub methods: one user's RichUserContext + the twelve domain services.

    **Architecture:**
    This class synthesizes user state (UserContext) with graph
    intelligence (the twelve domain services) to answer: "What should I work on?"
    Its nine public methods are the hub methods; the Insights cards
    (``GET /insights/hub/{question}``), the Ku page's "Where you can apply this"
    and ``/api/context/next-action`` are their doors, Askesis' wrappers the staged
    second door (``/docs/roadmap/askesis-intelligence-doors.md``).

    **Required Dependencies (entity types):**

    Activity Domains (6) - Concrete facade services:
    - tasks: TasksService - What can I do now?
    - goals: GoalsService - What goals need attention?
    - habits: HabitsService - What streaks are at risk?
    - events: EventsService - What's scheduled?
    - choices: ChoicesService - What decisions await?
    - principles: PrinciplesService - What values guide this?

    Curriculum Domains (4):
    - ku: KuService - the published titles of the Kus a step names (method 1)
    - ps: PsService - What knowledge is ready?
    - lp: UnifiedRelationshipService - held for the critical path's LP walk; no
      method reads it yet (``_HUB_CRITICAL_PATH`` in scripts/detect_bloat.py)
    - exercises: ExerciseService facade - Daily-plan exercise enrichment

    Processing Domain (1):
    - report: ReportRelationshipService - entries awaiting a report (method 5)

    Temporal Domain (1):
    - calendar: CalendarService - today's event minutes (method 8), and the habits
      that recur today and are not done today (methods 5 and 8)

    **Philosophy:**
    SKUEL runs at full capacity or not at all. all entity types are REQUIRED
    because each contributes unique intelligence to the daily planning.
    The symmetric domain architecture reflects the complete educational
    support system.

    **Mixin Architecture:**
    This class composes functionality from specialized mixins:
    - LearningIntelligenceMixin: Methods 1-4 (path steps, critical path)
    - LifePathIntelligenceMixin: Method 7 (life path alignment)
    - SynergyIntelligenceMixin: Method 6 (cross-domain synergies)
    - ScheduleIntelligenceMixin: Method 8 (schedule-aware recommendations)
    - TemporalMomentumMixin: compute_momentum_signals() (entities_rich analysis)
    - DailyPlanningMixin: Method 5 (daily work plan - THE FLAGSHIP)
    - PerceptionIntelligenceMixin: Method 9 (dual-track perception rollup)

    Context-based queries (get_ready_to_learn, etc.) are now accessed directly
    via UserContext methods for simplicity and "One Path Forward" alignment.
    """

    def __init__(
        self,
        context: RichUserContext,
        # Activity Domains (6) - REQUIRED (concrete facade services)
        tasks: TasksService,
        goals: GoalsService,
        habits: HabitsService,
        events: EventsService,
        choices: ChoicesService,
        principles: PrinciplesService,
        # Curriculum Domains (4) - REQUIRED
        ku: KuService,
        ps: PsService,
        lp: UnifiedRelationshipService,
        exercises: ExerciseOperations,
        # Processing Domain (1) - REQUIRED
        report: ReportRelationshipService,
        # Temporal Domain (1) - REQUIRED
        calendar: CalendarService,
        # Optional: Vector search for semantic enhancements
        vector_search: Neo4jVectorSearchService | None = None,
        # Optional: ZPD service for curriculum-graph-aware path step ranking
        zpd_service: ZPDOperations | None = None,
        # Optional: FilteredContextProvider dict for on-demand domain queries
        filtered_providers: dict[str, FilteredContextProvider] | None = None,
    ) -> None:
        """
        Initialize with user context and all 12 required domain services.

        Args:
            context: The user's RichUserContext snapshot

            Activity Domains (6) - Concrete facade services:
                tasks: TasksService facade for actionable tasks
                goals: GoalsService facade for advancing goals
                habits: HabitsService facade for at-risk habits
                events: EventsService facade for upcoming events
                choices: ChoicesService facade for pending decisions
                principles: PrinciplesService facade for value alignment

            Curriculum Domains (4):
                ku: Ku service facade for the published titles a step carries
                ps: PathStep service facade for learning readiness
                lp: Learning path relationship service, held for the critical path
                exercises: ExerciseService facade for the daily plan's exercise slots

            Processing Domain (1):
                report: Report relationship service (pending submissions, completion rate)

            Temporal Domain (1):
                calendar: Calendar service for schedule-aware intelligence

            Optional Services:
                vector_search: Neo4jVectorSearchService for semantic/learning-aware search
                zpd_service: ZPDOperations for curriculum-graph-aware step ranking

        Raises:
            ValueError: If any required service is None
        """
        # Validate all required dependencies
        required = {
            "context": context,
            # Activity Domains (6)
            "tasks": tasks,
            "goals": goals,
            "habits": habits,
            "events": events,
            "choices": choices,
            "principles": principles,
            # Curriculum Domains (4)
            "ku": ku,
            "ps": ps,
            "lp": lp,
            "exercises": exercises,
            # Processing Domain (1)
            "report": report,
            # Temporal Domain (1)
            "calendar": calendar,
        }

        missing = [name for name, service in required.items() if service is None]
        if missing:
            raise ValueError(
                f"UserContextIntelligence requires all 12 domain services. "
                f"Missing: {', '.join(missing)}"
            )

        # User state
        self.context = context

        # Activity domains (6)
        self.tasks = tasks
        self.goals = goals
        self.habits = habits
        self.events = events
        self.choices = choices
        self.principles = principles

        # Curriculum domains (4)
        self.ku = ku
        self.ps = ps
        self.lp = lp
        self.exercises = exercises

        # Processing domain (1)
        self.report = report

        # Temporal domain (1)
        self.calendar = calendar

        # Optional: Vector search for semantic enhancements
        self.vector_search = vector_search

        # Optional: ZPD service for curriculum-graph-aware path step ranking.
        # When set, get_optimal_next_path_steps() uses ZPD proximal zone + readiness
        # scores as the primary ranking signal (fallback: activity-based algorithm).
        # See: core/services/zpd/zpd_service.py, core/ports/zpd_protocols.py
        self.zpd_service = zpd_service

        # Optional: FilteredContextProvider dict for on-demand domain-specific queries.
        # Maps domain names to facades that implement get_filtered_context().
        # Enables intelligence methods to drill down into any domain's filtered state
        # without knowing domain internals. Complements UserContext (broad snapshot)
        # with per-domain zoom lens capability.
        # See: core/ports/filtered_context_protocols.py
        self.filtered_providers: dict[str, FilteredContextProvider] = filtered_providers or {}


__all__ = ["UserContextIntelligence"]
