"""The six Activity lists, each declared once.

One ``ListView`` per Activity Domain: the groups its list divides into, the facets
that narrow it, the orders it sorts in. The list page's tabs
(``adapters/inbound/activity_ui_factory.py``), the stat tiles that link to those tabs
(``core/utils/activity_stats.py``), the filter bar's defaults
(``ui/activities/filter_bar.py``) and each facade's ``get_filtered_context`` read
these declarations and nothing else, so "active" is one set of tasks at every door.

A status group holds the statuses its tab shows, compared as ``EntityStatus``
members (``Entity.status`` is always canonical). The groups are deliberately narrow:
a paused or scheduled task is in no tab but All. Widening one — folding SCHEDULED
into "active", say — changes what "active" means for that domain everywhere it is
counted (``Habit.should_do_today`` gates strictly on ACTIVE): a product decision,
made here and nowhere else.

A page offers the words its filter bar lists; the declaration may hold more (a
group or an order no page offers yet is still answered through the facade).

See: /docs/patterns/UI_COMPONENT_PATTERNS.md
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from core.models.enums.activity_enums import priority_sort_order
from core.models.enums.entity_enums import EntityStatus
from core.models.task.task import get_task_urgency
from core.utils.list_view import ListView
from core.utils.sort_functions import (
    get_event_sort_datetime,
    get_project_and_title,
    get_recurrence_pattern,
)
from core.utils.timestamp_helpers import LATEST_INSTANT, instant_key, today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from datetime import datetime

    from core.models.choice.choice import Choice
    from core.models.entity import Entity
    from core.models.event.event import Event
    from core.models.goal.goal import Goal
    from core.models.habit.habit import Habit
    from core.models.principle.principle import Principle
    from core.models.task.task import Task

_NO_DATE = "9999-12-31"
"""Sorts an item with no date after every dated one."""


# =============================================================================
# Shared across the six
# =============================================================================


def _is_completed(entity: Entity) -> bool:
    return entity.status == EntityStatus.COMPLETED


def _is_status_active(entity: Entity) -> bool:
    return entity.status == EntityStatus.ACTIVE


def _is_paused(entity: Entity) -> bool:
    return entity.status == EntityStatus.PAUSED


def _is_archived(entity: Entity) -> bool:
    return entity.status == EntityStatus.ARCHIVED


def _by_title(entity: Entity) -> str:
    return (entity.title or "").lower()


def _by_created(entity: Entity) -> datetime:
    return instant_key(entity.created_at)


# =============================================================================
# Tasks
# =============================================================================

_TASK_ACTIVE_STATUSES = frozenset(
    {
        EntityStatus.ACTIVE,
        EntityStatus.DRAFT,
        EntityStatus.BLOCKED,
    }
)


def _task_is_active(task: Task) -> bool:
    return task.status in _TASK_ACTIVE_STATUSES


def _task_is_overdue(task: Task) -> bool:
    return task.is_overdue()


def _task_has_priority(task: Task, priority: str) -> bool:
    return bool(task.priority) and str(task.priority) == priority


def _task_in_project(task: Task, project: str) -> bool:
    return task.project == project


def _task_assigned_to(task: Task, assignee: str) -> bool:
    return task.assignee == assignee


def _task_due(task: Task, window: str) -> bool:
    """Whether a task is due in a named window: ``today``, ``tomorrow``, ``week``
    (on or before seven days from today) or ``overdue``. A word naming no window
    narrows nothing."""
    today = today_in(current_zone())
    match window:
        case "today":
            return task.due_date == today
        case "tomorrow":
            return task.due_date == today + timedelta(days=1)
        case "week":
            return task.due_date is not None and task.due_date <= today + timedelta(days=7)
        case "overdue":
            return task.is_overdue()
        case _:
            return True


def _task_by_due_date(task: Task) -> str:
    return str(task.due_date or _NO_DATE)


def _task_by_updated(task: Task) -> datetime:
    return instant_key(task.updated_at)


TASK_LIST_VIEW: ListView[Task] = ListView(
    groups={
        "active": _task_is_active,
        "completed": _is_completed,
        "overdue": _task_is_overdue,
    },
    facets={
        "priority": _task_has_priority,
        "project": _task_in_project,
        "assignee": _task_assigned_to,
        "due": _task_due,
    },
    sorts={
        # Within a priority the earlier due date first, an undated task last.
        "priority": (get_task_urgency, False),
        "due_date": (_task_by_due_date, False),
        "title": (_by_title, False),
        "updated": (_task_by_updated, True),
        "created": (_by_created, True),
        "project": (get_project_and_title, False),
    },
    default_group="active",
    default_sort="priority",
)


# =============================================================================
# Goals
# =============================================================================


def _goal_is_on_track(goal: Goal) -> bool:
    """On track or wobbly is asked only of a goal still pursued: one completed, or
    set aside (cancelled, archived, failed), is neither."""
    return goal.is_on_track() and not goal.status.is_terminal()


def _goal_is_wobbly(goal: Goal) -> bool:
    return not goal.is_on_track() and not goal.status.is_terminal()


def _goal_in_category(goal: Goal, category: str) -> bool:
    """A goal's category is its ``domain`` (DomainConfig ``category_field``)."""
    return goal.domain is not None and goal.domain.value == category


def _goal_by_target_date(goal: Goal) -> str:
    return str(goal.target_date or _NO_DATE)


def _goal_by_priority(goal: Goal) -> int:
    return priority_sort_order(goal.priority)


def _goal_by_progress(goal: Goal) -> float:
    """Furthest along first — the 0.0-1.0 scale, not the raw measurement: sorting on
    ``current_value`` would rank 100 miles above 8 books."""
    return -goal.calculate_progress()


