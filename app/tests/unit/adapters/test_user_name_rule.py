"""A user is shown by one rule, written once
==========================================

Display name, else username (``title``); ``null`` when the account is gone —
``user_name`` (``adapters/persistence/neo4j/query/cypher/user_fragments.py``). The reads that
name a user by it compose it: the revision page and the `/search` card, the report page's
author, the exchange thread's student, the sharing reads' recipients. A ``coalesce`` of the two
properties written anywhere else is a second rule that can drift. A read that falls back
further, to the user's uid, says something else and is not held here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from adapters.persistence.neo4j.query.cypher.user_fragments import user_name

APP = Path(__file__).resolve().parents[3]
_RESTATED = re.compile(r"coalesce\(\s*\w+\.display_name\s*,\s*\w+\.title\s*\)")


def test_the_rule_is_display_name_else_username() -> None:
    assert user_name("teacher") == "coalesce(teacher.display_name, teacher.title)"


def test_an_alias_that_is_not_an_identifier_is_refused() -> None:
    with pytest.raises(ValueError):
        user_name("teacher) RETURN 1 //")


def test_no_read_restates_the_rule() -> None:
    home = APP / "adapters" / "persistence" / "neo4j" / "query" / "cypher" / "user_fragments.py"
    scanned = [p for p in (APP / "adapters").rglob("*.py") if p != home]
    restated = [
        f"{path.relative_to(APP)}:{text[: m.start()].count(chr(10)) + 1}"
        for path in scanned
        for text in [path.read_text()]
        for m in _RESTATED.finditer(text)
    ]

    assert len(scanned) > 100
    assert restated == []
    assert _RESTATED.search(user_name("u"))
