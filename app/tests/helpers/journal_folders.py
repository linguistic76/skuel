"""A ``JournalBatchService`` over temporary vault roots, resolved as compose resolves them.

The service finds each account's journal folders through a ``VaultRegistry``
(``JournalBatchService.folders_for``). ``journal_batch_over`` builds a real registry
over temporary directories: ``owner_root`` is the primary personal vault, bound to
``owner``; with ``user_vaults_root`` every other account resolves to its own
``{user_vaults_root}/{user_uid}/`` when that directory exists. ``local_agent=True``
marks every personal vault as reached through the local agent (its root a server
mirror), which leaves no account with journal folders.

The descriptors' allowlist and bridge are stand-ins: the journal service reads a
descriptor's ``root`` and ``mirror_pull`` and nothing else.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from core.models.type_hints import UserUID
from core.services.journal import JournalBatchService
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from core.services.journal.journal_service import JournalService
    from core.services.llm_caller import UnifiedLLMCaller
    from core.services.transcription.batch_transcription_service import (
        BatchTranscriptionService,
    )

JOURNAL_OWNER = seed_user_uid("mike")


def journal_vault_registry(
    owner_root: Path,
    *,
    owner: UserUID = JOURNAL_OWNER,
    user_vaults_root: Path | None = None,
    local_agent: bool = False,
) -> VaultRegistry:
    """A registry with ``owner_root`` as ``owner``'s vault and an optional member family."""

    def _personal(owner_uid: UserUID, root: Path) -> VaultDescriptor:
        return VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=root,
            owner_uid=owner_uid,
            # The registry pins a vault to the directory its wall was built for.
            allowlist=MagicMock(governed_root=root.resolve()),
            bridge=MagicMock(),
            supports_task_round_trip=True,
            mirror_pull=MagicMock() if local_agent else None,
        )

    return VaultRegistry(
        content=None,
        personal=_personal(owner, owner_root),
        user_vaults_root=user_vaults_root,
        personal_descriptor_factory=_personal if user_vaults_root is not None else None,
    )


def journal_batch_over(
    owner_root: Path,
    *,
    owner: UserUID = JOURNAL_OWNER,
    user_vaults_root: Path | None = None,
    local_agent: bool = False,
    batch_transcription_service: BatchTranscriptionService | None = None,
    llm_caller: UnifiedLLMCaller | None = None,
    journal_service: JournalService | None = None,
) -> JournalBatchService:
    """The journal service over temporary roots — see the module docstring."""
    return JournalBatchService(
        vault_registry=journal_vault_registry(
            owner_root, owner=owner, user_vaults_root=user_vaults_root, local_agent=local_agent
        ),
        batch_transcription_service=batch_transcription_service,
        llm_caller=llm_caller,
        journal_service=journal_service,
    )
