"""The backend's mapper reads every field as its declared type, or refuses the read.

``from_neo4j_node`` is every backend's node reader. A stored value its field's type
cannot read raises ``UnreadableStoredValueError`` naming the class, uid and field —
never a model holding the raw value, a default, or ``None`` for a required field.
Each conversion kind is pinned, with the three shapes a lax reader hands back without a
word (a non-string on an enum field, a non-temporal on a date field, an unmatched item in
an enum collection). A plain field (text, a whole number, a number, true or false) and a
collection's items read only a value of their kind, and one of it reads exactly as stored
(an int in a float field stays an int). A moment is read as aware UTC, so one whose UTC
reading lies outside the years a ``datetime`` holds is refused. An enum string reads by ``read_enum_value``'s
rule: a value, a name, any casing, or an alias the enum's parser knows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

import pytest
from neo4j.time import DateTime as DriverDateTime

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    unreadable_fields,
)
from core.models.enums import KuComplexity
from core.models.enums.entity_enums import EntityStatus
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.models.user.user import User
from core.models.user_entry.user_entry import UserEntry
from tests.helpers.stored_node import STAMPS

_UID = "task_0123456789abcdef"


def _task(**properties: Any) -> dict[str, Any]:  # boundary: neo4j node properties
    return {
        "uid": _UID,
        "title": "Probe",
        "entity_type": "task",
        "user_uid": "user_x",
        **STAMPS,
        **properties,
    }


def _refusal(
    node: dict[str, Any], entity_class: type
) -> UnreadableStoredValueError:  # boundary: node
    with pytest.raises(UnreadableStoredValueError) as refused:
        from_neo4j_node(node, entity_class)
    return refused.value


@pytest.mark.parametrize(
    ("field", "stored"),
    [
        pytest.param("status", "bogus", id="enum-string-outside-the-vocabulary"),
        pytest.param("status", 7, id="enum-holding-a-number"),
        pytest.param("status", "none", id="enum-required-read-as-absent"),
        pytest.param("due_date", "garbage", id="date-unparseable"),
        pytest.param("due_date", 20261114, id="date-holding-a-number"),
        pytest.param("created_at", "garbage", id="datetime-unparseable"),
        pytest.param("created_at", 3.5, id="datetime-holding-a-number"),
        pytest.param("created_at", "9999-12-31T23:59:59-08:00", id="datetime-past-the-last-year"),
        pytest.param("created_at", "0001-01-01T00:00:00+07:00", id="datetime-before-the-first"),
        pytest.param(
            "created_at",
            datetime.fromisoformat("9999-12-31T23:59:59-08:00"),
            id="python-datetime-past-the-last-year",
        ),
        pytest.param(
            "created_at",
            DriverDateTime.from_native(datetime.fromisoformat("9999-12-31T23:59:59-08:00")),
            id="driver-datetime-past-the-last-year",
        ),
        pytest.param("tags", "[not json", id="collection-unparseable-json"),
        pytest.param("metadata", "[1, 2]", id="dict-whose-json-is-a-list"),
        pytest.param("metadata", 42, id="dict-holding-a-number"),
        pytest.param("duration_minutes", "45", id="int-holding-a-numeric-string"),
        pytest.param("goal_progress_contribution", "0.5", id="float-holding-a-numeric-string"),
        pytest.param("knowledge_mastery_check", "true", id="bool-holding-a-string"),
        pytest.param("title", 1984, id="str-holding-a-number"),
        pytest.param("user_uid", 7, id="newtype-of-str-holding-a-number"),
        pytest.param("duration_minutes", 15.0, id="int-holding-a-whole-float"),
        pytest.param("duration_minutes", True, id="int-holding-a-bool"),
        pytest.param("goal_progress_contribution", False, id="float-holding-a-bool"),
        pytest.param("knowledge_mastery_check", 1, id="bool-holding-an-int"),
        pytest.param("tags", ["a", 2], id="text-collection-holding-a-number"),
        pytest.param("tags", "42", id="text-collection-whose-json-is-a-number"),
    ],
)
def test_a_value_its_type_cannot_read_refuses_the_read(field: str, stored: object) -> None:
    refusal = _refusal(_task(**{field: stored}), Task)

    assert (refusal.entity_class, refusal.uid, refusal.field, refusal.value) == (
        "Task",
        _UID,
        field,
        stored,
    )


def test_an_entry_whose_content_is_a_number_refuses_the_read() -> None:
    """The entry counts its content's words when it is built; the read refuses first."""
    refusal = _refusal(
        {"uid": "ue_0123456789abcdef", "title": "E", "user_uid": "user_x", "content": 42, **STAMPS},
        UserEntry,
    )

    assert (refusal.entity_class, refusal.field, refusal.value) == ("UserEntry", "content", 42)


