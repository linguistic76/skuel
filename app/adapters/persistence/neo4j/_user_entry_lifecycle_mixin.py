"""
UserEntry Lifecycle Mixin
=========================

Exercise entry processing, FULFILLS_EXERCISE linking, and revision-chain
queries.

Consolidated from the legacy ``_SubmissionLifecycleMixin`` into a single
standalone mixin (ADR-054).

Requires on concrete class:
    driver, label, logger, execute_query (from _SearchMixin)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import (
    learner_turn_ins_subquery,
)
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_successor,
    build_turn_in_refusal,
    build_turn_in_standing,
)
from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import TurnInRefusal
from core.models.exercises.revision_turn_in import turn_in_refusal_error
from core.models.relationship_names import RelationshipName
from core.models.type_hints import Neo4jProperties
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.enums.neo_labels import NeoLabel
    from core.models.user_entry.user_entry import UserEntry
    from core.ports.query_types import TurnInRefusalRow

_USER_ENTRY = EntityType.USER_ENTRY.value
# The turn-in owner's entries on the root exercise, the prior turn-ins whose revisions the
# writer reads under the root's lock.
_PRIOR_TURN_INS = learner_turn_ins_subquery(
    "turn_in_owner", "root", "prior", keep_row=True, entry_type_param="entry_type"
)
# Why the revision page offers the turn-in owner no turn-in against the target, else null:
# the page's own rule, asked for the revision's addressee alone (``build_turn_in_standing``).
_TURN_IN_STANDING = build_turn_in_standing("exercise", "$turn_in_owner_uid")
_TURN_IN_REFUSAL = build_turn_in_refusal("exercise", "turn_in_standing")


class _UserEntryLifecycleMixin:
    """Lifecycle operations for ``UserEntry``.

    See ``UserEntryBackend`` in ``backends/user_entry_backend.py`` for the
    composed class.
    """

    if TYPE_CHECKING:
        driver: AsyncDriver
        label: NeoLabel

        async def execute_query(
            self, query: str, params: dict[str, Any] | None = None
        ) -> Result[list[dict[str, Any]]]: ...

        async def _create_node(
            self,
            entity: UserEntry,
            operation: str,
            match_clause: str = "",
            extra_cypher: str = "",
            params: Neo4jProperties | None = None,
            failure_message: str | None = None,
        ) -> Result[UserEntry]: ...

    # ========================================================================
    # EXERCISE CONTEXT
    # ========================================================================

    async def get_exercise_context(self, exercise_uid: str) -> Result[list[Neo4jProperties]]:
        """Get the exercise's type, addressed student and revised original for submission processing.

        An exercise's teacher is not read here: it is its ``REVIEWED_BY`` user
        (ADR-091 S1, S3), resolved by the audience step.
        """
        query = """
        MATCH (exercise:Entity {uid: $exercise_uid})
        WHERE exercise.entity_type IN ['exercise', 'revised_exercise']
        OPTIONAL MATCH (exercise)-[:REVISES_EXERCISE]->(original:Entity {entity_type: 'exercise'})
        RETURN exercise.entity_type as exercise_entity_type,
               exercise.student_uid as student_uid,
               exercise.title as exercise_title,
               original.uid as original_exercise_uid
        """
        return await self.execute_query(query, {"exercise_uid": exercise_uid})

    # ========================================================================
    # OWNERSHIP
    # ========================================================================

    async def get_entry_owner(self, entry_uid: str) -> Result[list[Neo4jProperties]]:
        """Student UID who owns an entry, with the entry's turn-in snapshot title.

        ``turn_in_exercise_title`` is the root exercise's title as stamped at
        submission (null on an entry that is not a turn-in) — the one title
        every exchange reader keys on.
        """
        query = """
        MATCH (student:User)-[:OWNS]->(entry:Entity {uid: $entry_uid})
        RETURN student.uid as student_uid,
               entry.turn_in_exercise_title AS turn_in_exercise_title
        """
        return await self.execute_query(query, {"entry_uid": entry_uid})

    # ========================================================================
    # EXERCISE LINKING
    # ========================================================================

    @safe_backend_operation("create_with_exercise_link")
    async def create_with_exercise_link(
        self,
        entry: UserEntry,
        exercise_uid: str,
    ) -> Result[UserEntry]:
        """Create a ``UserEntry`` linked to an exercise, minting its revision.

        One statement writes the node, its owner edge and
        ``(:Entity:UserEntry)-[:FULFILLS_EXERCISE {revision}]->(:Exercise)`` —
        all of them or none. For a ``RevisedExercise`` target it additionally
        writes ``FULFILLS_REVISED_EXERCISE`` to the revision node while
        anchoring ``FULFILLS_EXERCISE`` on the root ``Exercise``.

        The revision is decided by the write: one more than the highest
        revision among the owner's entries already fulfilling the root, read
        under the root's write-lock, so two concurrent turn-ins of one
        (owner, exercise) pair never share an ordinal. It is the highest, not
        a count — a deleted entry leaves a gap, and a count would mint an
        ordinal a surviving entry already carries.

        The same statement stamps the turn-in snapshot on the entry —
        ``turn_in_exercise_uid`` = the root's uid (the ``REVISES_EXERCISE``
        original, else the revision's ``original_exercise_uid``, else the
        target itself), ``turn_in_exercise_title`` = that root's title at the
        time of the write, and ``turn_in_revision`` = the minted revision. The
        snapshot is the exchange key every GradeBook and thread read groups
        on; it outlives the exercise and its edges (Submit & Share arc R12).
        An entry handed in with an empty title is titled from the snapshot,
        "<root title> v<revision>"; a title the student typed is kept (the
        PR 7 ruling). The returned model carries the stamped values.

        A turn-in against a revision by the student it is addressed to is refused when its
        revision page offers that student none (``build_turn_in_refusal``): the exercise it
        revises is gone, a newer revision was sent on the turn-in its state rests on, or it
        is closed. The statement decides it under the root's lock, after the prior turn-ins
        are read, so a turn-in whose statement reads the answered entry after an approval
        committed is refused. An approval that commits while the turn-in is in flight is not
        read: the statement locks the root, not the answered entry (ADR-040 § Turning In
        Against a Revision, the tie). Nothing is written, and the refusal is a business error
        in the student's words (``turn_in_refusal_error``). Anyone else's turn-in is not asked: whether they
        may answer the target at all is the reference claim check's
        (``query_user_can_use_exercise``), which runs before this write.

        A target that is not an exercise is a not-found, and nothing is written.
        """
        fulfills = RelationshipName.FULFILLS_EXERCISE.value
        fulfills_revised = RelationshipName.FULFILLS_REVISED_EXERCISE.value
        # The SET takes the root's write-lock before the prior revisions are read,
        # and every clause after it runs under that lock: a concurrent turn-in on
        # the same root waits here and then reads this one's committed edge. The
        # prior turn-ins are read from whichever end holds fewer edges, the
        # owner's owned nodes or the root's turn-ins (``learner_turn_ins_subquery``,
        # its two degrees read once, after the lock); each one's revision is its
        # edge's, else its snapshot's. A unique token keeps the lock a real
        # property write; the sentinel is removed in the same statement.
        match_clause = f"""
        MATCH (exercise:Entity {{uid: $exercise_uid}})
        WHERE exercise.entity_type IN ['exercise', 'revised_exercise']
        OPTIONAL MATCH (exercise)-[:{RelationshipName.REVISES_EXERCISE.value}]->(original:Entity {{entity_type: 'exercise'}})
        WITH exercise, original, coalesce(original, exercise) AS root
        SET root.`_turn_in_lock` = $turn_in_lock
        WITH exercise, original, root
        OPTIONAL MATCH (turn_in_owner:User {{uid: $turn_in_owner_uid}})
        {_PRIOR_TURN_INS}
        WITH exercise, original, root,
             coalesce(max(coalesce(head([(prior)-[f:{fulfills}]->(root) | f.revision]), prior.turn_in_revision)), 0) + 1 AS revision
        REMOVE root.`_turn_in_lock`
        WITH exercise, original, revision, {_TURN_IN_STANDING} AS turn_in_standing
        WITH exercise, original, revision, {_TURN_IN_REFUSAL} AS refusal
        WHERE refusal IS NULL
        WITH exercise, original, revision
        """
        extra_cypher = f"""
        SET n.turn_in_exercise_uid = coalesce(original.uid, exercise.original_exercise_uid, exercise.uid),
            n.turn_in_exercise_title = coalesce(original.title, exercise.title),
            n.turn_in_revision = revision,
            n.title = CASE
              WHEN coalesce(n.title, '') = ''
              THEN coalesce(original.title, exercise.title, '') + ' v' + toString(revision)
              ELSE n.title
            END
        FOREACH (_ IN CASE WHEN original IS NOT NULL THEN [1] ELSE [] END |
          CREATE (n)-[:{fulfills} {{revision: revision}}]->(original)
          CREATE (n)-[:{fulfills_revised} {{revision: revision}}]->(exercise)
        )
        FOREACH (_ IN CASE WHEN original IS NULL THEN [1] ELSE [] END |
          CREATE (n)-[:{fulfills} {{revision: revision}}]->(exercise)
        )
        """
        created = await self._create_node(
            entry,
            "create_with_exercise_link",
            match_clause=match_clause,
            extra_cypher=extra_cypher,
            params={
                "exercise_uid": exercise_uid,
                "entry_type": _USER_ENTRY,
                "turn_in_owner_uid": entry.user_uid,
                "turn_in_lock": uuid4().hex,
            },
        )
        if created.is_ok:
            return created

        # Nothing was written. Name the refusal when the write refused it.
        refusal = await self.read_turn_in_refusal(exercise_uid, entry.user_uid)
        if refusal.is_ok and refusal.value is not None:
            return Result.fail(turn_in_refusal_error(refusal.value))

        # Name the missing exercise when that is why.
        exercise_check = await self.execute_query(
            """
            MATCH (exercise:Entity {uid: $exercise_uid})
            WHERE exercise.entity_type IN ['exercise', 'revised_exercise']
            RETURN exercise.uid AS uid
            """,
            {"exercise_uid": exercise_uid},
        )
        if exercise_check.is_ok and not exercise_check.value:
            return Result.fail(Errors.not_found(resource="Exercise", identifier=exercise_uid))
        return created

    @safe_backend_operation("read_turn_in_refusal")
    async def read_turn_in_refusal(
        self, exercise_uid: str, student_uid: str
    ) -> Result[TurnInRefusalRow | None]:
        """Why the turn-in writer would refuse ``student_uid`` a turn-in against the target.

        The same rule the writer decides under its lock (``build_turn_in_refusal``), read
        without one: it names a refusal, it never admits a turn-in. ``None`` when the target is
        not a revision addressed to ``student_uid``, or when its revision page offers that
        student a turn-in. A newer revision sent is named as the revision page's successor read
        names it (``build_revision_successor``).
        """
        result = await self.execute_query(
            f"""
            MATCH (exercise:Entity {{uid: $exercise_uid}})
            WITH exercise, {_TURN_IN_STANDING} AS turn_in_standing
            WITH exercise, turn_in_standing, {_TURN_IN_REFUSAL} AS refusal
            WHERE refusal IS NOT NULL
            RETURN refusal,
                   CASE WHEN refusal = $newer_revision_sent
                        THEN {build_revision_successor("exercise", "turn_in_standing.entry_uid")}
                   END AS newer_revision
            """,
            {
                "exercise_uid": exercise_uid,
                "turn_in_owner_uid": student_uid,
                "newer_revision_sent": TurnInRefusal.NEWER_REVISION_SENT.value,
            },
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if not rows:
            return Result.ok(None)
        row = rows[0]
        # A refusal the rule does not name is refused here (ValueError), never answered as another.
        return Result.ok(
            {"refusal": TurnInRefusal(row["refusal"]), "newer_revision": row["newer_revision"]}
        )
