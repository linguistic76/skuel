"""
Which server is behind a driver — read-only.

A server names itself in more than one place, and on AuraDB the places disagree:
``dbms.components()`` reports the kernel AuraDB labels its deployment with
(``5.27-aura``), while the root of any plan reports the planner and runtime that
actually ran (a calendar version). So the read takes both, plus the language a
plan was planned in, the database's default language, the server agent and the
Bolt version the driver negotiated. Every statement is a read in a read session;
nothing is written, and no migration record is asked for.

Consumers: ``scripts/neo4j_server_identity.py`` (``./dev neo4j-identity``) and its
integration test against the pinned container.

See: /docs/decisions/ADR-067-dependency-upgrade-policy.md § 3a
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from neo4j import READ_ACCESS

if TYPE_CHECKING:
    from neo4j import AsyncDriver

_COMPONENTS = "CALL dbms.components() YIELD name, versions, edition RETURN name, versions, edition"

# The smallest statement with a plan: its root carries the planner and runtime versions.
_PLAN = "EXPLAIN RETURN 1"

_DATABASES = "SHOW DATABASES YIELD name, defaultLanguage"


@dataclass(frozen=True)
class ServerIdentity:
    """What the server behind a driver says it is."""

    kernel: str
    edition: str
    cypher_versions: tuple[str, ...]
    planner_version: str
    runtime_version: str
    plan_language: str
    database: str
    default_language: str
    agent: str
    bolt_version: str


async def read_server_identity(driver: AsyncDriver) -> ServerIdentity:
    """Ask the server behind ``driver`` which it is, in one read session on its home database."""
    async with driver.session(default_access_mode=READ_ACCESS) as session:
        components = await (await session.run(_COMPONENTS)).data()
        summary = await (await session.run(_PLAN)).consume()
        databases = await (await session.run(_DATABASES)).data()
    by_name = {str(row["name"]): row for row in components}
    kernel = by_name.get("Neo4j Kernel", {})
    cypher = by_name.get("Cypher", {})
    plan_args = summary.plan["args"] if summary.plan else {}
    database = summary.database or ""
    default_language = next(
        (str(row["defaultLanguage"]) for row in databases if row["name"] == database), ""
    )
    return ServerIdentity(
        kernel=str((kernel.get("versions") or [""])[0]),
        edition=str(kernel.get("edition", "")),
        cypher_versions=tuple(str(version) for version in cypher.get("versions") or ()),
        planner_version=str(plan_args.get("planner-version", "")),
        runtime_version=str(plan_args.get("runtime-version", "")),
        plan_language=str(plan_args.get("version", "")),
        database=database,
        default_language=default_language,
        agent=str(summary.server.agent),
        bolt_version=str(summary.server.protocol_version),
    )
