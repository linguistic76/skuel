"""
Learning-loop Cypher fragments — who a feedback request asks, and the derived review standing of a UserEntry.

The teacher-side gates are three predicates, each composed, never restated:
``asks_teacher`` (an entry asks a teacher — a group request or a direct one,
ADR-088 §2, §9) with its enumerating twin ``feedback_requests_subquery``, and
``in_classroom`` (the student-level gate). ``SUPERSEDED_COPY`` is the queue's
one supersede rule. ``lock_entry`` is the review writers' one lock: the entry's
write lock, taken before the statement reads the entry's status.
``learner_turn_ins_subquery`` is the one read of a learner's turn-ins on one
exercise, entered from whichever end holds fewer edges.

The "reviewed" badges are derived, never stored (ADR-088 §1, Submit & Share arc
R2): an entry is *reviewed* when a report with an ``assessment_outcome``
stands on it, and *revised after feedback* when an earlier entry in the same
exchange — same owner, same ``turn_in_exercise_uid`` — carries such a report
older than this entry. One subquery authors both columns, and every reader
that badges an entry composes it: the two Shared-page list statements, the
GradeBook summaries statement (on the exchange's latest entry) and the
recipient card's one-entry read. A copy of the predicate is a second
derivation that drifts — compose, never restate.

Timestamp shapes differ by writer: ``UserEntry.created_at`` is an ISO string
(the mapper's ``isoformat()``), ``EntryReport.created_at`` a native
``datetime($now)``. A raw ``<`` between them is NULL — a never-matching
predicate — so the entry side is parsed with ``datetime()`` (which accepts a
string or a temporal alike). Both writers stamp aware UTC, and a stamp stored
without an offset is read in the server's default zone, UTC.
"""

from __future__ import annotations

from core.models.enums.neo_labels import NeoLabel
from core.models.exercises.revised_exercise import ANSWER_APPROVED_AT
from core.models.relationship_names import RelationshipName

from ._helpers import validate_expression, validate_identifier


def build_review_standing_subquery(entity_alias: str = "entity") -> str:
    """The ``CALL`` block deriving ``reviewed_by`` and ``revised_after_feedback`` for one entry.

    Composed after the statement has bound ``entity_alias`` to a UserEntry
    node; it introduces the two columns and no parameter. ``reviewed_by`` is
    the ``processor_type`` of the newest outcome-bearing report on the entry
    (NULL when none); ``revised_after_feedback`` is true when an earlier
    entry of the same owner in the same exchange has such a report older than
    this entry. An entry that is not a turn-in (no snapshot) is never
    "revised after feedback".
    """
    validate_identifier(entity_alias, context="entity alias")
    entity = NeoLabel.ENTITY.value
    report = f"{entity}:{NeoLabel.ENTRY_REPORT.value}"
    entry = f"{entity}:{NeoLabel.USER_ENTRY.value}"
    report_for = RelationshipName.REPORT_FOR.value
    a = entity_alias
    return f"""CALL ({a}) {{
        OPTIONAL MATCH (latest_report:{report})-[:{report_for}]->({a})
            WHERE latest_report.assessment_outcome IS NOT NULL
        WITH latest_report,
             {a}.uid AS self_uid,
             {a}.user_uid AS self_owner_uid,
             {a}.turn_in_exercise_uid AS self_exchange_uid,
             {a}.created_at AS self_created_at
        ORDER BY datetime(latest_report.created_at) DESC
        LIMIT 1
        RETURN latest_report.processor_type AS reviewed_by,
               EXISTS {{
                   MATCH (prior:{entry})<-[:{report_for}]-(prior_report:{report})
                   WHERE self_exchange_uid IS NOT NULL
                     AND prior.uid <> self_uid
                     AND prior.user_uid = self_owner_uid
                     AND prior.turn_in_exercise_uid = self_exchange_uid
                     AND prior_report.assessment_outcome IS NOT NULL
                     AND prior_report.created_at < datetime(self_created_at)
               }} AS revised_after_feedback
    }}"""


