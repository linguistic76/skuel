"""How ``faceted_search_raw`` reads its rows back: each node as its model, its neighbours
as titles, its row facts as text.

The statement collects each enrichment pattern's neighbours as a list of
``{"<name>_uid": ..., "<name>_title": ...}`` items, one item with a null uid when the
OPTIONAL MATCH found none. The read leaves that item out and holds a neighbour's title, or
``None`` when it stores no text title. A backend that reads facts about each row returns
them as a map; the read holds each as text. A node its model refuses fails the search
(ADR-092 D8.1). The card that draws the neighbours is
``tests/unit/ui/test_search_card_graph_context.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from adapters.persistence.neo4j._search_raw_mixin import _neighbours, _row_facts
from core.models.ku.ku import Ku
from core.ports.query_types import GraphNeighbour
from core.utils.result_simplified import ErrorCategory
from tests.helpers.faceted_capture import CapturedQuery, run_faceted
from tests.helpers.stored_node import STAMPS


def test_the_none_found_item_is_left_out_and_each_neighbour_holds_its_title() -> None:
    row = {
        "prerequisites_list": [
            {"prerequisites_uid": "ps.a.one", "prerequisites_title": "Breathing"},
            {"prerequisites_uid": None, "prerequisites_title": None},
            {"prerequisites_uid": "ps.a.two", "prerequisites_title": "Posture"},
        ]
    }

    assert _neighbours(row, "prerequisites") == (
        GraphNeighbour(title="Breathing"),
        GraphNeighbour(title="Posture"),
    )


@pytest.mark.parametrize(
    "item",
    [
        {"prerequisites_uid": "ps.a.one", "prerequisites_title": None},
        {"prerequisites_uid": "ps.a.one"},
        {"prerequisites_uid": "ps.a.one", "prerequisites_title": 7},
        {"prerequisites_uid": "ps.a.one", "prerequisites_title": ["Breathing"]},
    ],
    ids=["null", "absent", "a-number", "a-list"],
)
# boundary: a collected item, whatever its title holds
def test_a_neighbour_that_stores_no_text_title_holds_none(item: dict[str, Any]) -> None:
    assert _neighbours({"prerequisites_list": [item]}, "prerequisites") == (
        GraphNeighbour(title=None),
    )


def test_a_row_that_collected_nothing_under_a_name_holds_no_neighbour() -> None:
    assert _neighbours({}, "prerequisites") == ()
    assert _neighbours({"prerequisites_list": None}, "prerequisites") == ()


def test_row_facts_are_text_and_a_row_with_none_holds_none() -> None:
    assert _row_facts({"revision_state": "to_do", "owner_name": None, "n": 2}) == {
        "revision_state": "to_do",
        "owner_name": None,
        "n": "2",
    }
    assert _row_facts(None) is None


@pytest.mark.anyio
async def test_each_row_is_read_as_its_model_with_the_patterns_neighbours() -> None:
    store: CapturedQuery = {}
    rows = (
        {
            "entity": {"uid": "ku.a.one", "title": "One", "entity_type": "ku", **STAMPS},
            "prerequisites_list": [{"prerequisites_uid": "ku.a.two", "prerequisites_title": "Two"}],
        },
    )

    result = await run_faceted(
        store,
        entity_class=Ku,
        rows=rows,
        graph_enrichment_patterns=(
            ("REQUIRES_KNOWLEDGE", "PathStep", "prerequisites", "outgoing"),
        ),
    )

    (record,) = result.value
    assert isinstance(record.entity, Ku)
    assert (record.entity.uid, record.entity.title) == ("ku.a.one", "One")
    assert record.neighbours == {"prerequisites": (GraphNeighbour(title="Two"),)}
    assert record.row_facts is None


@pytest.mark.anyio
@pytest.mark.parametrize(
    "refused",
    [
        {"uid": "ku.a.two", "entity_type": "ku"},
        {"uid": "ku.a.two", "title": "Two", "entity_type": "ku", "tags": "solo"},
    ],
    ids=["title-absent", "tags-a-string"],
)
async def test_a_node_its_model_refuses_fails_the_search(
    refused: dict[str, Any],  # boundary: a stored property map
) -> None:
    store: CapturedQuery = {}
    rows = (
        {"entity": {"uid": "ku.a.one", "title": "One", "entity_type": "ku"}},
        {"entity": refused},
    )

    result = await run_faceted(store, entity_class=Ku, rows=rows)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.SYSTEM
