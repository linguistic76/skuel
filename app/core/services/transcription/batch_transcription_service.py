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
Both user journal runs and the admin batch-transcribe door hold folders without
following links; the admin door is confined to server-configured staging roots
(``BatchStagingRoots``) disjoint from every vault and curriculum root.

Usage:
    roots = BatchStagingRoots(Path("data/je_inputs"), Path("data/je_outputs"))
    held = roots.hold()
    with held.value as (input_dir, output_dir):
        result = await service.transcribe_batch(input_dir, output_dir)
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

from core.models.enums.transcription_enums import BatchFileStatus
from core.utils.exception_types import FILE_IO_EXCEPTIONS, UNNAMEABLE_PATH_ERRNOS
from core.utils.held_folder import FolderReplacedError, HeldFolder, MountCrossingError
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.vault_roots import (
    DirectoryIdentity,
    holds_by_identity,
    identity_of,
    roots_overlap,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from core.config.unified_config import VaultConfig
    from core.ports.transcription_protocols import TranscriptionPort

logger = get_logger("skuel.services.transcription.batch")

# Audio extensions supported by DeepgramAdapter._get_mimetype()
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm"}
#: Maximum subdirectory depth beneath a batch-transcription staging root.
#: Bounds open descriptors per request and ``still_in_place()`` parent-chain recursion.
MAX_STAGING_SUBDIR_DEPTH = 16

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
def _closing_stack(
    stack: contextlib.ExitStack,
    input_dir: HeldFolder,
    output_dir: HeldFolder | None,
) -> Iterator[tuple[HeldFolder, HeldFolder | None]]:
    with stack:
        yield input_dir, output_dir


def _parse_staging_segments(
    raw: object,
    *,
    configured_root: Path,
    built_at: Path,
    base: Path,
    field_name: str,
    label: str,
) -> Result[tuple[str, ...]]:
    """Validate a requested staging path and return its relative segments inside the root.

    Lexical only — never touches the filesystem and never resolves symlinks.
    ``None`` selects the root itself; any ``..`` component, null byte, empty
    string, non-string, or path outside ``configured_root`` is refused.
    """
    if raw is None:
        return Result.ok(())
    if isinstance(raw, Path):
        raw_str = str(raw)
    elif isinstance(raw, str):
        raw_str = raw
    else:
        return Result.fail(Errors.validation(f"{label} must be a string path", field=field_name))
    if not raw_str.strip():
        return Result.fail(Errors.validation(f"{label} must not be empty", field=field_name))
    if "\x00" in raw_str:
        return Result.fail(Errors.validation(f"{label} is not valid: {raw_str}", field=field_name))
    raw_path = Path(raw_str)
    if ".." in raw_path.parts:
        return Result.fail(
            Errors.validation(
                f"{label} must stay within {configured_root}: {raw_str}",
                field=field_name,
            )
        )
    candidate = raw_path if raw_path.is_absolute() else base / raw_path
    if candidate.is_relative_to(configured_root):
        rel = candidate.relative_to(configured_root)
    elif candidate.is_relative_to(built_at):
        rel = candidate.relative_to(built_at)
    else:
        return Result.fail(
            Errors.validation(
                f"{label} must stay within {configured_root}: {raw_str}",
                field=field_name,
            )
        )
    segments = tuple(part for part in rel.parts if part != ".")
    if len(segments) > MAX_STAGING_SUBDIR_DEPTH:
        return Result.fail(
            Errors.validation(
                f"{label} exceeds maximum nesting depth ({MAX_STAGING_SUBDIR_DEPTH}): {raw_str}",
                field=field_name,
            )
        )
    return Result.ok(segments)


def _make_admitted_check(
    configured_root: Path,
    *,
    built_at: Path,
    expected_identity: DirectoryIdentity,
    forbidden_roots: tuple[Path, ...],
) -> Callable[[], bool]:
    """Return a fail-closed predicate verifying a staging root has not moved or overlapped a vault."""

    def _still_admitted() -> bool:
        try:
            now_landed = configured_root.resolve()
            if now_landed != built_at:
                return False
            now_st = now_landed.stat(follow_symlinks=False)
            if not stat.S_ISDIR(now_st.st_mode) or identity_of(now_st) != expected_identity:
                return False
            return not any(
                roots_overlap(now_landed, forbidden, first_status=now_st)
                for forbidden in forbidden_roots
            )
        except OSError:
            return False

    return _still_admitted


@dataclass(frozen=True)
class BatchStagingRoots:
    """Server-configured directory roots that confine admin batch transcription.

    Both ``input_root`` and ``output_root`` are pinned to their resolved paths
    at construction time and checked against ``forbidden_roots`` (``VAULT_ROOT``,
    ``SKUEL_USER_VAULTS_ROOT``, ``INGESTION_PATH``) both at boot
    (``VaultConfig.validate_roots``) and before every request opens or creates a
    folder. Every child segment inside either root is opened through
    ``HeldFolder.open_child`` (``O_DIRECTORY | O_NOFOLLOW``), so no symlink,
    ``..`` traversal, or post-boot root repointing can escape the staging tree.
    """

    input_root: Path
    output_root: Path
    forbidden_roots: tuple[Path, ...] = ()
    base_dir: Path | None = None
    _base: Path = field(init=False, repr=False)
    _configured_input: Path = field(init=False, repr=False)
    _configured_output: Path = field(init=False, repr=False)
    _input_built_at: Path = field(init=False, repr=False)
    _output_built_at: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        base = self.base_dir if self.base_dir is not None else Path.cwd()
        configured_input = (
            self.input_root if self.input_root.is_absolute() else base / self.input_root
        )
        configured_output = (
            self.output_root if self.output_root.is_absolute() else base / self.output_root
        )
        object.__setattr__(self, "_base", base)
        object.__setattr__(self, "_configured_input", configured_input)
        object.__setattr__(self, "_configured_output", configured_output)
        object.__setattr__(self, "_input_built_at", configured_input.resolve())
        object.__setattr__(self, "_output_built_at", configured_output.resolve())

    @classmethod
    def from_vault_config(cls, vault: VaultConfig) -> BatchStagingRoots:
        """Build confined staging roots from validated ``VaultConfig``.

        ``forbidden_roots`` keeps the configured vault root paths unresolved so
        each runtime ``roots_overlap`` check re-resolves them live and catches
        a vault symlink repointed onto a staging directory after boot.
        """
        vault_path = vault.vault_path
        personal_abs = vault_path if vault_path.is_absolute() else Path.cwd() / vault_path
        return cls(
            input_root=vault.batch_transcribe_input_path,
            output_root=vault.batch_transcribe_output_path,
            forbidden_roots=(
                personal_abs,
                vault.user_vaults_path,
                vault.ingestion_path,
            ),
        )

    def _admit_existing_root(
        self,
        configured_root: Path,
        built_at: Path,
        *,
        label: str,
    ) -> Result[tuple[Path, DirectoryIdentity, Callable[[], bool]]]:
        """Verify an existing staging root still lands at ``built_at`` and overlaps no vault."""
        landed = configured_root.resolve()
        if landed != built_at:
            return Result.fail(
                Errors.system(
                    f"{label} root now lands in {landed}, not {built_at}",
                    operation="hold_staging_folders",
                )
            )
        st = landed.stat(follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(landed))
        for forbidden in self.forbidden_roots:
            if roots_overlap(landed, forbidden, first_status=st):
                return Result.fail(
                    Errors.system(
                        f"{label} root ({landed}) overlaps a vault root",
                        operation="hold_staging_folders",
                    )
                )
        expected_identity = identity_of(st)
        admitted = _make_admitted_check(
            configured_root,
            built_at=built_at,
            expected_identity=expected_identity,
            forbidden_roots=self.forbidden_roots,
        )
        return Result.ok((landed, expected_identity, admitted))

    def _ensure_root_via_held_ancestor(
        self,
        configured_root: Path,
        built_at: Path,
        *,
        field_name: str,
        label: str,
    ) -> Result[None]:
        """Create a missing staging root relative to its deepest held existing ancestor.

        Walks up to the deepest existing ancestor, verifies the target still
        resolves to ``built_at`` without overlapping any vault root and that the
        existing ancestor is neither equal to nor inside any vault root (by path
        or inode), holds that ancestor via ``HeldFolder.open(..., identity=...)``,
        and creates each missing component through ``open_child(..., create=True,
        forbid_mount_crossing=True)`` (``O_DIRECTORY | O_NOFOLLOW``).
        """
        missing: list[str] = []
        ancestor = configured_root
        while not ancestor.exists():
            if ancestor.is_symlink():
                return Result.fail(
                    Errors.validation(
                        f"{label} root traverses a broken symlink: {ancestor}",
                        field=field_name,
                    )
                )
            parent = ancestor.parent
            if parent == ancestor:
                break
            missing.append(ancestor.name)
            ancestor = parent

        if not missing:
            return Result.ok(None)

        if len(missing) > MAX_STAGING_SUBDIR_DEPTH:
            return Result.fail(
                Errors.system(
                    f"{label} root requires too many missing parent directories ({len(missing)})",
                    operation="hold_staging_folders",
                )
            )

        landed_pre = configured_root.resolve()
        if landed_pre != built_at:
            return Result.fail(
                Errors.system(
                    f"{label} root now lands in {landed_pre}, not {built_at}",
                    operation="hold_staging_folders",
                )
            )
        for forbidden in self.forbidden_roots:
            if roots_overlap(landed_pre, forbidden):
                return Result.fail(
                    Errors.system(
                        f"{label} root ({landed_pre}) overlaps a vault root",
                        operation="hold_staging_folders",
                    )
                )

        ancestor_landed = ancestor.resolve()
        ancestor_st = ancestor_landed.stat(follow_symlinks=False)
        if not stat.S_ISDIR(ancestor_st.st_mode):
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(ancestor_landed))

        for forbidden in self.forbidden_roots:
            forbidden_resolved = forbidden.resolve()
            if (
                ancestor_landed == forbidden_resolved
                or ancestor_landed.is_relative_to(forbidden_resolved)
                or holds_by_identity(forbidden, ancestor_landed)
            ):
                return Result.fail(
                    Errors.system(
                        f"{label} ancestor ({ancestor_landed}) is inside a vault root",
                        operation="hold_staging_folders",
                    )
                )

        with contextlib.ExitStack() as create_stack:
            current = create_stack.enter_context(
                HeldFolder.open(
                    ancestor_landed,
                    search_only=True,
                    identity=identity_of(ancestor_st),
                )
            )
            for segment in reversed(missing):
                try:
                    current = create_stack.enter_context(
                        current.open_child(
                            segment,
                            create=True,
                            search_only=True,
                            forbid_mount_crossing=True,
                        )
                    )
                except MountCrossingError:
                    return Result.fail(
                        Errors.system(
                            f"{label} root crosses a mount boundary at {segment}",
                            operation="hold_staging_folders",
                        )
                    )
                except OSError as child_err:
                    if child_err.errno in (errno.ELOOP, errno.ENOTDIR) and current.is_link(segment):
                        return Result.fail(
                            Errors.validation(
                                f"{label} root must not traverse a symlink: {configured_root}",
                                field=field_name,
                            )
                        )
                    raise
        return Result.ok(None)

    def _open_branch(
        self,
        stack: contextlib.ExitStack,
        *,
        configured_root: Path,
        built_at: Path,
        segments: tuple[str, ...],
        display: str,
        field_name: str,
        label: str,
        leaf_search_only: bool,
        create: bool,
        allow_absent: bool,
    ) -> Result[HeldFolder | None]:
        """Open a confined root and walk ``segments`` strictly via ``O_NOFOLLOW`` with no mount crossings."""
        try:
            if create:
                ensured = self._ensure_root_via_held_ancestor(
                    configured_root,
                    built_at,
                    field_name=field_name,
                    label=label,
                )
                if ensured.is_error:
                    return Result.fail(ensured)
            elif allow_absent:
                landed_pre = configured_root.resolve()
                if landed_pre != built_at:
                    return Result.fail(
                        Errors.system(
                            f"{label} root now lands in {landed_pre}, not {built_at}",
                            operation="hold_staging_folders",
                        )
                    )
                if configured_root.is_symlink() and not configured_root.exists():
                    return Result.fail(
                        Errors.validation(
                            f"{label} root is a broken symlink: {configured_root}",
                            field=field_name,
                        )
                    )
                for forbidden in self.forbidden_roots:
                    if roots_overlap(landed_pre, forbidden):
                        return Result.fail(
                            Errors.system(
                                f"{label} root ({landed_pre}) overlaps a vault root",
                                operation="hold_staging_folders",
                            )
                        )

            admitted_result = self._admit_existing_root(configured_root, built_at, label=label)
            if admitted_result.is_error:
                return Result.fail(admitted_result)
            landed, expected_identity, admitted = admitted_result.value

            root_search_only = leaf_search_only or bool(segments)
            current = stack.enter_context(
                HeldFolder.open(
                    landed,
                    search_only=root_search_only,
                    identity=expected_identity,
                    admitted=admitted,
                )
            )
            current_path = landed
            for idx, segment in enumerate(segments):
                is_leaf = idx == len(segments) - 1
                next_search_only = leaf_search_only if is_leaf else True
                next_path = current_path / segment
                try:
                    current = stack.enter_context(
                        current.open_child(
                            segment,
                            create=create,
                            search_only=next_search_only,
                            path=next_path,
                            forbid_mount_crossing=True,
                        )
                    )
                except MountCrossingError:
                    return Result.fail(
                        Errors.validation(
                            f"{label} must not cross a mount boundary: {display}",
                            field=field_name,
                        )
                    )
                except OSError as child_err:
                    if child_err.errno in (errno.ELOOP, errno.ENOTDIR) and current.is_link(segment):
                        return Result.fail(
                            Errors.validation(
                                f"{label} must not traverse a symlink: {display}",
                                field=field_name,
                            )
                        )
                    raise
                child_st = current.status
                for forbidden in self.forbidden_roots:
                    if roots_overlap(next_path, forbidden, first_status=child_st):
                        return Result.fail(
                            Errors.validation(
                                f"{label} overlaps a vault root: {display}",
                                field=field_name,
                            )
                        )
                current_path = next_path
            return Result.ok(current)
        except FileNotFoundError:
            if allow_absent:
                return Result.ok(None)
            return Result.fail(
                Errors.validation(f"{label} does not exist: {display}", field=field_name)
            )
        except NotADirectoryError:
            return Result.fail(
                Errors.validation(f"{label} is not a directory: {display}", field=field_name)
            )
        except ValueError:
            return Result.fail(
                Errors.validation(f"{label} is not valid: {display}", field=field_name)
            )
        except PermissionError as e:
            if field_name == "input_dir":
                return Result.fail(
                    Errors.validation(f"{label} cannot be opened: {display}", field=field_name)
                )
            return Result.fail(
                Errors.system(
                    f"Cannot create output directory: {e}", operation="hold_staging_folders"
                )
            )
        except FolderReplacedError:
            return Result.fail(
                Errors.system(
                    f"{label} changed while being opened", operation="hold_staging_folders"
                )
            )
        except FILE_IO_EXCEPTIONS as e:
            if e.errno in UNNAMEABLE_PATH_ERRNOS:
                return Result.fail(
                    Errors.validation(f"{label} is not valid: {display}", field=field_name)
                )
            if e.errno == errno.ELOOP:
                return Result.fail(
                    Errors.validation(
                        f"{label} must not traverse a symlink: {display}", field=field_name
                    )
                )
            op = "hold_staging_folders"
            verb = "could not be opened" if field_name == "input_dir" else "could not be prepared"
            return Result.fail(Errors.system(f"{label} {verb}: {e}", operation=op))

    def hold(
        self,
        input_dir: object = None,
        output_dir: object = None,
        *,
        create_output: bool = True,
    ) -> Result[contextlib.AbstractContextManager[tuple[HeldFolder, HeldFolder | None]]]:
        """Hold confined input and output folders inside the configured staging roots.

        Validates both requested paths lexically before touching the filesystem,
        holds the input directory first (refusing missing, unsearchable, or
        symlink-containing inputs before creating any output directory), then
        holds the output directory search-only. Any failure closes every open
        descriptor before returning.
        """
        in_segments_res = _parse_staging_segments(
            input_dir,
            configured_root=self._configured_input,
            built_at=self._input_built_at,
            base=self._base,
            field_name="input_dir",
            label="Input directory",
        )
        if in_segments_res.is_error:
            return Result.fail(in_segments_res)

        out_segments_res = _parse_staging_segments(
            output_dir,
            configured_root=self._configured_output,
            built_at=self._output_built_at,
            base=self._base,
            field_name="output_dir",
            label="Output directory",
        )
        if out_segments_res.is_error:
            return Result.fail(out_segments_res)

        input_display = str(self._configured_input) if input_dir is None else str(input_dir)
        output_display = str(self._configured_output) if output_dir is None else str(output_dir)

        stack = contextlib.ExitStack()
        try:
            in_res = self._open_branch(
                stack,
                configured_root=self._configured_input,
                built_at=self._input_built_at,
                segments=in_segments_res.value,
                display=input_display,
                field_name="input_dir",
                label="Input directory",
                leaf_search_only=False,
                create=False,
                allow_absent=False,
            )
            if in_res.is_error or in_res.value is None:
                stack.close()
                return (
                    Result.fail(in_res)
                    if in_res.is_error
                    else Result.fail(
                        Errors.validation(
                            f"Input directory does not exist: {input_display}", field="input_dir"
                        )
                    )
                )
            held_input = in_res.value
            try:
                searchable = held_input.searchable()
                links = held_input.links() if searchable else []
            except FILE_IO_EXCEPTIONS as e:
                stack.close()
                return Result.fail(
                    Errors.system(
                        f"Input directory could not be inspected: {e}",
                        operation="hold_staging_folders",
                    )
                )
            if not searchable:
                stack.close()
                return Result.fail(
                    Errors.validation(
                        f"Input directory cannot be opened: {input_display}", field="input_dir"
                    )
                )
            if links:
                stack.close()
                listed = ", ".join(links)
                return Result.fail(
                    Errors.validation(
                        f"Input directory contains symlinks ({listed}); symlinks are not followed.",
                        field="input_dir",
                    )
                )

            out_res = self._open_branch(
                stack,
                configured_root=self._configured_output,
                built_at=self._output_built_at,
                segments=out_segments_res.value,
                display=output_display,
                field_name="output_dir",
                label="Output directory",
                leaf_search_only=True,
                create=create_output,
                allow_absent=not create_output,
            )
            if out_res.is_error:
                stack.close()
                return Result.fail(out_res)
            held_output = out_res.value
        except BaseException:
            stack.close()
            raise

        return Result.ok(_closing_stack(stack, held_input, held_output))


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
                    audio = await input_dir.read_bytes_in_thread(file_name)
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
    "MAX_STAGING_SUBDIR_DEPTH",
    "OUTPUT_FOLDER_CHANGED",
    "TRANSCRIPT_NOT_WRITTEN",
    "BatchFileInfo",
    "BatchStagingRoots",
    "BatchTranscriptionPreview",
    "BatchTranscriptionResult",
    "BatchTranscriptionService",
]