__all__ = [
    "asks_teacher",
    "build_review_standing_subquery",
    "exchange_authority",
    "feedback_requests_subquery",
    "in_classroom",
    "in_exchange",
    "learner_turn_ins_subquery",
]


_OWNS = RelationshipName.OWNS.value
_SUBMITTED_TO_GROUP = RelationshipName.SUBMITTED_TO_GROUP.value
_SUBMITTED_TO_TEACHER = RelationshipName.SUBMITTED_TO_TEACHER.value
_FULFILLS_EXERCISE = RelationshipName.FULFILLS_EXERCISE.value
_MEMBER_OF = RelationshipName.MEMBER_OF.value
_GROUP = NeoLabel.GROUP.value


def asks_teacher(entry_alias: str, teacher_alias: str) -> str:
    """THE feedback-request predicate: does this entry ask this teacher for feedback?

    True when the entry was submitted to an ACTIVE group the teacher ``OWNS``
    (``SUBMITTED_TO_GROUP``), or submitted to the teacher directly
    (``SUBMITTED_TO_TEACHER`` — ADR-088 §9). Every teacher-side reader and writer
    of a feedback request composes this one predicate — the review queue, the
    review detail, the review writes' authority, the exercise and student lists
    and the supersede rule — so a teacher reads and acts on exactly the requests
    sent to them, whichever of the two targets carried it. Both aliases must be
    bound by the caller; a share (``SHARED_WITH_GROUP``) never satisfies it.
    """
    validate_identifier(entry_alias, context="entry alias")
    validate_identifier(teacher_alias, context="teacher alias")
    return (
        f"(EXISTS {{ MATCH ({entry_alias})-[:{_SUBMITTED_TO_GROUP}]->"
        f"(:{_GROUP} {{is_active: true}})<-[:{_OWNS}]-({teacher_alias}) }}"
        f" OR EXISTS {{ MATCH ({entry_alias})-[:{_SUBMITTED_TO_TEACHER}]->({teacher_alias}) }})"
    )


def in_classroom(teacher_alias: str, student_alias: str) -> str:
    """THE classroom predicate: does the teacher own an active group the student is a member of?

    The student-level authority — "is this my student" — behind the student
    page, its knowledge tab and the students list. A feedback request filed to
    a teacher directly (``SUBMITTED_TO_TEACHER``) never satisfies it: that
    teacher reads the requests sent to them, not the student (ADR-088 §9).
    Both aliases must be bound by the caller.
    """
    validate_identifier(teacher_alias, context="teacher alias")
    validate_identifier(student_alias, context="student alias")
    return (
        f"EXISTS {{ MATCH ({teacher_alias})-[:{_OWNS}]->(classroom:{_GROUP})"
        f"<-[:{_MEMBER_OF}]-({student_alias}) WHERE classroom.is_active = true }}"
    )


def exchange_authority(teacher_alias: str, student_alias: str) -> str:
    """THE exchange gate: may this teacher open this student's exchange threads?

    The student is in the teacher's classroom (``in_classroom``), or filed a feedback request
    with the teacher directly (``SUBMITTED_TO_TEACHER``, ADR-088 §9) — and is not the teacher.
    The thread a teacher opens is then scoped to the entries that ask her (``asks_teacher``).
    Composed by the gate's own read (``verify_teacher_exchange_authority``) and by the revision
    page's standing read, which draws the exchange link only where the thread would open. Both
    aliases must be bound by the caller.

    Whether the student filed with the teacher directly is read from the student's own entries,
    each asked whether it went to the teacher: the question costs what the student owns, never
    what other students filed with her. It costs the most for a student who owns many entries
    and filed none of them with this teacher, every one of which it reads.
    """
    validate_identifier(teacher_alias, context="teacher alias")
    validate_identifier(student_alias, context="student alias")
    t, s = teacher_alias, student_alias
    entry = f"{NeoLabel.ENTITY.value}:{NeoLabel.USER_ENTRY.value}"
    filed_directly = (
        f"EXISTS {{ MATCH ({s})-[:{_OWNS}]->(filed:{entry})"
        f" WHERE EXISTS {{ (filed)-[:{_SUBMITTED_TO_TEACHER}]->({t}) }} }}"
    )
    return f"({s}.uid <> {t}.uid AND ({in_classroom(t, s)} OR {filed_directly}))"


