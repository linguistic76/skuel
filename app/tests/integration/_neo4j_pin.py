"""
The pinned Neo4j server image every integration container starts.

The pin is authored once, in ``infrastructure/docker-compose.yml``, and read once,
by ``scripts/neo4j_pin.py`` (ADR-067 § 3a): every integration container
(``conftest``'s shared one, its per-module scratch one, the app fixture's own, the
APOC-lockdown suite's) starts the image named here, and the version canary asserts
the running server reports exactly it. A floating, suffixed or missing tag fails
the reader at import, so the integration session fails rather than falls back.

``running_kernel_version`` is the other half of the comparison: what the server
on the far end of a driver actually reports. The version canary compares the
two, and the ``skuel_app`` fixture refuses to yield an app whose driver reports
anything else — an AuraDB kernel reports ``5.27-aura``, never a calendar tag.
"""

from typing import TYPE_CHECKING

from scripts.neo4j_pin import neo4j_image_from_compose, server_version

if TYPE_CHECKING:
    from neo4j import AsyncDriver


NEO4J_IMAGE: str = neo4j_image_from_compose()
"""``neo4j:2031.02.3``-shaped tag every integration container starts."""

NEO4J_SERVER_VERSION: str = server_version(NEO4J_IMAGE)
"""What ``CALL dbms.components()`` must report for the running container."""


async def running_kernel_version(driver: AsyncDriver) -> str:
    """The ``Neo4j Kernel`` version the server behind ``driver`` reports.

    ``CALL dbms.components()`` is the one procedure that names the server
    itself rather than its data, and it is callable on every deployment shape
    (container, self-host, AuraDB) — which is what makes it usable as a
    "which graph am I talking to" probe.
    """
    async with driver.session() as session:
        result = await session.run(
            "CALL dbms.components() "
            "YIELD name, versions "
            "WHERE name = 'Neo4j Kernel' "
            "RETURN versions[0] AS version"
        )
        record = await result.single()
    assert record is not None, "dbms.components() reported no 'Neo4j Kernel' component"
    return str(record["version"])
