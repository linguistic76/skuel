"""
Schedule Intelligence Mixin
============================

Method 8 of UserContextIntelligence:
- get_schedule_aware_recommendations() - Recommendations considering schedule and capacity

Schedule-aware recommendations take into account:
- Current events and scheduled activities
- Energy levels and preferred times
- Available time slots
- Workload and capacity limits
- Conflict detection and avoidance

A habit is recommended only when it recurs today and is not done today, by the
calendar's own rule (``CalendarService.habit_items_for_day``).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from core.models.context_types import ScheduleAwareRecommendation
from core.models.enums.entity_enums import EntityType
from core.models.enums.scheduling_enums import TimeOfDay
from core.models.event.calendar_models import pending_habit_uids
from core.services.user.intelligence._base import IntelligenceMixinBase
from core.services.user.rich_context import rich_entity_titles
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import now_in, today_in, wall_clock_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from core.models.event.calendar_models import CalendarItem
    from core.models.habit.habit import Habit
    from core.models.task.task import Task
    from core.ports.query_types import RichEntityItem

_DEFAULT_TASK_DURATION_MINUTES = 30
_DEFAULT_HABIT_DURATION_MINUTES = 15

# The slots in which focused work and learning fit best. ``TimeOfDay`` is the
# one vocabulary of habitual time; these name the slots, never the hours.
_FOCUS_SLOTS: frozenset[TimeOfDay] = frozenset(
    {TimeOfDay.EARLY_MORNING, TimeOfDay.MORNING, TimeOfDay.AFTERNOON}
)
_LEARNING_SLOTS: frozenset[TimeOfDay] = frozenset({TimeOfDay.EARLY_MORNING, TimeOfDay.MORNING})


def _minutes_taken(items: Iterable[CalendarItem], start: datetime, end: datetime) -> int:
    """The minutes of ``start``..``end`` the items occupy, an overlap counted once.

    Calendar items carry wall-clock times, as ``start`` and ``end`` do. A cancelled,
    completed or failed item takes no time.
    """
    spans = sorted(
        (max(item.start_time, start), min(item.end_time, end))
        for item in items
        if item.start_time < end
        and item.end_time > start
        and not (item.status is not None and item.status.is_terminal())
    )
    taken = timedelta()
    covered_until = start
    for span_start, span_end in spans:
        span_start = max(span_start, covered_until)
        if span_end > span_start:
            taken += span_end - span_start
            covered_until = span_end
    return int(taken.total_seconds() // 60)


def _priority_first(scored_task: tuple[float, str]) -> float:
    """Sort key over ``(priority, uid)``: the highest priority first; a stable sort
    keeps tasks of one priority in the order the context lists them."""
    return -scored_task[0]


def _entity_durations(
    items: Iterable[RichEntityItem[Task]] | Iterable[RichEntityItem[Habit]],
) -> dict[str, int]:
    """Positive stored ``duration_minutes`` by uid from ``entities_rich`` items."""
    durations: dict[str, int] = {}
    for item in items:
        entity = item["entity"]
        duration = entity.duration_minutes
        if duration is not None and not isinstance(duration, bool) and duration > 0:
            durations[entity.uid] = duration
    return durations


class ScheduleIntelligenceMixin(IntelligenceMixinBase):
    """
    Mixin providing schedule-aware recommendation methods.

    Requires self.context (RichUserContext — rich-only fields are needed).
    """

    # =========================================================================
    # METHOD 8: Schedule-Aware Recommendations
    # =========================================================================

    async def get_schedule_aware_recommendations(
        self,
        max_recommendations: int = 5,
        time_horizon_hours: int = 8,
        respect_energy: bool = True,
    ) -> Result[list[ScheduleAwareRecommendation]]:
        """
        Get recommendations that consider the user's schedule and capacity.

        Every recommendation names its entity by the title the rich context carries
        for it (``rich_entity_titles``); a uid the context has no title for — a Ku
        the user has not engaged — stands as itself and the reader resolves it.

        This method synthesizes:
        - The events in the horizon and their real durations (the calendar)
        - The habits that recur today and are not done today (the calendar)
        - Available time and capacity
        - Energy levels and preferred times
        - Priority and urgency across all domains
        - Conflict detection and avoidance

        **Synthesis Algorithm:**
        1. Calculate the free minutes in the horizon from the calendar's events
        2. Assess current energy and capacity
        3. Gather candidates from all domains (tasks, habits pending today,
           learning, goals)
        4. Score each candidate by schedule fit, energy match, and priority
        5. Filter and rank by overall score
        6. Generate actionable recommendations

        Args:
            max_recommendations: Maximum number of recommendations to return
            time_horizon_hours: How far ahead to look (default 8 hours)
            respect_energy: Whether to consider current energy level

        Returns:
            Result[list[ScheduleAwareRecommendation]] sorted by overall score. It is an
            error only when the calendar cannot be read: the free time is the answer's
            premise, and a guess would rank every candidate against a capacity nobody has;
            and a habit whose day could not be read may already be done.
        """
        # Rich context is compile-time enforced via `context: RichUserContext`.
        recommendations: list[ScheduleAwareRecommendation] = []

        # Calculate available capacity
        available = await self._calculate_available_minutes(time_horizon_hours)
        if available.is_error:
            return Result.fail(available)
        available_minutes = available.value
        pending = await self._pending_habits_for_schedule()
        if pending.is_error:
            return Result.fail(pending)
        current_energy = self._assess_current_energy()
        current_time_slot = self._get_current_time_slot()
        titles = rich_entity_titles(self.context)

        # Check if user is at capacity (recommend rest)
        if self.context.current_workload_score >= 0.9:
            recommendations.append(
                self._create_rest_recommendation(
                    rationale="Workload is at 90%+ capacity. Consider taking a break."
                )
            )

        # Gather candidates from each domain and score them
        task_recs = self._get_task_schedule_recommendations(
            available_minutes, current_energy, current_time_slot, respect_energy, titles
        )
        habit_recs = self._get_habit_schedule_recommendations(
            available_minutes,
            current_energy,
            current_time_slot,
            respect_energy,
            titles,
            pending.value,
        )
        learning_recs = self._get_learning_schedule_recommendations(
            available_minutes, current_energy, current_time_slot, respect_energy, titles
        )
        goal_recs = self._get_goal_schedule_recommendations(
            available_minutes, current_energy, current_time_slot, respect_energy, titles
        )

        # Combine all recommendations
        all_recs = task_recs + habit_recs + learning_recs + goal_recs
        recommendations.extend(all_recs)

        # Sort by overall score (descending)
        from core.utils.sort_functions import get_schedule_recommendation_score

        recommendations.sort(key=get_schedule_recommendation_score, reverse=True)

        return Result.ok(recommendations[:max_recommendations])

    async def _calculate_available_minutes(self, time_horizon_hours: int) -> Result[int]:
        """The minutes free in the next ``time_horizon_hours``, capped at the daily budget.

        The horizon starts now on the wall clock. The user's events in it — every
        priority, none cancelled, completed or failed, read from the calendar — take the
        minutes they overlap it, overlapping events counted once. What they leave is
        capped at the day's minutes (``available_minutes_daily``). The workload score
        takes none: it counts items, the tasks and habits this method offers among
        them, and its part here is the rest recommendation and the energy guess. A
        failed calendar read fails the answer.
        """
        total_minutes = time_horizon_hours * 60
        start = wall_clock_in(current_zone())
        end = start + timedelta(minutes=total_minutes)

        events = await self.calendar.event_items_in_range(
            self.context.user_uid, start.date(), end.date()
        )
        if events.is_error:
            return Result.fail(events)
        event_minutes = _minutes_taken(events.value, start, end)

        available = total_minutes - event_minutes
        return Result.ok(max(0, min(available, self.context.available_minutes_daily)))

    async def _pending_habits_for_schedule(self) -> Result[frozenset[str]]:
        """The user's habits that recur today, in their zone, and are not done today.

        Both are the calendar's to decide (``CalendarService.habit_items_for_day``);
        this reads its answer. The habits this method can recommend are the at-risk
        ones and the daily ones: a user with neither costs no read. A failed read
        fails the answer.
        """
        if not (self.context.get_habits_needing_reinforcement() or self.context.daily_habits):
            return Result.ok(frozenset())
        occurrences = await self.calendar.habit_items_for_day(
            self.context.user_uid, today_in(current_zone())
        )
        if occurrences.is_error:
            return Result.fail(occurrences)
        return Result.ok(pending_habit_uids(occurrences.value))

    def _assess_current_energy(self) -> str:
        """The user's energy as a category: a guess from the workload score alone."""
        if self.context.current_workload_score > 0.7:
            return "low"
        return "medium"

    def _get_current_time_slot(self) -> TimeOfDay:
        """The slot recommendations are scored for: the user's preferred slot, else the clock's.

        ``ANYTIME`` is the default preference and means "no preference", so it
        falls through to the clock; the hour becomes a slot through
        ``TimeOfDay.from_hour``, the one hour↔slot mapping. The result is never
        ``ANYTIME``.
        """
        preferred = self.context.preferred_time
        if preferred is not TimeOfDay.ANYTIME:
            return preferred
        return TimeOfDay.from_hour(now_in(current_zone()).hour)

    def _create_rest_recommendation(self, rationale: str) -> ScheduleAwareRecommendation:
        """Create a rest recommendation when capacity is exceeded."""
        return ScheduleAwareRecommendation(
            uid="rest",
            entity_type="meta",
            recommendation_type="rest",
            title="Take a Break",
            rationale=rationale,
            suggested_time_slot="now",
            estimated_duration_minutes=15,
            fits_available_time=True,
            schedule_fit_score=1.0,
            energy_match_score=1.0,
            priority_score=0.9,
            overall_score=0.95,
        )

    def _get_task_schedule_recommendations(
        self,
        available_minutes: int,
        current_energy: str,
        current_time_slot: TimeOfDay,
        respect_energy: bool,
        titles: Mapping[str, str],
    ) -> list[ScheduleAwareRecommendation]:
        """Get schedule-aware task recommendations."""
        blocked_task_uids = self.context.get_blocked_tasks()
        durations = _entity_durations(self.context.entities_rich.get("tasks", []))
        priorities = self.context.task_priorities
        recommendations = []

        # Prioritize overdue tasks, highest priority first, then take three.
        overdue = [
            (priorities.get(task_uid, 0.5), task_uid) for task_uid in self.context.overdue_task_uids
        ]
        overdue.sort(key=_priority_first)
        for _, task_uid in overdue[:3]:
            duration = durations.get(task_uid, _DEFAULT_TASK_DURATION_MINUTES)
            score = self._calculate_schedule_score(
                entity_type="task",
                priority=1.0,  # Overdue = highest priority
                energy_required="medium",
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=task_uid,
                    entity_type="task",
                    recommendation_type="task",
                    title=titles.get(task_uid, task_uid),
                    rationale="This task is overdue and needs attention",
                    suggested_time_slot="now",
                    estimated_duration_minutes=duration,
                    fits_available_time=available_minutes >= duration,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                    deadline="overdue",
                    blocks_other_work=task_uid in blocked_task_uids,
                )
            )

        # Add today's tasks: of the tasks due today the open ones (``today_task_uids``
        # holds a finished task too), highest priority first, then three of them.
        open_task_uids = set(self.context.active_task_uids)
        overdue_task_uids = set(self.context.overdue_task_uids)
        due_today = [
            (priorities.get(task_uid, 0.5), task_uid)
            for task_uid in self.context.today_task_uids
            if task_uid in open_task_uids and task_uid not in overdue_task_uids
        ]
        due_today.sort(key=_priority_first)
        for priority, task_uid in due_today[:3]:
            duration = durations.get(task_uid, _DEFAULT_TASK_DURATION_MINUTES)
            score = self._calculate_schedule_score(
                entity_type="task",
                priority=priority,
                energy_required="medium",
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=task_uid,
                    entity_type="task",
                    recommendation_type="task",
                    title=titles.get(task_uid, task_uid),
                    rationale="Scheduled for today",
                    suggested_time_slot=current_time_slot.value,
                    estimated_duration_minutes=duration,
                    fits_available_time=available_minutes >= duration,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                )
            )

        return recommendations

    def _get_habit_schedule_recommendations(
        self,
        available_minutes: int,
        current_energy: str,
        current_time_slot: TimeOfDay,
        respect_energy: bool,
        titles: Mapping[str, str],
        pending: Collection[str],
    ) -> list[ScheduleAwareRecommendation]:
        """Get schedule-aware habit recommendations, of the habits ``pending`` today."""
        at_risk_habits = self.context.get_habits_needing_reinforcement()
        at_risk_set = set(at_risk_habits)
        durations = _entity_durations(self.context.entities_rich.get("habits", []))
        recommendations = []

        # Prioritize at-risk habits (streak protection)
        for habit_uid in [uid for uid in at_risk_habits if uid in pending][:3]:
            duration = durations.get(habit_uid, _DEFAULT_HABIT_DURATION_MINUTES)
            streak = self.context.habit_streaks.get(habit_uid, 0)
            # Higher streak = higher priority to maintain
            priority = min(1.0, 0.5 + (streak * 0.05))

            score = self._calculate_schedule_score(
                entity_type="habit",
                priority=priority,
                energy_required="low",  # Habits are usually easier
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=habit_uid,
                    entity_type="habit",
                    recommendation_type="habit",
                    title=titles.get(habit_uid, habit_uid),
                    rationale=f"Protect your {streak}-day streak!",
                    suggested_time_slot="now",
                    estimated_duration_minutes=duration,
                    fits_available_time=available_minutes >= duration,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                    streak_at_risk=True,
                )
            )

        # Add daily habits (excluding at-risk habits before slicing to three)
        for habit_uid in [
            uid for uid in self.context.daily_habits if uid in pending and uid not in at_risk_set
        ][:3]:
            duration = durations.get(habit_uid, _DEFAULT_HABIT_DURATION_MINUTES)
            streak = self.context.habit_streaks.get(habit_uid, 0)
            priority = min(1.0, 0.3 + (streak * 0.03))

            score = self._calculate_schedule_score(
                entity_type="habit",
                priority=priority,
                energy_required="low",
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=habit_uid,
                    entity_type="habit",
                    recommendation_type="habit",
                    title=titles.get(habit_uid, habit_uid),
                    rationale=f"Maintain your {streak}-day streak",
                    suggested_time_slot=current_time_slot.value,
                    estimated_duration_minutes=duration,
                    fits_available_time=available_minutes >= duration,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                )
            )

        return recommendations

    def _get_learning_schedule_recommendations(
        self,
        available_minutes: int,
        current_energy: str,
        current_time_slot: TimeOfDay,
        respect_energy: bool,
        titles: Mapping[str, str],
    ) -> list[ScheduleAwareRecommendation]:
        """Get schedule-aware learning recommendations."""
        recommendations = []

        # Get ready-to-learn knowledge units
        ready_to_learn = self.context.get_ready_to_learn()[:3]

        for ku_uid in ready_to_learn:
            # Learning asks the most of the focus slots
            energy_required = "high" if current_time_slot in _FOCUS_SLOTS else "medium"

            # Higher priority for knowledge the life path holds
            is_life_path = ku_uid in self.context.life_path_knowledge_uids
            priority = 0.7 if is_life_path else 0.5

            score = self._calculate_schedule_score(
                entity_type="knowledge",
                priority=priority,
                energy_required=energy_required,
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=ku_uid,
                    entity_type="knowledge",
                    recommendation_type="learn",
                    title=titles.get(ku_uid, ku_uid),
                    rationale="Prerequisites met, ready to learn",
                    suggested_time_slot=(
                        TimeOfDay.MORNING.value if current_energy != "low" else "later"
                    ),
                    estimated_duration_minutes=45,
                    fits_available_time=available_minutes >= 45,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                    life_path_aligned=is_life_path,
                    preparation_needed=("Review prerequisites",) if not is_life_path else (),
                )
            )

        return recommendations

    def _get_goal_schedule_recommendations(
        self,
        available_minutes: int,
        current_energy: str,
        current_time_slot: TimeOfDay,
        respect_energy: bool,
        titles: Mapping[str, str],
    ) -> list[ScheduleAwareRecommendation]:
        """Get schedule-aware goal advancement recommendations."""
        recommendations = []

        # Focus on primary goal
        if self.context.primary_goal_focus:
            goal_uid = self.context.primary_goal_focus
            progress = self.context.goal_progress.get(goal_uid, 0)

            # Lower progress = higher priority
            priority = 1.0 - (progress * 0.5)

            score = self._calculate_schedule_score(
                entity_type="goal",
                priority=priority,
                energy_required="medium",
                current_energy=current_energy,
                time_slot=current_time_slot,
                respect_energy=respect_energy,
            )
            recommendations.append(
                ScheduleAwareRecommendation(
                    uid=goal_uid,
                    entity_type="goal",
                    recommendation_type="goal",
                    title=titles.get(goal_uid, goal_uid),
                    rationale=f"Currently at {int(progress * 100)}% - advance toward completion",
                    suggested_time_slot=current_time_slot.value,
                    estimated_duration_minutes=60,
                    fits_available_time=available_minutes >= 60,
                    schedule_fit_score=score["schedule_fit"],
                    energy_match_score=score["energy_match"],
                    priority_score=score["priority"],
                    overall_score=score["overall"],
                    life_path_aligned=goal_uid in self.context.get_life_path_goal_uids(),
                )
            )

        return recommendations

    def _calculate_schedule_score(
        self,
        entity_type: str,
        priority: float,
        energy_required: str,
        current_energy: str,
        time_slot: TimeOfDay,
        respect_energy: bool,
    ) -> dict[str, float]:
        """
        Calculate schedule-aware scoring for a recommendation.

        ``time_slot`` is any slot ``TimeOfDay`` has except ``ANYTIME`` (which
        ``_get_current_time_slot`` resolves to the clock). Every slot has a
        verdict: the focus slots lift tasks, the learning slots lift
        knowledge, late night lowers everything but a habit, and the rest
        score the default.

        Returns dict with:
        - schedule_fit: How well it fits the current schedule (0.0-1.0)
        - energy_match: How well it matches current energy (0.0-1.0)
        - priority: Priority score (0.0-1.0)
        - overall: Weighted combination (0.0-1.0)
        """
        is_learning = entity_type in ("knowledge", EntityType.PATH_STEP.value, EntityType.KU.value)
        schedule_fit = 0.7  # Default
        if entity_type == EntityType.HABIT.value:
            schedule_fit = 0.85  # Habits are flexible, whatever the hour
        elif time_slot is TimeOfDay.LATE_NIGHT:
            schedule_fit = 0.5  # 0:00-5:00 is a signal against focused work
        elif entity_type == EntityType.TASK.value and time_slot in _FOCUS_SLOTS:
            schedule_fit = 0.9
        elif is_learning and time_slot in _LEARNING_SLOTS:
            schedule_fit = 0.95  # Learning best before noon
        elif entity_type == EntityType.GOAL.value:
            schedule_fit = 0.75  # Goals need focused time

        # Energy match
        energy_levels = {"high": 3, "medium": 2, "low": 1}
        current = energy_levels.get(current_energy, 2)
        required = energy_levels.get(energy_required, 2)

        if respect_energy:
            if current >= required:
                energy_match = 1.0
            elif current == required - 1:
                energy_match = 0.7
            else:
                energy_match = 0.4
        else:
            energy_match = 0.8  # Ignore energy, give neutral score

        # Calculate overall score (weighted)
        # Priority: 40%, Schedule fit: 35%, Energy match: 25%
        overall = (priority * 0.4) + (schedule_fit * 0.35) + (energy_match * 0.25)

        return {
            "schedule_fit": schedule_fit,
            "energy_match": energy_match,
            "priority": priority,
            "overall": overall,
        }


__all__ = ["ScheduleIntelligenceMixin"]
