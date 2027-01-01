"""Journals domain routes — typed discussion door + the DNWF file/audio door.

Routes:
    GET  /journals                      — 3-column landing page (no Tasks+ sidebar)
    POST /journals/start                — open a discussion on typed text; returns response inline (zero-persistence, ADR-073)
    POST /journals/upload               — file upload handler (DNWF door)
    POST /journals/folder-process       — batch folder processing
    GET  /journals/je-out/{filename}    — download one of the caller's own outputs from their je_out/
    GET  /journals/daily                — find-or-create TODAY's daily note, redirect to it (the Tasks+ sidebar's Journal door)
    GET  /journals/{kind}/...           — find-or-create a period's note (daily/weekly/monthly/quarterly/yearly), redirect to it
    GET  /journals/{entry_uid}          — periodic-note page (editor + period navigator, inside the Tasks+ sidebar)
    POST /journals/follow-up            — conversation continuation (all tiers)
    POST /journals/stage1               — Stage 1 Scribe (FOUNDER audio door, FULL tier)
    POST /journals/stage2               — Stage 2 Thought Partner (FOUNDER audio door, FULL tier)
    POST /journals/stage3               — Stage 3 What Is Related (FOUNDER audio door, FULL tier)
"""

from __future__ import annotations

import contextlib
import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fasthtml.common import FT
from starlette.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.rate_limit import LLM_QUOTA_MESSAGE, llm_quota_allowed, rate_limited
from adapters.inbound.route_factories import parse_bool_param_strict, refuse_malformed
from core.constants import LLMDefaults
from core.models.enums.pipeline import ProcessingMode
from core.services.conversation import (
    build_source_selection,
    history_to_follow_up_context,
    parse_source_selection,
    parse_transcript,
    render_discussion_markdown,
    render_follow_up_context,
    safe_export_filename,
    serialize_transcript,
    transcript_to_pairs,
)
from core.services.intelligence_tier_service import get_user_intelligence_tier
from core.services.journal.journal_batch_service import (
    COMPILED_SUFFIX,
    LLM_UNAVAILABLE_MESSAGE,
    NO_JOURNAL_FOLDERS_MESSAGE,
    TRANSCRIPT_SUFFIX,
    TRANSCRIPTION_UNAVAILABLE_MESSAGE,
    JournalFoldersChangedError,
    output_extensions_for,
    unknown_mode_message,
)
from core.utils.logging import get_logger
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from ui.journals.components import render_upload_status as render_journal_upload_status
from ui.layouts.base_page import HtmlDocument

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import BinaryIO

    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.models.type_hints import UserUID
    from core.models.user.user import User
    from core.services.journal import BatchRunReport, HeldJournalFolders, JournalBatchService
    from services_bootstrap._container import Services


logger = get_logger("skuel.routes.journals")

# The journal download serves each account its own file at a URL every account
# shares, so neither a file nor a miss may be kept by a shared or browser cache.
_NO_STORE = {"Cache-Control": "private, no-store"}
# What a member is told when a request fails on the server: never the
# exception's own text, which can name the server's paths.
_FAILED_ON_THE_SERVER = "Something went wrong on the server; please try again."

#: A download is sent in parts of this size, so a large output is never held whole.
_DOWNLOAD_CHUNK_BYTES = 64 * 1024


def _attachment(filename: str) -> str:
    """The ``Content-Disposition`` value naming ``filename`` (RFC 6266).

    A name a header cannot carry as it is (outside ASCII, or holding a quote)
    is sent percent-encoded as ``filename*``.
    """
    quoted = quote(filename)
    if quoted != filename:
        return f"attachment; filename*=utf-8''{quoted}"
    return f'attachment; filename="{filename}"'


def _file_chunks(opened: BinaryIO) -> Iterator[bytes]:
    """The opened file in parts."""
    while chunk := opened.read(_DOWNLOAD_CHUNK_BYTES):
        yield chunk


class _OpenedFileResponse(StreamingResponse):
    """Streams a file already opened and closes it however the send ends.

    A client that disconnects mid-send leaves a plain streamed iterator
    suspended; this response closes the file itself rather than leaving it
    to garbage collection.
    """

    def __init__(self, opened: BinaryIO, *, media_type: str, headers: dict[str, str]) -> None:
        super().__init__(_file_chunks(opened), media_type=media_type, headers=headers)
        self._opened = opened

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._opened.close()


# Shown to effective-CORE users on every gated fragment — mirrors the
# Errors.forbidden reason used across the AI surfaces (askesis, exercises…).
AI_SUBSCRIPTION_MESSAGE = (
    "AI features require a paid subscription. Upgrade to MEMBER to unlock AI journals."
)


# ---------------------------------------------------------------------------
# Helpers
#
# The je_in/upload → je_out batch pipeline (transcription, LLM compile,
# exemplar injection, the je_* staging-folder layout) lives in
# ``core.services.journal.JournalBatchService`` — routes here only parse the
# request, gate auth/tier, ask the service for the caller's own folders
# (``folders_for``, once per request, before any spend), call the service, and
# render fragments.
# ---------------------------------------------------------------------------


def _grounding_dials(summon_canon: str, summon_vault: str) -> Result[tuple[bool, bool]]:
    """The composer's two grounding checkboxes (canon, vault): unchecked is off, and
    a value the checkbox could not have sent is a validation error."""
    canon = parse_bool_param_strict(summon_canon, "summon_canon", default=False)
    if canon.is_error:
        return Result.fail(canon)
    vault = parse_bool_param_strict(summon_vault, "summon_vault", default=False)
    if vault.is_error:
        return Result.fail(vault)
    return Result.ok((canon.value, vault.value))


def _render_batch_report(report: BatchRunReport, status_id: str) -> FT:
    """Render a ``BatchRunReport`` as the upload-status fragment."""
    return render_journal_upload_status(
        "completed" if report.ok else "error",
        report.message,
        is_error=not report.ok,
        status_id=status_id,
    )


