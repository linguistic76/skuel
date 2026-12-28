"""What a vault file may write, through every ingestion door (ADR-070 Decision 11).

Two users hold real vault roots: ALICE on the primary personal root, BOB in the
member-vault family (``{user_vaults_root}/{uid}/``); ADMIN is the content vault's
acts-as account. Every scenario runs through the three doors a vault file reaches
the graph by — ``UnifiedIngestionService.ingest_directory``, the single-file door
``ingest_file``, and ``VaultReconciler.sync`` — and asserts the graph, not a log.

The rules:

1. A personal vault ingests the six Activity types, ``life_path`` and
   ``user_entry``; an Edge file, a Group file and every curriculum type are
   refused there, reported as ignored-with-reason.
2. The upsert never changes a node's owner — a content-vault file whose uid
   names another user's node is refused. A personal file authors no ``uid:`` at
   all: a file with one is refused, telling its author to remove the line.
3. A personal Activity file has its own identity: two users with the same
   filename get two entities, and a rename keeps the entity.
4. A personal Activity file's frontmatter targets are the vault owner's or
   unowned published content — a Ku marked ``publication_state: draft`` draws no
   edge and is warned about in the words a missing target is.

Content vault: an Edge file joins two entities (never a :User or a :Group end,
never an ``OWNS``), and a Group file's owner is the vault's resolved owner.

5. No file authors a field an app door alone writes: a choice file that names
   ``reviews`` is refused whole, and the log its choice holds stays as it was.
6. A choice file names a principle as informing it or as gone against, never as both:
   one that does is refused whole, and its choice stays as it was.
7. A line a file held at its last sync does not undo a move made in the app since,
   from "Informed by" to "Went against" or back. A line written since does.

Every refusal is paired with a positive control in the same sync, so a door that
wrote nothing at all cannot pass. A refusal never names whose node it is.

Requires: Docker running with Neo4j testcontainer.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, TypedDict, cast
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from neo4j import AsyncDriver

from adapters.persistence.neo4j.bulk_upsert_backend import BulkUpsertBackend
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.type_hints import UserUID
from core.ports.vault_bridge_protocol import VaultBridgePort
from core.services.ingestion.config import build_sync_allowlist
from core.services.ingestion.ingestion_tracker import IngestionTracker
from core.services.ingestion.unified_ingestion_service import UnifiedIngestionService
from core.services.ingestion.vault_policy import personal_file_uid
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler
from core.utils.result_simplified import Errors, Result
from core.utils.zone_context import default_zone
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

ALICE = seed_user_uid("nb2c_alice")
BOB = seed_user_uid("nb2c_bob")
ADMIN = seed_user_uid("nb2c_content_admin")

DOORS = ("directory", "file", "reconciler")


class VaultEnv(TypedDict):
    """Three vaults, the service and reconciler syncing them, and the graph."""

    service: UnifiedIngestionService
    reconciler: VaultReconciler
    alice: Path
    bob: Path
    content: Path
    driver: AsyncDriver


def _bridge() -> VaultBridgePort:
    return cast("VaultBridgePort", object())


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _md(type_: str, title: str, extra: str = "") -> str:
    return f"---\ntype: {type_}\ntitle: {title}\n{extra}---\n\nbody of {title}\n"


def _personal(env: VaultEnv, who: str, name: str, entity_type: EntityType) -> tuple[Path, str]:
    """A personal file's path and the uid it derives (a personal file authors none)."""
    root = {"alice": env["alice"], "bob": env["bob"]}[who]
    path = root / "knowledge" / name
    return path, personal_file_uid(entity_type, path, _ACTING[who], None)


async def _seed_owned_task(driver: AsyncDriver, uid: str, owner: UserUID, title: str) -> None:
    """A task ``owner`` holds under an authored-shape uid — the shape a content file's uid takes."""
    async with driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $owner}) "
            "CREATE (u)-[:OWNS]->(:Entity:Task {uid: $uid, user_uid: $owner, title: $title, "
            "entity_type: 'task', status: 'active', created_at: datetime(), updated_at: datetime()})",
            uid=uid,
            owner=owner,
            title=title,
        )


async def _seed_owned_ku(driver: AsyncDriver, uid: str, owner: UserUID, title: str) -> None:
    """A Ku ``owner`` holds by ``:OWNS`` — a node a content-vault Ku file's uid can name."""
    async with driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $owner}) "
            "CREATE (u)-[:OWNS]->(:Entity:Ku {uid: $uid, title: $title, entity_type: 'ku', "
            "status: 'completed', created_at: datetime(), updated_at: datetime()})",
            uid=uid,
            owner=owner,
            title=title,
        )


@pytest_asyncio.fixture
async def env(neo4j_driver, clean_neo4j, tmp_path: Path) -> VaultEnv:
    content_root = tmp_path / "content"
    alice_root = tmp_path / "alice"
    family = tmp_path / "user_vaults"
    bob_root = family / str(BOB)
    for d in (content_root, alice_root, bob_root):
        d.mkdir(parents=True)

    async with neo4j_driver.session() as session:
        for uid in (ALICE, BOB, ADMIN):
            await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=uid)

    def personal(owner: UserUID, root: Path) -> VaultDescriptor:
        # No task round-trip: the reconciler door then runs consent-free and
        # inbound-only, which is the half these rules are about.
        return VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=root,
            owner_uid=owner,
            allowlist=build_sync_allowlist(root, content_root=content_root),
            bridge=_bridge(),
            supports_task_round_trip=False,
        )

    content = VaultDescriptor(
        kind=VaultKind.CONTENT,
        root=content_root,
        owner_uid=ADMIN,
        allowlist=build_sync_allowlist(content_root, content_root=content_root, gates_je_pro=False),
        bridge=_bridge(),
        supports_task_round_trip=False,
    )
    registry = VaultRegistry(
        content=content,
        personal=personal(ALICE, alice_root),
        user_vaults_root=family,
        personal_descriptor_factory=personal,
    )
    service = build_ingestion_service(
        driver=neo4j_driver,
        default_user_uid=seed_user_uid("default"),
        ingestion_backend=build_production_backends(neo4j_driver)["ingestion_backend"],
    )
    service.vault_registry = registry
    service.sync_allowlist = registry.resolve(VaultKind.PERSONAL, ALICE).value.allowlist
    # A personal sync runs in its owner's zone; the app default stands in.
    user_service = Mock()
    user_service.get_user_zone = AsyncMock(return_value=Result.ok(default_zone()))
    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=service,
        user_entry_service=Mock(),
        tasks_service=Mock(),
        user_service=user_service,
    )
    return VaultEnv(
        service=service,
        reconciler=reconciler,
        alice=alice_root,
        bob=bob_root,
        content=content_root,
        driver=neo4j_driver,
    )


_ACTING = {"alice": ALICE, "bob": BOB, "content": ADMIN}


class Outcome:
    """What one sync through one door reported, in door-independent terms."""

    def __init__(self) -> None:
        self.refused: dict[str, str] = {}  # file name -> the reason the door gave
        self.failed: dict[str, str] = {}  # file name -> a non-content error
        self.warnings: list[str] = []


_CONTENT_FAULT_STAGES = {"parsing", "type_detection", "validation", "preparation"}


async def _sync_directory(env: VaultEnv, root: Path, owner: UserUID) -> Outcome:
    out = Outcome()
    result = await env["service"].ingest_directory(root, ingestion_mode="smart", user_uid=owner)
    assert result.is_ok, result
    stats = result.value
    out.warnings = list(stats.warnings)
    for error in stats.errors or []:
        name = Path(str(error.get("file", ""))).name
        if error.get("stage") in _CONTENT_FAULT_STAGES:
            out.refused[name] = str(error.get("error"))
        else:
            out.failed[name] = str(error.get("error"))
    return out


def _edge_files_last(path: Path) -> bool:
    """Sort key: the single-file door has no phase ordering, so a caller syncing a
    vault file by file sends entities before edges."""
    return path.suffix != ".md"


async def _sync_file_by_file(env: VaultEnv, root: Path, owner: UserUID) -> Outcome:
    out = Outcome()
    files = sorted(p for p in root.rglob("*") if p.suffix in {".md", ".yaml", ".yml"})
    files.sort(key=_edge_files_last)
    for path in files:
        result = await env["service"].ingest_file(path, user_uid=owner)
        if result.is_error:
            failure = result.expect_error()
            if failure.category.value == "validation":
                out.refused[path.name] = failure.message
            else:
                out.failed[path.name] = failure.message
        else:
            out.warnings.extend(result.value.get("warnings") or [])
    return out


