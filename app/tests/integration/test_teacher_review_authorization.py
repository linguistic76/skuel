"""
Teacher Review Authorization Integration Tests
==============================================

End-to-end: verify that `UserEntryBackend.verify_entry_asks_teacher`
— the gate every review write runs (submit_report, request_revision,
approve_report, the teacher delete) — only returns a match when the
submission itself asks the teacher: ``SUBMITTED_TO_GROUP`` an active Group
the teacher OWNS (ADR-088 §2), or ``SUBMITTED_TO_TEACHER`` the teacher
directly (§9). It is the authority the queue and the detail read carry,
so a teacher can write on exactly what they can open. Sharing a classroom
with the submission's *owner* is deliberately not enough: a multi-class
student who sent the entry to one teacher's group has not put it in another
teacher's hands.

Seed layout:
    Teacher A  --OWNS--> Group X  <--MEMBER_OF-- Student 1
    Teacher B  --OWNS--> Group Y  <--MEMBER_OF-- Student 2, Student 1
    Teacher B  --OWNS--> Group Z  (is_active=false)  <--MEMBER_OF-- Student 1
    submission_1 (Student 1) --SUBMITTED_TO_GROUP--> Group X
    submission_2 (Student 2) --SUBMITTED_TO_GROUP--> Group Y

Expectations:
- Teacher A over submission_1 → match (submitted to their active group).
- Teacher B over submission_1 → no match: B teaches Student 1 in Group Y,
  but the entry was sent to Group X only (the multi-class case), and the
  inactive Group Z must not satisfy the `g.is_active = true` predicate.
- Teacher B over submission_2 → match.
- A request to a deactivated group grants nothing.
- Teacher A over submission_2 → no match until submission_2 is
  ``SUBMITTED_TO_TEACHER`` Teacher A directly — then a match, with no group
  of A's involved (the direct arm).
- Teacher over their own submission UID → no match (``student.uid <> teacher.uid``).
"""

import pytest

from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid


