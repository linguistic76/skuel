"""Mastered and in progress, as the edge says: ``core/models/pathways/knowledge_standing.py``.

A Ku is mastered when the learner holds a ``MASTERED`` edge to it, and in progress when
they hold an ``IN_PROGRESS`` edge and no ``MASTERED`` edge. Where a Ku holds both, its
row is the ``MASTERED`` edge's.
"""

from __future__ import annotations

from itertools import permutations
from typing import TYPE_CHECKING

import pytest

from core.models.pathways.knowledge_standing import (
    knowledge_standing,
    mastered_edge,
    standing_row_by_ku,
)
from core.models.relationship_names import RelationshipName

if TYPE_CHECKING:
    from core.ports.query_types import KnowledgeEdgeRow

MASTERED = RelationshipName.MASTERED.value
IN_PROGRESS = RelationshipName.IN_PROGRESS.value

EDGES = [
    ("ku.mastered", MASTERED),
    ("ku.studied", IN_PROGRESS),
    ("ku.both", IN_PROGRESS),
    ("ku.both", MASTERED),
    ("ku.viewed", RelationshipName.VIEWED.value),
]


def _row(uid: str, edge: str, score: float) -> KnowledgeEdgeRow:
    return {"uid": uid, "edge": edge, "score": score, "mastered_at": None, "confidence": 1.0}


class TestMasteredEdge:
    def test_the_mastered_edge_and_no_other(self) -> None:
        assert mastered_edge("MASTERED") is True
        assert mastered_edge(MASTERED) is True

    @pytest.mark.parametrize("edge", ["IN_PROGRESS", "VIEWED", "mastered", "", "MASTERED "])
    def test_any_other_name_is_not(self, edge: str) -> None:
        assert mastered_edge(edge) is False


class TestKnowledgeStanding:
    def test_mastered_is_the_mastered_edge(self) -> None:
        assert knowledge_standing(EDGES).mastered == {"ku.mastered", "ku.both"}

    def test_in_progress_is_the_in_progress_edge_with_no_mastered_edge(self) -> None:
        assert knowledge_standing(EDGES).in_progress == {"ku.studied"}

    @pytest.mark.parametrize("edges", list(permutations(EDGES)), ids=str)
    def test_the_two_sets_share_no_ku_whatever_order_the_edges_arrive_in(
        self, edges: tuple[tuple[str, str], ...]
    ) -> None:
        standing = knowledge_standing(edges)
        assert standing.mastered == {"ku.mastered", "ku.both"}
        assert standing.in_progress == {"ku.studied"}
        assert standing.mastered & standing.in_progress == set()

    def test_an_edge_of_another_name_puts_its_ku_in_neither_set(self) -> None:
        standing = knowledge_standing(EDGES)
        assert "ku.viewed" not in standing.mastered | standing.in_progress

    def test_no_edge_is_two_empty_sets(self) -> None:
        standing = knowledge_standing([])
        assert (standing.mastered, standing.in_progress) == (set(), set())

    def test_the_edges_may_be_read_once(self) -> None:
        standing = knowledge_standing(iter(EDGES))
        assert standing.mastered == {"ku.mastered", "ku.both"}
        assert standing.in_progress == {"ku.studied"}


class TestStandingRowByKu:
    def test_a_ku_holding_one_edge_keeps_its_row(self) -> None:
        mastered = _row("ku.mastered", MASTERED, 0.4)
        studied = _row("ku.studied", IN_PROGRESS, 0.9)
        assert standing_row_by_ku([mastered, studied]) == {
            "ku.mastered": mastered,
            "ku.studied": studied,
        }

    def test_a_ku_holding_both_edges_takes_the_mastered_row_in_either_order(self) -> None:
        mastered = _row("ku.both", MASTERED, 0.7)
        studied = _row("ku.both", IN_PROGRESS, 0.9)
        assert standing_row_by_ku([studied, mastered]) == {"ku.both": mastered}
        assert standing_row_by_ku([mastered, studied]) == {"ku.both": mastered}

    def test_no_row_is_no_ku(self) -> None:
        assert standing_row_by_ku([]) == {}
