"""A write never stores a value its field's type cannot read.

``to_neo4j_node`` (a model) and ``to_neo4j_patch`` (a partial update) read every
property they serialize for a field of the class by the read's own rule, and refuse
the write (``UnstorableValueError``) before anything is stored — so no write leaves a
node that every later read refuses (``UnreadableStoredValueError``), a plain field's
value of another kind included (``'45'`` in an ``int`` field, ``1984`` in a ``str`` one, a
number among a ``tuple[str]``'s items). An enum field is stored as its member's value,
and a ``date`` field is stored as its ISO day (``YYYY-MM-DD``);
a key that names no field is refused too (``test_patch_gate_unknown_keys.py``). The vault
door refuses one file, not its batch (``prepare_batch_items``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from neo4j.time import Date as DriverDate

from adapters.persistence.neo4j.batch_preparer import prepare_batch_items
from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    UnstorableValueError,
    _field_specs,
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
)
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.event.event import Event
from core.models.forms.form_template_request import FormTemplateUpdateRequest
from core.models.goal.goal import Goal
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.task.task import Task
from core.services.ingestion.config import ENTITY_CONFIGS, ingested_model_class
from core.services.ingestion.preparer import prepare_entity_data
from core.services.ingestion.validator import validate_entity_data
from core.utils.error_boundary import safe_backend_operation
from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS, UnreadableValueError
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.log_capture import capture_with_call_sites, lines_from

_UID = "task_0123456789abcdef"
_OWNER = "user_0123456789abcdef"


class _Minutes(int):
    """A whole number of a class of its own."""


def _refusal(
    changes: dict[str, Any], entity_class: type = Task
) -> UnstorableValueError:  # boundary: a patch
    with pytest.raises(UnstorableValueError) as refused:
        to_neo4j_patch(changes, entity_class, uid=_UID)
    return refused.value


@pytest.mark.parametrize(
    ("entity_class", "field", "value"),
    [
        pytest.param(Task, "recurrence_pattern", "bogus", id="enum-outside-the-vocabulary"),
        pytest.param(Task, "status", 7, id="enum-holding-a-number"),
        pytest.param(Task, "due_date", "soon", id="date-unparseable"),
        pytest.param(Task, "created_at", "yesterday", id="datetime-unparseable"),
        pytest.param(
            Event, "completed_at", "9999-12-31T23:59:59-08:00", id="datetime-past-the-last-year"
        ),
        pytest.param(
            Event,
            "completed_at",
            datetime.fromisoformat("0001-01-01T00:00:00+07:00"),
            id="datetime-before-the-first-year",
        ),
        pytest.param(Task, "tags", "work", id="collection-a-bare-string"),
        pytest.param(Task, "metadata", "hello", id="dict-not-json"),
        pytest.param(Task, "metadata", [1, 2], id="dict-holding-a-list"),
        pytest.param(Event, "start_time", "9am", id="time-unparseable"),
        pytest.param(Event, "start_time", datetime(2026, 11, 14, 9), id="time-holding-a-datetime"),
        pytest.param(Goal, "milestones", [{"title": "no uid"}], id="nested-item-missing-a-field"),
        pytest.param(Task, "title", None, id="null-on-a-field-that-requires-a-value"),
        pytest.param(Task, "duration_minutes", "45", id="int-holding-a-numeric-string"),
        pytest.param(Task, "duration_minutes", True, id="int-holding-a-bool"),
        pytest.param(PathStep, "estimated_time_minutes", "30", id="step-minutes-quoted"),
        pytest.param(Goal, "progress_percentage", "40", id="float-holding-a-numeric-string"),
        pytest.param(Goal, "progress_percentage", False, id="float-holding-a-bool"),
        pytest.param(Task, "knowledge_mastery_check", "yes", id="bool-holding-a-string"),
        pytest.param(Task, "knowledge_mastery_check", 1, id="bool-holding-an-int"),
        pytest.param(Task, "title", 1984, id="str-holding-a-number"),
        pytest.param(Task, "user_uid", 7, id="newtype-of-str-holding-a-number"),
        pytest.param(Task, "duration_minutes", 30.0, id="int-holding-a-whole-float"),
        pytest.param(Task, "tags", ["a", 2], id="text-collection-holding-a-number"),
        pytest.param(Task, "duration_minutes", 2**63, id="int-past-64-bits"),
        pytest.param(Task, "duration_minutes", -(2**63) - 1, id="negative-int-past-64-bits"),
        pytest.param(Goal, "progress_percentage", 2**63, id="int-past-64-bits-in-a-float-field"),
        pytest.param(Task, "duration_minutes", 10**5000, id="int-too-long-to-print"),
        pytest.param(Task, "tags", ["a", 10**5000], id="int-too-long-to-print-in-a-list"),
        pytest.param(
            LearningPath, "checkpoint_week_intervals", [1, 2**63], id="int-past-64-bits-in-a-list"
        ),
        pytest.param(Goal, "progress_history", ["not a dict"], id="dict-item-not-a-mapping"),
    ],
)
def test_a_value_its_type_cannot_read_refuses_the_patch(
    entity_class: type, field: str, value: object
) -> None:
    refusal = _refusal({field: value}, entity_class)

    assert (refusal.entity_class, refusal.uid, refusal.field) == (
        entity_class.__name__,
        _UID,
        field,
    )
    assert field in str(refusal)


@pytest.mark.parametrize(
    ("changes", "stored"),
    [
        pytest.param({"due_date": date(2026, 11, 20)}, {"due_date": "2026-11-20"}, id="a-date"),
        pytest.param({"due_date": None}, {"due_date": None}, id="a-null-on-an-optional-field"),
        pytest.param({"tags": None}, {"tags": None}, id="a-null-on-a-field-with-a-default"),
        pytest.param({"tags": ["work"]}, {"tags": ["work"]}, id="a-list"),
        pytest.param({"metadata": {"k": 1}}, {"metadata": '{"k": 1}'}, id="a-mapping"),
        pytest.param({"duration_minutes": 30}, {"duration_minutes": 30}, id="an-int"),
        pytest.param(
            {"duration_minutes": 2**63 - 1},
            {"duration_minutes": 2**63 - 1},
            id="the-largest-int-of-64-bits",
        ),
        pytest.param(
            {"duration_minutes": -(2**63)},
            {"duration_minutes": -(2**63)},
            id="the-least-int-of-64-bits",
        ),
        pytest.param(
            {"duration_minutes": _Minutes(30)}, {"duration_minutes": 30}, id="an-int-kind"
        ),
        pytest.param(
            {"goal_progress_contribution": 1},
            {"goal_progress_contribution": 1},
            id="an-int-in-a-float-field",
        ),
        pytest.param(
            {"knowledge_mastery_check": False}, {"knowledge_mastery_check": False}, id="a-bool"
        ),
    ],
)
def test_a_value_its_type_reads_is_stored_as_serialized(
    changes: dict[str, Any], stored: dict[str, Any]
) -> None:
    assert to_neo4j_patch(changes, Task, uid=_UID) == stored


@pytest.mark.parametrize(
    ("authored", "stored"),
    [
        pytest.param("WEEKLY", "weekly", id="casing"),
        pytest.param("Weekly", "weekly", id="mixed-casing"),
    ],
)
def test_an_enum_is_stored_as_its_members_value(authored: str, stored: str) -> None:
    assert to_neo4j_patch({"recurrence_pattern": authored}, Task)["recurrence_pattern"] == stored


def test_an_enum_alias_is_stored_as_the_member_it_names() -> None:
    assert to_neo4j_patch({"status": "pending"}, Task)["status"] == "draft"


@pytest.mark.parametrize(
    ("authored", "stored"),
    [
        pytest.param(datetime(2026, 6, 17, 9, 30), "2026-06-17", id="naive-datetime"),
        pytest.param(datetime(2026, 6, 17, 9, 30, tzinfo=UTC), "2026-06-17", id="aware-datetime"),
        pytest.param("2026-06-17T09:30:00", "2026-06-17", id="iso-datetime-text"),
        pytest.param("2026-06-17T09:30:00Z", "2026-06-17", id="utc-zulu-datetime-text"),
        pytest.param("2026-06-17T09:30:00+07:00", "2026-06-17", id="offset-iso-datetime-text"),
        pytest.param("20260617", "2026-06-17", id="compact-iso-date-text"),
        pytest.param(DriverDate(2026, 6, 17), "2026-06-17", id="driver-date"),
        pytest.param(date(2026, 6, 17), "2026-06-17", id="plain-date"),
    ],
)
def test_a_date_field_stores_its_iso_day(authored: object, stored: str) -> None:
    assert to_neo4j_patch({"due_date": authored}, Task)["due_date"] == stored


def test_a_date_field_refuses_a_space_separated_datetime_string() -> None:
    refusal = _refusal({"due_date": "2026-06-17 09:30:00"}, Task)

    assert refusal.field == "due_date"


def test_a_model_holding_a_datetime_in_a_date_field_stores_its_iso_day() -> None:
    task = Task(uid=_UID, title="T", user_uid=_OWNER, due_date=datetime(2026, 6, 17, 9, 30))
    event = Event(
        uid="event_0123456789abcdef",
        title="E",
        user_uid=_OWNER,
        event_date=datetime(2026, 6, 17, 9, 30, tzinfo=UTC),
    )

    assert to_neo4j_node(task, Task)["due_date"] == "2026-06-17"
    assert to_neo4j_node(event, Event)["event_date"] == "2026-06-17"


def test_a_datetime_field_keeps_its_time() -> None:
    naive = datetime(2026, 6, 17, 9, 30)
    aware = datetime(2026, 6, 17, 9, 30, tzinfo=UTC)
    task = Task(uid=_UID, title="T", user_uid=_OWNER, created_at=aware)

    assert to_neo4j_patch({"created_at": naive}, Task)["created_at"] == "2026-06-17T09:30:00"
    assert to_neo4j_patch({"created_at": aware}, Task)["created_at"] == "2026-06-17T09:30:00+00:00"
    assert to_neo4j_node(task, Task)["created_at"] == "2026-06-17T09:30:00+00:00"


def test_a_model_holding_a_value_of_another_type_refuses_the_write() -> None:
    event = Event(
        uid="event_0123456789abcdef", title="E", user_uid=_OWNER, start_time=datetime.now()
    )  # type: ignore[arg-type]  # the wrong type is the point

    with pytest.raises(UnstorableValueError) as refused:
        to_neo4j_node(event, Event)

    assert (refused.value.entity_class, refused.value.field) == ("Event", "start_time")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("duration_minutes", "45", id="int"),
        pytest.param("goal_progress_contribution", "0.5", id="float"),
        pytest.param("knowledge_mastery_check", "yes", id="bool"),
        pytest.param("description", 42, id="str"),
    ],
)
def test_a_model_holding_a_scalar_of_another_kind_refuses_the_write(
    field: str, value: object
) -> None:
    task = Task(uid=_UID, title="T", user_uid=_OWNER, **{field: value})

    with pytest.raises(UnstorableValueError) as refused:
        to_neo4j_node(task, Task)

    assert (refused.value.entity_class, refused.value.field) == ("Task", field)


def test_a_model_holding_its_own_types_is_stored() -> None:
    task = Task(uid=_UID, title="T", user_uid=_OWNER, due_date=date(2026, 11, 20))

    assert to_neo4j_node(task, Task)["due_date"] == "2026-11-20"


def test_a_patch_is_not_a_model() -> None:
    with pytest.raises(TypeError):
        to_neo4j_node({"title": "T"}, Task)


def test_the_refusal_is_not_taken_for_bad_input() -> None:
    assert issubclass(UnstorableValueError, UnreadableValueError)
    assert issubclass(UnreadableStoredValueError, UnreadableValueError)
    assert not issubclass(UnreadableValueError, DATA_CONVERSION_EXCEPTIONS)


@pytest.mark.asyncio
async def test_a_backend_operation_answers_a_refusal_with_its_own_words() -> None:
    @safe_backend_operation("update")
    async def write() -> Result[None]:
        to_neo4j_patch({"due_date": "soon"}, Task, uid=_UID)
        return Result.ok(None)

    result = await write()

    assert result.is_error
    error = result.expect_error()
    assert error.category is ErrorCategory.SYSTEM
    assert "due_date" in error.message and _UID in error.message


@pytest.mark.asyncio
async def test_the_backend_boundary_logs_a_write_refusal_and_not_a_read_one_again() -> None:
    @safe_backend_operation("update")
    async def write() -> Result[None]:
        to_neo4j_patch({"due_date": "soon"}, Task, uid=_UID)
        return Result.ok(None)

    @safe_backend_operation("get")
    async def read() -> Result[None]:
        raise UnreadableStoredValueError(Task, _UID, "due_date", "soon", "not a date")

    with capture_with_call_sites() as logs:
        await write()
        await read()

    refusals = lines_from(logs, "core/utils/error_boundary.py")
    assert [(line["log_level"], line["event"].split(":")[0]) for line in refusals] == [
        ("error", "Backend operation update refused")
    ]


def test_a_node_missing_a_field_that_requires_a_value_refuses_the_read() -> None:
    with pytest.raises(UnreadableStoredValueError) as refused:
        from_neo4j_node({"uid": _UID, "user_uid": _OWNER}, Task)

    assert (refused.value.field, refused.value.value) == ("title", None)


def test_a_class_resolves_its_fields_once() -> None:
    assert _field_specs(Task) is _field_specs(Task)


class TestTheVaultDoorRefusesTheFileNotTheBatch:
    def test_an_entity_holding_an_unreadable_value_is_left_out(self) -> None:
        good = {"uid": "task.good", "title": "Good", "user_uid": _OWNER, "due_date": "2026-11-20"}
        bad = {"uid": "task.bad", "title": "Bad", "user_uid": _OWNER, "due_date": "soon"}

        items, refused = prepare_batch_items([good, bad], Task)

        assert [item["uid"] for item in items] == ["task.good"]
        assert [(refusal.uid, refusal.field) for refusal in refused] == [("task.bad", "due_date")]

    @pytest.mark.parametrize("authored", ["unknown", "2026-13-45", ["a", "b"], 12345])
    def test_an_unparseable_created_at_is_refused(self, authored: object) -> None:
        prepared = prepare_entity_data(
            EntityType.PATH_STEP,
            {"type": "lesson", "title": "T", "uid": "ps.x.y", "created_at": authored},
            "body",
            Path("t.md"),
            INGESTION_TEST_OWNER,
        )
        prepared.pop(
            "content", None
        )  # the sync moves a chunked type's body into its content chunks before the upsert

        items, refused = prepare_batch_items([prepared], PathStep)

        assert items == []
        assert [refusal.field for refusal in refused] == ["created_at"]

    @pytest.mark.parametrize(
        "authored",
        [
            "2026-03-29T00:00:00Z",
            "2026-03-29T00:00:00+00:00",
            "2026-03-29",
            datetime(2026, 3, 29),
            date(2026, 3, 29),
        ],
    )
    def test_a_created_at_the_read_takes_is_written(self, authored: object) -> None:
        prepared = prepare_entity_data(
            EntityType.PATH_STEP,
            {"type": "lesson", "title": "T", "uid": "ps.x.y", "created_at": authored},
            "body",
            Path("t.md"),
            INGESTION_TEST_OWNER,
        )
        prepared.pop(
            "content", None
        )  # the sync moves a chunked type's body into its content chunks before the upsert

        items, refused = prepare_batch_items([prepared], PathStep)

        assert refused == []
        assert len(items) == 1

    @pytest.mark.parametrize(
        ("entity_type", "model_class", "field_name", "frontmatter"),
        [
            pytest.param(
                EntityType.TASK,
                Task,
                "due_date",
                "type: task\ntitle: T\ndue_date: 2026-06-17 09:30:00\n",
                id="task-due-date-yaml-space",
            ),
            pytest.param(
                EntityType.EVENT,
                Event,
                "event_date",
                "type: event\ntitle: E\nevent_date: 2026-06-17T09:30:00+07:00\n",
                id="event-date-yaml-iso-offset",
            ),
        ],
    )
    def test_a_vault_date_with_a_time_stores_its_iso_day(
        self,
        entity_type: EntityType,
        model_class: type,
        field_name: str,
        frontmatter: str,
    ) -> None:
        parsed = yaml.safe_load(frontmatter)
        prepared = prepare_entity_data(
            entity_type,
            parsed,
            "body",
            Path("item.md"),
            INGESTION_TEST_OWNER,
        )
        prepared.pop(
            "content", None
        )  # the sync moves a chunked type's body into its content chunks before the upsert
        assert validate_entity_data(entity_type, prepared, Path("item.md")).is_ok

        items, refused = prepare_batch_items([prepared], model_class)

        assert refused == []
        assert len(items) == 1
        assert items[0][field_name] == "2026-06-17"

    def test_a_moment_at_the_calendars_edge_refuses_its_own_file(self) -> None:
        """Eight hours short of the last moment of 9999 in Vancouver is past it in UTC.

        ``rescheduled_at`` reaches the write as its author wrote it."""

        def prepared(slug: str, rescheduled_at: str) -> dict[str, Any]:  # boundary: a prepared file
            frontmatter = (
                f"type: event\ntitle: {slug}\nuid: event.{slug}\n"
                f"status: scheduled\nrescheduled_at: {rescheduled_at}\n"
            )
            return prepare_entity_data(
                EntityType.EVENT,
                yaml.safe_load(frontmatter),
                None,
                Path(f"{slug}.md"),
                INGESTION_TEST_OWNER,
            )

        items, refused = prepare_batch_items(
            [
                prepared("good", "2026-10-10T23:00:00-07:00"),
                prepared("edge", '"9999-12-31T23:59:59-08:00"'),
            ],
            Event,
        )

        assert [item["uid"] for item in items] == ["event.good"]
        assert [(refusal.uid, refusal.field) for refusal in refused] == [
            ("event.edge", "rescheduled_at")
        ]

    def test_every_ingested_type_names_the_class_its_nodes_are_read_as(self) -> None:
        for entity_type in ENTITY_CONFIGS:
            model_class = ingested_model_class(entity_type)
            if isinstance(entity_type, EntityType):
                assert model_class is ENTITY_TYPE_CLASS_MAP[entity_type]


class TestFormTemplateStatusIsReadAtTheBoundary:
    @pytest.mark.parametrize("status", ["bogus", "paused"])
    def test_a_status_a_form_template_cannot_hold_is_refused(self, status: str) -> None:
        with pytest.raises(ValueError):
            FormTemplateUpdateRequest(status=status)  # type: ignore[arg-type]  # the wire value

    def test_a_status_it_can_hold_is_read_as_the_enum(self) -> None:
        assert FormTemplateUpdateRequest(status="archived").status is EntityStatus.ARCHIVED  # type: ignore[arg-type]  # the wire value
