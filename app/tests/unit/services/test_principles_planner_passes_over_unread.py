"""The principles planner passes over a principle the rich context could not read.

A core principle whose node the mapper refused is in ``unread_rich_nodes`` and in no
rich list, while its uid is still in ``core_principle_uids`` and ``principles_by_task``.
The planner leaves it out of attention, today's principles and practice opportunities;
it never stands in an "Unknown" principle with no review date for it. A core principle
uid with no rich item that is not named unread keeps the planner's fallback.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.models.enums.entity_enums import EntityType
from core.services.principles.principles_planning_service import PrinciplesPlanningService
from core.services.user.unified_user_context import UserContext
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.stored_node import STAMPS

_USER = "user_0123456789abcdef"
_REFUSED = "principle_000000000000refused"
_READ = "principle_00000000000000read"
_TASK = "task_0123456789abcdef"
_GOAL = "goal_0123456789abcdef"


def _principle(uid: str, title: str, **stored: Any) -> dict[str, Any]:  # boundary: stored values
    return {
        "entity": {
            "uid": uid,
            "title": title,
            "entity_type": "principle",
            "user_uid": _USER,
            "last_review_date": (today_in(current_zone()) - timedelta(days=60)).isoformat(),
            **STAMPS,
            **stored,
        },
        "graph_context": {},
    }


def _context(*, fallback_uid: str | None = None) -> UserContext:
    """Two core principles linked to today's task, the second to an active goal too;
    the second stores a category its enum does not hold. Each was reviewed 60 days ago."""
    merged: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
        "entities": {
            "principles": [
                _principle(_READ, "Notice before acting"),
                _principle(_REFUSED, "Speak plainly", principle_category="spiritual-ish"),
            ]
        }
    }
    read_rich_context_nodes(merged)
    context = UserContext(user_uid=_USER)
    context.entities_rich = merged["entities"]
    context.unread_rich_nodes = merged["unread_rich_nodes"]
    context.core_principle_uids = [_READ, _REFUSED, *([fallback_uid] if fallback_uid else [])]
    context.today_task_uids = [_TASK]
    context.active_task_uids = [_TASK]
    context.principles_by_task = {_TASK: [_READ, _REFUSED]}
    context.active_goal_uids = [_GOAL]
    context.principles_by_goal = {_GOAL: [_REFUSED]}
    return context


def _planner() -> PrinciplesPlanningService:
    return PrinciplesPlanningService(backend=MagicMock())


def test_the_refused_principle_is_named_unread() -> None:
    assert _context().unread_rich_uids(EntityType.PRINCIPLE) == {_REFUSED}


async def test_attention_lists_only_the_principle_it_read() -> None:
    result = await _planner().get_principles_needing_attention_for_user(_context(), 10)

    assert result.is_ok, result
    assert [(p.uid, p.title, p.days_since_reflection) for p in result.value] == [
        (_READ, "Notice before acting", 60)
    ]


async def test_todays_principles_list_only_the_principle_it_read() -> None:
    result = await _planner().get_contextual_principles_for_user(_context(), 10)

    assert result.is_ok, result
    assert [(p.uid, p.title) for p in result.value] == [(_READ, "Notice before acting")]


async def test_practice_opportunities_name_only_the_principle_it_read() -> None:
    result = await _planner().get_principle_practice_opportunities_for_user(_context())

    assert result.is_ok, result
    assert [(o.principle_uid, o.principle_name) for o in result.value] == [
        (_READ, "Notice before acting")
    ]


async def test_a_core_uid_with_no_rich_item_and_no_refusal_keeps_the_fallback() -> None:
    absent = "principle_0000000000000absent"
    result = await _planner().get_principles_needing_attention_for_user(
        _context(fallback_uid=absent), 10
    )

    assert result.is_ok, result
    listed = {p.uid: (p.title, p.days_since_reflection) for p in result.value}
    assert listed[absent] == ("Unknown", 999)
    assert _REFUSED not in listed
