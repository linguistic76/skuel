"""A vault sync writes into no note whose own edits it has not read.

The outbound half writes SKUEL's side of a task line back (🆔, ``[x] ✅ date``, the
un-check of a reopened task) on the premise that the inbound half has read the line first.
A note the inbound half did not take holds edits nobody has read, so the outbound half
leaves it alone:

- a note refused for its content, in every folder: the box its owner has just unchecked
  stays unchecked, sync after sync, while the note beside it is written as usual; a note
  that is no UTF-8 text no longer ends the sync;
- a note whose lines were read by nobody because its write or its extraction failed;
- a journal note whose consent is withdrawn, kept only because the sync refused to delete
  so many at once;
- on ``local_agent``, a note the mirror could not refresh.

Nothing is lost by waiting: each outbound write is driven by the task's state against the
line's, so the first sync after the note is fixed makes them all, and an edit of its owner
wins where both sides changed. A note that was read and whose frozen copy alone was not
filed (``status: submitted``) is written as usual.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.constants import MASS_DELETION_MIN_COUNT
from core.models.enums.entity_enums import EntityStatus
from core.models.task.task_request import TaskUpdateRequest
from core.services.dsl.activity_extractor import ActivityExtractorService
from core.services.user_entry.user_entry_service import UserEntryService
from core.services.vault.vault_descriptor import VaultKind
from core.services.vault.vault_reconciler import VaultSyncStats
from core.utils.result_simplified import Errors, Result
from tests.integration._vault_rig import OWNER, Rig, complete_in_skuel, reopen_in_skuel
from tests.integration.test_vault_holds_deletions_beside_an_unstored_file import (
    AgentWorld,
    agent_world,
)

__all__ = ["agent_world"]  # the fixture this module's tests take

pytestmark = pytest.mark.asyncio

FIELDS = "type: user_entry\npipeline: extract_activities\ntitle: Probe\n"
BESIDE = "knowledge/beside.md"


def _note(*lines: str, fields: str = FIELDS) -> str:
    return f"---\n{fields}---\n\n" + "".join(f"{line}\n" for line in lines)


async def _sync(rig: Rig) -> VaultSyncStats:
    """A sync whose per-file errors are the test's to read."""
    result = await rig.reconciler.sync(VaultKind.PERSONAL, OWNER)
    assert result.is_ok, result
    return result.value


async def _settle(rig: Rig, relative: str, *lines: str) -> Path:
    """A note of ``lines`` synced until each carries its 🆔."""
    note = rig.note_at(relative)
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(_note(*lines))
    await rig.sync()
    return note


async def _task_of(rig: Rig, note: Path, words: str) -> str:
    """The uid of the task the line holding ``words`` is joined to."""
    [line] = [line for line in note.read_text().splitlines() if words in line]
    vault_id = line.split("🆔 ")[1].split()[0]
    [uid] = [uid for uid, held in await rig.extracted_edges() if held == vault_id]
    return uid


def _unchecked(text: str) -> str:
    """``text`` as its owner leaves it: every box unticked, its ✅ date removed."""
    return re.sub(r" ✅ \S+", "", text).replace("- [x]", "- [ ]")


async def _a_done_task_its_owner_unchecks(rig: Rig, relative: str) -> Path:
    """A note whose one task is done on both sides, the box since unchecked in the note."""
    note = await _settle(rig, relative, "- [ ] Water the plants @context(task)")
    note.write_text(note.read_text().replace("- [ ]", "- [x]"))
    await rig.sync()
    assert "- [x]" in note.read_text()
    assert " ✅ " in note.read_text()
    note.write_text(_unchecked(note.read_text()))
    return note


REFUSED = [
    pytest.param("written: 2026-02-30\n", id="a-mistyped-date"),
    pytest.param("written: [1\n", id="a-broken-line"),
    pytest.param("status: nonsense\n", id="a-status-that-is-none"),
]


