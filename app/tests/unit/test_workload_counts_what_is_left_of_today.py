"""The workload score counts what is left of today.

``UserContext.items_left_today`` is the one count: the tasks due today that are still
open and the overdue ones, today's events not marked completed, and the daily habits
pending today (``pending_daily_habits``). ``calculate_current_workload`` divides it by
the day's capacity (``available_minutes_daily // 15``, never less than one item) and
caps the result at 1.0; ``get_capacity_warnings`` names the same count in its text.

``pending_daily_habits`` is sorted by the populator from the rows both builds read: a
daily habit is pending when it recurs today in the current zone and holds no completion
today. Each populator test runs through both builds, on a clock travelled in
``America/Vancouver``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.models.enums import RecurrencePattern
from core.models.enums.entity_enums import EntityStatus
from core.services.user import UserContext
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_builder import UserContextBuilder
from core.services.user.user_context_populator import UserContextPopulator
from core.utils.zone_context import zone_scope

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from core.ports.query_types import HabitAdherenceRow

BOTH_CLASSES = pytest.mark.parametrize(
    "context_class", [UserContext, RichUserContext], ids=["standard", "rich"]
)

ZONE = ZoneInfo("America/Vancouver")
W = date(2027, 1, 6)  # a Wednesday
S = date(2027, 1, 9)  # the Saturday after
YESTERDAY = W - timedelta(days=1)
TOMORROW = W + timedelta(days=1)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


def stored(when: datetime) -> str:
    """An instant as a node holds it: UTC, ISO 8601."""
    return when.astimezone(UTC).isoformat()


@pytest.fixture
def wednesday_noon() -> Iterator[None]:
    with zone_scope(ZONE), time_machine.travel(at(W, 12).timestamp(), tick=False):
        yield


def _context(
    context_class: type[UserContext] = UserContext,
    **fields: Any,  # boundary: UserContext keyword fields
) -> UserContext:
    return context_class(user_uid="user_test", **fields)


def _finalized(
    context_class: type[UserContext],
    **fields: Any,  # boundary: UserContext keyword fields
) -> UserContext:
    """A context holding ``fields``, after the builder's last step wrote the score."""
    context = _context(context_class, **fields)
    UserContextBuilder(query_executor=MagicMock())._finalize_context(context)
    return context


# ----------------------------------------------------------------------------------------
# The count
# ----------------------------------------------------------------------------------------
COUNTS: list[tuple[str, dict[str, Any], int]] = [  # boundary: UserContext keyword fields
    ("nothing", {}, 0),
    ("a task due today, open", {"active_task_uids": ["t.a"], "today_task_uids": ["t.a"]}, 1),
    (
        "a task due today, completed: today_task_uids lists it, active_task_uids does not",
        {"today_task_uids": ["t.a"], "completed_task_uids": {"t.a"}},
        0,
    ),
    ("an overdue task", {"active_task_uids": ["t.a"], "overdue_task_uids": ["t.a"]}, 1),
    ("open tasks due later", {"active_task_uids": ["t.a", "t.b", "t.c"]}, 0),
    (
        "one task on both lists counts once",
        {"active_task_uids": ["t.a"], "today_task_uids": ["t.a"], "overdue_task_uids": ["t.a"]},
        1,
    ),
    (
        "one due today, two overdue, three due later",
        {
            "active_task_uids": ["t.a", "t.b", "t.c", "t.d", "t.e", "t.f"],
            "today_task_uids": ["t.a"],
            "overdue_task_uids": ["t.b", "t.c"],
        },
        3,
    ),
    ("an event today", {"today_event_uids": ["e.a"]}, 1),
    (
        "an event today, completed",
        {"today_event_uids": ["e.a"], "completed_event_uids": {"e.a"}},
        0,
    ),
    (
        "an event today, and another day's completed",
        {"today_event_uids": ["e.a"], "completed_event_uids": {"e.b"}},
        1,
    ),
    (
        "two daily habits, one pending",
        {"daily_habits": ["h.a", "h.b"], "pending_daily_habits": ["h.a"]},
        1,
    ),
    ("daily habits, none pending", {"daily_habits": ["h.a", "h.b"]}, 0),
    ("a weekly habit", {"weekly_habits": ["h.w"], "active_habit_uids": ["h.w"]}, 0),
    (
        "one of each kind",
        {
            "active_task_uids": ["t.a"],
            "today_task_uids": ["t.a"],
            "today_event_uids": ["e.a"],
            "daily_habits": ["h.a"],
            "pending_daily_habits": ["h.a"],
        },
        3,
    ),
]


