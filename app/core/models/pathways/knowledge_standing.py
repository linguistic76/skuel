"""
Knowledge standing — the one definition of "has the learner mastered this Ku" and "is
this Ku in progress".

A Ku is **mastered** when the learner holds a ``MASTERED`` edge to it. A Ku is **in
progress** when the learner holds an ``IN_PROGRESS`` edge to it and no ``MASTERED``
edge: a Ku holding both edges is mastered, and only mastered, so the two sets share no
Ku (:func:`knowledge_standing`).

The score on an edge says how well, never whether: a ``MASTERED`` edge at any score is
mastered, and an ``IN_PROGRESS`` edge at any score is not. Where a Ku holds both edges,
its score, its mastered-on date and its confidence are the ``MASTERED`` edge's
(:func:`standing_row_by_ku`).

Both depths of the user context are built through these functions. A reader that asks
either question reads the context's two sets and does not restate the rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.models.relationship_names import RelationshipName

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.ports.query_types import KnowledgeEdgeRow


@dataclass(frozen=True)
class KnowledgeStanding:
    """The Kus a learner has mastered and the Kus they have in progress, sharing none."""

    mastered: set[str]
    in_progress: set[str]


def mastered_edge(edge: str) -> bool:
    """Whether an edge name is the one that says the learner mastered the Ku."""
    return edge == RelationshipName.MASTERED.value


def knowledge_standing(edges: Iterable[tuple[str, str]]) -> KnowledgeStanding:
    """The learner's two sets, from the edges they hold to knowledge units.

    Args:
        edges: One ``(ku uid, edge name)`` pair per ``MASTERED`` or ``IN_PROGRESS`` edge
            the learner holds to a Ku. An edge of another name puts its Ku in neither set.
    """
    mastered: set[str] = set()
    held_in_progress: set[str] = set()
    for ku_uid, edge in edges:
        if mastered_edge(edge):
            mastered.add(ku_uid)
        elif edge == RelationshipName.IN_PROGRESS.value:
            held_in_progress.add(ku_uid)
    return KnowledgeStanding(mastered=mastered, in_progress=held_in_progress - mastered)


def standing_row_by_ku(rows: Iterable[KnowledgeEdgeRow]) -> dict[str, KnowledgeEdgeRow]:
    """Each Ku's one row: the ``MASTERED`` edge's where the learner holds both edges.

    The row a Ku's score, mastered-on date and confidence are read from, whatever order
    the rows arrive in.
    """
    row_by_ku: dict[str, KnowledgeEdgeRow] = {}
    for row in rows:
        ku_uid = row["uid"]
        if ku_uid not in row_by_ku or mastered_edge(row["edge"]):
            row_by_ku[ku_uid] = row
    return row_by_ku
