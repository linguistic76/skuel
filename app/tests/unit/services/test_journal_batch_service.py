"""Tests for JournalBatchService — the zero-persistence je_in/upload → je_out engine.

Covers the three processing modes (instructions_only / transcribe_only /
transcribe_and_instructions): mode dispatch, per-phase degradation
(transcription failure vs LLM failure), tier guards, and the doorway output
naming formula (``{stem}.txt`` transcripts, ``{stem}_out.md`` compiled).
Driven with mocked transcription + LLM ports and ``tmp_path`` je_* folders —
mirrors the harness style of ``test_user_entry_pipeline_wiring.py``.

Zero-persistence (ADR-073) is structural here: the service takes no
graph-backed dependency at all, so there is nothing it *could* persist.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.enums.pipeline import ProcessingMode
from core.models.type_hints import UserUID
from core.services.journal.journal_batch_service import (
    LLM_UNAVAILABLE_MESSAGE,
    TEXT_EXTENSIONS,
    TRANSCRIPTION_UNAVAILABLE_MESSAGE,
    BatchRunReport,
    JournalBatchService,
    JournalFolders,
    _build_exemplar_preamble,
    output_extensions_for,
)
from core.utils.result_simplified import Errors, Result
from tests.helpers.journal_folders import JOURNAL_OWNER, journal_batch_over
from tests.helpers.log_capture import capture_with_call_sites, lines_from

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _llm(response: str = "COMPILED", *, claude_supported: bool = True) -> MagicMock:
    llm = MagicMock()
    llm.is_model_supported = MagicMock(return_value=claude_supported)
    # The shared switcher seam gates against the concrete supported-model lists.
    models = {"openai": ["gpt-4o", "gpt-4o-mini"]}
    if claude_supported:
        models["anthropic"] = ["claude-sonnet-4-6"]
    llm.get_supported_models = MagicMock(return_value=models)
    llm.generate = AsyncMock(return_value=Result.ok(response))
    return llm


def _batch_result(
    *,
    total_files: int = 1,
    succeeded: int = 1,
    failed: int = 0,
    skipped: int = 0,
    results: list[dict[str, Any]] | None = None,
    errors: list[dict[str, str]] | None = None,
) -> Any:
    return SimpleNamespace(
        total_files=total_files,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        results=results if results is not None else [{"name": "memo.mp3", "status": "success"}],
        errors=errors or [],
    )


def _make_service(
    tmp_path: Path,
    *,
    batch_transcription: Any = None,
    llm_caller: Any = None,
    journal_service: Any = None,
) -> JournalBatchService:
    return journal_batch_over(
        tmp_path,
        batch_transcription_service=batch_transcription,
        llm_caller=llm_caller,
        journal_service=journal_service,
    )


def _folders(service: JournalBatchService) -> JournalFolders:
    """The owner's folders, as ``folders_for`` answers for them."""
    folders = service.folders_for(JOURNAL_OWNER)
    assert folders is not None
    return folders


async def _compile(
    service: JournalBatchService,
    tmp_path: Path,
    text: str,
    instructions: str | None,
    *,
    user_uid: str,
    is_founder: bool,
    summon_canon: bool = False,
    summon_vault: bool = False,
) -> Result[str]:
    """``compile_text`` with the owner's folders held for the call, as a request holds them."""
    with service.hold(_folders(service)) as held:
        return await service.compile_text(
            text,
            instructions,
            user_uid=UserUID(user_uid),
            is_founder=is_founder,
            folders=held,
            summon_canon=summon_canon,
            summon_vault=summon_vault,
        )


async def _run(
    service: JournalBatchService,
    tmp_path: Path,
    input_dir: Path,
    processing_mode: ProcessingMode,
    instructions: str | None,
    *,
    skip_existing: bool = True,
) -> BatchRunReport:
    """``run_batch`` over ``input_dir`` (``je_in`` itself, or a folder outside the vault)."""
    outside = None if input_dir == tmp_path / "je_in" else input_dir
    with service.hold(_folders(service), outside) as held:
        return await service.run_batch(
            held, processing_mode, instructions, skip_existing=skip_existing
        )


