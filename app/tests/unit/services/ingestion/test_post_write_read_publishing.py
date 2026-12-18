"""What the vault door publishes from its post-write read, and what a lost read costs.

``UnifiedIngestionService`` reads each completed or reopened entity back as a typed
row (``IngestionWriteBackend.read_post_write_rows``) and builds its event from that
row. These tests hold the service's half over a fake backend: the order of the reads
around the stamp clear, that a failed read loses its batch's events and nothing
else, and that an entity the read refused loses its own event while the batch's
others are published — each loss logged at ERROR, since nothing retries it.

The stored shapes are held by ``tests/unit/adapters/test_post_write_rows.py`` and,
against a graph, by ``tests/integration/test_vault_door_status_transitions.py``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from structlog.testing import capture_logs

from core.events import (
    BaseEvent,
    CalendarEventCompleted,
    GoalAchieved,
    GoalReopened,
    TaskCompleted,
    TaskReopened,
)
from core.ingestion.ingestion_types import (
    EventCompletionRow,
    GoalAchievementRow,
    GoalReopenRow,
    PostWriteRow,
    PostWriteRows,
    TaskCompletionRow,
    TaskReopenRow,
)
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.type_hints import UserUID
from core.services.ingestion.unified_ingestion_service import UnifiedIngestionService
from core.utils.result_simplified import Errors, Result
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER

OWNER = UserUID("user_0123456789abcdef")


class _Bus:
    def __init__(self, trace: list[str]) -> None:
        self.published: list[BaseEvent] = []
        self._trace = trace

    async def publish_async(self, event: BaseEvent) -> None:
        self.published.append(event)
        self._trace.append(f"publish:{type(event).__name__}")

    def of(self, *event_classes: type) -> list[Any]:  # boundary: any of the five event classes
        return [e for e in self.published if isinstance(e, event_classes)]


class _Backend:
    """Answers each row class from ``rows``; ``failing`` and ``unread`` name what a read loses."""

    def __init__(
        self,
        trace: list[str],
        rows: dict[type, dict[str, PostWriteRow]],
        *,
        failing: tuple[type, ...] = (),
        unread: dict[type, tuple[str, ...]] | None = None,
    ) -> None:
        self._trace = trace
        self._rows = rows
        self._failing = failing
        self._unread = unread or {}
        self.reads: list[tuple[EntityType, type, list[str]]] = []

    async def apply_task_creation_due_dates(self, uids: list[str]) -> int:
        self._trace.append("creation_rule")
        return 0

    async def clear_completion_stamps(self, field_name: str, uids: list[str]) -> int:
        self._trace.append("stamp_clear")
        return len(uids)

    async def read_post_write_rows(
        self, entity_type: EntityType, row_class: type, uids: list[str]
    ) -> Result[PostWriteRows[PostWriteRow]]:
        self._trace.append(f"read:{row_class.__name__}")
        self.reads.append((entity_type, row_class, list(uids)))
        if row_class in self._failing:
            return Result.fail(Errors.database("read_post_write_rows", "graph away"))
        unread = self._unread.get(row_class, ())
        held = self._rows.get(row_class, {})
        return Result.ok(
            PostWriteRows(
                {uid: held[uid] for uid in uids if uid in held and uid not in unread},
                tuple(uid for uid in uids if uid in unread),
            )
        )


def _door(
    rows: dict[type, dict[str, PostWriteRow]],
    *,
    failing: tuple[type, ...] = (),
    unread: dict[type, tuple[str, ...]] | None = None,
    with_bus: bool = True,
) -> tuple[UnifiedIngestionService, _Backend, _Bus, list[str]]:
    trace: list[str] = []
    backend = _Backend(trace, rows, failing=failing, unread=unread)
    bus = _Bus(trace)
    service = UnifiedIngestionService(
        write_backend=backend,  # type: ignore[arg-type]
        bulk_backend=object(),  # type: ignore[arg-type]
        default_user_uid=INGESTION_TEST_OWNER,
        event_bus=bus if with_bus else None,  # type: ignore[arg-type]
    )
    return service, backend, bus, trace


def _file(uid: str, status: str | None) -> dict[str, Any]:  # boundary: a prepared entity dict
    return {"uid": uid, "user_uid": OWNER, "status": status}


def _errors(logs: list[Any]) -> list[str]:  # boundary: structlog event dicts
    return [line["event"] for line in logs if line["log_level"] == "error"]


# One batch that completes task.done and reopens task.back.
_TASK_FILES = [_file("task.done", "completed"), _file("task.back", "active")]
_TASK_PRIOR = {"task.done": "active", "task.back": "completed"}
_TASK_ROWS: dict[type, dict[str, PostWriteRow]] = {
    TaskCompletionRow: {"task.done": TaskCompletionRow(OWNER, None, None, None)},
    TaskReopenRow: {"task.back": TaskReopenRow(OWNER)},
}


# ---------------------------------------------------------------------------
# order
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_completion_read_follows_the_creation_rule_and_precedes_the_clear() -> None:
    """``was_overdue`` reads the due date the keep-a-day rule wrote; the completion is
    announced before any stamp is cleared; the reopen read follows the clear."""
    service, backend, _bus, trace = _door(_TASK_ROWS)

    await service._apply_primitive_parity(EntityType.TASK, _TASK_FILES, _TASK_PRIOR)

    assert trace[:6] == [
        "creation_rule",
        "read:TaskCompletionRow",
        "publish:TaskCompleted",
        "stamp_clear",
        "read:TaskReopenRow",
        "publish:TaskReopened",
    ]
    assert backend.reads == [
        (EntityType.TASK, TaskCompletionRow, ["task.done"]),
        (EntityType.TASK, TaskReopenRow, ["task.back"]),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entity_type", "completion_row", "reopen_row"),
    [
        (EntityType.TASK, TaskCompletionRow, TaskReopenRow),
        (EntityType.GOAL, GoalAchievementRow, GoalReopenRow),
        (EntityType.EVENT, EventCompletionRow, None),
        (EntityType.HABIT, None, None),
        (EntityType.CHOICE, None, None),
    ],
    ids=str,
)
async def test_each_domain_is_read_as_its_own_rows_and_only_those(
    entity_type: EntityType, completion_row: type | None, reopen_row: type | None
) -> None:
    """A domain with no completion or reopen event is not read for one."""
    service, backend, _bus, trace = _door({})

    await service._apply_primitive_parity(
        entity_type,
        [_file("x.done", "completed"), _file("x.back", "active")],
        {"x.done": "active", "x.back": "completed"},
    )

    assert [row_class for _, row_class, _ in backend.reads] == [
        row_class for row_class in (completion_row, reopen_row) if row_class is not None
    ]
    assert "stamp_clear" in trace


@pytest.mark.asyncio
async def test_with_no_bus_nothing_is_read() -> None:
    """The rows exist only to build events; the clear is not an announcement and runs."""
    service, backend, _bus, trace = _door(_TASK_ROWS, with_bus=False)

    await service._apply_primitive_parity(EntityType.TASK, _TASK_FILES, _TASK_PRIOR)

    assert backend.reads == []
    assert trace == ["creation_rule", "stamp_clear"]


# ---------------------------------------------------------------------------
# what each row publishes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_each_event_names_the_owner_its_own_row_holds() -> None:
    """The owner is the stored node's at read time, entity by entity."""
    other = UserUID("user_fedcba9876543210")
    rows = {
        TaskCompletionRow: {
            "task.mine": TaskCompletionRow(OWNER, None, None, None),
            "task.theirs": TaskCompletionRow(other, None, None, None),
        }
    }
    service, _backend, bus, _trace = _door(rows)

    await service._apply_primitive_parity(
        EntityType.TASK,
        [_file("task.mine", "completed"), _file("task.theirs", "completed")],
        {},
    )

    assert [(e.task_uid, e.user_uid) for e in bus.of(TaskCompleted)] == [
        ("task.mine", OWNER),
        ("task.theirs", other),
    ]


