"""The two PathStep doors over semantic readings, over a real graph and the whole route tree.

``/api/path-steps/relationships`` names what a step links to under one reading (``type``), and
``/api/path-steps/related`` — and ``/recommendations?type=related`` — the steps in its semantic
neighbourhood, two hops out. Both are PathStep reads, scoped as the other PathStep doors are:
the step the caller names is exempt, and every node read past it is published curriculum. A
draft stays unnamed (and so does what is reached only through one), a user's entity linked to
the step by a reading is not curriculum and is not named (nor is a step reached only through
it), and a link holding no reading is no part of a semantic read. The seed is written by the writer the staged doors would use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from core.config.credential_store import get_credential
from core.config.intelligence_tier import IntelligenceTier
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType as S
from core.models.task.task_request import TaskCreateRequest
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import seed_published_path_step, wipe

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.skipif(
        IntelligenceTier.from_env().ai_enabled and not get_credential("OPENAI_API_KEY"),
        reason="FULL tier cannot bootstrap without OPENAI_API_KEY — run with INTELLIGENCE_TIER=core",
    ),
]

MARK = "pssemdoors"
READER = seed_user_uid(MARK)
STEP = f"ps.{MARK}.anchor"
NEAR = f"ps.{MARK}.near"  # published, one reading away
FAR = f"ps.{MARK}.far"  # published, two readings away through NEAR
DRAFT = f"ps.{MARK}.draft"
BEYOND_DRAFT = f"ps.{MARK}.beyond-draft"  # published, reached only through DRAFT
UNREAD = f"ps.{MARK}.unread"  # published, linked by an edge holding no reading
THROUGH_TASK = f"ps.{MARK}.through-task"  # published, reached only through the reader's task
KU = f"ku.{MARK}.concept"
KU_DRAFT = f"ku.{MARK}.draft-concept"
TASK_TITLE = "a task of the reader's that applies the step"
STEPS = (STEP, NEAR, FAR, DRAFT, BEYOND_DRAFT, UNREAD, THROUGH_TASK)
CURRICULUM = (*STEPS, KU, KU_DRAFT)

RELATIONSHIPS = "/api/path-steps/relationships"
RELATED = "/api/path-steps/related"
RECOMMENDATIONS = "/api/path-steps/recommendations"


async def _run(driver: AsyncDriver, cypher: str, **params: object) -> None:
    async with driver.session() as session:
        await (await session.run(cypher, **params)).consume()


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def graph(skuel_app: FastHTMLApp) -> AsyncIterator[str]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver

    async def clean() -> None:
        await wipe(driver, READER, MARK)
        await _run(driver, "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=list(CURRICULUM))

    await clean()
    await _run(driver, "MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=READER)
    for uid in STEPS:
        await seed_published_path_step(driver, uid, uid.rsplit(".", 1)[-1])
    await _run(
        driver,
        "UNWIND $kus AS uid MERGE (k:Entity:Ku {uid: uid}) "
        "SET k.title = uid, k.entity_type = 'ku', k.status = 'active', "
        "k.publication_state = 'published'",
        kus=[KU, KU_DRAFT],
    )
    await _run(
        driver,
        "MATCH (n:Entity) WHERE n.uid IN $drafts SET n.publication_state = 'draft'",
        drafts=[DRAFT, KU_DRAFT],
    )

    readings = (
        (STEP, KU, S.REQUIRES_THEORETICAL_UNDERSTANDING),
        (STEP, KU, S.BUILDS_ON_FOUNDATION),
        (STEP, KU_DRAFT, S.REQUIRES_THEORETICAL_UNDERSTANDING),
        (STEP, NEAR, S.RELATED_TO),
        (NEAR, FAR, S.RELATED_TO),
        (STEP, DRAFT, S.RELATED_TO),
        (DRAFT, BEYOND_DRAFT, S.RELATED_TO),
    )
    for subject, obj, predicate in readings:
        written = await services.ps.relationships.create_semantic_relationship(
            subject, obj, predicate, 0.9
        )
        assert written.is_ok, (subject, obj, predicate, written)
    task = await services.tasks.create_task(TaskCreateRequest(title=TASK_TITLE), READER)
    assert task.is_ok, task
    applied = await services.tasks.create_semantic_knowledge_relationship(
        task.value.uid, STEP, S.APPLIES_KNOWLEDGE_TO, 0.9
    )
    assert applied.is_ok, applied
    # The registry admits a step's RELATED_TO onto any entity, a user's task included.
    for subject in (STEP, THROUGH_TASK):
        onto_task = await services.ps.relationships.create_semantic_relationship(
            subject, task.value.uid, S.RELATED_TO, 0.9
        )
        assert onto_task.is_ok, onto_task
    # A content-vault edge: confidence and provenance, no reading.
    await _run(
        driver,
        "MATCH (s:Entity {uid: $s}), (u:Entity {uid: $u}) "
        "CREATE (s)-[:RELATED_TO {confidence: 0.9, source: 'research'}]->(u)",
        s=STEP,
        u=UNREAD,
    )
    yield task.value.uid
    await clean()


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def reader(skuel_app: FastHTMLApp, graph: str) -> AsyncIterator[httpx.AsyncClient]:
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="pssemdoors-test-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    token = mint_token()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=120,
    ) as client:
        assert (await client.get(f"/sign-in/{READER}")).status_code == 200
        yield client


async def _objects(reader: httpx.AsyncClient, predicate: S) -> list[str]:
    response = await reader.get(RELATIONSHIPS, params={"uid": STEP, "type": predicate.value})
    assert response.status_code == 200, response.text[:300]
    rows = response.json()
    assert all(row["subject_uid"] == STEP and row["predicate"] == predicate.value for row in rows)
    return [row["object_uid"] for row in rows]


async def test_relationships_names_each_published_link_holding_the_reading(
    reader: httpx.AsyncClient,
) -> None:
    assert await _objects(reader, S.REQUIRES_THEORETICAL_UNDERSTANDING) == [KU]
    assert await _objects(reader, S.BUILDS_ON_FOUNDATION) == [KU]  # the link's second reading
    assert await _objects(reader, S.RELATED_TO) == [NEAR]


async def test_relationships_answers_the_links_confidence_and_target(
    reader: httpx.AsyncClient,
) -> None:
    response = await reader.get(
        RELATIONSHIPS, params={"uid": STEP, "type": S.BUILDS_ON_FOUNDATION.value}
    )
    assert response.status_code == 200, response.text[:300]
    [row] = response.json()
    assert (row["target_title"], row["confidence"], row["strength"]) == (KU, 0.9, 1.0)


async def test_related_names_the_published_steps_of_the_neighbourhood(
    reader: httpx.AsyncClient,
) -> None:
    for path, params in (
        (RELATED, {"uid": STEP, "threshold": "0"}),
        (RECOMMENDATIONS, {"uid": STEP, "type": "related"}),
    ):
        response = await reader.get(path, params=params)
        assert response.status_code == 200, (path, response.text[:300])
        assert [step["uid"] for step in response.json()] == [NEAR, FAR], path


async def test_no_door_names_a_draft_an_owned_entity_or_an_unread_link(
    reader: httpx.AsyncClient, graph: str
) -> None:
    task_uid = graph
    bodies = [
        (await reader.get(RELATIONSHIPS, params={"uid": STEP, "type": predicate.value})).text
        for predicate in (S.REQUIRES_THEORETICAL_UNDERSTANDING, S.RELATED_TO)
    ]
    bodies.append((await reader.get(RELATED, params={"uid": STEP, "threshold": "0"})).text)
    for body in bodies:
        for withheld in (DRAFT, BEYOND_DRAFT, KU_DRAFT, UNREAD, THROUGH_TASK, task_uid, TASK_TITLE):
            assert withheld not in body, withheld


async def test_a_uid_that_names_no_step_is_not_found(reader: httpx.AsyncClient) -> None:
    missing = f"ps.{MARK}.missing"
    response = await reader.get(RELATIONSHIPS, params={"uid": missing, "type": S.RELATED_TO.value})
    assert response.status_code == 404, response.text[:300]
    response = await reader.get(RELATED, params={"uid": missing})
    assert response.status_code == 404, response.text[:300]
