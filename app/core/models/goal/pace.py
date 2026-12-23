"""
Goal pace — the one definition of "is this goal keeping up with its time".

A goal with a start date and a target date has used a **share** of its time
(:func:`share_of_time_used`). It is **behind** when its progress is under that share
(:func:`behind_pace`), and **at risk** when it has a target date and is behind, or the
date has passed (:func:`goal_at_risk`). A reader that asks one of the three calls the
function and does not restate it.

Progress and share are both fractions from 0 to 1 and are compared as fractions. A
percent made from the share is for display: seven days of fifty is 0.14, and 0.14 times
a hundred is a hair over 14, which would put a goal exactly on its pace behind it.

The functions take the day they are asked on; the caller names it in the user's zone.
"""

from datetime import date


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

    By any amount. A goal with no target date is never behind.
    """
    if target_date is None:
        return False
    return progress < share_of_time_used(start_date, target_date, today)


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