def in_exchange(entry_alias: str, exercise_expr: str) -> str:
    """THE exchange membership predicate: is this entry in the exchange on this root exercise?

    An exchange is keyed by its entries' turn-in snapshot (``turn_in_exercise_uid``), the key
    every turn-in carries whether it was filed against the exercise or against a revision of
    it, so an exchange outlives its exercise. ``exercise_expr`` is a parameter (``$name``) or a
    property (``alias.property``). Composed by the exchange thread's read and by the revision
    page's standing read.
    """
    validate_identifier(entry_alias, context="entry alias")
    validate_expression(exercise_expr, context="exercise expression")
    return f"{entry_alias}.turn_in_exercise_uid = {exercise_expr}"


def feedback_requests_subquery(teacher_alias: str, entry_alias: str) -> str:
    """The ``CALL`` block enumerating every UserEntry that asks the bound teacher for feedback.

    The enumerating twin of ``asks_teacher``: one row per entry submitted to an
    active group the teacher ``OWNS`` or submitted to the teacher directly, each
    entry once (``UNION`` deduplicates an entry that reached the teacher both
    ways). Composed after the statement binds ``teacher_alias``; introduces
    ``entry_alias``. A teacher with no requests yields no rows — wrap it in an
    aggregating subquery where the statement must keep its row.
    """
    validate_identifier(teacher_alias, context="teacher alias")
    validate_identifier(entry_alias, context="entry alias")
    entry = f"{NeoLabel.ENTITY.value}:{NeoLabel.USER_ENTRY.value}"
    t, e = teacher_alias, entry_alias
    return f"""CALL ({t}) {{
        MATCH ({t})-[:{_OWNS}]->(:{_GROUP} {{is_active: true}})<-[:{_SUBMITTED_TO_GROUP}]-({e}:{entry})
        RETURN {e}
      UNION
        MATCH ({e}:{entry})-[:{_SUBMITTED_TO_TEACHER}]->({t})
        RETURN {e}
    }}"""


_EDGE_REVISION = (
    f"coalesce(head([(newer)-[nr:{_FULFILLS_EXERCISE}]->(:Entity:Exercise) | nr.revision]), 0)"
)
_NEWER_BY_EDGE = (
    f"({_EDGE_REVISION} > copy_revision OR ({_EDGE_REVISION} = copy_revision"
    " AND datetime(newer.created_at) > datetime(copy_created_at)))"
)
_NEWER_BY_TIME = "datetime(newer.created_at) > datetime(copy_created_at)"


def _newer_sibling(key: str, key_value: str, newer: str, *, from_copy_revision: bool) -> str:
    """One read of the student's siblings that share ``key`` with the copy, the rule asked of each.

    Composed only by ``SUPERSEDED_COPY``, whose three reads differ in the key, in where the
    read starts (``from_copy_revision``: at the copy's own revision) and in what "newer" means.
    """
    from_copy = (
        "\n          AND newer.turn_in_revision >= copy_revision" if from_copy_revision else ""
    )
    index_keys = ", ".join(["user_uid", key, *(["turn_in_revision"] if from_copy_revision else [])])
    return f"""EXISTS {{
        MATCH (newer:Entity:UserEntry {{user_uid: student.uid, {key}: {key_value}}})
        USING INDEX SEEK newer:UserEntry({index_keys})
        WHERE newer.uid <> copy_uid{from_copy}
          AND newer.pipeline = $pipeline
          AND EXISTS {{ (student)-[:{_OWNS}]->(newer) }}
          AND {asks_teacher("newer", "teacher")}
          AND {newer}
    }}"""


