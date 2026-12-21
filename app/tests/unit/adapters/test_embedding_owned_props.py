"""
Entity writers never carry the embedding writer's properties
=============================================================

``EmbeddingsBackend.store_embedding_metadata`` is the ONE writer of the vector
and the four properties stored beside it. No model declares any of the five, so
a model's own serialization names none, and a ``SET n += $props`` re-sync leaves
a stored vector where it is. A payload a caller built (a vault file's
frontmatter) can still name one, and a null under ``+=`` REMOVES the property:
the bulk-ingest door drops those keys through ``without_embedding_props``.

These tests pin the key set, the model's serialization, and the two writers
whose statement is ``MERGE … ON MATCH SET n +=``: ``UserEntryBackend.upsert``
(the vault's living-note door) and ``prepare_batch_items`` (the bulk-ingest
door). The upsert's one exception is an entry that may hold no vector
(``private``, or a pipeline that is not ``grounds_knowledge``): its payload
nulls every owned key, so the re-sync removes a stored vector (canon P3).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock

import pytest

from adapters.persistence.neo4j.batch_preparer import prepare_batch_items
from adapters.persistence.neo4j.neo4j_mapper import to_neo4j_node, without_embedding_props
from core.models.enums.pipeline import Pipeline
from core.models.ku.ku import Ku
from core.models.node_state import EMBEDDING_OWNED_PROPERTIES
from core.models.user_entry.user_entry import UserEntry
from tests.helpers.production_backends import build_production_backends

_OWNED = {
    "embedding",
    "embedding_model",
    "embedding_updated_at",
    "embedding_version",
    "embedding_text_hash",
}


class TestWithoutEmbeddingProps:
    def test_owned_set_is_exactly_the_writers_five_properties(self) -> None:
        assert frozenset(_OWNED) == EMBEDDING_OWNED_PROPERTIES

    def test_strips_exactly_the_owned_keys_and_nothing_else(self) -> None:
        payload = {
            "uid": "ue_x",
            "title": "t",
            "embedding": None,
            "embedding_model": None,
            "embedding_updated_at": None,
            "embedding_version": "v3",
            "embedding_text_hash": "abc",
        }
        out = without_embedding_props(payload)
        assert set(payload) - set(out) == _OWNED
        assert out == {"uid": "ue_x", "title": "t"}

    def test_other_explicit_nulls_pass_through(self) -> None:
        """Null-under-``+=`` is the retraction channel for cleared fields — keep it."""
        out = without_embedding_props({"uid": "ue_x", "fulfills_exercise_uid": None})
        assert out == {"uid": "ue_x", "fulfills_exercise_uid": None}

    def test_returns_a_new_dict_and_leaves_the_input_alone(self) -> None:
        payload = {"uid": "ue_x", "embedding": [0.1]}
        out = without_embedding_props(payload)
        assert out is not payload
        assert payload == {"uid": "ue_x", "embedding": [0.1]}

    def test_a_models_own_serialization_names_none_of_them(self) -> None:
        """No model declares one, so there is no null for ``+=`` to remove a vector with."""
        props = to_neo4j_node(UserEntry(uid="ue_x", title="t", user_uid="user_x"), UserEntry)
        assert not _OWNED & set(props)


async def _upsert_params(entry: UserEntry) -> tuple[str, dict[str, Any]]:
    """Run ``UserEntryBackend.upsert`` against a capturing driver; return query + params."""
    driver = Mock()
    driver._closed = False
    backend = build_production_backends(driver)["user_entry_backend"]
    captured: dict[str, Any] = {}

    async def _run_single(query: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        captured["query"] = query
        captured["params"] = params or {}
        return {
            "n": dict(captured["params"]["props"]),
            "owned": True,
            "frozen": False,
            "private_on_shared": False,
        }

    backend._run_single = _run_single  # type: ignore[method-assign]

    result = await backend.upsert(entry)
    assert result.is_ok, result.expect_error()
    return captured["query"], captured["params"]


class TestUserEntryUpsertCaller:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("pipeline", [Pipeline.KNOWLEDGE, Pipeline.EXTRACT_ACTIVITIES])
    async def test_neither_create_nor_match_payload_carries_an_owned_key(
        self, pipeline: Pipeline
    ) -> None:
        entry = UserEntry(
            uid="ue_resync01",
            title="Decisions 0",
            user_uid="user_x",
            content="c",
            pipeline=pipeline,
        )
        query, params = await _upsert_params(entry)

        assert not _OWNED & set(params["props"])
        assert not _OWNED & set(params["on_match_props"])
        # Existing contracts stay: created_at is CREATE-only, the living channel's
        # explicit null still rides ON MATCH, and the ownership gate is unchanged.
        assert "created_at" in params["props"]
        assert "created_at" not in params["on_match_props"]
        assert params["on_match_props"]["fulfills_exercise_uid"] is None
        assert "n.user_uid = $owner" in query

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("pipeline", "private"),
        [
            (Pipeline.KNOWLEDGE, True),
            (Pipeline.EXTRACT_ACTIVITIES, True),
            (Pipeline.NONE, False),
            (Pipeline.TEACHER_REVIEW, False),
        ],
    )
    async def test_an_entry_that_may_hold_no_vector_nulls_every_owned_key(
        self, pipeline: Pipeline, private: bool
    ) -> None:
        """Null-under-``+=`` removes: a private entry, or one on a pipeline that is
        not embedded, takes the stored vector and its metadata off the node."""
        entry = UserEntry(
            uid="ue_resync01",
            title="Decisions 0",
            user_uid="user_x",
            content="c",
            pipeline=pipeline,
            private=private,
        )
        _query, params = await _upsert_params(entry)

        for payload in ("props", "on_match_props"):
            assert {key: params[payload].get(key, "absent") for key in _OWNED} == dict.fromkeys(
                _OWNED
            ), payload


class TestPrepareBatchItemsCaller:
    def test_an_entity_naming_every_owned_key_carries_none(self) -> None:
        entity = {"uid": "ku.x", "title": "t", **dict.fromkeys(_OWNED)}
        [item], refused = prepare_batch_items([entity], Ku, rel_config=None)
        assert refused == []
        assert not _OWNED & set(item)
        assert item["uid"] == "ku.x"

    def test_dict_entity_and_its_node_props_carry_no_owned_key(self) -> None:
        rel_config = {
            "connections.requires": {
                "rel_type": "PREREQUISITE",
                "target_label": "Entity",
                "direction": "incoming",
            }
        }
        [item], refused = prepare_batch_items(
            [{"uid": "ku.x", "title": "t", "embedding": None, "embedding_version": "v3"}],
            Ku,
            rel_config=rel_config,
        )
        assert refused == []
        assert not _OWNED & set(item)
        assert not _OWNED & set(item["_node_props"])
        assert item["_node_props"]["title"] == "t"
