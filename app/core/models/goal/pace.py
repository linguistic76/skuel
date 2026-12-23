"""
Goal pace — the one definition of "is this goal keeping up with its time".

A goal with a start date and a target date has used a **share** of its time
(:func:`share_of_time_used`). It is **behind** when its progress is under that share
(:func:`behind_pace`), and **at risk** when it has a target date and is behind, or the
date has passed (:func:`goal_at_risk`). A reader that asks one of the three calls the
function and does not restate it.

Progress and share are both fractions from 0 to 1 and are compared as fractions. The
arithmetic that makes either one rounds in its last places: seven days of fifty times a
hundred is a hair over 14, and a third of the tasks done, written as a percent and read
back, is a hair under a third. Two figures that close are one figure
(:data:`SAME_FIGURE`), so a goal exactly on its pace is not behind it.

The functions take the day they are asked on; the caller names it in the user's zone.
"""

import math
from datetime import date

SAME_FIGURE = 1e-9
"""How near two fractions are, relative to their size, when float rounding is all that
parts them. It is not a margin on "behind": one day of a goal's span, or one task of
its tally, moves a figure by far more than this."""


def share_of_time_used(start_date: date | None, target_date: date, today: date) -> float:
    """The share of the span from ``start_date`` to ``target_date`` used by ``today``, 0 to 1.

    A goal with no start date has used none of its time. A span no day long (the two
    dates the same day, or the target before the start) is all used.
    """
    if start_date is None:
        return 0.0
    total_days = (target_date - start_date).days
    if total_days <= 0:
        return 1.0
    elapsed_days = (today - start_date).days
    return min(1.0, max(0.0, elapsed_days / total_days))


def behind_pace(
    progress: float, start_date: date | None, target_date: date | None, today: date
) -> bool:
    """Whether ``progress`` (a fraction, 0 to 1) is under the share of the goal's time used.

    By any amount float rounding does not account for (:data:`SAME_FIGURE`). A goal
    with no target date is never behind.
    """
    if target_date is None:
        return False
    share = share_of_time_used(start_date, target_date, today)
    return progress < share and not math.isclose(progress, share, rel_tol=SAME_FIGURE)


def goal_at_risk(
    progress: float, start_date: date | None, target_date: date | None, today: date
) -> bool:
    """Whether a goal has a target date and is behind its pace, or the date has passed.

    On the target day itself the date has not passed, and the goal is behind unless it
    is done. The goal's status is the caller's to read: the rule is about dates and
    progress.
    """
    if target_date is None:
        return False
    return target_date < today or behind_pace(progress, start_date, target_date, today)