async def _sync_reconciler(env: VaultEnv, kind: VaultKind, owner: UserUID) -> Outcome:
    out = Outcome()
    result = await env["reconciler"].sync(kind, owner)
    assert result.is_ok, result
    stats = result.value
    out.warnings = list(stats.warnings)
    for line in stats.ignored:
        path, _, reason = line.partition(" — ")
        out.refused[Path(path).name] = reason
    for line in stats.errors:
        out.failed[line] = line
    return out


async def _sync(env: VaultEnv, who: str, door: str) -> Outcome:
    """Sync ``who``'s vault through ``door``; collect what it refused and why."""
    root = {"alice": env["alice"], "bob": env["bob"], "content": env["content"]}[who]
    owner = _ACTING[who]
    if door == "directory":
        return await _sync_directory(env, root, owner)
    if door == "file":
        return await _sync_file_by_file(env, root, owner)
    kind = VaultKind.CONTENT if who == "content" else VaultKind.PERSONAL
    return await _sync_reconciler(env, kind, owner)


# boundary: Neo4j record rows — each query projects its own heterogeneous columns
async def _q(driver: AsyncDriver, cypher: str, **params: object) -> list[dict[str, Any]]:
    async with driver.session() as session:
        result = await session.run(cypher, **params)
        return [dict(r) async for r in result]


# boundary: one Neo4j record row (labels, owners, properties)
async def _node(driver: AsyncDriver, uid: str) -> dict[str, Any]:
    """The node with ``uid`` — which must exist."""
    rows = await _q(
        driver,
        """
        MATCH (n {uid: $uid})
        OPTIONAL MATCH (o:User)-[:OWNS]->(n)
        RETURN [l IN labels(n) WHERE l <> 'Entity'] AS labels, n.user_uid AS user_uid,
               n.owner_uid AS owner_uid, n.title AS title, n.name AS name,
               n.description AS description, collect(o.uid) AS owners
        """,
        uid=uid,
    )
    assert rows, f"no node {uid}"
    return rows[0]


async def _edge_types(driver: AsyncDriver, a: str, b: str) -> list[str]:
    rows = await _q(
        driver, "MATCH ({uid: $a})-[r]->({uid: $b}) RETURN type(r) AS t ORDER BY t", a=a, b=b
    )
    return [r["t"] for r in rows]


# boundary: Neo4j record rows (uid, user_uid, owners)
async def _uids_titled(driver: AsyncDriver, title: str) -> list[dict[str, Any]]:
    return await _q(
        driver,
        """
        MATCH (n:Entity {title: $title})
        OPTIONAL MATCH (o:User)-[:OWNS]->(n)
        RETURN n.uid AS uid, n.user_uid AS user_uid, collect(o.uid) AS owners
        ORDER BY n.user_uid
        """,
        title=title,
    )


def _assert_never_names_owner(reason: str) -> None:
    """A refusal never confirms whose node it is."""
    lowered = reason.lower()
    for leak in (str(BOB).lower(), str(ALICE).lower(), str(ADMIN).lower(), "owned by", "belongs"):
        assert leak not in lowered, f"refusal names an owner: {reason!r}"


# ---------------------------------------------------------------------------
# Part 1 — the type allowlist per vault kind
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS)
async def test_personal_vault_refuses_edge_files(env, door) -> None:
    """An Edge file in a personal vault writes nothing — not even between its owner's nodes."""
    d = env["driver"]
    bsecret_path, bsecret = _personal(env, "bob", "bsecret.md", EntityType.TASK)
    bgoal_path, bgoal = _personal(env, "bob", "bgoal.md", EntityType.GOAL)
    _write(bsecret_path, _md("task", "Bob secret"))
    _write(bgoal_path, _md("goal", "Bob goal"))
    await _sync(env, "bob", "directory")
    atask_path, atask = _personal(env, "alice", "atask.md", EntityType.TASK)
    agoal_path, agoal = _personal(env, "alice", "agoal.md", EntityType.GOAL)
    _write(atask_path, _md("task", "Alice task"))
    _write(agoal_path, _md("goal", "Alice goal"))
    edges = {
        "edge_a_to_b": (atask, bsecret, "DEPENDS_ON"),
        "edge_b_to_b": (bsecret, bgoal, "CONTRIBUTES_TO_GOAL"),
        "edge_owns": (str(ALICE), bsecret, "OWNS"),
        "edge_shares": (str(ALICE), bgoal, "SHARES_WITH"),
        "edge_own_pair": (atask, agoal, "CONTRIBUTES_TO_GOAL"),
    }
    for name, (f, t, rel) in edges.items():
        _write(
            env["alice"] / "knowledge" / f"{name}.yaml",
            f"type: Edge\nfrom: {f}\nto: {t}\nrelationship: {rel}\n",
        )

    outcome = await _sync(env, "alice", door)

    for name, (f, t, _rel) in edges.items():
        assert await _edge_types(d, f, t) == [], name
        assert f"{name}.yaml" in outcome.refused, (name, outcome.refused)
        _assert_never_names_owner(outcome.refused[f"{name}.yaml"])
    assert (await _node(d, bsecret))["owners"] == [str(BOB)]
    # Positive control: the same sync ingested Alice's own Activity files.
    assert (await _node(d, atask))["owners"] == [str(ALICE)]
    assert (await _node(d, agoal))["owners"] == [str(ALICE)]


@pytest.mark.parametrize("door", DOORS)
async def test_personal_vault_refuses_group_and_curriculum(env, door) -> None:
    """A member's Group and curriculum files are refused; the content vault's Ku is untouched."""
    d = env["driver"]
    _write(
        env["content"] / "atom.md",
        "---\ntype: ku\nuid: ku.nb2c.atom\ntitle: The admin's atom\ndescription: curated\n---\n\nbody\n",
    )
    await _sync(env, "content", "directory")

    knowledge = env["bob"] / "knowledge"
    _write(knowledge / "atom.md", "---\ntype: ku\nuid: ku.nb2c.atom\ntitle: Rewritten\n---\n\nx\n")
    _write(knowledge / "newku.md", _md("ku", "Bob ku"))
    _write(knowledge / "step.md", _md("path_step", "Bob step"))
    _write(knowledge / "path.md", _md("learning_path", "Bob path"))
    _write(knowledge / "ex.md", _md("exercise", "Bob exercise", "instructions: do it\n"))
    _write(knowledge / "res.md", _md("resource", "Bob resource"))
    _write(knowledge / "tmpl.md", _md("task_template", "Bob template"))
    _write(knowledge / "grp.md", f"---\ntype: group\nname: Bob group\nowner_uid: {BOB}\n---\n\nx\n")
    _write(knowledge / "map.md", "---\nmoc: true\ntitle: Typeless map\n---\n\n[[newku]]\n")
    _write(knowledge / "mine.md", _md("habit", "Bob habit"))  # positive control

    outcome = await _sync(env, "bob", door)

    for name in (
        "atom.md",
        "newku.md",
        "step.md",
        "path.md",
        "ex.md",
        "res.md",
        "tmpl.md",
        "grp.md",
        "map.md",
    ):
        assert name in outcome.refused, (name, outcome.refused)
    atom = await _node(d, "ku.nb2c.atom")
    assert atom["title"] == "The admin's atom" and atom["description"] == "curated"
    curriculum = await _q(
        d,
        "MATCH (n) WHERE n:Ku OR n:PathStep OR n:LearningPath OR n:Exercise OR n:Resource "
        "OR n:TaskTemplate OR n:Group RETURN n.uid AS uid",
    )
    assert [r["uid"] for r in curriculum] == ["ku.nb2c.atom"]
    habits = await _uids_titled(d, "Bob habit")
    assert len(habits) == 1 and habits[0]["owners"] == [str(BOB)]


@pytest.mark.parametrize("door", DOORS)
async def test_personal_vault_ingests_life_path_as_its_owner(env, door) -> None:
    """``life_path`` syncs, owned by the vault owner whatever its ``user_uid:`` line says."""
    d = env["driver"]
    _write(
        env["alice"] / "knowledge" / "theirs.md",
        _md("life_path", "Claims bob", f"user_uid: {BOB}\n"),
    )
    _write(env["alice"] / "knowledge" / "plain.md", _md("life_path", "No user line"))

    outcome = await _sync(env, "alice", door)

    assert outcome.refused == {} and outcome.failed == {}, (outcome.refused, outcome.failed)
    for title in ("Claims bob", "No user line"):
        rows = await _uids_titled(d, title)
        assert len(rows) == 1, (title, rows)
        assert rows[0]["user_uid"] == str(ALICE) and rows[0]["owners"] == [str(ALICE)], rows