_LINEAGE_FROM_COPY = _newer_sibling(
    "turn_in_exercise_uid", "copy_lineage", _NEWER_BY_EDGE, from_copy_revision=True
)
_WHOLE_LINEAGE = _newer_sibling(
    "turn_in_exercise_uid", "copy_lineage", _NEWER_BY_EDGE, from_copy_revision=False
)
_NOTE_LINEAGE = _newer_sibling(
    "submitted_from_uid", "copy_note", _NEWER_BY_TIME, from_copy_revision=False
)


# THE supersede rule for pending feedback requests — one predicate, read by the
# review queue, its dashboard badge twin, the students summary and the teacher
# detail, and held by the review writers themselves (their write statements refuse a
# superseded copy), so no surface disagrees on what awaits review.
#
# A copy is superseded by a newer sibling the SAME teacher can see (a
# ``teacher_review`` entry of the same student that asks this teacher for
# feedback — ``asks_teacher``), in either of two lineages:
#
#   * the exercise lineage — the same turn-in snapshot ``turn_in_exercise_uid``
#     (the key that outlives the exercise, Submit & Share arc R12), newer by the
#     ``FULFILLS_EXERCISE`` edge revision where the edge still exists, else by
#     ``created_at``;
#   * the note lineage — frozen copies filed from the same vault note
#     (``submitted_from_uid``, R9), newer by ``created_at``.
#
# Whatever the newer copy's status (a reviewed rev 2 retires a pending rev 1).
# Siblings the teacher cannot see never supersede: a PRIVATE ``llm_summary``
# entry, a copy sent only to another teacher's group, one locked in a group this
# teacher deactivated. An entry in neither lineage always passes through.
#
# The caller binds, in a WITH before the predicate: ``teacher``, ``student``
# (the entry's owner), ``copy_uid``, ``copy_lineage`` (the entry's
# ``turn_in_exercise_uid``), ``copy_note`` (its ``submitted_from_uid``),
# ``copy_revision`` (its edge revision, 0 without one) and ``copy_created_at``.
#
# What it reads: the student's copies in the copy's own lineage, never every
# node he owns. Each of its three reads seeks the siblings by the owner's uid and
# the lineage key, and names the composite it seeks (``USING INDEX SEEK``:
# ``user_entry_user_lineage_revision_idx``, ``user_entry_user_lineage_idx``,
# ``user_entry_user_note_idx``), because while a composite holds few entries the
# planner would otherwise scan it whole for every row; each sibling found is
# held to the student's ``OWNS`` edge, read between the two bound nodes, before
# the rule is asked of it. A server without those indexes answers the same
# verdicts, reading more, and says nothing (a hint inside an ``EXISTS`` that
# names no index draws no notification), so two tests hold the hints to an
# index: ``test_supersede_index_declarations.py`` (each hint names a declared
# index) and the plan pin in ``test_student_page_queue_reads_cost.py`` (each
# read seeks its composite). On the exercise lineage the first read starts at
# the copy's own revision (``turn_in_revision``, which the turn-in writer sets to
# the edge's revision), so the first sibling it reads past the copy is the next
# hand-in; only when that read finds no newer sibling does the second read the
# whole lineage, which finds a sibling that carries the lineage key and no
# ``turn_in_revision``.
# Both reads ask the whole rule of every sibling they read: the first decides
# where to look first, never what supersedes what.
#
# It rests on ``user_uid`` naming the entry's one ``OWNS`` owner (ADR-086), which
# every door that writes a UserEntry keeps. An entry the student owns whose
# ``user_uid`` names someone else is not found as a sibling; an entry whose
# ``user_uid`` names the student but which someone else owns is found and then
# refused by the ``OWNS`` check.
SUPERSEDED_COPY = (
    f"((copy_lineage IS NOT NULL AND ({_LINEAGE_FROM_COPY} OR {_WHOLE_LINEAGE}))"
    f"\n    OR (copy_note IS NOT NULL AND {_NOTE_LINEAGE}))"
)


