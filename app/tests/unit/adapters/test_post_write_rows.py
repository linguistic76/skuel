"""The vault door's post-write read answers typed rows, one stored shape at a time.

``IngestionWriteBackend.read_post_write_rows`` reads the fields one completion or
reopen event uses, each by the mapper's rule for the model field of that name. Every
stored shape below is one row of the stage's case table
(``docs/roadmap/done/dto-tier-retirement.md`` § Stage 8c's census): the value the row
holds, or the refusal that leaves that one entity out of ``rows`` and names it in
``unread_uids`` while the rest of the batch is read.

The driver here is a fake that answers the projection the statement asks for; the
door tests (``tests/integration/test_vault_door_status_transitions.py``) hold the
same rows against a graph.
"""

from __future__ import annotations

import re
from dataclasses import fields
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest
from neo4j.exceptions import ServiceUnavailable
from neo4j.time import Date as Neo4jDate
from neo4j.time import DateTime as Neo4jDateTime
from structlog.testing import capture_logs

from adapters.persistence.neo4j.ingestion_write_backend import IngestionWriteBackend
from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    read_stored_fields,
)
from core.ingestion.ingestion_types import (
    EventCompletionRow,
    GoalAchievementRow,
    GoalReopenRow,
    PostWriteRow,
    TaskCompletionRow,
    TaskReopenRow,
)
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.goal.goal import Goal
from core.models.task.task import Task
from core.models.type_hints import Neo4jProperties
from core.utils.result_simplified import ErrorCategory
from tests.helpers.production_backends import build_production_backends

OWNER = "user_0123456789abcdef"

_ENTITY_TYPE_OF: dict[type, EntityType] = {
    TaskCompletionRow: EntityType.TASK,
    TaskReopenRow: EntityType.TASK,
    GoalAchievementRow: EntityType.GOAL,
    GoalReopenRow: EntityType.GOAL,
    EventCompletionRow: EntityType.EVENT,
}


def _class_name(row_class: type) -> str:
    return row_class.__name__


class _FakeDriver:
    """Answers ``RETURN uid, n{.a, .b} AS props`` as the server does.

    A map projection names every key it was asked for and gives ``null`` for a
    property the node does not hold; a uid with no node has no record.
    """

    def __init__(self, nodes: dict[str, Neo4jProperties], *, fail: bool = False) -> None:
        self.nodes = nodes
        self.fail = fail
        self.queries: list[str] = []

    async def execute_query(  # boundary: the driver's own signature and records
        self, query: str, **params: Any
    ) -> tuple[list[Any], None, None]:
        self.queries.append(query)
        if self.fail:
            raise ServiceUnavailable("graph away")
        projected = re.findall(r"\.(\w+)", query[query.index("RETURN") :])
        return (
            [
                {"uid": uid, "props": {name: self.nodes[uid].get(name) for name in projected}}
                for uid in params["uids"]
                if uid in self.nodes
            ],
            None,
            None,
        )


def _backend(driver: _FakeDriver) -> IngestionWriteBackend:
    """The door's write backend as the composition root builds it, over ``driver``."""
    return build_production_backends(driver)["ingestion_write_backend"]  # type: ignore[arg-type]


async def _read[R: PostWriteRow](
    row_class: type[R],
    **node: Any,  # boundary: neo4j node properties, of any stored kind
) -> R | None:
    """The row for one node holding ``node`` (and an owner unless it names one), or
    ``None`` when the read refused it."""
    backend = _backend(_FakeDriver({"x.one": {"user_uid": OWNER, **node}}))
    read = await backend.read_post_write_rows(_ENTITY_TYPE_OF[row_class], row_class, ["x.one"])
    assert not read.is_error
    answer = read.value
    if answer.unread_uids:
        assert answer.unread_uids == ("x.one",)
        assert answer.rows == {}
        return None
    return answer.rows["x.one"]


