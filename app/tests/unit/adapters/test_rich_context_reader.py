"""Every node the rich context carries is read once, as its model, before it reaches ``core/``.

``read_rich_context_nodes`` reads the merged MEGA-QUERY map in place: the six activity
lists under ``entities``, the knowledge / learning-path / path-step lists under ``rich``,
and ``entities.learning_paths`` / ``entities.path_steps`` again from the ``rich`` models.
The maps arrive as the driver hands them: ``Date`` / ``Time`` / ``DateTime`` values, enum
values as text. A node the mapper refuses is in no list and is named once, with its
place in the statement's list, in ``mega_data["unread_rich_nodes"]``; so is a node
whose uid is empty.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any

from neo4j.time import Date as DriverDate
from neo4j.time import DateTime as DriverDateTime
from neo4j.time import Time as DriverTime

from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.constants import EmbeddingGeometry
from core.models.enums import Priority
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.event.event import Event
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.task.task import Task
from core.ports.query_types import UnreadRichNode
from tests.helpers.stored_node import STAMP, STAMPS

_USER = "user_0123456789abcdef"

type _Props = dict[str, Any]  # boundary: a node's stored properties, driver temporals included
type _Merged = dict[str, Any]  # boundary: the merged MEGA-QUERY map


def _task(uid: str, title: str, **overrides: object) -> _Props:
    props: _Props = {
        "uid": uid,
        "title": title,
        "user_uid": _USER,
        "entity_type": "task",
        "status": "active",
        "priority": "high",
        "due_date": DriverDate(2026, 12, 20),
        "created_at": "2026-11-21T03:04:54.336Z",
        "updated_at": STAMP,
    }
    props.update(overrides)
    return props


def _step(uid: str, title: str, **overrides: object) -> _Props:
    props: _Props = {
        "uid": uid,
        "title": title,
        "entity_type": "path_step",
        "status": "active",
        "learning_level": "beginner",
        "publication_state": "published",
        "created_at": STAMP,
        "updated_at": DriverDateTime.from_native(datetime(2026, 11, 20, 9, 30, tzinfo=UTC)),
    }
    props.update(overrides)
    return props


def _merged() -> _Merged:
    path = {
        "uid": "lp.t.feelings",
        "title": "Feelings 101",
        "entity_type": "learning_path",
        **STAMPS,
    }
    steps = [
        {"step": _step("ps.t.noticing", "Noticing"), "graph_context": {"kus": ["ku.t.breath"]}},
        {
            "step": _step("ps.t.naming", "Naming", learning_level="expertish"),
            "graph_context": {},
        },
        {"step": _step("ps.t.labelling", "Labelling"), "graph_context": {}},
    ]
    return {
        "uids": {"active_task_uids": ["task_0000000000000001"]},
        "entities": {
            "tasks": [
                {
                    "entity": _task("task_0000000000000001", "Write"),
                    "graph_context": {"subtasks": []},
                },
                {
                    "entity": _task("task_0000000000000002", "Broken", status="half-done"),
                    "graph_context": {},
                },
            ],
            "events": [
                {
                    "entity": {
                        "uid": "event_0000000000000001",
                        "title": "Run",
                        "user_uid": _USER,
                        "entity_type": "event",
                        "status": "scheduled",
                        "event_date": DriverDate(2026, 12, 20),
                        "start_time": DriverTime(7, 30),
                        "end_time": DriverTime(8, 15),
                        **STAMPS,
                    },
                    "graph_context": {},
                }
            ],
            "learning_paths": [{"entity": dict(path), "graph_context": {"steps": 3}}],
            "path_steps": [
                {"entity": dict(item["step"]), "graph_context": item["graph_context"]}
                for item in steps
            ],
        },
        "rich": {
            "knowledge": [
                {
                    "uid": "ku.t.breath",
                    "ku": {"uid": "ku.t.breath", "title": "Breath", "entity_type": "ku", **STAMPS},
                    "graph_context": {"prerequisites": []},
                }
            ],
            "learning_paths": [{"path": path, "graph_context": {"steps": 3}}],
            "path_steps": steps,
        },
    }


def test_each_activity_node_is_its_model_with_its_values_read() -> None:
    merged = _merged()
    read_rich_context_nodes(merged)

    [task_item] = merged["entities"]["tasks"]
    task = task_item["entity"]
    assert isinstance(task, Task)
    assert task.status is EntityStatus.ACTIVE
    assert task.priority is Priority.HIGH
    assert task.due_date == date(2026, 12, 20) and type(task.due_date) is date
    assert task_item["graph_context"] == {"subtasks": []}

    [event_item] = merged["entities"]["events"]
    event = event_item["entity"]
    assert isinstance(event, Event)
    # The driver's Time values reach the model as times, so a reader can combine them
    # with the event's date.
    assert (event.start_time, event.end_time) == (time(7, 30), time(8, 15))
    assert datetime.combine(event.event_date, event.end_time) == datetime(2026, 12, 20, 8, 15)


def test_each_curriculum_node_is_its_model_read_once() -> None:
    merged = _merged()
    read_rich_context_nodes(merged)

    [ku_item] = merged["rich"]["knowledge"]
    assert isinstance(ku_item["ku"], Ku)
    assert ku_item["uid"] == "ku.t.breath"
    # A Ku with no stored domain holds none, as every Ku read answers.
    assert ku_item["ku"].domain is None

    [path_item] = merged["rich"]["learning_paths"]
    assert isinstance(path_item["path"], LearningPath)
    rich_steps = merged["rich"]["path_steps"]
    assert [type(item["step"]) for item in rich_steps] == [PathStep, PathStep]
    assert rich_steps[0]["step"].updated_at == datetime(2026, 11, 20, 9, 30, tzinfo=UTC)

    # entities.learning_paths / entities.path_steps hold the same model objects.
    assert merged["entities"]["learning_paths"][0]["entity"] is path_item["path"]
    assert [item["entity"] for item in merged["entities"]["path_steps"]] == [
        item["step"] for item in rich_steps
    ]
    assert all(
        entity_item["entity"] is rich_item["step"]
        for entity_item, rich_item in zip(merged["entities"]["path_steps"], rich_steps, strict=True)
    )
    assert merged["entities"]["path_steps"][0]["graph_context"] == {"kus": ["ku.t.breath"]}


def test_a_refused_node_is_in_no_list_and_named_once_at_its_place() -> None:
    merged = _merged()
    read_rich_context_nodes(merged)

    assert [item["entity"].uid for item in merged["entities"]["tasks"]] == ["task_0000000000000001"]
    assert [item["step"].uid for item in merged["rich"]["path_steps"]] == [
        "ps.t.noticing",
        "ps.t.labelling",
    ]
    unread = merged["unread_rich_nodes"]
    assert isinstance(unread, tuple)
    assert [(node.kind, node.uid, node.title, node.position) for node in unread] == [
        (EntityType.TASK, "task_0000000000000002", "Broken", 1),
        (EntityType.PATH_STEP, "ps.t.naming", "Naming", 1),
    ]
    assert all(isinstance(node, UnreadRichNode) for node in unread)
    assert "status='half-done'" in unread[0].reason
    assert "learning_level='expertish'" in unread[1].reason
    # The step is named once, not again for entities.path_steps.
    assert [item["entity"].uid for item in merged["entities"]["path_steps"]] == [
        "ps.t.noticing",
        "ps.t.labelling",
    ]


def _node_maps(merged: _Merged) -> list[_Props]:
    """Every node map of a merged map that has not been read yet."""
    rich, entities = merged["rich"], merged["entities"]
    return [
        *(item["entity"] for key in entities for item in entities[key]),
        *(item["ku"] for item in rich["knowledge"]),
        *(item["path"] for item in rich["learning_paths"]),
        *(item["step"] for item in rich["path_steps"]),
    ]


def test_the_vector_key_with_no_value_reads_as_the_map_without_it() -> None:
    # A statement returns a node as every property but its vector: ``embedding`` is in
    # each map, with no value. The reader builds the model the map without the key
    # builds, and the one a map carrying the vector builds: no model holds a vector.
    absent, keyed, carried = _merged(), _merged(), _merged()
    for props in _node_maps(keyed):
        props["embedding"] = None
    for props in _node_maps(carried):
        props["embedding"] = [0.25] * EmbeddingGeometry.DIMENSION
    assert len(_node_maps(keyed)) == 12

    for merged in (absent, keyed, carried):
        read_rich_context_nodes(merged)

    assert keyed == absent
    assert carried == absent
    assert [node.uid for node in keyed["unread_rich_nodes"]] == [
        "task_0000000000000002",
        "ps.t.naming",
    ]


def test_a_node_with_no_uid_is_named_with_an_empty_uid() -> None:
    merged = _merged()
    del merged["entities"]["tasks"][0]["entity"]["uid"]
    read_rich_context_nodes(merged)

    assert merged["entities"]["tasks"] == []
    # The fixture's two refused nodes come after it.
    node = merged["unread_rich_nodes"][0]
    assert (node.uid, node.title, node.position) == ("", "Write", 0)


def test_a_node_whose_uid_is_empty_is_refused_too() -> None:
    # The mapper reads an empty string as a uid; the context holds no node it cannot find.
    merged = _merged()
    merged["rich"]["path_steps"][0]["step"]["uid"] = ""
    read_rich_context_nodes(merged)

    assert [item["step"].uid for item in merged["rich"]["path_steps"]] == ["ps.t.labelling"]
    assert [
        (node.kind, node.uid, node.title, node.reason, node.position)
        for node in merged["unread_rich_nodes"]
        if node.kind is EntityType.PATH_STEP
    ] == [
        (EntityType.PATH_STEP, "", "Noticing", "has no uid", 0),
        (EntityType.PATH_STEP, "ps.t.naming", "Naming", merged["unread_rich_nodes"][-1].reason, 1),
    ]


def test_a_node_stored_as_another_entity_type_is_refused_and_its_siblings_read() -> None:
    # A Task node holding entity_type='goal' names a valid EntityType that the mapper's
    # Task read refuses, naming the field; it is one unread node, never a failed build.
    merged = _merged()
    merged["entities"]["tasks"].insert(
        0, {"entity": _task("task_0000000000000003", "Misfiled", entity_type="goal")}
    )
    merged["rich"]["knowledge"].append(
        {
            "uid": "ku.t.misfiled",
            "ku": {
                "uid": "ku.t.misfiled",
                "title": "Misfiled Ku",
                "entity_type": "path_step",
            },
        }
    )
    read_rich_context_nodes(merged)

    assert [item["entity"].uid for item in merged["entities"]["tasks"]] == ["task_0000000000000001"]
    assert [item["ku"].uid for item in merged["rich"]["knowledge"]] == ["ku.t.breath"]
    misfiled = [
        (node.kind, node.uid, node.title, node.reason, node.position)
        for node in merged["unread_rich_nodes"]
        if node.title in ("Misfiled", "Misfiled Ku")
    ]
    assert misfiled == [
        (
            EntityType.TASK,
            "task_0000000000000003",
            "Misfiled",
            "Task 'task_0000000000000003': stored entity_type='goal' is unreadable "
            "(names the kind 'goal', not 'task')",
            0,
        ),
        (
            EntityType.KU,
            "ku.t.misfiled",
            "Misfiled Ku",
            "Ku 'ku.t.misfiled': stored entity_type='path_step' is unreadable "
            "(names the kind 'path_step', not 'ku')",
            1,
        ),
    ]


def test_a_stored_entity_type_is_read_by_the_mappers_rule_before_it_is_compared() -> None:
    # The mapper reads 'TASK' (a member's name) and 'ps' (an alias) as their members, so a
    # node storing either is its own type and reads.
    merged = _merged()
    merged["entities"]["tasks"][0]["entity"]["entity_type"] = "TASK"
    merged["rich"]["path_steps"][2]["step"]["entity_type"] = "ps"
    read_rich_context_nodes(merged)

    assert [item["entity"].uid for item in merged["entities"]["tasks"]] == ["task_0000000000000001"]
    assert [item["step"].uid for item in merged["rich"]["path_steps"]] == [
        "ps.t.noticing",
        "ps.t.labelling",
    ]
    assert [node.uid for node in merged["unread_rich_nodes"]] == [
        "task_0000000000000002",
        "ps.t.naming",
    ]


def test_a_map_with_nothing_to_read_names_nothing() -> None:
    merged: _Merged = {"uids": {}, "entities": {}, "rich": {}}
    read_rich_context_nodes(merged)
    assert merged["unread_rich_nodes"] == ()
