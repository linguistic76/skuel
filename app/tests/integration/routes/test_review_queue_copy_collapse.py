"""Copy-revision collapse for the teacher review queue.

The vault exercise channel files a frozen COPY of the living entry on every
turn-in (edit-while-submitted → rev 2 with rev 1 still frozen and pending).
The review queue listed every copy as its own item — the #511 walk residue:
a teacher saw rev 1 AND rev 2 of the same student's work as two pieces of
work to do, though reviewing a superseded copy is never useful.

These tests pin the queue (and its dashboard ``pending_count`` twin — the
badge must agree with the queue's length — and the students summary) to
*lineage-newest*: a pending copy is superseded by ANY newer copy in the same
(student, root exercise) lineage — newer by the edge revision, the same
root-lineage lens ``_next_revision`` uses — or, for frozen copies of a vault
note, in the same (student, note) lineage, regardless of the newer copy's
status (a reviewed rev 2 still retires the pending rev 1). Collapse is
per-lineage: another student's copy of the same exercise, and entries in no
lineage at all, must never be swallowed.

The queue's rule is also THE needs-review rule for the per-student page: the
student page's buckets read the queue's rows for the student's own entries
(``get_review_queue_for_student_entries``, the queue's one tail text), so the
two surfaces read one collapse rule and can never drift apart.

Run against a real Neo4j: the collapse resolves against persisted
``FULFILLS_EXERCISE {revision}`` edges, which a mocked backend would only
assert were queried, not that they gate.
"""

from __future__ import annotations

import pytest

from core.models.type_hints import UserUID
from core.orchestrator.teacher_orchestrator import TeacherOrchestrator
from core.ports.query_types import ReviewQueueItem
from core.services.report.teacher_review_service import TeacherReviewService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

TEACHER = seed_user_uid("qcc_teacher")
OTHER_TEACHER = seed_user_uid("qcc_other_teacher")
STUDENT_1 = seed_user_uid("qcc_student_1")
STUDENT_2 = seed_user_uid("qcc_student_2")
GROUP_UID = "group.qcc"
OTHER_GROUP_UID = "group.qcc-other"
INACTIVE_GROUP_UID = "group.qcc-inactive"  # owned by TEACHER, deactivated

EX_1 = "ex.qcc-one"
EX_2 = "ex.qcc-two"
EX_3 = "ex.qcc-three"

S1_REV1 = "ue.qcc-s1-rev1"  # superseded by S1_REV2 — must NOT queue
S1_REV2 = "ue.qcc-s1-rev2"  # newest TEACHER-REVIEW copy, pending — must queue
S1_AI = "ue.qcc-s1-ai"  # newer PRIVATE llm_summary entry — must not retire S1_REV2
S1_LONE = "ue.qcc-s1-lone"  # no exercise anchor — no lineage, must queue
S2_EX1 = "ue.qcc-s2-ex1"  # other student, same exercise — own lineage, must queue
S2_EX1_OTHER = "ue.qcc-s2-ex1-other"  # rev 2 shared ONLY with the other classroom
S2_EX2_REV1 = "ue.qcc-s2-ex2-rev1"  # superseded by a REVIEWED rev 2 — must NOT queue
S2_EX2_REV2 = "ue.qcc-s2-ex2-rev2"  # completed — not pending, not queued
S1_EX2_REV1 = "ue.qcc-s1-ex2-rev1"  # active-group share, pending — must queue
S1_EX2_REV2 = "ue.qcc-s1-ex2-rev2"  # shared ONLY with the deactivated group
S1_EX3_WAIT = "ue.qcc-s1-ex3-wait"  # revision requested, no resubmit — waiting
S2_EX3_REV1 = "ue.qcc-s2-ex3-rev1"  # revision requested, then resubmitted — history
S2_EX3_REV2 = "ue.qcc-s2-ex3-rev2"  # the resubmit — back in Needs review


@pytest.fixture
def review_service(neo4j_driver) -> TeacherReviewService:
    """Real service over a real user_entry backend.

    Only ``user_entry_backend`` is exercised by the reads under test
    (``get_review_queue``, ``get_dashboard_stats``, ``get_student_submissions``,
    ``verify_teacher_authority``); the other collaborators are never touched,
    so ``None`` is honest here.
    """
    user_entry_backend = build_production_backends(neo4j_driver)["user_entry_backend"]
    return TeacherReviewService(
        user_entry_backend=user_entry_backend,
        report_backend=None,  # type: ignore[arg-type]
        exercise_backend=None,  # type: ignore[arg-type]
        group_backend=None,  # type: ignore[arg-type]
        ku_interaction_service=None,  # type: ignore[arg-type]
        report_mastery_service=None,  # type: ignore[arg-type]
        event_bus=None,  # type: ignore[arg-type]
    )


