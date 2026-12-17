"""A designation read hands back each stamp as a ``datetime``.

``LifePathCoreService`` reads the user's designation as a row: the vision's capture
time from the User node and the designation's time from its ``ULTIMATE_PATH`` edge.
Both writers store ISO text; a stamp the driver hands back as its own ``DateTime``
reads the same.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import neo4j.time
import pytest

from core.services.lifepath.lifepath_core_service import LifePathCoreService
from core.utils.result_simplified import Result

_STAMP = datetime(2026, 11, 8, 17, 4, 5, 123000, tzinfo=UTC)


class _DesignationBackend:
    """Answers ``get_designation`` and ``designate_life_path`` with one stored row."""

    def __init__(self, stamp: object) -> None:
        self.row: dict[str, Any] = {  # boundary: a stored row
            "vision_statement": "Teach well",
            "vision_themes": ["teaching"],
            "vision_captured_at": stamp,
            "life_path_uid": "lp.probe.path",
            "designated_at": stamp,
            "alignment_score": 0.5,
        }

    async def get_designation(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        return Result.ok([self.row])

    async def designate_life_path(
        self, user_uid: str, life_path_uid: str, designated_at: str
    ) -> Result[list[dict[str, Any]]]:
        return Result.ok([self.row])


_STORED = [
    pytest.param(_STAMP.isoformat(), id="iso-text"),
    pytest.param(neo4j.time.DateTime.from_native(_STAMP), id="driver-datetime"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", _STORED)
async def test_get_designation_reads_each_stamp_as_a_datetime(stored: object) -> None:
    service = LifePathCoreService(backend=_DesignationBackend(stored))  # type: ignore[arg-type]

    designation = (await service.get_designation("user_probe")).value

    assert designation is not None
    for stamp in (designation.vision_captured_at, designation.designated_at):
        assert type(stamp) is datetime
        assert stamp == _STAMP


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", _STORED)
async def test_designate_life_path_reads_back_each_stamp_as_a_datetime(stored: object) -> None:
    service = LifePathCoreService(backend=_DesignationBackend(stored))  # type: ignore[arg-type]

    designation = (await service.designate_life_path("user_probe", "lp.probe.path")).value

    for stamp in (designation.vision_captured_at, designation.designated_at):
        assert type(stamp) is datetime
        assert stamp == _STAMP
