"""A vault sync holds its deletions while a file it could not store is in the vault.

A file the sync cannot store may name nothing it could be matched by — a syntax error names
no uid, an unreadable file has no text — so it may be any file that is gone, renamed. While
one such file is new (it holds no tracker row), the sync deletes no entity and no Edge: every
row and entity it would delete is kept, and one warning names the file to fix. The hold ends
on the first sync that stores the file, or finds it removed. A file that is stored, or that
is a non-entity note, holds nothing.

A gone file may also have been moved over another tracked file. A tracked file that names no
uid (its YAML cannot be read, or it is a personal file) holds as a new one does; one that
names a uid holds that uid's deletion alone, so an ordinary mistake in a step at its own path
holds nothing (ADR-070 amendment 2026-12-30). A file or a map linking to a refused file's uid
is read again each sync until that file is stored or removed.

Measured here for a new file, rule A alone (ADR-070 amendment 2026-12-21):

- a personal goal renamed with a new title and left broken keeps its entity and both links
  while the file is broken; fixed back to the text it had, the move pass pairs it and it keeps
  its uid; fixed to other text, it is stored under the uid its new path gives and the old goal
  is deleted in that sync. A goal renamed with its title kept is paired by its title instead
  (rule B, ``test_vault_keeps_a_renamed_activity_file_by_title.py``), so the cases here change
  the title, which rule B does not pair;
- a content step and an Edge YAML renamed and left broken keep their node, bookmark and edge,
  and a map linking the step keeps its ``ORGANIZES`` edge, until the fix pairs the file;
- a gone daily note beside a broken new file keeps its entry and its task's edge; the outbound
  pass reports the gone note unreadable while it is held;
- the preview gives the sync's own line and lists nothing to delete, and lists a new file
  YAML cannot build as not ingested;
- a new file YAML cannot build (``!!bool maybe``, ``!!timestamp nope``) holds a deletion
  like any file the sync could not store;
- a new map whose link resolves to a row the hold keeps links that row's entity and stays
  pending; the sync after the hold links the file that survives;
- on ``local_agent``, a folder the agent's wall does not open this sync is no rename: its
  rows are retracted beside a broken new file, in the sync that sweeps it and in a later
  sync that finds it already swept, while a note deleted on the device is held.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from adapters.inbound.agent_channel_registry import AgentChannelRegistry, AgentSession
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.vault.filesystem_adapter import FilesystemVaultAdapter
from adapters.vault.local_agent_adapter import LocalAgentVaultAdapter
from agent.skuel_vault_agent import VaultRPCHandler
from core.models.auth.device import generate_device_uid
from core.models.user.user import User, UserPreferences
from core.services.dsl.activity_extractor import ActivityExtractorService
from core.services.ingestion.config import DEFAULT_MAX_FILE_SIZE_BYTES, build_sync_allowlist
from core.services.ingestion.ingestion_tracker import PENDING_MTIME
from core.services.sharing.unified_sharing_service import UnifiedSharingService
from core.services.user_entry.user_entry_processing_service import UserEntryProcessingService
from core.services.user_entry.user_entry_service import UserEntryService
from core.services.vault.mirror_sync import VaultMirrorPuller
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler, VaultSyncStats
from core.utils.result_simplified import Result
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = pytest.mark.asyncio

MARK = "zzzholdvault"
OWNER = seed_user_uid(MARK)
ADMIN = seed_user_uid(f"{MARK}_admin")

GOAL_FILE = "activity_notes/learn-to-swim.md"
GOAL_RENAMED = "activity_notes/swimming.md"
GOAL_TEXT = (
    "---\ntype: goal\ntitle: Learn to swim\nprogress_percentage: 10\n---\n\n"
    "I want to swim a full length of the pool without stopping, and then two.\n"
)
DAILY_FILE = "periodic_notes/2026-08-23.md"
DAILY_TEXT = (
    "---\ntype: user_entry\npipeline: extract_activities\nmetadata:\n  entry_kind: daily\n"
    "date: 2026-08-23\n---\n\nAt the pool.\n\n- [ ] Buy goggles @context(task)\n"
)
NOTE_FILE = "knowledge/breathing.md"
NOTE_TEXT = (
    "---\ntype: user_entry\npipeline: knowledge\ntitle: Breathing while swimming\n---\n\n"
    "Breathe out slowly under the water, then turn the head and breathe in.\n"
)
BROKEN_GOAL = "---\ntype: goal\ntitle: Swim faster\nprogress_percentage: [10\n---\n\nBody.\n"
HOLD = "deletion held for {gone} until {new} can be stored — it may be that file, renamed; " + (
    "fix or remove it and sync again"
)

PS_UID = f"ps.{MARK}.breathing"
PS_FILE = f"{PS_UID}.md"
PS_RENAMED = "breathing-step.md"
PS_TEXT = (
    f"---\ntype: path_step\nuid: {PS_UID}\ntitle: Breathing\nestimated_time_minutes: 30\n"
    "publication_state: published\n---\n\nBreathe out under water, in to the side.\n"
)
MAP_UID = f"ps.{MARK}.map"
KU_A, KU_B = f"ku.{MARK}.a", f"ku.{MARK}.b"
EDGE_FILE = "a-related-b.yaml"
EDGE_RENAMED = "a-related-b-renamed.yaml"
EDGE_TEXT = f"type: Edge\nfrom: {KU_A}\nto: {KU_B}\nrelationship: RELATED_TO\n"


@dataclass
class World:
    driver: Any  # boundary: neo4j AsyncDriver
    personal: Path
    content: Path
    reconcilers: dict[VaultKind, VaultReconciler]

    async def sync(self, kind: VaultKind) -> VaultSyncStats:
        owner = OWNER if kind is VaultKind.PERSONAL else ADMIN
        result = await self.reconcilers[kind].sync(kind, owner)
        assert result.is_ok, result
        assert not result.value.first_run_notice
        return result.value

    async def preview_hold(self, kind: VaultKind) -> tuple[str | None, tuple[str, ...]]:
        owner = OWNER if kind is VaultKind.PERSONAL else ADMIN
        result = await self.reconcilers[kind].preview(kind, owner)
        assert result.is_ok, result
        return result.value.hold_warning, result.value.would_delete_entity_examples

    async def rows(self, kind: VaultKind) -> dict[str, str]:
        """``{vault-relative path: entity uid}`` of the vault's tracker rows."""
        root = str((self.personal if kind is VaultKind.PERSONAL else self.content).resolve())
        found = await self.read(
            "MATCH (m:IngestionMetadata) WHERE m.file_path STARTS WITH $root "
            "RETURN m.file_path AS path, m.entity_uid AS uid",
            root=root + "/",
        )
        return {row["path"].removeprefix(root + "/"): row["uid"] for row in found}

    async def alive(self, uid: str) -> bool:
        return bool(await self.read("MATCH (n:Entity {uid: $uid}) RETURN n.uid AS uid", uid=uid))

    async def goal_links(self) -> int:
        found = await self.read("MATCH (:Task)-[r:CONTRIBUTES_TO_GOAL]->(:Goal) RETURN r")
        return len(found)

    async def count(self, pattern: str) -> int:
        return len(await self.read(f"MATCH {pattern} RETURN 1 AS one"))

    # boundary: Cypher parameters and record values — heterogeneous by query
    async def read(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        async with self.driver.session() as session:
            result = await session.run(cypher, **params)
            return [dict(record) async for record in result]


@pytest_asyncio.fixture
async def world(neo4j_driver, clean_neo4j, tasks_service, tmp_path: Path) -> World:
    async with neo4j_driver.session() as session:
        for uid in (OWNER, ADMIN):
            await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=uid)
    personal = tmp_path / "vault"
    for folder in ("periodic_notes", "activity_notes", "knowledge"):
        (personal / folder).mkdir(parents=True)
    # A file that stays: with every tracked file gone, the global valve decides first.
    (personal / "knowledge" / "bystander.md").write_text(
        "---\ntype: user_entry\npipeline: knowledge\ntitle: Shopping list\n---\n\n"
        "Bread, apples and a birthday card.\n"
    )
    content = tmp_path / "content"
    content.mkdir()

    backends = build_production_backends(neo4j_driver)
    executor = Neo4jQueryExecutor(neo4j_driver)
    entries = UserEntryService(
        backend=backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=backends["sharing_backend"]),
    )
    owner = User(uid=OWNER, title=OWNER, preferences=UserPreferences(vault_write_consent=True))
    users = Mock()
    users.get_user = AsyncMock(return_value=Result.ok(owner))
    users.get_user_zone = AsyncMock(return_value=Result.ok(owner.zone()))
    processor = UserEntryProcessingService(
        entry_service=entries,
        activity_extractor=ActivityExtractorService(tasks_service=tasks_service),
    )

    reconcilers: dict[VaultKind, VaultReconciler] = {}
    for kind, root, acting in (
        (VaultKind.PERSONAL, personal, OWNER),
        (VaultKind.CONTENT, content, ADMIN),
    ):
        ingestion = build_ingestion_service(
            driver=neo4j_driver,
            default_user_uid=acting,
            ingestion_backend=build_production_backends(neo4j_driver, executor)[
                "ingestion_backend"
            ],
            user_entry_service=entries,
            user_entry_processor=processor if kind is VaultKind.PERSONAL else None,
        )
        allowlist = (
            build_sync_allowlist(root, content_root=content)
            if kind is VaultKind.PERSONAL
            else build_sync_allowlist(root, content_root=content, gates_je_pro=False)
        )
        descriptor = VaultDescriptor(
            kind=kind,
            root=root,
            owner_uid=acting,
            allowlist=allowlist,
            bridge=FilesystemVaultAdapter(allowed_root=root),
            supports_task_round_trip=kind is VaultKind.PERSONAL,
        )
        registry = (
            VaultRegistry(content=None, personal=descriptor)
            if kind is VaultKind.PERSONAL
            else VaultRegistry(content=descriptor, personal=None)
        )
        ingestion.vault_registry = registry
        ingestion.sync_allowlist = allowlist
        reconcilers[kind] = VaultReconciler(
            registry=registry,
            unified_ingestion=ingestion,
            user_entry_service=entries,
            tasks_service=tasks_service if kind is VaultKind.PERSONAL else Mock(),
            user_service=users,
        )
    return World(driver=neo4j_driver, personal=personal, content=content, reconcilers=reconcilers)


