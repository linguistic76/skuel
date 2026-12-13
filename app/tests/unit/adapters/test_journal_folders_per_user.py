"""Each account's journal folders are its own — two accounts, two vault roots.

The journal upload tool reads and writes four folders (``je_in/``, ``je_out/``,
``je_raw/``, ``je_pro/``). The owner of the primary personal vault keeps them
under ``VAULT_ROOT``; every other account keeps them under its own member vault,
``{SKUEL_USER_VAULTS_ROOT}/{user_uid}/`` — the same resolution every other
personal-vault reader uses (``VaultRegistry.resolve``, ADR-070 Decision 5).

One test per way a second account could reach the owner's folders, each beside
a control that shows the same door does reach the caller's own:

1. an upload's output lands in the uploader's ``je_out/``;
2. a download of another account's output is not found, in the words of a file
   that does not exist;
3. two accounts uploading the same file name keep two outputs;
4. the owner's example pairs never enter another account's prompt;
5. the folder runs (``/journals/folder-process``, ``/api/journals/folder-transcribe``)
   act on the caller's own ``je_in/`` and ``je_out/``.

Then the account with no journal folders (ADR-073 amendment 2026-12-12) — no
personal vault directory, or a vault reached through the local agent: a single
upload shows its result on the page and writes nothing, a batch and both folder
runs are refused, every download is not found, and the pages offer one file at a
time.

Temporary directories stand in for both roots; no graph, no real vault.
"""

from __future__ import annotations

import io
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest
from fasthtml.common import FT, fast_app, to_xml
from starlette.datastructures import FormData, UploadFile
from starlette.responses import HTMLResponse, Response, StreamingResponse
from starlette.testclient import TestClient

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.rate_limit import llm_quota_allowed, reset_buckets_for_testing
from core.config.intelligence_tier import IntelligenceTier
from core.constants import LLMQuota
from core.models.enums.user_enums import UserRole
from core.models.type_hints import UserUID
from core.models.user.user import User
from core.services.journal.journal_batch_service import NO_JOURNAL_FOLDERS_MESSAGE
from core.utils.held_folder import HeldFolder
from core.utils.result_simplified import Errors, Result
from tests.fixtures.csrf import attach_csrf
from tests.helpers.journal_folders import journal_batch_over
from tests.helpers.route_collector import RegisteredHandlers, route_collector
from tests.helpers.seed_uids import seed_user_uid
from ui.journals import UNSAVED_OUTPUT_NOTE
from ui.journals.forms import ONE_FILE_NOTE

OWNER = seed_user_uid("mike")
OTHER = seed_user_uid("ana")
#: An account with no member-vault directory.
NO_VAULT = seed_user_uid("bea")

OWNER_EXEMPLAR_MARK = "OWNER-PRIVATE-EXEMPLAR"


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    reset_buckets_for_testing()


def _echo_llm() -> MagicMock:
    """An LLM whose compiled output names the text it was given, prompt kept for reading."""
    llm = MagicMock()
    llm.is_model_supported = MagicMock(return_value=True)
    llm.get_supported_models = MagicMock(return_value={"openai": ["gpt-4o", "gpt-4o-mini"]})

    async def _generate(*, prompt: str, model: str, max_tokens: int) -> Result[str]:
        return Result.ok(f"compiled: {prompt.rsplit('---', 1)[-1].strip()}")

    llm.generate = AsyncMock(side_effect=_generate)
    return llm


def _member(role: UserRole = UserRole.MEMBER) -> MagicMock:
    user = MagicMock()
    user.journal_tier.is_founder.return_value = False
    user.role = role
    user.has_permission = role.has_permission
    return user


@dataclass(frozen=True)
class Roots:
    """The two temporary roots: the owner's vault and the member-vault family."""

    owner: Path
    family: Path

    @property
    def other(self) -> Path:
        return self.family / OTHER

    def every_je_out(self) -> list[Path]:
        """Every ``je_out`` directory anywhere under both roots."""
        found: list[Path] = []
        for top in (self.owner, self.family):
            found.extend(p for p in top.rglob("je_out") if p.is_dir())
        return found


def _roots(tmp_path: Path) -> Roots:
    roots = Roots(owner=tmp_path / "vault", family=tmp_path / "user_vaults")
    roots.owner.mkdir()
    roots.other.mkdir(parents=True)
    return roots


@dataclass(frozen=True)
class Rig:
    roots: Roots
    handlers: RegisteredHandlers
    llm: MagicMock
    services: MagicMock

    @property
    def owner_root(self) -> Path:
        return self.roots.owner

    @property
    def other_root(self) -> Path:
        return self.roots.other

    def prompts(self) -> list[str]:
        return [call.kwargs["prompt"] for call in self.llm.generate.await_args_list]


def _rig(
    tmp_path: Path, *, local_agent: bool = False, transcription: MagicMock | None = None
) -> Rig:
    from adapters.inbound.journals_routes import create_journals_routes

    roots = _roots(tmp_path)
    llm = _echo_llm()
    services = MagicMock()
    services.intelligence_tier = IntelligenceTier.FULL
    services.user.get_user = AsyncMock(return_value=Result.ok(_member()))
    services.journal = None
    services.conversation.list_sessions = AsyncMock(return_value=Result.ok([]))
    services.journal_batch = journal_batch_over(
        roots.owner,
        owner=OWNER,
        user_vaults_root=roots.family,
        local_agent=local_agent,
        llm_caller=llm,
        batch_transcription_service=transcription,
    )
    rt, registered = route_collector()
    create_journals_routes(rt, services)
    return Rig(roots=roots, handlers=registered, llm=llm, services=services)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return _rig(tmp_path)