# ---------------------------------------------------------------------------
# the statement
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("row_class", list(_ENTITY_TYPE_OF), ids=_class_name)
async def test_the_projection_is_the_rows_fields_and_nothing_else(
    row_class: type[PostWriteRow],
) -> None:
    """A value in a field the event does not read never reaches the read, so it
    cannot stop the event."""
    driver = _FakeDriver({"x.one": {"user_uid": OWNER, "priority": 7, "title": None}})
    backend = _backend(driver)

    read = await backend.read_post_write_rows(_ENTITY_TYPE_OF[row_class], row_class, ["x.one"])

    (query,) = driver.queries
    assert set(re.findall(r"\.(\w+)", query[query.index("RETURN") :])) == {
        f.name for f in fields(row_class)
    }
    assert set(read.value.rows) == {"x.one"}


@pytest.mark.asyncio
async def test_no_uids_asks_nothing() -> None:
    driver = _FakeDriver({})
    backend = _backend(driver)

    read = await backend.read_post_write_rows(EntityType.TASK, TaskCompletionRow, [])

    assert read.value.rows == {}
    assert read.value.unread_uids == ()
    assert driver.queries == []


@pytest.mark.asyncio
async def test_a_uid_with_no_node_is_neither_read_nor_unread() -> None:
    backend = _backend(_FakeDriver({"task.here": {"user_uid": OWNER}}))

    read = await backend.read_post_write_rows(
        EntityType.TASK, TaskCompletionRow, ["task.gone", "task.here"]
    )

    assert set(read.value.rows) == {"task.here"}
    assert read.value.unread_uids == ()


@pytest.mark.asyncio
async def test_a_graph_failure_is_a_failed_result() -> None:
    backend = _backend(_FakeDriver({}, fail=True))

    read = await backend.read_post_write_rows(EntityType.TASK, TaskCompletionRow, ["task.a"])

    assert read.is_error
    assert read.expect_error().category is ErrorCategory.DATABASE


# ---------------------------------------------------------------------------
# refusal is per entity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_one_refused_node_leaves_the_rest_of_the_batch_read() -> None:
    """The refused node is named and logged once, where the value is refused; the
    nodes beside it have their rows."""
    nodes = {
        "task.before": {"user_uid": OWNER, "actual_minutes": 5},
        "task.bad": {"user_uid": OWNER, "actual_minutes": "soon"},
        "task.after": {"user_uid": OWNER, "completion_date": "2026-03-04"},
    }
    backend = _backend(_FakeDriver(nodes))

    with capture_logs() as logs:
        read = await backend.read_post_write_rows(EntityType.TASK, TaskCompletionRow, list(nodes))

    assert read.value.unread_uids == ("task.bad",)
    assert read.value.rows == {
        "task.before": TaskCompletionRow(OWNER, None, None, 5),  # type: ignore[arg-type]
        "task.after": TaskCompletionRow(OWNER, date(2026, 3, 4), None, None),  # type: ignore[arg-type]
    }
    refusals = [line for line in logs if line["event"] == "Unreadable stored value"]
    assert [(r["log_level"], r["uid"], r["field"]) for r in refusals] == [
        ("error", "task.bad", "actual_minutes")
    ]


@pytest.mark.asyncio
async def test_a_uid_named_twice_is_read_and_refused_once() -> None:
    """Two files naming one uid put it in the batch twice; the node is one node."""
    nodes = {
        "task.bad": {"user_uid": OWNER, "actual_minutes": "soon"},
        "task.ok": {"user_uid": OWNER},
    }
    backend = _backend(_FakeDriver(nodes))

    with capture_logs() as logs:
        read = await backend.read_post_write_rows(
            EntityType.TASK, TaskCompletionRow, ["task.bad", "task.ok", "task.bad", "task.ok"]
        )

    assert read.value.unread_uids == ("task.bad",)
    assert set(read.value.rows) == {"task.ok"}
    assert len([line for line in logs if line["event"] == "Unreadable stored value"]) == 1