@pytest.mark.parametrize("missing", ["absent", "empty"])
@pytest.mark.parametrize("door", DOORS)
async def test_an_online_event_file_needs_a_meeting_url(env, door, missing) -> None:
    """An online event file with no URL (or an empty one) is refused, naming the
    field, and writes no node; the preview lists it the same way. The same file
    with a URL syncs (the control)."""
    d = env["driver"]
    title = f"Online call {door} {missing}"
    url_line = 'meeting_url: ""\n' if missing == "empty" else ""
    path = _write(
        env["alice"] / "knowledge" / "call.md", _md("event", title, f"is_online: true\n{url_line}")
    )

    preview = await env["reconciler"].preview(VaultKind.PERSONAL, ALICE)
    assert preview.is_ok, preview
    assert any(
        "call.md" in line and "'meeting_url'" in line
        for line in preview.value.would_ignore_examples
    ), preview.value
    outcome = await _sync(env, "alice", door)
    assert "'meeting_url'" in outcome.refused.get("call.md", ""), (outcome.refused, outcome.failed)
    assert await _uids_titled(d, title) == []

    _write(path, _md("event", title, "is_online: true\nmeeting_url: https://example.com/call\n"))
    outcome = await _sync(env, "alice", door)
    assert outcome.refused == {} and outcome.failed == {}, (outcome.refused, outcome.failed)
    (row,) = await _uids_titled(d, title)
    assert row["owners"] == [str(ALICE)], row


# ---------------------------------------------------------------------------
# Part 2 — the upsert never changes a node's owner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS)
async def test_a_personal_file_naming_another_users_uid_is_refused(env, door) -> None:
    """A personal file authors no ``uid:`` — naming Bob's node is refused before any write."""
    d = env["driver"]
    secret_path, secret_uid = _personal(env, "bob", "secret.md", EntityType.TASK)
    _write(
        secret_path,
        "---\ntype: task\ntitle: Bob secret\ndescription: bob only\n---\n\nb\n",
    )
    await _sync(env, "bob", "directory")
    _write(env["alice"] / "knowledge" / "mine.md", _md("task", "Hijacked", f"uid: {secret_uid}\n"))
    ok_path, ok_uid = _personal(env, "alice", "ok.md", EntityType.TASK)
    _write(ok_path, _md("task", "Alice own"))

    outcome = await _sync(env, "alice", door)

    secret = await _node(d, secret_uid)
    assert secret["user_uid"] == str(BOB) and secret["owners"] == [str(BOB)]
    assert secret["title"] == "Bob secret"
    assert "mine.md" in outcome.refused, outcome.refused
    assert "remove the 'uid:' line" in outcome.refused["mine.md"]
    _assert_never_names_owner(outcome.refused["mine.md"])
    assert (await _node(d, ok_uid))["owners"] == [str(ALICE)]


@pytest.mark.parametrize("door", DOORS)
async def test_a_personal_file_never_authors_a_uid(env, door) -> None:
    """Any ``uid:`` line in a personal file is refused, the remedy named; the rest syncs."""
    d = env["driver"]
    _write(
        env["alice"] / "knowledge" / "run.md", _md("task", "Morning run", "uid: task.morning-run\n")
    )
    _write(
        env["alice"] / "knowledge" / "note.md",
        "---\ntype: user_entry\npipeline: knowledge\nuid: ue.my-note\ntitle: Note\n---\n\nx\n",
    )
    keep_path, keep_uid = _personal(env, "alice", "keep.md", EntityType.TASK)
    _write(keep_path, _md("task", "Kept"))

    outcome = await _sync(env, "alice", door)

    for name in ("run.md", "note.md"):
        assert "remove the 'uid:' line" in outcome.refused.get(name, ""), (name, outcome.refused)
    assert await _uids_titled(d, "Morning run") == []
    assert await _q(d, "MATCH (n {uid: 'ue.my-note'}) RETURN n.uid AS uid") == []
    assert (await _node(d, keep_uid))["owners"] == [str(ALICE)]


@pytest.mark.parametrize("door", DOORS)
async def test_content_vault_file_never_reowns_a_users_node(env, door) -> None:
    """A content file never writes a node someone owns.

    A personal type is refused for its type before any write; a type the content
    vault ingests whose uid names an owned node is refused by the owner gate.
    """
    d = env["driver"]
    await _seed_owned_task(d, "task.secret", BOB, "Bob secret")
    await _seed_owned_ku(d, "ku.secret", BOB, "Bob's own")
    _write(env["content"] / "stray.md", _md("task", "Admin overwrite", "uid: task.secret\n"))
    _write(env["content"] / "taken.md", _md("ku", "Admin overwrite", "uid: ku.secret\n"))
    _write(env["content"] / "own.md", _md("ku", "Admin own", "uid: ku.admin-own\n"))

    outcome = await _sync(env, "content", door)

    secret = await _node(d, "task.secret")
    assert secret["owners"] == [str(BOB)] and secret["title"] == "Bob secret"
    assert "personal vault" in outcome.refused.get("stray.md", ""), outcome.refused
    taken = await _node(d, "ku.secret")
    assert taken["owners"] == [str(BOB)] and taken["title"] == "Bob's own"
    assert "already in use" in outcome.refused.get("taken.md", ""), outcome.refused
    assert (await _node(d, "ku.admin-own"))["owners"] == []


# ---------------------------------------------------------------------------
# Part 3 — per-file identity for a uid-less personal Activity file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS)
async def test_same_filename_in_two_vaults_is_two_entities(env, door) -> None:
    d = env["driver"]
    _write(env["bob"] / "knowledge" / "todo.md", _md("task", "Bob private thing"))
    await _sync(env, "bob", door)
    _write(env["alice"] / "knowledge" / "todo.md", _md("task", "Alice thing"))

    outcome = await _sync(env, "alice", door)

    assert outcome.refused == {}, outcome.refused
    bob = await _uids_titled(d, "Bob private thing")
    alice = await _uids_titled(d, "Alice thing")
    assert len(bob) == 1 and bob[0]["owners"] == [str(BOB)], bob
    assert len(alice) == 1 and alice[0]["owners"] == [str(ALICE)], alice
    assert bob[0]["uid"] != alice[0]["uid"]


@pytest.mark.parametrize("door", ("directory", "reconciler"))
async def test_uidless_personal_task_keeps_its_identity_across_resync_and_rename(env, door) -> None:
    """The minted uid is the file's: a re-sync and a rename reuse it; the file is the owner's."""
    d = env["driver"]
    path = _write(env["alice"] / "knowledge" / "plan.md", _md("task", "Plan it"))
    await _sync(env, "alice", door)
    first = await _uids_titled(d, "Plan it")
    assert len(first) == 1 and first[0]["owners"] == [str(ALICE)]
    uid = first[0]["uid"]

    path.write_text(_md("task", "Plan it", "priority: high\n"))  # an edit
    await _sync(env, "alice", door)
    path.rename(env["alice"] / "knowledge" / "plan-renamed.md")  # a pure rename
    await _sync(env, "alice", door)

    rows = await _uids_titled(d, "Plan it")
    assert [r["uid"] for r in rows] == [uid], rows


@pytest.mark.parametrize("door", DOORS)
async def test_a_lost_tracker_row_never_mints_a_second_entity(env, door) -> None:
    """The identity a uid-less file is given does not depend on its stamp landing.

    A first sync whose tracker stamp is lost (a failed write) must not leave the
    next sync to mint a second entity for the same file.
    """
    d = env["driver"]
    _write(env["alice"] / "knowledge" / "once.md", _md("task", "Only once"))
    await _sync(env, "alice", door)
    async with d.session() as session:
        await session.run("MATCH (m:IngestionMetadata) DETACH DELETE m")

    await _sync(env, "alice", door)

    rows = await _uids_titled(d, "Only once")
    assert len(rows) == 1 and rows[0]["owners"] == [str(ALICE)], rows


@pytest.mark.parametrize("door", ("directory", "reconciler"))
async def test_every_file_naming_a_foreign_uid_is_refused(env, door) -> None:
    """Two files that name the same node someone else owns are both refused, every sync."""
    d = env["driver"]
    secret_path, secret = _personal(env, "bob", "secret.md", EntityType.TASK)
    _write(secret_path, _md("task", "Bob secret"))
    await _sync(env, "bob", "directory")
    _write(env["alice"] / "knowledge" / "one.md", _md("task", "One", f"uid: {secret}\n"))
    _write(env["alice"] / "knowledge" / "two.md", _md("task", "Two", f"uid: {secret}\n"))

    first = await _sync(env, "alice", door)
    second = await _sync(env, "alice", door)

    for outcome in (first, second):
        assert {"one.md", "two.md"} <= set(outcome.refused), outcome.refused
    assert (await _node(d, secret))["title"] == "Bob secret"


