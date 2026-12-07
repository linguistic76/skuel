"""UserEntry UI Orchestrator (ADR-054)
======================================

Unified orchestrator for the UserEntry hub — the successor to the former
``SubmissionsOrchestrator`` + ``JournalOrchestrator``. Journal is a
``pipeline=TRANSCRIBE_AND_STRUCTURE`` flow on ``UserEntry``, not a
separate domain, so the previously-split orchestrators collapse into one.

All dependencies are required — bootstrap raises if any are missing
(Fail-Fast Dependency Philosophy).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.pipeline import Pipeline
from core.models.type_hints import UserUID
from core.utils.result_simplified import ErrorCategory, Errors, Result

if TYPE_CHECKING:
    from core.models.exercises.revised_exercise import RevisedExercise
    from core.models.report.activity_report import ActivityReport
    from core.models.report.entry_report import EntryReport
    from core.models.user_entry.user_entry import UserEntry
    from core.ports.curriculum_protocols import RevisedExerciseOperations
    from core.ports.query_types import (
        AnnotationResult,
        ExchangeThread,
        KnowledgeChip,
        KnowledgeEntryGroundingRow,
        OrganizerResult,
        ReportRevision,
        ReportTurnIn,
        ReviewStanding,
        RevisionStanding,
        StudentExchangeSummaries,
        SubmissionChain,
        TurnInRefusalRow,
    )
    from core.services.exercises.exercise_service import ExerciseService
    from core.services.report.activity_report_service import ActivityReportService
    from core.services.report.entry_report_service import EntryReportService
    from core.services.report.report_relationship_service import ReportRelationshipService
    from core.services.report.teacher_review_service import TeacherReviewService
    from core.services.user_entry.user_entry_service import UserEntryService
    from core.services.user_service import UserService


class EntryReportView(TypedDict):
    """What the report page draws, returned by :meth:`UserEntryOrchestrator.get_entry_report_view`.

    The report as its owner reads it — the name its author is shown by, the entry it answers,
    the revision sent with it — and, when it has a revision, that revision's standing: the read
    the revision page draws from, so the page's revision box and the revision page say the same.
    """

    report: EntryReport
    author_name: str | None
    turn_in: ReportTurnIn | None
    revision: ReportRevision | None
    standing: RevisionStanding | None


@dataclass(frozen=True)
class SubmitTarget:
    """What the Submit page names: the exercise (or revision) a turn-in will answer.

    ``sent_by_reader`` — the reader sent this revision, so only its student turns it in.
    ``refusal`` — why the turn-in door refuses the student a revision is addressed to a turn-in
    against it (``read_turn_in_refusal``); the page draws it in place of the form.
    """

    uid: str
    title: str
    is_revision: bool
    sent_by_reader: bool = False
    refusal: TurnInRefusalRow | None = None


class UserEntryOrchestrator:
    """Facade for the UserEntry UI layer.

    Collapses the former SubmissionsOrchestrator + JournalOrchestrator
    surfaces onto ``UserEntryService``, the single domain facade for all
    user-authored content.
    """

    def __init__(
        self,
        user_entry_service: UserEntryService,
        exercises_service: ExerciseService,
        teacher_review_service: TeacherReviewService,
        user_service: UserService,
        activity_report_service: ActivityReportService,
        revised_exercise_service: RevisedExerciseOperations,
        entry_report_service: EntryReportService,
        report_relationship_service: ReportRelationshipService,
    ) -> None:
        self._entries = user_entry_service
        self._exercises = exercises_service
        self._teacher_review = teacher_review_service
        self._user_service = user_service
        self._activity_report = activity_report_service
        self._revised_exercise = revised_exercise_service
        self._entry_report = entry_report_service
        self._report_relationship = report_relationship_service

    @property
    def user_service(self) -> UserService:
        """Expose user service for admin role checks in UI routes."""
        return self._user_service

    # ------------------------------------------------------------------
    # UserEntry reads
    # ------------------------------------------------------------------

    async def get_entry(self, uid: str, user_uid: UserUID) -> Result[UserEntry | None]:
        """Ownership-verified fetch of a single UserEntry."""
        return await self._entries.get_entry(uid, user_uid)

    async def get_entry_for_viewer(self, uid: str, user_uid: UserUID) -> Result[UserEntry]:
        """Audience-aware fetch of a single UserEntry — the owner or a recipient.

        The by-UID chokepoint (ADR-085 §2) under UserEntry's ``read_visibility``
        of OWNER_OR_AUDIENCE (ADR-088 §5): the owner opens it, and so does a
        recipient the share links name. Absent and out-of-audience are one
        NotFound. The caller decides what the viewer sees by comparing
        ``entry.user_uid`` with the viewer — a recipient never sees status,
        the processed body, feedback or the exchange (R6).
        """
        return await self._entries.get_visible_to_user(uid, user_uid)

    async def list_for_user(
        self,
        user_uid: UserUID,
        pipeline: Pipeline | None = None,
        status: EntityStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Result[list[UserEntry]]:
        """List a user's entries, optionally filtered by pipeline/status."""
        return await self._entries.list_for_user(
            user_uid=user_uid,
            pipeline=pipeline,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def list_exercise_entries(
        self, user_uid: UserUID, limit: int = 50
    ) -> Result[list[UserEntry]]:
        """Return the user's exercise submissions (FULFILLS_EXERCISE edge, any pipeline)."""
        return await self._entries.list_exercise_entries(user_uid=user_uid, limit=limit)

    async def list_knowledge_entries_with_grounding(
        self, user_uid: UserUID, limit: int = 500
    ) -> Result[list[KnowledgeEntryGroundingRow]]:
        """Knowledge-pipeline entries + their knowledge chips (newest first)."""
        return await self._entries.list_knowledge_entries_with_grounding(user_uid, limit)

    async def list_entry_knowledge_chips(
        self, entry_uid: str, user_uid: UserUID
    ) -> Result[list[KnowledgeChip]]:
        """The knowledge an entry the user owns is linked to, as chips."""
        return await self._entries.list_entry_knowledge_chips(entry_uid, user_uid)

    async def get_entry_organized_children(self, uid: str) -> Result[list[OrganizerResult]]:
        """Ordered ORGANIZES children of an entry — the emergent-MOC map.

        Renders as a card section on /gradebook/{uid} for ANY owned entry with
        ORGANIZES edges (vault ``moc: true`` files included). Not
        ownership-verified — the route gates on :meth:`get_entry` first.
        """
        return await self._entries.get_organized_children(uid)

    async def delete_entry(self, uid: str, user_uid: UserUID) -> Result[bool]:
        """Ownership-verified cascade delete."""
        return await self._entries.delete_entry(uid, user_uid)

    # ------------------------------------------------------------------
    # Exercises (the Submit page's target, instruction files)
    # ------------------------------------------------------------------

    async def get_submit_target(self, uid: str, user_uid: UserUID) -> Result[SubmitTarget]:
        """What the Submit page names for ``?exercise_uid=``: the exercise, or the revision, the caller may answer.

        An Exercise resolves through its audience-scoped read (ADR-085); a
        RevisedExercise through its own (``get_visible_to_user``: its owner, or
        the student it is addressed to), and is named by its ROOT exercise's
        title — the title the turn-in writer defaults to — falling back to the
        revision's own once the root is gone. Anything else, and anything the
        caller may not use, is one not-found, so a stranger's revision discloses
        nothing by its uid.

        A revision read by the teacher who sent it is ``sent_by_reader``, and is
        read no further. One read by the student it is addressed to carries why
        the turn-in door would refuse it, if it would; a refused revision's root
        title is not read, since no form names it.
        """
        exercise = await self._exercises.get_exercise_for_user(uid, user_uid)
        if exercise.is_ok:
            return Result.ok(SubmitTarget(uid=uid, title=exercise.value.title, is_revision=False))
        if exercise.expect_error().category is not ErrorCategory.NOT_FOUND:
            return Result.fail(exercise)

        revision = await self._revised_exercise.get_visible_to_user(uid, user_uid)
        if revision.is_error:
            if revision.expect_error().category is ErrorCategory.NOT_FOUND:
                return Result.fail(Errors.not_found(resource="Exercise", identifier=uid))
            return Result.fail(revision)
        rev = revision.value
        title = rev.title
        if rev.student_uid != user_uid:
            # The audience read admits the revision's owner and its addressee alone.
            return Result.ok(
                SubmitTarget(uid=uid, title=title, is_revision=True, sent_by_reader=True)
            )
        refusal = await self._entries.read_turn_in_refusal(uid, user_uid)
        if refusal.is_error:
            return Result.fail(refusal)
        if refusal.value is not None:
            return Result.ok(
                SubmitTarget(uid=uid, title=title, is_revision=True, refusal=refusal.value)
            )
        if rev.original_exercise_uid:
            root = await self._exercises.get_exercise_for_user(rev.original_exercise_uid, user_uid)
            if root.is_ok:
                title = root.value.title
        return Result.ok(SubmitTarget(uid=uid, title=title, is_revision=True))

    # ------------------------------------------------------------------
    # Reports & Reviews
    # ------------------------------------------------------------------

    async def generate_entry_response(
        self, entry_uid: str, user_uid: UserUID
    ) -> Result[EntryReport]:
        """Generate an LLM reflective response to a user's own journal entry (ADR-069).

        Delegates to :meth:`EntryReportService.generate_entry_response` — the
        service performs the ownership-verified fetch, journal-chain eligibility
        check, and persists a PRIVATE self-owned ENTRY_REPORT.
        """
        return await self._entry_report.generate_entry_response(entry_uid, user_uid)

    async def is_entry_response_eligible(self, entry: UserEntry) -> Result[bool]:
        """Whether ``entry`` can receive a reflective response (drives the UI button).

        Delegates to :meth:`EntryReportService.is_response_eligible` so the button
        shows for exactly the entries the respond POST accepts (ADR-069).
        """
        return await self._entry_report.is_response_eligible(entry)

    async def get_entry_chain(self, entry_uid: str) -> Result[SubmissionChain]:
        """Full submission chain for an entry: exercise, feedback, revisions.

        The ``exercise`` projection comes from the FULFILLS_EXERCISE edge —
        the writer's single source of truth (entry metadata never carried it).

        Backend: ReportRelationshipService.get_submission_chain.
        """
        return await self._report_relationship.get_submission_chain(entry_uid)

    async def get_exchange_thread(
        self,
        viewer_uid: UserUID,
        exercise_uid: str,
        student_uid: str | None = None,
    ) -> Result[ExchangeThread]:
        """One (student, root exercise) exchange for the /exchange thread view.

        The viewer reads their own exchange by default; passing another
        ``student_uid`` requires the viewer to have the student in an active
        owned group, or to have been asked for feedback by the student
        directly (``SUBMITTED_TO_TEACHER``, ADR-088 §9) — and the chain read
        is then scoped to the entries that ask the viewer (``asks_teacher``),
        so a multi-class student's work directed to another teacher stays
        invisible. Every denial (no authority, missing exercise,
        student never submitted, nothing shared with this viewer) collapses
        to the same not-found error, so the page can probe neither exercise
        existence nor other classrooms' work (404-not-403,
        OWNERSHIP_VERIFICATION.md). Operational failures propagate with
        their own category — an outage must never read as missing data.

        Backend: ReportRelationshipService.get_exchange_thread (one chain
        read); TeacherReviewService.verify_exchange_authority (the gate).
        """
        target_uid = student_uid or viewer_uid
        teacher_scope: str | None = None
        if target_uid != viewer_uid:
            authority = await self._teacher_review.verify_exchange_authority(
                teacher_uid=viewer_uid, student_uid=target_uid
            )
            if authority.is_error:
                # Only the gate's own FORBIDDEN verdict is the deliberately
                # hidden class; a database failure during the check is an
                # outage and keeps its category for the route's 500 branch.
                if authority.expect_error().category is not ErrorCategory.FORBIDDEN:
                    return Result.fail(authority)
                return Result.fail(Errors.not_found(resource="Exchange", identifier=exercise_uid))
            teacher_scope = viewer_uid
        return await self._report_relationship.get_exchange_thread(
            exercise_uid, target_uid, viewer_uid=teacher_scope
        )

    async def get_student_exchange_summaries(
        self, student_uid: UserUID
    ) -> Result[StudentExchangeSummaries]:
        """Every exchange the caller is in, one summary line each — the
        GradeBook page's single read (arc 2 C1). Self-view only: the
        authenticated user reads their own OWNS-scoped summaries.

        Backend: ReportRelationshipService.get_student_exchange_summaries.
        """
        return await self._report_relationship.get_student_exchange_summaries(student_uid)

    async def get_entry_review_standing(self, entry_uid: str) -> Result[ReviewStanding | None]:
        """One entry's derived review standing — the recipient card's
        "reviewed" badges (R2). Read after the audience read admitted the
        viewer; it grants nothing itself.

        Backend: ReportRelationshipService.get_entry_review_standing.
        """
        return await self._report_relationship.get_entry_review_standing(entry_uid)

    async def get_entry_responses(self, entry_uid: str) -> Result[list[dict[str, Any]]]:
        """List the EntryReports attached to an entry (the "Responses" section).

        Wires ``ReportRelationshipService.get_submission_chain`` — returns the
        chain's ``feedback`` projection (uid, title, processor_type, created_at)
        for each report pointing at this entry via REPORT_FOR.
        """
        chain_result = await self._report_relationship.get_submission_chain(entry_uid)
        if chain_result.is_error:
            return Result.fail(chain_result)
        return Result.ok(list(chain_result.value.get("feedback") or []))

    async def get_entries_awaiting_response(self, user_uid: UserUID) -> Result[list[str]]:
        """UIDs of journal-chain entries that have no report yet (Respond candidates).

        Wires ``ReportRelationshipService.get_pending_submissions`` with the
        journal-pipeline filter so exercise turn-ins (teacher_review) are
        excluded from the "awaiting a response" surface.
        """
        return await self._report_relationship.get_pending_submissions(
            user_uid,
            pipelines=[Pipeline.EXTRACT_ACTIVITIES, Pipeline.TRANSCRIBE_AND_STRUCTURE],
        )

    async def get_entry_report_view(
        self, report_uid: str, user_uid: UserUID
    ) -> Result[EntryReportView]:
        """The owner's view of a report, and the standing of the revision sent with it.

        A report is an owner read (ADR-088 §3): only the student it was
        written for opens it. Absent and not-owned are one not-found error, so
        the route renders the standard "Report not found" refusal without
        leaking existence. The revision's standing is not scoped
        (``get_revision_standing``), so it is read only after the owner read
        admitted the reader, and only for the revision that read found on the
        report: a refusal sends one statement, a page two with a revision, one
        without.
        """
        owned = await self._entry_report.get_for_user(report_uid, user_uid)
        if owned.is_error:
            return Result.fail(owned)
        row = owned.value
        standing: RevisionStanding | None = None
        if row["revision"] is not None:
            read = await self._revised_exercise.get_revision_standing(row["revision"]["uid"])
            if read.is_error:
                return Result.fail(read)
            standing = read.value
        return Result.ok(
            EntryReportView(
                report=row["report"],
                author_name=row["author_name"],
                turn_in=row["turn_in"],
                revision=row["revision"],
                standing=standing,
            )
        )

    # ------------------------------------------------------------------
    # Activity Reports
    # ------------------------------------------------------------------

    async def get_activity_report(self, uid: str, user_uid: UserUID) -> Result[ActivityReport]:
        """Fetch a single ActivityReport by UID, scoped to the owning user."""
        return await self._activity_report.get_for_user(uid, user_uid)

    async def get_activity_report_history(
        self, user_uid: UserUID, limit: int = 50
    ) -> Result[list[ActivityReport]]:
        """Fetch history of activity-based feedback."""
        return await self._activity_report.get_history(subject_uid=user_uid, limit=limit)

    async def annotate_activity_report(
        self,
        uid: str,
        user_uid: UserUID,
        annotation_mode: str,
        user_annotation: str | None = None,
        user_revision: str | None = None,
    ) -> Result[AnnotationResult]:
        """Save the owner's commentary (additive) or replacement text (revision) on a report."""
        return await self._activity_report.annotate(
            uid,
            user_uid,
            annotation_mode,
            user_annotation=user_annotation,
            user_revision=user_revision,
        )

    # ------------------------------------------------------------------
    # Revised Exercises
    # ------------------------------------------------------------------

    async def get_revised_exercise(self, uid: str, user_uid: UserUID) -> Result[RevisedExercise]:
        """The revision, for its owner or the student it is addressed to; NotFound otherwise.

        Absent and not-yours are the same NotFound (``get_visible_to_user``, ADR-085 §2).
        """
        return await self._revised_exercise.get_visible_to_user(uid, user_uid)

    async def get_revision_standing(self, uid: str) -> Result[RevisionStanding | None]:
        """What the revision page shows beside the revision, read after
        ``get_revised_exercise`` admitted the reader. ``None`` when no revision has the uid.

        Backend: ``RevisedExerciseBackend.get_revision_standing``.
        """
        return await self._revised_exercise.get_revision_standing(uid)

    async def list_revised_exercises(self, user_uid: UserUID) -> Result[list[RevisedExercise]]:
        """List all revisions created by the student."""
        return await self._revised_exercise.list_for_student(user_uid)
