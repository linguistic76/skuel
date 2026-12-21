"""A renamed personal Activity file keeps its entity when its title is unchanged.

A personal file authors no uid, so a rename is a new path. The content-hash pass pairs a
rename with no edit and the similarity pass pairs a note's by its body; an Activity node
stores no body, so the similarity pass cannot pair an Activity file renamed and edited. The
title pass pairs it by the title: a gone file's node and a new file of the same Activity type
whose ``title:`` is the node's stored title, each the only one of its kind in that sync, keep
one entity — its uid, links, status and the fields set in the app (ADR-070 amendment, rule B).

Measured here:

- each of the six types, renamed with a body or a frontmatter edit, is paired, and the
  preview names the move the sync makes; with its title edited too, it is a new entity;
- a goal deleted while another goal with the same title is made is paired: the ruled
  outcome, the one wrong pair the rule accepts;
- no pair on a tie (counted over every new file that reads as that type and title, one the
  sync refuses included), across types, against a note, with no ``title:`` line, a ``name:``
  line, or a title changed only in case and spacing;
- a goal renamed with a value the write refuses is paired before the write and kept through
  its fix to other text; one renamed with a syntax error is held, then paired at the fix;
- a gone file still on disk but walled, or under a folder the agent's wall hides, is never a
  title pair; the hash and similarity passes still pair those;
- on ``local_agent``, a renamed file the mirror could not fetch is held, then paired by the
  sync that fetches it;
- ten goals moved and edited keep all ten entities;
- a new goal at the path a moved goal left (by either pass) is its own entity, the moved goal
  untouched, through the sync, the single-file door and the preview, and after a task was
  there; a goal deleted in the app and edited takes the uid its own row holds; a path given
  away twice takes its third uid again after a lost row, while the moved files hold the others;
- a failed title read keeps the hash pass's pairs and fails the preview; a failed move pass
  and a failed title read each warn in a fixed text, never the error's.

The syncs run through the real ``VaultReconciler`` over temp vaults and the test container.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.vault.filesystem_adapter import FilesystemVaultAdapter
from core.models.enums.entity_enums import EntityStatus
from core.models.goal.goal_request import GoalUpdateRequest
from core.models.user.user import User, UserPreferences
from core.ports.vault_bridge_protocol import (
    AgentWall,
    NoteSnapshot,
    VaultFileStat,
    VaultListing,
    VaultSyncStats,
)
from core.services.dsl.activity_extractor import ActivityExtractorService
from core.services.ingestion.batch import MOVE_PASS_FAILED
from core.services.ingestion.config import SyncAllowlist, build_sync_allowlist
from core.services.ingestion.ingestion_tracker import TITLE_PASS_FAILED
from core.services.sharing.unified_sharing_service import UnifiedSharingService
from core.services.user_entry.user_entry_processing_service import UserEntryProcessingService
from core.services.user_entry.user_entry_service import UserEntryService
from core.services.vault.mirror_sync import VaultMirrorPuller
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler, VaultSyncPreview
from core.utils.result_simplified import Errors, Result
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = pytest.mark.asyncio

MARK = "zzztitlepair"
OWNER = seed_user_uid(MARK)
FOLDERS = ("periodic_notes", "personal_notes", "activity_notes", "knowledge")

GOAL_FILE = "activity_notes/learn-to-swim.md"
GOAL_RENAMED = "activity_notes/swimming.md"
GOAL_TEXT = (
    "---\ntype: goal\ntitle: Learn to swim\nprogress_percentage: 10\n---\n\n"
    "I want to swim a full length of the pool without stopping, and then two.\n"
)
DAILY_FILE = "periodic_notes/2026-08-23.md"
NOTE_TEXT = (
    "---\ntype: user_entry\npipeline: knowledge\ntitle: Breathing\n---\n\n"
    "Breathe out slowly under water through the nose, turn the head to the side with the arm, "
    "take a short breath in through the mouth and keep the kick steady from the hips.\n"
)
HOLD = "deletion held for {gone} until {new} can be stored — it may be that file, renamed; " + (
    "fix or remove it and sync again"
)

# One file per Activity type: its text, and a frontmatter edit that keeps the title.
ACTIVITY: dict[str, tuple[str, tuple[str, str]]] = {
    "task": (
        "---\ntype: task\ntitle: Book a swimming lesson\npriority: high\n---\n\n"
        "Call the leisure centre and ask for a beginner slot on a weekday evening.\n",
        ("priority: high", "priority: low"),
    ),
    "goal": (GOAL_TEXT, ("progress_percentage: 10", "progress_percentage: 20")),
    "habit": (
        "---\ntype: habit\ntitle: Morning stretch\nrecurrence_pattern: daily\n"
        "duration_minutes: 10\n---\n\nTen minutes of stretching before breakfast.\n",
        ("duration_minutes: 10", "duration_minutes: 15"),
    ),
    "event": (
        "---\ntype: event\ntitle: Swimming lesson\nevent_date: 2026-09-04\n---\n\n"
        "First lesson with the instructor, lane two.\n",
        ("event_date: 2026-09-04", "event_date: 2026-09-11"),
    ),
    "choice": (
        "---\ntype: choice\ntitle: Lessons or teach myself\n---\n\n"
        "Pay for six lessons, or practise alone on Saturdays.\n",
        ("---\n\nPay", "description: Decide by Friday\n---\n\nPay"),
    ),
    "principle": (
        "---\ntype: principle\ntitle: Practise before I am ready\n"
        "statement: Begin before I feel ready\n---\n\nWaiting means I never start.\n",
        ("statement: Begin before I feel ready", "statement: Begin before I am ready"),
    ),
}


def _goal(title: str, body: str, path_extra: str = "") -> str:
    return f"---\ntype: goal\ntitle: {title}\n{path_extra}---\n\n{body}\n"


# =============================================================================
# The world: one personal vault (filesystem), served through a descriptor a test can swap
# =============================================================================


@dataclass
class World:
    driver: Any  # boundary: neo4j AsyncDriver
    root: Path
    ingestion: Any  # boundary: UnifiedIngestionService
    entries: UserEntryService
    users: Mock
    tasks: Any  # boundary: TasksCoreService
    goals: Any  # boundary: GoalsCoreService
    descriptor: VaultDescriptor | None = None
    reconciler: VaultReconciler | None = None

    def serve(self, descriptor: VaultDescriptor) -> None:
        """Sync this vault through ``descriptor`` (a narrowed wall, an agent's mirror)."""
        registry = VaultRegistry(content=None, personal=descriptor)
        self.ingestion.vault_registry = registry
        self.ingestion.sync_allowlist = descriptor.allowlist
        self.descriptor = descriptor
        self.reconciler = VaultReconciler(
            registry=registry,
            unified_ingestion=self.ingestion,
            user_entry_service=self.entries,
            tasks_service=self.tasks,
            user_service=self.users,
        )

    async def sync(self) -> VaultSyncStats:
        assert self.reconciler is not None
        result = await self.reconciler.sync(VaultKind.PERSONAL, OWNER)
        assert result.is_ok, result
        assert not result.value.first_run_notice
        return result.value

    async def preview(self) -> VaultSyncPreview:
        assert self.reconciler is not None
        result = await self.reconciler.preview(VaultKind.PERSONAL, OWNER)
        assert result.is_ok, result
        return result.value

    async def rows(self) -> dict[str, str]:
        """``{vault-relative path: entity uid}`` of the vault's tracker rows."""
        root = str(self.root.resolve()) + "/"
        found = await self.read(
            "MATCH (m:IngestionMetadata) WHERE m.file_path STARTS WITH $root "
            "RETURN m.file_path AS path, m.entity_uid AS uid",
            root=root,
        )
        return {row["path"].removeprefix(root): row["uid"] for row in found}

    async def alive(self, uid: str) -> bool:
        return bool(await self.read("MATCH (n:Entity {uid: $uid}) RETURN n.uid AS uid", uid=uid))

    # boundary: a record's values — heterogeneous by property
    async def node(self, uid: str) -> dict[str, Any]:
        found = await self.read(
            "MATCH (n:Entity {uid: $uid}) "
            "RETURN n.title AS title, n.status AS status, n.why_important AS why",
            uid=uid,
        )
        assert len(found) == 1, found
        return found[0]

    async def goal_links(self, goal_uid: str) -> int:
        found = await self.read(
            "MATCH (:Task)-[r:CONTRIBUTES_TO_GOAL]->(:Goal {uid: $uid}) RETURN r", uid=goal_uid
        )
        return len(found)

    # boundary: Cypher parameters and record values — heterogeneous by query
    async def read(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        async with self.driver.session() as session:
            result = await session.run(cypher, **params)
            return [dict(record) async for record in result]

    def write(self, path: str, text: str) -> None:
        (self.root / path).write_text(text)

    def rename(self, old: str, new: str, text: str | None = None) -> None:
        """The person renames a file, and edits it when ``text`` is given."""
        (self.root / new).parent.mkdir(parents=True, exist_ok=True)
        (self.root / old).rename(self.root / new)
        if text is not None:
            (self.root / new).write_text(text)


# boundary: VaultDescriptor's optional fields, passed through as given
def _descriptor(root: Path, allowlist: SyncAllowlist, **kwargs: Any) -> VaultDescriptor:
    return VaultDescriptor(
        kind=VaultKind.PERSONAL,
        root=root,
        owner_uid=OWNER,
        allowlist=allowlist,
        bridge=FilesystemVaultAdapter(allowed_root=root),
        supports_task_round_trip=True,
        **kwargs,
    )


@pytest_asyncio.fixture
async def world(neo4j_driver, clean_neo4j, tasks_service, goals_service, tmp_path: Path) -> World:
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=OWNER)
    root = tmp_path / "vault"
    for folder in FOLDERS:
        (root / folder).mkdir(parents=True)
    # A file that stays: with every tracked file gone, the global valve decides first.
    (root / "knowledge" / "bystander.md").write_text(
        "---\ntype: user_entry\npipeline: knowledge\ntitle: Shopping list\n---\n\n"
        "Bread, apples and a birthday card.\n"
    )
    backends = build_production_backends(neo4j_driver)
    entries = UserEntryService(
        backend=backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=backends["sharing_backend"]),
    )
    owner = User(uid=OWNER, title=OWNER, preferences=UserPreferences(vault_write_consent=True))
    users = Mock()
    users.get_user = AsyncMock(return_value=Result.ok(owner))
    users.get_user_zone = AsyncMock(return_value=Result.ok(owner.zone()))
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
    w = World(
        driver=neo4j_driver,
        root=root,
        ingestion=ingestion,
        entries=entries,
        users=users,
        tasks=tasks_service,
        goals=goals_service,
    )
    w.serve(_descriptor(root, build_sync_allowlist(root, content_root=tmp_path / "content")))
    return w


