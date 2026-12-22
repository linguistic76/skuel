"""Lateral targets are filtered to the caller's audience (ADR-085 G4).

``LateralRelationshipService.get_lateral_relationships`` gates the ANCHOR (the
entity the caller asked about) via ``_verify_entity_access`` — on the shared
path, with no verifier, it must be curriculum — but a lateral edge can join
that anchor to ANY node, so the backend query ties each target to the caller
with the far-node rule (``build_far_node_clause``). These tests pin that rule on
the real backend against the real graph, from a curriculum anchor (the shape a
ku / ps / lp route reads): a target is returned to its owner whichever way the
graph spells ownership (``user_uid`` on an activity, an ``OWNS`` edge alone on a node
with no ``user_uid``), published ownerless (curriculum-shaped) targets
are returned to everyone, a draft is returned to nobody, and an anonymous read
keeps only the published ownerless ones (fail-closed).

Fixture shapes mirror the live writers but one: activity nodes persist ``user_uid``
as a plain string alongside ``:Entity:<Domain>`` labels (the CRUD create door);
curriculum nodes carry no ``user_uid`` at all (SHARED — ingestion drops the owner for
curriculum types); the foreign Exercise is owned by an ``(:User)-[:OWNS]->`` edge
alone, which no door writes on an exercise (ADR-091) — the far-node rule reads the edge
on any node, and this one stands for every node owned by edge alone; a draft is marked ``publication_state: draft``; lateral edges carry an
ISO-string ``created_at`` (both the service and the edge-YAML ingestion door
stamp that shape).
"""

from __future__ import annotations

from datetime import datetime

import pytest
import pytest_asyncio

from core.models.relationship_names import RelationshipName
from core.services.lateral_relationships.lateral_relationship_service import (
    LateralRelationshipService,
)
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = pytest.mark.asyncio(loop_scope="session")

ANCHOR_UID = "ku.aud.anchor"
MINE_UID = "goal.aud-mine"
FOREIGN_UID = "goal.aud-foreign"
CURRICULUM_UID = "ku.aud-shared"
DRAFT_UID = "ku.aud-draft"
FOREIGN_EXERCISE_UID = "ex.aud-foreign"
_FIXTURE_UIDS = [
    ANCHOR_UID,
    MINE_UID,
    FOREIGN_UID,
    CURRICULUM_UID,
    DRAFT_UID,
    FOREIGN_EXERCISE_UID,
]

OWNER = seed_user_uid("test_123")
OTHER = seed_user_uid("test_456")


@pytest.fixture
def service(neo4j_driver) -> LateralRelationshipService:
    """The real service over the real backend — nothing stubbed."""
    return LateralRelationshipService(
        backend=build_production_backends(neo4j_driver)["lateral_relationship_backend"]
    )


@pytest_asyncio.fixture(loop_scope="session")
async def lateral_neighbourhood(neo4j_driver):
    """A curriculum anchor with five RELATED_TO neighbours: two owned goals, the other
    user's Exercise (owned by an ``OWNS`` edge alone, no ``user_uid``), one published
    ownerless Ku and one draft Ku."""
    stamp = datetime.now().isoformat()
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MERGE (o:User {uid: $other})
            CREATE (a:Entity:Ku {uid: $anchor, title: 'Anchor concept', entity_type: 'ku', created_at: datetime(), updated_at: datetime()})
            CREATE (m:Entity:Goal {uid: $mine, title: 'My goal',
                                   entity_type: 'goal', user_uid: $owner, created_at: datetime(), updated_at: datetime()})
            CREATE (f:Entity:Goal {uid: $foreign, title: 'Someone elses goal',
                                   entity_type: 'goal', user_uid: $other, created_at: datetime(), updated_at: datetime()})
            CREATE (x:Entity:Exercise {uid: $foreign_exercise, title: 'Someone elses exercise',
                                       entity_type: 'exercise', scope: 'curriculum', created_at: datetime(), updated_at: datetime()})
            CREATE (o)-[:OWNS]->(x)
            CREATE (k:Entity {uid: $curriculum, title: 'Shared concept',
                              entity_type: 'ku', created_at: datetime(), updated_at: datetime()})
            CREATE (d:Entity:Ku {uid: $draft, title: 'Draft concept', entity_type: 'ku',
                                 publication_state: 'draft', created_at: datetime(), updated_at: datetime()})
            CREATE (a)-[:RELATED_TO {created_at: $stamp}]->(m)
            CREATE (a)-[:RELATED_TO {created_at: $stamp}]->(f)
            CREATE (a)-[:RELATED_TO {created_at: $stamp}]->(x)
            CREATE (a)-[:RELATED_TO {created_at: $stamp}]->(k)
            CREATE (a)-[:RELATED_TO {created_at: $stamp}]->(d)
            """,
            anchor=ANCHOR_UID,
            mine=MINE_UID,
            foreign=FOREIGN_UID,
            foreign_exercise=FOREIGN_EXERCISE_UID,
            curriculum=CURRICULUM_UID,
            draft=DRAFT_UID,
            owner=OWNER,
            other=OTHER,
            stamp=stamp,
        )
    yield
    async with neo4j_driver.session() as session:
        # The OTHER User node is the suite's shared fixture user (conftest ensures it);
        # only the Exercise's OWNS edge is this fixture's, and it goes with the Exercise.
        await session.run(
            "MATCH (n:Entity) WHERE n.uid IN $uids DETACH DELETE n", uids=_FIXTURE_UIDS
        )


def _target_uids(items) -> set[str]:
    return {item["target_uid"] for item in items}


class TestTargetAudience:
    async def test_a_reader_sees_their_own_and_ownerless_targets_but_not_foreign_ones(
        self, service, lateral_neighbourhood
    ):
        """A reader gets their own goal and the published curriculum; the foreign goal,
        the foreign exercise (owned by edge, not ``user_uid``) and the draft are withheld."""
        result = await service.get_lateral_relationships(
            ANCHOR_UID,
            relationship_types=[RelationshipName.RELATED_TO],
            direction="both",
            user_uid=OWNER,
        )

        assert not result.is_error, result.expect_error()
        # Positive controls (own goal and curriculum present) and the withhold
        # in one set — an over-broad filter that dropped everything would fail
        # here too.
        assert _target_uids(result.value) == {MINE_UID, CURRICULUM_UID}

    async def test_target_owner_sees_their_own_entity(self, service, lateral_neighbourhood):
        """The SAME read for the foreign goal's owner returns it, and their exercise
        through its ``OWNS`` edge, and withholds the first reader's — the filter is
        per-caller audience, not a blanket drop of owned targets."""
        result = await service.get_lateral_relationships(
            ANCHOR_UID,
            relationship_types=[RelationshipName.RELATED_TO],
            direction="both",
            user_uid=OTHER,
        )

        assert not result.is_error, result.expect_error()
        assert _target_uids(result.value) == {FOREIGN_UID, FOREIGN_EXERCISE_UID, CURRICULUM_UID}

    async def test_anonymous_read_keeps_only_ownerless_targets(
        self, service, lateral_neighbourhood
    ):
        """No user → fail-closed: every owned target and the draft drop, published
        curriculum survives."""
        result = await service.get_lateral_relationships(
            ANCHOR_UID,
            relationship_types=[RelationshipName.RELATED_TO],
            direction="both",
        )

        assert not result.is_error, result.expect_error()
        assert _target_uids(result.value) == {CURRICULUM_UID}
