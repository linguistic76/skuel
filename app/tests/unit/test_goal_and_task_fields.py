"""Four context fields, written from what the builds read.

    goal_deadlines        each active goal's target date
    at_risk_goals         the active goals the pace rule calls at risk
                          (``core/models/goal/pace.py``)
    this_week_task_uids   the tasks the statement found due in the user's week
    task_priorities       each open task's priority as a number from 0 to 1 (rich build)

The standard build and the rich build hand the populator the same goal row
(``GoalPaceRow``) through two methods; each goal test runs through both.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from core.models.enums import Priority
from core.models.enums.entity_enums import EntityStatus
from core.models.task.task import Task
from core.services.user import UserContext
from core.services.user.user_context_populator import UserContextPopulator
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.ports.query_types import GoalPaceRow

    Build = Callable[[list[str], list[GoalPaceRow]], UserContext]

DAY = timedelta(days=1)


def _row(
    uid: str,
    progress: float,
    *,
    started_days_ago: int | None = 20,
    target_in_days: int | None = 20,
) -> GoalPaceRow:
    """A row as both statements project it: each day in the shape the create door stores."""
    today = today_in(current_zone())
    return {
        "uid": uid,
        "progress": progress,
        "start_date": (
            (today - started_days_ago * DAY).isoformat() if started_days_ago is not None else None
        ),
        "target_date": (
            (today + target_in_days * DAY).isoformat() if target_in_days is not None else None
        ),
    }


def _standard(active: list[str], rows: list[GoalPaceRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_from_consolidated_data(
        context,
        {
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": active, "pace": rows},
        },
    )
    return context


def _rich(active: list[str], rows: list[GoalPaceRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_standard_fields(
        context, {"active_goal_uids": active, "goal_progress": rows, "habit_adherence": []}
    )
    return context


BOTH_BUILDS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


@BOTH_BUILDS
def test_an_active_goal_with_a_target_date_has_a_deadline(build: Build) -> None:
    today = today_in(current_zone())

    context = build(
        ["dated", "open_ended"], [_row("dated", 0.5), _row("open_ended", 0.5, target_in_days=None)]
    )

    assert context.goal_deadlines == {"dated": today + 20 * DAY}


@BOTH_BUILDS
@pytest.mark.parametrize(
    ("progress", "at_risk"),
    [(0.0, True), (0.47, True), (0.5, False), (0.6, False)],
    ids=["nothing done", "three points short", "exactly on pace", "ahead"],
)
def test_a_goal_behind_the_share_of_its_time_used_is_at_risk(
    build: Build, progress: float, at_risk: bool
) -> None:
    context = build(["g"], [_row("g", progress)])

    assert context.at_risk_goals == (["g"] if at_risk else [])


@BOTH_BUILDS
def test_a_tally_exactly_on_pace_is_not_at_risk(build: Build) -> None:
    """One of three done, a third of the way: the statement divides the stored percent
    by a hundred, which lands a hair under a third."""
    stored = 1 / 3 * 100
    assert stored / 100.0 < 10 / 30

    context = build(["g"], [_row("g", stored / 100.0, started_days_ago=10, target_in_days=20)])

    assert context.at_risk_goals == []


@BOTH_BUILDS
def test_a_progress_that_is_not_a_number_is_no_progress(build: Build) -> None:
    """As the Goal model reads it: halfway through its time, such a goal is behind."""
    context = build(["g"], [_row("g", float("nan"))])

    assert context.at_risk_goals == ["g"]


@BOTH_BUILDS
@pytest.mark.parametrize(
    ("target_in_days", "progress", "at_risk"),
    [(-1, 1.0, True), (0, 1.0, False), (0, 0.5, True), (1, 0.99, False)],
    ids=[
        "date passed",
        "the target day, done",
        "the target day, half done",
        "tomorrow, nearly done",
    ],
)
def test_a_goal_whose_date_has_passed_is_at_risk(
    build: Build, target_in_days: int, progress: float, at_risk: bool
) -> None:
    context = build(
        ["g"], [_row("g", progress, started_days_ago=40, target_in_days=target_in_days)]
    )

    assert context.at_risk_goals == (["g"] if at_risk else [])


@BOTH_BUILDS
def test_a_goal_with_no_start_date_is_at_risk_only_once_its_date_has_passed(build: Build) -> None:
    context = build(
        ["waiting", "late"],
        [
            _row("waiting", 0.0, started_days_ago=None, target_in_days=5),
            _row("late", 0.0, started_days_ago=None, target_in_days=-1),
        ],
    )

    assert context.at_risk_goals == ["late"]


@BOTH_BUILDS
def test_a_goal_with_no_target_date_has_no_deadline_and_is_not_at_risk(build: Build) -> None:
    context = build(["g"], [_row("g", 0.0, started_days_ago=300, target_in_days=None)])

    assert context.goal_deadlines == {}
    assert context.at_risk_goals == []


@BOTH_BUILDS
def test_a_goal_that_is_not_active_joins_neither_field(build: Build) -> None:
    """The statements return a row for every goal the user owns: an achieved, a cancelled
    and a paused goal each have one, and none is in ``active_goal_uids``."""
    context = build(["active"], [_row("active", 0.1), _row("paused", 0.1), _row("cancelled", 0.1)])

    assert list(context.goal_deadlines) == ["active"]
    assert context.at_risk_goals == ["active"]


@BOTH_BUILDS
def test_both_fields_follow_the_order_of_the_active_goals(build: Build) -> None:
    rows = [_row("c", 0.0), _row("a", 0.0), _row("b", 0.0)]

    context = build(["a", "b", "c"], rows)

    assert context.at_risk_goals == ["a", "b", "c"]
    assert list(context.goal_deadlines) == ["a", "b", "c"]


@BOTH_BUILDS
@pytest.mark.parametrize(
    "stored",
    ["date", "day string", "moment string"],
)
def test_a_target_date_is_read_in_whatever_shape_the_node_holds_it(
    build: Build, stored: str
) -> None:
    zone = current_zone()
    target = today_in(zone) + 20 * DAY
    shapes: dict[str, object] = {
        "date": target,
        "day string": target.isoformat(),
        "moment string": datetime(
            target.year, target.month, target.day, 12, tzinfo=zone
        ).isoformat(),
    }
    row = _row("g", 0.5)
    row["target_date"] = shapes[stored]

    context = build(["g"], [row])

    assert context.goal_deadlines == {"g": target}


def test_the_standard_build_reads_the_week_the_statement_found() -> None:
    context = UserContext(user_uid="u")

    UserContextPopulator().populate_from_consolidated_data(
        context,
        {
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "tasks": {"this_week_uids": ["t1", "t2"]},
        },
    )

    assert context.this_week_task_uids == ["t1", "t2"]


def test_the_rich_build_reads_the_week_the_statement_found() -> None:
    context = UserContext(user_uid="u")

    UserContextPopulator().populate_standard_fields(
        context, {"this_week_task_uids": ["t1", "t2"], "habit_adherence": []}
    )

    assert context.this_week_task_uids == ["t1", "t2"]


# Each priority a task can state, and a task that states none: a member added to the enum
# has no number here, and fails.
PRIORITY_AS_A_NUMBER: dict[Priority | None, float] = {
    Priority.HIGH: 1.0,
    Priority.MEDIUM: 0.5,
    Priority.LOW: 0.25,
    None: 0.5,
}


def _task(uid: str, priority: Priority | None, status: EntityStatus = EntityStatus.ACTIVE) -> Task:
    return Task(
        uid=uid,
        title=uid,
        user_uid="u",
        status=status,
        priority=priority,
        due_date=date(2027, 1, 6),
    )


def _with_rich_tasks(open_uids: list[str], tasks: list[Task]) -> UserContext:
    context = UserContext(user_uid="u", active_task_uids=open_uids)
    UserContextPopulator().populate_entities_rich(
        context, {"tasks": [{"entity": task, "graph_context": {}} for task in tasks]}
    )
    return context


def test_every_priority_has_a_number() -> None:
    assert set(PRIORITY_AS_A_NUMBER) == {*Priority, None}


@pytest.mark.parametrize("priority", [*Priority, None], ids=str)
def test_an_open_task_carries_its_priority_as_a_number(priority: Priority | None) -> None:
    context = _with_rich_tasks(["t"], [_task("t", priority)])

    assert context.task_priorities == {"t": PRIORITY_AS_A_NUMBER[priority]}


def test_a_task_that_is_not_open_has_no_priority_number() -> None:
    """The rich rows hold open tasks and tasks touched inside the window: a task completed
    or cancelled last week has a row, and is not in ``active_task_uids``."""
    context = _with_rich_tasks(
        ["open"],
        [
            _task("open", Priority.LOW),
            _task("done", Priority.HIGH, EntityStatus.COMPLETED),
            _task("dropped", Priority.HIGH, EntityStatus.CANCELLED),
        ],
    )

    assert context.task_priorities == {"open": 0.25}
