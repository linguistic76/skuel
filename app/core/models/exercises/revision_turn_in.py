"""
What a revised exercise's student may turn in, in words
========================================================

The words the revision page and the turn-in door both say about a revision the student it is
addressed to can no longer answer, so the page's line and the door's refusal are one string.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, assert_never

from core.models.enums.learning_enums import TurnInRefusal
from core.utils.result_simplified import ErrorContext, Errors

if TYPE_CHECKING:
    from core.ports.query_types import TurnInRefusalRow

#: The student's line on a revision whose exercise is gone, and the door's refusal of a turn-in
#: against it.
EXERCISE_REMOVED_FOR_STUDENT = (
    "This exercise was removed, so a turn-in can no longer reach your teacher."
)

#: The door's refusal of a turn-in against a revision whose answered entry was approved.
REVISION_CLOSED_FOR_STUDENT = (
    "Your teacher approved the work this revision asked you to revise, so it is closed and "
    "takes no turn-in."
)

#: What the Submit page tells the teacher who sent a revision, opened on it.
SENT_BY_YOU = "You sent this revision. Only the student it is addressed to can turn it in."


def newer_revision_name(revision_number: int | None) -> str:
    """A newer revision as the revision page's successor line names it."""
    return f"revision {revision_number}" if revision_number else "a newer revision"


def newer_revision_sent(revision_number: int | None) -> str:
    """The door's refusal of a turn-in against a revision a newer one was sent after."""
    if not revision_number:
        return (
            "Your teacher has sent a newer revision of this exercise. Turn in against it instead."
        )
    return (
        "Your teacher has sent a newer revision of this exercise, "
        f"{newer_revision_name(revision_number)}. Turn in against it instead."
    )


def turn_in_refusal_words(row: TurnInRefusalRow) -> str:
    """What the student is told when the turn-in door refuses a turn-in, and the Submit page."""
    refusal = row["refusal"]
    match refusal:
        case TurnInRefusal.EXERCISE_REMOVED:
            return EXERCISE_REMOVED_FOR_STUDENT
        case TurnInRefusal.NEWER_REVISION_SENT:
            newer = row["newer_revision"]
            return newer_revision_sent(newer["revision_number"] if newer else None)
        case TurnInRefusal.REVISION_CLOSED:
            return REVISION_CLOSED_FOR_STUDENT
        case _:
            assert_never(refusal)


def turn_in_refusal_error(row: TurnInRefusalRow) -> ErrorContext:
    """The turn-in door's answer for a refusal it read: a business error, in the student's words."""
    return Errors.business(row["refusal"].value, turn_in_refusal_words(row))