async def _settle_goal(world: World) -> str:
    """A goal with two linked tasks: one from a task file, one from a daily note's line."""
    (world.personal / GOAL_FILE).write_text(GOAL_TEXT)
    await world.sync(VaultKind.PERSONAL)
    goal_uid = (await world.rows(VaultKind.PERSONAL))[GOAL_FILE]
    (world.personal / "activity_notes" / "book-a-lesson.md").write_text(
        "---\ntype: task\ntitle: Book a swimming lesson\nconnections:\n"
        f"  contributes_to_goal: [{goal_uid}]\n---\n\nCall the leisure centre.\n"
    )
    (world.personal / DAILY_FILE).write_text(
        DAILY_TEXT.replace(
            "- [ ] Buy goggles @context(task)",
            f"- [ ] Swim two lengths @context(task) @link(goal:{goal_uid})",
        )
    )
    await world.sync(VaultKind.PERSONAL)
    await world.sync(VaultKind.PERSONAL)
    assert await world.goal_links() == 2
    return goal_uid


def _rename(root: Path, old: str, new: str, text: str) -> Path:
    (root / old).rename(root / new)
    (root / new).write_text(text)
    return root / new


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(
            GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: [10"),
            id="a-syntax-error",
        ),
        pytest.param(
            # A new title too: with its title kept, rule B pairs the file before the write.
            GOAL_TEXT.replace("progress_percentage: 10", 'progress_percentage: "40"').replace(
                "title: Learn to swim", "title: Learn to swim well"
            ),
            id="a-value-the-write-refuses",
        ),
        pytest.param(
            GOAL_TEXT.replace(
                "progress_percentage: 10", "progress_percentage: 10\nreviewed: 2026-02-30"
            ),
            id="a-date-yaml-cannot-build",
        ),
    ],
)
async def test_a_renamed_goal_left_broken_keeps_its_entity_and_links_until_the_fix(
    world: World, broken: str
) -> None:
    goal_uid = await _settle_goal(world)
    renamed = _rename(world.personal, GOAL_FILE, GOAL_RENAMED, broken)

    first = await world.sync(VaultKind.PERSONAL)
    second = await world.sync(VaultKind.PERSONAL)
    held = (await world.alive(goal_uid), await world.goal_links())
    renamed.write_text(GOAL_TEXT)
    fixed = await world.sync(VaultKind.PERSONAL)

    line = HOLD.format(gone=GOAL_FILE, new=GOAL_RENAMED)
    for stats in (first, second):
        assert stats.entities_deleted == 0
        assert [w for w in stats.warnings if w.startswith("deletion held")] == [line]
    assert held == (True, 2)
    assert fixed.moves == [f"{GOAL_FILE} → {GOAL_RENAMED}"]
    assert fixed.entities_deleted == 0
    assert not [w for w in fixed.warnings if w.startswith("deletion held")]
    assert (await world.rows(VaultKind.PERSONAL))[GOAL_RENAMED] == goal_uid
    assert await world.goal_links() == 2


