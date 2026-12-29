"""A link key of a vault file holds a uid or a list of uids; any other value refuses its one file.

``uses_kus: [[ku.a]]`` is an Obsidian link written without quotes, which YAML reads as a list
in a list, and ``- ku.a: note`` is a map. Each is refused with the field, the value and what
to write, through the sync and its preview, and the file beside it is stored. A key with
nothing in it is no link, and is allowed.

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
WRITE_THE_UID = "write each uid by itself, as plain text, with no [[ ]] around it"

#: The value as its author types it, and as the report shows it.
NO_UID = [
    pytest.param(f"[[{KU_A}]]", f"[[{KU_A}]]", id="a-link-without-quotes"),
    pytest.param(f"\n    - {KU_B}\n    - [[{KU_A}]]", f"[[{KU_A}]]", id="a-link-in-a-list"),
    pytest.param(f"\n    - {KU_A}: note", f"{{'{KU_A}': 'note'}}", id="a-map-in-a-list"),
    pytest.param(f"\n    {KU_A}: note", f"{{'{KU_A}': 'note'}}", id="a-map"),
    pytest.param("!!set {a, b}", "{", id="a-set"),
    pytest.param("[7]", "7", id="a-number"),
    pytest.param("[yes]", "True", id="a-yes"),
    pytest.param("[null]", "None", id="a-null"),
    pytest.param("[2026-02-28]", "2026-02-28", id="a-date"),
    pytest.param("no", "False", id="a-no"),
]


def _step(value: str) -> str:
    return f"---\ntype: path_step\nuid: {STEP}\ntitle: Odd\nuses_kus: {value}\n---\n\nBody.\n"


def _goal(value: str) -> str:
    return (
        f"---\ntype: goal\ntitle: Odd\nconnections:\n  supporting_habits: {value}\n---\n\nBody.\n"
    )


def _write(world: World, kind: VaultKind, value: str) -> str:
    """A healthy file and, beside it, one whose link key holds ``value``; its field's name."""
    if kind is VaultKind.CONTENT:
        for uid in (KU_A, KU_B):
            (world.content / f"{uid}.md").write_text(
                f"---\ntype: ku\nuid: {uid}\ntitle: {uid}\n---\n\nBody.\n"
            )
        (world.content / "odd.md").write_text(_step(value))
        return "uses_kus"
    (world.personal / GOAL_FILE).write_text(GOAL_TEXT)
    (world.personal / "activity_notes" / "odd.md").write_text(_goal(value))
    return "connections.supporting_habits"


async def _titles(world: World) -> set[str]:
    return {row["title"] for row in await world.read("MATCH (n:Entity) RETURN n.title AS title")}


@pytest.mark.parametrize("kind", [VaultKind.CONTENT, VaultKind.PERSONAL])
@pytest.mark.parametrize(("value", "shown"), NO_UID)
async def test_a_link_key_holding_no_uid_refuses_its_one_file(
    world: World, kind: VaultKind, value: str, shown: str
) -> None:
    field = _write(world, kind, value)

    owner = OWNER if kind is VaultKind.PERSONAL else ADMIN
    previewed = await world.reconcilers[kind].preview(kind, owner)
    stats = await world.sync(kind)

    [reported] = stats.ignored
    assert "odd.md — declared 'type: " in reported
    assert f"'{field}' holds {shown}" in reported
    assert WRITE_THE_UID in reported
    assert (stats.errors, stats.warnings) == ([], [])
    assert previewed.is_ok, previewed
    assert previewed.value.would_ignore_examples == (reported,)
    titles = await _titles(world)
    assert "Odd" not in titles
    assert titles >= ({KU_A, KU_B} if kind is VaultKind.CONTENT else {"Learn to swim"})


@pytest.mark.parametrize("kind", [VaultKind.CONTENT, VaultKind.PERSONAL])
@pytest.mark.parametrize("value", ["", "[]", "null"])
async def test_a_link_key_with_nothing_in_it_is_no_link(
    world: World, kind: VaultKind, value: str
) -> None:
    _write(world, kind, value)

    stats = await world.sync(kind)

    assert (stats.ignored, stats.errors, stats.warnings) == ([], [], [])
    assert "Odd" in await _titles(world)


@pytest.mark.parametrize("uid_line", [f"uid: {STEP}\n", ""], ids=["uid-line", "uid-of-the-name"])
async def test_a_link_to_a_refused_new_file_is_drawn_once_the_file_is_fixed(
    world: World, uid_line: str
) -> None:
    _write(world, VaultKind.CONTENT, "")
    source, target = f"ps.{MARK}.first", STEP if uid_line else "ps.odd"
    (world.content / "first.md").write_text(
        f"---\ntype: path_step\nuid: {source}\ntitle: First\n"
        f"prerequisite_step_uids: [{target}]\n---\n\nBody.\n"
    )
    odd = world.content / "odd.md"
    odd.write_text(_step(f"[[{KU_A}]]").replace(f"uid: {STEP}\n", uid_line))

    async def links() -> int:
        [row] = await world.read(
            "MATCH (:Entity {uid: $a})-[r]-(:Entity {uid: $b}) RETURN count(r) AS n",
            a=source,
            b=target,
        )
        return int(row["n"])

    missing = f"{source}: relationship target '{target}' does not exist — edge not created"
    for _ in range(2):
        refused = await world.sync(VaultKind.CONTENT)
        assert len(refused.ignored) == 1
        assert (refused.errors, refused.warnings) == ([], [missing])
        assert await links() == 0

    odd.write_text(_step(KU_A).replace(f"uid: {STEP}\n", uid_line))
    fixed = await world.sync(VaultKind.CONTENT)

    assert (fixed.ignored, fixed.errors, fixed.warnings) == ([], [], [])
    assert await links() == 1

    odd.write_text(_step(f"[[{KU_A}]]").replace(f"uid: {STEP}\n", uid_line))
    stored = await world.sync(VaultKind.CONTENT)

    assert len(stored.ignored) == 1
    assert (stored.errors, stored.warnings) == ([], [])
    assert await links() == 1
