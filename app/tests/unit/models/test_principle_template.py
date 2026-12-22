"""Tests for the PrincipleTemplate domain model and how the mapper stores it."""

from __future__ import annotations

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.enums.principle_enums import (
    PrincipleCategory,
    PrincipleSource,
    PrincipleStrength,
)
from core.models.principle.principle_types import PrincipleExpression
from core.models.templates.principle_template import PrincipleTemplate
from tests.helpers.stored_node import STAMPS


class TestPrincipleTemplateConstruction:
    def test_basic_construction(self):
        pt = PrincipleTemplate(uid="ptpl_basic", title="Honesty")
        assert pt.entity_type == EntityType.PRINCIPLE_TEMPLATE
        assert pt.statement is None
        assert pt.expressions == ()

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            PrincipleTemplate(uid="ptpl_force", title="x", entity_type=EntityType.PRINCIPLE)

    def test_default_status_is_draft(self):
        assert PrincipleTemplate(uid="ptpl_s", title="t").status == EntityStatus.DRAFT

    def test_default_visibility_public(self):
        assert PrincipleTemplate(uid="ptpl_v", title="t").visibility == Visibility.PUBLIC

    def test_classification_and_philosophy(self):
        pt = PrincipleTemplate(
            uid="ptpl_p",
            title="Honesty",
            statement="Always speak truth",
            principle_category=PrincipleCategory.ETHICAL,
            principle_source=PrincipleSource.PHILOSOPHICAL,
            strength=PrincipleStrength.CORE,
            tradition="Stoicism",
            key_behaviors=("Speak plainly", "Don't deceive"),
        )
        assert pt.statement == "Always speak truth"
        assert pt.principle_category == PrincipleCategory.ETHICAL
        assert pt.strength == PrincipleStrength.CORE
        assert pt.key_behaviors == ("Speak plainly", "Don't deceive")

    def test_expressions(self):
        pt = PrincipleTemplate(
            uid="ptpl_e",
            title="Honesty",
            expressions=(
                PrincipleExpression(context="work", behavior="give direct feedback"),
                PrincipleExpression(context="family", behavior="don't hide difficult news"),
            ),
        )
        assert len(pt.expressions) == 2
        assert pt.expressions[0].context == "work"


class TestPrincipleTemplateConversion:
    def test_mapper_roundtrip(self):
        original = PrincipleTemplate(
            uid="ptpl_rt",
            title="Honesty",
            statement="Always speak truth",
            principle_category=PrincipleCategory.ETHICAL,
            potential_conflicts=("efficiency",),
            resolution_strategies=("favor truth over speed",),
        )
        rt = from_neo4j_node(to_neo4j_node(original, PrincipleTemplate), PrincipleTemplate)
        assert rt.statement == "Always speak truth"
        assert rt.principle_category == PrincipleCategory.ETHICAL
        assert rt.potential_conflicts == ("efficiency",)
        assert rt.resolution_strategies == ("favor truth over speed",)


class TestPrincipleTemplateStorage:
    def test_stored_basic(self):
        data = to_neo4j_node(
            PrincipleTemplate(
                uid="ptpl_ser",
                title="t",
                principle_category=PrincipleCategory.ETHICAL,
            ),
            PrincipleTemplate,
        )
        assert data["principle_category"] == PrincipleCategory.ETHICAL.value

    def test_a_stored_node_basic(self):
        read = from_neo4j_node(
            {
                "uid": "ptpl_de",
                "title": "t",
                "principle_category": "ethical",
                "key_behaviors": ["a", "b"],
                **STAMPS,
            },
            PrincipleTemplate,
        )
        assert read.principle_category == PrincipleCategory.ETHICAL
        assert read.key_behaviors == ("a", "b")
