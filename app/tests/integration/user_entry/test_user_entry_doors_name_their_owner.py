"""Every door that writes a UserEntry names its one owner in ``user_uid``
======================================================================

A UserEntry carries its owner twice: the ``OWNS`` edge from its user, and ``user_uid``
(ADR-086 § The invariant). The review queue's supersede rule (``SUPERSEDED_COPY``) finds a
student's other copies by ``user_uid`` and then holds each to his ``OWNS`` edge, so it reads
right only where the two name one user. Three statements write a UserEntry, reached by four
doors, each driven here as production drives it:

- the create (``UserEntryService.create_entry`` with no exercise, the CRUD create);
- the turn-in (``create_entry`` naming an exercise: ``create_with_exercise_link``);
- the vault upsert (``ingest_user_entry``, the single-file door a sync calls; a second sync
  of the same note upserts it in place);
- the directory ingest, end to end (``UnifiedIngestionService.ingest_directory`` over a
  personal vault, which routes each ``user_entry`` file through the single-file door).

After each write (a door's first and second alike, so a second cannot repair the first), every
UserEntry in the graph has exactly one ``OWNS`` owner, and ``user_uid`` names that owner, the
user the door wrote for.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from core.models.enums.pipeline import Pipeline
from core.models.type_hints import UserUID
from core.models.user_entry.user_entry_request import UserEntryCreateRequest
from core.ports.vault_bridge_protocol import VaultBridgePort
from core.services.ingestion.config import build_sync_allowlist
from core.services.ingestion.user_entry_ingestion import ingest_user_entry
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.services.user_entry.user_entry_service import UserEntryService

STUDENT = UserUID(seed_user_uid("doors_owner_student"))
TEACHER = seed_user_uid("doors_owner_teacher")
OTHER = seed_user_uid("doors_owner_other")


async def _owners(driver: AsyncDriver) -> list[tuple[str, str | None, list[str]]]:
    """Every UserEntry in the graph: its uid, its ``user_uid`` and the users that ``OWNS`` it."""
    async with driver.session() as session:
        result = await session.run(
            """
            MATCH (e:Entity:UserEntry)
            OPTIONAL MATCH (owner)-[:OWNS]->(e)
            WITH e, collect(owner.uid) AS owners
            RETURN e.uid AS uid, e.user_uid AS user_uid, owners
            ORDER BY uid
            """
        )
        return [(row["uid"], row["user_uid"], sorted(row["owners"])) async for row in result]


async def _assert_each_names_its_owner(driver: AsyncDriver, written: int) -> None:
    rows = await _owners(driver)
    assert len(rows) == written, rows
    for uid, user_uid, owners in rows:
        assert owners == [STUDENT], (uid, owners)
        assert user_uid == STUDENT, (uid, user_uid)


@pytest.fixture
async def users(clean_neo4j, seed_user) -> None:
    for uid in (STUDENT, TEACHER, OTHER):
        await seed_user(uid)


async def test_the_create(users, user_entry_service: UserEntryService, neo4j_driver) -> None:
    created = await user_entry_service.create_entry(
        request=UserEntryCreateRequest(title="A note", pipeline=Pipeline.NONE),
        user_uid=STUDENT,
    )
    assert created.is_ok, created.expect_error()

    await _assert_each_names_its_owner(neo4j_driver, written=1)


async def test_the_turn_in(
    users, user_entry_service: UserEntryService, neo4j_driver, seed_exercise
) -> None:
    exercise = await seed_exercise("ex.doors-owner", teacher_uid=TEACHER, learner_uids=(STUDENT,))
    for written, title in enumerate(("First hand-in", "Second hand-in"), start=1):
        handed = await user_entry_service.create_entry(
            request=UserEntryCreateRequest(
                title=title, pipeline=Pipeline.TEACHER_REVIEW, fulfills_exercise_uid=exercise
            ),
            user_uid=STUDENT,
        )
        assert handed.is_ok, handed.expect_error()
        await _assert_each_names_its_owner(neo4j_driver, written=written)


async def test_the_vault_upsert(users, user_entry_service: UserEntryService, neo4j_driver) -> None:
    note = Path("/vault/doors-owner/reading.md")
    data = {"pipeline": "knowledge", "title": "Reading", "status": "in process"}
    first = await ingest_user_entry(
        data={**data, "content": "first words"},
        file_path=note,
        user_uid=STUDENT,
        user_entry_service=user_entry_service,
    )
    assert first.is_ok, first
    await _assert_each_names_its_owner(neo4j_driver, written=1)
    again = await ingest_user_entry(
        data={**data, "content": "second words"},
        file_path=note,
        user_uid=STUDENT,
        user_entry_service=user_entry_service,
        prior_uid=str(first.value["uid"]),
    )
    assert again.is_ok, again
    assert again.value["uid"] == first.value["uid"], (first.value, again.value)

    await _assert_each_names_its_owner(neo4j_driver, written=1)


async def test_the_directory_ingest(
    users, user_entry_service: UserEntryService, neo4j_driver, tmp_path: Path
) -> None:
    root = tmp_path / "personal"
    content_root = tmp_path / "content"
    for folder in (root, content_root):
        folder.mkdir()

    def personal(owner: UserUID, vault: Path) -> VaultDescriptor:
        return VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=vault,
            owner_uid=owner,
            allowlist=build_sync_allowlist(vault, content_root=content_root),
            bridge=cast("VaultBridgePort", object()),
            supports_task_round_trip=False,
        )

    registry = VaultRegistry(
        content=VaultDescriptor(
            kind=VaultKind.CONTENT,
            root=content_root,
            owner_uid=UserUID(OTHER),
            allowlist=build_sync_allowlist(content_root, content_root=content_root),
            bridge=cast("VaultBridgePort", object()),
            supports_task_round_trip=False,
        ),
        personal=personal(STUDENT, root),
        user_vaults_root=tmp_path / "user_vaults",
        personal_descriptor_factory=personal,
    )
    service = build_ingestion_service(
        driver=neo4j_driver,
        default_user_uid=UserUID(OTHER),
        ingestion_backend=build_production_backends(neo4j_driver)["ingestion_backend"],
        user_entry_service=user_entry_service,
    )
    service.vault_registry = registry
    service.sync_allowlist = registry.resolve(VaultKind.PERSONAL, STUDENT).value.allowlist
    note = root / "knowledge" / "reading.md"
    note.parent.mkdir()
    for words in ("first words", "second words"):
        note.write_text(
            f"---\ntype: user_entry\npipeline: knowledge\ntitle: Reading\n---\n\n{words}\n"
        )
        synced = await service.ingest_directory(root, ingestion_mode="smart", user_uid=STUDENT)
        assert synced.is_ok, synced
        assert not synced.value.errors, synced.value.errors
        await _assert_each_names_its_owner(neo4j_driver, written=1)