async def _process_single_upload(
    *,
    file_content: bytes,
    filename: str,
    title: str,
    processing_mode: ProcessingMode,
    instructions: str | None,
    user_uid: UserUID,
    is_founder: bool,
    retarget_workspace: bool,
    journal_batch: JournalBatchService,
    folders: HeldJournalFolders | None,
    summon_canon: bool = False,
    summon_vault: bool = False,
) -> FT | HTMLResponse:
    """Process one uploaded file and return an inline fragment.

    Zero-persistence (ADR-073): no ``UserEntry`` is created. Text files compile
    via the LLM; audio transcribes via Deepgram. FOUNDER audio hands the
    transcript to the interactive DNWF review→Scribe flow; everyone else gets
    the result fragment. With ``folders`` the output is also written to the
    account's own ``je_out/`` and the fragment offers its download; without
    (no personal vault, or one reached through the local agent) nothing is
    written and the fragment shows the result on the page.
    """
    from fasthtml.common import Div, to_xml

    from core.models.conversation import ROLE_ASSISTANT, ROLE_USER
    from ui.journals import FileOutputFragment, TranscriptReviewFragment

    # canon=[] (whole shelf) — the upload form carries no per-book picker (C3);
    # the door's coarse booleans ride the composer so a Save records them.
    def _file_transcript(source_text: str, output: str) -> str:
        """The source→output opening pair (Option A) as a structured transcript."""
        return serialize_transcript([(ROLE_USER, source_text), (ROLE_ASSISTANT, output)])

    def _workspace(fragment: FT) -> FT | HTMLResponse:
        # Success fragments are rooted at ``#journal-workspace``. On the
        # ``/journals`` landing (``retarget_workspace``) the form posts with
        # ``hx_target="#upload-status"`` (right panel), so retarget to the centre
        # workspace in place — mirrors ``/journals/start``. On pages without a
        # workspace (``/submissions/journal``) the fragment swaps into the form's
        # own ``#upload-status`` target, inside a new ``#upload-status`` so the
        # form keeps a target for its next upload.
        if not retarget_workspace:
            return Div(fragment, id="upload-status", cls="mt-4 max-w-[840px] mx-auto")
        return HTMLResponse(
            to_xml(fragment),
            headers={"HX-Retarget": "#journal-workspace", "HX-Reswap": "outerHTML"},
        )

    stem = Path(filename).stem

    def _keep(suffix: str, content: str) -> str | None:
        """Write the output to the account's ``je_out/``; ``None`` when it is not written.

        Not written when the account has no folders, or when the write fails:
        the result was already paid for, so it is shown on the page instead.
        """
        if folders is None:
            return None
        try:
            return journal_batch.write_output(folders, stem, suffix, content)
        except OSError as e:
            logger.warning(f"Journal output not written for {user_uid}: {e}")
            return None

    if processing_mode == ProcessingMode.INSTRUCTIONS_ONLY:
        try:
            text_content = file_content.decode("utf-8")
        except UnicodeDecodeError:
            return render_journal_upload_status(
                "error",
                "File must be valid UTF-8 text for Instructions only mode",
                is_error=True,
            )
        # Daily LLM quota — after the decode validation, immediately before
        # the paid compile, so a rejected file never burns a unit.
        if not llm_quota_allowed(user_uid):
            return render_journal_upload_status("error", LLM_QUOTA_MESSAGE, is_error=True)
        compiled = await journal_batch.compile_text(
            text_content,
            instructions,
            user_uid=user_uid,
            is_founder=is_founder,
            folders=folders,
            summon_canon=summon_canon,
            summon_vault=summon_vault,
        )
        if compiled.is_error:
            return render_journal_upload_status(
                "error", compiled.expect_error().display_message, is_error=True
            )
        out_name = _keep(COMPILED_SUFFIX, compiled.value)
        return _workspace(
            FileOutputFragment(
                title=title,
                output_filename=out_name,
                response_output=compiled.value,
                is_founder=is_founder,
                transcript_json=_file_transcript(text_content, compiled.value),
                summon_canon=summon_canon,
                summon_vault=summon_vault,
            )
        )

    # Transcription modes (audio) — require Deepgram (FULL tier).
    if not journal_batch.transcription_available:
        return render_journal_upload_status(
            "error", TRANSCRIPTION_UNAVAILABLE_MESSAGE, is_error=True
        )

    # Preflight the LLM step before spending Deepgram quota: STANDARD
    # transcribe_and_instructions compiles the transcript via the LLM, so a
    # missing llm_caller must fail up front. (FOUNDER goes to review→Scribe and
    # does not compile here, so it needs no LLM at this stage.)
    if (
        processing_mode == ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS
        and not is_founder
        and not journal_batch.llm_available
    ):
        return render_journal_upload_status("error", LLM_UNAVAILABLE_MESSAGE, is_error=True)

    # Daily LLM quota — after the availability preflights, immediately before
    # the paid transcription, so a service-unavailable rejection burns nothing.
    if not llm_quota_allowed(user_uid):
        return render_journal_upload_status("error", LLM_QUOTA_MESSAGE, is_error=True)

    transcript_result = await journal_batch.transcribe_upload(
        file_content, Path(filename).suffix or ".audio"
    )
    if transcript_result.is_error:
        logger.error("Single-file transcription failed: %s", transcript_result.expect_error())
        return render_journal_upload_status(
            "error", "Transcription failed — please try again.", is_error=True
        )
    transcript = transcript_result.value

    if is_founder:
        # FOUNDER: keep the raw transcript in je_out (when the account has one)
        # and hand it to the DNWF review→Scribe flow (stateless stage routes
        # take over from here).
        _keep(TRANSCRIPT_SUFFIX, transcript)
        return _workspace(TranscriptReviewFragment(transcript=transcript, title=title))

    if processing_mode == ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS:
        compiled = await journal_batch.compile_text(
            transcript,
            instructions,
            user_uid=user_uid,
            is_founder=False,
            folders=folders,
        )
        if compiled.is_error:
            return render_journal_upload_status(
                "error", compiled.expect_error().display_message, is_error=True
            )
        out_name = _keep(COMPILED_SUFFIX, compiled.value)
        return _workspace(
            FileOutputFragment(
                title=title,
                output_filename=out_name,
                response_output=compiled.value,
                is_founder=is_founder,
                transcript_json=_file_transcript(transcript, compiled.value),
                summon_canon=summon_canon,
                summon_vault=summon_vault,
            )
        )

    # transcribe_only (STANDARD) — raw transcript download. source == output, so
    # a synthetic "Transcribe: {title}" user turn avoids duplicating the full
    # transcript in both turns (ADR-078 P3 decision 3, transcribe_only).
    out_name = _keep(TRANSCRIPT_SUFFIX, transcript)
    return _workspace(
        FileOutputFragment(
            title=title,
            output_filename=out_name,
            response_output=transcript,
            is_founder=is_founder,
            transcript_json=_file_transcript(f"Transcribe: {title}", transcript),
            summon_canon=summon_canon,
            summon_vault=summon_vault,
        )
    )


# ---------------------------------------------------------------------------
# Route factory
# ---------------------------------------------------------------------------