async def _settled(world: World, path: str, text: str) -> str:
    world.write(path, text)
    await world.sync()
    return (await world.rows())[path]


async def _settle_goal(world: World) -> str:
    """A goal with two linked tasks (a task file's link, a daily note line's), set in the app."""
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.write(
        "activity_notes/book-a-lesson.md",
        "---\ntype: task\ntitle: Book a swimming lesson\nconnections:\n"
        f"  contributes_to_goal: [{goal_uid}]\n---\n\nCall the leisure centre.\n",
    )
    world.write(
        DAILY_FILE,
        "---\ntype: user_entry\npipeline: extract_activities\nmetadata:\n  entry_kind: daily\n"
        "date: 2026-08-23\n---\n\nAt the pool.\n\n"
        f"- [ ] Swim two lengths @context(task) @link(goal:{goal_uid})\n",
    )
    await world.sync()
    await world.sync()
    updated = await world.goals.update_goal(
        goal_uid,
        GoalUpdateRequest(
            status=EntityStatus.ACTIVE, why_important="To swim with my kids"
        ).to_intent(),
    )
    assert updated.is_ok, updated
    assert await world.goal_links(goal_uid) == 2
    return goal_uid


def _held_lines(stats: VaultSyncStats) -> list[str]:
    return [w for w in stats.warnings if w.startswith("deletion held")]