@BOTH_CLASSES
@pytest.mark.parametrize(("fields", "left"), [c[1:] for c in COUNTS], ids=[c[0] for c in COUNTS])
def test_the_count_is_what_is_left_of_today(
    context_class: type[UserContext],
    fields: dict[str, Any],  # boundary: UserContext keyword fields
    left: int,
) -> None:
    assert _context(context_class, **fields).items_left_today() == left


# ----------------------------------------------------------------------------------------
# The score
# ----------------------------------------------------------------------------------------
def _due_today(count: int) -> dict[str, Any]:  # boundary: UserContext keyword fields
    uids = [f"task.t{n}" for n in range(count)]
    return {"active_task_uids": uids, "today_task_uids": list(uids)}


@BOTH_CLASSES
@pytest.mark.parametrize(
    ("left", "minutes", "score"),
    [
        (0, 60, 0.0),
        (1, 60, 0.25),
        (3, 60, 0.75),
        (4, 60, 1.0),
        (5, 60, 1.0),  # past the capacity: capped
        (4, 300, 0.2),
        (16, 300, 0.8),
        (19, 300, 0.95),
        (4, 75, 0.8),  # 75 // 15 is five items
        (4, 89, 0.8),  # and so is 89 // 15
        (1, 10, 1.0),  # a day shorter than one item counts as one item
        (1, 0, 1.0),
        (0, 0, 0.0),
    ],
)
def test_the_score_is_the_count_over_the_days_capacity(
    context_class: type[UserContext], left: int, minutes: int, score: float
) -> None:
    context = _finalized(context_class, available_minutes_daily=minutes, **_due_today(left))

    assert context.calculate_current_workload() == score
    assert context.current_workload_score == score
    assert context.is_overwhelmed is (score >= 1.0)


@BOTH_CLASSES
def test_open_tasks_due_later_leave_the_score_alone(context_class: type[UserContext]) -> None:
    """Twenty open tasks, none due yet: nothing is left of today."""
    context = _finalized(context_class, active_task_uids=[f"task.t{n}" for n in range(20)])

    assert context.current_workload_score == 0.0
    assert context.is_overwhelmed is False
    assert context.get_capacity_warnings() == {}


@BOTH_CLASSES
def test_a_daily_habit_done_today_leaves_the_score(context_class: type[UserContext]) -> None:
    four = ["h.a", "h.b", "h.c", "h.d"]

    none_done = _finalized(context_class, daily_habits=four, pending_daily_habits=list(four))
    one_done = _finalized(context_class, daily_habits=four, pending_daily_habits=four[1:])
    all_done = _finalized(context_class, daily_habits=four)

    assert (none_done.current_workload_score, none_done.is_overwhelmed) == (1.0, True)
    assert (one_done.current_workload_score, one_done.is_overwhelmed) == (0.75, False)
    assert (all_done.current_workload_score, all_done.is_overwhelmed) == (0.0, False)


# ----------------------------------------------------------------------------------------
# The warning
# ----------------------------------------------------------------------------------------
@BOTH_CLASSES
@pytest.mark.parametrize(
    ("left", "minutes", "level", "text"),
    [
        (
            5,
            60,
            "at_capacity",
            "You're at your daily capacity (5 items left today) — be selective about taking on more.",
        ),
        (
            4,
            75,
            "high",
            "You're near your daily capacity (4 items left today) — be selective about taking on more.",
        ),
        (
            1,
            0,
            "at_capacity",
            "You're at your daily capacity (1 item left today) — be selective about taking on more.",
        ),
    ],
)
def test_the_warning_names_the_count_the_score_was_made_from(
    context_class: type[UserContext], left: int, minutes: int, level: str, text: str
) -> None:
    context = _finalized(context_class, available_minutes_daily=minutes, **_due_today(left))

    assert context.get_capacity_warnings() == {
        "workload": {
            "level": level,
            "score": context.current_workload_score,
            "items_left_today": left,
            "message": text,
        }
    }


