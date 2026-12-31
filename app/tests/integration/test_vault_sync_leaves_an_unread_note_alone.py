"""A vault sync writes into no note whose own edits it has not read.

The outbound half writes SKUEL's side of a task line back (🆔, ``[x] ✅ date``, the
un-check of a reopened task) on the premise that the inbound half has read the line first.
A note the inbound half did not take holds edits nobody has read, so the outbound half
leaves it alone:

- a note refused for its content, in every folder: the box its owner has just unchecked
  stays unchecked, sync after sync, while the note beside it is written as usual, and a note
  that is no UTF-8 text is one such note;
- a note whose lines were read by nobody because its write or its extraction failed;
- a journal note whose consent is withdrawn, kept only because the sync refused to delete
  so many at once;
- on ``local_agent``, a note the mirror could not refresh.

A note SKUEL has written into since it was read is read again whatever its bytes: its
owner's undo of the write restores the very bytes of the last read. A vault nothing has
touched is still skipped. A mirrored vault (``local_agent``) is as it was without the rule:
its mirror may still hold the copy from before the write, which is not read as an undo.

Nothing is lost by waiting: each outbound write is driven by the task's state against the
line's, so the first sync after the note is fixed makes them all, and an edit of its owner
wins where both sides changed. A note that was read and whose frozen copy alone was not
filed (``status: submitted``) is written as usual.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.constants import MASS_DELETION_MIN_COUNT
from core.models.enums.entity_enums import EntityStatus
from core.models.task.task_request import TaskUpdateRequest
from core.models.user_entry.user_entry import periodic_note_uid
from core.services.dsl.activity_extractor import ActivityExtractorService
from core.services.ingestion.ingestion_tracker import PENDING_MTIME, IngestionTracker
from core.services.user_entry.user_entry_service import UserEntryService
from core.services.vault.vault_descriptor import VaultKind
from core.services.vault.vault_reconciler import VaultSyncStats
from core.utils.result_simplified import Errors, Result
from tests.integration._vault_rig import (
    OWNER,
    Rig,
    complete_in_skuel,
    daily_frontmatter,
    reopen_in_skuel,
)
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


# ---------------------------------------------------------------------------
# A note SKUEL has written into since it was read
# ---------------------------------------------------------------------------


async def _rows(rig: Rig) -> dict[str, tuple[str, bool]]:
    """``{file name: (entity uid, pending)}`` of the vault's tracker rows."""
    async with rig.driver.session() as session:
        result = await session.run(
            "MATCH (m:IngestionMetadata) RETURN m.file_path AS path, m.entity_uid AS uid, "
            "m.file_mtime AS mtime"
        )
        return {
            Path(row["path"]).name: (row["uid"], row["mtime"] == PENDING_MTIME)
            async for row in result
        }


@pytest.mark.parametrize(
    ("box", "change", "then"),
    [
        pytest.param("- [ ]", complete_in_skuel, EntityStatus.ACTIVE, id="the-owner-unticks"),
        pytest.param("- [x]", reopen_in_skuel, EntityStatus.COMPLETED, id="the-owner-ticks-again"),
    ],
)
async def test_the_undo_of_skuels_write_is_read_not_written_over(
    rig: Rig, box: str, change: Callable[[Rig, str], Awaitable[None]], then: EntityStatus
) -> None:
    note = await _settle(rig, "knowledge/probe.md", f"{box} Water the plants @context(task)")
    await rig.sync()
    await rig.sync()
    read = note.read_bytes()
    task = await _task_of(rig, note, "Water the plants")
    await change(rig, task)
    written = await rig.sync()
    assert written.tasks_marked_done + written.tasks_marked_undone == 1
    assert note.read_bytes() != read

    note.write_bytes(read)
    preview = await rig.reconciler.preview(VaultKind.PERSONAL, OWNER)
    undone = await rig.sync()

    assert note.read_bytes() == read, "the owner's edit was written over"
    assert dict(await rig.owned_tasks()) == {task: then.value}
    assert undone.is_clean
    assert preview.value.would_ingest_examples == ("knowledge/probe.md (changed)",)
    quiet = await rig.sync()
    assert (quiet.entries_ingested, note.read_bytes()) == (0, read)


