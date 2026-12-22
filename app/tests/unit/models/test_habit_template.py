"""Tests for the HabitTemplate domain model and how the mapper stores it."""

from __future__ import annotations

import json

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.habit_enums import HabitCategory, HabitDifficulty, HabitPolarity
from core.models.enums.metadata_enums import Visibility
from core.models.templates import RelativeOffset
from core.models.templates.habit_template import HabitTemplate
from tests.helpers.stored_node import STAMPS


class TestHabitTemplateConstruction:
    def test_basic_construction(self):
        ht = HabitTemplate(uid="htpl_basic", title="Daily review")
        assert ht.entity_type == EntityType.HABIT_TEMPLATE
        assert ht.recurrence_end_offset is None
        assert ht.is_identity_habit is False

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            HabitTemplate(uid="htpl_force", title="x", entity_type=EntityType.HABIT)

    def test_default_status_is_draft(self):
        assert HabitTemplate(uid="htpl_s", title="t").status == EntityStatus.DRAFT

    def test_default_visibility_public(self):
        assert HabitTemplate(uid="htpl_v", title="t").visibility == Visibility.PUBLIC

    def test_classification_and_behavior_design(self):
        ht = HabitTemplate(
            uid="htpl_b",
            title="Read every day",
            polarity=HabitPolarity.BUILD,
            habit_category=HabitCategory.HEALTH,
            habit_difficulty=HabitDifficulty.EASY,
            cue="After breakfast",
            routine="Read 10 pages",
            reward="Coffee",
        )
        assert ht.polarity == HabitPolarity.BUILD
        assert ht.habit_category == HabitCategory.HEALTH
        assert ht.cue == "After breakfast"
        assert ht.routine == "Read 10 pages"
        assert ht.reward == "Coffee"

    def test_offset_field(self):
        ht = HabitTemplate(
            uid="htpl_off",
            title="t",
            recurrence_end_offset=RelativeOffset(days=60),
        )
        assert ht.recurrence_end_offset == RelativeOffset(days=60)


class TestHabitTemplateConversion:
    def test_mapper_roundtrip(self):
        original = HabitTemplate(
            uid="htpl_rt",
            title="t",
            polarity=HabitPolarity.BUILD,
            recurrence_end_offset=RelativeOffset(days=30),
            target_days_per_week=5,
            reminder_days=("mon", "wed", "fri"),
        )
        rt = from_neo4j_node(to_neo4j_node(original, HabitTemplate), HabitTemplate)
        assert rt.polarity == HabitPolarity.BUILD
        assert rt.recurrence_end_offset == RelativeOffset(days=30)
        assert rt.target_days_per_week == 5
        assert rt.reminder_days == ("mon", "wed", "fri")


class TestHabitTemplateStorage:
    def test_stored_offset_as_json(self):
        data = to_neo4j_node(
            HabitTemplate(
                uid="htpl_ser",
                title="t",
                recurrence_end_offset=RelativeOffset(days=14),
            ),
            HabitTemplate,
        )
        assert isinstance(data["recurrence_end_offset"], str)
        assert json.loads(data["recurrence_end_offset"])["days"] == 14

    def test_a_stored_node_offset_parses(self):
        read = from_neo4j_node(
            {
                "uid": "htpl_de",
                "title": "t",
                "recurrence_end_offset": json.dumps({"days": 7, "hours": 0, "minutes": 0}),
                **STAMPS,
            },
            HabitTemplate,
        )
        assert read.recurrence_end_offset == RelativeOffset(days=7)