def test_a_time_it_cannot_parse_refuses_the_read() -> None:
    refusal = _refusal(
        {
            "uid": "event_0123456789abcdef",
            "title": "E",
            "user_uid": "user_x",
            "start_time": "25:99",
            **STAMPS,
        },
        Event,
    )

    assert refusal.field == "start_time"
    assert from_neo4j_node(
        {
            "uid": "event_0123456789abcdef",
            "title": "E",
            "user_uid": "user_x",
            "start_time": "09:30:00",
            **STAMPS,
        },
        Event,
    ).start_time == time(9, 30)


def test_an_unauthored_optional_enum_written_none_reads_as_absent() -> None:
    ku = from_neo4j_node({"uid": "ku.test.x", "title": "X", "complexity": "none", **STAMPS}, Ku)

    assert ku.complexity is None


def test_a_nested_item_it_cannot_read_refuses_the_outer_read() -> None:
    """A milestone authored without its ``uid`` cannot build a ``Milestone``; the goal
    read refuses, naming the goal and its field, not the milestone."""
    node = {
        "uid": "goal_0123456789abcdef",
        "title": "G",
        "user_uid": "user_x",
        "milestones": '[{"title": "M1"}]',
        **STAMPS,
    }

    refusal = _refusal(node, Goal)

    assert (refusal.entity_class, refusal.uid, refusal.field) == (
        "Goal",
        "goal_0123456789abcdef",
        "milestones",
    )


def test_a_nested_item_that_is_not_an_object_refuses_the_read() -> None:
    node = {
        "uid": "goal_0123456789abcdef",
        "title": "G",
        "user_uid": "user_x",
        "milestones": '["M1"]',
        **STAMPS,
    }

    assert _refusal(node, Goal).field == "milestones"


def test_readable_values_still_read() -> None:
    task = from_neo4j_node(
        _task(
            status="ACTIVE",
            due_date="2026-11-14T09:00:00",
            created_at="2026-11-14T09:00:00+00:00",
            tags='["a", "b"]',
            metadata='{"k": 1}',
        ),
        Task,
    )
    milestones = from_neo4j_node(
        {
            "uid": "goal_x",
            "title": "G",
            "user_uid": "user_x",
            "milestones": '[{"uid": "ms.1", "title": "M1"}]',
            **STAMPS,
        },
        Goal,
    ).milestones

    assert task.status is EntityStatus.ACTIVE
    assert task.due_date == date(2026, 11, 14)
    assert isinstance(task.created_at, datetime)
    assert task.tags == ("a", "b")
    assert task.metadata == {"k": 1}
    assert milestones == (Milestone(uid="ms.1", title="M1"),)


@pytest.mark.parametrize(
    ("node", "entity_class", "field"),
    [
        pytest.param(
            {
                "uid": "goal_x",
                "title": "G",
                "user_uid": "user_x",
                "progress_history": '["x"]',
                **STAMPS,
            },
            Goal,
            "progress_history",
            id="a-dict-item-that-is-not-a-mapping",
        ),
        pytest.param(
            {"uid": "user_x", "title": "U", "active_entity_uids": [1]},
            User,
            "active_entity_uids",
            id="a-set-item-of-another-kind",
        ),
    ],
)
def test_a_collection_item_of_another_kind_refuses_the_read(
    node: dict[str, Any],  # boundary: neo4j node properties
    entity_class: type,
    field: str,
) -> None:
    assert _refusal(node, entity_class).field == field


