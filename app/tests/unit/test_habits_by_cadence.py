"""The context's three habit lists, sorted from the rows both builds read.

``daily_habits`` holds the active habits whose recurrence is daily, weekdays or
weekends; ``weekly_habits`` those whose recurrence is weekly or every two weeks;
``keystone_habits`` those marked as identity habits. Every other recurrence, and
none at all, joins neither cadence list. Each list follows ``active_habit_uids``.

The standard build and the rich build hand the populator the same row
(``HabitAdherenceRow``) through two methods; each test runs through both.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from core.models.enums import RecurrencePattern
from core.models.enums.entity_enums import EntityStatus
from core.services.user import UserContext
from core.services.user.user_context_populator import UserContextPopulator

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.ports.query_types import HabitAdherenceRow

DAILY = {RecurrencePattern.DAILY, RecurrencePattern.WEEKDAYS, RecurrencePattern.WEEKENDS}
WEEKLY = {RecurrencePattern.WEEKLY, RecurrencePattern.BIWEEKLY}


def _row(
    uid: str, pattern: RecurrencePattern | None, *, identity: bool | None = False
) -> HabitAdherenceRow:
    """A row as both statements project it: the enum's stored value, never the member."""
    return {
        "uid": uid,
        "completion_stamps": [],
        "recurrence_pattern": pattern.value if pattern is not None else None,
        "target_days_per_week": None,
        "created_at": "2026-01-01T09:00:00",
        "started_at": None,
        "status": EntityStatus.ACTIVE.value,
        "last_completed": None,
        "recurrence_end_date": None,
        "is_identity_habit": identity,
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


@BOTH_BUILDS
@pytest.mark.parametrize("pattern", [*RecurrencePattern, None], ids=str)
def test_a_recurrence_joins_the_list_its_cadence_names(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
    pattern: RecurrencePattern | None,
) -> None:
    context = build(["h"], [_row("h", pattern)])

    assert context.daily_habits == (["h"] if pattern in DAILY else [])
    assert context.weekly_habits == (["h"] if pattern in WEEKLY else [])
    assert context.keystone_habits == []


@BOTH_BUILDS
@pytest.mark.parametrize(
    ("identity", "keystone"),
    [(True, ["h"]), (False, []), (None, [])],
    ids=["marked", "not", "absent"],
)
def test_a_keystone_habit_is_one_marked_as_an_identity_habit(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
    identity: bool | None,
    keystone: list[str],
) -> None:
    """The mark alone decides: a monthly habit joins no cadence list and is keystone."""
    context = build(["h"], [_row("h", RecurrencePattern.MONTHLY, identity=identity)])

    assert context.keystone_habits == keystone
    assert context.daily_habits == []
    assert context.weekly_habits == []


@BOTH_BUILDS
def test_each_list_follows_the_active_habits_order(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    """The rows arrive in another order than the active list; the lists keep the list's."""
    active = ["h.c", "h.a", "h.d", "h.b"]
    rows = [
        _row("h.a", RecurrencePattern.DAILY, identity=True),
        _row("h.b", RecurrencePattern.WEEKLY, identity=True),
        _row("h.c", RecurrencePattern.WEEKENDS, identity=True),
        _row("h.d", RecurrencePattern.BIWEEKLY),
    ]

    context = build(active, rows)

    assert context.daily_habits == ["h.c", "h.a"]
    assert context.weekly_habits == ["h.d", "h.b"]
    assert context.keystone_habits == ["h.c", "h.a", "h.b"]


@BOTH_BUILDS
def test_only_an_active_habit_with_a_row_is_listed(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    """A row for a habit the active list does not hold, and an active habit with no
    row, join nothing."""
    rows = [
        _row("h.listed", RecurrencePattern.DAILY, identity=True),
        _row("h.not-active", RecurrencePattern.DAILY, identity=True),
    ]

    context = build(["h.listed", "h.no-row"], rows)

    assert context.daily_habits == ["h.listed"]
    assert context.keystone_habits == ["h.listed"]
    assert context.weekly_habits == []


@BOTH_BUILDS
def test_a_row_without_the_identity_mark_is_refused(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    """A row out of shape raises; it does not read as a habit that is not keystone."""
    row = dict(_row("h", RecurrencePattern.DAILY))
    del row["is_identity_habit"]

    with pytest.raises(KeyError, match="is_identity_habit"):
        build(["h"], [row])  # type: ignore[list-item]


@BOTH_BUILDS
def test_a_user_with_no_habits_has_three_empty_lists(
    build: Callable[[list[str], list[HabitAdherenceRow]], UserContext],
) -> None:
    context = build([], [])

    assert (context.daily_habits, context.weekly_habits, context.keystone_habits) == ([], [], [])


def test_the_unknown_user_sentinel_has_three_empty_lists() -> None:
    """The rich build's empty ``uids`` section: no rows, and no refusal."""
    context = UserContext(user_uid="u")

    UserContextPopulator().populate_standard_fields(context, {})

    assert (context.daily_habits, context.weekly_habits, context.keystone_habits) == ([], [], [])