@pytest.mark.parametrize("door", ("directory", "reconciler"))
async def test_deleting_a_refused_file_never_deletes_the_node_it_failed_to_take(env, door) -> None:
    d = env["driver"]
    secret_path, secret = _personal(env, "bob", "secret.md", EntityType.TASK)
    _write(secret_path, _md("task", "Bob secret"))
    await _sync(env, "bob", "directory")
    taker = _write(
        env["alice"] / "knowledge" / "taker.md", _md("task", "Taker", f"uid: {secret}\n")
    )
    keeper = _write(env["alice"] / "knowledge" / "keeper.md", _md("task", "Keeper"))
    await _sync(env, "alice", door)
    taker.unlink()

    await _sync(env, "alice", door)

    assert (await _node(d, secret))["owners"] == [str(BOB)]
    assert keeper.exists() and len(await _uids_titled(d, "Keeper")) == 1


@pytest.mark.parametrize("door", ("directory", "reconciler"))
async def test_a_personal_vault_never_deletes_shared_content(env, door) -> None:
    """A personal vault's tracker row that names a shared Ku never deletes it.

    A personal vault deletes only its owner's nodes: when a tracked file is gone and
    its row names a node nobody owns, the node stays and the sync reports it. The
    owner's own deletions in the same sync still run.
    """
    d = env["driver"]
    _write(env["content"] / "atom.md", "---\ntype: ku\nuid: ku.nb2c.atom\ntitle: Atom\n---\n\nx\n")
    await _sync(env, "content", "directory")
    mine = _write(env["alice"] / "knowledge" / "mine.md", _md("task", "Mine"))
    _write(env["alice"] / "knowledge" / "keeper.md", _md("task", "Keeper"))
    await _sync(env, "alice", door)
    legacy = (env["alice"] / "knowledge" / "atom.md").resolve()
    async with d.session() as session:
        await session.run(
            "CREATE (:IngestionMetadata {file_path: $path, entity_uid: 'ku.nb2c.atom', "
            "content_hash: 'legacy', file_mtime: 0.0, last_ingested_at: datetime(), "
            "authored_edges: []})",
            path=str(legacy),
        )
    mine.unlink()

    outcome = await _sync(env, "alice", door)

    assert (await _node(d, "ku.nb2c.atom"))["title"] == "Atom"
    assert any("ku.nb2c.atom" in warning for warning in outcome.warnings), outcome.warnings
    assert await _uids_titled(d, "Mine") == []  # positive control: her own deletion ran
    assert len(await _uids_titled(d, "Keeper")) == 1


# ---------------------------------------------------------------------------
# Part 4 — a personal Activity file's frontmatter targets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS)
async def test_frontmatter_targets_link_only_the_owners_or_shared_content(env, door) -> None:
    d = env["driver"]
    _write(env["content"] / "atom.md", "---\ntype: ku\nuid: ku.nb2c.atom\ntitle: Atom\n---\n\nx\n")
    await _sync(env, "content", "directory")
    secret_path, secret = _personal(env, "bob", "secret.md", EntityType.TASK)
    bgoal_path, bgoal = _personal(env, "bob", "bgoal.md", EntityType.GOAL)
    _write(secret_path, _md("task", "Bob secret"))
    _write(bgoal_path, _md("goal", "Bob goal"))
    await _sync(env, "bob", "directory")
    agoal_path, agoal = _personal(env, "alice", "agoal.md", EntityType.GOAL)
    atask_path, atask = _personal(env, "alice", "atask.md", EntityType.TASK)
    other_path, other = _personal(env, "alice", "other.md", EntityType.TASK)
    _write(agoal_path, _md("goal", "Alice goal"))
    _write(
        atask_path,
        "---\ntype: task\ntitle: Alice task\n"
        f"connections:\n  contributes_to_goal: [{bgoal}, {agoal}]\n"
        f"  depends_on: [{secret}]\n  applies_knowledge: [ku.nb2c.atom]\n"
        "---\n\nbody\n",
    )
    _write(
        other_path,
        f"---\ntype: task\ntitle: Other\nconnections:\n  contributes_to_goal: [{bgoal}]\n---\n\nbody\n",
    )

    outcome = await _sync(env, "alice", door)

    assert await _edge_types(d, atask, bgoal) == []
    assert await _edge_types(d, atask, secret) == []
    assert await _edge_types(d, other, bgoal) == []
    # Positive controls: the owner's own goal and shared content still link.
    assert await _edge_types(d, atask, agoal) == ["CONTRIBUTES_TO_GOAL"]
    assert await _edge_types(d, atask, "ku.nb2c.atom") == ["APPLIES_KNOWLEDGE"]
    # A task's goals are edges only: no node property names a goal, the refused one included.
    keys = await _q(
        d,
        "MATCH (t:Task) WHERE t.uid IN $uids "
        "RETURN t.uid AS uid, [k IN keys(t) WHERE k IN "
        "['fulfills_goal_uid', 'contributes_to_goal_uid', 'contributes_to_goal_uids']] "
        "AS goal_keys ORDER BY uid",
        uids=[atask, other],
    )
    assert keys == [{"uid": uid, "goal_keys": []} for uid in sorted([atask, other])]
    # A refused target reads exactly like a missing one.
    for warning in outcome.warnings:
        _assert_never_names_owner(warning)


@pytest.mark.parametrize("door", DOORS)
async def test_a_draft_target_draws_no_edge_and_reads_like_a_missing_one(env, door) -> None:
    d = env["driver"]
    _write(env["content"] / "atom.md", "---\ntype: ku\nuid: ku.nb2f.atom\ntitle: Atom\n---\n\nx\n")
    _write(
        env["content"] / "draft.md",
        "---\ntype: ku\nuid: ku.nb2f.draft\ntitle: Draft\npublication_state: draft\n---\n\nx\n",
    )
    await _sync(env, "content", "directory")
    assert (await _q(d, "MATCH (k:Ku {uid: 'ku.nb2f.draft'}) RETURN k.publication_state AS s")) == [
        {"s": "draft"}
    ]
    a_path, a_uid = _personal(env, "alice", "a.md", EntityType.TASK)
    b_path, b_uid = _personal(env, "alice", "b.md", EntityType.TASK)
    _write(
        a_path,
        "---\ntype: task\ntitle: A\n"
        "connections:\n  applies_knowledge: [ku.nb2f.draft, ku.nb2f.atom]\n---\n\nx\n",
    )
    _write(
        b_path,
        "---\ntype: task\ntitle: B\nconnections:\n  applies_knowledge: [ku.nb2f.nowhere]\n---\n\nx\n",
    )

    outcome = await _sync(env, "alice", door)

    assert await _edge_types(d, a_uid, "ku.nb2f.draft") == []
    # Positive control: a published Ku in the same list still links.
    assert await _edge_types(d, a_uid, "ku.nb2f.atom") == ["APPLIES_KNOWLEDGE"]
    draft = [w for w in outcome.warnings if "ku.nb2f.draft" in w]
    missing = [w for w in outcome.warnings if "ku.nb2f.nowhere" in w]
    assert len(draft) == 1 and len(missing) == 1, outcome.warnings
    assert draft[0].replace(a_uid, "X").replace("ku.nb2f.draft", "Y") == missing[0].replace(
        b_uid, "X"
    ).replace("ku.nb2f.nowhere", "Y")


async def test_a_source_path_step_names_only_a_path_step(env) -> None:
    """``source_path_step_uid`` lands on the node as written; its reader resolves a PathStep only.

    Every activity detail page renders the title its ``source_path_step_uid`` names
    ("From learning step: …"). A vault file can write any uid there, so the reader —
    not the door — is where another user's entity stops: a uid that is not a
    PathStep renders nothing, exactly like a uid that names nothing.
    """

    d = env["driver"]
    _write(env["content"] / "step.md", _md("path_step", "A real step", "uid: ps.nb2c.step\n"))
    await _sync(env, "content", "directory")
    secret_path, secret = _personal(env, "bob", "secret.md", EntityType.TASK)
    _write(secret_path, _md("task", "Bob secret"))
    await _sync(env, "bob", "directory")
    _write(
        env["alice"] / "knowledge" / "a.md",
        _md("task", "Points at bob", f"source_path_step_uid: {secret}\n"),
    )
    await _sync(env, "alice", "reconciler")

    fetch = build_production_backends(d)["connection_fetch_backend"]
    assert await fetch.fetch_source_pathstep(secret, ALICE) is None
    assert await fetch.fetch_source_pathstep("task.nowhere", ALICE) is None
    # Positive control: a real PathStep still resolves.
    assert await fetch.fetch_source_pathstep("ps.nb2c.step", ALICE) == {
        "uid": "ps.nb2c.step",
        "title": "A real step",
    }