def _write(service: JournalBatchService, tmp_path: Path, stem: str, suffix: str, text: str) -> str:
    with service.hold(_folders(service)) as held:
        return service.write_output(held, stem, suffix, text)


# ---------------------------------------------------------------------------
# Staging folders + output naming
# ---------------------------------------------------------------------------


class TestWriteOutput:
    def test_doorway_naming_formula(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)

        assert _write(service, tmp_path, "memo", ".txt", "raw transcript") == "memo.txt"
        assert _write(service, tmp_path, "memo", "_out.md", "compiled") == "memo_out.md"
        assert (tmp_path / "je_out" / "memo.txt").read_text() == "raw transcript"
        assert (tmp_path / "je_out" / "memo_out.md").read_text() == "compiled"

    def test_untrusted_stem_path_components_are_stripped(self, tmp_path: Path) -> None:
        # Path(stem).name sanitization: an upload named "../../etc/passwd" must
        # land flat in je_out/, never traverse out of it.
        service = _make_service(tmp_path)

        filename = _write(service, tmp_path, "../../etc/passwd", "_out.md", "x")

        assert filename == "passwd_out.md"
        assert (tmp_path / "je_out" / "passwd_out.md").is_file()
        assert not (tmp_path.parent / "etc").exists()

    def test_creates_je_out_dir(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)
        assert not (tmp_path / "je_out").exists()
        _write(service, tmp_path, "a", ".txt", "t")
        assert (tmp_path / "je_out").is_dir()

    def test_the_owners_folders_sit_at_the_root_of_their_vault(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)
        folders = service.folders_for(JOURNAL_OWNER)
        assert folders is not None
        assert (folders.je_in, folders.je_out, folders.je_raw, folders.je_pro) == (
            tmp_path / "je_in",
            tmp_path / "je_out",
            tmp_path / "je_raw",
            tmp_path / "je_pro",
        )


# ---------------------------------------------------------------------------
# Instruction resolution
# ---------------------------------------------------------------------------


class TestOutputExtensions:
    """The mode → consumed-extension mapping the upload door's collision guard uses.

    The guard rejects two files that would collapse onto one ``je_out/`` output, so
    it must agree with what the batch engine actually processes: ``_run_instructions_batch``
    filters ``TEXT_EXTENSIONS``, and the transcription batch filters ``AUDIO_EXTENSIONS``.
    Pinned against the engine's own sets so the two cannot drift apart silently.
    """

    def test_instructions_only_consumes_text_files(self) -> None:
        assert output_extensions_for(ProcessingMode.INSTRUCTIONS_ONLY) == TEXT_EXTENSIONS

    @pytest.mark.parametrize(
        "mode",
        [ProcessingMode.TRANSCRIBE_ONLY, ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS],
    )
    def test_audio_modes_consume_audio_files(self, mode: ProcessingMode) -> None:
        from core.services.transcription.batch_transcription_service import AUDIO_EXTENSIONS

        assert output_extensions_for(mode) == AUDIO_EXTENSIONS

    def test_the_two_families_are_disjoint(self) -> None:
        # ``meeting.txt`` next to ``meeting.mp3`` is not a collision under either
        # mode — only one of them produces output. The guard depends on that.
        from core.services.transcription.batch_transcription_service import AUDIO_EXTENSIONS

        assert not (TEXT_EXTENSIONS & AUDIO_EXTENSIONS)


