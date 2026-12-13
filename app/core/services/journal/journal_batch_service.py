"""Batch journal processing — the zero-persistence je_in/upload → je_out engine.

The shared pipeline behind ``POST /journals/upload`` (single + multi-file) and
``POST /journals/folder-process``: transcribe audio (Deepgram), compile text
(LLM / FOUNDER DNWF), and land outputs *flat* in the account's own ``je_out/``
folder via the doorway rename formula — ``{stem}.txt`` for raw transcripts,
``{stem}_out.md`` for compiled output.

Zero-persistence (ADR-073): journals store ZERO — no method in this service
touches Neo4j. Outputs are local, user-owned files the user opens in Obsidian
and manually decides what (if anything) enters the vault via the doorway
folders. Filesystem writes are deliberately direct (not VaultBridgePort): the
je_* staging folders are pipeline workspace, not synced vault content.

Each account's je_* folders sit at the root of its own personal vault, found by
``JournalBatchService.folders_for`` through ``VaultRegistry.resolve`` — the one
resolution every personal-vault reader uses (ADR-070 Decision 5): the install
owner's ``VAULT_ROOT``, anyone else's ``{SKUEL_USER_VAULTS_ROOT}/{user_uid}/``,
and only a root that is that account's alone (never a linked member directory,
never one sharing a directory with another vault's root). An
account with no vault directory, or whose vault is reached through the local
agent, has no folders: it uploads one file at a time and the result stays on the
page (ADR-073 amendment 2026-12-12). SKUEL follows no link in the journal
folders: a link carries a read or a write somewhere else — out of the vault to
another account's files, or into a folder the vault sync reads.

A request holds the account's folders open for as long as it runs
(``JournalBatchService.hold`` → ``HeldJournalFolders``, over
``core/utils/held_folder.py``): every list, read and write goes through the
folders opened when the request checked them, never through their names again,
so a folder or file replaced by a link after the check is not followed. The
vault root is admitted by identity: the registry names the directory its checks
judged (device and inode), the request holds the root only when the directory it
opened is that one, and each place check asks the registry again and compares
the directory it admits now with the one held. A file
whose folder changed during the run is counted as failed, in words that say so,
and the run goes on with the rest.

- ``je_in/``  — batch input folder scanned by folder-process
- ``je_out/`` — output staging, excluded from vault sync by the fail-closed
  ``SyncAllowlist`` (never an allowed folder); SKUEL never auto-syncs it
- ``je_raw/`` / ``je_pro/`` — curated example input→output pairs read *off disk
  at processing time* as few-shot style exemplars (ADR-073 §4). ``je_raw``
  stays workshop (never ingested, walled unconditionally). ``je_pro`` is a
  CONDITIONAL doorway (ADR-073 amendment) scoped by the ``je_use:`` enum —
  ``exemplar`` (style only), ``understanding`` (ingested, never style),
  ``both``/absent (default). This loader is the second consumer that must
  respect it (the ingestion gate ``je_pro_skip_reason`` is the first).

Instruction files resolve through the journal instruction-loading home:
``instruction_loader.load_named_instruction``.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Self

from core.constants import PromptInput
from core.models.enums.pipeline import JeUse, ProcessingMode
from core.models.enums.transcription_enums import BatchFileStatus
from core.models.type_hints import UserUID
from core.services.chat import resolve_chat_model
from core.services.journal.instruction_loader import load_named_instruction
from core.services.transcription.batch_transcription_service import (
    AUDIO_NOT_READ,
    FOLDERS_NOT_CHECKED,
    INPUT_FOLDER_CHANGED,
    OUTPUT_FOLDER_CHANGED,
    TRANSCRIPT_NOT_WRITTEN,
)
from core.services.vault.vault_descriptor import VaultKind
from core.utils.exception_types import UNNAMEABLE_PATH_ERRNOS
from core.utils.frontmatter import parse_frontmatter, split_frontmatter
from core.utils.held_folder import FolderReplacedError, HeldFolder
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.text_truncation import truncate_to_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import TracebackType

    from core.services.journal.journal_service import JournalService
    from core.services.llm_caller import UnifiedLLMCaller
    from core.services.transcription.batch_transcription_service import (
        BatchTranscriptionService,
    )
    from core.services.vault.vault_descriptor import VaultRegistry
    from core.utils.vault_roots import DirectoryIdentity

logger = get_logger("skuel.services.journal.batch")

TEXT_EXTENSIONS = {".txt", ".md", ".rst"}
_LLM_MAX_TOKENS = 4000

# The je_out/ doorway rename formula — ``{stem}{suffix}`` (ADR-073 § Residual,
# flat je_out). Both upload doors and the batch engine write through it, and the
# ``transcribe_and_instructions`` tail reads the transcript back by the same
# name, so the two halves live here as one source rather than being re-typed at
# each write site.
TRANSCRIPT_SUFFIX = ".txt"
COMPILED_SUFFIX = "_out.md"

# Availability messages (tier / capability-flag preflights). Both upload doors
# (the single-file route helper and the batch engine below) surface these
# verbatim, so they live here as the one source rather than being re-typed at
# each call site.
TRANSCRIPTION_UNAVAILABLE_MESSAGE = "Transcription service not available (requires INTELLIGENCE_TIER=full and TRANSCRIPTION_ENABLED)"
LLM_UNAVAILABLE_MESSAGE = "LLM service not available (requires INTELLIGENCE_TIER=full)"

# Every door that needs the account's journal folders (a several-file upload, a
# folder run) answers an account without them in these words.
NO_JOURNAL_FOLDERS_MESSAGE = (
    "SKUEL has no journal folders it can write to for your account, so it processes "
    "one uploaded file at a time and shows the result on the page."
)

# The two file names a journal output can carry (``TRANSCRIPT_SUFFIX`` /
# ``COMPILED_SUFFIX``) end in one of these.
_OUTPUT_EXTENSIONS = (".md", ".txt")


def links_in_journal_folders_message(names: list[str]) -> str:
    """The refusal for a run whose folders hold links SKUEL will not follow."""
    listed = ", ".join(names)
    return (
        f"These entries in your journal folders are links: {listed}. SKUEL does not "
        "follow links there; replace each with the file itself and run again."
    )


# Bound token cost of injected exemplars: at most N pairs, each side truncated.
EXEMPLAR_MAX_PAIRS = 3
EXEMPLAR_MAX_CHARS = 2000
# Extra read headroom so a je_pro file's YAML frontmatter block (stripped
# before injection — YAML is consent metadata, not style) doesn't eat into the
# exemplar's content budget.
EXEMPLAR_FRONTMATTER_HEADROOM = 2048


def unknown_mode_message(value: object) -> str:
    """The rejection text for an unrecognised ``processing_mode``.

    Shared so both upload doors reject an unknown mode with identical wording —
    the single-file route rejects it at the form boundary, the batch engine at
    its fail-closed floor.
    """
    return f"Unknown processing mode: {value!r}"


def output_extensions_for(processing_mode: ProcessingMode) -> set[str]:
    """The file extensions a mode actually consumes (and so produces output for).

    ``INSTRUCTIONS_ONLY`` compiles text files; the two audio modes transcribe
    audio. The batch engine applies this split internally (``_run_instructions_batch``
    filters ``TEXT_EXTENSIONS``, ``transcribe_batch`` filters ``AUDIO_EXTENSIONS``);
    the multi-file upload door needs the same answer up front for its stem-collision
    guard, so the mapping lives here rather than being re-decided in the route.
    """
    from core.services.transcription.batch_transcription_service import AUDIO_EXTENSIONS

    if processing_mode == ProcessingMode.INSTRUCTIONS_ONLY:
        return TEXT_EXTENSIONS
    return AUDIO_EXTENSIONS


@dataclass(frozen=True)
class JournalFolders:
    """One account's four journal folders, at the root of its own personal vault.

    Production code gets one only from ``JournalBatchService.folders_for``,
    which hands out a set only when each folder is a real directory of the
    vault (or not made yet) and ``je_out`` can be written. It names the
    folders; a request reads and writes them only through ``HeldJournalFolders``.
    """

    root: Path
    #: The account they belong to: holding them asks the registry again.
    owner: UserUID
    #: Device and inode of the vault root the registry admitted: the one directory a request holds.
    identity: DirectoryIdentity

    @property
    def all(self) -> tuple[Path, Path, Path, Path]:
        """The four folders: ``je_in``, ``je_out``, ``je_raw``, ``je_pro``."""
        return (self.je_in, self.je_out, self.je_raw, self.je_pro)

    def unusable(self) -> list[str]:
        """The folders SKUEL cannot use: a link, a non-directory, an unwritable ``je_out``.

        A folder not made yet is usable — the first write makes it. A folder is
        a real directory of the vault, never a link: a link would carry reads and
        writes somewhere else, inside the vault (an output landing in a synced
        folder) or out of it (another account's files).
        """
        names = [
            folder.name
            for folder in self.all
            if folder.is_symlink() or (folder.exists() and not folder.is_dir())
        ]
        # Creating a file needs write and search permission on its directory.
        writable_at = self.je_out if self.je_out.is_dir() else self.root
        if "je_out" not in names and not os.access(writable_at, os.W_OK | os.X_OK):
            names.append("je_out")
        return names

    @property
    def je_in(self) -> Path:
        """Batch input folder scanned by folder-process."""
        return self.root / "je_in"

    @property
    def je_out(self) -> Path:
        """Flat output folder — never synced, never ingested."""
        return self.root / "je_out"

    @property
    def je_raw(self) -> Path:
        """Raw half of the account's own example pairs."""
        return self.root / "je_raw"

    @property
    def je_pro(self) -> Path:
        """Processed half of the account's own example pairs."""
        return self.root / "je_pro"


#: Why a file of a run was not read or written, in the words its report shows.
OUTPUT_NOT_WRITTEN = "the output could not be written"
FILE_NOT_READ = "the file could not be read (a link or not a file)"
_JOURNAL_FOLDER_NAMES = ("je_in", "je_raw", "je_pro", "je_out")
_REFUSALS = frozenset(
    {
        INPUT_FOLDER_CHANGED,
        OUTPUT_FOLDER_CHANGED,
        OUTPUT_NOT_WRITTEN,
        FILE_NOT_READ,
        AUDIO_NOT_READ,
        FOLDERS_NOT_CHECKED,
        TRANSCRIPT_NOT_WRITTEN,
    }
)


class JournalFoldersChangedError(OSError):
    """The account's vault root, once held, is no longer the one the registry admits."""

    def __init__(self) -> None:
        super().__init__("the journal folders changed during the request")


class OutputFolderChangedError(OSError):
    """The held ``je_out`` was a link, or is no longer the folder at its name."""

    def __init__(self) -> None:
        super().__init__(OUTPUT_FOLDER_CHANGED)


def _why_not_written(error: OSError) -> str:
    """The words a run's report gives for an output it could not write."""
    return (
        OUTPUT_FOLDER_CHANGED if isinstance(error, OutputFolderChangedError) else OUTPUT_NOT_WRITTEN
    )


_INPUT_NOT_FOUND = "Input folder not found: je_in"
# What a folder that is gone, moved, replaced by a link or a file, or shut to
# the server answers when it is opened. Any other failure (no descriptor left,
# an I/O error) is the server's, and is raised as it is.
_FOLDER_UNAVAILABLE_ERRNOS = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EACCES, errno.EPERM}
)
# ENXIO: a socket at the name, which no open reads.
_THE_FOLDERS_ANSWERS = (
    _FOLDER_UNAVAILABLE_ERRNOS | UNNAMEABLE_PATH_ERRNOS | {errno.EROFS, errno.ENXIO}
)