def learner_turn_ins_subquery(
    learner_alias: str,
    exercise_alias: str,
    turn_in_alias: str,
    *,
    keep_row: bool,
    entry_type_param: str | None = None,
) -> str:
    """The ``CALL`` block yielding the learner's turn-ins on the exercise, read from the smaller end.

    A turn-in is a node the learner ``OWNS`` with a ``FULFILLS_EXERCISE`` edge to the
    exercise; one row per pair of those two edges, as the one pattern from the learner to
    the exercise yields them. Both ends are bound, so the block enters from the end that
    holds fewer edges of its kind: the learner's owned nodes when she owns no more nodes
    than the exercise holds turn-ins (every learner's), else the exercise's turn-ins. Each
    arm is a subquery that imports its own end only, so its plan starts where it is
    written; the other edge is then checked between two bound nodes. Two degree reads,
    taken once and bound before either arm runs, decide the arm: one choice, so exactly
    one arm runs even when a write landing during the read moves one count past the
    other (read once per arm, they could see such a write between them and run both
    arms or neither). Where the planner would enter the one pattern from the cheaper end
    anyway the block costs a few db hits more (2 or 3 per exercise row in the status
    rows, 3 to 7 in the count), and it never reads more than the smaller end holds:
    with the learner's own count fixed, it reads other learners' turn-ins only until
    they outnumber her owned nodes, and then no more of them.

    Composed after the statement binds ``learner_alias`` (may be null: no row then) and
    ``exercise_alias``; introduces ``turn_in_alias``. ``keep_row`` composes ``OPTIONAL
    CALL``, which keeps the statement's row with a null turn-in when there is none;
    ``entry_type_param`` names a parameter the turn-in's ``entity_type`` must equal.
    Composed by the exercise status rows (``_exercise_status_tail``), by the learner's
    turn-in count and first turn-in on an exercise (``_UserEntryCrudMixin``), and by the
    turn-in writer's read of the prior revisions, under the root's lock
    (``_UserEntryLifecycleMixin.create_with_exercise_link``).
    """
    validate_identifier(learner_alias, context="learner alias")
    validate_identifier(exercise_alias, context="exercise alias")
    validate_identifier(turn_in_alias, context="turn-in alias")
    if entry_type_param is not None:
        validate_identifier(entry_type_param, context="entry type parameter")
    entity = NeoLabel.ENTITY.value
    learner, exercise, turn_in = learner_alias, exercise_alias, turn_in_alias
    owned_kind = (
        "" if entry_type_param is None else f" WHERE owned.entity_type = ${entry_type_param}"
    )
    handed_kind = (
        "" if entry_type_param is None else f" WHERE handed.entity_type = ${entry_type_param}"
    )
    call = "OPTIONAL CALL" if keep_row else "CALL"
    near = f"from_{learner}"
    return f"""{call} ({learner}, {exercise}) {{
        WITH {learner}, {exercise}, {learner} IS NOT NULL AND COUNT {{ ({learner})-[:{_OWNS}]->() }} <= COUNT {{ ({exercise})<-[:{_FULFILLS_EXERCISE}]-() }} AS {near}
        CALL ({learner}, {exercise}, {near}) {{
            WITH {learner}, {exercise}, {near}
            WHERE {near}
            CALL ({learner}) {{ MATCH ({learner})-[:{_OWNS}]->(owned:{entity}){owned_kind} RETURN owned }}
            MATCH (owned)-[:{_FULFILLS_EXERCISE}]->({exercise})
            RETURN owned AS {turn_in}
          UNION ALL
            WITH {learner}, {exercise}, {near}
            WHERE {learner} IS NOT NULL AND NOT {near}
            CALL ({exercise}) {{ MATCH ({exercise})<-[:{_FULFILLS_EXERCISE}]-(handed:{entity}){handed_kind} RETURN handed }}
            MATCH ({learner})-[:{_OWNS}]->(handed)
            RETURN handed AS {turn_in}
        }}
        RETURN {turn_in}
    }}"""


