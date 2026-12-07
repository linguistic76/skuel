"""Tests for UserEntryService (ADR-054)."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.interaction_enums import InteractionResult
from core.models.enums.learning_enums import TurnInRefusal
from core.models.enums.metadata_enums import Visibility
from core.models.enums.pipeline import Pipeline
from core.models.user_entry.submitted_copy import SubmittedCopy
from core.models.user_entry.user_entry import UserEntry
from core.models.user_entry.user_entry_request import (
    UserEntryCreateRequest,
    UserEntryUpdateRequest,
)
from core.ports.query_types import AppliedKnowledgeWriteRow
from core.ports.sharing_protocols import SharingBackendOperations
from core.services.user_entry.user_entry_service import ShareOutcome, UserEntryService
from core.utils.result_simplified import ErrorCategory, Errors, Result


def _make_entry(**kwargs) -> UserEntry:
    defaults = dict(
        uid="ue_test_1",
        title="Entry",
        user_uid="user_1",
        pipeline=Pipeline.NONE,
    )
    defaults.update(kwargs)
    return UserEntry(**defaults)  # type: ignore[arg-type]


def _make_backend(entry: UserEntry | None = None) -> MagicMock:
    entry = entry or _make_entry()
    backend = MagicMock()
    backend.create = AsyncMock(return_value=Result.ok(entry))
    backend.upsert = AsyncMock(return_value=Result.ok(entry))
    backend.create_with_exercise_link = AsyncMock(return_value=Result.ok(entry))
    backend.add_relationship = AsyncMock(return_value=Result.ok(True))
    backend.get = AsyncMock(return_value=Result.ok(entry))
    backend.update = AsyncMock(return_value=Result.ok(entry))
    backend.delete = AsyncMock(return_value=Result.ok(True))
    backend.health_check = AsyncMock(return_value=Result.ok(True))
    # The turn-in door's reason for a refused turn-in against a revision: none by default.
    backend.read_turn_in_refusal = AsyncMock(return_value=Result.ok(None))
    return backend


def _make_sharing_service() -> MagicMock:
    svc = MagicMock()
    svc.share = AsyncMock(return_value=Result.ok(True))
    svc.share_with_group = AsyncMock(return_value=Result.ok(True))
    # The feedback request (SUBMITTED_TO_GROUP); the bool is ``created``.
    svc.submit_to_group = AsyncMock(return_value=Result.ok(True))
    # The feedback request to one teacher (SUBMITTED_TO_TEACHER); the bool is ``created``.
    svc.submit_to_teacher = AsyncMock(return_value=Result.ok(True))
    # spec_set: a read the backend does not have cannot be faked into existence.
    backend = MagicMock(spec_set=SharingBackendOperations)
    # An exercise turn-in reaches the exercise's named teacher by default (ADR-091
    # S3): ``teachers`` must resolve to a teacher or the request is refused before
    # the write. Tests about an exercise naming no teacher narrow this themselves.
    backend.query_exercise_teacher = AsyncMock(
        return_value=Result.ok([{"teacher_uid": "user_teacher"}])
    )
    backend.query_user_can_use_exercise = AsyncMock(return_value=Result.ok(True))
    # Default: referenced predecessor entry is owned by the canonical test user
    # (user_1), so validate_references' TRANSFORMS ownership check passes.
    backend.query_entity_owner = AsyncMock(return_value=Result.ok("user_1"))
    svc.backend = backend

    # R8 lookups: every ``user:<name>`` names the co-member ``user_<name>``,
    # and every group named is reachable — tests narrow these where the
    # refusal is the point.
    async def _resolve(owner_uid: str, username: str) -> Result[str | None]:
        return Result.ok(f"user_{username}")

    async def _reachable(user_uid: str, group_uids: list[str]) -> Result[frozenset[str]]:
        return Result.ok(frozenset(group_uids))

    svc.resolve_co_member = AsyncMock(side_effect=_resolve)
    svc.reachable_groups = AsyncMock(side_effect=_reachable)
    return svc


def _make_interaction_service() -> MagicMock:
    svc = MagicMock()
    svc.create_interaction = AsyncMock(return_value=Result.ok(True))
    svc.record_result = AsyncMock(return_value=Result.ok(True))
    return svc


def _make_service(
    backend=None,
    sharing_service=None,
    interaction_service=None,
    user_service=None,
) -> UserEntryService:
    return UserEntryService(
        backend=backend or _make_backend(),
        sharing_service=sharing_service,
        interaction_service=interaction_service,
        user_service=user_service,
    )


def _make_user_service_for_role(role) -> MagicMock:
    """Build a user_service that returns a User with the given role via has_permission."""
    user = MagicMock()
    user.has_permission = role.has_permission
    svc = MagicMock()
    svc.get_user = AsyncMock(return_value=Result.ok(user))
    return svc


class TestValidateAudience:
    """Guardrail: TEACHER_REVIEW must resolve to a real audience (ADR §3)."""

    @pytest.mark.asyncio
    async def test_teacher_review_reaching_no_teacher_fails_before_the_write(self):
        """An absent audience means ``teachers``; a student in no group has
        none, and the refusal lands before anything persists."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Naked turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "reached no teacher" in str(result.expect_error()).lower()
        backend.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_teacher_review_with_exercise_uid_passes(self):
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Exercise turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_foo",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok

    @pytest.mark.asyncio
    async def test_teacher_review_with_explicit_groups_passes(self):
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Group turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            audience="teacher:group_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok

    @pytest.mark.asyncio
    async def test_teacher_review_with_only_a_group_share_is_refused(self):
        """A share is not a feedback target (R5); ``group:`` is never silently
        re-typed into a request — the refusal points at ``teacher:<group_uid>``."""
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Shared, not submitted",
            pipeline=Pipeline.TEACHER_REVIEW,
            audience="group:group_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "teacher:<group_uid>" in str(result.expect_error())

    @pytest.mark.asyncio
    async def test_pipeline_none_with_no_audience_passes(self):
        """Plain NONE submissions don't need an audience — default PRIVATE."""
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(title="Private note", pipeline=Pipeline.NONE)
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok


