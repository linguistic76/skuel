"""The activity-report cooldown lasts its hour, whatever zone the process is in.

The cooldown compares ``datetime(created_at)`` with the server's ``datetime()``, and
the writer stamps ``created_at`` with the model's aware UTC now. A stamp of the host's
wall clock read as UTC would be seven hours old in a Vancouver summer, and the
cooldown would never start; in Bangkok it would be seven hours ahead, and the cooldown
would outlast its hour by seven more. So each case writes a report in a process forced
to one of the two zones, and asks at both ends of the hour: a report five minutes old
counts, one older than the cooldown does not.

The report goes through the generator's own path (``ActivityReport.create`` →
``ActivityReportService.persist``), its clock moved back with ``time_machine``, which
given a timestamp leaves the process's zone alone. The server's clock is the real one.

See: /docs/decisions/ADR-089-instants-utc-days-in-a-zone.md
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
import time_machine

from core.constants import ReportTimePeriod
from core.models.enums.pipeline import ReportSource
from core.models.report.activity_report import ActivityReport
from core.models.type_hints import UserUID
from core.services.report.activity_report_service import ActivityReportService
from core.utils.timestamp_helpers import now_utc
from core.utils.zone_context import default_zone
from tests.helpers.forced_zone import forced_zone
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

USER = UserUID(seed_user_uid("cooldown_zone"))
COOLDOWN = timedelta(minutes=ReportTimePeriod.MIN_REPORT_COOLDOWN_MINUTES)


@pytest_asyncio.fixture
async def user(neo4j_driver) -> AsyncIterator[None]:
    await neo4j_driver.execute_query(
        "CREATE (:User {uid: $uid, title: $uid, created_at: datetime(), updated_at: datetime()})",
        uid=USER,
    )
    yield
    await neo4j_driver.execute_query(
        "MATCH (u:User {uid: $uid}) OPTIONAL MATCH (u)-[:OWNS]->(r:ActivityReport) "
        "DETACH DELETE r, u",
        uid=USER,
    )


@pytest.mark.usefixtures("user")
@pytest.mark.parametrize("zone", ["America/Vancouver", "Asia/Bangkok"])
@pytest.mark.parametrize(
    ("age", "counted"),
    [(timedelta(minutes=5), 1), (COOLDOWN + timedelta(minutes=5), 0)],
    ids=["within-the-hour", "past-the-hour"],
)
async def test_a_report_counts_for_its_hour_and_no_longer(
    neo4j_driver, zone: str, age: timedelta, counted: int
) -> None:
    backends = build_production_backends(neo4j_driver)
    service = ActivityReportService(
        backend=backends["activity_report_backend"],
        context_builder=None,  # type: ignore[arg-type]
        event_bus=None,
        sharing_service=None,  # type: ignore[arg-type]
    )
    written_at = now_utc() - age
    with forced_zone(zone), time_machine.travel(written_at.timestamp(), tick=False):
        report = ActivityReport.create(
            user_uid=USER,
            subject_uid=USER,
            content="A week in review.",
            processor_type=ReportSource.AUTOMATIC,
            period_start=written_at - timedelta(days=7),
            period_end=written_at,
            time_period="7d",
            zone=default_zone(),
        )
        persisted = await service.persist(report)
    assert persisted.is_ok, persisted.expect_error()

    with forced_zone(zone):
        cooldown = await backends["activity_report_generator_backend"].check_cooldown(
            USER, ReportTimePeriod.MIN_REPORT_COOLDOWN_MINUTES, "7d"
        )
    assert cooldown.is_ok, cooldown.expect_error()
    assert cooldown.value[0]["recent_count"] == counted

    stored = await neo4j_driver.execute_query(
        "MATCH (r:ActivityReport {uid: $uid}) RETURN r.created_at AS created_at", uid=report.uid
    )
    stamped = datetime.fromisoformat(stored.records[0]["created_at"])
    assert stamped.utcoffset() == timedelta(0)
    assert abs(stamped - written_at) < timedelta(seconds=1)
