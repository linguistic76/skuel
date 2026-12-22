"""A revised exercise is read by the teacher who owns it and the student it is addressed to
==========================================================================================

A RevisedExercise is owned by the teacher who sent it (``user_uid`` and ``:OWNS``) and
addressed to one student (``student_uid``, ADR-091 S1). Its search and its by-uid read
declare ``SearchVisibility.OWNER_OR_ADDRESSEE`` (ADR-085 §2): the owner arm OR the addressee
arm, ``student_uid = $user_uid``. Its index reads follow the same audience — the label's
``IndexReadAudience.OWNER_OR_ADDRESSEE``, and the addressed half of the ``Entity`` split — and
the three doors that open one by uid (the view route, the detail page, the Submit page)
read through ``get_visible_to_user``.

The world is written through the app's own doors: one PathStep whose two exercises name
teachers T (EX1) and T2 (EX2), synced from a content vault; S turns in to both, S2 to EX1;
through the review page's revision door T sends R1 to S and R2 to S2, and T2 sends R3 to S;
S then turns in against R1. X is a member who takes nothing. Every revision gets a vector
through the embedding worker's own store, and a published Ku sits beside them in the
``Entity`` index.

Measured here, at every reader that answers a revision:

- T reads R1 and R2, T2 reads R3, S reads R1 and R3 (R3 is another teacher's revision
  addressed to S), S2 reads R2 alone, X reads none;
- with no reader, every reader refuses or answers no revision, and a signed-out search
  over several kinds leaves revisions out without naming them as failed;
- a share link neither grants a revision nor takes it away: with S's link to R1 deleted S
  still reads R1, and with a link from X to R1 X still reads nothing;
- S's faceted row carries R1's turn-ins: S's own, and the owner's when an entry of the
  owner's against R1 stands (a named residual; the turn-in door refuses the owner);
  ``POST /api/search/unified`` sends none of it, and the ``/search`` page, which receives the
  row, draws none of it
  (``tests/integration/test_search_page_revisions.py``);
- the three by-uid doors answer the owner and the addressee 200, and a stranger and a uid
  that names nothing the same 404.

Each "X reads none" is a claim about the scope; the row's mutation controls open the owner
predicate and watch X read all three.
"""

from __future__ import annotations

import html
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j.neo4j_schema_manager import Neo4jSchemaManager
from core.config.unified_config import VectorSearchConfig
from core.constants import EmbeddingGeometry
from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import IndexReadAudience
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.search_request import SearchRequest
from core.ports.query_types import SearchHit
from core.services.neo4j_vector_search_service import Neo4jVectorSearchService
from core.utils.result_simplified import ErrorCategory, Result
from tests.fixtures.llm_doubles import embeddings_double
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision, turn_in, turn_in_as_its_sender

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzrevaddressee"
TOKEN = "zzzrevaddresseetoken"
WHO = ("T", "T2", "S", "S2", "X")
# One mark per signed-in client: each client's exit wipes every uid carrying its mark.
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
ROLES = {"T": "teacher", "T2": "teacher", "S": "member", "S2": "member", "X": "member"}
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.one"
EX2 = f"ex.{MARK}.two"
KU = f"ku.{MARK}.published"
DIM = EmbeddingGeometry.DIMENSION
MISSING = "re_0000000000000000"

#: Who reads which revision through every reader of a revision.
OWNER_OR_ADDRESSEE: dict[str, set[str]] = {
    "T": {"R1", "R2"},
    "T2": {"R3"},
    "S": {"R1", "R3"},
    "S2": {"R2"},
    "X": set(),
}


def _vector(second: float) -> list[float]:
    vector = [0.0] * DIM
    vector[0], vector[1] = 1.0, second
    return vector