class TestJournalSharingPolicy:
    """ADR-054 §5: TRANSCRIBE_AND_STRUCTURE is PRIVATE by policy."""

    @pytest.mark.asyncio
    async def test_journal_with_no_audience_passes(self):
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Morning reflection",
            pipeline=Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path="/tmp/x.mp3",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok

    @pytest.mark.asyncio
    async def test_journal_with_a_group_share_rejected(self):
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Reflection",
            pipeline=Pipeline.TRANSCRIBE_AND_STRUCTURE,
            audience="group:g1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "private" in str(result.expect_error()).lower()

    @pytest.mark.asyncio
    async def test_journal_with_a_person_share_rejected(self):
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Reflection",
            pipeline=Pipeline.TRANSCRIBE_AND_STRUCTURE,
            audience="user:peer",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error

    @pytest.mark.asyncio
    async def test_journal_with_public_rejected(self):
        service = _make_service(sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Reflection",
            pipeline=Pipeline.TRANSCRIBE_AND_STRUCTURE,
            audience="public",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error

    @pytest.mark.asyncio
    async def test_journal_with_a_feedback_target_is_not_a_share(self):
        """Submit is not Share (ADR-088 §1): ``teachers`` on a private pipeline
        is allowed and, off TEACHER_REVIEW, writes no link."""
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Reflection",
            pipeline=Pipeline.TRANSCRIBE_AND_STRUCTURE,
            audience="teachers",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        sharing.submit_to_group.assert_not_called()
        sharing.share_with_group.assert_not_called()

    def test_pipeline_allows_sharing_matrix(self):
        """The policy: TRANSCRIBE_AND_STRUCTURE and REFERENCE are private; every other member shares.

        Pinned over the whole enum so a new member must declare its side —
        ``Pipeline.JOURNAL`` (deleted 2026-09-02) sat unasserted here for months.
        """
        private = {Pipeline.TRANSCRIBE_AND_STRUCTURE, Pipeline.REFERENCE}
        for pipeline in Pipeline:
            assert pipeline.allows_sharing() is (pipeline not in private), pipeline


class TestCreateEntryRouting:
    """Service routes create calls based on exercise link presence."""

    @pytest.mark.asyncio
    async def test_no_exercise_uses_plain_create(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(title="Note", pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        backend.create.assert_awaited_once()
        backend.create_with_exercise_link.assert_not_called()
        # Sharer attribution (arc 2 C4): the entry crosses the boundary
        # stamped with its author — direct shares resolve sharer from it.
        entry = backend.create.call_args[0][0]
        assert entry.created_by == "user_1"

    @pytest.mark.asyncio
    async def test_with_exercise_uses_linked_create(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        backend.create_with_exercise_link.assert_awaited_once()
        backend.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_unauthorized_exercise_reference_is_rejected(self):
        """create_entry must reject an exercise the caller can't use.

        Security regression: without validate_references a caller could attach an
        entry to another user's exercise (cross-tenant leak via auto-share). The
        entry must NOT be persisted when access is denied.
        """
        backend = _make_backend()
        sharing = _make_sharing_service()
        sharing.backend.query_user_can_use_exercise = AsyncMock(return_value=Result.ok(False))
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Turn-in for someone else's exercise",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_not_mine",
        )
        result = await service.create_entry(request, user_uid="user_attacker")
        assert result.is_error
        assert result.expect_error().category is ErrorCategory.FORBIDDEN
        backend.create_with_exercise_link.assert_not_called()
        backend.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_refused_turn_in_against_a_revision_answers_the_doors_reason(self):
        """A refused reference check on a revision its page offers no turn-in is answered with
        the door's reason, and nothing is written."""
        backend = _make_backend()
        backend.read_turn_in_refusal = AsyncMock(
            return_value=Result.ok(
                {"refusal": TurnInRefusal.REVISION_CLOSED, "newer_revision": None}
            )
        )
        sharing = _make_sharing_service()
        sharing.backend.query_user_can_use_exercise = AsyncMock(return_value=Result.ok(False))
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Again", pipeline=Pipeline.TEACHER_REVIEW, fulfills_exercise_uid="re_1"
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.expect_error().code == "BUSINESS_REVISION_CLOSED"
        backend.read_turn_in_refusal.assert_awaited_once_with("re_1", "user_1")
        backend.create_with_exercise_link.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_reference_check_that_failed_is_answered_as_it_failed(self):
        """A check that failed (the database) is no refusal: its error is the answer, and the
        door's reason is not read."""
        backend = _make_backend()
        backend.read_turn_in_refusal = AsyncMock(
            return_value=Result.ok(
                {"refusal": TurnInRefusal.REVISION_CLOSED, "newer_revision": None}
            )
        )
        sharing = _make_sharing_service()
        sharing.backend.query_user_can_use_exercise = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="query_user_can_use_exercise", message="timeout")
            )
        )
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Again", pipeline=Pipeline.TEACHER_REVIEW, fulfills_exercise_uid="re_1"
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.expect_error().category is ErrorCategory.DATABASE
        backend.read_turn_in_refusal.assert_not_awaited()
        backend.create_with_exercise_link.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_writer_mints_the_revision(self):
        """The service names the exercise and nothing else — no ordinal of its own."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Retry",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        kwargs = backend.create_with_exercise_link.await_args.kwargs
        assert set(kwargs) == {"entry", "exercise_uid"}
        assert kwargs["exercise_uid"] == "ex_1"

    @pytest.mark.asyncio
    async def test_a_refused_turn_in_write_fails_the_turn_in(self):
        """A writer that could not mint a revision leaves no entry reported as created."""
        backend = _make_backend()
        backend.create_with_exercise_link = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="create_with_exercise_link", message="lock timeout")
            )
        )
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Retry",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        backend.create.assert_not_called()


class TestTitleRule:
    """The title is the student's (Submit & Share arc PR 7 ruling).

    A turn-in with none goes to the writer empty, which titles it from the
    snapshot; a non-turn-in with none takes its upload's filename.
    """

    @pytest.mark.asyncio
    async def test_a_typed_title_is_kept_on_a_turn_in(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="My own words",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            original_filename="draft.md",
        )
        await service.create_entry(request, user_uid="user_1")
        assert backend.create_with_exercise_link.await_args.kwargs["entry"].title == "My own words"

    @pytest.mark.asyncio
    async def test_an_untitled_turn_in_goes_to_the_writer_empty(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            original_filename="draft.md",
        )
        await service.create_entry(request, user_uid="user_1")
        assert backend.create_with_exercise_link.await_args.kwargs["entry"].title == ""

    @pytest.mark.asyncio
    async def test_an_untitled_upload_without_an_exercise_takes_its_filename(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(pipeline=Pipeline.NONE, original_filename="draft.md")
        await service.create_entry(request, user_uid="user_1")
        assert backend.create.call_args[0][0].title == "draft.md"

    @pytest.mark.asyncio
    async def test_nothing_at_all_is_untitled(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        assert backend.create.call_args[0][0].title == "Untitled"


class TestLivingEntryChannel:
    """Vault living channel: deterministic uid + declared exercise (R2).

    A caller-supplied uid with ``fulfills_exercise_uid`` is the living
    entry — idempotent upsert, intent stored as a node property, NO
    FULFILLS_EXERCISE edge, no revision mint, no Interaction, and no
    linker trigger via the event. The no-uid turn-in path is untouched.
    """

    @pytest.mark.asyncio
    async def test_deterministic_uid_with_fulfills_upserts_in_place(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="My task list",
            content="- task one",
            pipeline=Pipeline.KNOWLEDGE,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok, result.expect_error()
        backend.upsert.assert_awaited_once()
        backend.create_with_exercise_link.assert_not_called()
        backend.create.assert_not_called()
        entry_passed = backend.upsert.await_args.args[0]
        assert entry_passed.uid == "ue:vault:tasks-list"
        assert entry_passed.fulfills_exercise_uid == "ex_1"

    @pytest.mark.asyncio
    async def test_living_entry_creates_no_interaction(self):
        interaction_svc = _make_interaction_service()
        service = _make_service(
            sharing_service=_make_sharing_service(),
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="My task list",
            pipeline=Pipeline.KNOWLEDGE,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        interaction_svc.create_interaction.assert_not_called()

    @pytest.mark.asyncio
    async def test_living_entry_event_carries_no_fulfills(self):
        """The exercise_handler subscriber keys the linker (scope check +
        title-stamp) on the event's fulfills field — declared intent must
        not fire it."""
        event_bus = MagicMock()
        event_bus.publish_async = AsyncMock(return_value=None)
        service = UserEntryService(
            backend=_make_backend(),
            sharing_service=_make_sharing_service(),
            event_bus=event_bus,
        )
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="My task list",
            pipeline=Pipeline.KNOWLEDGE,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        event = event_bus.publish_async.await_args.args[0]
        assert event.fulfills_exercise_uid is None

    @pytest.mark.asyncio
    async def test_turn_in_event_still_carries_fulfills(self):
        event_bus = MagicMock()
        event_bus.publish_async = AsyncMock(return_value=None)
        service = UserEntryService(
            backend=_make_backend(),
            sharing_service=_make_sharing_service(),
            event_bus=event_bus,
        )
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        event = event_bus.publish_async.await_args.args[0]
        assert event.fulfills_exercise_uid == "ex_1"

    @pytest.mark.asyncio
    async def test_turn_in_copy_also_stores_intent_property(self):
        """Dual-write on turn-ins (Exercise.path_step_uid precedent): the
        property records the declaration, the edge records the turn-in."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create_with_exercise_link.await_args.kwargs["entry"]
        assert entry_passed.fulfills_exercise_uid == "ex_1"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("exercise", ["ex_1", None])
    async def test_teacher_review_with_a_uid_is_rejected(self, exercise):
        """A feedback request is frozen — with or without an exercise, a
        deterministic uid would make it mutable and let every edit reset the
        teacher's verdict."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="Confused",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid=exercise,
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "fresh submission" in str(result.expect_error())
        backend.upsert.assert_not_called()
        backend.create_with_exercise_link.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_frozen_copy_is_stamped_with_its_provenance(self):
        """``copy_of`` (the vault door's alone) stamps the note's uid and the
        fingerprint on the copy; an explicit ``submitted`` stands on NONE."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Shared note", pipeline=Pipeline.NONE, status=EntityStatus.SUBMITTED
        )
        result = await service.create_entry(
            request,
            user_uid="user_1",
            copy_of=SubmittedCopy(submitted_from_uid="ue.vault.note", fingerprint="fp1"),
        )
        assert result.is_ok, result.expect_error()
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.submitted_from_uid == "ue.vault.note"
        assert entry_passed.submission_fingerprint == "fp1"
        assert entry_passed.status == EntityStatus.SUBMITTED

    @pytest.mark.asyncio
    async def test_a_frozen_copy_is_never_an_upsert(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(uid="ue_x", title="Copy", pipeline=Pipeline.NONE)
        result = await service.create_entry(
            request,
            user_uid="user_1",
            copy_of=SubmittedCopy(submitted_from_uid="ue.vault.note", fingerprint="fp1"),
        )
        assert result.is_error
        backend.upsert.assert_not_called()

    @pytest.mark.asyncio
    async def test_living_entry_resolves_exercise_enrichment_mode(self):
        """The enrichment-mode lookup keys on the DECLARED exercise, not just
        turn-ins — a living entry later run through an LLM pipeline must
        resolve the exercise-specific mode (Kody #508)."""
        from core.models.enums.user_entry_enums import EnrichmentMode

        exercise = MagicMock()
        exercise.enrichment_mode = EnrichmentMode.CRITICAL_THINKING
        exercise_service = MagicMock()
        exercise_service.get_exercise = AsyncMock(return_value=Result.ok(exercise))

        backend = _make_backend()
        service = UserEntryService(
            backend=backend,
            sharing_service=_make_sharing_service(),
            exercise_service=exercise_service,
        )
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="My task list",
            pipeline=Pipeline.KNOWLEDGE,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok, result.expect_error()
        entry_passed = backend.upsert.await_args.args[0]
        assert entry_passed.metadata["enrichment_mode"] == EnrichmentMode.CRITICAL_THINKING.value

    @pytest.mark.asyncio
    async def test_living_entry_still_requires_exercise_authorization(self):
        """validate_references guards the living declaration at first sync."""
        sharing = _make_sharing_service()
        sharing.backend.query_user_can_use_exercise = AsyncMock(return_value=Result.ok(False))
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            uid="ue:vault:tasks-list",
            title="Not my exercise",
            pipeline=Pipeline.KNOWLEDGE,
            fulfills_exercise_uid="ex_not_mine",
        )
        result = await service.create_entry(request, user_uid="user_attacker")
        assert result.is_error
        backend.upsert.assert_not_called()


