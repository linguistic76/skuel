"""
Analytics Metrics Service
==========================

Calculates statistical metrics for all domains AND layers.

This service extracts metrics from:

**Layer 1 Domains (6):**
- Tasks: completion rates, priority distribution, overdue counts
- Habits: streaks, consistency, completion by day
- Goals: progress percentages, on-track vs at-risk
- Events: scheduled hours, event types, attendance
- Choices: decision counts, domain distribution
- Principles: alignment scores, strength changes, active principles

**Layer 0 Curriculum:**
- Knowledge: per-learner substance scores, review recommendations, domain distribution
- Learning Paths: the learner's active and completed paths, mastered and
  remaining steps, the current focus

**Layer 2 Submissions:**
- Journals: entry counts, reflection frequency, themes, metacognition

Part of the 4-service Analytics architecture:
- AnalyticsMetricsService: Domain & layer statistics (this file)
- AnalyticsAggregationService: Cross-domain synthesis
- AnalyticsLifePathService: Life Path alignment tracking
- AnalyticsService: Facade orchestrating all
"""

from collections import Counter
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from core.constants import QueryLimit
from core.models.enums import EntityStatus, PrincipleStrength, SubstanceBand
from core.models.enums.entity_enums import NO_CATEGORY_LABEL
from core.models.goal.pace import goal_at_risk
from core.models.habit.adherence import inception_day
from core.models.type_hints import UserUID
from core.ports.query_types import (
    CurriculumFocus,
    CurriculumProgressMetrics,
    PsEngagementCountsRow,
)
from core.services.analytics.period import local_day, on_a_day_in, standing_in_period
from core.services.knowledge.user_substance import (
    SUBSTANCE_ACTIVITY_TYPES,
    channel_maps_from_rows,
)
from core.services.whole_set_read import warn_if_capped
from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS, NEO4J_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.sort_functions import get_current_substance, get_theme_count
from core.utils.timestamp_helpers import (
    as_stored_clock,
    local_day_bounds,
    today_in,
    wall_clock_in,
)
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.models.event.event import Event
    from core.models.goal.goal import Goal
    from core.models.habit.habit import Habit
    from core.models.pathways.learning_path import LearningPath
    from core.models.pathways.path_step import PathStep
    from core.models.principle.principle import Principle
    from core.models.task.task import Task
    from core.ports.cross_domain_protocols import CrossDomainBackendOperations
    from core.ports.query_types import JournalEntryRow
    from core.services.lp_service import LpService
    from core.services.ps_service import PsService
    from core.services.user_progress_service import UserProgressService


logger = get_logger(__name__)


def _path_steps(path: LearningPath) -> list[PathStep]:
    """The steps a path read composed into ``metadata["steps"]`` (``LpService.list_user_paths``)."""
    return list(path.metadata.get("steps", [])) if path.metadata else []