async def test_the_preview_gives_the_hold_line_for_a_refusal_it_can_see(world: World) -> None:
    await _settle_goal(world)
    _rename(
        world.personal,
        GOAL_FILE,
        GOAL_RENAMED,
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: [10"),
    )

    hold, would_delete = await world.preview_hold(VaultKind.PERSONAL)
    synced = await world.sync(VaultKind.PERSONAL)

    assert would_delete == ()
    assert hold == HOLD.format(gone=GOAL_FILE, new=GOAL_RENAMED)
    assert hold in synced.warnings


async def test_fixed_to_other_text_and_title_the_goal_takes_its_new_uid_and_the_old_is_deleted(
    world: World,
) -> None:
    """The hold keeps the entity until the fix, not through it, when the fix changes the
    title too: a personal file authors no uid, and the move pass pairs it by its exact text
    or by its unchanged title, so the fixed file is a new goal and the old one is deleted in
    the fix's sync."""
    goal_uid = await _settle_goal(world)
    renamed = _rename(
        world.personal,
        GOAL_FILE,
        GOAL_RENAMED,
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: [10"),
    )
    held = await world.sync(VaultKind.PERSONAL)
    renamed.write_text(
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: 40").replace(
            "title: Learn to swim", "title: Learn to swim well"
        )
    )

    fixed = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert fixed.entities_deleted == 1
    assert fixed.moves == []
    new_uid = (await world.rows(VaultKind.PERSONAL))[GOAL_RENAMED]
    assert new_uid != goal_uid
    assert (await world.alive(goal_uid), await world.alive(new_uid)) == (False, True)
    assert await world.goal_links() == 0


async def test_a_note_deleted_beside_an_unrelated_broken_file_waits_for_it(world: World) -> None:
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    note_uid = (await world.rows(VaultKind.PERSONAL))[NOTE_FILE]
    (world.personal / NOTE_FILE).unlink()
    broken = world.personal / "activity_notes" / "new-goal.md"
    broken.write_text(BROKEN_GOAL)

    held = await world.sync(VaultKind.PERSONAL)
    alive_while_held = await world.alive(note_uid)
    broken.unlink()
    removed = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert alive_while_held
    assert HOLD.format(gone=NOTE_FILE, new="activity_notes/new-goal.md") in held.warnings
    assert removed.entities_deleted == 1
    assert not await world.alive(note_uid)
    assert NOTE_FILE not in await world.rows(VaultKind.PERSONAL)


async def test_a_note_whose_consent_is_withdrawn_is_retracted_beside_a_broken_file(
    world: World,
) -> None:
    """A ``je_pro`` note flipped to ``je_use: exemplar`` stays at its own path, so it
    is no renamed file: it is retracted in the same sync, while a note gone from
    disk beside it waits for the broken file."""
    (world.personal / "je_pro").mkdir()
    drill = world.personal / "je_pro" / "kick-drill.md"
    drill.write_text(
        "---\ntype: user_entry\npipeline: knowledge\ntitle: Kick drill\n---\n\n"
        "Kick from the hips, not the knees, and keep the ankles loose.\n"
    )
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    rows = await world.rows(VaultKind.PERSONAL)
    drill_uid, note_uid = rows["je_pro/kick-drill.md"], rows[NOTE_FILE]
    drill.write_text(
        drill.read_text().replace(
            "pipeline: knowledge\n", "pipeline: knowledge\nje_use: exemplar\n"
        )
    )
    (world.personal / NOTE_FILE).unlink()
    (world.personal / "activity_notes" / "new-goal.md").write_text(BROKEN_GOAL)

    held = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 1
    assert (await world.alive(drill_uid), await world.alive(note_uid)) == (False, True)
    assert [w for w in held.warnings if w.startswith("deletion held")] == [
        HOLD.format(gone=NOTE_FILE, new="activity_notes/new-goal.md")
    ]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        pytest.param(
            "activity_notes/new-goal.md", BROKEN_GOAL.replace("[10", "10"), id="a-valid-new-file"
        ),
        pytest.param("knowledge/plain.md", "# Just a note\n", id="a-note-with-no-type"),
        pytest.param("knowledge/Untitled.md", "", id="an-empty-markdown-file"),
    ],
)
async def test_a_note_deleted_beside_a_new_file_that_holds_nothing_is_deleted_at_once(
    world: World, name: str, text: str
) -> None:
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    note_uid = (await world.rows(VaultKind.PERSONAL))[NOTE_FILE]
    (world.personal / NOTE_FILE).unlink()
    (world.personal / name).write_text(text)

    synced = await world.sync(VaultKind.PERSONAL)

    assert synced.entities_deleted == 1
    assert not await world.alive(note_uid)
    assert not [w for w in synced.warnings if w.startswith("deletion held")]


async def test_a_note_renamed_and_grown_past_the_size_limit_keeps_its_entity(world: World) -> None:
    """The rename is not recognised, the new file being read by nothing; the hold is what
    keeps the entity, and the rename is recognised once the file is back under the limit."""
    old = world.personal / NOTE_FILE
    old.write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    uid = (await world.rows(VaultKind.PERSONAL))[NOTE_FILE]
    grown = "knowledge/breathing-long.md"
    new = _rename(world.personal, NOTE_FILE, grown, NOTE_TEXT)
    os.truncate(new, DEFAULT_MAX_FILE_SIZE_BYTES + 1)

    held = await world.sync(VaultKind.PERSONAL)

    [ignored] = held.ignored
    assert ignored.startswith(f"{grown} — ")
    assert "too large" in ignored
    assert held.errors == []
    assert held.warnings == [HOLD.format(gone=NOTE_FILE, new=grown)]
    assert held.entities_deleted == 0
    assert await world.alive(uid)

    new.write_text(NOTE_TEXT)
    fixed = await world.sync(VaultKind.PERSONAL)

    assert (fixed.ignored, fixed.errors, fixed.warnings) == ([], [], [])
    rows = await world.rows(VaultKind.PERSONAL)
    assert rows[grown] == uid
    assert NOTE_FILE not in rows


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser reads any file")
async def test_a_new_file_the_sync_cannot_read_holds_and_the_preview_says_why(
    world: World,
) -> None:
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    note_uid = (await world.rows(VaultKind.PERSONAL))[NOTE_FILE]
    (world.personal / NOTE_FILE).unlink()
    locked = world.personal / "knowledge" / "locked.md"
    locked.write_text(NOTE_TEXT)
    locked.chmod(0)
    try:
        preview = await world.reconcilers[VaultKind.PERSONAL].preview(VaultKind.PERSONAL, OWNER)
        held = await world.sync(VaultKind.PERSONAL)
    finally:
        locked.chmod(0o644)

    assert preview.is_ok, preview
    assert preview.value.would_ingest_examples == ()
    assert [line.split(" — ")[0] for line in preview.value.would_ignore_examples] == [
        "knowledge/locked.md"
    ]
    assert "could not be read" in preview.value.would_ignore_examples[0]
    line = HOLD.format(gone=NOTE_FILE, new="knowledge/locked.md")
    assert preview.value.hold_warning == line
    assert held.entities_deleted == 0
    assert line in held.warnings
    assert await world.alive(note_uid)


async def test_a_gone_daily_note_beside_a_broken_file_keeps_its_entry_and_task_edge(
    world: World,
) -> None:
    """The outbound pass reads each extraction entry's note; a held entry's note is gone,
    so the pass reports it unreadable on each sync the hold lasts — the line the valves'
    kept notes give too."""
    (world.personal / DAILY_FILE).write_text(DAILY_TEXT)
    await world.sync(VaultKind.PERSONAL)
    await world.sync(VaultKind.PERSONAL)
    entry_uid = (await world.rows(VaultKind.PERSONAL))[DAILY_FILE]
    (world.personal / DAILY_FILE).unlink()
    broken = world.personal / "activity_notes" / "new-goal.md"
    broken.write_text(BROKEN_GOAL)

    held = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert await world.alive(entry_uid)
    assert await world.count("(:Task)-[:EXTRACTED_FROM]->(:UserEntry)") == 1
    assert HOLD.format(gone=DAILY_FILE, new="activity_notes/new-goal.md") in held.warnings
    assert held.errors == [
        f"read_note failed for {DAILY_FILE}: [Errno 2] No such file or directory: '{DAILY_FILE}'"
    ]


async def test_a_renamed_step_left_broken_keeps_its_node_bookmark_and_map_edge(
    world: World,
) -> None:
    (world.content / PS_FILE).write_text(PS_TEXT)
    await world.sync(VaultKind.CONTENT)
    map_file = world.content / "swimming-map.md"
    map_file.write_text(
        f"---\ntype: path_step\nuid: {MAP_UID}\ntitle: Swimming map\nmoc: true\n"
        f"publication_state: published\n---\n\n- [[{PS_FILE.removesuffix('.md')}]]\n"
    )
    await world.sync(VaultKind.CONTENT)
    await world.sync(VaultKind.CONTENT)
    async with world.driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $owner}), (s:PathStep {uid: $uid}) MERGE (u)-[:BOOKMARKED]->(s)",
            owner=OWNER,
            uid=PS_UID,
        )
    organizes = f"(:PathStep {{uid: '{MAP_UID}'}})-[:ORGANIZES]->(:PathStep {{uid: '{PS_UID}'}})"
    assert await world.count(organizes) == 1
    renamed = _rename(
        world.content, PS_FILE, PS_RENAMED, PS_TEXT.replace("title: Breathing", "title: [Breathing")
    )
    # What Obsidian does to the link when the file it names is renamed.
    map_file.write_text(map_file.read_text().replace(PS_FILE.removesuffix(".md"), "breathing-step"))

    held = await world.sync(VaultKind.CONTENT)
    kept = (
        await world.alive(PS_UID),
        await world.count(f"(:User)-[:BOOKMARKED]->(:PathStep {{uid: '{PS_UID}'}})"),
        await world.count(organizes),
    )
    renamed.write_text(PS_TEXT)
    fixed = await world.sync(VaultKind.CONTENT)

    assert held.entities_deleted == 0
    assert HOLD.format(gone=PS_FILE, new=PS_RENAMED) in held.warnings
    assert kept == (True, 1, 1)
    assert fixed.moves == [f"{PS_FILE} → {PS_RENAMED}"]
    assert await world.count(organizes) == 1
    assert (await world.rows(VaultKind.CONTENT))[PS_RENAMED] == PS_UID