class TestResolveInstructions:
    def test_inline_content_wins_over_filename(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)
        resolved = service.resolve_instructions(
            instruction_content="inline wins",
            instruction_filename="whatever.md",
            processing_mode=ProcessingMode.INSTRUCTIONS_ONLY,
        )
        assert resolved == "inline wins"

    def test_transcribe_only_never_carries_instructions(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)
        resolved = service.resolve_instructions(
            instruction_content="",
            instruction_filename="named.md",
            processing_mode=ProcessingMode.TRANSCRIBE_ONLY,
        )
        assert resolved is None

    def test_absent_filename_resolves_none(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)
        resolved = service.resolve_instructions(
            instruction_content="",
            instruction_filename="",
            processing_mode=ProcessingMode.INSTRUCTIONS_ONLY,
        )
        assert resolved is None

    def test_named_file_loads_from_instructions_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.services.journal import instruction_loader

        monkeypatch.setattr(instruction_loader, "INSTRUCTIONS_DIR", tmp_path)
        (tmp_path / "custom.md").write_text("FROM FILE")
        service = _make_service(tmp_path)

        resolved = service.resolve_instructions(
            instruction_content="",
            instruction_filename="custom.md",
            processing_mode=ProcessingMode.INSTRUCTIONS_ONLY,
        )
        assert resolved == "FROM FILE"

    def test_path_traversal_is_blocked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.services.journal import instruction_loader

        instructions_dir = tmp_path / "instructions"
        instructions_dir.mkdir()
        monkeypatch.setattr(instruction_loader, "INSTRUCTIONS_DIR", instructions_dir)
        (tmp_path / "secret.md").write_text("OUTSIDE")
        service = _make_service(tmp_path)

        resolved = service.resolve_instructions(
            instruction_content="",
            instruction_filename="../secret.md",
            processing_mode=ProcessingMode.INSTRUCTIONS_ONLY,
        )
        assert resolved is None


# ---------------------------------------------------------------------------
# compile_text dispatch
# ---------------------------------------------------------------------------


