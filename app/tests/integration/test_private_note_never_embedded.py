"""A note marked ``private: true`` while its embed requests wait is never sent or stored.

A private note holds no vector and its text is not sent to the embedding provider
(canon P3). A note's requests are queued when it syncs and hold its text; marking it
private on a later sync, before the worker drains, must still keep its text from the
provider. Driven through the production personal-vault loop over the testcontainer
(``VaultReconciler`` -> ``ingest_directory`` -> ``UserEntryService.create_entry`` ->
``UserEntryBackend.upsert``, the ingest chunk step and ``Neo4jContentAdapter``), with
the embedding worker subscribed to the same bus and drained after (the script-mode
run). The only stand-in is the inference client behind ``EmbeddingClientOperations``,
which records each text it is sent.

- The worker reads which notes are private before it sends any text: the note
  marked private has neither its entity text nor its chunk texts sent, and holds no
  vector; the ordinary note in the same pass is sent and stored (the control).
- A note deleted before the drain is read as withheld: one marked private and then
  deleted sends nothing, and so does one deleted without being marked (no node could
  hold its vector). A deleted Task, which the worker does not ask about, is sent and
  not stored, as before.
- A chunk request that names no parent label is read by its node: an existing parent
  that is not a note is sent and stored.
- The store refuses a private note whoever calls it: nothing is written, and the
  failure names the rule; the same call on an ordinary note stores its vector.
- A store racing the re-sync that marks the note private never leaves a vector on it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from adapters.infrastructure.event_bus import InMemoryEventBus
from adapters.persistence.neo4j.neo4j_content_adapter import Neo4jContentAdapter
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.vault.filesystem_adapter import FilesystemVaultAdapter
from core.constants import EmbeddingGeometry
from core.events import ChunkEmbeddingRequested, TaskEmbeddingRequested
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.pipeline import Pipeline
from core.models.user.user import User, UserPreferences
from core.models.user_entry.user_entry_request import UserEntryCreateRequest
from core.ports.embeddings_protocols import PRIVATE_NOTE_REFUSAL
from core.services.background.embedding_worker import EmbeddingBackgroundWorker
from core.services.embeddings_service import EmbeddingsService
from core.services.entity_chunking_service import EntityChunkingService
from core.services.ingestion.config import build_sync_allowlist
from core.services.sharing.unified_sharing_service import UnifiedSharingService
from core.services.user_entry.user_entry_service import UserEntryService
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from neo4j import AsyncDriver

    from core.services.tasks.tasks_core_service import TasksCoreService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

OWNER = seed_user_uid("private_never_embedded")
DIM = EmbeddingGeometry.DIMENSION
VECTOR = [1.0] + [0.0] * (DIM - 1)

# Every text the note puts in a request carries its mark, so a send is found by the mark.
PRIVATE_MARK = "zzprivatenotemark"
ORDINARY_MARK = "zzordinarynotemark"


def _body(mark: str) -> str:
    return (
        f"# Notes\n\n{mark} The first section holds enough words to be a chunk of its own.\n\n"
        f"## More\n\n{mark} The second section is another chunk.\n"
    )


def _note(title: str, mark: str, *, private: bool = False) -> str:
    lines = ["---", "type: user_entry", "pipeline: knowledge", f"title: {title}"]
    if private:
        lines.append("private: true")
    return "\n".join([*lines, "---", "", _body(mark)])


class _RecordingModel:
    """The inference client: records each text it is sent, answers one fixed vector."""

    model = "text-embedding-3-small"
    dimension = DIM
    max_input_chars = 20000

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def embed(self, text: str) -> Result[list[float]]:
        self.sent.append(text)
        return Result.ok(VECTOR)

    def sends_of(self, mark: str) -> list[str]:
        return [text for text in self.sent if mark in text]


class _DriverConnection:
    """The ``execute_query -> list[Record]`` shape ``Neo4jContentAdapter`` reads."""

    def __init__(self, driver: AsyncDriver) -> None:
        self.driver = driver

    # boundary: Cypher parameters and driver records, as Neo4jContentAdapter passes them
    async def execute_query(self, query: str, params: dict[str, Any] | None = None) -> list[Any]:
        async with self.driver.session() as session:
            result = await session.run(query, params or {})
            return [record async for record in result]


@dataclass
class Rig:
    driver: AsyncDriver
    vault: Path
    reconciler: VaultReconciler
    worker: EmbeddingBackgroundWorker
    model: _RecordingModel
    embeddings: EmbeddingsService
    bus: InMemoryEventBus
    content_adapter: Neo4jContentAdapter

    async def sync(self) -> None:
        result = await self.reconciler.sync(VaultKind.PERSONAL, OWNER)
        assert result.is_ok, result
        assert not result.value.errors, result.value.errors

    def write(self, name: str, text: str) -> None:
        (self.vault / "knowledge" / name).write_text(text)

    # boundary: one driver record — a uid, two flags and two counts
    async def note(self, title: str) -> dict[str, Any]:
        """The note's uid, ``private``, whether it holds a vector, and its chunks."""
        async with self.driver.session() as session:
            record = await (
                await session.run(
                    """
                    MATCH (n:UserEntry {title: $title, user_uid: $owner})
                    OPTIONAL MATCH (n)-[:HAS_CONTENT]->(:Content)-[:HAS_CHUNK]->(c:ContentChunk)
                    RETURN n.uid AS uid, coalesce(n.private, false) AS private,
                           n.embedding IS NOT NULL AS has_vector,
                           count(c) AS chunks, count(c.embedding) AS chunk_vectors
                    """,
                    title=title,
                    owner=OWNER,
                )
            ).single()
        assert record is not None, title
        return dict(record)