FormItems = list[tuple[str, str | UploadFile]]


def _post(path: str, user_uid: UserUID, items: FormItems) -> SimpleNamespace:
    form = FormData(items)

    async def _form() -> FormData:
        return form

    return attach_csrf(
        SimpleNamespace(
            method="POST",
            session={"user_uid": user_uid},
            url=SimpleNamespace(path=path),
            query_params={},
            form=_form,
            cookies={},
            headers={},
        )
    )


async def _upload(rig: Rig, user_uid: UserUID, *files: tuple[str, bytes]) -> FT | HTMLResponse:
    items: FormItems = [
        ("file", UploadFile(file=io.BytesIO(content), filename=name)) for name, content in files
    ]
    items.append(("processing_mode", "instructions_only"))
    response: FT | HTMLResponse = await rig.handlers["/journals/upload", "POST"](
        request=_post("/journals/upload", user_uid, items)
    )
    return response


def _markup(response: FT | HTMLResponse) -> str:
    if isinstance(response, HTMLResponse):
        return bytes(response.body).decode()
    return to_xml(response)


def _download(rig: Rig, user_uid: UserUID, filename: str, method: str = "GET") -> Response:
    request = SimpleNamespace(session={"user_uid": user_uid}, headers={}, cookies={}, method=method)
    response: Response = rig.handlers["/journals/je-out/{filename}", "GET"](
        request=request, filename=filename
    )
    return response


def _answer(response: Response) -> tuple[int, bytes]:
    return response.status_code, bytes(response.body)


# ---------------------------------------------------------------------------
# 1. An upload's output lands in the uploader's own je_out/
# ---------------------------------------------------------------------------


class TestUploadLandsInTheUploadersFolder:
    async def test_the_owners_upload_lands_in_the_owners_je_out(self, rig: Rig) -> None:
        response = await _upload(rig, OWNER, ("memo.txt", b"the owner's words"))

        assert (rig.owner_root / "je_out" / "memo_out.md").read_text() == (
            "compiled: the owner's words"
        )
        assert not (rig.other_root / "je_out").exists()
        assert "/journals/je-out/memo_out.md" in _markup(response)

    async def test_another_accounts_upload_lands_in_its_own_je_out(self, rig: Rig) -> None:
        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        assert (rig.other_root / "je_out" / "memo_out.md").read_text() == "compiled: ana's words"
        assert not (rig.owner_root / "je_out").exists()

    async def test_another_accounts_batch_upload_lands_in_its_own_je_out(self, rig: Rig) -> None:
        await _upload(rig, OTHER, ("one.txt", b"first"), ("two.txt", b"second"))

        assert (rig.other_root / "je_out" / "one_out.md").read_text() == "compiled: first"
        assert (rig.other_root / "je_out" / "two_out.md").read_text() == "compiled: second"
        assert not (rig.owner_root / "je_out").exists()


# ---------------------------------------------------------------------------
# 2. A download answers only from the caller's own je_out/
# ---------------------------------------------------------------------------


class TestDownloadReadsOnlyTheCallersFolder:
    async def test_the_owner_downloads_the_owners_output(self, rig: Rig) -> None:
        await _upload(rig, OWNER, ("secret.txt", b"the owner's secret"))

        response = _download(rig, OWNER, "secret_out.md")

        assert response.status_code == 200
        assert isinstance(response, StreamingResponse)  # sent in parts, never held whole
        parts = [part async for part in response.body_iterator]
        assert b"".join(bytes(part) for part in parts) == b"compiled: the owner's secret"
        assert response.headers["content-length"] == str(len(b"compiled: the owner's secret"))

    async def test_another_accounts_output_is_not_found_like_a_missing_file(self, rig: Rig) -> None:
        await _upload(rig, OWNER, ("secret.txt", b"the owner's secret"))

        theirs = _download(rig, OTHER, "secret_out.md")
        missing = _download(rig, OTHER, "never_written_out.md")

        assert theirs.status_code == 404
        assert _answer(theirs) == _answer(missing)

    @pytest.mark.parametrize(
        "name",
        ["../../vault/je_out/secret_out.md", "secret_out.pdf", "..secret_out.md", "a\\b.md"],
    )
    async def test_a_malformed_name_is_not_found_like_a_missing_file(
        self, rig: Rig, name: str
    ) -> None:
        await _upload(rig, OWNER, ("secret.txt", b"the owner's secret"))

        assert _answer(_download(rig, OWNER, name)) == _answer(
            _download(rig, OWNER, "never_written_out.md")
        )


# ---------------------------------------------------------------------------
# 3. Same file name, two accounts, two outputs
# ---------------------------------------------------------------------------


class TestSameStemUploadsStayApart:
    async def test_two_accounts_uploading_one_name_keep_two_outputs(self, rig: Rig) -> None:
        await _upload(rig, OWNER, ("memo.txt", b"the owner's words"))
        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        assert (rig.owner_root / "je_out" / "memo_out.md").read_text() == (
            "compiled: the owner's words"
        )
        assert (rig.other_root / "je_out" / "memo_out.md").read_text() == "compiled: ana's words"

    async def test_one_account_uploading_one_name_twice_keeps_the_latest(self, rig: Rig) -> None:
        # Control: the overwrite the test above rules out between accounts is
        # the designed behaviour within one (the doorway rename formula).
        await _upload(rig, OWNER, ("memo.txt", b"first draft"))
        await _upload(rig, OWNER, ("memo.txt", b"second draft"))

        assert (rig.owner_root / "je_out" / "memo_out.md").read_text() == "compiled: second draft"