class TestCompileText:
    @pytest.mark.asyncio
    async def test_founder_routes_to_dnwf_compile_with_dials(self, tmp_path: Path) -> None:
        journal = MagicMock()
        journal.run_compiled = AsyncMock(return_value=Result.ok("# DNWF output"))
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm, journal_service=journal)

        result = await _compile(
            service,
            tmp_path,
            "entry text",
            "instructions",
            user_uid="user_1",
            is_founder=True,
            summon_canon=True,
            summon_vault=True,
        )

        assert result.is_ok and result.value == "# DNWF output"
        journal.run_compiled.assert_awaited_once_with(
            "entry text", "user_1", summon_canon=True, summon_vault=True
        )
        llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_founder_without_journal_service_falls_back_to_llm(self, tmp_path: Path) -> None:
        llm = _llm("single pass")
        service = _make_service(tmp_path, llm_caller=llm, journal_service=None)

        result = await _compile(
            service, tmp_path, "entry text", None, user_uid="user_1", is_founder=True
        )

        assert result.is_ok and result.value == "single pass"
        llm.generate.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_standard_single_llm_pass_with_instruction_header(self, tmp_path: Path) -> None:
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm)

        result = await _compile(
            service,
            tmp_path,
            "raw body",
            "be concise",
            user_uid="user_1",
            is_founder=False,
        )

        assert result.is_ok
        prompt = llm.generate.await_args.kwargs["prompt"]
        assert prompt.startswith("be concise")
        assert "---" in prompt
        assert prompt.endswith("raw body")

    @pytest.mark.asyncio
    async def test_no_instructions_no_exemplars_passes_bare_text(self, tmp_path: Path) -> None:
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm)

        await _compile(
            service, tmp_path, "just the text", None, user_uid="user_1", is_founder=False
        )

        assert llm.generate.await_args.kwargs["prompt"] == "just the text"

    @pytest.mark.asyncio
    async def test_missing_llm_fails_tier_rule(self, tmp_path: Path) -> None:
        # The single-file door reaches the tier floor through compile_text and the
        # batch door through _run_instructions_batch; both must surface the SAME
        # sentence. compile_text used to raise its own near-identical wording, so
        # a CORE-tier text upload and a CORE-tier folder run disagreed about what
        # had gone wrong. Assert the shared constant, not just a substring.
        service = _make_service(tmp_path, llm_caller=None)

        result = await _compile(
            service, tmp_path, "text", None, user_uid="user_1", is_founder=False
        )

        assert result.is_error
        assert str(result.expect_error().message) == LLM_UNAVAILABLE_MESSAGE

    @pytest.mark.asyncio
    async def test_llm_exception_becomes_integration_error(self, tmp_path: Path) -> None:
        llm = _llm()
        llm.generate = AsyncMock(side_effect=RuntimeError("socket closed"))
        service = _make_service(tmp_path, llm_caller=llm)

        result = await _compile(
            service, tmp_path, "text", None, user_uid="user_1", is_founder=False
        )

        assert result.is_error
        assert "socket closed" in str(result.expect_error())

    @pytest.mark.asyncio
    async def test_uses_app_safe_default_model(self, tmp_path: Path) -> None:
        # The DNWF batch compile has no model picker → the app-safe default
        # (gpt-4o) via the shared switcher seam, regardless of which providers are
        # wired (no implicit Claude default — converges with JournalService).
        for claude_supported in (True, False):
            llm = _llm(claude_supported=claude_supported)
            service = _make_service(tmp_path, llm_caller=llm)

            await _compile(service, tmp_path, "text", None, user_uid="user_1", is_founder=False)

            assert llm.generate.await_args.kwargs["model"] == "gpt-4o"

    @pytest.mark.asyncio
    async def test_exemplar_pairs_are_injected_after_instructions(self, tmp_path: Path) -> None:
        (tmp_path / "je_raw").mkdir()
        (tmp_path / "je_pro").mkdir()
        (tmp_path / "je_raw" / "sample.md").write_text("RAW_MARKER")
        (tmp_path / "je_pro" / "sample.md").write_text("PRO_MARKER")
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm)

        await _compile(service, tmp_path, "body", "INSTR", user_uid="user_1", is_founder=False)

        prompt = llm.generate.await_args.kwargs["prompt"]
        assert prompt.index("INSTR") < prompt.index("RAW_MARKER") < prompt.index("PRO_MARKER")
        assert prompt.endswith("body")

    @pytest.mark.asyncio
    async def test_a_pair_whose_frontmatter_is_a_list_is_skipped(self, tmp_path: Path) -> None:
        (tmp_path / "je_raw").mkdir()
        (tmp_path / "je_pro").mkdir()
        (tmp_path / "je_raw" / "listed.md").write_text("LISTED_RAW")
        (tmp_path / "je_pro" / "listed.md").write_text("---\n- foo\n---\nLISTED_PRO")
        (tmp_path / "je_raw" / "sample.md").write_text("RAW_MARKER")
        (tmp_path / "je_pro" / "sample.md").write_text("PRO_MARKER")
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm)

        result = await _compile(
            service, tmp_path, "body", "INSTR", user_uid="user_1", is_founder=False
        )

        assert not result.is_error
        prompt = llm.generate.await_args.kwargs["prompt"]
        assert "PRO_MARKER" in prompt
        assert "LISTED_PRO" not in prompt

    @pytest.mark.parametrize(
        "line", ["written: 2026-02-30", "written: !!bool maybe", "written: " + "[" * 3000]
    )
    @pytest.mark.asyncio
    async def test_a_pair_holding_a_value_yaml_cannot_build_is_skipped(
        self, tmp_path: Path, line: str
    ) -> None:
        (tmp_path / "je_raw").mkdir()
        (tmp_path / "je_pro").mkdir()
        (tmp_path / "je_raw" / "mistyped.md").write_text("MISTYPED_RAW")
        (tmp_path / "je_pro" / "mistyped.md").write_text(f"---\n{line}\n---\nMISTYPED_PRO")
        (tmp_path / "je_raw" / "sample.md").write_text("RAW_MARKER")
        (tmp_path / "je_pro" / "sample.md").write_text("PRO_MARKER")
        llm = _llm()
        service = _make_service(tmp_path, llm_caller=llm)

        with capture_with_call_sites() as logged:
            result = await _compile(
                service, tmp_path, "body", "INSTR", user_uid="user_1", is_founder=False
            )

        assert not result.is_error
        prompt = llm.generate.await_args.kwargs["prompt"]
        assert "PRO_MARKER" in prompt
        assert "MISTYPED" not in prompt
        [skipped] = lines_from(logged, "core/services/journal/journal_batch_service.py")
        assert "'mistyped.md': Frontmatter has a syntax error" in skipped["event"]
        assert line.removeprefix("written: ") not in skipped["event"]

    def test_preamble_empty_without_pairs(self) -> None:
        assert _build_exemplar_preamble([]) == ""