def _is_the_folders_answer(error: OSError) -> bool:
    """Whether ``error`` is the folder's own answer, not a failure of the server's.

    A folder or file that is gone, moved, a link, not what was asked for, shut
    to the server, on a read-only disk or named past what the disk can name,
    or a socket where a file was asked for, answers so; an error SKUEL raises
    itself (a folder changed, a name that is not a file) carries no errno. No
    descriptor left, a full disk or an I/O error is the server's.
    """
    return error.errno is None or error.errno in _THE_FOLDERS_ANSWERS


INPUT_NOT_OPENED = "Input folder could not be opened: je_in"


class HeldJournalFolders:
    """One account's journal folders, held open for one request.

    Made only by ``JournalBatchService.hold``. The vault root is opened as the
    registry names it; each of the four folders is opened inside it without
    following a link, once. A folder that is a link when the request holds it
    is not opened, and is named by ``links_in_the_way``. ``je_out`` is made
    through the held root when the first output is written. ``input`` is the
    folder the run reads: ``je_in``, or a temporary folder of uploads.
    """

    def __init__(
        self,
        folders: JournalFolders,
        input_dir: Path | None,
        admitted: Callable[[], bool] | None = None,
    ) -> None:
        self.folders = folders
        self._stack = contextlib.ExitStack()
        self._held: dict[str, HeldFolder | None] = {}
        self._linked: list[str] = []
        self._unopenable: set[str] = set()
        try:
            # The root is the directory the registry admitted (its links
            # resolved), opened without following a link and only as a way in,
            # and held only when it is the directory the registry checked; it
            # is in place only while the registry still admits it.
            self._root = self._stack.enter_context(
                HeldFolder.open(
                    folders.root, search_only=True, admitted=admitted, identity=folders.identity
                )
            )
            for name in _JOURNAL_FOLDER_NAMES:
                self._held[name] = self._open(name, create=False)
            self.input = (
                self._held["je_in"]
                if input_dir is None
                else self._stack.enter_context(HeldFolder.open(input_dir))
            )
        except BaseException:
            self._stack.close()
            raise

    def _open(self, name: str, *, create: bool) -> HeldFolder | None:
        try:
            return self._stack.enter_context(self._root.open_child(name, create=create))
        except FileNotFoundError:
            return None
        except PermissionError:
            # A je_out the server may write and search but not list is still
            # reached by name, as every output is; the other folders are read
            # by listing them, so for them it is unavailable.
            if name == "je_out":
                try:
                    return self._stack.enter_context(
                        self._root.open_child(name, create=create, search_only=True)
                    )
                except OSError as e:
                    if not _is_the_folders_answer(e):
                        raise
            self._unopenable.add(name)
            return None
        except OSError as e:
            # A link refuses the open (ELOOP, or ENOTDIR for a link to a
            # directory) and is named by ``links_in_the_way``; a folder the
            # server cannot open (not a directory) is unavailable, as if absent,
            # so it does not block a request that does not need it.
            if e.errno not in _FOLDER_UNAVAILABLE_ERRNOS:
                raise
            if self._root.is_link(name):
                if name not in self._linked:
                    self._linked.append(name)
            else:
                self._unopenable.add(name)
            return None

    def close(self) -> None:
        """Close every folder the request held."""
        self._stack.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def root_still_in_place(self) -> bool:
        """Whether the vault root at its path is still the directory that was opened, and still admitted."""
        return self._root.still_in_place()

    @property
    def why_no_input(self) -> str:
        """Why ``input`` is ``None``: ``je_in`` is absent, or could not be opened."""
        return INPUT_NOT_OPENED if "je_in" in self._unopenable else _INPUT_NOT_FOUND

    @property
    def je_raw(self) -> HeldFolder | None:
        """The held ``je_raw``, or ``None`` when it is absent or was a link."""
        return self._held["je_raw"]

    @property
    def je_pro(self) -> HeldFolder | None:
        """The held ``je_pro``, or ``None`` when it is absent or was a link."""
        return self._held["je_pro"]

    @property
    def je_out_if_made(self) -> HeldFolder | None:
        """The held ``je_out`` when it exists; ``None`` before the first output."""
        return self._held["je_out"]

    def je_out(self) -> HeldFolder:
        """The held ``je_out``, made through the held root when absent.

        ``OutputFolderChangedError`` when it was a link when the request held
        it, or became one before it was made, or when it is no longer the
        folder at its name; ``OSError`` when it cannot be made or opened.
        """
        if "je_out" in self._linked:
            raise OutputFolderChangedError
        held = self._held["je_out"]
        if held is None:
            # Made only inside a root still in place: never a folder left in a
            # vault the registry no longer admits.
            if not self._root.still_in_place():
                raise OutputFolderChangedError
            held = self._held["je_out"] = self._open("je_out", create=True)
            if held is None:
                if "je_out" in self._linked:
                    raise OutputFolderChangedError
                raise OSError(OUTPUT_NOT_WRITTEN)
        if not held.still_in_place():
            raise OutputFolderChangedError
        return held

    def refusal_before_a_run(self, *, links_checked: bool = False) -> str | None:
        """Why a run must not start — checked before any quota is spent.

        A link a run would follow (in a ``je_out`` made or found by this check
        too), an input it cannot read, or a ``je_out`` it cannot make, hold or
        create a file in; ``OSError`` for a failure of the server's own (no
        descriptor left, a full disk) on the way; ``None`` when the run may start.
        ``links_checked``: the caller has just refused on ``links_in_the_way``
        itself, so the folders are not scanned twice.
        """
        links = [] if links_checked else self.links_in_the_way()
        if links:
            return links_in_journal_folders_message(links)
        if self.input is None:
            return self.why_no_input
        if not self.input.searchable():
            return INPUT_NOT_OPENED
        if not self.input.still_in_place():
            return f"No file processed: {INPUT_FOLDER_CHANGED}"
        # A je_out absent when the folders were held was not scanned: one that
        # appeared at its name since is scanned now, before any quota is spent.
        scanned_out = self._held["je_out"] is not None
        try:
            je_out = self.je_out()
        except OSError as e:
            if not _is_the_folders_answer(e):
                raise
            return f"No file processed: {_why_not_written(e)}"
        if not scanned_out and je_out.listable:
            links = je_out.links()
            if links:
                return links_in_journal_folders_message(links)
        if not je_out.writable():
            return f"No file processed: {OUTPUT_NOT_WRITTEN}"
        return None

    def links_in_the_way(self) -> list[str]:
        """The links a run would follow: held folders that were links, and links in its input and ``je_out``."""
        found = list(self._linked)
        seen = set(found)
        for folder in (self.input, self._held["je_out"]):
            # A je_out that cannot be listed is not scanned: every output is
            # written by replacing what sits at its name, and every transcript
            # read refuses a link, so a link in it is never followed either way.
            if folder is None or not folder.listable:
                continue
            for name in folder.links():
                if name not in seen:
                    seen.add(name)
                    found.append(name)
        return found


