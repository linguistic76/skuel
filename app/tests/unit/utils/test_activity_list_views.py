"""The six Activity list declarations: what each group holds, how each facet narrows,
which way each order runs.

The status tables are derived from ``EntityType.valid_statuses()``: a status added to
a domain fails here until it is placed in a group, or deliberately left in none.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
import time_machine

from core.models.choice.choice import Choice
from core.models.enums import Domain, EntityStatus, EntityType, Priority
from core.models.enums.habit_enums import HabitCategory
from core.models.enums.principle_enums import PrincipleCategory, PrincipleStrength
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.utils.activity_list_views import (
    CHOICE_LIST_VIEW,
    EVENT_LIST_VIEW,
    GOAL_LIST_VIEW,
    HABIT_LIST_VIEW,
    PRINCIPLE_LIST_VIEW,
    TASK_LIST_VIEW,
)
from core.utils.activity_stats import compute_goal_stats
from core.utils.list_view import ALL, ListView
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

USER = "user_test"
S = EntityStatus


@pytest.fixture(autouse=True)
def _at_noon() -> object:
    with time_machine.travel(datetime(2026, 12, 14, 12, tzinfo=UTC), tick=False):
        yield


def _today() -> date:
    return today_in(current_zone())


def _statuses(entity_type: EntityType) -> list[EntityStatus]:
    return sorted(entity_type.valid_statuses(), key=lambda status: status.value)


def _held_by(view: ListView, items: list, group: str) -> set[EntityStatus]:
    return {item.status for item in view.members(items, group)}


# =============================================================================
# Which statuses each status group holds
# =============================================================================

_STATUS_GROUPS = [
    # (view, entity type, model, {group: the statuses it holds})
    (
        TASK_LIST_VIEW,
        EntityType.TASK,
        Task,
        {
            "active": {S.ACTIVE, S.DRAFT, S.BLOCKED, S.PAUSED, S.POSTPONED, S.SCHEDULED},
            "completed": {S.COMPLETED},
            "closed": {S.CANCELLED, S.FAILED},
        },
    ),
    (
        GOAL_LIST_VIEW,
        EntityType.GOAL,
        Goal,
        {
            "active": {S.ACTIVE, S.DRAFT, S.PAUSED},
            "completed": {S.COMPLETED},
            "closed": {S.CANCELLED, S.FAILED, S.ARCHIVED},
        },
    ),
    (
        HABIT_LIST_VIEW,
        EntityType.HABIT,
        Habit,
        {
            "active": {S.ACTIVE, S.PAUSED},
            "completed": {S.COMPLETED},
            "closed": {S.CANCELLED, S.ARCHIVED},
            "paused": {S.PAUSED},
        },
    ),
    (
        EVENT_LIST_VIEW,
        EntityType.EVENT,
        Event,
        {
            "active": {S.ACTIVE, S.SCHEDULED},
            "completed": {S.COMPLETED},
            "closed": {S.CANCELLED},
            "scheduled": {S.SCHEDULED},
        },
    ),
    (
        PRINCIPLE_LIST_VIEW,
        EntityType.PRINCIPLE,
        Principle,
        {"active": {S.ACTIVE, S.PAUSED}, "closed": {S.ARCHIVED}},
    ),
]


@pytest.mark.parametrize(
    ("view", "entity_type", "model", "expected"),
    _STATUS_GROUPS,
    ids=[row[1].value for row in _STATUS_GROUPS],
)
def test_a_status_group_holds_exactly_its_statuses(
    view: ListView, entity_type: EntityType, model: type, expected: dict[str, set[EntityStatus]]
) -> None:
    one_of_each = [
        model(uid=f"x_{status.value}", title=status.value, user_uid=USER, status=status)
        for status in _statuses(entity_type)
    ]

    for group, statuses in expected.items():
        assert _held_by(view, one_of_each, group) == statuses, group


_DIVIDED = [
    (TASK_LIST_VIEW, EntityType.TASK, Task),
    (GOAL_LIST_VIEW, EntityType.GOAL, Goal),
    (HABIT_LIST_VIEW, EntityType.HABIT, Habit),
    (EVENT_LIST_VIEW, EntityType.EVENT, Event),
    (PRINCIPLE_LIST_VIEW, EntityType.PRINCIPLE, Principle),
]


@pytest.mark.parametrize(
    ("view", "entity_type", "model"), _DIVIDED, ids=[row[1].value for row in _DIVIDED]
)
def test_every_status_is_in_exactly_one_stage(
    view: ListView, entity_type: EntityType, model: type
) -> None:
    """Active, completed or closed — never none, never two: nothing is listed under
    All alone. ``stage_of`` raises on an item outside the division."""
    one_of_each = [
        model(uid=f"x_{status.value}", title=status.value, user_uid=USER, status=status)
        for status in _statuses(entity_type)
    ]

    stages = [view.stage_of(item) for item in one_of_each]

    assert set(stages) <= set(view.stages)
    assert sum(view.count(one_of_each, stage) for stage in view.stages) == len(one_of_each)
    for item, stage in zip(one_of_each, stages, strict=True):
        assert (stage == "active") is (not item.status.is_terminal()), item.status
        assert (stage == "closed") is (item.status.is_terminal() and item.status != S.COMPLETED), (
            item.status
        )


def test_every_choice_is_pending_decided_or_closed() -> None:
    decided_at = datetime(2026, 9, 1, 12, tzinfo=UTC)
    choices = [
        Choice(
            uid=f"choice_{status.value}_{bool(when)}",
            title="c",
            user_uid=USER,
            status=status,
            decided_at=when,
        )
        for status in _statuses(EntityType.CHOICE)
        for when in (None, decided_at)
    ]

    stages = {choice.uid: CHOICE_LIST_VIEW.stage_of(choice) for choice in choices}

    assert set(stages.values()) == {"pending", "decided", "closed"}
    assert [uid for uid, stage in stages.items() if stage == "closed"] == ["choice_archived_False"]


def test_on_track_and_wobbly_divide_the_active_goals() -> None:
    started = _today() - timedelta(days=50)
    target = _today() + timedelta(days=50)
    goals = [
        Goal(
            uid=f"goal_{status.value}_{int(progress)}",
            title="g",
            user_uid=USER,
            status=status,
            start_date=started,
            target_date=target,
            progress_percentage=progress,
        )
        for status in _statuses(EntityType.GOAL)
        for progress in (10.0, 90.0)
    ]

    active = {g.uid for g in GOAL_LIST_VIEW.members(goals, "active")}
    on_track = {g.uid for g in GOAL_LIST_VIEW.members(goals, "on_track")}
    wobbly = {g.uid for g in GOAL_LIST_VIEW.members(goals, "wobbly")}

    assert on_track and wobbly
    assert on_track | wobbly == active
    assert not on_track & wobbly


# =============================================================================
# Groups that read the model's own predicate
# =============================================================================


def test_overdue_tasks_are_the_ones_the_model_calls_overdue() -> None:
    yesterday = _today() - timedelta(days=1)
    tasks = [
        Task(uid="task_late", title="late", user_uid=USER, status=S.ACTIVE, due_date=yesterday),
        Task(uid="task_done", title="done", user_uid=USER, status=S.COMPLETED, due_date=yesterday),
        Task(uid="task_today", title="today", user_uid=USER, status=S.ACTIVE, due_date=_today()),
        Task(uid="task_undated", title="undated", user_uid=USER, status=S.ACTIVE),
    ]

    overdue = TASK_LIST_VIEW.members(tasks, "overdue")

    assert [task.uid for task in overdue] == ["task_late"]
    assert overdue == [task for task in tasks if task.is_overdue()]


def test_a_task_that_will_not_be_done_is_not_overdue() -> None:
    """Past its due date, a task is overdue in every status but the terminal ones."""
    yesterday = _today() - timedelta(days=1)
    tasks = [
        Task(
            uid=f"task_{status.value}", title="t", user_uid=USER, status=status, due_date=yesterday
        )
        for status in _statuses(EntityType.TASK)
    ]

    assert _held_by(TASK_LIST_VIEW, tasks, "overdue") == {
        S.ACTIVE,
        S.DRAFT,
        S.BLOCKED,
        S.PAUSED,
        S.POSTPONED,
        S.SCHEDULED,
    }
    late_and_due = TASK_LIST_VIEW.narrow(tasks, group=ALL, facets={"due": "overdue"})
    assert {task.status for task in late_and_due} == _held_by(TASK_LIST_VIEW, tasks, "overdue")


def test_a_goal_is_on_track_or_wobbly_until_it_is_completed() -> None:
    started = _today() - timedelta(days=50)
    target = _today() + timedelta(days=50)

    def goal(uid: str, progress: float, status: EntityStatus = S.ACTIVE) -> Goal:
        return Goal(
            uid=uid,
            title=uid,
            user_uid=USER,
            status=status,
            start_date=started,
            target_date=target,
            progress_percentage=progress,
        )

    goals = [
        goal("goal_ahead", 80.0),
        goal("goal_behind", 10.0),
        goal("goal_done", 100.0, S.COMPLETED),
        goal("goal_done_behind", 10.0, S.COMPLETED),
    ]

    assert [g.uid for g in GOAL_LIST_VIEW.members(goals, "on_track")] == ["goal_ahead"]
    assert [g.uid for g in GOAL_LIST_VIEW.members(goals, "wobbly")] == ["goal_behind"]


def test_a_goal_set_aside_is_neither_on_track_nor_wobbly_nor_overdue() -> None:
    """Cancelled, archived, failed: the goal is no longer pursued, so no tab asks how
    it is going — whatever its progress, and however far past its target date."""
    started = _today() - timedelta(days=100)
    target = _today() - timedelta(days=10)
    goals = [
        Goal(
            uid=f"goal_{status.value}_{int(progress)}",
            title="g",
            user_uid=USER,
            status=status,
            start_date=started,
            target_date=target,
            progress_percentage=progress,
        )
        for status in _statuses(EntityType.GOAL)
        for progress in (10.0, 100.0)
    ]
    pursued = {S.ACTIVE, S.DRAFT, S.PAUSED}

    # every pursued goal here is past its target date: wobbly, whatever its progress
    assert _held_by(GOAL_LIST_VIEW, goals, "on_track") == set()
    assert _held_by(GOAL_LIST_VIEW, goals, "wobbly") == pursued
    assert {goal.status for goal in goals if goal.is_overdue()} == pursued
    assert {goal.status for goal in goals if goal.is_set_aside} == {
        S.CANCELLED,
        S.ARCHIVED,
        S.FAILED,
    }


def test_an_overdue_goal_is_wobbly_whatever_its_progress() -> None:
    """A goal past its target date with no start date has no expected progress to
    fall behind, so ``is_on_track`` holds; its card says overdue, and so does its tab."""
    overdue = Goal(
        uid="goal_overdue",
        title="g",
        user_uid=USER,
        status=S.ACTIVE,
        target_date=_today() - timedelta(days=3),
    )
    ahead = Goal(uid="goal_ahead", title="g", user_uid=USER, status=S.ACTIVE)
    assert overdue.is_on_track() and overdue.is_overdue()

    stats = compute_goal_stats([overdue, ahead])

    assert [g.uid for g in GOAL_LIST_VIEW.members([overdue, ahead], "wobbly")] == ["goal_overdue"]
    assert [g.uid for g in GOAL_LIST_VIEW.members([overdue, ahead], "on_track")] == ["goal_ahead"]
    assert (stats.on_track, stats.wobbly_count, stats.overdue_count, stats.behind_count) == (
        1,
        1,
        1,
        0,
    )


def test_keystone_habits_are_the_identity_habits() -> None:
    habits = [
        Habit(uid="habit_identity", title="a", user_uid=USER, is_identity_habit=True),
        Habit(uid="habit_plain", title="b", user_uid=USER),
    ]

    assert [h.uid for h in HABIT_LIST_VIEW.members(habits, "keystone")] == ["habit_identity"]


def test_upcoming_and_today_are_the_events_own_predicates() -> None:
    def event(uid: str, day: date, status: EntityStatus = S.SCHEDULED) -> Event:
        return Event(uid=uid, title=uid, user_uid=USER, status=status, event_date=day)

    events = [
        event("event_past", _today() - timedelta(days=1)),
        event("event_today", _today()),
        event("event_next", _today() + timedelta(days=3)),
        event("event_done_today", _today(), S.COMPLETED),
    ]

    upcoming = EVENT_LIST_VIEW.members(events, "upcoming")
    today = EVENT_LIST_VIEW.members(events, "today")

    assert [e.uid for e in upcoming] == ["event_today", "event_next"]
    assert upcoming == [e for e in events if e.is_upcoming()]
    assert [e.uid for e in today] == ["event_today", "event_done_today"]


def test_an_event_with_no_date_is_active_but_not_upcoming() -> None:
    """Upcoming is dated today or later; the user context reads the same."""
    undated = Event(uid="event_undated", title="e", user_uid=USER, status=S.SCHEDULED)

    assert undated.is_upcoming() is False
    assert EVENT_LIST_VIEW.members([undated], "upcoming") == []
    assert EVENT_LIST_VIEW.members([undated], "active") == [undated]


def test_an_event_that_will_not_happen_is_not_upcoming() -> None:
    """A future event is upcoming unless it is completed or cancelled."""
    next_week = _today() + timedelta(days=7)
    events = [
        Event(
            uid=f"event_{status.value}",
            title="e",
            user_uid=USER,
            status=status,
            event_date=next_week,
        )
        for status in _statuses(EntityType.EVENT)
    ]

    assert _held_by(EVENT_LIST_VIEW, events, "upcoming") == {S.ACTIVE, S.SCHEDULED}
    assert _held_by(EVENT_LIST_VIEW, events, "closed") == {S.CANCELLED}


def test_a_paused_principle_is_still_held_and_an_archived_one_is_closed() -> None:
    principles = [
        Principle(uid="p_held", title="a", user_uid=USER),
        Principle(uid="p_paused", title="b", user_uid=USER, status=S.PAUSED),
        Principle(uid="p_archived", title="c", user_uid=USER, status=S.ARCHIVED),
    ]

    active = PRINCIPLE_LIST_VIEW.members(principles, "active")
    closed = PRINCIPLE_LIST_VIEW.members(principles, "closed")

    assert [p.uid for p in active] == ["p_held", "p_paused"]
    assert [p.uid for p in closed] == ["p_archived"]


# =============================================================================
# Facets
# =============================================================================


class TestTaskFacets:
    def _tasks(self) -> list[Task]:
        today = _today()
        return [
            Task(
                uid="task_a",
                title="a",
                user_uid=USER,
                priority=Priority.HIGH,
                project="alpha",
                assignee="sam",
                due_date=today,
            ),
            Task(
                uid="task_b",
                title="b",
                user_uid=USER,
                priority=Priority.LOW,
                project="beta",
                due_date=today + timedelta(days=1),
            ),
            Task(
                uid="task_c",
                title="c",
                user_uid=USER,
                project="alpha",
                due_date=today - timedelta(days=2),
            ),
            Task(
                uid="task_d",
                title="d",
                user_uid=USER,
                status=S.COMPLETED,
                due_date=today - timedelta(days=2),
            ),
            Task(uid="task_e", title="e", user_uid=USER, due_date=today + timedelta(days=30)),
            Task(uid="task_f", title="f", user_uid=USER),
        ]

    def _uids(self, **facets: str) -> list[str]:
        return [t.uid for t in TASK_LIST_VIEW.narrow(self._tasks(), group=ALL, facets=facets)]

    def test_priority(self) -> None:
        assert self._uids(priority="high") == ["task_a"]
        assert self._uids(priority="low") == ["task_b"]

    def test_project_and_assignee(self) -> None:
        assert self._uids(project="alpha") == ["task_a", "task_c"]
        assert self._uids(assignee="sam") == ["task_a"]
        assert self._uids(project="alpha", assignee="sam") == ["task_a"]

    def test_due_windows(self) -> None:
        assert self._uids(due="today") == ["task_a"]
        assert self._uids(due="tomorrow") == ["task_b"]
        # On or before seven days from today: what is already late is due this week too.
        assert self._uids(due="week") == ["task_a", "task_b", "task_c", "task_d"]
        assert self._uids(due="overdue") == ["task_c"]

    def test_a_due_word_naming_no_window_narrows_nothing(self) -> None:
        assert len(self._uids(due="someday")) == 6


def test_a_goals_category_is_its_domain() -> None:
    goals = [
        Goal(uid="goal_health", title="a", user_uid=USER, domain=Domain.HEALTH),
        Goal(uid="goal_tech", title="b", user_uid=USER, domain=Domain.TECH),
        Goal(uid="goal_none", title="c", user_uid=USER),
    ]

    selected = GOAL_LIST_VIEW.narrow(goals, group=ALL, facets={"category": "health"})

    assert [g.uid for g in selected] == ["goal_health"]


def test_a_habits_category_is_its_habit_category() -> None:
    habits = [
        Habit(uid="habit_health", title="a", user_uid=USER, habit_category=HabitCategory.HEALTH),
        Habit(uid="habit_none", title="b", user_uid=USER),
    ]

    selected = HABIT_LIST_VIEW.narrow(habits, group=ALL, facets={"category": "health"})

    assert [h.uid for h in selected] == ["habit_health"]


def test_a_principle_narrows_by_category_and_by_exact_strength() -> None:
    principles = [
        Principle(
            uid="p_core",
            title="a",
            user_uid=USER,
            strength=PrincipleStrength.CORE,
            principle_category=PrincipleCategory.ETHICAL,
        ),
        Principle(uid="p_strong", title="b", user_uid=USER, strength=PrincipleStrength.STRONG),
        Principle(uid="p_none", title="c", user_uid=USER),
    ]

    def uids(**facets: str) -> list[str]:
        return [p.uid for p in PRINCIPLE_LIST_VIEW.narrow(principles, group=ALL, facets=facets)]

    assert uids(strength="core") == ["p_core"]
    assert uids(strength="strong") == ["p_strong"]
    assert uids(category="ethical") == ["p_core"]
    assert PRINCIPLE_LIST_VIEW.count_facet(principles, "strength", "core") == 1


# =============================================================================
# Orders
# =============================================================================

_OLD = datetime(2024, 1, 1, tzinfo=UTC)
_NEW = datetime(2024, 6, 1, tzinfo=UTC)


class TestTaskOrders:
    def test_due_date_puts_an_undated_task_last(self) -> None:
        tasks = [
            Task(uid="task_undated", title="a", user_uid=USER),
            Task(uid="task_late", title="b", user_uid=USER, due_date=date(2026, 12, 20)),
            Task(uid="task_early", title="c", user_uid=USER, due_date=date(2026, 12, 1)),
        ]

        ordered = TASK_LIST_VIEW.sort(tasks, "due_date")

        assert [t.uid for t in ordered] == ["task_early", "task_late", "task_undated"]

    def test_updated_and_created_run_newest_first(self) -> None:
        tasks = [
            Task(uid="task_old", title="a", user_uid=USER, created_at=_OLD, updated_at=_NEW),
            Task(uid="task_new", title="b", user_uid=USER, created_at=_NEW, updated_at=_OLD),
        ]

        assert [t.uid for t in TASK_LIST_VIEW.sort(tasks, "created")] == ["task_new", "task_old"]
        assert [t.uid for t in TASK_LIST_VIEW.sort(tasks, "updated")] == ["task_old", "task_new"]

    def test_project_puts_a_task_with_no_project_last(self) -> None:
        tasks = [
            Task(uid="task_none", title="a", user_uid=USER),
            Task(uid="task_beta", title="b", user_uid=USER, project="beta"),
            Task(uid="task_alpha", title="c", user_uid=USER, project="alpha"),
        ]

        ordered = TASK_LIST_VIEW.sort(tasks, "project")

        assert [t.uid for t in ordered] == ["task_alpha", "task_beta", "task_none"]

    def test_title_ignores_case(self) -> None:
        tasks = [
            Task(uid="task_b", title="beta", user_uid=USER),
            Task(uid="task_a", title="Alpha", user_uid=USER),
        ]

        assert [t.uid for t in TASK_LIST_VIEW.sort(tasks, "title")] == ["task_a", "task_b"]


class TestGoalOrders:
    def test_target_date_puts_an_undated_goal_last(self) -> None:
        goals = [
            Goal(uid="goal_undated", title="a", user_uid=USER),
            Goal(uid="goal_dated", title="b", user_uid=USER, target_date=date(2026, 12, 31)),
        ]

        ordered = GOAL_LIST_VIEW.sort(goals, "target_date")

        assert [g.uid for g in ordered] == ["goal_dated", "goal_undated"]

    def test_progress_runs_furthest_along_first_on_the_shared_scale(self) -> None:
        goals = [
            Goal(uid="goal_half", title="a", user_uid=USER, progress_percentage=50.0),
            Goal(uid="goal_most", title="b", user_uid=USER, progress_percentage=90.0),
            Goal(uid="goal_none", title="c", user_uid=USER, progress_percentage=0.0),
        ]

        ordered = GOAL_LIST_VIEW.sort(goals, "progress")

        assert [g.uid for g in ordered] == ["goal_most", "goal_half", "goal_none"]


class TestHabitOrders:
    def test_streak_runs_longest_first(self) -> None:
        habits = [
            Habit(uid="habit_short", title="a", user_uid=USER, current_streak=1),
            Habit(uid="habit_long", title="b", user_uid=USER, current_streak=10),
        ]

        assert [h.uid for h in HABIT_LIST_VIEW.sort(habits)] == ["habit_long", "habit_short"]

    def test_name_and_created(self) -> None:
        habits = [
            Habit(uid="habit_z", title="Zebra", user_uid=USER, created_at=_NEW),
            Habit(uid="habit_a", title="alpha", user_uid=USER, created_at=_OLD),
        ]

        assert [h.uid for h in HABIT_LIST_VIEW.sort(habits, "name")] == ["habit_a", "habit_z"]
        assert [h.uid for h in HABIT_LIST_VIEW.sort(habits, "created")] == ["habit_z", "habit_a"]


class TestEventOrders:
    def test_date_orders_by_day_and_start_time_by_the_hour_within_it(self) -> None:
        day = date(2026, 12, 20)
        events = [
            Event(
                uid="event_evening", title="a", user_uid=USER, event_date=day, start_time=time(18)
            ),
            Event(
                uid="event_morning", title="b", user_uid=USER, event_date=day, start_time=time(8)
            ),
            Event(uid="event_before", title="c", user_uid=USER, event_date=date(2026, 12, 19)),
        ]

        by_date = EVENT_LIST_VIEW.sort(events, "date")
        by_start = EVENT_LIST_VIEW.sort(events, "start_time")

        assert [e.uid for e in by_date] == ["event_before", "event_evening", "event_morning"]
        assert [e.uid for e in by_start] == ["event_before", "event_morning", "event_evening"]


class TestChoiceOrders:
    def test_deadline_puts_a_choice_with_none_last(self) -> None:
        choices = [
            Choice(uid="choice_open", title="a", user_uid=USER),
            Choice(uid="choice_due", title="b", user_uid=USER, decision_deadline=_NEW),
        ]

        ordered = CHOICE_LIST_VIEW.sort(choices, "deadline")

        assert [c.uid for c in ordered] == ["choice_due", "choice_open"]


class TestPrincipleOrders:
    def test_strength_runs_core_first_and_no_strength_last(self) -> None:
        principles = [
            Principle(uid="p_none", title="a", user_uid=USER),
            Principle(
                uid="p_exploring", title="b", user_uid=USER, strength=PrincipleStrength.EXPLORING
            ),
            Principle(uid="p_core", title="c", user_uid=USER, strength=PrincipleStrength.CORE),
            Principle(uid="p_strong", title="d", user_uid=USER, strength=PrincipleStrength.STRONG),
        ]

        ordered = PRINCIPLE_LIST_VIEW.sort(principles, "strength")

        assert [p.uid for p in ordered] == ["p_core", "p_strong", "p_exploring", "p_none"]
