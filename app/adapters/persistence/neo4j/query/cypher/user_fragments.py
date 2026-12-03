"""User Cypher fragments — the name a user is shown by.

A user is shown by their display name, else their username (stored as ``title``); ``null``
when the account is gone. One rule, composed by the reads that name a user by it: the revision
page's teacher and student, the `/search` card's, the report page's author, the exchange
thread's student, and the sharing reads' recipients. A copy of the ``coalesce`` is a second
rule that can drift — compose, never restate.
"""

from __future__ import annotations

from ._helpers import validate_identifier


def user_name(user_alias: str) -> str:
    """The name ``user_alias`` (a bound ``:User``, or null) is shown by, as a Cypher expression."""
    validate_identifier(user_alias, context="user alias")
    return f"coalesce({user_alias}.display_name, {user_alias}.title)"


__all__ = ["user_name"]