# ---------------------------------------------------------------------------
# user_uid
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("row_class", list(_ENTITY_TYPE_OF), ids=_class_name)
async def test_a_node_with_no_owner_has_no_row(row_class: type[PostWriteRow]) -> None:
    """An event names its owner; a node holding none is refused, and named in the
    ERROR line as any refused value is."""
    with capture_logs() as logs:
        assert await _read(row_class, user_uid=None) is None

    (refusal,) = [line for line in logs if line["event"] == "Unreadable stored value"]
    assert (refusal["log_level"], refusal["uid"], refusal["field"]) == (
        "error",
        "x.one",
        "user_uid",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [7, True, ["user_a"]], ids=repr)
async def test_an_owner_that_is_not_text_is_refused(stored: object) -> None:
    assert await _read(TaskReopenRow, user_uid=stored) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [OWNER, ""], ids=["an-owner", "empty-text"])
async def test_the_owner_is_read_as_stored(stored: str) -> None:
    """Empty text is text: the mapper reads it, so the row holds it."""
    row = await _read(TaskReopenRow, user_uid=stored)

    assert row == TaskReopenRow(stored)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# calendar-day fields: Task completion_date / due_date, Goal achieved_date,
# Event event_date
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        pytest.param("2026-03-04", date(2026, 3, 4), id="the-door's-canonical-day"),
        pytest.param(Neo4jDate(2026, 3, 4), date(2026, 3, 4), id="native-date"),
        pytest.param(
            "2026-03-04T23:30:00-08:00", date(2026, 3, 4), id="datetime-string-digits-day"
        ),
        pytest.param("2026-03-04T02:00:00Z", date(2026, 3, 4), id="utc-datetime-string-digits-day"),
        pytest.param("20260304", date(2026, 3, 4), id="compact-day"),
        pytest.param("2026-03-01T24:00:00", date(2026, 3, 1), id="midnight-ending-the-day"),
        pytest.param(
            "9999-12-30T24:00:00", date(9999, 12, 30), id="midnight-ending-the-last-day-but-one"
        ),
        pytest.param("2026W10T10", None, id="week-date-and-hour-names-no-day"),
        pytest.param(None, None, id="absent"),
    ],
)
async def test_a_day_field_reads_its_day(stored: object, expected: date | None) -> None:
    """A datetime string in a day field is the day its first ten characters name —
    never moved to the owner's zone, never rolled forward by ``24:00`` — and no day
    when they name none."""
    task = await _read(TaskCompletionRow, completion_date=stored, due_date=stored)
    goal = await _read(GoalAchievementRow, achieved_date=stored)
    event = await _read(EventCompletionRow, event_date=stored)

    assert task is not None and (task.completion_date, task.due_date) == (expected, expected)
    assert goal is not None and goal.achieved_date == expected
    assert event is not None and event.event_date == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("garbage", id="a-word"),
        pytest.param("", id="empty-text"),
        pytest.param("2026-03-01 09:00:00", id="space-separated-datetime"),
        pytest.param("2026-03-01junk", id="a-day-then-junk"),
        pytest.param(Neo4jDateTime(2026, 3, 1, 9, 0, 0), id="native-datetime"),
        pytest.param(20260304, id="a-whole-number"),
        pytest.param(True, id="a-flag"),
        pytest.param(["2026-03-04"], id="a-list"),
    ],
)
async def test_a_day_field_the_mapper_refuses_has_no_row(stored: object) -> None:
    assert await _read(TaskCompletionRow, completion_date=stored) is None
    assert await _read(TaskCompletionRow, due_date=stored) is None
    assert await _read(GoalAchievementRow, achieved_date=stored) is None
    assert await _read(EventCompletionRow, event_date=stored) is None


# ---------------------------------------------------------------------------
# moment fields: Event completed_at, Goal created_at
# ---------------------------------------------------------------------------