@pytest.mark.asyncio
async def test_a_node_gone_at_read_time_is_announced_by_nobody() -> None:
    service, _backend, bus, _trace = _door({})

    with capture_logs() as logs:
        await service._apply_primitive_parity(EntityType.TASK, _TASK_FILES, _TASK_PRIOR)

    assert bus.of(TaskCompleted, TaskReopened) == []
    assert [line for line in logs if line["log_level"] in ("warning", "error", "critical")] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "announced"),
    [
        (EntityStatus.ACTIVE, True),
        (EntityStatus.DRAFT, True),
        (EntityStatus.ARCHIVED, False),
        (EntityStatus.COMPLETED, False),
        (None, False),
    ],
    ids=str,
)
async def test_a_goal_is_reopened_only_onto_a_working_status_it_holds_at_read_time(
    status: EntityStatus | None, announced: bool
) -> None:
    """The file said the goal left completed; the row says where the node is now."""
    service, _backend, bus, _trace = _door(
        {GoalReopenRow: {"goal.g": GoalReopenRow(OWNER, status)}}
    )

    await service._apply_primitive_parity(
        EntityType.GOAL, [_file("goal.g", "active")], {"goal.g": "completed"}
    )

    assert len(bus.of(GoalReopened)) == (1 if announced else 0)


# ---------------------------------------------------------------------------
# a lost read
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_completion_read_loses_that_batchs_completions_and_nothing_else() -> None:
    service, _backend, bus, trace = _door(_TASK_ROWS, failing=(TaskCompletionRow,))

    with capture_logs() as logs:
        await service._apply_primitive_parity(EntityType.TASK, _TASK_FILES, _TASK_PRIOR)

    assert bus.of(TaskCompleted) == []
    assert [e.task_uid for e in bus.of(TaskReopened)] == ["task.back"]
    assert "stamp_clear" in trace
    (error,) = _errors(logs)
    assert "Failed to read back 1 task entit(ies)" in error
    assert "completion events are not published" in error
    assert "graph away" in error