@pytest_asyncio.fixture
async def rig(
    neo4j_driver: AsyncDriver, clean_neo4j: object, tasks_service: TasksCoreService, tmp_path: Path
) -> AsyncIterator[Rig]:
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=OWNER)
    backends = build_production_backends(neo4j_driver)
    bus = InMemoryEventBus()
    model = _RecordingModel()
    embeddings = EmbeddingsService(backends["embeddings_backend"], embedding_client=model)
    content_adapter = Neo4jContentAdapter(_DriverConnection(neo4j_driver))
    worker = EmbeddingBackgroundWorker(
        event_bus=bus, embeddings_service=embeddings, content_adapter=content_adapter
    )
    worker.subscribe()

    vault = tmp_path / "vault"
    (vault / "knowledge").mkdir(parents=True)
    content_root = tmp_path / "content"  # distinct, so the doorway-folder wall applies
    content_root.mkdir()
    entries = UserEntryService(
        backend=backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=backends["sharing_backend"]),
        event_bus=bus,
    )
    owner = User(uid=OWNER, title=OWNER, preferences=UserPreferences(vault_write_consent=True))
    user_service = Mock()
    user_service.get_user = AsyncMock(return_value=Result.ok(owner))
    user_service.get_user_zone = AsyncMock(return_value=Result.ok(owner.zone()))
    ingestion = build_ingestion_service(
        driver=neo4j_driver,
        default_user_uid=OWNER,
        ingestion_backend=build_production_backends(neo4j_driver, Neo4jQueryExecutor(neo4j_driver))[
            "ingestion_backend"
        ],
        user_entry_service=entries,
        chunking_service=EntityChunkingService(),
        content_adapter=content_adapter,
        event_bus=bus,
        embeddings_enabled=True,
    )
    allowlist = build_sync_allowlist(vault, content_root=content_root)
    registry = VaultRegistry(
        content=None,
        personal=VaultDescriptor(
            kind=VaultKind.PERSONAL,
            root=vault,
            owner_uid=OWNER,
            allowlist=allowlist,
            bridge=FilesystemVaultAdapter(allowed_root=vault),
            supports_task_round_trip=True,
        ),
    )
    ingestion.vault_registry = registry
    ingestion.sync_allowlist = allowlist
    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=entries,
        tasks_service=tasks_service,
        user_service=user_service,
    )
    yield Rig(
        driver=neo4j_driver,
        vault=vault,
        reconciler=reconciler,
        worker=worker,
        model=model,
        embeddings=embeddings,
        bus=bus,
        content_adapter=content_adapter,
    )
    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (:User {uid: $uid})-[:OWNS]->(n) "
            "OPTIONAL MATCH (n)-[:HAS_CONTENT]->(c:Content) "
            "OPTIONAL MATCH (c)-[:HAS_CHUNK]->(chunk:ContentChunk) "
            "DETACH DELETE chunk, c, n",
            uid=OWNER,
        )


