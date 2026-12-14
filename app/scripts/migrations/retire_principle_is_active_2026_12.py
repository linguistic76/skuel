#!/usr/bin/env python3
"""
Retire the principle ``is_active`` property — the status is the one record
==========================================================================

Whether a principle is held is its ``status``: active or paused is held, archived
is closed. ``Principle`` has no ``is_active`` field, no door writes one and no read
consults one, so a stored ``is_active`` is a key naming no field of its class (the
stored-value census reports it as undeclared).

What is rewritten, and why only that:

- **A ``:Principle`` node with ``is_active = false`` whose status is not
  ``archived``** takes the status ``archived``. The property said the principle was
  switched off; the status has to say it now, or the principle would come back
  under Active. An already-archived one keeps its status.
- **Every ``:Principle`` node carrying ``is_active``** loses the property.

``is_active`` on a ``:User`` or a ``:Group`` is a different property with its own
readers; only ``:Principle`` nodes are matched.

Order: census (this script, no flag) → ``--confirm`` → census again, which must
report 0 nodes carrying the property. No writer on the current code stores it, so a
non-zero second census means a file or an older process wrote one in between.

Run under ``direnv exec .`` so the credentials resolve:

    uv run scripts/migrations/retire_principle_is_active_2026_12.py            # census
    uv run scripts/migrations/retire_principle_is_active_2026_12.py --confirm  # rewrite
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.utils.process_clock import pin_process_clock_to_utc

pin_process_clock_to_utc()  # before any clock read (ADR-089)

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.neo_labels import NeoLabel

if TYPE_CHECKING:
    from neo4j import AsyncDriver

# One driver record, keyed by RETURN alias; the values are heterogeneous Neo4j scalars.
type Row = dict[str, Any]  # boundary: raw neo4j-driver record

_PRINCIPLE = NeoLabel.PRINCIPLE.value
_ARCHIVED = EntityStatus.ARCHIVED.value
# The property names no field any more, so it is spelled here as a string.
_PROPERTY = "is_active"

_CARRYING = f"""
MATCH (n:{_PRINCIPLE})
WHERE n.{_PROPERTY} IS NOT NULL
RETURN n.uid AS uid, n.user_uid AS owner, n.title AS title, n.status AS status,
       n.{_PROPERTY} AS value
ORDER BY owner, uid
"""

# One statement: each node's status is decided from the property in the same write
# that removes it, so no node can lose a ``false`` it was never archived for.
_RETIRE = f"""
MATCH (n:{_PRINCIPLE})
WHERE n.{_PROPERTY} IS NOT NULL
WITH n, (n.{_PROPERTY} = false AND coalesce(n.status, '') <> $archived) AS switched_off
SET n.status = CASE WHEN switched_off THEN $archived ELSE n.status END
REMOVE n.{_PROPERTY}
RETURN count(n) AS nodes, sum(CASE WHEN switched_off THEN 1 ELSE 0 END) AS archived
"""

_PARAMS: dict[str, Any] = {"archived": _ARCHIVED}  # boundary: neo4j query parameters


@dataclass(frozen=True)
class Census:
    """The principle nodes still storing the property."""

    carrying: list[Row]

    @property
    def to_archive(self) -> list[Row]:
        """Switched off by the property and not yet archived by status."""
        return [
            row for row in self.carrying if row["value"] is False and row["status"] != _ARCHIVED
        ]

    @property
    def clean(self) -> bool:
        return not self.carrying


@dataclass(frozen=True)
class Applied:
    """What one ``--confirm`` run wrote."""

    archived: int
    properties_removed: int


async def _fetch(driver: AsyncDriver, query: str) -> list[Row]:
    result = await driver.execute_query(query, _PARAMS)
    return [dict(record) for record in result.records]


async def census(driver: AsyncDriver) -> Census:
    """Read every principle node storing the property. Never writes."""
    return Census(carrying=await _fetch(driver, _CARRYING))


async def apply(driver: AsyncDriver) -> Applied:
    """Archive the switched-off principles and remove the property, node by node.

    One statement reads each node's property, sets its status from it and removes
    it. Running it again writes nothing.
    """
    rows = await _fetch(driver, _RETIRE)
    return Applied(archived=rows[0]["archived"], properties_removed=rows[0]["nodes"])


def _print_census(found: Census) -> None:
    print(f"Principle nodes carrying {_PROPERTY}: {len(found.carrying)}")
    to_archive = {row["uid"] for row in found.to_archive}
    for row in found.carrying:
        becomes = f"  → status {_ARCHIVED}" if row["uid"] in to_archive else ""
        print(
            f"  {row['uid']}  (owner {row['owner']})  status={row['status']}  "
            f"{_PROPERTY}={row['value']}  {row['title']!r}{becomes}"
        )
    print(f"Of those, switched off and not yet archived: {len(to_archive)}")


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument(
        "--confirm", action="store_true", help="write: archive the switched-off, drop the property"
    )
    args = parser.parse_args(argv)

    from adapters.persistence.neo4j.neo4j_connection import Neo4jConnection

    driver = await Neo4jConnection().connect()
    try:
        found = await census(driver)
        _print_census(found)
        if found.clean:
            print(f"\nOK: no principle stores {_PROPERTY}.")
            return 0
        if not args.confirm:
            print("\nNothing was written. Re-run with --confirm to rewrite the nodes listed.")
            return 2
        applied = await apply(driver)
        print(
            f"\nArchived {applied.archived} principle(s); removed {_PROPERTY} from "
            f"{applied.properties_removed} node(s)."
        )
        after = await census(driver)
        if not after.clean:
            print(f"STOP: {len(after.carrying)} node(s) still carry {_PROPERTY}.")
            return 2
        print(f"OK: no principle stores {_PROPERTY}.")
        return 0
    finally:
        await driver.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