# =============================================================================
# Each Activity type
# =============================================================================


@pytest.mark.parametrize("edit", ["body", "frontmatter"])
@pytest.mark.parametrize("type_", list(ACTIVITY))
async def test_a_renamed_file_with_its_title_kept_keeps_its_entity(
    world: World, type_: str, edit: str
) -> None:
    text, (before, after) = ACTIVITY[type_]
    old, new = f"activity_notes/{type_}-one.md", f"personal_notes/{type_}-renamed.md"
    uid = await _settled(world, old, text)
    edited = (
        text + "Ask a friend to come along.\n" if edit == "body" else text.replace(before, after)
    )
    assert edited != text
    world.rename(old, new, edited)

    preview = await world.preview()
    synced = await world.sync()

    line = f"{old} → {new} (same title)"
    assert synced.moves == [line]
    assert list(preview.would_move_examples) == synced.moves
    assert preview.would_delete_entity_examples == ()
    assert synced.entities_deleted == 0
    assert (await world.rows()).get(new) == uid
    assert await world.alive(uid)


@pytest.mark.parametrize("type_", list(ACTIVITY))
async def test_a_renamed_file_whose_title_changed_is_a_new_entity(world: World, type_: str) -> None:
    text, _ = ACTIVITY[type_]
    old, new = f"activity_notes/{type_}-one.md", f"activity_notes/{type_}-renamed.md"
    uid = await _settled(world, old, text)
    title = next(line for line in text.splitlines() if line.startswith("title:"))
    world.rename(old, new, text.replace(title, f"{title} soon", 1))

    preview = await world.preview()
    synced = await world.sync()

    assert synced.moves == []
    assert preview.would_move_examples == ()
    assert synced.entities_deleted == 1
    assert (await world.rows())[new] != uid
    assert not await world.alive(uid)


async def test_a_renamed_goal_keeps_its_links_status_and_what_was_set_in_the_app(
    world: World,
) -> None:
    goal_uid = await _settle_goal(world)
    world.rename(GOAL_FILE, GOAL_RENAMED, GOAL_TEXT + "Lessons on Tuesday evenings.\n")

    synced = await world.sync()

    assert synced.moves == [f"{GOAL_FILE} → {GOAL_RENAMED} (same title)"]
    assert (await world.rows())[GOAL_RENAMED] == goal_uid
    assert await world.goal_links(goal_uid) == 2
    assert await world.node(goal_uid) == {
        "title": "Learn to swim",
        "status": "active",
        "why": "To swim with my kids",
    }