async def test_a_note_marked_private_while_its_requests_wait_is_neither_sent_nor_stored(
    rig: Rig,
) -> None:
    rig.write("ordinary.md", _note("Ordinary note", ORDINARY_MARK))
    rig.write("turns-private.md", _note("Turns private", PRIVATE_MARK))
    await rig.sync()
    # The instrument: both notes' entity and chunk requests are waiting.
    assert len(rig.worker._pending_requests) == 2
    assert len(rig.worker._pending_chunk_requests) == 2
    assert (await rig.note("Turns private"))["chunks"] > 0

    rig.write("turns-private.md", _note("Turns private", PRIVATE_MARK, private=True))
    await rig.sync()
    flipped = await rig.note("Turns private")
    assert flipped["private"] is True
    assert flipped["chunks"] == 0  # the re-sync took its chunks away

    await rig.worker.drain()

    # The control: the ordinary note's entity text and each of its chunks were sent
    # and stored, in the same pass.
    ordinary = await rig.note("Ordinary note")
    assert ordinary["has_vector"] is True
    assert ordinary["chunks"] > 0
    assert ordinary["chunk_vectors"] == ordinary["chunks"]
    assert len(rig.model.sends_of(ORDINARY_MARK)) == 1 + ordinary["chunks"]
    # The rule: nothing of the private note reached the provider, and it holds no vector.
    assert rig.model.sends_of(PRIVATE_MARK) == []
    after = await rig.note("Turns private")
    assert after["has_vector"] is False
    assert after["chunks"] == 0
    # Dropped, not retried: the queues are empty and nothing was given up on.
    assert rig.worker._pending_requests == []
    assert rig.worker._pending_chunk_requests == []
    assert rig.worker.get_metrics()["total_dropped"] == 0


DELETED_MARK = "zzdeletednotemark"
TASK_MARK = "zzdeletedtaskmark"
GONE_TASK = "task.private-never-embedded-gone"


async def _drain_after_deletions(rig: Rig) -> None:
    """Three notes and a task queued; one note marked private and then deleted, one deleted
    unmarked, the task deleted; then the drain. Once a node is gone the worker cannot ask
    whether the note was marked private, and nothing could hold its vector."""
    rig.write("ordinary.md", _note("Ordinary note", ORDINARY_MARK))
    rig.write("private-then-deleted.md", _note("Private then deleted", PRIVATE_MARK))
    rig.write("deleted.md", _note("Deleted note", DELETED_MARK))
    await rig.sync()
    async with rig.driver.session() as session:
        await session.run(
            "MERGE (t:Entity:Task {uid: $uid}) ON CREATE SET t.created_at = datetime(), t.updated_at = datetime() SET t.title = 'Gone task', "
            "t.entity_type = 'task', t.user_uid = $owner",
            uid=GONE_TASK,
            owner=OWNER,
        )
    await rig.bus.publish_async(
        TaskEmbeddingRequested(
            entity_uid=GONE_TASK,
            entity_type=EntityType.TASK.value,
            embedding_text=f"{TASK_MARK} water the plants",
            requested_at=datetime.now(),
        )
    )
    rig.write("private-then-deleted.md", _note("Private then deleted", PRIVATE_MARK, private=True))
    await rig.sync()
    (rig.vault / "knowledge" / "private-then-deleted.md").unlink()
    (rig.vault / "knowledge" / "deleted.md").unlink()
    await rig.sync()
    async with rig.driver.session() as session:
        await session.run("MATCH (t:Task {uid: $uid}) DETACH DELETE t", uid=GONE_TASK)
        left = await (
            await session.run(
                "MATCH (n:UserEntry {user_uid: $owner}) RETURN collect(n.title) AS titles",
                owner=OWNER,
            )
        ).single()
    # The instrument: both notes are gone and every request is still waiting.
    assert left is not None and left["titles"] == ["Ordinary note"]
    assert len(rig.worker._pending_requests) == 4
    assert len(rig.worker._pending_chunk_requests) == 3

    await rig.worker.drain()