async def test_a_renamed_edge_file_left_broken_keeps_its_edge(world: World) -> None:
    for uid in (KU_A, KU_B):
        (world.content / f"{uid}.md").write_text(
            f"---\ntype: ku\nuid: {uid}\ntitle: {uid}\n---\nA ku.\n"
        )
    (world.content / EDGE_FILE).write_text(EDGE_TEXT)
    await world.sync(VaultKind.CONTENT)
    related = f"(:Ku {{uid: '{KU_A}'}})-[:RELATED_TO]->(:Ku {{uid: '{KU_B}'}})"
    assert await world.count(related) == 1
    renamed = _rename(world.content, EDGE_FILE, EDGE_RENAMED, EDGE_TEXT.replace("from:", "from: ["))

    held = await world.sync(VaultKind.CONTENT)
    kept = await world.count(related)
    renamed.write_text(EDGE_TEXT)
    fixed = await world.sync(VaultKind.CONTENT)

    assert (held.edges_deleted, kept) == (0, 1)
    assert HOLD.format(gone=EDGE_FILE, new=EDGE_RENAMED) in held.warnings
    assert fixed.moves == [f"{EDGE_FILE} → {EDGE_RENAMED}"]
    assert await world.count(related) == 1


# ---------------------------------------------------------------------------
# local_agent: the agent's wall is read on every sync
# ---------------------------------------------------------------------------

AGENT_FOLDERS = ("activity_notes", "knowledge", "periodic_notes")


class _InProcessAgent:
    """A WebSocket whose far end is the real agent handler, with no socket between."""

    def __init__(self, handler: VaultRPCHandler) -> None:
        self.handler = handler
        self.session: AgentSession | None = None

    # boundary: a JSON-RPC frame, heterogeneous by operation
    async def send_json(self, data: dict[str, Any]) -> None:
        # The session awaits a send; the handler answers in the same call.
        assert self.session is not None
        self.session.resolve(self.handler.handle(json.loads(json.dumps(data))))

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.session = None


@dataclass
class AgentWorld:
    world: World
    device: Path
    mirror: Path
    agent: _InProcessAgent
    puller: VaultMirrorPuller

    def hide(self, folder: str) -> None:
        """The person narrows the agent's wall on the device."""
        kept = tuple(f for f in AGENT_FOLDERS if f != folder)
        self.agent.handler = VaultRPCHandler(self.device, kept)


@pytest_asyncio.fixture
async def agent_world(neo4j_driver, clean_neo4j, tasks_service, tmp_path: Path) -> AgentWorld:
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=OWNER)
    device = tmp_path / "device"
    for folder in AGENT_FOLDERS:
        (device / folder).mkdir(parents=True)
    # Files that stay: with every tracked file gone, the global valve decides first.
    for name in ("shopping", "errands"):
        (device / "periodic_notes" / f"{name}.md").write_text(
            f"---\ntype: user_entry\npipeline: knowledge\ntitle: {name}\n---\n\n"
            f"A list for {name}: bread, apples and a birthday card.\n"
        )
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    content = tmp_path / "content"
    content.mkdir()

    channels = AgentChannelRegistry()
    agent = _InProcessAgent(VaultRPCHandler(device, AGENT_FOLDERS))
    session = AgentSession(agent, user_uid=str(OWNER), device_uid=generate_device_uid())  # type: ignore[arg-type]
    agent.session = session
    channels.register(session)

    allowlist = build_sync_allowlist(mirror, content_root=content)
    bridge = LocalAgentVaultAdapter(registry=channels, mirror_root=mirror)
    resolved = mirror.resolve()
    puller = VaultMirrorPuller(
        transport=bridge,
        mirror_root=mirror,
        allowed_folders=frozenset(
            d.relative_to(resolved).parts[0]
            for d in allowlist.allowed_dirs
            if d != resolved and d.is_relative_to(resolved)
        ),
    )
    descriptor = VaultDescriptor(
        kind=VaultKind.PERSONAL,
        root=mirror,
        owner_uid=OWNER,
        allowlist=allowlist,
        bridge=bridge,
        supports_task_round_trip=True,
        mirror_pull=puller,
    )
    registry = VaultRegistry(content=None, personal=descriptor)
    backends = build_production_backends(neo4j_driver)
    entries = UserEntryService(
        backend=backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=backends["sharing_backend"]),
    )
    ingestion = build_ingestion_service(
        driver=neo4j_driver,
        default_user_uid=OWNER,
        ingestion_backend=build_production_backends(neo4j_driver, Neo4jQueryExecutor(neo4j_driver))[
            "ingestion_backend"
        ],
        user_entry_service=entries,
        user_entry_processor=UserEntryProcessingService(
            entry_service=entries,
            activity_extractor=ActivityExtractorService(tasks_service=tasks_service),
        ),
    )
    ingestion.vault_registry = registry
    ingestion.sync_allowlist = allowlist
    owner = User(uid=OWNER, title=OWNER, preferences=UserPreferences(vault_write_consent=True))
    users = Mock()
    users.get_user = AsyncMock(return_value=Result.ok(owner))
    users.get_user_zone = AsyncMock(return_value=Result.ok(owner.zone()))
    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=entries,
        tasks_service=tasks_service,
        user_service=users,
    )
    world = World(
        driver=neo4j_driver,
        personal=mirror,
        content=content,
        reconcilers={VaultKind.PERSONAL: reconciler},
    )
    return AgentWorld(world=world, device=device, mirror=mirror, agent=agent, puller=puller)


async def _settle_note(agent_world: AgentWorld) -> str:
    (agent_world.device / NOTE_FILE).write_text(NOTE_TEXT)
    await agent_world.world.sync(VaultKind.PERSONAL)
    return (await agent_world.world.rows(VaultKind.PERSONAL))[NOTE_FILE]


def _held_lines(stats: VaultSyncStats) -> list[str]:
    return [w for w in stats.warnings if w.startswith("deletion held")]


async def test_a_folder_the_agent_hides_is_retracted_beside_a_broken_file(
    agent_world: AgentWorld,
) -> None:
    note_uid = await _settle_note(agent_world)
    agent_world.hide("knowledge")
    (agent_world.device / "activity_notes" / "new-goal.md").write_text(BROKEN_GOAL)

    hidden = await agent_world.world.sync(VaultKind.PERSONAL)

    assert not (agent_world.mirror / NOTE_FILE).exists()
    assert hidden.entities_deleted == 1
    assert not await agent_world.world.alive(note_uid)
    assert _held_lines(hidden) == []


async def test_a_folder_swept_by_a_sync_that_did_not_reconcile_is_retracted_by_the_next(
    agent_world: AgentWorld,
) -> None:
    """The sweep ran (here: the refresh alone, as in a sync that failed after it),
    so the next refresh sweeps nothing; the folder is still hidden, and that is
    what decides."""
    note_uid = await _settle_note(agent_world)
    agent_world.hide("knowledge")
    swept = await agent_world.puller.refresh(str(OWNER))
    assert swept.is_ok and swept.value.deleted == 1
    assert NOTE_FILE in await agent_world.world.rows(VaultKind.PERSONAL)
    (agent_world.device / "activity_notes" / "new-goal.md").write_text(BROKEN_GOAL)

    later = await agent_world.world.sync(VaultKind.PERSONAL)

    assert later.entities_deleted == 1
    assert not await agent_world.world.alive(note_uid)
    assert _held_lines(later) == []


