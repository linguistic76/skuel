"""The principle ``is_active`` retirement, against a real Neo4j.

``scripts/migrations/retire_principle_is_active_2026_12.py`` reads every ``:Principle``
node still storing ``is_active``; on ``--confirm`` it archives the ones the property
switched off and removes the property from all of them. A ``:User``'s ``is_active`` is
another property and is left alone. A second run writes nothing.

``main()`` is run over the test graph by standing in for its connection (it would
otherwise open the graph ``.env`` names).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

import pytest

from adapters.persistence.neo4j import neo4j_connection
from core.utils.activity_list_views import PRINCIPLE_LIST_VIEW
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from services_bootstrap._backends import Backends

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.integration,
    # every test seeds the retired property: it is what the migration is there to find
    pytest.mark.stores_undeclared_key("seeds the retired principle is_active property"),
]

SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts/migrations/retire_principle_is_active_2026_12.py"
)


def _load() -> ModuleType:
    """Import the script by path (``scripts/`` is not a package).

    Registered in ``sys.modules`` before it runs: ``@dataclass`` resolves the
    module's annotations through it.
    """
    spec = importlib.util.spec_from_file_location("retire_principle_is_active_2026_12", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


migration = _load()

OWNER = seed_user_uid("zzzprincipleflag")

# uid suffix -> (stored status, stored is_active or None for "no property")
SEEDED: dict[str, tuple[str, bool | None]] = {
    "held-on": ("active", True),
    "held-off": ("active", False),
    "paused-off": ("paused", False),
    "archived-off": ("archived", False),
    "archived-on": ("archived", True),
    "held-bare": ("active", None),
}

# One driver record, keyed by RETURN alias; the values are heterogeneous Neo4j scalars.
type Row = dict[str, Any]  # boundary: raw neo4j records


def _uid(suffix: str) -> str:
    return f"principle.zzzflag.{suffix}"


async def _run(
    driver: AsyncDriver,
    query: str,
    **params: Any,  # boundary: neo4j query parameters
) -> list[Row]:
    async with driver.session() as session:
        return [dict(row) async for row in await session.run(query, **params)]


async def _stored(driver: AsyncDriver) -> dict[str, tuple[str, bool | None]]:
    rows = await _run(
        driver,
        "MATCH (n:Principle) RETURN n.uid AS uid, n.status AS status, n.is_active AS flag",
    )
    return {row["uid"]: (row["status"], row["flag"]) for row in rows}


@pytest.fixture
async def graph(neo4j_driver, clean_neo4j) -> AsyncDriver:
    await _run(
        neo4j_driver,
        "MERGE (u:User {uid: $owner}) SET u.title = 'flag owner', u.is_active = true",
        owner=OWNER,
    )
    for suffix, (status, flag) in SEEDED.items():
        await _run(
            neo4j_driver,
            """
            MATCH (u:User {uid: $owner})
            CREATE (u)-[:OWNS]->(n:Entity:Principle {uid: $uid, entity_type: 'principle',
                                                     title: $uid, user_uid: $owner,
                                                     status: $status, created_at: datetime(), updated_at: datetime()})
            SET n.is_active = $flag
            """,
            owner=OWNER,
            uid=_uid(suffix),
            status=status,
            flag=flag,
        )
    return neo4j_driver


async def test_the_census_lists_what_carries_the_property_and_writes_nothing(
    graph: AsyncDriver,
) -> None:
    before = await _stored(graph)

    found = await migration.census(graph)

    assert {row["uid"] for row in found.carrying} == {
        _uid(suffix) for suffix, (_, flag) in SEEDED.items() if flag is not None
    }
    assert {row["uid"] for row in found.to_archive} == {_uid("held-off"), _uid("paused-off")}
    assert not found.clean
    assert await _stored(graph) == before


async def test_confirm_archives_the_switched_off_and_removes_the_property(
    graph: AsyncDriver,
) -> None:
    applied = await migration.apply(graph)

    assert (applied.archived, applied.properties_removed) == (2, 5)
    assert await _stored(graph) == {
        _uid("held-on"): ("active", None),
        _uid("held-off"): ("archived", None),
        _uid("paused-off"): ("archived", None),
        _uid("archived-off"): ("archived", None),
        _uid("archived-on"): ("archived", None),
        _uid("held-bare"): ("active", None),
    }
    assert (await migration.census(graph)).clean
    # another node's property of the same name is not this one
    assert await _run(graph, "MATCH (u:User {uid: $o}) RETURN u.is_active AS flag", o=OWNER) == [
        {"flag": True}
    ]

    again = await migration.apply(graph)

    assert (again.archived, again.properties_removed) == (0, 0)


async def test_the_list_shows_after_the_run_what_the_property_said_before(
    graph: AsyncDriver, production_backends: Backends
) -> None:
    """A principle switched off by the property is under Closed once migrated, and
    counted there by the stats read."""
    await migration.apply(graph)
    backend = production_backends["principles_backend"]

    listed = await backend.find_by(user_uid=OWNER)
    stats = await backend.get_stats_for_user(OWNER)

    assert listed.is_ok and stats.is_ok
    active = {p.uid for p in PRINCIPLE_LIST_VIEW.members(listed.value, "active")}
    assert active == {_uid("held-on"), _uid("held-bare")}
    assert stats.value["active"] == 2
    assert stats.value["total"] == 6


async def test_main_exits_two_on_a_census_that_finds_some_and_zero_once_confirmed(
    graph: AsyncDriver, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class _Connection:
        async def connect(self) -> AsyncDriver:
            return _KeepOpen(graph)

    monkeypatch.setattr(neo4j_connection, "Neo4jConnection", _Connection)

    assert await migration.main([]) == 2
    assert "Nothing was written" in capsys.readouterr().out
    assert await migration.main(["--confirm"]) == 0
    assert "Archived 2 principle(s); removed is_active from 5 node(s)." in capsys.readouterr().out
    assert await migration.main([]) == 0


class _KeepOpen:
    """The session-scoped test driver, with ``close`` a no-op: ``main`` closes what it opens."""

    def __init__(self, driver: AsyncDriver) -> None:
        self._driver = driver

    async def execute_query(self, *args: Any, **kwargs: Any) -> Any:  # boundary: driver passthrough
        return await self._driver.execute_query(*args, **kwargs)

    async def close(self) -> None:
        return None