async def test_a_note_marked_private_then_deleted_while_its_requests_wait_sends_nothing(
    rig: Rig,
) -> None:
    await _drain_after_deletions(rig)

    assert rig.model.sends_of(PRIVATE_MARK) == []


async def test_a_note_deleted_while_its_requests_wait_sends_nothing(rig: Rig) -> None:
    """Unmarked, but gone: no node could hold its vector, and the worker cannot tell."""
    await _drain_after_deletions(rig)

    assert rig.model.sends_of(DELETED_MARK) == []


async def test_the_ordinary_note_beside_the_deleted_ones_is_sent_and_stored(rig: Rig) -> None:
    await _drain_after_deletions(rig)

    ordinary = await rig.note("Ordinary note")
    assert ordinary["has_vector"] is True
    assert ordinary["chunk_vectors"] == ordinary["chunks"] > 0
    assert len(rig.model.sends_of(ORDINARY_MARK)) == 1 + ordinary["chunks"]


async def test_a_deleted_tasks_request_is_sent_once_and_not_stored(rig: Rig) -> None:
    """A Task is not a note and is not asked about: its text is sent once, its store finds
    no node, and it is not retried."""
    await _drain_after_deletions(rig)

    assert len(rig.model.sends_of(TASK_MARK)) == 1
    assert rig.worker._pending_requests == []
    async with rig.driver.session() as session:
        record = await (
            await session.run("MATCH (t {uid: $uid}) RETURN count(t) AS n", uid=GONE_TASK)
        ).single()
    assert record is not None and record["n"] == 0


STEP_MARK = "zzunlabelledparentmark"
LABELLESS_KU = "ku.private-never-embedded.unlabelled-parent"


async def test_a_chunk_request_naming_no_parent_label_is_read_by_its_node(rig: Rig) -> None:
    """A chunk request whose parent label the publisher did not know is asked about by
    uid: a parent that exists and is not a note (here a Ku) is sent and stored; a uid
    that names no node is dropped."""
    async with rig.driver.session() as session:
        await session.run(
            "MERGE (k:Entity:Ku {uid: $uid}) ON CREATE SET k.created_at = datetime(), k.updated_at = datetime() SET k.title = 'Unlabelled parent', "
            "k.entity_type = 'ku', k.publication_state = 'published'",
            uid=LABELLESS_KU,
        )
    body = (
        f"# Step\n\n{STEP_MARK} The first part of the lesson.\n\n## More\n\n{STEP_MARK} The rest.\n"
    )
    content, _ = EntityChunkingService().process_content_for_ingestion(LABELLESS_KU, body).value
    assert await rig.content_adapter.store_content_with_chunks(LABELLESS_KU, content)
    for parent in (LABELLESS_KU, "ku.private-never-embedded.no-such-node"):
        await rig.bus.publish_async(
            ChunkEmbeddingRequested(
                parent_uid=parent,
                chunk_uids=tuple(f"{parent}-{c.chunk_id}" for c in content.chunks)
                if parent != LABELLESS_KU
                else tuple(c.chunk_id for c in content.chunks),
                chunk_texts=tuple(
                    c.context_window.replace(STEP_MARK, DELETED_MARK)
                    if parent != LABELLESS_KU
                    else c.context_window
                    for c in content.chunks
                ),
                requested_at=datetime.now(),
                parent_label=None,
            )
        )

    await rig.worker.drain()

    assert len(rig.model.sends_of(STEP_MARK)) == len(content.chunks)
    assert rig.model.sends_of(DELETED_MARK) == []
    async with rig.driver.session() as session:
        record = await (
            await session.run(
                "MATCH (:Ku {uid: $uid})-[:HAS_CONTENT]->(:Content)-[:HAS_CHUNK]->(c) "
                "RETURN count(c) AS chunks, count(c.embedding) AS vectors",
                uid=LABELLESS_KU,
            )
        ).single()
        await session.run(
            "MATCH (k:Ku {uid: $uid}) OPTIONAL MATCH (k)-[:HAS_CONTENT]->(c:Content) "
            "OPTIONAL MATCH (c)-[:HAS_CHUNK]->(ch) DETACH DELETE ch, c, k",
            uid=LABELLESS_KU,
        )
    assert record is not None and record["vectors"] == record["chunks"] == len(content.chunks)