@pytest.mark.parametrize(
    ("folder", "fault"),
    [
        *[
            pytest.param("knowledge", *fault.values, id=f"knowledge-{fault.id}")
            for fault in REFUSED
        ],
        pytest.param("periodic_notes", "written: 2026-02-30\n", id="periodic_notes-mistyped-date"),
        pytest.param("je_pro", "written: 2026-02-30\n", id="je_pro-mistyped-date"),
    ],
)
async def test_an_unchecked_box_in_a_refused_note_stays_unchecked(
    rig: Rig, folder: str, fault: str
) -> None:
    beside = await _settle(rig, BESIDE, "- [ ] Feed the cat @context(task)")
    cat = await _task_of(rig, beside, "Feed the cat")
    note = await _a_done_task_its_owner_unchecks(rig, f"{folder}/probe.md")
    plants = await _task_of(rig, note, "Water the plants")
    sound = note.read_text()
    note.write_text(sound.replace(FIELDS, FIELDS + fault))
    refused = note.read_bytes()
    await complete_in_skuel(rig, cat)

    first = await _sync(rig)
    after_first = note.read_bytes()
    second = await _sync(rig)

    assert after_first == refused, "the sync wrote into a note it had just refused"
    assert note.read_bytes() == refused, "an untouched refused note was written by the next sync"
    for stats in (first, second):
        [named] = stats.ignored
        assert named.startswith(f"{folder}/probe.md — ")
        assert stats.errors == []
    assert "- [x] Feed the cat" in beside.read_text(), "the note beside it is written as usual"
    assert first.tasks_marked_done == 1

    note.write_text(sound)
    await rig.sync()

    assert "- [ ] Water the plants" in note.read_text(), "the owner's edit was lost at the fix"
    assert dict(await rig.owned_tasks())[plants] == EntityStatus.ACTIVE.value


async def test_a_note_that_is_not_utf8_is_one_ignored_file(rig: Rig) -> None:
    note = await _a_done_task_its_owner_unchecks(rig, "knowledge/probe.md")
    beside = await _settle(rig, BESIDE, "- [ ] Feed the cat @context(task)")
    note.write_bytes(note.read_bytes() + "café\n".encode("latin-1"))
    refused = note.read_bytes()
    beside.write_text(beside.read_text() + "- [ ] Mend the gate @context(task)\n")

    stats = await _sync(rig)

    [named] = stats.ignored
    assert named.startswith("knowledge/probe.md — ")
    assert "not UTF-8" in named
    assert stats.errors == []
    assert note.read_bytes() == refused
    assert "- [ ] Mend the gate @context(task) 🆔 " in beside.read_text()


@pytest.mark.parametrize(
    ("owner", "method"),
    [
        pytest.param(UserEntryService, "create_entry", id="the-write-fails"),
        pytest.param(ActivityExtractorService, "extract_and_create", id="the-extraction-fails"),
    ],
)
async def test_a_note_whose_lines_were_not_read_is_left_alone(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, owner: type, method: str
) -> None:
    note = await _a_done_task_its_owner_unchecks(rig, "knowledge/probe.md")
    unread = note.read_bytes()
    down = AsyncMock(return_value=Result.fail(Errors.database("probe", "the graph is down")))

    with monkeypatch.context() as patched:
        patched.setattr(owner, method, down)
        failed = await _sync(rig)

    [error] = failed.errors
    assert error.startswith("knowledge/probe.md: ")
    assert note.read_bytes() == unread

    await rig.sync()

    assert "- [ ] Water the plants" in note.read_text()
    assert [status for _, status in await rig.owned_tasks()] == [EntityStatus.ACTIVE.value]


async def test_every_other_write_waits_for_the_fix_and_the_owners_edit_wins(rig: Rig) -> None:
    """Four writes are due in one refused note: a 🆔 whose token its owner took out, the
    check of a task done in SKUEL, the un-check of one reopened there, and none for a box
    its owner unchecked. The title of the second was changed on both sides."""
    note = await _settle(
        rig,
        "knowledge/probe.md",
        "- [ ] Stripped of its token @context(task)",
        "- [ ] Done in the app 📅 2026-12-30",
        "- [x] Reopened in the app @context(task)",
        "- [x] Unchecked in the note @context(task)",
    )
    await rig.sync()
    settled = note.read_text()
    assert settled.count(" 🆔 ") == 4
    assert settled.count(" ✅ ") == 2
    done, reopened, unchecked = [
        await _task_of(rig, note, words)
        for words in ("Done in the app", "Reopened in the app", "Unchecked in the note")
    ]
    tasks = {uid for uid, _ in await rig.owned_tasks()}

    edited = []
    for line in settled.splitlines(keepends=True):
        if "Stripped" in line:
            line = re.sub(r" 🆔 \S+", "", line)
        elif "Done in the app" in line:
            line = line.replace("Done in the app", "Retitled in the note")
        elif "Unchecked" in line:
            line = _unchecked(line)
        edited.append(line)
    sound = "".join(edited)
    note.write_text(sound.replace(FIELDS, FIELDS + "written: 2026-02-30\n"))
    refused = note.read_bytes()
    await complete_in_skuel(rig, done)
    retitled = await rig.tasks.update_task(
        done, TaskUpdateRequest(title="Retitled in the app").to_intent()
    )
    assert retitled.is_ok, retitled
    await reopen_in_skuel(rig, reopened)

    waiting = await _sync(rig)

    assert note.read_bytes() == refused
    assert (waiting.ids_injected, waiting.tasks_marked_done, waiting.tasks_marked_undone) == (
        0,
        0,
        0,
    )

    note.write_text(sound)
    fixed = await rig.sync()

    assert (fixed.ids_injected, fixed.tasks_marked_done, fixed.tasks_marked_undone) == (1, 1, 1)
    first, second, third, fourth = note.read_text().split("---\n\n")[1].splitlines()
    assert first.startswith("- [ ] Stripped of its token @context(task) 🆔 ")
    assert second.startswith("- [x] Retitled in the note 📅 2026-12-30 🆔 ")
    assert " ✅ " in second
    assert third.startswith("- [ ] Reopened in the app @context(task) 🆔 ")
    assert fourth.startswith("- [ ] Unchecked in the note @context(task) 🆔 ")
    assert " ✅ " not in third + fourth
    statuses = dict(await rig.owned_tasks())
    assert set(statuses) == tasks, "no task was made twice or lost"
    assert statuses[done] == EntityStatus.COMPLETED.value
    assert statuses[reopened] == statuses[unchecked] == EntityStatus.ACTIVE.value
    kept = await rig.tasks.get_task(done)
    assert kept.value is not None
    assert kept.value.title == "Retitled in the note"