QUERY = _vector(0.0)


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        services: Any,  # boundary: the composed Services container
        driver: AsyncDriver,
        vs: Neo4jVectorSearchService,
        backends: dict[str, Any],  # boundary: the production backends by name
        clients: dict[str, httpx.AsyncClient],
        revisions: dict[str, str],
        entries: dict[str, str],
    ) -> None:
        self.services = services
        self.driver = driver
        self.vs = vs
        self.backends = backends
        self.clients = clients
        self.revisions = revisions
        self.entries = entries

    def names(self, uids: Any) -> set[str]:  # boundary: an iterable of uids
        by_uid = {uid: name for name, uid in self.revisions.items()}
        return {by_uid[str(uid)] for uid in uids if str(uid) in by_uid}


async def _run(
    driver: AsyncDriver,
    cypher: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: raw driver rows
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


async def _turn_in(client: httpx.AsyncClient, exercise: str, name: str) -> str:
    return await turn_in(client, exercise, name, body=f"{MARK} work {name}")


async def _send_revision(
    driver: AsyncDriver, teacher: httpx.AsyncClient, entry: str, name: str
) -> str:
    return await send_revision(driver, teacher, entry, f"{TOKEN} revise {name}")


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    manager = Neo4jSchemaManager(driver)
    created = await manager.create_vector_index(NeoLabel.ENTITY)
    assert created.is_ok, created
    synced = await manager.sync_fulltext_indexes()
    assert synced.is_ok, synced
    backends = build_production_backends(driver)
    vs = Neo4jVectorSearchService(
        backend=backends["vector_search_backend"],
        embeddings_service=embeddings_double(AsyncMock(return_value=Result.ok(QUERY))),
        config=VectorSearchConfig(),
    )
    reports_dir: Path = tmp_path_factory.mktemp("reports")
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", reports_dir)
    # On the FULL tier the unified sweep's hybrid rung embeds the query for the curriculum
    # kinds; the composed vector service embeds through the same double, so the rung runs its
    # index reads without reaching a provider. The rung never reads a revision.
    composed = services.search_router._vector_search
    if composed is not None:
        patch.setattr(composed, "embeddings", vs.embeddings)
    async with (
        signed_in_client(skuel_app, UIDS["T"], MARKS["T"]) as t,
        signed_in_client(skuel_app, UIDS["T2"], MARKS["T2"]) as t2,
        signed_in_client(skuel_app, UIDS["S"], MARKS["S"]) as s,
        signed_in_client(skuel_app, UIDS["S2"], MARKS["S2"]) as s2,
        signed_in_client(skuel_app, UIDS["X"], MARKS["X"]) as x,
    ):
        for who, role in ROLES.items():
            await _run(
                driver,
                """
                MATCH (u:User {uid: $uid})
                SET u.display_name = $uid, u.email = $uid + '@example.com',
                    u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                """,
                uid=UIDS[who],
                role=role,
            )
        try:
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: f"{MARK} exercise one", EX2: f"{MARK} exercise two"},
                teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )
            for learner in (s, s2):
                started = await learner.post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text
            entries = {
                "S/EX1": await _turn_in(s, EX1, "s-ex1"),
                "S/EX2": await _turn_in(s, EX2, "s-ex2"),
                "S2/EX1": await _turn_in(s2, EX1, "s2-ex1"),
            }
            revisions = {
                "R1": await _send_revision(driver, t, entries["S/EX1"], "R1"),
                "R2": await _send_revision(driver, t, entries["S2/EX1"], "R2"),
                "R3": await _send_revision(driver, t2, entries["S/EX2"], "R3"),
            }
            # S answers R1: a turn-in against the revision, for the faceted row's
            # `submissions` neighbours.
            entries["S/R1"] = await _turn_in(s, revisions["R1"], "s-r1")
            for name, distance in (("R1", 0.01), ("R2", 0.02), ("R3", 0.03)):
                stored = await backends["embeddings_backend"].store_embedding_metadata(
                    NeoLabel.REVISED_EXERCISE,
                    revisions[name],
                    _vector(distance),
                    "v-test",
                    "test",
                    f"h-{name}",
                )
                assert stored.is_ok and stored.value, stored
            await _run(
                driver,
                """
                MERGE (k:Entity:Ku {uid: $ku}) ON CREATE SET k.created_at = datetime(), k.updated_at = datetime()
                SET k.title = $title, k.entity_type = 'ku', k.status = 'active',
                    k.publication_state = 'published', k.embedding = $e
                """,
                ku=KU,
                title=f"{TOKEN} shared ku",
                e=_vector(0.5),
            )
            await _run(driver, "CALL db.awaitIndexes(120)")
            yield World(
                services=services,
                driver=driver,
                vs=vs,
                backends=backends,
                clients={"T": t, "T2": t2, "S": s, "S2": s2, "X": x},
                revisions=revisions,
                entries=entries,
            )
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $mark OR n.entity_uid CONTAINS $mark "
                "OR n.title CONTAINS $token DETACH DELETE n",
                mark=MARK,
                token=TOKEN,
            )
            await _run(
                driver,
                "MATCH (e:SearchEvent) WHERE e.query_text = $token DETACH DELETE e",
                token=TOKEN,
            )