async def test_refused_target_reads_like_a_missing_one(env) -> None:
    """The warning for another user's goal is the warning for a goal that does not exist."""
    bgoal_path, bgoal = _personal(env, "bob", "bgoal.md", EntityType.GOAL)
    _write(bgoal_path, _md("goal", "Bob goal"))
    await _sync(env, "bob", "directory")
    a_path, a_uid = _personal(env, "alice", "a.md", EntityType.TASK)
    b_path, b_uid = _personal(env, "alice", "b.md", EntityType.TASK)
    _write(
        a_path,
        f"---\ntype: task\ntitle: A\nconnections:\n  contributes_to_goal: [{bgoal}]\n---\n\nx\n",
    )
    _write(
        b_path,
        "---\ntype: task\ntitle: B\nconnections:\n  contributes_to_goal: [goal_nowhere]\n---\n\nx\n",
    )

    outcome = await _sync(env, "alice", "reconciler")

    foreign = [w for w in outcome.warnings if bgoal in w]
    missing = [w for w in outcome.warnings if "goal_nowhere" in w]
    assert len(foreign) == 1 and len(missing) == 1, outcome.warnings
    assert foreign[0].replace(a_uid, "X").replace(bgoal, "Y") == missing[0].replace(
        b_uid, "X"
    ).replace("goal_nowhere", "Y")


# ---------------------------------------------------------------------------
# Content vault — Edge files join two entities; a Group is the vault's own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", DOORS)
async def test_content_edge_files_never_write_access_edges(env, door) -> None:
    d = env["driver"]
    bgoal_path, bgoal = _personal(env, "bob", "bgoal.md", EntityType.GOAL)
    _write(bgoal_path, _md("goal", "Bob goal"))
    await _sync(env, "bob", "directory")
    async with d.session() as session:
        await session.run(
            "CREATE (:Group {uid: 'group.nb2c-class', name: 'Class', is_active: true})"
        )
    c = env["content"]
    _write(c / "a.md", "---\ntype: ku\nuid: ku.nb2c.a\ntitle: A\n---\n\nx\n")
    _write(c / "b.md", "---\ntype: ku\nuid: ku.nb2c.b\ntitle: B\n---\n\nx\n")
    lateral = (
        "ENABLES",
        "RELATED_TO",
        "PREREQUISITE_FOR",
        "COMPLEMENTARY_TO",
        "SIMILAR_TO",
        "BLOCKS",
        "EXACERBATED_BY",
    )
    for rel in lateral:
        _write(
            c / f"lat_{rel.lower()}.yaml",
            f"type: Edge\nfrom: ku.nb2c.a\nto: ku.nb2c.b\nrelationship: {rel}\n",
        )
    access = {
        "acc_owns_user": (str(ADMIN), bgoal, "OWNS"),
        "acc_owns_entities": ("ku.nb2c.a", "ku.nb2c.b", "OWNS"),
        "acc_shares": (str(ADMIN), bgoal, "SHARES_WITH"),
        "acc_member": (str(BOB), "group.nb2c-class", "MEMBER_OF"),
        "acc_group_share": ("ku.nb2c.a", "group.nb2c-class", "SHARED_WITH_GROUP"),
        "acc_submit": ("ku.nb2c.a", "group.nb2c-class", "SUBMITTED_TO_GROUP"),
        "acc_to_user": ("ku.nb2c.a", str(BOB), "RELATED_TO"),
        # An access type between two entities grants nothing, and is still
        # never written: an Edge file authors no ownership, sharing or membership.
        "acc_shares_entities": ("ku.nb2c.a", "ku.nb2c.b", "SHARES_WITH"),
        "acc_member_entities": ("ku.nb2c.a", "ku.nb2c.b", "MEMBER_OF"),
        "acc_group_share_entities": ("ku.nb2c.a", "ku.nb2c.b", "SHARED_WITH_GROUP"),
        "acc_submit_entities": ("ku.nb2c.a", "ku.nb2c.b", "SUBMITTED_TO_GROUP"),
    }
    for name, (f, t, rel) in access.items():
        _write(c / f"{name}.yaml", f"type: Edge\nfrom: {f}\nto: {t}\nrelationship: {rel}\n")

    outcome = await _sync(env, "content", door)

    for name, (f, t, rel) in access.items():
        assert rel not in await _edge_types(d, f, t), name
        reported = {**outcome.refused, **outcome.failed}
        assert any(name in key or name in reason for key, reason in reported.items()), (
            name,
            reported,
        )
    assert (await _node(d, bgoal))["owners"] == [str(BOB)]
    # Positive control: every live lateral type the content vault authors is written.
    assert await _edge_types(d, "ku.nb2c.a", "ku.nb2c.b") == sorted(lateral)


@pytest.mark.parametrize("door", DOORS)
async def test_content_group_file_is_owned_by_the_vaults_owner(env, door) -> None:
    d = env["driver"]
    _write(
        env["content"] / "grp.md", f"---\ntype: group\nname: A class\nowner_uid: {BOB}\n---\n\nx\n"
    )

    outcome = await _sync(env, "content", door)

    assert outcome.refused == {} and outcome.failed == {}, (outcome.refused, outcome.failed)
    group = await _node(d, "group.grp")
    assert group["owner_uid"] == str(ADMIN) and group["owners"] == [str(ADMIN)], group


# ---------------------------------------------------------------------------
# Part 5 — a field an app door alone writes is no line of a file
# ---------------------------------------------------------------------------

_REVIEWS_LINES = {
    "a-list": "reviews:\n  - reviewed_at: 2026-12-01T10:00:00\n    note: From the file\n",
    "an-empty-list": "reviews: []\n",
    "a-bare-line": "reviews:\n",
}
_REVIEWS_REASON = (
    "'reviews' is not a line a file can hold: a choice's reviews are added on the "
    "choice's page. Remove the line"
)

_edited_at = [1_900_000_000.0]


def _edit(path: Path, text: str) -> None:
    """Write the file with a later mtime than any earlier write of it, so a smart sync
    reads the edit."""
    _write(path, text)
    _edited_at[0] += 60
    os.utime(path, (_edited_at[0], _edited_at[0]))


# boundary: one node's raw properties
async def _properties(driver: AsyncDriver, uid: str) -> dict[str, Any] | None:
    rows = await _q(driver, "MATCH (n {uid: $uid}) RETURN properties(n) AS p", uid=uid)
    return dict(rows[0]["p"]) if rows else None


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize("line", list(_REVIEWS_LINES))
async def test_a_choice_file_naming_reviews_is_refused_whole(env, door, line) -> None:
    d = env["driver"]
    refused_path, refused_uid = _personal(env, "alice", "reviewed.md", EntityType.CHOICE)
    plain_path, plain_uid = _personal(env, "alice", "plain.md", EntityType.CHOICE)
    _write(refused_path, _md("choice", "Reviewed in a file", _REVIEWS_LINES[line]))
    _write(plain_path, _md("choice", "A plain choice"))

    outcome = await _sync(env, "alice", door)

    assert outcome.failed == {}, outcome.failed
    assert set(outcome.refused) == {"reviewed.md"}, outcome.refused
    assert _REVIEWS_REASON in outcome.refused["reviewed.md"], outcome.refused
    assert "From the file" not in outcome.refused["reviewed.md"]
    assert await _properties(d, refused_uid) is None, "a refused file writes nothing"
    plain = await _properties(d, plain_uid)
    assert plain is not None and plain["title"] == "A plain choice"
    assert "reviews" not in plain, "a file writes the keys it names, and it names no log"


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize("line", list(_REVIEWS_LINES))
async def test_a_reviews_line_added_to_a_synced_file_changes_nothing_on_its_choice(
    env, door, line
) -> None:
    """The choice holds a log the app wrote. Its file gains a ``reviews`` line and a
    new description: the file is refused whole, so neither is written. With the line
    gone the description lands and the log is still the app's."""
    d = env["driver"]
    path, uid = _personal(env, "alice", "kept.md", EntityType.CHOICE)
    _edit(path, _md("choice", "Kept", "description: before\n"))
    first = await _sync(env, "alice", door)
    assert first.refused == {} and first.failed == {}, (first.refused, first.failed)
    log = json.dumps([{"reviewed_at": "2026-12-01T10:00:00", "note": "written in the app"}])
    await _q(d, "MATCH (c:Choice {uid: $uid}) SET c.reviews = $log", uid=uid, log=log)

    _edit(path, _md("choice", "Kept", "description: after\n" + _REVIEWS_LINES[line]))
    refused = await _sync(env, "alice", door)

    assert refused.failed == {}, refused.failed
    assert set(refused.refused) == {"kept.md"}, refused.refused
    assert _REVIEWS_REASON in refused.refused["kept.md"]
    held = await _properties(d, uid)
    assert held is not None, "the refused edit does not take the choice away"
    assert held["reviews"] == log
    assert held["description"] == "before"

    _edit(path, _md("choice", "Kept", "description: after\n"))
    admitted = await _sync(env, "alice", door)

    assert admitted.refused == {} and admitted.failed == {}, (admitted.refused, admitted.failed)
    held = await _properties(d, uid)
    assert held is not None
    assert held["description"] == "after"
    assert held["reviews"] == log


