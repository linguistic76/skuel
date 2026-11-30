"""PsSearchService's DomainConfig: what PathStep text search reads, and no enrichment.

A PathStep search result carries no ``_graph_context``: the config sets no
``graph_enrichment_patterns`` (the census of which configs do is
``tests/unit/services/test_graph_enrichment_census.py``).
"""

from core.services.ps.ps_search_service import PsSearchService


class TestPsSearchConfig:
    def test_config_has_correct_search_fields(self):
        """Verify PsSearchService has correct search fields."""
        config = PsSearchService._config
        assert "title" in config.search_fields
        assert "intent" in config.search_fields
        assert "description" in config.search_fields

    def test_config_sets_no_enrichment_patterns(self):
        assert PsSearchService._config.graph_enrichment_patterns == ()
