"""
Resource Unit Tests
======================

Tests for Resource creation, field defaults, and how the mapper
stores and reads it.
"""

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.curriculum import Curriculum
from core.models.entity import Entity
from core.models.enums import Domain
from core.models.enums.entity_enums import EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.resource.resource import Resource


class TestResourceKuCreation:
    """Test Resource instantiation and defaults."""

    def test_basic_creation(self):
        """Resource can be created with minimal fields."""
        r = Resource(uid="ku_yoga-book_abc123", title="Yoga for Beginners")
        assert r.uid == "ku_yoga-book_abc123"
        assert r.title == "Yoga for Beginners"
        assert r.entity_type == EntityType.RESOURCE

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            Resource(uid="ku_test", title="Test", entity_type=EntityType.PATH_STEP)

    def test_resource_specific_fields_default_none(self):
        """All 7 resource-specific fields default to None."""
        r = Resource(uid="ku_test", title="Test")
        assert r.source_url is None
        assert r.author is None
        assert r.publisher is None
        assert r.publication_year is None
        assert r.isbn is None
        assert r.media_type is None
        assert r.resource_duration_minutes is None

    def test_resource_with_all_fields(self):
        """Resource preserves all 7 resource-specific field values."""
        r = Resource(
            uid="ku_meditations_abc123",
            title="Meditations",
            author="Marcus Aurelius",
            publisher="Penguin Classics",
            publication_year=180,
            isbn="978-0140449334",
            source_url="https://example.com/meditations",
            media_type="book",
            resource_duration_minutes=None,
        )
        assert r.author == "Marcus Aurelius"
        assert r.publisher == "Penguin Classics"
        assert r.publication_year == 180
        assert r.isbn == "978-0140449334"
        assert r.source_url == "https://example.com/meditations"
        assert r.media_type == "book"

    def test_visibility_defaults_public(self):
        """Resources default to PUBLIC visibility (shared type, Entity.__post_init__)."""
        r = Resource(uid="ku_test", title="Test")
        assert r.visibility == Visibility.PUBLIC

    def test_is_time_based_property(self):
        """is_time_based returns True when resource_duration_minutes is set."""
        r_no_time = Resource(uid="ku_book", title="A Book")
        assert r_no_time.is_time_based is False

        r_with_time = Resource(uid="ku_talk", title="A Talk", resource_duration_minutes=45)
        assert r_with_time.is_time_based is True


class TestResourceKuIsNotCurriculumKu:
    """Verify Resource is separate from Curriculum."""

    def test_resource_is_not_curriculum_instance(self):
        """Resource is NOT a Curriculum (different inheritance path)."""
        r = Resource(uid="ku_test", title="Test")
        assert not isinstance(r, Curriculum)

    def test_resource_is_kubase_instance(self):
        """Resource IS a Entity."""
        r = Resource(uid="ku_test", title="Test")
        assert isinstance(r, Entity)


class TestResourceStorage:
    """A Resource stored by the mapper and read back."""

    def test_full_round_trip(self):
        resource = Resource(
            uid="ku_film_abc123",
            title="Jiro Dreams of Sushi",
            domain=Domain.KNOWLEDGE,
            author="David Gelb",
            publisher="Magnolia Pictures",
            publication_year=2011,
            media_type="film",
            resource_duration_minutes=81,
            source_url="https://example.com/jiro",
            isbn="978-0805210316",
        )
        read = from_neo4j_node(to_neo4j_node(resource, Resource), Resource)

        assert read.entity_type is EntityType.RESOURCE
        assert read.domain is Domain.KNOWLEDGE
        assert read.author == "David Gelb"
        assert read.publisher == "Magnolia Pictures"
        assert read.publication_year == 2011
        assert read.media_type == "film"
        assert read.resource_duration_minutes == 81
        assert read.source_url == "https://example.com/jiro"
        assert read.isbn == "978-0805210316"


class TestResourceKuMethods:
    """Test resource-specific methods."""

    def test_explain_existence_with_author(self):
        """explain_existence includes author attribution."""
        r = Resource(uid="ku_test", title="The Alchemist", author="Paulo Coelho")
        explanation = r.explain_existence()
        assert "The Alchemist" in explanation
        assert "Paulo Coelho" in explanation

    def test_explain_existence_minimal(self):
        """explain_existence works with just title."""
        r = Resource(uid="ku_test", title="Anonymous Work")
        assert r.explain_existence() == "Anonymous Work"

    def test_get_summary_short(self):
        """get_summary returns full text when short."""
        r = Resource(uid="ku_test", title="Test", description="Short desc")
        assert r.get_summary() == "Short desc"

    def test_get_summary_truncates(self):
        """get_summary truncates long text."""
        long_text = "x" * 300
        r = Resource(uid="ku_test", title="Test", description=long_text)
        summary = r.get_summary(max_length=100)
        assert len(summary) == 100
        assert summary.endswith("...")
