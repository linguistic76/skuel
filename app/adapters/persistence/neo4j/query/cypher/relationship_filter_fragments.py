"""
Relationship Filter Fragments - Graph-Aware Faceted Search WHERE Clauses
=========================================================================

Authors the Cypher WHERE-clause fragments that realize each graph-aware
relationship filter (ready to learn, builds on mastered, supports goals, ...).

These fragments used to be built in ``core/models/search_request.py`` and
handed to ``faceted_search_raw`` as a pre-built ``dict[str, str]`` — the
"inverted boundary" anti-pattern (a core model authoring Cypher for a
passthrough adapter to execute blindly). They now live below the hexagonal
boundary (ADR-044): ``SearchRequest`` passes only the active-flag *intent*
(``RelationshipFilters``) down, and the flag→Cypher mapping is authored here.

The anchor node is ``(entity)`` — the variable ``faceted_search_raw`` binds the
candidate node to. ``$user_uid`` is a Cypher query parameter filled at
execution time, not here. Relationship types are a fixed, hand-authored
vocabulary, so nothing is interpolated from caller input. Every edge type
used here MUST be a registered ``RelationshipName`` value with a real write
path — guarded by ``tests/unit/adapters/test_relationship_filter_vocabulary.py``
(the original hand-authored vocabulary included five edge types nothing
ever wrote, making six of the eleven filters silent no-ops).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.learning_enums import RevisionBasis
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.search_request import (
    REVISION_STATE_CLOSED,
    REVISION_STATE_TO_DO,
    REVISION_STATE_TURNED_IN,
)

from ._helpers import CURRICULUM_COMPOSITION_EDGES, validate_identifier

if TYPE_CHECKING:
    from core.models.relationship_filters import RelationshipFilters

__all__ = [
    "build_addressee_turned_in",
    "build_relationship_filter_fragments",
    "build_revision_standing",
    "build_revision_state",
]

_FULFILLS = (
    f"{RelationshipName.FULFILLS_EXERCISE.value}|{RelationshipName.FULFILLS_REVISED_EXERCISE.value}"
)


# Pattern 1: Ready to learn (all prerequisites mastered)
_READY_TO_LEARN = """NOT EXISTS {
    MATCH (entity)-[:REQUIRES_KNOWLEDGE]->(prereq:Entity)
    WHERE NOT EXISTS {
        MATCH (user:User {uid: $user_uid})-[:MASTERED]->(prereq)
    }
}"""

# Pattern 2: Builds on mastered knowledge (related to what user knows)
_BUILDS_ON_MASTERED = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:MASTERED]->(mastered:Entity)
    WHERE (mastered)-[:ENABLES_KNOWLEDGE|RELATED_TO]-(entity)
}"""

# Pattern 3: In active learning path. PathSteps compose content via
# CURRICULUM_COMPOSITION_EDGES (all three coexist); enrollment
# lifecycle lives on the ENROLLED_IN edge (r.status='completed' marks
# completion — see _adaptive_mixin), NOT on lp.status.
_IN_ACTIVE_PATH = f"""EXISTS {{
    MATCH (user:User {{uid: $user_uid}})-[enrollment:ENROLLED_IN]->(lp:LearningPath)
          -[:HAS_STEP]->(ps:PathStep)
          -[:{CURRICULUM_COMPOSITION_EDGES}]->(entity)
    WHERE coalesce(enrollment.status, 'active') <> 'completed'
}}"""

# Pattern 4: Supports active goals (OWNS is the universal ownership edge)
_SUPPORTS_GOALS = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:OWNS]->(goal:Goal)
          -[:REQUIRES_KNOWLEDGE]->(entity)
    WHERE goal.status IN ['active', 'scheduled']
}"""

# Pattern 5: Builds on active habits (REINFORCES_KNOWLEDGE is the
# canonical Habit→Ku edge)
_BUILDS_ON_HABITS = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:OWNS]->(habit:Habit)
          -[:REINFORCES_KNOWLEDGE]->(entity)
    WHERE habit.status = 'active'
}"""

# Pattern 6: Applied in recent tasks. updated_at is a DTO-written ISO
# STRING on most nodes (mixed column) — datetime() coerces strings and
# is a no-op on natives; without it the comparison is null and the row
# silently drops.
_APPLIED_IN_TASKS = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:OWNS]->(task:Task)
          -[:APPLIES_KNOWLEDGE]->(entity)
    WHERE task.status IN ['completed', 'active']
      AND datetime(task.updated_at) >= datetime() - duration({days: 30})
}"""

# Pattern 7: Aligned with principles (GROUNDED_IN_KNOWLEDGE is the
# canonical Principle→Ku edge)
_ALIGNED_WITH_PRINCIPLES = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:OWNS]->(principle:Principle)
          -[:GROUNDED_IN_KNOWLEDGE]->(entity)
    WHERE principle.status = 'active'
}"""

