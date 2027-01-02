"""A stored stamp reads back as aware UTC, whichever of the three shapes it holds
===============================================================================

One ``datetime`` column holds three shapes: ISO text with no offset, ISO text ending in
``+00:00``, and a native ``ZONED DATETIME``. The mapper reads each as the same aware UTC
instant, so a list that mixes them compares and sorts.

- A model written and read back carries aware UTC stamps, and its stored stamp is text
  that names its offset. The raw value and its stored type are read beside the model.
- The stamp a patch sets (``updated_at``) is stored in the same form.
- A column holding all three shapes and a gap is read through the backend's own list
  read and sorted (``instant_key``).
- The day a habit was completed on is its instant's day in the user's zone, whichever
  shape its stamp holds.
- A stamp within its offset of the calendar's edge (``9999-12-31T23:59:59-08:00``) names
  no moment in UTC. A read of a node that holds one is refused, and so is a write that
  would store one, naming the field.

See: /docs/decisions/ADR-089-instants-utc-days-in-a-zone.md,
/docs/roadmap/done/utc-instants-arc.md
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from core.models.event.event import Event
from core.models.habit.completion import HabitCompletion
from core.models.habit.habit import Habit
from core.models.task.task import Task
from core.services.habits.habits_completion_service import HabitsCompletionService
from core.utils.timestamp_helpers import day_of, instant_key
from core.utils.zone_context import zone_scope
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

USER = seed_user_uid("aware_stamps")
EDGE = "9999-12-31T23:59:59-08:00"


@pytest_asyncio.fixture(loop_scope="session")
async def learner(neo4j_driver: AsyncDriver) -> AsyncIterator[str]:
    await neo4j_driver.execute_query(
        "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = 'aware stamps', "
        "u.created_at = datetime(), u.updated_at = datetime()",
        uid=USER,
    )
    yield USER
    await neo4j_driver.execute_query(
        "MATCH (n) WHERE n.uid = $uid OR n.user_uid = $uid DETACH DELETE n", uid=USER
    )


async def _stored(
    driver: AsyncDriver,
    uid: str,
    field: str,
) -> tuple[Any, str]:  # boundary: a raw stored value
    """The raw stored value of one property, and the type the server holds it as."""
    rows = (
        await driver.execute_query(
            "MATCH (n {uid: $uid}) RETURN n[$field] AS value, valueType(n[$field]) AS type",
            uid=uid,
            field=field,
        )
    ).records
    assert len(rows) == 1, uid
    return rows[0]["value"], rows[0]["type"]


def _is_utc(stamp: datetime | None) -> bool:
    return stamp is not None and stamp.utcoffset() == timedelta(0)


async def test_a_model_written_and_read_back_carries_aware_utc_stamps(
    neo4j_driver, learner, tasks_backend
) -> None:
    before = datetime.now(UTC)
    task = Task(uid="task_a7a7e57a00000001", user_uid=learner, title="Stamped by its model")
    created = await tasks_backend.create(task)
    assert created.is_ok, created
    after = datetime.now(UTC)

    read = (await tasks_backend.get(task.uid)).value
    for field in ("created_at", "updated_at"):
        raw, stored_type = await _stored(neo4j_driver, task.uid, field)
        assert stored_type.startswith("STRING"), (field, stored_type)
        assert raw.endswith("+00:00"), (field, raw)
        stamp = getattr(read, field)
        assert _is_utc(stamp), (field, stamp)
        assert before <= stamp <= after, (field, stamp)
        assert stamp == getattr(task, field)


async def test_the_stamp_a_patch_sets_is_stored_with_its_offset(
    neo4j_driver, learner, tasks_backend
) -> None:
    task = Task(uid="task_a7a7e57a00000002", user_uid=learner, title="Patched")
    assert (await tasks_backend.create(task)).is_ok

    before = datetime.now(UTC)
    updated = await tasks_backend.update(task.uid, {"title": "Patched once"})
    assert updated.is_ok, updated

    raw, stored_type = await _stored(neo4j_driver, task.uid, "updated_at")
    assert stored_type.startswith("STRING"), stored_type
    assert raw.endswith("+00:00"), raw
    assert _is_utc(updated.value.updated_at)
    assert updated.value.updated_at >= before


async def test_a_column_of_mixed_shapes_reads_aware_and_sorts(
    neo4j_driver, learner, habits_backend
) -> None:
    """Three habits completed an hour apart, one stored in each shape, and one never."""
    uids = {
        "offset-less text": "habit_a7a7e57a00000001",
        "offset text": "habit_a7a7e57a00000002",
        "native": "habit_a7a7e57a00000003",
        "absent": "habit_a7a7e57a00000004",
    }
    for name, uid in uids.items():
        habit = Habit(uid=uid, user_uid=learner, title=f"Completed: {name}")
        assert (await habits_backend.create(habit)).is_ok
    moments = {
        "native": datetime(2026, 10, 11, 9, 0, tzinfo=UTC),
        "offset-less text": datetime(2026, 10, 11, 10, 0, tzinfo=UTC),
        "offset text": datetime(2026, 10, 11, 10, 0, 0, 500_000, tzinfo=UTC),
    }
    # The offset-less text is what a stamp written without an offset left behind, which no
    # writer produces on purpose; the two others are set as their writers set them.
    await neo4j_driver.execute_query(
        "MATCH (a {uid: $a}), (b {uid: $b}), (c {uid: $c}) "
        "SET a.completed_at = '2026-10-11T10:00:00', "
        "b.completed_at = '2026-10-11T10:00:00.500000+00:00', "
        "c.completed_at = datetime('2026-10-11T09:00:00')",
        a=uids["offset-less text"],
        b=uids["offset text"],
        c=uids["native"],
    )
    types = {
        name: (await _stored(neo4j_driver, uid, "completed_at"))[1].split(" NOT")[0]
        for name, uid in uids.items()
    }
    assert types == {
        "offset-less text": "STRING",
        "offset text": "STRING",
        "native": "ZONED DATETIME",
        "absent": "NULL",
    }

    found = await habits_backend.find_by(user_uid=learner)
    assert found.is_ok, found
    read = {habit.uid: habit.completed_at for habit in found.value}
    assert set(read) == set(uids.values())
    for name, moment in moments.items():
        assert read[uids[name]] == moment, name
        assert _is_utc(read[uids[name]]), name
    assert read[uids["absent"]] is None

    def completion_key(habit: Habit) -> datetime:
        return instant_key(habit.completed_at)

    order = [habit.uid for habit in sorted(found.value, key=completion_key)]
    assert order == [uids[name] for name in ("absent", "native", "offset-less text", "offset text")]
    # The three that hold one compare with no helper between them.
    assert max(m for m in read.values() if m is not None) == moments["offset text"]


@pytest.mark.parametrize("zone_name", ["America/Vancouver", "UTC", "Asia/Bangkok"])
async def test_a_habits_completion_day_is_the_same_whatever_shape_its_stamp_holds(
    neo4j_driver, learner, habits_backend, production_backends, zone_name
) -> None:
    """05:30 UTC on 11 October is the evening of the 10th in Vancouver."""
    zone = ZoneInfo(zone_name)
    habit = Habit(uid="habit_a7a7e57a00000005", user_uid=learner, title="Done once")
    assert (await habits_backend.create(habit)).is_ok
    completions = production_backends["habit_completions_backend"]
    moment = datetime(2026, 10, 11, 5, 30, tzinfo=UTC)
    completion = HabitCompletion(
        uid="hc_a7a7e57a00000001",
        habit_uid=habit.uid,
        user_uid=learner,
        completed_at=moment,
        created_at=moment,
        updated_at=moment,
    )
    assert (await completions.create(completion)).is_ok

    service = HabitsCompletionService(habits_backend, completions)
    expected = date(2026, 10, 10) if zone_name == "America/Vancouver" else date(2026, 10, 11)
    for stored in (
        "'2026-10-11T05:30:00'",
        "'2026-10-11T05:30:00+00:00'",
        "datetime('2026-10-11T05:30:00')",
    ):
        await neo4j_driver.execute_query(
            f"MATCH (c {{uid: $uid}}) SET c.completed_at = {stored}", uid=completion.uid
        )
        with zone_scope(zone):
            on_the_day = await service.get_completions_for_habit(habit.uid, expected, expected)
            assert on_the_day.is_ok, on_the_day
            assert [c.uid for c in on_the_day.value] == [completion.uid], stored
            (read,) = on_the_day.value
            assert day_of(read.completed_at, zone) == expected, stored
            assert _is_utc(read.completed_at), (stored, read.completed_at)
            next_day = expected + timedelta(days=1)
            after = await service.get_completions_for_habit(habit.uid, next_day, next_day)
            assert after.value == [], stored


@pytest.mark.stores_unreadable_value(
    "each stored stamp names no moment in UTC: the read's refusal is under test"
)
async def test_a_read_refuses_a_stamp_at_the_calendars_edge_naming_its_field(
    neo4j_driver, learner, events_backend
) -> None:
    event = Event(uid="event_a7a7e57a00000001", user_uid=learner, title="At the edge")
    assert (await events_backend.create(event)).is_ok
    for stored in (f"'{EDGE}'", f"datetime('{EDGE}')", "'0001-01-01T00:00:00+07:00'"):
        await neo4j_driver.execute_query(
            f"MATCH (e {{uid: $uid}}) SET e.completed_at = {stored}", uid=event.uid
        )
        read = await events_backend.get(event.uid)
        assert read.is_error, (stored, read)
        assert "completed_at" in str(read.expect_error()), (stored, read)


async def test_a_write_refuses_a_stamp_at_the_calendars_edge_and_leaves_the_node(
    neo4j_driver, learner, events_backend
) -> None:
    event = Event(uid="event_a7a7e57a00000002", user_uid=learner, title="Kept")
    assert (await events_backend.create(event)).is_ok
    for value in (EDGE, datetime.fromisoformat(EDGE)):
        refused = await events_backend.update(event.uid, {"title": "Moved", "completed_at": value})
        assert refused.is_error, refused
        assert "completed_at" in str(refused.expect_error()), refused
    assert (await _stored(neo4j_driver, event.uid, "title"))[0] == "Kept"
    assert (await _stored(neo4j_driver, event.uid, "completed_at"))[0] is None