async def test_a_note_deleted_on_the_device_is_held_beside_a_broken_file(
    agent_world: AgentWorld,
) -> None:
    note_uid = await _settle_note(agent_world)
    (agent_world.device / NOTE_FILE).unlink()
    (agent_world.device / "activity_notes" / "new-goal.md").write_text(BROKEN_GOAL)

    held = await agent_world.world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert await agent_world.world.alive(note_uid)
    assert _held_lines(held) == [HOLD.format(gone=NOTE_FILE, new="activity_notes/new-goal.md")]


# ---------------------------------------------------------------------------
# A new file YAML cannot build; a map linking a held row
# ---------------------------------------------------------------------------


def _unbuildable(path: str, value: str) -> str:
    document = f"type: goal\ntitle: Swim\nflag: {value}\n"
    return document if path.endswith(".yaml") else f"---\n{document}---\n\nBody.\n"


UNBUILDABLE = [
    pytest.param("!!bool maybe", id="bool"),
    pytest.param("!!timestamp nope", id="timestamp"),
]


@pytest.mark.parametrize("value", UNBUILDABLE)
@pytest.mark.parametrize(
    ("gone_file", "gone_text", "new_file"),
    [
        pytest.param(NOTE_FILE, NOTE_TEXT, "activity_notes/swim.yaml", id="note-beside-a-yaml"),
        pytest.param(GOAL_FILE, GOAL_TEXT, "activity_notes/swim.md", id="goal-beside-a-md"),
        pytest.param(DAILY_FILE, DAILY_TEXT, "activity_notes/swim.md", id="daily-beside-a-md"),
    ],
)
async def test_a_new_file_yaml_cannot_build_holds_the_deletion(
    world: World, gone_file: str, gone_text: str, new_file: str, value: str
) -> None:
    """The file is one the sync could not store, so it holds the deletion, and the sync
    finishes with it as one ignored file."""
    gone = world.personal / gone_file
    gone.write_text(gone_text)
    await world.sync(VaultKind.PERSONAL)
    gone_uid = (await world.rows(VaultKind.PERSONAL))[gone_file]
    gone.unlink()
    (world.personal / new_file).write_text(_unbuildable(new_file, value))

    held = await world.sync(VaultKind.PERSONAL)

    assert (held.entities_deleted, held.files_failed, held.files_ignored) == (0, 0, 1)
    assert await world.alive(gone_uid)
    assert HOLD.format(gone=gone_file, new=new_file) in held.warnings


@pytest.mark.parametrize("value", UNBUILDABLE)
async def test_a_new_file_yaml_cannot_build_beside_no_deletion_is_one_ignored_file(
    world: World, value: str
) -> None:
    (world.personal / NOTE_FILE).write_text(NOTE_TEXT)
    await world.sync(VaultKind.PERSONAL)
    (world.personal / "activity_notes" / "swim.md").write_text(
        _unbuildable("activity_notes/swim.md", value)
    )

    synced = await world.sync(VaultKind.PERSONAL)

    assert (synced.entities_deleted, synced.files_failed, synced.files_ignored) == (0, 0, 1)
    assert not [w for w in synced.warnings if w.startswith("deletion held")]


async def test_the_preview_lists_a_new_file_yaml_cannot_build_as_not_ingested(
    world: World,
) -> None:
    """The sync's parse stage refuses an impossible date: the preview lists the file as
    not ingested, with the sync's hold line."""
    (world.personal / GOAL_FILE).write_text(GOAL_TEXT)
    await world.sync(VaultKind.PERSONAL)
    (world.personal / GOAL_FILE).unlink()
    new_file = "activity_notes/swim.md"
    (world.personal / new_file).write_text(_unbuildable(new_file, "2026-02-30"))

    result = await world.reconcilers[VaultKind.PERSONAL].preview(VaultKind.PERSONAL, OWNER)

    assert result.is_ok, result
    preview = result.value
    assert (preview.would_ingest_count, preview.would_ingest_examples) == (0, ())
    assert [line.split(" — ")[0] for line in preview.would_ignore_examples] == [new_file]
    assert preview.hold_warning == HOLD.format(gone=GOAL_FILE, new=new_file)
    assert preview.would_delete_entity_examples == ()


def _knowledge_note(title: str, body: str) -> str:
    return f"---\ntype: user_entry\npipeline: knowledge\ntitle: {title}\n---\n\n{body}\n"


MAP_FILE = "knowledge/map.md"


def _map(link: str) -> str:
    return f"---\ntype: user_entry\npipeline: knowledge\ntitle: Map\nmoc: true\n---\n\n[[{link}]]\n"


async def _map_state(world: World) -> tuple[list[str], bool]:
    """What the map links (target titles), and whether its tracker row is pending."""
    targets = await world.read(
        "MATCH (:Entity {title: 'Map'})-[:ORGANIZES]->(t) RETURN t.title AS title ORDER BY title"
    )
    row = await world.read(
        "MATCH (m:IngestionMetadata) WHERE m.file_path ENDS WITH $suffix "
        "RETURN m.file_mtime AS mtime",
        suffix=f"/{MAP_FILE}",
    )
    return [t["title"] for t in targets], row[0]["mtime"] == PENDING_MTIME


async def _two_notes_then_a_hold(world: World, link: str) -> Path:
    """``knowledge/a.md``, ``knowledge/sub/a.md`` and ``knowledge/b.md`` stored; then
    ``a.md`` deleted beside a broken new file, and a new map linking ``[[link]]``.
    Returns the broken file."""
    knowledge = world.personal / "knowledge"
    (knowledge / "sub").mkdir()
    (knowledge / "a.md").write_text(_knowledge_note("Top A", "Lungs fill slowly; count four."))
    (knowledge / "sub" / "a.md").write_text(_knowledge_note("Sub A", "Kick from the hip."))
    (knowledge / "b.md").write_text(_knowledge_note("B", "Glide after every stroke."))
    await world.sync(VaultKind.PERSONAL)
    (knowledge / "a.md").unlink()
    broken = world.personal / "activity_notes" / "new-goal.md"
    broken.write_text(BROKEN_GOAL)
    (world.personal / MAP_FILE).write_text(_map(link))
    return broken


async def test_a_map_linking_a_held_row_is_retried_once_the_hold_clears(world: World) -> None:
    """``[[a]]`` resolves to the shortest tracked path, the held ``a.md``: during the hold the
    map links its entity and stays pending, so the sync that deletes it links ``sub/a.md``."""
    broken = await _two_notes_then_a_hold(world, "a")

    held = await world.sync(VaultKind.PERSONAL)
    during = await _map_state(world)
    broken.unlink()
    cleared = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert during == (["Top A"], True)
    assert cleared.entities_deleted == 1
    assert await _map_state(world) == (["Sub A"], False)


async def test_a_map_linking_no_held_row_is_complete_during_a_hold(world: World) -> None:
    broken = await _two_notes_then_a_hold(world, "b")

    held = await world.sync(VaultKind.PERSONAL)

    assert held.entities_deleted == 0
    assert broken.exists()
    assert await _map_state(world) == (["B"], False)


# ---------------------------------------------------------------------------
# A file moved over another tracked file, with a mistake in it
# ---------------------------------------------------------------------------

OVER = "stroke.md"
OVER_UID = f"ps.{MARK}.stroke"
LINKS_UID = f"ps.{MARK}.links"
BESIDE_UID = f"ps.{MARK}.beside"
NEW_TEACHER = seed_user_uid(f"{MARK}_new_teacher")
COLON_TARGET = ("title: Breathing\n", "title: Breathing\nuses_kus: [ku:zzz.a]\n")
MISTYPED_DATE = ("title: Breathing\n", "title: Breathing\nreviewed: 2026-02-30\n")
SYNTAX_ERROR = ("title: Breathing\n", "title: [Breathing\n")
UNUSABLE_UID = (f"uid: {PS_UID}\n", f"uid: {PS_UID.replace('.', ':')}\n")


