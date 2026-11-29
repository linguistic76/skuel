"""
Test KU Semantic Service
=========================

Tests for the PsSemanticService focused sub-service.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from core.infrastructure.relationships.semantic_relationships import (
    SemanticRelationshipType,
)
from core.models.curriculum_dto import CurriculumDTO
from core.models.enums import Domain, EntityType
from core.services.ps.ps_semantic_service import PsSemanticService
from core.utils.result_simplified import Result


def make_ku_dto(uid="ku.test.1", title="Test Title", domain="tech"):
    """Helper to create complete CurriculumDTO for tests."""
    return CurriculumDTO(
        uid=uid,
        entity_type=EntityType.KU,
        title=title,
        domain=Domain(domain),
        quality_score=0.0,
        complexity="medium",
        semantic_links=[],
        tags=[],
        metadata={},
    )


class TestKuSemanticServiceInitialization:
    """Test PsSemanticService initialization."""

    def test_initialization_with_all_dependencies(self):
        """Test successful initialization with all dependencies."""
        repo = MagicMock()
        intelligence = MagicMock()

        service = PsSemanticService(repo=repo, intelligence=intelligence)

        assert service.repo == repo
        assert service.intelligence == intelligence

    def test_initialization_without_optional_intelligence(self):
        """Test initialization works without optional intelligence service."""
        repo = MagicMock()

        service = PsSemanticService(repo=repo)

        assert service.repo == repo
        assert service.intelligence is None

    def test_initialization_fails_without_repo(self):
        """Test that initialization fails without required repo."""
        with pytest.raises(ValueError, match="repository is required"):
            PsSemanticService(repo=None)


class TestSemanticNeighborhood:
    """Test semantic neighborhood operations."""

    @pytest.fixture
    def service(self) -> PsSemanticService:
        """Create service with mocked dependencies."""
        repo = MagicMock()
        return PsSemanticService(repo=repo)

    @pytest.mark.asyncio
    async def test_get_semantic_neighborhood_unit_not_found(self, service):
        """Test get_semantic_neighborhood when unit doesn't exist."""
        service.repo.get = AsyncMock(return_value=Result.fail(MagicMock()))

        result = await service.get_semantic_neighborhood("ku.nonexistent")

        assert not result.is_ok

    @pytest.mark.asyncio
    async def test_get_semantic_neighborhood_success(self, service):
        """Test successful semantic neighborhood retrieval."""
        # Mock source unit
        service.repo.get = AsyncMock(
            side_effect=lambda uid: Result.ok(make_ku_dto(uid, f"Unit {uid}"))
        )

        # The row the neighbourhood statement returns (build_semantic_context): the center
        # and its neighbours, each with the depth it was reached at.
        service.repo.query_semantic_neighborhood = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "center_uid": "ku.test.1",
                        "semantic_context": [
                            {
                                "uid": "ku.neighbor.2",
                                "title": "Neighbor 2",
                                "depth": 2,
                                "avg_confidence": 0.85,
                                "relationship_types": ["RELATED_TO", "RELATED_TO"],
                                "readings": [
                                    ["learn:builds_mental_model"],
                                    ["learn:builds_mental_model"],
                                ],
                            },
                            {
                                "uid": "ku.neighbor.1",
                                "title": "Neighbor 1",
                                "depth": 1,
                                "avg_confidence": 0.9,
                                "relationship_types": ["REQUIRES_KNOWLEDGE"],
                                "readings": [["learn:requires_theoretical_understanding"]],
                            },
                        ],
                    }
                ]
            )
        )

        # Specify semantic types to avoid None issue
        semantic_types = [
            SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
            SemanticRelationshipType.BUILDS_MENTAL_MODEL,
        ]

        result = await service.get_semantic_neighborhood(
            "ku.test.1", depth=2, semantic_types=semantic_types, min_confidence=0.7
        )

        assert result.is_ok
        neighborhood = result.value
        assert neighborhood["central_uid"] == "ku.test.1"
        assert neighborhood["depth"] == 2
        assert neighborhood["total_neighbors"] == 2
        assert neighborhood["total_relationships"] == 2
        # Nearest first, each neighbour once.
        assert [n["uid"] for n in neighborhood["neighbors"]] == ["ku.neighbor.1", "ku.neighbor.2"]
        assert neighborhood["relationships"][0] == {
            "uid": "ku.neighbor.1",
            "depth": 1,
            "confidence": 0.9,
            "relationship_types": ["REQUIRES_KNOWLEDGE"],
            "readings": [["learn:requires_theoretical_understanding"]],
        }

    @pytest.mark.asyncio
    async def test_get_semantic_neighborhood_with_type_filter(self, service):
        """Test neighborhood retrieval with semantic type filtering."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        # Wrap in Result.ok() - service expects Result[list]
        service.repo.query_semantic_neighborhood = AsyncMock(return_value=Result.ok([]))

        semantic_types = [
            SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
            SemanticRelationshipType.BUILDS_MENTAL_MODEL,
        ]

        result = await service.get_semantic_neighborhood(
            "ku.test.1", depth=3, semantic_types=semantic_types
        )

        assert result.is_ok
        assert result.value["semantic_types_used"] == [st.value for st in semantic_types]


class TestRelationshipManagement:
    """Test semantic relationship management operations."""

    @pytest.fixture
    def service(self) -> PsSemanticService:
        """Create service with mocked dependencies."""
        repo = MagicMock()
        return PsSemanticService(repo=repo)

    @pytest.mark.asyncio
    async def test_get_relationships_by_type_outgoing(self, service):
        """Test getting outgoing relationships by type."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        service.repo.query_relationships_by_type = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "target": {"uid": "ku.target.1", "title": "Target 1"},
                        "r": {"confidence": 0.9, "strength": 0.8, "notes": "Test"},
                        "subject_uid": "ku.test.1",
                        "object_uid": "ku.target.1",
                    }
                ]
            )
        )

        result = await service.get_relationships_by_type(
            uid="ku.test.1",
            predicate=SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
            direction="outgoing",
        )

        assert result.is_ok
        assert len(result.value) == 1
        assert result.value[0]["object_uid"] == "ku.target.1"

    @pytest.mark.asyncio
    async def test_get_relationships_by_type_incoming(self, service):
        """Test getting incoming relationships by type."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        service.repo.query_relationships_by_type = AsyncMock(return_value=Result.ok([]))

        result = await service.get_relationships_by_type(
            uid="ku.test.1",
            predicate=SemanticRelationshipType.PROVIDES_FOUNDATION_FOR,
            direction="incoming",
        )

        assert result.is_ok
        assert len(result.value) == 0


class TestRelationshipDiscovery:
    """Test relationship discovery and inference operations."""

    @pytest.fixture
    def service(self) -> PsSemanticService:
        """Create service with mocked dependencies."""
        repo = MagicMock()
        return PsSemanticService(repo=repo)

    @pytest.mark.asyncio
    async def test_discover_semantic_bridges_success(self, service):
        """Test successful cross-domain bridge discovery."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        service.repo.discover_semantic_bridges = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "target": {
                            "uid": "ku.bridge.1",
                            "title": "Bridge Target",
                            "domain": "business",
                        },
                        "bridge_type": "SHARES_PRINCIPLE_WITH",
                        "shared_concept": "ku.concept.1",
                        "combined_confidence": 1.6,
                    }
                ]
            )
        )

        result = await service.discover_semantic_bridges(uid="ku.test.1", max_results=10)

        assert result.is_ok
        assert len(result.value) == 1
        bridge = result.value[0]
        assert bridge["target_uid"] == "ku.bridge.1"
        assert bridge["target_domain"] == "business"
        assert bridge["transferability"] == 0.8  # 1.6 / 2.0

    @pytest.mark.asyncio
    async def test_discover_semantic_bridges_with_domain_filter(self, service):
        """Test bridge discovery with target domain filter."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        service.repo.discover_semantic_bridges = AsyncMock(return_value=Result.ok([]))

        result = await service.discover_semantic_bridges(
            uid="ku.test.1", target_domain="business", max_results=5
        )

        assert result.is_ok
        # Verify backend was called with domain parameter
        service.repo.discover_semantic_bridges.assert_called_once_with("ku.test.1", "business", 5)

    @pytest.mark.asyncio
    async def test_infer_relationships_success(self, service):
        """Test successful relationship inference."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        service.repo.infer_transitive_relationships = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "target": {"uid": "ku.inferred.1", "title": "Inferred Target"},
                        "inferred_type": "REQUIRES_THEORETICAL_UNDERSTANDING",
                        "via_uid": "ku.intermediate.1",
                        "confidence": 0.81,  # 0.9 * 0.9
                    }
                ]
            )
        )

        result = await service.infer_relationships(
            uid="ku.test.1", max_inferences=10, min_confidence=0.7
        )

        assert result.is_ok
        assert len(result.value) == 1
        inference = result.value[0]
        assert inference["target_uid"] == "ku.inferred.1"
        assert inference["confidence"] == 0.81
        assert "Transitive relationship" in inference["reasoning"]

    @pytest.mark.asyncio
    async def test_infer_relationships_filters_by_confidence(self, service):
        """Test that inference respects minimum confidence threshold."""
        service.repo.get = AsyncMock(return_value=Result.ok(make_ku_dto("ku.test.1", "Test")))

        # Return inference with low confidence
        service.repo.infer_transitive_relationships = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "target": {"uid": "ku.low.1", "title": "Low Confidence"},
                        "inferred_type": "REQUIRES_THEORETICAL_UNDERSTANDING",
                        "via_uid": "ku.via.1",
                        "confidence": 0.5,  # Below min_confidence
                    }
                ]
            )
        )

        result = await service.infer_relationships(
            uid="ku.test.1", max_inferences=10, min_confidence=0.7
        )

        assert result.is_ok
        assert len(result.value) == 0  # Filtered out by confidence


class TestFacadeDelegation:
    """Test that PsService facade correctly delegates to semantic service."""

    def test_facade_has_semantic_methods(self):
        """Test that all semantic methods exist on PsService."""
        from core.services.ps_service import PsService

        # Verify all semantic methods exist on facade
        assert callable(getattr(PsService, "get_semantic_neighborhood", None))


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