async def test_the_store_refuses_a_private_note_whoever_calls_it(rig: Rig) -> None:
    rig.write("ordinary.md", _note("Ordinary note", ORDINARY_MARK))
    rig.write("private.md", _note("Private note", PRIVATE_MARK, private=True))
    await rig.sync()
    private_uid = (await rig.note("Private note"))["uid"]
    ordinary_uid = (await rig.note("Ordinary note"))["uid"]
    backend = build_production_backends(rig.driver)["embeddings_backend"]

    refused = await backend.store_embedding_metadata(
        NeoLabel.USER_ENTRY, private_uid, VECTOR, "v3", "text-embedding-3-small", "a-hash"
    )
    through_the_service = await rig.embeddings.store_embedding_with_metadata(
        uid=private_uid, label=NeoLabel.USER_ENTRY.value, embedding=VECTOR, text="a text"
    )
    # The control: the same calls store an ordinary note's vector.
    stored = await backend.store_embedding_metadata(
        NeoLabel.USER_ENTRY, ordinary_uid, VECTOR, "v3", "text-embedding-3-small", "a-hash"
    )

    assert stored.is_ok and stored.value, stored
    assert (await rig.note("Ordinary note"))["has_vector"] is True
    for result in (refused, through_the_service):
        error = result.expect_error()
        assert error.category is ErrorCategory.BUSINESS
        assert error.details["rule"] == PRIVATE_NOTE_REFUSAL
    async with rig.driver.session() as session:
        record = await (
            await session.run(
                "MATCH (n:UserEntry {uid: $uid}) RETURN keys(n) AS keys", uid=private_uid
            )
        ).single()
    assert record is not None
    written = sorted(key for key in record["keys"] if key.startswith("embedding") or "lock" in key)
    assert written == [], f"the refused store wrote {written}"


RACE_TRIALS = 60


async def test_a_store_racing_the_flip_never_leaves_a_vector_on_a_private_note(
    neo4j_driver: AsyncDriver, clean_neo4j: object
) -> None:
    """The store and the re-sync that marks the note private, at once, on one note.

    Either the flip lands first and the store refuses, or the store lands first and the
    flip removes its vector: the store takes the note's write-lock before it reads
    ``private``. Neither side may fail (on this test's raw driver a deadlock answers as
    an error).
    """
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=OWNER)
    backends = build_production_backends(neo4j_driver)
    store = backends["embeddings_backend"]
    entries = UserEntryService(
        backend=backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=backends["sharing_backend"]),
    )

    def _request(uid: str, *, private: bool) -> UserEntryCreateRequest:
        return UserEntryCreateRequest(
            uid=uid,
            title=f"Race {uid}",
            content=f"{PRIVATE_MARK} stored and marked private at once",
            pipeline=Pipeline.KNOWLEDGE,
            private=private,
        )

    left_with_a_vector: list[str] = []
    for i in range(RACE_TRIALS):
        uid = f"ue.private-race-{i:02d}"
        made = await entries.create_entry(request=_request(uid, private=False), user_uid=OWNER)
        assert made.is_ok, made
        stored, flipped = await asyncio.gather(
            store.store_embedding_metadata(
                NeoLabel.USER_ENTRY, uid, VECTOR, "v3", "text-embedding-3-small", "a-hash"
            ),
            entries.create_entry(request=_request(uid, private=True), user_uid=OWNER),
        )
        assert flipped.is_ok, flipped
        assert stored.is_ok or stored.expect_error().details["rule"] == PRIVATE_NOTE_REFUSAL
        async with neo4j_driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (n:UserEntry {uid: $uid}) "
                    "RETURN coalesce(n.private, false) AS private, n.embedding IS NOT NULL AS v",
                    uid=uid,
                )
            ).single()
        assert record is not None and record["private"] is True
        if record["v"]:
            left_with_a_vector.append(uid)

    assert left_with_a_vector == []