@BOTH_CLASSES
def test_the_warning_counts_no_task_due_later(context_class: type[UserContext]) -> None:
    """Five due today among thirty open: the text says five."""
    context = _finalized(context_class, **_due_today(5))
    context.active_task_uids.extend(f"task.later{n}" for n in range(25))

    workload = context.get_capacity_warnings()["workload"]

    assert workload["items_left_today"] == 5
    assert "(5 items left today)" in workload["message"]


# ----------------------------------------------------------------------------------------
# The habits pending today
# ----------------------------------------------------------------------------------------
def _row(
    uid: str,
    pattern: RecurrencePattern | None,
    *,
    done: tuple[datetime, ...] = (),
    started: datetime | None = None,
    ends: date | None = None,
) -> HabitAdherenceRow:
    """A row as both statements project it: stored values, the enum's value, never the member."""
    return {
        "uid": uid,
        "completion_stamps": [stored(when) for when in done],
        "recurrence_pattern": pattern.value if pattern is not None else None,
        "target_days_per_week": None,
        "created_at": stored(at(W - timedelta(days=42), 8)),
        "started_at": stored(started) if started else None,
        "status": EntityStatus.ACTIVE.value,
        "last_completed": None,
        "recurrence_end_date": ends.isoformat() if ends else None,
        "is_identity_habit": False,
    }