async def test_an_undo_that_takes_out_a_new_lines_id_too_unticks_the_task(rig: Rig) -> None:
    """One write ticked a line and gave another its 🆔; the owner undoes both."""
    note = await _settle(rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)")
    await rig.sync()
    plants = await _task_of(rig, note, "Water the plants")
    await complete_in_skuel(rig, plants)
    note.write_text(note.read_text() + "- [ ] Feed the cat @context(task)\n")
    read = note.read_bytes()
    written = await rig.sync()
    assert (written.ids_injected, written.tasks_marked_done) == (1, 1)
    tasks = {uid for uid, _ in await rig.owned_tasks()}

    note.write_bytes(read)
    await rig.sync()

    assert "- [ ] Water the plants" in note.read_text()
    statuses = dict(await rig.owned_tasks())
    assert statuses[plants] == EntityStatus.ACTIVE.value
    assert set(statuses) == tasks, "no task was made twice or lost"
    assert await rig.stamps() == []


async def test_an_undo_beside_an_older_finished_line_unticks_the_task(rig: Rig) -> None:
    """The write that ticks the new line finds the old one already ticked: a note is
    changed when any of its lines was, not when each was."""
    note = await _settle(
        rig,
        "knowledge/probe.md",
        "- [x] Pay the rent @context(task)",
        "- [ ] Water the plants @context(task)",
    )
    await rig.sync()
    await rig.sync()
    read = note.read_bytes()
    assert b"- [x] Pay the rent" in read
    rent = await _task_of(rig, note, "Pay the rent")
    plants = await _task_of(rig, note, "Water the plants")
    await complete_in_skuel(rig, plants)
    await rig.sync()
    assert "- [x] Water the plants" in note.read_text()

    note.write_bytes(read)
    await rig.sync()

    assert note.read_bytes() == read
    assert dict(await rig.owned_tasks()) == {
        rent: EntityStatus.COMPLETED.value,
        plants: EntityStatus.ACTIVE.value,
    }


async def test_a_vault_with_finished_tasks_is_read_once_after_the_write_then_skipped(
    rig: Rig,
) -> None:
    """A done line queues its write on every sync; a write that changes nothing marks nothing."""
    notes = [
        await _settle(rig, f"knowledge/{number}.md", f"- [ ] Water plant {number} @context(task)")
        for number in range(3)
    ]
    await rig.sync()
    for note in notes:
        await complete_in_skuel(rig, await _task_of(rig, note, "Water"))

    syncs = [await rig.sync() for _ in range(4)]

    assert [stats.entries_ingested for stats in syncs] == [0, 3, 0, 0]
    assert [stats.tasks_marked_done for stats in syncs] == [3, 0, 0, 0]
    assert all(not pending for _, pending in (await _rows(rig)).values())


async def test_a_note_renamed_after_skuels_write_was_undone_is_the_same_note(rig: Rig) -> None:
    """The mark keeps the row's hash, which is what recognises the renamed file."""
    note = await _settle(rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)")
    await rig.sync()
    read = note.read_bytes()
    task = await _task_of(rig, note, "Water the plants")
    [(entry, _)] = (await _rows(rig)).values()
    await complete_in_skuel(rig, task)
    await rig.sync()

    renamed = note.with_name("garden.md")
    note.unlink()
    renamed.write_bytes(read)
    preview = await rig.reconciler.preview(VaultKind.PERSONAL, OWNER)
    stats = await rig.sync()

    assert preview.is_ok
    assert preview.value.would_move_count == 1
    assert preview.value.would_move_examples == ("knowledge/probe.md → knowledge/garden.md",)
    assert preview.value.would_delete_entities == 0
    assert stats.moves == ["knowledge/probe.md → knowledge/garden.md"]
    assert await _rows(rig) == {"garden.md": (entry, False)}
    assert renamed.read_bytes() == read
    assert dict(await rig.owned_tasks()) == {task: EntityStatus.ACTIVE.value}


async def test_a_note_renamed_after_skuels_write_is_kept_as_the_same_note(rig: Rig) -> None:
    """A short note renamed right after SKUEL writes ``[x] ✅`` keeps its identity."""
    note = await _settle(rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)")
    await rig.sync()
    task = await _task_of(rig, note, "Water the plants")
    [(entry, _)] = (await _rows(rig)).values()
    edges_before = await rig.extracted_edges()
    await complete_in_skuel(rig, task)
    await rig.sync()
    written = note.read_bytes()
    assert b"- [x] Water the plants" in written

    renamed = note.with_name("garden.md")
    note.rename(renamed)
    preview = await rig.reconciler.preview(VaultKind.PERSONAL, OWNER)
    stats = await rig.sync()

    assert preview.is_ok
    assert preview.value.would_move_count == 1
    assert preview.value.would_move_examples == ("knowledge/probe.md → knowledge/garden.md",)
    assert preview.value.would_delete_entities == 0
    assert stats.moves == ["knowledge/probe.md → knowledge/garden.md"]
    assert await _rows(rig) == {"garden.md": (entry, False)}
    assert await rig.extracted_edges() == edges_before
    assert renamed.read_bytes() == written
    assert dict(await rig.owned_tasks()) == {task: EntityStatus.COMPLETED.value}


