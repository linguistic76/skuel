"""The Askesis bundle reads its PathStep and cited Resources from the shape the graph stores.

The step arrives as the MEGA-QUERY's ``properties(ps)``, which the query executor's reader
reads with the mapper as the context is built, each Resource as the cited-resources read's
``r {.*}``, which the PathStep backend reads with the mapper: enum fields hold their
stored values, ``created_at`` an ISO string, ``updated_at`` (and a step's
``last_applied_date``) the driver's ``DateTime``, beside keys no field holds (the embedding,
stray frontmatter). The bundle holds enum members and ``datetime``s. A stored value its field
cannot read refuses the step (no candidate for guidance) or fails the cited-resources read
(the bundle cites nothing, and guidance is still answered), and says why at ERROR.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from neo4j.time import DateTime as DriverDateTime
from structlog.testing import capture_logs
from structlog.typing import EventDict

from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.models.askesis.ps_bundle import PsBundle
from core.models.enums import GuidanceMode, KuComplexity, LearningLevel, SELCategory
from core.models.enums.curriculum_enums import PublicationState
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.query_types import QueryIntent
from core.services.askesis.context_retriever import ContextRetriever
from core.services.askesis.query_processor import QueryProcessor
from core.services.user.unified_user_context import UserContext
from core.utils.result_simplified import Result
from tests.helpers.production_backends import build_production_backends

_USER = "user_0123456789abcdef"
_STEP_UID = "ps.test.stored-shape"
_CREATED = "2026-11-21T03:04:54.336Z"
_CREATED_AT = datetime(2026, 11, 21, 3, 4, 54, 336000, tzinfo=UTC)
_UPDATED_AT = datetime(2026, 11, 20, 9, 30, tzinfo=UTC)
_APPLIED_AT = datetime(2026, 11, 19, 18, 0, tzinfo=UTC)

type _Stored = dict[str, Any]  # boundary: raw node properties, driver temporals included


def _stored_step(**overrides: object) -> _Stored:
    """A PathStep's properties as the MEGA-QUERY hands them over (measured on the live graph)."""
    step: _Stored = {
        "uid": _STEP_UID,
        "title": "Stored Shape",
        "entity_type": "path_step",
        "status": "active",
        "learning_level": "beginner",
        "complexity": "advanced",
        "sel_category": "self_awareness",
        "publication_state": "published",
        "intent": "Read the stored shape",
        "nous": ["self-awareness"],
        "learning_objectives": ["Name the shape"],
        "tags": ["shape"],
        "quality_score": 0.88,
        "estimated_time_minutes": 12,
        "word_count": 5,
        "created_at": _CREATED,
        "updated_at": DriverDateTime.from_native(_UPDATED_AT),
        "last_applied_date": DriverDateTime.from_native(_APPLIED_AT),
        "embedding": [0.1] * 8,
        "embedding_model": "text-embedding-3-small",
        "embedding_text_hash": "0f3a",
        "difficulty": "easy",
        "notes": "frontmatter no field holds",
        "connections.requires": ["ps.test.other"],
    }
    step.update(overrides)
    return step


def _stored_resource(uid: str, **overrides: object) -> _Stored:
    """A cited Resource's row as the cited-resources query returns it."""
    resource: _Stored = {
        "uid": uid,
        "title": f"Book {uid}",
        "entity_type": "resource",
        "author": "Some Author",
        "description": "A book.",
        "content": "Body of the resource.\n",
        "media_type": "book",
        "publication_year": 1999,
        "tags": ["shape"],
        "created_at": "2026-11-21T03:04:53.688Z",
        "updated_at": DriverDateTime.from_native(_UPDATED_AT),
        "embedding": [0.1] * 8,
        "embedding_version": "v3",
    }
    resource.update(overrides)
    return {"resource": resource, "locator": None}


def _context(*steps: _Stored) -> UserContext:
    """The context the build holds for ``steps``: each read by the executor's reader."""
    merged: dict[str, Any] = {  # boundary: stored node maps in, the reader's rows out
        "rich": {"path_steps": [{"step": step, "graph_context": {}} for step in steps]}
    }
    read_rich_context_nodes(merged)
    context = UserContext(user_uid=_USER)
    context.active_path_steps_rich = merged["rich"]["path_steps"]
    context.unread_rich_nodes = merged["unread_rich_nodes"]
    return context


