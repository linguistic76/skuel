"""The principles planner reads a principle's dated assessments and its current alignment.

A principle's ``alignment_history`` is stored as one JSON list of assessments, read by
the query executor's reader as a tuple of ``AlignmentAssessment``. The trend is the
direction of the last two assessed levels by date (an UNKNOWN level is no assessment);
an unset ``current_alignment`` scores as UNKNOWN.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.models.enums.principle_enums import AlignmentLevel
from core.services.principles.principles_planning_service import PrinciplesPlanningService
from core.services.user.unified_user_context import UserContext
from tests.helpers.stored_node import STAMPS

_USER = "user_0123456789abcdef"
_PRINCIPLE = "principle_0123456789abcdef"


def _assessment(day: str, level: str) -> dict[str, str]:
    return {
        "assessed_date": day,
        "alignment_level": level,
        "evidence": "noticed",
        "kind": "assessment",
    }


def _context(*history: dict[str, str], **stored: Any) -> UserContext:  # boundary: stored values
    """A context holding one core principle, read from its stored properties."""
    merged: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
        "entities": {
            "principles": [
                {
                    "entity": {
                        "uid": _PRINCIPLE,
                        "title": "Notice before acting",
                        "entity_type": "principle",
                        "user_uid": _USER,
                        "alignment_history": json.dumps(list(history)),
                        **STAMPS,
                        **stored,
                    },
                    "graph_context": {},
                }
            ]
        }
    }
    read_rich_context_nodes(merged)
    assert merged["unread_rich_nodes"] == ()
    context = UserContext(user_uid=_USER)
    context.core_principle_uids = [_PRINCIPLE]
    context.entities_rich = merged["entities"]
    return context


async def _attention(context: UserContext) -> Any:  # boundary: one ContextualPrinciple
    planner = PrinciplesPlanningService(backend=MagicMock())
    result = await planner.get_principles_needing_attention_for_user(context, 10)
    assert result.is_ok, result
    [principle] = result.value
    return principle


async def test_a_later_assessment_above_the_one_before_is_improving() -> None:
    context = _context(
        _assessment("2026-11-02", "aligned"),
        _assessment("2026-11-01", "drifting"),
    )

    principle = await _attention(context)

    assert principle.alignment_trend == "improving"


async def test_a_later_assessment_below_the_one_before_is_declining() -> None:
    context = _context(
        _assessment("2026-11-01", "aligned"),
        _assessment("2026-11-03", "unknown"),
        _assessment("2026-11-02", "drifting"),
    )

    principle = await _attention(context)

    assert principle.alignment_trend == "declining"


async def test_one_assessment_is_stable() -> None:
    principle = await _attention(_context(_assessment("2026-11-01", "drifting")))

    assert principle.alignment_trend == "stable"


async def test_an_unset_current_alignment_scores_as_unknown() -> None:
    unset = await _attention(_context())
    stated = await _attention(_context(current_alignment="aligned"))

    assert unset.alignment_score == AlignmentLevel.UNKNOWN.to_score()
    assert stated.alignment_score == AlignmentLevel.ALIGNED.to_score()
    assert unset.alignment_trend == "stable"
