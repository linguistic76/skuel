"""
UserEntryService — ADR-054
===========================

Facade over ``UserEntryBackend`` for the unified user-authored content
domain. Handles creation (with optional exercise link, TRANSFORMS edge,
and audience resolution), reads, updates, and deletion.

Create flow
-----------
1. Build ``UserEntry`` from ``UserEntryCreateRequest``
2. Persist node. Three mutually exclusive paths:
     - **Turn-in** (``fulfills_exercise_uid`` + no caller uid): fresh
       random-uid node via ``backend.create_with_exercise_link`` — one
       statement writes the node and its ``FULFILLS_EXERCISE {revision}``
       edge and mints the revision.
     - **Living entry** (caller-supplied deterministic uid, with or
       without ``fulfills_exercise_uid``): idempotent ``backend.upsert``.
       A declared ``fulfills_exercise_uid`` is stored as a node property
       (intent — "exercise in progress"), NEVER as an edge; re-syncing an
       edited vault file updates the same node in place. A living entry is
       a draft (R9): never TEACHER_REVIEW, never submitted or shared.
     - **Plain create** (no uid, no exercise): ``backend.create``.
   A frozen copy of a vault note (``copy_of``) takes the turn-in or plain
   path and records its provenance (``submitted_from_uid``) and its
   authored snapshot's fingerprint.
3. Auto-create ``Interaction`` audit record (turn-ins only, when
   ``interaction_service`` is wired)
4. Wire optional ``TRANSFORMS`` edge for multi-stage pipelines
5. Apply the audience through ``UnifiedSharingService`` (one vocabulary,
   two verbs — ADR-088; ``AudienceResolver`` validated every target before
   step 2 wrote anything) — skipped for a living entry, which names none:
     - ``pipeline=TEACHER_REVIEW`` → a feedback request, ``SUBMITTED_TO_GROUP``:
       ``teacher:<group_uid>`` targets, and ``teachers`` (the default) as
       ``SUBMITTED_TO_TEACHER`` to the exercise's teacher — the one its vault
       file names, ADR-091 S3 (no exercise: every group they study in). A
       request that would reach no teacher is refused
       before the write (ADR-054 §3: no silent no-audience turn-ins).
     - every pipeline → ``group:`` / ``user:`` are shares; a feedback
       target on a pipeline other than TEACHER_REVIEW writes no link
     - a refused write after validation compensates the node this call
       created (5a)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from core.events import publish_event
from core.events.embedding_publisher import publish_embedding_requested
from core.events.user_entry_events import UserEntryCreated
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.interaction_enums import InteractionResult, InteractionType
from core.models.enums.metadata_enums import SearchVisibility, Visibility
from core.models.enums.pipeline import Pipeline
from core.models.enums.user_enums import UserRole
from core.models.exercises.revision_turn_in import turn_in_refusal_error
from core.models.interaction.interaction import Interaction
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, UserUID
from core.models.user_entry.submitted_copy import SubmittedCopy
from core.models.user_entry.user_entry import PERIODIC_NOTE_KINDS, UserEntry, periodic_note_uid
from core.models.user_entry.user_entry_dto import UserEntryDTO
from core.models.user_entry.user_entry_request import (
    UserEntryCreateRequest,
    UserEntryUpdateRequest,
)
from core.ports.user_entry_protocols import UserEntryOperations
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig
from core.services.mixins.link_edge_guard import (
    REFLECTED_KNOWLEDGE_LABELS,
    LinkEdge,
    partition_link_edges,
)
from core.services.relationship_builder import relate
from core.services.user_entry.audience_resolver import (
    AudienceResolver,
    ResolvedAudience,
    ShareOutcome,
)
from core.services.user_entry.entry_sharing_service import publish_entry_shared
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, Result
from core.utils.uid_generator import UIDGenerator

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from core.ports.infrastructure_protocols import EventBusOperations
    from core.ports.query_types import (
        ExtractionTwinRow,
        KnowledgeChip,
        KnowledgeEntryGroundingRow,
        OrganizerResult,
        TurnInRefusalRow,
        VaultIdTaskRow,
        VaultRetiredTaskRow,
    )
    from core.services.exercises.exercise_service import ExerciseService
    from core.services.groups.group_service import GroupService
    from core.services.interaction.interaction_service import InteractionService
    from core.services.sharing.unified_sharing_service import UnifiedSharingService
    from core.services.user_service import UserService

# ``ShareOutcome`` lives in ``audience_resolver``; re-exported for callers
# that import it from this module.
__all__ = ["AppliedKnowledgeLinks", "ShareOutcome", "UserEntryService"]

# How the reference check refuses a request (a rule, or a reader it may not reach), as against
# how it fails (the database, an integration, the system). Only a refusal is answered with the
# turn-in door's reason; a failure is propagated as it is.
_REFUSALS = frozenset(
    {
        ErrorCategory.VALIDATION,
        ErrorCategory.FORBIDDEN,
        ErrorCategory.NOT_FOUND,
        ErrorCategory.BUSINESS,
    }
)


@dataclass(frozen=True)
class AppliedKnowledgeLinks:
    """What an entry's knowledge references came to.

    Attributes:
        linked: the far ends now joined to the entry by ``APPLIES_KNOWLEDGE``, in
            reference order.
        credited: the linked far ends whose substance credit is due — the write
            created the edge, and the owner never removed a link to it from this
            entry. A pair is credited once: an edge that already stood (the
            owner's earlier reference, or the grounding pass's inference) was
            credited when it was made, and a removed link was credited before
            its removal.
        unlinked: each reference that was not linked, with why — a refusal
            (``not_found``, alike for every reason) or the write's own error.
    """

    linked: tuple[str, ...]
    credited: tuple[str, ...]
    unlinked: Mapping[str, ErrorContext]


class UserEntryService(BaseService[UserEntryOperations, UserEntry]):
    """Domain facade for ``UserEntry``.

    Composes ``UserEntryBackend`` + ``UnifiedSharingService`` +
    ``InteractionService`` to provide the single create/read/update/delete
    entry point for unified user-authored content.
    """

    _config = DomainConfig(
        dto_class=UserEntryDTO,
        model_class=UserEntry,
        search_fields=("title", "content", "processed_content", "original_filename"),
        search_order_by="created_at",
        category_field="pipeline",
        user_ownership_relationship=RelationshipName.OWNS,
        # Search stays OWNER_ONLY (derived): a search row carries ``status``
        # (the teacher's verdict) and ``processed_content``, which a recipient
        # must never see. Opening by UID follows the share links (ADR-088 §5).
        read_visibility=SearchVisibility.OWNER_OR_AUDIENCE,
    )

    def __init__(
        self,
        backend: UserEntryOperations,
        sharing_service: UnifiedSharingService | None = None,
        interaction_service: InteractionService | None = None,
        event_bus: EventBusOperations | None = None,
        audience_resolver: AudienceResolver | None = None,
        group_service: GroupService | None = None,
        user_service: UserService | None = None,
        exercise_service: ExerciseService | None = None,
    ) -> None:
        super().__init__(backend, "UserEntryService")  # protocol type
        self.sharing_service = sharing_service
        self.interaction_service = interaction_service
        self.event_bus = event_bus
        self.user_service = user_service
        self.exercise_service = exercise_service
        self.logger = get_logger("skuel.services.user_entry")
        # AudienceResolver owns audience validation + sharing fan-out; the
        # share door (EntrySharingService) reuses it without going through
        # this facade. Construct one if a caller hasn't provided it.
        self.audience_resolver = audience_resolver or AudienceResolver(
            sharing_service=sharing_service,
            group_service=group_service,
        )

    # =========================================================================
    # CREATE
    # =========================================================================

    @with_error_handling("create_user_entry")
    async def create_entry(
        self,
        request: UserEntryCreateRequest,
        user_uid: UserUID,
        *,
        copy_of: SubmittedCopy | None = None,
    ) -> Result[tuple[UserEntry, ShareOutcome]]:
        """Create a ``UserEntry`` from a create request.

        Returns ``(entry, share_outcome)`` on success. The share outcome is
        empty when the audience named nobody (and always for a living entry,
        which is never shared); otherwise it carries the targets that landed.

        ``copy_of`` marks the entry as the frozen copy of a vault note (R9):
        it is stamped with the note's uid and the fingerprint of what was
        authored. Only the vault door passes it — it is never part of the
        request a JSON caller sends. A copy is always a fresh node.

        Every audience target is validated before the node is written, and a
        write refused afterwards compensates a node this call created, so no
        entry ever stands with a half-applied audience (ADR-088; ADR-054 §3's
        "no silent no-audience turn-ins" holds post-persist as well as
        pre-persist).

        See module docstring for the full create flow.
        """
        audience_check = self.audience_resolver.validate(request)
        if audience_check.is_error:
            return Result.fail(audience_check)
        if copy_of is not None and request.uid:
            return Result.fail(
                Errors.validation(
                    "a frozen copy is always a fresh node — it carries no uid",
                    field="uid",
                )
            )

        # TEACHER_REVIEW status is service-owned: the review workflow
        # (queue → approve/request-revision) is the only writer after create,
        # and create always stamps SUBMITTED. An authored/caller status could
        # otherwise fake the lifecycle (`completed` reads as teacher-approved,
        # `archived` dodges the queue) — reject anything but a truthful
        # `submitted` on every entry point (JSON API, YAML door, /submissions/submit form).
        if (
            request.status is not None
            and request.pipeline == Pipeline.TEACHER_REVIEW
            and request.status != EntityStatus.SUBMITTED
        ):
            return Result.fail(
                Errors.validation(
                    f"status '{request.status.value}' is not allowed for "
                    "teacher_review submissions — status is service-owned "
                    "(SUBMITTED at create; the review workflow advances it). "
                    "Remove the status field.",
                    field="status",
                )
            )

        # A feedback request is a frozen artifact — always a fresh node,
        # never an upsert, with or without an exercise. A deterministic uid
        # would make the "pages handed to the teacher" mutable after
        # submission and let every edit reset the teacher's verdict. A vault
        # note is a draft on its own pipeline; ``status: submitted`` files a
        # frozen copy through the no-uid path (R9).
        if request.uid and request.pipeline == Pipeline.TEACHER_REVIEW:
            return Result.fail(
                Errors.validation(
                    "pipeline=teacher_review always creates a fresh submission — "
                    "remove the uid field. For a vault note, keep its own pipeline "
                    "and set 'status: submitted' to file a frozen copy.",
                    field="uid",
                )
            )

        # Every claim and every audience target is verified BEFORE the first
        # write (ADR-088): the exercise / predecessor references (a caller
        # could otherwise attach this entry to another user's exercise or
        # masquerade a TRANSFORMS chain), each user: (a co-member), each
        # group: / teacher: (reachable), and teachers expanded to the groups
        # it means. A refusal here leaves nothing written; the post-persist
        # step writes only what passed. This is the one write path, so this
        # is the one place it runs.
        refs_check = await self.audience_resolver.validate_references(
            user_uid=user_uid,
            request=request,
        )
        if refs_check.is_error:
            # A turn-in against a revision its page offers the student none is
            # refused for that, whatever else the request named: the exercise
            # it revises is gone (and with it the teacher a request asks),
            # a newer revision was sent, or it is closed. Read only once the
            # check refused, so an admitted turn-in pays nothing for it, and a
            # check that failed is answered as it failed.
            if (
                request.fulfills_exercise_uid
                and not request.uid
                and refs_check.expect_error().category in _REFUSALS
            ):
                refusal = await self.backend.read_turn_in_refusal(
                    request.fulfills_exercise_uid, user_uid
                )
                if refusal.is_ok and refusal.value is not None:
                    return Result.fail(turn_in_refusal_error(refusal.value))
            return Result.fail(refs_check)
        resolved: ResolvedAudience = refs_check.value

        # ``public`` is portfolio publication and gated on TEACHER role. This
        # covers every entry point (the vault door, the /submissions/submit form, the JSON
        # API) so no path can publish a REGISTERED user's entry.
        if resolved.public:
            public_check = await self._require_teacher_for_public(user_uid)
            if public_check.is_error:
                return Result.fail(public_check)

        # A turn-in is an exercise link WITHOUT a caller uid: it must always
        # create fresh (FULFILLS_EXERCISE edge, revision mint), so it gets a
        # random uid — the Submit page, and a vault note's frozen copy.
        # A caller-supplied uid (every vault note carries one, from its first
        # sync) routes to the idempotent upsert below so re-syncing an edited
        # note updates in place — WITH or without a declared exercise, which
        # is stored as intent on the node, never as an edge (the frozen
        # copies carry the edges).
        submitted_against_uid = None if request.uid else request.fulfills_exercise_uid
        if request.uid:
            uid = EntityUID(request.uid)
        else:
            uid = UIDGenerator.generate_random_uid("ue")
        now = datetime.now()

        # Propagate exercise.enrichment_mode into metadata so InstructionResolver
        # can select the right template during LLM_SUMMARY / TRANSCRIBE_AND_STRUCTURE
        # processing. Caller-supplied metadata["enrichment_mode"] wins (explicit beats
        # implicit); the exercise lookup is best-effort and a miss is non-fatal.
        # Keyed on the declared exercise (not just turn-ins): a living entry
        # that declares an exercise and later runs an LLM pipeline should
        # resolve the exercise-specific enrichment mode too (Kody #508).
        metadata: dict[str, Any] = dict(request.metadata or {})
        if (
            request.fulfills_exercise_uid
            and self.exercise_service is not None
            and "enrichment_mode" not in metadata
        ):
            ex_result = await self.exercise_service.get_exercise(request.fulfills_exercise_uid)
            if ex_result.is_ok:
                ex_em = ex_result.value.enrichment_mode
                if ex_em is not None:
                    metadata["enrichment_mode"] = ex_em.value

        # The title is the student's (PR 7 ruling). A turn-in with none is
        # titled by the writer from its snapshot ("<root title> v<N>"), so it
        # goes down empty; anything else falls back to the upload's filename.
        # Whitespace is nothing, whichever door sent it.
        title = (request.title or "").strip() or (
            "" if submitted_against_uid else (request.original_filename or "Untitled")
        )
        entry = UserEntry(
            uid=uid,
            title=title,
            entity_type=EntityType.USER_ENTRY,
            user_uid=user_uid,
            # The author: on a user's own entry, its owner.
            created_by=user_uid,
            content=request.content,
            description=request.description,
            status=request.status
            or (
                EntityStatus.SUBMITTED
                if request.pipeline == Pipeline.TEACHER_REVIEW
                else EntityStatus.ACTIVE
            ),
            tags=tuple(request.tags),
            metadata=metadata,
            pipeline=request.pipeline,
            private=request.private,
            modality=request.modality,
            instructions=request.instructions,
            journal_mode=request.journal_mode,
            original_filename=request.original_filename,
            file_path=request.file_path,
            file_size=request.file_size,
            file_type=request.file_type,
            visibility=Visibility.PUBLIC if resolved.public else Visibility.PRIVATE,
            fulfills_exercise_uid=request.fulfills_exercise_uid,
            submitted_from_uid=copy_of.submitted_from_uid if copy_of else None,
            submission_fingerprint=copy_of.fingerprint if copy_of else None,
            created_at=now,
            updated_at=now,
        )

        # 2. Persist node (turn-in / living upsert / plain create)
        if submitted_against_uid:
            create_result = await self.backend.create_with_exercise_link(
                entry=entry,
                exercise_uid=submitted_against_uid,
            )
        elif request.uid:
            # Deterministic uid → idempotent MERGE-on-uid so vault re-sync of an
            # edited note updates in place instead of duplicating. A declared
            # ``fulfills_exercise_uid`` rides along as the intent property only
            # — no FULFILLS_EXERCISE edge, no revision mint (the living channel;
            # frozen copies file through the turn-in branch above).
            #
            # Ownership is enforced atomically inside `backend.upsert` (the MERGE
            # gates its write on the existing owner and returns not-found on a
            # mismatch), and so is immutability: a uid naming one of the
            # owner's own frozen submissions takes no write (R9). A separate
            # preflight read here would reintroduce the TOCTOU race the
            # constraint-backed MERGE exists to close.
            create_result = await self.backend.upsert(entry)
        else:
            create_result = await self.backend.create(entry)

        if create_result.is_error:
            return Result.fail(create_result)
        created: UserEntry = create_result.value

        # 3. Auto-create Interaction audit record — turn-ins only. A living
        # entry's declared intent is not a submission event; the audit record
        # mints when the frozen copy files. about_path_step_uid rides onto the
        # record as its INTERACTION_DURING context edge (ADR-051).
        if submitted_against_uid and self.interaction_service is not None:
            await self._create_interaction_record(
                entry_uid=created.uid,
                user_uid=user_uid,
                exercise_uid=submitted_against_uid,
                path_step_uid=request.about_path_step_uid,
            )

        # 4. Optional TRANSFORMS edge (multi-stage pipelines)
        if request.transforms_of_uid:
            transforms_result = await (
                relate(self.backend, created.uid)
                .via(RelationshipName.TRANSFORMS)
                .to(request.transforms_of_uid)
                .create()
            )
            if transforms_result.is_error:
                self.logger.warning(
                    f"Failed to create TRANSFORMS edge {created.uid} -> "
                    f"{request.transforms_of_uid}: {transforms_result.expect_error()}"
                )

        # 5. Apply the validated audience. A living upsert (caller-supplied
        # uid) is a draft and is never shared (R9) — validation refused any
        # audience naming someone, so there is nothing to write.
        if request.uid:
            outcome = ShareOutcome()
        else:
            share_result = await self.audience_resolver.resolve_and_share(
                entry_uid=created.uid,
                user_uid=user_uid,
                pipeline=request.pipeline,
                resolved=resolved,
            )
            if share_result.is_error:
                return Result.fail(share_result)
            outcome = share_result.value

        # 5a. Compensation. Every target was validated before the node was
        # written, so a refused write here is a change that landed in between
        # (a membership removed, a group deactivated) — and each write
        # re-checks its own authorisation, so no unauthorised edge exists.
        # Everything this call wrote is taken back: the node it created, with
        # every edge on it. A living upsert is not this call's node — its
        # failure is returned and the sync retries the file. A TEACHER_REVIEW
        # entry with a refused target and no standing request is the same
        # case with the same remedy (ADR-054 §3 post-persist).
        if outcome.any_failure:
            logged = ", ".join(f"{failure.target}: {failure.error}" for failure in outcome.failed)
            failure_summary = ", ".join(
                f"{failure.target}: {failure.reason}" for failure in outcome.failed
            )
            if request.uid:
                self.logger.warning(
                    f"Audience write refused on living UserEntry {created.uid}: {logged}"
                )
            else:
                self.logger.warning(
                    f"Compensating UserEntry {created.uid} after a refused audience write: {logged}"
                )
                cleanup = await self.backend.delete(created.uid, cascade=True)
                if cleanup.is_error:
                    self.logger.error(
                        f"Compensation delete of {created.uid} failed: {cleanup.expect_error()}"
                    )
            return Result.fail(
                Errors.validation(
                    "The audience could not be written as validated "
                    f"({failure_summary}); nothing was kept — check the target and retry",
                    field="audience",
                )
            )

        # 5b. Record SHARED_WITH_TEACHER on the Interaction audit record
        # (ADR-051 Phase 2). Direct call, not an event — only this method
        # knows the share outcome. Later transitions (REPORT_GENERATED,
        # COMPLETED, FAILED) are event-driven via interaction_result_handler.
        if (
            submitted_against_uid
            and request.pipeline == Pipeline.TEACHER_REVIEW
            and outcome.any_feedback_request
            and self.interaction_service is not None
        ):
            shared_result = await self.interaction_service.record_result(
                created.uid, InteractionResult.SHARED_WITH_TEACHER
            )
            if shared_result.is_error:
                self.logger.warning(
                    f"Failed to record SHARED_WITH_TEACHER for entry {created.uid}: "
                    f"{shared_result.expect_error()}"
                )

        self.logger.info(
            f"UserEntry created: {created.uid} (pipeline={request.pipeline.value}, "
            f"fulfills_exercise={request.fulfills_exercise_uid or '-'})"
        )

        # Post-persist embedding refresh (ADR-074) — pipeline-scoped
        # (``Pipeline.grounds_knowledge``): knowledge notes and activity notes,
        # periodic notes included, embed; turn-ins, teacher-review submissions
        # and LLM outputs never do. Private notes never do either (canon P3) —
        # no vector may exist for them, and the vault upsert retracts a stored
        # one when a note turns private or leaves those pipelines.
        # Covers the living-channel upsert too (vault re-sync of an edited
        # note lands here); content-hash idempotency makes an unchanged
        # re-sync a no-op at the worker.
        if created.pipeline.grounds_knowledge() and not created.private:
            await publish_embedding_requested(
                self.event_bus, EntityType.USER_ENTRY, created, self.logger
            )

        # A new person share rings its recipient (R10) — the one publisher,
        # shared with the post-create share door.
        await publish_entry_shared(self.event_bus, created, outcome, self.logger)

        # Event-side ``fulfills_exercise_uid`` means "a turn-in was filed" —
        # the exercise_handler subscriber runs the linker (scope and
        # membership validation) off it. A living entry's declared intent
        # must NOT trigger that machinery, so the field rides only for turn-ins.
        # ``submitted_group_uids`` / ``submitted_teacher_uids`` are the CREATED
        # subset of the feedback requests, so the teacher's bell never rings
        # for a re-filed one.
        await publish_event(
            self.event_bus,
            UserEntryCreated(
                entity_uid=created.uid,
                user_uid=user_uid,
                pipeline=request.pipeline.value,
                modality=request.modality.value if request.modality else None,
                fulfills_exercise_uid=submitted_against_uid,
                transforms_of_uid=request.transforms_of_uid,
                file_type=request.file_type,
                title=created.title,
                submitted_group_uids=outcome.newly_submitted_groups,
                submitted_teacher_uids=outcome.newly_submitted_teachers,
            ),
            self.logger,
        )

        return Result.ok((created, outcome))

    # =========================================================================
    # READ
    # =========================================================================

    @with_error_handling("get_user_entry")
    async def get_entry(self, uid: str, user_uid: UserUID) -> Result[UserEntry | None]:
        """Ownership-verified fetch. Returns ``None`` when not owned by user."""
        result = await self.backend.get(uid)
        if result.is_error:
            return Result.fail(result)
        entity = result.value
        if entity is None:
            return Result.ok(None)
        if getattr(entity, "user_uid", None) != user_uid:
            return Result.ok(None)
        return Result.ok(entity)

    @with_error_handling("read_turn_in_refusal")
    async def read_turn_in_refusal(
        self, exercise_uid: str, user_uid: UserUID
    ) -> Result[TurnInRefusalRow | None]:
        """Why the turn-in door would refuse the caller a turn-in against ``exercise_uid``.

        ``None`` unless it is a revision addressed to the caller that its page offers them no
        turn-in against. The door's own rule, read without its lock, for a page to say so
        before the student writes anything.

        Backend: UserEntryBackend.read_turn_in_refusal
        """
        return await self.backend.read_turn_in_refusal(exercise_uid, user_uid)

    # =========================================================================
    # PERIODIC NOTES (daily / weekly / monthly journal stubs)
    # =========================================================================
    # The membership predicate lives on the model (`UserEntry.is_periodic_note`)
    # — a pure function of the entry, shared by routes, ingestion, and the
    # EXTRACT_ACTIVITIES bridge gate.

    @with_error_handling("ensure_periodic_note")
    async def ensure_periodic_note(
        self, user_uid: UserUID, entry_kind: str, period_key: str, title: str
    ) -> Result[str]:
        """Find-or-create a periodic note; returns its deterministic uid.

        UID scheme (the persistence contract): ``periodic_note_uid(kind, user_uid,
        period_key)`` — ``user_uid`` among the hashed parts makes it globally
        unique, so two users sharing the same calendar period get independent
        notes without backend UID collisions. The kind and period ride in
        ``metadata`` (``entry_kind``, ``period_key``), where every reader takes
        them. ``period_key`` is the ISO date (daily), ``{year}-W{week:02d}``
        (weekly), ``{year}-{month:02d}`` (monthly), ``{year}-Q{quarter}``
        (quarterly), or ``{year}`` (yearly) — one key form per kind, each
        parseable by exactly one of ``core/utils/period_keys.py``'s parsers.

        SEAM (intended): an in-app periodic note is a SKUEL-only stub. It is NOT
        task-round-trip-eligible — outbound sync (vault_reconciler._run_outbound)
        processes only entries with pipeline=EXTRACT_ACTIVITIES that also carry a
        vault_file_path. This stub has neither; the *vault file* (created/edited
        in Obsidian with ``pipeline: extract_activities`` frontmatter, then
        ingested) is the source of truth for round-trip eligibility. Setting the
        pipeline here would NOT make it eligible (no vault_file_path), so it
        would only mislead — hence NONE.
        """
        if entry_kind not in PERIODIC_NOTE_KINDS:
            return Result.fail(Errors.validation(f"Unknown periodic-note kind: {entry_kind}"))
        uid = periodic_note_uid(entry_kind, user_uid, period_key)
        existing = await self.get_entry(uid, user_uid)
        if existing.is_error:
            return Result.fail(existing)
        if existing.value is None:
            created = await self.create_entry(
                UserEntryCreateRequest(
                    uid=uid,
                    title=title,
                    content="",
                    pipeline=Pipeline.NONE,
                    metadata={"entry_kind": entry_kind, "period_key": period_key},
                ),
                user_uid=user_uid,
            )
            if created.is_error:
                return Result.fail(created)
        return Result.ok(uid)

    @with_error_handling("list_user_entries")
    async def list_for_user(
        self,
        user_uid: UserUID,
        pipeline: Pipeline | None = None,
        status: EntityStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Result[list[UserEntry]]:
        """List entries owned by a user, optionally filtered by pipeline/status."""
        filters: dict[str, Any] = {
            "user_uid": user_uid,
            "entity_type": EntityType.USER_ENTRY.value,
        }
        if pipeline is not None:
            filters["pipeline"] = pipeline.value
        if status is not None:
            filters["status"] = status.value

        result = await self.backend.find_by(
            **filters,
            limit=limit,
            offset=offset,
            sort_by="created_at",
            sort_order="desc",
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    @with_error_handling("list_exercise_entries")
    async def list_exercise_entries(
        self,
        user_uid: UserUID,
        limit: int = 50,
    ) -> Result[list[UserEntry]]:
        """List the user's exercise submissions (submission history).

        Defined by the FULFILLS_EXERCISE edge, not by pipeline — an AI-destined
        turn-in belongs in the submitter's history exactly like a teacher-review
        one (systems review, 2026-07-03).

        Backend: UserEntryBackend.get_exercise_entries_for_user.
        """
        result = await self.backend.get_exercise_entries_for_user(user_uid, limit)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(self._to_domain_models(result.value or [], UserEntryDTO, UserEntry))

    @with_error_handling("list_knowledge_entries_with_grounding")
    async def list_knowledge_entries_with_grounding(
        self,
        user_uid: UserUID,
        limit: int = 500,
    ) -> Result[list[KnowledgeEntryGroundingRow]]:
        """Knowledge-pipeline entries with their knowledge chips.

        The read behind the knowledge-notes surface — the user reviews (and
        prunes) what SKUEL inferred about their notes; grounding edges are
        eager writes, the user is editor, not approver (ruling 2026-07-11).
        Each row carries its confidence-ordered ``chips``.

        Backend: _UserEntryContentMixin.get_knowledge_entries_with_grounding.
        """
        result = await self.backend.get_knowledge_entries_with_grounding(user_uid, limit)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    @with_error_handling("list_entry_knowledge_chips")
    async def list_entry_knowledge_chips(
        self, entry_uid: str, user_uid: UserUID
    ) -> Result[list[KnowledgeChip]]:
        """The knowledge an entry the user owns is linked to, as chips.

        Both writers' links: the ones the owner named with ``@ku`` and the ones
        the grounding pass inferred (only those carry ``inferred`` and can be
        removed by the owner). A graph read, so it needs no grounding service.

        Backend: _UserEntryContentMixin.get_entry_knowledge_chips.
        """
        return await self.backend.get_entry_knowledge_chips(entry_uid, user_uid)

    @with_error_handling("get_latest_copy_of_note")
    async def get_latest_copy_of_note(
        self,
        user_uid: UserUID,
        note_uid: str,
    ) -> Result[dict[str, Any] | None]:
        """The newest frozen copy filed from a vault note (uid, submission_fingerprint).

        The vault door's dedup source: a copy is filed only when the note's
        fingerprint differs from this row's. Returns ``None`` when the note
        was never submitted.

        Backend: _UserEntryCrudMixin.get_latest_copy_of_note.
        """
        return await self.backend.get_latest_copy_of_note(user_uid, note_uid)

    @with_error_handling("get_organized_children")
    async def get_organized_children(self, uid: str) -> Result[list[OrganizerResult]]:
        """Ordered ORGANIZES children of an entry — the emergent-MOC map.

        A user entry with outgoing ORGANIZES edges (drawn by the vault MOC
        ingestion, ``moc: true``) is a Map of Content; /gradebook/{uid} renders
        its children as cards. NOT ownership-verified — callers gate on an
        owner-scoped :meth:`get_entry` first.

        Backend: _OrganizesMixin.get_organized_children (shared with PsBackend).
        """
        return await self.backend.get_organized_children(uid)

    # =========================================================================
    # UPDATE
    # =========================================================================

    @with_error_handling("update_processed_content")
    async def update_processed_content(
        self,
        uid: str,
        processed_content: str,
        processed_file_path: str | None = None,
    ) -> Result[UserEntry]:
        """Update an entry's processed content (LLM/Deepgram output)."""
        updates: dict[str, Any] = {
            "processed_content": processed_content,
            "processing_completed_at": datetime.now(),
            "status": EntityStatus.COMPLETED.value,
        }
        if processed_file_path:
            updates["processed_file_path"] = processed_file_path
        result = await self.backend.update(uid, updates)
        if result.is_ok and result.value.pipeline.grounds_knowledge() and not result.value.private:
            # Post-persist embedding refresh (ADR-074) — non-private entries on
            # an embedded pipeline only
            await publish_embedding_requested(
                self.event_bus,
                EntityType.USER_ENTRY,
                result.value,
                self.logger,
                changed_fields=updates,
            )
        return result

    @with_error_handling("update_user_entry")
    async def update_entry(
        self,
        uid: str,
        user_uid: UserUID,
        request: UserEntryUpdateRequest,
    ) -> Result[UserEntry]:
        """Ownership-verified update of content-level fields."""
        owned = await self.get_entry(uid, user_uid)
        if owned.is_error:
            return Result.fail(owned)
        if owned.value is None:
            return Result.fail(Errors.not_found("UserEntry", uid))

        updates: dict[str, Any] = {}
        for attr_name in ("title", "content", "summary", "description"):
            value = getattr(request, attr_name, None)
            if value is not None:
                updates[attr_name] = value
        if request.tags is not None:
            updates["tags"] = list(request.tags)
        if request.metadata is not None:
            updates["metadata"] = request.metadata
        if not updates:
            return Result.fail(Errors.validation("No updatable fields provided", field="request"))
        updates["updated_at"] = datetime.now()
        result = await self.backend.update(uid, updates)
        if result.is_ok and result.value.pipeline.grounds_knowledge() and not result.value.private:
            # Post-persist embedding refresh (ADR-074) — non-private entries on
            # an embedded pipeline only; the changed_fields gate skips
            # tag/metadata-only edits.
            await publish_embedding_requested(
                self.event_bus,
                EntityType.USER_ENTRY,
                result.value,
                self.logger,
                changed_fields=updates,
            )
        return result

    # =========================================================================
    # JOURNAL CONTEXT
    # =========================================================================

    async def get_vault_notes_for_context(
        self, user_uid: UserUID, limit: int = 8
    ) -> Result[list[dict[str, Any]]]:
        """Vault-synced personal notes for the journal context digest.

        Returns up to ``limit`` notes (title + 300-char snippet) ordered by
        most-recently-updated. Only ``pipeline=knowledge`` entries with a
        ``vault_file_path`` in metadata are returned — so vault-synced
        doorway notes qualify (including consented ``je_pro/`` entries, which
        carry the same pipeline), while every other pipeline stays out.
        Notes marked ``private: true`` are
        excluded — this read feeds journal prompts (canon P3 gate).

        Backend: _UserEntryContentMixin.get_vault_notes_for_context.
        """
        return await self.backend.get_vault_notes_for_context(user_uid, limit)

    # =========================================================================
    # VAULT BRIDGE (ADR-070)
    # =========================================================================

    async def get_extracted_entities(self, entry_uid: str) -> Result[list[dict[str, Any]]]:
        """Return extracted entity UIDs + EXTRACTED_FROM edge properties.

        Backend: UserEntryBackend.get_extracted_entities_for_entry.
        """
        return await self.backend.get_extracted_entities_for_entry(entry_uid)

    async def update_extracted_vault_id(
        self, entry_uid: str, entity_uid: str, vault_id: str
    ) -> Result[bool]:
        """Set vault_id on an EXTRACTED_FROM edge after ID injection (ADR-070).

        Backend: UniversalNeo4jBackend (via _RelationshipCrudMixin).update_extracted_from_vault_id.
        """
        return await self.backend.update_extracted_from_vault_id(entry_uid, entity_uid, vault_id)

    # =========================================================================
    # PROCESSING PIPELINE (UserEntryProcessingService)
    # =========================================================================

    async def get_user_active_extraction_twins(
        self, user_uid: UserUID, labels: list[str]
    ) -> Result[list[ExtractionTwinRow]]:
        """Return the user's OWNED, non-terminal entities for extraction dedup Guard 4.

        Backend: UserEntryBackend.get_user_active_extraction_twins.
        """
        return await self.backend.get_user_active_extraction_twins(user_uid, labels)

    async def create_extracted_from_links(
        self, entry_uid: str, links: list[tuple[str, str, str | None, str | None]]
    ) -> Result[int]:
        """Batch-write EXTRACTED_FROM provenance edges for DSL-created entities (ADR-069).

        ``links`` is ``(entity_uid, source_line_hash, vault_id, source_line)``;
        the base (``source_line``) is written where the edge has none and kept
        where it has one.

        Backend: UserEntryBackend.create_extracted_from_links.
        """
        return await self.backend.create_extracted_from_links(entry_uid, links)

    async def advance_extracted_from_links(
        self, entry_uid: str, links: list[tuple[str, str, str, str]]
    ) -> Result[int]:
        """Move reconciled 🆔 lines' edges to the line as it now stands (ADR-070 Decision 3, R4).

        ``links`` is ``(entity_uid, source_line_hash, vault_id, source_line)`` for
        edges whose diff the reconciler consumed — the write it implied landed,
        or there was nothing to write. Base and digest are written as given, so
        the next sync diffs against this line; an edge whose write was refused
        is not among them and keeps its base (C1).

        Backend: UserEntryBackend.advance_extracted_from_links.
        """
        return await self.backend.advance_extracted_from_links(entry_uid, links)

    async def retire_extracted_from_links(
        self, entry_uid: str, links: list[tuple[str, str]]
    ) -> Result[int]:
        """Retire the EXTRACTED_FROM edges of 🆔 lines deleted from a surviving note (ADR-070).

        ``links`` is ``(entity_uid, vault_id)`` pairs. The task stays and is
        stamped with the edge's 🆔 and base — the R4 grace record: a 🆔 that
        reappears in any note within one sync re-links through
        ``revive_extracted_from_link``; the end-of-sync sweep judges the rest.

        Backend: UserEntryBackend.retire_extracted_from_links.
        """
        return await self.backend.retire_extracted_from_links(entry_uid, links)

    async def find_task_by_vault_id(
        self, user_uid: UserUID, vault_id: str
    ) -> Result[list[VaultIdTaskRow]]:
        """Every owned Task a 🆔 names — live edges first, then stamped tasks (R4).

        Backend: UserEntryBackend.find_task_by_vault_id.
        """
        return await self.backend.find_task_by_vault_id(user_uid, vault_id)

    async def repoint_extracted_from_link(
        self, entity_uid: str, vault_id: str, from_entry_uid: str, to_entry_uid: str
    ) -> Result[bool]:
        """Move a 🆔 line's edge to the note it was pasted into, base and digest intact (R4).

        Backend: UserEntryBackend.repoint_extracted_from_link.
        """
        return await self.backend.repoint_extracted_from_link(
            entity_uid, vault_id, from_entry_uid, to_entry_uid
        )

    async def revive_extracted_from_link(
        self,
        user_uid: UserUID,
        entity_uid: str,
        vault_id: str,
        entry_uid: str,
        source_line_hash: str | None,
    ) -> Result[bool]:
        """Re-link a stamped task to the note its 🆔 reappeared in; the stamp clears (R4).

        Backend: UserEntryBackend.revive_extracted_from_link.
        """
        return await self.backend.revive_extracted_from_link(
            user_uid, entity_uid, vault_id, entry_uid, source_line_hash
        )

    async def list_vault_retired_tasks(
        self, user_uid: UserUID, retired_before: datetime
    ) -> Result[list[VaultRetiredTaskRow]]:
        """Every owned Task stamped before ``retired_before`` — the sweep's input (R4).

        Backend: UserEntryBackend.list_vault_retired_tasks.
        """
        return await self.backend.list_vault_retired_tasks(user_uid, retired_before)

    async def clear_vault_retirement_stamps(
        self, user_uid: UserUID, stamps: list[tuple[str, str]]
    ) -> Result[int]:
        """Clear the retirement stamps the sweep has judged, keyed on the 🆔 as read (R4).

        Backend: UserEntryBackend.clear_vault_retirement_stamps.
        """
        return await self.backend.clear_vault_retirement_stamps(user_uid, stamps)

    async def read_graph_clock(self) -> Result[datetime]:
        """The database's ``datetime()`` — the sweep's cutoff, on the stamps' own clock (R4).

        Backend: UserEntryBackend.read_graph_clock.
        """
        return await self.backend.read_graph_clock()

    async def link_applied_knowledge(
        self, entry_uid: str, owner_uid: UserUID, knowledge_uids: Sequence[str]
    ) -> Result[AppliedKnowledgeLinks]:
        """Link an entry to the knowledge its references name, admitting each first.

        Writes ``(entry)-[:APPLIES_KNOWLEDGE]->(k)`` for each reference whose far end
        is shared curriculum a learner can read: a published Ku or PathStep
        (``REFLECTED_KNOWLEDGE_LABELS`` under ``link_edge_guard``'s rule). One
        admission read covers the whole list, before the first write.

        A uid that names nothing, another user's node, a node of another kind and a
        draft are each refused as ``not_found`` of the knowledge, with the reason in
        ``details`` only — so the refusal a caller records reads the same whichever
        it was. A refused reference writes nothing.

        Each write decides on its own whether it created the edge
        (``UserEntryBackend.write_applied_knowledge``, under the entry's
        write-lock), so ``credited`` holds no pair whose edge already stood —
        whichever writer made it. An inferred edge the owner now names becomes
        the owner's own.

        Fails only when the admission read fails; then nothing is written.
        """
        candidates = [
            LinkEdge(
                (entry_uid, uid, RelationshipName.APPLIES_KNOWLEDGE.value, None),
                uid,
                REFLECTED_KNOWLEDGE_LABELS,
            )
            for uid in dict.fromkeys(knowledge_uids)
        ]
        partition = await partition_link_edges(
            self.backend, candidates=candidates, owner_uid=owner_uid
        )
        if partition.is_error:
            return Result.fail(partition)

        unlinked: dict[str, ErrorContext] = {
            candidate.other_uid: Errors.not_found("Knowledge", candidate.other_uid, reason=reason)
            for candidate, reason in partition.value.refused
        }
        linked: list[str] = []
        credited: list[str] = []
        for candidate in partition.value.kept:
            written = await self.backend.write_applied_knowledge(entry_uid, candidate.other_uid)
            if written.is_error:
                unlinked[candidate.other_uid] = written.expect_error()
                continue
            if written.value is None:
                unlinked[candidate.other_uid] = Errors.not_found(
                    "Knowledge", candidate.other_uid, reason="gone before the write"
                )
                continue
            linked.append(candidate.other_uid)
            if written.value["created"] and not written.value["was_removed"]:
                credited.append(candidate.other_uid)
        return Result.ok(
            AppliedKnowledgeLinks(linked=tuple(linked), credited=tuple(credited), unlinked=unlinked)
        )

    async def retract_unnamed_knowledge(
        self, entry_uid: str, named_uids: Sequence[str]
    ) -> Result[list[str]]:
        """Unlink the knowledge the owner no longer names in the entry's text.

        The text is where the owner unnames knowledge: a link they named whose
        reference is gone from ``named_uids`` (every reference the text still
        makes, linkable or not) is retracted and recorded as removed, so the
        grounding pass never re-infers it and naming it again relinks it
        without a second substance credit. Links the grounding pass inferred
        are not the text's to retract. Returns the retracted uids.

        Backend: UserEntryBackend.retract_unnamed_knowledge.
        """
        return await self.backend.retract_unnamed_knowledge(entry_uid, list(named_uids))

    async def update_processing_state(
        self,
        uid: str,
        updates: dict[
            str, Any
        ],  # boundary: raw update patch — mixes scalars, datetimes, and a nested metadata dict that backend.update JSON-serializes into a string prop
    ) -> Result[UserEntry]:
        """Persist pipeline state on an entry (status, processing_error, run metadata).

        Internal to the processing pipeline — bypasses the ownership-verified
        ``update_entry`` path because the writer is the system, not the user,
        and the fields are processing bookkeeping, not user content.

        Backend: UserEntryBackend.update.
        """
        return await self.backend.update(uid, updates)

    # =========================================================================
    # DELETE
    # =========================================================================

    @with_error_handling("delete_user_entry")
    async def delete_entry(self, uid: str, user_uid: UserUID) -> Result[bool]:
        """Ownership-verified cascade delete."""
        owned = await self.get_entry(uid, user_uid)
        if owned.is_error:
            return Result.fail(owned)
        if owned.value is None:
            return Result.fail(Errors.not_found("UserEntry", uid))
        return await self.backend.delete(uid, cascade=True)

    @with_error_handling("delete_user_entry_as_teacher")
    async def delete_entry_as_teacher(self, uid: str, teacher_uid: UserUID) -> Result[bool]:
        """Cascade delete by a teacher the entry asks for feedback.

        The entry must ask this teacher for feedback — an active group the
        teacher owns, or the teacher directly (ADR-088 §2, §9). Mirrors
        ``TeacherReviewService._verify_entry_asks_teacher``:
        empty access → ``not_found`` (404) so a teacher the entry does not ask
        cannot distinguish between "entry does not exist" and "entry asks
        another teacher."
        """
        access = await self.teacher_has_feedback_authority(uid, teacher_uid)
        if access.is_error:
            return Result.fail(access)
        if not access.value:
            return Result.fail(Errors.not_found("UserEntry", uid))
        return await self.backend.delete(uid, cascade=True)

    async def teacher_has_feedback_authority(self, uid: str, teacher_uid: str) -> Result[bool]:
        """Whether the entry asks this teacher for feedback.

        True when the entry is ``SUBMITTED_TO_GROUP`` an active group the teacher
        owns, or ``SUBMITTED_TO_TEACHER`` the teacher (ADR-088 §2, §9) — the
        authority the review queue and every
        teacher-side reader and writer carry. Never true for the teacher's own
        entry, and never true for a uid that names no entry, so a caller that
        answers ``False`` with not-found cannot tell the two apart.

        Backend: ``UserEntryBackend.verify_entry_asks_teacher``
        """
        access = await self.backend.verify_entry_asks_teacher(uid, teacher_uid)
        if access.is_error:
            return Result.fail(access)
        return Result.ok(bool(access.value))

    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================

    async def _require_teacher_for_public(self, user_uid: UserUID) -> Result[None]:
        """Gate ``visibility=PUBLIC`` on TEACHER role. Fail-closed if role cannot
        be resolved."""
        if self.user_service is None:
            return Result.fail(
                Errors.forbidden(
                    action="publish public UserEntry",
                    reason=(
                        "PUBLIC visibility requires TEACHER role but role cannot "
                        "be resolved (user_service unavailable)."
                    ),
                    required_role=UserRole.TEACHER.value,
                )
            )
        user_result = await self.user_service.get_user(user_uid)
        if user_result.is_error:
            return Result.fail(user_result)
        user = user_result.value
        if user is None or not user.has_permission(UserRole.TEACHER):
            return Result.fail(
                Errors.forbidden(
                    action="publish public UserEntry",
                    reason="PUBLIC visibility requires TEACHER role.",
                    required_role=UserRole.TEACHER.value,
                )
            )
        return Result.ok(None)

    async def _create_interaction_record(
        self,
        entry_uid: str,
        user_uid: UserUID,
        exercise_uid: str,
        path_step_uid: str | None = None,
    ) -> None:
        """Fire-and-forget Interaction audit record.

        The entry is already persisted; a failure here is logged but not
        propagated. ``path_step_uid`` becomes the INTERACTION_DURING context
        edge: the step the turn-in was handed in from (ADR-051).
        """
        if self.interaction_service is None:
            return
        try:
            ia_uid = UIDGenerator.generate_random_uid("ia")
            interaction = Interaction(
                uid=ia_uid,
                title=f"user_entry — {exercise_uid}",
                entity_type=EntityType.INTERACTION,
                user_uid=user_uid,
                interaction_type=InteractionType.EXERCISE_SUBMISSION,
                target_uid=exercise_uid,
                source_entity_uid=entry_uid,
                context_path_step_uid=path_step_uid,
            )
            result = await self.interaction_service.create_interaction(interaction)
            if result.is_error:
                self.logger.warning(
                    f"Failed to create Interaction for UserEntry {entry_uid}: "
                    f"{result.expect_error()}"
                )
        except Exception as e:  # safety-net: audit must not fail the submission
            self.logger.warning(
                f"Unexpected error creating Interaction for UserEntry {entry_uid}: {e}"
            )
