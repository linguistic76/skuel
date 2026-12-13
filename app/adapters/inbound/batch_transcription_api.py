"""
Batch Transcription API Routes
================================

Endpoints for batch audio transcription (Tier 1).

Tier 2 (batch LLM txt→md) retired with ADR-054 — that path now lives
inside ``UserEntryProcessingService`` per the unified hub.

Endpoints:
- POST /api/journals/batch-transcribe     — admin console (confined staging roots)
- POST /api/journals/folder-transcribe    — the caller's own je_in/ → je_out/

See: core/services/transcription/batch_transcription_service.py
"""

from typing import Any, Literal, TypedDict

from adapters.inbound.auth import make_service_getter, require_admin, require_authenticated_user
from adapters.inbound.boundary import boundary_handler
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.form_helpers import read_json_body
from adapters.inbound.rate_limit import llm_quota_allowed, llm_quota_exceeded_error
from adapters.inbound.result_helpers import require_found
from core.config.intelligence_tier import IntelligenceTier
from core.models.type_hints import UserUID
from core.services.intelligence_tier_service import get_user_intelligence_tier
from core.services.journal import JournalBatchService
from core.services.journal.journal_batch_service import (
    INPUT_NOT_OPENED,
    NO_JOURNAL_FOLDERS_MESSAGE,
    JournalFolders,
    JournalFoldersChangedError,
    links_in_journal_folders_message,
)
from core.services.transcription.batch_transcription_service import (
    BatchFileOutcome,
    BatchStagingRoots,
    BatchTranscriptionPreview,
    BatchTranscriptionResult,
    FileFailed,
)
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

logger = get_logger("skuel.routes.batch_transcription.api")


