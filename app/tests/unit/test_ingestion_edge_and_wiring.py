"""
Tests for ingestion evolution: edge ingestion + relationship field wiring.

Covers:
- Edge detection (is_edge_type)
- Edge validation (validate_edge_data)
- Edge preparation (prepare_edge_data)
- PathStep USES_KU wiring via registry
- PS relationship field wiring (all 10+ fields)
- PS preparer field handling (single→list consolidation, verbatim UIDs)
- Evidence relationship types on RelationshipName
"""

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from core.models.enums.entity_enums import EntityType
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.user_entry.user_entry import periodic_note_uid
from core.services.ingestion.config import (
    ENTITY_CONFIGS,
    generate_ingestion_relationship_config,
)
from core.services.ingestion.detector import is_edge_type
from core.services.ingestion.preparer import prepare_edge_data, prepare_entity_data
from core.services.ingestion.validator import validate_edge_data
from core.services.ingestion.vault_policy import principle_under_both_keys_refusal
from core.utils.uid_grammar import UidVerdict, classify
from core.utils.zone_context import zone_scope
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER

# The moments an author dates, each on a type that has the field.
AUTHORED_MOMENT_FIELDS = [
    (EntityType.PATH_STEP, "created_at"),
    (EntityType.EVENT, "completed_at"),
    (EntityType.CHOICE, "decision_deadline"),
    (EntityType.CHOICE, "decided_at"),
    (EntityType.HABIT, "started_at"),
    (EntityType.HABIT, "last_completed"),
]

# ============================================================================
# EDGE DETECTION
# ============================================================================


class TestEdgeDetection:
    """Tests for is_edge_type() function."""

    def test_edge_type_detected(self):
        assert is_edge_type({"type": "Edge"}) is True

    def test_edge_type_case_insensitive(self):
        assert is_edge_type({"type": "edge"}) is True
        assert is_edge_type({"type": "EDGE"}) is True
        assert is_edge_type({"type": " Edge "}) is True

    def test_lesson_not_edge(self):
        assert is_edge_type({"type": "Lesson"}) is False

    def test_ku_not_edge(self):
        assert is_edge_type({"type": "ku"}) is False

    def test_missing_type_not_edge(self):
        assert is_edge_type({}) is False

    def test_empty_type_not_edge(self):
        assert is_edge_type({"type": ""}) is False


# ============================================================================
# EDGE VALIDATION
# ============================================================================