@pytest.fixture
async def seeded(clean_neo4j, neo4j_driver) -> None:
    """One classroom, two students, three lineages of frozen copies.

    - STUDENT_1 x EX_1: rev 1 + rev 2 both pending → only rev 2 queues.
      A rev 3 exists too, but it is a PRIVATE llm_summary entry (the upload
      form keeps ``fulfills_exercise_uid`` on every destination, so AI
      entries join the same lineage) — it must not retire the teacher's
      still-unreviewed rev 2.
    - STUDENT_1, no exercise anchor: standalone entry → queues untouched.
    - STUDENT_2 x EX_1: rev 1 pending, shared with TEACHER's group → queues
      (S1's rev 2 on the same exercise is a different lineage and must not
      swallow it). A rev 2 exists but the multi-class student directed it
      ONLY to OTHER_TEACHER's group (``teacher:<group_uid>`` names it) — a
      copy this teacher cannot see must not retire their pending work.
    - STUDENT_2 x EX_2: rev 1 pending, rev 2 already completed → rev 1 is
      superseded by the reviewed copy and must not queue.
    - STUDENT_1 x EX_2: rev 1 pending in the active group; rev 2 shared ONLY
      with a group TEACHER owns but has DEACTIVATED. The queue's visibility
      is active-owned-groups (matching the detail view and review writes),
      so rev 2 neither queues nor supersedes the reviewable rev 1.
    - STUDENT_1 x EX_3: rev 1 revision_requested with no resubmit → the
      waiting-for-resubmit view's sole member; never in Needs review.
    - STUDENT_2 x EX_3: rev 1 revision_requested, rev 2 resubmitted
      (submitted) — the same collapse moves the lineage from Waiting back to
      Needs review: rev 2 queues, rev 1 is history in BOTH views.

    Every exercise-anchored copy carries the turn-in snapshot the writer
    stamps — the lineage key (Submit & Share arc R12); the edges carry the
    revision the rank reads while the exercise exists.
    """
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MERGE (t:User {uid: $teacher}) ON CREATE SET t.title = $teacher
            MERGE (ot:User {uid: $other_teacher}) ON CREATE SET ot.title = $other_teacher
            MERGE (s1:User {uid: $student_1}) ON CREATE SET s1.title = $student_1
            MERGE (s2:User {uid: $student_2}) ON CREATE SET s2.title = $student_2
            MERGE (g:Group {uid: $group}) ON CREATE SET g.name = $group SET g.is_active = true
            MERGE (g2:Group {uid: $other_group}) ON CREATE SET g2.name = $other_group SET g2.is_active = true
            MERGE (g3:Group {uid: $inactive_group}) ON CREATE SET g3.name = $inactive_group SET g3.is_active = false
            MERGE (t)-[:OWNS]->(g)
            MERGE (ot)-[:OWNS]->(g2)
            MERGE (t)-[:OWNS]->(g3)
            MERGE (s1)-[:MEMBER_OF]->(g)
            MERGE (s2)-[:MEMBER_OF]->(g)
            MERGE (s2)-[:MEMBER_OF]->(g2)
            CREATE (ex1:Entity:Exercise {
                uid: $ex_1, entity_type: 'exercise', title: 'Exercise one',
                status: 'active', created_at: datetime(), updated_at: datetime()
            })
            CREATE (ex2:Entity:Exercise {
                uid: $ex_2, entity_type: 'exercise', title: 'Exercise two',
                status: 'active', created_at: datetime(), updated_at: datetime()
            })
            CREATE (ex3:Entity:Exercise {
                uid: $ex_3, entity_type: 'exercise', title: 'Exercise three',
                status: 'active', created_at: datetime(), updated_at: datetime()
            })
            CREATE (a1:Entity:UserEntry {
                uid: $s1_rev1, entity_type: 'user_entry', title: 'S1 turn-in',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (a2:Entity:UserEntry {
                uid: $s1_rev2, entity_type: 'user_entry', title: 'S1 turn-in',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (ai:Entity:UserEntry {
                uid: $s1_ai, entity_type: 'user_entry', title: 'S1 AI feedback run',
                status: 'active', pipeline: 'llm_summary',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                created_at: datetime(), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (lone:Entity:UserEntry {
                uid: $s1_lone, entity_type: 'user_entry', title: 'S1 standalone',
                status: 'submitted', pipeline: 'teacher_review',
                created_at: datetime(), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (b1:Entity:UserEntry {
                uid: $s2_ex1, entity_type: 'user_entry', title: 'S2 turn-in',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s2.uid
            })
            CREATE (b2:Entity:UserEntry {
                uid: $s2_ex1_other, entity_type: 'user_entry', title: 'S2 turn-in',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s2.uid
            })
            CREATE (c1:Entity:UserEntry {
                uid: $s2_ex2_rev1, entity_type: 'user_entry', title: 'S2 second exercise',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_2, turn_in_exercise_title: 'Exercise two',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s2.uid
            })
            CREATE (c2:Entity:UserEntry {
                uid: $s2_ex2_rev2, entity_type: 'user_entry', title: 'S2 second exercise',
                status: 'completed', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_2, turn_in_exercise_title: 'Exercise two',
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s2.uid
            })
            CREATE (d1:Entity:UserEntry {
                uid: $s1_ex2_rev1, entity_type: 'user_entry', title: 'S1 second exercise',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_2, turn_in_exercise_title: 'Exercise two',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (d2:Entity:UserEntry {
                uid: $s1_ex2_rev2, entity_type: 'user_entry', title: 'S1 second exercise',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_2, turn_in_exercise_title: 'Exercise two',
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (w1:Entity:UserEntry {
                uid: $s1_ex3_wait, entity_type: 'user_entry', title: 'S1 third exercise',
                status: 'revision_requested', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_3, turn_in_exercise_title: 'Exercise three',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (w2:Entity:UserEntry {
                uid: $s2_ex3_rev1, entity_type: 'user_entry', title: 'S2 third exercise',
                status: 'revision_requested', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_3, turn_in_exercise_title: 'Exercise three',
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s2.uid
            })
            CREATE (w3:Entity:UserEntry {
                uid: $s2_ex3_rev2, entity_type: 'user_entry', title: 'S2 third exercise',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_3, turn_in_exercise_title: 'Exercise three',
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s2.uid
            })
            MERGE (s1)-[:OWNS]->(a1)
            MERGE (s1)-[:OWNS]->(a2)
            MERGE (s1)-[:OWNS]->(ai)
            MERGE (s1)-[:OWNS]->(lone)
            MERGE (s2)-[:OWNS]->(b1)
            MERGE (s2)-[:OWNS]->(b2)
            MERGE (s2)-[:OWNS]->(c1)
            MERGE (s2)-[:OWNS]->(c2)
            MERGE (s1)-[:OWNS]->(d1)
            MERGE (s1)-[:OWNS]->(d2)
            MERGE (s1)-[:OWNS]->(w1)
            MERGE (s2)-[:OWNS]->(w2)
            MERGE (s2)-[:OWNS]->(w3)
            MERGE (a1)-[:FULFILLS_EXERCISE {revision: 1}]->(ex1)
            MERGE (a2)-[:FULFILLS_EXERCISE {revision: 2}]->(ex1)
            MERGE (ai)-[:FULFILLS_EXERCISE {revision: 3}]->(ex1)
            MERGE (b1)-[:FULFILLS_EXERCISE {revision: 1}]->(ex1)
            MERGE (b2)-[:FULFILLS_EXERCISE {revision: 2}]->(ex1)
            MERGE (c1)-[:FULFILLS_EXERCISE {revision: 1}]->(ex2)
            MERGE (c2)-[:FULFILLS_EXERCISE {revision: 2}]->(ex2)
            MERGE (d1)-[:FULFILLS_EXERCISE {revision: 1}]->(ex2)
            MERGE (d2)-[:FULFILLS_EXERCISE {revision: 2}]->(ex2)
            MERGE (w1)-[:FULFILLS_EXERCISE {revision: 1}]->(ex3)
            MERGE (w2)-[:FULFILLS_EXERCISE {revision: 1}]->(ex3)
            MERGE (w3)-[:FULFILLS_EXERCISE {revision: 2}]->(ex3)
            MERGE (a1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (a2)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (lone)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (b1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (b2)-[:SUBMITTED_TO_GROUP]->(g2)
            MERGE (c1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (c2)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (d1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (d2)-[:SUBMITTED_TO_GROUP]->(g3)
            MERGE (w1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (w2)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (w3)-[:SUBMITTED_TO_GROUP]->(g)
            """,
            teacher=TEACHER,
            other_teacher=OTHER_TEACHER,
            student_1=STUDENT_1,
            student_2=STUDENT_2,
            group=GROUP_UID,
            other_group=OTHER_GROUP_UID,
            inactive_group=INACTIVE_GROUP_UID,
            ex_1=EX_1,
            ex_2=EX_2,
            s1_rev1=S1_REV1,
            s1_rev2=S1_REV2,
            s1_ai=S1_AI,
            s1_lone=S1_LONE,
            s2_ex1=S2_EX1,
            s2_ex1_other=S2_EX1_OTHER,
            s2_ex2_rev1=S2_EX2_REV1,
            s2_ex2_rev2=S2_EX2_REV2,
            s1_ex2_rev1=S1_EX2_REV1,
            s1_ex2_rev2=S1_EX2_REV2,
            ex_3=EX_3,
            s1_ex3_wait=S1_EX3_WAIT,
            s2_ex3_rev1=S2_EX3_REV1,
            s2_ex3_rev2=S2_EX3_REV2,
        )


async def _owned_entries(review_service: TeacherReviewService, student_uid: str) -> list[str]:
    """Every entry the student owns, whatever it asks: the read keeps those that ask TEACHER."""
    rows = await review_service.user_entry_backend.execute_query(
        "MATCH (:User {uid: $student})-[:OWNS]->(entry:Entity:UserEntry) RETURN entry.uid AS uid",
        {"student": student_uid},
    )
    assert rows.is_ok, rows
    return [str(row["uid"]) for row in rows.value]


async def _queue_uids(
    review_service: TeacherReviewService,
    student_uid: str | None = None,
    status_filter: str | None = None,
) -> set[str]:
    """The queue's rows: TEACHER's whole queue, or the rows for every entry one student owns."""
    if student_uid is None:
        result = await review_service.get_review_queue(TEACHER, status_filter=status_filter)
    else:
        result = await review_service.get_review_queue_for_student_entries(
            TEACHER,
            student_uid,
            await _owned_entries(review_service, student_uid),
            status_filter=status_filter,
        )
    assert result.is_ok, f"queue read failed: {result}"
    items: list[ReviewQueueItem] = list(result.value)
    listed = [item["submission_uid"] for item in items]
    # One row per entry — a repeat is the same feedback request listed twice.
    assert len(listed) == len(set(listed)), f"queue repeats an entry: {listed}"
    return set(listed)


async def _waiting_uids(
    review_service: TeacherReviewService, student_uid: str | None = None
) -> set[str]:
    return await _queue_uids(
        review_service, student_uid=student_uid, status_filter="revision_requested"
    )


class TestQueueCopyCollapse:
    """The queue shows each lineage's newest copy, and only that one."""

    async def test_superseded_pending_copy_is_hidden(self, review_service, seeded) -> None:
        uids = await _queue_uids(review_service)
        assert S1_REV2 in uids, "the lineage-newest pending copy must still queue"
        assert S1_REV1 not in uids, (
            "a pending copy with a newer sibling in its lineage is superseded work"
        )

    async def test_copy_superseded_by_reviewed_revision_is_hidden(
        self, review_service, seeded
    ) -> None:
        """Supersession ignores the newer copy's status — reviewed retires pending."""
        uids = await _queue_uids(review_service)
        assert S2_EX2_REV1 not in uids
        assert S2_EX2_REV2 not in uids, "a completed copy is not pending work either"

    async def test_private_ai_entry_never_retires_teacher_work(
        self, review_service, seeded
    ) -> None:
        """Only a teacher-review copy supersedes: a newer PRIVATE llm_summary
        entry in the same lineage is invisible to the teacher, so collapsing
        behind it would remove work with no teacher-visible successor."""
        uids = await _queue_uids(review_service)
        assert S1_REV2 in uids, (
            "the newest teacher-review copy must survive a newer private AI entry"
        )
        assert S1_AI not in uids, "the private AI entry itself is never teacher work"

    async def test_other_classrooms_copy_never_retires_this_teachers_work(
        self, review_service, seeded
    ) -> None:
        """A multi-class student can direct a revision to another teacher's
        group only (``group:<uid>``); a copy this teacher cannot see must
        not supersede the pending copy they can."""
        uids = await _queue_uids(review_service)
        assert S2_EX1 in uids, (
            "the newest copy VISIBLE TO THIS TEACHER must survive a newer copy "
            "shared only with another classroom"
        )
        assert S2_EX1_OTHER not in uids, "the other classroom's copy is not this teacher's work"

    async def test_other_lineages_are_untouched(self, review_service, seeded) -> None:
        """Collapse is per-(student, exercise): neighbors must not be swallowed."""
        uids = await _queue_uids(review_service)
        assert S2_EX1 in uids, "another student's copy of the same exercise is its own lineage"
        assert S1_LONE in uids, "an entry with no exercise anchor has no lineage to collapse"

    async def test_deactivated_classroom_copy_neither_queues_nor_supersedes(
        self, review_service, seeded
    ) -> None:
        """Queue visibility is 'shared with an ACTIVE owned group' — matching
        the detail view and the review writes, which both refuse deactivated
        groups. A copy reachable only through a deactivated group is not
        reviewable work, and it cannot retire the reviewable older copy."""
        uids = await _queue_uids(review_service)
        assert S1_EX2_REV1 in uids, (
            "the pending copy in the ACTIVE classroom must survive a newer copy "
            "locked in a deactivated one"
        )
        assert S1_EX2_REV2 not in uids, (
            "a copy the teacher can neither open nor review is not work to do"
        )

    async def test_queue_is_exactly_the_lineage_newest_set(self, review_service, seeded) -> None:
        assert await _queue_uids(review_service) == {
            S1_REV2,
            S1_LONE,
            S2_EX1,
            S1_EX2_REV1,
            S2_EX3_REV2,
        }


class TestWaitingForResubmitFilter:
    """``status_filter='revision_requested'`` on the SAME query is the waiting set.

    Pins arc-2 C3: no dedicated waiting query exists — the needs-review query
    with the revision_requested status carries the same visibility and the
    same copy-revision collapse, so a resubmit atomically moves the lineage
    from Waiting for resubmit back to Needs review with no state to sync.
    """

    async def test_waiting_is_exactly_the_unresubmitted_revision_requests(
        self, review_service, seeded
    ) -> None:
        assert await _waiting_uids(review_service) == {S1_EX3_WAIT}

    async def test_resubmit_moves_lineage_from_waiting_to_needs_review(
        self, review_service, seeded
    ) -> None:
        """The collapse retires the revision-requested copy the moment a
        teacher-visible resubmit exists — one query, both directions."""
        waiting = await _waiting_uids(review_service)
        needs_review = await _queue_uids(review_service)
        assert S2_EX3_REV1 not in waiting, (
            "a revision-requested copy with a teacher-visible resubmit is no longer waiting"
        )
        assert S2_EX3_REV2 in needs_review, "the resubmit itself is work to review"

    async def test_views_are_disjoint(self, review_service, seeded) -> None:
        assert await _waiting_uids(review_service) & await _queue_uids(review_service) == set(), (
            "no entry may show as both Needs review and Waiting for resubmit"
        )

    async def test_scoped_waiting_partitions_the_unscoped_waiting(
        self, review_service, seeded
    ) -> None:
        s1 = await _waiting_uids(review_service, student_uid=STUDENT_1)
        s2 = await _waiting_uids(review_service, student_uid=STUDENT_2)
        assert s1 == {S1_EX3_WAIT}
        assert s2 == set(), "S2's revision request was resubmitted — nothing waiting"
        assert s1 | s2 == await _waiting_uids(review_service)


class TestDashboardPendingCountAgrees:
    """The dashboard badge counts what the queue shows — not superseded copies."""

    async def test_pending_count_matches_collapsed_queue(self, review_service, seeded) -> None:
        stats = await review_service.get_dashboard_stats(TEACHER)
        assert stats.is_ok, f"dashboard read failed: {stats}"
        assert stats.value["pending_count"] == 5


@pytest.fixture
async def exercise_one_deleted(seeded, neo4j_driver) -> None:
    """EX_1 is gone the way the CRUD delete removes it — with every edge."""
    async with neo4j_driver.session() as session:
        await session.run("MATCH (ex:Entity:Exercise {uid: $ex}) DETACH DELETE ex", ex=EX_1)


class TestCollapseSurvivesExerciseDeletion:
    """The lineage is the snapshot, not the edge (Submit & Share arc R12):
    deleting the exercise removes every FULFILLS_EXERCISE edge and the
    revision numbers on them, and the collapse must not change."""

    async def test_queue_is_unchanged_by_the_deletion(
        self, review_service, exercise_one_deleted
    ) -> None:
        assert await _queue_uids(review_service) == {
            S1_REV2,
            S1_LONE,
            S2_EX1,
            S1_EX2_REV1,
            S2_EX3_REV2,
        }, "rev 1 stays superseded by rev 2 on created_at once the edge revisions are gone"

    async def test_queue_rows_read_the_snapshot(self, review_service, exercise_one_deleted) -> None:
        result = await review_service.get_review_queue(TEACHER)
        assert result.is_ok, f"queue read failed: {result}"
        by_uid = {item["submission_uid"]: item for item in result.value}
        assert by_uid[S1_REV2]["exercise_uid"] == EX_1
        assert by_uid[S1_REV2]["exercise_name"] == "Exercise one"
        assert by_uid[S1_EX2_REV1]["exercise_name"] == "Exercise two", "a live exercise reads live"

    async def test_pending_count_still_agrees(self, review_service, exercise_one_deleted) -> None:
        stats = await review_service.get_dashboard_stats(TEACHER)
        assert stats.is_ok, f"dashboard read failed: {stats}"
        assert stats.value["pending_count"] == 5


class TestStudentScopedQueue:
    """The queue's rows for one student's entries narrow the queue without changing the rule."""

    async def test_scope_partitions_the_unscoped_queue(self, review_service, seeded) -> None:
        s1_uids = await _queue_uids(review_service, student_uid=STUDENT_1)
        s2_uids = await _queue_uids(review_service, student_uid=STUDENT_2)
        assert s1_uids == {S1_REV2, S1_LONE, S1_EX2_REV1}
        assert s2_uids == {S2_EX1, S2_EX3_REV2}
        assert s1_uids | s2_uids == await _queue_uids(review_service), (
            "the per-student scopes must partition the unscoped queue — "
            "same rule, narrowed, nothing added or lost"
        )

    async def test_superseded_copy_stays_hidden_under_scope(self, review_service, seeded) -> None:
        assert S1_REV1 not in await _queue_uids(review_service, student_uid=STUDENT_1)


class TestStudentPageAgreesWithQueue:
    """The per-student page's buckets ARE the student-scoped queues.

    Pins both directions of the arc's acceptance case: Needs Review is the
    scoped needs-review queue (the superseded rev-1 copy the queue drops
    lands in Completed, never limbo), and Revision Requested is the scoped
    waiting queue (a revision-requested copy whose student resubmitted is
    history too, not still-waiting).
    """

    async def test_needs_review_bucket_equals_scoped_queue(self, review_service, seeded) -> None:
        orchestrator = TeacherOrchestrator(teacher_review_service=review_service)
        result = await orchestrator.get_bucketed_student_submissions(
            teacher_uid=UserUID(TEACHER), student_uid=STUDENT_1
        )
        assert result.is_ok, f"bucketing failed: {result}"
        pending, revision, completed, _name = result.value

        pending_uids = {item["uid"] for item in pending}
        assert pending_uids == await _queue_uids(review_service, student_uid=STUDENT_1)
        assert S1_REV1 not in pending_uids, (
            "the superseded pending copy must never show as Needs Review"
        )
        assert S1_REV1 in {item["uid"] for item in completed}, (
            "a superseded copy is history — it belongs to Completed, not limbo"
        )
        assert {item["uid"] for item in revision} == await _waiting_uids(
            review_service, student_uid=STUDENT_1
        ), "the Revision Requested bucket is the scoped waiting queue — same rule, same collapse"

    async def test_reviewed_lineage_buckets_to_history(self, review_service, seeded) -> None:
        orchestrator = TeacherOrchestrator(teacher_review_service=review_service)
        result = await orchestrator.get_bucketed_student_submissions(
            teacher_uid=UserUID(TEACHER), student_uid=STUDENT_2
        )
        assert result.is_ok, f"bucketing failed: {result}"
        pending, revision, completed, _name = result.value

        assert {item["uid"] for item in pending} == {S2_EX1, S2_EX3_REV2}
        assert revision == [], (
            "S2's revision request was resubmitted — the old copy is not still waiting"
        )
        assert {item["uid"] for item in completed} == {S2_EX2_REV1, S2_EX2_REV2, S2_EX3_REV1}, (
            "retired copies are history: the reviewed rev 1, its reviewer, AND the "
            "resubmitted revision-requested copy"
        )


# =============================================================================
# The note lineage (Submit & Share arc R9): frozen copies of one vault note
# =============================================================================

NOTE_A = "ue.vault.qcc-note-a"
NOTE_B = "ue.vault.qcc-note-b"
S1_NOTE_A_V1 = "ue.qcc-s1-note-a-v1"  # superseded by S1_NOTE_A_V2 — must NOT queue
S1_NOTE_A_V2 = "ue.qcc-s1-note-a-v2"  # the note's newest request — must queue
S1_NOTE_A_SHARE = "ue.qcc-s1-note-a-share"  # a newer share-only copy — supersedes nothing
S1_NOTE_B = "ue.qcc-s1-note-b"  # another note — its own lineage, must queue
S2_NOTE_A = "ue.qcc-s2-note-a"  # another student, same provenance string — must queue


@pytest.fixture
async def seeded_notes(seeded, neo4j_driver) -> None:
    """Exercise-less frozen copies filed from vault notes, beside the lineages above."""
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (s1:User {uid: $student_1}), (s2:User {uid: $student_2})
            MATCH (g:Group {uid: $group})
            CREATE (a1:Entity:UserEntry {
                uid: $s1_a_v1, entity_type: 'user_entry', title: 'Note A',
                status: 'submitted', pipeline: 'teacher_review', submitted_from_uid: $note_a,
                created_at: datetime() - duration('PT3H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (a2:Entity:UserEntry {
                uid: $s1_a_v2, entity_type: 'user_entry', title: 'Note A',
                status: 'submitted', pipeline: 'teacher_review', submitted_from_uid: $note_a,
                created_at: datetime() - duration('PT2H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (a3:Entity:UserEntry {
                uid: $s1_a_share, entity_type: 'user_entry', title: 'Note A',
                status: 'submitted', pipeline: 'none', submitted_from_uid: $note_a,
                created_at: datetime() - duration('PT1H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (b1:Entity:UserEntry {
                uid: $s1_b, entity_type: 'user_entry', title: 'Note B',
                status: 'submitted', pipeline: 'teacher_review', submitted_from_uid: $note_b,
                created_at: datetime() - duration('PT4H'), updated_at: datetime(), user_uid: s1.uid
            })
            CREATE (c1:Entity:UserEntry {
                uid: $s2_a, entity_type: 'user_entry', title: 'Note A',
                status: 'submitted', pipeline: 'teacher_review', submitted_from_uid: $note_a,
                created_at: datetime() - duration('PT5H'), updated_at: datetime(), user_uid: s2.uid
            })
            MERGE (s1)-[:OWNS]->(a1)
            MERGE (s1)-[:OWNS]->(a2)
            MERGE (s1)-[:OWNS]->(a3)
            MERGE (s1)-[:OWNS]->(b1)
            MERGE (s2)-[:OWNS]->(c1)
            MERGE (a1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (a2)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (a3)-[:SHARED_WITH_GROUP]->(g)
            MERGE (b1)-[:SUBMITTED_TO_GROUP]->(g)
            MERGE (c1)-[:SUBMITTED_TO_GROUP]->(g)
            """,
            student_1=STUDENT_1,
            student_2=STUDENT_2,
            group=GROUP_UID,
            note_a=NOTE_A,
            note_b=NOTE_B,
            s1_a_v1=S1_NOTE_A_V1,
            s1_a_v2=S1_NOTE_A_V2,
            s1_a_share=S1_NOTE_A_SHARE,
            s1_b=S1_NOTE_B,
            s2_a=S2_NOTE_A,
        )


class TestNoteLineageCollapse:
    """A newer copy of the same vault note supersedes an older pending one —
    in the queue, its dashboard badge and the students summary alike."""

    async def test_queue_holds_each_notes_newest_request(
        self, review_service, seeded_notes
    ) -> None:
        uids = await _queue_uids(review_service)
        assert S1_NOTE_A_V2 in uids, "the note's newest feedback request must queue"
        assert S1_NOTE_A_V1 not in uids, "an older copy of the same note is superseded"
        assert S1_NOTE_A_SHARE not in uids, "a share-only copy is no feedback request"
        assert S1_NOTE_B in uids, "another note is its own lineage"
        assert S2_NOTE_A in uids, "the lineage is per student — provenance never crosses owners"
        assert uids == {
            S1_REV2,
            S1_LONE,
            S2_EX1,
            S1_EX2_REV1,
            S2_EX3_REV2,
            S1_NOTE_A_V2,
            S1_NOTE_B,
            S2_NOTE_A,
        }

    async def test_pending_count_agrees(self, review_service, seeded_notes) -> None:
        stats = await review_service.get_dashboard_stats(TEACHER)
        assert stats.is_ok, f"dashboard read failed: {stats}"
        assert stats.value["pending_count"] == 8

    async def test_students_summary_reads_the_same_rule(self, review_service, seeded_notes) -> None:
        """Pending there is every not-completed submission the rule leaves
        current: a superseded copy — by exercise or by note — is history."""
        result = await review_service.get_students_summary(TEACHER)
        assert result.is_ok, f"students summary failed: {result}"
        by_student = {row["student_uid"]: row for row in result.value}
        s1 = by_student[STUDENT_1]
        # S1: rev1+rev2, lone, ex2 rev1, ex3 wait, note A v1+v2, note B (ex2 rev2
        # is locked in a deactivated group and never counted).
        assert s1["submission_count"] == 8
        assert s1["reviewed_count"] == 0
        assert s1["pending_count"] == 6  # minus rev1 and note A v1, both superseded
        s2 = by_student[STUDENT_2]
        # S2: ex1, ex2 rev1+rev2, ex3 rev1+rev2, note A (the other-class copy is
        # another teacher's).
        assert s2["submission_count"] == 6
        assert s2["reviewed_count"] == 1
        assert s2["pending_count"] == 3  # ex1, ex3 rev2, note A


# ----------------------------------------------------------------------------
# One row per entry across a teacher's classes
# ----------------------------------------------------------------------------

SECOND_GROUP_UID = "group.qcc-second"  # TEACHER's second class; STUDENT_1 is in both
S1_NONE_SUBMITTED = "ue.qcc-s1-none-submitted"  # a feedback-request edge on a non-review entry


@pytest.fixture
async def seeded_second_class(seeded, neo4j_driver) -> None:
    """STUDENT_1 is in two of TEACHER's classes, and three entries asked both.

    A ``teachers`` request with no exercise fans out to every class the
    student is in (``AudienceResolver._expand_teachers``), so an entry can be
    ``SUBMITTED_TO_GROUP`` several groups one teacher owns: one feedback
    request to that teacher, never one per class. ``S1_NONE_SUBMITTED`` is a
    ``pipeline: none`` entry carrying the edge anyway: the detail read gates on
    the pipeline as well as the edge, so it opens nothing.
    """
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (t:User {uid: $teacher}), (s1:User {uid: $student_1})
            MERGE (g:Group {uid: $second}) ON CREATE SET g.name = $second SET g.is_active = true
            MERGE (t)-[:OWNS]->(g)
            MERGE (s1)-[:MEMBER_OF]->(g)
            WITH g, s1
            MATCH (e:UserEntry) WHERE e.uid IN $both
            MERGE (e)-[:SUBMITTED_TO_GROUP]->(g)
            WITH DISTINCT g, s1
            CREATE (n:Entity:UserEntry {
                uid: $none_uid, entity_type: 'user_entry', title: 'Not a review',
                pipeline: 'none', status: 'submitted', user_uid: $student_1,
                created_at: '2026-09-01T10:00:00',
                updated_at: datetime()
            })
            MERGE (s1)-[:OWNS]->(n)
            MERGE (n)-[:SUBMITTED_TO_GROUP]->(g)
            """,
            teacher=TEACHER,
            student_1=STUDENT_1,
            second=SECOND_GROUP_UID,
            both=[S1_LONE, S1_REV2, S1_EX3_WAIT],
            none_uid=S1_NONE_SUBMITTED,
        )
        result = await session.run(
            """
            MATCH (e:UserEntry)-[:SUBMITTED_TO_GROUP]->(g:Group)<-[:OWNS]-(:User {uid: $teacher})
            WHERE e.uid IN $both
            RETURN e.uid AS uid, count(g) AS groups
            """,
            teacher=TEACHER,
            both=[S1_LONE, S1_REV2, S1_EX3_WAIT],
        )
        rows = {row["uid"]: row["groups"] async for row in result}
    # Positive control: each of the three really asks two of TEACHER's classes.
    assert rows == {S1_LONE: 2, S1_REV2: 2, S1_EX3_WAIT: 2}


class TestOneRowPerEntry:
    """An entry asking several of one teacher's classes is listed once."""

    async def test_the_queue_lists_each_entry_once(
        self, review_service, seeded_second_class
    ) -> None:
        result = await review_service.get_review_queue(TEACHER)
        assert result.is_ok, f"queue read failed: {result}"
        listed = [item["submission_uid"] for item in result.value]
        assert sorted(listed) == sorted([S1_REV2, S1_LONE, S2_EX1, S1_EX2_REV1, S2_EX3_REV2])

    async def test_the_student_scoped_queue_lists_each_entry_once(
        self, review_service, seeded_second_class
    ) -> None:
        result = await review_service.get_review_queue_for_student_entries(
            TEACHER, STUDENT_1, await _owned_entries(review_service, STUDENT_1)
        )
        assert result.is_ok, f"queue read failed: {result}"
        listed = [item["submission_uid"] for item in result.value]
        assert sorted(listed) == sorted([S1_REV2, S1_LONE, S1_EX2_REV1])

    async def test_the_waiting_view_lists_each_entry_once(
        self, review_service, seeded_second_class
    ) -> None:
        result = await review_service.get_review_queue(TEACHER, status_filter="revision_requested")
        assert result.is_ok, f"queue read failed: {result}"
        assert [item["submission_uid"] for item in result.value] == [S1_EX3_WAIT]

    async def test_the_detail_read_is_one_row(self, review_service, seeded_second_class) -> None:
        rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(
            S1_LONE, TEACHER
        )
        assert rows.is_ok, f"detail read failed: {rows}"
        assert len(rows.value) == 1
        detail = await review_service.get_submission_detail(S1_LONE, TEACHER)
        assert detail.is_ok, f"submission detail failed: {detail}"

    async def test_the_detail_read_keeps_its_pipeline_gate(
        self, review_service, seeded_second_class
    ) -> None:
        """A feedback-request edge on a non-review entry opens nothing."""
        rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(
            S1_NONE_SUBMITTED, TEACHER
        )
        assert rows.is_ok, f"detail read failed: {rows}"
        assert rows.value == []

    async def test_the_badge_still_agrees(self, review_service, seeded_second_class) -> None:
        """Guard — the dashboard badge counts each entry once: 5, the queue's length."""
        stats = await review_service.get_dashboard_stats(TEACHER)
        assert stats.is_ok, f"dashboard read failed: {stats}"
        assert stats.value["pending_count"] == 5


# ----------------------------------------------------------------------------
# The review page's single-row read answers the queue's rule, state by state
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "superseded"),
    [
        pytest.param(S1_REV1, True, id="newer-by-the-edge-revision"),
        pytest.param(S1_REV2, False, id="the-newer-is-a-private-pipeline"),
        pytest.param(S2_EX1, False, id="the-newer-asks-another-teachers-group"),
        pytest.param(S1_EX2_REV1, False, id="the-newer-asks-a-deactivated-group"),
        pytest.param(S1_LONE, False, id="in-neither-lineage"),
        pytest.param(S1_NOTE_A_V1, True, id="the-note-lineage-newer-by-created-at"),
        pytest.param(S1_NOTE_A_V2, False, id="the-note-lineage-newer-is-a-share"),
    ],
)
async def test_the_detail_read_answers_the_queues_rule(
    review_service, seeded_notes, entry: str, superseded: bool
) -> None:
    """The review page reads one entry (``get_entry_detail_for_teacher``) and asks it the
    queue's rule: each state the queue pins above, read one row at a time."""
    rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(entry, TEACHER)
    assert rows.is_ok, f"detail read failed: {rows}"
    assert [row["superseded"] for row in rows.value] == [superseded]


EX_BOTH = "ex.qcc-both"
NOTE_C = "ue.vault.qcc-note-c"
S1_BOTH_V1 = "ue.qcc-s1-both-v1"  # a note copy turned in on EX_BOTH; superseded by v2
S1_BOTH_V2 = "ue.qcc-s1-both-v2"  # the same note on the same exercise, filed later
# Two more copies in both lineages, each with a newer copy in one of them only:
S1_NOTE_ONLY = "ue.qcc-s1-note-only"  # on EX_NOTE_ONLY; a newer copy of its note, on no exercise
S1_NOTE_ONLY_NEWER = "ue.qcc-s1-note-only-newer"
S1_EXERCISE_ONLY = "ue.qcc-s1-exercise-only"  # a newer hand-in of its exercise, of another note
S1_EXERCISE_ONLY_NEWER = "ue.qcc-s1-exercise-only-newer"
EX_NOTE_ONLY = "ex.qcc-note-only"
EX_EXERCISE_ONLY = "ex.qcc-exercise-only"
NOTE_N = "ue.vault.qcc-note-n"
NOTE_E = "ue.vault.qcc-note-e"
NOTE_E_OTHER = "ue.vault.qcc-note-e-other"


@pytest.fixture
async def seeded_both_lineages(seeded, neo4j_driver) -> None:
    """Two copies of one vault note turned in on one exercise: each carries both lineage keys
    (the turn-in snapshot and the note it was filed from), the edge's revision alike. Then two
    more copies carrying both keys, each with a newer copy in one lineage only: the note's (a
    copy of it on no exercise) or the exercise's (a later hand-in of another note)."""
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (s1:User {uid: $student_1}), (g:Group {uid: $group})
            CREATE (ex:Entity:Exercise {
                uid: $ex_both, entity_type: 'exercise', title: 'Exercise both',
                status: 'active', created_at: datetime(), updated_at: datetime()
            })
            WITH s1, g, ex
            UNWIND [[$v1, duration('PT2H')], [$v2, duration('PT1H')]] AS copy
            CREATE (e:Entity:UserEntry {
                uid: copy[0], entity_type: 'user_entry', title: 'Note C',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_both, turn_in_exercise_title: 'Exercise both',
                turn_in_revision: 1, submitted_from_uid: $note_c,
                created_at: datetime() - copy[1], updated_at: datetime(), user_uid: s1.uid
            })
            MERGE (s1)-[:OWNS]->(e)
            MERGE (e)-[:FULFILLS_EXERCISE {revision: 1}]->(ex)
            MERGE (e)-[:SUBMITTED_TO_GROUP]->(g)
            """,
            student_1=STUDENT_1,
            group=GROUP_UID,
            ex_both=EX_BOTH,
            note_c=NOTE_C,
            v1=S1_BOTH_V1,
            v2=S1_BOTH_V2,
        )
        await session.run(
            """
            MATCH (s1:User {uid: $student_1}), (g:Group {uid: $group})
            UNWIND $copies AS c
            CREATE (e:Entity:UserEntry {
                uid: c.uid, entity_type: 'user_entry', title: 'Note copy',
                status: 'submitted', pipeline: 'teacher_review', submitted_from_uid: c.note,
                created_at: datetime() - duration(c.age), updated_at: datetime(),
                user_uid: s1.uid
            })
            MERGE (s1)-[:OWNS]->(e)
            MERGE (e)-[:SUBMITTED_TO_GROUP]->(g)
            WITH e, c
            WHERE c.exercise IS NOT NULL
            MERGE (ex:Entity:Exercise {uid: c.exercise})
              ON CREATE SET ex.entity_type = 'exercise', ex.title = c.exercise,
                            ex.status = 'active', ex.created_at = datetime(),
                            ex.updated_at = datetime()
            SET e.turn_in_exercise_uid = c.exercise, e.turn_in_exercise_title = c.exercise,
                e.turn_in_revision = c.revision
            MERGE (e)-[:FULFILLS_EXERCISE {revision: c.revision}]->(ex)
            """,
            student_1=STUDENT_1,
            group=GROUP_UID,
            copies=[
                {
                    "uid": S1_NOTE_ONLY,
                    "note": NOTE_N,
                    "exercise": EX_NOTE_ONLY,
                    "revision": 1,
                    "age": "PT3H",
                },
                {
                    "uid": S1_NOTE_ONLY_NEWER,
                    "note": NOTE_N,
                    "exercise": None,
                    "revision": None,
                    "age": "PT1H",
                },
                {
                    "uid": S1_EXERCISE_ONLY,
                    "note": NOTE_E,
                    "exercise": EX_EXERCISE_ONLY,
                    "revision": 1,
                    "age": "PT3H",
                },
                {
                    "uid": S1_EXERCISE_ONLY_NEWER,
                    "note": NOTE_E_OTHER,
                    "exercise": EX_EXERCISE_ONLY,
                    "revision": 2,
                    "age": "PT1H",
                },
            ],
        )


@pytest.mark.parametrize(
    ("entry", "superseded"),
    [
        pytest.param(S1_BOTH_V1, True, id="the-older-copy"),
        pytest.param(S1_BOTH_V2, False, id="the-newer-copy"),
        pytest.param(S1_NOTE_ONLY, True, id="a-newer-copy-in-its-note-lineage-only"),
        pytest.param(S1_EXERCISE_ONLY, True, id="a-newer-copy-in-its-exercise-lineage-only"),
    ],
)
async def test_the_detail_read_answers_the_rule_in_both_lineages(
    review_service, seeded_both_lineages, entry: str, superseded: bool
) -> None:
    """A copy in an exercise lineage and a note lineage at once reads the rule as the queue
    does (``test_student_page_queue_truth_table.py`` pins the vault door's such copies there),
    and a newer copy in either lineage alone retires it."""
    rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(entry, TEACHER)
    assert rows.is_ok, f"detail read failed: {rows}"
    assert [row["superseded"] for row in rows.value] == [superseded]


# ----------------------------------------------------------------------------
# The rule finds a student's siblings by his uid and holds each to his OWNS edge
# ----------------------------------------------------------------------------

S1_FOREIGN = "ue.qcc-s1-foreign"  # names STUDENT_1 in user_uid, OWNED by STUDENT_2


@pytest.fixture
async def seeded_foreign_owner(seeded, neo4j_driver) -> None:
    """A newer copy in S1's EX_1 lineage that names S1 in ``user_uid`` and that S2 owns.

    Everything else about it would retire S1_REV2: a ``teacher_review`` request to
    TEACHER's classroom, revision 3 on the edge and on the snapshot, handed in last.
    """
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (s1:User {uid: $student_1}), (s2:User {uid: $student_2})
            MATCH (g:Group {uid: $group}), (ex1:Entity:Exercise {uid: $ex_1})
            CREATE (f:Entity:UserEntry {
                uid: $foreign, entity_type: 'user_entry', title: 'S1 turn-in',
                status: 'submitted', pipeline: 'teacher_review',
                turn_in_exercise_uid: $ex_1, turn_in_exercise_title: 'Exercise one',
                turn_in_revision: 3,
                created_at: datetime(), updated_at: datetime(), user_uid: s1.uid
            })
            MERGE (s2)-[:OWNS]->(f)
            MERGE (f)-[:FULFILLS_EXERCISE {revision: 3}]->(ex1)
            MERGE (f)-[:SUBMITTED_TO_GROUP]->(g)
            """,
            student_1=STUDENT_1,
            student_2=STUDENT_2,
            group=GROUP_UID,
            ex_1=EX_1,
            foreign=S1_FOREIGN,
        )


@pytest.fixture
async def seeded_door_copy(seeded, neo4j_driver) -> None:
    """S1_REV1 carries the snapshot's revision as the turn-in writer stamps it; its newer
    sibling S1_REV2 carries the lineage key and no revision."""
    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (e:Entity:UserEntry {uid: $uid}) SET e.turn_in_revision = 1", uid=S1_REV1
        )
        result = await session.run(
            """
            MATCH (e:Entity:UserEntry) WHERE e.uid IN [$older, $newer]
            RETURN e.uid AS uid, e.turn_in_exercise_uid AS lineage, e.turn_in_revision AS revision
            """,
            older=S1_REV1,
            newer=S1_REV2,
        )
        rows = {row["uid"]: (row["lineage"], row["revision"]) async for row in result}
    # Precondition: the copy has a revision, the newer sibling only the lineage key.
    assert rows == {S1_REV1: (EX_1, 1), S1_REV2: (EX_1, None)}, rows


class TestSiblingsAreTheStudentsOwnLineage:
    """Each read finds the siblings by the student's uid and the lineage key, then holds
    each to the student's ``OWNS`` edge; a sibling with no snapshot revision is still read."""

    async def test_a_copy_someone_else_owns_never_supersedes(
        self, review_service, seeded_foreign_owner
    ) -> None:
        """A newer copy that names S1 in ``user_uid`` but that S2 owns is not S1's: S1's
        newest request stays current in the queue and on the review page."""
        assert S1_REV2 in await _queue_uids(review_service)
        rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(
            S1_REV2, TEACHER
        )
        assert rows.is_ok, f"detail read failed: {rows}"
        assert [row["superseded"] for row in rows.value] == [False]

    async def test_a_sibling_without_a_revision_still_supersedes(
        self, review_service, seeded_door_copy
    ) -> None:
        """The read from the copy's own revision up cannot see a sibling with no
        ``turn_in_revision``; the whole-lineage read does, and the copy is history."""
        assert S1_REV1 not in await _queue_uids(review_service)
        rows = await review_service.user_entry_backend.get_entry_detail_for_teacher(
            S1_REV1, TEACHER
        )
        assert rows.is_ok, f"detail read failed: {rows}"
        assert [row["superseded"] for row in rows.value] == [True]
