"""Who wrote a thing, and what it was made from, are fields of the types that record one.

``Entity`` declares neither ``created_by`` nor ``parent_entity_uid``. ``created_by`` is
declared on the types a person or a reply writes (an entry, a form submission, the two
reports, a revised exercise) and on a learning path, whose vault file authors it;
``parent_entity_uid`` on a revised exercise, which names the report it answers. Held here:
the declaration table; a node of another type that stores one reads as its model, without
it; the vault door's refusal of a file that authors one on a type that does not declare
it; and the entry's and the submission's JSON answers.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from adapters.persistence.neo4j.batch_preparer import prepare_batch_items
from adapters.persistence.neo4j.neo4j_mapper import UnknownFieldError, from_neo4j_node
from core.models.entity import Entity
from core.models.entity_converters import entity_to_response
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.forms.form_submission import FormSubmission
from core.models.pathways.learning_path import LearningPath
from core.models.task.task import Task
from core.models.user_entry.user_entry import UserEntry
from core.services.ingestion.preparer import prepare_entity_data
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.stored_node import STAMPS

DECLARED_ON = {
    "created_by": {
        EntityType.USER_ENTRY,
        EntityType.FORM_SUBMISSION,
        EntityType.ACTIVITY_REPORT,
        EntityType.ENTRY_REPORT,
        EntityType.REVISED_EXERCISE,
        EntityType.LEARNING_PATH,
    },
    "parent_entity_uid": {EntityType.REVISED_EXERCISE},
}


def _declares(model: type, name: str) -> bool:
    return name in {field.name for field in dataclasses.fields(model)}


@pytest.mark.parametrize("name", sorted(DECLARED_ON))
def test_the_base_declares_neither(name: str) -> None:
    assert not _declares(Entity, name)


def test_the_base_has_no_derived_property() -> None:
    assert "is_derived" not in vars(Entity)


@pytest.mark.parametrize("name", sorted(DECLARED_ON))
def test_each_is_declared_on_the_types_that_record_it_and_no_other(name: str) -> None:
    holders = {
        entity_type
        for entity_type, model in ENTITY_TYPE_CLASS_MAP.items()
        if _declares(model, name)
    }

    assert holders == DECLARED_ON[name]


def test_a_task_node_that_stores_both_reads_as_a_task_without_them() -> None:
    task = from_neo4j_node(
        {
            "uid": "task_0123456789abcdef",
            "title": "T",
            "user_uid": "user_x",
            "created_by": "user_stray",
            "parent_entity_uid": "task_0123456789abcde0",
            **STAMPS,
        },
        Task,
    )

    assert task.title == "T"
    assert not set(DECLARED_ON) & {field.name for field in dataclasses.fields(task)}


def test_a_revised_exercise_reads_the_report_it_was_made_from_and_its_teacher() -> None:
    revision = from_neo4j_node(
        {
            "uid": "re_0123456789abcdef",
            "title": "Try again",
            "user_uid": "user_teacher",
            "created_by": "user_teacher",
            "parent_entity_uid": "er_0123456789abcdef",
            **STAMPS,
        },
        RevisedExercise,
    )

    assert (revision.created_by, revision.parent_entity_uid) == (
        "user_teacher",
        "er_0123456789abcdef",
    )


@pytest.mark.parametrize("field", sorted(DECLARED_ON))
def test_a_task_file_authoring_one_is_refused(field: str) -> None:
    prepared = prepare_entity_data(
        EntityType.TASK,
        {"type": "task", "title": "T", "uid": "task.made.one", field: "system"},
        "",
        Path("t.md"),
        INGESTION_TEST_OWNER,
    )

    items, refused = prepare_batch_items([prepared], Task)

    assert items == []
    assert [(type(refusal), refusal.field) for refusal in refused] == [(UnknownFieldError, field)]


def test_a_path_file_authoring_who_made_it_is_stored() -> None:
    prepared = prepare_entity_data(
        EntityType.LEARNING_PATH,
        {
            "type": "learning_path",
            "title": "P",
            "uid": "lp.made.path",
            "created_by": "system",
        },
        "",
        Path("p.md"),
        INGESTION_TEST_OWNER,
    )

    items, refused = prepare_batch_items([prepared], LearningPath)

    assert refused == []
    assert items[0]["created_by"] == "system"


def test_an_entry_answers_who_wrote_it_and_no_derivation() -> None:
    entry = UserEntry(uid="ue_0123456789abcdef", title="E", user_uid="user_x", created_by="user_x")

    answer = entity_to_response(entry)

    assert answer["created_by"] == "user_x"
    assert not {"parent_entity_uid", "is_derived"} & set(answer)


def test_a_form_submission_answers_who_wrote_it() -> None:
    submission = FormSubmission(
        uid="fs_0123456789abcdef", title="F", user_uid="user_x", created_by="user_x"
    )

    assert entity_to_response(submission)["created_by"] == "user_x"