@pytest.fixture
async def teacher_review_fixture(neo4j_driver):
    """Seed two teachers, two groups, two students, two submissions + one inactive group."""
    teacher_a = seed_user_uid("test_trreview_teacher_a")
    teacher_b = seed_user_uid("test_trreview_teacher_b")
    student_1 = seed_user_uid("test_trreview_student_1")
    student_2 = seed_user_uid("test_trreview_student_2")
    group_x = "test.trreview-group-x"
    group_y = "test.trreview-group-y"
    group_z_inactive = "test.trreview-group-z"
    submission_1 = "ue.trreview-s1-submission"
    submission_2 = "ue.trreview-s2-submission"

    await neo4j_driver.execute_query(
        """
        MERGE (ta:User {uid: $teacher_a}) ON CREATE SET ta.title = $teacher_a SET ta.display_name = 'Teacher A'
        MERGE (tb:User {uid: $teacher_b}) ON CREATE SET tb.title = $teacher_b SET tb.display_name = 'Teacher B'
        MERGE (s1:User {uid: $student_1}) ON CREATE SET s1.title = $student_1 SET s1.display_name = 'Student 1'
        MERGE (s2:User {uid: $student_2}) ON CREATE SET s2.title = $student_2 SET s2.display_name = 'Student 2'

        MERGE (gx:Group {uid: $group_x})
          SET gx.name = 'Group X', gx.owner_uid = $teacher_a, gx.is_active = true
        MERGE (gy:Group {uid: $group_y})
          SET gy.name = 'Group Y', gy.owner_uid = $teacher_b, gy.is_active = true
        MERGE (gz:Group {uid: $group_z_inactive})
          SET gz.name = 'Group Z (inactive)', gz.owner_uid = $teacher_b, gz.is_active = false

        MERGE (ta)-[:OWNS]->(gx)
        MERGE (tb)-[:OWNS]->(gy)
        MERGE (tb)-[:OWNS]->(gz)
        MERGE (s1)-[:MEMBER_OF {role: 'student'}]->(gx)
        MERGE (s2)-[:MEMBER_OF {role: 'student'}]->(gy)
        MERGE (s1)-[:MEMBER_OF {role: 'student'}]->(gy)
        MERGE (s1)-[:MEMBER_OF {role: 'student'}]->(gz)

        MERGE (sub1:Entity:UserEntry {uid: $submission_1}) ON CREATE SET sub1.created_at = datetime(), sub1.updated_at = datetime()
          SET sub1.entity_type = 'user_entry',
              sub1.title = 'S1 submission',
              sub1.status = 'submitted',
              sub1.pipeline = 'teacher_review',
              sub1.user_uid = $student_1
        MERGE (sub2:Entity:UserEntry {uid: $submission_2}) ON CREATE SET sub2.created_at = datetime(), sub2.updated_at = datetime()
          SET sub2.entity_type = 'user_entry',
              sub2.title = 'S2 submission',
              sub2.status = 'submitted',
              sub2.pipeline = 'teacher_review',
              sub2.user_uid = $student_2

        MERGE (s1)-[:OWNS]->(sub1)
        MERGE (s2)-[:OWNS]->(sub2)
        MERGE (sub1)-[:SUBMITTED_TO_GROUP]->(gx)
        MERGE (sub2)-[:SUBMITTED_TO_GROUP]->(gy)
        """,
        teacher_a=teacher_a,
        teacher_b=teacher_b,
        student_1=student_1,
        student_2=student_2,
        group_x=group_x,
        group_y=group_y,
        group_z_inactive=group_z_inactive,
        submission_1=submission_1,
        submission_2=submission_2,
    )

    yield {
        "teacher_a": teacher_a,
        "teacher_b": teacher_b,
        "student_1": student_1,
        "student_2": student_2,
        "group_x": group_x,
        "group_y": group_y,
        "group_z_inactive": group_z_inactive,
        "submission_1": submission_1,
        "submission_2": submission_2,
    }

    await neo4j_driver.execute_query(
        """
        UNWIND $user_uids AS uid MATCH (u:User {uid: uid}) DETACH DELETE u
        """,
        user_uids=[teacher_a, teacher_b, student_1, student_2],
    )
    await neo4j_driver.execute_query(
        """
        UNWIND $group_uids AS uid MATCH (g:Group {uid: uid}) DETACH DELETE g
        """,
        group_uids=[group_x, group_y, group_z_inactive],
    )
    await neo4j_driver.execute_query(
        """
        UNWIND $entity_uids AS uid MATCH (e:Entity {uid: uid}) DETACH DELETE e
        """,
        entity_uids=[submission_1, submission_2],
    )


@pytest.fixture
def user_entry_backend(neo4j_driver):
    return build_production_backends(neo4j_driver)["user_entry_backend"]