async def test_a_note_renamed_right_after_first_sync_id_injection_is_the_same_note(
    rig: Rig,
) -> None:
    """A short note renamed right after first-sync 🆔 injection keeps its identity."""
    note = await _settle(rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)")
    task = await _task_of(rig, note, "Water the plants")
    [(entry, _)] = (await _rows(rig)).values()
    edges_before = await rig.extracted_edges()
    written = note.read_bytes()
    assert "🆔 " in note.read_text()

    renamed = note.with_name("garden.md")
    note.rename(renamed)
    preview = await rig.reconciler.preview(VaultKind.PERSONAL, OWNER)
    stats = await rig.sync()

    assert preview.is_ok
    assert preview.value.would_move_count == 1
    assert preview.value.would_move_examples == ("knowledge/probe.md → knowledge/garden.md",)
    assert preview.value.would_delete_entities == 0
    assert stats.moves == ["knowledge/probe.md → knowledge/garden.md"]
    assert await _rows(rig) == {"garden.md": (entry, False)}
    assert await rig.extracted_edges() == edges_before
    assert renamed.read_bytes() == written
    assert dict(await rig.owned_tasks()) == {task: EntityStatus.DRAFT.value}


async def test_subsequent_ingest_clears_written_hash(rig: Rig) -> None:
    """Once the file is next ingested normally, a stale copy carrying the old written hash
    cannot steal its identity on a later edit+delete."""
    note = await _settle(rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)")
    await rig.sync()
    task = await _task_of(rig, note, "Water the plants")
    [(entry, _)] = (await _rows(rig)).values()
    await complete_in_skuel(rig, task)
    await rig.sync()
    stale_post_write = note.read_bytes()

    # Normal ingest reads the pending row and clears written_hash.
    await rig.sync()
    async with rig.driver.session() as session:
        result = await session.run(
            "MATCH (m:IngestionMetadata {entity_uid: $uid}) RETURN m.written_hash AS wh",
            uid=entry,
        )
        record = await result.single()
        assert record is not None
        assert record["wh"] is None

    # Later edit the note so content_hash moves on, then replace probe.md with a
    # differently-named stale copy holding the old written_hash bytes.
    note.write_text(note.read_text() + "Extra note line.\n")
    await rig.sync()
    note.unlink()
    stale_copy = note.with_name("stale.md")
    stale_copy.write_bytes(stale_post_write)

    stats = await rig.sync()

    assert stats.moves == []
    rows = await _rows(rig)
    assert set(rows) == {"stale.md"}
    assert rows["stale.md"][0] != entry


@pytest.mark.parametrize(
    "extra_lines",
    [
        pytest.param((), id="short-note"),
        pytest.param(
            (
                "Morning garden notes covering soil moisture, sunlight across the "
                "raised beds, and seasonal compost scheduling for every perennial.",
            ),
            id="long-note-above-similarity-floor",
        ),
    ],
)
async def test_duplicating_pre_write_and_post_write_copies_is_ambiguous(
    rig: Rig, extra_lines: tuple[str, ...]
) -> None:
    """Keeping both the pre-write and post-write copies under new names when the old path
    vanishes is ambiguous and falls back to delete+create rather than guessing — even on
    notes long enough for Phase 2 similarity matching."""
    note = await _settle(
        rig, "knowledge/probe.md", "- [ ] Water the plants @context(task)", *extra_lines
    )
    await rig.sync()
    pre_write = note.read_bytes()
    task = await _task_of(rig, note, "Water the plants")
    [(entry, _)] = (await _rows(rig)).values()
    await complete_in_skuel(rig, task)
    await rig.sync()
    post_write = note.read_bytes()

    note.unlink()
    note.with_name("copy-pre.md").write_bytes(pre_write)
    note.with_name("copy-post.md").write_bytes(post_write)

    preview = await rig.reconciler.preview(VaultKind.PERSONAL, OWNER)
    stats = await rig.sync()

    assert preview.is_ok
    assert preview.value.would_move_count == 0
    assert preview.value.would_delete_entities == 1
    assert stats.moves == []
    rows = await _rows(rig)
    assert set(rows) == {"copy-pre.md", "copy-post.md"}
    assert all(uid != entry for uid, _ in rows.values())


