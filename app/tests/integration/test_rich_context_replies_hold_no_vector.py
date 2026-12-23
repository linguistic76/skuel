"""
The rich context's replies hold no vector
=========================================

An embedded node stores a vector of ``EmbeddingGeometry.DIMENSION`` floats beside its
fields; it is node state, and no model holds it (``core/models/node_state.py``). Each
rich-context statement returns the nodes it selects whole, as every property but that
one, so a learner's context weighs the same on the wire whether or not what they own is
embedded.

Three learners, each seeded at the real doors: the six Activities at their create
routes, a Ku, a PathStep and a LearningPath at the content-vault door, the learner's
enrolment and mastery as edges.

    embedded   one node of each of the nine kinds the rich context carries, each given a
               vector by the embedding writer (``EmbeddingsBackend.store_embedding_metadata``)
    plain      the same nine kinds, a vector on none
    empty      nothing

Held here, for each learner: no reply of a registered statement holds a float list; each
node a statement returns equals the node's whole property map, the vector aside; and
the context built from the statements equals, field by field, the context built from the
same statements returning ``properties(n)``.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from contextlib import AsyncExitStack
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j import user_context_queries
from adapters.persistence.neo4j.user_context_queries import (
    RICH_CONTEXT_STATEMENTS,
    build_mega_query_params,
)
from core.constants import EmbeddingGeometry
from core.models.enums.neo_labels import NeoLabel
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

type _Reply = dict[str, Any]  # boundary: one statement's ``result`` map, as the driver hands it
type _Props = dict[str, Any]  # boundary: one returned node's properties

LEARNERS = ["embedded", "plain", "empty"]
MARKS = {name: f"zzzvec{name}" for name in LEARNERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in LEARNERS}

# The nine kinds: the label its node carries, and where its map sits in a reply
# (section, list, the key that holds the node).
KINDS: dict[str, tuple[NeoLabel, str, str, str]] = {
    "task": (NeoLabel.TASK, "entities", "tasks", "entity"),
    "goal": (NeoLabel.GOAL, "entities", "goals", "entity"),
    "habit": (NeoLabel.HABIT, "entities", "habits", "entity"),
    "event": (NeoLabel.EVENT, "entities", "events", "entity"),
    "principle": (NeoLabel.PRINCIPLE, "entities", "principles", "entity"),
    "choice": (NeoLabel.CHOICE, "entities", "choices", "entity"),
    "ku": (NeoLabel.KU, "rich", "knowledge", "ku"),
    "path": (NeoLabel.LEARNING_PATH, "rich", "learning_paths", "path"),
    "step": (NeoLabel.PATH_STEP, "rich", "path_steps", "step"),
}
# The curriculum statement returns its paths and steps under ``entities`` too.
_AGAIN = (("entities", "learning_paths", "entity"), ("entities", "path_steps", "entity"))
# The maps a learner who holds one node of each kind is returned: the nine, two again.
_MAPS_RETURNED = len(KINDS) + len(_AGAIN)

# Curriculum is shared, so each learner who holds some holds their own three. Their uids
# do not carry the learner's mark: the fixture removes them itself.
_FRONTMATTER = {
    "ku": "type: ku\ntitle: Breath Awareness\n",
    "step": (
        "type: path_step\ntitle: Naming A Feeling\nlearning_level: beginner\n"
        "intent: Practise naming\npublication_state: published\n"
    ),
    "path": "type: learning_path\ntitle: Feelings 101\npublication_state: published\n",
}
_PREFIX = {"ku": "ku", "step": "ps", "path": "lp"}
CURRICULUM = {
    learner: {kind: f"{_PREFIX[kind]}.rich-reply-{learner}.{kind}" for kind in _FRONTMATTER}
    for learner in ("embedded", "plain")
}

_LEARNER_EDGES = (
    "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_uid}) MERGE (u)-[m:MASTERED]->(k) "
    "SET m.mastery_score = 0.9, m.mastered_at = datetime(), m.confidence = 0.8 RETURN count(*) AS n",
    "MATCH (lp:LearningPath {uid: $path_uid}), (s:PathStep {uid: $step_uid}) "
    "MERGE (lp)-[:HAS_STEP {sequence: 1}]->(s) RETURN count(*) AS n",
    "MATCH (u:User {uid: $user}), (lp:LearningPath {uid: $path_uid}) "
    "MERGE (u)-[:ENROLLED_IN]->(lp) RETURN count(*) AS n",
    "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_uid}) "
    "MERGE (u)-[:IN_PROGRESS]->(s) RETURN count(*) AS n",
)

# Each statement with every projected node returned as ``properties(n)``: the node's whole
# property map, its vector included. Any projection is put back, whatever it overrides,
# so a statement that left out more than the vector differs from its whole-map twin.
_PROJECTED_NODE = re.compile(r"(\w+) \{\.\*[^}]*\}")
_PROJECTIONS = sum(len(_PROJECTED_NODE.findall(text)) for _, text in RICH_CONTEXT_STATEMENTS)
WHOLE_MAP_STATEMENTS = tuple(
    (name, _PROJECTED_NODE.sub(r"properties(\1)", text)) for name, text in RICH_CONTEXT_STATEMENTS
)


def _vector(uid: str) -> list[float]:
    """A vector of the stored dimension, its own for each uid."""
    seed = int(hashlib.sha256(uid.encode()).hexdigest()[:6], 16)
    return [
        ((seed + 31 * position) % 997) / 997.0 for position in range(EmbeddingGeometry.DIMENSION)
    ]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        driver: AsyncDriver,
        uids: dict[str, dict[str, str]],
    ) -> None:
        self.services = services
        self.driver = driver
        # learner -> kind -> the uid of the learner's node of that kind
        self.uids = uids


async def _seed_curriculum(driver: AsyncDriver, vault: Path, learner: str) -> dict[str, str]:
    ingestion = build_ingestion_service(driver=driver, default_user_uid=INGESTION_TEST_OWNER)
    uids = CURRICULUM[learner]
    for kind, frontmatter in _FRONTMATTER.items():
        path = vault / f"{uids[kind]}.md"
        path.write_text(
            f"---\nuid: {uids[kind]}\n{frontmatter}---\n\nA short body.\n", encoding="utf-8"
        )
        assert (await ingestion.ingest_file(path)).is_ok, uids[kind]
    async with driver.session() as session:
        for statement in _LEARNER_EDGES:
            record = await (
                await session.run(
                    statement,
                    user=UIDS[learner],
                    ku_uid=uids["ku"],
                    path_uid=uids["path"],
                    step_uid=uids["step"],
                )
            ).single()
            assert record is not None and record["n"] == 1, statement
    return dict(uids)


async def _seed_activities(http: httpx.AsyncClient) -> dict[str, str]:
    today = today_in(current_zone())
    return {
        "task": await create(
            http, "tasks", "Sit for two minutes", status="active", due_date=str(today)
        ),
        "goal": await create(
            http, "goals", "Feel steadier", target_date=str(today + timedelta(days=30))
        ),
        "habit": await create(http, "habits", "Morning breath"),
        "event": await create(
            http,
            "events",
            "Evening walk",
            event_date=str(today),
            start_time="18:00",
            end_time="19:00",
        ),
        "principle": await create(http, "principles", "Tell the truth"),
        "choice": await create(http, "choices", "Which class to take"),
    }


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    vault = tmp_path_factory.mktemp("rich_reply_vectors")
    uids: dict[str, dict[str, str]] = {"empty": {}}
    try:
        async with AsyncExitStack() as stack:
            clients = {
                learner: await stack.enter_async_context(
                    signed_in_client(skuel_app, UIDS[learner], MARKS[learner])
                )
                for learner in LEARNERS
            }
            for learner in ("embedded", "plain"):
                uids[learner] = {
                    **await _seed_activities(clients[learner]),
                    **await _seed_curriculum(driver, vault, learner),
                }
            writer = build_production_backends(driver)["embeddings_backend"]
            for kind, uid in uids["embedded"].items():
                stored = await writer.store_embedding_metadata(
                    KINDS[kind][0],
                    uid,
                    _vector(uid),
                    version="rich-reply-test",
                    model="rich-reply-test",
                    text_hash=hashlib.sha256(uid.encode()).hexdigest(),
                )
                assert stored.is_ok and len(stored.value) == 1, (kind, stored)
            yield Env(services, driver, uids)
    finally:
        async with driver.session() as session:
            await session.run(
                "MATCH (n:Entity) WHERE n.uid IN $uids DETACH DELETE n",
                uids=[uid for held in CURRICULUM.values() for uid in held.values()],
            )


async def _replies(
    env: Env, learner: str, statements: tuple[tuple[str, str], ...]
) -> dict[str, _Reply]:
    """Each statement's reply for the learner, as the driver hands it."""
    params = build_mega_query_params(UIDS[learner])
    replies: dict[str, _Reply] = {}
    async with env.driver.session() as session:
        for name, text in statements:
            records = [record async for record in await session.run(text, params)]
            assert len(records) == 1, (name, len(records))
            replies[name] = records[0]["result"]
    return replies


