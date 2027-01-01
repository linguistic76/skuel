"""An age kept between two calls is measured on ``time.monotonic()``, not on the wall clock.

Two marks are read only as an age: when the schema was last introspected (the cache's) and
when the embedding worker started (its uptime). A wall clock that is set forward or back
changes neither. ``time_machine`` moves the wall clock and leaves ``time.monotonic()``
alone, so a test of an expiry moves the service's own clock instead.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import time_machine

from adapters.persistence.neo4j import schema_service
from adapters.persistence.neo4j.schema_service import Neo4jSchemaService
from core.services.background.embedding_worker import EmbeddingBackgroundWorker
from core.utils.timestamp_helpers import now_utc


class _Seconds:
    """Stands in for ``time.monotonic``: a count of seconds a test sets."""

    def __init__(self) -> None:
        self.now = 5.0

    def __call__(self) -> float:
        return self.now


def _schema(ttl_minutes: int = 30) -> tuple[Neo4jSchemaService, MagicMock]:
    adapter = MagicMock()
    adapter.execute_query = AsyncMock(return_value=[])
    return Neo4jSchemaService(adapter, cache_ttl_minutes=ttl_minutes), adapter


@pytest.mark.asyncio
async def test_a_schema_is_served_from_the_cache_until_its_ttl_has_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seconds = _Seconds()
    monkeypatch.setattr(schema_service, "time", SimpleNamespace(monotonic=seconds))
    service, adapter = _schema(ttl_minutes=30)

    first = (await service.get_schema_context()).value
    reads = adapter.execute_query.await_count
    assert reads > 0

    seconds.now += 30 * 60 - 1
    assert (await service.get_schema_context()).value is first
    assert adapter.execute_query.await_count == reads

    seconds.now += 1
    assert (await service.get_schema_context()).value is not first
    assert adapter.execute_query.await_count == 2 * reads


@pytest.mark.asyncio
async def test_a_wall_clock_set_forward_does_not_expire_a_schema() -> None:
    service, adapter = _schema()
    first = (await service.get_schema_context()).value
    reads = adapter.execute_query.await_count

    with time_machine.travel((now_utc() + timedelta(hours=2)).timestamp(), tick=False):
        assert (await service.get_schema_context()).value is first
    assert adapter.execute_query.await_count == reads


@pytest.mark.asyncio
async def test_a_wall_clock_set_back_does_not_keep_an_expired_schema() -> None:
    service, _ = _schema(ttl_minutes=0)
    first = (await service.get_schema_context()).value

    with time_machine.travel((now_utc() - timedelta(hours=2)).timestamp(), tick=False):
        assert (await service.get_schema_context()).value is not first


@pytest.mark.parametrize("hours", [-2, 2])
@pytest.mark.asyncio
async def test_a_workers_uptime_is_how_long_it_has_run(
    monkeypatch: pytest.MonkeyPatch, hours: int
) -> None:
    worker = EmbeddingBackgroundWorker(event_bus=MagicMock(), embeddings_service=MagicMock())
    monkeypatch.setattr(worker, "_process_batches_loop", AsyncMock())
    assert worker.get_metrics()["uptime_seconds"] == 0

    await worker.start()
    with time_machine.travel((now_utc() + timedelta(hours=hours)).timestamp(), tick=False):
        uptime = worker.get_metrics()["uptime_seconds"]

    assert 0 < uptime < 60