GOAL_LIST_VIEW: ListView[Goal] = ListView(
    groups={
        # ACTIVE only: GoalsCoreService.create_goal sets a new goal ACTIVE, so new
        # goals land here.
        "active": _is_status_active,
        "completed": _is_completed,
        "on_track": _goal_is_on_track,
        "wobbly": _goal_is_wobbly,
    },
    facets={"category": _goal_in_category},
    sorts={
        "target_date": (_goal_by_target_date, False),
        "priority": (_goal_by_priority, False),
        "progress": (_goal_by_progress, False),
        "title": (_by_title, False),
        "created": (_by_created, True),
    },
    default_group="active",
    default_sort="target_date",
)


# =============================================================================
# Habits
# =============================================================================


def _habit_is_keystone(habit: Habit) -> bool:
    """A keystone habit is an identity habit."""
    return habit.is_identity_habit


def _habit_in_category(habit: Habit, category: str) -> bool:
    return habit.habit_category is not None and habit.habit_category.value == category


def _habit_by_streak(habit: Habit) -> int:
    return -(habit.current_streak or 0)


HABIT_LIST_VIEW: ListView[Habit] = ListView(
    groups={
        "active": _is_status_active,
        "paused": _is_paused,
        "completed": _is_completed,
        "keystone": _habit_is_keystone,
    },
    facets={"category": _habit_in_category},
    sorts={
        "streak": (_habit_by_streak, False),
        "name": (_by_title, False),
        "created": (_by_created, True),
        "frequency": (get_recurrence_pattern, False),
    },
    default_group="active",
    default_sort="streak",
)


# =============================================================================
# Events
# =============================================================================

_EVENT_CLOSED_STATUSES = frozenset(
    {
        EntityStatus.COMPLETED,
        EntityStatus.CANCELLED,
        EntityStatus.ARCHIVED,
    }
)


def _event_is_upcoming(event: Event) -> bool:
    return event.is_upcoming()


def _event_is_today(event: Event) -> bool:
    return event.is_today()


def _event_is_scheduled(event: Event) -> bool:
    return event.status == EntityStatus.SCHEDULED


def _event_is_cancelled(event: Event) -> bool:
    return event.status == EntityStatus.CANCELLED


def _event_is_open(event: Event) -> bool:
    return event.status not in _EVENT_CLOSED_STATUSES


def _event_by_date(event: Event) -> str:
    return str(event.event_date or _NO_DATE)


EVENT_LIST_VIEW: ListView[Event] = ListView(
    groups={
        "upcoming": _event_is_upcoming,
        "today": _event_is_today,
        "completed": _is_completed,
        "scheduled": _event_is_scheduled,
        "cancelled": _event_is_cancelled,
        # Whatever its date: an event neither completed, cancelled nor archived.
        "active": _event_is_open,
    },
    sorts={
        "date": (_event_by_date, False),
        "title": (_by_title, False),
        "created": (_by_created, True),
        # The day, then the hour: ``date`` leaves one day's events in the order given.
        "start_time": (get_event_sort_datetime, False),
    },
    default_group="upcoming",
    default_sort="date",
)


# =============================================================================
# Choices
# =============================================================================


def _choice_is_pending(choice: Choice) -> bool:
    return choice.is_pending()


def _choice_is_decided(choice: Choice) -> bool:
    return choice.is_decided()


def _choice_by_deadline(choice: Choice) -> datetime:
    return instant_key(choice.decision_deadline, LATEST_INSTANT)


def _choice_by_priority(choice: Choice) -> int:
    return priority_sort_order(choice.priority)


CHOICE_LIST_VIEW: ListView[Choice] = ListView(
    # Pending and decided are the model's own predicates, not statuses: an archived,
    # never-decided choice is in neither.
    groups={
        "pending": _choice_is_pending,
        "decided": _choice_is_decided,
    },
    sorts={
        "deadline": (_choice_by_deadline, False),
        "priority": (_choice_by_priority, False),
        "title": (_by_title, False),
        "created": (_by_created, True),
    },
    default_group="pending",
    default_sort="deadline",
)


# =============================================================================
# Principles
# =============================================================================

_NO_STRENGTH_ORDER = 5
"""Sorts a principle that states no strength after EXPLORING."""


def _principle_is_active(principle: Principle) -> bool:
    return not principle.is_dormant


def _principle_in_category(principle: Principle, category: str) -> bool:
    return (
        principle.principle_category is not None and principle.principle_category.value == category
    )


def _principle_has_strength(principle: Principle, strength: str) -> bool:
    return principle.strength is not None and principle.strength.value == strength


def _principle_by_strength(principle: Principle) -> int:
    """CORE first, EXPLORING last, then a principle with no strength."""
    return principle.strength.sort_order() if principle.strength else _NO_STRENGTH_ORDER


PRINCIPLE_LIST_VIEW: ListView[Principle] = ListView(
    groups={
        "active": _principle_is_active,
        "archived": _is_archived,
    },
    facets={
        "category": _principle_in_category,
        "strength": _principle_has_strength,
    },
    sorts={
        "strength": (_principle_by_strength, False),
        "name": (_by_title, False),
        "created": (_by_created, True),
    },
    default_group="active",
    default_sort="strength",
)


__all__ = [
    "CHOICE_LIST_VIEW",
    "EVENT_LIST_VIEW",
    "GOAL_LIST_VIEW",
    "HABIT_LIST_VIEW",
    "PRINCIPLE_LIST_VIEW",
    "TASK_LIST_VIEW",
]
