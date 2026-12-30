"""A link value that is no text is warned of as its author typed it, and its file is stored.

``uses_kus: [[ku.a]]`` is an Obsidian link written without quotes, which YAML reads as a list
in a list, and ``- ku.a: note`` is a map. Each names no node, so the sync warns of a target
that does not exist, stores the file with its other links, and stores the files beside it. The
link is drawn by the sync after its line is fixed.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import pytest

from core.services.vault.vault_descriptor import VaultKind
from tests.integration.test_vault_holds_deletions_beside_an_unstored_file import (
    ADMIN,
    GOAL_FILE,
    GOAL_TEXT,
    KU_A,
    KU_B,
    MARK,
    OWNER,
    World,
    world,
)

__all__ = ["world"]  # the fixture this module's tests take

pytestmark = pytest.mark.asyncio

STEP = f"ps.{MARK}.odd"
UNQUOTED = f"[[{KU_A}]]"
BOTH_KINDS = pytest.mark.parametrize("kind", [VaultKind.CONTENT, VaultKind.PERSONAL])

#: The value as its author types it, and as the warning shows it.
NO_TEXT = [
    pytest.param(UNQUOTED, UNQUOTED, id="a-link-without-quotes"),
    pytest.param(f"\n    - {UNQUOTED}", UNQUOTED, id="a-link-in-a-list"),
    pytest.param(f"\n    - {KU_A}: note", f"{{'{KU_A}': 'note'}}", id="a-map-in-a-list"),
    pytest.param(f"\n    {KU_A}: note", f"{{'{KU_A}': 'note'}}", id="a-map"),
    pytest.param("!!set {a}", "{'a'}", id="a-set"),
    pytest.param("7", "7", id="a-number"),
    pytest.param("[7]", "7", id="a-number-in-a-list"),
    pytest.param("[yes]", "True", id="a-yes"),
    pytest.param("[null]", "None", id="a-null"),
    pytest.param("[2026-02-28]", "2026-02-28", id="a-date"),
    pytest.param("2026-02-28 12:30:00", "2026-02-28 12:30:00", id="a-moment"),
    pytest.param("no", "False", id="a-no"),
    pytest.param("0", "0", id="a-zero"),
    pytest.param("{}", "{}", id="an-empty-map"),
]


def _step(value: str, uid: str = STEP) -> str:
    return f"---\ntype: path_step\nuid: {uid}\ntitle: Odd\nuses_kus: {value}\n---\n\nBody.\n"


def _goal(value: str) -> str:
    return (
        f"---\ntype: goal\ntitle: Odd\nconnections:\n  supporting_habits: {value}\n---\n\nBody.\n"
    )


def _missing(uid: str, target: str) -> str:
    return f"{uid}: relationship target '{target}' does not exist — edge not created"


def _write_kus(world: World) -> None:
    for uid in (KU_A, KU_B):
        (world.content / f"{uid}.md").write_text(
            f"---\ntype: ku\nuid: {uid}\ntitle: {uid}\n---\n\nBody.\n"
        )


def _write(world: World, kind: VaultKind, value: str) -> None:
    """Healthy files and, beside them, one titled Odd whose link key holds ``value``."""
    if kind is VaultKind.CONTENT:
        _write_kus(world)
        (world.content / "odd.md").write_text(_step(value))
    else:
        (world.personal / GOAL_FILE).write_text(GOAL_TEXT)
        (world.personal / "activity_notes" / "odd.md").write_text(_goal(value))


async def _uid_by_title(world: World) -> dict[str, str]:
    rows = await world.read("MATCH (n:Entity) RETURN n.title AS title, n.uid AS uid")
    return {row["title"]: row["uid"] for row in rows}


async def _used(world: World, uid: str = STEP) -> set[str]:
    rows = await world.read(
        "MATCH (:Entity {uid: $uid})-[:USES_KU]->(k) RETURN k.uid AS k", uid=uid
    )
    return {row["k"] for row in rows}


@BOTH_KINDS
@pytest.mark.parametrize(("value", "shown"), NO_TEXT)
async def test_the_file_is_stored_and_its_link_value_is_warned_of(
    world: World, kind: VaultKind, value: str, shown: str
) -> None:
    _write(world, kind, value)

    owner = OWNER if kind is VaultKind.PERSONAL else ADMIN
    previewed = await world.reconcilers[kind].preview(kind, owner)
    stats = await world.sync(kind)

    stored = await _uid_by_title(world)
    assert stored.keys() >= ({KU_A, KU_B} if kind is VaultKind.CONTENT else {"Learn to swim"})
    assert stats.warnings == [_missing(stored["Odd"], shown)]
    assert (stats.ignored, stats.errors) == ([], [])
    assert previewed.is_ok, previewed
    assert previewed.value.would_ignore_examples == ()


@BOTH_KINDS
@pytest.mark.parametrize("value", ["", "[]", "null", '""'])
async def test_a_link_key_with_nothing_in_it_is_no_link(
    world: World, kind: VaultKind, value: str
) -> None:
    _write(world, kind, value)

    stats = await world.sync(kind)

    assert (stats.ignored, stats.errors, stats.warnings) == ([], [], [])
    assert "Odd" in await _uid_by_title(world)


@pytest.mark.parametrize(("value", "shown"), [("no", "False"), ("[null]", "None")])
async def test_a_choice_whose_two_keys_name_no_principle_is_stored(
    world: World, value: str, shown: str
) -> None:
    """One principle under both keys refuses the choice; ``no`` under both names none."""
    (world.personal / "activity_notes" / "odd.md").write_text(
        "---\ntype: choice\ntitle: Odd\nconnections:\n"
        f"  informing_principles: {value}\n  went_against: {value}\n---\n\nBody.\n"
    )

    stats = await world.sync(VaultKind.PERSONAL)

    stored = await _uid_by_title(world)
    assert stats.warnings == [_missing(stored["Odd"], shown)] * 2
    assert (stats.ignored, stats.errors) == ([], [])


async def test_a_good_uid_beside_the_slip_is_linked_and_the_other_once_it_is_fixed(
    world: World,
) -> None:
    _write(world, VaultKind.CONTENT, f"[{KU_B}, {UNQUOTED}]")

    slipped = await world.sync(VaultKind.CONTENT)

    assert slipped.warnings == [_missing(STEP, UNQUOTED)]
    assert await _used(world) == {KU_B}

    (world.content / "odd.md").write_text(_step(f"[{KU_B}, {KU_A}]"))
    fixed = await world.sync(VaultKind.CONTENT)

    assert (fixed.ignored, fixed.errors, fixed.warnings) == ([], [], [])
    assert await _used(world) == {KU_A, KU_B}


@pytest.mark.parametrize("value", [UNQUOTED, "no"])
async def test_a_slip_that_replaces_a_stored_link_drops_it_until_it_is_fixed(
    world: World, value: str
) -> None:
    _write(world, VaultKind.CONTENT, KU_A)
    await world.sync(VaultKind.CONTENT)
    assert await _used(world) == {KU_A}

    odd = world.content / "odd.md"
    odd.write_text(_step(value))
    slipped = await world.sync(VaultKind.CONTENT)

    shown = UNQUOTED if value == UNQUOTED else "False"
    assert (slipped.ignored, slipped.errors) == ([], [])
    assert slipped.warnings == [_missing(STEP, shown)]
    assert await _used(world) == set()

    odd.write_text(_step(KU_A))
    fixed = await world.sync(VaultKind.CONTENT)

    assert (fixed.ignored, fixed.errors, fixed.warnings) == ([], [], [])
    assert await _used(world) == {KU_A}


@pytest.mark.parametrize(
    ("entity_type", "prefix", "key"),
    [
        pytest.param("path_step", "ps", "organizes: {}", id="organizes"),
        pytest.param("learning_path", "lp", "connections:\n  contains_steps: {}", id="steps"),
    ],
)
async def test_one_uid_as_plain_text_is_linked_under_an_ordered_key(
    world: World, entity_type: str, prefix: str, key: str
) -> None:
    """Its place in the list is written on the link, so one text is read as a list of one;
    a statement that fails draws no link of any file of the type."""
    _write_kus(world)
    for name, value in (("one", KU_A), ("many", f"[{KU_B}, {KU_A}]"), ("none", '""')):
        (world.content / f"{name}.md").write_text(
            f"---\ntype: {entity_type}\nuid: {prefix}.{MARK}.{name}\ntitle: {name}\n"
            f"{key.format(value)}\n---\n\nBody.\n"
        )

    stats = await world.sync(VaultKind.CONTENT)

    assert (stats.ignored, stats.errors, stats.warnings) == ([], [], [])
    rows = await world.read(
        "MATCH (n:Entity)-[r:ORGANIZES|HAS_STEP]->(k:Ku) "
        "RETURN n.title AS n, k.uid AS k, coalesce(r.order, r.sequence) AS place"
    )
    assert {(row["n"], row["k"], row["place"]) for row in rows} == {
        ("one", KU_A, 0),
        ("many", KU_B, 0),
        ("many", KU_A, 1),
    }


async def test_a_note_moved_over_another_with_a_slip_in_it_keeps_its_entity(world: World) -> None:
    moved = f"ps.{MARK}.a"
    _write_kus(world)
    a, b = world.content / "a.md", world.content / "b.md"
    a.write_text(_step(KU_A, moved))
    b.write_text(_step(KU_B, f"ps.{MARK}.b"))
    await world.sync(VaultKind.CONTENT)
    assert await world.alive(moved)

    a.unlink()
    b.write_text(_step(UNQUOTED, moved))
    _hold, would_delete = await world.preview_hold(VaultKind.CONTENT)
    stats = await world.sync(VaultKind.CONTENT)

    overwritten = f"ps.{MARK}.b (its file b.md was overwritten)"
    assert stats.warnings == [_missing(moved, UNQUOTED), f"deleted {overwritten}"]
    assert (stats.ignored, stats.errors) == ([], [])
    assert (would_delete, stats.entities_deleted) == ((overwritten,), 1)
    assert await world.alive(moved)
