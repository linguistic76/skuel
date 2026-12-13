"""A folder opened once, whose entries are reached only through the open folder.

``HeldFolder.open(path)`` opens a directory and keeps it open; every list, read
and write after that goes through the open directory (``dir_fd``), never through
its name again. A folder renamed or replaced by a link after it was opened is
not followed: the held folder is still the one that was opened.

Links are never followed: the folder itself is opened with ``O_NOFOLLOW``, no
entry that is a link is listed or read as a file, and every file open uses
``O_NOFOLLOW`` so a link made after a listing is refused at the open.

``open(path, identity=...)`` holds the folder only when the directory opened is
the one named by ``identity`` (its device and inode, as whoever named the path
checked it); any other is closed again and refused (``FolderReplacedError``).
``still_in_place()`` answers whether the folder is still the one at its name, so
a run can report a folder that changed during it instead of writing where the
account will not look.

A read in a worker thread (``read_bytes_in_thread``) goes through the worker's
own copy of the descriptor: a cancelled await does not wait for its thread, and
the request may close the folder meanwhile — its descriptor number free to name
some other file by the time the worker opens through it.

A written file is staged beside its name, created ``0600`` in one call, and moved
onto the name in one directory-entry swap: a link at the name is replaced, never
written through, and no other account on the machine can open the staged text. A
new file stays ``0600``; a rewritten file takes the old file's mode once its text
is whole.

POSIX only (``dir_fd`` / ``O_NOFOLLOW``): the laptop and the droplet are Linux.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import stat
import threading
import uuid
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, BinaryIO, Self

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from types import TracebackType

    from core.utils.vault_roots import DirectoryIdentity

#: The mode a newly written file gets: readable and writable by the server's
#: own OS account only.
NEW_FILE_MODE = 0o600
_ANY_WRITE_BIT = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH

_READ_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
#: A descriptor that names a directory without reading it (Linux ``O_PATH``): it
#: reaches entries by name but cannot list them, so it needs search permission only.
_SEARCH_FLAGS = getattr(os, "O_PATH", os.O_RDONLY) | os.O_CLOEXEC
_STAGE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
#: What a look at a name answers when nothing a read could open is there: no
#: entry, a link that leads nowhere or loops, a name no entry could have.
_NOTHING_AT_THE_NAME = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG})


class FolderReplacedError(OSError):
    """The directory opened at a path is not the one whoever named the path checked."""

    def __init__(self) -> None:
        super().__init__("the folder at this path is not the one that was checked")


class MountCrossingError(OSError):
    """A directory opened beneath another sits on a different mount (including a bind mount)."""


def _fd_mount_id(fd: int) -> int:
    """The Linux mount ID for open descriptor ``fd`` from ``/proc/self/fdinfo/<fd>``.

    A same-filesystem bind mount shares ``st_dev`` with its parent directory but
    carries a distinct ``mnt_id``. Fails closed (``OSError``) if ``mnt_id``
    cannot be read.
    """
    info = Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="ascii")
    for line in info.splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split(":", 1)[1].strip())
    raise OSError(errno.ENOTSUP, "kernel fdinfo did not report mnt_id")


class HeldFolder:
    """An open directory; see the module docstring."""

    def __init__(
        self,
        fd: int,
        *,
        label: str,
        parent: HeldFolder | None = None,
        path: Path | None = None,
        admitted: Callable[[], bool] | None = None,
        listable: bool = True,
    ) -> None:
        self._fd = fd
        self.label = label
        self._parent = parent
        self._path = path
        self._admitted = admitted
        #: Whether its entries can be listed; a search-only folder is reached by name only.
        self.listable = listable

    # ------------------------------------------------------------------
    # Opening and closing
    # ------------------------------------------------------------------

    @classmethod
    def open(
        cls,
        path: Path,
        *,
        search_only: bool = False,
        admitted: Callable[[], bool] | None = None,
        identity: DirectoryIdentity | None = None,
    ) -> HeldFolder:
        """Open the directory at ``path`` without following a link; ``OSError`` otherwise.

        ``search_only`` holds a folder that is only ever a way in — its entries
        are opened by name, never listed — so it needs search permission alone.
        ``admitted`` is asked by ``still_in_place`` too: whether whoever named
        the path would still name this folder. ``identity``: the device and
        inode the opened directory must have — ``FolderReplacedError`` (and
        nothing held) when it is another.
        """
        base = _SEARCH_FLAGS if search_only else _READ_FLAGS
        flags = base | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(path, flags)
        if identity is not None:
            try:
                opened = os.fstat(fd)
            except BaseException:
                os.close(fd)
                raise
            if (opened.st_dev, opened.st_ino) != identity:
                os.close(fd)
                raise FolderReplacedError
        return cls(
            fd,
            label=path.name,
            path=path,
            admitted=admitted,
            listable=not search_only,
        )

    def open_child(
        self,
        name: str,
        *,
        create: bool = False,
        search_only: bool = False,
        path: Path | None = None,
        forbid_mount_crossing: bool = False,
    ) -> HeldFolder:
        """Open the directory ``name`` inside this folder, never following a link.

        With ``create`` a missing directory is made first. ``search_only`` as for
        ``open``. ``path`` optionally records the display path (omitted for
        member journal runs so server paths are never surfaced). With
        ``forbid_mount_crossing`` any child on a different device or Linux mount
        ID (including same-filesystem bind mounts) is closed and rejected with
        ``MountCrossingError``. ``OSError`` when the entry is a link, is not a
        directory, or (without ``create``) is absent.
        """
        _plain_name(name)
        base = _SEARCH_FLAGS if search_only else _READ_FLAGS
        flags = base | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            fd = os.open(name, flags, dir_fd=self._fd)
        except FileNotFoundError:
            if not create:
                raise
            with contextlib.suppress(FileExistsError):
                os.mkdir(name, dir_fd=self._fd)
            fd = os.open(name, flags, dir_fd=self._fd)
        child = HeldFolder(
            fd,
            label=name,
            parent=self,
            path=path,
            listable=not search_only,
        )
        if forbid_mount_crossing:
            try:
                same_mount = (
                    child.identity[0] == self.identity[0] and child.mount_id == self.mount_id
                )
            except BaseException:
                child.close()
                raise
            if not same_mount:
                child.close()
                raise MountCrossingError(errno.EXDEV, "directory crosses a mount boundary", name)
        return child

    def close(self) -> None:
        """Close the folder; it can no longer be used."""
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Where it is
    # ------------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """The path it was opened by; ``None`` for a folder opened inside another."""
        return self._path

    @property
    def identity(self) -> DirectoryIdentity:
        """The device and inode of the directory held."""
        held = os.fstat(self._fd)
        return (held.st_dev, held.st_ino)

    @property
    def status(self) -> os.stat_result:
        """``os.fstat`` of the held directory descriptor."""
        return os.fstat(self._fd)

    @property
    def mount_id(self) -> int:
        """Linux mount ID of the held directory descriptor (distinguishes bind mounts)."""
        return _fd_mount_id(self._fd)

    def still_in_place(self) -> bool:
        """Whether the folder at its name is still the folder that was opened.

        A folder opened inside another is in place only while that one is too:
        a vault root moved away carries its folders with it. A folder opened
        with ``admitted`` is in place only while that still answers yes.
        """
        if self._parent is not None and not self._parent.still_in_place():
            return False
        if self._admitted is not None and not self._admitted():
            return False
        try:
            if self._parent is not None:
                at_name = os.stat(self.label, dir_fd=self._parent._fd, follow_symlinks=False)
            elif self._path is not None:
                at_name = self._path.stat(follow_symlinks=False)
            else:
                return True
        except OSError:
            return False
        held = os.fstat(self._fd)
        return (at_name.st_dev, at_name.st_ino) == (held.st_dev, held.st_ino)

    def searchable(self) -> bool:
        """Whether the server may reach this folder's entries by name (search permission)."""
        return os.access(".", os.X_OK, dir_fd=self._fd)

    def writable(self) -> bool:
        """Whether the server may create a file in this folder (write and search permission)."""
        return os.access(".", os.W_OK | os.X_OK, dir_fd=self._fd)

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------

    def _names(self) -> list[str]:
        # pathlib has no dir_fd: the listing must come from the held descriptor.
        return os.listdir(self._fd)  # noqa: PTH208

    def _entry(self, name: str) -> os.stat_result | None:
        try:
            return os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except OSError:
            return None

    def links(self) -> list[str]:
        """The names of the entries that are links."""
        return sorted(
            name
            for name in self._names()
            if (entry := self._entry(name)) is not None and stat.S_ISLNK(entry.st_mode)
        )

    def files(self, extensions: Iterable[str]) -> list[str]:
        """The regular files with one of ``extensions`` (any case), sorted by name.

        Links are never listed.
        """
        wanted = {extension.lower() for extension in extensions}
        names = []
        for name in self._names():
            if PurePath(name).suffix.lower() not in wanted:
                continue
            entry = self._entry(name)
            if entry is not None and stat.S_ISREG(entry.st_mode):
                names.append(name)
        return sorted(names)

    def is_link(self, name: str) -> bool:
        """Whether the entry ``name`` is a link."""
        _plain_name(name)
        entry = self._entry(name)
        return entry is not None and stat.S_ISLNK(entry.st_mode)

    def exists(self, name: str) -> bool:
        """Whether any entry (including a link) sits at ``name``."""
        _plain_name(name)
        return self._entry(name) is not None

    def is_file(self, name: str) -> bool:
        """Whether ``name`` is a regular file (never a link).

        ``False`` when nothing is at the name (or a link sits there);
        ``OSError`` when the look itself fails (``EIO``, ``ESTALE``): a file
        that may be there is not answered as absent, so a run never replaces a
        transcript it was asked to keep.
        """
        _plain_name(name)
        try:
            entry = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except OSError as e:
            if e.errno in _NOTHING_AT_THE_NAME:
                return False
            raise
        return stat.S_ISREG(entry.st_mode)

    def size(self, name: str) -> int:
        """The size in bytes of the regular file ``name`` (never following a link)."""
        _plain_name(name)
        return os.stat(name, dir_fd=self._fd, follow_symlinks=False).st_size

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def _open_file(self, name: str) -> int:
        _plain_name(name)
        fd = os.open(name, _READ_FLAGS | os.O_NOFOLLOW, dir_fd=self._fd)
        # Closed here unless it is handed on: a failed look at it leaks nothing.
        try:
            is_file = stat.S_ISREG(os.fstat(fd).st_mode)
        except BaseException:
            os.close(fd)
            raise
        if not is_file:
            os.close(fd)
            raise OSError(f"{name} is not a file")
        return fd

    def open_bytes(self, name: str) -> BinaryIO:
        """The file ``name``, open for reading; ``OSError`` as ``read_bytes``.

        The caller closes it; it reads the file that was opened, whatever is put
        at its name after.
        """
        return os.fdopen(self._open_file(name), "rb")

    def read_bytes(self, name: str) -> bytes:
        """The whole of the file ``name``; ``OSError`` for a link, a non-file or no file."""
        with os.fdopen(self._open_file(name), "rb") as handle:
            return handle.read()

    async def read_bytes_in_thread(self, name: str) -> bytes:
        """``read_bytes`` in a worker thread, through the worker's own copy of this folder.

        The copy (``os.dup``, made here on the caller's side while the folder is
        open) is the worker's alone: closing this folder, as a cancelled request
        does without waiting for the thread, leaves the worker reading the
        folder it was handed. The copy is closed once, by the worker when its
        read ends, or here when the await ends before the worker started.
        """
        _plain_name(name)
        copy = _WorkerCopy(self)
        try:
            return await asyncio.to_thread(copy.read_bytes, name)
        finally:
            copy.release_unstarted()

    def read_text(self, name: str, *, max_chars: int | None = None) -> str:
        """The UTF-8 text of the file ``name``, at most ``max_chars`` characters.

        ``OSError`` as ``read_bytes``; ``UnicodeError`` when it is not UTF-8.
        """
        with os.fdopen(self._open_file(name), encoding="utf-8") as handle:
            return handle.read() if max_chars is None else handle.read(max_chars)

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def can_replace(self, name: str) -> bool:
        """Whether a write may put a new file at ``name``.

        Yes when the server may create and rename a file in this folder and the
        name holds nothing, a link (replaced, never written through) or a
        regular file it may write; no for a folder, a name whose entry cannot
        be read, or a file marked read-only (no write bit) — even for a server
        running as the superuser, which the OS lets write anything.
        """
        _plain_name(name)
        if not self.writable():
            return False
        try:
            entry = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if stat.S_ISLNK(entry.st_mode):
            return True
        if not stat.S_ISREG(entry.st_mode) or not entry.st_mode & _ANY_WRITE_BIT:
            return False
        return os.access(name, os.W_OK, dir_fd=self._fd, follow_symlinks=False)

    def replace_text(self, name: str, content: str) -> None:
        """Write ``content`` as the whole text of ``name``; nothing is left behind on failure.

        The staging name is short and independent of ``name``, so any name that
        fits the folder fits the staging file too. A read-only file at ``name``
        is left as it is (``PermissionError``). ``OSError`` when the write fails,
        or when the entry at ``name`` cannot be looked at.
        """
        _plain_name(name)
        # Only an absent name is no file: an entry that cannot be looked at may
        # be a read-only file, so the write stops there.
        try:
            old: os.stat_result | None = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except FileNotFoundError:
            old = None
        if old is not None and stat.S_ISREG(old.st_mode) and not self.can_replace(name):
            raise PermissionError(errno.EACCES, "the file at this name is read-only", name)
        mode = (
            stat.S_IMODE(old.st_mode)
            if old is not None and stat.S_ISREG(old.st_mode)
            else NEW_FILE_MODE
        )
        staged = f".{uuid.uuid4().hex}.tmp"
        fd = os.open(staged, _STAGE_FLAGS, NEW_FILE_MODE, dir_fd=self._fd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fchmod(handle.fileno(), mode)
            os.replace(staged, name, src_dir_fd=self._fd, dst_dir_fd=self._fd)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(staged, dir_fd=self._fd)
            raise


class _WorkerCopy:
    """A copy of a held folder that one worker thread reads through, closed exactly once."""

    def __init__(self, folder: HeldFolder) -> None:
        self._folder = HeldFolder(os.dup(folder._fd), label=folder.label)
        self._lock = threading.Lock()
        self._started = False
        self._released = False

    def read_bytes(self, name: str) -> bytes:
        """In the worker: read through the copy, then close it."""
        with self._lock:
            if self._released:
                # The await ended before this worker started; nothing waits for the bytes.
                raise OSError(errno.ECANCELED, "the read was cancelled before it started")
            self._started = True
        try:
            return self._folder.read_bytes(name)
        finally:
            self._folder.close()

    def release_unstarted(self) -> None:
        """On the caller's side, once the await ends: close the copy if no worker took it."""
        with self._lock:
            if self._started or self._released:
                return
            self._released = True
        self._folder.close()


def _plain_name(name: str) -> None:
    """Refuse a name that is not one entry of the folder."""
    if not name or name in {".", ".."} or "/" in name or "\0" in name:
        raise OSError(f"not a file name: {name!r}")


__all__ = ["NEW_FILE_MODE", "FolderReplacedError", "HeldFolder", "MountCrossingError"]