@pytest.mark.parametrize("door", ("directory", "reconciler"))
async def test_a_vault_born_choices_log_goes_with_its_file(env, door) -> None:
    """A choice born of a file holds its log in the graph alone. With the file deleted
    the sync deletes the choice, and the log with it; the choice whose file stays keeps
    its own."""
    d = env["driver"]
    gone_path, gone = _personal(env, "alice", "gone.md", EntityType.CHOICE)
    kept_path, kept = _personal(env, "alice", "stays.md", EntityType.CHOICE)
    _edit(gone_path, _md("choice", "Gone"))
    _edit(kept_path, _md("choice", "Stays"))
    first = await _sync(env, "alice", door)
    assert first.refused == {} and first.failed == {}, (first.refused, first.failed)
    log = json.dumps([{"reviewed_at": "2026-12-01T10:00:00", "note": "written in the app"}])
    await _q(
        d, "MATCH (c:Choice) WHERE c.uid IN $uids SET c.reviews = $log", uids=[gone, kept], log=log
    )
    assert "reviews:" not in gone_path.read_text(), "no sync writes the log into the file"
    gone_path.unlink()

    await _sync(env, "alice", door)

    assert await _properties(d, gone) is None
    held = await _properties(d, kept)
    assert held is not None and held["reviews"] == log
    assert await _q(d, "MATCH (n) WHERE n.reviews IS NOT NULL RETURN n.uid AS uid") == [
        {"uid": kept}
    ]


# ---------------------------------------------------------------------------
# Part 6 — a choice file names a principle under one key
# ---------------------------------------------------------------------------


def _connections(**fields: list[str]) -> str:
    """The ``connections`` lines of a file's frontmatter, one key a line."""
    return "connections:\n" + "".join(
        f"  {key}: [{', '.join(targets)}]\n" for key, targets in fields.items()
    )


def _principle_md(title: str) -> str:
    return _md("principle", title, "statement: What it holds\n")


def _under_both_keys(principle: str) -> str:
    return (
        f"'{principle}' is under both 'connections.informing_principles' and "
        "'connections.went_against': a principle informed this choice or the choice went "
        "against it, not both. Remove it from one"
    )


INFORMED = ["INFORMS_CHOICE from the principle"]
AGAINST = ["CONFLICTS_WITH_PRINCIPLE from the choice"]


async def _principle_links(driver: AsyncDriver, choice: str, principle: str) -> list[str]:
    """What the pair holds, either way round, each as its type and its source."""
    names = {choice: "choice", principle: "principle"}
    rows = await _q(
        driver,
        "MATCH (a {uid: $a})-[r]-(b {uid: $b}) "
        "RETURN DISTINCT type(r) AS t, startNode(r).uid AS s ORDER BY t",
        a=choice,
        b=principle,
    )
    return [f"{row['t']} from the {names[row['s']]}" for row in rows]


@pytest.mark.parametrize("door", DOORS)
async def test_went_against_links_the_owners_principle_and_no_one_elses(env, door) -> None:
    """The key's targets pass the guard every frontmatter target does: another learner's
    principle, a choice of one's own and a uid that names nothing draw no edge, and are
    warned about in the same words."""
    d = env["driver"]
    bobs_path, bobs = _personal(env, "bob", "bobs.md", EntityType.PRINCIPLE)
    _write(bobs_path, _principle_md("Bob principle"))
    await _sync(env, "bob", "directory")
    assert (await _node(d, bobs))["owners"] == [str(BOB)]
    mine_path, mine = _personal(env, "alice", "mine.md", EntityType.PRINCIPLE)
    plain_path, plain = _personal(env, "alice", "plain.md", EntityType.CHOICE)
    choice_path, choice = _personal(env, "alice", "zz choice.md", EntityType.CHOICE)
    nowhere = "principle_00000000000000aa"
    _write(mine_path, _principle_md("Alice principle"))
    _write(plain_path, _md("choice", "A plain choice"))
    _write(
        choice_path,
        _md("choice", "Marked", _connections(went_against=[bobs, plain, nowhere, mine])),
    )

    outcome = await _sync(env, "alice", door)

    assert outcome.refused == {} and outcome.failed == {}, (outcome.refused, outcome.failed)
    assert await _principle_links(d, choice, mine) == AGAINST
    for uid in (bobs, plain, nowhere):
        assert await _principle_links(d, choice, uid) == []
        warned = [w for w in outcome.warnings if uid in w]
        assert warned == [
            f"{choice}: relationship target '{uid}' does not exist — edge not created"
        ], outcome.warnings


@pytest.mark.parametrize("door", DOORS)
async def test_a_choice_file_naming_a_principle_under_both_keys_changes_nothing(env, door) -> None:
    """A synced choice's file gains the second key and a new description: refused whole, so
    the description, the link and the other principle's new line are not written, and the
    file beside it is. With the principle under one key the rest lands."""
    d = env["driver"]
    principle_path, principle = _personal(env, "alice", "a principle.md", EntityType.PRINCIPLE)
    other_path, other = _personal(env, "alice", "another principle.md", EntityType.PRINCIPLE)
    choice_path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    beside_path, beside = _personal(env, "alice", "beside.md", EntityType.CHOICE)
    _edit(principle_path, _principle_md("A principle"))
    _edit(other_path, _principle_md("Another principle"))
    before = "description: before\n" + _connections(informing_principles=[principle])
    _edit(choice_path, _md("choice", "Kept", before))
    first = await _sync(env, "alice", door)
    assert first.refused == {} and first.failed == {}, (first.refused, first.failed)
    assert await _principle_links(d, choice, principle) == INFORMED
    stored = await _properties(d, choice)

    both = _connections(informing_principles=[principle], went_against=[other, principle])
    _edit(choice_path, _md("choice", "Kept", "description: after\n" + both))
    _edit(beside_path, _md("choice", "Beside"))
    refused = await _sync(env, "alice", door)

    assert refused.failed == {}, refused.failed
    assert set(refused.refused) == {"choice.md"}, refused.refused
    assert _under_both_keys(principle) in refused.refused["choice.md"]
    assert await _properties(d, choice) == stored
    assert await _principle_links(d, choice, principle) == INFORMED
    assert await _principle_links(d, choice, other) == []
    held = await _properties(d, beside)
    assert held is not None and held["title"] == "Beside"

    one = _connections(went_against=[other, principle])
    _edit(choice_path, _md("choice", "Kept", "description: after\n" + one))
    admitted = await _sync(env, "alice", door)

    assert admitted.refused == {} and admitted.failed == {}, (admitted.refused, admitted.failed)
    held = await _properties(d, choice)
    assert held is not None and held["description"] == "after"
    assert await _principle_links(d, choice, principle) == AGAINST
    assert await _principle_links(d, choice, other) == AGAINST


# ---------------------------------------------------------------------------
# Part 7 — a line the file already held does not undo the app's later move
# ---------------------------------------------------------------------------

KEY_OF = {tuple(INFORMED): "informing_principles", tuple(AGAINST): "went_against"}
BOTH_WAYS = pytest.mark.parametrize(
    ("line", "move"),
    [(INFORMED, AGAINST), (AGAINST, INFORMED)],
    ids=["informed-moved-to-against", "against-moved-to-informed"],
)


async def _synced(env: VaultEnv, door: str, *, force: bool = False) -> None:
    """One sync that refuses nothing and fails nothing."""
    if force:
        result = await env["reconciler"].sync(VaultKind.PERSONAL, ALICE, force=True)
        assert result.is_ok, result
        assert (result.value.ignored, result.value.errors) == ([], []), result.value
        return
    outcome = await _sync(env, "alice", door)
    assert outcome.refused == {} and outcome.failed == {}, (outcome.refused, outcome.failed)


def _a_principle(env: VaultEnv, name: str = "a principle") -> str:
    """A principle's file. The file-by-file door reads a vault in name order, so a name
    before the choice's makes the principle exist when the choice's file names it."""
    path, uid = _personal(env, "alice", f"{name}.md", EntityType.PRINCIPLE)
    _edit(path, _principle_md(name))
    return uid


def _write_choice(path: Path, link: list[str] | None, principle: str, body: str = "") -> None:
    """The choice's file, naming ``principle`` under the key that writes ``link``."""
    lines = _connections(**{KEY_OF[tuple(link)]: [principle]}) if link else ""
    _edit(path, _md("choice", "Where to live", lines) + body)