# ---------------------------------------------------------------------------
# 4. The owner's example pairs stay in the owner's prompts
# ---------------------------------------------------------------------------


def _write_pair(root: Path, stem: str, mark: str) -> None:
    (root / "je_raw").mkdir(parents=True, exist_ok=True)
    (root / "je_pro").mkdir(parents=True, exist_ok=True)
    (root / "je_raw" / f"{stem}.md").write_text(f"raw {mark}")
    (root / "je_pro" / f"{stem}.md").write_text(f"processed {mark}")


class TestExemplarsStayWithTheirOwner:
    async def test_the_owners_pairs_shape_the_owners_prompt(self, rig: Rig) -> None:
        _write_pair(rig.owner_root, "style", OWNER_EXEMPLAR_MARK)

        await _upload(rig, OWNER, ("memo.txt", b"the owner's words"))

        assert any(OWNER_EXEMPLAR_MARK in prompt for prompt in rig.prompts())

    async def test_the_owners_pairs_never_reach_another_accounts_prompt(self, rig: Rig) -> None:
        _write_pair(rig.owner_root, "style", OWNER_EXEMPLAR_MARK)

        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        assert rig.prompts(), "the compile ran"
        assert not any(OWNER_EXEMPLAR_MARK in prompt for prompt in rig.prompts())

    async def test_the_owners_pairs_never_reach_another_accounts_batch(self, rig: Rig) -> None:
        _write_pair(rig.owner_root, "style", OWNER_EXEMPLAR_MARK)

        await _upload(rig, OTHER, ("one.txt", b"first"), ("two.txt", b"second"))

        assert len(rig.prompts()) == 2
        assert not any(OWNER_EXEMPLAR_MARK in prompt for prompt in rig.prompts())

    async def test_another_accounts_own_pairs_shape_its_prompt(self, rig: Rig) -> None:
        _write_pair(rig.other_root, "style", "ANA-OWN-EXEMPLAR")

        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        assert any("ANA-OWN-EXEMPLAR" in prompt for prompt in rig.prompts())


# ---------------------------------------------------------------------------
# 5. Folder runs act on the caller's own je_in/ and je_out/
# ---------------------------------------------------------------------------


async def _folder_process(rig: Rig, user_uid: UserUID) -> FT:
    response: FT = await rig.handlers["/journals/folder-process", "POST"](
        request=_post(
            "/journals/folder-process", user_uid, [("processing_mode", "instructions_only")]
        )
    )
    return response


class TestFolderProcessReadsTheCallersInput:
    async def test_the_owners_run_compiles_the_owners_je_in(self, rig: Rig) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "a.txt").write_text("the owner's input")

        await _folder_process(rig, OWNER)

        assert (rig.owner_root / "je_out" / "a_out.md").read_text() == (
            "compiled: the owner's input"
        )

    async def test_another_accounts_run_never_reads_the_owners_je_in(self, rig: Rig) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "a.txt").write_text("the owner's input")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "b.txt").write_text("ana's input")

        await _folder_process(rig, OTHER)

        assert not any("the owner's input" in prompt for prompt in rig.prompts())
        assert not (rig.owner_root / "je_out").exists()
        assert (rig.other_root / "je_out" / "b_out.md").read_text() == "compiled: ana's input"


@dataclass(frozen=True)
class TranscribeRig:
    client: TestClient
    batch: MagicMock
    roots: Roots


def _transcribe_rig(tmp_path: Path, *, local_agent: bool = False) -> TranscribeRig:
    from adapters.inbound.batch_transcription_api import create_batch_transcription_api_routes
    from core.services.transcription.batch_transcription_service import BatchStagingRoots

    roots = _roots(tmp_path)
    for root in (roots.owner, roots.other):
        (root / "je_in").mkdir()
    batch = MagicMock()
    outcome = SimpleNamespace(
        total_files=0, succeeded=0, failed=0, skipped=0, results=[], errors=[]
    )

    async def _transcribe(
        input_dir: HeldFolder, output_dir: HeldFolder, **_: object
    ) -> Result[SimpleNamespace]:
        # Leaves a mark through the folder it was handed, so a test can see
        # which account's je_out that was.
        output_dir.replace_text("mark.txt", input_dir.label)
        return Result.ok(outcome)

    batch.transcribe_batch = AsyncMock(side_effect=_transcribe)
    journal_batch = journal_batch_over(
        roots.owner,
        owner=OWNER,
        user_vaults_root=roots.family,
        local_agent=local_agent,
        batch_transcription_service=batch,
    )
    staging_roots = BatchStagingRoots(
        input_root=tmp_path / "je_inputs",
        output_root=tmp_path / "je_outputs",
        forbidden_roots=(roots.owner, roots.family),
    )
    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=Result.ok(_member()))

    app, rt = fast_app(pico=False, default_hdrs=False)
    create_batch_transcription_api_routes(
        rt,
        batch,
        journal_batch,
        staging_roots=staging_roots,
        user_service=user_service,
        intelligence_tier=IntelligenceTier.FULL,
    )
    return TranscribeRig(client=TestClient(app), batch=batch, roots=roots)


@pytest.fixture
def transcribe_rig(tmp_path: Path) -> TranscribeRig:
    return _transcribe_rig(tmp_path)