@pytest.mark.asyncio
async def test_a_failed_reopen_read_loses_that_batchs_reopens_and_nothing_else() -> None:
    service, _backend, bus, trace = _door(_TASK_ROWS, failing=(TaskReopenRow,))

    with capture_logs() as logs:
        await service._apply_primitive_parity(EntityType.TASK, _TASK_FILES, _TASK_PRIOR)

    assert [e.task_uid for e in bus.of(TaskCompleted)] == ["task.done"]
    assert bus.of(TaskReopened) == []
    assert "stamp_clear" in trace
    (error,) = _errors(logs)
    assert "reopen events are not published" in error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entity_type", "row_class", "event_class", "row"),
    [
        (
            EntityType.TASK,
            TaskCompletionRow,
            TaskCompleted,
            TaskCompletionRow(OWNER, None, None, None),
        ),
        (
            EntityType.GOAL,
            GoalAchievementRow,
            GoalAchieved,
            GoalAchievementRow(OWNER, None, None),
        ),
        (
            EntityType.EVENT,
            EventCompletionRow,
            CalendarEventCompleted,
            EventCompletionRow(OWNER, None, None),
        ),
    ],
    ids=str,
)
async def test_an_entity_the_read_refused_loses_its_own_completion_only(
    entity_type: EntityType, row_class: type, event_class: type, row: PostWriteRow
) -> None:
    """Per entity, not per batch: the entities beside it are announced, and the one
    that is not is named at ERROR."""
    uids = ["x.before", "x.bad", "x.after"]
    service, _backend, bus, _trace = _door(
        {row_class: {"x.before": row, "x.after": row}}, unread={row_class: ("x.bad",)}
    )

    with capture_logs() as logs:
        await service._apply_primitive_parity(
            entity_type, [_file(uid, "completed") for uid in uids], {}
        )

    assert len(bus.of(event_class)) == 2
    (error,) = _errors(logs)
    assert "x.bad" in error
    assert "x.before" not in error
    assert "completion event cannot be built" in error
    assert "not published" in error


@pytest.mark.asyncio
async def test_a_completion_at_the_calendars_edge_costs_that_entity_its_event_only() -> None:
    """A completion day with no end the calendar can hold: the completions beside it
    are announced, the stamp clear and the reopens of the batch still run, and the
    one that is not announced is named at ERROR."""
    row = TaskCompletionRow(OWNER, None, None, None)
    service, _backend, bus, trace = _door(
        {
            TaskCompletionRow: {
                "task.before": row,
                "task.edge": TaskCompletionRow(OWNER, date(9999, 12, 31), None, None),
                "task.after": row,
            },
            TaskReopenRow: {"task.back": TaskReopenRow(OWNER)},
        }
    )
    files = [
        _file("task.before", "completed"),
        _file("task.edge", "completed"),
        _file("task.after", "completed"),
        _file("task.back", "active"),
    ]

    with capture_logs() as logs:
        await service._apply_primitive_parity(EntityType.TASK, files, {"task.back": "completed"})

    assert [e.task_uid for e in bus.of(TaskCompleted)] == ["task.before", "task.after"]
    assert [e.task_uid for e in bus.of(TaskReopened)] == ["task.back"]
    assert "stamp_clear" in trace
    (error,) = _errors(logs)
    assert "task.edge" in error
    assert "task.before" not in error
    assert "calendar's edge" in error
    assert "not published" in error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entity_type", "row_class", "event_class", "row"),
    [
        (EntityType.TASK, TaskReopenRow, TaskReopened, TaskReopenRow(OWNER)),
        (
            EntityType.GOAL,
            GoalReopenRow,
            GoalReopened,
            GoalReopenRow(OWNER, EntityStatus.ACTIVE),
        ),
    ],
    ids=str,
)
async def test_an_entity_the_read_refused_loses_its_own_reopen_only(
    entity_type: EntityType, row_class: type, event_class: type, row: PostWriteRow
) -> None:
    uids = ["x.before", "x.bad", "x.after"]
    service, _backend, bus, _trace = _door(
        {row_class: {"x.before": row, "x.after": row}}, unread={row_class: ("x.bad",)}
    )

    with capture_logs() as logs:
        await service._apply_primitive_parity(
            entity_type,
            [_file(uid, "active") for uid in uids],
            dict.fromkeys(uids, "completed"),
        )

    assert len(bus.of(event_class)) == 2
    (error,) = _errors(logs)
    assert "x.bad" in error
    assert "reopen event cannot be built" in error
