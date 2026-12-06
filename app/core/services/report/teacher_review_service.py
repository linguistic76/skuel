"""
Teacher Review Service
=======================

Manages the teacher review workflow for assigned submissions.

A student's turn-in reaches the teacher as a feedback request —
``SUBMITTED_TO_GROUP`` to a group the teacher owns (ADR-088 §2), or
``SUBMITTED_TO_TEACHER`` to the teacher directly (§9); every review read and
write here gates on the entry asking this teacher, whichever link carried it.

When providing a report or requesting revision, an ENTRY_REPORT Entity node
is created and linked to the submission via REPORT_FOR. This makes every
report round a first-class graph entity — searchable, queryable, and
supporting revision cycles.

See: /docs/decisions/ADR-040-teacher-exercise-workflow.md
See: /docs/architecture/LEARNING_LOOP_ARCHITECTURE.md
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from core.events import publish_event
from core.events.learning_loop_events import (
    ReportSubmitted,
    UserEntryApproved,
    UserEntryRevisionRequested,
)
from core.models.enums.entity_enums import REVIEWABLE_ENTRY_STATUSES, EntityStatus, EntityType
from core.models.enums.learning_enums import AssessmentOutcome, MasteryImpact
from core.models.enums.pipeline import ReportSource
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import (
    ExerciseWithSubmissionCounts,
    GroupMemberProgress,
    ReportApprovalResult,
    ReportSubmitResult,
    ReviewQueueItem,
    RevisionRequestResult,
    StudentSubmissionItem,
    StudentSummaryItem,
    SubmissionDetailResult,
    SubmissionForExercise,
    TeacherDashboardStats,
    TeacherGroupStats,
)
from core.ports.report_protocols import (
    EntryReportBackendOperations,
    TeacherReviewExerciseQueries,
    TeacherReviewGroupQueries,
)
from core.ports.user_entry_protocols import UserEntryOperations
from core.utils.logging import get_logger
from core.utils.neo4j_props import coerce_int
from core.utils.result_simplified import Errors, Result
from core.utils.uid_generator import UIDGenerator

if TYPE_CHECKING:
    from core.ports.infrastructure_protocols import EventBusOperations
    from core.services.ps.ps_mastery_service import PsMasteryService
    from core.services.report.report_mastery_service import ReportMasteryService

logger = get_logger("skuel.services.teacher_review")

#: Why a teacher cannot request a revision (ADR-091 N7, N8). The review page
#: shows the same sentence in place of the revision form.
REVISION_NEEDS_EXERCISE = "A revision request needs an exercise; this work gets a report."
REVISION_NAMED_TEACHER_ONLY = "Only this exercise's teacher can request a revision."


def revision_refusal(exercise_teacher_uid: str | None, teacher_uid: str) -> str | None:
    """Why ``teacher_uid`` may not request a revision on the work, or ``None`` when they may.

    A revision revises the work's exercise, so work with no live exercise gets
    a report only (N7); and only the teacher that exercise names (its
    ``REVIEWED_BY`` teacher) may send one (N8). ``exercise_teacher_uid`` is
    the teacher detail read's column of that name.
    """
    if not exercise_teacher_uid:
        return REVISION_NEEDS_EXERCISE
    if exercise_teacher_uid != teacher_uid:
        return REVISION_NAMED_TEACHER_ONLY
    return None


def _review_queue_items(rows: list[Neo4jProperties]) -> list[ReviewQueueItem]:
    """Remap the queue's backend keys (``entry_uid``, ``exercise_title``) to the
    ``ReviewQueueItem`` public shape (``submission_uid``, ``exercise_name``) — the one surface
    UI consumers (``ui/teaching/types.queue_item_from_dict``) read."""
    # boundary: neo4j-rows — heterogeneous dict columns vary per query
    # (execute_query's own return type); viewed as dict[str, Any] so the typed
    # literal below builds without per-value casts.
    records: list[dict[str, Any]] = rows
    return [
        {
            "submission_uid": record["entry_uid"],
            "title": record["title"],
            "status": record["status"],
            "entity_type": record["entity_type"],
            "submitted_at": record["submitted_at"],
            "student_uid": record["student_uid"],
            "student_name": record["student_name"],
            "exercise_uid": record["exercise_uid"],
            "exercise_name": record["exercise_title"],
            "revision": record.get("revision"),
            "due_date": record["due_date"],
            "original_filename": record.get("original_filename"),
            "feedback_count": record["feedback_count"],
        }
        for record in records
    ]


class TeacherReviewService:
    """Service for teacher review of student submissions."""

    def __init__(
        self,
        user_entry_backend: UserEntryOperations,
        report_backend: EntryReportBackendOperations,
        exercise_backend: TeacherReviewExerciseQueries,
        group_backend: TeacherReviewGroupQueries,
        ku_interaction_service: PsMasteryService,
        report_mastery_service: ReportMasteryService,
        event_bus: EventBusOperations,
    ) -> None:
        """
        Initialize the teacher review service.

        Args:
            user_entry_backend: Backend for submission queries
            exercise_backend: Backend for exercise queries
            group_backend: Backend for group queries
            ku_interaction_service: KU interaction service for mastery updates
            report_mastery_service: Explicit mastery propagation service
            event_bus: Event bus for publishing review events
        """
        self.user_entry_backend = user_entry_backend
        self.report_backend = report_backend
        self.exercise_backend = exercise_backend
        self.group_backend = group_backend
        self.ku_interaction_service = ku_interaction_service
        self.report_mastery_service = report_mastery_service
        self.event_bus = event_bus

    async def get_review_queue(
        self,
        teacher_uid: str,
        status_filter: str | None = None,
    ) -> Result[list[ReviewQueueItem]]:
        """
        Get teacher's pending review queue.

        Returns the entries that ask this teacher for feedback — submitted to
        one of the teacher's groups or to the teacher directly (ADR-088 §2, §9)
        — whose pipeline is ``teacher_review``,
        one item per entry however many of the teacher's groups it asks.
        Empty when the teacher owns no groups or no entries have been submitted
        — does not leak the existence of unrelated students' submissions. A
        share with the group never queues.

        This is THE needs-review rule: the per-student page's Needs Review
        section reads the same rows for the student's own entries
        (``get_review_queue_for_student_entries``), so the queue and the student
        page always agree on what awaits review. Asked for ``revision_requested``
        it is the Waiting rule: an entry stays only while the revision answering
        it is still to do (``get_review_queue_by_groups``).

        Args:
            teacher_uid: Teacher UID
            status_filter: Optional single-status filter (e.g., "submitted").
                Defaults to ``REVIEWABLE_ENTRY_STATUSES`` when ``None``.

        Returns:
            Result containing list of review items (``ReviewQueueItem`` shape)
        """
        statuses = [status_filter] if status_filter else None
        result = await self.user_entry_backend.get_review_queue_by_groups(teacher_uid, statuses)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(_review_queue_items(result.value))

    async def get_review_queue_for_student_entries(
        self,
        teacher_uid: str,
        student_uid: str,
        entry_uids: list[str],
        status_filter: str | None = None,
    ) -> Result[list[ReviewQueueItem]]:
        """
        The review queue's items for the named entries of one student.

        An entry is kept only if the student owns it and it asks this teacher,
        whatever uids the caller names; from there the items are the queue's
        own (``get_review_queue``), the same rule for what awaits review and,
        asked for ``revision_requested``, for what waits for a resubmission.
        The student page names the entries its list holds
        (``get_student_submissions``). No uid reads nothing.

        Args:
            teacher_uid: Teacher UID
            student_uid: The student whose entries are named
            entry_uids: The entries to read
            status_filter: Optional single-status filter, as ``get_review_queue``

        Returns:
            Result containing list of review items (``ReviewQueueItem`` shape)
        """
        statuses = [status_filter] if status_filter else None
        result = await self.user_entry_backend.get_review_queue_for_student_entries(
            teacher_uid, student_uid, entry_uids, statuses
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(_review_queue_items(result.value))

    async def submit_report(
        self,
        report_uid: str,
        teacher_uid: str,
        feedback: str,
        file_path: str | None = None,
    ) -> Result[ReportSubmitResult]:
        """
        Submit teacher report for an entity.

        Creates an ENTRY_REPORT Entity node linked to the submission via REPORT_FOR
        and transitions submission status to COMPLETED.

        Args:
            report_uid: Submission UID to provide report for
            teacher_uid: Teacher providing report
            feedback: EntryReport text (read from uploaded .md file)
            file_path: Optional path to the uploaded .md report file

        Returns:
            Result containing report info
        """
        access_check = await self._verify_entry_asks_teacher(report_uid, teacher_uid)
        if access_check.is_error:
            return Result.fail(access_check)
        current = await self._refuse_superseded_copy(report_uid, teacher_uid)
        if current.is_error:
            return Result.fail(current)

        report_entity_uid = UIDGenerator.generate_random_uid("er")
        now = datetime.now().isoformat()

        allowed_from = [status.value for status in REVIEWABLE_ENTRY_STATUSES]
        result = await self.report_backend.create_report_node(
            {
                "report_uid": report_uid,
                "report_entity_uid": report_entity_uid,
                "author_uid": teacher_uid,
                "feedback": feedback,
                "report_file_path": file_path,
                # Composed backend-side into "Feedback on '{subject}'" (C3).
                "title_prefix": "Feedback on",
                "entity_type": EntityType.ENTRY_REPORT.value,
                "submission_status": EntityStatus.COMPLETED.value,
                "completed_status": EntityStatus.COMPLETED.value,
                "processor_type": ReportSource.HUMAN.value,
                "assessment_outcome": AssessmentOutcome.APPROVED.value,
                "allowed_from_statuses": allowed_from,
                "reviewing_teacher_uid": teacher_uid,
                "now": now,
            }
        )
        if result.is_error:
            return Result.fail(result)

        records = result.value
        if not records:
            return Result.fail(
                Errors.validation(
                    message=(
                        f"Cannot submit report: submission {report_uid} is not in a "
                        f"reviewable status (expected one of {allowed_from})"
                    ),
                    field="status",
                )
            )

        student_uid = str(records[0]["student_uid"])
        logger.info(
            f"Teacher {teacher_uid} submitted report {report_entity_uid} for submission {report_uid}"
        )

        await publish_event(
            self.event_bus,
            ReportSubmitted(
                submission_uid=report_uid,
                teacher_uid=teacher_uid,
                student_uid=student_uid,
                report_uid=report_entity_uid,
            ),
            logger,
        )

        return Result.ok(
            {
                "submission_uid": str(records[0]["uid"]),
                "status": str(records[0]["status"]),
                "report_uid": report_entity_uid,
                "feedback_submitted": True,
            }
        )

    async def request_revision(
        self,
        submission_uid: str,
        teacher_uid: str,
        notes: str,
        feedback_points: list[dict[str, str]],
        revision_rationale: str | None,
    ) -> Result[RevisionRequestResult]:
        """Ask the student to revise: an EntryReport and a RevisedExercise in one transaction.

        The one revision door (ADR-091 N7, N8). The work must turn in against an
        exercise, read from the gated detail and never from the caller, and that
        exercise must name this teacher (``REVIEWED_BY``); otherwise the request
        is refused with ``revision_refusal``'s sentence, the one the review page
        shows in place of the form. Work with no exercise gets a report only. The
        write statement decides the same rule again. If anything fails, no
        partial state is left behind: the student never sees "Revision
        Requested" without revision instructions.

        Args:
            submission_uid: Submission UID needing revision
            teacher_uid: Teacher requesting revision
            notes: Revision instructions text
            feedback_points: List of {category, detail} dicts
            revision_rationale: Why this revision was created
        """
        access_check = await self._verify_entry_asks_teacher(submission_uid, teacher_uid)
        if access_check.is_error:
            return Result.fail(access_check)
        current = await self._refuse_superseded_copy(submission_uid, teacher_uid)
        if current.is_error:
            return Result.fail(current)
        detail = current.value
        if detail is None:
            return Result.fail(
                Errors.not_found(
                    "Submission", submission_uid, reason="not awaiting this teacher's review"
                )
            )
        exercise_teacher = detail.get("exercise_teacher_uid")
        refusal = revision_refusal(str(exercise_teacher) if exercise_teacher else None, teacher_uid)
        if refusal is not None:
            return Result.fail(Errors.business(rule="revision_door", message=refusal))
        original_exercise_uid = str(detail["exercise_uid"])

        from core.models.enums.learning_enums import FeedbackCategory
        from core.models.exercises.revised_exercise import FeedbackPoint, RevisedExercise

        report_entity_uid = UIDGenerator.generate_random_uid("er")
        re_uid = UIDGenerator.generate_random_uid("re")
        now = datetime.now().isoformat()

        # Parse feedback points into domain objects for embedding text
        parsed_points: list[FeedbackPoint] = []
        for fp in feedback_points:
            try:
                cat = FeedbackCategory(fp["category"])
                parsed_points.append(FeedbackPoint(category=cat, detail=fp["detail"]))
            except ValueError:
                pass  # Skip invalid categories

        # Build RevisedExercise entity — the backend serializes it to node
        # properties (computed fields overridden in Cypher)
        re_entity = RevisedExercise(
            uid=re_uid,
            entity_type=EntityType.REVISED_EXERCISE,
            title="",  # Overridden in Cypher
            user_uid=UserUID(teacher_uid),
            # Mirrors the EntryReport's created_by stamp in the same Cypher —
            # the Shared-With-Me inbox resolves sharer attribution from it.
            created_by=teacher_uid,
            original_exercise_uid=original_exercise_uid,
            report_uid=report_entity_uid,
            instructions=notes,
            feedback_points=tuple(parsed_points),
            revision_rationale=revision_rationale,
            parent_entity_uid=report_entity_uid,
        )
        allowed_from = [status.value for status in REVIEWABLE_ENTRY_STATUSES]
        result = await self.report_backend.create_report_and_revised_exercise(
            {
                # Phase 1 params (EntryReport)
                "report_uid": submission_uid,
                "report_entity_uid": report_entity_uid,
                "author_uid": teacher_uid,
                "feedback": notes,
                "report_file_path": None,
                # Composed backend-side into "Revision requested on '{subject}'" (C3).
                "title_prefix": "Revision requested on",
                "entity_type": EntityType.ENTRY_REPORT.value,
                "submission_status": EntityStatus.REVISION_REQUESTED.value,
                "completed_status": EntityStatus.COMPLETED.value,
                "processor_type": ReportSource.HUMAN.value,
                "assessment_outcome": AssessmentOutcome.NEEDS_REVISION.value,
                "allowed_from_statuses": allowed_from,
                "reviewing_teacher_uid": teacher_uid,
                "now": now,
                # Phase 2 params (RevisedExercise) — re_props injected adapter-side
                "re_uid": re_uid,
                "original_exercise_uid": original_exercise_uid,
            },
            re_entity,
        )
        if result.is_error:
            return Result.fail(result)

        records = result.value
        if not records:
            return Result.fail(
                Errors.validation(
                    message=(
                        f"Cannot request revision: submission {submission_uid} is not in a "
                        f"revisable status (expected one of {allowed_from}), or its "
                        "exercise no longer names this teacher"
                    ),
                    field="status",
                )
            )

        record = records[0]
        student_uid = str(record["student_uid"])
        revision_number = coerce_int(record["revision_number"])

        logger.info(
            f"Teacher {teacher_uid} atomically created report {report_entity_uid} "
            f"+ revised exercise {re_uid} (revision {revision_number}) "
            f"for submission {submission_uid}"
        )

        # Publish events after successful transaction
        await publish_event(
            self.event_bus,
            UserEntryRevisionRequested(
                entity_uid=submission_uid,
                teacher_uid=teacher_uid,
                student_uid=student_uid,
                revision_notes=notes,
                metadata={"report_uid": report_entity_uid},
            ),
            logger,
        )

        from core.events.embedding_publisher import publish_embedding_requested
        from core.events.learning_loop_events import RevisedExerciseCreated

        await publish_event(
            self.event_bus,
            RevisedExerciseCreated(
                revised_exercise_uid=re_uid,
                teacher_uid=teacher_uid,
                student_uid=student_uid,
                original_exercise_uid=original_exercise_uid,
                report_uid=report_entity_uid,
                revision_number=revision_number,
            ),
            logger,
        )

        # Post-persist embedding refresh (ADR-074) — the background worker embeds async
        await publish_embedding_requested(
            self.event_bus, EntityType.REVISED_EXERCISE, re_entity, logger
        )

        return Result.ok(
            {
                "submission_uid": str(record["uid"]),
                "status": str(record["status"]),
                "report_uid": report_entity_uid,
                "revised_exercise_uid": re_uid,
                "student_uid": str(student_uid),
                "revision_number": revision_number,
            }
        )

    async def approve_report(
        self,
        report_uid: str,
        teacher_uid: str,
    ) -> Result[ReportApprovalResult]:
        """
        Approve a student submission (mark as COMPLETED).

        Also triggers mastery updates for any curriculum Ku linked via APPLIES_KNOWLEDGE.

        Args:
            report_uid: Submission UID to approve
            teacher_uid: Teacher approving

        Returns:
            Result containing updated submission info
        """
        access_check = await self._verify_entry_asks_teacher(report_uid, teacher_uid)
        if access_check.is_error:
            return Result.fail(access_check)
        current = await self._refuse_superseded_copy(report_uid, teacher_uid)
        if current.is_error:
            return Result.fail(current)

        now = datetime.now().isoformat()
        allowed_from = [EntityStatus.REVISION_REQUESTED.value]
        result = await self.user_entry_backend.approve_and_get_linked_kus(
            report_uid, now, EntityStatus.COMPLETED, allowed_from, teacher_uid
        )
        if result.is_error:
            return Result.fail(result)

        records = result.value
        if not records:
            return Result.fail(
                Errors.validation(
                    message=(
                        f"Cannot approve: submission {report_uid} is not in an "
                        f"approvable status (expected one of {allowed_from})"
                    ),
                    field="status",
                )
            )

        record = records[0]
        student_uid = UserUID(str(record["student_uid"] or ""))
        raw_ku_uids = record["linked_ku_uids"]
        linked_ku_uids: list[str] = (
            [str(uid) for uid in raw_ku_uids if uid] if isinstance(raw_ku_uids, list) else []
        )

        # Resolve MasteryImpact from the linked Exercise (default MODERATE for backward compat)
        raw_impact = record.get("mastery_impact")
        impact = MasteryImpact.from_value(raw_impact)

        # Explicitly propagate mastery using ReportMasteryService
        propagate_result = await self.report_mastery_service.propagate_mastery(
            submission_uid=report_uid,
            user_uid=student_uid,
            linked_ku_uids=linked_ku_uids,
            mastery_impact=impact,
            method="ku_approval",
        )
        mastered_count = propagate_result.value if propagate_result.is_ok else 0

        logger.info(f"Teacher {teacher_uid} approved submission {report_uid}")

        await publish_event(
            self.event_bus,
            UserEntryApproved(
                entity_uid=report_uid,
                teacher_uid=teacher_uid,
                student_uid=student_uid,
                mastered_ku_count=mastered_count,
            ),
            logger,
        )

        return Result.ok(
            {
                "submission_uid": str(record["uid"]),
                "status": str(record["status"]),
                "approved": True,
                "mastered_ku_count": mastered_count,
            }
        )

    async def get_exercises_with_submission_counts(
        self,
        teacher_uid: str,
    ) -> Result[list[ExerciseWithSubmissionCounts]]:
        """
        Get teacher's exercises with submission and reviewed counts.

        Args:
            teacher_uid: Teacher UID

        Returns:
            Result containing list of exercise dicts with uid, title,
            created_at, total_count, reviewed_count, pending_count
        """
        result = await self.exercise_backend.get_exercises_with_submission_counts(teacher_uid)
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "uid": record["uid"],
                "title": record["title"],
                "created_at": record["created_at"],
                "total_count": record["total_count"],
                "reviewed_count": record["reviewed_count"],
                "pending_count": record["pending_count"],
            }
            for record in result.value
        ]

        return Result.ok(cast("list[ExerciseWithSubmissionCounts]", items))

    async def get_submissions_for_exercise(
        self,
        exercise_uid: str,
        teacher_uid: str,
    ) -> Result[list[SubmissionForExercise]]:
        """
        Get submissions against a specific exercise, scoped to the teacher's classroom.

        Args:
            exercise_uid: Exercise UID to fetch submissions for
            teacher_uid: Requesting teacher — only submissions submitted to a
                group this teacher owns are returned (cross-teacher isolation)

        Returns:
            Result containing list of submission dicts with student info
            and feedback count
        """
        result = await self.user_entry_backend.get_entries_for_exercise_review(
            exercise_uid, teacher_uid
        )
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "uid": record["uid"],
                "title": record["title"],
                "original_filename": record["original_filename"],
                "status": record["status"],
                "created_at": record["created_at"],
                "student_uid": record["student_uid"],
                "student_name": record["student_name"],
                "feedback_count": record["feedback_count"],
                "revision": record.get("revision"),
            }
            for record in result.value
        ]

        return Result.ok(cast("list[SubmissionForExercise]", items))

    async def get_students_summary(
        self,
        teacher_uid: str,
    ) -> Result[list[StudentSummaryItem]]:
        """
        Get students who have submitted work to this teacher's groups, with counts.

        Args:
            teacher_uid: Teacher UID

        Returns:
            Result containing list of student dicts with submission_count,
            reviewed_count, pending_count, ordered by pending descending
        """
        result = await self.user_entry_backend.get_students_summary(teacher_uid)
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "student_uid": record["student_uid"],
                "student_name": record["student_name"],
                "submission_count": record["submission_count"],
                "reviewed_count": record["reviewed_count"],
                "pending_count": record["pending_count"],
            }
            for record in result.value
        ]

        return Result.ok(cast("list[StudentSummaryItem]", items))

    async def get_student_submissions(
        self,
        teacher_uid: str,
        student_uid: str,
    ) -> Result[list[StudentSubmissionItem]]:
        """
        Get a classroom student's submissions to this teacher, gated per entry.

        Two gates. The student must be in the teacher's classroom
        (``verify_teacher_authority`` — the student page's gate; a feedback
        request filed with the teacher directly does not open it, ADR-088 §9),
        refused with ``forbidden`` — the same answer for a uid that names no
        student. Then each entry must itself ask this teacher (``asks_teacher``
        — the gate the detail read uses), so a student's other work never
        appears; empty when none qualifies, a genuinely empty history.

        Args:
            teacher_uid: Teacher UID (load-bearing; gates the read)
            student_uid: Student UID

        Returns:
            Result containing list of submission dicts with exercise context
            and feedback count
        """
        classroom = await self.verify_teacher_authority(teacher_uid, student_uid)
        if classroom.is_error:
            return Result.fail(classroom)
        result = await self.user_entry_backend.get_student_entries_for_teacher(
            teacher_uid, student_uid
        )
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "uid": record["uid"],
                "title": record["title"],
                "original_filename": record["original_filename"],
                "status": record["status"],
                "created_at": record["created_at"],
                "feedback_count": record["feedback_count"],
                "exercise_uid": record["exercise_uid"],
                "exercise_title": record["exercise_title"],
                "revision": record.get("revision"),
            }
            for record in result.value
        ]

        return Result.ok(cast("list[StudentSubmissionItem]", items))

    async def get_submission_detail(
        self,
        submission_uid: str,
        teacher_uid: str,
    ) -> Result[SubmissionDetailResult]:
        """
        Get full detail of a submission for teacher review.

        Gated by the entry's feedback request at the backend layer: empty when
        the submission asks this teacher nothing (no active group they own, no
        direct request).
        Empty maps to ``Errors.not_found`` (404) so a teacher outside the
        student's group cannot distinguish "submission does not exist" from
        "exists but belongs to another teacher's student".

        Args:
            submission_uid: Submission UID
            teacher_uid: Teacher UID (load-bearing; gates the read)

        Returns:
            Result containing submission detail dict
        """
        result = await self.user_entry_backend.get_entry_detail_for_teacher(
            submission_uid, teacher_uid
        )
        if result.is_error:
            return Result.fail(result)

        # boundary: neo4j-rows — heterogeneous dict columns vary per query
        # (execute_query's own return type); viewed as dict[str, Any] so the typed
        # literal below builds without per-value casts.
        records: list[dict[str, Any]] = result.value
        if not records:
            return Result.fail(
                Errors.not_found(
                    "Submission",
                    submission_uid,
                    reason="missing or not submitted to this teacher's groups",
                )
            )

        record = records[0]
        detail: SubmissionDetailResult = {
            "uid": record["uid"],
            "title": record["title"],
            "content": record["content"],
            "processed_content": record["processed_content"],
            "original_filename": record["original_filename"],
            "entity_type": record["entity_type"],
            "status": record["status"],
            "created_at": record["created_at"],
            "student_uid": record["student_uid"],
            "student_name": record["student_name"],
            "exercise_uid": record["exercise_uid"],
            "exercise_title": record["exercise_title"],
            "revision": record.get("revision"),
            "exercise_instructions": record["exercise_instructions"],
            "file_path": record.get("file_path"),
            "superseded": bool(record.get("superseded")),
            "revision_refusal": revision_refusal(record.get("exercise_teacher_uid"), teacher_uid),
        }
        return Result.ok(detail)

    async def get_dashboard_stats(
        self,
        teacher_uid: str,
    ) -> Result[TeacherDashboardStats]:
        """
        Get at-a-glance stats for the teacher dashboard.

        Returns pending review count, total submissions, distinct students,
        the exercises naming them their teacher, and groups owned.

        Args:
            teacher_uid: Teacher UID

        Returns:
            Result containing stats dict
        """
        result = await self.user_entry_backend.get_dashboard_stats(teacher_uid)
        if result.is_error:
            return Result.fail(result)

        # boundary: neo4j-rows — heterogeneous dict columns vary per query
        # (execute_query's own return type); viewed as dict[str, Any] so the typed
        # stat literal below builds without per-value casts.
        records: list[dict[str, Any]] = result.value
        if not records:
            return Result.ok(
                {
                    "pending_count": 0,
                    "total_students": 0,
                    "total_exercises": 0,
                    "total_groups": 0,
                }
            )

        record = records[0]
        return Result.ok(
            {
                "pending_count": record["pending_count"] or 0,
                "total_students": record["total_students"] or 0,
                "total_exercises": record["total_exercises"] or 0,
                "total_groups": record["total_groups"] or 0,
            }
        )

    async def get_teacher_groups_with_stats(
        self,
        teacher_uid: str,
    ) -> Result[list[TeacherGroupStats]]:
        """
        Get teacher's groups with member, exercise, and pending submission counts.

        Args:
            teacher_uid: Teacher UID

        Returns:
            Result containing list of group stat dicts
        """
        result = await self.group_backend.get_teacher_groups_with_stats(teacher_uid)
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "uid": record["uid"],
                "name": record["name"],
                "description": record["description"],
                "is_active": record["is_active"],
                "member_count": record["member_count"] or 0,
                "exercise_count": record["exercise_count"] or 0,
                "pending_count": record["pending_count"] or 0,
            }
            for record in result.value
        ]

        return Result.ok(cast("list[TeacherGroupStats]", items))

    async def get_group_detail(
        self,
        group_uid: str,
        teacher_uid: str,
    ) -> Result[list[GroupMemberProgress]]:
        """
        Get members of a teacher's group with their submission progress.

        Access-checked: only succeeds if teacher owns the group.

        Args:
            group_uid: Group UID
            teacher_uid: Teacher UID (ownership checked)

        Returns:
            Result containing list of member progress items
        """
        result = await self.group_backend.get_group_detail(group_uid, teacher_uid)
        if result.is_error:
            return Result.fail(result)

        items = [
            {
                "user_uid": record["user_uid"],
                "user_name": record["user_name"],
                "role": record["role"],
                "joined_at": record["joined_at"],
                "submission_count": record["submission_count"] or 0,
                "reviewed_count": record["reviewed_count"] or 0,
                "pending_count": record["pending_count"] or 0,
            }
            for record in result.value
        ]

        return Result.ok(cast("list[GroupMemberProgress]", items))

    # ========================================================================
    # PRIVATE HELPERS
    # ========================================================================

    async def get_report_file_path(self, report_uid: str, teacher_uid: str) -> Result[str | None]:
        """Report file path, gated by the teacher's authority over the reviewed entry.

        The role gate on the download route answers "may you review at all",
        never "whose feedback"; this answers the second question. The teacher
        is admitted when the reviewed entry's owner is in their classroom
        (``in_classroom``) or when the entry asks them for feedback
        (``asks_teacher`` — a group they own, or a direct request, ADR-088 §9).
        Returns ``None`` when the report is missing or the teacher has neither,
        so the download route yields a 404 either way (a denied read must not
        read as a missing-file success either).

        Backend: UserEntryBackend.get_report_file_path
        """
        return await self.user_entry_backend.get_report_file_path(report_uid, teacher_uid)

    async def _refuse_superseded_copy(
        self, submission_uid: str, teacher_uid: str
    ) -> Result[Neo4jProperties | None]:
        """A copy with a newer version this teacher can see is history — no review action lands on it.

        The review writers (feedback, a revision request, Approve) call this after
        the access gate, so every caller — a stale tab, a crafted POST, the
        offline import — is told why a history copy takes no action.
        Supersession is the queue's own collapse rule, read through the teacher
        detail (``superseded``). The write statements hold the same rule
        themselves (``SUPERSEDED_COPY`` for ``reviewing_teacher_uid``), so a
        newer copy filed between this read and the write still refuses it.
        On a current copy it returns the teacher detail row it read (``None``
        when the detail read has none), so a writer needing more of the row
        reads it once.

        Backend: UserEntryBackend.get_entry_detail_for_teacher
        """
        result = await self.user_entry_backend.get_entry_detail_for_teacher(
            submission_uid, teacher_uid
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if rows and rows[0].get("superseded"):
            return Result.fail(
                Errors.business(
                    rule="superseded_copy",
                    message=(
                        "A newer version of this work has been handed in — this copy is "
                        "history and takes no review action."
                    ),
                )
            )
        return Result.ok(rows[0] if rows else None)

    async def _verify_entry_asks_teacher(
        self,
        report_uid: str,
        teacher_uid: str,
    ) -> Result[bool]:
        """Verify the submission asks this teacher for feedback (the review-write gate).

        The entry must ask this teacher for feedback — ``SUBMITTED_TO_GROUP`` an
        active group the teacher owns, or ``SUBMITTED_TO_TEACHER`` the teacher —
        the authority the queue and the detail read carry (ADR-088 §2, §9),
        so a teacher can write on exactly what they can open. Maps empty
        backend results to ``Errors.not_found(...)`` (404) so a teacher outside
        that audience cannot distinguish between "submission does not exist"
        and "submission exists but was sent to another teacher."

        Backend: UserEntryBackend.verify_entry_asks_teacher
        """
        result = await self.user_entry_backend.verify_entry_asks_teacher(report_uid, teacher_uid)
        if result.is_error:
            return Result.fail(result)

        if not result.value:
            return Result.fail(
                Errors.not_found(
                    "Submission",
                    report_uid,
                    reason=f"teacher {teacher_uid} has no review access",
                )
            )

        return Result.ok(True)

    async def verify_exchange_authority(
        self,
        teacher_uid: str,
        student_uid: str,
    ) -> Result[bool]:
        """Verify the teacher may open the student's exchange threads (ADR-088 §9).

        The student is in the teacher's classroom, or filed a feedback request
        with the teacher directly — the exchange read then shows only the
        entries that ask this teacher. Refused with ``forbidden``, the same
        contract as ``verify_teacher_authority``.

        Backend: UserEntryBackend.verify_teacher_exchange_authority
        """
        result = await self.user_entry_backend.verify_teacher_exchange_authority(
            teacher_uid, student_uid
        )
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(
                Errors.forbidden(
                    action="verify_exchange_authority",
                    reason=f"Teacher {teacher_uid} has no exchange with student {student_uid}",
                )
            )
        return Result.ok(True)

    async def verify_teacher_authority(
        self,
        teacher_uid: str,
        student_uid: str,
    ) -> Result[bool]:
        """Verify the student is in the teacher's classroom (an active group the teacher owns).

        The student-level gate — the student page and its knowledge tab. A
        feedback request filed with the teacher directly does not grant it
        (ADR-088 §9).
        """
        result = await self.user_entry_backend.verify_teacher_authority(teacher_uid, student_uid)
        if result.is_error:
            return Result.fail(result)

        if not result.value:
            return Result.fail(
                Errors.forbidden(
                    action="verify_teacher_authority",
                    reason=f"Teacher {teacher_uid} does not have authority over student {student_uid}",
                )
            )

        return Result.ok(True)