async def _move_in_the_app(env: VaultEnv, choice: str, principle: str, to: list[str]) -> None:
    """The link the choice page's door writes, by the domain backend's own write: it
    takes the other's place, as every writer's does."""
    source, target, edge = (
        (choice, principle, RelationshipName.CONFLICTS_WITH_PRINCIPLE)
        if to == AGAINST
        else (principle, choice, RelationshipName.INFORMS_CHOICE)
    )
    backend = build_production_backends(env["driver"])["choices_backend"]
    written = await backend.create_relationship(source, target, edge)
    assert written.is_ok, written
    assert await _principle_links(env["driver"], choice, principle) == to


async def _edited(env: VaultEnv, path: Path, door: str) -> Path:
    _edit(path, path.read_text() + "\nMore.\n")
    await _synced(env, door)
    return path


async def _edited_through_the_directory(env: VaultEnv, path: Path) -> Path:
    return await _edited(env, path, "directory")


async def _edited_through_the_file_door(env: VaultEnv, path: Path) -> Path:
    return await _edited(env, path, "file")


async def _edited_through_the_reconciler(env: VaultEnv, path: Path) -> Path:
    return await _edited(env, path, "reconciler")


async def _forced(env: VaultEnv, path: Path) -> Path:
    await _synced(env, "reconciler", force=True)
    return path


async def _renamed(env: VaultEnv, path: Path) -> Path:
    moved = path.rename(path.with_name("renamed.md"))
    await _synced(env, "reconciler")
    return moved


async def _renamed_and_edited(env: VaultEnv, path: Path) -> Path:
    moved = path.rename(path.with_name("renamed.md"))
    return await _edited(env, moved, "reconciler")


REREADS = [
    _edited_through_the_directory,
    _edited_through_the_file_door,
    _edited_through_the_reconciler,
    _forced,
    _renamed,
    _renamed_and_edited,
]


@BOTH_WAYS
@pytest.mark.parametrize("reread", REREADS, ids=[walk.__name__.strip("_") for walk in REREADS])
async def test_a_line_the_file_already_held_leaves_the_apps_move(env, reread, line, move) -> None:
    """Each way a file is read again: the line it held at its last sync is not written over
    the move, and is not lost either: the next read says the same, and once the line is
    taken out the move is still there."""
    d = env["driver"]
    principle = _a_principle(env)
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, line, principle)
    await _synced(env, "reconciler")
    assert await _principle_links(d, choice, principle) == line
    await _move_in_the_app(env, choice, principle, move)

    path = await reread(env, path)

    assert await _principle_links(d, choice, principle) == move
    read_again = await _uids_titled(d, "Where to live")
    assert [row["uid"] for row in read_again] == [choice], "the same choice, read again"
    await _edited(env, path, "reconciler")
    assert await _principle_links(d, choice, principle) == move
    _write_choice(path, None, principle)
    await _synced(env, "reconciler")
    assert await _principle_links(d, choice, principle) == move


@pytest.mark.parametrize("door", DOORS)
async def test_the_principles_own_file_leaves_the_mark_too(env, door) -> None:
    """A principle's file names the choice it informs. The choice is marked as against it
    in the app: the principle's file, read again, leaves the mark."""
    d = env["driver"]
    choice_path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _edit(choice_path, _md("choice", "Where to live"))
    path, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    named = "statement: What it holds\n" + _connections(informs_choice=[choice])
    _edit(path, _md("principle", "A principle", named))
    await _synced(env, "reconciler")
    assert await _principle_links(d, choice, principle) == INFORMED
    await _move_in_the_app(env, choice, principle, AGAINST)

    await _edited(env, path, door)

    assert await _principle_links(d, choice, principle) == AGAINST


@BOTH_WAYS
@pytest.mark.parametrize("door", DOORS)
async def test_a_line_written_since_the_move_counts(env, door, line, move) -> None:
    """The learner takes the line out, and later writes it again: a line the file did not
    hold at its last sync, so it is written, and the move goes."""
    d = env["driver"]
    principle = _a_principle(env)
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, line, principle)
    await _synced(env, door)
    assert await _principle_links(d, choice, principle) == line
    await _move_in_the_app(env, choice, principle, move)
    _write_choice(path, None, principle)
    await _synced(env, door)
    assert await _principle_links(d, choice, principle) == move

    _write_choice(path, line, principle)
    await _synced(env, door)

    assert await _principle_links(d, choice, principle) == line


@BOTH_WAYS
@pytest.mark.parametrize("door", DOORS)
async def test_a_link_removed_in_the_app_is_put_back_by_its_line(env, door, line, move) -> None:
    """Nothing is in the old line's way: it is written at the file's next edit, as every
    link written in a file is."""
    d = env["driver"]
    principle = _a_principle(env)
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, line, principle)
    await _synced(env, door)
    assert await _principle_links(d, choice, principle) == line
    await _q(d, "MATCH (:Choice {uid: $c})-[r]-(:Principle) DELETE r", c=choice)
    assert await _principle_links(d, choice, principle) == []

    await _edited(env, path, door)

    assert await _principle_links(d, choice, principle) == line


@pytest.mark.parametrize("newest", ["the choice", "the principle", "another choice"])
async def test_of_two_new_files_that_disagree_the_choices_decides(env, newest) -> None:
    """The choice's file says it went against the principle, the principle's that it
    informs the choice, and one sync reads both for the first time. The files are read
    newest first; whichever is newest, the choice's file stands, and goes on standing as
    either is read again."""
    d = env["driver"]
    choice_path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    path, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    other_path, _ = _personal(env, "alice", "other.md", EntityType.CHOICE)
    named = "statement: What it holds\n" + _connections(informs_choice=[choice])

    def write(which: str) -> None:
        if which == "the choice":
            _write_choice(choice_path, AGAINST, principle)
        elif which == "the principle":
            _edit(path, _md("principle", "A principle", named))
        else:
            _edit(other_path, _md("choice", "Another"))

    names = ["the choice", "the principle", "another choice"]
    for which in [*(name for name in names if name != newest), newest]:
        write(which)

    await _synced(env, "reconciler")

    assert await _principle_links(d, choice, principle) == AGAINST
    await _edited(env, path, "reconciler")
    assert await _principle_links(d, choice, principle) == AGAINST
    await _edited(env, choice_path, "reconciler")
    assert await _principle_links(d, choice, principle) == AGAINST


@pytest.mark.parametrize("newest", ["the choice", "the principle"])
@pytest.mark.parametrize("to", ["the choice", "the principle"])
async def test_a_line_moved_to_the_other_ends_file_in_one_sync_keeps_the_link(
    env, to, newest
) -> None:
    """The informing link can be written in either file. Taken out of one and written in
    the other before the next sync, it is one link that a file still names: it stays,
    whichever of the two was saved last."""
    d = env["driver"]
    choice_path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    path, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    names = ["the choice", "the principle"]

    def write(holder: str) -> None:
        """Both files, ``holder``'s with the line and the other without; ``newest`` last."""
        for which in sorted(names, key=newest.__eq__):
            if which == "the choice":
                _write_choice(choice_path, INFORMED if holder == which else None, principle)
            else:
                line = _connections(informs_choice=[choice]) if holder == which else ""
                _edit(path, _md("principle", "A principle", "statement: What it holds\n" + line))

    write(next(name for name in names if name != to))
    await _synced(env, "reconciler")
    assert await _principle_links(d, choice, principle) == INFORMED

    write(to)
    await _synced(env, "reconciler")

    assert await _principle_links(d, choice, principle) == INFORMED


def _two_files(env: VaultEnv, choices: list[str] | None, principles: bool, body: str = "") -> None:
    """Both files saved: the choice's with a line for ``choices`` or none, the principle's
    with its informing line or without. ``body`` makes a file with the same lines new text,
    without which a sync does not read it."""
    choice_path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    path, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    _write_choice(choice_path, choices, principle, body)
    line = _connections(informs_choice=[choice]) if principles else ""
    _edit(path, _md("principle", "A principle", "statement: What it holds\n" + line) + body)


async def _pair_links(env: VaultEnv) -> list[str]:
    _, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    return await _principle_links(env["driver"], choice, principle)


async def test_the_other_files_line_is_written_once_the_choices_is_gone(env) -> None:
    """The two files disagree and the choice's decides. The choice's line taken out, one
    sync that reads both leaves the link the principle's file still names."""
    _two_files(env, AGAINST, principles=True)
    await _synced(env, "reconciler")
    assert await _pair_links(env) == AGAINST

    _two_files(env, None, principles=True, body="More.\n")
    await _synced(env, "reconciler")

    assert await _pair_links(env) == INFORMED