# =============================================================================
# The readers: each answers the set of revisions one caller reads through it
# =============================================================================

Reader = Callable[[World, str], Awaitable[set[str]]]


async def _service_search(w: World, who: str) -> set[str]:
    found = await w.services.revised_exercises.search(TOKEN, user_uid=UIDS[who])
    assert found.is_ok, found
    return w.names(e.uid for e in found.value)


async def _router_search(w: World, who: str) -> set[str]:
    found = await w.services.search_router.search(
        EntityType.REVISED_EXERCISE, TOKEN, user_uid=UIDS[who]
    )
    assert found.is_ok, found
    return w.names(e.uid for e in found.value)


async def _faceted_search(w: World, who: str) -> set[str]:
    request = SearchRequest(
        query_text=TOKEN, entity_types=[EntityType.REVISED_EXERCISE], user_uid=UIDS[who]
    )
    found = await w.services.search_router.faceted_search(request, UIDS[who])
    assert found.is_ok, found
    assert found.value.failed_domains == []
    return w.names(row.uid for row in found.value.results)


async def _connected_to_ex1(w: World, who: str) -> set[str]:
    found = await w.services.revised_exercises.search_connected_to(
        query=TOKEN,
        related_uid=EX1,
        relationship_type=RelationshipName.REVISES_EXERCISE,
        direction="both",
        user_uid=UIDS[who],
    )
    assert found.is_ok, found
    return w.names(e.uid for e in found.value)


async def _unified(w: World, who: str, entity_types: str) -> set[str]:
    data = {"query": TOKEN, **({"entity_types": entity_types} if entity_types else {})}
    response = await w.clients[who].post("/api/search/unified", data=data)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "revised_exercise" not in body["failed_domains"]
    rows = body["results_by_domain"].get(EntityType.REVISED_EXERCISE.value, [])
    return w.names(row.get("uid") for row in rows)


async def _unified_typed(w: World, who: str) -> set[str]:
    return await _unified(w, who, "revised_exercise")


async def _unified_sweep(w: World, who: str) -> set[str]:
    return await _unified(w, who, "")


async def _fulltext(w: World, who: str) -> set[str]:
    hits = await w.vs._fulltext_search("RevisedExercise", TOKEN, limit=20, viewer_uid=UIDS[who])
    assert hits.is_ok, hits
    return w.names(hit.entity.uid for hit in hits.value)


async def _entity_vector(w: World, who: str) -> set[str]:
    hits = await w.vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=UIDS[who])
    assert hits.is_ok, hits
    return w.names(hit.entity.uid for hit in hits.value)


async def _entity_anchor(w: World, who: str) -> set[str]:
    read = set()
    for name, uid in w.revisions.items():
        anchored = await w.vs.find_similar_to_node("Entity", uid, limit=5, viewer_uid=UIDS[who])
        if anchored.is_ok:
            read.add(name)
        else:
            assert anchored.expect_error().category is ErrorCategory.NOT_FOUND, anchored
    return read


