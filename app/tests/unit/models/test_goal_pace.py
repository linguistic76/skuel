"""A goal's pace: the share of its time used, behind, at risk.

One rule (``core/models/goal/pace.py``), three questions:

    share     how much of the span from start date to target date is used: 0 with no
              start date, 1 when the span is no day long, else elapsed days over total
              days, held between 0 and 1.
    behind    the goal's progress, as a fraction, is under that share.
    at risk   the goal has a target date, and it is behind or the date has passed. On
              the target day the date has not passed, and the share is 1.

Progress and share are compared as fractions, and two figures that float rounding
alone parts are one figure: a goal exactly on pace is never behind, whatever the span
divides to and whichever writer stored its progress. A goal a day short of its pace is.

The Goal model answers ``is_on_track()`` and ``expected_progress_percentage()`` from the
same functions.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from core.models.goal.goal import Goal
from core.models.goal.pace import SAME_FIGURE, behind_pace, goal_at_risk, share_of_time_used
from core.services.goals.goals_progress_service import contribution_progress
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

START = date(2027, 1, 4)
DAY = timedelta(days=1)


class TestShareOfTimeUsed:
    def test_no_start_date_has_used_none_of_its_time(self) -> None:
        assert share_of_time_used(None, START + 40 * DAY, START + 39 * DAY) == 0.0

    @pytest.mark.parametrize("span", [0, -3], ids=["same day", "target before start"])
    def test_a_span_no_day_long_is_all_used(self, span: int) -> None:
        assert share_of_time_used(START, START + span * DAY, START) == 1.0

    @pytest.mark.parametrize(
        ("elapsed", "share"),
        [(-5, 0.0), (0, 0.0), (10, 0.25), (20, 0.5), (40, 1.0), (55, 1.0)],
        ids=["before the start", "the start day", "a quarter", "half", "the target day", "after"],
    )
    def test_elapsed_days_over_total_days_held_between_nothing_and_all(
        self, elapsed: int, share: float
    ) -> None:
        assert share_of_time_used(START, START + 40 * DAY, START + elapsed * DAY) == share


class TestBehindPace:
    @pytest.mark.parametrize(
        ("progress", "behind"),
        [(0.0, True), (0.47, True), (0.5, False), (0.6, False)],
        ids=["nothing done", "three points short", "exactly on pace", "ahead"],
    )
    def test_progress_under_the_share_is_behind(self, progress: float, behind: bool) -> None:
        answer = behind_pace(progress, START, START + 40 * DAY, START + 20 * DAY)

        assert answer is behind

    def test_a_goal_with_no_target_date_is_never_behind(self) -> None:
        assert behind_pace(0.0, START, None, START + 400 * DAY) is False

    def test_a_goal_with_no_start_date_is_never_behind(self) -> None:
        assert behind_pace(0.0, None, START + 40 * DAY, START + 39 * DAY) is False

    def test_on_the_target_day_anything_short_of_done_is_behind(self) -> None:
        target = START + 40 * DAY

        assert behind_pace(0.99, START, target, target) is True
        assert behind_pace(1.0, START, target, target) is False

    @pytest.mark.parametrize(
        ("elapsed", "total"),
        [
            (elapsed, total)
            for total in range(1, 93)
            for elapsed in range(1, total)
            if (elapsed * 100) % total == 0
        ],
        ids=str,
    )
    def test_exactly_on_pace_is_not_behind_whatever_the_span_divides_to(
        self, elapsed: int, total: int
    ) -> None:
        """Every whole percent a span of up to 92 days can be exactly on pace at.

        Eleven of these read as behind when the share is turned into a percent first
        (7 of 50 days is 14.000000000000002 percent)."""
        progress_percentage = float(elapsed * 100 // total)

        behind = behind_pace(
            progress_percentage / 100.0, START, START + total * DAY, START + elapsed * DAY
        )

        assert behind is False

    def test_a_tally_exactly_on_pace_is_not_behind_and_a_day_later_it_is(self) -> None:
        """Every tally of up to 40 contributions, on every span of up to 366 days it can
        be exactly on pace in, with the percent the tally writer stores.

        The percent read back as a fraction is under the share in some of these by
        float rounding alone (one of three done on day ten of thirty). The next day
        the same goal is a day behind, and the rule says so."""
        on_pace = rounded_under = 0
        for total_contributions in range(1, 41):
            for completed in range(1, total_contributions):
                stored = contribution_progress(
                    {
                        "total_contributions": total_contributions,
                        "completed_contributions": completed,
                    }
                )
                for total_days in range(1, 367):
                    if (completed * total_days) % total_contributions:
                        continue
                    elapsed = completed * total_days // total_contributions
                    target, today = START + total_days * DAY, START + elapsed * DAY
                    on_pace += 1
                    rounded_under += stored / 100.0 < elapsed / total_days

                    assert behind_pace(stored / 100.0, START, target, today) is False
                    assert behind_pace(stored / 100.0, START, target, today + DAY) is True

        assert on_pace > 20_000
        assert rounded_under > 1_000, "no state here needs the rule: the test proves nothing"

    def test_what_counts_as_the_same_figure_is_far_under_a_day_or_a_task(self) -> None:
        """A day of a hundred years, or a task of a hundred thousand, moves a figure by
        thousands of times more than rounding does."""
        assert SAME_FIGURE * 1_000 < 1 / 36_525
        assert SAME_FIGURE * 1_000 < 1 / 100_000


class TestGoalAtRisk:
    def test_a_goal_with_no_target_date_is_not_at_risk(self) -> None:
        assert goal_at_risk(0.0, START, None, START + 400 * DAY) is False

    @pytest.mark.parametrize(
        ("progress", "at_risk"),
        [(0.4, True), (0.5, False), (0.6, False)],
        ids=["behind", "on pace", "ahead"],
    )
    def test_behind_its_pace_is_at_risk(self, progress: float, at_risk: bool) -> None:
        answer = goal_at_risk(progress, START, START + 40 * DAY, START + 20 * DAY)

        assert answer is at_risk

    @pytest.mark.parametrize(
        ("days_after_target", "progress", "at_risk"),
        [(0, 1.0, False), (0, 0.5, True), (1, 1.0, True), (1, 0.5, True), (-1, 1.0, False)],
        ids=[
            "the target day, done",
            "the target day, half done",
            "the day after, done",
            "the day after, half done",
            "the day before, done",
        ],
    )
    def test_a_date_has_passed_from_the_day_after_it(
        self, days_after_target: int, progress: float, at_risk: bool
    ) -> None:
        target = START + 40 * DAY

        answer = goal_at_risk(progress, START, target, target + days_after_target * DAY)

        assert answer is at_risk

    def test_no_start_date_is_at_risk_only_once_its_date_has_passed(self) -> None:
        target = START + 40 * DAY

        assert goal_at_risk(0.0, None, target, target) is False
        assert goal_at_risk(0.0, None, target, target + DAY) is True


def _goal(*, progress: float, started_days_ago: int | None, target_in_days: int | None) -> Goal:
    today = today_in(current_zone())
    return Goal(
        uid="goal_pace_unit",
        title="A goal",
        user_uid="user_test",
        progress_percentage=progress,
        start_date=today - started_days_ago * DAY if started_days_ago is not None else None,
        target_date=today + target_in_days * DAY if target_in_days is not None else None,
    )


class TestTheGoalReadsTheRule:
    def test_exactly_on_pace_at_seven_days_of_fifty_is_on_track(self) -> None:
        goal = _goal(progress=14.0, started_days_ago=7, target_in_days=43)

        assert goal.is_on_track() is True

    @pytest.mark.parametrize(
        ("progress", "on_track"),
        [(47.0, False), (50.0, True), (60.0, True)],
        ids=["three points short", "exactly on pace", "ahead"],
    )
    def test_on_track_is_not_behind(self, progress: float, on_track: bool) -> None:
        goal = _goal(progress=progress, started_days_ago=20, target_in_days=20)

        assert goal.is_on_track() is on_track

    @pytest.mark.parametrize(
        ("started_days_ago", "target_in_days", "expected"),
        [(20, 20, 50.0), (10, 30, 25.0), (0, 0, 100.0), (40, -5, 100.0), (None, 20, 0.0)],
        ids=["half", "a quarter", "a span no day long", "past its date", "no start date"],
    )
    def test_expected_progress_is_the_share_as_a_percent(
        self, started_days_ago: int | None, target_in_days: int, expected: float
    ) -> None:
        goal = _goal(progress=0.0, started_days_ago=started_days_ago, target_in_days=target_in_days)

        assert goal.expected_progress_percentage() == expected

    def test_a_third_of_the_tasks_done_a_third_of_the_way_is_on_track(self) -> None:
        stored = contribution_progress({"total_contributions": 3, "completed_contributions": 1})
        goal = _goal(progress=stored, started_days_ago=10, target_in_days=20)

        assert goal.is_on_track() is True

    @pytest.mark.parametrize(
        ("stored", "on_track"),
        [(float("nan"), False), (float("inf"), False), ("40", False), ("60", True)],
        ids=["not a number", "infinite", "a string under the share", "a string over it"],
    )
    def test_progress_is_read_as_the_model_reads_it(self, stored: object, on_track: bool) -> None:
        """A stored value that is not a finite number is no progress, and a number
        stored as text is that number: ``Goal.calculate_progress`` decides."""
        goal = _goal(progress=stored, started_days_ago=20, target_in_days=20)

        assert goal.is_on_track() is on_track

    @pytest.mark.parametrize("stored", [float("nan"), "forty"], ids=["not a number", "a word"])
    def test_unreadable_progress_with_no_target_date_is_on_track(self, stored: object) -> None:
        goal = _goal(progress=stored, started_days_ago=20, target_in_days=None)

        assert goal.is_on_track() is True

    def test_a_goal_with_no_target_date_expects_nothing_and_is_on_track(self) -> None:
        goal = _goal(progress=0.0, started_days_ago=300, target_in_days=None)

        assert goal.expected_progress_percentage() == 0.0
        assert goal.is_on_track() is True
