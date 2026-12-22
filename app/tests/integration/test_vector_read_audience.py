"""
An index read answers its reader's rows, over real Task, Goal and Entity indexes
================================================================================

A vector or fulltext index is per label and answers the nodes that match whoever owns
them; the Task, Goal and Entity indexes hold every user's activities. Each index read
through ``Neo4jVectorSearchService`` — the vector door
(``VectorSearchBackend.query_vector_index``), its fulltext twin
(``query_fulltext_index``) and the anchor of a similar-to-this-node read
(``get_node_embedding``) — is scoped to its reader by the label's audience
(``IndexReadAudience``). Measured here with two users:

- user B owns the nearest rows in every index — twelve tasks (more than the reads'
  ``LIMIT``), a goal, an entry — and user A three tasks and a goal further off;
- every walled read, called by A, answers A's own rows and none of B's; the same
  call by B answers B's rows (the control: the index is populated and answers);
- an owner-only read with no reader is refused;
- the whole-corpus Entity index answers published shared content to anyone, and a
  user's own rows to that user alone;
- A's rows are found though B's are nearer and more numerous than ``LIMIT``: the
  vector index answers its nearest nodes before the reader filter, so the read widens
  its candidate pool; the fulltext procedure answers every match, so its one pass
  filters all of them before ``LIMIT``;
- an anchor the reader may not read answers exactly as a uid that names nothing;
- a chunk label is refused at the entity door, though its index answers the chunk;
- a user-owned row is read as its owner's: a ``private: true`` note holding a vector is
  withheld from its owner too (the owner's search, the ``UserEntry`` read, still answers it);
- an addressed row is read by its owner and its addressee: a RevisedExercise answers the
  teacher who owns it and the student it is addressed to (``student_uid``), not a stranger,
  whatever its share links say.

The query embedding is e0 for every text; each node's vector sets its distance.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from adapters.persistence.neo4j.neo4j_schema_manager import Neo4jSchemaManager
from core.config.unified_config import VectorSearchConfig
from core.constants import EmbeddingGeometry
from core.models.enums.neo_labels import NeoLabel
from core.models.type_hints import UserUID
from core.ports.query_types import IndexHit
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.utils.result_simplified import ErrorCategory, Result
from tests.fixtures.llm_doubles import embeddings_double
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

READER = seed_user_uid("vra_reader")
OWNER = seed_user_uid("vra_owner")
LIMIT = 5
DIM = EmbeddingGeometry.DIMENSION


def _vector(second: float) -> list[float]:
    vector = [0.0] * DIM
    vector[0], vector[1] = 1.0, second
    return vector


QUERY = _vector(0.0)

# uid, labels, entity_type, owner, publication_state, distance from the query.
# B's rows are the nearest in every index that holds them.
SEEDS: list[tuple[str, str, str, UserUID | None, str | None, float]] = [
    *[(f"task.vra.owner-{i:02d}", "Task", "task", OWNER, None, 0.01 * (i + 1)) for i in range(12)],
    ("goal.vra.owner", "Goal", "goal", OWNER, None, 0.01),
    ("ue.vra.owner", "UserEntry", "user_entry", OWNER, None, 0.005),
    *[(f"task.vra.reader-{i}", "Task", "task", READER, None, 0.5 + 0.05 * i) for i in range(3)],
    ("goal.vra.reader", "Goal", "goal", READER, None, 0.5),
    ("ku.vra.published", "Ku", "ku", None, "published", 0.6),
    ("ku.vra.draft", "Ku", "ku", None, "draft", 0.02),
]
OWNED_BY = {
    owner: {uid for uid, _, _, who, _, _ in SEEDS if who == owner} for owner in (READER, OWNER)
}


def _title(uid: str, owner: UserUID | None) -> str:
    """Every title matches the fulltext query ``plans``; B's match it three times."""
    return ("plans plans plans " if owner == OWNER else "plans ") + uid


