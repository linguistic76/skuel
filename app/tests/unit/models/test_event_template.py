"""Tests for the EventTemplate domain model and how the mapper stores it."""

from __future__ import annotations

import json
from datetime import time

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.templates import RelativeOffset
from core.models.templates.event_template import EventTemplate
from tests.helpers.stored_node import STAMPS


class TestEventTemplateConstruction:
    def test_basic_construction(self):
        et = EventTemplate(uid="etpl_basic", title="Weekly review")
        assert et.entity_type == EntityType.EVENT_TEMPLATE
        assert et.event_offset is None
        assert et.is_online is False
        assert et.is_milestone_event is False

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            EventTemplate(uid="etpl_force", title="x", entity_type=EntityType.EVENT)

    def test_default_status_for_event_template(self):
        # _TEMPLATE_STATUSES allows DRAFT; default is DRAFT (not SCHEDULED like Event)
        assert EventTemplate(uid="etpl_s", title="t").status == EntityStatus.DRAFT

    def test_default_visibility_public(self):
        assert EventTemplate(uid="etpl_v", title="t").visibility == Visibility.PUBLIC

    def test_offset_and_time_fields(self):
        et = EventTemplate(
            uid="etpl_off",
            title="t",
            event_offset=RelativeOffset(days=14),
            start_time=time(16, 0),
            end_time=time(17, 0),
            duration_minutes=60,
        )
        assert et.event_offset == RelativeOffset(days=14)
        assert et.start_time == time(16, 0)
        assert et.end_time == time(17, 0)

    def test_cross_template_refs(self):
        et = EventTemplate(
            uid="etpl_x",
            title="t",
            reinforces_habit_template_uid="htpl_x",
            milestone_celebration_for_goal_template_uid="gtpl_y",
        )
        assert et.reinforces_habit_template_uid == "htpl_x"
        assert et.milestone_celebration_for_goal_template_uid == "gtpl_y"


class TestEventTemplateConversion:
    def test_mapper_roundtrip(self):
        original = EventTemplate(
            uid="etpl_rt",
            title="t",
            event_offset=RelativeOffset(days=14),
            recurrence_end_offset=RelativeOffset(days=90),
            start_time=time(9, 30),
            location="Online",
            is_online=True,
        )
        rt = from_neo4j_node(to_neo4j_node(original, EventTemplate), EventTemplate)
        assert rt.event_offset == original.event_offset
        assert rt.recurrence_end_offset == original.recurrence_end_offset
        assert rt.start_time == time(9, 30)
        assert rt.is_online is True


class TestEventTemplateStorage:
    def test_stored_offsets_as_json(self):
        data = to_neo4j_node(
            EventTemplate(
                uid="etpl_ser",
                title="t",
                event_offset=RelativeOffset(days=14),
                recurrence_end_offset=RelativeOffset(days=60),
            ),
            EventTemplate,
        )
        assert json.loads(data["event_offset"])["days"] == 14
        assert json.loads(data["recurrence_end_offset"])["days"] == 60

    def test_a_stored_node_offsets_parse(self):
        read = from_neo4j_node(
            {
                "uid": "etpl_de",
                "title": "t",
                "event_offset": json.dumps({"days": 7, "hours": 0, "minutes": 0}),
                "recurrence_end_offset": None,
                "start_time": "09:30:00",
                **STAMPS,
            },
            EventTemplate,
        )
        assert read.event_offset == RelativeOffset(days=7)
        assert read.start_time == time(9, 30)