@pytest.mark.parametrize(
    ("old", "old_text", "new", "new_text"),
    [
        pytest.param(
            "activity_notes/learn-to-swim.yaml",
            "type: goal\ntitle: Learn to swim\nprogress_percentage: 10\n",
            "activity_notes/swimming.yaml",
            "type: goal\ntitle: Learn to swim\nprogress_percentage: 20\n",
            id="a-yaml-file",
        ),
        pytest.param(
            GOAL_FILE,
            GOAL_TEXT,
            "activity_notes/learn-to-swim.yaml",
            "type: goal\ntitle: Learn to swim\nprogress_percentage: 10\n",
            id="markdown-rewritten-as-yaml",
        ),
        pytest.param(
            GOAL_FILE,
            "---\ntype: goal\n---\n\nSwim.\n",
            GOAL_RENAMED,
            "---\ntype: goal\ntitle: Learn To Swim\n---\n\nSwim.\n",
            id="the-title-its-file-name-gave-written-out",
        ),
    ],
)
async def test_other_shapes_of_the_same_title_are_paired(
    world: World, old: str, old_text: str, new: str, new_text: str
) -> None:
    uid = await _settled(world, old, old_text)
    world.rename(old, new, new_text)

    synced = await world.sync()

    assert synced.moves == [f"{old} → {new} (same title)"]
    assert (await world.rows()).get(new) == uid


async def test_a_goal_deleted_while_another_with_its_title_is_made_is_paired_as_ruled(
    world: World,
) -> None:
    """The ruled outcome, not a defect: the title is the only evidence, so a goal deleted in
    the same sync that a different goal with the same title is made hands that goal its uid,
    status and links. ADR-070's amendment accepts this one wrong pair (rule B)."""
    old_uid = await _settled(
        world, "activity_notes/exercise-more.md", _goal("Exercise more", "Walk to work.")
    )
    (world.root / "activity_notes/exercise-more.md").unlink()
    world.write("activity_notes/climbing.md", _goal("Exercise more", "Join the climbing gym."))

    synced = await world.sync()

    assert synced.entities_deleted == 0
    assert (await world.rows())["activity_notes/climbing.md"] == old_uid


# =============================================================================
# What the title pass does not pair
# =============================================================================

NOT_PAIRED = [
    pytest.param(
        {
            "activity_notes/a.md": _goal("Exercise more", "Walk."),
            "activity_notes/b.md": _goal("Exercise more", "Run."),
        },
        ["activity_notes/a.md", "activity_notes/b.md"],
        {"activity_notes/c.md": _goal("Exercise more", "Climb.")},
        id="two-gone-with-one-title",
    ),
    pytest.param(
        {"activity_notes/a.md": _goal("Exercise more", "Walk.")},
        ["activity_notes/a.md"],
        {
            "activity_notes/b.md": _goal("Exercise more", "Run."),
            "activity_notes/c.md": _goal("Exercise more", "Climb."),
        },
        id="two-new-with-one-title",
    ),
    pytest.param(
        {"activity_notes/swim.md": "---\ntype: task\ntitle: Swim\n---\n\nGo.\n"},
        ["activity_notes/swim.md"],
        {"activity_notes/swim-goal.md": _goal("Swim", "Go weekly.")},
        id="a-task-gone-a-goal-made",
    ),
    pytest.param(
        {"knowledge/learn.md": NOTE_TEXT.replace("Breathing", "Learn to swim")},
        ["knowledge/learn.md"],
        {"activity_notes/learn.md": _goal("Learn to swim", "Swim a length.")},
        id="a-note-gone-a-goal-made",
    ),
    pytest.param(
        {"activity_notes/learn.md": _goal("Learn to swim", "Swim a length.")},
        ["activity_notes/learn.md"],
        {"knowledge/learn.md": NOTE_TEXT.replace("Breathing", "Learn to swim")},
        id="a-goal-gone-a-note-made",
    ),
    pytest.param(
        # The file name, which gave the node its title, is kept by the move.
        {GOAL_FILE: "---\ntype: goal\nprogress_percentage: 10\n---\n\nSwim a length.\n"},
        [GOAL_FILE],
        {
            "personal_notes/learn-to-swim.md": (
                "---\ntype: goal\nprogress_percentage: 20\n---\n\nSwim a length.\n"
            )
        },
        id="no-title-line",
    ),
    pytest.param(
        {GOAL_FILE: "---\ntype: goal\nname: Learn to swim\n---\n\nSwim a length.\n"},
        [GOAL_FILE],
        {GOAL_RENAMED: "---\ntype: goal\nname: Learn to swim\n---\n\nSwim a length, twice.\n"},
        id="a-name-line",
    ),
    pytest.param(
        {GOAL_FILE: GOAL_TEXT},
        [GOAL_FILE],
        {GOAL_RENAMED: GOAL_TEXT.replace("Learn to swim", "learn  to Swim") + "More.\n"},
        id="case-and-spacing-changed",
    ),
]


@pytest.mark.parametrize(("first", "removed", "made"), NOT_PAIRED)
async def test_no_title_pair_and_the_gone_entity_is_deleted(
    world: World, first: dict[str, str], removed: list[str], made: dict[str, str]
) -> None:
    for path, text in first.items():
        world.write(path, text)
    await world.sync()
    before = await world.rows()
    for path in removed:
        (world.root / path).unlink()
    for path, text in made.items():
        world.write(path, text)

    preview = await world.preview()
    synced = await world.sync()

    assert synced.moves == [] and preview.would_move_examples == ()
    assert synced.entities_deleted == len(removed)
    for path in removed:
        assert not await world.alive(before[path])


