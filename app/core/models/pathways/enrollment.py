"""
Enrollment standing — the one definition of "is this enrollment completed" and "which
learning path is the learner on now".

An enrollment is **completed** when its stored status is ``completed``
(:func:`enrollment_completed`). A missing status reads as active (``EnrollmentStatus``).

The learner's **current learning path** (:func:`current_learning_path`) is one of the
paths they are enrolled in and have not completed:

1. the one holding the step they most recently put in progress and still hold. A held
   step that no such path holds is passed over for the next most recent; a step two
   such paths hold names the more recently enrolled of the two;
2. with no held step in any such path, the most recently enrolled;
3. with no such path, none.

Steps put in progress at the same instant are taken in uid order, and so are paths
enrolled at the same instant. A stamp that is absent or unreadable is the earliest.

A reader that asks either question calls the function and does not restate it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models.enums.curriculum_enums import EnrollmentStatus
from core.utils.timestamp_helpers import EARLIEST_INSTANT, instant_of

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime, tzinfo

    from core.ports.query_types import CurrentPathStepItem, EnrollmentRow


def enrollment_completed(status: str | None) -> bool:
    """Whether a stored enrollment status says the learner completed the path."""
    return status == EnrollmentStatus.COMPLETED.value


def _step_uid(step: CurrentPathStepItem) -> str:
    return step["uid"]


def current_learning_path(
    enrollments: Iterable[EnrollmentRow],
    held_steps: Iterable[CurrentPathStepItem],
    zone: tzinfo,
) -> str | None:
    """The enrolled, uncompleted path the learner is on now, or None when they have none.

    Args:
        enrollments: One row per path the learner is enrolled in, completed ones included
        held_steps: The steps the learner holds in progress, each with the paths holding it
        zone: The learner's zone, in which a stamp stored as a bare day is read
    """
    enrolled_when: dict[str, datetime] = {
        row["uid"]: instant_of(row["enrolled_at"], zone) or EARLIEST_INSTANT
        for row in enrollments
        if not enrollment_completed(row["status"])
    }

    def most_recently_enrolled(path_uids: Iterable[str]) -> str | None:
        # max() keeps the first of equals, so the uid order decides a tie
        return max(sorted(path_uids), key=enrolled_when.__getitem__, default=None)

    def started(step: CurrentPathStepItem) -> datetime:
        return instant_of(step["started_at"], zone) or EARLIEST_INSTANT

    # a stable sort keeps the uid order among steps started at the same instant
    for step in sorted(sorted(held_steps, key=_step_uid), key=started, reverse=True):
        holding = [uid for uid in step["path_uids"] if uid in enrolled_when]
        if holding:
            return most_recently_enrolled(holding)
    return most_recently_enrolled(enrolled_when)
