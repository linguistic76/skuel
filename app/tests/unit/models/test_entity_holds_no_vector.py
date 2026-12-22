"""No model holds a node's vector.

The embedding writer stores five properties on an embedded node: the vector, the
model that made it, when, and two freshness stamps. They are node state
(``EMBEDDING_OWNED_PROPERTIES``, registered on ``Entity``): read where they are
stored, by the vector indexes and by a backend's Cypher, never through a model.
So a model cannot be built with one, a read skips them, a write names none, a
patch that names one is refused, and no JSON answer can carry one.
"""

from __future__ import annotations

from dataclasses import fields

import pytest

from adapters.inbound.boundary import jsonable_content
from adapters.persistence.neo4j.neo4j_mapper import (
    UnknownFieldError,
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
)
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.node_state import EMBEDDING_OWNED_PROPERTIES, node_state
from core.models.task.task import Task
from tests.helpers.stored_node import STAMPS

_STORED = {
    "embedding": [0.25] * 1024,
    "embedding_model": "text-embedding-3-small",
    "embedding_updated_at": "2026-11-07T12:00:00+00:00",
    "embedding_version": "v3",
    "embedding_text_hash": "abc",
}
_LEAVES = sorted(ENTITY_TYPE_CLASS_MAP.values(), key=lambda cls: cls.__name__)


def test_the_stored_properties_under_test_are_the_writers_five() -> None:
    assert frozenset(_STORED) == EMBEDDING_OWNED_PROPERTIES


@pytest.mark.parametrize("cls", [Entity, *_LEAVES], ids=lambda cls: cls.__name__)
def test_no_class_declares_one_and_every_class_registers_all_five(cls: type) -> None:
    assert not EMBEDDING_OWNED_PROPERTIES & {field.name for field in fields(cls)}
    assert node_state(cls) >= EMBEDDING_OWNED_PROPERTIES


@pytest.mark.parametrize("key", sorted(EMBEDDING_OWNED_PROPERTIES))
def test_a_model_cannot_be_built_with_one(key: str) -> None:
    with pytest.raises(TypeError, match=key):
        Task(uid="task_0000000000000001", title="t", user_uid="user_1", **{key: _STORED[key]})


def test_a_read_of_an_embedded_node_builds_a_model_without_them() -> None:
    node = {
        "uid": "task_0000000000000001",
        "title": "Embedded",
        "entity_type": "task",
        "user_uid": "user_0000000000000001",
        **_STORED,
        **STAMPS,
    }
    task = from_neo4j_node(node, Task)
    assert task.title == "Embedded"
    assert not EMBEDDING_OWNED_PROPERTIES & set(vars(task))
    # and what a write or a JSON answer is built from names none of them
    assert not EMBEDDING_OWNED_PROPERTIES & set(to_neo4j_node(task, Task))
    assert not EMBEDDING_OWNED_PROPERTIES & set(jsonable_content(task))


@pytest.mark.parametrize("key", sorted(EMBEDDING_OWNED_PROPERTIES))
def test_a_patch_that_names_one_is_refused(key: str) -> None:
    with pytest.raises(UnknownFieldError):
        to_neo4j_patch({key: _STORED[key]}, Task, uid="task_0000000000000001")