class TestTransformsEdge:
    """transforms_of_uid creates a TRANSFORMS edge on the new entry."""

    @pytest.mark.asyncio
    async def test_transforms_wiring(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="Structured output",
            pipeline=Pipeline.NONE,
            transforms_of_uid="ue_source_1",
        )
        await service.create_entry(request, user_uid="user_1")
        backend.add_relationship.assert_awaited_once()
        kwargs = backend.add_relationship.await_args.kwargs
        assert kwargs["to_uid"] == "ue_source_1"

    @pytest.mark.asyncio
    async def test_no_transforms_when_uid_absent(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(title="Plain", pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        backend.add_relationship.assert_not_called()


class TestInteractionAutoCreate:
    """Interaction audit record fires when exercise + interaction_service present."""

    @pytest.mark.asyncio
    async def test_interaction_created_for_exercise_linked_entry(self):
        interaction_svc = _make_interaction_service()
        service = _make_service(
            sharing_service=_make_sharing_service(),
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        interaction_svc.create_interaction.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_interaction_without_exercise(self):
        interaction_svc = _make_interaction_service()
        service = _make_service(
            sharing_service=_make_sharing_service(),
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(title="Note", pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        interaction_svc.create_interaction.assert_not_called()


class TestSharedWithTeacherTransition:
    """ADR-051 Phase 2: a successful TEACHER_REVIEW share records
    SHARED_WITH_TEACHER on the Interaction audit record."""

    @pytest.mark.asyncio
    async def test_successful_teacher_share_records_transition(self):
        interaction_svc = _make_interaction_service()
        sharing = _make_sharing_service()
        service = _make_service(
            sharing_service=sharing,
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        created, _outcome = result.value
        interaction_svc.record_result.assert_awaited_once_with(
            created.uid, InteractionResult.SHARED_WITH_TEACHER
        )

    @pytest.mark.asyncio
    async def test_no_transition_when_the_request_reaches_nobody(self):
        """TEACHER_REVIEW reaching no teacher is refused before the write, so no
        Interaction exists to transition."""
        interaction_svc = _make_interaction_service()
        sharing = _make_sharing_service()
        sharing.backend.query_exercise_teacher = AsyncMock(return_value=Result.ok([]))
        service = _make_service(
            sharing_service=sharing,
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        interaction_svc.create_interaction.assert_not_called()
        interaction_svc.record_result.assert_not_called()

    @pytest.mark.asyncio
    async def test_non_teacher_pipeline_never_records_share_transition(self):
        interaction_svc = _make_interaction_service()
        sharing = _make_sharing_service()
        service = _make_service(
            sharing_service=sharing,
            interaction_service=interaction_svc,
        )
        request = UserEntryCreateRequest(
            title="Personal turn-in",
            pipeline=Pipeline.NONE,
            fulfills_exercise_uid="ex_1",
            audience="user:peer",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        interaction_svc.record_result.assert_not_called()


class TestAudienceResolution:
    """Audience resolution — explicit groups, users, auto-share fallback."""

    @pytest.mark.asyncio
    async def test_explicit_groups_shared_via_group(self):
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Share",
            pipeline=Pipeline.NONE,
            audience=["group:g1", "group:g2"],
        )
        await service.create_entry(request, user_uid="user_1")
        assert sharing.share_with_group.await_count == 2

    @pytest.mark.asyncio
    async def test_explicit_users_shared_directly(self):
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Share",
            pipeline=Pipeline.NONE,
            audience="user:peer",
        )
        await service.create_entry(request, user_uid="user_1")
        sharing.share.assert_awaited_once()
        assert sharing.share.await_args.kwargs["recipient_uid"] == "user_peer"

    @pytest.mark.asyncio
    async def test_teacher_review_submits_to_the_exercises_teacher(self):
        """TEACHER_REVIEW + exercise + no explicit feedback target → the request
        is filed (SUBMITTED_TO_TEACHER) with the exercise's named teacher —
        never to a group, never shared (SHARED_WITH_GROUP)."""
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Auto turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        sharing.backend.query_exercise_teacher.assert_awaited_once_with(
            exercise_uid="ex_1", user_uid="user_1"
        )
        sharing.submit_to_teacher.assert_awaited_once()
        assert sharing.submit_to_teacher.await_args.kwargs["teacher_uid"] == "user_teacher"
        sharing.submit_to_group.assert_not_called()
        sharing.share_with_group.assert_not_called()

    @pytest.mark.asyncio
    async def test_explicit_feedback_target_skips_exercise_groups(self):
        """``teacher:<group_uid>`` on TEACHER_REVIEW is the per-teacher route:
        it files the request with that group alone and bypasses the
        exercise's teacher."""
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Turn-in",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            audience="teacher:explicit_group",
        )
        await service.create_entry(request, user_uid="user_1")
        sharing.backend.query_exercise_teacher.assert_not_called()
        sharing.submit_to_group.assert_awaited_once()
        sharing.share_with_group.assert_not_called()

    @pytest.mark.asyncio
    async def test_teachers_on_non_review_pipeline_writes_no_link(self):
        """``teachers`` on a pipeline without a reviewer files nothing: a
        feedback request requires TEACHER_REVIEW, so neither a request nor a
        share is written."""
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="AI run",
            pipeline=Pipeline.LLM_SUMMARY,
            fulfills_exercise_uid="ex_1",
            audience="teachers",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        _entry, outcome = result.value
        assert outcome == ShareOutcome()
        sharing.submit_to_group.assert_not_called()
        sharing.submit_to_teacher.assert_not_called()
        sharing.share_with_group.assert_not_called()
        sharing.backend.query_exercise_teacher.assert_not_called()


class TestPublicVisibilityGate:
    """``public`` must be TEACHER-gated at the service layer so every door
    (the vault, the form API, programmatic) hits the same check."""

    @pytest.mark.asyncio
    async def test_public_rejected_for_registered_user(self):
        from core.models.enums.user_enums import UserRole

        user_service = _make_user_service_for_role(UserRole.REGISTERED)
        service = _make_service(
            sharing_service=_make_sharing_service(),
            user_service=user_service,
        )
        request = UserEntryCreateRequest(
            title="Brag post",
            pipeline=Pipeline.NONE,
            audience="public",
        )
        result = await service.create_entry(request, user_uid="user_registered")
        assert result.is_error
        err = result.expect_error()
        assert err.category.value == "forbidden"
        assert "teacher" in str(err).lower()

    @pytest.mark.asyncio
    async def test_public_accepted_for_teacher(self):
        from core.models.enums.user_enums import UserRole

        user_service = _make_user_service_for_role(UserRole.TEACHER)
        backend = _make_backend()
        service = _make_service(
            backend=backend,
            sharing_service=_make_sharing_service(),
            user_service=user_service,
        )
        request = UserEntryCreateRequest(
            title="Published exemplar",
            pipeline=Pipeline.NONE,
            audience="public",
        )
        result = await service.create_entry(request, user_uid="user_teacher")
        assert result.is_ok
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.visibility == Visibility.PUBLIC

    @pytest.mark.asyncio
    async def test_public_fail_closed_without_user_service(self):
        service = _make_service(
            sharing_service=_make_sharing_service(),
            user_service=None,
        )
        request = UserEntryCreateRequest(
            title="Anything",
            pipeline=Pipeline.NONE,
            audience="public",
        )
        result = await service.create_entry(request, user_uid="user_unknown")
        assert result.is_error
        assert "teacher" in str(result.expect_error()).lower()


class TestEntryStatus:
    """Authored status wins; otherwise status derives from pipeline."""

    @pytest.mark.asyncio
    async def test_teacher_review_creates_submitted(self):
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="T",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create_with_exercise_link.await_args.kwargs["entry"]
        assert entry_passed.status == EntityStatus.SUBMITTED

    @pytest.mark.asyncio
    async def test_pipeline_none_creates_active(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(title="T", pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.status == EntityStatus.ACTIVE

    @pytest.mark.asyncio
    async def test_authored_status_overrides_pipeline_default(self):
        """An explicit request.status (vault frontmatter) beats the default."""
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(
            title="T", pipeline=Pipeline.NONE, status=EntityStatus.DRAFT
        )
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.status == EntityStatus.DRAFT

    @pytest.mark.asyncio
    async def test_teacher_review_rejects_lifecycle_faking_status(self):
        """TEACHER_REVIEW status is service-owned — 'completed' would read
        as teacher-approved without ever entering the queue."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="T",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            status=EntityStatus.COMPLETED,
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "service-owned" in str(result.expect_error())
        backend.create_with_exercise_link.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_teacher_review_allows_truthful_submitted(self):
        """An explicit SUBMITTED equals what the service stamps — allowed."""
        backend = _make_backend()
        service = _make_service(backend=backend, sharing_service=_make_sharing_service())
        request = UserEntryCreateRequest(
            title="T",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            status=EntityStatus.SUBMITTED,
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        entry_passed = backend.create_with_exercise_link.await_args.kwargs["entry"]
        assert entry_passed.status == EntityStatus.SUBMITTED

    @pytest.mark.asyncio
    async def test_description_flows_to_entity(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(
            title="T", pipeline=Pipeline.NONE, description="Topics taxonomy"
        )
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.description == "Topics taxonomy"


class TestReadOperations:
    """get_entry ownership verification + list helpers."""

    @pytest.mark.asyncio
    async def test_get_entry_returns_owned_entry(self):
        entry = _make_entry(user_uid="user_1")
        backend = _make_backend(entry=entry)
        service = _make_service(backend=backend)
        result = await service.get_entry("ue_test_1", user_uid="user_1")
        assert result.is_ok
        assert result.value is not None
        assert result.value.uid == "ue_test_1"

    @pytest.mark.asyncio
    async def test_get_entry_returns_none_for_other_owner(self):
        entry = _make_entry(user_uid="user_other")
        backend = _make_backend(entry=entry)
        service = _make_service(backend=backend)
        result = await service.get_entry("ue_test_1", user_uid="user_1")
        assert result.is_ok
        assert result.value is None


class TestUpdate:
    @pytest.mark.asyncio
    async def test_update_rejects_empty_request(self):
        entry = _make_entry(user_uid="user_1")
        backend = _make_backend(entry=entry)
        service = _make_service(backend=backend)
        result = await service.update_entry("ue_test_1", "user_1", UserEntryUpdateRequest())
        assert result.is_error

    @pytest.mark.asyncio
    async def test_update_applies_content_fields(self):
        entry = _make_entry(user_uid="user_1")
        backend = _make_backend(entry=entry)
        service = _make_service(backend=backend)
        req = UserEntryUpdateRequest(title="New title", content="New body")
        result = await service.update_entry("ue_test_1", "user_1", req)
        assert result.is_ok
        updates = backend.update.await_args.args[1]
        assert updates["title"] == "New title"
        assert updates["content"] == "New body"


class TestVisibilityDefault:
    @pytest.mark.asyncio
    async def test_default_visibility_is_private(self):
        backend = _make_backend()
        service = _make_service(backend=backend)
        request = UserEntryCreateRequest(title="T", pipeline=Pipeline.NONE)
        await service.create_entry(request, user_uid="user_1")
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.visibility == Visibility.PRIVATE


class TestShareOutcome:
    """ShareOutcome surfaces share successes/failures and drives compensation.

    ADR-054 §3 requires that a TEACHER_REVIEW submission resolves to a real
    audience. The pre-persist guard rejects naked requests; this layer covers
    the post-persist path: when every requested share fails, the orphaned
    entry must be rolled back, not silently left as PRIVATE.
    """

    @pytest.mark.asyncio
    async def test_success_returns_outcome_with_shared_group(self):
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Share",
            pipeline=Pipeline.NONE,
            audience="group:g1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        _entry, outcome = result.value
        assert isinstance(outcome, ShareOutcome)
        assert outcome.shared_groups == ("g1",)
        assert outcome.failed == ()

    @pytest.mark.asyncio
    async def test_a_refused_share_after_validation_compensates_the_entry(self):
        """Every target passed validation, so a refused write is a change
        that landed in between: the node this call created goes, with every
        edge, and the caller is told — never an entry half-shared."""
        backend = _make_backend()
        sharing = _make_sharing_service()
        sharing.share_with_group = AsyncMock(
            side_effect=[
                Result.ok(True),
                Result.fail(Errors.not_found("Group", "g_gone")),
            ]
        )
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Share",
            pipeline=Pipeline.NONE,
            audience=["group:g1", "group:g_gone"],
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "g_gone" in str(result.expect_error())
        backend.delete.assert_awaited_once()
        assert backend.delete.await_args.kwargs.get("cascade") is True

    @pytest.mark.asyncio
    async def test_a_refused_feedback_request_compensates_the_entry(self):
        backend = _make_backend()
        sharing = _make_sharing_service()
        sharing.submit_to_group = AsyncMock(
            return_value=Result.fail(Errors.not_found("Group", "g1"))
        )
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Naked to bad group",
            pipeline=Pipeline.TEACHER_REVIEW,
            audience="teacher:g1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert "could not be written" in str(result.expect_error()).lower()
        backend.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_landed_share_beside_a_refused_request_still_compensates(self):
        backend = _make_backend()
        sharing = _make_sharing_service()
        sharing.submit_to_teacher = AsyncMock(
            return_value=Result.fail(Errors.forbidden(action="submit", reason="not the teacher"))
        )
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Shared but unreviewable",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
            audience=["teachers", "user:peer"],
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        sharing.share.assert_awaited_once()
        backend.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_failed_teachers_lookup_refuses_before_the_write(self):
        """The expansion runs in validation: a failed lookup persists nothing,
        so there is nothing to compensate."""
        backend = _make_backend()
        sharing = _make_sharing_service()
        sharing.backend.query_exercise_teacher = AsyncMock(
            return_value=Result.fail(Errors.database(operation="cypher", message="resolve failed"))
        )
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            title="Auto-share crash",
            pipeline=Pipeline.TEACHER_REVIEW,
            fulfills_exercise_uid="ex_1",
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        backend.create_with_exercise_link.assert_not_called()
        backend.delete.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_living_draft_with_an_audience_is_refused_before_the_write(self):
        """A caller uid is a draft (R9): an audience naming anyone is refused
        before anything is written — never applied, never silently dropped."""
        backend = _make_backend()
        sharing = _make_sharing_service()
        service = _make_service(backend=backend, sharing_service=sharing)
        request = UserEntryCreateRequest(
            uid="ue:vault:note",
            title="Living note",
            pipeline=Pipeline.KNOWLEDGE,
            audience=["user:peer", "group:g1"],
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_error
        assert result.expect_error().details["field"] == "audience"
        backend.upsert.assert_not_called()
        sharing.share.assert_not_called()
        sharing.share_with_group.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_living_draft_is_never_shared(self):
        sharing = _make_sharing_service()
        service = _make_service(sharing_service=sharing)
        request = UserEntryCreateRequest(
            uid="ue:vault:note", title="Living note", pipeline=Pipeline.KNOWLEDGE
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok, result.expect_error()
        _entry, outcome = result.value
        assert outcome == ShareOutcome()
        sharing.share.assert_not_called()
        sharing.share_with_group.assert_not_called()
        sharing.submit_to_group.assert_not_called()

    @pytest.mark.asyncio
    async def test_empty_outcome_when_no_sharing_service(self):
        """Services without sharing still return a well-formed empty outcome."""
        service = _make_service(sharing_service=None)
        request = UserEntryCreateRequest(title="Solo", pipeline=Pipeline.NONE)
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        _entry, outcome = result.value
        assert outcome == ShareOutcome()


class TestDeleteEntryAsTeacher:
    """Tests for ``UserEntryService.delete_entry_as_teacher`` (ADR-054 + ADR-040)."""

    @pytest.mark.asyncio
    async def test_teacher_the_entry_asks_can_delete(self):
        backend = _make_backend()
        backend.verify_entry_asks_teacher = AsyncMock(
            return_value=Result.ok([{"has_access": True}])
        )
        service = _make_service(backend=backend)
        result = await service.delete_entry_as_teacher("ue_test_1", teacher_uid="teacher_1")
        assert result.is_ok
        backend.verify_entry_asks_teacher.assert_awaited_once_with("ue_test_1", "teacher_1")
        backend.delete.assert_awaited_once_with("ue_test_1", cascade=True)

    @pytest.mark.asyncio
    async def test_teacher_the_entry_does_not_ask_returns_not_found(self):
        """Empty access → 404, not 403 (do not leak entry existence)."""
        backend = _make_backend()
        backend.verify_entry_asks_teacher = AsyncMock(return_value=Result.ok([]))
        service = _make_service(backend=backend)
        result = await service.delete_entry_as_teacher("ue_test_1", teacher_uid="teacher_1")
        assert result.is_error
        assert result.expect_error().category.value == "not_found"
        backend.delete.assert_not_called()

    @pytest.mark.asyncio
    async def test_access_check_database_error_propagates(self):
        backend = _make_backend()
        backend.verify_entry_asks_teacher = AsyncMock(
            return_value=Result.fail(Errors.database(operation="cypher", message="boom"))
        )
        service = _make_service(backend=backend)
        result = await service.delete_entry_as_teacher("ue_test_1", teacher_uid="teacher_1")
        assert result.is_error
        backend.delete.assert_not_called()


class TestEmbeddingPublishGate:
    """Post-persist embedding events are pipeline-scoped
    (``Pipeline.grounds_knowledge``): knowledge notes (knowledge/ + consented
    je_pro/ notes) and activity notes, periodic notes included. Turn-ins,
    teacher-review submissions, and LLM outputs never publish
    UserEntryEmbeddingRequested.
    Private notes never publish either (canon P3) — no vector may exist for
    a ``private: true`` note on any of the three publish paths."""

    class _CapturingBus:
        def __init__(self) -> None:
            self.published: list = []

        async def publish_async(self, event) -> None:
            self.published.append(event)

    def _embed_events(self, bus) -> list:
        from core.events.embedding_events import UserEntryEmbeddingRequested

        return [e for e in bus.published if isinstance(e, UserEntryEmbeddingRequested)]

    def _service_with_bus(self, entry: UserEntry):
        bus = self._CapturingBus()
        service = UserEntryService(backend=_make_backend(entry), event_bus=bus)
        return service, bus

    def test_the_embedded_pipelines_are_knowledge_and_activity_notes(self):
        assert set(Pipeline.knowledge_grounded()) == {
            Pipeline.KNOWLEDGE,
            Pipeline.EXTRACT_ACTIVITIES,
        }
        for pipeline in Pipeline:
            assert pipeline.grounds_knowledge() is (pipeline in Pipeline.knowledge_grounded())

    @pytest.mark.asyncio
    @pytest.mark.parametrize("pipeline", [Pipeline.KNOWLEDGE, Pipeline.EXTRACT_ACTIVITIES])
    async def test_embedded_pipeline_create_publishes_embedding_event(self, pipeline):
        entry = _make_entry(pipeline=pipeline, content="Body of my note")
        service, bus = self._service_with_bus(entry)
        request = UserEntryCreateRequest(
            title="Entry", pipeline=pipeline, content="Body of my note"
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        events = self._embed_events(bus)
        assert len(events) == 1
        assert events[0].entity_uid == entry.uid
        assert "Body of my note" in events[0].embedding_text

    @pytest.mark.asyncio
    async def test_non_knowledge_create_does_not_publish(self):
        entry = _make_entry(pipeline=Pipeline.NONE, content="Body")
        service, bus = self._service_with_bus(entry)
        request = UserEntryCreateRequest(title="Entry", pipeline=Pipeline.NONE, content="Body")
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("pipeline", [Pipeline.KNOWLEDGE, Pipeline.EXTRACT_ACTIVITIES])
    async def test_embedded_pipeline_content_update_publishes(self, pipeline):
        entry = _make_entry(pipeline=pipeline, content="Edited body")
        service, bus = self._service_with_bus(entry)
        result = await service.update_entry(
            "ue_test_1", "user_1", UserEntryUpdateRequest(content="Edited body")
        )
        assert result.is_ok
        assert len(self._embed_events(bus)) == 1

    @pytest.mark.asyncio
    async def test_knowledge_tags_only_update_does_not_publish(self):
        """The changed_fields gate: a tags-only edit feeds no embedding field."""
        entry = _make_entry(pipeline=Pipeline.KNOWLEDGE, content="Body")
        service, bus = self._service_with_bus(entry)
        result = await service.update_entry(
            "ue_test_1", "user_1", UserEntryUpdateRequest(tags=["stoicism"])
        )
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    async def test_non_knowledge_processed_content_update_does_not_publish(self):
        entry = _make_entry(pipeline=Pipeline.LLM_SUMMARY, processed_content="Structured")
        service, bus = self._service_with_bus(entry)
        result = await service.update_processed_content("ue_test_1", "Structured")
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    async def test_knowledge_processed_content_update_publishes(self):
        entry = _make_entry(pipeline=Pipeline.KNOWLEDGE, processed_content="Structured")
        service, bus = self._service_with_bus(entry)
        result = await service.update_processed_content("ue_test_1", "Structured")
        assert result.is_ok
        assert len(self._embed_events(bus)) == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("pipeline", [Pipeline.KNOWLEDGE, Pipeline.EXTRACT_ACTIVITIES])
    async def test_private_create_does_not_publish(self, pipeline):
        entry = _make_entry(pipeline=pipeline, content="Secret body", private=True)
        service, bus = self._service_with_bus(entry)
        request = UserEntryCreateRequest(
            title="Secret", pipeline=pipeline, content="Secret body", private=True
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    async def test_private_knowledge_content_update_does_not_publish(self):
        entry = _make_entry(pipeline=Pipeline.KNOWLEDGE, content="Secret body", private=True)
        service, bus = self._service_with_bus(entry)
        result = await service.update_entry(
            "ue_test_1", "user_1", UserEntryUpdateRequest(content="Secret body")
        )
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    async def test_private_knowledge_processed_content_update_does_not_publish(self):
        entry = _make_entry(
            pipeline=Pipeline.KNOWLEDGE, processed_content="Structured", private=True
        )
        service, bus = self._service_with_bus(entry)
        result = await service.update_processed_content("ue_test_1", "Structured")
        assert result.is_ok
        assert self._embed_events(bus) == []

    @pytest.mark.asyncio
    async def test_create_threads_private_onto_the_persisted_entry(self):
        backend = _make_backend(_make_entry(pipeline=Pipeline.KNOWLEDGE, private=True))
        service = UserEntryService(backend=backend)
        request = UserEntryCreateRequest(
            title="Secret", pipeline=Pipeline.KNOWLEDGE, content="Body", private=True
        )
        result = await service.create_entry(request, user_uid="user_1")
        assert result.is_ok
        entry_passed = backend.create.await_args.args[0]
        assert entry_passed.private is True


class TestLinkAppliedKnowledge:
    """``link_applied_knowledge`` admits every reference before its first write."""

    @staticmethod
    def _backend() -> MagicMock:
        backend = _make_backend()
        labels = {
            "ku.shared": ["Entity", "Ku"],
            "ps.shared": ["Entity", "PathStep"],
            "ku.draft": ["Entity", "Ku"],
            "task_theirs": ["Entity", "Task"],
            "task_mine": ["Entity", "Task"],
        }
        owners = {"task_theirs": ["user_2"], "task_mine": ["user_1"]}
        published = frozenset(uid for uid in labels if uid != "ku.draft")
        calls: list[str] = []

        async def _labels(uids: list[str]) -> Result[dict[str, list[str]]]:
            calls.append("read")
            return Result.ok({uid: labels[uid] for uid in uids if uid in labels})

        async def _owners(uids: list[str]) -> Result[dict[str, list[str]]]:
            calls.append("read")
            return Result.ok({uid: owners[uid] for uid in uids if uid in owners})

        async def _published(uids: list[str]) -> Result[frozenset[str]]:
            calls.append("read")
            return Result.ok(published & set(uids))

        async def _write(entry_uid: str, knowledge_uid: str) -> Result[AppliedKnowledgeWriteRow]:
            calls.append("write")
            return Result.ok(AppliedKnowledgeWriteRow(created=True, was_removed=False))

        backend.get_node_labels_batch = AsyncMock(side_effect=_labels)
        backend.get_owner_uids_batch = AsyncMock(side_effect=_owners)
        backend.get_published_uids_batch = AsyncMock(side_effect=_published)
        backend.write_applied_knowledge = AsyncMock(side_effect=_write)
        backend.calls = calls
        return backend

    @pytest.mark.asyncio
    async def test_links_published_curriculum_and_refuses_the_rest_alike(self) -> None:
        backend = self._backend()
        service = UserEntryService(backend=backend)
        references = ["ku.shared", "ps.shared", "ku.draft", "task_theirs", "task_mine", "ku.gone"]

        result = await service.link_applied_knowledge("ue_test_1", "user_1", references)

        assert result.is_ok
        assert result.value.linked == ("ku.shared", "ps.shared")
        assert result.value.credited == ("ku.shared", "ps.shared")
        written = [call.args[1] for call in backend.write_applied_knowledge.await_args_list]
        assert written == ["ku.shared", "ps.shared"]
        assert backend.calls == ["read", "read", "read", "write", "write"]
        messages = {
            uid: error.message.replace(uid, "<uid>") for uid, error in result.value.unlinked.items()
        }
        assert set(messages) == {"ku.draft", "task_theirs", "task_mine", "ku.gone"}
        assert set(messages.values()) == {"Knowledge not found: <uid>"}

    @pytest.mark.asyncio
    async def test_an_unreadable_admission_writes_nothing(self) -> None:
        backend = self._backend()
        backend.get_published_uids_batch = AsyncMock(
            return_value=Result.fail(Errors.database("get_published_uids_batch", "down"))
        )
        service = UserEntryService(backend=backend)

        result = await service.link_applied_knowledge("ue_test_1", "user_1", ["ku.shared"])

        assert result.is_error
        backend.write_applied_knowledge.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_pair_is_credited_only_when_the_write_made_it_and_it_was_never_removed(
        self,
    ) -> None:
        """The write reports what it found; ``credited`` follows it, never the reference."""
        backend = self._backend()
        found = {
            "ku.shared": AppliedKnowledgeWriteRow(created=True, was_removed=False),
            "ps.shared": AppliedKnowledgeWriteRow(created=False, was_removed=False),
        }

        async def _write(entry_uid: str, knowledge_uid: str) -> Result[AppliedKnowledgeWriteRow]:
            return Result.ok(found[knowledge_uid])

        backend.write_applied_knowledge = AsyncMock(side_effect=_write)
        service = UserEntryService(backend=backend)

        result = await service.link_applied_knowledge(
            "ue_test_1", "user_1", ["ku.shared", "ps.shared"]
        )

        assert result.is_ok
        assert result.value.linked == ("ku.shared", "ps.shared")
        assert result.value.credited == ("ku.shared",)

    @pytest.mark.asyncio
    async def test_a_removed_pair_relinks_without_credit(self) -> None:
        backend = self._backend()
        backend.write_applied_knowledge = AsyncMock(
            return_value=Result.ok(AppliedKnowledgeWriteRow(created=True, was_removed=True))
        )
        service = UserEntryService(backend=backend)

        result = await service.link_applied_knowledge("ue_test_1", "user_1", ["ku.shared"])

        assert result.is_ok
        assert result.value.linked == ("ku.shared",)
        assert result.value.credited == ()

    @pytest.mark.asyncio
    async def test_a_far_end_gone_before_the_write_is_refused_like_the_rest(self) -> None:
        backend = self._backend()
        backend.write_applied_knowledge = AsyncMock(return_value=Result.ok(None))
        service = UserEntryService(backend=backend)

        result = await service.link_applied_knowledge(
            "ue_test_1", "user_1", ["ku.shared", "ku.gone"]
        )

        assert result.is_ok
        assert result.value.linked == ()
        assert result.value.credited == ()
        messages = {
            uid: error.message.replace(uid, "<uid>") for uid, error in result.value.unlinked.items()
        }
        assert messages == {
            "ku.shared": "Knowledge not found: <uid>",
            "ku.gone": "Knowledge not found: <uid>",
        }
