"""The search card draws what a real faceted search produced, and nothing it did not.

``graph_aware_faceted_search`` runs the backend's enrichment statement and lists each
neighbour as ``{"<name>_uid": ..., "<name>_title": ...}``. Its output is handed here,
as ``/search/results`` hands it, to ``render_search_results``.

- A PathStep search whose config carries the PathStep registry's ``prerequisites``
  pattern — the one name the card reads that anything generates; no config under
  ``core/`` carries it, so the config is built here — draws the count and the
  prerequisite's title, and no met / required claim: no search computes
  ``prerequisites_met``.
- An Exercise search, whose config carries ``required_knowledge`` and ``submissions``,
  draws no context box: the card reads neither name. The PathStep search, through the
  same render, is the run where a box must be drawn.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from fasthtml.common import to_xml
from neo4j import AsyncDriver

from core.models.relationship_registry import generate_graph_enrichment
from core.models.search_request import SearchRequest, SearchResponse
from core.services.domain_config import DomainConfig
from core.services.exercises.exercise_service import ExerciseService
from core.services.ps.ps_search_service import PsSearchService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.search_card import context_boxes
from tests.helpers.seed_uids import seed_user_uid
from ui.search.components import render_search_results

_PREREQUISITE_UID = "ps.card-context.breathing"
_STEP_UID = "ps.card-context.stillness"
_EXERCISE_UID = "exercise.card-context.attention-drill"
_KU_UID = "ku.card-context.attention"
_ANSWER_UID = "ue.card-context.answer"

#: The PathStep registry's pattern for the one card name anything generates.
(_PREREQUISITES_PATTERN,) = [
    pattern for pattern in generate_graph_enrichment("PathStep") if pattern[2] == "prerequisites"
]
_STUDENT_UID = seed_user_uid("card_context_student")


def _with_prerequisites(config: DomainConfig | None) -> DomainConfig:
    assert config is not None
    return replace(config, graph_enrichment_patterns=(_PREREQUISITES_PATTERN,))


class _PrerequisitesPsSearch(PsSearchService):
    """The PathStep search, its config carrying the registry's ``prerequisites`` pattern."""

    _config = _with_prerequisites(PsSearchService._get_config_cls())


@pytest.fixture
async def seeded(neo4j_driver: AsyncDriver, clean_neo4j: None) -> None:
    """Published curriculum as the content-vault sync writes it: ownerless, no ``:OWNS``.

    A step that requires another; an exercise that requires a Ku, answered once.
    """
    async with neo4j_driver.session() as session:
        result = await session.run(
            """
            CREATE (prerequisite:Entity:PathStep {uid: $prerequisite_uid,
                    entity_type: 'path_step', title: 'Breathing basics',
                    created_at: datetime()})
            CREATE (step:Entity:PathStep {uid: $step_uid, entity_type: 'path_step',
                    title: 'Stillness practice', created_at: datetime()})
            CREATE (step)-[:REQUIRES_STEP]->(prerequisite)
            CREATE (exercise:Entity:Exercise {uid: $exercise_uid, entity_type: 'exercise',
                    scope: 'curriculum', title: 'Attention drill', status: 'active',
                    instructions: 'Notice where attention goes.', created_at: datetime()})
            CREATE (ku:Entity:Ku {uid: $ku_uid, entity_type: 'ku', title: 'Attention'})
            CREATE (exercise)-[:REQUIRES_KNOWLEDGE]->(ku)
            CREATE (answer:Entity:UserEntry {uid: $answer_uid, entity_type: 'user_entry',
                    title: 'My attention notes', user_uid: $student_uid})
            CREATE (answer)-[:FULFILLS_EXERCISE]->(exercise)
            RETURN count(*) AS seeded
            """,
            prerequisite_uid=_PREREQUISITE_UID,
            step_uid=_STEP_UID,
            exercise_uid=_EXERCISE_UID,
            ku_uid=_KU_UID,
            answer_uid=_ANSWER_UID,
            student_uid=_STUDENT_UID,
        )
        row = await result.single()
        assert row is not None and row["seeded"] == 1, "the fixture did not land"


# boundary: search rows are raw node dicts with a heterogeneous _graph_context
def _card_html(hits: list[dict[str, Any]]) -> str:
    response = SearchResponse(
        results=hits,
        total=len(hits),
        limit=20,
        offset=0,
        query_text="card context",
        search_time_ms=1.0,
    )
    return to_xml(render_search_results(response))


@pytest.mark.asyncio
async def test_a_step_with_a_prerequisite_draws_its_count_and_title_and_no_claim(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    service = _PrerequisitesPsSearch(backend=build_production_backends(neo4j_driver)["ps_backend"])

    result = await service.graph_aware_faceted_search(SearchRequest(query_text="Stillness"), None)

    assert result.is_ok, result.expect_error()
    hits = result.value
    assert [hit["uid"] for hit in hits] == [_STEP_UID]
    assert hits[0]["_graph_context"] == {
        "prerequisites": [
            {"prerequisites_uid": _PREREQUISITE_UID, "prerequisites_title": "Breathing basics"}
        ],
        "prerequisites_count": 1,
    }

    boxes = context_boxes(_card_html(hits))

    assert [[(badge.text, badge.title) for badge in box] for box in boxes] == [
        [("1 prerequisites", "Breathing basics")]
    ]


@pytest.mark.asyncio
async def test_an_exercise_with_neighbours_the_card_does_not_read_draws_no_box(
    neo4j_driver: AsyncDriver, seeded: None
) -> None:
    service = ExerciseService(backend=build_production_backends(neo4j_driver)["exercise_backend"])

    result = await service.graph_aware_faceted_search(SearchRequest(query_text="Attention"), None)

    assert result.is_ok, result.expect_error()
    hits = result.value
    assert [hit["uid"] for hit in hits] == [_EXERCISE_UID]
    context = hits[0]["_graph_context"]
    assert [item["required_knowledge_title"] for item in context["required_knowledge"]] == [
        "Attention"
    ]
    assert [item["submissions_title"] for item in context["submissions"]] == ["My attention notes"]

    html = _card_html(hits)

    assert "Attention drill" in html
    assert context_boxes(html) == []