class TestEdgeValidation:
    """Tests for validate_edge_data() function."""

    def test_valid_edge(self):
        data = {
            "type": "edge",
            "from": "ku.caffeine",
            "to": "ku.tinnitus-buzzing",
            "relationship": "EXACERBATED_BY",
            "confidence": 0.8,
            "polarity": -1,
        }
        result = validate_edge_data(data)
        assert result.is_ok

    def test_missing_from(self):
        data = {"to": "ku.b", "relationship": "CAUSES"}
        result = validate_edge_data(data)
        assert result.is_error

    def test_colon_endpoints_rejected(self):
        """Retired colon spelling on from/to fails validation with the
        authoring remedy — not a confusing endpoint-not-found at the writer."""
        data = {"from": "ku:a", "to": "ku:b", "relationship": "CAUSES"}
        result = validate_edge_data(data)
        assert result.is_error
        assert "retired colon spelling" in str(result.expect_error())

    def test_a_periodic_note_endpoint_is_accepted(self):
        """An edge may target a periodic note by its uid (Codex P2 #1055)."""
        data = {
            "from": "ku.mind.attention",
            "to": periodic_note_uid("daily", "user_mike", "2026-06-28"),
            "relationship": "RELATED_TO",
        }
        assert validate_edge_data(data).is_ok

    def test_the_colon_spelled_periodic_endpoint_is_refused(self):
        """No node uid holds a colon, a periodic note's included."""
        data = {
            "from": "ku.mind.attention",
            "to": "ue:daily:user_mike:2026-06-28",
            "relationship": "RELATED_TO",
        }
        result = validate_edge_data(data)
        assert result.is_error
        assert "retired colon spelling" in str(result.expect_error())

    def test_missing_to(self):
        data = {"from": "ku.a", "relationship": "CAUSES"}
        result = validate_edge_data(data)
        assert result.is_error

    def test_missing_relationship(self):
        data = {"from": "ku.a", "to": "ku.b"}
        result = validate_edge_data(data)
        assert result.is_error

    def test_unknown_relationship(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "TOTALLY_FAKE"}
        result = validate_edge_data(data)
        assert result.is_error
        assert "Unknown relationship" in str(result.expect_error())

    def test_confidence_out_of_range(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "confidence": 1.5}
        result = validate_edge_data(data)
        assert result.is_error
        assert "confidence" in str(result.expect_error())

    def test_confidence_negative(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "confidence": -0.1}
        result = validate_edge_data(data)
        assert result.is_error

    def test_invalid_polarity(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "polarity": 2}
        result = validate_edge_data(data)
        assert result.is_error
        assert "polarity" in str(result.expect_error())

    def test_invalid_temporality(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "temporality": "forever"}
        result = validate_edge_data(data)
        assert result.is_error
        assert "temporality" in str(result.expect_error())

    def test_valid_temporalities(self):
        for temp in ("minutes", "hours", "days", "chronic"):
            data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "temporality": temp}
            assert validate_edge_data(data).is_ok

    def test_invalid_source(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "source": "gossip"}
        result = validate_edge_data(data)
        assert result.is_error
        assert "source" in str(result.expect_error())

    def test_valid_sources(self):
        for src in ("self_observation", "research", "teacher", "clinical"):
            data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES", "source": src}
            assert validate_edge_data(data).is_ok


# ============================================================================
# EDGE PREPARATION
# ============================================================================


class TestEdgePreparer:
    """Tests for prepare_edge_data() function."""

    def test_basic_preparation(self):
        data = {
            "from": "ku.caffeine",
            "to": "ku.buzzing",
            "relationship": "EXACERBATED_BY",
        }
        result = prepare_edge_data(data)
        assert result["from_uid"] == "ku.caffeine"
        assert result["to_uid"] == "ku.buzzing"
        assert result["relationship"] == "EXACERBATED_BY"
        assert "created_at" in result["properties"]
        assert "updated_at" in result["properties"]

    def test_uids_pass_through_verbatim(self):
        data = {
            "from": "ku.deep-breathing",
            "to": "ku.anxiety-response",
            "relationship": "REDUCED_BY",
        }
        result = prepare_edge_data(data)
        assert result["from_uid"] == "ku.deep-breathing"
        assert result["to_uid"] == "ku.anxiety-response"

    def test_evidence_properties_extracted(self):
        data = {
            "from": "ku.a",
            "to": "ku.b",
            "relationship": "CAUSES",
            "evidence": "Observed repeatedly",
            "confidence": 0.9,
            "polarity": -1,
            "temporality": "hours",
            "source": "self_observation",
            "observed_at": "2026-03-01",
        }
        result = prepare_edge_data(data)
        props = result["properties"]
        assert props["evidence"] == "Observed repeatedly"
        assert props["confidence"] == 0.9
        assert props["polarity"] == -1
        assert props["temporality"] == "hours"
        assert props["source"] == "self_observation"
        assert props["observed_at"] == "2026-03-01"

    def test_locator_property_extracted(self):
        data = {
            "from": "ku.values.tao-te-ching-v1",
            "to": "resource.tao-of-pooh",
            "relationship": "CITES_RESOURCE",
            "locator": "ch. 4",
        }
        result = prepare_edge_data(data)
        assert result["properties"]["locator"] == "ch. 4"

    def test_tags_extracted(self):
        data = {
            "from": "ku.a",
            "to": "ku.b",
            "relationship": "CAUSES",
            "tags": ["health", "nervous-system"],
        }
        result = prepare_edge_data(data)
        assert result["properties"]["tags"] == ["health", "nervous-system"]

    def test_source_file_recorded(self):
        data = {"from": "ku.a", "to": "ku.b", "relationship": "CAUSES"}
        result = prepare_edge_data(data, file_path=Path("/vault/edges/test.yaml"))
        assert result["properties"]["source_file"] == "/vault/edges/test.yaml"