def lock_entry(entry_alias: str) -> str:
    """Take the entry's write lock, so the statement reads the entry's status under it.

    Composed at the statement's first write, after its reads of other nodes, and
    followed by a ``WITH`` and a second match of the entry by uid, whose status
    the statement then reads: the second match is bound after the lock, so no
    plan can read its status before the lock is held. Of two writes sent at once
    for one entry, the second waits here until the first commits, then reads
    what the first committed and is refused as a second write sent after it is.
    The reads stay before the lock because the lock is held until the statement
    commits, and a student's share, unshare or delete of the same entry takes
    the entry's locks in the other order: the longer a review writer holds the
    entry before it writes the entry's first edge, the more often the two
    deadlock.

    The sentinel is the status primitive's (``_sg_lock``, ADR-087 Decision 3):
    set to a unique token, so the write is never elided as a same-value set, and
    removed in the same clause, so nothing of it is stored whatever the
    statement then decides. The caller binds ``$lock_token`` (``uuid4().hex``
    per call).

    The lock covers what is read of the entry after it. The reads before it are
    not under it: the supersession guard (``SUPERSEDED_COPY``) reads the
    student's other copies in the entry's lineage, and a newer copy committed
    after that read is not seen.
    """
    validate_identifier(entry_alias)
    return f"SET {entry_alias}.`_sg_lock` = $lock_token REMOVE {entry_alias}.`_sg_lock`"


def stamp_answering_revisions(entry_alias: str) -> str:
    """Stamp each revision that answers the entry as approved, as one ``CALL`` block.

    Every revised exercise whose ``submission_uid`` names the entry gets
    ``answer_approved_at = datetime($now)`` (the caller binds ``$now``, the instant it writes
    as the entry's ``updated_at``). The revision's state rule reads the stamp as closed
    (``build_revision_state``), so a revision stays closed once the entry it answers is
    deleted. Composed by the approval after it sets the entry's status, under the entry's
    lock (``lock_entry``): the entry is locked first, then each revision answering it
    (``approve_and_get_linked_kus`` names the statements that lock the two). The block
    returns nothing, so the row it is called on passes through, whether or not a revision
    answers the entry.
    """
    validate_identifier(entry_alias)
    revision = f"{NeoLabel.ENTITY.value}:{NeoLabel.REVISED_EXERCISE.value}"
    return (
        f"CALL ({entry_alias}) {{ "
        f"MATCH (answering:{revision} {{submission_uid: {entry_alias}.uid}}) "
        f"SET answering.{ANSWER_APPROVED_AT} = datetime($now) }}"
    )


def superseded_copy_bindings(entry_alias: str) -> str:
    """The ``copy_*`` projections ``SUPERSEDED_COPY`` reads, for one bound entry.

    Composed into a WITH beside ``teacher`` and ``student`` (the entry's owner);
    the edge revision is read by pattern comprehension, so the projection never
    multiplies rows.
    """
    validate_identifier(entry_alias)
    return (
        f"{entry_alias}.uid AS copy_uid, "
        f"{entry_alias}.turn_in_exercise_uid AS copy_lineage, "
        f"{entry_alias}.submitted_from_uid AS copy_note, "
        f"coalesce(head([({entry_alias})-[copy_edge:{_FULFILLS_EXERCISE}]->(:Entity:Exercise) "
        f"| copy_edge.revision]), 0) AS copy_revision, "
        f"{entry_alias}.created_at AS copy_created_at"
    )
