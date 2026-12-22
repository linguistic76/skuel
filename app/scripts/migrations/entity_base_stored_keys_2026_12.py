#!/usr/bin/env python3
"""
Stored keys no model declares
=============================

The Entity-base arc (``docs/roadmap/done/entity-base.md``) takes the Ku's shape off
the ``Entity`` base. A node may hold a key its type's model does not declare,
or a value no door accepts. No read refuses either; this script takes each
off, on a person's word.

Each entry of ``REMOVALS`` names one key, the entity types it leaves, and (when
only one stored value is unwanted) that value. A field declared on fewer types
is one more entry here, its types read from the models: every type whose model
neither declares a field of that name nor registers it as node state.

The census (no flag) prints, per entry and per type, how many nodes hold the
key and how many of those hold more than an empty value (text, or a number
above 0), which the removal takes too; its own statements only read.
``--confirm`` removes the key from those nodes and prints the census again,
which must read 0. A second run finds
nothing: the script is safe to run again. It writes no ``:MigrationRecord`` of
its own: a leftover key breaks no read, so no boot guard waits on this.

The graph is opened as every script opens it (``Neo4jConnection.connect``), so
the connection's data-version guard runs first: it refuses a graph whose
records are not applied and stamps an empty one (ADR-089).

Usage:
    uv run scripts/migrations/entity_base_stored_keys_2026_12.py            # census
    uv run scripts/migrations/entity_base_stored_keys_2026_12.py --confirm  # write
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import re
import sys
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.utils.process_clock import pin_process_clock_to_utc

pin_process_clock_to_utc()  # before any clock read (ADR-089)

from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import Domain, EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.node_state import node_state

if TYPE_CHECKING:
    from neo4j import AsyncDriver

# boundary: one Cypher row — a type name and a count
Row = dict[str, Any]
#: A statement's parameters: the type names, the one value, the lock token.
QueryParams = dict[str, list[str] | str | None]

_ENTITY = NeoLabel.ENTITY.value
_KEY_SHAPE = re.compile(r"^[a-z_]+$")
#: Set and removed in one statement: the write that takes a node's lock.
_LOCK = "_sg_lock"


@dataclass(frozen=True)
class Removal:
    """One key leaving the nodes of some entity types.

    ``only_value`` narrows the removal to nodes holding exactly that value,
    where the key itself stays a field of the type.
    """

    key: str
    types: tuple[EntityType, ...]
    why: str
    only_value: str | None = None

    def __post_init__(self) -> None:
        # The key is written into the statement's text; it is a field name, never input.
        if not _KEY_SHAPE.fullmatch(self.key):
            raise ValueError(f"{self.key!r} is not a property name")

    def _held(self) -> str:
        if self.only_value is not None:
            return f"n.{self.key} = $value"
        return f"n.{self.key} IS NOT NULL"

    def _where(self) -> str:
        return f"MATCH (n:{_ENTITY}) WHERE n.entity_type IN $types AND {self._held()}"

    def census_query(self) -> str:
        return (
            f"{self._where()} RETURN n.entity_type AS type, count(n) AS nodes, "
            f"sum(CASE WHEN n.{self.key} IN ['', 0] THEN 0 ELSE 1 END) AS not_empty "
            "ORDER BY type"
        )

    def remove_query(self) -> str:
        """Remove the key from each node that still holds it once its lock is taken.

        A match takes no write-lock, so a node matched here may be edited before the
        removal reaches it. The first SET takes the node's lock; the condition is read
        again under it, so a category chosen in between is kept.
        """
        return (
            f"{self._where()} "
            f"SET n.`{_LOCK}` = $lock_token "
            f"WITH n REMOVE n.`{_LOCK}` "
            f"WITH n WHERE {self._held()} "
            f"REMOVE n.{self.key} RETURN count(n) AS removed"
        )

    def params(self) -> QueryParams:
        return {
            "types": [entity_type.value for entity_type in self.types],
            "value": self.only_value,
        }

    def label(self) -> str:
        suffix = f" = {self.only_value!r}" if self.only_value is not None else ""
        return f"{self.key}{suffix}"


def types_not_holding(key: str) -> tuple[EntityType, ...]:
    """Every entity type whose model neither declares ``key`` nor registers it as node state."""
    return tuple(
        entity_type
        for entity_type, model in ENTITY_TYPE_CLASS_MAP.items()
        if key not in {field.name for field in dataclasses.fields(model)}
        and key not in node_state(model)
    )


REMOVALS: tuple[Removal, ...] = (
    Removal(
        key="domain",
        types=tuple(EntityType),
        only_value=Domain.KNOWLEDGE.value,
        why="'knowledge' names a kind of entity, never a category: no door accepts it",
    ),
    Removal(
        key="content",
        types=types_not_holding("content"),
        why="a body kept on the node is a field of an entry and a resource only",
    ),
    Removal(
        key="summary",
        types=types_not_holding("summary"),
        why="a summary is a field of a learning path only",
    ),
    Removal(
        key="word_count",
        types=types_not_holding("word_count"),
        why="a word count is a field of an entry, a path step and a Ku only",
    ),
    Removal(
        key="parent_entity_uid",
        types=types_not_holding("parent_entity_uid"),
        why="what an entity was made from is a field of a revised exercise only",
    ),
    Removal(
        key="created_by",
        types=types_not_holding("created_by"),
        why="who wrote a thing is a field of the types a person or a reply writes",
    ),
)


async def _fetch(driver: AsyncDriver, query: str, params: QueryParams) -> list[Row]:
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
        for row in rows:
            held = f"  {row['type']}: {row['nodes']}"
            if removal.only_value is None:
                held += f"  ({row['not_empty']} hold more than an empty value)"
            print(held)
    return counts


async def remove(driver: AsyncDriver) -> int:
    """Take every listed key off its nodes; the number of stored values removed."""
    changed = 0
    for removal in REMOVALS:
        params: QueryParams = {**removal.params(), "lock_token": uuid.uuid4().hex}
        rows = await _fetch(driver, removal.remove_query(), params)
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
        print(f"\nWould remove: {total} stored value(s)")
        if not args.confirm:
            print("\nCENSUS ONLY — nothing written. Re-run with --confirm to write.")
            return 0
        if total == 0:
            print("\nNothing to do.")
            return 0
        changed = await remove(driver)
        print(f"\nRemoved: {changed} stored value(s)")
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