async def test_a_tie_with_a_file_the_sync_refuses_is_no_pair_and_the_hold_keeps_the_goal(
    world: World,
) -> None:
    """The refused file (a ``uid:`` line) reads as a goal with that title, so it counts: two
    new files, no pair, and the hold keeps the gone goal on the refused one."""
    gone = await _settled(world, "activity_notes/a.md", _goal("Exercise more", "Walk."))
    (world.root / "activity_notes/a.md").unlink()
    world.write("activity_notes/b.md", _goal("Exercise more", "Run."))
    world.write("activity_notes/c.md", _goal("Exercise more", "Climb.", "uid: goal.x\n"))

    synced = await world.sync()

    assert synced.moves == []
    assert _held_lines(synced) == [
        HOLD.format(gone="activity_notes/a.md", new="activity_notes/c.md")
    ]
    assert await world.alive(gone)
    assert (await world.rows())["activity_notes/b.md"] != gone


async def test_a_title_changed_in_the_app_is_no_pair(world: World) -> None:
    """The app's title is the node's; SKUEL never writes it back into the file, so a rename
    keeping the file's old title matches nothing."""
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    updated = await world.goals.update_goal(
        goal_uid, GoalUpdateRequest(title="Swim a mile").to_intent()
    )
    assert updated.is_ok, updated
    world.rename(GOAL_FILE, GOAL_RENAMED, GOAL_TEXT + "Lessons on Tuesday.\n")

    synced = await world.sync()

    assert synced.moves == [] and synced.entities_deleted == 1


# =============================================================================
# A renamed file the sync could not store
# =============================================================================


async def test_renamed_with_a_value_the_write_refuses_it_is_paired_and_kept_through_its_fix(
    world: World,
) -> None:
    goal_uid = await _settle_goal(world)
    world.rename(
        GOAL_FILE,
        GOAL_RENAMED,
        GOAL_TEXT.replace("progress_percentage: 10", 'progress_percentage: "40"'),
    )

    preview = await world.preview()
    first = await world.sync()
    second = await world.sync()
    kept = (await world.alive(goal_uid), await world.goal_links(goal_uid))
    (world.root / GOAL_RENAMED).write_text(
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: 40")
    )
    fixed = await world.sync()

    line = f"{GOAL_FILE} → {GOAL_RENAMED} (same title)"
    assert first.moves == [line] == list(preview.would_move_examples)
    assert preview.would_delete_entity_examples == ()
    for stats in (first, second):
        assert [entry.split(" — ")[0] for entry in stats.ignored] == [GOAL_RENAMED]
        assert _held_lines(stats) == [] and stats.entities_deleted == 0
    assert second.moves == []
    assert kept == (True, 2)
    assert fixed.moves == [] and fixed.entities_deleted == 0 and fixed.ignored == []
    assert (await world.rows())[GOAL_RENAMED] == goal_uid
    assert await world.goal_links(goal_uid) == 2