_PLUS_SEVEN = timezone(timedelta(hours=7))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        pytest.param("2026-03-04T18:30:00", datetime(2026, 3, 4, 18, 30, tzinfo=UTC), id="naive"),
        pytest.param(
            "2026-03-04T18:30:00.123456",
            datetime(2026, 3, 4, 18, 30, 0, 123456, tzinfo=UTC),
            id="fraction",
        ),
        pytest.param(
            "2026-03-04 18:30:00", datetime(2026, 3, 4, 18, 30, tzinfo=UTC), id="space-separated"
        ),
        pytest.param("2026-03-04T18:30:00Z", datetime(2026, 3, 4, 18, 30, tzinfo=UTC), id="z"),
        pytest.param(
            "2026-03-04T18:30:00-08:00",
            datetime(2026, 3, 5, 2, 30, tzinfo=UTC),
            id="offset",
        ),
        pytest.param(
            Neo4jDateTime(2026, 3, 4, 18, 30, 0),
            datetime(2026, 3, 4, 18, 30, tzinfo=UTC),
            id="native-local",
        ),
        pytest.param(
            Neo4jDateTime(2026, 3, 4, 18, 30, 0, tzinfo=_PLUS_SEVEN),
            datetime(2026, 3, 4, 11, 30, tzinfo=UTC),
            id="native-zoned",
        ),
        pytest.param("20260304", datetime(2026, 3, 4, tzinfo=UTC), id="compact-day-is-a-midnight"),
        pytest.param(None, None, id="absent"),
    ],
)
async def test_a_moment_field_reads_its_moment(stored: object, expected: datetime | None) -> None:
    """The instant the stored moment names, as aware UTC: an offset it was stored with is
    applied, and one stored without an offset reads as UTC. A node that holds none has
    ``None`` — never the read's own clock."""
    event = await _read(EventCompletionRow, completed_at=stored)
    goal = await _read(GoalAchievementRow, created_at=stored)

    assert event is not None and goal is not None
    for moment in (event.completed_at, goal.created_at):
        assert moment == expected
        assert type(moment) is type(expected)
        if isinstance(expected, datetime) and isinstance(moment, datetime):
            assert moment.utcoffset() == expected.utcoffset()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        pytest.param("2026-03-04", date(2026, 3, 4), id="the-day-the-door-stores"),
        pytest.param("2026-W10-3", date(2026, 3, 4), id="a-week-date"),
    ],
)
async def test_a_moment_field_holding_a_calendar_day_is_that_day(
    stored: str, expected: date
) -> None:
    """``completed_at: 2026-03-04`` is stored as the day it was authored as. The row
    holds a ``date`` — not the day's midnight on the stored clock, which is the
    evening before in every zone west of UTC."""
    event = await _read(EventCompletionRow, completed_at=stored)
    goal = await _read(GoalAchievementRow, created_at=stored)

    assert event is not None and goal is not None
    for day in (event.completed_at, goal.created_at):
        assert type(day) is date
        assert day == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["2026W10T10", "2026W10 10"])
async def test_text_of_a_days_length_that_names_no_day_is_no_stamp(stored: str) -> None:
    """A week date with an hour is ten characters and a moment to the mapper, which
    is why it can be stored. A stamp of a day's length is read as a day or not at
    all, so the row holds ``None`` and the event is announced as of now."""
    event = await _read(EventCompletionRow, completed_at=stored)
    goal = await _read(GoalAchievementRow, created_at=stored)

    assert event is not None and event.completed_at is None
    assert goal is not None and goal.created_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("garbage", id="a-word"),
        pytest.param("", id="empty-text"),
        pytest.param("2026-03-04junk", id="a-day-then-junk"),
        pytest.param(Neo4jDate(2026, 3, 4), id="native-date"),
        pytest.param(20260304, id="a-whole-number"),
        pytest.param(20260304.0, id="a-number"),
        pytest.param(True, id="a-flag"),
        pytest.param(["2026-03-04T18:30:00"], id="a-list"),
    ],
)
async def test_a_moment_field_the_mapper_refuses_has_no_row(stored: object) -> None:
    assert await _read(EventCompletionRow, completed_at=stored) is None
    assert await _read(GoalAchievementRow, created_at=stored) is None