async def _label_anchor(w: World, who: str) -> set[str]:
    backend = w.backends["vector_search_backend"]
    audience = IndexReadAudience.for_label(NeoLabel.REVISED_EXERCISE.value)
    assert audience is not None
    read = set()
    for name, uid in w.revisions.items():
        rows = await backend.get_node_embedding(
            NeoLabel.REVISED_EXERCISE, uid, audience=audience, viewer_uid=UIDS[who]
        )
        assert rows.is_ok, rows
        if rows.value:
            read.add(name)
    return read


async def _visible(w: World, who: str) -> set[str]:
    read = set()
    for name, uid in w.revisions.items():
        got = await w.services.revised_exercises.get_visible_to_user(uid, UIDS[who])
        if got.is_ok:
            read.add(name)
        else:
            assert got.expect_error().category is ErrorCategory.NOT_FOUND, got
    return read


async def _view_door(w: World, who: str) -> set[str]:
    read = set()
    for name, uid in w.revisions.items():
        response = await w.clients[who].get(f"/api/revised-exercises/view?uid={uid}")
        assert response.status_code in (200, 404), response.text
        if response.status_code == 200:
            assert response.json()["uid"] == uid
            read.add(name)
    return read


async def _detail_page(w: World, who: str) -> set[str]:
    read = set()
    for name, uid in w.revisions.items():
        response = await w.clients[who].get(f"/revised-exercises/detail?uid={uid}")
        assert response.status_code in (200, 404), response.text
        if response.status_code == 200:
            assert f"{TOKEN} revise {name}" in html.unescape(response.text)
            read.add(name)
    return read


async def _submit_page(w: World, who: str) -> set[str]:
    read = set()
    for name, uid in w.revisions.items():
        response = await w.clients[who].get(f"/submissions/submit?exercise_uid={uid}")
        assert response.status_code in (200, 404), response.text
        if response.status_code == 200:
            read.add(name)
    return read


async def _my_revisions(w: World, who: str) -> set[str]:
    response = await w.clients[who].get("/api/revised-exercises/my-revisions")
    assert response.status_code == 200, response.text
    return w.names(row["uid"] for row in response.json())


READERS: dict[str, tuple[Reader, dict[str, set[str]]]] = {
    "service search": (_service_search, OWNER_OR_ADDRESSEE),
    "SearchRouter.search": (_router_search, OWNER_OR_ADDRESSEE),
    "SearchRouter.faceted_search": (_faceted_search, OWNER_OR_ADDRESSEE),
    # R3 revises EX2, so no reader finds it connected to EX1.
    "search_connected_to EX1": (
        _connected_to_ex1,
        {who: revs - {"R3"} for who, revs in OWNER_OR_ADDRESSEE.items()},
    ),
    "POST /api/search/unified, typed": (_unified_typed, OWNER_OR_ADDRESSEE),
    "POST /api/search/unified, the sweep": (_unified_sweep, OWNER_OR_ADDRESSEE),
    "RevisedExercise fulltext read": (_fulltext, OWNER_OR_ADDRESSEE),
    "Entity vector read": (_entity_vector, OWNER_OR_ADDRESSEE),
    "Entity anchor read": (_entity_anchor, OWNER_OR_ADDRESSEE),
    "RevisedExercise anchor read": (_label_anchor, OWNER_OR_ADDRESSEE),
    "get_visible_to_user": (_visible, OWNER_OR_ADDRESSEE),
    "GET /api/revised-exercises/view": (_view_door, OWNER_OR_ADDRESSEE),
    "GET /revised-exercises/detail": (_detail_page, OWNER_OR_ADDRESSEE),
    "GET /submissions/submit?exercise_uid=": (_submit_page, OWNER_OR_ADDRESSEE),
    # The student's list is the addressee's alone, as before.
    "GET /api/revised-exercises/my-revisions": (
        _my_revisions,
        {"T": set(), "T2": set(), "S": {"R1", "R3"}, "S2": {"R2"}, "X": set()},
    ),
}


# =============================================================================
# The tests
# =============================================================================


