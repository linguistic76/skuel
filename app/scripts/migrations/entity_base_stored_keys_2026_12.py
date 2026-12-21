#!/usr/bin/env python3
"""
Stored keys the Entity base stopped writing
===========================================

The Entity-base arc (``docs/roadmap/entity-base.md``) takes the Ku's shape off
the ``Entity`` base. When a default or a field leaves a type, the nodes written
before still hold the key. Nothing reads it and no read refuses it; this script
takes it off, once, on a person's word.

Each entry of ``REMOVALS`` names one key, the entity types it leaves, and (when
only one stored value is the leftover) that value. A row of the arc that takes
a field off a type adds its entry here.

The census (no flag) prints, per entry and per type, how many nodes hold the
key; it writes nothing. ``--confirm`` removes the key from those nodes and
prints the census again, which must read 0. A second run finds nothing: the
script is safe to run again. It writes no ``:MigrationRecord``: a leftover key
breaks no read, so no boot guard waits on this.

Usage:
    uv run scripts/migrations/entity_base_stored_keys_2026_12.py            # census
    uv run scripts/migrations/entity_base_stored_keys_2026_12.py --confirm  # write
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.utils.process_clock import pin_process_clock_to_utc

pin_process_clock_to_utc()  # before any clock read (ADR-089)

from core.models.enums.entity_enums import ContentOrigin, Domain, EntityType
from core.models.enums.neo_labels import NeoLabel

if TYPE_CHECKING:
    from neo4j import AsyncDriver

# boundary: one Cypher row — a type name and a count
Row = dict[str, Any]

_ENTITY = NeoLabel.ENTITY.value
_KEY_SHAPE = re.compile(r"^[a-z_]+$")


@dataclass(frozen=True)
class Removal:
    """One key leaving the nodes of some entity types.

    ``only_value`` narrows the removal to nodes holding exactly that value:
    the default the base used to write, where the key itself stays a field.
    """

    key: str
    types: tuple[EntityType, ...]
    why: str
    only_value: str | None = None

    def __post_init__(self) -> None:
        # The key is written into the statement's text; it is a field name, never input.
        if not _KEY_SHAPE.fullmatch(self.key):
            raise ValueError(f"{self.key!r} is not a property name")

    def _where(self) -> str:
        held = (
            f"n.{self.key} = $value" if self.only_value is not None else f"n.{self.key} IS NOT NULL"
        )
        return f"MATCH (n:{_ENTITY}) WHERE n.entity_type IN $types AND {held}"

    def census_query(self) -> str:
        return f"{self._where()} RETURN n.entity_type AS type, count(n) AS nodes ORDER BY type"

    def remove_query(self) -> str:
        return f"{self._where()} REMOVE n.{self.key} RETURN count(n) AS removed"

    def params(self) -> dict[str, Any]:
        return {
            "types": [entity_type.value for entity_type in self.types],
            "value": self.only_value,
        }

    def label(self) -> str:
        suffix = f" = {self.only_value!r}" if self.only_value is not None else ""
        return f"{self.key}{suffix}"


# A person's own content and the reports about it. The base wrote
# ``domain: "knowledge"`` on each at creation; no person chose it. Curriculum and
# curated types are left: a content-vault file may author the word.
_PERSONAL_TYPES = tuple(
    entity_type
    for entity_type in EntityType
    if entity_type.content_origin() in (ContentOrigin.USER_CREATED, ContentOrigin.REPORT)
)

REMOVALS: tuple[Removal, ...] = (
    Removal(
        key="domain",
        types=_PERSONAL_TYPES,
        only_value=Domain.KNOWLEDGE.value,
        why="row 6: no category is stored as no category; 'knowledge' was the base's default",
    ),
)


async def _fetch(driver: AsyncDriver, query: str, params: dict[str, Any]) -> list[Row]:
    async with driver.session() as session:
        result = await session.run(query, params)
        return [dict(record) async for record in result]


async def census(driver: AsyncDriver) -> dict[str, dict[str, int]]:
    """Per removal, the nodes that hold its key, by entity type. Prints what it reads."""
    counts: dict[str, dict[str, int]] = {}
    for removal in REMOVALS:
        rows = await _fetch(driver, removal.census_query(), removal.params())
        by_type = {str(row["type"]): int(row["nodes"]) for row in rows}
        counts[removal.label()] = by_type
        print(f"\n{removal.label()}  ({removal.why})")
        if not by_type:
            print("  no node holds it")
        for type_name, nodes in by_type.items():
            print(f"  {type_name}: {nodes}")
    return counts


async def remove(driver: AsyncDriver) -> int:
    """Take every listed key off its nodes; the number of nodes changed."""
    changed = 0
    for removal in REMOVALS:
        rows = await _fetch(driver, removal.remove_query(), removal.params())
        changed += int(rows[0]["removed"]) if rows else 0
    return changed


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Remove stored keys the Entity base no longer writes"
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Write (default is a census: print every count, change nothing)",
    )
    args = parser.parse_args()

    from adapters.persistence.neo4j.neo4j_connection import Neo4jConnection

    driver = await Neo4jConnection().connect()
    try:
        print("=== BEFORE ===")
        before = await census(driver)
        total = sum(sum(by_type.values()) for by_type in before.values())
        print(f"\nWould change: {total} node(s)")
        if not args.confirm:
            print("\nCENSUS ONLY — nothing written. Re-run with --confirm to write.")
            return 0
        if total == 0:
            print("\nNothing to do.")
            return 0
        changed = await remove(driver)
        print(f"\nChanged: {changed} node(s)")
        print("\n=== AFTER ===")
        after = await census(driver)
        if any(after.values()):
            print("\nFAILED: a listed key is still stored.")
            return 1
        print("\nOK: no listed key is stored.")
        return 0
    finally:
        await driver.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
