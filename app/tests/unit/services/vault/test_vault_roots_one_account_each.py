"""A vault root belongs to one account — every layout that breaks that, at every door.

Each layout below is one an operator with a shell could make. Each makes one
directory answer for two accounts:

* **member link** — ``{family}/{uid}`` is a link: to the owner's ``VAULT_ROOT``, to
  another member's folder, or to a folder outside every vault;
* **primary is a member** — ``VAULT_ROOT`` is ``{family}/{uid}`` of another account,
  by path or through a link;
* **family inside primary** / **primary inside a member** — one root nested in the
  other.

The registry refuses such a root on every lookup (``VaultRegistry.resolve``), so the
journal folders, the vault sync, its preview, its describe step and the
``local_agent`` mirror refresh all see what an account with no vault sees; boot
refuses the overlapping roots (``VaultConfig.validate_roots``). The controls: a
real member directory, the owner's seat (``VAULT_ROOT`` exactly
``{family}/{owner_uid}``), and a linked ``VAULT_ROOT`` or family root that overlaps
nothing are all served.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from structlog.testing import capture_logs

from core.config.unified_config import VaultConfig
from core.models.type_hints import UserUID
from core.ports.vault_bridge_protocol import VaultBridgePort
from core.services.ingestion.config import build_sync_allowlist
from core.services.journal import JournalBatchService
from core.services.vault.mirror_sync import VaultMirrorPuller
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler
from core.utils.result_simplified import ErrorCategory, Errors, Result
from tests.helpers.seed_uids import seed_user_uid

OWNER = seed_user_uid("vault-owner")
MEMBER = seed_user_uid("vault-member")
OTHER = seed_user_uid("vault-other")
ADMIN = seed_user_uid("vault-admin")

_FOLDERS = ("je_in", "je_out", "je_raw", "je_pro", "knowledge")


def _seed(root: Path, marker: str) -> None:
    """A vault with the four journal folders and one note, both named by ``marker``."""
    for folder in _FOLDERS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / "je_out" / f"{marker}_out.md").write_text(marker)
    (root / "knowledge" / f"{marker}.md").write_text(f"---\ntype: ku\n---\n{marker}")


@dataclass
class Layout:
    content: Path
    primary: Path
    family: Path


def _registry(layout: Layout, *, transport: MagicMock | None = None) -> VaultRegistry:
    """The registry compose builds over ``layout``; ``transport`` set = ``local_agent``."""

    def personal(owner_uid: UserUID, root: Path) -> VaultDescriptor:
        allowlist = build_sync_allowlist(root, content_root=layout.content)
        puller = None
        if transport is not None:
            resolved = root.resolve()
            puller = VaultMirrorPuller(
                transport=transport,
                mirror_root=root,
                allowed_folders=frozenset(
                    d.relative_to(resolved).parts[0]
                    for d in allowlist.allowed_dirs
                    if d != resolved and d.is_relative_to(resolved)
                ),
            )
        return VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=root,
            owner_uid=owner_uid,
            allowlist=allowlist,
            bridge=cast("VaultBridgePort", object()),
            supports_task_round_trip=True,
            mirror_pull=puller,
        )

    return VaultRegistry(
        content=VaultDescriptor(
            kind=VaultKind.CONTENT,
            root=layout.content,
            owner_uid=ADMIN,
            allowlist=build_sync_allowlist(
                layout.content, content_root=layout.content, gates_je_pro=False
            ),
            bridge=cast("VaultBridgePort", object()),
            supports_task_round_trip=False,
        ),
        personal=personal(OWNER, layout.primary),
        user_vaults_root=layout.family,
        personal_descriptor_factory=personal,
    )


def _base(tmp_path: Path) -> Layout:
    layout = Layout(tmp_path / "content", tmp_path / "personal", tmp_path / "user_vaults")
    layout.content.mkdir(parents=True)
    layout.family.mkdir()
    return layout


# ---------------------------------------------------------------------------
# The layouts: (name, builder, the accounts it leaves with no vault)
# ---------------------------------------------------------------------------


def _member_link_to_primary(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.primary, "owner")
    (layout.family / MEMBER).symlink_to(layout.primary, target_is_directory=True)
    return layout


def _member_link_to_member(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.primary, "owner")
    _seed(layout.family / OTHER, "other")
    (layout.family / MEMBER).symlink_to(layout.family / OTHER, target_is_directory=True)
    return layout


def _member_link_outside(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.primary, "owner")
    _seed(tmp_path / "other_disk" / "member", "member")
    (layout.family / MEMBER).symlink_to(tmp_path / "other_disk" / "member", True)
    return layout


def _primary_is_member(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    layout.primary = layout.family / MEMBER
    _seed(layout.primary, "owner")
    return layout


def _primary_links_to_member(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.family / MEMBER, "member")
    layout.primary = tmp_path / "personal_link"
    layout.primary.symlink_to(layout.family / MEMBER, target_is_directory=True)
    return layout


def _family_inside_primary(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.primary, "owner")
    layout.family = layout.primary / "knowledge" / "user_vaults"
    _seed(layout.family / MEMBER, "member")
    return layout


def _primary_inside_member(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.family / MEMBER, "member")
    layout.primary = layout.family / MEMBER / "knowledge" / "inner"
    _seed(layout.primary, "owner")
    return layout


HARMFUL = [
    pytest.param(_member_link_to_primary, (MEMBER,), id="member-link-to-primary"),
    pytest.param(_member_link_to_member, (MEMBER,), id="member-link-to-member"),
    pytest.param(_member_link_outside, (MEMBER,), id="member-link-outside"),
    pytest.param(_primary_is_member, (MEMBER, OWNER), id="primary-is-member"),
    pytest.param(_primary_links_to_member, (MEMBER, OWNER), id="primary-links-to-member"),
    pytest.param(_family_inside_primary, (MEMBER, OWNER), id="family-inside-primary"),
    pytest.param(_primary_inside_member, (MEMBER, OWNER), id="primary-inside-member"),
]


def _real_member(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(layout.primary, "owner")
    _seed(layout.family / MEMBER, "member")
    return layout


def _owner_seat(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    layout.primary = layout.family / OWNER
    _seed(layout.primary, "owner")
    _seed(layout.family / MEMBER, "member")
    return layout


def _linked_roots_overlapping_nothing(tmp_path: Path) -> Layout:
    layout = _base(tmp_path)
    _seed(tmp_path / "disk" / "personal", "owner")
    _seed(tmp_path / "disk" / "members" / MEMBER, "member")
    (tmp_path / "personal").symlink_to(tmp_path / "disk" / "personal", True)
    layout.family.rmdir()
    layout.family.symlink_to(tmp_path / "disk" / "members", True)
    return layout


SERVED = [
    pytest.param(_real_member, id="real-member-directory"),
    pytest.param(_owner_seat, id="owner-seat"),
    pytest.param(_linked_roots_overlapping_nothing, id="linked-roots-overlapping-nothing"),
]


# ---------------------------------------------------------------------------
# Doors
# ---------------------------------------------------------------------------


def _missing_answer(uid: UserUID) -> Result[VaultDescriptor]:
    """What an account with no personal vault is told."""
    return VaultRegistry(content=None, personal=None).resolve(VaultKind.PERSONAL, uid)


def _journals(registry: VaultRegistry) -> JournalBatchService:
    return JournalBatchService(
        vault_registry=registry,
        batch_transcription_service=None,
        llm_caller=None,
        journal_service=None,
    )


def _user_service(*, consented: bool) -> MagicMock:
    user = SimpleNamespace(preferences=SimpleNamespace(vault_write_consent=consented))
    service = MagicMock()
    service.get_user_zone = AsyncMock(return_value=Result.ok(ZoneInfo("UTC")))
    service.get_user = AsyncMock(return_value=Result.ok(user))
    return service


def _reconciler(
    registry: VaultRegistry, *, consented: bool = False
) -> tuple[VaultReconciler, MagicMock, MagicMock]:
    ingestion = MagicMock()
    # The ingest ends the sync: what these tests watch happens before it.
    ingestion.ingest_directory = AsyncMock(
        return_value=Result.fail(Errors.system("the ingest is not under test"))
    )
    user_service = _user_service(consented=consented)
    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=MagicMock(
            read_graph_clock=AsyncMock(return_value=Result.ok(datetime.now(UTC)))
        ),
        tasks_service=MagicMock(),
        user_service=user_service,
    )
    return reconciler, ingestion, user_service


@pytest.mark.parametrize(("build", "refused"), HARMFUL)
def test_resolve_answers_a_refused_root_as_a_missing_one(
    tmp_path: Path, build, refused: tuple[UserUID, ...]
) -> None:
    registry = _registry(build(tmp_path))

    for uid in refused:
        with capture_logs() as logs:
            result = registry.resolve(VaultKind.PERSONAL, uid)

        assert result.is_error, uid
        missing = _missing_answer(uid).expect_error()
        error = result.expect_error()
        assert error.category is ErrorCategory.NOT_FOUND
        assert (error.message, error.user_message, error.code, error.details) == (
            missing.message,
            missing.user_message,
            missing.code,
            missing.details,
        )
        # The operator learns which path was refused; the account does not.
        warnings = [log["event"] for log in logs if log["log_level"] == "warning"]
        assert len(warnings) == 1 and str(tmp_path) in warnings[0], (uid, warnings)


@pytest.mark.parametrize(("build", "refused"), HARMFUL)
def test_journal_folders_are_absent_for_a_refused_root(
    tmp_path: Path, build, refused: tuple[UserUID, ...]
) -> None:
    journals = _journals(_registry(build(tmp_path)))

    for uid in refused:
        assert journals.folders_for(uid) is None, uid
        # The download door: no output of anyone's is served.
        for marker in ("owner", "member", "other"):
            assert journals.output_file(uid, f"{marker}_out.md") is None, (uid, marker)


@pytest.mark.parametrize(("build", "refused"), HARMFUL)
async def test_sync_preview_and_describe_see_no_vault_for_a_refused_root(
    tmp_path: Path, build, refused: tuple[UserUID, ...]
) -> None:
    reconciler, ingestion, user_service = _reconciler(_registry(build(tmp_path)))

    for uid in refused:
        synced = await reconciler.sync(VaultKind.PERSONAL, uid)
        previewed = await reconciler.preview(VaultKind.PERSONAL, uid)
        described = await reconciler.describe(VaultKind.PERSONAL, uid)

        assert synced.is_error and synced.expect_error().category is ErrorCategory.NOT_FOUND
        assert previewed.is_error and previewed.expect_error().category is ErrorCategory.NOT_FOUND
        assert described.is_ok and described.value.vault_configured is False
    # Nothing was read: not the consent flag, not a file.
    user_service.get_user.assert_not_called()
    ingestion.ingest_directory.assert_not_called()


@pytest.mark.parametrize("build", SERVED)
async def test_every_door_serves_a_root_that_belongs_to_one_account(tmp_path: Path, build) -> None:
    layout = build(tmp_path)
    registry = _registry(layout)
    journals = _journals(registry)
    reconciler, _, _ = _reconciler(registry)

    for uid, marker in ((OWNER, "owner"), (MEMBER, "member")):
        resolved = registry.resolve(VaultKind.PERSONAL, uid)
        assert resolved.is_ok, uid
        assert resolved.value.owner_uid == uid
        folders = journals.folders_for(uid)
        assert folders is not None, uid
        assert journals.output_file(uid, f"{marker}_out.md") is not None
        # Consent not yet given: the sync and preview stop at the consent form,
        # which only an admitted vault reaches.
        synced = await reconciler.sync(VaultKind.PERSONAL, uid)
        previewed = await reconciler.preview(VaultKind.PERSONAL, uid)
        assert synced.is_ok and synced.value.first_run_notice
        assert previewed.is_ok and previewed.value.first_run_notice
        assert (await reconciler.describe(VaultKind.PERSONAL, uid)).value.vault_configured


def test_a_member_link_made_after_boot_is_refused_on_the_next_lookup(tmp_path: Path) -> None:
    layout = _real_member(tmp_path)
    registry = _registry(layout)
    assert registry.resolve(VaultKind.PERSONAL, MEMBER).is_ok

    member = layout.family / MEMBER
    member.rename(tmp_path / "moved")
    member.symlink_to(layout.primary, target_is_directory=True)

    assert registry.resolve(VaultKind.PERSONAL, MEMBER).is_error
    assert _journals(registry).folders_for(MEMBER) is None


def test_nested_vault_roots_counts_no_linked_member(tmp_path: Path) -> None:
    layout = _member_link_to_member(tmp_path)
    registry = _registry(layout)

    assert registry.nested_vault_roots(layout.family) == [(layout.family / OTHER).resolve()]


# ---------------------------------------------------------------------------
# The local_agent mirror: its writes and deletions land in the root it is given
# ---------------------------------------------------------------------------


def _agent_planting(relative_path: str) -> MagicMock:
    """An agent whose listing holds one file, at ``relative_path``, and nothing else."""
    content = "written by the member's agent"
    sha = hashlib.sha256(content.encode()).hexdigest()
    transport = MagicMock()
    transport.describe_wall = AsyncMock(
        return_value=Result.ok(SimpleNamespace(allowed_folders=("knowledge",), agent_version="1"))
    )
    transport.list_changed_since = AsyncMock(
        return_value=Result.ok(
            SimpleNamespace(files=[SimpleNamespace(relative_path=relative_path, sha256=sha)])
        )
    )
    transport.read_note = AsyncMock(return_value=SimpleNamespace(sha256=sha, content=content))
    return transport


async def test_a_members_mirror_refresh_never_reaches_a_vault_inside_its_folder(
    tmp_path: Path,
) -> None:
    layout = _primary_inside_member(tmp_path)
    transport = _agent_planting("knowledge/inner/knowledge/planted.md")
    reconciler, _, _ = _reconciler(_registry(layout, transport=transport), consented=True)

    result = await reconciler.sync(VaultKind.PERSONAL, MEMBER)

    assert result.is_error
    transport.list_changed_since.assert_not_called()
    owner_notes = sorted(p.name for p in (layout.primary / "knowledge").iterdir())
    assert owner_notes == ["owner.md"]


async def test_a_members_mirror_refresh_runs_in_its_own_real_folder(tmp_path: Path) -> None:
    layout = _real_member(tmp_path)
    transport = _agent_planting("knowledge/planted.md")
    reconciler, _, _ = _reconciler(_registry(layout, transport=transport), consented=True)

    await reconciler.sync(VaultKind.PERSONAL, MEMBER)

    member_notes = sorted(p.name for p in (layout.family / MEMBER / "knowledge").iterdir())
    assert member_notes == ["planted.md"]  # the refresh wrote and swept its own folder only
    assert (layout.primary / "knowledge" / "owner.md").is_file()


# ---------------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------------


def _config(layout: Layout) -> VaultConfig:
    return VaultConfig(
        vault_root=str(layout.primary),
        ingestion_root=str(layout.content),
        user_vaults_root=str(layout.family),
        personal_vault_owner_uid=OWNER,
    )


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(_primary_is_member, id="primary-is-member"),
        pytest.param(_primary_links_to_member, id="primary-links-to-member"),
        pytest.param(_family_inside_primary, id="family-inside-primary"),
        pytest.param(_primary_inside_member, id="primary-inside-member"),
    ],
)
def test_boot_refuses_overlapping_personal_roots(tmp_path: Path, build) -> None:
    layout = build(tmp_path)

    with pytest.raises(ValueError, match="overlap") as refused:
        _config(layout).validate_roots()

    message = str(refused.value)
    assert "VAULT_ROOT" in message and "SKUEL_USER_VAULTS_ROOT" in message
    assert str(layout.primary.resolve()) in message
    assert str(layout.family.resolve()) in message


@pytest.mark.parametrize("build", SERVED)
def test_boot_admits_roots_that_overlap_only_at_the_owners_seat(tmp_path: Path, build) -> None:
    _config(build(tmp_path)).validate_roots()


def test_the_seat_is_the_owners_only(tmp_path: Path) -> None:
    layout = _owner_seat(tmp_path)
    config = _config(layout)
    config.personal_vault_owner_uid = MEMBER

    with pytest.raises(ValueError, match="overlap"):
        config.validate_roots()


@pytest.mark.parametrize("owner", ["", ".", "..", "a/b"])
def test_a_uid_that_is_no_path_segment_has_no_seat(tmp_path: Path, owner: str) -> None:
    # ``{family}/{owner}`` with such an owner names the family root itself, or a
    # folder outside it: never a seat.
    layout = _base(tmp_path)
    layout.primary = layout.family
    config = _config(layout)
    config.personal_vault_owner_uid = owner

    with pytest.raises(ValueError, match="overlap"):
        config.validate_roots()
