"""The app's sessions name the database the server reports at connect.

``Neo4jConnection.connect`` reads the name from its own connectivity probe, and
``TimedDriver`` opens every session on it. Read here against a real server: the
name is the server's own, a session named with it lands in that database, and
a name the server does not hold is refused — which is what shows the name is
sent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j.exceptions import ClientError

from adapters.persistence.neo4j.neo4j_connection import Neo4jConnection
from adapters.persistence.neo4j.timed_driver import TimedDriver

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]

_CURRENT_DATABASE = "CALL db.info() YIELD name RETURN name"


class _RecordingDriver:
    """The real driver, with each ``session()`` call's settings kept."""

    def __init__(self, driver: AsyncDriver) -> None:
        self._driver = driver
        self.session_settings: list[dict[str, Any]] = []

    def session(self, **session_config: Any) -> Any:
        self.session_settings.append(session_config)
        return self._driver.session(**session_config)

    async def close(self) -> None:
        await self._driver.close()


@pytest_asyncio.fixture(loop_scope="session")
async def connection(neo4j_uri: str, connection_settings: None) -> AsyncIterator[Neo4jConnection]:
    """A connection of the app's own kind onto the shared container, not yet opened."""
    opened = Neo4jConnection(uri=neo4j_uri, username="neo4j", password="testpassword")
    yield opened
    await opened.close()


async def _database_the_server_lands_on(driver: AsyncDriver) -> str:
    """The database a session that names none is in, as the server itself answers."""
    async with driver.session() as session:
        record = await (await session.run(_CURRENT_DATABASE)).single()
    assert record is not None
    return str(record["name"])


async def test_connect_reads_the_database_the_server_reports(
    connection: Neo4jConnection, neo4j_driver: AsyncDriver
) -> None:
    """Unknown before the graph is opened, the server's own name after, unknown once closed."""
    assert connection.database is None

    await connection.connect()

    assert connection.database == await _database_the_server_lands_on(neo4j_driver)
    assert connection.database  # a name, not an empty string

    await connection.close()

    assert connection.database is None


async def test_wrapped_sessions_carry_the_name_connect_read(connection: Neo4jConnection) -> None:
    """Every session of the wrapped driver is opened on the database connect read."""
    raw = _RecordingDriver(await connection.connect())
    wrapped = TimedDriver(raw, default_timeout=5.0, database=connection.database)  # type: ignore[arg-type]

    async with wrapped.session() as session:
        record = await (await session.run(_CURRENT_DATABASE)).single()

    assert raw.session_settings == [{"database": connection.database}]
    assert record is not None
    assert record["name"] == connection.database


async def test_the_connections_own_reads_carry_the_name(connection: Neo4jConnection) -> None:
    """``Neo4jConnection.execute_query`` opens its session on the database connect read."""
    raw = _RecordingDriver(await connection.connect())
    connection.driver = raw  # type: ignore[assignment]

    records = await connection.execute_query(_CURRENT_DATABASE)

    assert raw.session_settings == [{"database": connection.database}]
    assert records is not None
    assert [record["name"] for record in records] == [connection.database]


async def test_a_database_the_server_does_not_hold_is_refused(neo4j_driver: AsyncDriver) -> None:
    """The name is sent: a session opened on one the server lacks cannot run a statement."""
    wrapped = TimedDriver(neo4j_driver, default_timeout=5.0, database="nosuchdatabase")

    with pytest.raises(ClientError) as refused:
        async with wrapped.session() as session:
            await session.run("RETURN 1 AS one")

    assert refused.value.code == "Neo.ClientError.Database.DatabaseNotFound"


async def test_a_wrapped_driver_with_no_name_lands_where_the_server_puts_it(
    neo4j_driver: AsyncDriver,
) -> None:
    """With no name the wrapped driver's sessions are the server's to place, as before."""
    raw = _RecordingDriver(neo4j_driver)
    wrapped = TimedDriver(raw, default_timeout=5.0)  # type: ignore[arg-type]

    async with wrapped.session() as session:
        record = await (await session.run(_CURRENT_DATABASE)).single()

    assert raw.session_settings == [{}]
    assert record is not None
    assert record["name"] == await _database_the_server_lands_on(neo4j_driver)