# ---------------------------------------------------------------------------
# Task actual_minutes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [45, 0, -5, None], ids=repr)
async def test_minutes_read_as_stored(stored: int | None) -> None:
    row = await _read(TaskCompletionRow, actual_minutes=stored)

    assert row is not None
    assert row.actual_minutes == stored


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored", [45.7, 12.0, "45", "x", "", True, float("inf"), float("nan"), [45]], ids=repr
)
async def test_minutes_that_are_not_a_whole_number_have_no_row(stored: object) -> None:
    assert await _read(TaskCompletionRow, actual_minutes=stored) is None


# ---------------------------------------------------------------------------
# Goal status (the reopen row)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("status", list(EntityStatus), ids=str)
async def test_a_stored_status_reads_as_its_member(status: EntityStatus) -> None:
    row = await _read(GoalReopenRow, status=status.value)

    assert row == GoalReopenRow(OWNER, status)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_node_with_no_status_has_none_in_its_row() -> None:
    """The model gives a status-less node its type's default (a goal reads as a
    draft, which is a working status); the row says what the node holds."""
    row = await _read(GoalReopenRow, status=None)

    assert row == GoalReopenRow(OWNER, None)  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("ACTIVE", EntityStatus.ACTIVE),
        ("Active", EntityStatus.ACTIVE),
        ("in_progress", EntityStatus.ACTIVE),
        ("done", EntityStatus.COMPLETED),
    ],
)
async def test_a_status_is_read_by_the_one_enum_rule(stored: str, expected: EntityStatus) -> None:
    """The mapper reads a member by value, name, any casing or a known alias — the
    row's status is what every other read of this goal answers."""
    row = await _read(GoalReopenRow, status=stored)

    assert row is not None
    assert row.status is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["bogus", "none", "", 7, True], ids=repr)
async def test_a_status_no_member_names_has_no_row(stored: object) -> None:
    assert await _read(GoalReopenRow, status=stored) is None


@pytest.mark.asyncio
async def test_the_task_reopen_row_does_not_read_status() -> None:
    """A reopened task is announced whatever its status reads at that moment, so a
    status the mapper refuses does not cost ``TaskReopened``."""
    row = await _read(TaskReopenRow, status="bogus")

    assert row == TaskReopenRow(OWNER)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# the mapper's field read
# ---------------------------------------------------------------------------


def test_read_stored_fields_reads_only_the_named_fields() -> None:
    """A value another field would refuse is not read, and an absent property has no
    entry — where ``from_neo4j_node`` would give the field its default."""
    node = {"uid": "task.x", "due_date": "2026-03-04", "priority": 7, "status": "bogus"}

    assert read_stored_fields(node, Task, ["due_date", "completion_date", "actual_minutes"]) == {
        "due_date": date(2026, 3, 4)
    }


def test_read_stored_fields_gives_no_default_for_an_absent_moment() -> None:
    assert read_stored_fields({"uid": "goal.x"}, Goal, ["created_at", "status"]) == {}


def test_read_stored_fields_refuses_as_the_node_read_does_and_logs_it_once() -> None:
    with capture_logs() as logs, pytest.raises(UnreadableStoredValueError) as refused:
        read_stored_fields({"uid": "task.x", "actual_minutes": "soon"}, Task, ["actual_minutes"])

    assert (refused.value.uid, refused.value.field) == ("task.x", "actual_minutes")
    assert [(line["event"], line["log_level"]) for line in logs] == [
        ("Unreadable stored value", "error")
    ]


def test_read_stored_fields_refuses_a_name_the_model_does_not_declare() -> None:
    with pytest.raises(ValueError, match="declares no field named 'achieved_date'"):
        read_stored_fields({"uid": "task.x"}, Task, ["achieved_date"])
