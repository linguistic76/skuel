"""The two enrollment rules: a completed enrollment, and the learner's current path.

``core/models/pathways/enrollment.py``. The current path is the enrolled, uncompleted
path holding the step most recently put in progress; with none, the most recently
enrolled; with no such path, none.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest

from core.models.enums.curriculum_enums import EnrollmentStatus
from core.models.pathways.enrollment import current_learning_path, enrollment_completed

if TYPE_CHECKING:
    from core.ports.query_types import CurrentPathStepItem, EnrollmentRow

ZONE = ZoneInfo("America/Vancouver")
NOW = datetime(2027, 1, 6, 20, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _enrolled(uid: str, days_ago: float | None, status: str | None = "active") -> EnrollmentRow:
    return {
        "uid": uid,
        "status": status,
        "enrolled_at": None if days_ago is None else NOW - days_ago * DAY,
    }


def _held(uid: str, days_ago: float | None, *path_uids: str) -> CurrentPathStepItem:
    return {
        "uid": uid,
        "title": uid,
        "started_at": None if days_ago is None else NOW - days_ago * DAY,
        "path_uids": list(path_uids),
    }


class TestEnrollmentCompleted:
    def test_completed_is_the_completed_status(self) -> None:
        assert enrollment_completed(EnrollmentStatus.COMPLETED.value) is True
        assert enrollment_completed("completed") is True

    @pytest.mark.parametrize("status", ["active", None, "", "Completed", "done"])
    def test_any_other_status_and_none_is_not_completed(self, status: str | None) -> None:
        assert enrollment_completed(status) is False


class TestCurrentLearningPath:
    def test_the_path_holding_the_step_most_recently_put_in_progress(self) -> None:
        # the older enrollment holds the newer step: the step decides, not the enrollment
        enrollments = [_enrolled("lp.a", 60), _enrolled("lp.b", 50), _enrolled("lp.d", 40)]
        held = [_held("ps.early", 30, "lp.b"), _held("ps.late", 10, "lp.a")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.a"
        assert current_learning_path(enrollments, list(reversed(held)), ZONE) == "lp.a"

    def test_the_order_the_rows_arrive_in_decides_nothing(self) -> None:
        enrollments = [_enrolled("lp.d", 40), _enrolled("lp.b", 50), _enrolled("lp.a", 60)]
        held = [_held("ps.late", 10, "lp.a"), _held("ps.early", 30, "lp.b")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.a"

    def test_a_held_step_in_no_enrolled_path_is_passed_over_for_the_next(self) -> None:
        # the newest step is in no path, the next in a path the learner is not enrolled in
        enrollments = [_enrolled("lp.x", 40), _enrolled("lp.y", 5)]
        held = [
            _held("ps.free", 2),
            _held("ps.elsewhere", 3, "lp.not-enrolled"),
            _held("ps.x1", 20, "lp.x"),
        ]
        assert current_learning_path(enrollments, held, ZONE) == "lp.x"

    def test_a_held_step_in_a_completed_path_is_passed_over(self) -> None:
        enrollments = [
            _enrolled("lp.p", 50, "completed"),
            _enrolled("lp.q", 30),
            _enrolled("lp.r", 10),
        ]
        held = [_held("ps.p", 2, "lp.p"), _held("ps.q", 8, "lp.q")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.q"

    def test_a_step_two_paths_hold_names_the_more_recently_enrolled_of_the_two(self) -> None:
        # lp.z is the most recently enrolled of all and does not hold the step
        enrollments = [_enrolled("lp.v", 40), _enrolled("lp.w", 20), _enrolled("lp.z", 5)]
        held = [_held("ps.shared", 3, "lp.v", "lp.w")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.w"
        swapped = [_held("ps.shared", 3, "lp.w", "lp.v")]
        assert current_learning_path(enrollments, swapped, ZONE) == "lp.w"

    def test_a_step_held_by_a_completed_and_an_open_path_names_the_open_one(self) -> None:
        enrollments = [_enrolled("lp.v", 40), _enrolled("lp.w", 20, "completed")]
        held = [_held("ps.shared", 3, "lp.v", "lp.w")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.v"

    def test_with_no_held_step_in_any_such_path_the_most_recently_enrolled(self) -> None:
        enrollments = [_enrolled("lp.s", 40), _enrolled("lp.t", 5), _enrolled("lp.u", 20)]
        assert current_learning_path(enrollments, [], ZONE) == "lp.t"
        assert current_learning_path(enrollments, [_held("ps.free", 1)], ZONE) == "lp.t"

    def test_the_most_recently_enrolled_is_never_a_completed_path(self) -> None:
        enrollments = [_enrolled("lp.s", 40), _enrolled("lp.t", 5, "completed")]
        assert current_learning_path(enrollments, [], ZONE) == "lp.s"

    def test_no_enrollment_and_only_completed_ones_have_no_current_path(self) -> None:
        assert current_learning_path([], [], ZONE) is None
        assert current_learning_path([], [_held("ps.free", 1, "lp.a")], ZONE) is None
        done = [_enrolled("lp.u", 20, "completed")]
        assert current_learning_path(done, [_held("ps.u", 1, "lp.u")], ZONE) is None

    def test_a_missing_status_reads_as_active(self) -> None:
        assert current_learning_path([_enrolled("lp.a", 3, None)], [], ZONE) == "lp.a"

    def test_steps_started_at_the_same_instant_are_taken_in_uid_order(self) -> None:
        enrollments = [_enrolled("lp.a", 60), _enrolled("lp.b", 50)]
        held = [_held("ps.two", 4, "lp.b"), _held("ps.one", 4, "lp.a")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.a"
        assert current_learning_path(enrollments, list(reversed(held)), ZONE) == "lp.a"

    def test_paths_enrolled_at_the_same_instant_are_taken_in_uid_order(self) -> None:
        enrollments = [_enrolled("lp.n", 7), _enrolled("lp.m", 7), _enrolled("lp.o", 9)]
        assert current_learning_path(enrollments, [], ZONE) == "lp.m"
        held = [_held("ps.shared", 1, "lp.o", "lp.n", "lp.m")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.m"

    def test_an_absent_or_unreadable_stamp_is_the_earliest(self) -> None:
        enrollments: list[EnrollmentRow] = [
            _enrolled("lp.a", None),
            {"uid": "lp.b", "status": "active", "enrolled_at": "not a stamp"},
            _enrolled("lp.c", 300),
        ]
        assert current_learning_path(enrollments, [], ZONE) == "lp.c"
        # among the paths with no readable stamp, the uid order
        assert current_learning_path(enrollments[:2], [], ZONE) == "lp.a"
        held = [_held("ps.undated", None, "lp.a"), _held("ps.dated", 200, "lp.b")]
        assert current_learning_path(enrollments, held, ZONE) == "lp.b"

    def test_a_stamp_is_read_in_whatever_shape_it_is_stored(self) -> None:
        enrollments: list[EnrollmentRow] = [
            {"uid": "lp.text", "status": "active", "enrolled_at": "2027-01-05T04:00:00+00:00"},
            {"uid": "lp.native", "status": "active", "enrolled_at": NOW - 3 * DAY},
            # a bare day is its first instant in the learner's zone: 08:00 UTC on the 5th,
            # after the text stamp (in UTC it would be midnight, before it)
            {"uid": "lp.day", "status": "active", "enrolled_at": date(2027, 1, 5)},
        ]
        assert current_learning_path(enrollments, [], ZONE) == "lp.day"
        assert current_learning_path(enrollments, [], UTC) == "lp.text"
        assert current_learning_path(enrollments[:2], [], ZONE) == "lp.text"
