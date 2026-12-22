"""``build_semantic_merge`` keeps one link per pair and edge type, and every reading written onto it.

A predicate is a reading of the link it maps onto (``to_neo4j_name()``). The statement merges
the pair's one edge of that type — the owner's link when there is one — and adds the predicate
to the edge's ``semantic_types``: once, after the readings already there. On a link that
already exists it sets the readings and ``confidence`` (one per link, the latest write's) and
nothing else; the rest of the metadata is the write that creates the link. Both endpoints are
``MATCH``ed, so a triple naming a uid that names no node creates no node and returns no row.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from neo4j import AsyncDriver

from adapters.persistence.neo4j.query.cypher.semantic_queries import build_semantic_merge
from core.infrastructure.relationships.semantic_relationships import (
    RelationshipMetadata,
    SemanticRelationshipType,
    SemanticTriple,
)
from core.models.enums.entity_enums import EntityType

pytestmark = pytest.mark.asyncio(loop_scope="session")

SUBJECT = "ku.semantic-merge.subject"
OBJECT = "ku.semantic-merge.object"
ABSENT_UID = "ku.semantic-merge.absent"
_UIDS = [SUBJECT, OBJECT, ABSENT_UID]
THEORY = SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING
PRACTICE = SemanticRelationshipType.REQUIRES_PRACTICAL_APPLICATION
_EDGE = THEORY.to_neo4j_name().value  # PRACTICE maps onto the same edge type

_EDGES_BETWEEN = """
MATCH (a:Entity {uid: $a})-[r]->(b:Entity {uid: $b})
WHERE type(r) = $rel
RETURN properties(r) AS p
"""
# Unlabeled: a bare node the MERGE created would carry no label.
_NODES_ON_UID = "MATCH (n {uid: $uid}) RETURN count(n) AS nodes"


async def _edges(driver: AsyncDriver) -> list[dict[str, Any]]:  # boundary: edge property maps
    async with driver.session() as session:
        rows = await (await session.run(_EDGES_BETWEEN, a=SUBJECT, b=OBJECT, rel=_EDGE)).data()
    return [dict(row["p"]) for row in rows]


async def _merge(
    driver: AsyncDriver,
    predicate: SemanticRelationshipType,
    obj: str = OBJECT,
    metadata: RelationshipMetadata | None = None,
) -> list[Any]:  # boundary: driver records
    query, params = build_semantic_merge(
        SemanticTriple(
            subject=SUBJECT,
            predicate=predicate,
            object=obj,
            metadata=metadata or RelationshipMetadata(confidence=0.9),
        )
    )
    async with driver.session() as session:
        return [record async for record in await session.run(query, params)]


@pytest_asyncio.fixture(loop_scope="session")
async def two_kus(neo4j_driver):
    async with neo4j_driver.session() as session:
        await session.run("MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=_UIDS)
        await session.run(
            """
            CREATE (:Entity:Ku {uid: $subject, title: 'Subject', entity_type: $ku, created_at: datetime(), updated_at: datetime()})
            CREATE (:Entity:Ku {uid: $object, title: 'Object', entity_type: $ku, created_at: datetime(), updated_at: datetime()})
            """,
            subject=SUBJECT,
            object=OBJECT,
            ku=EntityType.KU.value,
        )
    yield
    async with neo4j_driver.session() as session:
        await session.run("MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=_UIDS)


@pytest.mark.usefixtures("two_kus")
async def test_two_readings_of_one_edge_type_are_one_link_holding_both(neo4j_driver) -> None:
    """No reading is lost: a second predicate of the same edge type joins the first."""
    assert len(await _merge(neo4j_driver, THEORY)) == 1
    assert len(await _merge(neo4j_driver, PRACTICE)) == 1

    edges = await _edges(neo4j_driver)
    assert len(edges) == 1
    assert edges[0]["semantic_types"] == [THEORY.value, PRACTICE.value]


@pytest.mark.usefixtures("two_kus")
async def test_a_reading_written_again_is_held_once_in_its_first_place(neo4j_driver) -> None:
    """The readings are a set kept in write order: a repeat neither duplicates nor moves."""
    await _merge(neo4j_driver, THEORY)
    await _merge(neo4j_driver, PRACTICE)
    await _merge(neo4j_driver, THEORY, metadata=RelationshipMetadata(confidence=0.6))

    edges = await _edges(neo4j_driver)
    assert [edge["semantic_types"] for edge in edges] == [[THEORY.value, PRACTICE.value]]
    assert edges[0]["confidence"] == 0.6  # one confidence per link: the latest write's


@pytest.mark.usefixtures("two_kus")
async def test_a_new_link_carries_the_writes_metadata(neo4j_driver) -> None:
    await _merge(
        neo4j_driver,
        THEORY,
        metadata=RelationshipMetadata(confidence=0.8, source="tasks_service_explicit", notes="n"),
    )

    edges = await _edges(neo4j_driver)
    assert len(edges) == 1
    edge = edges[0]
    assert edge["semantic_types"] == [THEORY.value]
    assert (edge["confidence"], edge["strength"]) == (0.8, 1.0)
    assert (edge["source"], edge["notes"]) == ("tasks_service_explicit", "n")
    assert isinstance(edge["created_at"], str)


@pytest.mark.usefixtures("two_kus")
async def test_a_reading_onto_an_existing_link_sets_the_readings_and_confidence_only(
    neo4j_driver,
) -> None:
    """The owner's link stays the owner's: its own properties are left as they were."""
    link = {
        "proficiency_required": "intermediate",
        "priority": 1,
        "source": "research",
        "strength": 0.4,
        "created_at": "2000-01-01T00:00:00+00:00",
        "confidence": 0.5,
    }
    async with neo4j_driver.session() as session:
        await session.run(
            f"MATCH (a:Entity {{uid: $a}}), (b:Entity {{uid: $b}}) CREATE (a)-[r:{_EDGE}]->(b) "
            "SET r = $link",
            a=SUBJECT,
            b=OBJECT,
            link=link,
        )

    await _merge(
        neo4j_driver,
        PRACTICE,
        metadata=RelationshipMetadata(confidence=0.9, source="goals_service_explicit", notes="n"),
    )

    edges = await _edges(neo4j_driver)
    assert len(edges) == 1
    changed = {key: value for key, value in edges[0].items() if link.get(key, object()) != value}
    assert changed == {"semantic_types": [PRACTICE.value], "confidence": 0.9}


@pytest.mark.usefixtures("two_kus")
async def test_an_absent_endpoint_creates_nothing_and_returns_no_row(neo4j_driver) -> None:
    assert await _merge(neo4j_driver, THEORY, ABSENT_UID) == []
    async with neo4j_driver.session() as session:
        record = await (await session.run(_NODES_ON_UID, uid=ABSENT_UID)).single()
    assert record is not None and record["nodes"] == 0
