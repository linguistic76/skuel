"""`PsBackend.query_prerequisite_uids` — one round trip for a category's prerequisites.

The adaptive service reads a whole category's REQUIRES_KNOWLEDGE targets in one
statement and treats every requested uid as a key, so the contract pinned here is
the map's shape: a step with no prerequisites maps to ``[]`` (not absent), a step
with two maps to both, and a uid the graph does not hold is absent.
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from adapters.persistence.neo4j.backends.curriculum_backends import PsBackend
from tests.helpers.production_backends import build_production_backends

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def backend(neo4j_driver) -> PsBackend:
    async with neo4j_driver.session() as session:
        await session.run("MATCH (n:Entity) WHERE n.uid STARTS WITH 'ps.prereq-' DETACH DELETE n")
        await session.run(
            """
            CREATE (root:Entity:PathStep {uid: 'ps.prereq-root', entity_type: 'path_step', title: 'ps.prereq-root', created_at: datetime(), updated_at: datetime()})
            CREATE (a:Entity:PathStep {uid: 'ps.prereq-a', entity_type: 'path_step', title: 'ps.prereq-a', created_at: datetime(), updated_at: datetime()})
            CREATE (b:Entity:PathStep {uid: 'ps.prereq-b', entity_type: 'path_step', title: 'ps.prereq-b', created_at: datetime(), updated_at: datetime()})
            CREATE (leaf:Entity:PathStep {uid: 'ps.prereq-leaf', entity_type: 'path_step', title: 'ps.prereq-leaf', created_at: datetime(), updated_at: datetime()})
            CREATE (leaf)-[:REQUIRES_KNOWLEDGE]->(a)
            CREATE (leaf)-[:REQUIRES_KNOWLEDGE]->(b)
            CREATE (a)-[:REQUIRES_KNOWLEDGE]->(root)
            """
        )
    yield build_production_backends(neo4j_driver)["ps_backend"]
    async with neo4j_driver.session() as session:
        await session.run("MATCH (n:Entity) WHERE n.uid STARTS WITH 'ps.prereq-' DETACH DELETE n")


@pytest.mark.asyncio
async def test_every_requested_step_is_a_key_and_only_its_own_prerequisites(backend) -> None:
    result = await backend.query_prerequisite_uids(
        ["ps.prereq-root", "ps.prereq-a", "ps.prereq-leaf", "ps_prereq_missing"]
    )

    assert result.is_ok
    prerequisites = result.value
    assert prerequisites["ps.prereq-root"] == []  # no prerequisites → an EMPTY list, not absent
    assert prerequisites["ps.prereq-a"] == ["ps.prereq-root"]
    assert sorted(prerequisites["ps.prereq-leaf"]) == ["ps.prereq-a", "ps.prereq-b"]
    assert "ps_prereq_missing" not in prerequisites  # no node → no key (not asked ≠ none)
    assert "ps.prereq-b" not in prerequisites  # only the requested uids come back


@pytest.mark.asyncio
async def test_an_empty_request_is_an_empty_map(backend) -> None:
    result = await backend.query_prerequisite_uids([])

    assert result.is_ok
    assert result.value == {}