# ============================================================================
# PATHSTEP USES_KU WIRING
# ============================================================================


class TestPathStepUsesKuWiring:
    """Tests for PathStep USES_KU ingestion wiring."""

    def test_registry_includes_uses_kus(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "uses_kus" in config
        assert config["uses_kus"]["rel_type"] == "USES_KU"
        assert config["uses_kus"]["target_label"] == "Ku"
        assert config["uses_kus"]["direction"] == "outgoing"

    def test_preparer_keeps_uses_kus_verbatim(self):
        data = {
            "type": "lesson",
            "title": "Test Lesson",
            "uses_kus": ["ku.meditation-basics", "ku.breathwork"],
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body content", Path("test.md"), INGESTION_TEST_OWNER
        )
        assert result["uses_kus"] == ["ku.meditation-basics", "ku.breathwork"]

    def test_preparer_skips_non_list_uses_kus(self):
        data = {
            "type": "lesson",
            "title": "Test Lesson",
            "uses_kus": "not-a-list",
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body content", Path("test.md"), INGESTION_TEST_OWNER
        )
        # Non-list value left unchanged
        assert result["uses_kus"] == "not-a-list"

    def test_preparer_never_stamps_created_at(self):
        """``created_at`` must NOT ride in the props dict.

        The bulk upsert stamps it in ``ON CREATE`` and merges props in
        ``ON MATCH`` — a "now" stamp here lands inside props and so overwrote
        the real creation date on every re-sync (one ``--force`` run reset the
        whole content corpus). ``updated_at`` IS stamped: it means "this sync".
        """
        data = {"type": "lesson", "title": "Test Lesson"}
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body", Path("test.md"), INGESTION_TEST_OWNER
        )
        assert "created_at" not in result
        assert "updated_at" in result

    def test_blank_created_at_key_is_omitted_not_written_as_null(self):
        """Codex #1005: a blank ``created_at:`` must not reach props as None.

        PyYAML yields None for a bare key, and Neo4j DELETES a property assigned
        null — so ``ON MATCH SET n += props`` would remove the stored creation
        date, which is exactly the loss this change exists to prevent.
        """
        data = {"type": "lesson", "title": "T", "uid": "ps.x.y", "created_at": None}
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body", Path("t.md"), INGESTION_TEST_OWNER
        )
        assert "created_at" not in result

    @pytest.mark.parametrize(
        ("entity_type", "field_name"),
        [field for field in AUTHORED_MOMENT_FIELDS if field[1] != "created_at"],
    )
    def test_any_other_blank_moment_stays_a_null_that_erases_the_stored_value(
        self, entity_type: EntityType, field_name: str
    ) -> None:
        """A blank ``created_at:`` means omitted; any other moment left blank is the author
        erasing it, and the upsert removes a property assigned null."""
        data = {"title": "T", "uid": "x.y", field_name: None}
        result = prepare_entity_data(entity_type, data, "body", Path("t.md"), INGESTION_TEST_OWNER)
        assert field_name in result
        assert result[field_name] is None

    @pytest.mark.parametrize(("entity_type", "field_name"), AUTHORED_MOMENT_FIELDS)
    @pytest.mark.parametrize(
        ("zone", "authored", "expected"),
        [
            ("America/Vancouver", "2026-03-29T01:00:00+02:00", "2026-03-28T23:00:00Z"),
            ("America/Vancouver", "2026-03-29T00:30:00Z", "2026-03-29T00:30:00Z"),
            ("America/Vancouver", "2026-03-29T00:00:00", "2026-03-29T07:00:00Z"),
            ("America/Vancouver", "2026-03-29", "2026-03-29T07:00:00Z"),
            ("America/Vancouver", date(2026, 3, 29), "2026-03-29T07:00:00Z"),
            ("America/Vancouver", datetime(2026, 3, 29, 9, 0), "2026-03-29T16:00:00Z"),
            ("Asia/Bangkok", "2026-03-29T01:00:00+02:00", "2026-03-28T23:00:00Z"),
            ("Asia/Bangkok", "2026-03-29T00:00:00", "2026-03-28T17:00:00Z"),
            ("Asia/Bangkok", "2026-03-29 09:00", "2026-03-29T02:00:00Z"),
            ("Asia/Bangkok", "2026-03-29", "2026-03-28T17:00:00Z"),
            ("Asia/Bangkok", "20260329", "2026-03-28T17:00:00Z"),
            ("Asia/Bangkok", "2026-W13-7", "2026-03-28T17:00:00Z"),
            ("Asia/Bangkok", "2026W13T10", "2026-03-23T03:00:00Z"),
            ("Asia/Bangkok", date(2026, 3, 29), "2026-03-28T17:00:00Z"),
            ("Asia/Bangkok", datetime(2026, 3, 29, 9, 0), "2026-03-29T02:00:00Z"),
            ("Asia/Bangkok", datetime(2026, 3, 29, 9, 0, tzinfo=UTC), "2026-03-29T09:00:00Z"),
        ],
        ids=str,
    )
    def test_an_authored_moment_is_stored_as_one_utc_text(
        self,
        entity_type: EntityType,
        field_name: str,
        zone: str,
        authored: str | date,
        expected: str,
    ) -> None:
        """Every spelling of one moment is one text, for each field an author dates.

        An offset-less value is the author's wall clock, read in the current zone (the
        vault owner's), and a bare day is that day's first instant there. An offset is
        applied: as text, ``+02:00`` would sort after an earlier ``Z``.
        """
        with zone_scope(ZoneInfo(zone)):
            out = prepare_entity_data(
                entity_type,
                {"title": "T", "uid": "x.y", field_name: authored},
                "body",
                Path("t.md"),
                INGESTION_TEST_OWNER,
            )
        assert out[field_name] == expected

    @pytest.mark.parametrize(("entity_type", "field_name"), AUTHORED_MOMENT_FIELDS)
    @pytest.mark.parametrize("authored", [20260329, True, "", "garbage"], ids=repr)
    def test_a_value_that_names_no_moment_is_left_for_the_write_to_refuse(
        self, entity_type: EntityType, field_name: str, authored: object
    ) -> None:
        """The write refuses the file with the value as its author wrote it."""
        out = prepare_entity_data(
            entity_type,
            {"title": "T", "uid": "x.y", field_name: authored},
            "body",
            Path("t.md"),
            INGESTION_TEST_OWNER,
        )
        assert out[field_name] is authored

    def test_preparer_preserves_authored_created_at(self):
        """An authored creation date is content — it survives into props and wins."""
        data = {
            "type": "lesson",
            "title": "Test Lesson",
            "created_at": "2026-03-29T00:00:00Z",
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body", Path("test.md"), INGESTION_TEST_OWNER
        )
        assert result["created_at"] == "2026-03-29T00:00:00Z"

    def test_preparer_canonicalizes_publication_state(self):
        """``publication_state`` is enum-gated at the write door (#1003).

        Registered in ENUM_FIELD_TYPES, so authored casing canonicalizes and a
        non-member value is rejected rather than stored raw.
        """
        from core.models.enum_field_registry import ENUM_FIELD_TYPES
        from core.models.enums import PublicationState

        assert ENUM_FIELD_TYPES["publication_state"] is PublicationState

        data = {"type": "lesson", "title": "T", "publication_state": "DRAFT"}
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body", Path("t.md"), INGESTION_TEST_OWNER
        )
        assert result["publication_state"] == "draft"

    def test_preparer_omits_publication_state_when_unauthored(self):
        """No key authored → no property written; readers must treat that as published."""
        data = {"type": "lesson", "title": "T"}
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, "body", Path("t.md"), INGESTION_TEST_OWNER
        )
        assert "publication_state" not in result


