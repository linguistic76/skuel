"""A vault sync beside one note whose YAML holds a value nobody can read, or no write takes.

- A ``je_pro`` note with an impossible date is reported once, naming the date and its line,
  by the sync and by its preview, and the note beside it is stored. The consent gate runs
  over every file before any per-file catch, so the case is measured through both.
- One already stored keeps its entity while its date is wrong, as a note in any other folder
  does, and keeps its uid at the fix. Its consent withdrawn beside the wrong date, it goes
  once the date is fixed.
- A knowledge note renamed with its date mistyped is held as any file the sync could not
  store is: the move pass reads it, before the ingest does.
- A value the parse reads and the driver does not send refuses its one file: a whole number
  of more than 64 bits, half of a character, a set as an Edge's evidence.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import pytest

from core.services.vault.vault_descriptor import VaultKind
from tests.integration.test_vault_holds_deletions_beside_an_unstored_file import (
    ADMIN,
    EDGE_TEXT,
    HOLD,
    KU_A,
    KU_B,
    NOTE_FILE,
    NOTE_TEXT,
    OWNER,
    World,
    world,
)

__all__ = ["world"]  # the fixture this module's tests take

pytestmark = pytest.mark.asyncio

JOURNAL_NOTES = ["je_pro/evening.md", "je_pro/evening.yaml"]
BAD_DATE = "'2026-02-30' cannot be read as a date or time"


def _journal_note(path: str, day: str) -> str:
    fields = f"type: user_entry\npipeline: knowledge\ntitle: Evening\nwritten: {day}\n"
    if path.endswith(".yaml"):
        return f"{fields}content: The hills were quiet and the road was dry.\n"
    return f"---\n{fields}---\n\nThe hills were quiet and the road was dry.\n"


async def _titles(world: World) -> dict[str, str]:
    """``{title: uid}`` of every note stored."""
    found = await world.read("MATCH (n:UserEntry) RETURN n.title AS title, n.uid AS uid")
    return {row["title"]: row["uid"] for row in found}


@pytest.mark.parametrize("journal_note", JOURNAL_NOTES)
async def test_a_journal_note_with_an_impossible_date_is_reported_and_the_rest_stored(
    world: World, journal_note: str
) -> None:
    (world.personal / "je_pro").mkdir()
    (world.personal / journal_note).write_text(_journal_note(journal_note, "2026-02-30"))
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)

    previewed = await world.reconcilers[VaultKind.PERSONAL].preview(VaultKind.PERSONAL, OWNER)
    synced = await world.sync(VaultKind.PERSONAL)

    assert previewed.is_ok, previewed
    [foreseen] = previewed.value.would_ignore_examples
    [reported] = synced.ignored
    assert foreseen == reported
    assert reported.startswith(f"{journal_note} — ")
    assert BAD_DATE in reported
    assert f"at line {5 if journal_note.endswith('.md') else 4}, " in reported
    assert (synced.errors, synced.warnings, synced.files_failed) == ([], [], 0)
    assert set(await _titles(world)) == {"Breathing while swimming", "Shopping list"}


@pytest.mark.parametrize("journal_note", JOURNAL_NOTES)
async def test_a_stored_journal_note_is_kept_while_its_date_is_wrong(
    world: World, journal_note: str
) -> None:
    path = world.personal / journal_note
    path.parent.mkdir()
    path.write_text(_journal_note(journal_note, "2026-02-03"))
    await world.sync(VaultKind.PERSONAL)
    stored = await _titles(world)
    path.write_text(_journal_note(journal_note, "2026-02-30"))

    previewed = await world.reconcilers[VaultKind.PERSONAL].preview(VaultKind.PERSONAL, OWNER)
    mistyped = await world.sync(VaultKind.PERSONAL)
    during = await _titles(world)
    path.write_text(_journal_note(journal_note, "2026-02-28"))
    fixed = await world.sync(VaultKind.PERSONAL)

    assert "Evening" in stored
    assert previewed.value.would_delete_entity_examples == ()
    assert (mistyped.entities_deleted, len(mistyped.ignored)) == (0, 1)
    assert during == stored
    assert (fixed.entities_deleted, fixed.ignored) == (0, [])
    assert await _titles(world) == stored


@pytest.mark.parametrize("journal_note", JOURNAL_NOTES)
async def test_a_stored_journal_note_withdrawn_with_its_date_wrong_goes_at_the_fix(
    world: World, journal_note: str
) -> None:
    path = world.personal / journal_note
    path.parent.mkdir()
    path.write_text(_journal_note(journal_note, "2026-02-03"))
    await world.sync(VaultKind.PERSONAL)
    stored = await _titles(world)
    path.write_text(_journal_note(journal_note, "2026-02-30\nje_use: exemplar"))

    mistyped = await world.sync(VaultKind.PERSONAL)
    during = await _titles(world)
    path.write_text(_journal_note(journal_note, "2026-02-28\nje_use: exemplar"))
    fixed = await world.sync(VaultKind.PERSONAL)

    assert "Evening" in stored
    assert during == stored
    assert BAD_DATE in mistyped.ignored[0]
    assert (mistyped.entities_deleted, fixed.entities_deleted) == (0, 1)
    assert "Evening" not in await _titles(world)


async def test_a_note_renamed_with_its_date_mistyped_is_held(world: World) -> None:
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    stored = await _titles(world)
    renamed = "knowledge/breathing-out.md"
    (world.personal / NOTE_FILE).unlink()
    (world.personal / renamed).write_text(
        NOTE_TEXT.replace("title:", "written: 2026-02-30\ntitle:")
    )

    previewed = await world.reconcilers[VaultKind.PERSONAL].preview(VaultKind.PERSONAL, OWNER)
    held = await world.sync(VaultKind.PERSONAL)

    hold = HOLD.format(gone=NOTE_FILE, new=renamed)
    assert previewed.is_ok, previewed
    assert (previewed.value.hold_warning, held.warnings) == (hold, [hold])
    assert BAD_DATE in held.ignored[0]
    assert await _titles(world) == stored


GOAL = "---\ntype: goal\ntitle: {title}\nprogress_percentage: {progress}\n{more}---\n\nBody.\n"
HALF = r'"Half \uDC80"'


@pytest.mark.parametrize(
    ("goal", "says"),
    [
        pytest.param(
            GOAL.format(title="Odd", progress=2**63, more=""), "more than 64 bits", id="number"
        ),
        pytest.param(
            GOAL.format(title="Odd", progress=1, more="metadata: &m {a: *m}\n"),
            "write the value out where it is used",
            id="mapping",
        ),
        pytest.param(
            GOAL.format(title=HALF, progress=1, more=""), "half of a character", id="title"
        ),
        pytest.param(
            GOAL.format(title="Odd", progress=1, more=f"tags: [{HALF}]\n"),
            "half of a character",
            id="tag",
        ),
        pytest.param(
            GOAL.format(
                title="Odd", progress=1, more=f"connections:\n  supporting_habits: [{HALF}]\n"
            ),
            "half of a character",
            id="link",
        ),
    ],
)
async def test_a_goal_holding_a_value_no_write_takes_is_one_ignored_file(
    world: World, goal: str, says: str
) -> None:
    (world.personal / "activity_notes" / "odd.md").write_text(goal)
    (world.personal / "activity_notes" / "healthy.md").write_text(
        GOAL.format(title="Healthy", progress=2, more="")
    )

    synced = await world.sync(VaultKind.PERSONAL)

    [reported] = synced.ignored
    assert reported.startswith("activity_notes/odd.md — ")
    assert says in reported
    goals = await world.read("MATCH (n:Goal) RETURN n.title AS title")
    assert [row["title"] for row in goals] == ["Healthy"]


@pytest.mark.parametrize(
    "evidence",
    ["!!set {a, b}", "{1: a}", str(2**63)],
    ids=["a-set", "a-mapping-keyed-by-a-number", "a-number-past-64-bits"],
)
async def test_an_edge_holding_evidence_the_driver_does_not_send_is_one_failed_file(
    world: World, evidence: str
) -> None:
    for uid in (KU_A, KU_B):
        (world.content / f"{uid}.md").write_text(
            f"---\ntype: ku\nuid: {uid}\ntitle: {uid}\n---\n\nBody.\n"
        )
    (world.content / "odd.yaml").write_text(f"{EDGE_TEXT}evidence: {evidence}\n")
    (world.content / "healthy.yaml").write_text(
        EDGE_TEXT.replace(f"from: {KU_A}\nto: {KU_B}", f"from: {KU_B}\nto: {KU_A}")
    )

    result = await world.reconcilers[VaultKind.CONTENT].sync(VaultKind.CONTENT, ADMIN)

    assert result.is_ok, result
    [reported] = result.value.errors
    assert reported.startswith("odd.yaml: ")
    assert (result.value.files_failed, result.value.ignored) == (1, [])
    edges = await world.read("MATCH (a)-[r:RELATED_TO]->(b) RETURN a.uid AS a, b.uid AS b")
    assert edges == [{"a": KU_B, "b": KU_A}]
