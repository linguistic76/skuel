"""The SEL journey counts a mastered step whichever writer recorded the mastery
=============================================================================

Two writers put a ``MASTERED`` edge on a step, and they leave different stamps:
``record_knowledge_mastery`` sets ``last_practiced`` with the database's own clock, a
native value, and ``mark_mastered`` sets ``mastered_at`` and no ``last_practiced``. The
adaptive reader (``PsAdaptiveService``) takes both: each mastered step counts in
``get_sel_journey``, and ``get_personalized_curriculum`` offers neither of them again.

One learner, three published steps of one SEL category, one mastery through each writer
and one step left unmastered. A learner with no mastery is the control: the same reads
offer all three steps and count none.

See: /docs/roadmap/done/utc-instants-arc.md
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from core.models.enums import SELCategory
from core.models.pathways.path_step import PathStep
from core.services.ps.ps_adaptive_service import PsAdaptiveService
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

LEARNER = seed_user_uid("sel_mastery")
CONTROL = seed_user_uid("sel_mastery_none")
CATEGORY = SELCategory.RESPONSIBLE_DECISION_MAKING
PRACTISED, MARKED, UNMASTERED = (
    "ps.row7mastery.practised",
    "ps.row7mastery.marked",
    "ps.row7mastery.unmastered",
)
STEPS = {PRACTISED, MARKED, UNMASTERED}


@pytest_asyncio.fixture(loop_scope="session")
async def adaptive(
    neo4j_driver: AsyncDriver, production_backends, user_service
) -> AsyncIterator[PsAdaptiveService]:
    for user_uid in (LEARNER, CONTROL):
        await neo4j_driver.execute_query(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid, u.email = $email, "
            "u.created_at = datetime(), u.updated_at = datetime()",
            uid=user_uid,
            email=f"{user_uid}@example.test",
        )
    steps = production_backends["ps_backend"]
    for uid in sorted(STEPS):
        step = PathStep(uid=uid, title=uid, sel_category=CATEGORY)
        assert (await steps.create(step)).is_ok
    practised = await production_backends["users_backend"].record_knowledge_mastery(
        LEARNER, PRACTISED, 0.9
    )
    assert practised.is_ok, practised
    marked = await steps.mark_mastered(
        LEARNER, MARKED, datetime.now(UTC).isoformat(), 0.9, "self_report"
    )
    assert marked.is_ok, marked
    yield PsAdaptiveService(steps, user_service=user_service)
    await neo4j_driver.execute_query(
        "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=[LEARNER, CONTROL, *STEPS]
    )


async def _offered(adaptive: PsAdaptiveService, user_uid: UserUID) -> set[str]:
    offered = await adaptive.get_personalized_curriculum(user_uid, CATEGORY, limit=1000)
    assert offered.is_ok, offered
    return STEPS.intersection(step.uid for step in offered.value)


async def test_the_journey_counts_a_step_mastered_through_either_writer(adaptive) -> None:
    journey = await adaptive.get_sel_journey(LEARNER)
    assert journey.is_ok, journey
    assert journey.value.category_progress[CATEGORY].steps_mastered == 2

    control = await adaptive.get_sel_journey(CONTROL)
    assert control.value.category_progress[CATEGORY].steps_mastered == 0


async def test_a_mastered_step_is_not_offered_again(adaptive) -> None:
    assert await _offered(adaptive, LEARNER) == {UNMASTERED}
    assert await _offered(adaptive, CONTROL) == STEPS


async def test_each_mastery_carries_aware_stamps_and_an_absent_one_stays_absent(
    adaptive, neo4j_driver
) -> None:
    stored = await neo4j_driver.execute_query(
        "MATCH (:User {uid: $uid})-[m:MASTERED]->(s:Entity) "
        "RETURN s.uid AS uid, valueType(m.last_practiced) AS type",
        uid=LEARNER,
    )
    assert {row["uid"]: row["type"].split(" NOT")[0] for row in stored.records} == {
        PRACTISED: "ZONED DATETIME",
        MARKED: "NULL",
    }

    masteries = await adaptive._query_user_masteries(LEARNER)
    assert set(masteries) == {PRACTISED, MARKED}
    assert masteries[MARKED].last_practiced is None
    practised = masteries[PRACTISED].last_practiced
    assert practised is not None
    assert practised.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - practised) < timedelta(minutes=5)
    for mastery in masteries.values():
        for stamp in (mastery.last_reviewed, mastery.created_at, mastery.updated_at):
            assert stamp.utcoffset() == timedelta(0)
