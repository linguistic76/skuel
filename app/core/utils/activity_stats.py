"""Activity domain stats computation.

Pure functions for aggregating statistics from lists of activity domain models
(Tasks, Goals, Habits, Events, Choices, Principles). No I/O, no service calls.

A stat that counts a group of the list — active, overdue, pending — is that group's
count in the domain's ``ListView`` (``core/utils/activity_list_views.py``), the same
declaration the list page's tabs read, so a tile and the tab it links to agree.

Two views exist over each computation:

* **Typed dataclass** (`compute_*_stats`) — used by UI view components that want
  attribute access and rich extras (e.g. ``GoalStats.wobbly_count``).
* **Dict projection** — each domain facade exposes a one-line ``_compute_*_stats``
  adapter that calls the dataclass function and returns a ``dict[str, int | float]``.
  The dict shape is the cross-domain contract consumed by
  ``DailyPlanningMixin._query_domain_stats`` via ``ListContext["stats"]``.

Both views share the same field semantics — there is exactly one definition of
each metric.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.models.enums.principle_enums import PrincipleStrength
from core.utils.activity_list_views import (
    CHOICE_LIST_VIEW,
    EVENT_LIST_VIEW,
    GOAL_LIST_VIEW,
    HABIT_LIST_VIEW,
    PRINCIPLE_LIST_VIEW,
    TASK_LIST_VIEW,
)

if TYPE_CHECKING:
    from core.models.choice.choice import Choice
    from core.models.event.event import Event
    from core.models.goal.goal import Goal
    from core.models.habit.habit import Habit
    from core.models.principle.principle import Principle
    from core.models.task.task import Task


# ============================================================================
# Tasks
# ============================================================================


@dataclass(frozen=True)
class TaskStats:
    """Aggregated stats for a list of Task entities."""

    total: int
    active: int
    completed: int
    overdue: int


def compute_task_stats(tasks: list[Task]) -> TaskStats:
    """Compute aggregate stats from a list of Task domain models.

    ``active``, ``completed`` and ``overdue`` are the task list's groups of those
    names: each counts what its tab lists.
    """
    return TaskStats(
        total=len(tasks),
        active=TASK_LIST_VIEW.count(tasks, "active"),
        completed=TASK_LIST_VIEW.count(tasks, "completed"),
        overdue=TASK_LIST_VIEW.count(tasks, "overdue"),
    )


# ============================================================================
# Goals
# ============================================================================


@dataclass(frozen=True)
class GoalStats:
    """Aggregated stats for a list of Goal entities.

    Combines the cross-domain dict contract (total/active/completed) with
    UI-only extras for the GoalStatsBar (on_track/wobbly/overdue/behind).
    """

    total: int
    active: int
    completed: int
    on_track: int
    wobbly_count: int
    overdue_count: int
    behind_count: int

    @property
    def wobbly_detail(self) -> str | None:
        """Human-readable breakdown of wobbly goals, or None if none."""
        if not self.wobbly_count:
            return None
        parts = []
        if self.behind_count:
            parts.append(f"{self.behind_count} behind")
        if self.overdue_count:
            parts.append(f"{self.overdue_count} overdue")
        return ", ".join(parts) if parts else None


def compute_goal_stats(goals: list[Goal]) -> GoalStats:
    """Compute aggregate stats from a list of Goal domain models.

    ``active``, ``completed``, ``on_track`` and ``wobbly_count`` are the goal list's
    groups of those names. The wobbly goals divide in two: the overdue ones and the
    rest, which are behind.
    """
    wobbly = GOAL_LIST_VIEW.members(goals, "wobbly")
    overdue_count = sum(1 for g in wobbly if g.is_overdue())
    return GoalStats(
        total=len(goals),
        active=GOAL_LIST_VIEW.count(goals, "active"),
        completed=GOAL_LIST_VIEW.count(goals, "completed"),
        on_track=GOAL_LIST_VIEW.count(goals, "on_track"),
        wobbly_count=len(wobbly),
        overdue_count=overdue_count,
        behind_count=len(wobbly) - overdue_count,
    )


# ============================================================================
# Habits
# ============================================================================


@dataclass(frozen=True)
class HabitStats:
    """Aggregated stats for a list of Habit entities.

    Combines the cross-domain dict contract (total/active/streaks) with
    UI-only extras for the HabitStatsBar (avg_streak/keystone_count).
    """

    total: int
    active: int
    streaks: int
    avg_streak: float
    keystone_count: int


def compute_habit_stats(habits: list[Habit]) -> HabitStats:
    """Compute aggregate stats from a list of Habit domain models.

    ``active`` and ``keystone_count`` are the habit list's groups (``active``,
    ``keystone``). ``streaks`` counts the habits with a streak running;
    ``avg_streak`` is the mean streak across those.
    """
    streak_values = [h.current_streak for h in habits if (h.current_streak or 0) > 0]
    streaks = len(streak_values)
    return HabitStats(
        total=len(habits),
        active=HABIT_LIST_VIEW.count(habits, "active"),
        streaks=streaks,
        avg_streak=sum(streak_values) / streaks if streaks else 0.0,
        keystone_count=HABIT_LIST_VIEW.count(habits, "keystone"),
    )


# ============================================================================
# Events
# ============================================================================


@dataclass(frozen=True)
class EventStats:
    """Aggregated stats for a list of Event entities.

    Each count but ``total`` is the event list's group of that name. ``active`` is
    the cross-domain contract's open count — an event neither completed, cancelled
    nor archived, whatever its date; the page's tiles show ``upcoming``, ``today``
    and ``completed``.
    """

    total: int
    active: int
    scheduled: int
    today: int
    upcoming: int
    completed: int


def compute_event_stats(events: list[Event]) -> EventStats:
    """Compute aggregate stats from a list of Event domain models."""
    return EventStats(
        total=len(events),
        active=EVENT_LIST_VIEW.count(events, "active"),
        scheduled=EVENT_LIST_VIEW.count(events, "scheduled"),
        today=EVENT_LIST_VIEW.count(events, "today"),
        upcoming=EVENT_LIST_VIEW.count(events, "upcoming"),
        completed=EVENT_LIST_VIEW.count(events, "completed"),
    )


# ============================================================================
# Choices
# ============================================================================


@dataclass(frozen=True)
class ChoiceStats:
    """Aggregated stats for a list of Choice entities.

    ``pending`` and ``decided`` count by the model's own predicates
    (``Choice.is_pending`` / ``Choice.is_decided``), not by status value: neither
    is a Choice status. An archived, never-decided choice is in ``total`` only.
    ``active`` is the pending count — a choice awaiting its decision is the one
    state that asks something of the user.
    """

    total: int
    active: int
    pending: int
    decided: int


def compute_choice_stats(choices: list[Choice]) -> ChoiceStats:
    """Compute aggregate stats from a list of Choice domain models."""
    pending = CHOICE_LIST_VIEW.count(choices, "pending")
    return ChoiceStats(
        total=len(choices),
        active=pending,
        pending=pending,
        decided=CHOICE_LIST_VIEW.count(choices, "decided"),
    )


# ============================================================================
# Principles
# ============================================================================


@dataclass(frozen=True)
class PrincipleStats:
    """Aggregated stats for a list of Principle entities.

    ``core`` counts the principles held at CORE strength — what the list shows
    under Strength: Core. ``active`` is the principle list's group of that name.
    """

    total: int
    core: int
    active: int


def compute_principle_stats(principles: list[Principle]) -> PrincipleStats:
    """Compute aggregate stats from a list of Principle domain models."""
    return PrincipleStats(
        total=len(principles),
        core=PRINCIPLE_LIST_VIEW.count_facet(principles, "strength", PrincipleStrength.CORE.value),
        active=PRINCIPLE_LIST_VIEW.count(principles, "active"),
    )


__all__ = [
    "ChoiceStats",
    "EventStats",
    "GoalStats",
    "HabitStats",
    "PrincipleStats",
    "TaskStats",
    "compute_choice_stats",
    "compute_event_stats",
    "compute_goal_stats",
    "compute_habit_stats",
    "compute_principle_stats",
    "compute_task_stats",
]