# ---------------------------------------------------------------------------
# transcribe_upload
# ---------------------------------------------------------------------------


class TestTranscribeUpload:
    @pytest.mark.asyncio
    async def test_success_hands_the_bytes_over_and_writes_no_file(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_one = AsyncMock(return_value=Result.ok("hello world"))
        service = _make_service(tmp_path, batch_transcription=transcription)

        result = await service.transcribe_upload(b"audio-bytes", ".mp3")

        assert result.is_ok and result.value == "hello world"
        transcription.transcribe_one.assert_awaited_once_with(b"audio-bytes", "upload.mp3")
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.asyncio
    async def test_missing_transcription_service_fails_tier_rule(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path, batch_transcription=None)

        result = await service.transcribe_upload(b"audio", ".mp3")

        assert result.is_error
        assert str(result.expect_error().message) == TRANSCRIPTION_UNAVAILABLE_MESSAGE

    @pytest.mark.asyncio
    async def test_transcription_failure_propagates(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_one = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="API down"))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        result = await service.transcribe_upload(b"audio", ".wav")

        assert result.is_error
        assert "API down" in str(result.expect_error())


# ---------------------------------------------------------------------------
# run_batch — mode dispatch + degradation
# ---------------------------------------------------------------------------


class TestBatchUnknownMode:
    @pytest.mark.asyncio
    async def test_unknown_mode_reports_error(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path)

        # Deliberately a raw string, not a ProcessingMode: this pins the
        # fail-closed FLOOR for an untyped caller. The typed boundary is the
        # route's ProcessingMode.from_string parse (see test_journals_routes).
        report = await _run(service, tmp_path, tmp_path, "surprise_mode", None)  # type: ignore[arg-type]

        assert report == BatchRunReport(
            ok=False, message="Unknown processing mode: 'surprise_mode'"
        )
        # Unknown mode fails before any filesystem effect — je_out/ is not created.
        assert not (tmp_path / "je_out").exists()