def create_batch_transcription_api_routes(
    rt: RouteDecorator,
    batch_transcription_service: Any,
    journal_batch: JournalBatchService,
    staging_roots: BatchStagingRoots,
    user_service: Any = None,
    intelligence_tier: IntelligenceTier | None = None,
) -> None:
    """
    Create batch transcription API routes.

    Args:
        rt: Route decorator
        batch_transcription_service: BatchTranscriptionService
        journal_batch: finds the caller's own journal folders
            (``journal_batch.folders_for``) — folder-transcribe reads that
            ``je_in/`` and writes that ``je_out/``, where download and
            folder-process read
        staging_roots: server-configured ``BatchStagingRoots`` confining the
            admin batch-transcribe door away from all personal and curriculum
            vaults
        user_service: UserService for admin role checks + the per-user tier gate
        intelligence_tier: System intelligence tier for the per-user gate (ADR-043)
    """
    get_user_service = make_service_getter(user_service)

    @rt("/api/journals/batch-transcribe", methods=["POST"])
    @csrf_protected
    @require_admin(get_user_service)
    @boundary_handler(success_status=200)
    async def batch_transcribe(request: Request, current_user: Any = None) -> Result[BatchAnswer]:
        """
        Admin: batch transcribe audio files to text inside configured staging roots.

        POST body (JSON):
            input_dir: str — path inside SKUEL_BATCH_TRANSCRIBE_INPUT_ROOT (default: configured root)
            output_dir: str — path inside SKUEL_BATCH_TRANSCRIBE_OUTPUT_ROOT (default: configured root)
            skip_existing: bool — skip already-transcribed files (default: true)
            preview_only: bool — if true, return file list without transcribing (default: false)

        Returns:
            Preview: {files, total_files, total_size_mb, already_transcribed}
            Transcribe: {total_files, succeeded, failed, skipped, results, errors}
        """
        body = await read_json_body(request)
        input_dir = body.get("input_dir")
        output_dir = body.get("output_dir")
        skip_existing = bool(body.get("skip_existing", True))
        preview_only = bool(body.get("preview_only", False))

        # Both folders are confined to server-configured staging roots disjoint
        # from every vault root, opened without following links, and held open
        # for the entire run.
        held = staging_roots.hold(input_dir, output_dir, create_output=not preview_only)
        if held.is_error:
            return Result.fail(held)

        with held.value as (held_input, held_output):
            if preview_only:
                if not held_input.still_in_place() or (
                    held_output is not None and not held_output.still_in_place()
                ):
                    return Result.fail(
                        Errors.business(
                            rule="batch_folders_changed",
                            message="The staging folders changed during the request",
                        )
                    )
                logger.info(
                    f"Admin {current_user.uid} previewing batch transcription: {held_input.label}"
                )
                return _preview_answer(batch_transcription_service.preview(held_input, held_output))

            if held_output is None:  # create_output made and held it
                return Result.fail(
                    Errors.system("Output directory not held", operation="batch_transcribe")
                )
            logger.info(
                f"Admin {current_user.uid} starting batch transcription: "
                f"{held_input.label} → {held_output.label} (skip_existing={skip_existing})"
            )
            result = await batch_transcription_service.transcribe_batch(
                held_input, held_output, skip_existing=skip_existing
            )

        if result.is_error:
            return Result.fail(result)

        batch = result.value
        return Result.ok(_run_answer(batch))

    @rt("/api/journals/folder-transcribe", methods=["POST"])
    @csrf_protected
    @boundary_handler(success_status=200)
    async def folder_transcribe(request: Request) -> Result[BatchAnswer]:
        """
        User: batch transcribe the audio in the caller's own ``je_in/`` to ``je_out/``.

        Paths are fixed server-side (``JournalBatchService.folders_for`` — the
        caller's own journal folders). Client-supplied paths are ignored —
        accepting them would let any authenticated user read from and write to
        arbitrary server directories. An account without journal folders is
        refused (422) before anything is read.

        POST body (JSON):
            skip_existing: bool — skip already-transcribed files (default: true)
            preview_only: bool — if true, return file list without transcribing (default: false)

        Returns:
            Preview: {files, total_files, total_size_mb, already_transcribed}
            Transcribe: {total_files, succeeded, failed, skipped, results, errors}
        """
        user_uid = require_authenticated_user(request)

        # Per-user tier gate (ADR-043): every transcription spends Deepgram
        # money, so effective-CORE (REGISTERED) users are denied. Fail-secure —
        # missing dependencies mean the gate cannot be evaluated, so deny
        # rather than allow (mirrors askesis_api.py).
        if intelligence_tier is None or user_service is None:
            return Result.fail(
                Errors.forbidden(
                    action="batch transcription",
                    reason="AI features require a paid subscription",
                    required_role="MEMBER",
                )
            )
        user = require_found(await user_service.get_user(user_uid), "User", user_uid)
        if user.is_error:
            return Result.fail(Errors.database("get_user", "Could not verify user access tier"))
        effective_tier = get_user_intelligence_tier(intelligence_tier, user.value.role)
        if not effective_tier.ai_enabled:
            return Result.fail(
                Errors.forbidden(
                    action="batch transcription",
                    reason="AI features require a paid subscription",
                    required_role="MEMBER",
                )
            )

        # Paths are fixed server-side — the caller's own folders, never sourced
        # from the request body. Accepting client-supplied paths would let any
        # authenticated user read from and write to arbitrary server
        # directories (Codex P1).
        folders = journal_batch.folders_for(user_uid)
        if folders is None:
            return Result.fail(
                Errors.business(rule="journal_folders_required", message=NO_JOURNAL_FOLDERS_MESSAGE)
            )

        body = await read_json_body(request)
        skip_existing = body.get("skip_existing", True)
        preview_only = body.get("preview_only", False)

        # Held after the body is read, and checked as held: the run reads and
        # writes only the folders checked here. A link in je_in or je_out would
        # carry a read or a write somewhere else; refuse before anything is read.
        try:
            return await _transcribe_held_folders(
                journal_batch, folders, user_uid, skip_existing, preview_only
            )
        except JournalFoldersChangedError as e:
            return Result.fail(Errors.business(rule="journal_folders_held", message=str(e)))
        except OSError as e:
            # The folders are in place but the server could not hold them (no
            # descriptor left, an I/O error): its failure, not the account's.
            return Result.fail(
                Errors.system(f"The journal folders could not be held: {e}", operation="hold")
            )

    async def _transcribe_held_folders(
        journal_batch: JournalBatchService,
        folders: JournalFolders,
        user_uid: UserUID,
        skip_existing: bool,
        preview_only: bool,
    ) -> Result[BatchAnswer]:
        with journal_batch.hold(folders) as held:
            links = held.links_in_the_way()
            if links:
                return Result.fail(
                    Errors.business(
                        rule="journal_folders_hold_no_links",
                        message=links_in_journal_folders_message(links),
                    )
                )
            if held.input is None:
                return Result.fail(Errors.validation(held.why_no_input, field="input_dir"))
            # Listed but not searched, its files cannot be looked at: a preview
            # would count none of them, so it is refused as a run refuses it.
            if not held.input.searchable():
                return Result.fail(Errors.validation(INPUT_NOT_OPENED, field="input_dir"))

            if preview_only:
                logger.info(f"User {user_uid} previewing folder transcription")
                # A preview describes only what a run would read: folders
                # moved since they were held are refused, as a run refuses them.
                je_out = held.je_out_if_made
                if not held.input.still_in_place() or (
                    je_out is not None and not je_out.still_in_place()
                ):
                    raise JournalFoldersChangedError
                return _preview_answer(
                    batch_transcription_service.preview(held.input, held.je_out_if_made)
                )

            # The output folder is made and held before the quota: a run that
            # cannot write spends nothing.
            refusal = held.refusal_before_a_run(links_checked=True)
            if refusal is not None:
                return Result.fail(Errors.business(rule="journal_output_writable", message=refusal))
            # The handle the run writes through, taken before the quota too: a
            # folder moved since the check is refused here, at no cost.
            try:
                je_out = held.je_out()
            except OSError as e:
                return Result.fail(
                    Errors.business(
                        rule="journal_output_writable", message=f"No file processed: {e}"
                    )
                )

            # Per-user daily LLM quota, checked after the preview branch so a
            # preview (no Deepgram spend) never burns a unit — one unit per real
            # batch run, recorded immediately before the spend.
            if not llm_quota_allowed(user_uid):
                return Result.fail(llm_quota_exceeded_error())

            logger.info(
                f"User {user_uid} starting folder transcription (skip_existing={skip_existing})"
            )
            result = await batch_transcription_service.transcribe_batch(
                held.input, je_out, skip_existing=skip_existing
            )

        if result.is_error:
            return Result.fail(result)

        batch = result.value
        return Result.ok(_run_answer(batch))

    logger.info("Batch transcription API routes created")


