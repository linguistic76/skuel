"""The two goal risk-factor lists name a goal behind its pace by the pace rule.

``_PredictiveMixin._identify_risk_factors`` (the list ``GET /goals/risk-assessment`` and
``GET /goals/predict-success`` answer with) says "Behind schedule" and
``GoalsProgressService.identify_risk_factors`` (the completion forecast's list) says
"Slow progress rate" when the goal's progress is under the share of its time already
used (``core/models/goal/pace.py``): by any amount, and never for a goal that is not
behind. Both read the goal, whatever its status.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from core.models.goal.goal import Goal
from core.services.goals._predictive_mixin import _PredictiveMixin
from core.services.goals.goals_progress_service import GoalsProgressService
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

BEHIND_SCHEDULE = "Behind schedule - need to accelerate progress"
SLOW_PROGRESS = "Slow progress rate - may not complete on time"

# Both are pure functions of what they are handed: an instance built without its base's
# __init__, which requires a backend, is enough.
_PREDICTION = _PredictiveMixin.__new__(_PredictiveMixin)
_PROGRESS = GoalsProgressService.__new__(GoalsProgressService)

# Velocity figures that raise no other line, and a goal with one supporting habit.
_QUIET_VELOCITY = {
    "total_tasks": 5,
    "completed_tasks": 2,
    "task_completion_velocity": 0.5,
    "habit_consistency_score": 0.9,
    "current_progress_rate": 0.0,
}
_ONE_HABIT = SimpleNamespace(habits=[object()])


def _goal(*, progress: float, started_days_ago: int | None, target_in_days: int | None) -> Goal:
    today = today_in(current_zone())
    day = timedelta(days=1)
    return Goal(
        uid="goal_risk_factors",
        title="A goal",
        user_uid="user_test",
        progress_percentage=progress,
        start_date=today - started_days_ago * day if started_days_ago is not None else None,
        target_date=today + target_in_days * day if target_in_days is not None else None,
    )


# (progress, started days ago, target in days) -> is the goal behind its pace
STATES = [
    pytest.param(40.0, 20, 20, True, id="ten points behind"),
    pytest.param(47.0, 20, 20, True, id="three points behind"),
    pytest.param(50.0, 20, 20, False, id="exactly on pace"),
    pytest.param(14.0, 7, 43, False, id="exactly on pace, seven days of fifty"),
    pytest.param(90.0, 20, 20, False, id="ahead"),
    pytest.param(99.0, 40, 0, True, id="the target day, one point short"),
    pytest.param(100.0, 0, 0, False, id="done, on a span no day long"),
    pytest.param(100.0, 40, -2, False, id="done, two days past a 38-day span"),
    pytest.param(50.0, 0, 0, True, id="half done, on a span no day long"),
    pytest.param(0.0, None, 20, False, id="no start date"),
    pytest.param(0.0, 300, None, False, id="no target date"),
]


@pytest.mark.parametrize(("progress", "started", "target", "behind"), STATES)
def test_the_risk_assessment_says_behind_schedule_when_the_goal_is_behind_its_pace(
    progress: float, started: int | None, target: int | None, behind: bool
) -> None:
    goal = _goal(progress=progress, started_days_ago=started, target_in_days=target)

    risks = _PREDICTION._identify_risk_factors(goal, [], 0.9)

    assert (BEHIND_SCHEDULE in risks) is behind


@pytest.mark.parametrize(("progress", "started", "target", "behind"), STATES)
def test_the_forecast_says_slow_progress_when_the_goal_is_behind_its_pace(
    progress: float, started: int | None, target: int | None, behind: bool
) -> None:
    goal = _goal(progress=progress, started_days_ago=started, target_in_days=target)

    risks = _PROGRESS.identify_risk_factors(goal, _QUIET_VELOCITY, _ONE_HABIT)

    assert risks == ([SLOW_PROGRESS] if behind else [])
