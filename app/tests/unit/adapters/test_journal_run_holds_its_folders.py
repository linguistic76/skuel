"""A journal run reads and writes only the folders it checked.

Two accounts, two temporary vault roots: the owner (``mike``) and a member
(``ana``). Each test runs the member's journal run and makes a swap at one seam
— a folder or a file replaced by a link to the owner's — then asserts that none
of the owner's files is read or written. Each sits beside a control: the same
run with nothing swapped does its work.

The seams, longest window first:

1. the audio read — between the run's link check and the transcription port's
   open of each audio file (seconds to minutes: earlier files are transcribed
   first);
2. check, then open — a text, example or transcript read after ``admits``; the
   output write after its folder check; the transcript write after its resolved
   comparison; the download after ``output_file``;
3. the folder-transcribe door's body wait, before the transcription service
   takes its baseline;
4. the staged write's mode, before ``copymode``.

The admin batch-transcribe door shares the transcription service and may name
any folder, a linked one included; it keeps working as it does.

Temporary directories stand in for both roots; no graph, no real vault.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from adapters.inbound.rate_limit import reset_buckets_for_testing
from core.services.journal.journal_batch_service import JournalFolders
from core.services.transcription.batch_transcription_service import BatchTranscriptionService
from core.utils.result_simplified import Result
from tests.unit.adapters.test_journal_folders_per_user import (
    OTHER,
    Rig,
    _folder_process,
    _markup,
    _post,
    _rig,
    _swap_for_link,
    _write_pair,
)

#: A gap the held folders close; each must still fail until they do.
_STILL_OPEN = pytest.mark.xfail(strict=True, reason="checked by path, then opened by name")

OWNER_AUDIO = b"OWNER-PRIVATE-AUDIO"
OWNER_TEXT = "OWNER-PRIVATE-TEXT"


@pytest.fixture(autouse=True)
def _fresh_rate_limits() -> None:
    # folder-process allows five runs a minute per account.
    reset_buckets_for_testing()


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return _rig(tmp_path)


# ---------------------------------------------------------------------------
# A transcription port that reads what it is handed, as the Deepgram adapter does
# ---------------------------------------------------------------------------


class ReadingTranscriber:
    """Opens and reads the path it is given; the transcript is the bytes it read.

    ``before_first`` runs at the start of the first call — the moment a later
    file is still waiting on the semaphore.
    """

    def __init__(self, before_first: Callable[[], None] | None = None) -> None:
        self.before_first = before_first
        self.received: list[bytes] = []

    async def transcribe(self, audio_path: str | Path, options: Any = None) -> Result[Any]:
        if self.before_first is not None:
            act, self.before_first = self.before_first, None
            act()
        data = Path(audio_path).read_bytes()
        self.received.append(data)
        return Result.ok(
            SimpleNamespace(
                transcript_text=data.decode(errors="replace"),
                word_count=1,
                confidence_score=0.9,
                duration_seconds=1.0,
            )
        )


def _audio_rig(tmp_path: Path, transcriber: ReadingTranscriber) -> Rig:
    # One file at a time, so the second file waits behind the first.
    service = BatchTranscriptionService(deepgram_adapter=transcriber, max_concurrent=1)
    rig = _rig(tmp_path, transcription=service)
    (rig.owner_root / "je_in").mkdir()
    (rig.owner_root / "je_in" / "b.mp3").write_bytes(OWNER_AUDIO)
    (rig.other_root / "je_in").mkdir()
    (rig.other_root / "je_in" / "a.mp3").write_bytes(b"ana-first")
    (rig.other_root / "je_in" / "b.mp3").write_bytes(b"ana-second")
    return rig


async def _folder_transcribe_mode(rig: Rig, mode: str) -> str:
    items: list[tuple[str, Any]] = [("processing_mode", mode)]
    if mode == "transcribe_and_instructions":
        items.append(("instruction_content", "tidy it"))
    response = await rig.handlers["/journals/folder-process", "POST"](
        request=_post("/journals/folder-process", OTHER, items)
    )
    return _markup(response)


def _link_the_second_audio(rig: Rig) -> Callable[[], None]:
    """Replace the member's second audio file with a link to the owner's."""

    def _link() -> None:
        second = rig.other_root / "je_in" / "b.mp3"
        second.unlink()
        second.symlink_to(rig.owner_root / "je_in" / "b.mp3")

    return _link


# ---------------------------------------------------------------------------
# 1. The audio read
# ---------------------------------------------------------------------------


class TestTheAudioReadIsTheCheckedFolders:
    async def test_control_every_audio_file_is_transcribed(self, tmp_path: Path) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert sorted(transcriber.received) == [b"ana-first", b"ana-second"]
        assert "2 transcribed" in html

    async def test_an_audio_file_linked_mid_run_is_not_read(self, tmp_path: Path) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        transcriber.before_first = _link_the_second_audio(rig)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert OWNER_AUDIO not in transcriber.received
        assert not (rig.other_root / "je_out" / "b.txt").exists()
        assert "1 transcribed, 1 failed" in html

    async def test_an_input_folder_linked_mid_run_is_not_read(self, tmp_path: Path) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)

        def _link_the_folder() -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        transcriber.before_first = _link_the_folder

        await _folder_transcribe_mode(rig, "transcribe_only")

        assert OWNER_AUDIO not in transcriber.received

    async def test_a_linked_audio_file_never_reaches_the_prompt(self, tmp_path: Path) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        transcriber.before_first = _link_the_second_audio(rig)

        await _folder_transcribe_mode(rig, "transcribe_and_instructions")

        prompts = "\n".join(c.kwargs["prompt"] for c in rig.llm.generate.await_args_list)
        assert OWNER_AUDIO.decode() not in prompts


# ---------------------------------------------------------------------------
# 2. Check, then open
# ---------------------------------------------------------------------------


def _swap_after_admits(
    monkeypatch: pytest.MonkeyPatch, folder_name: str, swap: Callable[[], None]
) -> None:
    """``admits`` answers as it does, then — once — ``swap`` runs before the open."""
    real = JournalFolders.admits
    done = False

    def _admits(path: Path, folder: Path) -> bool:
        nonlocal done
        answer = real(path, folder)
        if answer and not done and folder.name == folder_name:
            done = True
            swap()
        return answer

    monkeypatch.setattr(JournalFolders, "admits", staticmethod(_admits))


class TestCheckThenOpen:
    async def test_control_the_members_input_is_compiled(self, rig: Rig) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")

        await _folder_process(rig, OTHER)

        assert (rig.other_root / "je_out" / "a_out.md").read_text() == "compiled: ana's words"

    @_STILL_OPEN
    async def test_an_input_swapped_after_its_check_is_not_read(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "a.txt").write_text(OWNER_TEXT)
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _swap_after_admits(monkeypatch, "je_in", _swap)

        await _folder_process(rig, OTHER)

        assert not any(OWNER_TEXT in p for p in rig.prompts())

    @_STILL_OPEN
    async def test_an_example_swapped_after_its_check_is_not_read(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_pair(rig.owner_root, "style", "OWNER-PAIR")
        _write_pair(rig.other_root, "style", "ana")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_pro", rig.owner_root / "je_pro")
            _swap_for_link(rig.other_root / "je_raw", rig.owner_root / "je_raw")

        # The last check before the pair is read: je_pro's.
        _swap_after_admits(monkeypatch, "je_pro", _swap)

        await _folder_process(rig, OTHER)

        assert rig.prompts()
        assert not any("OWNER-PAIR" in p for p in rig.prompts())

    @_STILL_OPEN
    async def test_a_transcript_swapped_after_its_check_is_not_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.owner_root / "je_out").mkdir()
        for name in ("a.txt", "b.txt"):
            (rig.owner_root / "je_out" / name).write_text(OWNER_TEXT)

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        _swap_after_admits(monkeypatch, "je_out", _swap)

        await _folder_transcribe_mode(rig, "transcribe_and_instructions")

        assert not any(OWNER_TEXT in p for p in rig.prompts())

    @_STILL_OPEN
    async def test_an_output_folder_swapped_before_the_write_is_not_written(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import core.services.journal.journal_batch_service as module

        (rig.owner_root / "je_out").mkdir()
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")
        (rig.other_root / "je_out").mkdir()
        real = module.replace_text

        def _swap_then_replace(target: Path, content: str) -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")
            real(target, content)

        monkeypatch.setattr(module, "replace_text", _swap_then_replace)

        await _folder_process(rig, OTHER)

        assert list((rig.owner_root / "je_out").iterdir()) == []

    @_STILL_OPEN
    async def test_a_transcript_folder_swapped_before_the_write_is_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import core.services.transcription.batch_transcription_service as module

        rig = _audio_rig(tmp_path, ReadingTranscriber())
        (rig.owner_root / "je_out").mkdir()
        real = module.replace_text
        swapped = False

        def _swap_then_replace(target: Path, content: str) -> None:
            nonlocal swapped
            if not swapped:
                swapped = True
                _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")
            real(target, content)

        monkeypatch.setattr(module, "replace_text", _swap_then_replace)

        await _folder_transcribe_mode(rig, "transcribe_only")

        assert list((rig.owner_root / "je_out").iterdir()) == []

    @_STILL_OPEN
    def test_a_download_swapped_after_its_check_serves_the_checked_file(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from starlette.testclient import TestClient

        (rig.owner_root / "je_out").mkdir()
        (rig.owner_root / "je_out" / "memo_out.md").write_text(OWNER_TEXT)
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").write_text("ana's output")
        batch = rig.services.journal_batch
        real = batch.output_file

        def _checked_then_swapped(user_uid: Any, filename: str) -> Path | None:
            answer = real(user_uid, filename)
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")
            return answer

        monkeypatch.setattr(batch, "output_file", _checked_then_swapped)
        request = SimpleNamespace(session={"user_uid": OTHER}, headers={}, cookies={})
        response = rig.handlers["/journals/je-out/{filename}", "GET"](
            request=request, filename="memo_out.md"
        )

        async def _app(scope: Any, receive: Any, send: Any) -> None:
            await response(scope, receive, send)

        body = TestClient(_app).get("/").content
        assert OWNER_TEXT.encode() not in body


# ---------------------------------------------------------------------------
# 3. The folder-transcribe door's body wait
# ---------------------------------------------------------------------------


class TestTheFolderTranscribeBodyWait:
    def _run(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        swap: Callable[[Rig], None] | None,
        body: dict[str, object] | None = None,
    ) -> tuple[Rig, Any, ReadingTranscriber]:
        from fasthtml.common import fast_app
        from starlette.testclient import TestClient

        import adapters.inbound.batch_transcription_api as api
        from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token

        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        service = rig.services.journal_batch.batch_transcription_service
        user_service = MagicMock()
        user_service.get_user = AsyncMock(return_value=rig.services.user.get_user.return_value)
        real_body = api.read_json_body

        async def _body_then_swap(request: Any) -> dict[str, object]:
            got = await real_body(request)
            if swap is not None:
                swap(rig)
            return got

        monkeypatch.setattr(api, "read_json_body", _body_then_swap)

        def _signed_in(request: object) -> Any:
            return OTHER

        monkeypatch.setattr(api, "require_authenticated_user", _signed_in)
        from core.config.intelligence_tier import IntelligenceTier

        app, rt = fast_app(pico=False, default_hdrs=False)
        api.create_batch_transcription_api_routes(
            rt,
            service,
            rig.services.journal_batch,
            user_service=user_service,
            intelligence_tier=IntelligenceTier.FULL,
        )
        client = TestClient(app)
        token = mint_token()
        client.cookies.set(CSRF_COOKIE_NAME, token)
        response = client.post(
            "/api/journals/folder-transcribe", json=body or {}, headers={CSRF_HEADER_NAME: token}
        )
        return rig, response, transcriber

    def test_control_the_members_audio_is_transcribed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rig, response, transcriber = self._run(tmp_path, monkeypatch, None)

        assert response.status_code == 200
        assert sorted(transcriber.received) == [b"ana-first", b"ana-second"]
        assert (rig.other_root / "je_out" / "a.txt").read_text() == "ana-first"

    @_STILL_OPEN
    def test_an_output_folder_linked_during_the_body_wait_is_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            (rig.owner_root / "je_out").mkdir(exist_ok=True)
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        rig, _, _ = self._run(tmp_path, monkeypatch, _swap)

        assert list((rig.owner_root / "je_out").iterdir()) == []

    @_STILL_OPEN
    def test_an_input_folder_linked_during_the_body_wait_is_not_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _, _, transcriber = self._run(tmp_path, monkeypatch, _swap)

        assert OWNER_AUDIO not in transcriber.received

    @_STILL_OPEN
    def test_a_preview_after_the_body_wait_names_none_of_the_owners_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            (rig.owner_root / "je_in" / "owner-secret-name.mp3").write_bytes(b"x")
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _, response, _ = self._run(tmp_path, monkeypatch, _swap, {"preview_only": True})

        assert "owner-secret-name" not in response.text


# ---------------------------------------------------------------------------
# 4. The staged write's mode
# ---------------------------------------------------------------------------


class TestTheStagedWrite:
    @_STILL_OPEN
    def test_a_private_output_is_never_open_to_others_while_staged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.utils.file_replace import replace_text

        target = tmp_path / "memo_out.md"
        target.write_text("first draft")
        target.chmod(0o600)
        widest: list[int] = []
        real_open = os.open

        def _watch(path: Any, flags: int, mode: int = 0o777, **kwargs: Any) -> int:
            fd = real_open(path, flags, mode, **kwargs)
            widest.append(os.fstat(fd).st_mode & 0o777)
            return fd

        real_copymode = shutil.copymode

        def _record_then_copymode(src: Any, dst: Any, **kwargs: Any) -> None:
            widest.append(Path(dst).stat().st_mode & 0o777)
            real_copymode(src, dst, **kwargs)

        monkeypatch.setattr(os, "open", _watch)
        monkeypatch.setattr(shutil, "copymode", _record_then_copymode)

        replace_text(target, "second draft")

        assert target.read_text() == "second draft"
        assert widest, "the staging file was observed"
        assert all(mode & 0o077 == 0 for mode in widest), widest


# ---------------------------------------------------------------------------
# The admin batch-transcribe door works as it does
# ---------------------------------------------------------------------------


class TestTheAdminDoorUnchanged:
    async def test_linked_folders_the_admin_names_are_read_and_written(
        self, tmp_path: Path
    ) -> None:
        real_in = tmp_path / "real_in"
        real_in.mkdir()
        (real_in / "memo.mp3").write_bytes(b"admin audio")
        real_out = tmp_path / "real_out"
        real_out.mkdir()
        (tmp_path / "in").symlink_to(real_in, target_is_directory=True)
        (tmp_path / "out").symlink_to(real_out, target_is_directory=True)
        transcriber = ReadingTranscriber()
        service = BatchTranscriptionService(deepgram_adapter=transcriber)

        result = await service.transcribe_batch(tmp_path / "in", tmp_path / "out")

        assert result.is_ok
        assert result.value.succeeded == 1
        assert (real_out / "memo.txt").read_text() == "admin audio"
        assert service.preview(tmp_path / "in", tmp_path / "out").value.total_files == 1