async def test_a_note_whose_copy_alone_was_not_filed_is_written_as_usual(rig: Rig) -> None:
    """Its lines were read: only the frozen copy ``status: submitted`` asks for was refused,
    which stands until its owner changes the note."""
    note = rig.note_at("knowledge/probe.md")
    note.parent.mkdir(parents=True)
    note.write_text(
        _note(
            "- [ ] Water the plants @context(task)",
            fields=FIELDS + "status: submitted\naudience: private\n",
        )
    )

    stats = await _sync(rig)

    [error] = stats.errors
    assert "filed no copy" in error
    assert stats.ids_injected == 1
    assert "- [ ] Water the plants @context(task) 🆔 " in note.read_text()


async def test_a_journal_note_whose_consent_is_withdrawn_is_not_written(rig: Rig) -> None:
    """So many withdrawn at once that the sync deletes none: the entries stay, unconsented."""
    await _settle(rig, BESIDE, "- [ ] Feed the cat @context(task)")
    note = await _a_done_task_its_owner_unchecks(rig, "je_pro/probe.md")
    journal = [note]
    for number in range(MASS_DELETION_MIN_COUNT):
        path = rig.note_at(f"je_pro/evening-{number}.md")
        path.write_text(_note(f"Evening {number}: {number * 7} birds."))
        journal.append(path)
    # The box is unchecked while the note is read, so the write to withhold is SKUEL's own.
    await rig.sync()
    await complete_in_skuel(rig, await _task_of(rig, note, "Water the plants"))
    for path in journal:
        path.write_text(path.read_text().replace("pipeline: extract_activities\n", ""))
    withdrawn = note.read_bytes()

    stats = await _sync(rig)

    assert stats.entities_deleted == 0, (
        "the deletion was not refused: the case is not the one meant"
    )
    assert any("majority wipe" in warning for warning in stats.warnings), stats.warnings
    assert note.read_bytes() == withdrawn


async def test_a_note_the_mirror_could_not_refresh_is_left_alone(
    agent_world: AgentWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mirror holds the note as it was; the device holds the box its owner unchecked."""
    world = agent_world.world
    note = agent_world.device / "knowledge" / "probe.md"
    note.write_text(_note("- [ ] Water the plants @context(task)"))
    await world.sync(VaultKind.PERSONAL)
    note.write_text(note.read_text().replace("- [ ]", "- [x]"))
    await world.sync(VaultKind.PERSONAL)
    assert " ✅ " in note.read_text()
    # SKUEL's own ✅ reaches the mirror, so the next listing differs by the owner's edit only.
    await world.sync(VaultKind.PERSONAL)
    note.write_text(_unchecked(note.read_text()))
    unread = note.read_bytes()

    bridge = agent_world.puller._transport
    read_note = bridge.read_note
    dropped: list[str] = []

    async def drops_the_first(user_uid: str, path: str):
        if not dropped:
            dropped.append(path)
            raise ConnectionError("the agent did not answer")
        return await read_note(user_uid, path)

    with monkeypatch.context() as patched:
        patched.setattr(bridge, "read_note", drops_the_first)
        stale = await world.sync(VaultKind.PERSONAL)

    assert dropped == ["knowledge/probe.md"]
    assert stale.mirror_files_stale == 1
    assert note.read_bytes() == unread

    await world.sync(VaultKind.PERSONAL)

    assert "- [ ] Water the plants" in note.read_text()
    [task] = await world.read("MATCH (t:Task) RETURN t.status AS status")
    assert task["status"] == EntityStatus.ACTIVE.value
