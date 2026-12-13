"""A vault is admitted by identity: no request holds a directory the registry did not admit.

``VaultRegistry.admit`` answers with the root's device and inode, taken by the
same look its overlap checks compare. The journal door holds the root only when
the directory it opened is that one, and each place check asks the registry
again (``VaultRegistry.admitted_root``) and compares identities. The vault sync
records the admission's identity, never a later look.

Two accounts: the owner (``mike``, the primary vault) and a member (``ana``,
``{user_vaults}/ana``). Each cell puts ana's root in one state at one moment and
asserts what the request does, and that none of the owner's files is read or
written.

The states of ana's root:

- **in place** — the control;
- **replaced by a directory** — renamed away, a new directory made at its name;
- **replaced by a link** — renamed away, a link to the owner's vault at its name;
- **another vault (mounted)** — a bind mount of the owner's vault at its name,
  played by ``stat`` and ``open`` answering the owner's directory there;
- **another vault (moved in)** — the owner's directory itself moved to its name:
  the identity a mount shows, with real descriptors, and no path check left to
  see it (the owner's own path is empty);
- **gone** — renamed away.

The moments, and what each state gets there:

==================  =============  ===========  ============  ==============  ======
moment              replaced: dir  replaced:    another:      another:        gone
                                   link         mounted       moved in
==================  =============  ===========  ============  ==============  ======
1 lookup            admitted (its  no folders   no folders    admitted (its   no
  (``folders_for``) own directory                             own directory   folders
                    now)                                      now)
2 open (``hold``)   folders        folders      folders       folders         folders
                    changed        changed      changed       changed         changed
3 place check       not in place;  not in       not in        not in place;   not in
                    no ``je_out``  place        place         no ``je_out``   place
4 read / write      the folder     the folder   the folder    the folder      the
  (folder run)      changed: not   changed      changed       changed         folder
                    paid, not                                                 changed
                    delivered
sync, before the    not found,     not found    not found     not found       not
first read          nothing read                                              found
==================  =============  ===========  ============  ==============  ======

"Folders changed" is ``JournalFoldersChangedError``: the door answers as for an
account whose folders went away. The cells only identity catches — a directory
put at the name, the owner's moved in — are the ones a path check passes.

A cancelled batch keeps its handles: the audio read runs in a worker thread
through the worker's own copy of the input folder's descriptor, so a request
cancelled during the read, which closes its folders without waiting for the
thread, leaves the worker reading the folder it was handed.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from adapters.inbound.rate_limit import reset_buckets_for_testing
from core.models.type_hints import UserUID
from core.services.journal.journal_batch_service import (
    JournalFolders,
    JournalFoldersChangedError,
    OutputFolderChangedError,
)
from core.services.transcription.batch_transcription_service import BatchTranscriptionService
from core.services.vault import vault_descriptor
from core.services.vault.vault_descriptor import AdmittedVault, VaultKind, VaultRegistry
from core.utils.held_folder import FolderReplacedError, HeldFolder, _WorkerCopy
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.journal_folders import journal_batch_over
from tests.unit.adapters.test_journal_folders_per_user import (
    OTHER,
    OWNER,
    Rig,
    Roots,
    _folder_process,
    _markup,
    _rig,
    _roots,
)
from tests.unit.adapters.test_journal_run_holds_its_folders import (
    OWNER_AUDIO,
    OWNER_TEXT,
    ReadingTranscriber,
    _swap_at_the_read,
    _swap_before_each_write,
)
from tests.unit.services.vault.test_vault_roots_one_account_each import (
    MEMBER,
    _mount,
    _real_member,
    _reconciler,
    _registry,
)
from tests.unit.services.vault.test_vault_roots_one_account_each import (
    OWNER as VAULT_OWNER,
)

# ---------------------------------------------------------------------------
# The states of a member's root
# ---------------------------------------------------------------------------

#: Puts the member's root (first) in a state; the owner's root is second. Returns
#: where the owner's directory is afterwards.
State = Callable[[Path, Path, pytest.MonkeyPatch], Path]


def _moved_away(member: Path) -> Path:
    away = member.parent.parent / f"{member.name}_moved"
    member.rename(away)
    return away


def _in_place(member: Path, owner: Path, _mp: pytest.MonkeyPatch) -> Path:
    return owner


def _replaced_by_a_directory(member: Path, owner: Path, _mp: pytest.MonkeyPatch) -> Path:
    _moved_away(member)
    member.mkdir()
    return owner


def _replaced_by_a_link(member: Path, owner: Path, _mp: pytest.MonkeyPatch) -> Path:
    _moved_away(member)
    member.symlink_to(owner, target_is_directory=True)
    return owner


def _another_vault_mounted(member: Path, owner: Path, mp: pytest.MonkeyPatch) -> Path:
    """A bind mount of ``owner`` at ``member``: its name looks at, and opens, the owner's directory."""
    _mount(mp, member, owner)
    alias = member.resolve()
    real_open = os.open

    def _open(path: object, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if dir_fd is None and isinstance(path, str | os.PathLike) and Path(path) == alias:
            path = owner
        return real_open(path, flags, mode, dir_fd=dir_fd)  # type: ignore[arg-type]

    mp.setattr(os, "open", _open)
    return owner


def _another_vault_moved_in(member: Path, owner: Path, _mp: pytest.MonkeyPatch) -> Path:
    _moved_away(member)
    owner.rename(member)
    return member


def _gone(member: Path, owner: Path, _mp: pytest.MonkeyPatch) -> Path:
    _moved_away(member)
    return owner


CHANGED = [
    pytest.param(_replaced_by_a_directory, id="replaced-by-a-directory"),
    pytest.param(_replaced_by_a_link, id="replaced-by-a-link"),
    pytest.param(_another_vault_mounted, id="another-vault-mounted"),
    pytest.param(_another_vault_moved_in, id="another-vault-moved-in"),
    pytest.param(_gone, id="gone"),
]


def _owners_files(owner: Path) -> dict[str, bytes]:
    """Every file under the owner's directory, by relative path, with its bytes."""
    return {
        str(path.relative_to(owner)): path.read_bytes()
        for path in sorted(owner.rglob("*"))
        if path.is_file()
    }


def _seed_owner(roots: Roots) -> dict[str, bytes]:
    for folder in ("je_in", "je_out", "je_raw", "je_pro"):
        (roots.owner / folder).mkdir(exist_ok=True)
    (roots.owner / "je_in" / "a.txt").write_text(OWNER_TEXT)
    (roots.owner / "je_out" / "secret_out.md").write_text(OWNER_TEXT)
    return _owners_files(roots.owner)


def _open_descriptors() -> int:
    """How many descriptors this process has open."""
    return sum(1 for _ in Path("/proc/self/fd").iterdir())


def _identity(path: Path) -> tuple[int, int]:
    status = path.stat(follow_symlinks=False)
    return (status.st_dev, status.st_ino)


# ---------------------------------------------------------------------------
# 1. The lookup
# ---------------------------------------------------------------------------


class TestTheLookup:
    def test_control_the_admitted_identity_is_the_root_directorys(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)

        folders = service.folders_for(OTHER)

        assert folders is not None
        assert folders.root == roots.other.resolve()
        assert folders.identity == _identity(roots.other)

    @pytest.mark.parametrize(
        ("state", "admitted"),
        [
            pytest.param(_replaced_by_a_directory, True, id="replaced-by-a-directory"),
            pytest.param(_replaced_by_a_link, False, id="replaced-by-a-link"),
            pytest.param(_another_vault_mounted, False, id="another-vault-mounted"),
            pytest.param(_another_vault_moved_in, True, id="another-vault-moved-in"),
            pytest.param(_gone, False, id="gone"),
        ],
    )
    def test_a_root_is_admitted_only_as_the_directory_at_its_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State, admitted: bool
    ) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)

        state(roots.other, roots.owner, monkeypatch)
        folders = service.folders_for(OTHER)

        if not admitted:
            assert folders is None
            return
        # Admitted: the directory now at the name, which no other root holds,
        # is the member's own — and the identity is that directory's.
        assert folders is not None
        assert folders.identity == _identity(roots.other)

    def test_a_root_that_changes_while_it_is_checked_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The checks judge one look at the root; a root swapped while they run
        # is not the directory they judged.
        roots = _roots(tmp_path)
        registry = journal_batch_over(
            roots.owner, owner=OWNER, user_vaults_root=roots.family
        )._vault_registry
        assert registry.admitted_root(VaultKind.PERSONAL, OTHER) is not None  # control
        checking = VaultRegistry._refusal

        def _swap_during_the_checks(self: VaultRegistry, *args: object, **kwargs: object) -> object:
            answer = checking(self, *args, **kwargs)  # type: ignore[arg-type]
            _replaced_by_a_directory(roots.other, roots.owner, monkeypatch)
            return answer

        monkeypatch.setattr(VaultRegistry, "_refusal", _swap_during_the_checks)

        assert registry.admitted_root(VaultKind.PERSONAL, OTHER) is None


