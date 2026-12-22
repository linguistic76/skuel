"""A body, a summary and a word count are fields of the types that hold one.

``Entity`` declares none of ``content``, ``summary`` and ``word_count``. Each is declared
on the types that write it and read it: an entry and a resource hold a body; a learning
path a summary; an entry, a path step and a Ku a word count. Held here: the declaration
table; an entry's count of its own words; a node of another type that stores one of the
three reads as its model, without it; the vault door's refusal of a file that authors one
on a type that does not declare it; the entry's JSON answer; and the curriculum text
Askesis is handed, which is the cited resources.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from adapters.persistence.neo4j.batch_preparer import prepare_batch_items
from adapters.persistence.neo4j.neo4j_mapper import UnknownFieldError, from_neo4j_node
from core.models.askesis.ps_bundle import PsBundle
from core.models.entity import Entity
from core.models.entity_converters import entity_to_response
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.forms.form_submission import FormSubmission
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.resource.resource import Resource
from core.models.task.task import Task
from core.models.user_entry.user_entry import UserEntry
from core.services.ingestion.preparer import prepare_entity_data
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.stored_node import STAMPS

DECLARED_ON = {
    "content": {EntityType.USER_ENTRY, EntityType.RESOURCE},
    "summary": {EntityType.LEARNING_PATH},
    "word_count": {EntityType.USER_ENTRY, EntityType.PATH_STEP, EntityType.KU},
}


def _declares(model: type, name: str) -> bool:
    return name in {field.name for field in dataclasses.fields(model)}


@pytest.mark.parametrize("name", sorted(DECLARED_ON))
def test_the_base_declares_none_of_the_three(name: str) -> None:
    assert not _declares(Entity, name)


@pytest.mark.parametrize("name", sorted(DECLARED_ON))
def test_each_is_declared_on_the_types_that_hold_it_and_no_other(name: str) -> None:
    holders = {
        entity_type
        for entity_type, model in ENTITY_TYPE_CLASS_MAP.items()
        if _declares(model, name)
    }

    assert holders == DECLARED_ON[name]


def test_an_entry_counts_the_words_of_its_content() -> None:
    entry = UserEntry(
        uid="ue_0123456789abcdef", title="E", user_uid="user_x", content="one two  three"
    )

    assert entry.word_count == 3


def test_an_entry_keeps_a_count_it_is_given() -> None:
    entry = UserEntry(
        uid="ue_0123456789abcdef", title="E", user_uid="user_x", content="one two", word_count=9
    )

    assert entry.word_count == 9


def test_an_entry_with_no_content_counts_none() -> None:
    assert UserEntry(uid="ue_0123456789abcdef", title="E", user_uid="user_x").word_count == 0


def test_a_task_node_that_stores_the_three_reads_as_a_task_without_them() -> None:
    task = from_neo4j_node(
        {
            "uid": "task_0123456789abcdef",
            "title": "T",
            "user_uid": "user_x",
            "content": "a stray body",
            "summary": "",
            "word_count": 0,
            **STAMPS,
        },
        Task,
    )

    assert task.title == "T"
    assert not {"content", "summary", "word_count"} & {f.name for f in dataclasses.fields(task)}


def test_a_step_and_a_ku_read_the_count_the_sync_stored() -> None:
    step = from_neo4j_node(
        {"uid": "ps.body.step", "title": "S", "word_count": 120, **STAMPS}, PathStep
    )
    ku = from_neo4j_node({"uid": "ku.body.atom", "title": "K", "word_count": 45, **STAMPS}, Ku)

    assert (step.word_count, ku.word_count) == (120, 45)


def test_a_path_reads_the_summary_its_file_authors() -> None:
    path = from_neo4j_node(
        {"uid": "lp.body.path", "title": "P", "summary": "A short account", **STAMPS}, LearningPath
    )

    assert path.summary == "A short account"
    assert path.get_summary() == "A short account"


def test_a_path_with_a_description_is_summarised_by_it() -> None:
    path = LearningPath(uid="lp.body.path", title="P", description="What it is", summary="Short")

    assert path.get_summary() == "What it is"


def test_a_resource_with_no_description_is_summarised_by_its_body() -> None:
    resource = Resource(uid="res.body.book", title="R", content="The descriptor body")

    assert resource.get_summary() == "The descriptor body"


def _prepared(
    entity_type: EntityType, frontmatter: dict[str, object], body: str = ""
) -> dict[str, Any]:  # boundary: a prepared vault file
    return prepare_entity_data(entity_type, frontmatter, body, Path("t.md"), INGESTION_TEST_OWNER)


@pytest.mark.parametrize(
    ("entity_type", "model", "frontmatter", "field"),
    [
        (
            EntityType.KU,
            Ku,
            {"type": "ku", "title": "K", "uid": "ku.body.atom"},
            "summary",
        ),
        (
            EntityType.TASK,
            Task,
            {"type": "task", "title": "T", "uid": "task.body.one"},
            "summary",
        ),
        (
            EntityType.LEARNING_PATH,
            LearningPath,
            {"type": "learning_path", "title": "P", "uid": "lp.body.path"},
            "word_count",
        ),
        (
            EntityType.TASK,
            Task,
            {"type": "task", "title": "T", "uid": "task.body.one"},
            "content",
        ),
    ],
)
def test_a_file_authoring_one_on_a_type_that_does_not_declare_it_is_refused(
    entity_type: EntityType, model: type, frontmatter: dict[str, str], field: str
) -> None:
    prepared = _prepared(
        entity_type, {**frontmatter, field: "authored" if field != "word_count" else 7}
    )
    if field != "content":
        # The sync moves a Ku's body into its content chunks before the upsert.
        prepared.pop("content", None)

    items, refused = prepare_batch_items([prepared], model)

    assert items == []
    assert [(type(refusal), refusal.field) for refusal in refused] == [(UnknownFieldError, field)]


def test_a_path_file_authoring_a_summary_is_stored() -> None:
    prepared = _prepared(
        EntityType.LEARNING_PATH,
        {
            "type": "learning_path",
            "title": "P",
            "uid": "lp.body.path",
            "summary": "A short account",
        },
    )

    items, refused = prepare_batch_items([prepared], LearningPath)

    assert refused == []
    assert items[0]["summary"] == "A short account"


def test_a_resource_file_keeps_its_body_on_the_node() -> None:
    prepared = _prepared(
        EntityType.RESOURCE,
        {"type": "resource", "title": "R", "uid": "res.body.book"},
        "The body",
    )

    items, refused = prepare_batch_items([prepared], Resource)

    assert refused == []
    assert items[0]["content"] == "The body"


def test_an_entry_answers_its_content_and_count_and_no_summary() -> None:
    entry = UserEntry(uid="ue_0123456789abcdef", title="E", user_uid="user_x", content="one two")

    answer = entity_to_response(entry)

    assert (answer["content"], answer["word_count"]) == ("one two", 2)
    assert "summary" not in answer


def test_a_form_submission_answers_none_of_the_three() -> None:
    submission = FormSubmission(uid="fs_0123456789abcdef", title="F", user_uid="user_x")

    assert not {"content", "summary", "word_count"} & set(entity_to_response(submission))


def test_the_curriculum_text_is_the_cited_resources() -> None:
    step = PathStep(uid="ps.body.step", title="Breathing", description="Slow breaths")
    book = Resource(uid="res.body.book", title="The Book", description="About breath")

    with_none = PsBundle(path_step=step)
    with_one = PsBundle(path_step=step, resources=[book])

    assert with_none.curriculum_context_text == ""
    assert with_one.curriculum_context_text.startswith("## Referenced Resources\n\n- ")
    assert "About breath" in with_one.curriculum_context_text
    assert "Breathing" not in with_one.curriculum_context_text