def _node_maps(replies: dict[str, _Reply]) -> list[tuple[str, _Props]]:
    """Every node map in the replies, each with the place it sits at."""
    places = [place[1:] for place in KINDS.values()] + list(_AGAIN)
    return [
        (f"{name}.{section}.{listed}", item[node_key])
        for name, reply in replies.items()
        for section, listed, node_key in places
        for item in reply.get(section, {}).get(listed, [])
    ]


def _float_lists(
    value: Any,  # boundary: any value of a reply
    path: str = "result",
) -> list[tuple[str, int]]:
    """Every list of floats anywhere in a reply: where it sits and how long it is."""
    if isinstance(value, dict):
        return [
            found for key, inner in value.items() for found in _float_lists(inner, f"{path}.{key}")
        ]
    if isinstance(value, list):
        if value and all(isinstance(item, float) for item in value):
            return [(path, len(value))]
        return [found for inner in value for found in _float_lists(inner, f"{path}[]")]
    return []


def _vector_aside(replies: dict[str, _Reply]) -> dict[str, _Reply]:
    """The replies with ``embedding`` taken out of every node map, in place."""
    for _, props in _node_maps(replies):
        props.pop("embedding", None)
    return replies


async def test_each_of_the_nine_kinds_stores_a_vector_only_for_the_embedded_learner(
    env: Env,
) -> None:
    async with env.driver.session() as session:
        rows = [
            dict(record)
            async for record in await session.run(
                "MATCH (n:Entity) WHERE n.uid IN $uids "
                "RETURN n.uid AS uid, size(n.embedding) AS floats",
                uids=[uid for held in env.uids.values() for uid in held.values()],
            )
        ]
    stored = {row["uid"]: row["floats"] for row in rows}

    assert sorted(env.uids["embedded"]) == sorted(KINDS)
    assert sorted(env.uids["plain"]) == sorted(KINDS)
    assert {stored[uid] for uid in env.uids["embedded"].values()} == {EmbeddingGeometry.DIMENSION}
    assert {stored[uid] for uid in env.uids["plain"].values()} == {None}


