"""The knowledge end of an application read is an ``:Entity``: a Ku uid is answered, not refused.

``PsApplicationDiscoveryService`` holds the PathStep backend, and the hub's method 1 hands
it Ku uids (its ZPD and vector sources). The reads match the knowledge end by uid as an
``:Entity`` — a Ku or a PathStep — and verify nothing first: a habit reinforcing a Ku is
found by the Ku's uid, and an unknown uid is an empty answer.
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from core.models.enums import EntityStatus
from core.models.habit.habit import Habit
from core.models.ku.ku import Ku
from core.models.principle.principle import Principle
from core.models.relationship_names import RelationshipName
from core.services.ps.ps_application_discovery_service import PsApplicationDiscoveryService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

USER = seed_user_uid("ku_application_discovery")
KU = "ku.test.application-discovery"
HABIT = "habit.test.reinforces-the-ku"


@pytest_asyncio.fixture
async def discovery(neo4j_driver, clean_neo4j) -> PsApplicationDiscoveryService:
    ps_backend = build_production_backends(neo4j_driver)["ps_backend"]
    return PsApplicationDiscoveryService(repo=ps_backend)


async def test_a_habit_reinforcing_a_ku_is_found_by_the_ku_uid(neo4j_driver, discovery) -> None:
    backends = build_production_backends(neo4j_driver)
    kus = backends["ku_backend"]
    ku = await kus.create(Ku(uid=KU, title="Discovery anchor"))
    assert ku.is_ok, ku
    habits = backends["habits_backend"]
    habit = await habits.create(Habit(uid=HABIT, user_uid=USER, title="Reinforce the Ku"))
    assert habit.is_ok, habit
    linked = await habits.create_relationships_batch(
        [(HABIT, KU, RelationshipName.REINFORCES_KNOWLEDGE.value, None)]
    )
    assert linked.is_ok, linked

    found = await discovery.find_habits_reinforcing_knowledge(KU, USER, only_active=False)

    assert found.is_ok, found
    assert found.value == [HABIT]


async def test_the_principles_still_held_are_found_by_default(neo4j_driver, discovery) -> None:
    """Whether a principle is held is its status: the default read finds an active and a
    paused principle and leaves an archived one out; asked for all, it finds all three."""
    backends = build_production_backends(neo4j_driver)
    ku = await backends["ku_backend"].create(Ku(uid=KU, title="Discovery anchor"))
    assert ku.is_ok, ku
    principles = backends["principles_backend"]
    by_status = {
        EntityStatus.ACTIVE: "principle.test.held",
        EntityStatus.PAUSED: "principle.test.paused",
        EntityStatus.ARCHIVED: "principle.test.archived",
    }
    for status, uid in by_status.items():
        created = await principles.create(
            Principle(uid=uid, user_uid=USER, title=uid, status=status)
        )
        assert created.is_ok, created
    linked = await principles.create_relationships_batch(
        [
            (uid, KU, RelationshipName.GROUNDED_IN_KNOWLEDGE.value, None)
            for uid in by_status.values()
        ]
    )
    assert linked.is_ok, linked

    held = await discovery.find_principles_embodying_knowledge(KU, USER)
    every = await discovery.find_principles_embodying_knowledge(KU, USER, only_active=False)

    assert held.is_ok and every.is_ok, (held, every)
    assert set(held.value) == {"principle.test.held", "principle.test.paused"}
    assert set(every.value) == set(by_status.values())


async def test_an_unknown_uid_is_an_empty_answer(discovery) -> None:
    unknown = await discovery.find_events_applying_knowledge("ku.test.nowhere", USER)

    assert unknown.is_ok, unknown
    assert unknown.value == []