class TestTheOneLook:
    def test_every_check_judges_the_path_the_look_was_taken_at(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # VAULT_ROOT may be a link: the checks judge where it landed when it
        # was looked at, never the link resolved a second time.
        target = tmp_path / "disk" / "vault"
        target.mkdir(parents=True)
        vault_root = tmp_path / "vault_root"
        vault_root.symlink_to(target, target_is_directory=True)
        family = tmp_path / "user_vaults"
        family.mkdir()
        registry = journal_batch_over(
            vault_root, owner=OWNER, user_vaults_root=family
        )._vault_registry
        judged: list[Path] = []
        overlap, personal_overlap = (
            vault_descriptor.roots_overlap,
            vault_descriptor.personal_roots_overlap,
        )

        def _roots_overlap(first: Path, *args: object, **kwargs: object) -> bool:
            judged.append(first)
            return overlap(first, *args, **kwargs)  # type: ignore[arg-type]

        def _personal_roots_overlap(first: Path, *args: object, **kwargs: object) -> bool:
            judged.append(first)
            return personal_overlap(first, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(vault_descriptor, "roots_overlap", _roots_overlap)
        monkeypatch.setattr(vault_descriptor, "personal_roots_overlap", _personal_roots_overlap)

        admitted = registry.admitted_root(VaultKind.PERSONAL, OWNER)

        assert admitted is not None and admitted.path == target.resolve()
        assert judged and set(judged) == {target.resolve()}

    def test_a_root_absent_when_looked_at_that_cannot_be_looked_at_after_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An absent composed root is admitted with no identity; one whose second
        # look fails for any other reason is not admitted as absent.
        vault_root = tmp_path / "not_made_yet"
        registry = journal_batch_over(vault_root, owner=OWNER)._vault_registry
        control = registry.admitted_root(VaultKind.PERSONAL, OWNER)
        assert control is not None and control.identity is None
        real_stat = Path.stat
        looks: list[Path] = []
        landed = vault_root.resolve()

        def _second_look_fails(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == landed:
                looks.append(path)
                if len(looks) > 1:
                    raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", _second_look_fails)

        assert registry.admitted_root(VaultKind.PERSONAL, OWNER) is None
        assert len(looks) >= 2


# ---------------------------------------------------------------------------
# 2. The open
# ---------------------------------------------------------------------------


class TestTheOpen:
    def test_control_the_admitted_root_is_held(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        with service.hold(folders) as held:
            assert held.root_still_in_place()

    @pytest.mark.parametrize("state", CHANGED)
    def test_a_root_changed_between_lookup_and_open_is_never_held(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State
    ) -> None:
        roots = _roots(tmp_path)
        before = _seed_owner(roots)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        owner_now = state(roots.other, roots.owner, monkeypatch)

        with pytest.raises(JournalFoldersChangedError), service.hold(folders):
            pytest.fail("the request held a directory the registry did not admit")
        assert _owners_files(owner_now) == before

    @pytest.mark.parametrize(
        "state",
        [
            pytest.param(_replaced_by_a_directory, id="replaced-by-a-directory"),
            pytest.param(_another_vault_moved_in, id="another-vault-moved-in"),
        ],
    )
    def test_the_open_refuses_another_directory_even_if_the_registry_would_admit_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State
    ) -> None:
        # The open is checked on its own: a re-admission that answers yes does
        # not make the directory opened the one the lookup admitted.
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        def _admits_anything(_folders: JournalFolders) -> bool:
            return True

        monkeypatch.setattr(service, "_still_admits", _admits_anything)
        state(roots.other, roots.owner, monkeypatch)

        with pytest.raises(JournalFoldersChangedError), service.hold(folders):
            pytest.fail("the open held a directory the registry did not admit")

    def test_a_folder_opened_as_another_directory_is_closed_again(self, tmp_path: Path) -> None:
        (tmp_path / "admitted").mkdir()
        (tmp_path / "other").mkdir()
        admitted = _identity(tmp_path / "admitted")
        open_before = _open_descriptors()

        with pytest.raises(FolderReplacedError):
            HeldFolder.open(tmp_path / "other", identity=admitted)

        assert _open_descriptors() == open_before
        with HeldFolder.open(tmp_path / "admitted", identity=admitted) as held:  # control
            assert held.identity == admitted


# ---------------------------------------------------------------------------
# 3. Each place check
# ---------------------------------------------------------------------------


class TestEachPlaceCheck:
    def test_control_a_root_in_place_is_still_admitted(self, tmp_path: Path) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        with service.hold(folders) as held:
            assert service._still_admits(folders)
            assert held.root_still_in_place()
            assert held.je_out().still_in_place()

    @pytest.mark.parametrize("state", CHANGED)
    def test_a_root_changed_during_the_request_is_no_longer_in_place(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State
    ) -> None:
        roots = _roots(tmp_path)
        before = _seed_owner(roots)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        with service.hold(folders) as held:
            owner_now = state(roots.other, roots.owner, monkeypatch)
            # The registry, asked again, does not admit the directory held.
            assert not service._still_admits(folders)
            assert not held.root_still_in_place()
            with pytest.raises(OutputFolderChangedError):
                held.je_out()

        assert _owners_files(owner_now) == before

    def test_a_re_admission_compares_the_directory_not_only_the_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The path is admitted again (a directory of the member's own sits at
        # it); the directory there is not the one admitted, so it is not in place.
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None

        _replaced_by_a_directory(roots.other, roots.owner, monkeypatch)

        now = service._vault_registry.admitted_root(VaultKind.PERSONAL, OTHER)
        assert now is not None and now.path == folders.root  # the path is still admitted
        assert not service._still_admits(folders)

    def test_a_re_admission_builds_no_descriptor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        roots = _roots(tmp_path)
        service = journal_batch_over(roots.owner, owner=OWNER, user_vaults_root=roots.family)
        folders = service.folders_for(OTHER)
        assert folders is not None
        factory = MagicMock(side_effect=AssertionError("a place check built a descriptor"))
        monkeypatch.setattr(service._vault_registry, "_factory", factory)

        with service.hold(folders) as held:
            assert held.root_still_in_place()

        factory.assert_not_called()


# ---------------------------------------------------------------------------
# 4. Each read and write of a folder run
# ---------------------------------------------------------------------------


def _seed_run(rig: Rig) -> dict[str, bytes]:
    before = _seed_owner(rig.roots)
    (rig.other_root / "je_in").mkdir()
    (rig.other_root / "je_in" / "a.txt").write_text("ana's words")
    return before


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    # folder-process allows five runs a minute per account.
    reset_buckets_for_testing()
    return _rig(tmp_path)


class TestEachReadAndWrite:
    async def test_control_the_members_run_is_delivered(self, rig: Rig) -> None:
        _seed_run(rig)

        markup = _markup(await _folder_process(rig, OTHER))

        assert "1 processed, 0 failed" in markup
        assert (rig.other_root / "je_out" / "a_out.md").read_text() == "compiled: ana's words"

    @pytest.mark.parametrize("state", CHANGED)
    async def test_a_root_changed_at_the_read_is_not_paid_for(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch, state: State
    ) -> None:
        before = _seed_run(rig)
        where: list[Path] = []

        def _change() -> None:
            where.append(state(rig.other_root, rig.owner_root, monkeypatch))

        reads = _swap_at_the_read(monkeypatch, "je_in", _change)

        markup = _markup(await _folder_process(rig, OTHER))

        # The read went through the folder held: the member's own words.
        assert reads == {"a.txt": "ana's words"}
        assert "the output folder changed during the run" in markup
        rig.llm.generate.assert_not_awaited()
        assert OWNER_TEXT not in "".join(rig.prompts())
        assert _owners_files(where[0]) == before

    @pytest.mark.parametrize("state", CHANGED)
    async def test_a_root_changed_at_the_write_is_not_reported_delivered(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch, state: State
    ) -> None:
        before = _seed_run(rig)
        where: list[Path] = []

        def _change() -> None:
            where.append(state(rig.other_root, rig.owner_root, monkeypatch))

        _swap_before_each_write(monkeypatch, "je_out", _change)

        markup = _markup(await _folder_process(rig, OTHER))

        assert "the output folder changed during the run" in markup
        assert "1 processed" not in markup
        assert _owners_files(where[0]) == before


# ---------------------------------------------------------------------------
# The vault sync: the identity recorded is the admission's
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", [pytest.param(_in_place, id="in-place"), *CHANGED])
async def test_a_sync_reads_nothing_once_its_root_is_not_the_directory_admitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: State
) -> None:
    # The root changes the moment the admission returns, before the sync takes
    # its lock and reads its consent: a look taken after the lookup would
    # record the new directory as the one admitted.
    layout = _real_member(tmp_path)
    registry = _registry(layout)
    reconciler, ingestion, _ = _reconciler(registry, consented=True)
    admitting = registry.admit

    def _admit_then_change(kind: VaultKind, user_uid: UserUID) -> Result[AdmittedVault]:
        admitted = admitting(kind, user_uid)
        state(layout.family / MEMBER, layout.primary, monkeypatch)
        return admitted

    monkeypatch.setattr(registry, "admit", _admit_then_change)

    result = await reconciler.sync(VaultKind.PERSONAL, MEMBER)

    if state is _in_place:
        ingestion.ingest_directory.assert_awaited()  # control: the sync reached its ingest
        return
    assert result.is_error and result.expect_error().category is ErrorCategory.NOT_FOUND
    ingestion.ingest_directory.assert_not_awaited()


def test_the_owners_root_is_admitted_with_its_identity(tmp_path: Path) -> None:
    layout = _real_member(tmp_path)

    admitted = _registry(layout).admit(VaultKind.PERSONAL, VAULT_OWNER)

    assert admitted.is_ok
    assert admitted.value.root.identity == _identity(layout.primary)


# ---------------------------------------------------------------------------
# A cancelled batch keeps its handles until its reads finish
# ---------------------------------------------------------------------------


class _HeldRead:
    """``HeldFolder.read_bytes`` held at its start until ``go``, recording what it read.

    ``done`` is set once the worker's whole read has ended, its copy of the
    descriptor closed with it.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started = threading.Event()
        self.go = threading.Event()
        self.done = threading.Event()
        self.read: list[bytes] = []
        reading = HeldFolder.read_bytes
        working = _WorkerCopy.read_bytes

        def _held(folder: HeldFolder, name: str) -> bytes:
            self.started.set()
            self.go.wait(5)
            data = reading(folder, name)
            self.read.append(data)
            return data

        def _worker(copy: _WorkerCopy, name: str) -> bytes:
            try:
                return working(copy, name)
            finally:
                self.done.set()

        monkeypatch.setattr(HeldFolder, "read_bytes", _held)
        monkeypatch.setattr(_WorkerCopy, "read_bytes", _worker)


class TestACancelledBatchKeepsItsHandles:
    async def test_a_read_cancelled_mid_open_reads_the_folder_it_was_handed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        member_in = tmp_path / "member_in"
        member_in.mkdir()
        (member_in / "a.mp3").write_bytes(b"ana-audio")
        owner_in = tmp_path / "owner_in"
        owner_in.mkdir()
        (owner_in / "a.mp3").write_bytes(OWNER_AUDIO)
        (tmp_path / "out").mkdir()
        read = _HeldRead(monkeypatch)
        transcriber = ReadingTranscriber()
        service = BatchTranscriptionService(deepgram_adapter=transcriber)
        open_before = _open_descriptors()

        held_in = HeldFolder.open(member_in)
        held_out = HeldFolder.open(tmp_path / "out")
        run = asyncio.create_task(service.transcribe_batch(held_in, held_out, skip_existing=False))
        assert await asyncio.to_thread(read.started.wait, 5)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        # The request ends: its folders close while the worker is still reading,
        # and their descriptor numbers go to the next files opened — the owner's.
        held_in.close()
        held_out.close()
        reused = [os.open(owner_in, os.O_RDONLY | os.O_DIRECTORY) for _ in range(4)]
        try:
            read.go.set()
            assert await asyncio.to_thread(read.done.wait, 5)
        finally:
            for fd in reused:
                os.close(fd)

        assert read.read == [b"ana-audio"]
        assert transcriber.received == []
        assert _open_descriptors() == open_before

    def test_a_read_cancelled_before_its_worker_starts_leaves_no_descriptor_open(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # On a loop of its own, whose one worker is taken: the read queues
        # behind it and is cancelled before any worker starts it.
        (tmp_path / "a.mp3").write_bytes(b"ana-audio")
        read = _HeldRead(monkeypatch)
        busy = threading.Event()
        released = threading.Event()

        def _occupy() -> None:
            busy.set()
            released.wait(5)

        async def _queue_and_cancel(loop: asyncio.AbstractEventLoop) -> tuple[int, int]:
            occupied = loop.run_in_executor(None, _occupy)
            assert busy.wait(5)
            open_before = _open_descriptors()
            with HeldFolder.open(tmp_path) as held:
                pending = asyncio.create_task(held.read_bytes_in_thread("a.mp3"))
                await asyncio.sleep(0)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            released.set()
            await occupied
            # Counted on this loop: closing it closes its own descriptors too.
            return open_before, _open_descriptors()

        with ThreadPoolExecutor(max_workers=1) as workers, asyncio.Runner() as runner:
            loop = runner.get_loop()
            loop.set_default_executor(workers)
            try:
                open_before, open_after = runner.run(_queue_and_cancel(loop))
            finally:
                released.set()

        assert not read.started.is_set()
        assert open_after == open_before

    async def test_control_a_read_that_completes_closes_its_copy(self, tmp_path: Path) -> None:
        (tmp_path / "a.mp3").write_bytes(b"ana-audio")

        with HeldFolder.open(tmp_path) as held:
            open_before = _open_descriptors()
            assert await held.read_bytes_in_thread("a.mp3") == b"ana-audio"
            assert _open_descriptors() == open_before