def _step(uid: str, fields: str = "", body: str = "A step.") -> str:
    return (
        f"---\ntype: path_step\nuid: {uid}\ntitle: {uid}\n{fields}"
        f"publication_state: published\n---\n\n{body}\n"
    )


async def _bookmark(world: World, uid: str) -> None:
    async with world.driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $owner}), (s:PathStep {uid: $uid}) MERGE (u)-[:BOOKMARKED]->(s)",
            owner=OWNER,
            uid=uid,
        )


async def _edges_between(world: World, source: str, target: str) -> int:
    return await world.count(f"(:Entity {{uid: '{source}'}})-[]->(:Entity {{uid: '{target}'}})")


def _hold_lines(stats: VaultSyncStats) -> list[str]:
    """Every line about a deletion that did not happen, whichever guard gave it."""
    return [w for w in stats.warnings if w.startswith("deletion ")]


@pytest.mark.parametrize(
    "mistake",
    [
        pytest.param(COLON_TARGET, id="a-colon-spelled-target"),
        pytest.param(MISTYPED_DATE, id="a-mistyped-date"),
        pytest.param(SYNTAX_ERROR, id="a-syntax-error"),
        pytest.param(UNUSABLE_UID, id="a-uid-no-node-can-have"),
    ],
)
async def test_a_step_moved_over_another_file_with_a_mistake_keeps_its_entity_and_links(
    world: World, mistake: tuple[str, str]
) -> None:
    (world.content / PS_FILE).write_text(PS_TEXT)
    (world.content / OVER).write_text(_step(OVER_UID))
    (world.content / "links.md").write_text(
        _step(LINKS_UID, f"prerequisite_step_uids: [{PS_UID}]\n")
    )
    await world.sync(VaultKind.CONTENT)
    await _bookmark(world, PS_UID)
    moved = _rename(world.content, PS_FILE, OVER, PS_TEXT.replace(*mistake))

    hold, would_delete = await world.preview_hold(VaultKind.CONTENT)
    first = await world.sync(VaultKind.CONTENT)
    second = await world.sync(VaultKind.CONTENT)
    moved.write_text(PS_TEXT)
    fixed = await world.sync(VaultKind.CONTENT)
    quiet = await world.sync(VaultKind.CONTENT)

    line = HOLD.format(gone=PS_FILE, new=OVER)
    assert (hold, would_delete) == (line, ())
    for stats in (first, second):
        assert _hold_lines(stats) == [line]
        assert stats.entities_deleted == 0
        assert len(stats.ignored) == 1
    assert fixed.moves == [f"{PS_FILE} → {OVER}"]
    assert (fixed.entities_deleted, fixed.warnings) == (0, [])
    assert (quiet.entries_ingested, quiet.warnings) == (0, [])
    assert (await world.rows(VaultKind.CONTENT))[OVER] == PS_UID
    bookmark = f"(:User)-[:BOOKMARKED]->(:PathStep {{uid: '{PS_UID}'}})"
    assert await world.count(bookmark) == 1, "a learner's bookmark is on the entity, not the file"
    assert await _edges_between(world, LINKS_UID, PS_UID) == 1


@pytest.mark.parametrize(
    ("uid_line", "mistake"),
    [
        pytest.param(True, "uses_kus: [ku:zzz.a]\n", id="a-colon-spelled-target"),
        pytest.param(True, "reviewed: 2026-02-30\n", id="a-mistyped-date"),
        pytest.param(False, "uses_kus: [ku:zzz.a]\n", id="a-uid-taken-from-the-file-name"),
    ],
)
async def test_an_ordinary_mistake_in_a_tracked_step_holds_no_unrelated_deletion(
    world: World, uid_line: bool, mistake: str
) -> None:
    """The file names its own uid, or takes it from its own name, so it is no gone file."""
    text = _step("ps.stroke") if uid_line else _step("ps.stroke").replace("uid: ps.stroke\n", "")
    (world.content / OVER).write_text(text)
    (world.content / PS_FILE).write_text(PS_TEXT)
    (world.content / "beside.md").write_text(_step(BESIDE_UID))
    await world.sync(VaultKind.CONTENT)
    assert (await world.rows(VaultKind.CONTENT))[OVER] == "ps.stroke"
    (world.content / OVER).write_text(
        text.replace("publication_state", f"{mistake}publication_state")
    )
    (world.content / PS_FILE).unlink()

    preview = await world.preview_hold(VaultKind.CONTENT)
    synced = await world.sync(VaultKind.CONTENT)

    assert preview == (None, (PS_FILE,))
    assert len(synced.ignored) == 1
    assert (synced.entities_deleted, _hold_lines(synced)) == (1, [])
    assert (await world.alive(PS_UID), await world.alive("ps.stroke")) == (False, True)


async def test_a_step_whose_yaml_cannot_be_read_holds_an_unrelated_deletion(world: World) -> None:
    """Nobody can tell it from a gone file moved over it, so the deletion waits, and says so."""
    (world.content / OVER).write_text(_step(OVER_UID))
    (world.content / PS_FILE).write_text(PS_TEXT)
    await world.sync(VaultKind.CONTENT)
    (world.content / OVER).write_text(_step(OVER_UID).replace("title: ", "title: ["))
    (world.content / PS_FILE).unlink()

    held = await world.sync(VaultKind.CONTENT)
    (world.content / OVER).write_text(_step(OVER_UID, body="Mended."))
    fixed = await world.sync(VaultKind.CONTENT)

    assert (held.entities_deleted, _hold_lines(held)) == (0, [HOLD.format(gone=PS_FILE, new=OVER)])
    assert (fixed.entities_deleted, _hold_lines(fixed)) == (1, [])
    assert not await world.alive(PS_UID)


async def test_a_renamed_step_that_names_its_uid_is_held_with_one_line(world: World) -> None:
    (world.content / PS_FILE).write_text(PS_TEXT)
    (world.content / OVER).write_text(_step(OVER_UID))
    await world.sync(VaultKind.CONTENT)
    _rename(world.content, PS_FILE, PS_RENAMED, PS_TEXT.replace(*COLON_TARGET))

    preview = await world.preview_hold(VaultKind.CONTENT)
    held = await world.sync(VaultKind.CONTENT)

    line = HOLD.format(gone=PS_FILE, new=PS_RENAMED)
    assert preview == (line, ())
    assert _hold_lines(held) == [line]


async def test_the_majority_valve_counts_the_deletions_that_files_with_a_mistake_hold(
    world: World,
) -> None:
    """11 of 20 files gone is a refused majority; two of them moved over other files with a
    mistake leave nine, under the valve's floor, which the valve must not read as nine."""
    names = [f"{MARK}-{number}" for number in range(20)]
    for name in names:
        (world.content / f"{name}.md").write_text(_step(f"ps.{name}"))
    await world.sync(VaultKind.CONTENT)
    for name in names[:11]:
        (world.content / f"{name}.md").unlink()
    for gone, over in ((names[0], names[18]), (names[1], names[19])):
        (world.content / f"{over}.md").write_text(_step(f"ps.{gone}", "uses_kus: [ku:zzz.a]\n"))

    refused = await world.sync(VaultKind.CONTENT)

    assert refused.entities_deleted == 0
    assert [w for w in refused.warnings if "11 of 20 tracked files" in w]
    assert await world.count("(:PathStep)") == 20


