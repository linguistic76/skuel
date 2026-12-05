#!/usr/bin/env python3
"""Ask the configured Neo4j graph which server it is — read-only.

Prints, for the graph ``NEO4J_URI`` names: the kernel and edition
``dbms.components()`` reports; the planner version, runtime version and Cypher
language from the root of an ``EXPLAIN RETURN 1``; the database's default
language; the server agent and the Bolt version the driver negotiated; the
driver's own version; and, beside them, the server pin
(``infrastructure/docker-compose.yml``). On AuraDB the kernel is a label
(``5.27-aura``) and the plan names the engine that ran; ADR-067 § 3a's table says
which server answers where.

Every statement is a read in a read session, and the graph is opened with no
migration record required (``Neo4jConnection(requires=())``): the read asks the
server, not its data, so it neither refuses an un-migrated graph nor stamps an
empty one.

It opens the CONFIGURED graph, with the credentials the credential store holds.
Pointed at a container instead:

    SKUEL_CREDENTIAL_BACKEND=env NEO4J_URI=bolt://127.0.0.1:<port> \\
        NEO4J_USERNAME=neo4j NEO4J_PASSWORD=<any> ./dev neo4j-identity

Usage:
    uv run python scripts/neo4j_server_identity.py
"""

from __future__ import annotations

from core.utils.process_clock import pin_process_clock_to_utc

pin_process_clock_to_utc()  # the UTC arc's bridge: before any clock read (ADR-089)

import asyncio
import sys
from typing import TYPE_CHECKING

import neo4j

from adapters.persistence.neo4j.server_identity import ServerIdentity, read_server_identity
from core.utils.exception_types import NEO4J_EXCEPTIONS
from scripts.neo4j_pin import neo4j_image_from_compose

if TYPE_CHECKING:
    from neo4j import AsyncDriver


def render(identity: ServerIdentity, *, pin: str, driver_version: str) -> list[str]:
    """The identity as aligned lines, each naming the read it came from."""
    rows = [
        (
            "kernel (dbms.components)",
            f"{identity.kernel}, edition {identity.edition}, "
            f"Cypher {', '.join(identity.cypher_versions)}",
        ),
        (
            "planner / runtime (EXPLAIN RETURN 1)",
            f"{identity.planner_version} / {identity.runtime_version}, "
            f"planned in Cypher {identity.plan_language}",
        ),
        ("default language (SHOW DATABASES)", f"{identity.default_language} ({identity.database})"),
        ("server agent / Bolt", f"{identity.agent}, Bolt {identity.bolt_version}"),
        ("driver", f"neo4j {driver_version}"),
        ("pin (infrastructure/docker-compose.yml)", pin),
    ]
    width = max(len(label) for label, _ in rows)
    return [f"  {label:<{width}}  {value}" for label, value in rows]


async def identity_lines(driver: AsyncDriver) -> list[str]:
    """Read the server behind ``driver`` and render it beside the pin."""
    identity = await read_server_identity(driver)
    return render(identity, pin=neo4j_image_from_compose(), driver_version=neo4j.__version__)


async def run() -> int:
    """Open the configured graph, read which server it is, print it."""
    from adapters.persistence.neo4j.neo4j_connection import Neo4jConnection

    connection = Neo4jConnection(requires=())
    print(f"Asking {connection.uri} which server it is (read-only)...", file=sys.stderr)
    try:
        driver = await connection.connect()
        lines = await identity_lines(driver)
    except (RuntimeError, *NEO4J_EXCEPTIONS) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    finally:
        await connection.close()
    print("\n".join(lines))
    return 0


def main() -> None:
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