async def test_the_world_is_the_writers_shape(world: World) -> None:
    """The instrument: each revision is owned by its teacher, addressed by `student_uid`,
    linked from its student, and held by the Entity index."""
    expected = {"R1": ("T", "S"), "R2": ("T", "S2"), "R3": ("T2", "S")}
    by_uid = {uid: who for who, uid in UIDS.items()}
    for name, uid in world.revisions.items():
        rows = await _run(
            world.driver,
            f"""
            MATCH (r:Entity:RevisedExercise {{uid: $uid}})
            RETURN r.user_uid AS owner, r.student_uid AS addressee,
                   [(o:User)-[:{RelationshipName.OWNS.value}]->(r) | o.uid] AS owns,
                   [(l:User)-[:{RelationshipName.SHARES_WITH.value}]->(r) | l.uid] AS linked,
                   r.embedding IS NOT NULL AS vector
            """,
            uid=uid,
        )
        row = rows[0]
        teacher, student = expected[name]
        assert (by_uid[row["owner"]], by_uid[row["addressee"]]) == (teacher, student)
        assert row["owns"] == [UIDS[teacher]]
        assert row["linked"] == [UIDS[student]]
        assert row["vector"] is True
    raw = await _run(
        world.driver,
        "CALL db.index.vector.queryNodes('entity_embedding_idx', 100, $q) YIELD node "
        "RETURN node.uid AS uid",
        q=QUERY,
    )
    assert world.names(r["uid"] for r in raw) == {"R1", "R2", "R3"}


@pytest.mark.parametrize("reader", list(READERS))
async def test_every_reader_answers_the_owner_and_the_addressee(world: World, reader: str) -> None:
    read, expected = READERS[reader]

    answers = {who: await read(world, who) for who in WHO}

    assert answers == expected


async def test_with_no_reader_every_reader_refuses_or_answers_no_revision(world: World) -> None:
    services = world.services
    router = services.search_router

    service_search = await services.revised_exercises.search(TOKEN, user_uid=None)
    assert service_search.is_ok and service_search.value == []

    router_search = await router.search(EntityType.REVISED_EXERCISE, TOKEN, user_uid=None)
    assert router_search.expect_error().category is ErrorCategory.VALIDATION

    fulltext = await world.vs._fulltext_search("RevisedExercise", TOKEN, limit=20, viewer_uid=None)
    assert fulltext.expect_error().category is ErrorCategory.VALIDATION

    entity = await world.vs.find_similar_by_vector("Entity", QUERY, limit=20, viewer_uid=None)
    assert entity.is_ok
    assert world.names(hit.entity.uid for hit in entity.value) == set()
    assert KU in {hit.entity.uid for hit in entity.value}  # the read answers someone

    faceted = await router.faceted_search(
        SearchRequest(query_text=TOKEN, entity_types=[EntityType.REVISED_EXERCISE]), None
    )
    assert faceted.is_ok
    assert world.names(row.uid for row in faceted.value.results) == set()
    assert faceted.value.failed_domains == []


async def test_a_signed_out_search_over_several_kinds_leaves_revisions_out_unnamed(
    world: World,
) -> None:
    """Refused by rule, not failed: a kind the owner gate refuses is neither searched nor named."""
    router = world.services.search_router

    sweep = await router.faceted_search(SearchRequest(query_text=TOKEN), None)
    assert sweep.is_ok
    assert world.names(row.uid for row in sweep.value.results) == set()
    assert EntityType.REVISED_EXERCISE.value not in sweep.value.failed_domains

    for entity_types in ([], [EntityType.REVISED_EXERCISE, EntityType.KU]):
        unified = await router.advanced_search(
            SearchRequest(query_text=TOKEN, entity_types=entity_types)
        )
        assert unified.is_ok
        assert EntityType.REVISED_EXERCISE not in unified.value.results_by_domain
        assert EntityType.REVISED_EXERCISE not in unified.value.failed_domains


