"""Exercise-family backends: Exercise, RevisedExercise, EntryReport.

The three entities that drive the four-phase learning loop:
Exercise → UserEntry → EntryReport → RevisedExercise → …

PathStep is the curriculum anchor, linked via (PathStep)-[:HAS_EXERCISE]->(Exercise),
which the content-vault sync writes from the step's ``exercise_uids``.
"""

from __future__ import annotations

from typing import Any, cast
from uuid import uuid4

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from adapters.persistence.neo4j.query.cypher import (
    CURRICULUM_COMPOSITION_EDGES,
    build_search_visibility_clause,
)
from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import (
    SUPERSEDED_COPY,
    asks_teacher,
    exchange_authority,
    in_classroom,
    in_exchange,
    learner_turn_ins_subquery,
    lock_entry,
    superseded_copy_bindings,
)
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_standing,
    build_revision_state,
)
from adapters.persistence.neo4j.query.cypher.user_fragments import user_name
from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import RevisionBasis
from core.models.enums.metadata_enums import SearchVisibility
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.pipeline import Pipeline
from core.models.exercises.exercise import Exercise
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.relationship_names import RelationshipName
from core.models.report.entry_report import EntryReport
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import (
    CurriculumExerciseResult,
    EntryReportForOwner,
    ReportRevision,
    ReportTurnIn,
    RequiredKnowledgeResult,
    RevisionChainResult,
    RevisionStanding,
)
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Errors, Result


def _link_outcome(
    result: Result[list[Neo4jProperties]], *, resource: str, identifier: str
) -> Result[bool]:
    """Collapse a ``RETURN true as success`` link/unlink query into ``Result[bool]``.

    The MERGE edge writers all guard the same way: propagate a driver
    error, and treat "no rows" as "one of the endpoints (or the edge) was not
    there" — a not-found, not a silent success.

    Args:
        result: Raw query result from the MERGE/DELETE statement.
        resource: Human-readable name of what was missing (used in the error).
        identifier: ``"<from> -> <to>"`` pair naming the attempted link.
    """
    if result.is_error:
        return Result.fail(result)
    if not (result.value or []):
        return Result.fail(Errors.not_found(resource=resource, identifier=identifier))
    return Result.ok(True)


def _exercise_status_tail(*, order_by: str, limit_clause: str = "") -> str:
    """The shared status tail of the two ExerciseStatusRow queries.

    Every head that binds ``user`` (the learner) and ``exercise`` can append this
    to produce an ``ExerciseStatusRow``-compatible projection. The tail resolves,
    per exercise:

    - ``latest_sub`` — the learner's newest frozen turn-in (``FULFILLS_EXERCISE``
      edge; a turn-in against a revision carries it too), newest by ``created_at``,
      a tie broken by uid as the GradeBook line breaks it. Her turn-ins are read
      from whichever end holds fewer edges (``learner_turn_ins_subquery``), so a
      row reads no more than the smaller of what she owns and what the exercise
      holds from every learner;
    - ``latest_report`` — THAT turn-in's own newest report with an outcome, or none:
      never another turn-in's. The GradeBook line counts the same reports (a journal
      reflection carries no outcome), so the pill's rule reads what the line reads;
    - ``answering_revision`` — the newest revision answering that turn-in, through a
      report on it (``RESPONDS_TO_REPORT`` → ``REPORT_FOR``), a tie broken by uid;
    - ``latest_living`` — the newest vault living entry: an owned UserEntry whose
      ``fulfills_exercise_uid`` names the exercise but which carries NO
      ``FULFILLS_EXERCISE`` edge (the edge is exclusive to frozen turn-in copies,
      so property-without-edge is exactly the work-in-progress file).

    Args:
        order_by: Cypher expression for the final ORDER BY.
        limit_clause: ``"LIMIT $limit"`` or ``""``.
    """
    owns = RelationshipName.OWNS
    fulfills = RelationshipName.FULFILLS_EXERCISE
    entity = NeoLabel.ENTITY.value
    report_label = f"{entity}:{NeoLabel.ENTRY_REPORT.value}"
    revision_label = f"{entity}:{NeoLabel.REVISED_EXERCISE.value}"
    turn_ins = learner_turn_ins_subquery("user", "exercise", "sub", keep_row=True)
    return f"""
            {turn_ins}
            WITH user, exercise, sub
            ORDER BY datetime(sub.created_at) DESC, sub.uid
            WITH user, exercise, collect(sub)[0] AS latest_sub
            OPTIONAL MATCH (report:{report_label})-[:{RelationshipName.REPORT_FOR}]->(latest_sub)
            WHERE report.assessment_outcome IS NOT NULL
            WITH user, exercise, latest_sub, report
            ORDER BY datetime(report.created_at) DESC, report.uid DESC
            WITH user, exercise, latest_sub, collect(report)[0] AS latest_report
            OPTIONAL MATCH (answering:{revision_label})-[:{RelationshipName.RESPONDS_TO_REPORT}]->(:{report_label})-[:{RelationshipName.REPORT_FOR}]->(latest_sub)
            WITH user, exercise, latest_sub, latest_report, answering
            ORDER BY datetime(answering.created_at) DESC, answering.uid DESC
            WITH user, exercise, latest_sub, latest_report,
                 collect(answering)[0] AS answering_revision
            OPTIONAL MATCH (user)-[:{owns}]->(living:{entity} {{entity_type: 'user_entry'}})
            WHERE living.fulfills_exercise_uid = exercise.uid
              AND NOT (living)-[:{fulfills}]->(:{entity})
            WITH exercise, latest_sub, latest_report, answering_revision, living
            ORDER BY datetime(living.updated_at) DESC
            WITH exercise, latest_sub, latest_report, answering_revision,
                 collect(living)[0] AS latest_living
            RETURN exercise,
                   latest_sub.uid AS submission_uid,
                   latest_sub.status AS submission_status,
                   latest_sub IS NOT NULL AS has_submission,
                   latest_report.uid AS report_uid,
                   latest_report.assessment_outcome AS report_outcome,
                   latest_report IS NOT NULL AS has_report,
                   answering_revision.uid AS revision_uid,
                   latest_living.uid AS in_progress_uid,
                   latest_living IS NOT NULL AS has_in_progress
            ORDER BY {order_by}
            {limit_clause}
            """