@pytest.mark.parametrize(
    ("stored", "reason"),
    [
        pytest.param({"duration_minutes": "45"}, "it holds text, not a whole number", id="text"),
        pytest.param(
            {"duration_minutes": 45.5},
            "it holds a decimal number, not a whole number",
            id="decimal",
        ),
        pytest.param(
            {"goal_progress_contribution": "0.5"}, "it holds text, not a number", id="number"
        ),
        pytest.param(
            {"knowledge_mastery_check": "yes"},
            "it holds text, not true or false",
            id="true-or-false",
        ),
        pytest.param({"description": 42}, "it holds a whole number, not text", id="whole-number"),
        pytest.param(
            {"duration_minutes": True}, "it holds true or false, not a whole number", id="a-bool"
        ),
        pytest.param({"tags": ["a", 2]}, "an item is a whole number, not text", id="an-item"),
        pytest.param({"status": 7}, "it holds an int, not an EntityStatus", id="an-enum"),
    ],
)
def test_a_refusal_names_what_the_value_is_and_what_the_field_takes(
    stored: dict[str, Any],  # boundary: neo4j node properties
    reason: str,
) -> None:
    assert _refusal(_task(**stored), Task).reason == reason


@pytest.mark.parametrize(
    ("field", "stored"),
    [
        pytest.param("duration_minutes", 30, id="int"),
        pytest.param("goal_progress_contribution", 0.5, id="float"),
        pytest.param("goal_progress_contribution", 1, id="an-int-in-a-float-field-stays-an-int"),
        pytest.param("knowledge_mastery_check", True, id="bool"),
        pytest.param("description", "Sit still", id="str"),
        pytest.param("user_uid", "user_y", id="newtype-of-str"),
    ],
)
def test_a_value_of_its_kind_reads_exactly_as_stored(field: str, stored: object) -> None:
    value = getattr(from_neo4j_node(_task(**{field: stored}), Task), field)

    assert (value, type(value)) == (stored, type(stored))


def test_a_collection_of_its_kinds_reads_its_items_as_stored() -> None:
    task = from_neo4j_node(_task(tags=["a", "b"]), Task)
    goal = from_neo4j_node(
        {
            "uid": "goal_x",
            "title": "G",
            "user_uid": "user_x",
            "progress_percentage": 40,
            "progress_history": '[{"value": 40}]',
            **STAMPS,
        },
        Goal,
    )
    user = from_neo4j_node({"uid": "user_x", "title": "U", "active_entity_uids": ["a"]}, User)

    assert task.tags == ("a", "b")
    assert (goal.progress_percentage, type(goal.progress_percentage)) == (40, int)
    assert goal.progress_history == ({"value": 40},)
    assert user.active_entity_uids == {"a"}


@dataclass(frozen=True)
class _Tagged:
    uid: str
    statuses: tuple[EntityStatus, ...] = ()


def test_an_enum_collection_item_outside_the_vocabulary_refuses_the_read() -> None:
    assert _refusal({"uid": "x", "statuses": '["active", "bogus"]'}, _Tagged).field == "statuses"
    assert _refusal({"uid": "x", "statuses": ["active", "bogus"]}, _Tagged).field == "statuses"


def test_an_enum_collection_reads_its_items_as_members() -> None:
    assert from_neo4j_node({"uid": "x", "statuses": ["active"]}, _Tagged).statuses == (
        EntityStatus.ACTIVE,
    )


def test_the_census_reads_every_refusal_without_stopping_at_the_first() -> None:
    refusals = unreadable_fields(_task(status="bogus", due_date="garbage", title="fine"), Task)

    assert sorted(refusal.field for refusal in refusals) == ["due_date", "status"]
    assert unreadable_fields(_task(status="active"), Task) == []


class TestAnEnumStringReadsByOneRule:
    """The mapper reads an enum string through ``read_enum_value``."""

    @pytest.mark.parametrize("stored", ["basic", "BASIC", "Basic"])
    def test_casing_and_member_names(self, stored: str) -> None:
        ku = from_neo4j_node({"uid": "ku.test.x", "title": "X", "complexity": stored, **STAMPS}, Ku)

        assert ku.complexity is KuComplexity.BASIC

    def test_an_alias_its_parser_knows(self) -> None:
        assert from_neo4j_node(_task(status="pending"), Task).status is EntityStatus.from_string(
            "pending"
        )

    def test_a_value_outside_the_vocabulary(self) -> None:
        with pytest.raises(UnreadableStoredValueError):
            from_neo4j_node({"uid": "ku.test.x", "title": "X", "complexity": "bogus"}, Ku)

    def test_a_required_status_written_none(self) -> None:
        with pytest.raises(UnreadableStoredValueError):
            from_neo4j_node(_task(status="none"), Task)


