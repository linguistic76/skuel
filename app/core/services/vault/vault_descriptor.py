"""
VaultDescriptor + VaultRegistry — ADR-070 multi-vault model
============================================================

One :class:`~core.services.vault.vault_reconciler.VaultReconciler` serves every
vault through a **descriptor** that carries the vault's root, its owning account,
its fail-closed allowlist, its outbound bridge adapter, and whether it supports
the task round-trip. This is what lets a single reconciler code path drive both
the admin **content** vault (curriculum) and a user's **personal** vault instead
of the two divergent sync paths SKUEL used to carry.

Ownership is the vault discriminator: the content vault is owned by a single
admin account (``content_owner_uid``); every personal vault is owned by exactly
one user. Personal roots are **per-user** (ADR-070 Decision 5):

* The **primary** personal vault (``VAULT_ROOT``) is bound to one account at
  compose time (``SKUEL_PERSONAL_VAULT_OWNER``) — its descriptor carries that
  real owner, not a placeholder.
* Every **other** user resolves to their own member vault at
  ``{user_vaults_root}/{user_uid}/``, built on demand by the injected
  ``personal_descriptor_factory`` (per-root allowlist + bridge). A user with no
  vault directory — or whose directory is a link, or shares a directory with
  another vault's root — gets ``Result.fail``, never someone else's vault.

**The "acts-as" ownership model (canonical explanation — ADR-070).**
The content vault account (``content_owner_uid``) is the account the content vault
*acts as* — it is **not** a fictional owner stamped on curriculum. Curriculum
(Ku/PathStep/LP/Exercise) is SHARED-by-type and drops its owner at persist, so
access rights are ``f(EntityType)`` computed at read time, never materialized on
the node. The acts-as account owns the content vault's Group files and holds its
outbound consent flag; a USER_OWNED type in the content vault is refused, never
owned (``vault_policy.content_vault_refusal``).
:meth:`VaultRegistry.resolve_by_path` is the mechanism: it attributes one owner
per vault by *path*, so the same file yields the same owner via any ingest
surface (dashboard, reconciler, watcher, bare script) — and since personal roots
are per-user, that owner is now truly caller-independent: a path in the primary
root belongs to its bound owner, a path in ``user_vaults/{uid}/`` to ``{uid}`` —
and since no two roots share a directory (``core/utils/vault_roots.py``), the
by-path owner of a root is the one :meth:`VaultRegistry.resolve` serves it to.
Anything else that needs to explain this ownership model should point here
rather than restate it.

See: docs/decisions/ADR-070-bidirectional-vault-bridge.md
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from core.models.type_hints import UserUID
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.vault_roots import (
    holds_by_identity,
    is_vault_segment,
    personal_roots_overlap,
    roots_overlap,
)

if TYPE_CHECKING:
    from core.ports.vault_bridge_protocol import VaultBridgePort
    from core.services.ingestion.config import SyncAllowlist
    from core.services.vault.mirror_sync import VaultMirrorPuller

logger = get_logger("skuel.services.vault.registry")


class VaultKind(Enum):
    """The two kinds of vault SKUEL syncs.

    ``CONTENT`` — admin-authored curriculum (Ku/PathStep/LP), SHARED. Owned by a
        single admin account; ingested inbound-only today (the curriculum
        outbound writeback is designed-for but deferred — curriculum YAML has no
        checkbox round-trip).
    ``PERSONAL`` — a user's Obsidian vault (daily notes, knowledge). USER_OWNED
        and fully bidirectional (🆔 task round-trip, ADR-070).
    """

    CONTENT = "content"
    PERSONAL = "personal"


@dataclass(frozen=True)
class VaultDescriptor:
    """Everything the reconciler needs to sync one vault.

    Attributes:
        kind: Which :class:`VaultKind` this describes.
        root: Absolute vault root directory.
        owner_uid: The account the vault's entries are attributed to (inbound
            ingest ``user_uid``) and whose ``vault_write_consent`` gates outbound.
        allowlist: Fail-closed folder wall scoped to this vault's own root.
        bridge: Outbound write adapter (``FilesystemVaultAdapter`` on the
            filesystem transport; ``LocalAgentVaultAdapter`` on ``local_agent``),
            bound to this vault's root.
        supports_task_round_trip: Whether outbound (🆔 injection + done-date
            writeback) runs. ``False`` for the content vault (structural no-op
            until curriculum writeback is built).
        mirror_pull: The transport dimension (ADR-075 Decision 6). ``None`` =
            filesystem transport (``root`` IS the vault). Set = ``local_agent``
            transport: ``root`` is the server-side staging mirror and this
            puller refreshes it from the user's agent before ingest. Capability
            over ``isinstance`` sniffing (SKUEL011).
    """

    kind: VaultKind
    root: Path
    owner_uid: UserUID
    allowlist: SyncAllowlist
    bridge: VaultBridgePort
    supports_task_round_trip: bool
    mirror_pull: VaultMirrorPuller | None = None


# Builds a PERSONAL descriptor for one user's member vault (allowlist + bridge
# bound to that root). Injected from composition — the bridge is an adapter, so
# the registry itself must stay adapter-free (SKUEL022).
PersonalDescriptorFactory = Callable[[UserUID, Path], VaultDescriptor]


class VaultRegistry:
    """Resolves a :class:`VaultDescriptor` for a ``(kind, acting_user)`` pair.

    Holds one global ``CONTENT`` descriptor, one **primary** ``PERSONAL``
    descriptor (``VAULT_ROOT``, bound to its real owner at compose time), and a
    **member-vault family** rooted at ``user_vaults_root``: any other user's
    personal vault lives at ``{user_vaults_root}/{user_uid}/`` and its descriptor
    is built on demand by ``personal_descriptor_factory``. Resolution never hands
    one user another user's vault (ADR-070 Decision 5): a vault root belongs to
    one account, so :meth:`resolve` serves no root that is a linked member
    directory or shares a directory with another registered root.
    """

    def __init__(
        self,
        *,
        content: VaultDescriptor | None,
        personal: VaultDescriptor | None,
        user_vaults_root: Path | None = None,
        personal_descriptor_factory: PersonalDescriptorFactory | None = None,
    ) -> None:
        # ``personal`` is the primary personal vault, owner-bound at compose
        # time. ``user_vaults_root`` + factory enable the per-user member
        # family; they come as a pair (a root without a way to build a
        # descriptor for it — or vice versa — is a wiring bug, fail fast).
        if (user_vaults_root is None) != (personal_descriptor_factory is None):
            raise ValueError(
                "user_vaults_root and personal_descriptor_factory must be provided together"
            )
        self._content = content
        self._personal = personal
        self._user_vaults_root = user_vaults_root
        self._factory = personal_descriptor_factory
        # Where the two composed roots landed when their descriptors were built —
        # the directory each wall was resolved to then: the descriptor's wall,
        # bridge and mirror are bound to it, so a root that later lands
        # elsewhere (a re-pointed link) is not that vault any more.
        self._content_target = content.allowlist.governed_root if content is not None else None
        self._personal_target = personal.allowlist.governed_root if personal is not None else None

    def resolve(self, kind: VaultKind, acting_user_uid: UserUID) -> Result[VaultDescriptor]:
        """Return the descriptor for ``kind`` as seen by ``acting_user_uid``.

        ``CONTENT`` returns the singleton content descriptor (owner is the fixed
        admin account; ``acting_user_uid`` is ignored). ``PERSONAL`` returns the
        primary descriptor when the acting user IS its bound owner; any other
        user resolves to their own ``{user_vaults_root}/{user_uid}/`` member
        vault — or ``Result.fail`` when that directory does not exist. No code
        path serves a personal vault to a non-owner.

        A vault root belongs to one account, checked here on every lookup so a
        link or a move made after boot is caught too: a member directory that is
        a link is no vault, and a root that shares a directory with another
        registered root (``core/utils/vault_roots.py`` — the rule the boot check
        applies) is no vault either, nor is a composed root (content, primary)
        that no longer lands where its descriptor was built. A refused root
        answers exactly as a missing one; the log names the path, for the
        operator. Every vault door —
        journals, sync, preview, describe, the ``local_agent`` mirror — gets its
        root here, so none can reach a directory another account's root reaches.
        """
        if kind is VaultKind.CONTENT:
            if self._content is not None and self._admits(self._content.root, kind):
                return Result.ok(self._content)
            return Result.fail(Errors.not_found(resource="content vault", identifier="content"))

        if self._personal is not None and acting_user_uid == self._personal.owner_uid:
            if self._admits(self._personal.root, kind, primary=True):
                return Result.ok(self._personal)
        else:
            member = self._member_vault_root(acting_user_uid)
            if (
                member is not None
                and self._factory is not None
                and member.is_dir()
                and self._admits(member, kind)
            ):
                return Result.ok(self._factory(acting_user_uid, member))

        # No vault directory exists, no family is wired, or the root is refused:
        # this user has no personal vault. Fail — never fall through to someone
        # else's root.
        return Result.fail(
            Errors.not_found(resource="personal vault", identifier=str(acting_user_uid))
        )

    def _admits(self, root: Path, kind: VaultKind, *, primary: bool = False) -> bool:
        """Whether ``root`` belongs to one account, so the vault it holds may be served.

        Refused, with a warning naming the path: a member directory that is a
        link (it lands in some other folder), and a root that overlaps another
        registered root — the content vault, the primary personal vault, or the
        member family (the primary's one sanctioned overlap is the owner's own
        seat, ``{user_vaults_root}/{owner_uid}``).
        """
        refusal = self._refusal(root, kind, primary=primary)
        if refusal is not None:
            logger.warning("Vault root refused — it is no vault for anyone: %s %s", root, refusal)
        return refusal is None

    def _refusal(self, root: Path, kind: VaultKind, *, primary: bool) -> str | None:
        """Why ``root`` is refused, or ``None`` when it shares a directory with no other root.

        Each root is held against every other registered root: the content root
        against the primary and the member family; the primary against the
        content root and the family (sparing the owner's seat); a member against
        the content root and the primary — it sits inside the family by
        construction, and must not be a link out of it, nor a second mount of
        the family or a folder above it (which would hold every member). A composed root (the
        content root, the primary) must also still land where it did when its
        descriptor was built: that descriptor's wall, bridge and mirror serve
        that directory and no other.
        """
        content = self._content.root if self._content is not None else None
        personal = self._personal.root if self._personal is not None else None
        family = self._user_vaults_root
        built_at = (
            self._content_target
            if kind is VaultKind.CONTENT
            else self._personal_target
            if primary
            else None
        )
        if built_at is not None and root.resolve() != built_at:
            return f"now lands in {root.resolve()}, not {built_at} where it was composed"
        if kind is VaultKind.CONTENT:
            others = [("the primary personal vault", personal), ("the member vaults", family)]
        elif primary:
            others = [("the content vault", content)]
            if family is not None and self._personal is not None:
                owner = str(self._personal.owner_uid)
                if personal_roots_overlap(root, family, owner):
                    return f"overlaps the member vaults ({family.resolve()})"
        else:
            if root.is_symlink():
                return f"is a link (to {root.resolve()})"
            if family is not None and holds_by_identity(root, family):
                return f"is a second mount of the member vaults ({family.resolve()}) or a folder above them"
            others = [("the content vault", content), ("the primary personal vault", personal)]
        for name, other in others:
            if other is not None and roots_overlap(root, other):
                return f"overlaps {name} ({other.resolve()})"
        return None

    def _member_vault_root(self, user_uid: UserUID) -> Path | None:
        """``{user_vaults_root}/{user_uid}`` when the family is wired and the UID is joinable."""
        if self._user_vaults_root is None:
            return None
        segment = str(user_uid)
        if not is_vault_segment(segment):
            return None
        return self._user_vaults_root.resolve() / segment

    def resolve_by_path(self, path: Path, acting_user_uid: UserUID) -> Result[VaultDescriptor]:
        """Return the descriptor that governs a target file/dir ``path``.

        This is the by-path counterpart to :meth:`resolve` (which is by-kind).
        The ingestion service uses this so the *owner* attributed to what it
        ingests is a function of the vault the file lives in — not of the
        caller's identity, whichever door (the reconciler, a script, a test)
        the call came through. Access rights thus become surface-independent.
        ``acting_user_uid`` is accepted for signature symmetry but never decides
        ownership: every personal root carries its own bound owner.

        Precedence is fail-safe:

        1. **Primary personal root wins for any in-root path**, attributed to its
           bound owner. A content root nested inside it (the old **combined
           vault**) would therefore be read as that user's files — and a personal
           vault holds no curriculum (ADR-070 Decision 11) — so compose refuses that layout at
           boot (``VaultConfig.validate_roots``), and so it refuses a member family
           inside the primary root, or the primary inside a member vault (only the
           owner's own seat, ``{user_vaults_root}/{owner_uid}``, is both).
        2. **Member vault family.** A path under ``{user_vaults_root}/{uid}/`` is
           owned by ``{uid}`` — the directory the file lives in, never the caller.
           (``user_vaults_root`` itself, hidden entries, and non-directories fall
           through: they belong to no user's vault.)
        3. **Content root.** Owned by the fixed content admin (curriculum is
           SHARED-by-type and drops its owner anyway; any USER_OWNED stray gets
           the content acts-as owner, consistently).
        4. **Neither root → content default.** Arbitrary dirs (e.g. an admin
           staging path outside every vault) resolve to the content/SHARED
           acts-as descriptor — never a random user's USER_OWNED descriptor.

        Accepts a file or a directory path; containment (``is_relative_to``)
        handles both. If no descriptor can govern the path (minimal composes),
        returns ``Result.fail`` so the caller falls back to its default owner.
        """
        resolved = path.resolve()

        if self._personal is not None:
            personal_root = self._personal.root.resolve()
            if resolved == personal_root or resolved.is_relative_to(personal_root):
                return Result.ok(self._personal)

        member = self._member_descriptor_for_path(resolved)
        if member is not None:
            return Result.ok(member)

        if self._content is not None:
            # In-content path, or a path under no root: content/SHARED acts-as
            # is the safe default — never a random user's USER_OWNED descriptor.
            return Result.ok(self._content)

        return Result.fail(Errors.not_found(resource="vault for path", identifier=str(resolved)))

    def _member_descriptor_for_path(self, resolved: Path) -> VaultDescriptor | None:
        """The member-vault descriptor governing ``resolved``, if any.

        Only a path *strictly inside* an existing, non-hidden member directory
        qualifies; ``user_vaults_root`` itself and direct stray files under it
        belong to no user's vault. The path arrives resolved, so a linked member
        directory never reaches here — its target governs. A member directory
        :meth:`resolve` refuses for another reason (a second mount of another
        root) still yields its member's descriptor here: a refusal that
        ingestion carries as a hard failure is filed, not built.
        """
        if self._user_vaults_root is None or self._factory is None:
            return None
        family_root = self._user_vaults_root.resolve()
        if resolved == family_root or not resolved.is_relative_to(family_root):
            return None
        segment = resolved.relative_to(family_root).parts[0]
        member_root = family_root / segment
        if not is_vault_segment(segment) or not member_root.is_dir():
            return None
        return self._factory(UserUID(segment), member_root)

    def nested_vault_roots(self, directory: Path) -> list[Path]:
        """Registered vault roots that sit *strictly below* ``directory``.

        A directory scan is only sound when it belongs to a single vault: the
        governing descriptor (from :meth:`resolve_by_path`) attributes one owner
        and one wall to the whole batch. If another vault's root is nested under
        the scanned directory, the scan can sweep that entire vault too. This is
        the raw containment primitive; :meth:`conflicting_nested_roots` layers the
        owner-uniformity judgement on top (a nested root is only a problem when it
        resolves to a *different* vault kind than the directory).

        Member vaults count: when ``directory`` contains the user-vaults root
        (or IS it), every existing member directory is a nested personal root —
        a scan of that ancestor would sweep multiple users' vaults.

        A member directory that is a link is listed: it is no member's vault,
        but a scan through it would sweep the vault it names.

        Sibling roots (the split-root config) and coincident roots (refused at
        boot, ``VaultConfig.validate_roots``, and by :meth:`resolve`) are *not*
        strict descendants, so neither trips this — only a scan of a genuine
        ancestor directory does.
        """
        resolved = directory.resolve()
        nested: list[Path] = []
        for descriptor in (self._content, self._personal):
            if descriptor is None:
                continue
            root = descriptor.root.resolve()
            if root != resolved and root.is_relative_to(resolved):
                nested.append(root)
        # Member vaults are direct children of the family root, so they can sit
        # strictly below ``directory`` only when it IS the family root or an
        # ancestor of it — enumerate the O(users) family only then, never on a
        # scan inside one member vault (every personal sync).
        if self._user_vaults_root is not None:
            family_root = self._user_vaults_root.resolve()
            if resolved == family_root or family_root.is_relative_to(resolved):
                for member_root in self._member_vault_roots():
                    if member_root not in nested:
                        nested.append(member_root)
        return nested

    def _member_vault_roots(self) -> list[Path]:
        """Existing member-vault directories under ``user_vaults_root``, links included.

        A linked member directory is never *served* (:meth:`resolve` refuses it),
        but a scan through it would sweep the vault it names, so the scan guard
        must still see it.
        """
        if self._user_vaults_root is None:
            return []
        family_root = self._user_vaults_root.resolve()
        if not family_root.is_dir():
            return []
        return [
            child
            for child in sorted(family_root.iterdir())
            if child.is_dir() and is_vault_segment(child.name)
        ]

    def conflicting_nested_roots(self, directory: Path, acting_user_uid: UserUID) -> list[Path]:
        """Nested vault roots whose governing descriptor differs from ``directory``'s.

        A directory scan attributes one owner + one wall to the whole batch (the
        bulk-upsert engine), which is sound only if every file it may collect
        resolves by-path to the same descriptor as the directory. A nested vault
        root that resolves to a different :class:`VaultKind` OR a different owner
        would have its files swept under the wrong owner — the caller rejects
        such a scan.

        Returns ``[]`` for a root nested inside a personal root — a content root,
        or the member family (each resolves by path to the *same* personal
        descriptor as the enclosing directory): layouts compose refuses at boot
        (``VaultConfig.validate_roots``). Returns the offending roots for an
        **ancestor** scan (roots resolve to differing descriptors), a **personal
        vault nested inside a content scan**, and a scan of the user-vaults root
        itself (each member resolves to its own PERSONAL owner, the umbrella
        directory to the content default) — every case that would otherwise stamp
        users' private files with the wrong owner.
        """
        directory_descriptor = self.resolve_by_path(directory, acting_user_uid)
        if directory_descriptor.is_error:
            return []
        governing = directory_descriptor.value
        conflicting: list[Path] = []
        for root in self.nested_vault_roots(directory):
            nested = self.resolve_by_path(root, acting_user_uid)
            if nested.is_error:
                continue
            same = (
                nested.value.kind is governing.kind
                and nested.value.owner_uid == governing.owner_uid
            )
            if not same:
                conflicting.append(root)
        return conflicting


__all__ = ["PersonalDescriptorFactory", "VaultDescriptor", "VaultKind", "VaultRegistry"]