class TestBatchTranscribeOnly:
    @pytest.mark.asyncio
    async def test_missing_transcription_service_fails_before_anything(
        self, tmp_path: Path
    ) -> None:
        service = _make_service(tmp_path, batch_transcription=None)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_ONLY, None)

        assert not report.ok
        assert report.message == TRANSCRIPTION_UNAVAILABLE_MESSAGE

    @pytest.mark.asyncio
    async def test_success_counts_and_honors_skip_existing(self, tmp_path: Path) -> None:
        (tmp_path / "je_in").mkdir()
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(_batch_result(total_files=3, succeeded=2, failed=0, skipped=1))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        report = await _run(
            service,
            tmp_path,
            tmp_path / "je_in",
            ProcessingMode.TRANSCRIBE_ONLY,
            None,
            skip_existing=True,
        )

        assert report.ok
        assert report.message == "2 transcribed, 0 failed, 1 skipped — results in je_out/"
        # transcribe_only passes the caller's skip_existing through unchanged.
        args, kwargs = transcription.transcribe_batch.call_args
        assert kwargs["skip_existing"] is True
        assert [folder.label for folder in args] == ["je_in", "je_out"]

    @pytest.mark.asyncio
    async def test_all_failed_is_an_error(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(_batch_result(total_files=2, succeeded=0, failed=2))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_ONLY, None)

        assert not report.ok
        assert "2 failed" in report.message

    @pytest.mark.asyncio
    async def test_partial_failure_still_completes(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(_batch_result(total_files=2, succeeded=1, failed=1))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_ONLY, None)

        assert report.ok  # something succeeded — not a whole-run error

    @pytest.mark.asyncio
    async def test_no_audio_files_is_an_error_not_silent_success(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(_batch_result(total_files=0, succeeded=0, failed=0, results=[]))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_ONLY, None)

        assert not report.ok
        assert report.message == "No supported audio files found to transcribe"

    @pytest.mark.asyncio
    async def test_transcribe_batch_error_propagates(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="quota"))
        )
        service = _make_service(tmp_path, batch_transcription=transcription)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_ONLY, None)

        assert not report.ok
        assert "quota" in report.message


class TestBatchTranscribeAndInstructions:
    @pytest.mark.asyncio
    async def test_missing_llm_fails_before_transcribing(self, tmp_path: Path) -> None:
        # Deepgram quota must not be spent when the LLM leg can't run.
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock()
        service = _make_service(tmp_path, batch_transcription=transcription, llm_caller=None)

        report = await _run(
            service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS, None
        )

        assert not report.ok
        assert "INTELLIGENCE_TIER=full" in report.message
        transcription.transcribe_batch.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_forces_fresh_transcription_even_when_skip_requested(
        self, tmp_path: Path
    ) -> None:
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(_batch_result(results=[]))
        )
        service = _make_service(tmp_path, batch_transcription=transcription, llm_caller=_llm())

        await _run(
            service,
            tmp_path,
            tmp_path,
            ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS,
            None,
            skip_existing=True,
        )

        # Structured output must reflect the CURRENT audio — never a stale
        # same-stem transcript, so skip_existing is forced off for this mode.
        assert transcription.transcribe_batch.call_args.kwargs["skip_existing"] is False

    @pytest.mark.asyncio
    async def test_structures_each_transcript_to_out_md(self, tmp_path: Path) -> None:
        je_out = tmp_path / "je_out"
        je_out.mkdir()
        (je_out / "memo.txt").write_text("the transcript")
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(
                _batch_result(results=[{"name": "memo.mp3", "status": "success"}])
            )
        )
        llm = _llm("STRUCTURED")
        service = _make_service(tmp_path, batch_transcription=transcription, llm_caller=llm)

        report = await _run(
            service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS, "instr"
        )

        assert report.ok
        assert report.message == "1 transcribed, 1 structured, 0 failed — results in je_out/"
        assert (je_out / "memo_out.md").read_text() == "STRUCTURED"
        assert "the transcript" in llm.generate.await_args.kwargs["prompt"]

    @pytest.mark.asyncio
    async def test_llm_failure_phase_reports_error_and_keeps_transcript(
        self, tmp_path: Path
    ) -> None:
        # Transcription succeeded, LLM leg failed: the raw .txt stays in je_out
        # but the run is an error — the deliverable is the structured _out.md.
        je_out = tmp_path / "je_out"
        je_out.mkdir()
        (je_out / "memo.txt").write_text("the transcript")
        transcription = MagicMock()
        transcription.transcribe_batch = AsyncMock(
            return_value=Result.ok(
                _batch_result(results=[{"name": "memo.mp3", "status": "success"}])
            )
        )
        llm = _llm()
        llm.generate = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="rate limited"))
        )
        service = _make_service(tmp_path, batch_transcription=transcription, llm_caller=llm)

        report = await _run(
            service, tmp_path, tmp_path, ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS, None
        )

        assert not report.ok
        assert report.message == "1 transcribed, 0 structured, 1 failed — results in je_out/"
        assert (je_out / "memo.txt").exists()
        assert not (je_out / "memo_out.md").exists()