def _standard(active: list[str], rows: list[HabitAdherenceRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_from_consolidated_data(
        context, {"habits": {"active_uids": active, "habit_streaks": {}, "adherence": rows}}
    )
    return context


def _rich(active: list[str], rows: list[HabitAdherenceRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_standard_fields(
        context, {"active_habit_uids": active, "habit_metadata": [], "habit_adherence": rows}
    )
    return context


BOTH_BUILDS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])
DAILY = RecurrencePattern.DAILY

# name -> (the row, pending at Wednesday noon)
STATES: dict[str, tuple[HabitAdherenceRow, bool]] = {
    "daily, never done": (_row("h", DAILY), True),
    "daily, done today": (_row("h", DAILY, done=(at(W, 9),)), False),
    "daily, done twice today": (_row("h", DAILY, done=(at(W, 9), at(W, 10))), False),
    "daily, done yesterday": (_row("h", DAILY, done=(at(YESTERDAY, 12),)), True),
    # 23:30 on Tuesday in Vancouver is Wednesday in UTC
    "daily, done at 23:30 yesterday": (_row("h", DAILY, done=(at(YESTERDAY, 23, 30),)), True),
    "daily, done at 00:30 today": (_row("h", DAILY, done=(at(W, 0, 30),)), False),
    "weekdays, on a Wednesday": (_row("h", RecurrencePattern.WEEKDAYS), True),
    "weekends, on a Wednesday": (_row("h", RecurrencePattern.WEEKENDS), False),
    "daily, ended yesterday": (_row("h", DAILY, ends=YESTERDAY), False),
    "daily, ends today": (_row("h", DAILY, ends=W), True),
    "daily, starts tomorrow": (_row("h", DAILY, started=at(TOMORROW, 8)), False),
    "daily, starts today": (_row("h", DAILY, started=at(W, 8)), True),
    # 23:30 on Wednesday in Vancouver is Thursday in UTC: it starts today
    "daily, starts at 23:30 today": (_row("h", DAILY, started=at(W, 23, 30)), True),
    # 23:30 on Tuesday in Vancouver is Wednesday in UTC: it ended yesterday
    "daily, started at 23:30 yesterday, ended yesterday": (
        _row("h", DAILY, started=at(YESTERDAY, 23, 30), ends=YESTERDAY),
        False,
    ),
}


@BOTH_BUILDS
@pytest.mark.parametrize("name", list(STATES))
@pytest.mark.usefixtures("wednesday_noon")
def test_a_daily_habit_is_pending_when_it_recurs_today_and_is_not_done(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext], name: str
) -> None:
    row, pending = STATES[name]

    context = build(["h"], [row])

    assert context.daily_habits == ["h"]
    assert context.pending_daily_habits == (["h"] if pending else [])


@BOTH_BUILDS
@pytest.mark.parametrize("pattern", [*RecurrencePattern, None], ids=str)
@pytest.mark.usefixtures("wednesday_noon")
def test_only_a_daily_habit_is_pending(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
    pattern: RecurrencePattern | None,
) -> None:
    """Never done, begun on a Wednesday six weeks back: a weekly habit recurs today too,
    and is no daily habit."""
    context = build(["h"], [_row("h", pattern)])

    daily_today = pattern in {RecurrencePattern.DAILY, RecurrencePattern.WEEKDAYS}
    assert context.pending_daily_habits == (["h"] if daily_today else [])
    assert set(context.pending_daily_habits) <= set(context.daily_habits)


@BOTH_BUILDS
def test_the_day_is_the_current_zones(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    """At 23:45 on Wednesday in Vancouver UTC is on Thursday. A completion at 23:30 that
    evening is today's; a weekdays habit is read on Saturday in Vancouver while UTC is
    already on Sunday, and on Friday evening while UTC is on Saturday."""
    done_late = _row("h", DAILY, done=(at(W, 23, 30),))
    done_late_yesterday = _row("h", DAILY, done=(at(YESTERDAY, 23, 30),))
    weekdays = _row("h", RecurrencePattern.WEEKDAYS)
    friday = S - timedelta(days=1)

    with zone_scope(ZONE):
        with time_machine.travel(at(W, 23, 45).timestamp(), tick=False):
            assert build(["h"], [done_late]).pending_daily_habits == []
            assert build(["h"], [done_late_yesterday]).pending_daily_habits == ["h"]
        with time_machine.travel(at(friday, 23, 45).timestamp(), tick=False):
            assert build(["h"], [weekdays]).pending_daily_habits == ["h"]
        with time_machine.travel(at(S, 23, 45).timestamp(), tick=False):
            assert build(["h"], [weekdays]).pending_daily_habits == []
    # One instant, two zones: 00:15 on Wednesday in Vancouver is 08:15 on Wednesday in UTC.
    # The completion at 23:30 on Tuesday in Vancouver fell on Wednesday in UTC.
    with time_machine.travel(at(W, 0, 15).timestamp(), tick=False):
        with zone_scope(ZONE):
            assert build(["h"], [done_late_yesterday]).pending_daily_habits == ["h"]
        with zone_scope(ZoneInfo("UTC")):
            assert build(["h"], [done_late_yesterday]).pending_daily_habits == []


@BOTH_BUILDS
@pytest.mark.usefixtures("wednesday_noon")
def test_the_pending_habits_follow_the_daily_habits_order(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    rows = [
        _row("h.d", DAILY),
        _row("h.b", DAILY, done=(at(W, 9),)),
        _row("h.a", RecurrencePattern.WEEKDAYS),
        _row("h.c", RecurrencePattern.WEEKENDS),
        _row("h.w", RecurrencePattern.WEEKLY),
        _row("h.e", DAILY),
    ]

    context = build(["h.e", "h.c", "h.w", "h.a", "h.b", "h.d", "h.no-row"], rows)

    assert context.daily_habits == ["h.e", "h.c", "h.a", "h.b", "h.d"]
    assert context.pending_daily_habits == ["h.e", "h.a", "h.d"]


@BOTH_BUILDS
@pytest.mark.usefixtures("wednesday_noon")
def test_a_user_with_no_habits_has_none_pending(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    assert build([], []).pending_daily_habits == []
    assert UserContext(user_uid="u").pending_daily_habits == []


def test_pending_is_asked_of_the_day_given() -> None:
    from core.services.user.user_context_populator import habit_pending_on

    row = _row("h", RecurrencePattern.WEEKDAYS, done=(at(W, 9),))

    assert habit_pending_on(row, W, ZONE) is False  # done that day
    assert habit_pending_on(row, YESTERDAY, ZONE) is True
    assert habit_pending_on(row, S, ZONE) is False  # a Saturday