def _with_refusals(message: str, refusals: list[str]) -> str:
    """The run's summary line, naming each file refused because a folder changed."""
    if not refusals:
        return message
    return f"{message}. Not processed: {'; '.join(refusals)}"


@dataclass(frozen=True)
class BatchRunReport:
    """Outcome of a batch run — routes render it as their status fragment.

    ``ok`` maps to the fragment's completed/error pairing; ``message`` is the
    user-facing summary line (counts or the failure reason).
    """

    ok: bool
    message: str


def _build_exemplar_preamble(pairs: list[tuple[str, str]]) -> str:
    """Render exemplar pairs as a labeled few-shot block, or ``""`` if none."""
    if not pairs:
        return ""
    blocks = [
        f"### Example {i} — raw input\n{raw}\n\n### Example {i} — processed output\n{pro}"
        for i, (raw, pro) in enumerate(pairs, start=1)
    ]
    body = "\n\n".join(blocks)
    return (
        "The following are examples of how this user likes a journal processed. "
        "Match their STYLE and structure. Do NOT treat their content as facts about "
        f"the user or carry it into your output.\n\n{body}"
    )


class JournalBatchService:
    """Zero-persistence batch pipeline over each account's own je_* folders.

    The vault registry is required: it is the one place an account's folders are
    found. Every other dependency is optional so the service exists at every
    intelligence tier: a missing transcription service or LLM caller degrades
    each mode to its tier-error message (never a crash).
    """

    def __init__(
        self,
        *,
        vault_registry: VaultRegistry,
        batch_transcription_service: BatchTranscriptionService | None = None,
        llm_caller: UnifiedLLMCaller | None = None,
        journal_service: JournalService | None = None,
    ) -> None:
        self._vault_registry = vault_registry
        self.batch_transcription_service = batch_transcription_service
        self.llm_caller = llm_caller
        self.journal_service = journal_service
        self.logger = logger

    # ------------------------------------------------------------------
    # The account's folders
    # ------------------------------------------------------------------

    def folders_for(self, user_uid: UserUID) -> JournalFolders | None:
        """The account's own journal folders, or ``None`` when SKUEL has none to write to.

        They sit at the root of the account's personal vault as
        ``VaultRegistry.resolve`` finds it. ``None`` when that vault is not a
        directory on this server (no member vault, or an absent ``VAULT_ROOT``),
        when the registry refuses its root (a member directory that is a link, or
        a root sharing a directory with another vault's),
        when one of the four folders is a link or not a directory, or ``je_out``
        cannot be written (``JournalFolders.unusable``), and when the vault is
        reached through the local agent: that root is the server's mirror of
        the device, and the agent never carries ``je_in``/``je_out``/``je_raw``
        across (ADR-075), so a file written to the mirror's ``je_out`` would reach
        no one's Obsidian and nothing would ever remove it. Such an account
        uploads one file at a time and keeps the result on the page.
        """
        folders = self._admitted_folders(user_uid)
        if folders is None:
            return None
        unusable = folders.unusable()
        if unusable:
            self.logger.warning("Journal folders unusable for %s: %s", user_uid, unusable)
            return None
        return folders

    def _admitted_folders(self, user_uid: UserUID) -> JournalFolders | None:
        """The account's folders, at its vault root as the registry admits it now.

        They carry the root's identity, the directory the registry's checks
        judged. ``None`` when the registry refuses the root, when it is not a
        directory on this server, or when it is the ``local_agent`` mirror.
        """
        admitted = self._vault_registry.admit(VaultKind.PERSONAL, user_uid)
        if admitted.is_error:
            return None
        if admitted.value.descriptor.mirror_pull is not None:
            return None
        root = admitted.value.root
        # The directory the registry admitted, its links resolved, and which
        # directory it is: the one a request holds, and must still be when held.
        if root.identity is None:
            return None
        return JournalFolders(root=root.path, owner=user_uid, identity=root.identity)

    @contextlib.contextmanager
    def hold(
        self, folders: JournalFolders, input_dir: Path | None = None
    ) -> Iterator[HeldJournalFolders]:
        """Hold the account's folders open for one request; see ``HeldJournalFolders``.

        The vault root is opened and held only when it is the directory the
        registry admitted (``folders.identity``); the registry is then asked
        again and must admit that same directory now — so a root swapped
        between ``folders_for`` and the open is never held. The four
        folders inside it are held and checked by ``HeldJournalFolders``.
        ``input_dir`` names a run's input outside the vault (a temporary folder
        of uploads); without it the run reads ``je_in``.
        ``JournalFoldersChangedError`` when the root is gone, moved or shut, or
        is no longer the one admitted; any other ``OSError`` (no descriptor
        left, an I/O error) is the server's, raised as it is.
        """
        try:
            held = HeldJournalFolders(
                folders, input_dir, admitted=functools.partial(self._still_admits, folders)
            )
        except FolderReplacedError as e:
            raise JournalFoldersChangedError from e
        except OSError as e:
            if e.errno in _FOLDER_UNAVAILABLE_ERRNOS:
                raise JournalFoldersChangedError from e
            raise
        with held:
            if not held.root_still_in_place():
                raise JournalFoldersChangedError
            yield held

    def _still_admits(self, folders: JournalFolders) -> bool:
        """Whether the registry still admits ``folders``' root, the same directory, as its account's vault.

        The registry's own place check (``VaultRegistry.admitted_root``): its
        checks and one look at the root, no descriptor built.
        """
        now = self._vault_registry.admitted_root(VaultKind.PERSONAL, folders.owner)
        return now is not None and (now.path, now.identity) == (folders.root, folders.identity)

    def open_output(self, user_uid: UserUID, filename: str) -> BinaryIO | None:
        """The output called ``filename`` in the account's own ``je_out/``, open; or ``None``.

        Opened through the held ``je_out``, so its bytes are those of the file
        checked; the caller reads it in parts and closes it. ``None`` alike for a name that is not a plain ``.md``/``.txt``
        file name, a file that is not in the caller's own ``je_out/`` (another
        account's included, or a link), and an account with no folders — one
        answer, so a download cannot tell another account's file from one that
        never existed.
        """
        folders = self.folders_for(user_uid)
        if folders is None:
            return None
        if "/" in filename or "\\" in filename or ".." in filename:
            return None
        if not filename.endswith(_OUTPUT_EXTENSIONS):
            return None
        try:
            with self.hold(folders) as held:
                je_out = held.je_out_if_made
                if je_out is None or not je_out.still_in_place():
                    return None
                return je_out.open_bytes(filename)
        except OSError as e:
            # A miss is one answer whatever its cause; the server's own failure
            # is raised, never passed off as a missing file.
            if _is_the_folders_answer(e):
                return None
            raise

    # ------------------------------------------------------------------
    # Availability (tier preflights)
    # ------------------------------------------------------------------

    @property
    def transcription_available(self) -> bool:
        """Deepgram wired (FULL tier with transcription enabled) — audio modes need it."""
        return self.batch_transcription_service is not None

    @property
    def llm_available(self) -> bool:
        """LLM caller wired (INTELLIGENCE_TIER=full) — compile modes need it."""
        return self.llm_caller is not None

    # ------------------------------------------------------------------
    # Building blocks
    # ------------------------------------------------------------------

    def resolve_instructions(
        self,
        *,
        instruction_content: str,
        instruction_filename: str,
        processing_mode: ProcessingMode,
    ) -> str | None:
        """Resolve the run's instructions: inline content wins over a named file.

        ``TRANSCRIBE_ONLY`` never carries instructions (there is no compile
        step), and an absent filename resolves to ``None`` — the pipeline runs
        uninstructed. File loading (with path containment) lives in
        ``instruction_loader.load_named_instruction``.
        """
        if instruction_content:
            return instruction_content
        if processing_mode == ProcessingMode.TRANSCRIBE_ONLY or not instruction_filename:
            return None
        return load_named_instruction(instruction_filename)

    @staticmethod
    def why_output_not_writable(folders: HeldJournalFolders, stem: str, suffix: str) -> str | None:
        """Why the output ``write_output`` would make cannot be written now, or ``None``.

        Asked before a paid compile, so nothing is paid for output that a moved
        ``je_out``, a read-only file or a folder at the name would refuse.
        """
        try:
            je_out = folders.je_out()
        except OSError as e:
            return _why_not_written(e)
        if not je_out.can_replace(f"{Path(stem).name}{suffix}"):
            return OUTPUT_NOT_WRITTEN
        return None

    def write_output(
        self, folders: HeldJournalFolders, stem: str, suffix: str, content: str
    ) -> str:
        """Write processed content *flat* to the account's ``je_out/`` and return the filename.

        The doorway rename formula is ``{stem}{suffix}`` (``.txt`` for raw
        transcripts, ``_out.md`` for compiled output) — one scheme across every
        entry point. ``Path(stem).name`` strips any path components from an
        untrusted upload filename. The write goes through the held ``je_out``
        and replaces whatever sits at the name (a link included, never written
        through); a new output is readable by the server's OS account only.

        Raises ``OutputFolderChangedError`` when ``je_out`` is no longer the
        folder the request held — before the write, or once it is done (the
        output then sits in the moved folder, not where the account looks) —
        and ``OSError`` when the write fails, leaving nothing at the name.
        """
        filename = f"{Path(stem).name}{suffix}"
        je_out = folders.je_out()
        je_out.replace_text(filename, content)
        # Moved during the write: the output is not where the account looks.
        if not je_out.still_in_place():
            raise OutputFolderChangedError
        return filename

    async def transcribe_upload(self, file_content: bytes, suffix: str) -> Result[str]:
        """Transcribe one uploaded audio payload → transcript text.

        The upload's bytes go to the transcription port as they are; they never
        touch the je_* folders or any file.
        """
        if self.batch_transcription_service is None:
            return Result.fail(
                Errors.business(
                    rule="transcription_service_required",
                    message=TRANSCRIPTION_UNAVAILABLE_MESSAGE,
                )
            )
        return await self.batch_transcription_service.transcribe_one(
            file_content, f"upload{suffix}"
        )

    async def compile_text(
        self,
        text: str,
        instructions: str | None,
        *,
        user_uid: UserUID,
        is_founder: bool,
        folders: HeldJournalFolders | None,
        summon_canon: bool = False,
        summon_vault: bool = False,
    ) -> Result[str]:
        """Compile raw text to processed output — statelessly. Returns ``Result[str]``.

        FOUNDER runs the full DNWF compile (``run_compiled``); everyone else runs
        a single LLM pass over the text with the supplied instructions, shaped by
        the example pairs in ``folders`` (none when ``None``). Neither path
        touches Neo4j. ``summon_canon`` / ``summon_vault`` reach the FOUNDER
        compile only (ungrounded single passes have no stages to infuse).
        """
        if is_founder and self.journal_service is not None:
            return await self.journal_service.run_compiled(
                text, user_uid, summon_canon=summon_canon, summon_vault=summon_vault
            )
        return await self._call_llm_with_instructions(text, instructions, folders)

    async def _call_llm_with_instructions(
        self, text: str, instructions: str | None, folders: HeldJournalFolders | None
    ) -> Result[str]:
        """Call the LLM directly on raw text (no database records).

        When the account's own ``je_raw``/``je_pro`` example pairs are present,
        they are injected as few-shot style exemplars (ADR-073 §4) — read-only,
        zero-persistence. An account without folders gets the no-exemplar prompt.
        """
        if self.llm_caller is None:
            return Result.fail(
                Errors.business(
                    rule="llm_tier_required",
                    message=LLM_UNAVAILABLE_MESSAGE,
                )
            )
        # DNWF batch compile has no picker → the app-safe default via the shared
        # switcher seam (converges with JournalService; no implicit Claude default).
        model = resolve_chat_model(None, self.llm_caller)
        preamble = _build_exemplar_preamble(self._load_exemplars(folders))
        if instructions:
            instructions = truncate_to_budget(instructions, PromptInput.DOCUMENT_MAX_CHARS)
        text = truncate_to_budget(text, PromptInput.DOCUMENT_MAX_CHARS)
        header = "\n\n".join(part for part in (instructions, preamble) if part)
        prompt = f"{header}\n\n---\n\n{text}" if header else text
        try:
            return await self.llm_caller.generate(
                prompt=prompt, model=model, max_tokens=_LLM_MAX_TOKENS
            )
        except Exception as e:  # safety-net: LLM call errors in folder-batch context
            return Result.fail(Errors.integration(service="llm", message=f"LLM failed: {e}"))

    def _load_exemplars(self, folders: HeldJournalFolders | None) -> list[tuple[str, str]]:
        """Read the account's matched ``je_raw``↔``je_pro`` example pairs from disk (ADR-073 §4).

        Only the account's own folders are read: one account's pairs never shape
        another's prompt, through the folders the request holds; a folder that changed
        since it was held, and a file that is a link, are never read. ``folders``
        of ``None`` yields ``[]``.

        Pairs are matched by filename **stem**: a ``je_raw`` text file pairs with
        the ``je_pro`` text file sharing its stem. Unmatched files are skipped.
        The result is bounded to ``EXEMPLAR_MAX_PAIRS`` pairs, each side
        truncated to ``EXEMPLAR_MAX_CHARS``, to keep token cost predictable.

        Read-only and in-memory: nothing is ingested, persisted, or turned into
        an entity. These teach the pipeline *how the user likes journals
        processed* (style), never facts about the user. Missing/empty folders
        yield ``[]`` — the caller degrades to no-exemplar behavior.

        ``je_use`` scoping (ADR-073 amendment): a je_pro file whose frontmatter
        resolves to UNDERSTANDING is never used as a style exemplar; an
        unrecognized ``je_use`` value also skips (garbled scoping intent is
        honored in neither direction — the ingestion gate skips it too). Any
        YAML frontmatter block is stripped before injection: it is consent
        metadata, not processing style.
        """

        def _text_files(directory: HeldFolder) -> dict[str, str]:
            try:
                names = directory.files(TEXT_EXTENSIONS)
            except OSError as e:  # unscannable folder — degrade to no exemplars
                self.logger.warning(f"Skipping journal exemplar folder {directory.label}: {e}")
                return {}
            return {Path(name).stem: name for name in names}

        def _read_exemplar(directory: HeldFolder, name: str) -> tuple[dict[str, Any], str] | None:
            # Read only a bounded prefix — never load an oversized exemplar fully.
            # Frontmatter headroom keeps the stripped body at full budget.
            # UnicodeDecodeError (a UnicodeError, NOT an OSError) must be caught
            # here too, or an undecodable file would abort the whole request
            # instead of being skipped.
            if not directory.still_in_place():
                self.logger.warning(f"Skipping journal exemplar {name!r}: {INPUT_FOLDER_CHANGED}")
                return None
            try:
                raw_text = directory.read_text(
                    name, max_chars=EXEMPLAR_MAX_CHARS + EXEMPLAR_FRONTMATTER_HEADROOM
                )
            except (OSError, UnicodeError) as e:  # unreadable/undecodable/a link — skip it
                self.logger.warning(f"Skipping unreadable journal exemplar {name!r}: {e}")
                return None
            if raw_text.startswith("---") and split_frontmatter(raw_text)[0] is None:
                # An opening fence with no close inside the bounded read: parsing
                # would silently default je_use to BOTH and inject the raw YAML as
                # style (Codex #608) — fail closed, skip the file.
                self.logger.warning(
                    f"Skipping journal exemplar {name!r}: frontmatter does not "
                    "close within the bounded read"
                )
                return None
            parsed = parse_frontmatter(raw_text)
            if parsed.is_error:
                # Same hazard as the unclosed fence above: empty frontmatter
                # defaults je_use to BOTH and injects the raw YAML as style.
                self.logger.warning(
                    f"Skipping journal exemplar {name!r}: {parsed.expect_error().display_message}"
                )
                return None
            frontmatter, body = parsed.value
            return frontmatter, body[:EXEMPLAR_MAX_CHARS]

        if folders is None or folders.je_raw is None or folders.je_pro is None:
            return []
        je_raw, je_pro = folders.je_raw, folders.je_pro
        raw_by_stem = _text_files(je_raw)
        pro_by_stem = _text_files(je_pro)
        pairs: list[tuple[str, str]] = []
        for stem in sorted(raw_by_stem.keys() & pro_by_stem.keys()):
            if len(pairs) >= EXEMPLAR_MAX_PAIRS:
                break
            pro_read = _read_exemplar(je_pro, pro_by_stem[stem])
            if pro_read is None:
                continue
            pro_frontmatter, pro = pro_read
            if JeUse.from_string(pro_frontmatter.get("je_use")) not in (JeUse.BOTH, JeUse.EXEMPLAR):
                continue  # understanding-only (or garbled scoping) — never style
            raw_read = _read_exemplar(je_raw, raw_by_stem[stem])
            if raw_read is None:
                continue
            _, raw = raw_read
            if raw.strip() and pro.strip():
                pairs.append((raw, pro))
        return pairs

    # ------------------------------------------------------------------
    # Batch engine
    # ------------------------------------------------------------------

    async def run_batch(  # skuel-lint: disable=SKUEL005 -- total function: every failure is a user-renderable BatchRunReport line, not an error channel
        self,
        folders: HeldJournalFolders,
        processing_mode: ProcessingMode,
        instructions: str | None,
        *,
        skip_existing: bool = True,
    ) -> BatchRunReport:
        """Run a batch pipeline over every file of the held input → the account's ``je_out/``.

        The shared, zero-persistence engine behind both folder-process (the
        account's ``je_in/``) and multi-file upload (a temp folder of uploads),
        whichever ``folders.input`` holds. Pure filesystem: outputs land in the
        held ``je_out`` via the rename formula, shaped by the account's own
        example pairs; nothing is written to Neo4j. A file whose folder changed
        during the run is counted as failed and named in the report; the run
        goes on with the rest.

        ``skip_existing`` controls transcription reuse: ``True`` (folder-process)
        keeps idempotent rerun semantics — a file whose ``je_out/{stem}.txt``
        already exists is not re-transcribed. ``False`` (uploads) forces fresh
        transcription, since an upload is new content that must not be shadowed
        by a stale same-stem transcript.
        """
        links = folders.links_in_the_way()
        if links:
            return BatchRunReport(ok=False, message=links_in_journal_folders_message(links))

        if processing_mode == ProcessingMode.INSTRUCTIONS_ONLY:
            return await self._run_instructions_batch(folders, instructions)

        if processing_mode not in (
            ProcessingMode.TRANSCRIBE_ONLY,
            ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS,
        ):
            # Fail-closed floor. Unreachable for a ``ProcessingMode``-typed caller
            # (the route parses at the boundary), but a raw-string caller or a
            # future member added without a branch here must still be rejected
            # before any filesystem effect — no je_out/ made, no Deepgram spend.
            return BatchRunReport(ok=False, message=unknown_mode_message(processing_mode))

        return await self._run_transcription_batch(
            folders, processing_mode, instructions, skip_existing=skip_existing
        )

    async def _run_transcription_batch(
        self,
        folders: HeldJournalFolders,
        processing_mode: ProcessingMode,
        instructions: str | None,
        *,
        skip_existing: bool,
    ) -> BatchRunReport:
        """The two audio modes: transcribe, then (t&i) LLM-structure each transcript."""
        if self.batch_transcription_service is None:
            return BatchRunReport(ok=False, message=TRANSCRIPTION_UNAVAILABLE_MESSAGE)
        # Verify the LLM branch BEFORE transcribing: transcription spends Deepgram
        # quota and writes .txt to je_out/, so a missing llm_caller must fail the
        # whole run up front, not after every file is transcribed for nothing.
        if (
            processing_mode == ProcessingMode.TRANSCRIBE_AND_INSTRUCTIONS
            and self.llm_caller is None
        ):
            return BatchRunReport(ok=False, message=LLM_UNAVAILABLE_MESSAGE)
        if folders.input is None:
            return BatchRunReport(ok=False, message=folders.why_no_input)
        try:
            je_out = folders.je_out()
        except OSError as e:
            return BatchRunReport(ok=False, message=f"No file processed: {_why_not_written(e)}")
        # transcribe_and_instructions structures the transcript into ``_out.md``,
        # so the transcript must reflect the CURRENT audio — never reuse a stale
        # ``je_out/{stem}.txt`` from a prior run whose audio was since replaced
        # under the same basename. Force fresh transcription for that mode;
        # transcribe_only may reuse per the caller's ``skip_existing``
        # (folder-process reruns idempotently, uploads are always fresh).
        effective_skip = (
            skip_existing if processing_mode == ProcessingMode.TRANSCRIBE_ONLY else False
        )
        transcribe_result = await self.batch_transcription_service.transcribe_batch(
            folders.input, je_out, skip_existing=effective_skip
        )
        if transcribe_result.is_error:
            return BatchRunReport(ok=False, message=str(transcribe_result.error))
        r = transcribe_result.value

        # No supported audio files at all (e.g. a text/PDF folder under "Transcribe
        # only") is a validation error, not a silent success.
        if r.total_files == 0:
            return BatchRunReport(ok=False, message="No supported audio files found to transcribe")

        refusals = [f"{e['name']} ({e['error']})" for e in r.errors if e.get("error") in _REFUSALS]
        if processing_mode == ProcessingMode.TRANSCRIBE_ONLY:
            msg = (
                f"{r.succeeded} transcribed, {r.failed} failed, {r.skipped} skipped"
                " — results in je_out/"
            )
            is_err = r.failed > 0 and r.succeeded == 0
            return BatchRunReport(ok=not is_err, message=_with_refusals(msg, refusals))

        # transcribe_and_instructions — LLM-structure each freshly-transcribed
        # transcript (LLM availability already verified above). This mode forces
        # skip_existing=False (see above), so every audio file yields a ``success``
        # with a current transcript — no ``skipped`` stems to worry about staleness.
        structurable_stems = sorted(
            {
                Path(res["name"]).stem
                for res in r.results
                if res["status"] == BatchFileStatus.SUCCESS
            }
        )
        llm_ok = 0
        llm_fail = 0
        for stem in structurable_stems:
            transcript_name = f"{stem}{TRANSCRIPT_SUFFIX}"
            if not je_out.still_in_place():
                self.logger.warning(f"Transcript not read for {stem}: {OUTPUT_FOLDER_CHANGED}")
                refusals.append(f"{transcript_name} ({OUTPUT_FOLDER_CHANGED})")
                llm_fail += 1
                continue
            try:
                text = je_out.read_text(transcript_name)
            except OSError, UnicodeError:
                self.logger.warning(f"Transcript not read for {stem}: {FILE_NOT_READ}")
                refusals.append(f"{transcript_name} ({FILE_NOT_READ})")
                llm_fail += 1
                continue
            why_not = self.why_output_not_writable(folders, stem, COMPILED_SUFFIX)
            if why_not is not None:
                refusals.append(f"{stem}{COMPILED_SUFFIX} ({why_not})")
                llm_fail += 1
                continue
            llm_result = await self._call_llm_with_instructions(text, instructions, folders)
            if llm_result.is_error:
                self.logger.error(f"LLM failed for {stem}: {llm_result.error}")
                llm_fail += 1
                continue
            try:
                self.write_output(folders, stem, COMPILED_SUFFIX, llm_result.value)
            except OSError as e:
                self.logger.warning(f"Output not written for {stem}: {e}")
                refusals.append(f"{stem}{COMPILED_SUFFIX} ({_why_not_written(e)})")
                llm_fail += 1
                continue
            llm_ok += 1
        msg = (
            f"{r.succeeded} transcribed, {llm_ok} structured, "
            f"{r.failed + llm_fail} failed — results in je_out/"
        )
        # The deliverable is the structured _out.md; if nothing structured, this is
        # a failure even when raw transcripts were written (match the other branches).
        return BatchRunReport(ok=llm_ok > 0, message=_with_refusals(msg, refusals))

    async def _run_instructions_batch(
        self, folders: HeldJournalFolders, instructions: str | None
    ) -> BatchRunReport:
        """instructions_only: LLM-compile every text file of the held input."""
        if self.llm_caller is None:
            return BatchRunReport(ok=False, message=LLM_UNAVAILABLE_MESSAGE)
        input_dir = folders.input
        if input_dir is None:
            return BatchRunReport(ok=False, message=folders.why_no_input)
        text_files = input_dir.files(TEXT_EXTENSIONS)
        if not text_files:
            return BatchRunReport(ok=False, message="No text files found to process")
        ok = 0
        fail = 0
        refusals: list[str] = []
        for name in text_files:
            if not input_dir.still_in_place():
                self.logger.warning(f"Input not read for {name}: {INPUT_FOLDER_CHANGED}")
                refusals.append(f"{name} ({INPUT_FOLDER_CHANGED})")
                fail += 1
                continue
            try:
                text = input_dir.read_text(name)
            except OSError, UnicodeError:
                self.logger.warning(f"Input not read for {name}: {FILE_NOT_READ}")
                refusals.append(f"{name} ({FILE_NOT_READ})")
                fail += 1
                continue
            # A paid compile only for an output that can still be delivered.
            why_not = self.why_output_not_writable(folders, Path(name).stem, COMPILED_SUFFIX)
            if why_not is not None:
                refusals.append(f"{name} ({why_not})")
                fail += 1
                continue
            llm_result = await self._call_llm_with_instructions(text, instructions, folders)
            if llm_result.is_error:
                self.logger.error(f"LLM failed for {name}: {llm_result.error}")
                fail += 1
                continue
            try:
                self.write_output(folders, Path(name).stem, COMPILED_SUFFIX, llm_result.value)
            except OSError as e:
                self.logger.warning(f"Output not written for {name}: {e}")
                refusals.append(f"{name} ({_why_not_written(e)})")
                fail += 1
                continue
            ok += 1
        msg = f"{ok} processed, {fail} failed — results in je_out/"
        return BatchRunReport(ok=ok > 0, message=_with_refusals(msg, refusals))