def test_the_refusal_is_not_taken_for_bad_input() -> None:
    """Not a ``ValueError``: ``with_error_handling`` would answer it as a validation
    failure, and a ``DATA_CONVERSION_EXCEPTIONS`` catch would swallow it."""
    from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS

    assert not issubclass(UnreadableStoredValueError, DATA_CONVERSION_EXCEPTIONS)


@dataclass(frozen=True)
class _Required:
    uid: str
    status: EntityStatus
    tags: tuple[str, ...] = ()
    note: str | None = "kept"


class TestANullReadsAsAnAbsentKey:
    """Neo4j stores no null, so a null — a map projection's, or a JSON blob's — reads as
    the key's absence: the field's default, ``None`` where the field allows it, and a
    refusal where the field has neither."""

    def test_a_null_on_a_field_with_a_default_reads_as_the_default(self) -> None:
        read = from_neo4j_node({"uid": "x", "status": "active", "tags": None}, _Required)

        assert read.tags == ()

    def test_a_null_on_an_optional_field_reads_as_none(self) -> None:
        assert (
            from_neo4j_node({"uid": "x", "status": "active", "note": None}, _Required).note is None
        )

    def test_a_null_on_a_required_field_with_no_default_refuses_the_read(self) -> None:
        refusal = _refusal({"uid": "x", "status": None}, _Required)

        assert (refusal.field, refusal.value) == ("status", None)
        assert [r.field for r in unreadable_fields({"uid": "x", "status": None}, _Required)] == [
            "status"
        ]

    def test_a_null_inside_a_preferences_blob_reads_as_its_default(self) -> None:
        from core.models.enums import TimeOfDay
        from core.models.user.user import User

        blob = '{"preferred_time_of_day": null, "available_minutes_daily": 90}'
        user = from_neo4j_node({"uid": "user_x", "title": "x", "preferences": blob}, User)

        assert user.preferences.preferred_time_of_day is TimeOfDay.ANYTIME
        assert user.preferences.available_minutes_daily == 90


def _read(node: dict[str, Any], entity_class: type) -> bool:  # boundary: node properties
    try:
        from_neo4j_node(node, entity_class)
    except UnreadableStoredValueError:
        return False
    return True


class TestTheCensusRefusesWhatTheReadRefuses:
    """``unreadable_fields`` is the read, collected: a node it names nothing on reads, and
    a node the read refuses has every refusing field named — a required property the node
    does not hold among them."""

    def test_a_required_field_the_node_does_not_hold_is_named(self) -> None:
        untitled = {"uid": _UID, "entity_type": "task", "user_uid": "user_x", **STAMPS}

        assert [(r.field, r.value, r.reason) for r in unreadable_fields(untitled, Task)] == [
            ("title", None, "is absent, and the field requires a value")
        ]

    def test_an_absent_field_with_a_default_or_allowing_none_is_not(self) -> None:
        assert unreadable_fields({"uid": "x", "status": "active"}, _Required) == []

    @pytest.mark.parametrize(
        ("node", "entity_class"),
        [
            pytest.param(_task(), Task, id="complete"),
            pytest.param(
                {"uid": _UID, "entity_type": "task", "user_uid": "u"}, Task, id="no-title"
            ),
            pytest.param({"uid": _UID, "title": "t", "entity_type": "task"}, Task, id="no-owner"),
            pytest.param(_task(status="bogus"), Task, id="unreadable-value"),
            pytest.param({"uid": "x", "status": "active"}, _Required, id="defaults-absent"),
            pytest.param({"uid": "x"}, _Required, id="required-enum-absent"),
            pytest.param({"uid": "x", "status": None}, _Required, id="required-enum-null"),
            pytest.param(
                {"uid": "x", "status": "active", "tags": None},
                _Required,
                id="null-default",
            ),
        ],
    )
    def test_the_census_names_nothing_exactly_when_the_node_reads(
        self,
        node: dict[str, Any],  # boundary: node properties
        entity_class: type,
    ) -> None:
        assert (unreadable_fields(node, entity_class) == []) is _read(node, entity_class)
