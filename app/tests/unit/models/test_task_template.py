"""Tests for the TaskTemplate domain model and how the mapper stores it."""

from __future__ import annotations

import json

import pytest

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    to_neo4j_node,
)
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.templates import RelativeOffset
from core.models.templates.task_template import TaskTemplate
from tests.helpers.stored_node import STAMPS


class TestTaskTemplateConstruction:
    """Frozen dataclass construction + entity-type forcing + defaults."""

    def test_basic_construction(self):
        tt = TaskTemplate(uid="ttpl_basic", title="Practice integration")
        assert tt.uid == "ttpl_basic"
        assert tt.title == "Practice integration"
        assert tt.entity_type == EntityType.TASK_TEMPLATE
        assert tt.due_offset is None
        assert tt.contributes_to_goal_template_uid is None
        assert tt.goal_progress_contribution == 0.0

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            TaskTemplate(uid="ttpl_force", title="Coerce", entity_type=EntityType.TASK)

    def test_default_status_is_draft(self):
        tt = TaskTemplate(uid="ttpl_status", title="t")
        assert tt.status == EntityStatus.DRAFT

    def test_default_visibility_public(self):
        """Templates are shared content; visibility defaults to PUBLIC like FormTemplate."""
        tt = TaskTemplate(uid="ttpl_vis", title="t")
        assert tt.visibility == Visibility.PUBLIC

    def test_offset_fields_carry_relative_offset(self):
        tt = TaskTemplate(
            uid="ttpl_off",
            title="t",
            due_offset=RelativeOffset(days=7),
            scheduled_offset=RelativeOffset(days=2, hours=10),
            recurrence_end_offset=RelativeOffset(days=30),
        )
        assert tt.due_offset == RelativeOffset(days=7)
        assert tt.scheduled_offset == RelativeOffset(days=2, hours=10)
        assert tt.recurrence_end_offset == RelativeOffset(days=30)

    def test_cross_template_refs(self):
        tt = TaskTemplate(
            uid="ttpl_xref",
            title="t",
            contributes_to_goal_template_uid="gtpl_x",
            reinforces_habit_template_uid="htpl_y",
            scheduled_event_template_uid="etpl_z",
            parent_template_uid="ttpl_parent",
        )
        assert tt.contributes_to_goal_template_uid == "gtpl_x"
        assert tt.reinforces_habit_template_uid == "htpl_y"
        assert tt.scheduled_event_template_uid == "etpl_z"
        assert tt.parent_template_uid == "ttpl_parent"

    def test_frozen_immutability(self):
        tt = TaskTemplate(uid="ttpl_im", title="t")
        try:
            tt.title = "changed"  # type: ignore[misc]
        except Exception as exc:
            assert "frozen" in str(exc).lower() or "cannot assign" in str(exc).lower()
        else:
            raise AssertionError("Frozen dataclass should reject attribute assignment")


class TestTaskTemplateConversion:
    """A TaskTemplate stored by the mapper and read back."""

    def test_mapper_roundtrip_preserves_fields(self):
        tt = TaskTemplate(
            uid="ttpl_rt1",
            title="t",
            due_offset=RelativeOffset(days=7),
            duration_minutes=30,
            contributes_to_goal_template_uid="gtpl_x",
            knowledge_mastery_check=True,
            project="prj-1",
        )
        rt = from_neo4j_node(to_neo4j_node(tt, TaskTemplate), TaskTemplate)
        assert rt.entity_type is EntityType.TASK_TEMPLATE
        assert rt.due_offset == RelativeOffset(days=7)
        assert rt.duration_minutes == 30
        assert rt.contributes_to_goal_template_uid == "gtpl_x"
        assert rt.knowledge_mastery_check is True
        assert rt.project == "prj-1"

    def test_mapper_roundtrip_preserves_offset_fields(self):
        original = TaskTemplate(
            uid="ttpl_rt",
            title="t",
            due_offset=RelativeOffset(days=7),
            scheduled_offset=RelativeOffset(days=1, hours=12),
            recurrence_end_offset=RelativeOffset(days=30),
        )
        roundtripped = from_neo4j_node(to_neo4j_node(original, TaskTemplate), TaskTemplate)
        assert roundtripped.due_offset == original.due_offset
        assert roundtripped.scheduled_offset == original.scheduled_offset
        assert roundtripped.recurrence_end_offset == original.recurrence_end_offset


class TestTaskTemplateStorage:
    """The stored form of an offset."""

    def test_an_offset_is_stored_as_json_text(self):
        data = to_neo4j_node(
            TaskTemplate(uid="ttpl_ser", title="t", due_offset=RelativeOffset(days=7)),
            TaskTemplate,
        )
        assert data["uid"] == "ttpl_ser"
        assert isinstance(data["due_offset"], str)
        assert json.loads(data["due_offset"]) == {"days": 7, "hours": 0, "minutes": 0}
        # Untouched offset fields are stored as None
        assert data["scheduled_offset"] is None
        assert data["recurrence_end_offset"] is None

    def test_a_stored_offset_reads_as_its_relative_offset(self):
        data = {
            "uid": "ttpl_de",
            "title": "t",
            "due_offset": json.dumps({"days": 7, "hours": 0, "minutes": 0}),
            "scheduled_offset": None,
            "recurrence_end_offset": None,
            **STAMPS,
        }
        read = from_neo4j_node(data, TaskTemplate)
        assert read.due_offset == RelativeOffset(days=7)
        assert read.scheduled_offset is None
        assert read.recurrence_end_offset is None

    def test_offset_text_that_is_not_json_is_refused(self):
        data = {"uid": "ttpl_bad", "title": "t", "due_offset": "not json", **STAMPS}
        with pytest.raises(UnreadableStoredValueError, match="due_offset"):
            from_neo4j_node(data, TaskTemplate)


class TestTaskTemplateEntityTypeTraits:
    """EntityType-level traits for TASK_TEMPLATE (Phase 1 wiring)."""

    def test_template_is_shared(self):
        assert not EntityType.TASK_TEMPLATE.requires_user_uid()

    def test_template_default_status_is_draft(self):
        assert EntityType.TASK_TEMPLATE.default_status() == EntityStatus.DRAFT

    def test_from_string(self):
        assert EntityType.from_string("task_template") == EntityType.TASK_TEMPLATE