# Pattern 8: Next logical step (enabled by mastered, not yet mastered, prereqs met)
_NEXT_LOGICAL_STEP = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:MASTERED]->(mastered:Entity)
          -[:ENABLES_KNOWLEDGE]->(entity)
    WHERE NOT EXISTS {
        MATCH (user)-[:MASTERED]->(entity)
    }
    AND NOT EXISTS {
        MATCH (entity)-[:REQUIRES_KNOWLEDGE]->(prereq:Entity)
        WHERE NOT EXISTS {
            MATCH (user)-[:MASTERED]->(prereq)
        }
    }
}"""

# Pattern 9: Not yet viewed - show unseen content
_NOT_YET_VIEWED = """NOT EXISTS {
    MATCH (user:User {uid: $user_uid})-[:VIEWED|IN_PROGRESS|MASTERED]->(entity)
}"""

# Pattern 10: Viewed but not mastered - in-progress content
_VIEWED_NOT_MASTERED = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[:VIEWED|IN_PROGRESS]->(entity)
}
AND NOT EXISTS {
    MATCH (user:User {uid: $user_uid})-[:MASTERED]->(entity)
}"""

# Pattern 11: Ready for review (mastered but not reviewed recently)
_READY_TO_REVIEW = """EXISTS {
    MATCH (user:User {uid: $user_uid})-[m:MASTERED]->(entity)
    WHERE m.mastered_at <= datetime() - duration({days: 30})
}"""


class _RevisionArm(NamedTuple):
    """One arm of the rule: the state it gives, what that state rests on, and its match.

    ``pattern`` is a ``MATCH … WHERE …`` binding ``entry`` to the entry the arm rests on;
    ``newest_first`` orders an arm that can match several entries.
    """

    state: str
    basis: RevisionBasis
    pattern: str
    entry: str
    newest_first: bool


def _revision_arms(entity_alias: str) -> tuple[_RevisionArm, ...]:
    """The rule's arms, in order — written here once and composed by both builders below."""
    a = entity_alias
    entry_label = f"{NeoLabel.ENTITY.value}:{NeoLabel.USER_ENTRY.value}"
    answered = f"MATCH (answered_entry:{entry_label} {{uid: {a}.submission_uid}})"
    return (
        _RevisionArm(
            REVISION_STATE_TURNED_IN,
            RevisionBasis.TURN_IN,
            f"MATCH (turn_in:Entity)-[:{_FULFILLS}]->({a}) WHERE turn_in.user_uid = {a}.student_uid",
            "turn_in",
            True,
        ),
        _RevisionArm(
            REVISION_STATE_CLOSED,
            RevisionBasis.APPROVED,
            f"{answered} WHERE answered_entry.status = '{EntityStatus.COMPLETED.value}'",
            "answered_entry",
            False,
        ),
        _RevisionArm(
            REVISION_STATE_TURNED_IN,
            RevisionBasis.LATER_VERSION,
            f"{answered} "
            f"MATCH (:User {{uid: {a}.student_uid}})-[:{RelationshipName.OWNS.value}]->(later_version:{entry_label}) "
            "WHERE later_version.turn_in_exercise_uid = answered_entry.turn_in_exercise_uid "
            "AND later_version.turn_in_revision > answered_entry.turn_in_revision "
            f"AND datetime(later_version.created_at) > datetime({a}.created_at)",
            "later_version",
            True,
        ),
    )


def build_addressee_turned_in(entity_alias: str = "entity") -> str:
    """Whether the entity's ADDRESSEE has turned in against it, as a boolean expression.

    True when an entry its addressee owns (``user_uid`` = the entity's ``student_uid``)
    fulfils it — by ``FULFILLS_REVISED_EXERCISE``, or by ``FULFILLS_EXERCISE`` when the
    revision's own exercise is gone — whatever reviewer, if any, that entry asks. Anyone
    else's turn-in does not count: the turn-in door admits a revision's owner too. The first
    arm of ``build_revision_state``.
    """
    validate_identifier(entity_alias, context="entity alias")
    return f"EXISTS {{ {_revision_arms(entity_alias)[0].pattern} }}"