def _retriever(cited: list[_Stored] | None = None) -> ContextRetriever:
    """The retriever, its cited-resources read the PathStep backend's own over ``cited`` rows."""
    reader = build_production_backends(MagicMock(), MagicMock())["ps_backend"]
    reader.execute_query = AsyncMock(return_value=Result.ok(cited or []))  # type: ignore[method-assign]
    ps_backend = MagicMock()
    ps_backend.get_cited_resources = reader.get_cited_resources
    return ContextRetriever(ps_backend=ps_backend)


def _errors(logs: list[EventDict]) -> list[EventDict]:
    return [entry for entry in logs if entry["log_level"] == "error"]


async def _bundle(retriever: ContextRetriever, context: UserContext) -> PsBundle:
    """The bundle around the step the retriever chooses — the guided pipeline's two calls."""
    chosen = (await retriever.choose_path_step(_USER, context)).chosen
    assert chosen is not None
    return await retriever.load_ps_bundle(_USER, chosen)


@pytest.mark.anyio
async def test_the_bundle_step_holds_enum_members_and_datetimes() -> None:
    step = (await _bundle(_retriever(), _context(_stored_step()))).path_step

    assert step.entity_type is EntityType.PATH_STEP
    assert step.status is EntityStatus.ACTIVE
    assert step.learning_level is LearningLevel.BEGINNER
    assert step.complexity is KuComplexity.ADVANCED
    assert step.sel_category is SELCategory.SELF_AWARENESS
    assert step.publication_state is PublicationState.PUBLISHED
    assert step.created_at == _CREATED_AT
    assert type(step.updated_at) is datetime
    assert step.updated_at == _UPDATED_AT
    assert type(step.last_applied_date) is datetime
    assert step.last_applied_date == _APPLIED_AT
    assert (step.title, step.intent) == ("Stored Shape", "Read the stored shape")


@pytest.mark.anyio
async def test_each_cited_resource_holds_enum_members_and_datetimes() -> None:
    retriever = _retriever([_stored_resource("resource.shape-book")])

    (resource,) = (await _bundle(retriever, _context(_stored_step()))).resources
    assert resource.entity_type is EntityType.RESOURCE
    assert resource.domain is None  # the stored node names no subject
    assert resource.created_at == datetime(2026, 11, 21, 3, 4, 53, 688000, tzinfo=UTC)
    assert type(resource.updated_at) is datetime
    assert resource.updated_at == _UPDATED_AT
    assert resource.explain_existence() == "Book resource.shape-book — by Some Author (1999)"


@pytest.mark.anyio
async def test_a_step_holding_a_value_its_field_cannot_read_is_refused_and_says_why() -> None:
    retriever = _retriever()
    stored = _stored_step(learning_level="wizard")

    with capture_logs() as logs:
        choice = await retriever.choose_path_step(_USER, _context(stored))

    assert choice.chosen is None
    assert choice.unopened_titles == ("Stored Shape",)
    (logged,) = _errors(logs)
    assert logged["event"] == "Unreadable stored value"
    assert logged["uid"] == _STEP_UID
    assert "'wizard' is not a LearningLevel value" in logged["reason"]


@pytest.mark.anyio
async def test_a_refused_step_alone_leaves_the_answer_unguided_and_says_so() -> None:
    canon_service = MagicMock()
    canon_service.retrieve = AsyncMock()
    intent_classifier = MagicMock()
    intent_classifier.classify_intent = AsyncMock(return_value=Result.ok(QueryIntent.EXPLORATORY))
    intent_classifier.determine_guidance_mode = MagicMock(
        return_value=MagicMock(mode=GuidanceMode.SOCRATIC)
    )
    # Complete enough that a bundle which did build would reach a guided prompt.
    response_generator = MagicMock()
    response_generator.build_guided_system_prompt = MagicMock(return_value="guided prompt")
    entity_extractor = MagicMock()
    entity_extractor.extract_from_bundle = MagicMock(return_value=[])
    processor = QueryProcessor(
        intent_classifier=intent_classifier,
        response_generator=response_generator,
        entity_extractor=entity_extractor,
        context_retriever=_retriever([_stored_resource("resource.shape-book")]),
        user_service=MagicMock(),
        llm_service=MagicMock(),
        zpd_service=MagicMock(),
        canon_service=canon_service,
    )

    prompt, mode, ps_bundle, canon_context, notice = await processor._run_guided_pipeline(
        _USER, "What is this step about?", _context(_stored_step(learning_level="wizard"))
    )

    assert (prompt, mode, ps_bundle) == (None, None, None)
    assert not canon_context.has_passages
    canon_service.retrieve.assert_not_awaited()
    assert notice == (
        "I couldn't open your step \"Stored Shape\" just now, so this answer isn't drawn from "
        "its material."
    )


