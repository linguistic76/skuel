"""A vault file holding a scalar of another kind is refused, the file alone, naming the field.

YAML reads a quoted number as text: ``progress_percentage: "40"`` is the string ``'40'``.
The write reads each field by the read's own rule, so a goal file holding it and a step
file holding ``estimated_time_minutes: "30"`` are each refused with the field and the
value, and the files beside them are stored. So is a task file whose ``tags`` mix a
number with text (``[2024, work]``), which Neo4j cannot store as one list: the file is
refused, not its whole batch. The syncs run through ``VaultReconciler``
over temp vaults and the bootstrapped app's graph; the owner's rich context is built
after, by the app's own builder.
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
