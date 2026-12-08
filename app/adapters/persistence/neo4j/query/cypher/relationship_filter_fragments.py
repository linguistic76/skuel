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

from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import RevisionBasis, TurnInRefusal
from core.models.enums.neo_labels import NeoLabel
from core.models.exercises.revised_exercise import ANSWER_APPROVED_AT
from core.models.relationship_names import RelationshipName
from core.models.search_request import (
    REVISION_STATE_CLOSED,
    REVISION_STATE_TO_DO,
    REVISION_STATE_TURNED_IN,
)

from ._helpers import CURRICULUM_COMPOSITION_EDGES, validate_expression, validate_identifier

if TYPE_CHECKING:
    from core.models.relationship_filters import RelationshipFilters

__all__ = [
    "build_addressee_turned_in",
    "build_relationship_filter_fragments",
    "build_revision_exercise_title",
    "build_revision_standing",
    "build_revision_state",
    "build_revision_successor",
    "build_turn_in_refusal",
    "build_turn_in_standing",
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
    """One arm of the rule: the state it gives, what that state rests on, and how it is read.

    ``test`` is the arm's boolean expression; ``entry_uid`` the expression for the uid of the
    entry the state then rests on.
    """

    state: str
    basis: RevisionBasis
    test: str
    entry_uid: str


def _matched_arm(state: str, basis: RevisionBasis, pattern: str, entry: str) -> _RevisionArm:
    """An arm read by a match: ``pattern`` (``MATCH … WHERE …``) binds ``entry``, and the state
    rests on the newest entry it binds."""
    newest = f"ORDER BY datetime({entry}.created_at) DESC, {entry}.uid DESC LIMIT 1"
    return _RevisionArm(
        state,
        basis,
        f"EXISTS {{ {pattern} }}",
        f"COLLECT {{ {pattern} RETURN {entry}.uid {newest} }}[0]",
    )


def _revision_arms(entity_alias: str) -> tuple[_RevisionArm, ...]:
    """The rule's arms, in order — written here once and composed by both builders below.

    No arm reads the entry the revision answers, so the state is the same once that entry is
    deleted (ADR-040 § A Revision Outlives the Entry It Answers). The closed arm reads the
    revision's own stamp, which the approval writes (``stamp_answering_revisions``), and rests
    on the entry the revision answers, whether or not it still stands.

    The later-version arm seeks the student's entries by his uid and the revision's own
    exercise (``original_exercise_uid``, the lineage the answered entry's turn-in snapshot
    names) on the composite it names (``USING INDEX SEEK``, the supersede rule's lineage
    composite: ``user_entry_user_lineage_revision_idx``; ``turn_in_revision IS NOT NULL`` is
    its predicate on the composite's last key), and holds each to his ``OWNS`` edge, read
    between the two bound nodes: it reads his entries in that lineage, not every node he owns. A server without the index answers
    the same by another plan and says nothing (a hint inside an ``EXISTS`` or a ``COLLECT``
    that names no index draws no notification), so ``test_supersede_index_declarations.py`` holds
    the hint to a declared index, and ``test_revision_rule_reads_cost.py`` holds each text that
    composes the rule to reading no more for it as he owns more outside that lineage. It rests on
    ``user_uid`` naming the entry's one ``OWNS`` owner (ADR-086), which the doors that write a
    UserEntry keep (``test_user_entry_doors_name_their_owner.py``): an entry he owns whose
    ``user_uid`` names someone else is not found.
    """
    a = entity_alias
    entry_label = f"{NeoLabel.ENTITY.value}:{NeoLabel.USER_ENTRY.value}"
    owns = RelationshipName.OWNS.value
    return (
        _matched_arm(
            REVISION_STATE_TURNED_IN,
            RevisionBasis.TURN_IN,
            f"MATCH (turn_in:Entity)-[:{_FULFILLS}]->({a}) WHERE turn_in.user_uid = {a}.student_uid",
            "turn_in",
        ),
        _RevisionArm(
            REVISION_STATE_CLOSED,
            RevisionBasis.APPROVED,
            f"{a}.{ANSWER_APPROVED_AT} IS NOT NULL",
            f"{a}.submission_uid",
        ),
        _matched_arm(
            REVISION_STATE_TURNED_IN,
            RevisionBasis.LATER_VERSION,
            f"MATCH (later_version:{entry_label} "
            f"{{user_uid: {a}.student_uid, turn_in_exercise_uid: {a}.original_exercise_uid}}) "
            "USING INDEX SEEK later_version:UserEntry(user_uid, turn_in_exercise_uid, turn_in_revision) "
            "WHERE later_version.turn_in_revision IS NOT NULL "
            f"AND datetime(later_version.created_at) > datetime({a}.created_at) "
            f"AND EXISTS {{ (:User {{uid: {a}.student_uid}})-[:{owns}]->(later_version) }}",
            "later_version",
        ),
    )


def build_addressee_turned_in(entity_alias: str = "entity") -> str:
    """Whether the entity's ADDRESSEE has turned in against it, as a boolean expression.

    True when an entry its addressee owns (``user_uid`` = the entity's ``student_uid``)
    fulfils it — by ``FULFILLS_REVISED_EXERCISE``, or by ``FULFILLS_EXERCISE`` when the
    revision's own exercise is gone — whatever reviewer, if any, that entry asks. Anyone
    else's entry against it does not count: the turn-in door admits the addressee alone, but
    an entry the revision's owner holds can stand in the graph. The first arm of
    ``build_revision_state``.
    """
    validate_identifier(entity_alias, context="entity alias")
    return _revision_arms(entity_alias)[0].test


def build_revision_state(entity_alias: str = "entity") -> str:
    """A revised exercise's state, as a Cypher expression naming one ``REVISION_STATE_*`` word.

    THE rule for a revision's progress; every reader composes it, so none can disagree: the
    `/search` card (``RevisedExerciseBackend._faceted_row_facts``), the Progress choices
    (``revision_to_do`` / ``revision_turned_in``), the user context's pending revisions
    (``SUBMISSION_STATS_QUERY``), the review queue's Waiting view and the student page's
    Revision Requested bucket (``_review_queue_tail``) and the revision page, through
    ``build_revision_standing``. Its arms, in order:

    - ``turned_in`` — its addressee turned in against it (``build_addressee_turned_in``);
    - ``closed`` — its teacher approved the entry it answers (``submission_uid``), accepting
      the work instead of a resubmission: the revision's own stamp (``answer_approved_at``),
      written by the approval in the statement that moves that entry to ``completed``, and
      kept once the entry is deleted;
    - ``turned_in`` — its addressee handed in a later version of its exercise after it was
      sent: an entry of his whose turn-in snapshot (``turn_in_exercise_uid``) is the
      revision's ``original_exercise_uid``, with a ``created_at`` after the revision's (an
      entry's stamp is an ISO string, a revision's a native datetime: both sides are read
      through ``datetime()``), whatever reviewer, if any, it asks — sought in that lineage,
      not among everything he owns (``_revision_arms``);
    - ``to_do`` — none of these.

    A turn-in against it reads ``turned_in`` even when the entry it answers is approved, since
    that arm comes first. The turn-in door refuses one sent after an approval, but the state
    stands where a turn-in asking no one is followed by an approval (it is no feedback request,
    so the approval's check for a newer version handed in does not count it), where an
    approval lands while a turn-in is in flight (ADR-040 § Turning In Against a Revision, the
    tie), and in data written before the door's rule. A later version after the approval reads
    ``closed``. The entity must be bound to a revision.
    """
    validate_identifier(entity_alias, context="entity alias")
    arms = " ".join(f"WHEN {arm.test} THEN '{arm.state}'" for arm in _revision_arms(entity_alias))
    return f"CASE {arms} ELSE '{REVISION_STATE_TO_DO}' END"


def build_revision_standing(entity_alias: str = "entity") -> str:
    """A revision's state and what it rests on, as a Cypher map ``{state, basis, entry_uid}``.

    The same arms as ``build_revision_state``, in the same order, so ``state`` is the word
    that rule gives; ``basis`` names the winning arm (a ``RevisionBasis`` value) and
    ``entry_uid`` the entry it rests on — the addressee's newest turn-in against the revision,
    the entry the approval answered (its uid whether or not the entry still stands), or the
    newest later version. A revision still to do rests on nothing (``basis`` and
    ``entry_uid`` null). The entity must be bound to a revision.
    """
    validate_identifier(entity_alias, context="entity alias")
    arms = [
        f"WHEN {arm.test} THEN "
        f"{{state: '{arm.state}', basis: '{arm.basis.value}', entry_uid: {arm.entry_uid}}}"
        for arm in _revision_arms(entity_alias)
    ]
    return (
        f"CASE {' '.join(arms)} "
        f"ELSE {{state: '{REVISION_STATE_TO_DO}', basis: null, entry_uid: null}} END"
    )


def build_revision_exercise_title(entity_alias: str = "entity") -> str:
    """The title of the exercise a revised exercise revises, as a Cypher expression.

    Null once that exercise is gone. The revision page reads it (``exercise_title``), and a
    revision whose exercise has no title is one whose exercise was removed
    (``build_turn_in_refusal``). The entity must be bound to a revision.
    """
    validate_identifier(entity_alias, context="entity alias")
    return (
        f"COLLECT {{ MATCH ({entity_alias})-[:{RelationshipName.REVISES_EXERCISE.value}]->"
        "(revised_exercise:Entity) RETURN revised_exercise.title }[0]"
    )


def build_revision_successor(entity_alias: str, rests_on_uid: str) -> str:
    """The newest revision sent on the entry a revision's state rests on, as a Cypher map.

    ``{uid, revision_number}`` of the newest revision whose ``submission_uid`` is
    ``rests_on_uid`` (an expression for the entry ``build_revision_standing`` rests the state
    on: a parameter or a property, anything else refused), the revision itself left out; null
    when none was sent, and a null uid matches none.
    The revision page names it (``newer_revision``) and offers no turn-in while it stands; the
    turn-in door refuses one (``build_turn_in_refusal``).
    """
    validate_identifier(entity_alias, context="entity alias")
    validate_expression(rests_on_uid, context="rests-on expression")
    label = f"{NeoLabel.ENTITY.value}:{NeoLabel.REVISED_EXERCISE.value}"
    return (
        f"COLLECT {{ MATCH (successor:{label} {{submission_uid: {rests_on_uid}}}) "
        f"WHERE successor.uid <> {entity_alias}.uid "
        "RETURN successor {.uid, .revision_number} "
        "ORDER BY datetime(successor.created_at) DESC, successor.uid DESC LIMIT 1 }[0]"
    )


def build_turn_in_standing(entity_alias: str, student_uid: str) -> str:
    """A revision's standing (``build_revision_standing``) for the student it is addressed to.

    Null unless the entity is a revised exercise and ``student_uid`` (an expression: a parameter
    or a property, anything else refused) is its ``student_uid``: the turn-in door asks the
    revision page's rule for its addressee alone, and anyone else's turn-in is the claim check's
    to refuse.
    """
    validate_identifier(entity_alias, context="entity alias")
    validate_expression(student_uid, context="student expression")
    return (
        f"CASE WHEN {entity_alias}.entity_type = '{EntityType.REVISED_EXERCISE.value}' "
        f"AND {entity_alias}.student_uid = {student_uid} "
        f"THEN {build_revision_standing(entity_alias)} END"
    )


def build_turn_in_refusal(entity_alias: str, standing_alias: str) -> str:
    """Why a revision's page offers its student no turn-in, as one ``TurnInRefusal`` value.

    ``student_turn_in``'s decision, in its order, from the reads the revision page makes: the
    revision names no exercise or its exercise has no title (``build_revision_exercise_title``:
    removed); a newer revision was sent on the entry its state rests on
    (``build_revision_successor``); its state is closed. Null when the page offers a turn-in
    (to do, or turned in with nothing newer), and when ``standing_alias`` — bound to
    ``build_turn_in_standing`` — is null.
    """
    validate_identifier(entity_alias, context="entity alias")
    validate_identifier(standing_alias, context="standing alias")
    a, standing = entity_alias, standing_alias
    removed = (
        f"coalesce({a}.original_exercise_uid, '') = '' "
        f"OR coalesce({build_revision_exercise_title(a)}, '') = ''"
    )
    newer = f"{build_revision_successor(a, f'{standing}.entry_uid')} IS NOT NULL"
    return (
        f"CASE WHEN {standing} IS NULL THEN null "
        f"WHEN {removed} THEN '{TurnInRefusal.EXERCISE_REMOVED.value}' "
        f"WHEN {newer} THEN '{TurnInRefusal.NEWER_REVISION_SENT.value}' "
        f"WHEN {standing}.state = '{REVISION_STATE_CLOSED}' "
        f"THEN '{TurnInRefusal.REVISION_CLOSED.value}' "
        "ELSE null END"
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