@pytest.mark.parametrize("learner", LEARNERS)
async def test_no_reply_holds_a_vector(env: Env, learner: str) -> None:
    replies = await _replies(env, learner, RICH_CONTEXT_STATEMENTS)
    maps = _node_maps(replies)

    # every node the learner holds is returned, at each place its kind has
    assert len(maps) == (_MAPS_RETURNED if env.uids[learner] else 0)
    assert {props["uid"] for _, props in maps} == set(env.uids[learner].values())
    assert [found for reply in replies.values() for found in _float_lists(reply)] == []
    assert [place for place, props in maps if props.get("embedding") is not None] == []


@pytest.mark.parametrize("learner", LEARNERS)
async def test_each_returned_node_is_its_whole_map_but_for_the_vector(
    env: Env, learner: str
) -> None:
    replies = await _replies(env, learner, RICH_CONTEXT_STATEMENTS)
    whole = await _replies(env, learner, WHOLE_MAP_STATEMENTS)

    # the whole maps are the stored nodes: each of the embedded learner's holds its vector
    assert len(KINDS) == _PROJECTIONS
    vectors = _float_lists(whole)
    assert len(vectors) == (_MAPS_RETURNED if learner == "embedded" else 0)
    assert {floats for _, floats in vectors} <= {EmbeddingGeometry.DIMENSION}
    assert _vector_aside(replies) == _vector_aside(whole)


@pytest.mark.parametrize("learner", LEARNERS)
async def test_the_built_context_is_the_one_the_whole_maps_build(
    env: Env, learner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = env.services.context.context_builder
    with time_machine.travel(datetime.now().timestamp(), tick=False):
        built = await builder.build_rich(UIDS[learner])
        monkeypatch.setattr(user_context_queries, "RICH_CONTEXT_STATEMENTS", WHOLE_MAP_STATEMENTS)
        from_whole_maps = await builder.build_rich(UIDS[learner])
    assert built.is_ok, built
    assert from_whole_maps.is_ok, from_whole_maps
    context, reference = built.value, from_whole_maps.value

    held = env.uids[learner]
    assert context.unread_rich_nodes == ()
    assert {
        kind: [item["entity"].uid for item in context.entities_rich.get(KINDS[kind][2], [])]
        for kind in ("task", "goal", "habit", "event", "principle", "choice")
        if held
    } == {
        kind: [held[kind]]
        for kind in ("task", "goal", "habit", "event", "principle", "choice")
        if held
    }
    assert list(context.knowledge_units_rich) == ([held["ku"]] if held else [])
    assert [item["path"].uid for item in context.enrolled_paths_rich] == (
        [held["path"]] if held else []
    )
    assert [item["step"].uid for item in context.active_path_steps_rich] == (
        [held["step"]] if held else []
    )
    assert [
        field.name
        for field in dataclasses.fields(context)
        if getattr(context, field.name) != getattr(reference, field.name)
    ] == []