@pytest_asyncio.fixture
async def seeded(neo4j_driver: AsyncDriver, clean_neo4j: None) -> AsyncIterator[None]:
    synced = await Neo4jSchemaManager(neo4j_driver).sync_fulltext_indexes()
    assert synced.is_ok, synced
    async with neo4j_driver.session() as session:
        for label in ("Task", "Goal", "Entity", "Ku"):
            await session.run(
                f"""
                CREATE VECTOR INDEX {label.lower()}_embedding_idx IF NOT EXISTS
                FOR (n:{label}) ON (n.embedding)
                OPTIONS {{indexConfig: {{
                    `vector.dimensions`: {DIM},
                    `vector.similarity_function`: 'cosine'
                }}}}
                """
            )
        await session.run(
            "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
            users=[READER, OWNER],
        )
        for uid, label, entity_type, owner, state, distance in SEEDS:
            # The writer's shape: label, entity_type, and an owner as both the
            # ``user_uid`` property and the ``:OWNS`` edge.
            await session.run(
                f"""
                CREATE (n:Entity:{label} {{uid: $uid, created_at: datetime(), updated_at: datetime()}})
                SET n.title = $title, n.entity_type = $entity_type, n.status = 'active',
                    n.embedding = $embedding
                FOREACH (_ IN CASE WHEN $owner IS NULL THEN [] ELSE [1] END |
                    SET n.user_uid = $owner)
                FOREACH (_ IN CASE WHEN $state IS NULL THEN [] ELSE [1] END |
                    SET n.publication_state = $state)
                WITH n
                OPTIONAL MATCH (u:User {{uid: $owner}})
                FOREACH (_ IN CASE WHEN u IS NULL THEN [] ELSE [1] END | MERGE (u)-[:OWNS]->(n))
                """,
                uid=uid,
                title=_title(uid, owner),
                entity_type=entity_type,
                owner=owner,
                state=state,
                embedding=_vector(distance),
            )
        await session.run("CALL db.awaitIndexes(120)")
    yield
    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (u:User) WHERE u.uid IN $users DETACH DELETE u", users=[READER, OWNER]
        )


def _service(driver: AsyncDriver) -> Neo4jVectorSearchService:
    return Neo4jVectorSearchService(
        backend=build_production_backends(driver)["vector_search_backend"],
        embeddings_service=embeddings_double(AsyncMock(return_value=Result.ok(QUERY))),
        config=VectorSearchConfig(),
    )


def _uids(result: Hits) -> set[str]:
    assert result.is_ok, result
    return {hit.entity.uid for hit in result.value}


#: The service's hits — each holding the node's model and its score
Hits = Result[list[IndexHit]]
Read = Callable[[Neo4jVectorSearchService, str, UserUID], Awaitable[Hits]]


