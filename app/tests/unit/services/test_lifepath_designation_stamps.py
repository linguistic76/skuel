"""A designation read hands back each stamp as a ``datetime``.

``LifePathBackend`` reads the user's designation as a row: the vision's capture time
from the User node and the designation's time from its ``ULTIMATE_PATH`` edge. Both
writers store ISO text; a stamp the driver hands back as its own ``DateTime`` reads
the same, and any other stored value fails the read as the backend's SYSTEM ``Result``.
The row reaches ``LifePathCoreService``, which builds the designation from it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import neo4j.time
import pytest

from core.services.lifepath.lifepath_core_service import LifePathCoreService
from core.utils.result_simplified import ErrorCategory
from tests.helpers.production_backends import build_production_backends

_STAMP = datetime(2026, 11, 8, 17, 4, 5, 123000, tzinfo=UTC)


class _Result:
    def __init__(self, records: list[dict[str, Any]]) -> None:  # boundary: driver records
        self._records = records

    async def data(self) -> list[dict[str, Any]]:  # boundary: driver records
        return self._records


class _Session:
    def __init__(self, records: list[dict[str, Any]]) -> None:  # boundary: driver records
        self._records = records

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def run(self, _query: str, **_params: object) -> _Result:
        return _Result(self._records)


class _Driver:
    """Answers every statement with one stored designation row."""

    def __init__(self, stamp: object) -> None:
        self.records: list[dict[str, Any]] = [  # boundary: driver records
            {
                "vision_statement": "Teach well",
                "vision_themes": ["teaching"],
                "vision_captured_at": stamp,
                "life_path_uid": "lp.probe.path",
                "designated_at": stamp,
                "alignment_score": 0.5,
            }
        ]

    def session(self) -> _Session:
        return _Session(self.records)


def _service(stamp: object) -> LifePathCoreService:
    backend = build_production_backends(_Driver(stamp))["lifepath_backend"]
    return LifePathCoreService(backend=backend)


_STORED = [
    pytest.param(_STAMP.isoformat(), id="iso-text"),
    pytest.param(neo4j.time.DateTime.from_native(_STAMP), id="driver-datetime"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", _STORED)
async def test_get_designation_reads_each_stamp_as_a_datetime(stored: object) -> None:
    designation = (await _service(stored).get_designation("user_probe")).value

    assert designation is not None
    for stamp in (designation.vision_captured_at, designation.designated_at):
        assert type(stamp) is datetime
        assert stamp == _STAMP
    assert designation.alignment_score == 0.5


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", _STORED)
async def test_designate_life_path_reads_back_each_stamp_as_a_datetime(stored: object) -> None:
    designation = (await _service(stored).designate_life_path("user_probe", "lp.probe.path")).value

    for stamp in (designation.vision_captured_at, designation.designated_at):
        assert type(stamp) is datetime
        assert stamp == _STAMP


@pytest.mark.asyncio
async def test_a_stamp_that_is_not_a_moment_fails_the_read_naming_it() -> None:
    read = await _service(20261108).get_designation("user_probe")

    assert read.is_error, read
    error = read.expect_error()
    assert error.category is ErrorCategory.SYSTEM
    assert "vision_captured_at holds int" in (error.stack_trace or "")
