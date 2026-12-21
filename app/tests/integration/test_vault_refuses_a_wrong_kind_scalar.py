"""A vault file holding a scalar of another kind is refused, the file alone, naming the field.

YAML reads a quoted number as text: ``progress_percentage: "40"`` is the string ``'40'``.
The write reads each field by the read's own rule, so a goal file holding it and a step
file holding ``estimated_time_minutes: "30"`` are each refused with the field and the
value, and the files beside them are stored. So is a task file whose ``tags`` mix a
number with text (``[2024, work]``), which Neo4j cannot store as one list: the file is
refused, not its whole batch. A content file moved to a new path and refused there, in
the same edit, keeps its entity, its edges and its old tracker row until a sync reads it
fixed (a Group, through the single-file door, the same); a file deleted beside a new file
that is refused waits until that file is stored or removed, and one deleted beside a valid new
file is deleted in the same sync; a step drawing an edge to a refused step is told the edge is missing and
draws it once the target is fixed, while an edge to a stored step whose edit is refused is
drawn as before; a step waiting on a refused target still retracts an edge it drops; and a
map linking a moved, refused step keeps its edge, and one linking a new, refused step draws
its edge once the step is fixed. The syncs run through
``VaultReconciler`` over temp vaults and the bootstrapped app's graph; the owner's rich
context is built after, by the app's own builder.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, Mock

import pytest

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums.entity_enums import EntityType
from core.ports.vault_bridge_protocol import VaultBridgePort
from core.services.ingestion.config import build_sync_allowlist
from core.services.ingestion.vault_policy import personal_file_uid
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler
from core.utils.result_simplified import Result
from core.utils.zone_context import default_zone
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from core.ports.vault_bridge_protocol import VaultSyncStats

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzwkvault"
OWNER = seed_user_uid(MARK)
ADMIN = seed_user_uid(f"{MARK}_admin")
STEP_QUOTED = "ps.wrong-kind-vault.quoted"
STEP_PLAIN = "ps.wrong-kind-vault.plain"
STEP_MOVED = "ps.wrong-kind-vault.moved"
STEP_GONE = "ps.wrong-kind-vault.gone"
STEP_BESIDE = "ps.wrong-kind-vault.beside"
STEP_NEW = "ps.wrong-kind-vault.new"
MOVED_STEPS = [STEP_MOVED, STEP_GONE, STEP_BESIDE, STEP_NEW]
GROUP_MOVED = "group.wrong-kind-vault.moved"
GROUP_BESIDE = "group.wrong-kind-vault.beside"


def _reconciler(
    services: Any,  # boundary: the composed Services container
    content_root: Path,
    personal_root: Path,
    family: Path,
) -> VaultReconciler:
    bridge = cast("VaultBridgePort", object())

    def personal(owner: Any, root: Path) -> VaultDescriptor:  # boundary: a user uid
        return VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=root,
            owner_uid=owner,
            allowlist=build_sync_allowlist(root, content_root=content_root),
            bridge=bridge,
            supports_task_round_trip=False,
        )

    registry = VaultRegistry(
        content=VaultDescriptor(
            kind=VaultKind.CONTENT,
            root=content_root,
            owner_uid=ADMIN,
            allowlist=build_sync_allowlist(
                content_root, content_root=content_root, gates_je_pro=False
            ),
            bridge=bridge,
            supports_task_round_trip=False,
        ),
        personal=personal(OWNER, personal_root),
        user_vaults_root=family,
        personal_descriptor_factory=personal,
    )
    ingestion = build_ingestion_service(
        driver=services.neo4j_driver,
        default_user_uid=seed_user_uid(f"{MARK}_default"),
        ingestion_backend=build_production_backends(services.neo4j_driver)["ingestion_backend"],
    )
    ingestion.vault_registry = registry
    user_service = Mock()
    user_service.get_user_zone = AsyncMock(return_value=Result.ok(default_zone()))
    return VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=Mock(),
        tasks_service=Mock(),
        user_service=user_service,
    )


def _reported(stats: VaultSyncStats, file_name: str) -> list[str]:
    return [line for line in [*stats.ignored, *stats.errors] if file_name in line]


async def _stored(
    services: Any,  # boundary: the composed Services container
    label: str,
    uid: str,
    field: str,
) -> tuple[bool, object]:
    async with services.neo4j_driver.session() as session:
        record = await (
            await session.run(
                f"OPTIONAL MATCH (n:{label} {{uid: $uid}}) RETURN n IS NOT NULL AS found, "
                f"n.{field} AS value",
                uid=uid,
            )
        ).single()
    assert record is not None
    return record["found"], record["value"]


async def test_a_goal_file_with_a_quoted_progress_is_refused_and_the_context_builds(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    notes = personal_root / "knowledge"
    for directory in (content_root, notes, family):
        directory.mkdir(parents=True)
    quoted = notes / "feel-steadier.md"
    quoted.write_text(
        '---\ntype: goal\ntitle: Feel steadier\nprogress_percentage: "40"\n---\n\nbody\n'
    )
    plain = notes / "sleep-earlier.md"
    plain.write_text(
        "---\ntype: goal\ntitle: Sleep earlier\nprogress_percentage: 40\n---\n\nbody\n"
    )

    async with signed_in_client(skuel_app, OWNER, MARK):
        synced = await _reconciler(services, content_root, personal_root, family).sync(
            VaultKind.PERSONAL, OWNER
        )
        assert synced.is_ok, synced.is_error and synced.expect_error().message
        built = await services.context.context_builder.build_rich(OWNER)
        quoted_stored = await _stored(
            services, "Goal", personal_file_uid(EntityType.GOAL, quoted, OWNER, None), "title"
        )
        plain_stored = await _stored(
            services,
            "Goal",
            personal_file_uid(EntityType.GOAL, plain, OWNER, None),
            "progress_percentage",
        )

    [report] = _reported(synced.value, "feel-steadier.md")
    assert "'progress_percentage' holds '40'" in report
    assert "(it holds text, not a number) — fix or remove the line" in report
    assert quoted_stored == (False, None)
    assert plain_stored == (True, 40)
    assert built.is_ok, built
    assert [item["entity"].title for item in built.value.entities_rich.get("goals", [])] == [
        "Sleep earlier"
    ]


async def test_a_step_file_with_quoted_minutes_is_refused(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid, minutes in ((STEP_QUOTED, '"30"'), (STEP_PLAIN, "30")):
        (content_root / f"{uid}.md").write_text(
            f"---\nuid: {uid}\ntype: path_step\ntitle: {uid}\n"
            f"estimated_time_minutes: {minutes}\npublication_state: published\n---\n\nbody\n"
        )

    try:
        synced = await _reconciler(services, content_root, personal_root, family).sync(
            VaultKind.CONTENT, ADMIN
        )
        quoted_stored = await _stored(services, "PathStep", STEP_QUOTED, "title")
        plain_stored = await _stored(services, "PathStep", STEP_PLAIN, "estimated_time_minutes")
    finally:
        async with services.neo4j_driver.session() as session:
            await session.run(
                "MATCH (n:Entity) WHERE n.uid IN $uids DETACH DELETE n",
                uids=[STEP_QUOTED, STEP_PLAIN],
            )

    assert synced.is_ok, synced.is_error and synced.expect_error().message
    [report] = _reported(synced.value, f"{STEP_QUOTED}.md")
    assert "'estimated_time_minutes' holds '30'" in report
    assert "(it holds text, not a whole number) — fix or remove the line" in report
    assert quoted_stored == (False, None)
    assert plain_stored == (True, 30)


async def test_a_task_file_whose_tags_mix_kinds_is_refused_and_its_batch_is_stored(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    notes = personal_root / "knowledge"
    for directory in (content_root, notes, family):
        directory.mkdir(parents=True)
    files = {
        "mixed-tags.md": "tags: [2024, work]\n",
        "water-the-plants.md": "tags: [home]\n",
        "call-the-bank.md": "",
    }
    for name, line in files.items():
        (notes / name).write_text(f"---\ntype: task\ntitle: {name[:-3]}\n{line}---\n\nbody\n")

    async with signed_in_client(skuel_app, OWNER, MARK):
        synced = await _reconciler(services, content_root, personal_root, family).sync(
            VaultKind.PERSONAL, OWNER
        )
        stored = {
            name: await _stored(
                services,
                "Task",
                personal_file_uid(EntityType.TASK, notes / name, OWNER, None),
                "title",
            )
            for name in files
        }

    assert synced.is_ok, synced.is_error and synced.expect_error().message
    assert stored == {
        "mixed-tags.md": (False, None),
        "water-the-plants.md": (True, "water-the-plants"),
        "call-the-bank.md": (True, "call-the-bank"),
    }
    assert synced.value.errors == []
    [report] = _reported(synced.value, "mixed-tags.md")
    assert "'tags' holds [2024, 'work']" in report
    assert "(an item is a whole number, not text)" in report


def _step(uid: str, minutes: str = "estimated_time_minutes: 30\n") -> str:
    return (
        f"---\nuid: {uid}\ntype: path_step\ntitle: {uid}\n{minutes}"
        "publication_state: published\n---\n\nbody\n"
    )


async def _bookmark(
    services: Any,  # boundary: the composed Services container
    uid: str,
) -> None:
    async with services.neo4j_driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $owner}), (s:PathStep {uid: $uid}) MERGE (u)-[:BOOKMARKED]->(s)",
            owner=OWNER,
            uid=uid,
        )


async def _kept(
    services: Any,  # boundary: the composed Services container
    uid: str,
    root: Path,
) -> tuple[int, list[str]]:
    """The step's bookmarks and the names of the files its tracker rows under ``root`` name."""
    async with services.neo4j_driver.session() as session:
        bookmarks = await (
            await session.run(
                "OPTIONAL MATCH (:User)-[b:BOOKMARKED]->(:PathStep {uid: $uid}) "
                "RETURN count(b) AS n",
                uid=uid,
            )
        ).single()
        rows = await (
            await session.run(
                "MATCH (m:IngestionMetadata {entity_uid: $uid}) "
                "WHERE m.file_path STARTS WITH $root RETURN m.file_path AS path",
                uid=uid,
                root=str(root.resolve()),
            )
        ).data()
    assert bookmarks is not None
    return bookmarks["n"], sorted(Path(row["path"]).name for row in rows)