async def _by_vector(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    return await vs.find_similar_by_vector(label, QUERY, limit=LIMIT, viewer_uid=reader)


async def _by_text(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    return await vs.find_similar_by_text(label, "plans", limit=LIMIT, viewer_uid=reader)


async def _semantic(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    return await vs.semantic_enhanced_search(label, "plans", limit=LIMIT, viewer_uid=reader)


async def _semantic_in_context(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    context = sorted(OWNED_BY[reader])[:1]
    return await vs.semantic_enhanced_search(
        label, "plans", context_uids=context, limit=LIMIT, viewer_uid=reader
    )


async def _learning_aware(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    return await vs.learning_aware_search(label, "plans", user_uid=reader, limit=LIMIT)


async def _with_metrics(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    result, _ = await vs.find_similar_by_text_with_metrics(
        label, "plans", limit=LIMIT, viewer_uid=reader
    )
    return result


async def _cross_domain(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    result = await vs.find_cross_domain_similar(
        QUERY, [label], limit_per_label=LIMIT, viewer_uid=reader
    )
    if result.is_error:
        return Result.fail(result)
    return Result.ok(result.value[label])


async def _similar_to_own_node(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    anchor = next(uid for uid in sorted(OWNED_BY[reader]) if uid.startswith(label.lower()))
    return await vs.find_similar_to_node(
        label, anchor, limit=LIMIT, exclude_self=False, viewer_uid=reader
    )


async def _hybrid(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    result = await vs.hybrid_search(
        label, "plans", limit=LIMIT, min_rrf_score=0.0, viewer_uid=reader
    )
    if result.is_error:
        return Result.fail(result)
    return Result.ok([IndexHit(entity=hit.entity, score=hit.score) for hit in result.value])


async def _fulltext(vs: Neo4jVectorSearchService, label: str, reader: UserUID) -> Hits:
    return await vs._fulltext_search(label, "plans", limit=LIMIT, viewer_uid=reader)


WALLED_READS: dict[str, Read] = {
    "find_similar_by_vector": _by_vector,
    "find_similar_by_text": _by_text,
    "semantic_enhanced_search": _semantic,
    "semantic_enhanced_search(context)": _semantic_in_context,
    "learning_aware_search": _learning_aware,
    "find_similar_by_text_with_metrics": _with_metrics,
    "find_cross_domain_similar": _cross_domain,
    "find_similar_to_node": _similar_to_own_node,
    "hybrid_search": _hybrid,
    "fulltext half": _fulltext,
}


async def test_the_indexes_answer_every_seeded_node(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """The instrument: read raw, each index answers every seeded node of its label —
    so a row a read does not return was withheld by the read's scope."""
    expected = {
        "Task": {uid for uid, label, *_ in SEEDS if label == "Task"},
        "Goal": {uid for uid, label, *_ in SEEDS if label == "Goal"},
        "Entity": {uid for uid, *_ in SEEDS},
    }
    async with neo4j_driver.session() as session:
        for label, uids in expected.items():
            result = await session.run(
                "CALL db.index.vector.queryNodes($index, 50, $q) YIELD node RETURN node.uid AS uid",
                index=f"{label.lower()}_embedding_idx",
                q=QUERY,
            )
            answered = {record["uid"] async for record in result}
            assert uids <= answered, label


@pytest.mark.parametrize("label", ["Task", "Goal"])
@pytest.mark.parametrize("read", list(WALLED_READS))
async def test_an_owner_only_read_answers_its_readers_rows_alone(
    neo4j_driver: AsyncDriver, seeded: None, read: str, label: str
) -> None:
    vs = _service(neo4j_driver)

    as_reader = _uids(await WALLED_READS[read](vs, label, READER))
    as_owner = _uids(await WALLED_READS[read](vs, label, OWNER))

    # The control first: through the same call in the same run, each user's own
    # rows come back, so the index is populated and answering.
    assert as_reader & OWNED_BY[READER], f"{read} over {label}: A's own rows missing"
    assert as_owner & OWNED_BY[OWNER], f"{read} over {label}: B's own rows missing"
    # The wall.
    assert not as_reader & OWNED_BY[OWNER], f"{read} over {label}: A got B's rows"
    assert not as_owner & OWNED_BY[READER], f"{read} over {label}: B got A's rows"


@pytest.mark.parametrize("label", ["Task", "Goal"])
async def test_an_owner_only_read_with_no_reader_is_refused(
    neo4j_driver: AsyncDriver, seeded: None, label: str
) -> None:
    vs = _service(neo4j_driver)

    refusals = [
        await vs.find_similar_by_vector(label, QUERY, limit=LIMIT),
        await vs.find_similar_by_text(label, "plans", limit=LIMIT),
        await vs.semantic_enhanced_search(label, "plans", limit=LIMIT),
        await vs.find_similar_to_node(label, min(OWNED_BY[OWNER]), limit=LIMIT),
    ]
    hybrid = await vs.hybrid_search(label, "plans", limit=LIMIT)

    assert all(r.is_error for r in refusals), refusals
    assert {r.expect_error().category for r in refusals} == {ErrorCategory.VALIDATION}
    assert hybrid.is_error
    assert hybrid.expect_error().category is ErrorCategory.VALIDATION


async def test_the_entity_index_answers_shared_content_and_the_readers_own_rows(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    vs = _service(neo4j_driver)

    as_reader = _uids(await vs.find_similar_by_vector("Entity", QUERY, limit=10, viewer_uid=READER))
    as_owner = _uids(await vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=OWNER))
    no_reader = _uids(await vs.find_similar_by_vector("Entity", QUERY, limit=10))

    assert as_reader == OWNED_BY[READER] | {"ku.vra.published"}
    assert as_owner == OWNED_BY[OWNER] | {"ku.vra.published"}
    assert no_reader == {"ku.vra.published"}


async def test_the_readers_rows_are_found_beneath_more_numerous_nearer_rows(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """B's twelve tasks are nearer than A's three and outnumber ``LIMIT``: the
    ``LIMIT`` nearest are all B's, and A's three are found by widening the pool."""
    vs = _service(neo4j_driver)

    as_reader = _uids(
        await vs.find_similar_by_vector("Task", QUERY, limit=LIMIT, viewer_uid=READER)
    )

    assert as_reader == {uid for uid in OWNED_BY[READER] if uid.startswith("task.")}


async def test_the_fulltext_read_finds_the_readers_matches_beneath_more_numerous_better_ones(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """B's twelve tasks match ``plans`` three times and outrank A's three: read raw,
    the ``LIMIT`` best are all B's — and the reader's one pass still answers all of
    A's, because the procedure answers every match before the filter and ``LIMIT``."""
    async with neo4j_driver.session() as session:
        result = await session.run(
            "CALL db.index.fulltext.queryNodes($index, 'plans') YIELD node "
            "RETURN node.uid AS uid LIMIT $limit",
            index=NeoLabel.fulltext_index_name(NeoLabel.TASK),
            limit=LIMIT,
        )
        best = {record["uid"] async for record in result}
    vs = _service(neo4j_driver)

    as_reader = _uids(await vs._fulltext_search("Task", "plans", limit=LIMIT, viewer_uid=READER))

    assert best <= OWNED_BY[OWNER]
    assert as_reader == {uid for uid in OWNED_BY[READER] if uid.startswith("task.")}


@pytest.mark.parametrize("label", ["Task", "Goal"])
async def test_an_anchor_the_reader_may_not_read_answers_as_a_uid_that_names_nothing(
    neo4j_driver: AsyncDriver, seeded: None, label: str
) -> None:
    vs = _service(neo4j_driver)
    anchor = min(uid for uid in OWNED_BY[OWNER] if uid.startswith(label.lower()))

    # The control: the owner anchors on their own node and gets its neighbours.
    as_owner = await vs.find_similar_to_node(label, anchor, limit=LIMIT, viewer_uid=OWNER)
    assert as_owner.is_ok, as_owner
    foreign = await vs.find_similar_to_node(label, anchor, limit=LIMIT, viewer_uid=READER)
    async with neo4j_driver.session() as session:
        await session.run("MATCH (n:Entity {uid: $uid}) DETACH DELETE n", uid=anchor)
    missing = await vs.find_similar_to_node(label, anchor, limit=LIMIT, viewer_uid=READER)

    assert foreign.is_error and missing.is_error

    def answer(result: Hits) -> tuple[object, ...]:
        error = result.expect_error()
        return (error.category, error.code, error.message, error.details, error.user_message)

    assert answer(foreign) == answer(missing)


async def test_a_chunk_label_is_refused_at_the_entity_door_though_its_index_answers(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """Each chunk index has its own walled reader (``semantic_search_chunks`` — held by
    ``test_chunk_retrieval_visibility.py`` — and the canon reference adapter); the entity
    door refuses both labels whoever asks."""
    manager = Neo4jSchemaManager(neo4j_driver)
    for label in (NeoLabel.CONTENT_CHUNK, NeoLabel.REFERENCE_CHUNK):
        created = await manager.create_vector_index(label)
        assert created.is_ok, created
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (e:Entity {uid: 'ue.vra.owner'})
            CREATE (e)-[:HAS_CONTENT]->(c:Content {uid: 'content.vra.owner'})
            CREATE (c)-[:HAS_CHUNK]->(ch:ContentChunk {uid: 'chunk.vra.owner',
                    text: 'plans', chunk_type: 'explanation', chunk_index: 0})
            WITH ch CALL db.create.setNodeVectorProperty(ch, 'embedding', $e)
            """,
            e=QUERY,
        )
        await session.run(
            """
            CREATE (r:Entity:Resource {uid: 'resource.vra.book', title: 'A book',
                    entity_type: 'resource', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (r)-[:HAS_REFERENCE_CHUNK {sequence: 0}]->(ch:ReferenceChunk {
                    uid: 'refchunk.vra.one', text: 'plans'})
            WITH ch CALL db.create.setNodeVectorProperty(ch, 'embedding', $e)
            """,
            e=QUERY,
        )
        await session.run("CALL db.awaitIndexes(120)")
        answered: set[str] = set()
        for index in ("contentchunk_embedding_idx", "referencechunk_embedding_idx"):
            result = await session.run(
                "CALL db.index.vector.queryNodes($index, 10, $q) YIELD node RETURN node.uid AS uid",
                index=index,
                q=QUERY,
            )
            answered |= {record["uid"] async for record in result}
    # The instrument: each chunk index answers its chunk.
    assert {"chunk.vra.owner", "refchunk.vra.one"} <= answered
    vs = _service(neo4j_driver)

    for chunk_label in (NeoLabel.CONTENT_CHUNK.value, NeoLabel.REFERENCE_CHUNK.value):
        for reader in (OWNER, READER):
            refusals = [
                await vs.find_similar_by_vector(chunk_label, QUERY, viewer_uid=reader),
                await vs.find_similar_by_text(chunk_label, "plans", viewer_uid=reader),
                await vs.find_similar_to_node(chunk_label, "chunk.vra.owner", viewer_uid=reader),
            ]
            hybrid = await vs.hybrid_search(chunk_label, "plans", viewer_uid=reader)
            assert {r.expect_error().category for r in refusals} == {ErrorCategory.VALIDATION}
            assert hybrid.expect_error().category is ErrorCategory.VALIDATION
            cross = await vs.find_cross_domain_similar(QUERY, [chunk_label], viewer_uid=reader)
            assert cross.value == {chunk_label: []}


async def _raw_entity_index(driver: AsyncDriver) -> set[str]:
    async with driver.session() as session:
        result = await session.run(
            "CALL db.index.vector.queryNodes('entity_embedding_idx', 50, $q) YIELD node "
            "RETURN node.uid AS uid",
            q=QUERY,
        )
        return {record["uid"] async for record in result}


async def _store_vector(driver: AsyncDriver, label: NeoLabel, uid: str, distance: float) -> None:
    """Store a vector the way the embedding worker stores one (``store_embedding_metadata``)."""
    stored = await build_production_backends(driver)["embeddings_backend"].store_embedding_metadata(
        label, uid, _vector(distance), "probe-version", "probe-model", f"hash-{uid}"
    )
    assert stored.is_ok and stored.value, stored
    async with driver.session() as session:
        await session.run("CALL db.awaitIndexes(120)")


async def _seat_vector_on_a_private_note(driver: AsyncDriver, uid: str, distance: float) -> None:
    """This test's own writer: a vector on a private note, the state no app writer leaves.

    The embedding store refuses a private note (``store_embedding_metadata``), so the
    vector is set here directly, with the properties that store writes beside it.
    """
    async with driver.session() as session:
        await session.run(
            """
            MATCH (n:UserEntry {uid: $uid})
            SET n.embedding = $embedding, n.embedding_version = 'probe-version',
                n.embedding_model = 'probe-model', n.embedding_updated_at = datetime(),
                n.embedding_text_hash = 'hash-' + $uid
            """,
            uid=uid,
            embedding=_vector(distance),
        )
        await session.run("CALL db.awaitIndexes(120)")


PRIVATE_NOTE = "ue.vra.owner-private"


async def test_a_private_note_holding_a_vector_is_withheld_from_its_owner_by_the_entity_reads(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """A ``private: true`` note holds no vector by its writers' rule, and the embedding store
    refuses one; the Entity reads hold the same line for a vector that is on one anyway (here
    set by the test itself): the note is withheld from every reader, its owner included. The
    owner's own search is the ``UserEntry`` label's read, which answers the owner the private
    note."""
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $owner})
            CREATE (n:Entity:UserEntry {uid: $uid, created_at: datetime(), updated_at: datetime()})
            SET n.title = $title, n.entity_type = 'user_entry', n.status = 'active',
                n.user_uid = $owner, n.pipeline = 'knowledge', n.private = true
            MERGE (u)-[:OWNS]->(n)
            """,
            uid=PRIVATE_NOTE,
            owner=OWNER,
            title=_title(PRIVATE_NOTE, OWNER),
        )
    await _seat_vector_on_a_private_note(neo4j_driver, PRIVATE_NOTE, 0.001)
    # The instrument: the index answers the private note, nearest of all.
    assert PRIVATE_NOTE in await _raw_entity_index(neo4j_driver)
    vs = _service(neo4j_driver)

    as_owner = _uids(await vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=OWNER))
    as_reader = _uids(await vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=READER))
    ordinary_anchor = await vs.find_similar_to_node(
        "Entity", "ue.vra.owner", limit=LIMIT, viewer_uid=OWNER
    )
    private_anchor = await vs.find_similar_to_node(
        "Entity", PRIVATE_NOTE, limit=LIMIT, viewer_uid=OWNER
    )
    owners_search = _uids(
        await vs._fulltext_search("UserEntry", "plans", viewer_uid=OWNER, limit=20)
    )
    readers_search = _uids(
        await vs._fulltext_search("UserEntry", "plans", viewer_uid=READER, limit=20)
    )

    # The control: the owner's ordinary note comes back through the same reads.
    assert "ue.vra.owner" in as_owner
    assert ordinary_anchor.is_ok, ordinary_anchor
    # The rule.
    assert PRIVATE_NOTE not in as_owner
    assert PRIVATE_NOTE not in as_reader
    assert private_anchor.is_error
    assert private_anchor.expect_error().category is ErrorCategory.NOT_FOUND
    # The owner's own search answers the owner the private note, and nobody else.
    assert PRIVATE_NOTE in owners_search
    assert PRIVATE_NOTE not in readers_search


TEACHER, STUDENT = OWNER, READER
STRANGER = seed_user_uid("vra_stranger")
REVISION = "re.vra.revision"


async def test_a_revision_is_read_by_its_teacher_and_its_student_by_the_entity_reads(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    """A RevisedExercise is owned by the teacher who sent it (``user_uid`` and ``:OWNS``) and
    addressed to one student (``student_uid``; the revision write also creates the student's
    ``SHARES_WITH {role: 'student'}``). The Entity reads answer it to the teacher and to the
    student, through the addressed half of the split; a stranger gets nothing and a stranger's
    anchor on it answers not-found. A share link neither grants it nor takes it away: with the
    student's link deleted the student still reads it, and with a link from the stranger the
    stranger still does not."""
    async with neo4j_driver.session() as session:
        await session.run("MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=STRANGER)
        # The revision write's shape: owner, addressee, the student's share link.
        await session.run(
            """
            MATCH (teacher:User {uid: $teacher}), (student:User {uid: $student})
            CREATE (re:Entity:RevisedExercise {uid: $uid, created_at: datetime(), updated_at: datetime()})
            SET re.title = 'Revision 1', re.entity_type = 'revised_exercise', re.status = 'draft',
                re.user_uid = $teacher, re.student_uid = $student, re.revision_number = 1,
                re.instructions = 'plans to revise'
            MERGE (teacher)-[:OWNS]->(re)
            CREATE (student)-[:SHARES_WITH {shared_at: datetime(), role: 'student'}]->(re)
            """,
            uid=REVISION,
            teacher=TEACHER,
            student=STUDENT,
        )
    try:
        await _store_vector(neo4j_driver, NeoLabel.REVISED_EXERCISE, REVISION, 0.001)
        # The instrument: the index answers the revision.
        assert REVISION in await _raw_entity_index(neo4j_driver)
        vs = _service(neo4j_driver)

        async def reads() -> dict[UserUID, tuple[bool, bool]]:
            answers = {}
            for who in (TEACHER, STUDENT, STRANGER):
                read = _uids(
                    await vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=who)
                )
                anchored = await vs.find_similar_to_node(
                    "Entity", REVISION, limit=LIMIT, viewer_uid=who
                )
                if anchored.is_error:
                    assert anchored.expect_error().category is ErrorCategory.NOT_FOUND
                answers[who] = (REVISION in read, anchored.is_ok)
            return answers

        both = {TEACHER: (True, True), STUDENT: (True, True), STRANGER: (False, False)}
        assert await reads() == both

        async with neo4j_driver.session() as session:
            await session.run(
                """
                MATCH (:User {uid: $student})-[l:SHARES_WITH]->(:RevisedExercise {uid: $uid})
                DELETE l
                WITH 1 AS one
                MATCH (x:User {uid: $stranger}), (re:RevisedExercise {uid: $uid})
                CREATE (x)-[:SHARES_WITH {shared_at: datetime(), role: 'viewer'}]->(re)
                """,
                uid=REVISION,
                student=STUDENT,
                stranger=STRANGER,
            )
        assert await reads() == both
    finally:
        async with neo4j_driver.session() as session:
            await session.run("MATCH (u:User {uid: $uid}) DETACH DELETE u", uid=STRANGER)