class TestBatchInstructionsOnly:
    @pytest.mark.asyncio
    async def test_missing_llm_fails_tier_rule(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path, llm_caller=None)

        report = await _run(service, tmp_path, tmp_path, ProcessingMode.INSTRUCTIONS_ONLY, None)

        assert not report.ok
        assert "INTELLIGENCE_TIER=full" in report.message

    @pytest.mark.asyncio
    async def test_missing_input_dir_reports_error(self, tmp_path: Path) -> None:
        service = _make_service(tmp_path, llm_caller=_llm())

        report = await _run(
            service, tmp_path, tmp_path / "je_in", ProcessingMode.INSTRUCTIONS_ONLY, None
        )

        assert not report.ok
        # Named as the account knows it, never by a server path.
        assert report.message == "Input folder not found: je_in"

    @pytest.mark.asyncio
    async def test_no_text_files_reports_error(self, tmp_path: Path) -> None:
        input_dir = tmp_path / "je_in"
        input_dir.mkdir()
        (input_dir / "photo.png").write_bytes(b"\x89PNG")
        service = _make_service(tmp_path, llm_caller=_llm())

        report = await _run(service, tmp_path, input_dir, ProcessingMode.INSTRUCTIONS_ONLY, None)

        assert not report.ok
        assert report.message == "No text files found to process"

    @pytest.mark.asyncio
    async def test_compiles_each_text_file_to_out_md(self, tmp_path: Path) -> None:
        input_dir = tmp_path / "je_in"
        input_dir.mkdir()
        (input_dir / "a.txt").write_text("alpha")
        (input_dir / "b.md").write_text("beta")
        service = _make_service(tmp_path, llm_caller=_llm("PROCESSED"))

        report = await _run(service, tmp_path, input_dir, ProcessingMode.INSTRUCTIONS_ONLY, None)

        assert report.ok
        assert report.message == "2 processed, 0 failed — results in je_out/"
        assert (tmp_path / "je_out" / "a_out.md").read_text() == "PROCESSED"
        assert (tmp_path / "je_out" / "b_out.md").read_text() == "PROCESSED"

    @pytest.mark.asyncio
    async def test_per_file_llm_failure_counts_and_continues(self, tmp_path: Path) -> None:
        input_dir = tmp_path / "je_in"
        input_dir.mkdir()
        (input_dir / "a.txt").write_text("alpha")
        (input_dir / "b.txt").write_text("beta")
        llm = _llm()
        llm.generate = AsyncMock(
            side_effect=[
                Result.fail(Errors.integration(service="llm", message="boom")),
                Result.ok("PROCESSED"),
            ]
        )
        service = _make_service(tmp_path, llm_caller=llm)

        report = await _run(service, tmp_path, input_dir, ProcessingMode.INSTRUCTIONS_ONLY, None)

        assert report.ok  # one file made it — partial completion
        assert report.message == "1 processed, 1 failed — results in je_out/"

    @pytest.mark.asyncio
    async def test_all_files_failing_is_an_error(self, tmp_path: Path) -> None:
        input_dir = tmp_path / "je_in"
        input_dir.mkdir()
        (input_dir / "a.txt").write_text("alpha")
        llm = _llm()
        llm.generate = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="boom"))
        )
        service = _make_service(tmp_path, llm_caller=llm)

        report = await _run(service, tmp_path, input_dir, ProcessingMode.INSTRUCTIONS_ONLY, None)

        assert not report.ok
        assert report.message == "0 processed, 1 failed — results in je_out/"
