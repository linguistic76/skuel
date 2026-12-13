"""
Batch Transcription Service (Tier 1)
======================================

Audio folder → .txt transcripts. Pure filesystem, no Neo4j.

Processes multiple audio files through Deepgram concurrently with
semaphore-bounded parallelism. Supports preview (dry-run) and
skip-existing logic for idempotent reruns.

Both folders are held open for the whole batch (``core/utils/held_folder.py``):
each audio file is read through the open input folder and handed to the
transcription port as bytes, and each transcript is written through the open
output folder. A folder renamed or replaced by a link during the batch is never
followed; a file whose folder changed is counted as failed in words that say so.
A journal run holds its folders without following any link; the admin door
holds the folders it names as they are named (``hold_named_folders``).

Usage:
    held = hold_named_folders(Path("data/je_inputs"), Path("data/je_outputs"))
    with held.value as (input_dir, output_dir):
        result = await service.transcribe_batch(input_dir, output_dir)
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

from core.models.enums.transcription_enums import BatchFileStatus
from core.utils.exception_types import FILE_IO_EXCEPTIONS, UNNAMEABLE_PATH_ERRNOS
from core.utils.held_folder import HeldFolder
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from core.ports.transcription_protocols import TranscriptionPort

logger = get_logger("skuel.services.transcription.batch")

# Audio extensions supported by DeepgramAdapter._get_mimetype()
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm"}

#: Why a file of a batch was not transcribed, in the words its report shows.
INPUT_FOLDER_CHANGED = "the input folder changed during the run"
OUTPUT_FOLDER_CHANGED = "the output folder changed during the run"
AUDIO_NOT_READ = "the audio file could not be read (a link or not a file)"
TRANSCRIPT_NOT_WRITTEN = "the transcript could not be written"
FOLDERS_NOT_CHECKED = "the server could not check the folders"


def _stem(name: str) -> str:
    return name.rsplit(".", 1)[0] if "." in name[1:] else name


@dataclass(frozen=True)
class BatchFileInfo:
    """Info about a single audio file for preview."""

    name: str
    size_mb: float


@dataclass(frozen=True)
class BatchTranscriptionPreview:
    """Preview of batch transcription — what would happen."""

    files: list[BatchFileInfo]
    total_files: int
    total_size_mb: float
    already_transcribed: list[str]  # filenames with existing .txt in output_dir


class FileTranscribed(TypedDict):
    """One audio file transcribed and its transcript written."""

    name: str
    status: Literal[BatchFileStatus.SUCCESS]
    word_count: int
    confidence: float
    duration_seconds: float
    #: Where the transcript went — only for a folder named by its path (the admin door).
    output_path: NotRequired[str]


class FileSkipped(TypedDict):
    """One audio file whose transcript already existed."""

    name: str
    status: Literal[BatchFileStatus.SKIPPED]


class FileFailed(TypedDict):
    """One audio file not transcribed, and why."""

    name: str
    status: Literal[BatchFileStatus.FAILED]
    error: str


BatchFileOutcome = FileTranscribed | FileSkipped | FileFailed


@dataclass(frozen=True)
class BatchTranscriptionResult:
    """Result of batch transcription run."""

    total_files: int
    succeeded: int
    failed: int
    skipped: int
    results: list[BatchFileOutcome] = field(default_factory=list)
    errors: list[FileFailed] = field(default_factory=list)


@contextlib.contextmanager
def _closing(
    input_dir: HeldFolder, output_dir: HeldFolder | None
) -> Iterator[tuple[HeldFolder, HeldFolder | None]]:
    with input_dir:
        try:
            yield input_dir, output_dir
        finally:
            if output_dir is not None:
                output_dir.close()


def hold_named_folders(
    input_dir: Path, output_dir: Path, *, create_output: bool = True
) -> Result[contextlib.AbstractContextManager[tuple[HeldFolder, HeldFolder | None]]]:
    """Hold two server folders named by an admin, following links as they are named.

    The admin batch-transcribe door may name any server folder, a linked one
    included. ``create_output`` makes a missing output folder (a transcription
    run); without it a missing output folder is ``None`` (a preview). The
    result is a context manager that closes both folders.
    """
    try:
        held_input = HeldFolder.open(input_dir, follow_links=True)
    except FileNotFoundError, NotADirectoryError:
        return Result.fail(
            Errors.validation(f"Input directory does not exist: {input_dir}", field="input_dir")
        )
    except ValueError:  # a path the OS cannot name
        return Result.fail(
            Errors.validation(f"Input directory is not valid: {input_dir}", field="input_dir")
        )
    except PermissionError:  # the folder the admin named, not the server, is at fault
        return Result.fail(
            Errors.validation(f"Input directory cannot be opened: {input_dir}", field="input_dir")
        )
    except FILE_IO_EXCEPTIONS as e:
        if e.errno in UNNAMEABLE_PATH_ERRNOS:
            return Result.fail(
                Errors.validation(f"Input directory is not valid: {input_dir}", field="input_dir")
            )
        return Result.fail(
            Errors.system(
                f"Input directory could not be opened: {e}", operation="hold_named_folders"
            )
        )
    try:
        if create_output:
            output_dir.mkdir(parents=True, exist_ok=True)
        # Transcripts are looked up and written by name, never listed: search
        # and write permission are enough.
        held_output = (
            HeldFolder.open(output_dir, follow_links=True, search_only=True)
            if create_output or output_dir.is_dir()
            else None
        )
    except ValueError:
        held_input.close()
        return Result.fail(
            Errors.validation(f"Output directory is not valid: {output_dir}", field="output_dir")
        )
    except FILE_IO_EXCEPTIONS as e:
        held_input.close()
        if e.errno in UNNAMEABLE_PATH_ERRNOS:
            return Result.fail(
                Errors.validation(
                    f"Output directory is not valid: {output_dir}", field="output_dir"
                )
            )
        return Result.fail(
            Errors.system(f"Cannot create output directory: {e}", operation="transcribe_batch")
        )
    return Result.ok(_closing(held_input, held_output))


class BatchTranscriptionService:
    """
    Batch audio → text transcription via Deepgram.

    Tier 1 of the journals pipeline: produces .txt files from audio.
    No Neo4j involvement — pure filesystem I/O + Deepgram API.

    Concurrency pattern from core/services/ingestion/batch.py.
    """

    def __init__(
        self,
        deepgram_adapter: TranscriptionPort,
        max_concurrent: int = 5,
    ) -> None:
        """
        Initialize batch transcription service.

        Args:
            deepgram_adapter: Transcription port (required; DeepgramAdapter at runtime)
            max_concurrent: Max parallel transcription requests
        """
        if not deepgram_adapter:
            raise ValueError("A transcription port is required (fail-fast)")

        self.deepgram = deepgram_adapter
        self.max_concurrent = max_concurrent
        self.logger = logger

    async def transcribe_one(self, audio: bytes, audio_name: str) -> Result[str]:
        """Transcribe one audio payload and return the transcript text.

        Stateless: calls the transcription port directly and returns the
        transcript in memory — no ``.txt`` write, no Neo4j, no file. Used by
        the single-file upload, which holds the uploaded bytes already. The
        batch/file-write variant lives in :meth:`transcribe_batch`.
        """
        result = await self.deepgram.transcribe(audio, audio_name)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value.transcript_text)

    def preview(
        self,
        input_dir: HeldFolder,
        output_dir: HeldFolder | None,
    ) -> Result[BatchTranscriptionPreview]:
        """
        Preview what a batch transcription would do.

        Lists audio files, sizes, and which already have .txt output.

        Args:
            input_dir: The held folder of audio files
            output_dir: The held folder where .txt files would be written
                (``None`` when it does not exist yet)

        Returns:
            Result[BatchTranscriptionPreview]
        """
        files_info = []
        already_transcribed = []
        total_size = 0.0

        for name in input_dir.files(AUDIO_EXTENSIONS):
            try:
                size_mb = input_dir.size(name) / (1024 * 1024)
            except FILE_IO_EXCEPTIONS:
                continue
            total_size += size_mb
            files_info.append(BatchFileInfo(name=name, size_mb=round(size_mb, 2)))
            if output_dir is not None and output_dir.is_file(f"{_stem(name)}.txt"):
                already_transcribed.append(name)

        return Result.ok(
            BatchTranscriptionPreview(
                files=files_info,
                total_files=len(files_info),
                total_size_mb=round(total_size, 2),
                already_transcribed=already_transcribed,
            )
        )

    async def transcribe_batch(
        self,
        input_dir: HeldFolder,
        output_dir: HeldFolder,
        skip_existing: bool = True,
    ) -> Result[BatchTranscriptionResult]:
        """
        Transcribe all audio files in a held folder to .txt files in another.

        Args:
            input_dir: The held folder of audio files
            output_dir: The held folder for .txt output files
            skip_existing: Skip files that already have .txt output (default True)

        Returns:
            Result[BatchTranscriptionResult]
        """
        audio_files = input_dir.files(AUDIO_EXTENSIONS)
        if not audio_files:
            return Result.ok(
                BatchTranscriptionResult(total_files=0, succeeded=0, failed=0, skipped=0)
            )

        self.logger.info(
            f"Starting batch transcription: {len(audio_files)} files from {input_dir.label}"
        )

        # Concurrent transcription with semaphore
        semaphore = asyncio.Semaphore(self.max_concurrent)
        tasks = [
            self._transcribe_single(name, input_dir, output_dir, semaphore, skip_existing)
            for name in audio_files
        ]
        results = await asyncio.gather(*tasks)

        # Aggregate results
        succeeded = sum(1 for r in results if r["status"] == BatchFileStatus.SUCCESS)
        failed = sum(1 for r in results if r["status"] == BatchFileStatus.FAILED)
        skipped = sum(1 for r in results if r["status"] == BatchFileStatus.SKIPPED)
        errors = [r for r in results if r["status"] == BatchFileStatus.FAILED]

        self.logger.info(
            f"Batch transcription complete: {succeeded} succeeded, {failed} failed, {skipped} skipped"
        )

        return Result.ok(
            BatchTranscriptionResult(
                total_files=len(audio_files),
                succeeded=succeeded,
                failed=failed,
                skipped=skipped,
                results=list(results),
                errors=errors,
            )
        )

    @staticmethod
    def _why_not_deliverable(output_dir: HeldFolder, txt_name: str) -> str | None:
        """Why a transcript called ``txt_name`` could not be written now, or ``None``."""
        if not output_dir.still_in_place():
            return OUTPUT_FOLDER_CHANGED
        if not output_dir.can_replace(txt_name):
            return TRANSCRIPT_NOT_WRITTEN
        return None

    def _failed(self, file_name: str, error_msg: str) -> FileFailed:
        self.logger.error(f"Not transcribed: {file_name}: {error_msg}")
        return {"name": file_name, "status": BatchFileStatus.FAILED, "error": error_msg}

    async def _transcribe_single(
        self,
        file_name: str,
        input_dir: HeldFolder,
        output_dir: HeldFolder,
        semaphore: asyncio.Semaphore,
        skip_existing: bool,
    ) -> BatchFileOutcome:
        """
        Transcribe a single audio file to .txt.

        The audio is read through the held input folder, while that folder is
        still the one at its name, and reaches the port as bytes; the
        transcript is written through the held output folder, while it is
        still the one at its name, replacing whatever sits at the
        transcript's name. Nothing is opened by a path in between.

        Args:
            file_name: The audio file's name in ``input_dir``
            input_dir: The held input folder
            output_dir: The held output folder
            semaphore: Concurrency limiter
            skip_existing: Whether to skip if .txt already exists

        Returns:
            The file's outcome: transcribed, skipped or failed
        """
        txt_name = f"{_stem(file_name)}.txt"

        # Skip if already transcribed
        if skip_existing:
            # Inside the file's own error boundary: a check the server cannot
            # make fails this file, never the batch its siblings are running in.
            try:
                if output_dir.is_file(txt_name):
                    # A transcript in a folder moved since the run held it is
                    # not where the account looks, so it does not count as done.
                    if not input_dir.still_in_place():
                        return self._failed(file_name, INPUT_FOLDER_CHANGED)
                    if not output_dir.still_in_place():
                        return self._failed(file_name, OUTPUT_FOLDER_CHANGED)
                    self.logger.debug(f"Skipping {file_name} (already transcribed)")
                    return {"name": file_name, "status": BatchFileStatus.SKIPPED}
            except OSError as e:
                self.logger.warning(f"Skip check failed for {file_name}: {e}")
                return self._failed(file_name, FOLDERS_NOT_CHECKED)

        async with semaphore:
            self.logger.info(f"Transcribing: {file_name}")

            try:
                if not input_dir.still_in_place():
                    return self._failed(file_name, INPUT_FOLDER_CHANGED)
                # Read, and paid for, only for a transcript that can still be
                # delivered: checked before the recording is loaded, after it
                # for a move during the read, and after the call for one during it.
                refusal = self._why_not_deliverable(output_dir, txt_name)
                if refusal is not None:
                    return self._failed(file_name, refusal)
                try:
                    audio = await asyncio.to_thread(input_dir.read_bytes, file_name)
                except FILE_IO_EXCEPTIONS:
                    return self._failed(file_name, AUDIO_NOT_READ)
                # Moved during the read: the recording is no longer one the
                # account's folder holds, so it is not sent.
                if not input_dir.still_in_place():
                    return self._failed(file_name, INPUT_FOLDER_CHANGED)

                refusal = self._why_not_deliverable(output_dir, txt_name)
                if refusal is not None:
                    return self._failed(file_name, refusal)
                result = await self.deepgram.transcribe(audio, file_name)
                if result.is_error:
                    return self._failed(file_name, str(result.error))
                deepgram_result = result.value

                if not output_dir.still_in_place():
                    return self._failed(file_name, OUTPUT_FOLDER_CHANGED)
                try:
                    output_dir.replace_text(txt_name, deepgram_result.transcript_text)
                except OSError as e:
                    self.logger.warning(f"Transcript not written for {file_name}: {e}")
                    return self._failed(file_name, TRANSCRIPT_NOT_WRITTEN)
                # Moved during the write: the transcript is not where the
                # account looks for it, so it is not reported as written.
                if not output_dir.still_in_place():
                    return self._failed(file_name, OUTPUT_FOLDER_CHANGED)

                self.logger.info(
                    f"Transcribed {file_name}: {deepgram_result.word_count} words, "
                    f"confidence={deepgram_result.confidence_score:.2f}"
                )

                outcome: FileTranscribed = {
                    "name": file_name,
                    "status": BatchFileStatus.SUCCESS,
                    "word_count": deepgram_result.word_count,
                    "confidence": deepgram_result.confidence_score,
                    "duration_seconds": deepgram_result.duration_seconds,
                }
                # A folder named by its path (the admin door's) reports where the
                # transcript went; a journal run names no server path to a member.
                if output_dir.path is not None:
                    outcome["output_path"] = str(output_dir.path / txt_name)
                return outcome

            except Exception as e:  # safety-net: single file failure must not stop batch
                return self._failed(file_name, str(e))


__all__ = [
    "AUDIO_NOT_READ",
    "BatchFileOutcome",
    "FileFailed",
    "FileSkipped",
    "FOLDERS_NOT_CHECKED",
    "FileTranscribed",
    "INPUT_FOLDER_CHANGED",
    "OUTPUT_FOLDER_CHANGED",
    "TRANSCRIPT_NOT_WRITTEN",
    "BatchFileInfo",
    "BatchTranscriptionPreview",
    "BatchTranscriptionResult",
    "BatchTranscriptionService",
    "hold_named_folders",
]