async def test_renamed_with_a_syntax_error_it_is_held_and_paired_by_its_fix_to_other_text(
    world: World,
) -> None:
    goal_uid = await _settle_goal(world)
    world.rename(
        GOAL_FILE,
        GOAL_RENAMED,
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: [10"),
    )

    held = await world.sync()
    (world.root / GOAL_RENAMED).write_text(
        GOAL_TEXT.replace("progress_percentage: 10", "progress_percentage: 40")
    )
    fixed = await world.sync()

    assert _held_lines(held) == [HOLD.format(gone=GOAL_FILE, new=GOAL_RENAMED)]
    assert held.moves == []
    assert fixed.moves == [f"{GOAL_FILE} → {GOAL_RENAMED} (same title)"]
    assert fixed.entities_deleted == 0
    assert (await world.rows())[GOAL_RENAMED] == goal_uid
    assert await world.goal_links(goal_uid) == 2


async def test_a_rename_beside_an_unrelated_broken_file_is_paired_and_nothing_is_held(
    world: World,
) -> None:
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename(GOAL_FILE, GOAL_RENAMED, GOAL_TEXT + "Lessons on Tuesday.\n")
    world.write(
        "activity_notes/swim-faster.md",
        "---\ntype: goal\ntitle: Swim faster\nprogress_percentage: [10\n---\n\nBody.\n",
    )

    synced = await world.sync()

    assert synced.moves == [f"{GOAL_FILE} → {GOAL_RENAMED} (same title)"]
    assert _held_lines(synced) == [] and synced.entities_deleted == 0
    assert (await world.rows())[GOAL_RENAMED] == goal_uid


async def test_a_paired_task_file_retracts_a_link_it_drops_later(world: World) -> None:
    goal_uid = await _settle_goal(world)
    old, new = "activity_notes/book-a-lesson.md", "activity_notes/lesson.md"
    task_uid = (await world.rows())[old]
    text = (world.root / old).read_text()
    world.rename(old, new, text + "Ask for Tuesday.\n")
    await world.sync()
    (world.root / new).write_text(
        text.replace(f"connections:\n  contributes_to_goal: [{goal_uid}]\n", "")
    )

    await world.sync()

    assert (await world.rows())[new] == task_uid
    assert await world.goal_links(goal_uid) == 1  # the daily note's line, not the file's


async def test_ten_goals_moved_and_edited_keep_their_entities(world: World) -> None:
    for i in range(10):
        world.write(f"activity_notes/g{i}.md", _goal(f"Goal number {i}", f"Body {i}."))
    await world.sync()
    before = await world.rows()
    for i in range(10):
        title = f"Goal number {i}" + (" renamed" if i == 0 else "")
        world.rename(
            f"activity_notes/g{i}.md", f"personal_notes/g{i}.md", _goal(title, f"Body {i}, edited.")
        )

    synced = await world.sync()

    after = await world.rows()
    assert len(synced.moves) == 9 and synced.entities_deleted == 1
    assert [
        after[f"personal_notes/g{i}.md"] == before[f"activity_notes/g{i}.md"] for i in range(10)
    ] == [
        False,
        *[True] * 9,
    ]


# =============================================================================
# The path a moved file left, given to a new file: its own entity
# =============================================================================

SWIM_EDITED = GOAL_TEXT + "Lessons on Tuesday evenings.\n"
MARATHON = _goal("Run a marathon", "Twenty-six miles in the spring.")


async def _goals(world: World) -> dict[str, str]:
    found = await world.read("MATCH (n:Goal) RETURN n.uid AS uid, n.title AS title")
    return {row["uid"]: row["title"] for row in found}


@pytest.mark.parametrize(
    ("moved_text", "pass_suffix"),
    [(GOAL_TEXT, ""), (SWIM_EDITED, " (same title)")],
    ids=["hash-a-pure-rename", "title-an-edited-rename"],
)
async def test_a_new_goal_at_the_path_a_moved_goal_left_is_its_own_entity(
    world: World, moved_text: str, pass_suffix: str
) -> None:
    goal_uid = await _settle_goal(world)
    world.rename(GOAL_FILE, GOAL_RENAMED, moved_text)
    assert (await world.sync()).moves == [f"{GOAL_FILE} → {GOAL_RENAMED}{pass_suffix}"]
    world.write(GOAL_FILE, MARATHON)

    preview = await world.preview()
    synced = await world.sync()

    rows = await world.rows()
    assert preview.would_delete_entity_examples == () and synced.entities_deleted == 0
    assert rows[GOAL_RENAMED] == goal_uid
    assert rows[GOAL_FILE] != goal_uid
    assert await _goals(world) == {goal_uid: "Learn to swim", rows[GOAL_FILE]: "Run a marathon"}
    assert await world.goal_links(goal_uid) == 2
    assert (await world.node(goal_uid))["why"] == "To swim with my kids"


async def test_the_moved_goal_deleted_as_a_new_goal_takes_its_old_path_is_previewed_and_deleted(
    world: World,
) -> None:
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename(GOAL_FILE, GOAL_RENAMED, SWIM_EDITED)
    await world.sync()
    (world.root / GOAL_RENAMED).unlink()
    world.write(GOAL_FILE, MARATHON)

    preview = await world.preview()
    synced = await world.sync()

    rows = await world.rows()
    assert preview.would_delete_entity_examples == (GOAL_RENAMED,)
    assert synced.entities_deleted == 1 and not await world.alive(goal_uid)
    assert await _goals(world) == {rows[GOAL_FILE]: "Run a marathon"}


async def test_the_single_file_door_gives_a_new_file_at_the_old_path_its_own_uid(
    world: World,
) -> None:
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename(GOAL_FILE, GOAL_RENAMED, SWIM_EDITED)
    await world.sync()
    world.write(GOAL_FILE, MARATHON)

    ingested = await world.ingestion.ingest_file(world.root / GOAL_FILE, user_uid=OWNER)

    assert ingested.is_ok, ingested
    assert set((await _goals(world)).values()) == {"Learn to swim", "Run a marathon"}
    assert (await world.node(goal_uid))["title"] == "Learn to swim"


async def test_a_path_given_away_twice_takes_its_third_uid_again_after_a_lost_row(
    world: World,
) -> None:
    """A lost row derives the third uid again while the two moved files still hold the others."""
    first = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename(GOAL_FILE, GOAL_RENAMED, SWIM_EDITED)
    await world.sync()
    second = await _settled(world, GOAL_FILE, MARATHON)
    world.rename(GOAL_FILE, "personal_notes/marathon.md")
    await world.sync()

    third = await _settled(world, GOAL_FILE, _goal("Climb a hill", "Every Sunday in May."))
    async with world.driver.session() as session:
        await session.run(
            "MATCH (m:IngestionMetadata {file_path: $path}) DELETE m",
            path=str((world.root / GOAL_FILE).resolve()),
        )
    world.write(GOAL_FILE, _goal("Climb a hill", "Every Sunday in May, and June."))
    await world.sync()

    rows = await world.rows()
    assert len({first, second, third}) == 3
    assert rows[GOAL_RENAMED] == first and rows["personal_notes/marathon.md"] == second
    assert rows[GOAL_FILE] == third
    assert await _goals(world) == {
        first: "Learn to swim",
        second: "Run a marathon",
        third: "Climb a hill",
    }


TASK_TEXT = "---\ntype: task\ntitle: Buy goggles\n---\n\nAt the sports shop.\n"


@pytest.mark.parametrize(
    "moved_text", [GOAL_TEXT, SWIM_EDITED], ids=["hash-a-pure-rename", "title-an-edited-rename"]
)
async def test_a_goal_at_the_old_path_after_a_task_there_is_its_own_entity(
    world: World, moved_text: str
) -> None:
    goal_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename(GOAL_FILE, GOAL_RENAMED, moved_text)
    await world.sync()
    task_uid = await _settled(world, GOAL_FILE, TASK_TEXT)
    world.write(GOAL_FILE, MARATHON)

    await world.sync()

    rows = await world.rows()
    assert rows[GOAL_RENAMED] == goal_uid
    assert rows[GOAL_FILE] not in (goal_uid, task_uid)
    assert await _goals(world) == {goal_uid: "Learn to swim", rows[GOAL_FILE]: "Run a marathon"}


@pytest.mark.parametrize("moved", [False, True], ids=["no-moved-file", "a-moved-file-holds-step-0"])
async def test_a_goal_deleted_in_the_app_then_edited_takes_the_uid_its_own_row_holds(
    world: World, moved: bool
) -> None:
    if moved:
        await _settled(world, GOAL_FILE, GOAL_TEXT)
        world.rename(GOAL_FILE, GOAL_RENAMED)
        await world.sync()
    own_uid = await _settled(world, GOAL_FILE, MARATHON)
    async with world.driver.session() as session:
        await session.run("MATCH (n:Entity {uid: $uid}) DETACH DELETE n", uid=own_uid)
    world.write(GOAL_FILE, _goal("Run a marathon", "Twenty-six miles in the spring, slowly."))

    await world.sync()

    rows = await world.rows()
    assert rows[GOAL_FILE] == own_uid and await world.alive(own_uid)
    assert (rows.get(GOAL_RENAMED) is not None) == moved
    if moved:
        assert (await world.node(rows[GOAL_RENAMED]))["title"] == "Learn to swim"


# =============================================================================
# A failed move pass: the other passes' pairs stand, and the warning is a fixed text
# =============================================================================


async def test_a_failed_title_read_keeps_the_hash_pairs_and_says_so(world: World) -> None:
    pure_uid = await _settled(world, "activity_notes/stretch.md", ACTIVITY["habit"][0])
    edited_uid = await _settled(world, GOAL_FILE, GOAL_TEXT)
    world.rename("activity_notes/stretch.md", "personal_notes/stretch.md")
    world.rename(GOAL_FILE, GOAL_RENAMED, SWIM_EDITED)
    backend = world.ingestion.ingestion_backend
    backend.get_rename_identities = AsyncMock(
        return_value=Result.fail(
            Errors.database(operation="title read", message="bolt-unavailable")
        )
    )

    assert world.reconciler is not None
    preview = await world.reconciler.preview(VaultKind.PERSONAL, OWNER)
    synced = await world.sync()

    rows = await world.rows()
    assert preview.is_error
    assert preview.expect_error().message == TITLE_PASS_FAILED
    assert synced.moves == ["activity_notes/stretch.md → personal_notes/stretch.md"]
    assert rows["personal_notes/stretch.md"] == pure_uid
    assert rows[GOAL_RENAMED] != edited_uid and not await world.alive(edited_uid)
    assert TITLE_PASS_FAILED in synced.warnings
    assert not [w for w in synced.warnings if "bolt-unavailable" in w or "title read" in w]


async def test_a_failed_move_pass_warns_in_a_fixed_text(world: World) -> None:
    uid = await _settled(world, "activity_notes/stretch.md", ACTIVITY["habit"][0])
    world.rename("activity_notes/stretch.md", "personal_notes/stretch.md")
    backend = world.ingestion.ingestion_backend
    backend.get_live_entity_uids = AsyncMock(
        return_value=Result.fail(Errors.database(operation="live uids", message="bolt-unavailable"))
    )

    synced = await world.sync()

    assert MOVE_PASS_FAILED in synced.warnings
    assert not [w for w in synced.warnings if "bolt-unavailable" in w or "live uids" in w]
    assert synced.moves == [] and (await world.rows())["personal_notes/stretch.md"] != uid


# =============================================================================
# A walled or hidden gone file: never a title pair; the hash and similarity passes unchanged
# =============================================================================


def _narrowed(world: World, drop: str) -> VaultDescriptor:
    """The allowlist with one folder dropped: its files stay on disk, walled."""
    assert world.descriptor is not None and world.descriptor.allowlist is not None
    base = world.descriptor.allowlist
    allowlist = SyncAllowlist(
        governed_root=base.governed_root,
        allowed_dirs=frozenset(d for d in base.allowed_dirs if d.name != drop),
        excluded_dirs=base.excluded_dirs,
        gates_je_pro=base.gates_je_pro,
    )
    return _descriptor(world.root, allowlist)


WALLED = [
    pytest.param(
        GOAL_FILE,
        GOAL_TEXT,
        "personal_notes/swim.md",
        GOAL_TEXT + "Lessons.\n",
        None,
        id="title-pass-an-edited-goal",
    ),
    pytest.param(
        GOAL_FILE, GOAL_TEXT, "personal_notes/swim.md", GOAL_TEXT, "", id="hash-pass-a-copy"
    ),
    pytest.param(
        "activity_notes/breathing.md",
        NOTE_TEXT,
        "personal_notes/breathing.md",
        NOTE_TEXT + "Count three strokes.\n",
        " (similarity 0.91)",
        id="similarity-pass-an-edited-note",
    ),
]


@pytest.mark.parametrize(("old", "old_text", "new", "new_text", "pass_suffix"), WALLED)
async def test_a_gone_file_still_on_disk_behind_the_allowlist(
    world: World, old: str, old_text: str, new: str, new_text: str, pass_suffix: str | None
) -> None:
    uid = await _settled(world, old, old_text)
    world.write(new, new_text)
    world.serve(_narrowed(world, "activity_notes"))

    synced = await world.sync()

    if pass_suffix is None:
        assert synced.moves == [] and synced.entities_deleted == 1
        assert not await world.alive(uid)
    else:
        assert synced.moves == [f"{old} → {new}{pass_suffix}"]
        assert (await world.rows())[new] == uid


@dataclass
class _Agent:
    """A device the mirror pulls from: its wall, its listing, and fetches the test controls."""

    device: Path
    folders: tuple[str, ...] = FOLDERS
    unfetchable: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        # The bridge port the puller awaits, answered from the device as it is now.
        self.describe_wall = AsyncMock(side_effect=self._wall)
        self.list_changed_since = AsyncMock(side_effect=self._listing)
        self.read_note = AsyncMock(side_effect=self._note)

    def _wall(self, user_uid: str) -> Result[AgentWall]:
        return Result.ok(AgentWall(allowed_folders=self.folders, agent_version="test"))

    def _listing(self, user_uid: str, since_state: str | None = None) -> Result[VaultListing]:
        files = sorted(p for p in self.device.rglob("*") if p.is_file())
        return Result.ok(
            VaultListing(
                files=tuple(
                    VaultFileStat(
                        relative_path=p.relative_to(self.device).as_posix(),
                        sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                    )
                    for p in files
                    if p.relative_to(self.device).parts[0] in self.folders
                ),
                state="test",
            )
        )

    def _note(self, user_uid: str, path: str) -> NoteSnapshot:
        if path in self.unfetchable:
            raise OSError(f"{path} could not be fetched")
        return NoteSnapshot.from_content(path, (self.device / path).read_text())


def _through_an_agent(world: World, tmp_path: Path) -> _Agent:
    """Serve the vault as ``local_agent`` does: a mirror pulled from the device."""
    device = tmp_path / "device"
    for folder in FOLDERS:
        (device / folder).mkdir(parents=True)
    for path in world.root.rglob("*.md"):
        target = device / path.relative_to(world.root)
        target.write_text(path.read_text())
    agent = _Agent(device)
    assert world.descriptor is not None and world.descriptor.allowlist is not None
    world.serve(
        _descriptor(
            world.root,
            world.descriptor.allowlist,
            mirror_pull=VaultMirrorPuller(agent, world.root, frozenset(FOLDERS)),  # type: ignore[arg-type]
        )
    )
    return agent


@pytest.mark.parametrize(("old", "old_text", "new", "new_text", "pass_suffix"), WALLED)
async def test_a_gone_file_under_a_folder_the_agent_hides(
    world: World,
    tmp_path: Path,
    old: str,
    old_text: str,
    new: str,
    new_text: str,
    pass_suffix: str | None,
) -> None:
    agent = _through_an_agent(world, tmp_path)
    (agent.device / old).write_text(old_text)
    await world.sync()
    uid = (await world.rows())[old]
    (agent.device / new).write_text(new_text)
    agent.folders = tuple(f for f in FOLDERS if f != "activity_notes")

    synced = await world.sync()

    if pass_suffix is None:
        assert synced.moves == [] and synced.entities_deleted == 1
        assert not await world.alive(uid)
    else:
        assert synced.moves == [f"{old} → {new}{pass_suffix}"]
        assert (await world.rows())[new] == uid


async def test_a_renamed_file_the_mirror_could_not_fetch_is_paired_once_fetched(
    world: World, tmp_path: Path
) -> None:
    agent = _through_an_agent(world, tmp_path)
    (agent.device / GOAL_FILE).write_text(GOAL_TEXT)
    await world.sync()
    uid = (await world.rows())[GOAL_FILE]
    (agent.device / GOAL_FILE).rename(agent.device / GOAL_RENAMED)
    (agent.device / GOAL_RENAMED).write_text(GOAL_TEXT + "Lessons on Tuesday.\n")
    agent.unfetchable.add(GOAL_RENAMED)

    held = await world.sync()
    agent.unfetchable.clear()
    fetched = await world.sync()

    assert _held_lines(held) == [HOLD.format(gone=GOAL_FILE, new=GOAL_RENAMED)]
    assert fetched.moves == [f"{GOAL_FILE} → {GOAL_RENAMED} (same title)"]
    assert fetched.entities_deleted == 0
    assert (await world.rows())[GOAL_RENAMED] == uid