@pytest.mark.asyncio
@pytest.mark.integration
class TestVerifyEntryAsksTeacher:
    async def test_teacher_with_shared_active_group_passes(
        self, user_entry_backend, teacher_review_fixture
    ):
        """submission_1 is SUBMITTED_TO_GROUP Teacher A's active Group X → access granted."""
        result = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_1"], teacher_review_fixture["teacher_a"]
        )
        assert not result.is_error
        assert len(result.value) == 1
        assert result.value[0]["has_access"] is True

    async def test_teacher_of_the_same_student_but_not_of_the_entry_is_blocked(
        self, user_entry_backend, teacher_review_fixture
    ):
        """Teacher B teaches Student 1 in active Group Y, yet submission_1 was
        sent to Group X only → empty result. The gate is the entry's own
        feedback request, never "share some group with the owner" (and the
        inactive Group Z must not satisfy the is_active predicate either)."""
        result = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_1"], teacher_review_fixture["teacher_b"]
        )
        assert not result.is_error
        assert result.value == []

    async def test_a_request_to_a_deactivated_group_grants_nothing(
        self, user_entry_backend, teacher_review_fixture, neo4j_driver
    ):
        """Submitting to Teacher B's inactive Group Z does not open the write."""
        await neo4j_driver.execute_query(
            """
            MATCH (sub:Entity {uid: $sub}), (gz:Group {uid: $gz})
            MERGE (sub)-[:SUBMITTED_TO_GROUP]->(gz)
            """,
            sub=teacher_review_fixture["submission_1"],
            gz=teacher_review_fixture["group_z_inactive"],
        )
        result = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_1"], teacher_review_fixture["teacher_b"]
        )
        assert not result.is_error
        assert result.value == []

    async def test_a_share_with_the_teachers_group_grants_no_write(
        self, user_entry_backend, teacher_review_fixture, neo4j_driver
    ):
        """SHARED_WITH_GROUP to Teacher B's active Group Y lets its members
        see the work; it asks nobody for feedback, so B still cannot write."""
        await neo4j_driver.execute_query(
            """
            MATCH (sub:Entity {uid: $sub}), (gy:Group {uid: $gy})
            MERGE (sub)-[:SHARED_WITH_GROUP]->(gy)
            """,
            sub=teacher_review_fixture["submission_1"],
            gy=teacher_review_fixture["group_y"],
        )
        result = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_1"], teacher_review_fixture["teacher_b"]
        )
        assert not result.is_error
        assert result.value == []

    async def test_teacher_blocked_from_own_submission_uid(
        self, user_entry_backend, teacher_review_fixture, neo4j_driver
    ):
        """Even if the teacher's own UID is somehow the submission owner, the
        ``student.uid <> teacher.uid`` predicate must reject — belt-and-braces
        against teachers reviewing their own uploads."""
        teacher_a = teacher_review_fixture["teacher_a"]
        self_owned = "ue_trreview_self_owned"
        await neo4j_driver.execute_query(
            """
            MERGE (ta:User {uid: $teacher_a}) ON CREATE SET ta.title = $teacher_a
            MATCH (gx:Group {uid: $group_x})
            MERGE (self:Entity:UserEntry {uid: $self_owned}) ON CREATE SET self.created_at = datetime(), self.updated_at = datetime() ON CREATE SET self.title = $self_owned
              SET self.entity_type = 'user_entry',
                  self.pipeline = 'teacher_review',
                  self.status = 'submitted'
            MERGE (ta)-[:OWNS]->(self)
            MERGE (self)-[:SUBMITTED_TO_GROUP]->(gx)
            """,
            teacher_a=teacher_a,
            group_x=teacher_review_fixture["group_x"],
            self_owned=self_owned,
        )
        try:
            result = await user_entry_backend.verify_entry_asks_teacher(self_owned, teacher_a)
            assert not result.is_error
            assert result.value == []
        finally:
            await neo4j_driver.execute_query(
                "MATCH (e:Entity {uid: $uid}) DETACH DELETE e", uid=self_owned
            )

    async def test_each_teacher_only_sees_own_group_members(
        self, user_entry_backend, teacher_review_fixture
    ):
        """Teacher B over Student 2 passes; Teacher A over Student 2 does not."""
        b_over_s2 = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_2"], teacher_review_fixture["teacher_b"]
        )
        a_over_s2 = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_2"], teacher_review_fixture["teacher_a"]
        )
        assert not b_over_s2.is_error
        assert len(b_over_s2.value) == 1
        assert not a_over_s2.is_error
        assert a_over_s2.value == []

    async def test_a_direct_request_admits_the_teacher_it_names(
        self, user_entry_backend, teacher_review_fixture, neo4j_driver
    ):
        """submission_2 asks none of Teacher A's groups; once it is
        ``SUBMITTED_TO_TEACHER`` A directly, A is admitted — the gate is the
        entry's feedback request in either form, not group membership. Teacher
        B's own admission is unchanged and B still cannot touch submission_1
        (the direct edge on submission_2 opens nothing else)."""
        before = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_2"], teacher_review_fixture["teacher_a"]
        )
        assert not before.is_error
        assert before.value == []

        await neo4j_driver.execute_query(
            """
            MATCH (sub:Entity {uid: $sub}), (ta:User {uid: $teacher_a})
            MERGE (sub)-[:SUBMITTED_TO_TEACHER]->(ta)
            """,
            sub=teacher_review_fixture["submission_2"],
            teacher_a=teacher_review_fixture["teacher_a"],
        )
        after = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_2"], teacher_review_fixture["teacher_a"]
        )
        assert not after.is_error
        assert len(after.value) == 1
        assert after.value[0]["has_access"] is True

        still_b = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_2"], teacher_review_fixture["teacher_b"]
        )
        assert not still_b.is_error
        assert len(still_b.value) == 1
        b_over_s1 = await user_entry_backend.verify_entry_asks_teacher(
            teacher_review_fixture["submission_1"], teacher_review_fixture["teacher_b"]
        )
        assert not b_over_s1.is_error
        assert b_over_s1.value == []