class AnalyticsMetricsService:
    """
    Calculate statistical metrics for all domains and layers.

    This service provides metric calculations from:
    - Layer 1: 7 domain services (tasks, habits, goals, etc.)
    - Layer 0: Curriculum services (ku_service, lp_service, user_progress)
    - Layer 2: Journal service

    Used by single-domain analytics, cross-domain Life Analytics, and
    cross-layer synthesis.
    """

    def __init__(
        self,
        tasks_service=None,
        habits_service=None,
        goals_service=None,
        events_service=None,
        choices_service=None,
        principle_service=None,
        content_enrichment=None,
        ku_service: PsService | None = None,
        lp_service: LpService | None = None,
        user_progress: UserProgressService | None = None,
        cross_domain_backend: CrossDomainBackendOperations | None = None,
    ) -> None:
        """
        Initialize with domain and layer services.

        Args:
            tasks_service: TasksService facade (Layer 1)
            habits_service: HabitsService facade (Layer 1)
            goals_service: GoalsService facade (Layer 1)
            events_service: EventsService facade (Layer 1)
            choices_service: ChoicesService facade (Layer 1)
            principle_service: PrinciplesService facade (Layer 1)
            content_enrichment: ContentEnrichmentService (Layer 2)
            ku_service: PsService for knowledge metrics (Layer 0)
            lp_service: LpService — the learner's paths, for curriculum metrics (Layer 0)
            user_progress: UserProgressService — the learner's mastered set, for
                curriculum metrics (Layer 0)
            cross_domain_backend: CrossDomainBackend for cross-domain queries.
                Also the source of the learner's own activity channels, which
                calculate_knowledge_metrics REQUIRES: without it substance has no
                per-learner denominator and the metric refuses rather than
                falling back to the shared node's counters.
        """
        # Layer 1 domain services
        self.tasks = tasks_service
        self.habits = habits_service
        self.goals = goals_service
        self.events = events_service
        self.choices = choices_service
        self.principles = principle_service

        # Layer 2 submission service
        self.content_enrichment = content_enrichment

        # Layer 0 curriculum services
        self.ku_service = ku_service
        self.lp_service = lp_service
        self.user_progress = user_progress

        # Cross-domain backend for analytics queries — and for the learner's
        # six activity→knowledge channels, which per-user substance is scored
        # against instead of the shared curriculum node's counters.
        self.cross_domain_backend = cross_domain_backend

    # ========================================================================
    # LAYER 1: THE SIX ACTIVITY TYPES, IN A PERIOD
    # ========================================================================
    #
    # Each function reads every thing of its type the user owns (the facade's
    # whole-set read) and keeps the ones in the period. What "in the period"
    # means is ``core.services.analytics.period``; a function names its type's
    # dates and predicates where it calls ``standing_in_period``.

    async def calculate_task_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Task metrics for a period.

        A task's life runs from its ``scheduled_date`` (else its ``due_date``) to
        its ``completion_date``. ``total_count`` counts the tasks in the period.
        ``completed_count``, ``completion_rate`` (its percent of the total) and
        ``avg_completion_time_days`` are about the tasks completed in the period.
        ``in_progress_count``, ``pending_count`` and ``overdue_count`` read each
        counted task's status as it stands now.
        """
        if not self.tasks:
            return Result.fail(
                Errors.system(
                    message="Tasks service not available", operation="calculate_task_metrics"
                )
            )

        tasks_result = await self.tasks.get_user_tasks(user_uid)
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        tasks: list[Task] = []
        completed_here: list[Task] = []
        for task in tasks_result.value:
            standing = standing_in_period(
                start=task.scheduled_date,
                planned_end=task.due_date,
                finished=task.is_completed,
                finished_on=task.completion_date,
                in_play=not task.status.is_terminal(),
                period_start=start_date,
                period_end=end_date,
            )
            if standing.in_period:
                tasks.append(task)
            if standing.finished_in_period:
                completed_here.append(task)

        total = len(tasks)
        completed = len(completed_here)
        in_progress = sum(1 for t in tasks if t.status == EntityStatus.ACTIVE)
        pending = sum(1 for t in tasks if t.status.is_pending())
        overdue = sum(1 for t in tasks if self._is_overdue(t))

        completion_rate = (completed / total * 100) if total > 0 else 0.0

        priority_dist: dict[str, int] = dict(Counter(task.priority or "medium" for task in tasks))

        # ``completion_date`` is a day and ``created_at`` an instant: the span is
        # counted from the day the task was created on in the user's zone.
        zone = current_zone()
        completion_times = [
            (task.completion_date - created_on).days
            for task in completed_here
            if task.completion_date and (created_on := local_day(task.created_at, zone))
        ]
        avg_completion_time = (
            sum(completion_times) / len(completion_times) if completion_times else 0
        )

        return Result.ok(
            {
                "total_count": total,
                "completed_count": completed,
                "in_progress_count": in_progress,
                "pending_count": pending,
                "overdue_count": overdue,
                "completion_rate": round(completion_rate, 1),
                "priority_distribution": priority_dist,
                "avg_completion_time_days": round(avg_completion_time, 1),
            }
        )

    async def calculate_habit_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Habit metrics for a period.

        A habit begins the day ``core.models.habit.adherence.inception_day`` says:
        its ``started_at``, else the day it was made. Every figure is about the
        habits in play that have begun by the period's last day; a habit completed
        or set aside is in none. ``total_active`` counts the ones
        whose status is active (``Habit.is_active``): a paused habit has its
        streaks and its adherence here and is not counted as active.
        ``started_count`` counts the ones that began in the period.

        ``completion_rate`` and ``consistency_rate`` are the mean adherence of the
        habits that have a rate, in percent, each derived now from its completions
        in the trailing window (``HabitsService.get_adherence_rates``); 0.0 when
        none has one yet, as for a user with no habits.
        """
        if not self.habits:
            return Result.fail(
                Errors.system(
                    message="Habits service not available", operation="calculate_habit_metrics"
                )
            )

        habits_result = await self.habits.get_user_habits(user_uid)
        if habits_result.is_error:
            return Result.fail(habits_result)

        zone = current_zone()
        habits: list[Habit] = []
        started_here = 0
        for habit in habits_result.value:
            standing = standing_in_period(
                start=inception_day(habit.started_at, habit.created_at, zone),
                planned_end=None,
                finished=False,
                finished_on=None,
                in_play=not habit.status.is_terminal(),
                period_start=start_date,
                period_end=end_date,
            )
            if standing.in_period:
                habits.append(habit)
            if standing.begun_in_period:
                started_here += 1

        completion_rates: list[float] = []
        if habits:
            rates_result = await self.habits.get_adherence_rates(habits)
            if rates_result.is_error:
                return Result.fail(rates_result)
            completion_rates = list(rates_result.value.values())

        current_streaks = {}
        best_streaks = {}
        for habit in habits:
            current_streaks[habit.title] = habit.current_streak
            best_streaks[habit.title] = habit.best_streak

        avg_completion = sum(completion_rates) / len(completion_rates) if completion_rates else 0.0

        return Result.ok(
            {
                "total_active": sum(1 for habit in habits if habit.is_active),
                "started_count": started_here,
                "completion_rate": round(avg_completion * 100, 1),
                "current_streaks": current_streaks,
                "best_streaks": best_streaks,
                "consistency_rate": round(avg_completion * 100, 1),
            }
        )

    async def calculate_goal_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Goal metrics for a period: how many goals, their progress, their pace.

        A goal's life runs from its ``start_date`` (else its ``target_date``) to
        its ``achieved_date``. The figures about the goals in the period that are
        in play read each goal as it stands now:

        - ``total_active``: the ones whose status is active (``Goal.is_active``).
          A paused or draft goal is in the three figures below and is not counted
          as active.
        - ``avg_progress_percentage``: the mean of ``Goal.calculate_progress()``,
          as a percent from 0 to 100.
        - ``at_risk_count``: the goals behind the share of their time already
          used, or past their target date, as of today in the user's zone
          (``core.models.goal.pace.goal_at_risk``).
        - ``on_track_count``: the goals that are not at risk.

        ``total_completed`` counts the goals achieved in the period, and
        ``completion_rate`` is their percent of every goal in the period.
        """
        if not self.goals:
            return Result.fail(
                Errors.system(
                    message="Goals service not available", operation="calculate_goal_metrics"
                )
            )

        goals_result = await self.goals.get_user_goals(user_uid)
        if goals_result.is_error:
            return Result.fail(goals_result)

        in_period = 0
        achieved_here = 0
        goals: list[Goal] = []
        for goal in goals_result.value:
            standing = standing_in_period(
                start=goal.start_date,
                planned_end=goal.target_date,
                finished=goal.is_completed,
                finished_on=goal.achieved_date,
                in_play=not goal.status.is_terminal(),
                period_start=start_date,
                period_end=end_date,
            )
            if not standing.in_period:
                continue
            in_period += 1
            if standing.finished_in_period:
                achieved_here += 1
            if not goal.status.is_terminal():
                goals.append(goal)

        today = today_in(current_zone())
        on_track = 0
        at_risk = 0
        progress_values = []

        for goal in goals:
            progress = goal.calculate_progress()  # a fraction, 0 to 1
            progress_values.append(progress)
            if goal_at_risk(progress, goal.start_date, goal.target_date, today):
                at_risk += 1
            else:
                on_track += 1

        avg_progress = sum(progress_values) / len(progress_values) if progress_values else 0.0
        completion_rate = (achieved_here / in_period) if in_period > 0 else 0.0

        return Result.ok(
            {
                "total_active": sum(1 for goal in goals if goal.is_active),
                "total_completed": achieved_here,
                "on_track_count": on_track,
                "at_risk_count": at_risk,
                "avg_progress_percentage": round(avg_progress * 100, 1),
                "completion_rate": round(completion_rate * 100, 1),
            }
        )

    async def calculate_event_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Event metrics for a period: the events dated in it, whatever their status.

        ``upcoming_count`` counts the ones still to happen: starting after now on
        the user's clock, and neither completed nor cancelled.
        ``total_hours_scheduled`` adds each event's ``duration_minutes``, or the
        time between its start and its end when it stores no duration.
        """
        if not self.events:
            return Result.fail(
                Errors.system(
                    message="Events service not available", operation="calculate_event_metrics"
                )
            )

        events_result = await self.events.get_user_events(user_uid)
        if events_result.is_error:
            return Result.fail(events_result)

        events = [
            event
            for event in events_result.value
            if on_a_day_in(event.event_date, start_date, end_date)
        ]

        total = len(events)
        completed = sum(1 for e in events if e.status == EntityStatus.COMPLETED)
        cancelled = sum(1 for e in events if e.status == EntityStatus.CANCELLED)

        # The status half of ``Event.is_upcoming()`` only: its date half compares
        # whole days, which would count an event that started this morning. An
        # event's start is a wall time on the user's calendar, so it is measured
        # against the wall clock in the user's zone.
        now = wall_clock_in(current_zone())
        upcoming = 0
        total_minutes = 0.0
        for event in events:
            start = event.start_datetime()
            if start is not None and start > now and not event.status.is_terminal():
                upcoming += 1
            total_minutes += self._scheduled_minutes(event)

        events_by_type: dict[str, int] = dict(
            Counter(event.event_type or "unknown" for event in events)
        )

        return Result.ok(
            {
                "total_count": total,
                "upcoming_count": upcoming,
                "completed_count": completed,
                "cancelled_count": cancelled,
                "total_hours_scheduled": round(total_minutes / 60.0, 1),
                "events_by_type": events_by_type,
            }
        )

    async def calculate_choice_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Choice metrics for a period.

        A choice's life runs from the day it was made to the day it was decided
        (``Choice.is_decided``: its ``decided_at``, else the ``completed_at`` of a
        choice closed without a recorded decision). ``total_choices`` and
        ``choices_by_domain`` count the choices in the period.

        ``decided_count`` counts the choices decided in the period.
        ``decision_quality_avg`` is the mean of
        ``Choice.get_decision_quality_score()`` over them, and ``None`` when
        there is none: no decision is no measurement, not a quality of 0.0.

        ``reviewed_count`` counts the choices holding a review dated in the
        period: a review is a point, on the day its instant falls on in the
        learner's zone, and a choice reviewed twice in the period counts once.
        It is counted over every choice the learner owns, whatever the choice's
        own dates or status, so it can exceed ``total_choices``: a choice decided
        before the period and reviewed in it is in the second and not the first.
        """
        if not self.choices:
            return Result.fail(
                Errors.system(
                    message="Choices service not available", operation="calculate_choice_metrics"
                )
            )

        choices_result = await self.choices.get_user_choices(user_uid)
        if choices_result.is_error:
            return Result.fail(choices_result)

        zone = current_zone()
        total = 0
        choices_by_domain: dict[str, int] = {}
        quality_scores: list[float] = []
        reviewed = 0
        for choice in choices_result.value:
            if any(
                on_a_day_in(local_day(review.reviewed_at, zone), start_date, end_date)
                for review in choice.reviews
            ):
                reviewed += 1
            standing = standing_in_period(
                start=local_day(choice.created_at, zone),
                planned_end=local_day(choice.decision_deadline, zone),
                finished=choice.is_decided(),
                finished_on=local_day(choice.decided_at or choice.completed_at, zone),
                in_play=not choice.status.is_terminal(),
                period_start=start_date,
                period_end=end_date,
            )
            if not standing.in_period:
                continue
            total += 1
            domain = choice.domain.value if choice.domain else NO_CATEGORY_LABEL
            choices_by_domain[domain] = choices_by_domain.get(domain, 0) + 1
            if standing.finished_in_period:
                quality_scores.append(choice.get_decision_quality_score())

        return Result.ok(
            {
                "total_choices": total,
                "decided_count": len(quality_scores),
                "reviewed_count": reviewed,
                "choices_by_domain": choices_by_domain,
                "decision_quality_avg": (
                    round(sum(quality_scores) / len(quality_scores), 2) if quality_scores else None
                ),
            }
        )

    async def calculate_principle_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Principle metrics for a period.

        A principle's life begins on its ``adopted_date``, else the day it was
        made, and has no end: it is not a thing that gets finished. Every figure
        is about the principles in the period, and an archived one is in none.
        ``active_principles`` counts the ones in play, a paused principle among
        them, so it equals ``total_principles``. ``adopted_count`` counts the ones
        whose life begins in the period.
        """
        if not self.principles:
            return Result.fail(
                Errors.system(
                    message="Principles service not available",
                    operation="calculate_principle_metrics",
                )
            )

        principles_result = await self.principles.get_user_principles(user_uid)
        if principles_result.is_error:
            return Result.fail(principles_result)

        zone = current_zone()
        principles: list[Principle] = []
        adopted_here = 0
        for principle in principles_result.value:
            standing = standing_in_period(
                start=principle.adopted_date or local_day(principle.created_at, zone),
                planned_end=None,
                finished=False,
                finished_on=None,
                in_play=not principle.status.is_terminal(),
                period_start=start_date,
                period_end=end_date,
            )
            if standing.in_period:
                principles.append(principle)
            if standing.begun_in_period:
                adopted_here += 1

        total = len(principles)
        active = sum(1 for p in principles if not p.status.is_terminal())

        # ``strength`` is a PrincipleStrength or None. ``rank()`` runs from 1
        # (EXPLORING) to CORE's 5; dividing by CORE's rank puts ``avg_strength`` on
        # the 0-1 scale ``alignment_score`` multiplies into a percent.
        # ``from_value`` reads a missing strength as MODERATE.
        strongest_rank = PrincipleStrength.CORE.rank()
        strengths = [
            PrincipleStrength.from_value(p.strength).rank() / strongest_rank for p in principles
        ]
        avg_strength = sum(strengths) / len(strengths) if strengths else 0.0

        by_category: dict[str, int] = dict(
            Counter(principle.category or NO_CATEGORY_LABEL for principle in principles)
        )

        # Average strength stands in for alignment: nothing here reads the goals
        # and habits a principle guides.
        alignment_score = avg_strength

        return Result.ok(
            {
                "total_principles": total,
                "active_principles": active,
                "adopted_count": adopted_here,
                "avg_strength": round(avg_strength, 2),
                "principles_by_category": by_category,
                "alignment_score": round(alignment_score * 100, 1),
            }
        )

    # ========================================================================
    # LAYER 0: KNOWLEDGE & CURRICULUM METRICS (NEW)
    # ========================================================================

    async def calculate_knowledge_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Calculate knowledge substance metrics (Layer 0).

        This provides insights into how well knowledge is being APPLIED
        in real life, not just learned theoretically.

        Scoped to the path steps the LEARNER engaged with in the window, which
        has to travel over an edge: curriculum is SHARED and ownerless, so no
        ``user_uid`` property exists on it to filter by. The corpus-wide view of
        the same subgraph is a different question, already answered by
        ``KnowledgeHealthService`` (ADR-080 H1).

        The subject is PathStep, not atomic Ku, despite the output vocabulary: a
        step's personal substance is the mean over the Kus it teaches, so
        counting its Kus alongside it would count the same applications twice.
        (The reason used to be that ``Ku`` inherits ``substance_score() -> 0.0``
        from ``Entity``. That held only while the score came off the node.)

        MAGNITUDES ARE PER-LEARNER, like the selection. Every score here comes
        from ``PsService.get_user_substance_scores``, which counts THIS learner's
        six activity channels out of their own ``UserContext``. It deliberately
        does NOT use ``PathStep.substance_score()``: that reads counters
        ``increment_substance`` writes onto the shared node with no ``user_uid``,
        so on a multi-tenant instance it reports every learner's activity on the
        material this learner happened to open.

        Three consequences of the personal figure, all intended:

        * **No time decay.** The node carries a ``last_*_date`` per channel; the
          UserContext channel maps carry uids only. A personal decay curve is
          not computable from this input, so the score is cumulative. See
          ``review_recommendations`` below for what that does to the list.
        * **Six channels, not five.** Principles (``GROUNDED_IN_KNOWLEDGE``,
          0.07 each, capped 0.15) contribute to the personal score; there is no
          node counter for them, so the global figure never saw them.
        * **A step with no personal activity scores 0.0** and lands in
          ``theoretical_knowledge``. That is the band's own definition — read
          about, not applied — and it is the correct reading for a step the
          learner opened and never carried into a task, habit, event, entry,
          choice or principle. Excluding such steps instead would make the
          average climb as the learner takes up more material without applying
          it, which inverts what the metric is for. Expect the distribution to
          sit much lower than the pre-2026-08 global one.

        Args:
            user_uid: User identifier
            start_date: Start of reporting period
            end_date: End of reporting period

        Returns:
            Result[dict] with knowledge substance analysis:
            {
                "total_knowledge_units": 50,
                "avg_substance_score": 0.62,
                "theoretical_knowledge": 15, # < 0.3 substance
                "applied_knowledge": 20, # 0.3-0.6
                "practiced_knowledge": 10, # 0.6-0.8
                "embodied_knowledge": 5, # 0.8+
                "knowledge_by_domain": {
                    "TECH": {"count": 20, "avg_substance": 0.75},
                    "BUSINESS": {"count": 15, "avg_substance": 0.52}
                },
                "review_recommendations": [
                    {"ku_uid": "ps.python.decorators", "title": "...",
                     "current_substance": 0.1}
                ]
            }

            ``review_recommendations`` lists the engaged steps whose PERSONAL
            substance sits under the 0.5 review threshold — the threshold
            ``PathStep.needs_review()`` uses — least-substantiated first,
            capped at 10.

            It REPLACES the old ``decay_warnings`` key rather than reusing it.
            That key promised a decay prediction and carried a
            ``days_until_review``; per-user substance has no clock to predict
            from, because the channel maps carry uids and no timestamps.
            Predicting from the node's dates would put another learner's
            practice on this learner's calendar — the contamination this metric
            exists to remove — and timing it off the engagement edge would
            measure a different event (opening a step is not applying it).
            Keeping the name over incompatible semantics would have been a
            legacy path preserved, which One Path Forward does not allow, so
            the field that cannot be computed is gone rather than pinned at 0.

            The ``ku_uid`` / ``total_knowledge_units`` keys are historical
            spelling: the values are PathStep uids and counts, per the subject
            note above. Renaming them is an API change for the report
            templates, so the names stay and this says what they carry.
        """
        if not self.ku_service:
            return Result.fail(
                Errors.system(
                    message="PsService not available", operation="calculate_knowledge_metrics"
                )
            )

        if not self.cross_domain_backend:
            return Result.fail(
                Errors.system(
                    message=(
                        "CrossDomainBackend not available — the learner's activity "
                        "channels cannot be read, so substance has no per-learner source"
                    ),
                    operation="calculate_knowledge_metrics",
                )
            )

        try:
            kus_result = await self.ku_service.find_engaged_steps_in_window(
                user_uid, start_date, end_date
            )

            # A failed read is NOT an empty learner. The combined
            # `is_error or not value` check that used to stand here turned a
            # Neo4j outage into a successful all-zero report, which then got
            # persisted as though the week had genuinely contained no learning.
            if kus_result.is_error:
                return Result.fail(kus_result)

            if not kus_result.value:
                return Result.ok(
                    {
                        "total_knowledge_units": 0,
                        "avg_substance_score": 0.0,
                        "theoretical_knowledge": 0,
                        "applied_knowledge": 0,
                        "practiced_knowledge": 0,
                        "embodied_knowledge": 0,
                        "knowledge_by_domain": {},
                        "review_recommendations": [],
                        "date_range": f"{start_date} to {end_date}",
                    }
                )

            knowledge_units = kus_result.value

            # The learner's own activity channels, read ONCE and UNWINDOWED.
            #
            # Deliberately not `UserService.get_rich_unified_context`. Those maps
            # exist for planning, so the MEGA-QUERY admits a row only if it is
            # currently open or was touched inside a 30-day window — and unevenly:
            # an ACTIVE habit is admitted at any age while an event outside the
            # window vanishes entirely. Substance is cumulative (a task completed
            # last year still applied the knowledge), so a planning window would
            # understate it, shift the bands, and raise review warnings on
            # knowledge the learner did apply — purely because of its age.
            channels_result = await self.cross_domain_backend.get_user_knowledge_channels(
                user_uid, list(SUBSTANCE_ACTIVITY_TYPES)
            )
            if channels_result.is_error:
                return Result.fail(channels_result)

            # One read for the whole window's step→Ku composition. Same rule as
            # the engagement read above: a failed scoring pass is not a learner
            # who applied nothing.
            scores_result = await self.ku_service.get_user_substance_scores(
                [ku.uid for ku in knowledge_units],
                channel_maps_from_rows(channels_result.value or []),
            )
            if scores_result.is_error:
                return Result.fail(scores_result)
            substance_by_uid = scores_result.value

            # Analyze substance scores
            total_substance = 0.0
            band_counts = dict.fromkeys(SubstanceBand, 0)

            by_domain: dict[str, dict[str, Any]] = {}
            review_recommendations = []

            for ku in knowledge_units:
                # Backend returns PathStep instances. The score is the
                # LEARNER's, not the node's — ku.substance_score() would be the
                # corpus-global figure this metric deliberately no longer reads.
                substance = substance_by_uid[ku.uid]

                total_substance += substance

                band_counts[SubstanceBand.from_score(substance)] += 1

                # Group by domain
                domain = ku.domain.value if ku.domain else NO_CATEGORY_LABEL
                if domain not in by_domain:
                    by_domain[domain] = {"count": 0, "total_substance": 0.0}
                by_domain[domain]["count"] += 1
                by_domain[domain]["total_substance"] += substance

                # This learner's substance is under the 0.5 threshold
                # PathStep.needs_review() uses. Not a decay prediction — there
                # is no personal clock to predict from — so this carries no
                # days-until field at all rather than one pinned at 0.
                if substance < 0.5:
                    review_recommendations.append(
                        {
                            "ku_uid": ku.uid,
                            "title": ku.title,
                            "current_substance": round(substance, 2),
                        }
                    )

            count = len(knowledge_units)
            avg_substance = total_substance / count if count > 0 else 0.0

            # Calculate average substance by domain
            knowledge_by_domain = {}
            for domain, data in by_domain.items():
                knowledge_by_domain[domain] = {
                    "count": data["count"],
                    "avg_substance": round(data["total_substance"] / data["count"], 2),
                }

            return Result.ok(
                {
                    "total_knowledge_units": count,
                    "avg_substance_score": round(avg_substance, 2),
                    "theoretical_knowledge": band_counts[SubstanceBand.THEORETICAL],
                    "applied_knowledge": band_counts[SubstanceBand.APPLIED],
                    "practiced_knowledge": band_counts[SubstanceBand.PRACTICED],
                    "embodied_knowledge": band_counts[SubstanceBand.EMBODIED],
                    "knowledge_by_domain": knowledge_by_domain,
                    # Least-substantiated first, so the cap keeps the ten that
                    # most need work rather than an arbitrary ten.
                    "review_recommendations": sorted(
                        review_recommendations, key=get_current_substance
                    )[:10],
                    "date_range": f"{start_date} to {end_date}",  # Show filtered date range
                    "user_uid": user_uid,
                }
            )

        except DATA_CONVERSION_EXCEPTIONS as e:
            logger.error(f"Failed to calculate knowledge metrics: {e}")
            return Result.fail(
                Errors.system(
                    message="Knowledge metrics calculation failed",
                    exception=e,
                    operation="calculate_knowledge_metrics",
                )
            )
        except Exception as e:  # safety-net: catch unexpected errors
            logger.error(f"Unexpected error calculating knowledge metrics: {type(e).__name__}: {e}")
            return Result.fail(
                Errors.system(
                    message="Knowledge metrics calculation failed",
                    exception=e,
                    operation="calculate_knowledge_metrics",
                )
            )

    async def calculate_curriculum_metrics(
        self, user_uid: UserUID
    ) -> Result[CurriculumProgressMetrics]:
        """
        The learner's progress through their learning paths (Layer 0).

        Two reads and a derivation. The paths are the learner's own — enrolled
        or authored (``LpService.list_user_paths``), each with its steps; the
        mastered set is every entity the learner holds a MASTERED edge to
        (``UserProgressService.get_mastered_uids``). A path is completed when it
        has steps and the learner has mastered every one; any other path is
        active. Step figures count distinct steps across the learner's paths, so
        a step two paths share is counted once. The current focus is the active
        path with the largest mastered fraction (ties go to the lower uid).

        Knowledge counts come from the learner's engagement edges
        (``PsService.count_engaged_knowledge``) — curriculum is shared and has
        no owner, so "the learner's knowledge" is what they have engaged.

        A failed read fails the metric: none of the three falls back to zero.
        """
        if self.lp_service is None or self.user_progress is None:
            return Result.fail(
                Errors.system(
                    message="LpService and UserProgressService are required",
                    operation="calculate_curriculum_metrics",
                )
            )

        paths_result = await self.lp_service.list_user_paths(user_uid, limit=QueryLimit.MAXIMUM)
        if paths_result.is_error:
            return Result.fail(paths_result)
        paths = paths_result.value or []
        warn_if_capped(logger, "Curriculum metrics", paths, user_uid=user_uid)

        mastered_result = await self.user_progress.get_mastered_uids(user_uid)
        if mastered_result.is_error:
            return Result.fail(mastered_result)
        mastered_uids = mastered_result.value

        knowledge: PsEngagementCountsRow = {"total": 0, "mastered": 0}
        if self.ku_service:
            counts_result = await self.ku_service.count_engaged_knowledge(user_uid)
            if counts_result.is_error:
                return Result.fail(counts_result)
            knowledge = counts_result.value

        completed_paths = 0
        step_uids: set[str] = set()
        # The furthest-along active path, ranked on its exact ratio — rounding
        # first would tie 98/99 with 99/100.
        focus_path: LearningPath | None = None
        focus_ratio = 0.0
        for path in paths:
            path_step_uids = {step.uid for step in _path_steps(path)}
            step_uids |= path_step_uids
            mastered_here = len(path_step_uids & mastered_uids)
            if path_step_uids and mastered_here == len(path_step_uids):
                completed_paths += 1
                continue
            ratio = mastered_here / len(path_step_uids) if path_step_uids else 0.0
            if (
                focus_path is None
                or ratio > focus_ratio
                or (ratio == focus_ratio and path.uid < focus_path.uid)
            ):
                focus_path, focus_ratio = path, ratio

        focus = (
            CurriculumFocus(
                lp_uid=focus_path.uid, lp_title=focus_path.title, progress=round(focus_ratio, 2)
            )
            if focus_path is not None
            else None
        )
        mastered_steps = len(step_uids & mastered_uids)
        return Result.ok(
            CurriculumProgressMetrics(
                active_learning_paths=len(paths) - completed_paths,
                completed_learning_paths=completed_paths,
                in_progress_path_steps=len(step_uids) - mastered_steps,
                completed_path_steps=mastered_steps,
                total_knowledge_units=knowledge["total"],
                mastered_knowledge_units=knowledge["mastered"],
                current_focus=focus,
            )
        )

    # ========================================================================
    # LAYER 2: JOURNAL METRICS
    # ========================================================================

    async def calculate_journal_metrics(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[dict[str, Any]]:
        """
        Calculate journal reflection metrics (Layer 2).

        UPDATED (January 2026): Queries Report nodes instead of Journal nodes.
        This ensures new content created via the Report path is included in analytics.

        Analyzes journal entries for reflection patterns, themes,
        and metacognition quality.

        Args:
            user_uid: User identifier
            start_date: Start of reporting period
            end_date: End of reporting period

        Returns:
            Result[dict] with journal analysis:
            {
                "total_entries": 15,
                "avg_entry_length": 1250, # characters
                "reflection_frequency": 0.5, # entries per day
                "top_themes": ["learning", "meditation", "productivity"],
                "action_items_identified": 23,
                "metacognition_score": 0.72 # journal substance contribution
            }
        """
        if not self.content_enrichment:
            return Result.fail(
                Errors.system(
                    message="ContentEnrichmentService not available",
                    operation="calculate_journal_metrics",
                )
            )

        try:
            # Query Report nodes directly instead of calling list_journals()
            # This ensures we capture journals created via the Report path
            journals_result = await self._get_journal_reports(user_uid, start_date, end_date)
            if journals_result.is_error:
                return Result.fail(journals_result)
            journals = journals_result.value

            if not journals:
                return Result.ok(
                    {
                        "total_entries": 0,
                        "avg_entry_length": 0,
                        "reflection_frequency": 0.0,
                        "top_themes": [],
                        "action_items_identified": 0,
                        "metacognition_score": 0.0,
                    }
                )

            # Calculate metrics
            total_entries = len(journals)
            total_length = 0
            all_themes: list[str] = []
            action_items_count = 0

            for journal in journals:
                # Entry length - use processed_content from Report
                content = journal.get("processed_content", "")
                if content:
                    total_length += len(content)

                # Themes and action items from metadata
                metadata = journal.get("metadata") or {}
                if isinstance(metadata, dict):
                    themes = metadata.get("themes", [])
                    if isinstance(themes, list):
                        all_themes.extend(themes)
                    action_items = metadata.get("action_items", [])
                    if isinstance(action_items, list):
                        action_items_count += len(action_items)

            avg_length = total_length / total_entries if total_entries > 0 else 0

            # Calculate reflection frequency (entries per day)
            days_in_period = (end_date - start_date).days + 1
            frequency = total_entries / days_in_period if days_in_period > 0 else 0

            # Top themes (count frequency)
            theme_counts: dict[str, int] = Counter(all_themes)
            top_themes = sorted(theme_counts.items(), key=get_theme_count, reverse=True)[:5]
            top_themes_list = [theme for theme, _ in top_themes]

            # Metacognition score (placeholder - would need deeper analysis)
            # For now, use frequency + length as proxy
            metacognition_score = min(1.0, (frequency * 0.5) + (min(avg_length, 2000) / 2000 * 0.5))

            return Result.ok(
                {
                    "total_entries": total_entries,
                    "avg_entry_length": int(avg_length),
                    "reflection_frequency": round(frequency, 2),
                    "top_themes": top_themes_list,
                    "action_items_identified": action_items_count,
                    "metacognition_score": round(metacognition_score, 2),
                }
            )

        except DATA_CONVERSION_EXCEPTIONS as e:
            logger.error(f"Failed to calculate journal metrics: {e}")
            return Result.fail(
                Errors.system(
                    message="Journal metrics calculation failed",
                    exception=e,
                    operation="calculate_journal_metrics",
                )
            )
        except Exception as e:  # safety-net: catch unexpected errors
            logger.error(f"Unexpected error calculating journal metrics: {type(e).__name__}: {e}")
            return Result.fail(
                Errors.system(
                    message="Journal metrics calculation failed",
                    exception=e,
                    operation="calculate_journal_metrics",
                )
            )

    async def _get_journal_reports(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> Result[list[JournalEntryRow]]:
        """Journal source entries for a user within a date range.

        Args:
            user_uid: User identifier
            start_date: Start of date range
            end_date: End of date range

        Returns:
            Result holding the backend's typed rows, or a failed Result when the
            backend is unavailable or the read fails.
        """
        # Use cross_domain_backend for journal queries
        if not self.cross_domain_backend:
            return Result.fail(
                Errors.system(
                    message="CrossDomainBackend not available",
                    operation="calculate_journal_metrics",
                )
            )

        # The range's days are days in the user's zone: from the first instant of
        # the first to the last instant of the last, read on the stored clock — the
        # digits the entries' naive stamps carry.
        zone = current_zone()
        range_start, _ = local_day_bounds(start_date, zone)
        _, range_end = local_day_bounds(end_date, zone)
        start_datetime = as_stored_clock(range_start)
        end_datetime = as_stored_clock(range_end - timedelta(microseconds=1))

        try:
            result = await self.cross_domain_backend.get_journal_entries_in_range(
                user_uid=user_uid,
                start_datetime=start_datetime.isoformat(),
                end_datetime=end_datetime.isoformat(),
            )
            if result.is_error:
                logger.warning(f"Failed to query journal entries: {result.error}")
                return Result.fail(result)

            return Result.ok(result.value)

        except NEO4J_EXCEPTIONS as e:
            logger.warning(f"Failed to query journal entries: {e}")
            return Result.fail(
                Errors.database(
                    operation="get_journal_entries_in_range",
                    message=f"Failed to query journal entries: {e}",
                )
            )
        except Exception as e:  # safety-net: catch unexpected errors
            logger.warning(f"Unexpected error querying journal entries: {type(e).__name__}: {e}")
            return Result.fail(
                Errors.system(
                    message="Failed to query journal entries",
                    exception=e,
                    operation="get_journal_entries_in_range",
                )
            )

    # ========================================================================
    # HELPERS
    # ========================================================================

    def _scheduled_minutes(self, event: Event) -> float:
        """The minutes an event takes: its ``duration_minutes``, else its start to its end."""
        if event.duration_minutes:
            return float(event.duration_minutes)
        start, end = event.start_datetime(), event.end_datetime()
        if start is None or end is None or end <= start:
            return 0.0
        return (end - start).total_seconds() / 60.0

    def _is_overdue(self, task: Task) -> bool:
        """Overdue as the task list counts it: past due and not in a terminal status."""
        return task.is_overdue()
