"""The search card shows an entity as its model reads it.

Each entity is read from stored properties by the mapper, as the search hub's reads
read it, and drawn by the card renderer: the description, or for a type that holds one its content when no
description is stored (an empty description draws neither), cut at 200 characters; the
title as stored; a badge naming the kind. A card that is only what it shows (a lesson
body's passage, folded to its step) draws its own title and passage.
"""

from __future__ import annotations

from typing import Any

from fasthtml.common import to_xml

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.entity import Entity
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.models.user_entry.user_entry import UserEntry
from core.ports.query_types import SearchCard, SearchHit
from tests.helpers.stored_node import STAMPS
from ui.search.components import _render_result_card


def _card(entity_class: type[Entity], **stored: Any) -> str:  # boundary: stored properties
    entity = from_neo4j_node(
        {"uid": "ps.card.step", "title": "Breathing", **STAMPS, **stored}, entity_class
    )
    return to_xml(_render_result_card(SearchHit(entity=entity)))


def _description(html: str) -> str | None:
    marker = '<p class="text-sm text-muted-foreground mt-2 leading-relaxed">'
    return html.split(marker, 1)[1].split("</p>", 1)[0] if marker in html else None


def test_the_description_is_shown() -> None:
    assert _description(_card(PathStep, description="Slow breaths", content="Body")) == (
        "Slow breaths"
    )


def test_an_entry_shows_its_content_when_no_description_is_stored() -> None:
    assert _description(_card(UserEntry, user_uid="user_x", content="What I wrote")) == (
        "What I wrote"
    )


def test_an_empty_description_shows_neither() -> None:
    assert _description(_card(UserEntry, user_uid="user_x", description="", content="Body")) is None


def test_a_type_with_no_content_shows_no_description() -> None:
    assert _description(_card(PathStep)) is None


def test_the_description_is_cut_at_200_characters() -> None:
    assert _description(_card(PathStep, description="x" * 201)) == "x" * 200 + "..."


def test_an_empty_title_is_shown_as_stored() -> None:
    html = _card(PathStep, title="")

    assert '<h4 class="font-bold text-lg"></h4>' in html
    assert "Untitled" not in html


def test_the_badge_names_the_kind() -> None:
    assert ">Path Step<" in _card(PathStep)
    assert ">Ku<" in _card(Ku, uid="ku.card.atom")


def test_a_folded_body_passage_is_drawn_with_its_title() -> None:
    card = SearchCard(
        uid="ps.card.step",
        title="Breathing",
        kind="path_step",
        description="Breathe in for four",
        match_reason="Lesson body",
    )

    html = to_xml(_render_result_card(card))

    assert '<h4 class="font-bold text-lg">Breathing</h4>' in html
    assert _description(html) == "Breathe in for four"
