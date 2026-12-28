"""The vault door refuses a file holding, as JSON text, a value no JSON answer sends.

``prepare_batch_items`` stores a dict, or a list holding one, as JSON text, and a value
authored as JSON text is read the same way; such text holds ``NaN`` and the infinities, a
lone surrogate and nesting no answer's serializer reaches.
Each such file is refused (``UnsendableValueError``) with the field and the serializer's
words, and the files beside it are prepared. The depth is measured as the model holds
the value: a model keeps its ``metadata`` in a read-only view, which the serializer
unwraps one level deeper; JSON text nested past what the model's construction can copy (about
a thousand levels) is refused the same way, the file alone. The search hub's answer, built as
its route builds it, sends the deepest value the door stores and fails on one level more.
A value no JSON text holds at all is refused before this rule reads it
(``test_dates_inside_a_stored_map.py``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from adapters.inbound.boundary import result_to_response
from adapters.persistence.neo4j.batch_preparer import UnsendableValueError, prepare_batch_items
from core.ingestion.ingestion_types import UnstorableValue
from core.models.enums.entity_enums import EntityType
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.orchestrator.search_router import SearchResultItem, UnifiedSearchResult
from core.services.ingestion.preparer import prepare_entity_data
from core.services.ingestion.vault_policy import unstorable_value_reason
from core.utils.result_simplified import Result
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER

#: The deepest a model's ``metadata`` nests and is still sent by the search hub's answer.
DEEPEST_SENT = 249


def _nested(depth: int) -> dict[str, Any]:  # boundary: a JSON object
    value: dict[str, Any] = {"leaf": 1}  # boundary: a JSON object
    for _ in range(depth - 1):
        value = {"a": value}
    return value


def _step(uid: str, metadata: object) -> dict[str, Any]:  # boundary: a prepared file
    prepared = prepare_entity_data(
        EntityType.PATH_STEP,
        {"type": "lesson", "title": "T", "uid": uid, "metadata": metadata},
        "body",
        Path("t.md"),
        INGESTION_TEST_OWNER,
    )
    # The sync moves a chunked type's body into its content chunks before the upsert.
    prepared.pop("content", None)
    return prepared


@pytest.mark.parametrize(
    ("metadata", "why"),
    [
        ({"a": float("nan")}, "Out of range float values are not JSON compliant: nan"),
        ({"a": [1, float("inf")]}, "Out of range float values are not JSON compliant: inf"),
        ({"a": float("-inf")}, "Out of range float values are not JSON compliant: -inf"),
        ({"a": "\udc80"}, "surrogates not allowed"),
        (_nested(DEEPEST_SENT + 1), "Maximum serialization depth exceeded"),
        ('{"weight": 1e400}', "Out of range float values are not JSON compliant: inf"),
        ('{"a": NaN}', "Out of range float values are not JSON compliant: nan"),
        ('{"a": "\\udc80"}', "surrogates not allowed"),
        (json.dumps(_nested(1100)), "Maximum serialization depth exceeded"),
    ],
    ids=[
        "nan",
        "inf-in-a-list",
        "minus-inf",
        "lone-surrogate",
        "too-deep",
        "quoted-overflow",
        "quoted-nan",
        "quoted-surrogate",
        "quoted-too-deep-to-read",
    ],
)
def test_a_file_holding_a_value_no_answer_sends_is_refused(metadata: object, why: str) -> None:
    items, refused = prepare_batch_items(
        [_step("ps.x.bad", metadata), _step("ps.x.good", {"a": 1.5, "b": "text"})], PathStep
    )

    assert [item["uid"] for item in items] == ["ps.x.good"]
    [refusal] = refused
    assert isinstance(refusal, UnsendableValueError)
    assert (refusal.uid, refusal.field) == ("ps.x.bad", "metadata")
    assert why in refusal.reason


def test_json_text_an_answer_sends_is_stored() -> None:
    items, refused = prepare_batch_items([_step("ps.x.quoted", '{"a": 1, "b": [1.5]}')], PathStep)

    assert [item["uid"] for item in items] == ["ps.x.quoted"]
    assert refused == []


def test_the_deepest_value_an_answer_sends_is_stored() -> None:
    items, refused = prepare_batch_items([_step("ps.x.deep", _nested(DEEPEST_SENT))], PathStep)

    assert [item["uid"] for item in items] == ["ps.x.deep"]
    assert refused == []


def test_a_list_of_objects_is_checked_as_json_text() -> None:
    ku = prepare_entity_data(
        EntityType.KU,
        {
            "type": "ku",
            "title": "T",
            "uid": "ku.x.bad",
            "metadata": {"sources": [{"w": float("nan")}]},
        },
        "body",
        Path("t.md"),
        INGESTION_TEST_OWNER,
    )
    ku.pop("content", None)

    items, refused = prepare_batch_items([ku], Ku)

    assert items == []
    assert [(type(r), r.field) for r in refused] == [(UnsendableValueError, "metadata")]


def test_its_report_names_the_field_and_why() -> None:
    _, [refusal] = prepare_batch_items([_step("ps.x.bad", {"a": float("nan")})], PathStep)

    reason = unstorable_value_reason(
        UnstorableValue(refusal.field, refusal.value, refusal.reason, no_answer_sends=True)
    )

    assert reason == (
        "'metadata' holds {'a': nan}, which no answer can send "
        "(Out of range float values are not JSON compliant: nan) — fix or remove the line"
    )


@pytest.mark.parametrize(("depth", "status"), [(DEEPEST_SENT, 200), (DEEPEST_SENT + 1, None)])
def test_the_search_hubs_answer_sends_what_the_door_stores_and_no_more(
    depth: int, status: int | None
) -> None:
    step = PathStep(uid="ps.x.deep", title="T", metadata=_nested(depth))
    item = SearchResultItem(
        entity=step, entity_type=EntityType.PATH_STEP, uid=step.uid, title=step.title
    )
    found = UnifiedSearchResult(query="q", results_by_domain={EntityType.PATH_STEP: [item]})
    answer = {"query": found.query, "top_results": found.top_results}

    if status is None:
        with pytest.raises(ValueError, match="Maximum serialization depth exceeded"):
            result_to_response(Result.ok(answer))
    else:
        assert result_to_response(Result.ok(answer)).status_code == status


def test_a_file_too_deep_to_read_names_the_field_that_is_and_not_a_text_field() -> None:
    prepared = _step("ps.x.deep", json.dumps(_nested(1100)))
    # The text field comes first, so a rule that read it as JSON would name it.
    step = {
        "description": '{"weight": NaN}',
        **{k: v for k, v in prepared.items() if k != "description"},
    }

    _, [refusal] = prepare_batch_items([step], PathStep)

    assert refusal.field == "metadata"


def test_a_text_field_holding_json_looking_text_is_stored() -> None:
    step = _step("ps.x.text", {"a": 1})
    step["description"] = json.dumps(_nested(1100))

    items, refused = prepare_batch_items([step], PathStep)

    assert [item["uid"] for item in items] == ["ps.x.text"]
    assert refused == []
