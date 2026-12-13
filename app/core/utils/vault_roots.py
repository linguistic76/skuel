"""The one rule for where vault roots may sit relative to each other (ADR-070 Decision 5).

A vault root belongs to one account, so no two registered roots may share a
directory: not the same directory, and neither inside the other. Paths are
compared resolved, so a root reached through a link is judged by where it lands —
a linked ``VAULT_ROOT`` is allowed when its target overlaps nothing — and by file
identity, so a directory mounted at a second path is seen to be one directory.

The one sanctioned overlap is the owner's own seat: ``VAULT_ROOT`` exactly
``{SKUEL_USER_VAULTS_ROOT}/{owner_uid}``, the layout that keeps every personal
vault under one folder. Every door then names the same account for it — the
owner reaches it as the primary vault, and no one else's uid is that segment.

Two readers apply it: the boot check (``VaultConfig.validate_roots``) and
``VaultRegistry.admitted_root`` on every lookup, for the root it is about to
return. The registry hands each check the root's ``stat`` it took once, so every
identity the checks compare is the one directory the registry then admits.
"""

from __future__ import annotations

import os
from pathlib import Path

#: Which directory a path names: its device and inode, wherever it is named.
DirectoryIdentity = tuple[int, int]


def identity_of(status: os.stat_result) -> DirectoryIdentity:
    """The device and inode in ``status``."""
    return (status.st_dev, status.st_ino)


def is_vault_segment(segment: str) -> bool:
    """Whether ``segment`` can name a member vault: one non-hidden path component.

    Guards every ``{user_vaults_root}/{user_uid}`` join: a uid that is empty,
    hidden, ``.``/``..``, absolute or multi-segment never becomes a vault
    directory. (The layout under ``user_vaults_root`` is server-controlled; this
    is defense in depth, not uid sniffing — the segment IS the owner.)
    """
    return bool(segment) and segment == Path(segment).name and not segment.startswith(".")


def roots_overlap(first: Path, second: Path, *, first_status: os.stat_result | None = None) -> bool:
    """Whether two directories are the same or either holds the other.

    Compared resolved, and by file identity too: a directory mounted at a second
    path (a bind mount) is not a link, so only its device and inode show it is
    the same directory — and a root reached through one path sits inside another
    reached through a second when one of its ancestors is that directory. A
    mount of a folder *inside* another vault at a root of its own cannot be seen
    this way, and the registry compares a member with the content and primary
    roots, never with every other member — an operator mounts only storage no
    other vault uses.

    ``first_status``: ``first``'s own ``stat``, taken by the caller at ``first``
    (a path it has resolved, judged as given), used for ``first`` wherever its
    identity is compared.
    """
    a = first if first_status is not None else first.resolve()
    b = second.resolve()
    if a == b or a.is_relative_to(b) or b.is_relative_to(a):
        return True
    return _within(a, b, inner_status=first_status) or _within(b, a, outer_status=first_status)


# A path that is not there holds nothing and is nothing; any other failure to
# read a directory's identity (a permission, an I/O error) is no answer.
_ABSENT = (FileNotFoundError, NotADirectoryError)


def _within(
    inner: Path,
    outer: Path,
    *,
    inner_status: os.stat_result | None = None,
    outer_status: os.stat_result | None = None,
) -> bool:
    """Whether ``inner`` or one of its ancestors is the directory ``outer`` is (same device and inode).

    Fails closed: an identity that cannot be read for any reason but absence
    counts as the same directory, so a root whose ancestry cannot be inspected
    is refused rather than taken for one no other vault uses. A status passed
    in stands for that path's own ``stat``.
    """
    try:
        target = outer_status if outer_status is not None else outer.stat()
    except _ABSENT:
        return False
    except OSError:
        return True
    for candidate in (inner, *inner.parents):
        try:
            status = (
                inner_status
                if inner_status is not None and candidate == inner
                else candidate.stat()
            )
            if os.path.samestat(status, target):
                return True
        except _ABSENT:
            continue
        except OSError:
            return True
    return False


def holds_by_identity(
    outer: Path, inner: Path, *, outer_status: os.stat_result | None = None
) -> bool:
    """Whether ``outer`` is, by device and inode, ``inner`` or one of its ancestors.

    The reverse of a path's nesting: a directory sitting inside the family by
    path can be a second mount of the family, or of a folder above it, and hold
    it. ``outer_status``: ``outer``'s own ``stat``, taken by the caller at
    ``outer`` (a path it has resolved, judged as given).
    """
    judged = outer if outer_status is not None else outer.resolve()
    return _within(inner.resolve(), judged, outer_status=outer_status)


def is_owner_seat(
    personal_root: Path,
    user_vaults_root: Path,
    owner_uid: str,
    *,
    personal_status: os.stat_result | None = None,
) -> bool:
    """Whether ``personal_root`` is exactly ``{user_vaults_root}/{owner_uid}``, resolved.

    Only a uid that is one plain path segment has a seat: an empty or
    multi-segment one would name the family root itself, or a folder elsewhere.
    A seat that is a second mount of the family, or of a folder above it, holds
    every member vault, and is no seat.
    """
    if not is_vault_segment(owner_uid):
        return False
    judged = personal_root if personal_status is not None else personal_root.resolve()
    if judged != user_vaults_root.resolve() / owner_uid:
        return False
    return not holds_by_identity(personal_root, user_vaults_root, outer_status=personal_status)


def personal_roots_overlap(
    personal_root: Path,
    user_vaults_root: Path,
    owner_uid: str,
    *,
    personal_status: os.stat_result | None = None,
) -> bool:
    """Whether ``VAULT_ROOT`` and the member family overlap anywhere but the owner's seat."""
    if is_owner_seat(personal_root, user_vaults_root, owner_uid, personal_status=personal_status):
        return False
    return roots_overlap(personal_root, user_vaults_root, first_status=personal_status)


__all__ = [
    "DirectoryIdentity",
    "holds_by_identity",
    "identity_of",
    "is_owner_seat",
    "is_vault_segment",
    "personal_roots_overlap",
    "roots_overlap",
]
