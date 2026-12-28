"""A map, or a list of maps, is stored as JSON text by one rule, whichever writer stores it.

``to_neo4j_node`` (a model) and ``to_neo4j_patch`` (a patch, and through
``prepare_batch_items`` a vault file) store a date or an instant anywhere inside such a value,
a map's keys included, as its ISO text: a note's author writes ``2026-12-01`` and YAML makes a
date of it. A goal's milestone declares its ``target_date`` a date, and the read turns the text
back into one. A kind JSON has no form for refuses the write (``UnstorableValueError``), which
the vault door answers for the one file that holds it, the files beside it prepared.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from adapters.persistence.neo4j.batch_preparer import prepare_batch_items
from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    UnstorableValueError,
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
)
from core.ingestion.ingestion_types import UnstorableValue
from core.models.choice.choice import Choice
from core.models.enums.entity_enums import EntityType
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.services.ingestion.preparer import prepare_entity_data
from core.services.ingestion.vault_policy import unstorable_value_reason
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.log_capture import capture_with_call_sites, lines_from

_DAY = date(2026, 12, 1)
_STAMPS = {"created_at": "2026-12-01T00:00:00+00:00", "updated_at": "2026-12-01T00:00:00+00:00"}
_CLASSES = {EntityType.CHOICE: Choice, EntityType.GOAL: Goal}


def _through_a_model(metadata: dict[Any, Any]) -> object:  # boundary: an authored map
    choice = Choice(uid="choice_1", user_uid="user_1", title="T", metadata=metadata)
    return to_neo4j_node(choice, Choice)["metadata"]


def _through_a_patch(metadata: dict[Any, Any]) -> object:  # boundary: an authored map
    return to_neo4j_patch({"metadata": metadata}, Choice, uid="choice_1")["metadata"]


# boundary: prepared files, each a heterogeneous map
def _prepared(
    entity_type: EntityType, *notes: str
) -> tuple[list[dict[str, Any]], list[UnstorableValueError]]:
    """What the vault door stores and refuses of a batch of notes with this frontmatter."""
    batch = [
        prepare_entity_data(
            entity_type,
            yaml.safe_load(f"type: {entity_type.value}\ntitle: note {at}\n{note}"),
            "body",
            Path(f"note-{at}.md"),
            INGESTION_TEST_OWNER,
        )
        for at, note in enumerate(notes)
    ]
    items, refused = prepare_batch_items(batch, _CLASSES[entity_type])
    return items, list(refused)


@pytest.mark.parametrize("write", [_through_a_model, _through_a_patch])
@pytest.mark.parametrize(
    ("held", "text"),
    [
        pytest.param({"seen": _DAY}, {"seen": "2026-12-01"}, id="a-date"),
        pytest.param(
            {"seen": datetime(2026, 12, 1, 9, 30, tzinfo=UTC)},
            {"seen": "2026-12-01T09:30:00+00:00"},
            id="an-instant",
        ),
        pytest.param({_DAY: "seen"}, {"2026-12-01": "seen"}, id="a-key"),
        pytest.param({"a": {"b": [1, _DAY]}}, {"a": {"b": [1, "2026-12-01"]}}, id="deeper"),
        pytest.param({"a": [{_DAY: _DAY}]}, {"a": [{"2026-12-01": "2026-12-01"}]}, id="both"),
        pytest.param({"a": (_DAY, "x")}, {"a": ["2026-12-01", "x"]}, id="in-a-tuple"),
    ],
)
def test_a_date_inside_a_map_is_stored_as_its_text(write, held, text) -> None:
    assert write(held) == json.dumps(text)


@pytest.mark.parametrize("write", [_through_a_model, _through_a_patch])
def test_every_other_value_is_stored_as_json_writes_it(write) -> None:
    held = {"text": "é", "x": 1.5, "none": None, 7: [], True: "k", None: {"b": [{"n": False}]}}

    assert write(held) == json.dumps(held)


@dataclass(frozen=True)
class _Leg:
    days: tuple[date, ...] = ()


@dataclass(frozen=True)
class _Trip:
    uid: str
    leg: _Leg | None = None
    legs: tuple[_Leg, ...] = ()


def test_a_nested_dataclass_holding_dates_is_stored_the_same_way() -> None:
    leg = _Leg(days=(_DAY,))
    trip = _Trip(uid="trip_1", leg=leg, legs=(leg,))
    text = '{"days": ["2026-12-01"]}'

    assert to_neo4j_node(trip, _Trip) == {"uid": "trip_1", "leg": text, "legs": f"[{text}]"}
    assert to_neo4j_patch({"leg": leg, "legs": [leg]}, _Trip) == {"leg": text, "legs": f"[{text}]"}


@pytest.mark.parametrize("quote", ["", "'"], ids=["unquoted", "quoted"])
def test_a_milestones_date_is_read_back_as_a_date(quote: str) -> None:
    note = f"milestones:\n- uid: ms.1\n  title: Done\n  target_date: {quote}2026-12-01{quote}\n"

    [stored], refused = _prepared(EntityType.GOAL, note)

    assert refused == []
    assert stored["milestones"] == json.dumps(
        [{"uid": "ms.1", "title": "Done", "target_date": "2026-12-01"}]
    )
    goal = from_neo4j_node({**stored, **_STAMPS}, Goal)
    assert goal.milestones == (Milestone(uid="ms.1", title="Done", target_date=_DAY),)


_HUGE = "0x" + "F" * 4000
_NO_PLACE = "data has no place in it: write text, a number, a date, a list or a map"
_ITSELF = "it holds itself: write its values out"
_TOO_DEEP = "it nests too deeply: write it with fewer levels"
_TOO_LONG = "a number in it is too long to write: quote it"


@pytest.mark.parametrize(
    ("line", "shown", "why"),
    [
        pytest.param("{a: !!set {x}}", "{'x'}", f"set {_NO_PLACE}", id="a-set"),
        pytest.param("{a: [!!binary aGk=]}", "b'hi'", f"bytes {_NO_PLACE}", id="binary"),
        pytest.param("{!!binary aGk=: 1}", "b'hi'", f"bytes {_NO_PLACE}", id="a-binary-key"),
        pytest.param("&m {a: *m}", "{'a': {...}}", _ITSELF, id="a-map-holding-itself"),
        pytest.param("{a: &l [1, [*l]]}", "[1, [[...]]]", _ITSELF, id="a-list-holding-itself"),
        pytest.param(
            f"{{a: {_HUGE}}}", "'a value too long to print'", _TOO_LONG, id="a-number-too-long"
        ),
        pytest.param(
            f"{{a: !!set {{{_HUGE}}}}}",
            "'a value too long to print'",
            f"set {_NO_PLACE}",
            id="a-set-no-message-prints",
        ),
        pytest.param(
            f"&m {{n: {_HUGE}, a: *m}}",
            "'a value too long to print'",
            _ITSELF,
            id="a-loop-no-message-prints",
        ),
    ],
)
def test_a_value_no_json_text_holds_refuses_its_file_alone(line: str, shown: str, why: str) -> None:
    items, [refusal] = _prepared(
        EntityType.CHOICE, "", f"metadata: {line}\n", "metadata: {seen: 2026-12-01}\n"
    )

    assert [item["title"] for item in items] == ["note 0", "note 2"]
    assert (refusal.entity_class, refusal.field) == ("Choice", "metadata")
    reason = unstorable_value_reason(UnstorableValue(refusal.field, refusal.value, refusal.reason))
    assert reason == (
        f"'metadata' holds {shown}, which that field cannot read ({why}) — fix or remove the line"
    )


@pytest.mark.parametrize("write", [_through_a_model, _through_a_patch])
def test_each_writer_refuses_naming_the_node_and_the_field(write) -> None:
    with pytest.raises(UnstorableValueError) as refused:
        write({"a": {1, 2}})

    refusal = refused.value
    assert (refusal.entity_class, refusal.uid, refusal.field) == ("Choice", "choice_1", "metadata")


def test_a_map_written_once_and_used_twice_is_stored() -> None:
    [stored], refused = _prepared(EntityType.CHOICE, "metadata: {a: &m {n: 1}, b: [*m, *m]}\n")

    assert refused == []
    assert stored["metadata"] == '{"a": {"n": 1}, "b": [{"n": 1}, {"n": 1}]}'


@pytest.mark.parametrize("leaf", [1, 16**4000], ids=["printable", "no-message-prints"])
def test_a_value_nested_past_the_walk_refuses_its_file_alone(leaf: int) -> None:
    deep: dict[str, Any] = {"leaf": leaf}  # boundary: a JSON object
    for _ in range(1100):
        deep = {"a": deep}

    items, [refusal] = prepare_batch_items(
        [{"uid": "choice_1", "metadata": deep}, {"uid": "choice_2", "metadata": {"a": 1}}], Choice
    )

    assert [item["uid"] for item in items] == ["choice_2"]
    assert (refusal.uid, refusal.reason) == ("choice_1", _TOO_DEEP)


def test_a_refused_list_item_is_named_by_its_place() -> None:
    note = "milestones:\n- uid: ms.1\n  title: Kept\n- title: Left out\n"

    items, [refusal] = _prepared(EntityType.GOAL, note, "")

    assert [item["title"] for item in items] == ["note 1"]
    assert (refusal.field, refusal.reason) == (
        "milestones",
        "in item 2, 'uid': is absent, and the field requires a value",
    )


def test_the_log_of_an_unreadable_item_holds_nothing_else_the_item_holds() -> None:
    stored = {
        **_STAMPS,
        "uid": "choice_1",
        "user_uid": "user_1",
        "title": "T",
        "reviews": '[{"note": "private words"}]',
    }

    with capture_with_call_sites() as logs, pytest.raises(UnreadableStoredValueError):
        from_neo4j_node(stored, Choice)

    [line] = lines_from(logs, "adapters/persistence/neo4j/neo4j_mapper.py")
    assert line["reason"].startswith("in item 1, 'reviewed_at': is absent")
    assert "private words" not in str(line)
