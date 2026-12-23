"""The analytics goal metrics read the goal.

``AnalyticsMetricsService.calculate_goal_metrics`` answers four figures about the goals
in the period that are in play (``core/services/analytics/period.py`` says which goals
a period holds; the period here spans every date a test uses):

    total_active               the ones whose status is active (``Goal.is_active``)
    avg_progress_percentage    the mean of each goal's own progress
                               (``Goal.calculate_progress``), as a percent from 0 to 100
    at_risk_count              the goals the pace rule calls at risk
                               (``core/models/goal/pace.py``): behind the share of their
                               time used, or past their target date
    on_track_count             the goals that are not at risk

A paused or draft goal is in the last three and is not counted as active. A goal set
aside (archived, failed or cancelled) is in no figure.

Each test freezes the clock and names its days from the day that instant is in the
current zone, so the answers hold whatever zone the run is in.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.models.enums import EntityStatus
from core.models.goal.goal import Goal
from core.services.analytics.analytics_metrics_service import AnalyticsMetricsService
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone, zone_scope

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.asyncio

USER = "user_goal_metrics"
DAY = timedelta(days=1)
NOON_UTC_ON_6_JANUARY_2027 = 1799236800.0


NO_GOALS = {
    "total_active": 0,
    "total_completed": 0,
    "on_track_count": 0,
    "at_risk_count": 0,
    "avg_progress_percentage": 0.0,
    "completion_rate": 0.0,
}


@pytest.fixture
def today() -> Iterator[date]:
    """The day the frozen clock is on, in the current zone."""
    with time_machine.travel(NOON_UTC_ON_6_JANUARY_2027, tick=False):
        yield today_in(current_zone())


class _GoalsRead:
    """The one read the metric makes: every goal the user owns, whatever its status."""

    def __init__(self, goals: list[Goal]) -> None:
        self._goals = goals

    async def get_user_goals(self, user_uid: str) -> Result[list[Goal]]:
        return Result.ok(list(self._goals))


def _goal(
    name: str,
    today: date,
    *,
    percent: object = 0.0,
    start: int | None = -20,
    target: int | None = 20,
    status: EntityStatus = EntityStatus.ACTIVE,
) -> Goal:
    """A goal whose start and target dates are ``start`` and ``target`` days from today.

    The default runs from twenty days ago to twenty days ahead: half its time is used.
    """
    return Goal(
        uid=f"goal_{name}",
        title=name,
        user_uid=USER,
        status=status,
        progress_percentage=percent,  # as stored: any shape, a number or not
        start_date=None if start is None else today + start * DAY,
        target_date=None if target is None else today + target * DAY,
    )


async def _metrics(goals: list[Goal]) -> dict[str, Any]:  # boundary: the metric's own dict
    result = await AnalyticsMetricsService(goals_service=_GoalsRead(goals)).calculate_goal_metrics(
        USER, date(2020, 1, 1), date(2040, 12, 31)
    )
    assert result.is_ok, result
    return result.value


# --------------------------------------------------------------------------------------
# Average progress
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("percent", [0.0, 50.0, 99.0, 100.0])
async def test_one_goal_averages_to_its_own_progress(today: date, percent: float) -> None:
    metrics = await _metrics([_goal("only", today, percent=percent)])

    assert metrics["avg_progress_percentage"] == percent


async def test_the_average_is_the_mean_of_the_goals_progress_as_a_percent(today: date) -> None:
    goals = [_goal(f"g{n}", today, percent=p) for n, p in enumerate([0, 1, 50, 99, 100])]

    metrics = await _metrics(goals)

    assert metrics["avg_progress_percentage"] == 50.0


async def test_the_average_is_rounded_to_one_place(today: date) -> None:
    goals = [_goal(f"g{n}", today, percent=p) for n, p in enumerate([10, 20, 20])]

    metrics = await _metrics(goals)

    assert metrics["avg_progress_percentage"] == 16.7


@pytest.mark.parametrize(
    "stored",
    [float("nan"), float("inf"), float("-inf"), "not a number", None],
    ids=["nan", "inf", "-inf", "text", "none"],
)
async def test_a_stored_progress_that_is_not_a_finite_number_is_no_progress(
    today: date, stored: object
) -> None:
    goals = [_goal("unreadable", today, percent=stored), _goal("half", today, percent=50.0)]

    metrics = await _metrics(goals)

    assert metrics["avg_progress_percentage"] == 25.0
    # half its time is used: no progress is behind
    assert (metrics["on_track_count"], metrics["at_risk_count"]) == (1, 1)


@pytest.mark.parametrize(("stored", "read"), [(150.0, 100.0), (-20.0, 0.0)])
async def test_a_stored_progress_outside_the_scale_is_held_to_it(
    today: date, stored: float, read: float
) -> None:
    metrics = await _metrics([_goal("only", today, percent=stored)])

    assert metrics["avg_progress_percentage"] == read


# --------------------------------------------------------------------------------------
# On track and at risk
# --------------------------------------------------------------------------------------

# name: (the goal's fields, at risk). Half of a goal's time is used unless it says otherwise.
STATES: dict[str, tuple[dict[str, Any], bool]] = {  # boundary: keyword arguments of ``_goal``
    "untouched": ({"percent": 0.0}, True),
    "three points behind": ({"percent": 47.0}, True),
    "exactly on pace": ({"percent": 50.0}, False),
    "ahead": ({"percent": 60.0}, False),
    "nearly done": ({"percent": 99.0}, False),
    "under thirty percent and ahead": ({"percent": 20.0, "start": -4, "target": 36}, False),
    "over thirty percent and behind": ({"percent": 40.0, "start": -36, "target": 4}, True),
    "exactly on pace at seven days of fifty": (
        {"percent": 14.0, "start": -7, "target": 43},
        False,
    ),
    "two of three by a tally, forty days of sixty": (
        {"percent": 2 / 3 * 100, "start": -40, "target": 20},
        False,
    ),
    "a day short of a tally's pace": (
        {"percent": 2 / 3 * 100, "start": -41, "target": 19},
        True,
    ),
    "no target date, untouched": ({"percent": 0.0, "target": None}, False),
    "no start date, untouched": ({"percent": 0.0, "start": None}, False),
    "starts today, untouched": ({"percent": 0.0, "start": 0}, False),
    "due today, half done": ({"percent": 50.0, "target": 0}, True),
    "due today, all done": ({"percent": 100.0, "target": 0}, False),
    "due tomorrow, nearly done": ({"percent": 99.0, "start": -99, "target": 1}, False),
    "a day past its date, half done": ({"percent": 50.0, "target": -1}, True),
    "a day past its date, all done": ({"percent": 100.0, "target": -1}, True),
    "no start date, a day past its date": ({"percent": 50.0, "start": None, "target": -1}, True),
    "paused and behind": ({"percent": 40.0, "status": EntityStatus.PAUSED}, True),
    "paused and ahead": ({"percent": 60.0, "status": EntityStatus.PAUSED}, False),
    "a draft, untouched": ({"percent": 0.0, "status": EntityStatus.DRAFT}, True),
}


def _is_active(fields: dict[str, Any]) -> bool:  # boundary: keyword arguments of ``_goal``
    return fields.get("status", EntityStatus.ACTIVE) == EntityStatus.ACTIVE


@pytest.mark.parametrize("name", list(STATES))
async def test_a_goal_is_at_risk_when_the_pace_rule_says_so_and_on_track_otherwise(
    today: date, name: str
) -> None:
    fields, at_risk = STATES[name]

    metrics = await _metrics([_goal("only", today, **fields)])

    assert metrics["total_active"] == (1 if _is_active(fields) else 0)
    assert (metrics["on_track_count"], metrics["at_risk_count"]) == ((0, 1) if at_risk else (1, 0))


async def test_every_state_at_once(today: date) -> None:
    goals = [_goal(f"g{n}", today, **fields) for n, (fields, _) in enumerate(STATES.values())]
    at_risk = sum(1 for _, risky in STATES.values() if risky)

    metrics = await _metrics(goals)

    assert metrics["total_active"] == sum(1 for fields, _ in STATES.values() if _is_active(fields))
    assert metrics["total_active"] == len(STATES) - 3  # two paused goals and a draft
    assert metrics["at_risk_count"] == at_risk
    assert metrics["on_track_count"] == len(STATES) - at_risk


@pytest.mark.parametrize(
    "status", [EntityStatus.ARCHIVED, EntityStatus.FAILED, EntityStatus.CANCELLED]
)
@pytest.mark.parametrize("percent", [0.0, 80.0])
async def test_a_goal_set_aside_is_in_no_figure(
    today: date, status: EntityStatus, percent: float
) -> None:
    goals = [_goal("set_aside", today, percent=percent, status=status)]

    assert await _metrics(goals) == NO_GOALS


async def test_one_goal_of_each_kind(today: date) -> None:
    """The paused goals are paced and averaged and are not active; the two set aside
    are in no figure (their progress would move the average to 56.7)."""
    goals = [
        _goal("active_ahead", today, percent=60.0),
        _goal("active_behind", today, percent=10.0),
        _goal("paused_ahead", today, percent=70.0, status=EntityStatus.PAUSED),
        _goal("paused_behind", today, percent=20.0, status=EntityStatus.PAUSED),
        _goal("archived", today, percent=90.0, status=EntityStatus.ARCHIVED),
        _goal("failed", today, percent=90.0, status=EntityStatus.FAILED),
    ]

    metrics = await _metrics(goals)

    assert metrics["total_active"] == 2
    assert metrics["on_track_count"] == 2
    assert metrics["at_risk_count"] == 2
    assert metrics["avg_progress_percentage"] == 40.0
    assert metrics["completion_rate"] == 0.0


async def test_today_is_the_day_in_the_users_zone() -> None:
    """At noon UTC it is already the next day in Kiritimati: a finished goal due on the
    UTC day is past its date there, and one due the day after is not."""
    utc_day = date(2027, 1, 6)
    with (
        time_machine.travel(NOON_UTC_ON_6_JANUARY_2027, tick=False),
        zone_scope(ZoneInfo("Pacific/Kiritimati")),
    ):
        today = today_in(current_zone())
        assert today == utc_day + DAY
        goals = [
            _goal("due_yesterday_there", today, percent=100.0, target=-1),
            _goal("due_today_there", today, percent=100.0, target=0),
        ]

        metrics = await _metrics(goals)

    assert (metrics["on_track_count"], metrics["at_risk_count"]) == (1, 1)


# --------------------------------------------------------------------------------------
# What the figures are taken over
# --------------------------------------------------------------------------------------


async def test_finished_goals_join_the_completion_figures_and_no_other(today: date) -> None:
    goals = [
        _goal("ahead", today, percent=60.0),
        _goal("behind", today, percent=10.0),
        # no achieved_date on record: it is read at its target date, which the period holds
        _goal("achieved", today, percent=100.0, status=EntityStatus.COMPLETED),
        _goal("cancelled", today, percent=5.0, status=EntityStatus.CANCELLED),
    ]

    metrics = await _metrics(goals)

    assert metrics == {
        "total_active": 2,
        "total_completed": 1,
        "on_track_count": 1,
        "at_risk_count": 1,
        "avg_progress_percentage": 35.0,
        "completion_rate": 33.3,
    }


async def test_no_goals_is_all_zeros(today: date) -> None:
    assert await _metrics([]) == NO_GOALS