class PreviewedFile(TypedDict):
    """One audio file a run would transcribe."""

    name: str
    size_mb: float


class PreviewAnswer(TypedDict):
    """A preview's answer: the files a run would transcribe, and those already done."""

    preview: Literal[True]
    files: list[PreviewedFile]
    total_files: int
    total_size_mb: float
    already_transcribed: list[str]


class RunAnswer(TypedDict):
    """A run's answer: what was transcribed, skipped and failed."""

    preview: Literal[False]
    total_files: int
    succeeded: int
    failed: int
    skipped: int
    results: list[BatchFileOutcome]
    errors: list[FileFailed]


#: What both batch doors answer; ``preview`` tells the two apart.
BatchAnswer = PreviewAnswer | RunAnswer


def _preview_answer(preview_result: Result[BatchTranscriptionPreview]) -> Result[BatchAnswer]:
    """A preview's answer: the files a run would transcribe, and those already done."""
    if preview_result.is_error:
        return Result.fail(preview_result)
    preview = preview_result.value
    return Result.ok(
        {
            "preview": True,
            "files": [{"name": f.name, "size_mb": f.size_mb} for f in preview.files],
            "total_files": preview.total_files,
            "total_size_mb": preview.total_size_mb,
            "already_transcribed": preview.already_transcribed,
        }
    )


def _run_answer(batch: BatchTranscriptionResult) -> RunAnswer:
    """A run's answer, as the batch reports it."""
    return {
        "preview": False,
        "total_files": batch.total_files,
        "succeeded": batch.succeeded,
        "failed": batch.failed,
        "skipped": batch.skipped,
        "results": batch.results,
        "errors": batch.errors,
    }


__all__ = ["create_batch_transcription_api_routes"]
