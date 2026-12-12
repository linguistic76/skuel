"""Unit tests for BatchTranscriptionService over held folders.

Pure filesystem — no Deepgram call. Guards the case-insensitive audio-file
scan (uppercase extensions from phone recorders must be found, #478) and the
transcript write through the held output folder.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from core.services.transcription.batch_transcription_service import BatchTranscriptionService
from core.utils.held_folder import HeldFolder
from core.utils.result_simplified import Result


async def test_preview_finds_mixed_case_audio_extensions(tmp_path: Any) -> None:
    (tmp_path / "VOICE.MP3").write_bytes(b"x")
    (tmp_path / "Interview.WAV").write_bytes(b"y")
    (tmp_path / "clip.mp3").write_bytes(b"z")
    (tmp_path / "notes.txt").write_bytes(b"ignored")  # not audio
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    service = BatchTranscriptionService(deepgram_adapter=MagicMock())
    with HeldFolder.open(tmp_path) as held_in, HeldFolder.open(out_dir) as held_out:
        result = service.preview(held_in, held_out)

    assert result.is_ok
    names = {f.name for f in result.value.files}
    assert names == {"VOICE.MP3", "Interview.WAV", "clip.mp3"}


# ---------------------------------------------------------------------------
# The transcript write: never through a link made while Deepgram answered
# ---------------------------------------------------------------------------


def _deepgram_that(act: Callable[[], None] | None = None) -> MagicMock:
    """A Deepgram stand-in that runs ``act`` while it 'transcribes', then answers."""

    async def _transcribe(audio: bytes, audio_name: str) -> Result[SimpleNamespace]:
        if act is not None:
            act()
        return Result.ok(
            SimpleNamespace(
                transcript_text="spoken words",
                word_count=2,
                confidence_score=0.9,
                duration_seconds=1.0,
            )
        )

    deepgram = MagicMock()
    deepgram.transcribe = AsyncMock(side_effect=_transcribe)
    return deepgram


async def _transcribe_into(tmp_path: Path, act: Callable[[], None] | None = None) -> Path:
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "memo.mp3").write_bytes(b"audio")
    out = tmp_path / "out"
    out.mkdir()
    service = BatchTranscriptionService(deepgram_adapter=_deepgram_that(act))
    with HeldFolder.open(tmp_path / "in") as held_in, HeldFolder.open(out) as held_out:
        result = await service.transcribe_batch(held_in, held_out)
    assert result.is_ok
    return out


async def test_a_transcript_is_written(tmp_path: Path) -> None:
    # Control: nothing swapped, the transcript lands at its name.
    out = await _transcribe_into(tmp_path)

    assert (out / "memo.txt").read_text() == "spoken words"


async def test_a_link_made_at_the_name_mid_run_is_replaced(tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    note.write_text("someone's note")

    def _link_the_name() -> None:
        (tmp_path / "out" / "memo.txt").symlink_to(note)

    out = await _transcribe_into(tmp_path, _link_the_name)

    assert note.read_text() == "someone's note"
    assert not (out / "memo.txt").is_symlink()
    assert (out / "memo.txt").read_text() == "spoken words"


async def test_an_output_folder_swapped_for_a_link_mid_run_is_not_written(
    tmp_path: Path,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def _swap_the_folder() -> None:
        (tmp_path / "out").rename(tmp_path / "out_before")
        (tmp_path / "out").symlink_to(elsewhere, target_is_directory=True)

    await _transcribe_into(tmp_path, _swap_the_folder)

    assert list(elsewhere.iterdir()) == []