async def _forget_moved_steps(
    services: Any,  # boundary: the composed Services container
) -> None:
    async with services.neo4j_driver.session() as session:
        await session.run(
            "MATCH (n) WHERE (n:Entity AND n.uid IN $uids) "
            "OR (n:IngestionMetadata AND n.entity_uid IN $uids) DETACH DELETE n",
            uids=MOVED_STEPS,
        )


@pytest.mark.parametrize(
    ("refused_line", "reason"),
    [
        pytest.param(
            'estimated_time_minutes: "30"\n',
            "(it holds text, not a whole number)",
            id="a-quoted-number",
        ),
        pytest.param(
            "estimated_time_minutes: 30\ncreated_at: not-a-date\n",
            "'created_at' holds 'not-a-date'",
            id="an-unreadable-date",
        ),
    ],
)
async def test_a_moved_step_whose_edit_is_refused_keeps_its_entity_and_edges(
    skuel_app: FastHTMLApp, tmp_path: Path, refused_line: str, reason: str
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid in (STEP_MOVED, STEP_BESIDE):
        (content_root / f"{uid}.md").write_text(_step(uid))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        async with signed_in_client(skuel_app, OWNER, MARK):
            first = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            await _bookmark(services, STEP_MOVED)
            (content_root / f"{STEP_MOVED}.md").unlink()
            (content_root / "renamed-step.md").write_text(_step(STEP_MOVED, refused_line))
            synced = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            stored = await _stored(services, "PathStep", STEP_MOVED, "estimated_time_minutes")
            kept = await _kept(services, STEP_MOVED, content_root)
    finally:
        await _forget_moved_steps(services)

    assert first.is_ok, first.is_error and first.expect_error().message
    assert synced.is_ok, synced.is_error and synced.expect_error().message
    assert synced.value.entities_deleted == 0
    assert stored == (True, 30)
    assert kept == (1, [f"{STEP_MOVED}.md"])
    [refusal] = _reported(synced.value, "renamed-step.md")
    assert reason in refusal
    [warning] = [line for line in synced.value.warnings if "deletion skipped" in line]
    assert warning == (
        f"deletion skipped for {STEP_MOVED}.md: entity {STEP_MOVED} is claimed by "
        "renamed-step.md, which this sync refused — fix that file and sync again"
    )


async def test_the_sync_after_the_fix_ingests_the_moved_step_and_drops_its_old_row(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid in (STEP_MOVED, STEP_BESIDE):
        (content_root / f"{uid}.md").write_text(_step(uid))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        async with signed_in_client(skuel_app, OWNER, MARK):
            await reconciler.sync(VaultKind.CONTENT, ADMIN)
            await _bookmark(services, STEP_MOVED)
            (content_root / f"{STEP_MOVED}.md").unlink()
            renamed = content_root / "renamed-step.md"
            renamed.write_text(_step(STEP_MOVED, 'estimated_time_minutes: "45"\n'))
            refused = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            renamed.write_text(_step(STEP_MOVED, "estimated_time_minutes: 45\n"))
            fixed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            stored = await _stored(services, "PathStep", STEP_MOVED, "estimated_time_minutes")
            kept = await _kept(services, STEP_MOVED, content_root)
    finally:
        await _forget_moved_steps(services)

    assert refused.is_ok, refused.is_error and refused.expect_error().message
    assert fixed.is_ok, fixed.is_error and fixed.expect_error().message
    assert (refused.value.entities_deleted, fixed.value.entities_deleted) == (0, 0)
    assert stored == (True, 45)
    assert kept == (1, ["renamed-step.md"])
    assert f"{STEP_MOVED}.md → renamed-step.md" in fixed.value.moves
    assert not [line for line in fixed.value.warnings if "deletion skipped" in line]


async def test_a_file_deleted_beside_a_refused_new_file_waits_for_it(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    """The refused new file may be the deleted one renamed, so the deletion is held,
    its row kept, until a sync stores the new file or the new file is removed."""
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid in (STEP_GONE, STEP_BESIDE):
        (content_root / f"{uid}.md").write_text(_step(uid))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        await reconciler.sync(VaultKind.CONTENT, ADMIN)
        (content_root / f"{STEP_GONE}.md").unlink()
        new_step = content_root / "new-step.md"
        new_step.write_text(_step(STEP_NEW, 'estimated_time_minutes: "30"\n'))
        held = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        stored_while_held = {
            uid: await _stored(services, "PathStep", uid, "title")
            for uid in (STEP_GONE, STEP_NEW, STEP_BESIDE)
        }
        rows_while_held = (await _kept(services, STEP_GONE, content_root))[1]
        new_step.unlink()
        removed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        gone_after = await _stored(services, "PathStep", STEP_GONE, "title")
        rows_after = (await _kept(services, STEP_GONE, content_root))[1]
    finally:
        await _forget_moved_steps(services)

    assert held.is_ok, held.is_error and held.expect_error().message
    assert held.value.entities_deleted == 0
    assert stored_while_held == {
        STEP_GONE: (True, STEP_GONE),
        STEP_NEW: (False, None),
        STEP_BESIDE: (True, STEP_BESIDE),
    }
    assert rows_while_held == [f"{STEP_GONE}.md"]
    assert _reported(held.value, "new-step.md")
    [hold_line] = [line for line in held.value.warnings if "deletion held" in line]
    assert hold_line == (
        f"deletion held for {STEP_GONE}.md until new-step.md can be stored — it may be "
        "that file, renamed; fix or remove it and sync again"
    )
    assert not [line for line in held.value.warnings if "deletion skipped" in line]
    assert removed.is_ok, removed.is_error and removed.expect_error().message
    assert removed.value.entities_deleted == 1
    assert (gone_after, rows_after) == ((False, None), [])
    assert not [line for line in removed.value.warnings if "deletion held" in line]


async def test_a_file_deleted_beside_a_valid_new_file_is_deleted_in_the_same_sync(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid in (STEP_GONE, STEP_BESIDE):
        (content_root / f"{uid}.md").write_text(_step(uid))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        await reconciler.sync(VaultKind.CONTENT, ADMIN)
        (content_root / f"{STEP_GONE}.md").unlink()
        (content_root / "new-step.md").write_text(_step(STEP_NEW))
        synced = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        stored = {
            uid: await _stored(services, "PathStep", uid, "title")
            for uid in (STEP_GONE, STEP_NEW, STEP_BESIDE)
        }
        gone_rows = (await _kept(services, STEP_GONE, content_root))[1]
    finally:
        await _forget_moved_steps(services)

    assert synced.is_ok, synced.is_error and synced.expect_error().message
    assert synced.value.entities_deleted == 1
    assert stored == {
        STEP_GONE: (False, None),
        STEP_NEW: (True, STEP_NEW),
        STEP_BESIDE: (True, STEP_BESIDE),
    }
    assert gone_rows == []
    assert not [line for line in synced.value.warnings if "deletion" in line]


def _group(uid: str, members: str = "") -> str:
    return f"---\ntype: group\nuid: {uid}\nname: Group {uid}\nowner_uid: {ADMIN}\n{members}---\nBody.\n"


async def test_a_moved_group_whose_edit_is_refused_keeps_its_group_and_members(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    (content_root / "a-group.md").write_text(_group(GROUP_MOVED, "max_members: 30\n"))
    (content_root / "another-group.md").write_text(_group(GROUP_BESIDE))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        async with (
            signed_in_client(skuel_app, ADMIN, MARK),
            signed_in_client(skuel_app, OWNER, MARK),
        ):
            first = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            async with services.neo4j_driver.session() as session:
                await session.run(
                    "MATCH (u:User {uid: $owner}), (g:Group {uid: $group}) "
                    "MERGE (u)-[:MEMBER_OF]->(g)",
                    owner=OWNER,
                    group=GROUP_MOVED,
                )
            (content_root / "a-group.md").unlink()
            (content_root / "renamed-group.md").write_text(
                _group(GROUP_MOVED, 'max_members: "30"\n')
            )
            synced = await reconciler.sync(VaultKind.CONTENT, ADMIN)
            stored = await _stored(services, "Group", GROUP_MOVED, "max_members")
            async with services.neo4j_driver.session() as session:
                members = await (
                    await session.run(
                        "OPTIONAL MATCH (:User)-[m:MEMBER_OF]->(:Group {uid: $group}) "
                        "RETURN count(m) AS n",
                        group=GROUP_MOVED,
                    )
                ).single()
    finally:
        async with services.neo4j_driver.session() as session:
            await session.run(
                "MATCH (n) WHERE (n:Group AND n.uid IN $uids) "
                "OR (n:IngestionMetadata AND n.entity_uid IN $uids) DETACH DELETE n",
                uids=[GROUP_MOVED, GROUP_BESIDE],
            )

    assert first.is_ok, first.is_error and first.expect_error().message
    assert synced.is_ok, synced.is_error and synced.expect_error().message
    assert synced.value.entities_deleted == 0
    assert stored == (True, 30)
    assert members is not None and members["n"] == 1
    [refusal] = _reported(synced.value, "renamed-group.md")
    assert "'max_members' holds '30'" in refusal
    assert [line for line in synced.value.warnings if "deletion skipped" in line] == [
        f"deletion skipped for a-group.md: entity {GROUP_MOVED} is claimed by "
        "renamed-group.md, which this sync refused — fix that file and sync again"
    ]


async def test_an_edge_to_a_refused_step_is_named_missing_and_drawn_once_it_is_fixed(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    source, target = STEP_MOVED, STEP_NEW
    (content_root / "source.md").write_text(
        _step(source, f"estimated_time_minutes: 30\nprerequisite_step_uids: [{target}]\n")
    )
    (content_root / "target.md").write_text(_step(target, 'estimated_time_minutes: "30"\n'))
    reconciler = _reconciler(services, content_root, personal_root, family)

    async def edges() -> int:
        async with services.neo4j_driver.session() as session:
            record = await (
                await session.run(
                    "OPTIONAL MATCH (:PathStep {uid: $source})-[e:REQUIRES_STEP]->"
                    "(:PathStep {uid: $target}) RETURN count(e) AS n",
                    source=source,
                    target=target,
                )
            ).single()
        assert record is not None
        return int(record["n"])

    try:
        refused = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        edges_while_refused = await edges()
        (content_root / "target.md").write_text(_step(target))
        fixed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        edges_once_fixed = await edges()
    finally:
        await _forget_moved_steps(services)

    assert refused.is_ok, refused.is_error and refused.expect_error().message
    assert fixed.is_ok, fixed.is_error and fixed.expect_error().message
    assert (edges_while_refused, edges_once_fixed) == (0, 1)
    assert (
        f"{source}: relationship target '{target}' does not exist — edge not created"
        in refused.value.warnings
    )
    assert not [line for line in fixed.value.warnings if "edge not created" in line]


async def test_an_edge_to_a_stored_step_whose_edit_is_refused_is_drawn_without_a_warning(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    source, target = STEP_MOVED, STEP_NEW
    (content_root / "source.md").write_text(_step(source))
    (content_root / "target.md").write_text(_step(target))
    reconciler = _reconciler(services, content_root, personal_root, family)

    try:
        first = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        (content_root / "source.md").write_text(
            _step(source, f"estimated_time_minutes: 30\nprerequisite_step_uids: [{target}]\n")
        )
        (content_root / "target.md").write_text(_step(target, 'estimated_time_minutes: "45"\n'))
        linked = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        stored = await _stored(services, "PathStep", target, "estimated_time_minutes")
        async with services.neo4j_driver.session() as session:
            record = await (
                await session.run(
                    "OPTIONAL MATCH (:PathStep {uid: $source})-[e:REQUIRES_STEP]->"
                    "(:PathStep {uid: $target}) RETURN count(e) AS n",
                    source=source,
                    target=target,
                )
            ).single()
    finally:
        await _forget_moved_steps(services)

    assert first.is_ok, first.is_error and first.expect_error().message
    assert linked.is_ok, linked.is_error and linked.expect_error().message
    assert record is not None and record["n"] == 1
    assert stored == (True, 30)
    [refusal] = _reported(linked.value, "target.md")
    assert "'estimated_time_minutes' holds '45'" in refusal
    assert not [line for line in linked.value.warnings if "edge not created" in line]


async def _edge_count(
    services: Any,  # boundary: the composed Services container
    cypher: str,
    **params: str,
) -> int:
    async with services.neo4j_driver.session() as session:
        record = await (await session.run(cypher, **params)).single()
    assert record is not None
    return int(record["n"])


async def test_a_step_waiting_on_a_refused_target_still_retracts_an_edge_it_drops(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    source, kept, refused = STEP_MOVED, STEP_BESIDE, STEP_NEW
    (content_root / "source.md").write_text(
        _step(source, f"estimated_time_minutes: 30\nprerequisite_step_uids: [{kept}, {refused}]\n")
    )
    (content_root / "kept.md").write_text(_step(kept))
    (content_root / "refused.md").write_text(_step(refused, 'estimated_time_minutes: "30"\n'))
    reconciler = _reconciler(services, content_root, personal_root, family)
    requires = (
        "OPTIONAL MATCH (:PathStep {uid: $source})-[e:REQUIRES_STEP]->"
        "(:PathStep {uid: $target}) RETURN count(e) AS n"
    )

    try:
        waiting = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        while_refused = (
            await _edge_count(services, requires, source=source, target=kept),
            await _edge_count(services, requires, source=source, target=refused),
        )
        (content_root / "source.md").write_text(
            _step(source, f"estimated_time_minutes: 30\nprerequisite_step_uids: [{refused}]\n")
        )
        (content_root / "refused.md").write_text(_step(refused))
        fixed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        once_fixed = (
            await _edge_count(services, requires, source=source, target=kept),
            await _edge_count(services, requires, source=source, target=refused),
        )
    finally:
        await _forget_moved_steps(services)

    assert waiting.is_ok, waiting.is_error and waiting.expect_error().message
    assert fixed.is_ok, fixed.is_error and fixed.expect_error().message
    assert while_refused == (1, 0)
    assert once_fixed == (0, 1)


async def test_a_map_linking_a_moved_refused_step_keeps_its_edge_and_resolves_once_fixed(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    step, step_map = STEP_MOVED, STEP_GONE

    def _map(link: str) -> str:
        return (
            f"---\nuid: {step_map}\ntype: path_step\ntitle: map\nmoc: true\n"
            f"estimated_time_minutes: 30\npublication_state: published\n---\n\n- [[{link}]]\n"
        )

    (content_root / "a-step.md").write_text(_step(step))
    (content_root / "another-step.md").write_text(_step(STEP_BESIDE))
    (content_root / "map.md").write_text(_map("a-step"))
    reconciler = _reconciler(services, content_root, personal_root, family)
    organizes = (
        "OPTIONAL MATCH (:Entity {uid: $map})-[e:ORGANIZES]->(:Entity {uid: $step}) "
        "RETURN count(e) AS n"
    )

    try:
        first = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        linked = await _edge_count(services, organizes, map=step_map, step=step)
        (content_root / "a-step.md").unlink()
        (content_root / "renamed-step.md").write_text(_step(step, 'estimated_time_minutes: "30"\n'))
        (content_root / "map.md").write_text(_map("renamed-step"))
        refused = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        while_refused = await _edge_count(services, organizes, map=step_map, step=step)
        (content_root / "renamed-step.md").write_text(_step(step))
        fixed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        once_fixed = await _edge_count(services, organizes, map=step_map, step=step)
    finally:
        await _forget_moved_steps(services)

    assert first.is_ok, first.is_error and first.expect_error().message
    assert refused.is_ok, refused.is_error and refused.expect_error().message
    assert fixed.is_ok, fixed.is_error and fixed.expect_error().message
    assert (linked, while_refused, once_fixed) == (1, 1, 1)
    assert not [line for line in fixed.value.warnings if "does not resolve" in line]


async def test_a_map_linking_a_new_refused_step_draws_its_edge_once_fixed(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    step, step_map = STEP_NEW, STEP_GONE
    (content_root / "new-step.md").write_text(_step(step, 'estimated_time_minutes: "30"\n'))
    (content_root / "map.md").write_text(
        f"---\nuid: {step_map}\ntype: path_step\ntitle: map\nmoc: true\n"
        "estimated_time_minutes: 30\npublication_state: published\n---\n\n- [[new-step]]\n"
    )
    reconciler = _reconciler(services, content_root, personal_root, family)
    organizes = (
        "OPTIONAL MATCH (:Entity {uid: $map})-[e:ORGANIZES]->(:Entity {uid: $step}) "
        "RETURN count(e) AS n"
    )

    try:
        refused = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        while_refused = await _edge_count(services, organizes, map=step_map, step=step)
        (content_root / "new-step.md").write_text(_step(step))
        fixed = await reconciler.sync(VaultKind.CONTENT, ADMIN)
        once_fixed = await _edge_count(services, organizes, map=step_map, step=step)
    finally:
        await _forget_moved_steps(services)

    assert refused.is_ok, refused.is_error and refused.expect_error().message
    assert fixed.is_ok, fixed.is_error and fixed.expect_error().message
    assert (while_refused, once_fixed) == (0, 1)