async def test_the_mark_leaves_the_row_the_entity_the_ingest_gave_it(rig: Rig) -> None:
    """One daily note is moved over another, beside a new file the sync could not store, so
    the entry of the note it replaced waits to be deleted. That entry still names the path,
    and writes into the file there; the path's row names the note that is there."""
    kept = daily_frontmatter("2026-08-24") + "- [ ] Water the plants @context(task)\n"
    old = rig.note_at("periodic_notes/2026-08-24.md")
    old.write_text(kept)
    await rig.sync()
    replaced = rig.note_at("periodic_notes/2026-08-23.md")
    replaced.write_text(daily_frontmatter("2026-08-23") + "- [ ] Water the plants @context(task)\n")
    await rig.sync()
    old.unlink()
    replaced.write_text(kept)
    rig.note_at("periodic_notes/odd.md").write_text("---\ntitle: [Odd\n---\n")

    stats = await _sync(rig)

    assert stats.ids_injected == 1
    there = periodic_note_uid("daily", OWNER, "2026-08-24")
    waits = periodic_note_uid("daily", OWNER, "2026-08-23")
    rows = {"2026-08-23.md": (there, True), f"{waits} (overwritten)": (waits, True)}
    assert await _rows(rig) == rows

    backend = rig.reconciler._ingestion.ingestion_backend
    assert backend is not None
    unknown = await IngestionTracker(backend).mark_pending(rig.note_at("knowledge/unknown.md"))
    assert unknown.is_ok
    assert await _rows(rig) == rows, "the mark made a row"


async def _a_tick_written_to_the_device(agent_world: AgentWorld) -> tuple[Path, bytes]:
    """A note on the device whose task was done in SKUEL, ticked there by the last sync.

    Returns the note and its bytes as the mirror still holds them, from before the tick."""
    world = agent_world.world
    note = agent_world.device / "knowledge" / "probe.md"
    note.write_text(_note("- [ ] Water the plants @context(task)"))
    await world.sync(VaultKind.PERSONAL)
    await world.sync(VaultKind.PERSONAL)
    read = note.read_bytes()
    [task] = await world.read("MATCH (t:Task) RETURN t.uid AS uid")
    done = await world.reconcilers[VaultKind.PERSONAL]._tasks.update_task(
        task["uid"], TaskUpdateRequest(status=EntityStatus.COMPLETED).to_intent()
    )
    assert done.is_ok, done
    written = await world.sync(VaultKind.PERSONAL)
    assert written.tasks_marked_done == 1
    assert "- [x] Water the plants" in note.read_text()
    assert (agent_world.mirror / "knowledge" / "probe.md").read_bytes() == read
    return note, read


async def _statuses(agent_world: AgentWorld) -> list[str]:
    tasks = await agent_world.world.read("MATCH (t:Task) RETURN t.status AS status")
    return [task["status"] for task in tasks]


async def test_a_write_into_a_mirrored_vault_marks_nothing(agent_world: AgentWorld) -> None:
    await _a_tick_written_to_the_device(agent_world)

    rows = await agent_world.world.read("MATCH (m:IngestionMetadata) RETURN m.file_mtime AS mtime")

    assert len(rows) == 3
    assert PENDING_MTIME not in [row["mtime"] for row in rows]


async def test_the_mirrors_copy_from_before_skuels_write_is_not_read_as_its_undo(
    agent_world: AgentWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refresh cannot fetch the ticked note, so the mirror still holds the open box."""
    note, _ = await _a_tick_written_to_the_device(agent_world)
    ticked = note.read_bytes()

    with monkeypatch.context() as patched:
        patched.setattr(
            agent_world.puller._transport,
            "read_note",
            AsyncMock(side_effect=ConnectionError("the agent did not answer")),
        )
        stats = await agent_world.world.sync(VaultKind.PERSONAL)

    assert stats.mirror_files_stale == 1
    assert await _statuses(agent_world) == [EntityStatus.COMPLETED.value]
    assert note.read_bytes() == ticked


async def test_a_copy_the_mirror_cannot_remove_is_not_read_as_an_undo(
    agent_world: AgentWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ticked note is deleted on the device; the mirror's copy, its box open, stays."""
    note, read = await _a_tick_written_to_the_device(agent_world)
    copy = agent_world.mirror / "knowledge" / "probe.md"
    note.unlink()
    unlink = Path.unlink

    def refuses(path: Path, missing_ok: bool = False) -> None:
        if path == copy.resolve():
            raise PermissionError("read-only")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "unlink", refuses)
        await agent_world.world.sync(VaultKind.PERSONAL)

    assert copy.read_bytes() == read
    assert await _statuses(agent_world) == [EntityStatus.COMPLETED.value]