# ============================================================================
# PS RELATIONSHIP FIELD WIRING
# ============================================================================


class TestLsFieldWiring:
    """Tests for PathStep relationship field wiring in the registry."""

    def test_knowledge_uids(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "knowledge_uids" in config
        assert config["knowledge_uids"]["rel_type"] == "CONTAINS_KNOWLEDGE"

    def test_trains_ku_uids(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "trains_ku_uids" in config
        assert config["trains_ku_uids"]["rel_type"] == "TRAINS_KU"
        assert config["trains_ku_uids"]["target_label"] == "Ku"

    def test_prerequisite_step_uids(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "prerequisite_step_uids" in config
        assert config["prerequisite_step_uids"]["rel_type"] == "REQUIRES_STEP"

    def test_prerequisite_knowledge_uids(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "prerequisite_knowledge_uids" in config
        assert config["prerequisite_knowledge_uids"]["rel_type"] == "REQUIRES_KNOWLEDGE"

    def test_learning_path_uids(self):
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert "learning_path_uids" in config
        assert config["learning_path_uids"]["rel_type"] == "HAS_STEP"
        assert config["learning_path_uids"]["direction"] == "incoming"

    def test_a_step_names_no_activity_instance(self):
        """A step names Activities at the template grain only: no instance key is wired,
        and the gate suggests each one's template key, which is wired."""
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        for field, template_field in PathStep.SUGGESTED_KEYS.items():
            assert field not in config
            assert template_field in config

    def test_activity_template_wiring_present(self):
        """PathStep attaches all 6 Activity Templates, each at its own domain label."""
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        for field, rel_type, target_label in (
            ("task_template_uids", "HAS_TASK_TEMPLATE", "TaskTemplate"),
            ("goal_template_uids", "HAS_GOAL_TEMPLATE", "GoalTemplate"),
            ("habit_template_uids", "HAS_HABIT_TEMPLATE", "HabitTemplate"),
            ("event_template_uids", "HAS_EVENT_TEMPLATE", "EventTemplate"),
            ("choice_template_uids", "HAS_CHOICE_TEMPLATE", "ChoiceTemplate"),
            ("principle_template_uids", "HAS_PRINCIPLE_TEMPLATE", "PrincipleTemplate"),
        ):
            assert config[field]["rel_type"] == rel_type
            assert config[field]["target_label"] == target_label
            assert config[field]["direction"] == "outgoing"

    def test_total_field_count(self):
        """PS should have 17 relationship fields wired (knowledge + steps + paths + activity templates + connections + exercises + resources)."""
        config = generate_ingestion_relationship_config(EntityType.PATH_STEP)
        assert config is not None
        assert len(config) == 17


# ============================================================================
# PS PREPARER NORMALIZATION
# ============================================================================


class TestLsPreparerNormalization:
    """Tests for PS-specific field handling in the preparer."""

    def test_learning_path_uid_to_list(self):
        """Single learning_path_uid should be converted to learning_path_uids list."""
        data = {
            "type": "ps",
            "title": "Step 1",
            "learning_path_uid": "lp.mindfulness-101",
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, None, Path("step1.yaml"), INGESTION_TEST_OWNER
        )
        assert "learning_path_uid" not in result
        assert result["learning_path_uids"] == ["lp.mindfulness-101"]

    def test_knowledge_uid_merged(self):
        """Single knowledge_uid should merge into knowledge_uids."""
        data = {
            "type": "ps",
            "title": "Step 1",
            "knowledge_uid": "ku.breathing",
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, None, Path("step1.yaml"), INGESTION_TEST_OWNER
        )
        assert "knowledge_uid" not in result
        assert "ku.breathing" in result["knowledge_uids"]

    def test_knowledge_uid_no_duplicate(self):
        """knowledge_uid should not duplicate existing knowledge_uids entry."""
        data = {
            "type": "ps",
            "title": "Step 1",
            "knowledge_uid": "ku.breathing",
            "knowledge_uids": ["ku.breathing"],
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, None, Path("step1.yaml"), INGESTION_TEST_OWNER
        )
        assert result["knowledge_uids"].count("ku.breathing") == 1

    def test_uid_list_fields_pass_through_verbatim(self):
        """UID list fields are stored verbatim (authored = stored; the colon→dot rewrite was deleted 2026-08-14)."""
        data = {
            "type": "ps",
            "title": "Step 1",
            "trains_ku_uids": ["ku.concept-a", "ku.concept-b"],
            "knowledge_uids": ["ku.concept-c"],
        }
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, None, Path("step1.yaml"), INGESTION_TEST_OWNER
        )
        assert result["trains_ku_uids"] == ["ku.concept-a", "ku.concept-b"]
        assert result["knowledge_uids"] == ["ku.concept-c"]

    def test_colon_relationship_target_rejected_loudly(self):
        """A colon-spelled rel target would pass validation but MATCH no node
        at the phase-2 edge pass — the link vanishing silently while the file
        counts as ingested (Codex P1 #1054). The preparer rejects it instead."""
        data = {
            "type": "ps",
            "uid": "ps.test.map",
            "title": "Step 1",
            "uses_kus": ["ku:sel/foo"],
        }
        with pytest.raises(ValueError, match="retired colon spelling"):
            prepare_entity_data(
                EntityType.PATH_STEP, data, None, Path("step1.yaml"), INGESTION_TEST_OWNER
            )

    def test_colon_connections_target_rejected_loudly(self):
        """The flattened, registry-registered ``connections.*`` keys get the
        same guard (PS registers ``connections.enables``)."""
        data = {
            "type": "ps",
            "uid": "ps.test.step",
            "title": "S",
            "connections": {"enables": ["ku:next"]},
        }
        with pytest.raises(ValueError, match="retired colon spelling"):
            prepare_entity_data(
                EntityType.PATH_STEP, data, None, Path("s.yaml"), INGESTION_TEST_OWNER
            )

    def test_a_periodic_note_target_is_accepted(self):
        """A periodic note is a valid ``organizes`` target (Codex P2 #1055)."""
        note = periodic_note_uid("daily", "user_mike", "2026-06-28")
        data = {"type": "ps", "uid": "ps.test.step", "title": "S", "organizes": [note]}
        result = prepare_entity_data(
            EntityType.PATH_STEP, data, None, Path("s.yaml"), INGESTION_TEST_OWNER
        )
        assert result["organizes"] == [note]

    def test_the_colon_spelled_periodic_target_is_refused(self):
        data = {
            "type": "ps",
            "uid": "ps.test.step",
            "title": "S",
            "organizes": ["ue:daily:user_mike:2026-06-28"],
        }
        with pytest.raises(ValueError, match="retired colon spelling"):
            prepare_entity_data(
                EntityType.PATH_STEP, data, None, Path("s.yaml"), INGESTION_TEST_OWNER
            )


# ============================================================================
# WHAT A LINK KEY HOLDS
# ============================================================================

LINK_KEYS = [
    pytest.param(entity_type, field_name, id=f"{entity_type.value}-{field_name}")
    for entity_type, config in ENTITY_CONFIGS.items()
    for field_name in config.relationship_config or {}
]


# boundary: a prepared ingestion row — heterogeneous file fields
def _prepared_link(entity_type: EntityType, field_name: str, value: object) -> dict[str, Any]:
    """The prepared file whose one link key, as its registry names it, holds ``value``."""
    group, _, key = field_name.rpartition(".")
    link = {group: {key: value}} if group else {field_name: value}
    data = {"type": entity_type.value, "uid": f"{entity_type.value}.x", "title": "S", **link}
    return prepare_entity_data(entity_type, data, None, Path("s.yaml"), INGESTION_TEST_OWNER)


class TestLinkKeysHoldTexts:
    """What the preparation leaves under a relationship field, whatever its author wrote."""

    @pytest.mark.parametrize(
        ("value", "texts"),
        [
            pytest.param([["ku.a"]], ["[[ku.a]]"], id="a-link-without-quotes"),
            pytest.param([[["ku.a"]], "ku.b"], ["[[ku.a]]", "ku.b"], id="a-link-in-a-list"),
            pytest.param([{"ku.a": "note"}], ["{'ku.a': 'note'}"], id="a-map-in-a-list"),
            pytest.param({"ku.a": "note"}, ["{'ku.a': 'note'}"], id="a-map"),
            pytest.param({"ku.a"}, ["{'ku.a'}"], id="a-set"),
            pytest.param(["ku.a", 7], ["ku.a", "7"], id="a-number-after-a-uid"),
            pytest.param(datetime(2026, 2, 28, 12, 30), ["2026-02-28 12:30:00"], id="a-moment"),
            pytest.param({}, ["{}"], id="an-empty-map"),
            pytest.param(12345678901234567890, ["12345678901234567890"], id="a-long-number"),
        ],
    )
    @pytest.mark.parametrize(("entity_type", "field_name"), LINK_KEYS)
    def test_every_registered_link_key_holds_texts(
        self, entity_type: EntityType, field_name: str, value: object, texts: list[str]
    ):
        """Every link key of every type, read off the registry, whatever YAML reads in it."""
        assert _prepared_link(entity_type, field_name, value)[field_name] == texts

    @pytest.mark.parametrize("value", ["ku:a", ["ku:a"], [["ku.a"], "ku:a"]])
    @pytest.mark.parametrize(("entity_type", "field_name"), LINK_KEYS)
    def test_a_colon_spelled_text_is_refused_under_every_link_key(
        self, entity_type: EntityType, field_name: str, value: object
    ):
        says = f"Relationship target 'ku:a' in '{field_name}' uses the retired colon spelling"
        with pytest.raises(ValueError, match=re.escape(says)):
            _prepared_link(entity_type, field_name, value)

    @pytest.mark.parametrize("nothing", [None, "", []])
    def test_an_empty_key_and_an_empty_list_are_no_link(self, nothing: object):
        flat = _prepared_link(EntityType.PATH_STEP, "uses_kus", nothing)
        assert flat["uses_kus"] == nothing
        nested = _prepared_link(EntityType.PATH_STEP, "connections.enables", nothing)
        assert "connections.enables" not in nested
        ordered = _prepared_link(EntityType.PATH_STEP, "organizes", nothing)
        assert ordered["organizes"] == nothing

    @pytest.mark.parametrize(("entity_type", "field_name"), LINK_KEYS)
    def test_one_uid_as_plain_text_is_a_list_of_one_under_an_ordered_key(
        self, entity_type: EntityType, field_name: str
    ):
        """The statement reads a place in the list for an ordered key; an exercise's
        ``teacher`` is one text, never a list."""
        links = ENTITY_CONFIGS[entity_type].relationship_config or {}
        held = ["ku.a"] if "order_property" in links[field_name] else "ku.a"
        assert _prepared_link(entity_type, field_name, "ku.a")[field_name] == held

    @pytest.mark.parametrize(
        "value", [7, 7.5, True, None, date(2026, 2, 28), ["ku.a"], {"ku.a": "note"}, {"ku.a"}]
    )
    def test_the_text_of_a_value_that_was_none_is_no_uid(self, value: object):
        """So it names no node, and matches no uid another rule compares it with."""
        [text] = _prepared_link(EntityType.PATH_STEP, "uses_kus", [value])["uses_kus"]
        assert classify(text) is not UidVerdict.FITS

    @pytest.mark.parametrize(
        ("value", "carried"),
        [
            pytest.param([None], ["None"], id="an-empty-line"),
            pytest.param(False, ["False"], id="no"),
            pytest.param([False, "principle.a"], ["False", "principle.a"], id="no-in-a-list"),
            pytest.param(0, ["0"], id="zero"),
            pytest.param({}, ["{}"], id="an-empty-map"),
            pytest.param([["principle.a"]], ["[[principle.a]]"], id="a-link-without-quotes"),
        ],
    )
    def test_two_keys_that_name_nothing_share_no_principle(self, value: object, carried: list[str]):
        """Each is carried on to be warned of, and refuses no choice that holds it twice."""
        links = {"informing_principles": value, "went_against": value}
        data = {"type": "choice", "uid": "choice.x", "title": "C", "connections": links}
        prepared = prepare_entity_data(
            EntityType.CHOICE, data, None, Path("c.md"), INGESTION_TEST_OWNER
        )
        assert [prepared[f"connections.{key}"] for key in links] == [carried, carried]
        refusal = principle_under_both_keys_refusal(EntityType.CHOICE, prepared)
        assert (refusal is None) == ("principle.a" not in carried)

    def test_the_text_of_a_huge_value_is_cut_and_a_uid_is_not(self):
        uid = f"ku.{'a' * 200}"
        prepared = _prepared_link(EntityType.PATH_STEP, "uses_kus", [[uid], uid])
        assert prepared["uses_kus"] == [f"[[{uid}"[:80], uid]

    def test_a_key_under_connections_that_is_no_link_key_is_dropped_when_it_holds_no(self):
        prepared = _prepared_link(EntityType.PATH_STEP, "connections.unknown", False)
        assert "connections.unknown" not in prepared


# ============================================================================
# EVIDENCE RELATIONSHIP TYPES
# ============================================================================


class TestEvidenceRelationshipTypes:
    """Tests for evidence relationship types on RelationshipName."""

    def test_evidence_types_exist(self):
        assert RelationshipName.EXACERBATED_BY.value == "EXACERBATED_BY"
        assert RelationshipName.REDUCED_BY.value == "REDUCED_BY"
        assert RelationshipName.CORRELATED_WITH.value == "CORRELATED_WITH"
        assert RelationshipName.CAUSES.value == "CAUSES"
        assert RelationshipName.PRECEDES.value == "PRECEDES"

    def test_is_evidence_relationship(self):
        assert RelationshipName.EXACERBATED_BY.is_evidence_relationship()
        assert RelationshipName.REDUCED_BY.is_evidence_relationship()
        assert RelationshipName.CORRELATED_WITH.is_evidence_relationship()
        assert RelationshipName.CAUSES.is_evidence_relationship()
        assert RelationshipName.PRECEDES.is_evidence_relationship()

    def test_non_evidence_not_evidence(self):
        assert not RelationshipName.REQUIRES_KNOWLEDGE.is_evidence_relationship()
        assert not RelationshipName.OWNS.is_evidence_relationship()

    def test_is_valid_for_edge_validation(self):
        assert RelationshipName.is_valid("EXACERBATED_BY")
        assert RelationshipName.is_valid("REDUCED_BY")
        assert RelationshipName.is_valid("CORRELATED_WITH")
        assert RelationshipName.is_valid("CAUSES")
        assert RelationshipName.is_valid("PRECEDES")