def build_revision_state(entity_alias: str = "entity") -> str:
    """A revised exercise's state, as a Cypher expression naming one ``REVISION_STATE_*`` word.

    THE rule for a revision's progress; every reader composes it, so none can disagree: the
    `/search` card (``RevisedExerciseBackend._faceted_row_facts``), the Progress choices
    (``revision_to_do`` / ``revision_turned_in``), the user context's pending revisions
    (``SUBMISSION_STATS_QUERY``), the review queue's Waiting view and the student page's
    Revision Requested bucket (``_review_queue_tail``) and the revision page, through
    ``build_revision_standing``. Its arms, in order:

    - ``turned_in`` — its addressee turned in against it (``build_addressee_turned_in``);
    - ``closed`` — the entry it answers (``submission_uid``) is ``completed``: from
      ``revision_requested`` only the approve door writes that, its teacher accepting the
      work instead of a resubmission;
    - ``turned_in`` — its addressee handed in a later version of the same exercise after it
      was sent: an entry on the answered entry's turn-in snapshot (``turn_in_exercise_uid``)
      with a higher ``turn_in_revision`` and a ``created_at`` after the revision's (an
      entry's stamp is an ISO string, a revision's a native datetime: both sides are read
      through ``datetime()``), whatever reviewer, if any, it asks;
    - ``to_do`` — none of these.

    A turn-in against it after the approval reads ``turned_in``; a later version after the
    approval reads ``closed``. The entity must be bound to a revision.
    """
    validate_identifier(entity_alias, context="entity alias")
    arms = " ".join(
        f"WHEN EXISTS {{ {arm.pattern} }} THEN '{arm.state}'"
        for arm in _revision_arms(entity_alias)
    )
    return f"CASE {arms} ELSE '{REVISION_STATE_TO_DO}' END"


def build_revision_standing(entity_alias: str = "entity") -> str:
    """A revision's state and what it rests on, as a Cypher map ``{state, basis, entry_uid}``.

    The same arms as ``build_revision_state``, in the same order, so ``state`` is the word
    that rule gives; ``basis`` names the winning arm (a ``RevisionBasis`` value) and
    ``entry_uid`` the entry it matched — the addressee's newest turn-in against the revision,
    the approved answered entry, or the newest later version. A revision still to do rests
    on nothing (``basis`` and ``entry_uid`` null). The entity must be bound to a revision.
    """
    validate_identifier(entity_alias, context="entity alias")
    arms = []
    for arm in _revision_arms(entity_alias):
        order = (
            f" ORDER BY datetime({arm.entry}.created_at) DESC, {arm.entry}.uid DESC"
            if arm.newest_first
            else ""
        )
        entry = f"COLLECT {{ {arm.pattern} RETURN {arm.entry}.uid{order} LIMIT 1 }}[0]"
        arms.append(
            f"WHEN EXISTS {{ {arm.pattern} }} THEN "
            f"{{state: '{arm.state}', basis: '{arm.basis.value}', entry_uid: {entry}}}"
        )
    return (
        f"CASE {' '.join(arms)} "
        f"ELSE {{state: '{REVISION_STATE_TO_DO}', basis: null, entry_uid: null}} END"
    )


# Revised exercise progress: still to do / turned in. A closed revision is in neither.
_REVISION_TO_DO = (
    f"(entity.student_uid IS NOT NULL AND {build_revision_state()} = '{REVISION_STATE_TO_DO}')"
)
_REVISION_TURNED_IN = f"({build_revision_state()} = '{REVISION_STATE_TURNED_IN}')"


def build_relationship_filter_fragments(filters: RelationshipFilters) -> list[str]:
    """Map active relationship-filter flags to Cypher WHERE-clause fragments.

    Each active flag contributes one self-contained boolean fragment (anchored
    on ``(entity)``, referencing ``$user_uid``) which the caller AND-joins into
    the faceted-search WHERE clause. Emission order is fixed (matches the
    ``RelationshipFilters`` field order) for deterministic queries.

    Args:
        filters: The active relationship-filter intent.

    Returns:
        Ordered list of Cypher fragments; empty when no filters are active.
    """
    ordered: list[tuple[bool, str]] = [
        (filters.ready_to_learn, _READY_TO_LEARN),
        (filters.builds_on_mastered, _BUILDS_ON_MASTERED),
        (filters.in_active_path, _IN_ACTIVE_PATH),
        (filters.supports_goals, _SUPPORTS_GOALS),
        (filters.builds_on_habits, _BUILDS_ON_HABITS),
        (filters.applied_in_tasks, _APPLIED_IN_TASKS),
        (filters.aligned_with_principles, _ALIGNED_WITH_PRINCIPLES),
        (filters.next_logical_step, _NEXT_LOGICAL_STEP),
        (filters.not_yet_viewed, _NOT_YET_VIEWED),
        (filters.viewed_not_mastered, _VIEWED_NOT_MASTERED),
        (filters.ready_to_review, _READY_TO_REVIEW),
        (filters.revision_to_do, _REVISION_TO_DO),
        (filters.revision_turned_in, _REVISION_TURNED_IN),
    ]
    return [fragment for active, fragment in ordered if active]