class ExerciseBackend(UniversalNeo4jBackend[Exercise]):
    """
    Domain backend for Exercise entities.

    Extends UniversalNeo4jBackend[Exercise] with the exercise-specific reads:
    the knowledge an exercise requires, the student's exercise lists with their
    submission status, and the reverse lookups from a submission, a Ku or a
    PathStep — issued by ExerciseService — plus the teacher's per-exercise
    submission counts (``get_exercises_with_submission_counts``, read by
    TeacherReviewService). It writes no exercise: the content-vault sync is
    the one writer (ADR-091 S4).
    """

    async def get_required_knowledge(
        self, exercise_uid: str
    ) -> Result[list[RequiredKnowledgeResult]]:
        """
        Get all curriculum KUs required by an exercise.

        Args:
            exercise_uid: Exercise UID

        Returns:
            Result containing list of curriculum KU summaries
        """
        result = await self.execute_query(
            f"""
            MATCH (exercise:Entity {{uid: $exercise_uid, entity_type: 'exercise'}})
                  -[:{RelationshipName.REQUIRES_KNOWLEDGE}]->
                  (curriculum:Entity)
            RETURN curriculum.uid as uid,
                   curriculum.title as title,
                   curriculum.entity_type as entity_type,
                   curriculum.complexity as complexity,
                   curriculum.learning_level as learning_level
            ORDER BY curriculum.title
            """,
            {"exercise_uid": exercise_uid},
        )
        if result.is_error:
            return Result.fail(result)
        items: list[RequiredKnowledgeResult] = [
            cast("RequiredKnowledgeResult", dict(record)) for record in (result.value or [])
        ]
        return Result.ok(items)

    async def get_required_knowledge_for_user(
        self, exercise_uid: str, user_uid: UserUID
    ) -> Result[list[RequiredKnowledgeResult] | None]:
        """The Kus an exercise requires, read through the exercise's audience.

        One statement: the exercise is matched behind the domain's audience
        predicate (``build_search_visibility_clause`` with Exercise's PUBLIC
        declaration — the same composition as ``_CrudMixin.get_visible_to_user``),
        and its ``REQUIRES_KNOWLEDGE`` far ends ride along. The caller NAMED the
        exercise, so the publication gate is off, as on every by-UID read.

        ``None`` when the uid names no exercise. An exercise with no
        requirements answers an empty list.
        """
        visibility_scope = build_search_visibility_clause(
            SearchVisibility.PUBLIC,
            entity_alias="exercise",
            has_user=True,
            apply_publication_gate=False,
        )
        audience_where, scope_params = visibility_scope or ("true", {})
        result = await self.execute_query(
            f"""
            MATCH (exercise:Entity:Exercise {{uid: $exercise_uid}})
            WHERE {audience_where}
            OPTIONAL MATCH (exercise)-[:{RelationshipName.REQUIRES_KNOWLEDGE}]->(curriculum:Entity)
            WITH exercise, curriculum
            ORDER BY curriculum.title
            RETURN exercise.uid AS uid,
                   [c IN collect(curriculum) | c{{
                       .uid, .title, .entity_type, .complexity, .learning_level
                   }}] AS required
            """,
            {"exercise_uid": exercise_uid, "user_uid": user_uid, **scope_params},
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if not rows:
            return Result.ok(None)
        items: list[RequiredKnowledgeResult] = [
            cast("RequiredKnowledgeResult", dict(record)) for record in rows[0]["required"]
        ]
        return Result.ok(items)

    async def get_enrolled_ps_exercises_with_status(
        self, user_uid: UserUID, limit: int | None = None
    ) -> Result[list[Neo4jProperties]]:
        """Get the exercises hanging from the PathSteps the user is in progress on.

        Exercises are discovered via
        ``(user)-[:IN_PROGRESS]->(ps)-[:HAS_EXERCISE]->(exercise)`` and enriched
        with the learner's submission status (``ExerciseStatusRow`` shape).

        Args:
            user_uid: Student UID
            limit: Cap the number of returned records; ``None`` returns all

        Returns:
            Result containing enriched exercise records
        """
        tail = _exercise_status_tail(
            order_by="datetime(exercise.created_at) DESC",
            limit_clause="LIMIT $limit" if limit is not None else "",
        )
        return await self.execute_query(
            f"""
            MATCH (user:User {{uid: $user_uid}})-[:{RelationshipName.IN_PROGRESS}]->(ps:Entity)
            MATCH (ps)-[:{RelationshipName.HAS_EXERCISE}]->(exercise:Entity {{entity_type: 'exercise'}})
            WITH DISTINCT user, exercise
            {tail}
            """,
            {"user_uid": user_uid, "limit": limit},
        )

    async def get_ps_exercises_with_status(
        self, ps_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """Get exercises linked to a specific PathStep with submission/feedback status.

        Scoped version of get_enrolled_ps_exercises_with_status() — returns the same
        shape (compatible with ExerciseStatusRow) but for a single PathStep.

        A listing, so it composes the domain's audience predicate with the
        publication gate on (``build_search_visibility_clause``, PUBLIC): a
        draft-marked exercise is unlisted, as in search. The step is the
        caller's anchor and is not gated here, exactly as the step page that
        embeds this listing opens a step by uid.

        ``user`` is bound with OPTIONAL MATCH, not MATCH: the PathStep's exercises
        are listed even when the learner has no User node, exactly as before the
        shared tail was extracted (an absent ``user`` simply nulls every status
        field, since OPTIONAL MATCH from a null node yields nulls).
        """
        visibility_scope = build_search_visibility_clause(
            SearchVisibility.PUBLIC, entity_alias="exercise", has_user=True
        )
        audience_where, scope_params = visibility_scope or ("true", {})
        tail = _exercise_status_tail(order_by="exercise.title")
        return await self.execute_query(
            f"""
            MATCH (ps:Entity {{uid: $ps_uid}})-[:{RelationshipName.HAS_EXERCISE}]->(exercise:Entity {{entity_type: 'exercise'}})
            WHERE {audience_where}
            OPTIONAL MATCH (user:User {{uid: $user_uid}})
            {tail}
            """,
            {"ps_uid": ps_uid, "user_uid": user_uid, **scope_params},
        )

    async def get_exercises_for_curriculum(
        self, curriculum_uid: str, user_uid: UserUID
    ) -> Result[list[CurriculumExerciseResult]]:
        """The exercises requiring a curriculum Ku.

        A discovery listing — "what exercises practice this knowledge?" — so it
        composes the domain's audience predicate with the publication gate on
        (``build_search_visibility_clause``, PUBLIC): a draft-marked exercise is
        unlisted.

        Args:
            curriculum_uid: Curriculum KU UID
            user_uid: The requesting user

        Returns:
            Result containing exercise summary records
        """
        visibility_scope = build_search_visibility_clause(
            SearchVisibility.PUBLIC, entity_alias="exercise", has_user=True
        )
        audience_where, scope_params = visibility_scope or ("true", {})
        result = await self.execute_query(
            f"""
            MATCH (exercise:Entity {{entity_type: 'exercise'}})
                  -[:{RelationshipName.REQUIRES_KNOWLEDGE}]->
                  (curriculum:Entity {{uid: $curriculum_uid}})
            WHERE {audience_where}
            RETURN exercise.uid as uid,
                   exercise.title as title,
                   exercise.due_date as due_date,
                   exercise.status as status,
                   exercise.form_schema as form_schema
            ORDER BY datetime(exercise.created_at) DESC
            """,
            {"curriculum_uid": curriculum_uid, "user_uid": user_uid, **scope_params},
        )
        if result.is_error:
            return Result.fail(result)
        items: list[CurriculumExerciseResult] = [
            cast("CurriculumExerciseResult", dict(record)) for record in (result.value or [])
        ]
        return Result.ok(items)

    async def get_exercise_for_submission(
        self, submission_uid: str
    ) -> Result[Neo4jProperties | None]:
        """Get the exercise that a submission fulfills via FULFILLS_EXERCISE relationship.

        Args:
            submission_uid: Submission UID

        Returns:
            Result containing exercise summary dict or None if not linked
        """
        result = await self.execute_query(
            f"""
            MATCH (s:Entity {{uid: $uid}})-[:{RelationshipName.FULFILLS_EXERCISE}]->(ex:Entity:Exercise)
            RETURN ex.uid AS exercise_uid, ex.title AS exercise_title
            LIMIT 1
            """,
            {"uid": submission_uid},
        )
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok(None)
        return Result.ok(dict(records[0]))

    async def get_exercises_for_path_steps(
        self, ps_uids: list[str]
    ) -> Result[list[Neo4jProperties]]:
        """Get exercises associated with a list of PathStep UIDs.

        Traverses PathStep -[:CURRICULUM_COMPOSITION_EDGES]-> Ku <-[:REQUIRES_KNOWLEDGE]- Exercise
        to find exercises that practice knowledge from those PathSteps.

        Args:
            ps_uids: List of PathStep UIDs

        Returns:
            Result containing distinct exercise property dicts
        """
        if not ps_uids:
            return Result.ok([])

        result = await self.execute_query(
            f"""
            MATCH (ps:Entity:PathStep)-[:{CURRICULUM_COMPOSITION_EDGES}]->(ku:Entity)
                  <-[:{RelationshipName.REQUIRES_KNOWLEDGE}]-(ex:Entity {{entity_type: 'exercise'}})
            WHERE ps.uid IN $ps_uids
            RETURN DISTINCT ex.uid AS uid,
                   ex.title AS title,
                   ex.scope AS scope,
                   ex.description AS description,
                   ex.status AS status
            ORDER BY ex.title
            """,
            {"ps_uids": ps_uids},
        )
        if result.is_error:
            return Result.fail(result)
        items = [dict(record) for record in (result.value or [])]
        return Result.ok(items)

    # ========================================================================
    # TEACHER REVIEW OPERATIONS (migrated from TeacherReviewService)
    # ========================================================================

    async def get_exercises_with_submission_counts(
        self, teacher_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Get teacher's exercises with submission and reviewed counts.

        The teacher's exercises are the ones they teach: each exercise whose
        vault file names them (``REVIEWED_BY``, ADR-091 S3). A turn-in counts only when it asks the teacher for feedback
        (``asks_teacher``: an active group the teacher owns, or the teacher
        directly — ADR-088 §2-§3, §9) — a deactivated group's work is not
        pending anywhere.
        """
        query = f"""
        MATCH (user:User {{uid: $teacher_uid}})
        MATCH (exercise:Entity:Exercise)-[:{RelationshipName.REVIEWED_BY.value}]->(user)
        OPTIONAL MATCH (s:Entity:UserEntry)-[:{RelationshipName.FULFILLS_EXERCISE.value}]->(exercise)
          WHERE s.pipeline = $pipeline
            AND {asks_teacher("s", "user")}
        WITH exercise, count(DISTINCT s) AS total_count,
             count(DISTINCT CASE WHEN s.status = 'completed' THEN s.uid END) AS reviewed_count
        RETURN exercise.uid AS uid, exercise.title AS title,
               exercise.created_at AS created_at,
               total_count, reviewed_count,
               total_count - reviewed_count AS pending_count
        ORDER BY datetime(created_at) DESC
        """
        return await self.execute_query(
            query, {"teacher_uid": teacher_uid, "pipeline": Pipeline.TEACHER_REVIEW.value}
        )


class RevisedExerciseBackend(UniversalNeo4jBackend["RevisedExercise"]):
    """
    Domain backend for RevisedExercise entities.

    Provides the read Cypher for the four-phase learning loop; a revision is
    written only by ``EntryReportBackend.create_report_and_revised_exercise``,
    beside its report:
    - list_for_student           — Query revisions targeting a student
    - get_revision_chain         — Query all revisions of an original exercise

    Its faceted search (the `/search` page's Type) also matches the query text on
    the title of the exercise a revision revises, and reads each row's facts for
    its card: its state (to do, turned in or closed), and the names of the teacher
    who sent it and the student it is addressed to.
    """

    def _faceted_text_match(self, entity_alias: str) -> str | None:
        """The query text matches the title of the exercise the revision revises."""
        return (
            f"EXISTS {{ MATCH ({entity_alias})-[:{RelationshipName.REVISES_EXERCISE.value}]->"
            "(revised:Entity) WHERE toLower(revised.title) CONTAINS $query_text }"
        )

    def _faceted_row_facts(self, entity_alias: str) -> str | None:
        """Each revision row's card facts: ``revision_state``, ``owner_name``,
        ``addressee_name``.

        ``revision_state`` is the one rule's word for the revision — to do, turned in or
        closed (``build_revision_state``), the rule its Progress choices and the user
        context's pending revisions read too. A name is the user's display name, else
        their title; ``null`` when the user is gone.
        """
        return (
            f"{{revision_state: {build_revision_state(entity_alias)}, "
            f"owner_name: COLLECT {{ MATCH (owner:User {{uid: {entity_alias}.user_uid}}) "
            f"RETURN {user_name('owner')} }}[0], "
            f"addressee_name: COLLECT {{ MATCH (addressee:User {{uid: {entity_alias}.student_uid}}) "
            f"RETURN {user_name('addressee')} }}[0]}}"
        )

    @safe_backend_operation("get_revision_standing")
    async def get_revision_standing(self, uid: str) -> Result[RevisionStanding | None]:
        """What the revision page shows beside the revision, in one read; ``None`` for no node.

        Read after the audience read admitted the caller (``get_visible_to_user``), so it is
        not itself scoped. Its state and what that state rests on are the one rule's
        (``build_revision_standing``); for the entry it rests on, whether it asks the
        revision's owner (``asks_teacher``) and whether the queue's supersede rule holds for
        her (``SUPERSEDED_COPY``). The exercise's live title, else its last title — the
        answered entry's turn-in snapshot, else the newest in the student's exchange. The
        newest revision sent on the entry the state rests on (a revision's successor). Whether
        the exchange thread on the root exercise would open for the student (``in_exchange``)
        and for the owner (``exchange_authority`` and an entry that asks her).
        """
        rel = RelationshipName
        entry = "Entity:UserEntry"
        lineage = in_exchange("lineage_entry", "r.original_exercise_uid")
        query = f"""
        MATCH (r:Entity:RevisedExercise {{uid: $uid}})
        OPTIONAL MATCH (teacher:User {{uid: r.user_uid}})
        OPTIONAL MATCH (student:User {{uid: r.student_uid}})
        WITH r, teacher, student, {build_revision_standing("r")} AS standing
        OPTIONAL MATCH (rests_on:{entry} {{uid: standing.entry_uid}})
        WITH r, teacher, student, standing, rests_on, {superseded_copy_bindings("rests_on")}
        RETURN standing.state AS revision_state,
               standing.basis AS basis,
               CASE WHEN rests_on IS NULL THEN null ELSE {{
                   uid: rests_on.uid,
                   status: rests_on.status,
                   created_at: toString(rests_on.created_at),
                   asks_owner: coalesce({asks_teacher("rests_on", "teacher")}, false),
                   superseded: coalesce({SUPERSEDED_COPY}, false)
               }} END AS rests_on,
               COLLECT {{
                   MATCH (r)-[:{rel.REVISES_EXERCISE.value}]->(exercise:Entity) RETURN exercise.title
               }}[0] AS exercise_title,
               coalesce(
                   COLLECT {{
                       MATCH (answered:{entry} {{uid: r.submission_uid}})
                       RETURN answered.turn_in_exercise_title
                   }}[0],
                   COLLECT {{
                       MATCH (student)-[:{rel.OWNS.value}]->(lineage_entry:{entry})
                       WHERE {lineage} AND lineage_entry.turn_in_exercise_title IS NOT NULL
                       RETURN lineage_entry.turn_in_exercise_title
                       ORDER BY datetime(lineage_entry.created_at) DESC LIMIT 1
                   }}[0]
               ) AS last_title,
               {user_name("teacher")} AS owner_name,
               {user_name("student")} AS addressee_name,
               teacher.role AS owner_role,
               COLLECT {{
                   MATCH (successor:Entity:RevisedExercise {{submission_uid: rests_on.uid}})
                   WHERE successor.uid <> r.uid
                   RETURN successor {{.uid, .revision_number}}
                   ORDER BY datetime(successor.created_at) DESC, successor.uid DESC LIMIT 1
               }}[0] AS newer_revision,
               EXISTS {{
                   MATCH (student)-[:{rel.OWNS.value}]->(lineage_entry:{entry}) WHERE {lineage}
               }} AS student_exchange,
               coalesce({exchange_authority("teacher", "student")} AND EXISTS {{
                   MATCH (student)-[:{rel.OWNS.value}]->(lineage_entry:{entry})
                   WHERE {lineage} AND {asks_teacher("lineage_entry", "teacher")}
               }}, false) AS teacher_exchange
        """
        result = await self.execute_query(
            query, {"uid": uid, "pipeline": Pipeline.TEACHER_REVIEW.value}
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if not rows:
            return Result.ok(None)
        standing = dict(rows[0])
        # A basis the rule does not name is refused here (ValueError), never drawn as another.
        basis = standing["basis"]
        standing["basis"] = RevisionBasis(basis) if basis is not None else None
        return Result.ok(cast("RevisionStanding", standing))

    @safe_backend_operation("list_for_student")
    async def list_for_student(
        self, student_uid: str, teacher_uid: str | None = None
    ) -> Result[list[RevisedExercise]]:
        """List revised exercises targeting a specific student, newest first.

        Both branches start from the revisions addressed to the student (a seek on the
        ``RevisedExercise(student_uid)`` index). With a teacher, each of those is then kept
        only if the teacher owns it: the statement matches the revision alone and asks the
        ownership of each one, so its plan has no second place to start. Its cost follows the
        revisions addressed to the student, whoever sent them, never what the teacher owns. A
        pattern from the teacher's node to the revision would give the planner a second start:
        on a graph with many users who own little, it starts from the teacher and reads
        everything she owns.

        Args:
            student_uid: The student whose revisions to list
            teacher_uid: If provided, only return revisions owned by this teacher

        Returns:
            Result containing the matching RevisedExercise entities
        """
        if teacher_uid:
            query = f"""
            MATCH (re:RevisedExercise {{student_uid: $student_uid}})
            WHERE EXISTS {{ (:User {{uid: $teacher_uid}})-[:{RelationshipName.OWNS.value}]->(re) }}
            RETURN re
            ORDER BY datetime(re.created_at) DESC
            """
            params: dict[str, str] = {"student_uid": student_uid, "teacher_uid": teacher_uid}
        else:
            query = """
            MATCH (re:RevisedExercise {student_uid: $student_uid})
            RETURN re
            ORDER BY datetime(re.created_at) DESC
            """
            params = {"student_uid": student_uid}

        return self._to_revised_exercises(await self.execute_query(query, params))

    @staticmethod
    def _to_revised_exercises(
        # boundary: neo4j-node-row — mirrors execute_query's own
        # `Result[list[dict[str, Any]]]`. NOT `Neo4jProperties`: that type says the
        # row's values are scalars, and a `RETURN re` row's value is a graph Node.
        # Declaring it as scalars is the exact false declaration these two queries
        # used to carry (it is what made the model rebuild a type error), and it
        # does not compile here either — `dict(record["re"])` on a scalar union is
        # an arg-type error. A TypedDict `{re: Node}` names the shape honestly but
        # buys it with a `cast` at both call sites, since Result and list are each
        # invariant, so it would trade a checked heterogeneous value for two
        # unchecked assertions. The `Any` is genuinely heterogeneous; the value is
        # narrowed one line later by `from_neo4j_node`, which is where the real
        # contract lives.
        result: Result[list[dict[str, Any]]],
    ) -> Result[list[RevisedExercise]]:
        """Map ``RETURN re`` rows to entities the way every other read does.

        ``from_neo4j_node`` — the mapper ``get()`` uses — keeps declared fields
        only and rebuilds enums and datetimes, so a domain query and a by-UID
        read agree by construction. A constructor splat would reject the keys
        ``EmbeddingsBackend.store_embedding_metadata`` writes on every embedded
        node (``embedding_version``, ``embedding_text_hash``), dropping an
        embedded revision from its own listing.
        """
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                from_neo4j_node(dict(record["re"]), RevisedExercise)
                for record in (result.value or [])
            ]
        )

    async def get_revision_chain(
        self, exercise_uid: str, teacher_uid: str, student_uid: str | None = None
    ) -> Result[list[RevisionChainResult]]:
        """
        Get an exercise's revised exercises for the teacher's own classrooms.

        Scoped in Cypher to revisions whose target student is a MEMBER_OF an
        active Group the teacher OWNS — the teacher's own classrooms. It lists
        an exercise's revisions across students, beyond any one request, so a
        teacher reached only by a direct request (``SUBMITTED_TO_TEACHER``,
        ADR-088 §9) is not admitted here. (The revision *write* is gated on the
        entry's own feedback request — verify_entry_asks_teacher.) An out-of-classroom
        teacher gets an empty chain, indistinguishable from a nonexistent
        exercise.

        One student's chain is read from the student: held once to the
        teacher's classroom (``in_classroom``), then his revisions
        (``RevisedExercise(student_uid)``), each asked whether it revises the
        exercise, so it follows what that student holds, never the exercise's
        revisions to anyone else. The whole exercise's chain reads the
        exercise's revisions and asks the classroom for each one's student.

        Returns revisions ordered by student, then revision_number ascending.
        """
        revises = RelationshipName.REVISES_EXERCISE.value
        if student_uid is None:
            chain = f"""
            MATCH (re:Entity {{entity_type: $re_type}})
                  -[:{revises}]->
                  (ex:Entity {{uid: $exercise_uid, entity_type: $exercise_type}})
            WHERE re.student_uid <> $teacher_uid
              AND EXISTS {{
                  MATCH (:User {{uid: $teacher_uid}})-[:{RelationshipName.OWNS.value}]->(g:Group)
                        <-[:{RelationshipName.MEMBER_OF.value}]-(:User {{uid: re.student_uid}})
                  WHERE g.is_active = true
              }}"""
        else:
            chain = f"""
            MATCH (teacher:User {{uid: $teacher_uid}})
            MATCH (student:User {{uid: $student_uid}})
            WHERE student.uid <> teacher.uid AND {in_classroom("teacher", "student")}
            MATCH (re:Entity:RevisedExercise {{student_uid: student.uid}})
            WHERE EXISTS {{
                (re)-[:{revises}]->(:Entity {{uid: $exercise_uid, entity_type: $exercise_type}})
            }}"""
        result = await self.execute_query(
            f"""{chain}
            RETURN re.uid as uid,
                   re.title as title,
                   re.revision_number as revision_number,
                   re.student_uid as student_uid,
                   re.report_uid as report_uid,
                   re.status as status,
                   toString(re.created_at) as created_at
            ORDER BY re.student_uid ASC, re.revision_number ASC
            """,
            {
                "exercise_uid": exercise_uid,
                "teacher_uid": teacher_uid,
                "student_uid": student_uid,
                "re_type": EntityType.REVISED_EXERCISE.value,
                "exercise_type": EntityType.EXERCISE.value,
            },
        )
        if result.is_error:
            return Result.fail(result)
        items: list[RevisionChainResult] = [
            cast("RevisionChainResult", dict(record)) for record in (result.value or [])
        ]
        return Result.ok(items)

    async def get_for_teacher(
        self, teacher_uid: str, limit: int = 50
    ) -> Result[list[Neo4jProperties]]:
        """
        List all RevisedExercises created by a teacher, ordered by most recent.

        Traverses OWNS relationship from teacher to revised exercises for
        authoritative ownership lookup. Includes student and exercise context
        for teacher dashboard display.

        Args:
            teacher_uid: The teacher's user UID
            limit: Maximum records to return (default 50)

        Returns:
            Result containing revised exercise records with student/exercise context
        """
        return await self.execute_query(
            f"""
            MATCH (teacher:User {{uid: $teacher_uid}})-[:{RelationshipName.OWNS.value}]->(re:RevisedExercise)
            OPTIONAL MATCH (re)-[:{RelationshipName.REVISES_EXERCISE.value}]->(ex:Entity {{entity_type: 'exercise'}})
            RETURN re.uid AS uid,
                   re.title AS title,
                   re.revision_number AS revision_number,
                   re.student_uid AS student_uid,
                   re.report_uid AS report_uid,
                   re.status AS status,
                   re.created_at AS created_at,
                   ex.uid AS exercise_uid,
                   ex.title AS exercise_title
            ORDER BY datetime(re.created_at) DESC
            LIMIT $limit
            """,
            {"teacher_uid": teacher_uid, "limit": limit},
        )


class EntryReportBackend(UniversalNeo4jBackend[EntryReport]):
    """
    Domain backend for EntryReport entities.

    Provides typed relationship-specific reads for the four-phase learning loop.
    All reads assert both labels (``:Entity:EntryReport``) and return
    ``list[EntryReport]`` via ``from_neo4j_node``.

    Report *creation* works through ``create_report_node`` and ``create_report_and_revised_exercise``
    to ensure the EntryReport domain backend completely owns its own lifecycle.
    """

    async def create_report_node(self, params: dict[str, Any]) -> Result[list[Neo4jProperties]]:
        """Create EntryReport node owned by the student, link via REPORT_FOR, update submission.

        Canonical report-creation path for both teacher (HUMAN) and AI (LLM) reports.

        Params:
            report_uid: Submission UID to attach the report to
            report_entity_uid: UID for the new EntryReport node
            author_uid: UID of the human who authored the report — the teacher
                for HUMAN reports, ``None`` for LLM/AI reports (no human author,
                per the EntryReport contract).
            title_prefix: human lead-in for the report title (e.g. ``Feedback on``).
                The title is composed here, from the report's subject, at creation
                (C3, feedback-loop UX arc): ``{title_prefix} '{subject}'`` where
                the subject is the fulfilled exercise's title when the
                FULFILLS_EXERCISE edge exists, else the submission's own title —
                never a raw UID. Returned as ``report_title``.
            feedback, entity_type, completed_status, processor_type,
                assessment_outcome, now: standard report fields
            report_file_path: optional path to uploaded .md file (may be None)
            submission_status: new status to transition the submission to, or
                None to leave submission.status unchanged (AI reports pass None)
            allowed_from_statuses: list of current-status values permitted for
                the transition, or None to skip the guard (AI reports pass None)

        The student owns the report (``OWNS`` + ``user_uid``) and reads it as
        its owner; no share link is written for them (Submit & Share arc R3 —
        feedback lives in the GradeBook, never on the Shared page).

            reviewing_teacher_uid: the teacher writing the report, or absent/None
                for an AI report. When set, the statement refuses a copy that is
                superseded for that teacher (``SUPERSEDED_COPY``), read by this
                statement, so a newer copy filed before it runs wins whatever an
                earlier read saw.

        The submission's status is read under its write lock (``lock_entry``,
        taken at the statement's first write, after the reads of the student,
        the supersession guard and the title): of two reports sent at once for
        one submission, the second waits for the first to commit, reads the
        status it wrote, and is refused as a report sent after it is. The
        submission is matched twice because the second match is bound after
        the lock, so its status cannot be read before the lock is held. Every
        caller takes the lock, with or without a status to decide, so two AI or
        journal reports sent at once both write, one after the other.

        Returns no row, and writes nothing, when a guard refuses: the status
        guard, a superseded copy, or a submission no student owns (the caller
        already verified existence).
        """
        params = {
            "reviewing_teacher_uid": None,
            **params,
            "pipeline": Pipeline.TEACHER_REVIEW.value,
            "lock_token": uuid4().hex,
        }
        query = f"""
        MATCH (submission:Entity {{uid: $report_uid}})
        // The report is addressed to the student whose submission it answers:
        // a submission no student owns gets no row, and nothing below is written.
        MATCH (student:User)-[:{RelationshipName.OWNS.value}]->(submission)
        OPTIONAL MATCH (teacher:User {{uid: $reviewing_teacher_uid}})
        WITH submission, student, teacher, {superseded_copy_bindings("submission")}
        WHERE teacher IS NULL OR NOT {SUPERSEDED_COPY}

        // Subject for the composed title: the fulfilled exercise's live title
        // when the edge exists, else the turn-in snapshot's (the exercise may
        // be deleted), else the submission's own title (pattern comprehension —
        // never multiplies rows even if edges were ever duplicated).
        WITH submission, student,
             coalesce(
                 head([(submission)-[:{RelationshipName.FULFILLS_EXERCISE.value}]->(subject_ex:Entity)
                       WHERE subject_ex.title IS NOT NULL AND subject_ex.title <> ''
                       | subject_ex.title]),
                 submission.turn_in_exercise_title,
                 submission.title
             ) AS subject_title

        // The status is read once, under the submission's write lock, from the
        // submission matched again: `locked` is bound after the lock, so no
        // plan can read its status before the lock is held.
        {lock_entry("submission")}
        WITH submission, student, subject_title
        MATCH (locked:Entity {{uid: $report_uid}})
        WHERE $allowed_from_statuses IS NULL
           OR locked.status IN $allowed_from_statuses

        SET submission.updated_at = datetime($now)

        // Optional status transition (skip when $submission_status is null)
        FOREACH (_ IN CASE WHEN $submission_status IS NOT NULL THEN [1] ELSE [] END |
            SET submission.status = $submission_status
        )

        // Canonical feedback lives on the report node
        // Multi-label: :Entity for cross-domain queries, :EntryReport for
        // typed reads via EntryReportBackend (CLAUDE.md: multi-label writes invariant).
        CREATE (fb:Entity:EntryReport {{
            uid: $report_entity_uid,
            title: CASE WHEN subject_title IS NULL OR subject_title = ''
                        THEN $title_prefix
                        ELSE $title_prefix + " '" + subject_title + "'"
                   END,
            entity_type: $entity_type,
            user_uid: student.uid,
            author_uid: $author_uid,
            status: $completed_status,
            visibility: 'private',
            processor_type: $processor_type,
            assessment_outcome: $assessment_outcome,
            processed_content: $feedback,
            report_file_path: $report_file_path,
            created_by: $author_uid,
            created_at: datetime($now),
            updated_at: datetime($now)
        }})

        // The student owns the report; an LLM report has no author (author_uid null).
        CREATE (student)-[:{RelationshipName.OWNS.value}]->(fb)
        CREATE (fb)-[:{RelationshipName.REPORT_FOR.value}]->(submission)

        RETURN submission.uid as uid,
               submission.status as status,
               student.uid as student_uid,
               fb.uid as report_entity_uid,
               fb.title as report_title
        """
        return await self.execute_query(query, params)

    @safe_backend_operation("create_report_and_revised_exercise")
    async def create_report_and_revised_exercise(
        self, params: dict[str, Any], re_entity: RevisedExercise
    ) -> Result[list[Neo4jProperties]]:
        """Create EntryReport + RevisedExercise and set the submission's status, in one statement.

        ``re_entity`` is serialized to node properties here (``to_neo4j_node``),
        below the hexagonal boundary, and injected as the ``re_props`` param.

        Combines the two-phase revision request (create_report_node + RevisedExercise
        create with relationships) into a single Cypher statement: all of it is
        written or none of it.

        Params required:
            Phase 1 (EntryReport): report_uid (submission UID), report_entity_uid,
                author_uid, feedback, report_file_path, title_prefix (composed
                into ``{title_prefix} '{subject}'`` exactly as in
                ``create_report_node``), entity_type, submission_status,
                completed_status, processor_type, assessment_outcome,
                allowed_from_statuses, reviewing_teacher_uid (the statement refuses
                a copy superseded for that teacher — ``SUPERSEDED_COPY``, read by
                this statement), now
            Phase 2 (RevisedExercise): re_props (from to_neo4j_node), re_uid,
                original_exercise_uid

        The statement decides who may write: the submission must
        ``FULFILLS_EXERCISE`` ``original_exercise_uid``, and that exercise must
        name ``author_uid`` its teacher (``REVIEWED_BY``, ADR-091 N7, N8), and a
        student must own the submission — the report is theirs, the revision is
        shared with them. Any guard failing (status, supersession, exercise,
        teacher, student) returns no row and writes nothing.

        The submission's status is read under its write lock (``lock_entry``,
        taken at the statement's first write, after the reads of the exercise,
        the student, the supersession guard and the title): of two revision
        requests sent at once for one submission, the second waits for the
        first to commit, reads the status it wrote, and is refused as a request
        sent after it is, so one submission never takes two reports or two
        revisions from them. The submission is matched twice because the second
        match is bound after the lock, so its status cannot be read before the
        lock is held.
        """
        params = {
            **params,
            "pipeline": Pipeline.TEACHER_REVIEW.value,
            "re_props": to_neo4j_node(re_entity, RevisedExercise),
            "exercise_entity_type": EntityType.EXERCISE.value,
            "lock_token": uuid4().hex,
        }

        query = f"""
        // Phase 1: Match submission with status + supersession guards, create EntryReport
        MATCH (teacher:User {{uid: $reviewing_teacher_uid}})
        MATCH (submission:Entity {{uid: $report_uid}})
        // The work turns in against the exercise being revised, and that
        // exercise names the author its teacher (ADR-091 N7, N8).
        MATCH (orig_exercise:Entity {{uid: $original_exercise_uid, entity_type: $exercise_entity_type}})
              -[:{RelationshipName.REVIEWED_BY.value}]->(author:User {{uid: $author_uid}})
        WHERE EXISTS {{ (submission)-[:{RelationshipName.FULFILLS_EXERCISE.value}]->(orig_exercise) }}
        // The report and the revision are addressed to the submission's student:
        // a submission no student owns gets no row, and nothing below is written.
        MATCH (student:User)-[:{RelationshipName.OWNS.value}]->(submission)
        WITH submission, student, teacher, author, orig_exercise, {superseded_copy_bindings("submission")}
        WHERE NOT {SUPERSEDED_COPY}

        // Title subject: fulfilled exercise's title, else the turn-in
        // snapshot's, else the submission's own title (same composition rule
        // as create_report_node — C3).
        WITH submission, student, author, orig_exercise,
             coalesce(
                 head([(submission)-[:{RelationshipName.FULFILLS_EXERCISE.value}]->(subject_ex:Entity)
                       WHERE subject_ex.title IS NOT NULL AND subject_ex.title <> ''
                       | subject_ex.title]),
                 submission.turn_in_exercise_title,
                 submission.title
             ) AS subject_title

        // The status is read once, under the submission's write lock, from the
        // submission matched again: `locked` is bound after the lock, so no
        // plan can read its status before the lock is held.
        {lock_entry("submission")}
        WITH submission, student, author, orig_exercise, subject_title
        MATCH (locked:Entity {{uid: $report_uid}})
        WHERE locked.status IN $allowed_from_statuses

        SET submission.status = $submission_status,
            submission.updated_at = datetime($now)

        CREATE (fb:Entity:EntryReport {{
            uid: $report_entity_uid,
            title: CASE WHEN subject_title IS NULL OR subject_title = ''
                        THEN $title_prefix
                        ELSE $title_prefix + " '" + subject_title + "'"
                   END,
            entity_type: $entity_type,
            user_uid: student.uid,
            author_uid: $author_uid,
            status: $completed_status,
            visibility: 'private',
            processor_type: $processor_type,
            assessment_outcome: $assessment_outcome,
            processed_content: $feedback,
            report_file_path: $report_file_path,
            created_by: $author_uid,
            created_at: datetime($now),
            updated_at: datetime($now)
        }})
        CREATE (student)-[:{RelationshipName.OWNS.value}]->(fb)
        CREATE (fb)-[:{RelationshipName.REPORT_FOR.value}]->(submission)

        // Phase 2: Next per-(exercise, student) ordinal — max+1, so deleted or
        // legacy gap-numbered revisions can never mint a duplicate ordinal. Read
        // from the student's revisions, each asked whether it revises the exercise.
        WITH submission, student, orig_exercise, fb, author
        OPTIONAL MATCH (existing_re:Entity:RevisedExercise {{student_uid: student.uid}})
        WHERE EXISTS {{ (existing_re)-[:{RelationshipName.REVISES_EXERCISE.value}]->(orig_exercise) }}
        WITH submission, student, orig_exercise, fb, author,
             coalesce(max(existing_re.revision_number), 0) + 1 AS revision_number

        // Create RevisedExercise node; expected_modality from the original exercise
        CREATE (re:Entity:RevisedExercise $re_props)
        SET re.uid = $re_uid,
            re.revision_number = revision_number,
            re.submission_uid = submission.uid,
            re.student_uid = student.uid,
            re.title = 'Revision ' + toString(revision_number),
            re.expected_modality = orig_exercise.expected_modality,
            re.created_at = datetime($now),
            re.updated_at = datetime($now)

        // RevisedExercise relationships
        MERGE (author)-[:{RelationshipName.OWNS.value}]->(re)
        MERGE (re)-[:{RelationshipName.RESPONDS_TO_REPORT.value}]->(fb)
        MERGE (re)-[:{RelationshipName.REVISES_EXERCISE.value}]->(orig_exercise)

        // Auto-share RevisedExercise with student — the one SHARES_WITH the
        // learning loop writes (the student is not its owner; the teacher is).
        // re is freshly CREATEd in this tx, so no prior share can exist: CREATE,
        // not MERGE.
        WITH submission, student, fb, re, revision_number
        CREATE (student)-[:{RelationshipName.SHARES_WITH.value} {{
            shared_at: datetime($now), role: 'student'
        }}]->(re)

        RETURN submission.uid AS uid,
               submission.status AS status,
               student.uid AS student_uid,
               fb.uid AS report_entity_uid,
               re.uid AS revised_exercise_uid,
               revision_number
        """
        return await self.execute_query(query, params)

    async def get(self, uid: str) -> Result[EntryReport | None]:
        """Typed single-fetch for EntryReport by UID.

        Overrides ``UniversalNeo4jBackend.get`` to project ``subject_uid``
        from the REPORT_FOR edge so the hydrated EntryReport carries the
        submission UID it reports on. Returns ``Result.ok(None)`` when no
        node matches (same not-found-is-not-error contract as the parent).
        """
        cypher = f"""
            MATCH (n:EntryReport {{uid: $uid}})
            OPTIONAL MATCH (n)-[:{RelationshipName.REPORT_FOR.value}]->(sub:Entity)
            RETURN n{{.*, subject_uid: sub.uid}} AS n
        """
        try:
            records = await self._run_records(cypher, {"uid": uid})
            if not records:
                return Result.ok(None)
            entity = from_neo4j_node(records[0]["n"], self.entity_class)
            return Result.ok(entity)
        except Exception as e:  # safety-net: neo4j + mapping errors
            return Result.fail(Errors.database("get", f"Failed to fetch EntryReport: {e!s}"))

    async def get_for_owner(
        self, uid: str, user_uid: UserUID
    ) -> Result[EntryReportForOwner | None]:
        """One report, for its owner only, with what the report page names beside it.

        The OWNER_ONLY audience predicate that ``build_search_visibility_clause`` composes for
        every read (ADR-085) — ``n.user_uid = $user_uid``, the student the report was written
        for (the author owns an authorless report). A report is an owner read (ADR-088 §3): no
        share edge and no ``visibility`` value admits anyone else. Not-found and not-owned are
        the SAME outcome (``Result.ok(None)``), so a caller cannot tell "no such UID" from "not
        yours" — the 404-equivalent refusal of OWNERSHIP_VERIFICATION.md.

        Beside the report (``subject_uid`` projected from ``REPORT_FOR``, as ``get`` projects
        it): the name its author is shown by (``user_name``; ``None`` for an AI report, which
        has no author, and once the author's account is gone), the entry it answers (``None``
        once deleted), and the revision sent with it, reached through its ``RESPONDS_TO_REPORT``
        edge from this report — a seek on the report, never a scan of every revision.
        """
        visibility_scope = build_search_visibility_clause(
            SearchVisibility.OWNER_ONLY,
            entity_alias="n",
            has_user=True,
            apply_publication_gate=False,
        )
        owner_where, scope_params = visibility_scope or ("true", {})
        rel = RelationshipName
        cypher = f"""
            MATCH (n:EntryReport {{uid: $uid}})
            WHERE {owner_where}
            OPTIONAL MATCH (n)-[:{rel.REPORT_FOR.value}]->(sub:Entity)
            OPTIONAL MATCH (author:User {{uid: n.author_uid}})
            RETURN n{{.*, subject_uid: sub.uid}} AS n,
                   {user_name("author")} AS author_name,
                   CASE WHEN sub IS NULL THEN null ELSE {{
                       uid: sub.uid,
                       version: sub.turn_in_revision,
                       created_at: toString(sub.created_at)
                   }} END AS turn_in,
                   COLLECT {{
                       MATCH (revision:Entity:RevisedExercise)-[:{rel.RESPONDS_TO_REPORT.value}]->(n)
                       RETURN revision {{.uid, .revision_number, .original_exercise_uid}}
                       ORDER BY datetime(revision.created_at) DESC, revision.uid DESC LIMIT 1
                   }}[0] AS revision
        """
        try:
            records = await self._run_records(
                cypher, {"uid": uid, "user_uid": user_uid, **scope_params}
            )
            if not records:
                return Result.ok(None)
            row = records[0]
            turn_in = row["turn_in"]
            revision = row["revision"]
            return Result.ok(
                EntryReportForOwner(
                    report=from_neo4j_node(row["n"], self.entity_class),
                    author_name=row["author_name"],
                    turn_in=cast("ReportTurnIn", dict(turn_in)) if turn_in else None,
                    revision=cast("ReportRevision", dict(revision)) if revision else None,
                )
            )
        except Exception as e:  # safety-net: neo4j + mapping errors
            return Result.fail(
                Errors.database("get_for_owner", f"Failed to fetch EntryReport: {e!s}")
            )

    async def list_for_submission(self, submission_uid: str) -> Result[list[EntryReport]]:
        """Return all reports attached to a submission, as typed EntryReport
        instances, ordered by created_at ASC (oldest → newest review round).

        Replaces the former dict-returning get_report_for_submission (this
        backend) and the dict-returning UserEntryBackend.get_report_history.
        Typed all the way to the route handler — no TypedDict projection.
        """
        cypher = f"""
            MATCH (n:EntryReport)-[:{RelationshipName.REPORT_FOR.value}]->(:Entity {{uid: $submission_uid}})
            RETURN n{{.*, subject_uid: $submission_uid}} AS n
            ORDER BY datetime(n.created_at) ASC
        """
        try:
            records = await self._run_records(cypher, {"submission_uid": submission_uid})
            entities = [from_neo4j_node(record["n"], self.entity_class) for record in records]
            return Result.ok(entities)
        except Exception as e:  # safety-net: neo4j + mapping errors
            return Result.fail(
                Errors.database("list_for_submission", f"Failed to list reports: {e!s}")
            )

    async def get_reports_for_student_exercise(
        self, student_uid: str, exercise_uid: str
    ) -> Result[list[EntryReport]]:
        """All EntryReports for a student's submissions on a given exercise.

        Traverses: (Student)-[:OWNS]->(UserEntry)-[:FULFILLS_EXERCISE]->(Exercise)
                   (EntryReport)-[:REPORT_FOR]->(UserEntry)

        Returns typed EntryReport instances ordered by created_at DESC
        (newest-first — natural reading order for "most recent feedback").
        """
        cypher = f"""
            MATCH (student:User {{uid: $student_uid}})-[:{RelationshipName.OWNS.value}]->(sub:Entity)
            MATCH (sub)-[:{RelationshipName.FULFILLS_EXERCISE.value}]->(ex:Entity {{uid: $exercise_uid, entity_type: 'exercise'}})
            MATCH (n:EntryReport)-[:{RelationshipName.REPORT_FOR.value}]->(sub)
            RETURN n{{.*, subject_uid: sub.uid}} AS n
            ORDER BY datetime(n.created_at) DESC
        """
        try:
            records = await self._run_records(
                cypher, {"student_uid": student_uid, "exercise_uid": exercise_uid}
            )
            entities = [from_neo4j_node(record["n"], self.entity_class) for record in records]
            return Result.ok(entities)
        except Exception as e:  # safety-net: neo4j + mapping errors
            return Result.fail(
                Errors.database(
                    "get_reports_for_student_exercise",
                    f"Failed to list reports: {e!s}",
                )
            )

    async def get_reports_by_teacher(
        self, teacher_uid: str, limit: int = 50
    ) -> Result[list[EntryReport]]:
        """All EntryReports authored by a teacher, newest first.

        Filters on ``author_uid`` — the dedicated authorship field set at
        report creation time. ``user_uid`` on EntryReport always stores the
        student (access ownership); ``author_uid`` stores the teacher for
        HUMAN reports and is None for LLM/AI reports.

        Returns typed EntryReport instances.
        """
        cypher = f"""
            MATCH (n:EntryReport {{author_uid: $teacher_uid}})
            OPTIONAL MATCH (n)-[:{RelationshipName.REPORT_FOR.value}]->(sub:Entity)
            RETURN n{{.*, subject_uid: sub.uid}} AS n
            ORDER BY datetime(n.created_at) DESC
            LIMIT $limit
        """
        try:
            records = await self._run_records(cypher, {"teacher_uid": teacher_uid, "limit": limit})
            entities = [from_neo4j_node(record["n"], self.entity_class) for record in records]
            return Result.ok(entities)
        except Exception as e:  # safety-net: neo4j + mapping errors
            return Result.fail(
                Errors.database("get_reports_by_teacher", f"Failed to list reports: {e!s}")
            )

    async def get_linked_ku_and_student(self, submission_uid: str) -> Result[list[Neo4jProperties]]:
        """
        Get Ku UIDs and student UID linked to a submission via APPLIES_KNOWLEDGE.

        Used by mastery propagation after AI report generation.

        Returns:
            Records with ku_uid and student_uid fields
        """
        return await self.execute_query(
            f"""
            MATCH (submission:Entity {{uid: $submission_uid}})-[:{RelationshipName.APPLIES_KNOWLEDGE.value}]->(ku:Entity {{entity_type: 'ku'}})
            OPTIONAL MATCH (student:User)-[:{RelationshipName.OWNS.value}]->(submission)
            RETURN ku.uid AS ku_uid, student.uid AS student_uid
            """,
            {"submission_uid": submission_uid},
        )
