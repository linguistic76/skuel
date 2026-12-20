"""``json_response_carries``: what a JSON response can be built from.

Stored JSON text holds values a response cannot send. The check builds the response and
answers whether it could, so its verdict is the response's own.
"""

from __future__ import annotations

import pytest
from starlette.responses import JSONResponse

from adapters.inbound.boundary import json_response_carries, jsonable_content


def _nested(depth: int) -> list[object]:
    value: list[object] = ["x"]
    for _ in range(depth - 1):
        value = [value]
    return value


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_number_that_is_not_finite_is_not_carried(value: float) -> None:
    assert not json_response_carries({"answer": value})
    assert not json_response_carries({"answer": ["a", {"deep": value}]})


def test_finite_numbers_and_the_words_are_carried() -> None:
    for value in (1.5, 1e308, 10**400, "NaN", "Infinity", "-Infinity", "nan and inf"):
        assert json_response_carries({"answer": value}), value


def test_text_that_is_not_unicode_is_not_carried() -> None:
    """A lone surrogate is escaped in JSON text and cannot be encoded in a response."""
    assert not json_response_carries({"answer": "\ud800"})
    assert not json_response_carries({"answer": ["\ud800"]})
    assert json_response_carries({"answer": "\U0001f600 é"})


def test_nesting_past_the_serializer_is_not_carried() -> None:
    assert json_response_carries({"answer": _nested(50)})
    assert not json_response_carries({"answer": _nested(300)})
    assert not json_response_carries({"answer": _nested(5000)})


def test_the_verdict_is_the_responses_own_at_every_depth_near_the_limit() -> None:
    verdicts = []
    for depth in range(240, 262):
        content = [{"uid": "fs_x", "form_data": {"answer": _nested(depth)}}]
        try:
            JSONResponse(content=jsonable_content(content))
            built = True
        except ValueError:
            built = False
        assert json_response_carries(content) is built, depth
        verdicts.append(built)
    assert True in verdicts, "the range starts under the limit"
    assert False in verdicts, "the range ends over it"