async def test_a_move_back_after_the_other_file_replaced_the_link_stands(env, monkeypatch) -> None:
    """The choice's file drops "went against" and the principle's newly says it informs.
    A move back in the app straight after the principle's line is written is the later
    write."""
    _two_files(env, AGAINST, principles=False)
    await _synced(env, "reconciler")
    assert await _pair_links(env) == AGAINST
    _two_files(env, None, principles=True)
    _, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    write_links = BulkUpsertBackend.create_relationships
    moved_back: list[str] = []

    async def then_the_app(self: BulkUpsertBackend, *args: object, **kwargs: object) -> object:
        written = await write_links(self, *args, **kwargs)
        if await _pair_links(env) == INFORMED and not moved_back:
            await _move_in_the_app(env, choice, principle, AGAINST)
            moved_back.append(choice)
        return written

    with monkeypatch.context() as during:
        during.setattr(BulkUpsertBackend, "create_relationships", then_the_app)
        await _synced(env, "reconciler")

    assert moved_back == [choice]
    assert await _pair_links(env) == AGAINST


async def test_a_line_handed_to_a_file_that_failed_leaves_no_link_nobody_names(
    env, monkeypatch
) -> None:
    """A line moves from the choice's file to the principle's, whose links fail to be
    written; the learner then takes it out there too. No file names the link: it goes."""
    _two_files(env, INFORMED, principles=False)
    await _synced(env, "reconciler")
    assert await _pair_links(env) == INFORMED
    _two_files(env, None, principles=True)
    write_links = BulkUpsertBackend.create_relationships

    async def principles_fail(self: BulkUpsertBackend, *args: object, **kwargs: object) -> object:
        if kwargs.get("entity_label") == "Principle":
            return Result.fail(Errors.database("create_relationships", "ended"))
        return await write_links(self, *args, **kwargs)

    with monkeypatch.context() as down:
        down.setattr(BulkUpsertBackend, "create_relationships", principles_fail)
        assert (await _sync(env, "alice", "reconciler")).failed
    _two_files(env, None, principles=False)
    await _synced(env, "reconciler")

    assert await _pair_links(env) == []


@BOTH_WAYS
@pytest.mark.parametrize("door", DOORS)
async def test_a_move_back_in_the_app_while_the_file_is_being_synced_stands(
    env, door, line, move, monkeypatch
) -> None:
    """The learner moves a principle to the other key. The link statement takes the old
    link out as it writes the new one; a move back made in the app straight after that,
    before the sync has finished with the file, is the later write."""
    d = env["driver"]
    principle = _a_principle(env)
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, line, principle)
    await _synced(env, door)
    assert await _principle_links(d, choice, principle) == line
    _write_choice(path, move, principle)
    write_links = BulkUpsertBackend.create_relationships
    moved_back: list[str] = []

    async def then_the_app(self: BulkUpsertBackend, *args: object, **kwargs: object) -> object:
        written = await write_links(self, *args, **kwargs)
        if await _principle_links(d, choice, principle) == move and not moved_back:
            await _move_in_the_app(env, choice, principle, line)
            moved_back.append(choice)
        return written

    with monkeypatch.context() as during:
        during.setattr(BulkUpsertBackend, "create_relationships", then_the_app)
        await _synced(env, door)

    assert moved_back == [choice]
    assert await _principle_links(d, choice, principle) == line


@pytest.mark.parametrize("door", DOORS)
async def test_when_the_last_syncs_lines_cannot_be_read_the_apps_move_stands(
    env, door, monkeypatch
) -> None:
    """The file held one principle's line, moved in the app since, and gains another's,
    which is new. With the last sync's lines unread neither move is undone and the sync
    says so; the next one, of the same file, writes the new line and leaves the old."""
    d = env["driver"]
    kept = _a_principle(env, "a kept principle")
    changed = _a_principle(env, "a changed principle")
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, INFORMED, kept)
    await _synced(env, door)
    assert await _principle_links(d, choice, kept) == INFORMED
    await _move_in_the_app(env, choice, kept, AGAINST)
    await _move_in_the_app(env, choice, changed, INFORMED)
    lines = _connections(informing_principles=[kept], went_against=[changed])
    _edit(path, _md("choice", "Where to live", lines))

    with monkeypatch.context() as down:
        down.setattr(
            IngestionTracker,
            "get_authored_edges",
            AsyncMock(return_value=Result.fail(Errors.database("get_authored_edges", "down"))),
        )
        failed = await _sync(env, "alice", door)
    assert failed.failed, "the sync says it could not read the last lines"
    assert await _principle_links(d, choice, kept) == AGAINST
    assert await _principle_links(d, choice, changed) == INFORMED

    await _synced(env, door)

    assert await _principle_links(d, choice, kept) == AGAINST
    assert await _principle_links(d, choice, changed) == AGAINST


@pytest.mark.parametrize("door", DOORS)
async def test_a_new_line_whose_write_failed_is_still_new(env, door, monkeypatch) -> None:
    """The server can end the statement that writes a file's links (a deadlock), and
    nothing sends it again. The app's link stays, the sync says what failed, and the next
    one writes the line as the new line it is."""
    d = env["driver"]
    principle = _a_principle(env)
    path, choice = _personal(env, "alice", "choice.md", EntityType.CHOICE)
    _write_choice(path, None, principle)
    await _synced(env, door)
    await _move_in_the_app(env, choice, principle, INFORMED)
    _write_choice(path, AGAINST, principle)

    with monkeypatch.context() as down:
        down.setattr(
            BulkUpsertBackend,
            "create_relationships",
            AsyncMock(return_value=Result.fail(Errors.database("create_relationships", "ended"))),
        )
        failed = await _sync(env, "alice", door)
    assert failed.failed, "the sync says the links were not written"
    assert await _principle_links(d, choice, principle) == INFORMED

    await _synced(env, door)

    assert await _principle_links(d, choice, principle) == AGAINST


# ---------------------------------------------------------------------------
# Preview — says what the sync will do
# ---------------------------------------------------------------------------


async def test_preview_reports_refused_files_as_ignored_with_reason(env) -> None:
    k = env["alice"] / "knowledge"
    _write(k / "edge.yaml", "type: Edge\nfrom: a\nto: b\nrelationship: RELATED_TO\n")
    _write(k / "ku.md", _md("ku", "A ku"))
    _write(k / "grp.md", "---\ntype: group\nname: G\n---\n\nx\n")
    _write(k / "map.md", "---\nmoc: true\ntitle: Typeless map\n---\n\nx\n")
    _write(k / "task.md", _md("task", "A task"))

    preview = await env["reconciler"].preview(VaultKind.PERSONAL, ALICE)

    assert preview.is_ok, preview
    value = preview.value
    assert value.would_ingest_count == 1, value
    assert value.would_ignore_count == 4, value
    joined = "\n".join(value.would_ignore_examples)
    for name in ("edge.yaml", "ku.md", "grp.md", "map.md"):
        assert name in joined, joined
    assert "type: user_entry" in joined, joined

    # The sync then does what the preview said.
    outcome = await _sync(env, "alice", "reconciler")
    assert set(outcome.refused) == {"edge.yaml", "ku.md", "grp.md", "map.md"}, outcome.refused


async def test_preview_says_a_choice_file_naming_reviews_is_ignored_as_the_sync_does(env) -> None:
    k = env["alice"] / "knowledge"
    _write(k / "reviewed.md", _md("choice", "Reviewed in a file", "reviews: []\n"))
    _write(k / "plain.md", _md("choice", "A plain choice"))

    preview = await env["reconciler"].preview(VaultKind.PERSONAL, ALICE)

    assert preview.is_ok, preview
    value = preview.value
    assert value.would_ingest_count == 1, value
    assert value.would_ignore_count == 1, value
    (line,) = value.would_ignore_examples
    path, _, reason = line.partition(" — ")
    assert Path(path).name == "reviewed.md"
    assert _REVIEWS_REASON in reason

    # The sync then says the same, in the same words.
    outcome = await _sync(env, "alice", "reconciler")
    assert outcome.refused == {"reviewed.md": reason}, outcome.refused


async def test_preview_says_a_principle_under_both_keys_is_ignored_as_the_sync_does(env) -> None:
    k = env["alice"] / "knowledge"
    _, principle = _personal(env, "alice", "principle.md", EntityType.PRINCIPLE)
    _write(k / "principle.md", _principle_md("A principle"))
    both = _connections(informing_principles=[principle], went_against=[principle])
    _write(k / "both.md", _md("choice", "Under both", both))
    _write(k / "one.md", _md("choice", "Under one", _connections(went_against=[principle])))

    preview = await env["reconciler"].preview(VaultKind.PERSONAL, ALICE)

    assert preview.is_ok, preview
    value = preview.value
    assert value.would_ingest_count == 2, value
    assert value.would_ignore_count == 1, value
    (line,) = value.would_ignore_examples
    path, _, reason = line.partition(" — ")
    assert Path(path).name == "both.md"
    assert _under_both_keys(principle) in reason

    # The sync then says the same, in the same words.
    outcome = await _sync(env, "alice", "reconciler")
    assert outcome.refused == {"both.md": reason}, outcome.refused