@pytest.mark.parametrize(
    "mistake",
    [
        pytest.param(COLON_TARGET, id="a-colon-spelled-target"),
        pytest.param(MISTYPED_DATE, id="a-mistyped-date"),
    ],
)
async def test_a_link_to_a_new_file_with_a_mistake_is_drawn_once_the_file_is_fixed(
    world: World, mistake: tuple[str, str]
) -> None:
    """From a file's frontmatter and from a map's body; the Edge file's own ``ORGANIZES``
    edge from that map, which its body does not link, outlives the map's repeated reads."""
    (world.content / OVER).write_text(_step(OVER_UID))
    (world.content / "links.md").write_text(
        _step(LINKS_UID, f"prerequisite_step_uids: [{PS_UID}]\n")
    )
    (world.content / "map.md").write_text(
        _step(MAP_UID, "moc: true\n", body=f"- [[{PS_RENAMED.removesuffix('.md')}]]")
    )
    odd = world.content / PS_RENAMED
    odd.write_text(PS_TEXT.replace(*mistake))

    refused = await world.sync(VaultKind.CONTENT)
    (world.content / "map-over.yaml").write_text(
        f"type: Edge\nfrom: {MAP_UID}\nto: {OVER_UID}\nrelationship: ORGANIZES\n"
    )
    again = await world.sync(VaultKind.CONTENT)
    await world.sync(VaultKind.CONTENT)
    odd.write_text(PS_TEXT)
    await world.sync(VaultKind.CONTENT)
    quiet = await world.sync(VaultKind.CONTENT)

    missing = f"{LINKS_UID}: relationship target '{PS_UID}' does not exist — edge not created"
    for stats in (refused, again):
        assert stats.warnings.count(missing) == 1
    assert await _edges_between(world, LINKS_UID, PS_UID) == 1
    assert await _edges_between(world, MAP_UID, PS_UID) == 1
    assert await _edges_between(world, MAP_UID, OVER_UID) == 1
    assert (quiet.entries_ingested, quiet.warnings) == (0, [])


async def test_a_file_linking_to_a_refused_file_thrown_away_is_read_once_more(
    world: World,
) -> None:
    """Two refused files name one uid; the linking file waits for the last of them."""
    (world.content / "links.md").write_text(
        _step(LINKS_UID, f"prerequisite_step_uids: [{PS_UID}]\n")
    )
    for name in (PS_FILE, PS_RENAMED):
        (world.content / name).write_text(PS_TEXT.replace(*COLON_TARGET))
    await world.sync(VaultKind.CONTENT)

    read = []
    for name in (PS_FILE, PS_RENAMED):
        (world.content / name).unlink()
        read.append((await world.sync(VaultKind.CONTENT)).entries_ingested)
    quiet = await world.sync(VaultKind.CONTENT)

    assert read == [1, 1]
    assert (quiet.entries_ingested, quiet.warnings, quiet.ignored) == (0, [], [])


async def test_a_file_linking_to_a_loose_notes_uid_does_not_wait_for_it(world: World) -> None:
    """A note with no ``type:`` is set aside on purpose: it is no file to be fixed."""
    (world.content / "links.md").write_text(
        _step(LINKS_UID, f"prerequisite_step_uids: [{PS_UID}]\n")
    )
    (world.content / PS_FILE).write_text(PS_TEXT.replace("type: path_step\n", ""))
    await world.sync(VaultKind.CONTENT)

    quiet = await world.sync(VaultKind.CONTENT)

    assert (quiet.entries_ingested, quiet.warnings) == (0, [])


@pytest.mark.parametrize("stored", [True, False], ids=["a-draft", "nothing"])
async def test_a_personal_file_does_not_learn_whether_the_uid_it_names_is_in_use(
    world: World, stored: bool
) -> None:
    """Its file is refused for the line, and a file linking to that uid reads the same way."""
    named = f"ku.{MARK}.unpublished"
    if stored:
        (world.content / "unpublished.md").write_text(
            f"---\ntype: ku\nuid: {named}\ntitle: Tides\npublication_state: draft\n---\n\nA.\n"
        )
        await world.sync(VaultKind.CONTENT)
    (world.personal / GOAL_FILE).write_text(
        GOAL_TEXT.replace("type: goal\n", f"type: goal\nuid: {named}\n")
    )
    (world.personal / "activity_notes" / "book-a-lesson.md").write_text(
        f"---\ntype: task\ntitle: Book a lesson\nconnections:\n  applies_knowledge: [{named}]\n---\n\nB.\n"
    )
    first = await world.sync(VaultKind.PERSONAL)
    assert [line for line in first.warnings if named in line], first.warnings

    second = await world.sync(VaultKind.PERSONAL)

    assert (second.entries_ingested, second.warnings) == (0, [])


@pytest.mark.parametrize("mistake", ["", "reviewed: 2026-02-30\n"], ids=["valid", "a-mistake"])
async def test_an_exercise_moved_over_another_and_given_a_new_teacher_has_that_one_alone(
    world: World, mistake: str
) -> None:
    """The links the author dropped with the move are those of the exercise's own old file."""
    async with world.driver.session() as session:
        await session.run(
            "UNWIND $uids AS uid MERGE (u:User {uid: uid}) SET u.title = uid, u.role = 'admin'",
            uids=[ADMIN, NEW_TEACHER],
        )
    exercise = (
        "---\ntype: exercise\nuid: ex.{name}\ntitle: {name}\nscope: curriculum\n"
        "instructions: Swim.\nteacher: {teacher}\n{more}---\n\nSwim {name}.\n"
    )
    for name, teacher in (("kick", ADMIN), ("glide", NEW_TEACHER)):
        text = exercise.format(name=name, teacher=teacher, more="")
        (world.content / f"{name}.md").write_text(text)
    await world.sync(VaultKind.CONTENT)
    moved = exercise.format(name="kick", teacher=NEW_TEACHER, more=mistake)
    over = _rename(world.content, "kick.md", "glide.md", moved)
    await world.sync(VaultKind.CONTENT)
    over.write_text(exercise.format(name="kick", teacher=NEW_TEACHER, more="tags: [pool]\n"))
    await world.sync(VaultKind.CONTENT)

    teachers = await world.read(
        "MATCH (:Exercise {uid: 'ex.kick'})-[:REVIEWED_BY]->(u) RETURN u.uid AS uid"
    )

    assert teachers == [{"uid": NEW_TEACHER}]


@pytest.mark.parametrize("mistake", ["", "reviewed: 2026-02-30\n"], ids=["valid", "a-mistake"])
async def test_a_step_moved_over_another_keeps_an_edge_files_link_that_the_other_authored(
    world: World, mistake: str
) -> None:
    """What the file at that path authored before is no line of the step moved over it."""
    for uid in (KU_A, KU_B):
        (world.content / f"{uid}.md").write_text(f"---\ntype: ku\nuid: {uid}\n---\nA ku.\n")
    (world.content / "a.md").write_text(_step(PS_UID, f"uses_kus: [{KU_A}]\n"))
    (world.content / OVER).write_text(_step(OVER_UID, f"uses_kus: [{KU_B}]\n"))
    (world.content / EDGE_FILE).write_text(
        f"type: Edge\nfrom: {PS_UID}\nto: {KU_B}\nrelationship: USES_KU\n"
    )
    await world.sync(VaultKind.CONTENT)
    moved = _step(PS_UID, f"uses_kus: [{KU_A}]\n{mistake}")
    over = _rename(world.content, "a.md", OVER, moved)
    await world.sync(VaultKind.CONTENT)
    over.write_text(_step(PS_UID, f"uses_kus: [{KU_A}]\n", body="Mended."))
    await world.sync(VaultKind.CONTENT)

    assert (await world.rows(VaultKind.CONTENT))[OVER] == PS_UID
    assert await _edges_between(world, PS_UID, KU_A) == 1
    assert await _edges_between(world, PS_UID, KU_B) == 1, "only its Edge file takes that link"