def _cited_with_one_unreadable() -> list[_Stored]:
    """Two cited Resources, the first holding a ``domain`` no Domain member names."""
    return [
        _stored_resource("resource.bad-domain", domain="bogus"),
        _stored_resource("resource.good-book"),
    ]


@pytest.mark.anyio
async def test_a_resource_holding_a_value_its_field_cannot_read_fails_the_citations() -> None:
    retriever = _retriever(_cited_with_one_unreadable())

    with capture_logs() as logs:
        bundle = await _bundle(retriever, _context(_stored_step()))

    assert bundle.path_step.uid == _STEP_UID
    assert bundle.resources == ()
    unreadable = [entry for entry in _errors(logs) if entry.get("uid") == "resource.bad-domain"]
    assert unreadable, _errors(logs)
    assert unreadable[0]["event"] == "Unreadable stored value"
    assert "'bogus' is not a Domain value" in unreadable[0]["reason"]


@pytest.mark.anyio
async def test_guidance_is_still_answered_when_the_citations_fail() -> None:
    canon_service = MagicMock()
    canon_service.retrieve = AsyncMock(return_value=Result.ok([]))
    intent_classifier = MagicMock()
    intent_classifier.classify_intent = AsyncMock(return_value=Result.ok(QueryIntent.EXPLORATORY))
    intent_classifier.determine_guidance_mode = MagicMock(
        return_value=MagicMock(mode=GuidanceMode.SOCRATIC)
    )
    response_generator = MagicMock()
    response_generator.build_guided_system_prompt = MagicMock(return_value="guided prompt")
    entity_extractor = MagicMock()
    entity_extractor.extract_from_bundle = MagicMock(return_value=[])
    processor = QueryProcessor(
        intent_classifier=intent_classifier,
        response_generator=response_generator,
        entity_extractor=entity_extractor,
        context_retriever=_retriever(_cited_with_one_unreadable()),
        user_service=MagicMock(),
        llm_service=MagicMock(),
        zpd_service=MagicMock(),
        canon_service=canon_service,
    )

    prompt, mode, ps_bundle, _canon_context, _notice = await processor._run_guided_pipeline(
        _USER, "What is this step about?", _context(_stored_step())
    )

    assert prompt == "guided prompt"
    assert mode == GuidanceMode.SOCRATIC
    assert ps_bundle is not None
    assert ps_bundle.path_step.uid == _STEP_UID
    assert ps_bundle.resources == ()


@pytest.mark.anyio
async def test_a_step_with_no_uid_is_refused_and_says_why() -> None:
    retriever = _retriever()

    with capture_logs() as logs:
        choice = await retriever.choose_path_step(_USER, _context(_stored_step(uid="")))

    assert choice.chosen is None
    assert choice.unopened_titles == ("Stored Shape",)
    (logged,) = _errors(logs)
    assert "no uid" in logged["event"]


@pytest.mark.anyio
async def test_a_step_whose_uid_is_empty_is_named_unread_and_passed_over() -> None:
    context = _context(
        _stored_step(uid=""), _stored_step(uid="ps.test.reads-next", title="Reads Next")
    )

    choice = await _retriever().choose_path_step(_USER, context)

    assert [
        (node.kind, node.uid, node.title, node.reason) for node in context.unread_rich_nodes
    ] == [(EntityType.PATH_STEP, "", "Stored Shape", "has no uid")]
    assert choice.chosen is not None and choice.chosen.path_step.uid == "ps.test.reads-next"
    assert choice.unopened_notice() == (
        'I couldn\'t open your step "Stored Shape" just now, so I\'m working from "Reads Next".'
    )


@pytest.mark.anyio
async def test_no_step_in_progress_chooses_nothing_and_says_nothing() -> None:
    choice = await _retriever().choose_path_step(_USER, _context())

    assert choice.chosen is None
    assert choice.unopened_titles == ()
    assert choice.unopened_notice() == ""
