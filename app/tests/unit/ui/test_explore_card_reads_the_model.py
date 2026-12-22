"""The library card shows a step as its model reads it.

Each step is read from stored properties by the mapper, as the search hub's faceted read
reads it, and rendered by ``render_explore_card``. An upper-case ``complexity`` or
``learning_level`` is shown as its member's value, and a step with no
``estimated_time_minutes`` shows the model's default, ``15 min``. The card takes its title
from the model (the uid when the title is empty), the first three tags, and the
description cut at 120 characters, never the content; a Ku shows no metadata.
"""

from __future__ import annotations

from typing import Any

from fasthtml.common import to_xml

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.entity import Entity
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.ports.query_types import SearchCard, SearchHit
from tests.helpers.stored_node import STAMPS
from ui.explore.cards import render_explore_card


def _card(entity_class: type[Entity], **stored: Any) -> str:  # boundary: stored properties
    entity = from_neo4j_node(
        {"uid": "ps.card.step", "title": "Breathing", **STAMPS, **stored}, entity_class
    )
    return to_xml(render_explore_card(SearchHit(entity=entity)))


def _meta(html: str) -> list[str]:
    return [
        chunk.split("<", 1)[0]
        for chunk in html.split('<span class="text-xs text-muted-foreground">')[1:]
    ]


def test_an_upper_case_enum_is_shown_as_its_members_value() -> None:
    html = _card(PathStep, complexity="BASIC", learning_level="BEGINNER")

    assert _meta(html) == ["basic", "15 min", "beginner"]


def test_a_step_with_no_minutes_shows_the_models_default() -> None:
    assert _meta(_card(PathStep)) == ["15 min"]


def test_a_step_with_minutes_shows_them() -> None:
    assert _meta(_card(PathStep, estimated_time_minutes=40)) == ["40 min"]


def test_a_ku_shows_no_metadata() -> None:
    html = _card(Ku, uid="ku.card.atom", complexity="basic")

    assert _meta(html) == []
    assert 'href="/explore/ku/ku.card.atom"' in html


def test_an_empty_title_is_shown_as_the_uid() -> None:
    assert ">ps.card.step<" in _card(PathStep, title="")


def test_the_first_three_tags_are_shown() -> None:
    html = _card(PathStep, tags=["one", "two", "three", "four"])

    assert ["#one" in html, "#two" in html, "#three" in html, "#four" in html] == [
        True,
        True,
        True,
        False,
    ]


def test_the_description_is_cut_at_120_characters() -> None:
    html = _card(PathStep, description="x" * 121)

    assert "x" * 120 + "..." in html
    assert "x" * 121 not in html


def test_a_card_that_is_only_what_it_shows_shows_its_title_and_description() -> None:
    card = SearchCard(
        uid="ps.card.folded", title="", kind="path_step", description="A lesson", match_reason=""
    )

    html = to_xml(render_explore_card(card))

    assert ">ps.card.folded<" in html
    assert "A lesson" in html
    assert _meta(html) == []


def test_a_step_with_no_description_shows_none_of_its_content() -> None:
    html = _card(PathStep, content="The lesson body")

    assert "The lesson body" not in html
