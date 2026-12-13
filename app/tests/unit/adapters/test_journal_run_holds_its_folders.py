"""A journal run reads and writes only the folders it checked.

Two accounts, two temporary vault roots: the owner (``mike``) and a member
(``ana``). Each test runs the member's journal run and makes a swap at one seam
— a folder or a file replaced by a link to the owner's — then asserts that none
of the owner's files is read or written. Each sits beside a control: the same
run with nothing swapped does its work.

A request holds its folders open (``JournalBatchService.hold`` over
``HeldFolder``) and reaches every entry through the held folder. The seams,
longest window first:

1. the audio read — each audio file waits behind the earlier ones, then is read
   through the held input folder and handed to the transcription port as bytes;
2. after a check — a swap right after ``HeldFolder.still_in_place`` answers, and
   before an input, example or transcript read, an output or transcript write,
   or the download's read;
3. the folder-transcribe door's body wait, before the folders are held;
4. the staged write — created ``0600`` in one call and moved onto its name.

A file that cannot be read or written is counted as failed and named, and the
run goes on.

The admin batch-transcribe door shares the transcription service and is confined
to server-configured staging roots disjoint from every vault root, never
following links.

Temporary directories stand in for both roots; no graph, no real vault.
"""

from __future__ import annotations

import errno
import os
import socket
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import BinaryIO
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest
from starlette.requests import ClientDisconnect
from starlette.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from adapters.inbound.fasthtml_types import Request
from adapters.inbound.rate_limit import llm_quota_allowed, reset_buckets_for_testing
from core.constants import LLMQuota
from core.models.transcription.transcription import TranscriptionProcessOptions
from core.models.type_hints import UserUID
from core.ports.transcription_protocols import TranscriptionResult
from core.services.journal.journal_batch_service import (
    HeldJournalFolders,
    JournalFolders,
    JournalFoldersChangedError,
)
from core.services.transcription.batch_transcription_service import (
    FOLDERS_NOT_CHECKED,
    INPUT_FOLDER_CHANGED,
    MAX_STAGING_SUBDIR_DEPTH,
    OUTPUT_FOLDER_CHANGED,
    BatchStagingRoots,
    BatchTranscriptionService,
)
from core.utils import held_folder as held_folder_mod
from core.utils.held_folder import HeldFolder
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.journal_folders import journal_batch_over
from tests.unit.adapters.test_journal_folders_per_user import (
    OTHER,
    OWNER,
    FormItems,
    Rig,
    _download,
    _folder_process,
    _markup,
    _post,
    _rig,
    _roots,
    _swap_for_link,
    _upload,
    _write_pair,
)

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
    """Records the audio it is handed; the transcript is that audio's bytes.

    ``before_first`` runs at the start of the first call — the moment a later
    file is still waiting on the semaphore.
    """

    def __init__(self, before_first: Callable[[], None] | None = None) -> None:
        self.before_first = before_first
        self.received: list[bytes] = []

    async def transcribe(
        self, audio: bytes, audio_name: str, options: TranscriptionProcessOptions | None = None
    ) -> Result[TranscriptionResult]:
        if self.before_first is not None:
            act, self.before_first = self.before_first, None
            act()
        data = audio
        self.received.append(data)
        return Result.ok(
            TranscriptionResult(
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
    items: FormItems = [("processing_mode", mode)]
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


def _swap_after_the_check(
    monkeypatch: pytest.MonkeyPatch, folder_name: str, swap: Callable[[], None]
) -> None:
    """A run's last check on ``folder_name`` answers as it does, then — once — ``swap`` runs.

    The check is ``HeldFolder.still_in_place``, made before each read and
    write; the swap lands between it and the open that follows.
    """
    real = HeldFolder.still_in_place
    done = False

    def _checked_then_swapped(folder: HeldFolder) -> bool:
        nonlocal done
        answer = real(folder)
        if answer and not done and folder.label == folder_name:
            done = True
            swap()
        return answer

    monkeypatch.setattr(HeldFolder, "still_in_place", _checked_then_swapped)


def _swap_at_the_read(
    monkeypatch: pytest.MonkeyPatch, folder_name: str, swap: Callable[[], None]
) -> dict[str, str]:
    """``swap`` runs once, as the run opens its first file in ``folder_name``.

    Every check before that read has passed, so the swap lands between the
    last check and the open. Returns each name read there with the text the
    read gave, so a test can show the read was reached and whose file it read.
    """
    real = HeldFolder.read_text
    reads: dict[str, str] = {}

    def _swap_then_read(folder: HeldFolder, name: str, *, max_chars: int | None = None) -> str:
        if folder.label != folder_name:
            return real(folder, name, max_chars=max_chars)
        if not reads:
            swap()
        reads[name] = real(folder, name, max_chars=max_chars)
        return reads[name]

    monkeypatch.setattr(HeldFolder, "read_text", _swap_then_read)
    return reads


def _swap_before_each_write(
    monkeypatch: pytest.MonkeyPatch, folder_name: str, swap: Callable[[], None]
) -> None:
    """Just before the first write into ``folder_name``, ``swap`` runs."""
    real = HeldFolder.replace_text
    done = False

    def _swapped_then_written(folder: HeldFolder, name: str, content: str) -> None:
        nonlocal done
        if not done and folder.label == folder_name:
            done = True
            swap()
        real(folder, name, content)

    monkeypatch.setattr(HeldFolder, "replace_text", _swapped_then_written)


class TestCheckThenOpen:
    async def test_control_the_members_input_is_compiled(self, rig: Rig) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")

        await _folder_process(rig, OTHER)

        assert (rig.other_root / "je_out" / "a_out.md").read_text() == "compiled: ana's words"

    async def test_an_input_swapped_after_its_check_is_not_read(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "a.txt").write_text(OWNER_TEXT)
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        reads = _swap_at_the_read(monkeypatch, "je_in", _swap)

        await _folder_process(rig, OTHER)

        assert (rig.other_root / "je_in").is_symlink(), "the swap was made"
        assert reads == {"a.txt": "ana's words"}
        assert any("ana's words" in p for p in rig.prompts()), "the checked input was read"
        assert not any(OWNER_TEXT in p for p in rig.prompts())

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

        # je_pro is read first; the swap lands as the pair's second half is opened.
        _swap_at_the_read(monkeypatch, "je_raw", _swap)

        await _folder_process(rig, OTHER)

        assert (rig.other_root / "je_raw").is_symlink(), "the swap was made"
        assert any("processed ana" in p for p in rig.prompts()), "the checked pair was read"
        assert not any("OWNER-PAIR" in p for p in rig.prompts())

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

        reads = _swap_at_the_read(monkeypatch, "je_out", _swap)

        await _folder_transcribe_mode(rig, "transcribe_and_instructions")

        assert (rig.other_root / "je_out").is_symlink(), "the swap was made"
        # The read gave the member's own transcript; with je_out moved, nothing
        # was compiled from it.
        assert reads.get("a.txt") == "ana-first"
        assert not any(OWNER_TEXT in p for p in rig.prompts())

    async def test_an_output_folder_swapped_before_the_write_is_not_written(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.owner_root / "je_out").mkdir()
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's words")
        (rig.other_root / "je_out").mkdir()

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        _swap_before_each_write(monkeypatch, "je_out", _swap)

        await _folder_process(rig, OTHER)

        assert (rig.other_root / "je_out").is_symlink(), "the swap was made"
        assert list((rig.owner_root / "je_out").iterdir()) == []

    async def test_a_transcript_folder_swapped_before_the_write_is_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rig = _audio_rig(tmp_path, ReadingTranscriber())
        (rig.owner_root / "je_out").mkdir()

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        _swap_before_each_write(monkeypatch, "je_out", _swap)

        await _folder_transcribe_mode(rig, "transcribe_only")

        assert (rig.other_root / "je_out").is_symlink(), "the swap was made"
        assert list((rig.owner_root / "je_out").iterdir()) == []

    def test_a_download_swapped_after_its_check_serves_the_checked_file(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.owner_root / "je_out").mkdir()
        (rig.owner_root / "je_out" / "memo_out.md").write_text(OWNER_TEXT)
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").write_text("ana's output")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        _swap_after_the_check(monkeypatch, "je_out", _swap)
        request = SimpleNamespace(session={"user_uid": OTHER}, headers={}, cookies={}, method="GET")
        response = rig.handlers["/journals/je-out/{filename}", "GET"](
            request=request, filename="memo_out.md"
        )

        async def _app(scope: Scope, receive: Receive, send: Send) -> None:
            await response(scope, receive, send)

        body = TestClient(_app).get("/").content
        assert (rig.other_root / "je_out").is_symlink(), "the swap was made"
        assert body == b"ana's output", "the checked file was served"


class TestTheDownloadHead:
    def test_a_head_request_reads_no_body_and_closes_the_file(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").write_text("ana's output")
        opened: list[BinaryIO] = []
        real_open = rig.services.journal_batch.open_output

        def _recorded(user_uid: UserUID, filename: str) -> BinaryIO | None:
            handle = real_open(user_uid, filename)
            if handle is not None:
                opened.append(handle)
            return handle

        monkeypatch.setattr(rig.services.journal_batch, "open_output", _recorded)

        response = _download(rig, OTHER, "memo_out.md", method="HEAD")

        assert response.status_code == 200
        assert response.headers["content-length"] == str(len("ana's output"))
        assert response.body == b""
        assert opened and opened[0].closed

    @pytest.mark.parametrize(
        ("failure", "is_a_miss"),
        [(errno.ENOENT, True), (errno.ELOOP, True), (errno.EMFILE, False), (errno.EIO, False)],
    )
    def test_only_a_miss_is_not_found(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch, failure: int, is_a_miss: bool
    ) -> None:
        # A file that is not there (or is a link) is the one 404; the server's
        # own failure is raised to its error handler, not passed off as a miss.
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").write_text("ana's output")

        def _fails(folder: HeldFolder, name: str) -> BinaryIO:
            raise OSError(failure, os.strerror(failure), name)

        monkeypatch.setattr(HeldFolder, "open_bytes", _fails)

        if is_a_miss:
            assert _download(rig, OTHER, "memo_out.md").status_code == 404
        else:
            with pytest.raises(OSError) as raised:
                _download(rig, OTHER, "memo_out.md")
            assert raised.value.errno == failure

    def test_a_name_too_long_for_the_disk_is_not_found(self, rig: Rig) -> None:
        (rig.other_root / "je_out").mkdir()

        response = _download(rig, OTHER, f"{'a' * 300}_out.md")

        assert response.status_code == 404

    def test_a_socket_at_the_name_is_not_found(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        monkeypatch.chdir(je_out)  # bound by a short name: a socket path has a length limit
        with socket.socket(socket.AF_UNIX) as listening:
            listening.bind("memo_out.md")
            monkeypatch.undo()

            response = _download(rig, OTHER, "memo_out.md")

        assert response.status_code == 404

    def test_a_file_that_cannot_be_looked_at_is_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "memo_out.md").write_text("ana's output")
        opened: list[int] = []
        closed: list[int] = []
        opening, closing, looking = os.open, os.close, os.fstat

        def _recorded_open(path: str, flags: int, *args: object, **kwargs: object) -> int:
            fd = opening(path, flags, *args, **kwargs)  # type: ignore[arg-type]
            if path == "memo_out.md":
                opened.append(fd)
            return fd

        def _recorded_close(fd: int) -> None:
            closed.append(fd)
            closing(fd)

        def _stale(fd: int) -> os.stat_result:
            if fd in opened:
                raise OSError(errno.ESTALE, "Stale file handle")
            return looking(fd)

        with HeldFolder.open(tmp_path) as folder:
            monkeypatch.setattr(os, "open", _recorded_open)
            monkeypatch.setattr(os, "close", _recorded_close)
            monkeypatch.setattr(os, "fstat", _stale)
            with pytest.raises(OSError):
                folder.open_bytes("memo_out.md")
            monkeypatch.undo()

        assert opened and set(opened) <= set(closed)

    def test_a_download_named_outside_ascii_is_served(self, rig: Rig) -> None:
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "会议_out.md").write_text("ana's output")

        response = _download(rig, OTHER, "会议_out.md")

        assert response.status_code == 200
        assert response.headers["content-disposition"] == (
            "attachment; filename*=utf-8''%E4%BC%9A%E8%AE%AE_out.md"
        )

    async def test_a_send_that_fails_mid_download_closes_the_file(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").write_text("ana's output")
        opened: list[BinaryIO] = []
        real_open = rig.services.journal_batch.open_output

        def _recorded(user_uid: UserUID, filename: str) -> BinaryIO | None:
            handle = real_open(user_uid, filename)
            if handle is not None:
                opened.append(handle)
            return handle

        monkeypatch.setattr(rig.services.journal_batch, "open_output", _recorded)
        response = _download(rig, OTHER, "memo_out.md")

        async def _receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.body":
                raise OSError("the client went away")

        scope: Scope = {"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}}
        with pytest.raises((OSError, ClientDisconnect)):
            await response(scope, _receive, _send)

        assert opened and opened[0].closed


class TestARefusedFileIsReportedAndTheRunGoesOn:
    async def test_an_output_folder_moved_mid_run_refuses_the_rest_by_name(self, rig: Rig) -> None:
        (rig.owner_root / "je_out").mkdir()
        (rig.other_root / "je_in").mkdir()
        for name in ("a.txt", "b.txt", "c.txt"):
            (rig.other_root / "je_in" / name).write_text(f"ana's {name}")
        calls = 0
        echo = rig.llm.generate.side_effect

        async def _second_call_moves_je_out(**kwargs: object) -> Result[str]:
            nonlocal calls
            calls += 1
            if calls == 2:
                _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")
            result: Result[str] = await echo(**kwargs)
            return result

        rig.llm.generate.side_effect = _second_call_moves_je_out

        html = await _folder_process(rig, OTHER)

        markup = _markup(html)
        # The run went on, naming every file; c.txt, read after the move, was
        # never sent to the provider, since nothing could deliver its output.
        assert calls == 2
        assert "1 processed, 2 failed" in markup
        assert "b.txt (the output folder changed during the run)" in markup
        assert "c.txt (the output folder changed during the run)" in markup
        assert "Processing failed" not in markup
        assert (rig.other_root / "je_out_before" / "a_out.md").exists()
        assert list((rig.owner_root / "je_out").iterdir()) == []

    async def test_an_output_that_cannot_be_written_is_named_and_the_run_goes_on(
        self, rig: Rig
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's a")
        (rig.other_root / "je_in" / "b.txt").write_text("ana's b")
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "a_out.md").mkdir()  # nothing can replace a folder

        markup = _markup(await _folder_process(rig, OTHER))

        assert "1 processed, 1 failed" in markup
        assert "a.txt (the output could not be written)" in markup
        assert (rig.other_root / "je_out" / "b_out.md").is_file()

    async def test_a_transcript_or_note_that_cannot_be_written_is_named(
        self, tmp_path: Path
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "a.txt").mkdir()  # a's transcript cannot be written
        (rig.other_root / "je_in" / "c.mp3").write_bytes(b"ana-third")
        (rig.other_root / "je_out" / "c_out.md").mkdir()  # c's note cannot be written

        html = await _folder_transcribe_mode(rig, "transcribe_and_instructions")

        assert "a.mp3 (the transcript could not be written)" in html
        assert "c_out.md (the output could not be written)" in html
        assert "2 transcribed, 1 structured, 2 failed" in html
        assert (rig.other_root / "je_out" / "b_out.md").is_file()


class TestTheHeldRootIsTheAdmittedOne:
    def test_a_member_root_swapped_for_a_link_after_lookup_is_never_held(
        self, tmp_path: Path
    ) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None
        (roots.owner / "je_out").mkdir()
        _swap_for_link(roots.other, roots.owner)
        assert roots.other.is_symlink()

        with pytest.raises(JournalFoldersChangedError), service.hold(folders):
            pytest.fail("the request held another account's vault root")

        assert list((roots.owner / "je_out").iterdir()) == []

    def test_a_download_whose_root_was_swapped_after_lookup_is_not_found(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.owner_root / "je_out").mkdir()
        (rig.owner_root / "je_out" / "secret_out.md").write_text(OWNER_TEXT)
        journal_batch = rig.services.journal_batch
        looked_up = journal_batch.folders_for

        def _then_swap(user_uid: UserUID) -> JournalFolders | None:
            folders = looked_up(user_uid)
            _swap_for_link(rig.other_root, rig.owner_root)
            return folders

        monkeypatch.setattr(journal_batch, "folders_for", _then_swap)

        response = _download(rig, OTHER, "secret_out.md")

        assert rig.other_root.is_symlink()
        assert response.status_code == 404

    def test_a_primary_root_link_repointed_during_the_run_is_not_written_as_delivered(
        self, tmp_path: Path
    ) -> None:
        # VAULT_ROOT may be a link (the operator's choice). Repointed mid-run,
        # the held folder is the old target, which the registry no longer admits.
        first = tmp_path / "first"
        (first / "je_out").mkdir(parents=True)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        vault_root = tmp_path / "vault_root"
        vault_root.symlink_to(first, target_is_directory=True)
        service = journal_batch_over(vault_root, owner=OWNER)
        folders = service.folders_for(OWNER)
        assert folders is not None

        with service.hold(folders) as held:
            vault_root.unlink()
            vault_root.symlink_to(elsewhere, target_is_directory=True)
            with pytest.raises(OSError, match="output folder changed during the run"):
                service.write_output(held, "memo", "_out.md", "the owner's words")

    def test_a_root_moved_during_the_run_takes_its_folders_with_it(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        (roots.other / "je_out").mkdir()
        folders = service.folders_for(OTHER)
        assert folders is not None

        with service.hold(folders) as held:
            je_out = held.je_out()
            roots.other.rename(roots.family / "moved")
            roots.other.mkdir()
            assert not je_out.still_in_place()
            with pytest.raises(OSError, match="output folder changed during the run"):
                service.write_output(held, "memo", "_out.md", "ana's words")

        assert list((roots.family / "moved" / "je_out").iterdir()) == []

    def test_a_je_out_is_not_made_in_a_root_moved_during_the_run(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        with service.hold(folders) as held:
            roots.other.rename(roots.family / "moved")
            roots.other.mkdir()
            with pytest.raises(OSError, match="output folder changed during the run"):
                held.je_out()

        assert not (roots.family / "moved" / "je_out").exists()
        assert not (roots.other / "je_out").exists()

    async def test_a_single_upload_whose_vault_went_away_is_answered_inline(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        journal_batch = rig.services.journal_batch
        looked_up = journal_batch.folders_for
        moved = rig.other_root.parent / "moved"

        def _then_gone(user_uid: UserUID) -> JournalFolders | None:
            folders = looked_up(user_uid)
            rig.other_root.rename(moved)  # gone while the upload was read
            return folders

        monkeypatch.setattr(journal_batch, "folders_for", _then_gone)

        markup = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))

        assert "compiled: ana's words" in markup
        assert not (moved / "je_out").exists()

    async def test_a_root_the_server_cannot_hold_is_its_failure_and_nothing_is_paid(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # No descriptor left is the server's failure: the vault did not go away,
        # so the upload is not compiled as if the account had no folders.
        opening = HeldFolder.open
        root = rig.other_root.resolve()

        def _no_descriptor_left(
            path: Path,
            *,
            search_only: bool = False,
            admitted: Callable[[], bool] | None = None,
            identity: tuple[int, int] | None = None,
        ) -> HeldFolder:
            if Path(path) == root:
                raise OSError(errno.EMFILE, "Too many open files", str(path))
            return opening(
                path,
                search_only=search_only,
                admitted=admitted,
                identity=identity,
            )

        monkeypatch.setattr(HeldFolder, "open", _no_descriptor_left)

        markup = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))

        assert "compiled: ana's words" not in markup
        rig.llm.generate.assert_not_awaited()
        assert not (rig.other_root / "je_out").exists()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    @pytest.mark.skipif(os.geteuid() == 0, reason="the superuser lists any folder")
    def test_an_unlistable_je_out_the_server_cannot_hold_is_not_reported_as_absent(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        journal_batch = rig.services.journal_batch
        folders = journal_batch.folders_for(OTHER)
        assert folders is not None
        opening = HeldFolder.open_child

        def _no_descriptor_left(
            folder: HeldFolder, name: str, *, create: bool = False, search_only: bool = False
        ) -> HeldFolder:
            if name == "je_out" and search_only:
                raise OSError(errno.EMFILE, "Too many open files", name)
            return opening(folder, name, create=create, search_only=search_only)

        monkeypatch.setattr(HeldFolder, "open_child", _no_descriptor_left)
        je_out.chmod(0o300)  # written and searched, not listed: held search-only
        try:
            with pytest.raises(OSError) as raised, journal_batch.hold(folders):
                pass
        finally:
            je_out.chmod(0o755)

        assert raised.value.errno == errno.EMFILE
        assert not isinstance(raised.value, JournalFoldersChangedError)

    @pytest.mark.parametrize("door", ["upload", "folder-process"])
    async def test_a_server_failure_names_no_server_path(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch, door: str
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's a")
        opening = HeldFolder.open
        root = rig.other_root.resolve()

        def _io_error(
            path: Path,
            *,
            search_only: bool = False,
            admitted: Callable[[], bool] | None = None,
            identity: tuple[int, int] | None = None,
        ) -> HeldFolder:
            if Path(path) == root:
                raise OSError(errno.EIO, "Input/output error", str(path))
            return opening(
                path,
                search_only=search_only,
                admitted=admitted,
                identity=identity,
            )

        monkeypatch.setattr(HeldFolder, "open", _io_error)

        if door == "upload":
            markup = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))
        else:
            markup = _markup(await _folder_process(rig, OTHER))

        assert "went wrong on the server" in markup
        assert str(root) not in markup
        assert "Input/output error" not in markup
        rig.llm.generate.assert_not_awaited()

    def test_a_folder_the_server_cannot_hold_is_not_reported_as_absent(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        journal_batch = rig.services.journal_batch
        folders = journal_batch.folders_for(OTHER)
        assert folders is not None
        opening = HeldFolder.open_child

        def _no_descriptor_left(folder: HeldFolder, name: str, **kwargs: bool) -> HeldFolder:
            if name == "je_in":
                raise OSError(errno.EMFILE, "Too many open files", name)
            return opening(folder, name, **kwargs)

        monkeypatch.setattr(HeldFolder, "open_child", _no_descriptor_left)

        with pytest.raises(OSError) as raised, journal_batch.hold(folders):
            pass

        assert raised.value.errno == errno.EMFILE
        assert not isinstance(raised.value, JournalFoldersChangedError)

    def test_the_root_is_held_without_following_a_link_even_if_admitted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A registry that admitted the root's path a moment before it became a
        # link: the open itself refuses to follow it.
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None
        _swap_for_link(roots.other, roots.owner)

        def _admits_the_old_path(_folders: JournalFolders) -> bool:
            return True

        monkeypatch.setattr(service, "_still_admits", _admits_the_old_path)

        with pytest.raises(JournalFoldersChangedError), service.hold(folders):
            pytest.fail("the request held the root a link pointed at")

    def test_an_output_folder_moved_during_the_write_is_not_reported_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        (roots.other / "je_out").mkdir()
        folders = service.folders_for(OTHER)
        assert folders is not None
        written = HeldFolder.replace_text

        def _write_then_move(folder: HeldFolder, name: str, content: str) -> None:
            written(folder, name, content)
            (roots.other / "je_out").rename(roots.other / "je_out_moved")

        monkeypatch.setattr(HeldFolder, "replace_text", _write_then_move)

        with (
            service.hold(folders) as held,
            pytest.raises(OSError, match="output folder changed during the run"),
        ):
            service.write_output(held, "memo", "_out.md", "ana's words")

    async def test_a_transcript_folder_moved_during_the_write_is_counted_failed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_out").mkdir()
        written = HeldFolder.replace_text
        moved = False

        def _write_then_move(folder: HeldFolder, name: str, content: str) -> None:
            nonlocal moved
            written(folder, name, content)
            if not moved:
                moved = True
                (rig.other_root / "je_out").rename(rig.other_root / "je_out_moved")

        monkeypatch.setattr(HeldFolder, "replace_text", _write_then_move)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert moved
        assert "1 transcribed" not in html and "2 transcribed" not in html
        assert "(the output folder changed during the run)" in html


_NEEDS_PERMISSIONS = pytest.mark.skipif(
    os.geteuid() == 0, reason="the superuser opens a folder whatever its mode"
)


@_NEEDS_PERMISSIONS
class TestAFolderTheServerCannotOpen:
    async def test_an_unreadable_je_raw_blocks_neither_a_download_nor_an_upload(
        self, rig: Rig
    ) -> None:
        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))
        je_raw = rig.other_root / "je_raw"
        je_raw.mkdir()
        je_raw.chmod(0)
        try:
            download = _download(rig, OTHER, "memo_out.md")
            await _upload(rig, OTHER, ("again.txt", b"more of ana's words"))
        finally:
            je_raw.chmod(0o755)

        assert download.status_code == 200
        assert (rig.other_root / "je_out" / "again_out.md").is_file()

    async def test_a_je_out_made_read_only_after_lookup_spends_no_quota(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's a")
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        journal_batch = rig.services.journal_batch
        looked_up = journal_batch.folders_for

        def _then_read_only(user_uid: UserUID) -> JournalFolders | None:
            folders = looked_up(user_uid)
            je_out.chmod(0o500)
            return folders

        monkeypatch.setattr(journal_batch, "folders_for", _then_read_only)
        try:
            markup = _markup(await _folder_process(rig, OTHER))
        finally:
            je_out.chmod(0o755)

        assert "No file processed: the output could not be written" in markup
        rig.llm.generate.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    async def test_a_root_the_server_can_search_but_not_list_serves_a_download(
        self, rig: Rig
    ) -> None:
        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))
        rig.other_root.chmod(0o100)  # search only: its folders are reached by name
        try:
            response = _download(rig, OTHER, "memo_out.md")
        finally:
            rig.other_root.chmod(0o755)

        assert response.status_code == 200

    async def test_a_je_out_that_cannot_be_opened_spends_no_quota(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's a")
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        journal_batch = rig.services.journal_batch
        looked_up = journal_batch.folders_for

        def _then_shut(user_uid: UserUID) -> JournalFolders | None:
            folders = looked_up(user_uid)
            je_out.chmod(0)  # after the lookup: the server can no longer open it
            return folders

        monkeypatch.setattr(journal_batch, "folders_for", _then_shut)
        try:
            markup = _markup(await _folder_process(rig, OTHER))
        finally:
            je_out.chmod(0o755)

        assert "No file processed: the output could not be written" in markup
        rig.llm.generate.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    async def test_a_je_out_that_can_be_written_but_not_listed_takes_an_upload(
        self, rig: Rig
    ) -> None:
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        je_out.chmod(0o300)  # write and search, no list: reached by name, as outputs are
        try:
            await _upload(rig, OTHER, ("memo.txt", b"ana's words"))
            download = _download(rig, OTHER, "memo_out.md")
        finally:
            je_out.chmod(0o755)

        assert (je_out / "memo_out.md").read_text().startswith("compiled:")
        assert download.status_code == 200

    async def test_an_input_folder_that_can_be_listed_but_not_searched_spends_no_quota(
        self, rig: Rig
    ) -> None:
        je_in = rig.other_root / "je_in"
        je_in.mkdir()
        (je_in / "a.txt").write_text("ana's a")
        je_in.chmod(0o400)  # its names can be read, its files cannot be opened
        try:
            markup = _markup(await _folder_process(rig, OTHER))
        finally:
            je_in.chmod(0o755)

        assert "Input folder could not be opened: je_in" in markup
        rig.llm.generate.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    async def test_an_input_folder_moved_after_it_was_held_spends_no_quota(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        je_in = rig.other_root / "je_in"
        je_in.mkdir()
        (je_in / "a.txt").write_text("ana's a")
        checked = HeldJournalFolders.refusal_before_a_run

        def _move_then_check(
            held: HeldJournalFolders, *, links_checked: bool = False
        ) -> str | None:
            je_in.rename(rig.other_root / "je_in_moved")
            return checked(held, links_checked=links_checked)

        monkeypatch.setattr(HeldJournalFolders, "refusal_before_a_run", _move_then_check)

        markup = _markup(await _folder_process(rig, OTHER))

        assert "No file processed: the input folder changed during the run" in markup
        rig.llm.generate.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    async def test_an_input_folder_that_cannot_be_read_spends_no_quota(self, rig: Rig) -> None:
        je_in = rig.other_root / "je_in"
        je_in.mkdir()
        (je_in / "a.txt").write_text("ana's a")
        je_in.chmod(0o300)
        try:
            markup = _markup(await _folder_process(rig, OTHER))
        finally:
            je_in.chmod(0o755)

        assert "Input folder could not be opened: je_in" in markup
        rig.llm.generate.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)


class TestNothingIsPaidForAnUndeliverableTranscript:
    async def test_audio_queued_behind_an_output_folder_move_never_reaches_the_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        holder: dict[str, Rig] = {}
        read: list[str] = []
        reading = HeldFolder.read_bytes

        def _recorded(folder: HeldFolder, name: str) -> bytes:
            read.append(name)
            return reading(folder, name)

        monkeypatch.setattr(HeldFolder, "read_bytes", _recorded)

        def _move_je_out() -> None:
            root = holder["rig"].other_root
            (root / "je_out").rename(root / "je_out_moved")

        transcriber = ReadingTranscriber(before_first=_move_je_out)
        rig = holder["rig"] = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_out").mkdir()

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        # The first was in flight when the folder moved; the second, waiting
        # behind it, is refused before the paid call.
        assert transcriber.received == [b"ana-first"]
        assert "a.mp3 (the output folder changed during the run)" in html
        assert "b.mp3 (the output folder changed during the run)" in html
        # Refused before its recording was loaded, not only before the call.
        assert read == ["a.mp3"]

    async def test_a_recording_whose_folder_moved_during_its_read_is_not_sent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_in" / "b.mp3").unlink()
        reading = HeldFolder.read_bytes

        def _read_then_move(folder: HeldFolder, name: str) -> bytes:
            data = reading(folder, name)
            (rig.other_root / "je_in").rename(rig.other_root / "je_in_moved")
            return data

        monkeypatch.setattr(HeldFolder, "read_bytes", _read_then_move)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert transcriber.received == []
        assert "a.mp3 (the input folder changed during the run)" in html
        assert not (rig.other_root / "je_out" / "a.txt").exists()

    async def test_a_skip_check_the_server_cannot_make_fails_that_file_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # One transient failure of the look at a kept transcript: the file is
        # failed by name, never taken as untranscribed and replaced.
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_out").mkdir()
        transcript = rig.other_root / "je_out" / "a.txt"
        transcript.write_text("an earlier transcript, edited")
        looking, asking = os.stat, HeldFolder.is_file
        failed_once: list[str] = []
        in_the_skip_check: list[bool] = []

        def _transient(path: str | int | Path, *args: object, **kwargs: object) -> os.stat_result:
            # The first look at the transcript made by the skip check fails.
            if path == "a.txt" and in_the_skip_check and not failed_once:
                failed_once.append(path)
                raise OSError(errno.EIO, "Input/output error", path)
            return looking(path, *args, **kwargs)  # type: ignore[arg-type]

        def _the_skip_check(folder: HeldFolder, name: str) -> bool:
            in_the_skip_check.append(True)
            try:
                return asking(folder, name)
            finally:
                in_the_skip_check.pop()

        monkeypatch.setattr(os, "stat", _transient)
        monkeypatch.setattr(HeldFolder, "is_file", _the_skip_check)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert failed_once
        assert transcriber.received == [b"ana-second"]
        assert transcript.read_text() == "an earlier transcript, edited"
        assert f"a.mp3 ({FOLDERS_NOT_CHECKED})" in html
        assert "1 transcribed, 1 failed" in html

    @_NEEDS_PERMISSIONS
    async def test_a_recording_whose_transcript_is_read_only_is_never_loaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "in").mkdir()
        (tmp_path / "in" / "a.mp3").write_bytes(b"a long recording")
        (tmp_path / "out").mkdir()
        transcript = tmp_path / "out" / "a.txt"
        transcript.write_text("kept as written")
        transcript.chmod(0o444)
        read: list[str] = []
        reading = HeldFolder.read_bytes

        def _recorded(folder: HeldFolder, name: str) -> bytes:
            read.append(name)
            return reading(folder, name)

        monkeypatch.setattr(HeldFolder, "read_bytes", _recorded)
        transcriber = ReadingTranscriber()
        service = BatchTranscriptionService(deepgram_adapter=transcriber)
        try:
            with (
                HeldFolder.open(tmp_path / "in") as held_in,
                HeldFolder.open(tmp_path / "out") as held_out,
            ):
                result = await service.transcribe_batch(held_in, held_out, skip_existing=False)
        finally:
            transcript.chmod(0o644)

        assert read == []
        assert transcriber.received == []
        assert result.value.failed == 1
        assert transcript.read_text() == "kept as written"


class TestAFolderAtTheOutputNameCostsNothing:
    async def test_a_folder_at_the_transcript_name_is_refused_before_the_provider(
        self, tmp_path: Path
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_out" / "a.txt").mkdir(parents=True)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert transcriber.received == [b"ana-second"]
        assert "1 skipped" not in html
        assert "a.mp3 (the transcript could not be written)" in html

    async def test_a_folder_at_the_output_name_is_refused_before_the_compile(
        self, rig: Rig
    ) -> None:
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("ana's a")
        (rig.other_root / "je_in" / "b.txt").write_text("ana's b")
        (rig.other_root / "je_out" / "a_out.md").mkdir(parents=True)

        markup = _markup(await _folder_process(rig, OTHER))

        assert [p for p in rig.prompts() if "ana's a" in p] == []
        assert any("ana's b" in p for p in rig.prompts())
        assert "a.txt (the output could not be written)" in markup


class TestAnOutputFolderThatStopsTakingFilesCostsNothing:
    @pytest.mark.skipif(os.geteuid() == 0, reason="the superuser writes any folder")
    async def test_files_after_je_out_turns_read_only_are_not_compiled(self, rig: Rig) -> None:
        (rig.other_root / "je_in").mkdir()
        for name in ("a.txt", "b.txt"):
            (rig.other_root / "je_in" / name).write_text(f"ana's {name}")
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        echo = rig.llm.generate.side_effect

        async def _first_call_shuts_je_out(**kwargs: object) -> Result[str]:
            result: Result[str] = await echo(**kwargs)
            je_out.chmod(0o500)
            return result

        rig.llm.generate.side_effect = _first_call_shuts_je_out
        try:
            markup = _markup(await _folder_process(rig, OTHER))
        finally:
            je_out.chmod(0o755)

        assert rig.llm.generate.await_count == 1
        assert "b.txt (the output could not be written)" in markup


class TestASkipCountsOnlyInTheHeldFolder:
    async def test_a_transcript_whose_input_folder_moved_is_not_a_skip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rig = _audio_rig(tmp_path, ReadingTranscriber())
        (rig.other_root / "je_in" / "b.mp3").unlink()
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "a.txt").write_text("an earlier transcript")
        looked = HeldFolder.is_file
        moved = False

        def _look_then_move_input(folder: HeldFolder, name: str) -> bool:
            nonlocal moved
            found = looked(folder, name)
            if folder.label == "je_out" and not moved:
                moved = True
                (rig.other_root / "je_in").rename(rig.other_root / "je_in_moved")
            return found

        monkeypatch.setattr(HeldFolder, "is_file", _look_then_move_input)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert moved
        assert "1 skipped" not in html
        assert "a.mp3 (the input folder changed during the run)" in html

    async def test_an_output_folder_that_appeared_holding_a_link_is_refused_before_any_spend(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        je_out = rig.other_root / "je_out"
        (rig.owner_root / "je_out").mkdir()
        made = HeldJournalFolders.je_out

        def _appear_then_make(held: HeldJournalFolders) -> HeldFolder:
            if not je_out.exists():
                je_out.mkdir()
                (je_out / "a.txt").symlink_to(rig.owner_root / "je_out" / "a.txt")
            return made(held)

        monkeypatch.setattr(HeldJournalFolders, "je_out", _appear_then_make)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert "links: a.txt" in html
        assert transcriber.received == []
        assert list((rig.owner_root / "je_out").iterdir()) == []
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(OTHER)

    @_NEEDS_PERMISSIONS
    async def test_a_link_in_an_unlistable_output_folder_is_not_a_transcript(
        self, tmp_path: Path
    ) -> None:
        # je_out writable and searchable but not listable is never scanned for
        # links, so a dangling one named like a transcript must not count as one.
        rig = _audio_rig(tmp_path, ReadingTranscriber())
        (rig.other_root / "je_in" / "b.mp3").unlink()
        je_out = rig.other_root / "je_out"
        je_out.mkdir()
        (je_out / "a.txt").symlink_to(tmp_path / "nowhere.txt")
        je_out.chmod(0o300)
        try:
            html = await _folder_transcribe_mode(rig, "transcribe_only")
        finally:
            je_out.chmod(0o755)

        assert "1 skipped" not in html
        assert not (je_out / "a.txt").is_symlink()
        assert (je_out / "a.txt").read_text() == "ana-first"

    async def test_a_transcript_in_a_moved_output_folder_is_not_a_skip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        (rig.other_root / "je_in" / "b.mp3").unlink()
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "a.txt").write_text("an earlier transcript")
        looked = HeldFolder.is_file
        moved = False

        def _look_then_move(folder: HeldFolder, name: str) -> bool:
            nonlocal moved
            found = looked(folder, name)
            if folder.label == "je_out" and not moved:
                moved = True
                (rig.other_root / "je_out").rename(rig.other_root / "je_out_moved")
            return found

        monkeypatch.setattr(HeldFolder, "is_file", _look_then_move)

        html = await _folder_transcribe_mode(rig, "transcribe_only")

        assert moved
        assert "1 skipped" not in html
        assert "a.mp3 (the output folder changed during the run)" in html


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
    ) -> tuple[Rig, httpx2.Response, ReadingTranscriber]:
        from fasthtml.common import fast_app

        import adapters.inbound.batch_transcription_api as api
        from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token

        transcriber = ReadingTranscriber()
        rig = _audio_rig(tmp_path, transcriber)
        service = rig.services.journal_batch.batch_transcription_service
        user_service = MagicMock()
        user_service.get_user = AsyncMock(return_value=rig.services.user.get_user.return_value)
        real_body = api.read_json_body

        async def _body_then_swap(request: Request) -> dict[str, object]:
            got = await real_body(request)
            if swap is not None:
                swap(rig)
            return got

        monkeypatch.setattr(api, "read_json_body", _body_then_swap)

        def _signed_in(request: object) -> UserUID:
            return OTHER

        monkeypatch.setattr(api, "require_authenticated_user", _signed_in)
        from core.config.intelligence_tier import IntelligenceTier

        app, rt = fast_app(pico=False, default_hdrs=False)
        staging_roots = BatchStagingRoots(
            input_root=tmp_path / "je_inputs",
            output_root=tmp_path / "je_outputs",
            forbidden_roots=(rig.owner_root, rig.other_root.parent),
        )
        api.create_batch_transcription_api_routes(
            rt,
            service,
            rig.services.journal_batch,
            staging_roots=staging_roots,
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

    def test_an_output_folder_linked_during_the_body_wait_is_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            (rig.owner_root / "je_out").mkdir(exist_ok=True)
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        rig, response, transcriber = self._run(tmp_path, monkeypatch, _swap)

        assert list((rig.owner_root / "je_out").iterdir()) == []
        # Held after the body wait, so the run is refused before any spend.
        assert response.status_code == 422
        assert "links: je_out" in response.text
        assert transcriber.received == []

    def test_an_input_folder_linked_during_the_body_wait_is_not_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _, response, transcriber = self._run(tmp_path, monkeypatch, _swap)

        assert OWNER_AUDIO not in transcriber.received
        assert response.status_code == 422
        assert "links: je_in" in response.text

    def test_a_preview_after_the_body_wait_names_none_of_the_owners_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _swap(rig: Rig) -> None:
            (rig.owner_root / "je_in" / "owner-secret-name.mp3").write_bytes(b"x")
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _, response, _ = self._run(tmp_path, monkeypatch, _swap, {"preview_only": True})

        assert "owner-secret-name" not in response.text
        assert response.status_code == 422
        assert "links: je_in" in response.text


# ---------------------------------------------------------------------------
# 4. The staged write's mode
# ---------------------------------------------------------------------------


class TestTheStagedWrite:
    def test_a_private_output_is_never_open_to_others_while_staged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / "memo_out.md"
        target.write_text("first draft")
        target.chmod(0o600)
        widest: list[int] = []
        real_open = os.open

        def _watch(path: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            if flags & os.O_CREAT:
                widest.append(os.fstat(fd).st_mode & 0o777)
            return fd

        monkeypatch.setattr(os, "open", _watch)

        with HeldFolder.open(tmp_path) as folder:
            folder.replace_text("memo_out.md", "second draft")

        assert target.read_text() == "second draft"
        assert widest, "the staging file was observed"
        assert all(mode & 0o077 == 0 for mode in widest), widest

    @pytest.mark.parametrize("as_superuser", [False, True])
    def test_a_read_only_output_is_left_as_it_is(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, as_superuser: bool
    ) -> None:
        target = tmp_path / "memo_out.md"
        target.write_text("kept as written")
        target.chmod(0o444)
        if as_superuser:
            # The superuser's answer: the OS lets it write any file.
            def _may_write_anything(*args: object, **kwargs: object) -> bool:
                return True

            monkeypatch.setattr(os, "access", _may_write_anything)
        try:
            with HeldFolder.open(tmp_path) as folder:
                assert not folder.can_replace("memo_out.md")
                with pytest.raises(PermissionError):
                    folder.replace_text("memo_out.md", "second draft")
        finally:
            target.chmod(0o644)

        assert target.read_text() == "kept as written"
        assert sorted(p.name for p in tmp_path.iterdir()) == ["memo_out.md"]

    def test_an_output_that_cannot_be_looked_at_is_not_replaced(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A stale mount answers the look with ESTALE: the entry may be a
        # read-only file, so it is not taken for an absent one.
        target = tmp_path / "memo_out.md"
        target.write_text("kept as written")
        looking = os.stat

        def _stale(path: str | int | Path, *args: object, **kwargs: object) -> os.stat_result:
            if path == "memo_out.md":
                raise OSError(errno.ESTALE, "Stale file handle", path)
            return looking(path, *args, **kwargs)  # type: ignore[arg-type]

        with HeldFolder.open(tmp_path) as folder:
            monkeypatch.setattr(os, "stat", _stale)
            with pytest.raises(OSError) as raised:
                folder.replace_text("memo_out.md", "second draft")
            monkeypatch.undo()

        assert raised.value.errno == errno.ESTALE
        assert target.read_text() == "kept as written"
        assert sorted(p.name for p in tmp_path.iterdir()) == ["memo_out.md"]

    def test_a_new_output_is_readable_by_the_server_alone(self, tmp_path: Path) -> None:
        with HeldFolder.open(tmp_path) as folder:
            folder.replace_text("memo_out.md", "first draft")

        assert (tmp_path / "memo_out.md").stat().st_mode & 0o777 == 0o600

    def test_a_rewritten_output_keeps_a_wider_mode(self, tmp_path: Path) -> None:
        # Control for the 0600 rule: a rewrite keeps the mode it found.
        target = tmp_path / "memo_out.md"
        target.write_text("first draft")
        target.chmod(0o644)

        with HeldFolder.open(tmp_path) as folder:
            folder.replace_text("memo_out.md", "second draft")

        assert target.read_text() == "second draft"
        assert target.stat().st_mode & 0o777 == 0o644

    def test_a_link_at_the_name_is_replaced_not_written_through(self, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere.md"
        elsewhere.write_text("someone's note")
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "memo_out.md").symlink_to(elsewhere)

        with HeldFolder.open(tmp_path / "out") as folder:
            folder.replace_text("memo_out.md", "ana's words")

        assert elsewhere.read_text() == "someone's note"
        assert not (tmp_path / "out" / "memo_out.md").is_symlink()
        assert (tmp_path / "out" / "memo_out.md").stat().st_mode & 0o777 == 0o600


# ---------------------------------------------------------------------------
# The admin batch-transcribe door is confined to its staging roots
# ---------------------------------------------------------------------------


class TestTheAdminDoorConfinedToStagingRoots:
    async def test_real_staging_folders_and_nested_subdirs_are_read_and_written(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        (in_root / "2026-12").mkdir(parents=True)
        (in_root / "2026-12" / "memo.mp3").write_bytes(b"admin audio")
        roots = BatchStagingRoots(in_root, out_root)
        transcriber = ReadingTranscriber()
        service = BatchTranscriptionService(deepgram_adapter=transcriber)

        held = roots.hold(in_root / "2026-12", out_root / "2026-12")
        assert held.is_ok
        with held.value as (held_in, held_out):
            assert held_out is not None
            result = await service.transcribe_batch(held_in, held_out)
            preview = service.preview(held_in, held_out)

        assert result.is_ok
        assert result.value.succeeded == 1
        assert (out_root / "2026-12" / "memo.txt").read_text() == "admin audio"
        assert result.value.results[0].get("output_path") == str(
            (out_root / "2026-12" / "memo.txt").resolve()
        )
        assert preview.value.total_files == 1
        assert preview.value.already_transcribed == ["memo.mp3"]

    def test_symlinked_subdir_and_symlinked_audio_inside_staging_are_refused(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        in_root.mkdir()
        out_root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.mp3").write_bytes(b"secret audio")
        (in_root / "linked_dir").symlink_to(outside, target_is_directory=True)
        (out_root / "linked_dir").symlink_to(outside, target_is_directory=True)
        roots = BatchStagingRoots(in_root, out_root)

        assert roots.hold(in_root / "linked_dir", out_root).expect_error().category is (
            ErrorCategory.VALIDATION
        )
        assert roots.hold(in_root, out_root / "linked_dir").expect_error().category is (
            ErrorCategory.VALIDATION
        )

        # A symlinked audio entry inside a clean input dir is also refused.
        (in_root / "linked_dir").unlink()
        (in_root / "secret.mp3").symlink_to(outside / "secret.mp3")
        assert roots.hold(in_root, out_root).expect_error().category is ErrorCategory.VALIDATION

    async def test_symlink_at_output_filename_is_replaced_never_written_through(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        in_root.mkdir()
        out_root.mkdir()
        (in_root / "memo.mp3").write_bytes(b"admin audio")
        victim = tmp_path / "victim.txt"
        victim.write_text("untouched")
        (out_root / "memo.txt").symlink_to(victim)
        roots = BatchStagingRoots(in_root, out_root)
        service = BatchTranscriptionService(deepgram_adapter=ReadingTranscriber())

        held = roots.hold(in_root, out_root)
        assert held.is_ok
        with held.value as (held_in, held_out):
            assert held_out is not None
            result = await service.transcribe_batch(held_in, held_out, skip_existing=False)

        assert result.value.succeeded == 1
        assert victim.read_text() == "untouched"
        assert not (out_root / "memo.txt").is_symlink()
        assert (out_root / "memo.txt").read_text() == "admin audio"

    @_NEEDS_PERMISSIONS
    async def test_an_output_folder_it_may_write_but_not_list_takes_the_transcripts(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        (in_root / "memo.mp3").write_bytes(b"admin audio")
        out = tmp_path / "out"
        out.mkdir()
        roots = BatchStagingRoots(in_root, out)
        out.chmod(0o300)  # write and search: transcripts are written by name
        service = BatchTranscriptionService(deepgram_adapter=ReadingTranscriber())
        try:
            held = roots.hold(in_root, out)
            assert held.is_ok
            with held.value as (held_in, held_out):
                assert held_out is not None
                result = await service.transcribe_batch(held_in, held_out)
        finally:
            out.chmod(0o755)

        assert result.value.succeeded == 1
        assert (out / "memo.txt").read_text() == "admin audio"

    @_NEEDS_PERMISSIONS
    async def test_existing_writable_subdir_under_readonly_output_root_works(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        (in_root / "memo.mp3").write_bytes(b"admin audio")
        out_root = tmp_path / "out"
        sub = out_root / "sub"
        sub.mkdir(parents=True)
        roots = BatchStagingRoots(in_root, out_root)
        out_root.chmod(0o500)  # searchable parent, not writable; child IS writable
        service = BatchTranscriptionService(deepgram_adapter=ReadingTranscriber())
        try:
            held = roots.hold(in_root, sub)
            assert held.is_ok
            with held.value as (held_in, held_out):
                assert held_out is not None
                result = await service.transcribe_batch(held_in, held_out)
        finally:
            out_root.chmod(0o755)

        assert result.value.succeeded == 1
        assert (sub / "memo.txt").read_text() == "admin audio"

    def test_an_input_folder_the_server_cannot_open_is_its_own_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "in").mkdir()
        roots = BatchStagingRoots(tmp_path / "in", tmp_path / "out")

        def _out_of_descriptors(*args: object, **kwargs: object) -> HeldFolder:
            raise OSError(errno.EMFILE, "Too many open files")

        monkeypatch.setattr(HeldFolder, "open", _out_of_descriptors)

        held = roots.hold(tmp_path / "in", tmp_path / "out")

        assert held.expect_error().category is ErrorCategory.SYSTEM

    def test_an_input_path_no_folder_can_be_at_is_the_admins_failure(self, tmp_path: Path) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        roots = BatchStagingRoots(in_root, tmp_path / "out")

        held = roots.hold(in_root / ("x" * 300), tmp_path / "out")

        assert held.expect_error().category is ErrorCategory.VALIDATION

    @_NEEDS_PERMISSIONS
    async def test_an_output_folder_it_cannot_write_is_paid_for_nothing(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        (in_root / "memo.mp3").write_bytes(b"admin audio")
        out = tmp_path / "out"
        out.mkdir()
        roots = BatchStagingRoots(in_root, out)
        out.chmod(0o500)  # listed and searched, not written
        transcriber = ReadingTranscriber()
        service = BatchTranscriptionService(deepgram_adapter=transcriber)
        try:
            held = roots.hold(in_root, out)
            assert held.is_ok
            with held.value as (held_in, held_out):
                assert held_out is not None
                result = await service.transcribe_batch(held_in, held_out)
        finally:
            out.chmod(0o755)

        assert transcriber.received == []
        assert result.value.failed == 1

    def test_an_input_path_through_a_file_is_the_admins_failure(self, tmp_path: Path) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        (in_root / "not_a_dir").write_text("a file")
        roots = BatchStagingRoots(in_root, tmp_path / "out")

        held = roots.hold(in_root / "not_a_dir" / "deeper", tmp_path / "out")

        assert held.expect_error().category is ErrorCategory.VALIDATION

    def test_an_output_path_the_os_cannot_name_is_refused_and_holds_nothing_open(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "in"
        out_root = tmp_path / "out"
        in_root.mkdir()
        roots = BatchStagingRoots(in_root, out_root)
        open_before = sum(1 for _ in Path("/proc/self/fd").iterdir())

        held = roots.hold(in_root, out_root / "sub\0x")

        assert held.is_error
        assert "Output directory is not valid" in held.expect_error().message
        assert sum(1 for _ in Path("/proc/self/fd").iterdir()) == open_before

    def test_a_missing_input_folder_is_refused_in_the_words_it_was(self, tmp_path: Path) -> None:
        in_root = tmp_path / "in"
        out_root = tmp_path / "out"
        in_root.mkdir()
        roots = BatchStagingRoots(in_root, out_root)

        held = roots.hold(in_root / "absent", out_root)

        assert held.is_error
        assert "Input directory does not exist" in held.expect_error().message
        assert not out_root.exists()

    def test_dangling_symlink_at_output_root_is_refused_without_mkdir(self, tmp_path: Path) -> None:
        in_root = tmp_path / "in"
        in_root.mkdir()
        out_link = tmp_path / "out"
        target = tmp_path / "never_made"
        out_link.symlink_to(target, target_is_directory=True)
        roots = BatchStagingRoots(in_root, out_link)

        held = roots.hold(in_root, out_link, create_output=True)

        assert held.is_error
        assert not target.exists()

    async def test_mid_run_vault_repoint_onto_staging_fails_remaining_files(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        real_vault = tmp_path / "real_vault"
        vault_link = tmp_path / "vault_link"
        in_root.mkdir()
        out_root.mkdir()
        real_vault.mkdir()
        vault_link.symlink_to(real_vault, target_is_directory=True)
        (in_root / "a.mp3").write_bytes(b"first")
        (in_root / "b.mp3").write_bytes(b"second")

        roots = BatchStagingRoots(in_root, out_root, forbidden_roots=(vault_link,))

        class _RepointingTranscriber(ReadingTranscriber):
            async def transcribe(
                self,
                audio: bytes,
                audio_name: str,
                options: TranscriptionProcessOptions | None = None,
            ) -> Result[TranscriptionResult]:
                res = await super().transcribe(audio, audio_name, options)
                if audio_name == "a.mp3" and vault_link.resolve() == real_vault.resolve():
                    # Repoint vault symlink onto staging output root mid-run.
                    vault_link.unlink()
                    vault_link.symlink_to(out_root, target_is_directory=True)
                return res

        service = BatchTranscriptionService(
            deepgram_adapter=_RepointingTranscriber(), max_concurrent=1
        )
        held = roots.hold(in_root, out_root)
        assert held.is_ok
        with held.value as (held_in, held_out):
            assert held_out is not None
            result = await service.transcribe_batch(held_in, held_out)

        assert result.is_ok
        assert result.value.succeeded == 0
        assert result.value.failed == 2
        assert all(
            err["error"] in (OUTPUT_FOLDER_CHANGED, INPUT_FOLDER_CHANGED)
            for err in result.value.errors
        )
        assert not (out_root / "a.txt").exists()
        assert not (out_root / "b.txt").exists()

    def test_held_folder_mount_id_reads_fdinfo_for_regular_and_search_only_dirs(
        self, tmp_path: Path
    ) -> None:
        d = tmp_path / "dir"
        d.mkdir()
        with (
            HeldFolder.open(d, search_only=False) as regular,
            HeldFolder.open(d, search_only=True) as search_only,
        ):
            assert regular.mount_id > 0
            assert regular.mount_id == search_only.mount_id

    def test_same_filesystem_bind_mount_beneath_staging_is_refused_without_leaking_fds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        (in_root / "mounted").mkdir(parents=True)
        out_root.mkdir()
        roots = BatchStagingRoots(in_root, out_root)
        real_mount_id = held_folder_mod._fd_mount_id
        calls = 0

        def _different_mount_for_child(fd: int) -> int:
            nonlocal calls
            calls += 1
            base = real_mount_id(fd)
            # First call checks child, second checks parent — give them distinct mount IDs.
            return base + 1 if calls % 2 == 1 else base

        monkeypatch.setattr(held_folder_mod, "_fd_mount_id", _different_mount_for_child)
        open_before = sum(1 for _ in Path("/proc/self/fd").iterdir())

        held = roots.hold(in_root / "mounted", out_root)

        assert held.is_error
        assert held.expect_error().category is ErrorCategory.VALIDATION
        assert "mount boundary" in held.expect_error().message
        assert sum(1 for _ in Path("/proc/self/fd").iterdir()) == open_before

    def test_missing_multi_level_output_root_is_created_through_held_ancestor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        in_root = tmp_path / "je_inputs"
        in_root.mkdir()
        out_root = tmp_path / "nested_parent" / "je_outputs"
        vault = tmp_path / "vault"
        vault.mkdir()
        roots = BatchStagingRoots(in_root, out_root, forbidden_roots=(vault,))

        def _forbid_path_mkdir(self: Path, *args: object, **kwargs: object) -> None:
            raise AssertionError(f"Path.mkdir should not be called directly: {self}")

        monkeypatch.setattr(Path, "mkdir", _forbid_path_mkdir)

        held = roots.hold(in_root, out_root, create_output=True)

        assert held.is_ok
        with held.value as (_, held_out):
            assert held_out is not None
        assert out_root.is_dir()

    def test_excessive_nesting_depth_is_refused_before_creating_or_holding(
        self, tmp_path: Path
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        in_root.mkdir()
        roots = BatchStagingRoots(in_root, out_root)
        too_deep_in = in_root.joinpath(*[f"d{i}" for i in range(MAX_STAGING_SUBDIR_DEPTH + 1)])
        too_deep_out = out_root.joinpath(*[f"d{i}" for i in range(MAX_STAGING_SUBDIR_DEPTH + 1)])
        open_before = sum(1 for _ in Path("/proc/self/fd").iterdir())

        res_in = roots.hold(too_deep_in, out_root)
        res_out = roots.hold(in_root, too_deep_out)

        assert res_in.expect_error().category is ErrorCategory.VALIDATION
        assert "maximum nesting depth" in res_in.expect_error().message
        assert res_out.expect_error().category is ErrorCategory.VALIDATION
        assert "maximum nesting depth" in res_out.expect_error().message
        assert not out_root.exists()
        assert sum(1 for _ in Path("/proc/self/fd").iterdir()) == open_before

    def test_input_symlink_scan_io_error_returns_system_result_and_closes_fds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        in_root = tmp_path / "je_inputs"
        out_root = tmp_path / "je_outputs"
        in_root.mkdir()
        roots = BatchStagingRoots(in_root, out_root)

        def _io_error(folder: HeldFolder) -> list[str]:
            raise OSError(errno.EIO, "Input/output error")

        monkeypatch.setattr(HeldFolder, "links", _io_error)
        open_before = sum(1 for _ in Path("/proc/self/fd").iterdir())

        held = roots.hold(in_root, out_root)

        assert held.is_error
        assert held.expect_error().category is ErrorCategory.SYSTEM
        assert "could not be inspected" in held.expect_error().message
        assert not out_root.exists()
        assert sum(1 for _ in Path("/proc/self/fd").iterdir()) == open_before
