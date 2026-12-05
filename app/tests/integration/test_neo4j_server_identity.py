"""
``./dev neo4j-identity`` against the pinned container.

The command asks a server which it is in two ways that disagree on AuraDB (the
kernel label ``dbms.components()`` reports, and the planner and runtime versions
at the root of a plan). On the pinned image both must name the pin's version —
if either does not, the read is reading the wrong thing, and the table in
ADR-067 § 3a that cites it would be wrong too.

The command opens the configured graph; these tests hand it the shared
container's driver instead, so they never read a credential store or ``.env``.
"""

import neo4j
import pytest
from neo4j import AsyncDriver

from adapters.persistence.neo4j.server_identity import read_server_identity
from scripts.neo4j_server_identity import identity_lines
from tests.integration._neo4j_pin import NEO4J_IMAGE, NEO4J_SERVER_VERSION


@pytest.mark.asyncio
async def test_the_kernel_and_the_planner_both_name_the_pin(neo4j_driver: AsyncDriver) -> None:
    identity = await read_server_identity(neo4j_driver)

    assert identity.kernel == NEO4J_SERVER_VERSION
    assert identity.planner_version == NEO4J_SERVER_VERSION
    assert identity.runtime_version == NEO4J_SERVER_VERSION
    assert identity.agent == f"Neo4j/{NEO4J_SERVER_VERSION}"
    assert identity.edition == "community"


@pytest.mark.asyncio
async def test_it_reads_the_language_the_database_defaults_to(neo4j_driver: AsyncDriver) -> None:
    identity = await read_server_identity(neo4j_driver)

    assert identity.database == "neo4j"
    assert identity.default_language in {"CYPHER 5", "CYPHER 25"}
    assert identity.plan_language in identity.cypher_versions
    assert identity.default_language == f"CYPHER {identity.plan_language}"
    assert identity.bolt_version.startswith("5.")


@pytest.mark.asyncio
async def test_the_command_prints_each_read_beside_the_pin(neo4j_driver: AsyncDriver) -> None:
    text = "\n".join(await identity_lines(neo4j_driver))

    assert f"{NEO4J_SERVER_VERSION}, edition community" in text
    assert f"{NEO4J_SERVER_VERSION} / {NEO4J_SERVER_VERSION}, planned in Cypher" in text
    assert f"Neo4j/{NEO4J_SERVER_VERSION}, Bolt 5." in text
    assert f"neo4j {neo4j.__version__}" in text
    assert NEO4J_IMAGE in text
