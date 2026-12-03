"""
RevisedExercise Service
========================

Reads of RevisedExercises — targeted revision instructions that address
specific feedback gaps in the four-phase learning loop.

The flow:
    Exercise → UserEntry → EntryReport → RevisedExercise → UserEntry v2 → ...

A teacher sends a RevisedExercise from the review page, beside the report it
answers (``TeacherReviewService.request_revision``, ADR-091 N7, N8); nothing
edits or deletes it afterwards (N2). The student submits a new UserEntry
against the RevisedExercise via FULFILLS_EXERCISE (anchored to the root
Exercise) plus FULFILLS_REVISED_EXERCISE.
"""

from core.models.enums.metadata_enums import SearchVisibility
from core.models.enums.neo_labels import NeoLabel
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.exercises.revised_exercise_dto import RevisedExerciseDTO
from core.models.relationship_names import RelationshipName
from core.ports.curriculum_protocols import RevisedExerciseBackendOperations
from core.ports.query_types import RevisionChainResult, RevisionStanding
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.result_simplified import Result

logger = get_logger(__name__)


class RevisedExerciseService(BaseService[RevisedExerciseBackendOperations, RevisedExercise]):
    """
    Read service for RevisedExercises (targeted revision instructions).

    RevisedExercises are teacher-owned and addressed to one student
    (``student_uid``). They are stored as :Entity:RevisedExercise nodes with
    entity_type='revised_exercise'. Search and ``get_visible_to_user`` answer
    the owner and the addressee (``SearchVisibility.OWNER_OR_ADDRESSEE``); the
    revision itself is written by the review page's one door.
    """

    _config = DomainConfig(
        dto_class=RevisedExerciseDTO,
        model_class=RevisedExercise,
        search_fields=("title", "instructions"),
        search_order_by="created_at",
        user_ownership_relationship=RelationshipName.OWNS,
        # Owned by the teacher who sent it, addressed to the student it answers
        # (ADR-091 S1): both find it and open it. The by-UID read follows.
        search_visibility=SearchVisibility.OWNER_OR_ADDRESSEE,
        # The neighbours graph_aware_faceted_search attaches to each result; they
        # have no ownership wall (docs/roadmap/activity-links-registered-residuals.md § 7).
        graph_enrichment_patterns=(
            (
                RelationshipName.RESPONDS_TO_REPORT.value,
                NeoLabel.ENTITY.value,
                "responds_to_feedback",
            ),
            (RelationshipName.REVISES_EXERCISE.value, NeoLabel.ENTITY.value, "revises_exercise"),
            # A turn-in against a revision reaches it by FULFILLS_REVISED_EXERCISE
            # (its FULFILLS_EXERCISE anchors on the root exercise); one whose
            # original is gone reaches it by FULFILLS_EXERCISE. One union pattern
            # collects both.
            (
                f"{RelationshipName.FULFILLS_EXERCISE.value}|{RelationshipName.FULFILLS_REVISED_EXERCISE.value}",
                NeoLabel.ENTITY.value,
                "submissions",
                "incoming",
            ),
        ),
    )

    def __init__(
        self,
        backend: RevisedExerciseBackendOperations,
    ) -> None:
        """Initialize with the RevisedExercise backend."""
        super().__init__(backend, "revised_exercises")
        self.backend = backend
        self.logger = logger
        logger.info("RevisedExerciseService initialized")

    # ========================================================================
    # DOMAIN-SPECIFIC QUERIES (not part of CRUDOperations)
    # ========================================================================

    @with_error_handling("list_for_student", error_type="database")
    async def list_for_student(
        self, student_uid: str, teacher_uid: str | None = None
    ) -> Result[list[RevisedExercise]]:
        """List revised exercises targeting a specific student.

        Args:
            student_uid: The student whose revisions to list.
            teacher_uid: If provided, only return revisions owned by this teacher.
                Used by teacher-facing routes to prevent cross-teacher leakage.
                Omitted for student-facing routes (students see all their own revisions).
        """
        return await self.backend.list_for_student(student_uid, teacher_uid)

    @with_error_handling("get_by_report_uid", error_type="database")
    async def get_by_report_uid(self, report_uid: str) -> Result[RevisedExercise | None]:
        """Get the RevisedExercise responding to a given report, if any."""
        return await self.backend.get_by_report_uid(report_uid)

    @with_error_handling("get_revision_standing", error_type="database")
    async def get_revision_standing(self, uid: str) -> Result[RevisionStanding | None]:
        """What the revision page shows beside the revision (its state, what that rests on,
        the exercise's title, its successor, where the exchange opens), in one read.

        Not scoped: the caller reads it only after ``get_visible_to_user`` admitted the
        reader. Backend: ``RevisedExerciseBackend.get_revision_standing``.
        """
        return await self.backend.get_revision_standing(uid)

    @with_error_handling("get_revision_chain", error_type="database")
    async def get_revision_chain(
        self, exercise_uid: str, teacher_uid: str, student_uid: str | None = None
    ) -> Result[list[RevisionChainResult]]:
        """List an exercise's revisions for the teacher's own classrooms.

        Scoped to students in active groups the teacher owns — the same
        audience the revision write uses (ADR-040; #887 read-scope class).
        An out-of-classroom read is an empty chain, indistinguishable from
        a nonexistent exercise.
        """
        return await self.backend.get_revision_chain(exercise_uid, teacher_uid, student_uid)