def _folder_transcribe(
    rig: TranscribeRig,
    user_uid: UserUID,
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, object] | None = None,
) -> httpx2.Response:
    def _signed_in(request: object) -> UserUID:
        return user_uid

    monkeypatch.setattr(
        "adapters.inbound.batch_transcription_api.require_authenticated_user", _signed_in
    )
    token = mint_token()
    rig.client.cookies.set(CSRF_COOKIE_NAME, token)
    return rig.client.post(
        "/api/journals/folder-transcribe", json=body or {}, headers={CSRF_HEADER_NAME: token}
    )


class TestFolderTranscribeUsesTheCallersFolders:
    def test_the_owners_run_reads_and_writes_the_owners_folders(
        self, transcribe_rig: TranscribeRig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = _folder_transcribe(transcribe_rig, OWNER, monkeypatch)

        assert response.status_code == 200
        assert (transcribe_rig.roots.owner / "je_out" / "mark.txt").read_text() == "je_in"
        assert not (transcribe_rig.roots.other / "je_out").exists()

    def test_another_accounts_run_reads_and_writes_its_own_folders(
        self, transcribe_rig: TranscribeRig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = _folder_transcribe(transcribe_rig, OTHER, monkeypatch)

        assert response.status_code == 200
        assert (transcribe_rig.roots.other / "je_out" / "mark.txt").read_text() == "je_in"
        assert not (transcribe_rig.roots.owner / "je_out").exists()


# ---------------------------------------------------------------------------
# An account without journal folders
# ---------------------------------------------------------------------------

#: (vault connection, account) pairs where the account has no journal folders:
#: no member directory at all, and a vault reached through the local agent —
#: the owner's included.
WITHOUT_FOLDERS = [
    pytest.param(False, NO_VAULT, id="no-vault-directory"),
    pytest.param(True, OTHER, id="local-agent-member"),
    pytest.param(True, OWNER, id="local-agent-owner"),
]


class TestAnAccountWithoutFolders:
    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    async def test_a_single_upload_shows_its_result_and_writes_nothing(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        rig = _rig(tmp_path, local_agent=local_agent)
        _write_pair(rig.owner_root, "style", OWNER_EXEMPLAR_MARK)
        _write_pair(rig.other_root, "style", OWNER_EXEMPLAR_MARK)

        html = _markup(await _upload(rig, user_uid, ("memo.txt", b"bea's words")))

        assert "compiled: bea&#x27;s words" in html or "compiled: bea's words" in html
        assert UNSAVED_OUTPUT_NOTE in html
        assert "/journals/je-out/" not in html
        assert "Save this chat" in html
        assert rig.roots.every_je_out() == []
        assert not any(OWNER_EXEMPLAR_MARK in prompt for prompt in rig.prompts())

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    @pytest.mark.parametrize(
        ("mode", "is_founder", "shown"),
        [
            ("transcribe_only", False, "spoken words"),
            ("transcribe_and_instructions", False, "compiled: spoken words"),
            ("transcribe_only", True, "spoken words"),  # FOUNDER: transcript review
        ],
    )
    async def test_a_single_audio_upload_shows_its_result_and_writes_nothing(
        self,
        tmp_path: Path,
        local_agent: bool,
        user_uid: UserUID,
        mode: str,
        is_founder: bool,
        shown: str,
    ) -> None:
        transcription = MagicMock()
        transcription.transcribe_one = AsyncMock(return_value=Result.ok("spoken words"))
        rig = _rig(tmp_path, local_agent=local_agent, transcription=transcription)
        user = _member()
        user.journal_tier.is_founder.return_value = is_founder
        rig.services.user.get_user = AsyncMock(return_value=Result.ok(user))
        items: FormItems = [
            ("file", UploadFile(file=io.BytesIO(b"audio"), filename="memo.m4a")),
            ("processing_mode", mode),
        ]

        response = await rig.handlers["/journals/upload", "POST"](
            request=_post("/journals/upload", user_uid, items)
        )

        html = _markup(response)
        assert shown in html
        assert "/journals/je-out/" not in html
        assert rig.roots.every_je_out() == []

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    async def test_a_batch_upload_is_refused_before_any_spend(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        rig = _rig(tmp_path, local_agent=local_agent)

        html = _markup(await _upload(rig, user_uid, ("one.txt", b"first"), ("two.txt", b"second")))

        assert NO_JOURNAL_FOLDERS_MESSAGE in html
        rig.llm.generate.assert_not_awaited()
        assert rig.roots.every_je_out() == []

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    async def test_folder_process_is_refused_before_any_spend(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        rig = _rig(tmp_path, local_agent=local_agent)
        for root in (rig.owner_root, rig.other_root):
            (root / "je_in").mkdir()
            (root / "je_in" / "a.txt").write_text("someone's input")

        html = _markup(await _folder_process(rig, user_uid))

        assert NO_JOURNAL_FOLDERS_MESSAGE in html
        rig.llm.generate.assert_not_awaited()
        assert rig.roots.every_je_out() == []

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    @pytest.mark.parametrize("preview_only", [False, True])
    def test_folder_transcribe_is_refused_before_anything_is_read(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        local_agent: bool,
        user_uid: UserUID,
        preview_only: bool,
    ) -> None:
        rig = _transcribe_rig(tmp_path, local_agent=local_agent)

        response = _folder_transcribe(
            rig, user_uid, monkeypatch, body={"preview_only": preview_only}
        )

        assert response.status_code == 422
        assert NO_JOURNAL_FOLDERS_MESSAGE in response.text
        rig.batch.transcribe_batch.assert_not_awaited()
        rig.batch.preview.assert_not_called()

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    def test_every_download_is_not_found(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        rig = _rig(tmp_path, local_agent=local_agent)
        for root in (rig.owner_root, rig.other_root):
            (root / "je_out").mkdir()
            (root / "je_out" / "memo_out.md").write_text("an output")

        response = _download(rig, user_uid, "memo_out.md")

        assert response.status_code == 404
        assert _answer(response) == _answer(_download(rig, OTHER, "never_written_out.md"))


# ---------------------------------------------------------------------------
# The pages offer what the server will do
# ---------------------------------------------------------------------------


def _page_request(path: str, user_uid: UserUID, *, htmx: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        session={"user_uid": user_uid},
        headers={"HX-Request": "true"} if htmx else {},
        cookies={},
        url=SimpleNamespace(path=path),
        query_params={},
        method="GET",
    )


async def _landing_page(tmp_path: Path, user_uid: UserUID, *, local_agent: bool = False) -> str:
    """The ``/journals`` landing as ``user_uid`` sees it (the HTMX body, no chrome)."""
    rig = _rig(tmp_path, local_agent=local_agent)
    user = User(uid=user_uid, title="ada", email="ada@example.com", display_name="Ada")
    rig.services.user.get_user = AsyncMock(return_value=Result.ok(user))
    page = await rig.handlers["/journals", "GET"](_page_request("/journals", user_uid, htmx=True))
    return _markup(page)


async def _submissions_journal_page(
    tmp_path: Path, user_uid: UserUID, *, local_agent: bool = False
) -> str:
    """The ``/submissions/journal`` page as ``user_uid`` sees it."""
    from adapters.inbound.user_entry_ui import create_user_entry_ui_routes

    roots = _roots(tmp_path)
    rt, registered = route_collector()
    create_user_entry_ui_routes(
        rt,
        SimpleNamespace(),
        orchestrator=SimpleNamespace(),
        journal_batch=journal_batch_over(
            roots.owner, owner=OWNER, user_vaults_root=roots.family, local_agent=local_agent
        ),
    )
    page = await registered["/submissions/journal", "GET"](
        _page_request("/submissions/journal", user_uid)
    )
    return _markup(page)


def _file_input(html: str) -> str:
    """The upload form's file picker element."""
    match = re.search(r'<input[^>]*id="file-input"[^>]*>', html)
    assert match, "the form has a file picker"
    return match.group(0)


class TestThePagesOfferWhatTheServerDoes:
    async def test_the_landing_offers_the_owner_a_batch(self, tmp_path: Path) -> None:
        html = await _landing_page(tmp_path, OWNER)

        assert "Upload Folder" in html
        assert "multiple" in _file_input(html)
        assert ONE_FILE_NOTE not in html

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    async def test_the_landing_offers_one_file_without_folders(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        html = await _landing_page(tmp_path, user_uid, local_agent=local_agent)

        assert "Upload Folder" not in html
        assert "multiple" not in _file_input(html)
        assert "webkitdirectory" not in html
        assert ONE_FILE_NOTE in html

    async def test_the_submissions_form_offers_the_owner_a_batch(self, tmp_path: Path) -> None:
        html = await _submissions_journal_page(tmp_path, OWNER)

        assert "Upload Folder" in html
        assert "multiple" in _file_input(html)
        assert ONE_FILE_NOTE not in html

    @pytest.mark.parametrize(("local_agent", "user_uid"), WITHOUT_FOLDERS)
    async def test_the_submissions_form_offers_one_file_without_folders(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        html = await _submissions_journal_page(tmp_path, user_uid, local_agent=local_agent)

        assert "Upload Folder" not in html
        assert "multiple" not in _file_input(html)
        assert "webkitdirectory" not in html
        assert ONE_FILE_NOTE in html


# ---------------------------------------------------------------------------
# Links never lead a journal door out of the account's vault
# ---------------------------------------------------------------------------


def _owners_secret(rig: Rig) -> Path:
    """The owner's output, written as the owner's upload would leave it."""
    (rig.owner_root / "je_out").mkdir(exist_ok=True)
    secret = rig.owner_root / "je_out" / "secret_out.md"
    secret.write_text("the owner's secret")
    return secret


class TestLinksStayInsideTheVault:
    async def test_a_je_out_linked_out_of_the_vault_leaves_no_folders(self, rig: Rig) -> None:
        _owners_secret(rig)
        (rig.other_root / "je_out").symlink_to(rig.owner_root / "je_out")

        download = _download(rig, OTHER, "secret_out.md")
        html = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))

        assert _answer(download) == _answer(_download(rig, OTHER, "never_written_out.md"))
        assert download.status_code == 404
        assert UNSAVED_OUTPUT_NOTE in html
        assert sorted(p.name for p in (rig.owner_root / "je_out").iterdir()) == ["secret_out.md"]

    def test_a_linked_output_file_is_not_found(self, rig: Rig) -> None:
        secret = _owners_secret(rig)
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "secret_out.md").symlink_to(secret)

        download = _download(rig, OTHER, "secret_out.md")

        assert download.status_code == 404
        assert _answer(download) == _answer(_download(rig, OTHER, "never_written_out.md"))

    async def test_an_upload_replaces_a_linked_output_instead_of_writing_through(
        self, rig: Rig
    ) -> None:
        (rig.owner_root / "je_out").mkdir()
        owners = rig.owner_root / "je_out" / "memo_out.md"
        owners.write_text("the owner's words")
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "memo_out.md").symlink_to(owners)

        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        theirs = rig.other_root / "je_out" / "memo_out.md"
        assert owners.read_text() == "the owner's words"
        assert not theirs.is_symlink()
        assert theirs.read_text() == "compiled: ana's words"

    async def test_linked_example_pairs_are_never_read(self, rig: Rig) -> None:
        _write_pair(rig.owner_root, "style", OWNER_EXEMPLAR_MARK)
        for half in ("je_raw", "je_pro"):
            (rig.other_root / half).mkdir()
            (rig.other_root / half / "style.md").symlink_to(rig.owner_root / half / "style.md")

        await _upload(rig, OTHER, ("memo.txt", b"ana's words"))

        assert rig.prompts(), "the compile ran"
        assert not any(OWNER_EXEMPLAR_MARK in prompt for prompt in rig.prompts())

    async def test_folder_process_refuses_a_je_in_link_out_of_the_vault(self, rig: Rig) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "a.txt").write_text("the owner's input")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").symlink_to(rig.owner_root / "je_in" / "a.txt")

        html = _markup(await _folder_process(rig, OTHER))

        assert "are links: a.txt" in html
        rig.llm.generate.assert_not_awaited()
        assert not (rig.other_root / "je_out").exists()

    async def test_folder_process_refuses_a_je_in_link_inside_the_vault_too(self, rig: Rig) -> None:
        (rig.other_root / "notes").mkdir()
        (rig.other_root / "notes" / "b.txt").write_text("ana's input")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "b.txt").symlink_to(rig.other_root / "notes" / "b.txt")

        html = _markup(await _folder_process(rig, OTHER))

        assert "are links: b.txt" in html
        rig.llm.generate.assert_not_awaited()

    @pytest.mark.parametrize("inside_the_vault", [False, True])
    async def test_a_batch_upload_refuses_while_je_out_holds_a_link(
        self, rig: Rig, inside_the_vault: bool
    ) -> None:
        # Inside the vault, the link would carry a transcript into a synced note.
        if inside_the_vault:
            (rig.other_root / "knowledge").mkdir()
            target = rig.other_root / "knowledge" / "note.md"
            target.write_text("ana's note")
        else:
            target = _owners_secret(rig)
        before = target.read_text()
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "one.txt").symlink_to(target)

        html = _markup(await _upload(rig, OTHER, ("one.txt", b"first"), ("two.txt", b"second")))

        assert "are links: one.txt" in html
        rig.llm.generate.assert_not_awaited()
        assert target.read_text() == before

    @pytest.mark.parametrize("preview_only", [False, True])
    def test_folder_transcribe_refuses_a_je_in_link_out_of_the_vault(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preview_only: bool
    ) -> None:
        rig = _transcribe_rig(tmp_path)
        (rig.roots.owner / "je_in" / "a.mp3").write_bytes(b"owner audio")
        (rig.roots.other / "je_in" / "a.mp3").symlink_to(rig.roots.owner / "je_in" / "a.mp3")

        response = _folder_transcribe(rig, OTHER, monkeypatch, body={"preview_only": preview_only})

        assert response.status_code == 422
        assert "are links: a.mp3" in response.text
        rig.batch.transcribe_batch.assert_not_awaited()
        rig.batch.preview.assert_not_called()


# ---------------------------------------------------------------------------
# The owner's vault directory must exist
# ---------------------------------------------------------------------------


class TestAnAbsentOwnerVault:
    async def test_an_absent_vault_root_is_never_created(self, rig: Rig) -> None:
        rig.owner_root.rmdir()

        single = _markup(await _upload(rig, OWNER, ("memo.txt", b"the owner's words")))
        batch = _markup(await _upload(rig, OWNER, ("one.txt", b"a"), ("two.txt", b"b")))

        assert UNSAVED_OUTPUT_NOTE in single
        assert NO_JOURNAL_FOLDERS_MESSAGE in batch
        assert not rig.owner_root.exists()


# ---------------------------------------------------------------------------
# The download is never kept by a shared cache
# ---------------------------------------------------------------------------


class TestTheDownloadIsNeverCached:
    async def test_a_served_output_is_private_and_no_store(self, rig: Rig) -> None:
        await _upload(rig, OWNER, ("memo.txt", b"the owner's words"))

        response = _download(rig, OWNER, "memo_out.md")

        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"


# ---------------------------------------------------------------------------
# The submissions form keeps its target for the next upload
# ---------------------------------------------------------------------------


class TestTheUploadTargetSurvivesAResult:
    @pytest.mark.parametrize(("local_agent", "user_uid"), [*WITHOUT_FOLDERS, (False, OWNER)])
    async def test_the_submissions_form_gets_a_new_upload_status(
        self, tmp_path: Path, local_agent: bool, user_uid: UserUID
    ) -> None:
        rig = _rig(tmp_path, local_agent=local_agent)

        first = _markup(await _upload(rig, user_uid, ("one.txt", b"first")))
        second = _markup(await _upload(rig, user_uid, ("two.txt", b"second")))

        for html in (first, second):
            assert re.match(r'\s*<div id="upload-status"', html), html[:120]
            assert 'id="journal-workspace"' in html

    async def test_the_landing_form_retargets_the_workspace(self, rig: Rig) -> None:
        # Control: the /journals landing posts workspace_target and the result
        # goes to the centre workspace, not back into the panel.
        items: FormItems = [
            ("file", UploadFile(file=io.BytesIO(b"words"), filename="memo.txt")),
            ("processing_mode", "instructions_only"),
            ("workspace_target", "1"),
        ]

        response = await rig.handlers["/journals/upload", "POST"](
            request=_post("/journals/upload", OTHER, items)
        )

        assert response.headers["HX-Retarget"] == "#journal-workspace"
        assert not re.match(r'\s*<div id="upload-status"', _markup(response))


# ---------------------------------------------------------------------------
# A folder SKUEL cannot use is no folder at all
# ---------------------------------------------------------------------------


class TestUnusableFolders:
    async def test_a_je_out_linked_inside_the_vault_leaves_no_folders(self, rig: Rig) -> None:
        # An output would otherwise land in a folder the vault sync reads.
        (rig.other_root / "knowledge").mkdir()
        (rig.other_root / "je_out").symlink_to(rig.other_root / "knowledge")

        html = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))
        batch = _markup(await _upload(rig, OTHER, ("one.txt", b"a"), ("two.txt", b"b")))

        assert UNSAVED_OUTPUT_NOTE in html
        assert NO_JOURNAL_FOLDERS_MESSAGE in batch
        assert list((rig.other_root / "knowledge").iterdir()) == []

    async def test_a_je_out_that_is_a_file_leaves_no_folders(self, rig: Rig) -> None:
        (rig.other_root / "je_out").write_text("not a folder")

        html = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))
        batch = _markup(await _upload(rig, OTHER, ("one.txt", b"a"), ("two.txt", b"b")))

        assert UNSAVED_OUTPUT_NOTE in html
        assert "compiled: ana" in html
        assert NO_JOURNAL_FOLDERS_MESSAGE in batch
        assert (rig.other_root / "je_out").read_text() == "not a folder"

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes through any mode")
    async def test_a_vault_skuel_cannot_write_leaves_no_folders(self, rig: Rig) -> None:
        rig.other_root.chmod(0o555)
        try:
            html = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))
            batch = _markup(await _upload(rig, OTHER, ("one.txt", b"a"), ("two.txt", b"b")))
        finally:
            rig.other_root.chmod(0o755)

        assert UNSAVED_OUTPUT_NOTE in html
        assert "compiled: ana" in html
        assert NO_JOURNAL_FOLDERS_MESSAGE in batch

    async def test_a_failed_write_shows_the_paid_result_on_the_page(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _disk_full(*args: object, **kwargs: object) -> str:
            raise OSError("No space left on device")

        monkeypatch.setattr(rig.services.journal_batch, "write_output", _disk_full)

        html = _markup(await _upload(rig, OTHER, ("memo.txt", b"ana's words")))

        assert UNSAVED_OUTPUT_NOTE in html
        assert "compiled: ana" in html
        assert "Upload failed" not in html

    def test_a_je_out_swapped_for_a_link_after_lookup_is_never_written_through(
        self, tmp_path: Path
    ) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None
        (roots.owner / "je_out").mkdir()
        (roots.other / "je_out").symlink_to(roots.owner / "je_out")

        with (
            service.hold(folders) as held,
            pytest.raises(OSError, match="output folder changed during the run"),
        ):
            service.write_output(held, "memo", "_out.md", "ana's words")

        assert list((roots.owner / "je_out").iterdir()) == []

    def test_a_je_out_linked_after_the_hold_is_never_written_through(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None
        (roots.owner / "je_out").mkdir()

        with service.hold(folders) as held:
            # Not made yet when held; a link appears before the first write.
            (roots.other / "je_out").symlink_to(roots.owner / "je_out")
            with pytest.raises(OSError, match="output folder changed during the run"):
                service.write_output(held, "memo", "_out.md", "ana's words")

        assert list((roots.owner / "je_out").iterdir()) == []


# ---------------------------------------------------------------------------
# A refused batch spends no quota
# ---------------------------------------------------------------------------


def _quota_left(user_uid: UserUID) -> int:
    """Units ``user_uid`` may still record today (each probe records one)."""
    left = 0
    while left <= LLMQuota.DAILY_LIMIT and llm_quota_allowed(user_uid):
        left += 1
    return left


class TestARefusedBatchSpendsNoQuota:
    async def test_folder_process_refused_for_a_link_spends_none(self, rig: Rig) -> None:
        _owners_secret(rig)
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").symlink_to(rig.owner_root / "je_out" / "secret_out.md")

        html = _markup(await _folder_process(rig, OTHER))

        assert "are links" in html
        assert _quota_left(OTHER) == LLMQuota.DAILY_LIMIT

    async def test_a_batch_upload_refused_for_a_link_spends_none(self, rig: Rig) -> None:
        secret = _owners_secret(rig)
        (rig.other_root / "je_out").mkdir()
        (rig.other_root / "je_out" / "one.txt").symlink_to(secret)

        html = _markup(await _upload(rig, OTHER, ("one.txt", b"first"), ("two.txt", b"second")))

        assert "are links" in html
        assert _quota_left(OTHER) == LLMQuota.DAILY_LIMIT

    async def test_a_batch_that_runs_spends_one_unit(self, rig: Rig) -> None:
        # Control: the probe above can see a unit spent.
        await _upload(rig, OTHER, ("one.txt", b"first"), ("two.txt", b"second"))

        assert _quota_left(OTHER) == LLMQuota.DAILY_LIMIT - 1


class TestTheDownloadMissIsNeverCached:
    def test_a_miss_is_private_and_no_store(self, rig: Rig) -> None:
        response = _download(rig, OTHER, "never_written_out.md")

        assert response.status_code == 404
        assert response.headers["cache-control"] == "private, no-store"


# ---------------------------------------------------------------------------
# What the write keeps
# ---------------------------------------------------------------------------


class TestTheWriteKeeps:
    async def test_a_rewritten_output_keeps_its_permissions(self, rig: Rig) -> None:
        (rig.other_root / "je_out").mkdir()
        private = rig.other_root / "je_out" / "memo_out.md"
        private.write_text("first draft")
        private.chmod(0o600)

        await _upload(rig, OTHER, ("memo.txt", b"second draft"))

        assert private.read_text() == "compiled: second draft"
        assert private.stat().st_mode & 0o777 == 0o600

    async def test_a_long_name_that_fits_the_folder_is_written(self, rig: Rig) -> None:
        stem = "a" * 240  # the output name, {stem}_out.md, is 247 bytes of 255

        await _upload(rig, OTHER, (f"{stem}.txt", b"ana's words"))

        assert (rig.other_root / "je_out" / f"{stem}_out.md").read_text() == (
            "compiled: ana's words"
        )

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes through any mode")
    async def test_a_je_out_that_cannot_be_searched_leaves_no_folders(self, rig: Rig) -> None:
        (rig.other_root / "je_out").mkdir(mode=0o600)
        try:
            batch = _markup(await _upload(rig, OTHER, ("one.txt", b"a"), ("two.txt", b"b")))
        finally:
            (rig.other_root / "je_out").chmod(0o755)

        assert NO_JOURNAL_FOLDERS_MESSAGE in batch


# ---------------------------------------------------------------------------
# A folder swapped for a link during a run is checked again at each read
# ---------------------------------------------------------------------------


def _swap_for_link(folder: Path, target: Path) -> None:
    """Replace ``folder`` with a link to ``target``, as a vault sync could mid-run."""
    if folder.exists():
        folder.rename(folder.with_name(folder.name + "_before"))
    folder.symlink_to(target, target_is_directory=True)


def _llm_that_first(rig: Rig, act: Callable[[], None], *, first: Result[str] | None = None) -> None:
    """The rig's LLM runs ``act`` during its first call (then answers ``first`` if given)."""
    calls = 0
    echo = rig.llm.generate.side_effect

    async def _generate(*, prompt: str, model: str, max_tokens: int) -> Result[str]:
        nonlocal calls
        calls += 1
        if calls == 1:
            act()
            if first is not None:
                return first
        result: Result[str] = await echo(prompt=prompt, model=model, max_tokens=max_tokens)
        return result

    rig.llm.generate.side_effect = _generate


def _prompts(rig: Rig) -> str:
    return "\n".join(call.kwargs["prompt"] for call in rig.llm.generate.await_args_list)


class TestAFolderSwappedDuringARun:
    async def test_example_folders_linked_mid_run_are_not_read(self, rig: Rig) -> None:
        _write_pair(rig.owner_root, "sample", "OWNER")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("first")
        (rig.other_root / "je_in" / "b.txt").write_text("second")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_raw", rig.owner_root / "je_raw")
            _swap_for_link(rig.other_root / "je_pro", rig.owner_root / "je_pro")

        _llm_that_first(rig, _swap)

        await _folder_process(rig, OTHER)

        assert rig.llm.generate.await_count == 2
        assert "OWNER" not in _prompts(rig)

    async def test_an_input_folder_linked_mid_run_is_not_read(self, rig: Rig) -> None:
        (rig.owner_root / "je_in").mkdir()
        (rig.owner_root / "je_in" / "b.txt").write_text("the owner's words")
        (rig.other_root / "je_in").mkdir()
        (rig.other_root / "je_in" / "a.txt").write_text("first")
        (rig.other_root / "je_in" / "b.txt").write_text("second")

        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_in", rig.owner_root / "je_in")

        _llm_that_first(rig, _swap)

        html = _markup(await _folder_process(rig, OTHER))

        assert "1 processed, 1 failed" in html
        assert "the owner's words" not in _prompts(rig)

    async def test_a_transcript_folder_linked_mid_run_is_not_read(self, tmp_path: Path) -> None:
        transcription = MagicMock()
        rig = _rig(tmp_path, transcription=transcription)
        (rig.owner_root / "je_out").mkdir()
        # Both names: the run reads its transcripts back in no fixed order.
        for name in ("a.txt", "b.txt"):
            (rig.owner_root / "je_out" / name).write_text("the owner's transcript")

        async def _transcribe(
            input_dir: HeldFolder, output_dir: HeldFolder, **_: object
        ) -> Result[object]:
            names = ("a.mp3", "b.mp3")
            for name in names:
                output_dir.replace_text(Path(name).with_suffix(".txt").name, f"spoken {name}")
            return Result.ok(
                SimpleNamespace(
                    total_files=2,
                    succeeded=2,
                    failed=0,
                    skipped=0,
                    results=[{"name": n, "status": "success"} for n in names],
                    errors=[],
                )
            )

        transcription.transcribe_batch = AsyncMock(side_effect=_transcribe)
        (rig.other_root / "je_in").mkdir()
        for name in ("a.mp3", "b.mp3"):
            (rig.other_root / "je_in" / name).write_bytes(b"audio")

        # The first compile fails, so nothing is written before the second read.
        def _swap() -> None:
            _swap_for_link(rig.other_root / "je_out", rig.owner_root / "je_out")

        _llm_that_first(
            rig, _swap, first=Result.fail(Errors.integration(service="llm", message="down"))
        )

        await rig.handlers["/journals/folder-process", "POST"](
            request=_post(
                "/journals/folder-process",
                OTHER,
                [("processing_mode", "transcribe_and_instructions"), ("instruction_content", "x")],
            )
        )

        assert rig.llm.generate.await_count == 1
        assert "the owner's transcript" not in _prompts(rig)
