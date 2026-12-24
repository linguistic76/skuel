"""
ChoiceReview — attention paid to a choice on a date
====================================================

One entry of a choice's review log: the instant the learner reviewed the choice and
the note they kept of it.

Stored as a tuple on the Choice: `reviews: tuple[ChoiceReview, ...]`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ChoiceReview:
    """
    A review of a choice.

    Fields:
        reviewed_at: The instant the review was added (UTC). Its day in the
            learner's zone is the date the review is shown under and counted in.
        note: What the learner wrote, trimmed at both ends
    """

    reviewed_at: datetime
    note: str