def create_journals_routes(
    rt: RouteDecorator,
    services: Services,
) -> None:
    """Register Journal domain routes."""

    assert services.user is not None, "UserService must be wired before journals routes"
    user_service = services.user
    intelligence_tier = services.intelligence_tier  # system ceiling for the per-user AI gate
    journal_service = services.journal  # None when INTELLIGENCE_TIER=core
    user_entry_service = services.user_entry
    # The je_in/upload → je_out pipeline engine — tier-independent (present in
    # CORE and FULL; each mode degrades to its tier-error message internally).
    assert services.journal_batch is not None, (
        "JournalBatchService must be wired before journals routes"
    )
    journal_batch = services.journal_batch
    # ADR-078 discussion store — tier-independent (present in CORE and FULL), but
    # only reached at FULL tier since /journals/start requires journal_service.
    assert services.conversation is not None, (
        "ConversationService must be wired before journals routes"
    )
    conversation_service = services.conversation

    async def _load_ai_gated_user(user_uid: UserUID) -> User | None:
        """Load the user behind the per-user AI gate (ADR-043) — ``None`` = denied.

        REGISTERED signups resolve to effective CORE even on a FULL system, so
        they must never reach ``run_discussion``, ``run_follow_up``, the upload
        pipeline, or ``stage1``-``stage3`` — each call spends OpenAI/Deepgram
        money. Fail-secure: a missing tier or a failed user lookup means the
        gate cannot be evaluated, so deny rather than allow (mirrors
        ``askesis_ui.py``).

        The daily LLM quota is deliberately NOT checked here: this gate runs
        before request validation, and a rejected request must never burn a
        unit. Each route checks ``llm_quota_allowed`` immediately before its
        money-spending service call instead.

        Returns the loaded ``User`` so ONE lookup serves both this gate and any
        FOUNDER entitlement check on the same request — callers read
        ``user.journal_tier.is_founder()`` off the returned object instead of a
        second ``_resolve_founder`` load (pinned by
        ``test_journals_follow_up_gate.py``).
        """
        if intelligence_tier is None:
            return None
        user_result = await user_service.get_user(user_uid)
        if user_result.is_error or user_result.value is None:
            return None
        if not get_user_intelligence_tier(intelligence_tier, user_result.value.role).ai_enabled:
            return None
        return user_result.value

    async def _require_ai_founder(user_uid: UserUID) -> FT | None:
        """Enforce the per-user AI subscription gate and FOUNDER tier in one lookup.

        Returns an ``ErrorFragment`` on denial, or ``None`` when the caller passes
        both gates.
        """
        from ui.journals import ErrorFragment

        gated_user = await _load_ai_gated_user(user_uid)
        if gated_user is None:
            return ErrorFragment(AI_SUBSCRIPTION_MESSAGE)
        if not gated_user.journal_tier.is_founder():
            return ErrorFragment("Founder workflow is not available for your account.")
        return None

    async def _resolve_founder(user_uid: UserUID) -> bool:
        """THE FOUNDER-tier gate for journals entitlements (fail-closed).

        A POST flag is forgeable, so every founder entitlement resolves the tier
        server-side through this one helper — a load error reads as not-founder,
        never as founder (a drifted hand-rolled copy could silently open a paid
        feature). Handlers that already load the full ``User`` for the page use
        ``user.journal_tier.is_founder()`` directly on that object instead.
        """
        user_result = await user_service.get_user(user_uid)
        return (
            user_result.is_ok
            and user_result.value is not None
            and user_result.value.journal_tier.is_founder()
        )

    # ------------------------------------------------------------------
    # GET /journals — landing page
    # ------------------------------------------------------------------

    @rt("/journals", methods=["GET"])
    async def journals_page(request: Request) -> FT | HtmlDocument | Response:
        user_uid = require_authenticated_user(request)

        from ui.journals.chat_page import JournalsLandingPage

        user_result = await user_service.get_user(user_uid)
        if user_result.is_error or user_result.value is None:
            return Response("Could not load user", status_code=500)
        user = user_result.value

        # The canon shelf source-picker is a FOUNDER dial (like the follow-up
        # composer's), so only FOUNDERs pay the shelf read. Fail-soft: an empty
        # list (CORE tier / no canon / read error) renders no picker.
        shelf_books: list[dict[str, str]] = []
        if user.journal_tier.is_founder() and journal_service is not None:
            shelf_result = await journal_service.list_canon_shelf()
            if shelf_result.is_ok:
                shelf_books = [
                    {"resource_uid": b["resource_uid"], "title": b["title"]}
                    for b in shelf_result.value
                ]

        # Revisit list (ADR-078): the user's owned discussion sessions, most-
        # recent first. Tier-independent + fail-soft — a read error or CORE tier
        # (no sessions created) simply renders the empty-state hint.
        sessions_result = await conversation_service.list_sessions(user_uid)
        sessions = sessions_result.value if sessions_result.is_ok else []

        # LLM-switcher options for the start-form picker (from the wired caller;
        # empty on CORE / no journal_service → no picker, safe default).
        model_options = journal_service.available_chat_models() if journal_service else []

        page_content = JournalsLandingPage(
            user=user,
            shelf_books=shelf_books,
            sessions=sessions,
            model_options=model_options,
            has_journal_folders=journal_batch.folders_for(user_uid) is not None,
        )

        if request.headers.get("HX-Request"):
            return page_content

        from ui.layouts.base_page import BasePage
        from ui.layouts.page_types import PageType

        return BasePage(
            content=page_content,
            title="Journal",
            page_type=PageType.CUSTOM,
            request=request,
            active_page="journals",
        )

    # ------------------------------------------------------------------
    # POST /journals/start — run the workflow on typed text, return inline
    # ------------------------------------------------------------------

    @rt("/journals/start", methods=["POST"])
    @csrf_protected
    @rate_limited(per_user=10, window_s=60)
    async def journals_start(request: Request) -> FT | HTMLResponse:
        """Open a journal discussion on typed text and return it inline.

        Zero-persistence (ADR-073): the journal is a private workshop — nothing is
        written to the database. Both tiers get the same discussion experience
        (ruling: typed = discussion): a companion voice that lets the user lead
        (``run_discussion``). UserContext grounds every discussion; the canon
        shelf checkboxes and the vault toggle are FOUNDER dials, gated
        server-side (a forgeable POST flag can't unlock them for other tiers).
        The DNWF Scribe→Thought-Partner→What-Is-Related staging lives on the
        file/audio door, not here. Follow-ups run through ``/journals/follow-up``.

        On success returns ``StandardResponseFragment`` retargeted from the
        form's default ``#start-status`` to ``#journal-workspace`` so it replaces
        the landing centre in place. On error returns an inline message swapped
        into ``#start-status``.
        """
        from fasthtml.common import Div as _Div
        from fasthtml.common import P as _P
        from fasthtml.common import to_xml

        from core.models.enums.user_enums import JournalMode
        from ui.journals import StandardResponseFragment

        def _err(msg: str) -> FT:
            return _Div(_P(msg, cls="text-sm text-error", role="alert"), id="start-status")

        user_uid = require_authenticated_user(request)

        gated_user = await _load_ai_gated_user(user_uid)
        if gated_user is None:
            return _err(AI_SUBSCRIPTION_MESSAGE)

        form = await request.form()
        raw_entry = str(form.get("raw_entry", "")).strip()

        if not raw_entry:
            return _err("Please write something before continuing.")

        if journal_service is None:
            return _err("Journal AI features are not available.")

        is_founder = gated_user.journal_tier.is_founder()
        # Title = first ~60 chars of the opening message, no LLM (ADR-078 refinement
        # 2) — a deterministic label, inline-editable in the revisit list.
        title = raw_entry.split("\n")[0].strip()[:60] or "Journal Entry"

        # Source dials (FOUNDER entitlements — gated server-side). The canon
        # shelf is per-book checkboxes: the checked ``resource_uids`` scope the
        # draw (C3), and any book checked means "summon canon". The vault is a
        # single toggle. Non-FOUNDERs discuss on UserContext alone.
        canon_book_uids = (
            [u for u in form.getlist("canon_book_uids") if isinstance(u, str) and u]
            if is_founder
            else []
        )
        summon_vault = is_founder and str(form.get("summon_vault", "")).strip().lower() == "true"
        summon_canon = bool(canon_book_uids)

        # Per-conversation model choice from the start-form picker (gated
        # OpenAI-safe in the service; the picker only offers serveable models).
        model = str(form.get("model", "")).strip()

        # Daily LLM quota — checked after every validation, immediately before
        # the paid call, so a rejected request never burns a unit.
        if not llm_quota_allowed(user_uid):
            return _err(LLM_QUOTA_MESSAGE)

        ai_result = await journal_service.run_discussion(
            raw_entry,
            user_uid,
            JournalMode.default(),
            summon_canon=summon_canon,
            summon_vault=summon_vault,
            canon_book_uids=canon_book_uids or None,
            model=model or None,
        )

        if ai_result.is_error:
            logger.error(
                "journals_start AI call failed for %s: %s",
                user_uid,
                ai_result.expect_error(),
            )
            return _err("Could not generate a response. Please try again.")

        ai_text = ai_result.value.text

        # Ephemeral by default (ADR-078 §5, founder realignment 2026-07-13): a
        # discussion is NOT saved automatically. The opening user/assistant pair
        # rides the composer as a structured ``transcript_json`` accumulator that
        # dies on reload; nothing is written to the store until the user presses
        # *Save this chat* (POST /journals/save). This reverts P2's create-on-
        # first-reply auto-save (guard 7, ADR-078 §7).
        from core.models.conversation import ROLE_ASSISTANT, ROLE_USER

        transcript_json = serialize_transcript([(ROLE_USER, raw_entry), (ROLE_ASSISTANT, ai_text)])

        workspace = StandardResponseFragment(
            raw_entry=raw_entry,
            title=title,
            response_output=ai_text,
            transcript_json=transcript_json,
            mode=JournalMode.default(),
            is_founder=is_founder,
            sources=ai_result.value.sources,
            canon_book_uids=tuple(canon_book_uids),
            # Pre-check the composer dials to the opening grounding so a later
            # *Save* records the source selection the door actually used, not an
            # off-by-default one (Codex #638 P2).
            summon_canon=summon_canon,
            summon_vault=summon_vault,
            # Carry the chosen model into the composer so follow-ups keep it and a
            # later Save records it.
            model=model,
            model_options=journal_service.available_chat_models(),
        )

        return HTMLResponse(
            to_xml(workspace),
            headers={"HX-Retarget": "#journal-workspace", "HX-Reswap": "outerHTML"},
        )

    # ------------------------------------------------------------------
    # POST /journals/upload — file upload handler
    # ------------------------------------------------------------------

    @rt("/journals/upload", methods=["POST"])
    @csrf_protected
    @rate_limited(per_user=10, window_s=60)
    async def journals_upload(request: Request) -> FT | HTMLResponse:
        """HTMX endpoint for journal file upload — zero-persistence (ADR-073).

        Three processing modes driven by the ``processing_mode`` form field:
        - ``transcribe_only``            — audio → transcript (Deepgram)
        - ``transcribe_and_instructions``— audio → transcript → LLM structuring
        - ``instructions_only``          — text file → LLM compile

        Every path returns an inline fragment and writes nothing to Neo4j. A
        single file gets a rich inline result (FOUNDER audio → transcript review
        → Scribe), its output also written to the caller's own ``je_out/`` when
        the account has journal folders. Multiple files run the shared batch
        engine to that ``je_out/`` and are refused for an account without one.
        """
        import tempfile

        from starlette.datastructures import UploadFile

        try:
            user_uid = require_authenticated_user(request)
            form = await request.form()
            raw_title = form.get("title")
            custom_title = str(raw_title).strip() if raw_title else ""

            status_id = "upload-status"

            # Every upload mode spends external-API money (Deepgram and/or LLM),
            # so the whole route sits behind the per-user AI gate.
            gated_user = await _load_ai_gated_user(user_uid)
            if gated_user is None:
                return render_journal_upload_status(
                    "error", AI_SUBSCRIPTION_MESSAGE, is_error=True, status_id=status_id
                )

            raw_files = form.getlist("file")
            uploaded_files = [f for f in raw_files if isinstance(f, UploadFile)]

            if not uploaded_files:
                return render_journal_upload_status(
                    "error", "No file provided", is_error=True, status_id=status_id
                )

            max_journal_files = 20
            if len(uploaded_files) > max_journal_files:
                return render_journal_upload_status(
                    "error",
                    f"Too many files: {len(uploaded_files)} (max {max_journal_files})",
                    is_error=True,
                    status_id=status_id,
                )

            # Fail closed on an unrecognised mode BEFORE any Deepgram/LLM spend.
            # The batch door has always rejected these; the single-file door used
            # to fall through to the transcribe tail after burning quota.
            raw_mode = str(form.get("processing_mode", "")).strip()
            parsed_mode = ProcessingMode.from_string(raw_mode)
            if parsed_mode is None:
                return render_journal_upload_status(
                    "error", unknown_mode_message(raw_mode), is_error=True, status_id=status_id
                )
            processing_mode = parsed_mode
            instruction_filename = str(form.get("instruction_filename", "")).strip()
            instruction_content = str(form.get("instruction_content", "")).strip()
            instructions = journal_batch.resolve_instructions(
                instruction_content=instruction_content,
                instruction_filename=instruction_filename,
                processing_mode=processing_mode,
            )

            is_founder = gated_user.journal_tier.is_founder()
            # The caller's own folders, found once before any spend; ``None``
            # (no vault, or a local-agent vault) keeps a single result on the
            # page and refuses a batch.
            folders = journal_batch.folders_for(user_uid)

            # Only the /journals landing form carries a #journal-workspace to
            # retarget into; the /submissions/journal form omits this flag and
            # keeps its result in #upload-status (Codex #478).
            retarget_workspace = bool(form.get("workspace_target"))

            # Grounding dials for the file path (FOUNDER instructions_only):
            # the compile has no review gate to check, so the intent rides the
            # upload form. Absent/anything-but-"true" → ungrounded (default).
            summon_canon = str(form.get("summon_canon", "")).strip().lower() == "true"
            summon_vault = str(form.get("summon_vault", "")).strip().lower() == "true"

            if len(uploaded_files) == 1:
                uploaded_file = uploaded_files[0]
                file_content = await uploaded_file.read()
                filename = uploaded_file.filename or "unknown"
                title = custom_title or filename
                # Daily quota lives inside _process_single_upload, after its
                # mode-specific validations (UTF-8 decode, service preflights)
                # — a rejected file must never burn a unit (Codex round 2 P2).
                # The account's folders are held open for the whole request:
                # the example pairs and the output are read and written through
                # the folders checked here, never through their names again.
                with contextlib.ExitStack() as stack:
                    held = None
                    if folders is not None:
                        try:
                            held = stack.enter_context(journal_batch.hold(folders))
                        except JournalFoldersChangedError:
                            # The vault went away during the upload: answer inline,
                            # reading no examples and writing no file.
                            held = None
                    return await _process_single_upload(
                        file_content=file_content,
                        filename=filename,
                        title=title,
                        processing_mode=processing_mode,
                        instructions=instructions,
                        user_uid=user_uid,
                        is_founder=is_founder,
                        retarget_workspace=retarget_workspace,
                        journal_batch=journal_batch,
                        folders=held,
                        summon_canon=summon_canon,
                        summon_vault=summon_vault,
                    )

            if folders is None:
                return render_journal_upload_status(
                    "error", NO_JOURNAL_FOLDERS_MESSAGE, is_error=True, status_id=status_id
                )

            # Multiple files — write to a temp dir and run the shared batch engine
            # (same je_in → je_out cycle as /journals/folder-process). No entries.
            #
            # Only files the selected mode actually processes produce je_out output,
            # so only those can collide — dedup by stem within that filtered set
            # (an ignored ``meeting.txt`` next to ``meeting.mp3`` under "Transcribe
            # only" is not a collision). Non-processed files are still written to
            # temp; the batch engine ignores them.
            output_exts = output_extensions_for(processing_mode)
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_path = Path(tmp_dir)
                seen_stems: set[str] = set()
                for uploaded_file in uploaded_files:
                    name = Path(uploaded_file.filename or "unknown").name
                    # The batch writes je_out outputs by stem (``{stem}.txt`` /
                    # ``{stem}_out.md``), so two output-producing files sharing a stem
                    # (``meeting.mp3`` + ``meeting.wav``) would collapse — reject that.
                    if Path(name).suffix.lower() in output_exts:
                        file_stem = Path(name).stem
                        if file_stem in seen_stems:
                            return render_journal_upload_status(
                                "error",
                                f"Two files map to the same je_out/ output ('{file_stem}') "
                                "in this batch. Rename one and retry.",
                                is_error=True,
                                status_id=status_id,
                            )
                        seen_stems.add(file_stem)
                    (tmp_path / name).write_bytes(await uploaded_file.read())
                # Held from the link check to the last write: the run reads and
                # writes only the folders checked here.
                with journal_batch.hold(folders, tmp_path) as held:
                    refusal = held.refusal_before_a_run()
                    if refusal is not None:
                        return render_journal_upload_status(
                            "error", refusal, is_error=True, status_id=status_id
                        )
                    # Daily LLM quota — after every validation (incl. the stem
                    # collision check and the folder check above), right before the
                    # paid batch run. One unit per batch, not per file: a coarse
                    # cost ceiling.
                    if not llm_quota_allowed(user_uid):
                        return render_journal_upload_status(
                            "error", LLM_QUOTA_MESSAGE, is_error=True, status_id=status_id
                        )
                    report = await journal_batch.run_batch(
                        held,
                        processing_mode,
                        instructions,
                        # Uploads are fresh content — never reuse a stale same-stem
                        # transcript already sitting in the caller's je_out/ folder.
                        skip_existing=False,
                    )
                return _render_batch_report(report, status_id)

        except Exception as e:  # safety-net: HTMX fragment error boundary
            logger.error(f"Error uploading journal: {e}", exc_info=True)
            # The exception's text can name server paths: the log keeps it.
            return render_journal_upload_status("error", _FAILED_ON_THE_SERVER, is_error=True)

    # ------------------------------------------------------------------
    # POST /journals/folder-process — batch folder processing
    # ------------------------------------------------------------------

    @rt("/journals/folder-process", methods=["POST"])
    @csrf_protected
    @rate_limited(per_user=5, window_s=60)
    async def journals_folder_process(request: Request) -> FT:
        """HTMX endpoint: process every file in the caller's je_in/ with the selected pipeline.

        Zero-persistence (ADR-073): scans the caller's own je_in/ folder, writes
        outputs to their je_out/ via the shared batch engine, and touches Neo4j
        zero times — the same file-based cycle as multi-file upload. Refused for
        an account without journal folders.
        """
        try:
            user_uid = require_authenticated_user(request)

            # Same cost surface as /journals/upload (Deepgram and/or LLM per file).
            gated_user = await _load_ai_gated_user(user_uid)
            if gated_user is None:
                return render_journal_upload_status("error", AI_SUBSCRIPTION_MESSAGE, is_error=True)

            folders = journal_batch.folders_for(user_uid)
            if folders is None:
                return render_journal_upload_status(
                    "error", NO_JOURNAL_FOLDERS_MESSAGE, is_error=True
                )

            form = await request.form()
            # Same fail-closed parse as /journals/upload — one rejection shape
            # across both doors.
            raw_mode = str(form.get("processing_mode", "")).strip()
            parsed_mode = ProcessingMode.from_string(raw_mode)
            if parsed_mode is None:
                return render_journal_upload_status(
                    "error", unknown_mode_message(raw_mode), is_error=True
                )
            processing_mode = parsed_mode
            instruction_filename = str(form.get("instruction_filename", "")).strip()
            instruction_content = str(form.get("instruction_content", "")).strip()
            instructions = journal_batch.resolve_instructions(
                instruction_content=instruction_content,
                instruction_filename=instruction_filename,
                processing_mode=processing_mode,
            )

            # Held from the link check to the last write: the run reads and
            # writes only the folders checked here.
            with journal_batch.hold(folders) as held:
                refusal = held.refusal_before_a_run()
                if refusal is not None:
                    return render_journal_upload_status("error", refusal, is_error=True)

                # Daily LLM quota — right before the paid batch run (one unit per
                # batch, not per file: a coarse cost ceiling).
                if not llm_quota_allowed(user_uid):
                    return render_journal_upload_status("error", LLM_QUOTA_MESSAGE, is_error=True)

                report = await journal_batch.run_batch(held, processing_mode, instructions)
            return _render_batch_report(report, "upload-status")

        except Exception as e:  # safety-net: HTMX fragment error boundary
            logger.error(f"Error in folder-process: {e}", exc_info=True)
            # The exception's text can name server paths: the log keeps it.
            return render_journal_upload_status("error", _FAILED_ON_THE_SERVER, is_error=True)

    # ------------------------------------------------------------------
    # GET /journals/je-out/{filename} — download one of the caller's own outputs
    # ------------------------------------------------------------------

    @rt("/journals/je-out/{filename}", methods=["GET"])
    def journals_download_output(request: Request, filename: str) -> Response:
        """Serve one of the caller's own journal outputs as a file download.

        Outputs live in the caller's own ``je_out/`` (ADR-073; read by
        ``JournalBatchService.open_output`` through the folder it checked, and streamed from the file it opened) under the rename formula (``.txt``
        transcripts, ``_out.md`` compiled) and open in Obsidian directly — the
        download link is a convenience. Another account's file, a file that does
        not exist, a malformed name and an account with no journal folders all
        answer the same 404, so the door cannot be used to learn what another
        account has written. The same URL names a different file for each
        account, so the answer is ``private, no-store``: no shared cache, the
        service worker's included, may keep it.
        """
        user_uid = require_authenticated_user(request)

        opened = journal_batch.open_output(user_uid, filename)
        if opened is None:
            return Response("Not found", status_code=404, headers=_NO_STORE)

        media_type = (
            "text/markdown; charset=utf-8"
            if filename.endswith(".md")
            else "text/plain; charset=utf-8"
        )
        headers = {
            "Content-Disposition": _attachment(filename),
            # The size of the file opened, never of whatever is at its name now.
            "Content-Length": str(os.fstat(opened.fileno()).st_size),
            **_NO_STORE,
        }
        if request.method == "HEAD":
            opened.close()
            return Response(media_type=media_type, headers=headers)
        return _OpenedFileResponse(opened, media_type=media_type, headers=headers)

    # ------------------------------------------------------------------
    # GET /journals/daily/{date_str}  — find-or-create daily note
    # GET /journals/weekly/{year}/{week} — find-or-create weekly note
    # GET /journals/monthly/{year}/{month} — find-or-create monthly note
    # GET /journals/quarterly/{year}/{quarter} — find-or-create quarterly note
    # GET /journals/yearly/{year} — find-or-create yearly note
    #
    # These must be declared before the {entry_uid} catch-all below.
    # FastHTML resolves routes in declaration order.
    # ------------------------------------------------------------------

    # The UID-minting scheme + find-or-create live in
    # ``UserEntryService.ensure_periodic_note`` (the persistence contract);
    # routes only compute the period key + display title and redirect.

    async def _open_daily_note(request: Request, target_date: date) -> Response:
        """Find-or-create the daily note for ``target_date`` and redirect to it.

        Every outcome is a ``Response`` — the 302 to the note, or a 503/500."""
        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)
        ensured = await user_entry_service.ensure_periodic_note(
            user_uid,
            "daily",
            target_date.isoformat(),
            f"Daily Note: {target_date.strftime('%A, %B %d, %Y')}",
        )
        if ensured.is_error:
            return Response("Error loading note", status_code=500)
        return RedirectResponse(f"/journals/{ensured.value}", status_code=302)

    @rt("/journals/daily", methods=["GET"])
    async def journal_daily_note_today(request: Request) -> Response:
        """Today's daily note — the dateless door the Tasks+ sidebar's Journal
        item opens, resolved at click time (``/today`` ↔ ``/today/{date}``)."""
        return await _open_daily_note(request, today_in(current_zone()))

    @rt("/journals/daily/{date_str}", methods=["GET"])
    async def journal_daily_note(request: Request, date_str: str) -> Response:
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            target_date = today_in(current_zone())
        return await _open_daily_note(request, target_date)

    @rt("/journals/weekly/{year}/{week}", methods=["GET"])
    async def journal_weekly_note(request: Request, year: int, week: int) -> Response:
        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)
        ensured = await user_entry_service.ensure_periodic_note(
            user_uid, "weekly", f"{year:04d}-W{week:02d}", f"Weekly Note: W{week}, {year}"
        )
        if ensured.is_error:
            return Response("Error loading note", status_code=500)
        return RedirectResponse(f"/journals/{ensured.value}", status_code=302)

    @rt("/journals/monthly/{year}/{month}", methods=["GET"])
    async def journal_monthly_note(request: Request, year: int, month: int) -> Response:
        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)
        month_name = date(year, month, 1).strftime("%B")
        ensured = await user_entry_service.ensure_periodic_note(
            user_uid, "monthly", f"{year:04d}-{month:02d}", f"Monthly Note: {month_name} {year}"
        )
        if ensured.is_error:
            return Response("Error loading note", status_code=500)
        return RedirectResponse(f"/journals/{ensured.value}", status_code=302)

    @rt("/journals/quarterly/{year}/{quarter}", methods=["GET"])
    async def journal_quarterly_note(request: Request, year: int, quarter: int) -> Response:
        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)
        # An out-of-range quarter degrades to the current one rather than
        # minting a note under a key no parser accepts (the daily route's
        # bad-date precedent).
        if not 1 <= quarter <= 4:
            quarter = (today_in(current_zone()).month - 1) // 3 + 1
        ensured = await user_entry_service.ensure_periodic_note(
            user_uid, "quarterly", f"{year:04d}-Q{quarter}", f"Quarterly Note: Q{quarter} {year}"
        )
        if ensured.is_error:
            return Response("Error loading note", status_code=500)
        return RedirectResponse(f"/journals/{ensured.value}", status_code=302)

    @rt("/journals/yearly/{year}", methods=["GET"])
    async def journal_yearly_note(request: Request, year: int) -> Response:
        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)
        # The yearly period key is exactly four digits (``yearly_period_start``
        # rejects anything else), so a year outside that width degrades to this
        # one rather than producing a panel-less note.
        if not 1000 <= year <= 9999:
            year = today_in(current_zone()).year
        ensured = await user_entry_service.ensure_periodic_note(
            user_uid, "yearly", f"{year}", f"Yearly Note: {year}"
        )
        if ensured.is_error:
            return Response("Error loading note", status_code=500)
        return RedirectResponse(f"/journals/{ensured.value}", status_code=302)

    @rt("/journals/{entry_uid}/note", methods=["POST"])
    @csrf_protected
    async def journal_save_note(request: Request, entry_uid: str) -> FT:
        """Save edited periodic-note content. Returns the #note-save-status fragment."""
        from fasthtml.common import P as _P

        from core.models.user_entry.user_entry_request import UserEntryUpdateRequest

        user_uid = require_authenticated_user(request)
        if user_entry_service is None:
            return _P(
                "Service unavailable",
                id="note-save-status",
                cls="text-13 text-error",
                role="alert",
            )
        # Guard: only allow saves on owned periodic notes (PERIODIC_NOTE_KINDS).
        # Prevents mutation of unrelated entries (e.g. TEACHER_REVIEW submissions)
        # via this route.
        entry_result = await user_entry_service.get_entry(entry_uid, user_uid)
        if entry_result.is_error or entry_result.value is None:
            return _P(
                "Note not found",
                id="note-save-status",
                cls="text-13 text-error",
                role="alert",
            )
        if not entry_result.value.is_periodic_note():
            return _P(
                "Not a periodic note",
                id="note-save-status",
                cls="text-13 text-error",
                role="alert",
            )
        form = await request.form()
        content = str(form.get("content", ""))
        result = await user_entry_service.update_entry(
            uid=entry_uid,
            user_uid=user_uid,
            request=UserEntryUpdateRequest(content=content),
        )
        if result.is_error:
            logger.error("Periodic note save failed for %s: %s", entry_uid, result.expect_error())
            return _P(
                "Could not save",
                id="note-save-status",
                cls="text-13 text-error",
                role="alert",
            )
        return _P("Saved ✓", id="note-save-status", cls="text-13 text-success", role="status")

    # ------------------------------------------------------------------
    # POST /journals/suggest-activities — lazy-loaded "Suggested activities" panel
    #
    # Declared before the {entry_uid} catch-all (FastHTML resolves in order).
    # Takes the reflection *content* in the POST body (zero-persistence, ADR-073),
    # runs the bridge, and returns inert copyable DSL lines. There is no stored
    # entry to read, own, or cache into — nothing is created or persisted (the
    # prose + suggestions boundary).
    # ------------------------------------------------------------------

    @rt("/journals/suggest-activities", methods=["POST"])
    @csrf_protected
    @rate_limited(per_user=20, window_s=60)
    async def journals_suggest_activities(request: Request) -> FT:
        from ui.journals import SuggestedActivitiesPanel

        user_uid = require_authenticated_user(request)

        # CORE tier (no journal_service), FULL-tier-without-OpenAI-key, or an
        # effective-CORE user (per-user AI gate — the bridge is an LLM call) →
        # inert cheat-sheet pointer. No stored entry exists, so there is no
        # ownership / allowlist invariant to protect: the content is supplied by
        # the caller.
        if journal_service is None or not journal_service.suggestions_available:
            return SuggestedActivitiesPanel(unavailable=True)
        if await _load_ai_gated_user(user_uid) is None:
            return SuggestedActivitiesPanel(unavailable=True)

        form = await request.form()
        content = str(form.get("content", "")).strip()
        if not content:
            return SuggestedActivitiesPanel(items=[])

        # Daily LLM quota — the bridge is an LLM call. Checked after the
        # content validation so an empty reflection never burns a unit; the
        # panel is inert, so denial renders the same unavailable state.
        if not llm_quota_allowed(user_uid):
            return SuggestedActivitiesPanel(unavailable=True)

        # Ground the bridge in the user's active goals (soft — a goals-query
        # failure degrades to ungrounded). Recomputed per request; the reflection
        # is inert and short-lived, so there is nothing to memoise.
        titles_result = await journal_service.active_goal_titles(user_uid)
        titles = titles_result.value if titles_result.is_ok else []

        result = await journal_service.suggest_activities(content, user_uid, titles)
        if result.is_error:
            logger.warning("suggest_activities failed for %s: %s", user_uid, result.expect_error())
            return SuggestedActivitiesPanel(error=True)

        return SuggestedActivitiesPanel(items=result.value)

    # ------------------------------------------------------------------
    # Discussion revisit / continue / delete / export / rename (ADR-078)
    #
    # Declared before the {entry_uid} catch-all. These carry ≥2 path segments,
    # so they never collide with the 1-segment periodic-note route; every op is
    # owner-scoped (a non-owner / missing session is 404, not 403).
    # ------------------------------------------------------------------

    @rt("/journals/discussion/{session_id}", methods=["GET"])
    async def journal_continue(request: Request, session_id: str) -> FT | HtmlDocument | Response:
        """Continue an owned discussion — rehydrate the workspace from stored turns."""
        from ui.journals import DiscussionThreadFragment
        from ui.journals.chat_page import JournalsLandingPage

        user_uid = require_authenticated_user(request)
        user_result = await user_service.get_user(user_uid)
        if user_result.is_error or user_result.value is None:
            return Response("Could not load user", status_code=500)
        user = user_result.value
        is_founder = user.journal_tier.is_founder()

        session_result = await conversation_service.get_session(session_id, user_uid)
        if session_result.is_error:
            return Response("Service error", status_code=500)
        if session_result.value is None:
            return Response("Not found", status_code=404)  # 404-not-403
        session = session_result.value

        turns_result = await conversation_service.get_turns(session_id, user_uid)
        if turns_result.is_error:
            return Response("Not found", status_code=404)

        # Restore the session's last source selection (C3) — FOUNDER-gated, since
        # the composer dials are a FOUNDER entitlement.
        canon_books, canon_on, vault_on = parse_source_selection(session.source_selection)
        # LLM-switcher options + the session's restored model, so a continued
        # discussion resumes on the model it was last using (ADR-078 + switcher).
        model_options = journal_service.available_chat_models() if journal_service else []
        workspace = DiscussionThreadFragment(
            session_id=session_id,
            title=session.title,
            turns=turns_result.value,
            is_founder=is_founder,
            # Book scope is preserved even when the dial was last off, so
            # re-enabling canon restores the original books (not the whole shelf).
            canon_book_uids=tuple(canon_books),
            summon_canon=canon_on and is_founder,
            summon_vault=vault_on and is_founder,
            model=session.model,
            model_options=model_options,
        )

        sessions_result = await conversation_service.list_sessions(user_uid)
        sessions = sessions_result.value if sessions_result.is_ok else []

        # The per-book source PICKER lives on the fresh-entry form only; a
        # continued session reuses its stored book scope via the composer dials.
        page_content = JournalsLandingPage(
            user=user,
            shelf_books=[],
            sessions=sessions,
            workspace=workspace,
            has_journal_folders=journal_batch.folders_for(user_uid) is not None,
        )

        if request.headers.get("HX-Request"):
            return page_content

        from ui.layouts.base_page import BasePage
        from ui.layouts.page_types import PageType

        return BasePage(
            content=page_content,
            title=session.title or "Discussion",
            page_type=PageType.CUSTOM,
            request=request,
            active_page="journals",
        )

    @rt("/journals/discussion/{session_id}/delete", methods=["POST"])
    @csrf_protected
    async def journal_discussion_delete(request: Request, session_id: str) -> Response:
        """Delete an owned discussion (session + all turns). Removes the row."""
        user_uid = require_authenticated_user(request)
        result = await conversation_service.delete_session(session_id, user_uid)
        if result.is_error:
            logger.error("Discussion delete failed for %s: %s", session_id, result.expect_error())
            return Response("Could not delete", status_code=500)
        # Empty body + hx-swap="outerHTML" removes the row. A non-owned/missing
        # session returns False (nothing deleted) — the row still vanishes for
        # this user, which is harmless since it was never theirs.
        return HTMLResponse("")

    @rt("/journals/discussion/{session_id}/export", methods=["GET"])
    async def journal_discussion_export(request: Request, session_id: str) -> Response:
        """Export an owned discussion as a markdown transcript download (ADR-078 §8)."""
        user_uid = require_authenticated_user(request)
        session_result = await conversation_service.get_session(session_id, user_uid)
        if session_result.is_error or session_result.value is None:
            return Response("Not found", status_code=404)
        session = session_result.value
        turns_result = await conversation_service.get_turns(session_id, user_uid)
        if turns_result.is_error:
            return Response("Not found", status_code=404)

        markdown = render_discussion_markdown(session.title, turns_result.value)
        filename = safe_export_filename(session.title)
        return Response(
            markdown,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @rt("/journals/discussion/{session_id}/rename", methods=["POST"])
    @csrf_protected
    async def journal_discussion_rename(
        request: Request, session_id: str, title: str = ""
    ) -> FT | Response:
        """Rename an owned discussion; re-render the revisit-list row."""
        from ui.journals.chat_page import DiscussionRow

        user_uid = require_authenticated_user(request)
        new_title = title.strip()[:120] or "Untitled discussion"
        renamed = await conversation_service.rename_session(session_id, user_uid, new_title)
        if renamed.is_error or not renamed.value:
            return Response("Not found", status_code=404)  # not owned / missing
        session_result = await conversation_service.get_session(session_id, user_uid)
        if session_result.is_error or session_result.value is None:
            return Response("Not found", status_code=404)
        return DiscussionRow(session_result.value)

    # ------------------------------------------------------------------
    # GET /journals/{entry_uid} — dedicated journal session page
    # ------------------------------------------------------------------

    @rt("/journals/{entry_uid}", methods=["GET"])
    async def journal_chat(request: Request, entry_uid: str) -> HtmlDocument | Response:
        """Periodic-note page (daily / weekly / monthly / quarterly / yearly).

        Journal *sessions* are zero-persistence (ADR-073) — they render inline on
        ``/journals`` and are never stored, so there is nothing to reopen here.
        This route serves only the deliberate stored feature: periodic notes.
        Any non-periodic entry_uid → 404.

        The page is the note's editor with its period navigator (mini month +
        period rail) beside it, wrapped in the Tasks+ sidebar page like the
        activity domains, the calendar views and Today — the sidebar's Journal
        row is lit. A note on a grounded pipeline (``Pipeline.grounds_knowledge``)
        shows its knowledge links as chips under the editor
        (``EntryKnowledgeChips``) — a graph read, in both tiers.
        """
        from adapters.inbound.result_helpers import require_found
        from core.utils.result_simplified import ErrorCategory

        user_uid = require_authenticated_user(request)

        if user_entry_service is None:
            return Response("Service unavailable", status_code=503)

        entry_result = await user_entry_service.get_entry(entry_uid, user_uid)
        found = require_found(entry_result, "Journal entry", entry_uid)
        if found.is_error:
            err = found.expect_error()
            status = 404 if err.category == ErrorCategory.NOT_FOUND else 500
            return Response("Not found" if status == 404 else "Service error", status_code=status)
        entry = found.value

        # Only periodic notes have a stored page. Sessions (never stored) and any
        # other entry kind → 404.
        if not entry.is_periodic_note():
            return Response("Not found", status_code=404)

        from ui.activities.nav import render_activity_sidebar_page
        from ui.journals import PeriodicNoteFragment
        from ui.journals.chat_page import PeriodicNotePage
        from ui.user_entry.knowledge_notes import EntryKnowledgeChips

        initial_workspace = PeriodicNoteFragment(
            entry_uid=entry.uid,
            title=entry.title or "",
            content=entry.content or "",
        )
        knowledge_chips: Any = None  # boundary: fasthtml-elements
        if entry.pipeline.grounds_knowledge():
            chips_result = await user_entry_service.list_entry_knowledge_chips(entry.uid, user_uid)
            if chips_result.is_error:
                logger.error(
                    "Knowledge chips failed for %s: %s", entry.uid, chips_result.expect_error()
                )
            knowledge_chips = EntryKnowledgeChips(
                entry.uid, None if chips_result.is_error else chips_result.value
            )
        return render_activity_sidebar_page(
            content=PeriodicNotePage(
                entry=entry,
                initial_workspace=initial_workspace,
                knowledge_chips=knowledge_chips,
            ),
            active="journals",
            request=request,
            title=entry.title or "Periodic Note",
            # The editor centres itself; the navigator needs the width a
            # collapsed sidebar frees.
            content_max_width="max-w-none",
        )

    # ------------------------------------------------------------------
    # POST /journals/follow-up — conversation continuation
    # ------------------------------------------------------------------

    @rt("/journals/follow-up", methods=["POST"])
    @csrf_protected
    async def journals_follow_up(
        request: Request,
        user_reply: str,
        session_id: str = "",
        transcript_json: str = "",
        title: str = "",
        journal_mode: str = "",
        summon_canon: str = "",
        summon_vault: str = "",
        canon_book_uids: str = "",
        model: str = "",
    ) -> FT | tuple[FT, ...] | Response:
        """Continue a journal conversation.

        Two memory models, selected by ``session_id`` (ADR-078 §5):

        - **Session-backed** (``session_id`` set — a *saved* discussion): prior
          turns are read from Neo4j (owner-checked — a non-owner session is
          404-not-403), context is rebuilt from them, and the new user/assistant
          pair is appended to the store.
        - **Ephemeral structured** (no ``session_id`` — every unsaved discussion,
          both doors): context is rebuilt from the client-side ``transcript_json``
          accumulator (ordered ``{role, content}`` pairs) and the new pair is
          appended to it via an OOB swap. Nothing is persisted — this dies on
          reload until the user presses *Save this chat*.

        Returns FollowUpFragment: chat bubbles appended to #journal-thread (plus
        the OOB accumulator input on the two ephemeral paths).

        ``canon_book_uids`` is a CSV of the shelf books the discussion opened on
        (the composer carries it as a hidden field) — it keeps follow-ups scoped
        to the same books the session chose (C3).
        """
        from core.models.enums.user_enums import JournalMode
        from ui.journals import FollowUpErrorFragment, FollowUpFragment

        user_uid = require_authenticated_user(request)
        dials = _grounding_dials(summon_canon, summon_vault)
        if dials.is_error:
            return refuse_malformed(dials.expect_error())
        canon_on, vault_on = dials.value

        gated_user = await _load_ai_gated_user(user_uid)
        if gated_user is None:
            return FollowUpErrorFragment(AI_SUBSCRIPTION_MESSAGE)

        if not user_reply or not user_reply.strip():
            return FollowUpErrorFragment("Please write something before sending.")

        if journal_service is None:
            return FollowUpErrorFragment("Journal AI features are not available (CORE tier).")

        # Both dials are FOUNDER entitlements — the composer dials are hidden
        # for other tiers, but a POST flag is forgeable, so gate them
        # server-side (Codex #572 P1). The AI gate above already loaded the
        # user, so the dials resolve off that object — still ONE lookup per
        # follow-up (pinned by test_journals_follow_up_gate.py).
        if canon_on or vault_on:
            is_founder = gated_user.journal_tier.is_founder()
            canon_on = canon_on and is_founder
            vault_on = vault_on and is_founder

        # Empty scope must mean "whole shelf" (None), never [] — an empty
        # resource_uids list is a guaranteed miss in retrieve(). The DNWF
        # file/audio composer carries no book scope, so its canon dial draws the
        # whole shelf; a typed discussion carries the books it opened on.
        book_uids = (
            ([u for u in canon_book_uids.split(",") if u.strip()] or None) if canon_on else None
        )

        mode = JournalMode.from_string(journal_mode)
        reply = user_reply.strip()

        # Session-backed path: rebuild context from stored turns (owner-checked).
        if session_id:
            turns_result = await conversation_service.get_turns(session_id, user_uid)
            if turns_result.is_error:
                # 404-not-403: a missing OR not-owned session is indistinguishable.
                logger.warning(
                    "Follow-up on inaccessible session %s for %s: %s",
                    session_id,
                    user_uid,
                    turns_result.expect_error(),
                )
                return FollowUpErrorFragment("This discussion could not be found.")
            prior_entry, prior_ai = history_to_follow_up_context(turns_result.value)
            # Daily LLM quota — after the session ownership check, right
            # before the paid call, so an inaccessible session burns nothing.
            if not llm_quota_allowed(user_uid):
                return FollowUpErrorFragment(LLM_QUOTA_MESSAGE)
            result = await journal_service.run_follow_up(
                original_entry=prior_entry,
                ai_response=prior_ai,
                user_reply=reply,
                user_uid=user_uid,
                mode=mode,
                summon_canon=canon_on,
                summon_vault=vault_on,
                canon_book_uids=book_uids,
                model=model or None,
            )
            if result.is_error:
                logger.error("Journal follow-up failed for %s: %s", user_uid, result.expect_error())
                return FollowUpErrorFragment("Could not generate a response. Please try again.")
            ai_text = result.value.text
            appended = await conversation_service.append_exchange(
                session_id, user_uid, reply, ai_text
            )
            if appended.is_error:
                logger.error(
                    "Could not persist follow-up turns for session %s: %s",
                    session_id,
                    appended.expect_error(),
                )
                return FollowUpErrorFragment("Could not save your message. Please try again.")
            # Persist this follow-up's source selection so a continued session
            # restores its LAST selection (C3, last-write-wins). The book *scope*
            # comes from the composer's hidden field (preserved across turns),
            # NOT the summon-gated book_uids — so an ungrounded follow-up records
            # canon_on=false WITHOUT erasing the session's books (Codex #635 P2).
            # Best-effort: a write miss must not fail the reply already shown.
            scope_books = [book for book in canon_book_uids.split(",") if book.strip()]
            selection = build_source_selection(scope_books, canon_on, vault_on)
            # Co-persist the per-conversation model (last-write-wins) so a mid-thread
            # switch on a saved discussion survives a later *continue* — model=None
            # (no picker sent) leaves the stored model unchanged.
            await conversation_service.update_source_selection(
                session_id, user_uid, selection, model=model or None
            )
            # transcript_json omitted → session-backed fragment (no OOB accumulator).
            return FollowUpFragment(
                user_reply=reply,
                ai_text=ai_text,
                title=title.strip(),
                mode=mode,
                sources=result.value.sources,
            )

        # Ephemeral structured path (every unsaved discussion, both doors): context
        # + memory live in the client-side transcript_json accumulator. Nothing is
        # persisted (ADR-078 §5) — the appended pair rides an OOB swap, gone on
        # reload until the user presses *Save this chat*.
        from core.models.conversation import ROLE_ASSISTANT, ROLE_USER

        items = parse_transcript(transcript_json)
        prior_entry, prior_ai = render_follow_up_context(items)
        # Daily LLM quota — right before the paid call (mirrors the
        # session-backed branch above).
        if not llm_quota_allowed(user_uid):
            return FollowUpErrorFragment(LLM_QUOTA_MESSAGE)
        result = await journal_service.run_follow_up(
            original_entry=prior_entry,
            ai_response=prior_ai,
            user_reply=reply,
            user_uid=user_uid,
            mode=mode,
            summon_canon=canon_on,
            summon_vault=vault_on,
            canon_book_uids=book_uids,
            model=model or None,
        )
        if result.is_error:
            logger.error("Journal follow-up failed for %s: %s", user_uid, result.expect_error())
            return FollowUpErrorFragment("Could not generate a response. Please try again.")
        ai_text = result.value.text
        updated = serialize_transcript([*items, (ROLE_USER, reply), (ROLE_ASSISTANT, ai_text)])
        return FollowUpFragment(
            user_reply=reply,
            ai_text=ai_text,
            title=title.strip(),
            mode=mode,
            sources=result.value.sources,
            transcript_json=updated,
        )

    # ------------------------------------------------------------------
    # POST /journals/save — persist an ephemeral discussion (ADR-078 §5 opt-in)
    # ------------------------------------------------------------------

    @rt("/journals/save", methods=["POST"])
    @csrf_protected
    @rate_limited(per_user=20, window_s=60)
    async def journals_save(
        request: Request,
        transcript_json: str = "",
        title: str = "",
        summon_canon: str = "",
        summon_vault: str = "",
        canon_book_uids: str = "",
        model: str = "",
    ) -> tuple[FT, FT] | Response:
        """Save this chat — the single explicit persistence gesture (ADR-078 §5).

        Promotes the current ephemeral ``transcript_json`` accumulator into an
        owner-private :ConversationSession + its turn pairs. There is no LLM call
        and no auto-save anywhere: a discussion reaches the store ONLY through
        this route (guard 7). On success the composer is swapped for its
        session-backed shape (further turns append to the saved session) and the
        newly saved discussion is prepended to the revisit list via an OOB swap.
        Un-saving is the existing per-session delete on that list.
        """
        from fasthtml.common import to_xml

        from core.models.conversation import CONVERSATION_KIND_DISCUSSION
        from core.models.enums.user_enums import JournalMode
        from ui.journals import FollowUpErrorFragment, SessionBackedComposer
        from ui.journals.chat_page import discussions_revisit_panel

        def _save_error(msg: str) -> HTMLResponse:
            # Retarget the error to the thread (append) rather than let the Save
            # button's #journal-composer/outerHTML swap replace the composer — a
            # failed save must leave the textarea + transcript_json intact so the
            # user can retry or keep talking (Codex #638 P2).
            return HTMLResponse(
                to_xml(FollowUpErrorFragment(msg)),
                headers={"HX-Retarget": "#journal-thread", "HX-Reswap": "beforeend"},
            )

        user_uid = require_authenticated_user(request)
        dials = _grounding_dials(summon_canon, summon_vault)
        if dials.is_error:
            return refuse_malformed(dials.expect_error())
        canon_on, vault_on = dials.value

        pairs = transcript_to_pairs(parse_transcript(transcript_json))
        if not pairs:
            return _save_error("There's nothing to save yet.")

        # The composer dials are a FOUNDER entitlement; resolve the tier once (a
        # POST flag is forgeable, so gate server-side) — also used to render the
        # session-backed composer's dials.
        is_founder = await _resolve_founder(user_uid)
        canon_on = canon_on and is_founder
        vault_on = vault_on and is_founder
        # Book scope is stored independent of the dial (an ungrounded save keeps
        # the session's books), mirroring the follow-up write (#635 P2).
        scope_books = [b for b in canon_book_uids.split(",") if b.strip()]
        source_selection = build_source_selection(scope_books, canon_on, vault_on)

        clean_title = (
            title.strip()[:120] or pairs[0][0].split("\n")[0].strip()[:60] or "Journal Entry"
        )
        # The per-conversation model chosen for this discussion (the picker only
        # offers serveable models; empty → the app-safe default).
        chosen_model = model.strip() or LLMDefaults.CHAT_MODEL

        saved = await conversation_service.save_transcript(
            user_uid,
            CONVERSATION_KIND_DISCUSSION,
            clean_title,
            source_selection,
            chosen_model,
            pairs,
        )
        if saved.is_error:
            logger.error("Could not save discussion for %s: %s", user_uid, saved.expect_error())
            return _save_error("Could not save your discussion. Please try again.")
        session = saved.value

        # Refresh the revisit list so the saved chat appears immediately (its row's
        # delete IS the un-save). Fail-soft to just the new session on a read miss.
        sessions_result = await conversation_service.list_sessions(user_uid)
        sessions = sessions_result.value if sessions_result.is_ok else [session]

        return (
            SessionBackedComposer(
                clean_title,
                JournalMode.default().value,
                session_id=session.session_id,
                is_founder=is_founder,
                canon_book_uids=tuple(scope_books),
                summon_canon=canon_on,
                summon_vault=vault_on,
                model=chosen_model,
                model_options=journal_service.available_chat_models() if journal_service else [],
            ),
            discussions_revisit_panel(sessions, oob=True),
        )

    # ------------------------------------------------------------------
    # POST /journals/stage1 — Scribe
    # ------------------------------------------------------------------

    @rt("/journals/stage1", methods=["POST"])
    @csrf_protected
    async def journals_stage1(
        request: Request,
        raw_entry: str,
        title: str = "",
    ) -> FT:
        from ui.journals import ErrorFragment, Stage1Fragment

        user_uid = require_authenticated_user(request)

        if journal_service is None:
            return ErrorFragment("Journal AI features are not available (CORE tier).")

        denial = await _require_ai_founder(user_uid)
        if denial is not None:
            return denial

        if not raw_entry or not raw_entry.strip():
            return ErrorFragment("Please write something before proceeding.")

        # Daily LLM quota — after validation + AI/founder gate, immediately
        # before the paid stage call.
        if not llm_quota_allowed(user_uid):
            return ErrorFragment(LLM_QUOTA_MESSAGE)

        result = await journal_service.run_stage1(raw_entry.strip(), user_uid)
        if result.is_error:
            logger.error("Stage 1 failed for %s: %s", user_uid, result.expect_error())
            return ErrorFragment("Stage 1 failed. Please try again.")

        return Stage1Fragment(
            raw_entry=raw_entry.strip(),
            title=title.strip(),
            scribe_output=result.value,
        )

    # ------------------------------------------------------------------
    # POST /journals/stage2 — Thought Partner
    # ------------------------------------------------------------------

    @rt("/journals/stage2", methods=["POST"])
    @csrf_protected
    async def journals_stage2(
        request: Request,
        raw_entry: str,
        title: str = "",
        scribe_output: str = "",
        review_notes: str = "",
        summon_canon: str = "",
        summon_vault: str = "",
    ) -> FT | Response:
        from ui.journals import ErrorFragment, Stage2Fragment

        user_uid = require_authenticated_user(request)
        dials = _grounding_dials(summon_canon, summon_vault)
        if dials.is_error:
            return refuse_malformed(dials.expect_error())
        canon_on, vault_on = dials.value

        if journal_service is None:
            return ErrorFragment("Journal AI features are not available (CORE tier).")

        denial = await _require_ai_founder(user_uid)
        if denial is not None:
            return denial

        # Daily LLM quota — after the AI/founder gate, immediately before the
        # paid stage call.
        if not llm_quota_allowed(user_uid):
            return ErrorFragment(LLM_QUOTA_MESSAGE)

        result = await journal_service.run_stage2(
            raw_entry=raw_entry,
            scribe_output=scribe_output,
            review_notes=review_notes,
            user_uid=user_uid,
            summon_canon=canon_on,
            summon_vault=vault_on,
        )
        if result.is_error:
            logger.error("Stage 2 failed for %s: %s", user_uid, result.expect_error())
            return ErrorFragment("Stage 2 failed. Please try again.")

        return Stage2Fragment(
            raw_entry=raw_entry,
            title=title,
            scribe_output=scribe_output,
            thought_partner_output=result.value,
        )

    # ------------------------------------------------------------------
    # POST /journals/stage3 — What Is Related
    # ------------------------------------------------------------------

    @rt("/journals/stage3", methods=["POST"])
    @csrf_protected
    async def journals_stage3(
        request: Request,
        raw_entry: str,
        title: str = "",
        scribe_output: str = "",
        thought_partner_output: str = "",
        review_notes: str = "",
        summon_canon: str = "",
        summon_vault: str = "",
    ) -> FT | Response:
        from ui.journals import ErrorFragment, Stage3Fragment

        user_uid = require_authenticated_user(request)
        dials = _grounding_dials(summon_canon, summon_vault)
        if dials.is_error:
            return refuse_malformed(dials.expect_error())
        canon_on, vault_on = dials.value

        if journal_service is None:
            return ErrorFragment("Journal AI features are not available (CORE tier).")

        denial = await _require_ai_founder(user_uid)
        if denial is not None:
            return denial

        # Daily LLM quota — after the AI/founder gate, immediately before the
        # paid stage call.
        if not llm_quota_allowed(user_uid):
            return ErrorFragment(LLM_QUOTA_MESSAGE)

        result = await journal_service.run_stage3(
            raw_entry=raw_entry,
            thought_partner_output=thought_partner_output,
            review_notes=review_notes,
            user_uid=user_uid,
            summon_canon=canon_on,
            summon_vault=vault_on,
        )
        if result.is_error:
            logger.error("Stage 3 failed for %s: %s", user_uid, result.expect_error())
            return ErrorFragment("Stage 3 failed. Please try again.")

        # Ephemeral composer opens on the source→output pair (the original entry
        # as the user turn, the Stage 3 output as the assistant turn) + Save; the
        # run's grounding rides the dials so a Save records it (ADR-078 P3).
        from core.models.conversation import ROLE_ASSISTANT, ROLE_USER

        transcript_json = serialize_transcript(
            [(ROLE_USER, raw_entry), (ROLE_ASSISTANT, result.value)]
        )
        return Stage3Fragment(
            raw_entry=raw_entry,
            title=title,
            related_output=result.value,
            is_founder=True,  # route is FOUNDER-gated above
            transcript_json=transcript_json,
            summon_canon=canon_on,
            summon_vault=vault_on,
        )
