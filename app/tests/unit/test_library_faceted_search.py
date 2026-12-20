"""
Library ⇄ SearchRouter consolidation — faceted-path capability tests
=====================================================================

Unit coverage for the July 2026 /explore/library consolidation, which made
SearchRouter.faceted_search the single path for the library catalog and
closed four faceted-path gaps in the process:

1. Real sort — SearchSortOrder plumbed end-to-end (ORDER BY in
   ``faceted_search_raw``; field whitelisted, direction honored).
2. Tags facet — ``tags_contain`` ANY/ALL membership clause in the
   faceted Cypher; CSV ``tags`` param parsed at the form boundary.
3. Pagination — SKIP emission (single-domain) and global-window
   over-fetch + slice (multi-domain sweep).
4. Anonymous browse — PUBLIC-visibility domains take the rich
   graph-aware path without a user; OWNER_ONLY fails closed.
5. Tag vocabulary — ``SearchRouter.tag_frequencies`` Ku+PS aggregation
   (count-summed, most-used first) + the alphabetical ``list_tags`` shape
   derived from it, and the panel's visible/overflow chip split.
6. Route mapping — the library panel's form params onto SearchRequest, and
   the type and sort facets read against the panel's vocabularies.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import to_xml

from adapters.inbound.explore_ui import (
    LIBRARY_ENTITY_TYPES,
    _library_cards,
    _library_search_request,
    _read_library_sort,
    _read_library_type,
)
from core.models.enums import SearchVisibility
from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import LearningLevel
from core.models.search.filter_enums import SearchSortOrder
from core.models.search_request import SearchRequest
from core.models.task.task import Task
from core.models.type_hints import UserUID
from core.orchestrator.search_router import SearchRouter
from core.ports.query_types import FacetedRecord, SearchCard, SearchHit
from core.services.tasks.tasks_search_service import TasksSearchService
from core.utils.result_simplified import Result
from tests.helpers.faceted_capture import CapturedQuery, run_faceted
from tests.helpers.search_rows import search_hit
from ui.explore.cards import (
    LIBRARY_DEFAULT_SORT,
    LIBRARY_PAGE_SIZE,
    LIBRARY_SORT_CHOICES,
    VISIBLE_TAG_CHIPS,
    render_explore_search_panel,
)

# ============================================================================
# 1. SearchSortOrder mapping
# ============================================================================


class TestSearchSortOrder:
    @pytest.mark.parametrize(
        ("member", "field", "descending"),
        [
            (SearchSortOrder.RELEVANCE, None, True),
            (SearchSortOrder.CREATED_DESC, "created_at", True),
            (SearchSortOrder.CREATED_ASC, "created_at", False),
            (SearchSortOrder.UPDATED_DESC, "updated_at", True),
            (SearchSortOrder.TITLE_ASC, "title", False),
        ],
    )
    def test_field_and_direction(self, member, field, descending) -> None:
        assert member.get_sort_field() == field
        assert member.is_descending() is descending

    def test_from_string_falls_back_to_relevance(self) -> None:
        assert SearchSortOrder.from_string("title_asc") is SearchSortOrder.TITLE_ASC
        assert SearchSortOrder.from_string("bogus") is SearchSortOrder.RELEVANCE
        assert SearchSortOrder.from_string("") is SearchSortOrder.RELEVANCE
        assert SearchSortOrder.from_string(None) is SearchSortOrder.RELEVANCE


class TestFormParamBoundary:
    def test_sort_order_parsed(self) -> None:
        request = SearchRequest.from_form_params(query="x", sort_order="created_asc")
        assert request.get_sort_order() is SearchSortOrder.CREATED_ASC

    def test_tags_csv_parsed_and_trimmed(self) -> None:
        request = SearchRequest.from_form_params(query="x", tags="yoga, mind ,,anxiety")
        assert request.tags_contain == ["yoga", "mind", "anxiety"]
        assert request.has_tag_filter()

    def test_empty_tags_is_no_filter(self) -> None:
        request = SearchRequest.from_form_params(query="x", tags="")
        assert request.tags_contain is None
        assert not request.has_tag_filter()

    def test_get_sort_order_rehydrates_enum_values_string(self) -> None:
        # use_enum_values=True stores the raw string — the accessor re-wraps.
        request = SearchRequest(sort_order=SearchSortOrder.TITLE_ASC)
        assert request.get_sort_order() is SearchSortOrder.TITLE_ASC


# ============================================================================
# 2/3. faceted_search_raw Cypher composition
# ============================================================================


class TestFacetedSearchRawClauses:
    @pytest.mark.asyncio
    async def test_default_order_by_config_field_desc(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store)
        assert "ORDER BY datetime(entity.updated_at) DESC" in store["query"]
        assert "SKIP" not in store["query"]

    @pytest.mark.asyncio
    async def test_explicit_sort_overrides_direction_and_field(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store, order_by="title", order_desc=False)
        assert "ORDER BY entity.title ASC" in store["query"]

    @pytest.mark.asyncio
    async def test_offset_emits_skip_before_limit(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store, offset=24, limit=24)
        query = store["query"]
        assert "SKIP 24" in query
        assert query.index("SKIP 24") < query.index("LIMIT 24")

    @pytest.mark.asyncio
    async def test_tags_any_semantics(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store, tags_contain=["yoga", "mind"])
        assert "ANY(t IN $tags_contain WHERE t IN entity.tags)" in store["query"]
        assert store["params"]["tags_contain"] == ["yoga", "mind"]

    @pytest.mark.asyncio
    async def test_tags_all_semantics(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store, tags_contain=["yoga"], tags_match_all=True)
        assert "ALL(t IN $tags_contain WHERE t IN entity.tags)" in store["query"]

    @pytest.mark.asyncio
    async def test_malicious_sort_field_rejected_before_query(self) -> None:
        # validate_identifier raises; safe_backend_operation converts to a
        # failed Result. Either way the injection must never reach the driver.
        store: CapturedQuery = {}
        result = await run_faceted(store, order_by="title DESC; MATCH (n) DETACH DELETE n //")
        assert result.is_error
        assert "query" not in store  # never reached the driver

    @pytest.mark.asyncio
    async def test_empty_query_text_omits_text_clause(self) -> None:
        store: CapturedQuery = {}
        await run_faceted(store, query_text=None)
        assert "CONTAINS" not in store["query"]


# ============================================================================
# 4. Router gates — anonymous PUBLIC browse + empty-query sweep
# ============================================================================


def _graph_aware_service(
    records: list[SearchHit],
    visibility: SearchVisibility = SearchVisibility.PUBLIC,
) -> MagicMock:
    service = MagicMock()
    # Protocol isinstance uses getattr_static (Py 3.12+) — SupportsGraphAwareSearch
    # members must be REAL attributes on the mock, not lazily-created ones.
    service.graph_aware_faceted_search = AsyncMock(return_value=Result.ok(records))
    service.search_visibility = visibility
    return service


class TestAnonymousGates:
    @pytest.mark.asyncio
    async def test_anon_public_single_domain_takes_rich_path(self) -> None:
        ku = _graph_aware_service([search_hit("ku", "ku_1", "K")])
        router = SearchRouter(ku=ku, event_bus=None)

        result = await router.faceted_search(
            SearchRequest(entity_types=[EntityType.KU]), user_uid=None
        )

        assert result.is_ok
        assert [r.uid for r in result.value.results] == ["ku_1"]
        ku.graph_aware_faceted_search.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_anon_owner_only_domain_skipped_in_sweep(self) -> None:
        ku = _graph_aware_service([search_hit("ku", "ku_1", "K")])
        tasks = _graph_aware_service(
            [search_hit("task", "task_1", "T")],
            visibility=SearchVisibility.OWNER_ONLY,
        )
        router = SearchRouter(ku=ku, tasks=tasks, event_bus=None)

        results = (
            await router._faceted_sweep(SearchRequest(), None, [EntityType.KU, EntityType.TASK])
        ).rows

        assert [r.uid for r in results] == ["ku_1"]
        tasks.graph_aware_faceted_search.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_anon_owner_only_single_domain_never_reaches_its_graph_aware_search(
        self,
    ) -> None:
        """``_graph_aware_domain_search`` runs a domain for an anonymous caller only when it
        is PUBLIC, and answers any other with no rows.

        The domain double answers any caller with a row, so the router's own gate is the
        one thing between an anonymous caller and it here.
        """
        tasks = _graph_aware_service(
            [search_hit("task", "task_1", "T")],
            visibility=SearchVisibility.OWNER_ONLY,
        )
        router = SearchRouter(tasks=tasks, event_bus=None)

        anonymous = await router._graph_aware_domain_search(SearchRequest(), None, "tasks")

        assert anonymous.is_ok, anonymous
        assert anonymous.value.results == []
        tasks.graph_aware_faceted_search.assert_not_awaited()

        # Positive control: the same call with a user reaches the domain and its row.
        signed_in = await router._graph_aware_domain_search(SearchRequest(), "user_x", "tasks")
        assert signed_in.is_ok, signed_in
        assert [r.uid for r in signed_in.value.results] == ["task_1"]

    @pytest.mark.asyncio
    async def test_anon_faceted_search_of_an_owner_only_domain_is_refused_before_its_backend(
        self,
    ) -> None:
        """``graph_aware_faceted_search`` refuses an OWNER_ONLY domain with no user.

        The backend double answers any query with a row, so the service's own refusal is
        the one thing between an anonymous caller and it here.
        """
        backend = MagicMock()
        backend.faceted_search_raw = AsyncMock(
            return_value=Result.ok(
                [
                    FacetedRecord(
                        entity=Task(uid="task.someone-elses", title="T", user_uid="user_y"),
                        neighbours={},
                        row_facts=None,
                    )
                ]
            )
        )
        service = TasksSearchService(backend=backend)

        anonymous = await service.graph_aware_faceted_search(SearchRequest(), None)

        assert anonymous.is_error, anonymous
        assert anonymous.expect_error().details["field"] == "user_uid"
        backend.faceted_search_raw.assert_not_awaited()

        # Positive control: the same call with a user reaches the backend and its row.
        signed_in = await service.graph_aware_faceted_search(SearchRequest(), "user_x")
        assert signed_in.is_ok, signed_in
        assert [r.uid for r in signed_in.value] == ["task.someone-elses"]

    @pytest.mark.asyncio
    async def test_empty_query_multi_domain_routes_to_faceted_sweep(self) -> None:
        router = SearchRouter()
        router._faceted_sweep = AsyncMock(return_value=[])  # type: ignore[method-assign]
        router.search_domains = AsyncMock()  # type: ignore[method-assign]

        request = SearchRequest(entity_types=[EntityType.KU, EntityType.PATH_STEP])
        await router._cross_domain_search(request, user_uid=None)

        router._faceted_sweep.assert_awaited_once()
        router.search_domains.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_text_query_with_explicit_sort_routes_to_faceted_sweep(self) -> None:
        # The library's All-Types text search carries an explicit sort
        # (created_desc/title_asc). The scored text sweep ignores sort and
        # offset and caps at limit//6 minimal records per domain — an explicit
        # sort must force the faceted sweep (Codex, PR #669).
        router = SearchRouter()
        router._faceted_sweep = AsyncMock(return_value=[])  # type: ignore[method-assign]
        router.search_domains = AsyncMock()  # type: ignore[method-assign]

        request = SearchRequest(
            query_text="breath",
            entity_types=[EntityType.KU, EntityType.PATH_STEP],
            sort_order=SearchSortOrder.CREATED_DESC,
        )
        await router._cross_domain_search(request, user_uid=None)

        router._faceted_sweep.assert_awaited_once()
        router.search_domains.assert_not_awaited()


class TestSweepMergeAndPagination:
    @pytest.mark.asyncio
    async def test_explicit_sort_merges_across_domains(self) -> None:
        ku = _graph_aware_service(
            [
                search_hit("ku", "ku_b", "Banana"),
                search_hit("ku", "ku_z", "zebra"),
            ]
        )
        ps = _graph_aware_service([search_hit("path_step", "ps_a", "Apple")])
        router = SearchRouter(ku=ku, ps=ps, event_bus=None)

        request = SearchRequest(sort_order=SearchSortOrder.TITLE_ASC)
        results = (
            await router._faceted_sweep(request, "user_x", [EntityType.KU, EntityType.PATH_STEP])
        ).rows

        # Case-insensitive title merge across both domains
        assert [r.uid for r in results] == ["ps_a", "ku_b", "ku_z"]

    @pytest.mark.asyncio
    async def test_sweep_returns_the_domains_hits_whole(self) -> None:
        record = search_hit(
            "path_step",
            "ps_1",
            "Step",
            tags=("yoga",),
            learning_level=LearningLevel.BEGINNER,
            estimated_time_minutes=15,
        )
        ps = _graph_aware_service([record])
        router = SearchRouter(ps=ps, event_bus=None)

        results = (
            await router._faceted_sweep(SearchRequest(), "user_x", [EntityType.PATH_STEP])
        ).rows

        assert results == [record]

    @pytest.mark.asyncio
    async def test_offset_slices_merged_window(self) -> None:
        ku = _graph_aware_service([search_hit("ku", f"ku_{i}", f"T{i:02d}") for i in range(5)])
        router = SearchRouter(ku=ku, event_bus=None)

        request = SearchRequest(sort_order=SearchSortOrder.TITLE_ASC, limit=2, offset=2)
        results = (await router._faceted_sweep(request, "user_x", [EntityType.KU])).rows

        assert [r.uid for r in results] == ["ku_2", "ku_3"]
        # Domain call over-fetched the whole window from 0 (offset+limit, offset=0)
        window_request = ku.graph_aware_faceted_search.await_args.kwargs["request"]
        assert window_request.limit == 4
        assert window_request.offset == 0


# ============================================================================
# 5. Tag vocabulary aggregation
# ============================================================================


# What a domain's tag_frequencies returns: tag → occurrence count.
TagCounts = dict[str, int]


class _TagSearchSub:
    """Stand-in for a domain's SEARCH SUB-SERVICE, shaped like the real one.

    `SearchRouter._get_search_service` rejects a bare MagicMock on purpose: it
    requires `.search` to be a non-callable attribute holding the sub-service
    (a MagicMock's `.search` is itself callable, so it reads as a method). The
    tag vocabulary then narrows that sub-service to `SupportsTagVocabulary`, so
    the double must carry BOTH halves the router reads — the visibility
    declaration and the counts — or the fixture would pass while the real
    wiring could not.
    """

    def __init__(
        self,
        frequencies: TagCounts | Result[TagCounts],
        visibility: SearchVisibility = SearchVisibility.PUBLIC,
        ownership_property: str = "user_uid",
    ) -> None:
        self.search_visibility = visibility
        self.ownership_property = ownership_property
        self._frequencies = frequencies
        # Every scope this double was ASKED for, in order — the privacy
        # assertion reads this, not just the tags handed back.
        self.scopes_received: list[UserUID | None] = []

    async def search(
        self,
        query: str,
        limit: int = 50,
        user_uid: UserUID | None = None,
        # boundary: mirrors SupportsTextSearch.search verbatim, whose own
        # element type is the cross-domain union no static T can name.
    ) -> Result[list[Any]]:
        return Result.ok([])

    async def tag_frequencies(self, user_uid: UserUID | None = None) -> Result[TagCounts]:
        self.scopes_received.append(user_uid)
        if isinstance(self._frequencies, Result):
            return self._frequencies
        return Result.ok(self._frequencies)


class _TagDomain:
    """A domain facade double whose `.search` is the sub-service, not a method."""

    def __init__(
        self,
        frequencies: TagCounts | Result[TagCounts],
        visibility: SearchVisibility = SearchVisibility.PUBLIC,
        ownership_property: str = "user_uid",
    ) -> None:
        self.search = _TagSearchSub(frequencies, visibility, ownership_property)


class TestTagVocabulary:
    @pytest.mark.asyncio
    async def test_frequencies_sum_across_domains_most_used_first(self) -> None:
        ku = _TagDomain({"yoga": 2, "mind": 1})
        ps = _TagDomain({"yoga": 3, "attention": 1})
        router = SearchRouter(ku=ku, ps=ps)

        result = await router.tag_frequencies()

        assert result.is_ok
        assert result.value == [
            {"tag": "yoga", "count": 5},
            {"tag": "attention", "count": 1},
            {"tag": "mind", "count": 1},
        ]

    @pytest.mark.asyncio
    async def test_frequency_ties_break_alphabetically(self) -> None:
        ku = _TagDomain({"zen": 1, "action": 1})
        ps = _TagDomain({})
        router = SearchRouter(ku=ku, ps=ps)

        result = await router.tag_frequencies()

        assert [item["tag"] for item in result.value] == ["action", "zen"]

    @pytest.mark.asyncio
    async def test_list_tags_derives_alphabetical_unique(self) -> None:
        ku = _TagDomain({"yoga": 2, "mind": 1})
        ps = _TagDomain({"yoga": 9, "attention": 1})
        router = SearchRouter(ku=ku, ps=ps)

        result = await router.list_tags()

        assert result.is_ok
        assert result.value == ["attention", "mind", "yoga"]

    @pytest.mark.asyncio
    async def test_fails_soft_per_domain(self) -> None:
        ku = _TagDomain(Result.fail(MagicMock(is_error=True)))
        ps = _TagDomain({"attention": 1})
        router = SearchRouter(ku=ku, ps=ps)

        result = await router.list_tags()

        assert result.is_ok
        assert result.value == ["attention"]


class TestSearchPanelTagChips:
    """Visible/overflow split of the frequency-ranked chip row."""

    def _tags(self, n: int) -> list[str]:
        return [f"tag{i:03d}" for i in range(n)]

    def test_few_tags_render_without_expander(self) -> None:
        html = to_xml(render_explore_search_panel(self._tags(5)))
        assert html.count("#tag0") == 5
        assert "showAllTags" not in html

    def test_overflow_tags_are_cloaked_behind_expander(self) -> None:
        html = to_xml(render_explore_search_panel(self._tags(VISIBLE_TAG_CHIPS + 6)))
        # Every tag renders (full vocabulary reachable), overflow x-cloaked.
        assert html.count("setTag(") == VISIBLE_TAG_CHIPS + 6
        assert html.count("x-cloak") == 6
        assert "'+6 more'" in html
        # Collapsed by default when no active tag is hidden.
        assert "{ showAllTags: false }" in html

    def test_active_tag_in_overflow_starts_expanded(self) -> None:
        tags = self._tags(VISIBLE_TAG_CHIPS + 2)
        html = to_xml(render_explore_search_panel(tags, active_tag=tags[-1]))
        assert "{ showAllTags: true }" in html


# ============================================================================
# 6. Library route param mapping + card assembly
# ============================================================================


class TestReadLibraryType:
    """The type facet names a catalog type or none; any other word is refused."""

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_blank_is_no_choice(self, blank: str) -> None:
        read = _read_library_type(blank)
        assert read.is_ok
        assert read.value is None

    @pytest.mark.parametrize(
        ("word", "entity_type"),
        [
            ("ku", EntityType.KU),
            ("ps", EntityType.PATH_STEP),
            ("path_step", EntityType.PATH_STEP),
            ("Path-Step", EntityType.PATH_STEP),
            ("knowledge", EntityType.KU),
        ],
    )
    def test_a_word_naming_a_catalog_type_reads_as_its_canonical_member(
        self, word: str, entity_type: EntityType
    ) -> None:
        read = _read_library_type(word)
        assert read.is_ok
        assert read.value is entity_type

    @pytest.mark.parametrize(
        "entity_type", [member for member in EntityType if member not in LIBRARY_ENTITY_TYPES]
    )
    def test_every_other_entity_type_is_refused(self, entity_type: EntityType) -> None:
        read = _read_library_type(entity_type.value)
        assert read.is_error
        assert read.expect_error().details["field"] == "type"

    @pytest.mark.parametrize("word", ["ex", "nonsense", "lp"])
    def test_a_word_naming_no_catalog_type_is_refused(self, word: str) -> None:
        assert _read_library_type(word).is_error


class TestReadLibrarySort:
    """The sort facet names one of the panel's sorts or none; any other word is refused."""

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_blank_is_the_browse_default(self, blank: str) -> None:
        read = _read_library_sort(blank)
        assert read.is_ok
        assert read.value is SearchSortOrder(LIBRARY_DEFAULT_SORT)

    @pytest.mark.parametrize("value", [value for value, _ in LIBRARY_SORT_CHOICES])
    def test_every_offered_sort_reads_as_its_member(self, value: str) -> None:
        read = _read_library_sort(value)
        assert read.is_ok
        assert read.value is SearchSortOrder(value)

    @pytest.mark.parametrize(
        "member",
        [
            member
            for member in SearchSortOrder
            if member.value not in {value for value, _ in LIBRARY_SORT_CHOICES}
        ],
    )
    def test_every_other_sort_order_is_refused(self, member: SearchSortOrder) -> None:
        # RELEVANCE among them: for an All-Types text query it drops into the
        # router's non-pageable scored sweep and starves the card grid.
        read = _read_library_sort(member.value)
        assert read.is_error
        assert read.expect_error().details == {"field": "sort", "value": member.value}

    def test_relevance_is_among_the_refused(self) -> None:
        assert _read_library_sort(SearchSortOrder.RELEVANCE.value).is_error

    @pytest.mark.parametrize("word", ["bogus", "CREATED_DESC", " created_desc", "newest"])
    def test_a_word_naming_no_offered_sort_is_refused(self, word: str) -> None:
        error = _read_library_sort(word).expect_error()
        assert error.message == "sort must be one of: " + ", ".join(
            value for value, _ in LIBRARY_SORT_CHOICES
        )


class TestLibrarySearchRequest:
    def test_all_types_browse_defaults(self) -> None:
        request = _library_search_request("", None, "", SearchSortOrder.CREATED_DESC, 0)
        assert request.query_text is None
        assert request.entity_types == [member.value for member in LIBRARY_ENTITY_TYPES]
        assert request.tags_contain is None
        assert request.learning_level is None
        assert request.get_sort_order() is SearchSortOrder.CREATED_DESC
        assert request.limit == LIBRARY_PAGE_SIZE
        assert request.offset == 0

    def test_one_type_narrows_to_its_canonical_value(self) -> None:
        request = _library_search_request(
            "", EntityType.PATH_STEP, "", SearchSortOrder.CREATED_DESC, 0
        )
        assert request.entity_types == [EntityType.PATH_STEP.value]

    def test_tag_and_title_sort_and_offset(self) -> None:
        request = _library_search_request(
            "breath", EntityType.KU, "yoga", SearchSortOrder.TITLE_ASC, 24
        )
        assert request.query_text == "breath"
        assert request.tags_contain == ["yoga"]
        assert request.get_sort_order() is SearchSortOrder.TITLE_ASC
        assert request.offset == 24

    def test_a_level_narrows_to_its_value(self) -> None:
        request = _library_search_request(
            "", None, "", SearchSortOrder.CREATED_DESC, 0, learning_level=LearningLevel.ADVANCED
        )
        assert request.learning_level == LearningLevel.ADVANCED.value


class TestLibraryCards:
    def _records(self, n: int) -> list[SearchHit | SearchCard]:
        return [search_hit("ku", f"ku_{i}", f"K{i}") for i in range(n)]

    def test_full_page_appends_load_more_sentinel(self) -> None:
        cards = _library_cards(self._records(LIBRARY_PAGE_SIZE), set(), {}, 0, failed_domains=[])
        assert len(cards) == LIBRARY_PAGE_SIZE + 1  # cards + sentinel
        assert "Load more" in to_xml(cards[-1])

    def test_short_page_has_no_sentinel(self) -> None:
        cards = _library_cards(self._records(3), set(), {}, 0, failed_domains=[])
        assert len(cards) == 3

    def test_a_full_page_that_names_a_failed_kind_has_the_notice_and_no_sentinel(self) -> None:
        """A page missing a kind is not the head of the whole list: no Load more (the
        control above draws one for the same full page)."""
        cards = _library_cards(
            self._records(LIBRARY_PAGE_SIZE), set(), {}, 0, failed_domains=["path_step"]
        )
        xml = "".join(to_xml(card) for card in cards)
        assert len(cards) == LIBRARY_PAGE_SIZE + 1  # notice + cards
        assert 'id="library-unsearched"' in to_xml(cards[0])
        assert "Path steps could not be searched just now." in to_xml(cards[0])
        assert "Load more" not in xml


# ============================================================================
# 5b. Tag vocabulary — scope widening and per-domain ownership (PR-4b)
# ============================================================================


class TestTagVocabularyScope:
    """`tags` is an Entity base field, so the vocabulary follows the SURFACE's
    result set — not the curriculum catalog. Ownership is enforced per domain
    and fails CLOSED: an OWNER_ONLY domain is skipped rather than counted
    unscoped, because an unscoped count lists every user's tag names.

    The negative control is `TestTagVocabulary` above: the default scope must
    stay curriculum-only and unscoped, because /explore/library is anonymous.
    """

    @staticmethod
    def _router() -> tuple[SearchRouter, _TagDomain, _TagDomain]:
        ku = _TagDomain({"breath": 4}, SearchVisibility.PUBLIC)
        tasks = _TagDomain({"errand": 2}, SearchVisibility.OWNER_ONLY)
        return SearchRouter(ku=ku, tasks=tasks), ku, tasks

    @pytest.mark.asyncio
    async def test_activity_tags_join_the_vocabulary_at_page_scope(self) -> None:
        router, _ku, _tasks = self._router()

        result = await router.list_tags((EntityType.KU, EntityType.TASK), "user_alice")

        assert result.value == ["breath", "errand"]

    @pytest.mark.asyncio
    async def test_owner_only_domain_is_skipped_without_a_user(self) -> None:
        # Fail CLOSED. Counting it unscoped would hand every caller the whole
        # tenant's tag names, which is a leak, not a wider vocabulary.
        router, _ku, tasks = self._router()

        result = await router.list_tags((EntityType.KU, EntityType.TASK))

        assert result.value == ["breath"]
        assert tasks.search.scopes_received == []

    @pytest.mark.asyncio
    async def test_each_domain_is_asked_at_its_own_declared_scope(self) -> None:
        # THE privacy assertion: PUBLIC curriculum is counted corpus-wide
        # (None), the OWNER_ONLY domain for the caller ALONE. Asserting the
        # returned tags alone would pass even if the activity domain had been
        # queried unscoped and merely happened to hold one user's data.
        router, ku, tasks = self._router()

        await router.list_tags((EntityType.KU, EntityType.TASK), "user_alice")

        assert ku.search.scopes_received == [None]
        assert tasks.search.scopes_received == ["user_alice"]

    @pytest.mark.asyncio
    async def test_a_domain_scoping_another_property_is_refused(self) -> None:
        # The vocabulary query scopes on `user_uid` specifically. A domain that
        # declares a different ownership property (Group: `owner_uid`, ADR-086)
        # would be filtered on a property it does not write — returning its
        # tags for nobody, silently. Refuse rather than guess.
        odd = _TagDomain({"secret": 1}, SearchVisibility.OWNER_ONLY, "owner_uid")
        router = SearchRouter(ku=_TagDomain({"breath": 1}), tasks=odd)

        result = await router.list_tags((EntityType.KU, EntityType.TASK), "user_alice")

        assert result.value == ["breath"]
        assert odd.search.scopes_received == []

    @pytest.mark.asyncio
    async def test_the_library_default_never_reaches_an_activity_domain(self) -> None:
        # /explore/library is ANONYMOUS. The default scope must stay the
        # curriculum pair, asked corpus-wide, with no user in play.
        router, ku, tasks = self._router()

        await router.list_tags()

        assert ku.search.scopes_received == [None]
        assert tasks.search.scopes_received == []
