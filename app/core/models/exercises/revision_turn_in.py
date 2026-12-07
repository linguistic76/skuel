"""
What a revised exercise's student may turn in, in words
========================================================

The words the revision page and the turn-in door both say about a revision the student it is
addressed to can no longer answer, so the page's line and the door's refusal are one string:
each refusal's words are its own (``TurnInRefusal.student_words``), named here for the pages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models.enums.learning_enums import TurnInRefusal
from core.utils.result_simplified import ErrorContext, Errors

if TYPE_CHECKING:
    from core.ports.query_types import TurnInRefusalRow

#: The student's line on a revision whose exercise is gone, and the door's refusal of a turn-in
#: against it.
EXERCISE_REMOVED_FOR_STUDENT = TurnInRefusal.EXERCISE_REMOVED.student_words()

#: The door's refusal of a turn-in against a revision whose answered entry was approved.
REVISION_CLOSED_FOR_STUDENT = TurnInRefusal.REVISION_CLOSED.student_words()

#: What the Submit page tells the teacher who sent a revision, opened on it.
SENT_BY_YOU = "You sent this revision. Only the student it is addressed to can turn it in."


def newer_revision_name(revision_number: int | None) -> str:
    """A newer revision as the revision page's successor line names it."""
    return f"revision {revision_number}" if revision_number else "a newer revision"


def newer_revision_sent(revision_number: int | None) -> str:
    """The door's refusal of a turn-in against a revision a newer one was sent after."""
    return TurnInRefusal.NEWER_REVISION_SENT.student_words(
        newer_revision_name(revision_number) if revision_number else None
    )


def turn_in_refusal_words(row: TurnInRefusalRow) -> str:
    """What the student is told when the turn-in door refuses a turn-in, and the Submit page."""
    newer = row["newer_revision"]
    return (
        newer_revision_sent(newer["revision_number"] if newer else None)
        if row["refusal"] is TurnInRefusal.NEWER_REVISION_SENT
        else row["refusal"].student_words()
    )


def turn_in_refusal_error(row: TurnInRefusalRow) -> ErrorContext:
    """The turn-in door's answer for a refusal it read: a business error, in the student's words."""
    return Errors.business(row["refusal"].value, turn_in_refusal_words(row))
