"""Tests for FormTemplate domain model."""

import json

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.forms.form_template import FormTemplate
from tests.helpers.stored_node import STAMPS


class TestFormTemplateConstruction:
    """Test FormTemplate frozen dataclass construction."""

    def test_basic_construction(self):
        ft = FormTemplate(
            uid="ft_test_123",
            title="Feedback Form",
            form_schema=[{"name": "q1", "type": "text", "label": "Question 1"}],
        )
        assert ft.uid == "ft_test_123"
        assert ft.title == "Feedback Form"
        assert ft.entity_type == EntityType.FORM_TEMPLATE
        assert ft.form_schema is not None
        assert len(ft.form_schema) == 1
        assert ft.form_schema[0]["name"] == "q1"

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            FormTemplate(uid="ft_test_456", title="Test", entity_type=EntityType.TASK)

    def test_default_status(self):
        ft = FormTemplate(uid="ft_test_789", title="Test")
        assert ft.status == EntityStatus.DRAFT

    def test_default_visibility_public(self):
        """FormTemplate is shared content — default visibility is PUBLIC."""
        ft = FormTemplate(uid="ft_test_pub", title="Test")
        assert ft.visibility == Visibility.PUBLIC

    def test_form_schema_from_json_string(self):
        """form_schema can be a JSON string (from Neo4j)."""
        schema_json = json.dumps([{"name": "q1", "type": "text", "label": "Q1"}])
        ft = FormTemplate(uid="ft_json", title="Test", form_schema=schema_json)
        assert isinstance(ft.form_schema, tuple)
        assert ft.form_schema[0]["name"] == "q1"

    def test_form_schema_from_list(self):
        """form_schema list gets converted to tuple (frozen)."""
        ft = FormTemplate(
            uid="ft_list",
            title="Test",
            form_schema=[{"name": "q1", "type": "text", "label": "Q1"}],
        )
        assert isinstance(ft.form_schema, tuple)

    def test_form_schema_invalid_json(self):
        """Invalid JSON string results in None form_schema."""
        ft = FormTemplate(uid="ft_bad", title="Test", form_schema="not json")
        assert ft.form_schema is None

    def test_form_schema_none(self):
        ft = FormTemplate(uid="ft_none", title="Test")
        assert ft.form_schema is None


class TestFormTemplateQueries:
    def test_has_form_schema(self):
        ft = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "text", "label": "Q1"}],
        )
        assert ft.has_form_schema() is True

    def test_has_form_schema_empty(self):
        ft = FormTemplate(uid="ft_2", title="Test", form_schema=())
        assert ft.has_form_schema() is False

    def test_has_form_schema_none(self):
        ft = FormTemplate(uid="ft_3", title="Test")
        assert ft.has_form_schema() is False

    def test_is_valid(self):
        ft = FormTemplate(
            uid="ft_4",
            title="Test",
            form_schema=[{"name": "q1", "type": "text", "label": "Q1"}],
        )
        assert ft.is_valid() is True

    def test_is_valid_no_title(self):
        ft = FormTemplate(
            uid="ft_5",
            title="",
            form_schema=[{"name": "q1", "type": "text", "label": "Q1"}],
        )
        assert ft.is_valid() is False

    def test_is_valid_no_schema(self):
        ft = FormTemplate(uid="ft_6", title="Test")
        assert ft.is_valid() is False


class TestFormTemplateStorage:
    """The mapper stores a template and reads it back."""

    def test_a_template_round_trips_through_the_mapper(self):
        ft = FormTemplate(
            uid="ft_conv",
            title="Test",
            form_schema=({"name": "q1", "type": "text", "label": "Q1"},),
            instructions="Fill this out",
            tags=("tag1", "tag2"),
        )
        stored = to_neo4j_node(ft, FormTemplate)
        assert json.loads(stored["form_schema"]) == [{"name": "q1", "type": "text", "label": "Q1"}]

        restored = from_neo4j_node(stored, FormTemplate)
        assert restored.entity_type is EntityType.FORM_TEMPLATE
        assert restored.form_schema == ({"name": "q1", "type": "text", "label": "Q1"},)
        assert restored.instructions == "Fill this out"
        assert restored.tags == ("tag1", "tag2")

    def test_stored_json_text_reads_as_its_fields(self):
        stored = {
            "uid": "ft_deser",
            "title": "Test",
            "entity_type": "form_template",
            "form_schema": json.dumps([{"name": "q1", "type": "text", "label": "Q1"}]),
            **STAMPS,
        }
        ft = from_neo4j_node(stored, FormTemplate)
        assert isinstance(ft.form_schema, tuple)
        assert ft.form_schema[0]["name"] == "q1"


class TestFormTemplateSchemaFingerprint:
    def test_deterministic(self):
        """Same schema + instructions always produces the same hash."""
        ft = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "text", "label": "Q1"}],
            instructions="Fill this out",
        )
        assert ft.schema_hash() == ft.schema_hash()
        assert len(ft.schema_hash()) == 64

    def test_changes_with_schema(self):
        """Different schemas produce different hashes."""
        ft1 = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "text"}],
        )
        ft2 = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "textarea"}],
        )
        assert ft1.schema_hash() != ft2.schema_hash()

    def test_changes_with_instructions(self):
        """Different instructions produce different hashes."""
        ft1 = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "text"}],
            instructions="Version 1",
        )
        ft2 = FormTemplate(
            uid="ft_1",
            title="Test",
            form_schema=[{"name": "q1", "type": "text"}],
            instructions="Version 2",
        )
        assert ft1.schema_hash() != ft2.schema_hash()

    def test_none_schema(self):
        """Works with None schema."""
        ft = FormTemplate(uid="ft_1", title="Test")
        h = ft.schema_hash()
        assert len(h) == 64


class TestFormTemplateEntityType:
    """Test EntityType traits for FORM_TEMPLATE."""

    def test_shared_type(self):
        assert not EntityType.FORM_TEMPLATE.requires_user_uid()

    def test_not_activity(self):
        assert not EntityType.FORM_TEMPLATE.is_activity()

    def test_not_derived(self):
        assert not EntityType.FORM_TEMPLATE.is_derived()

    def test_content_origin(self):
        from core.models.enums.entity_enums import ContentOrigin

        assert EntityType.FORM_TEMPLATE.content_origin() == ContentOrigin.CURATED

    def test_from_string(self):
        assert EntityType.from_string("form_template") == EntityType.FORM_TEMPLATE
        assert EntityType.from_string("form") == EntityType.FORM_TEMPLATE