async def test_a_share_link_neither_grants_a_revision_nor_takes_it_away(world: World) -> None:
    driver = world.driver
    r1 = world.revisions["R1"]
    shares = RelationshipName.SHARES_WITH.value
    readers = [
        READERS[name][0]
        for name in (
            "service search",
            "RevisedExercise fulltext read",
            "Entity vector read",
            "Entity anchor read",
            "get_visible_to_user",
            "GET /api/revised-exercises/view",
        )
    ]
    deleted = await _run(
        driver,
        f"MATCH (:User {{uid: $s}})-[l:{shares}]->(:RevisedExercise {{uid: $r}}) "
        "DELETE l RETURN count(*) AS n",
        s=UIDS["S"],
        r=r1,
    )
    assert deleted[0]["n"] == 1
    linked = await _run(
        driver,
        f"MATCH (x:User {{uid: $x}}), (r:RevisedExercise {{uid: $r}}) "
        f"CREATE (x)-[:{shares} {{shared_at: datetime(), role: 'viewer'}}]->(r) RETURN count(*) AS n",
        x=UIDS["X"],
        r=r1,
    )
    assert linked[0]["n"] == 1
    try:
        for read in readers:
            assert "R1" in await read(world, "S"), read.__name__
            assert await read(world, "X") == set(), read.__name__
    finally:
        await _run(
            driver,
            f"MATCH (:User {{uid: $x}})-[l:{shares}]->(:RevisedExercise {{uid: $r}}) DELETE l",
            x=UIDS["X"],
            r=r1,
        )
        await _run(
            driver,
            f"MATCH (s:User {{uid: $s}}), (r:RevisedExercise {{uid: $r}}) "
            f"CREATE (s)-[:{shares} {{shared_at: datetime(), role: 'student'}}]->(r)",
            s=UIDS["S"],
            r=r1,
        )


async def _turn_ins_in_the_students_row(world: World) -> dict[str, str]:
    """The `submissions` neighbours S's faceted row for R1 carries: entry uid -> its owner.

    A neighbour holds its title alone, so each is found again among the entries that turn in
    against R1 (the pattern's own edges); the titles name one entry each.
    """
    request = SearchRequest(
        query_text=TOKEN, entity_types=[EntityType.REVISED_EXERCISE], user_uid=UIDS["S"]
    )
    found = await world.services.search_router.faceted_search(request, UIDS["S"])
    assert found.is_ok, found
    rows = {row.uid: row for row in found.value.results}
    r1_row = rows[world.revisions["R1"]]
    assert isinstance(r1_row, SearchHit)
    titles = [neighbour.title for neighbour in r1_row.graph_context["submissions"]]
    owners = await _run(
        world.driver,
        "MATCH (e:Entity)-[:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(:Entity {uid: $r}) "
        "WHERE e.title IN $titles RETURN DISTINCT e.uid AS uid, e.user_uid AS owner",
        r=world.revisions["R1"],
        titles=titles,
    )
    assert len(owners) == len(titles)
    return {str(o["uid"]): str(o["owner"]) for o in owners}


