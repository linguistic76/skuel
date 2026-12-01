"""The `/search` page offers no Learning-aware or Prefer-new-content control.

`faceted_search`, the one strategy the page runs, reads neither `enable_learning_aware` nor
`prefer_unmastered`. They are read on `SearchRouter.advanced_search`'s path (its
learning-aware rung), and no route sends that path a request carrying either
(`docs/roadmap/label-generic-vector-rung.md`). So the page draws neither control and sends
neither field. Both fields are on `SearchRequest`, and `SearchRequest.from_form_params`
reads both.

- The page body (the query box, the filter panel, and the sub-topic column
  `/search/subtopics` swaps in) carries neither name as a control and neither label, and no
  control's `hx-include` names either. The Semantic boost checkbox, which the page's search
  does read, is drawn, and every other control that re-fires the search carries it: the run
  in which the instrument must find a name.
- `/search/results` binds exactly the names the page sends (`ALL_FILTER_NAMES`).
- A saved link that still carries either field reaches the search as the same link without
  it, through FastHTML's own binding: the request `faceted_search` receives is equal. A link
  that adds a field the page does send reaches a different request (the control).
- The "Advanced — Semantic Search" row of `SEARCH_ARCHITECTURE.md`'s `/search` filter table
  names the controls the group draws, labels and fields, and no other.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app, to_xml
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.search_routes import create_search_api_routes
from core.models.search_request import SearchRequest, SearchResponse
from core.utils.result_simplified import Result
from tests.helpers.route_collector import route_collector
from ui.search.components import (
    ALL_FILTER_NAMES,
    _render_search_layout,
    _semantic_search_checkboxes,
    render_nous_subtopic_inner,
)

#: The two fields the page's search never reads.
UNREAD = ("enable_learning_aware", "prefer_unmastered")
UNREAD_LABELS = ("Learning-aware", "Prefer new content")
#: A field the page's search reads, drawn in the same group: the instrument's control.
READ = "enable_semantic_boost"

_CONTROL_TAG = re.compile(r"<(?:input|select|textarea)\b[^>]*>")
_NAME = re.compile(r'\bname="([^"]+)"')
_INCLUDE = re.compile(r'\bhx-include="([^"]*)"')
_INCLUDED_NAME = re.compile(r"\[name='([^']+)'\]")


def _page_markup() -> str:
    """Every control the page renders that can re-fire the search, as served."""
    layout = _render_search_layout(["body"], ["nervous-system"], ["breath"], ask_enabled=True)
    return to_xml(layout) + to_xml(render_nous_subtopic_inner(["sleep"]))


def _controls(markup: str) -> list[tuple[str, list[str]]]:
    """``(name, names its hx-include sends)`` for every form control in ``markup``."""
    controls = []
    for tag in _CONTROL_TAG.findall(markup):
        name = _NAME.search(tag)
        include = _INCLUDE.search(tag)
        controls.append(
            (
                name.group(1) if name else "",
                _INCLUDED_NAME.findall(include.group(1)) if include else [],
            )
        )
    assert controls, "no form control found in the page — the tag pattern has drifted"
    return controls


def test_the_page_draws_neither_control() -> None:
    markup = _page_markup()
    names = [name for name, _ in _controls(markup)]

    assert names.count(READ) == 1, names
    assert "Semantic boost" in markup
    for field in UNREAD:
        assert field not in names, f"the page draws a {field} control"
    for label in UNREAD_LABELS:
        assert label not in markup, f"the page shows the label {label!r}"


def test_no_control_sends_either_field() -> None:
    refiring = [(name, sent) for name, sent in _controls(_page_markup()) if len(sent) > 1]

    assert refiring, "no control's hx-include names more than one field"
    for name, sent in refiring:
        if name != READ:
            assert READ in sent, f"{name or 'a control'} does not send {READ}: {sent}"
        for field in UNREAD:
            assert field not in sent, f"{name or 'a control'} sends {field}"


def test_search_results_binds_exactly_what_the_page_sends() -> None:
    rt, registry = route_collector()
    create_search_api_routes(rt=rt, search_router=MagicMock())
    handler = registry["/search/results", "GET"]
    bound = [name for name in inspect.signature(handler).parameters if name != "request"]

    for field in UNREAD:
        assert field not in bound, f"/search/results binds {field}"
    assert set(bound) == set(ALL_FILTER_NAMES)


def _client_and_router() -> tuple[TestClient, AsyncMock]:
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="saved-link-test-key")
    search_router = MagicMock()
    search_router.faceted_search = AsyncMock(
        return_value=Result.ok(SearchResponse(results=[], total=0, limit=20, offset=0))
    )
    create_search_api_routes(rt=rt, search_router=search_router)

    @rt("/sign-in")
    def sign_in(request: Request) -> PlainTextResponse:
        set_current_user(request, user_uid="user_saved_link")
        return PlainTextResponse("ok")

    client = TestClient(app)
    assert client.get("/sign-in").status_code == 200
    return client, search_router.faceted_search


def _request_reached(path: str) -> SearchRequest:
    client, faceted_search = _client_and_router()
    response = client.get(path)
    assert response.status_code == 200, response.text
    faceted_search.assert_awaited_once()
    call = faceted_search.await_args
    assert call is not None
    request = call.args[0]
    assert isinstance(request, SearchRequest)
    return request


_BARE = "/search/results?query=breath&not_yet_viewed=true"


@pytest.mark.parametrize(
    "saved",
    [
        "enable_learning_aware=true",
        "prefer_unmastered=true",
        "prefer_unmastered=false",
        "enable_learning_aware=true&prefer_unmastered=true",
    ],
)
def test_a_saved_link_carrying_either_field_reaches_the_search_as_one_without_it(
    saved: str,
) -> None:
    assert _request_reached(f"{_BARE}&{saved}") == _request_reached(_BARE)


def test_a_field_the_page_sends_reaches_a_different_search() -> None:
    assert _request_reached(f"{_BARE}&ready_to_learn=true") != _request_reached(_BARE)


SEARCH_ARCHITECTURE = (
    Path(__file__).resolve().parents[2] / "docs" / "architecture" / "SEARCH_ARCHITECTURE.md"
)
_GROUP_CONTROL = re.compile(r'name="(\w+)".*?<span[^>]*>([^<]+)</span>', re.DOTALL)


def test_the_filter_table_row_names_the_controls_the_group_draws() -> None:
    drawn = [_GROUP_CONTROL.search(to_xml(control)) for control in _semantic_search_checkboxes()]
    assert all(drawn), "a Semantic Search control parsed to no name and label"
    names = [match.group(1) for match in drawn if match]
    labels = [match.group(2) for match in drawn if match]
    (row,) = [
        line
        for line in SEARCH_ARCHITECTURE.read_text(encoding="utf-8").splitlines()
        if line.startswith("| Advanced — Semantic Search |")
    ]
    controls_cell, fields_cell = (cell.strip() for cell in row.split("|")[2:4])

    assert [label.strip() for label in controls_cell.split("·")] == labels
    assert re.findall(r"`(\w+)`", fields_cell) == names
