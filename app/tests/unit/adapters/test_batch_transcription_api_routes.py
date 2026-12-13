"""Batch transcription API security/wiring pins (adapters/inbound/batch_transcription_api.py).

Testing-gap roadmap item 6 (tranche 2, content/entry cluster): PIN tests over
the two batch-transcription doors — the ADMIN gate on the console route
(401/403), CSRF on both, and the Codex-P1 security contract on the user
folder route: client-supplied paths are IGNORED, the je_in/je_out staging
dirs come from ``JournalBatchService`` server-side. Harness mirrors
``test_choices_api_routes.py``.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app
from starlette.testclient import TestClient

from adapters.inbound.batch_transcription_api import create_batch_transcription_api_routes
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.rate_limit import llm_quota_allowed, reset_buckets_for_testing
from core.config.intelligence_tier import IntelligenceTier
from core.constants import LLMQuota
from core.models.enums import UserRole
from core.models.type_hints import UserUID
from core.services.journal.journal_batch_service import (
    HeldJournalFolders,
    JournalBatchService,
    JournalFolders,
)
from core.services.transcription.batch_transcription_service import BatchStagingRoots
from core.utils.held_folder import HeldFolder
from core.utils.result_simplified import Result
from tests.helpers.journal_folders import journal_batch_over

_USER_UID = "user_admin"


def _fake_auth(request: object) -> str:
    return _USER_UID


@pytest.fixture(autouse=True)
def _reset_quota_buckets():
    # folder-transcribe records daily-quota units — clean buckets so tests
    # never accumulate against the shared _USER_UID.
    reset_buckets_for_testing()
    yield
    reset_buckets_for_testing()


def _caller(role: UserRole) -> MagicMock:
    user = MagicMock()
    user.uid = _USER_UID
    user.role = role
    # Role decorators check user.has_permission(required) on the entity —
    # bind the real hierarchy-aware enum method.
    user.has_permission = role.has_permission
    return user


def _batch_result() -> MagicMock:
    batch = MagicMock()
    batch.total_files = 2
    batch.succeeded = 2
    batch.failed = 0
    batch.skipped = 0
    batch.results = []
    batch.errors = []
    return batch


@dataclass(frozen=True)
class _Harness:
    client: TestClient
    batch: MagicMock
    journal_batch: JournalBatchService


def _make_harness(
    monkeypatch: pytest.MonkeyPatch,
    vault: Path,
    *,
    authenticated: bool = True,
    role: UserRole = UserRole.ADMIN,
    intelligence_tier: IntelligenceTier | None = IntelligenceTier.FULL,
    staging_roots: BatchStagingRoots | None = None,
) -> _Harness:
    app, rt = fast_app(pico=False, default_hdrs=False)

    batch_service = MagicMock()
    batch_service.preview = MagicMock(
        return_value=Result.ok(
            MagicMock(files=[], total_files=0, total_size_mb=0.0, already_transcribed=[])
        )
    )

    async def _transcribe(
        input_dir: HeldFolder, output_dir: HeldFolder, **_: object
    ) -> Result[MagicMock]:
        # Reports, through the folders it was handed, what it could see — so a
        # test can tell whose folders those were.
        output_dir.replace_text("seen.txt", ",".join(input_dir.files({".mp3"})))
        return Result.ok(_batch_result())

    batch_service.transcribe_batch = AsyncMock(side_effect=_transcribe)

    (vault / "je_in").mkdir(parents=True, exist_ok=True)
    (vault / "je_in" / "mine.mp3").write_bytes(b"the caller's audio")
    # The caller's own folders are the service's answer; the route only reads them.
    journal_batch = journal_batch_over(vault, owner=UserUID(_USER_UID))

    resolved_staging = (
        staging_roots
        if staging_roots is not None
        else BatchStagingRoots(
            input_root=Path("data/je_inputs"),
            output_root=Path("data/je_outputs"),
            forbidden_roots=(vault,),
        )
    )

    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=Result.ok(_caller(role)))

    if authenticated:
        monkeypatch.setattr(
            "adapters.inbound.batch_transcription_api.require_authenticated_user", _fake_auth
        )
        monkeypatch.setattr("adapters.inbound.auth.roles.require_authenticated_user", _fake_auth)

    create_batch_transcription_api_routes(
        rt,
        batch_service,
        journal_batch,
        staging_roots=resolved_staging,
        user_service=user_service,
        intelligence_tier=intelligence_tier,
    )
    return _Harness(client=TestClient(app), batch=batch_service, journal_batch=journal_batch)


def _post_json(client: TestClient, path: str, json: dict[str, object] | None = None):
    token = mint_token()
    client.cookies.set(CSRF_COOKIE_NAME, token)
    return client.post(path, json=json, headers={CSRF_HEADER_NAME: token})


class TestAdminGate:
    def test_batch_transcribe_unauthenticated_is_401(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, authenticated=False)

        response = _post_json(harness.client, "/api/journals/batch-transcribe", {})

        assert response.status_code == 401
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_batch_transcribe_as_member_is_403(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)

        response = _post_json(harness.client, "/api/journals/batch-transcribe", {})

        assert response.status_code == 403
        harness.batch.transcribe_batch.assert_not_awaited()


class TestCsrfEnforcement:
    def test_folder_transcribe_without_csrf_is_403(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path)

        response = harness.client.post("/api/journals/folder-transcribe", json={})

        assert response.status_code == 403
        harness.batch.transcribe_batch.assert_not_awaited()


class TestFolderTranscribeTierGate:
    """Per-user AI gate (ADR-043): transcription spends Deepgram money, so
    effective-CORE (REGISTERED) users are denied before any work happens."""

    def test_registered_user_is_403(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.REGISTERED)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 403
        harness.batch.transcribe_batch.assert_not_awaited()
        harness.batch.preview.assert_not_called()

    def test_missing_tier_fails_secure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # No system tier wired → the gate cannot be evaluated → deny, not allow.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER, intelligence_tier=None)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 403
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_member_passes(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 200
        harness.batch.transcribe_batch.assert_awaited_once()


class TestFolderTranscribePathPinning:
    def test_client_supplied_paths_are_ignored(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # Codex P1: accepting client paths would let any authenticated user
        # read/write arbitrary server directories. The je_* staging dirs are
        # fixed server-side.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)

        response = _post_json(
            harness.client,
            "/api/journals/folder-transcribe",
            {"input_dir": "/etc", "output_dir": "/tmp/exfil", "skip_existing": False},
        )

        assert response.status_code == 200
        assert harness.batch.transcribe_batch.await_args.kwargs == {"skip_existing": False}
        assert (tmp_path / "je_out" / "seen.txt").read_text() == "mine.mp3"

    def test_preview_only_never_transcribes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)

        response = _post_json(
            harness.client, "/api/journals/folder-transcribe", {"preview_only": True}
        )

        assert response.status_code == 200
        assert response.json()["preview"] is True
        (held_in, held_out), _ = harness.batch.preview.call_args
        assert (held_in.label, held_out) == ("je_in", None)  # no je_out made by a preview
        assert not (tmp_path / "je_out").exists()
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_a_preview_of_a_moved_input_folder_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        scan = HeldJournalFolders.links_in_the_way

        def _scan_then_move(held: HeldJournalFolders) -> list[str]:
            found = scan(held)
            (tmp_path / "je_in").rename(tmp_path / "je_in_moved")
            return found

        monkeypatch.setattr(HeldJournalFolders, "links_in_the_way", _scan_then_move)

        response = _post_json(
            harness.client, "/api/journals/folder-transcribe", {"preview_only": True}
        )

        assert response.status_code == 422
        harness.batch.preview.assert_not_called()

    @pytest.mark.skipif(os.geteuid() == 0, reason="the superuser opens any folder")
    def test_a_preview_of_an_input_folder_that_cannot_be_searched_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # Listed but not searched, je_in names files the server cannot look at:
        # an empty preview would say there is nothing to transcribe.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        (tmp_path / "je_in" / "memo.mp3").write_bytes(b"audio")
        (tmp_path / "je_in").chmod(0o400)
        try:
            response = _post_json(
                harness.client, "/api/journals/folder-transcribe", {"preview_only": True}
            )
        finally:
            (tmp_path / "je_in").chmod(0o755)

        assert response.status_code == 400
        assert "Input folder could not be opened: je_in" in response.text
        harness.batch.preview.assert_not_called()


class TestFolderTranscribeQuotaGate:
    """Daily LLM quota on the user folder-transcribe door (PR C2)."""

    def _exhaust_quota(self) -> None:
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    def test_member_over_quota_is_403(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        self._exhaust_quota()

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 403
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_preview_at_quota_still_works(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # Preview spends no Deepgram money, so it neither burns nor requires quota.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        self._exhaust_quota()

        response = _post_json(
            harness.client, "/api/journals/folder-transcribe", {"preview_only": True}
        )

        assert response.status_code == 200
        assert response.json()["preview"] is True
        harness.batch.transcribe_batch.assert_not_awaited()

    @pytest.mark.skipif(os.geteuid() == 0, reason="the superuser opens any folder")
    def test_an_output_folder_that_cannot_be_opened_spends_nothing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        je_out = tmp_path / "je_out"
        je_out.mkdir()
        looked_up = harness.journal_batch.folders_for

        def _then_shut(user_uid: UserUID) -> JournalFolders | None:
            folders = looked_up(user_uid)
            je_out.chmod(0)  # after the lookup: the server can no longer open it
            return folders

        monkeypatch.setattr(harness.journal_batch, "folders_for", _then_shut)
        try:
            response = _post_json(harness.client, "/api/journals/folder-transcribe", {})
        finally:
            je_out.chmod(0o755)

        assert response.status_code == 422
        assert "the output could not be written" in response.text
        harness.batch.transcribe_batch.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    def test_an_output_folder_moved_after_its_check_is_a_refusal_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        (tmp_path / "je_out").mkdir()
        checked = HeldJournalFolders.refusal_before_a_run

        def _check_then_move(
            held: HeldJournalFolders, *, links_checked: bool = False
        ) -> str | None:
            refusal = checked(held, links_checked=links_checked)
            (tmp_path / "je_out").rename(tmp_path / "je_out_moved")
            return refusal

        monkeypatch.setattr(HeldJournalFolders, "refusal_before_a_run", _check_then_move)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 422
        assert "the output folder changed during the run" in response.text
        harness.batch.transcribe_batch.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    def test_an_output_folder_that_appeared_holding_a_link_spends_nothing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # je_out is absent when the folders are held, so the first scan cannot
        # see it; one that appears at its name holding a link is scanned before
        # the quota is spent.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        elsewhere = tmp_path.parent / f"{tmp_path.name}-elsewhere.txt"
        elsewhere.write_text("not this account's")
        made = HeldJournalFolders.je_out

        def _appear_then_make(held: HeldJournalFolders) -> HeldFolder:
            if not (tmp_path / "je_out").exists():
                (tmp_path / "je_out").mkdir()
                (tmp_path / "je_out" / "a.txt").symlink_to(elsewhere)
            return made(held)

        monkeypatch.setattr(HeldJournalFolders, "je_out", _appear_then_make)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 422
        assert "links: a.txt" in response.text
        harness.batch.transcribe_batch.assert_not_awaited()
        assert elsewhere.read_text() == "not this account's"
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    def test_folders_the_server_cannot_hold_are_its_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        opening = HeldFolder.open
        root = tmp_path.resolve()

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

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 500
        harness.batch.transcribe_batch.assert_not_awaited()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    @pytest.mark.parametrize(
        ("failure", "status"), [(errno.ENOSPC, 500), (errno.EMFILE, 500), (errno.EROFS, 422)]
    )
    def test_a_je_out_the_run_cannot_make_spends_nothing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: int, status: int
    ) -> None:
        # A read-only disk is the folder's answer (422); a full disk or no
        # descriptor left is the server's failure (500). Neither spends quota.
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        opening = HeldFolder.open_child

        def _cannot_make(
            folder: HeldFolder, name: str, *, create: bool = False, search_only: bool = False
        ) -> HeldFolder:
            if name == "je_out" and create:
                raise OSError(failure, os.strerror(failure), name)
            return opening(folder, name, create=create, search_only=search_only)

        monkeypatch.setattr(HeldFolder, "open_child", _cannot_make)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == status
        harness.batch.transcribe_batch.assert_not_awaited()
        assert not (tmp_path / "je_out").exists()
        for _ in range(LLMQuota.DAILY_LIMIT):
            assert llm_quota_allowed(_USER_UID)

    def test_a_run_scans_the_folders_for_links_once(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)
        scan = HeldJournalFolders.links_in_the_way
        scans: list[None] = []

        def _counted(held: HeldJournalFolders) -> list[str]:
            scans.append(None)
            return scan(held)

        monkeypatch.setattr(HeldJournalFolders, "links_in_the_way", _counted)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 200
        assert len(scans) == 1

    def test_real_run_records_one_unit(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        harness = _make_harness(monkeypatch, tmp_path, role=UserRole.MEMBER)

        response = _post_json(harness.client, "/api/journals/folder-transcribe", {})

        assert response.status_code == 200
        harness.batch.transcribe_batch.assert_awaited_once()
        # Exactly one unit recorded: the window drains after LIMIT - 1 more.
        for _ in range(LLMQuota.DAILY_LIMIT - 1):
            assert llm_quota_allowed(_USER_UID)
        assert llm_quota_allowed(_USER_UID) is False


class TestAdminBatchTranscribe:
    def test_defaults_applied_and_batch_awaited(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # The defaults are relative to the server's working directory.
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        (tmp_path / "data" / "je_inputs" / "talk.mp3").write_bytes(b"admin audio")
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        response = _post_json(harness.client, "/api/journals/batch-transcribe", {})

        assert response.status_code == 200
        payload = response.json()
        assert payload["preview"] is False
        assert payload["succeeded"] == 2
        assert harness.batch.transcribe_batch.await_args.kwargs == {"skip_existing": True}
        assert (tmp_path / "data" / "je_outputs" / "seen.txt").read_text() == "talk.mp3"

    def test_nested_staging_subdirectories_work(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs" / "2026-12").mkdir(parents=True)
        (tmp_path / "data" / "je_inputs" / "2026-12" / "memo.mp3").write_bytes(b"admin audio")
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        response = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {"input_dir": "data/je_inputs/2026-12", "output_dir": "data/je_outputs/2026-12"},
        )

        assert response.status_code == 200
        assert (tmp_path / "data" / "je_outputs" / "2026-12" / "seen.txt").read_text() == "memo.mp3"

    def test_preview_only_creates_no_output_directories(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        (tmp_path / "data" / "je_inputs" / "talk.mp3").write_bytes(b"admin audio")
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        response = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {
                "input_dir": "data/je_inputs",
                "output_dir": "data/je_outputs/new-batch",
                "preview_only": True,
            },
        )

        assert response.status_code == 200
        assert response.json()["preview"] is True
        assert not (tmp_path / "data" / "je_outputs").exists()
        harness.batch.transcribe_batch.assert_not_awaited()

    @pytest.mark.parametrize(
        "body",
        [
            {"input_dir": "/etc", "output_dir": "data/je_outputs"},
            {"input_dir": "data/je_inputs", "output_dir": "/tmp/outside-skuel"},
            {"input_dir": "data/je_inputs/../user_vaults/other/je_in"},
            {"output_dir": "data/je_outputs/../user_vaults/other/je_out"},
            {"input_dir": "data/user_vaults/other/je_in"},
            {"output_dir": "data/instructions"},
            {"input_dir": "data/je_outputs"},
            {"output_dir": "data/je_inputs"},
            {"input_dir": "data/je_inputs", "output_dir": "/etc", "preview_only": True},
            {"input_dir": ""},
            {"output_dir": "   "},
            {"input_dir": 123},
            {"output_dir": ["data/je_outputs"]},
        ],
    )
    def test_out_of_root_traversal_or_malformed_paths_are_refused_with_400(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: dict[str, object]
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        (tmp_path / "data" / "je_inputs" / "talk.mp3").write_bytes(b"admin audio")
        (tmp_path / "data" / "user_vaults" / "other" / "je_in").mkdir(parents=True)
        (tmp_path / "data" / "user_vaults" / "other" / "je_in" / "secret.mp3").write_bytes(b"s")
        (tmp_path / "data" / "instructions").mkdir(parents=True)
        harness = _make_harness(
            monkeypatch,
            tmp_path / "vault",
            staging_roots=BatchStagingRoots(
                input_root=Path("data/je_inputs"),
                output_root=Path("data/je_outputs"),
                forbidden_roots=(tmp_path / "vault", tmp_path / "data" / "user_vaults"),
            ),
        )

        response = _post_json(harness.client, "/api/journals/batch-transcribe", body)

        assert response.status_code == 400
        harness.batch.transcribe_batch.assert_not_awaited()
        harness.batch.preview.assert_not_called()
        assert not (tmp_path / "data" / "je_outputs").exists()

    def test_another_users_vault_absolute_path_is_refused_with_400(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        other_vault = tmp_path / "user_vaults" / "user_other" / "je_in"
        other_vault.mkdir(parents=True)
        (other_vault / "private.mp3").write_bytes(b"private journal")
        harness = _make_harness(
            monkeypatch,
            tmp_path / "vault",
            staging_roots=BatchStagingRoots(
                input_root=tmp_path / "data" / "je_inputs",
                output_root=tmp_path / "data" / "je_outputs",
                forbidden_roots=(tmp_path / "vault", tmp_path / "user_vaults"),
            ),
        )

        response = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {"input_dir": str(other_vault), "output_dir": str(tmp_path / "data" / "je_outputs")},
        )

        assert response.status_code == 400
        harness.batch.transcribe_batch.assert_not_awaited()
        assert not (tmp_path / "data" / "je_outputs").exists()

    @pytest.mark.parametrize("preview_only", [False, True])
    def test_symlinked_subdirectories_inside_staging_are_refused(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, preview_only: bool
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        (tmp_path / "data" / "je_outputs").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.mp3").write_bytes(b"secret")
        (tmp_path / "data" / "je_inputs" / "escape").symlink_to(outside, target_is_directory=True)
        (tmp_path / "data" / "je_outputs" / "escape").symlink_to(outside, target_is_directory=True)
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        in_resp = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {
                "input_dir": "data/je_inputs/escape",
                "output_dir": "data/je_outputs",
                "preview_only": preview_only,
            },
        )
        out_resp = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {
                "input_dir": "data/je_inputs",
                "output_dir": "data/je_outputs/escape",
                "preview_only": preview_only,
            },
        )

        assert in_resp.status_code == 400
        assert out_resp.status_code == 400
        harness.batch.transcribe_batch.assert_not_awaited()
        harness.batch.preview.assert_not_called()

    def test_symlinked_audio_file_inside_input_root_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        secret = tmp_path / "vault" / "je_in" / "secret.mp3"
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_bytes(b"secret audio")
        (tmp_path / "data" / "je_inputs" / "linked.mp3").symlink_to(secret)
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        response = _post_json(harness.client, "/api/journals/batch-transcribe", {})

        assert response.status_code == 400
        assert "symlink" in response.text.lower()
        harness.batch.transcribe_batch.assert_not_awaited()
        assert not (tmp_path / "data" / "je_outputs").exists()

    def test_repointed_staging_root_after_boot_is_refused_with_500(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        (tmp_path / "data" / "je_outputs").mkdir(parents=True)
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        # Swap staging root for a symlink to a vault after composition.
        (tmp_path / "data" / "je_inputs").rmdir()
        (tmp_path / "data" / "je_inputs").symlink_to(
            tmp_path / "vault" / "je_in", target_is_directory=True
        )

        response = _post_json(harness.client, "/api/journals/batch-transcribe", {})

        assert response.status_code == 500
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_preview_refuses_staging_folder_moved_during_request(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        staging_in = tmp_path / "data" / "je_inputs"
        staging_in.mkdir(parents=True)
        (staging_in / "talk.mp3").write_bytes(b"admin audio")
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        original_links = HeldFolder.links

        def _links_then_move(folder: HeldFolder) -> list[str]:
            found = original_links(folder)
            if staging_in.exists():
                staging_in.rename(tmp_path / "data" / "je_inputs_moved")
            return found

        monkeypatch.setattr(HeldFolder, "links", _links_then_move)

        response = _post_json(
            harness.client, "/api/journals/batch-transcribe", {"preview_only": True}
        )

        assert response.status_code == 422
        harness.batch.preview.assert_not_called()

    def test_a_missing_input_folder_inside_staging_is_a_400(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data" / "je_inputs").mkdir(parents=True)
        harness = _make_harness(monkeypatch, tmp_path / "vault")

        response = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {"input_dir": "data/je_inputs/absent", "output_dir": "data/je_outputs"},
        )

        assert response.status_code == 400
        assert "Input directory does not exist" in response.text
        assert not (tmp_path / "data" / "je_outputs").exists()
        harness.batch.transcribe_batch.assert_not_awaited()

    def test_custom_server_staging_roots_work_when_client_omits_paths(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        custom_in = tmp_path / "custom_in"
        custom_out = tmp_path / "custom_out"
        custom_in.mkdir()
        (custom_in / "talk.mp3").write_bytes(b"custom audio")
        harness = _make_harness(
            monkeypatch,
            tmp_path / "vault",
            staging_roots=BatchStagingRoots(
                input_root=custom_in,
                output_root=custom_out,
                forbidden_roots=(tmp_path / "vault",),
            ),
        )

        # Untouched admin console / CLI with omitted directory flags sends no path overrides.
        response = _post_json(
            harness.client,
            "/api/journals/batch-transcribe",
            {"skip_existing": True, "preview_only": False},
        )

        assert response.status_code == 200
        assert (custom_out / "seen.txt").read_text() == "talk.mp3"

    def test_cli_payload_omits_unset_directories_so_server_defaults_apply(self) -> None:
        from scripts.batch_transcribe import _build_payload

        assert _build_payload(None, None, preview_only=True) == {"preview_only": True}
        assert _build_payload(None, None, preview_only=False, skip_existing=True) == {
            "skip_existing": True
        }
        assert _build_payload(
            "/srv/in/sub", "/srv/out/sub", preview_only=False, skip_existing=False
        ) == {
            "input_dir": "/srv/in/sub",
            "output_dir": "/srv/out/sub",
            "skip_existing": False,
        }