async def test_the_students_faceted_row_carries_every_turn_in_against_the_revision(
    world: World,
) -> None:
    """S's faceted row for R1 carries R1's `submissions` neighbours: S's own turn-in, and any
    other. The turn-in door refuses the revision's owner, but an entry of hers against it can
    stand in the graph (the turn-in statement below that door writes one), and the
    `submissions` enrichment reads no owner, so S's row then carries T's entry, its uid and
    title. That is a residual
    (docs/roadmap/activity-links-registered-residuals.md § 7), held here so a wall on the
    enrichment turns this test red on purpose. The `/search` page receives this row when
    its Type is revised exercises and draws none of its turn-ins
    (tests/integration/test_search_page_revisions.py); the next test pins that the unified
    door sends none of them."""
    r1 = world.revisions["R1"]
    assert await _turn_ins_in_the_students_row(world) == {world.entries["S/R1"]: UIDS["S"]}

    refused = await world.clients["T"].post(
        "/api/user-entries/upload",
        files={"file": ("t-own.md", f"{MARK} the teacher's own answer".encode(), "text/markdown")},
        data={"fulfills_exercise_uid": r1},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "FORBIDDEN_SUBMIT_FOR_EXERCISE"
    assert await _turn_ins_in_the_students_row(world) == {world.entries["S/R1"]: UIDS["S"]}

    owners_entry = await turn_in_as_its_sender(
        world.services, UIDS["T"], r1, "t-own", body=f"{MARK} the teacher's own answer"
    )
    try:
        assert await _turn_ins_in_the_students_row(world) == {
            world.entries["S/R1"]: UIDS["S"],
            owners_entry: UIDS["T"],
        }
    finally:
        # Left in place, T's entry would be one more `submissions` neighbour of R1 for every
        # later faceted read of a revision. Of the tests after this one, only the door test
        # reads those neighbours (its control, which asks only that S's turn-in is among
        # them); R3's and the three doors' read none. It is removed so the world stays the
        # one the doors wrote.
        await _run(
            world.driver,
            """
            MATCH (e:Entity {uid: $uid})
            OPTIONAL MATCH (e)-[:HAS_CONTENT]->(c)
            OPTIONAL MATCH (c)-[:HAS_CHUNK]->(k)
            DETACH DELETE k, c, e
            """,
            uid=owners_entry,
        )
    assert await _turn_ins_in_the_students_row(world) == {world.entries["S/R1"]: UIDS["S"]}


async def test_the_door_a_student_reaches_sends_no_turn_in_of_a_revision(world: World) -> None:
    """`POST /api/search/unified`, the JSON door that searches revisions for a student, sends no
    revision's graph neighbours: no `graph_context` anywhere in the body, and no turn-in
    against a revision, for one kind and for the sweep. The entries it does name are each
    returned revision's own `submission_uid` — the submission the revision answers, the
    student's own — carried by `top_results`, which holds the whole revision. The control is
    the faceted row, which carries S's turn-in against R1."""
    assert world.entries["S/R1"] in await _turn_ins_in_the_students_row(world)

    for entity_types in ("revised_exercise", ""):
        data = {"query": TOKEN, **({"entity_types": entity_types} if entity_types else {})}
        response = await world.clients["S"].post("/api/search/unified", data=data)
        assert response.status_code == 200, response.text
        rows = {row["uid"]: row for row in response.json()["results_by_domain"]["revised_exercise"]}
        assert set(rows) == {world.revisions["R1"], world.revisions["R3"]}, entity_types
        assert "graph_context" not in response.text, entity_types
        named = {name for name, uid in world.entries.items() if uid in response.text}
        # R1 answers S's EX1 turn-in and R3 S's EX2 turn-in: S's own; never S/R1.
        assert named == {"S/EX1", "S/EX2"}, (entity_types, named)


async def test_another_teachers_revision_is_found_by_its_student_and_not_by_this_teacher(
    world: World,
) -> None:
    for who, finds_r3 in (("S", True), ("T2", True), ("T", False), ("S2", False)):
        assert ("R3" in await _unified_typed(world, who)) is finds_r3, who
        assert ("R3" in await _service_search(world, who)) is finds_r3, who


async def test_the_three_doors_answer_a_stranger_as_they_answer_a_uid_that_names_nothing(
    world: World,
) -> None:
    r1 = world.revisions["R1"]
    student, stranger = world.clients["S"], world.clients["X"]
    # The echoes of the request: the uid asked for, and the instant the refusal was made.
    echoes = re.compile(r"re_[0-9a-f]{16}|\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?")

    for path in (
        "/api/revised-exercises/view?uid={}",
        "/revised-exercises/detail?uid={}",
        "/submissions/submit?exercise_uid={}",
    ):
        mine = await student.get(path.format(r1))
        not_mine = await stranger.get(path.format(r1))
        absent = await stranger.get(path.format(MISSING))

        assert mine.status_code == 200, path
        assert not_mine.status_code == 404, (path, not_mine.text[:200])
        assert absent.status_code == 404, (path, absent.text[:200])
        assert echoes.sub("<echo>", not_mine.text) == echoes.sub("<echo>", absent.text), path