async def test_an_exercise_moved_over_another_with_a_teacher_who_is_none_keeps_its_entity(
    world: World,
) -> None:
    """The teacher is read in the graph, after the parse and before any write."""
    async with world.driver.session() as session:
        await session.run("MATCH (u:User {uid: $uid}) SET u.role = 'admin'", uid=ADMIN)
    exercise = (
        "---\ntype: exercise\nuid: ex.{name}\ntitle: {name}\nscope: curriculum\n"
        "instructions: Swim.\nteacher: {teacher}\n---\n\nSwim {name}.\n"
    )
    for name in ("kick", "glide"):
        (world.content / f"{name}.md").write_text(exercise.format(name=name, teacher=ADMIN))
    (world.content / "links.md").write_text(_step(LINKS_UID, "exercise_uids: [ex.kick, ex.turn]\n"))
    (world.content / "turn.md").write_text(exercise.format(name="turn", teacher=OWNER))
    await world.sync(VaultKind.CONTENT)
    _rename(world.content, "kick.md", "glide.md", exercise.format(name="kick", teacher=OWNER))

    held = await world.sync(VaultKind.CONTENT)
    kept = await _edges_between(world, LINKS_UID, "ex.kick")
    for name, file in (("kick", "glide.md"), ("turn", "turn.md")):
        (world.content / file).write_text(exercise.format(name=name, teacher=ADMIN))
    fixed = await world.sync(VaultKind.CONTENT)

    assert (held.entities_deleted, len(held.errors), kept) == (0, 2, 1)
    assert _hold_lines(held) == [
        HOLD.format(gone="kick.md", new="glide.md and turn.md")
        .replace("it may be", "either may be")
        .replace("fix or remove it", "fix or remove them")
    ]
    assert fixed.moves == ["kick.md → glide.md"]
    for name in ("kick", "turn"):
        assert await _edges_between(world, LINKS_UID, f"ex.{name}") == 1


@pytest.mark.parametrize(
    "mistake", ["progress_percentage: [10", "uid: goal.zzz.mine", "progress_percentage: lots"]
)
async def test_a_goal_moved_over_another_keeps_its_entity_until_the_file_is_fixed(
    world: World, mistake: str
) -> None:
    """A personal file's identity is its path's, so the file, once stored, is the goal that
    was there: the hold gives its owner the time and the line to put it back at a new path."""
    other = "activity_notes/run.md"
    (world.personal / other).write_text(GOAL_TEXT.replace("Learn to swim", "Learn to run"))
    goal_uid = await _settle_goal(world)
    moved = _rename(
        world.personal, GOAL_FILE, other, GOAL_TEXT.replace("progress_percentage: 10", mistake)
    )

    held = await world.sync(VaultKind.PERSONAL)
    kept = (await world.alive(goal_uid), await world.goal_links())
    moved.rename(world.personal / GOAL_RENAMED)
    (world.personal / GOAL_RENAMED).write_text(GOAL_TEXT)
    (world.personal / other).write_text(GOAL_TEXT.replace("Learn to swim", "Learn to run"))
    put_back = await world.sync(VaultKind.PERSONAL)

    assert _hold_lines(held) == [HOLD.format(gone=GOAL_FILE, new=other)]
    assert (held.entities_deleted, kept) == (0, (True, 2))
    assert put_back.moves == [f"{GOAL_FILE} → {GOAL_RENAMED}"]
    assert (await world.alive(goal_uid), await world.goal_links()) == (True, 2)


async def test_a_daily_note_moved_over_another_with_a_mistake_keeps_its_entry_and_task(
    world: World,
) -> None:
    over = "periodic_notes/2026-08-24.md"
    (world.personal / DAILY_FILE).write_text(DAILY_TEXT)
    (world.personal / over).write_text(
        DAILY_TEXT.replace("08-23", "08-24").replace("Buy goggles", "Swim")
    )
    await world.sync(VaultKind.PERSONAL)
    await world.sync(VaultKind.PERSONAL)
    entry_uid = (await world.rows(VaultKind.PERSONAL))[DAILY_FILE]
    note = (world.personal / DAILY_FILE).read_text()
    moved = _rename(
        world.personal, DAILY_FILE, over, note.replace("date: 2026-08-23\n", "date: 2026-08-32\n")
    )

    preview = await world.preview_hold(VaultKind.PERSONAL)
    held = await world.sync(VaultKind.PERSONAL)
    kept = await world.alive(entry_uid)
    moved.write_text(note)
    fixed = await world.sync(VaultKind.PERSONAL)

    line = HOLD.format(gone=DAILY_FILE, new=over)
    assert preview == (line, ())
    assert (_hold_lines(held), held.entities_deleted, kept) == ([line], 0, True)
    assert fixed.moves == [f"{DAILY_FILE} → {over}"]
    assert await world.alive(entry_uid)
    [task] = await world.read(
        "MATCH (t:Task {title: 'Buy goggles'})-[:EXTRACTED_FROM]->(e:UserEntry) "
        "RETURN e.uid AS entry, t.retired_vault_id AS retired"
    )
    assert task == {"entry": entry_uid, "retired": None}


async def test_changed_files_the_sync_will_store_hold_nothing_in_the_preview(world: World) -> None:
    """A changed note keeps its old row in the dry run: it is no file the sync refused."""
    note, goal = world.personal / NOTE_FILE, world.personal / GOAL_FILE
    note.write_text(NOTE_TEXT)
    goal.write_text(GOAL_TEXT)
    gone = world.personal / "knowledge" / "gone.md"
    gone.write_text(_knowledge_note("Gone", "A note about gliding off the wall."))
    await world.sync(VaultKind.PERSONAL)
    note.write_text(NOTE_TEXT + "Again.\n")
    goal.write_text(GOAL_TEXT + "Again.\n")
    gone.unlink()

    preview = await world.preview_hold(VaultKind.PERSONAL)
    synced = await world.sync(VaultKind.PERSONAL)

    assert preview == (None, ("knowledge/gone.md",))
    assert (synced.entities_deleted, _hold_lines(synced)) == (1, [])


async def test_a_goal_moved_over_another_on_the_device_is_held(agent_world: AgentWorld) -> None:
    other = agent_world.device / "activity_notes" / "run.md"
    (agent_world.device / GOAL_FILE).write_text(GOAL_TEXT)
    other.write_text(GOAL_TEXT.replace("Learn to swim", "Learn to run"))
    await agent_world.world.sync(VaultKind.PERSONAL)
    _rename(
        agent_world.device,
        GOAL_FILE,
        "activity_notes/run.md",
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: [10"),
    )

    held = await agent_world.world.sync(VaultKind.PERSONAL)

    assert _held_lines(held) == [HOLD.format(gone=GOAL_FILE, new="activity_notes/run.md")]
    assert held.entities_deleted == 0
    assert await agent_world.world.count("(:Goal)") == 2


async def test_a_tracked_file_the_mirror_could_not_fetch_holds_nothing(
    agent_world: AgentWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its copy is the one last stored: nothing of the vault was read and refused."""
    goal = agent_world.device / GOAL_FILE
    goal.write_text(GOAL_TEXT)
    note_uid = await _settle_note(agent_world)
    goal.write_text(GOAL_TEXT + "Again.\n")
    (agent_world.device / NOTE_FILE).unlink()
    transport = agent_world.puller._transport
    read_note = transport.read_note

    async def refuse_the_goal(user_uid: Any, path: str) -> Any:  # boundary: the port's own types
        if path == GOAL_FILE:
            raise ConnectionError("no answer")
        return await read_note(user_uid, path)

    monkeypatch.setattr(transport, "read_note", refuse_the_goal)

    synced = await agent_world.world.sync(VaultKind.PERSONAL)

    assert synced.mirror_files_stale == 1
    assert (synced.entities_deleted, _held_lines(synced)) == (1, [])
    assert not await agent_world.world.alive(note_uid)
