"""
Explore UI Routes — Reading-First Discovery Surface
====================================================

Routes:
- GET  /explore                  — Reading-first index (reading plan, shell-first)
- GET  /explore/content          — HTMX fragment: reading plan content
- GET  /explore/read/{uid}       — KU reader (alias → /explore/ku/{uid})
- GET  /explore/graph            — Dedicated full-page learning graph
- GET  /explore/library          — Full catalog shell (bento card grid)
- GET  /explore/library/content  — HTMX fragment: bento card grid with search
- GET  /api/explore/search       — HTMX fragment: filtered card grid
- GET  /api/explore/graph        — Hub learning universe graph (Vis.js JSON)

Detail pages (/explore/ku/{uid}, /explore/ps/{uid}) and learning loop
fragments (/learning-loop/ps/*) are in learning_loop_routes.py.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from fasthtml.common import (
    FT,
    A,
    Div,
    P,
    Script,
)
from starlette.responses import JSONResponse, RedirectResponse, Response

from adapters.inbound.auth import is_authenticated, require_authenticated_user
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.route_factories import (
    parse_enum_param_strict,
    parse_int_param_strict,
    refuse_malformed,
)
from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.models.enums.learning_enums import LearningLevel
from core.models.search.filter_enums import SearchSortOrder
from core.models.search_request import SearchRequest
from core.ports.query_types import SearchCard, SearchHit
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from ui.layouts.base_page import HtmlDocument

if TYPE_CHECKING:
    from core.orchestrator.search_router import SearchRouter

from ui.explore.cards import (
    LIBRARY_DEFAULT_SORT,
    LIBRARY_PAGE_SIZE,
    LIBRARY_SORT_CHOICES,
    LIBRARY_SORT_VALUES,
    render_explore_card,
    render_explore_search_panel,
    render_explore_subtopic_inner,
    render_library_unsearched_notice,
    render_load_more,
    render_load_more_failed,
)
from ui.explore.graph import ExploreGraphView
from ui.explore.nav import render_explore_sidebar_page
from ui.explore.reading_plan import ExploreReadingView
from ui.layouts.base_page import BasePage
from ui.layouts.page_types import PageType
from ui.patterns.empty_state import EmptyState
from ui.patterns.loading import content_loading_placeholder
from ui.patterns.page_header import PageHeader
from ui.patterns.unsearched_notice import NOTHING_FOUND_IN_SEARCHED_KINDS

logger = get_logger("skuel.routes.explore")


def _read_library_sort(value: str) -> Result[SearchSortOrder]:
    """Read the library's ``sort`` word: one of the sorts the panel offers.

    Blank is ``LIBRARY_DEFAULT_SORT``, the sort the panel pre-selects. Any other word
    must be a value in ``LIBRARY_SORT_VALUES``; a word outside it — ``relevance``
    included, a real sort the panel does not offer, because for an All Types text
    query it bypasses the pageable faceted sweep and starves the card grid — is a
    validation error, which the door answers with a bare 400.
    """
    if not value.strip():
        return Result.ok(SearchSortOrder(LIBRARY_DEFAULT_SORT))
    if value not in LIBRARY_SORT_VALUES:
        return Result.fail(
            Errors.validation(
                "sort must be one of: " + ", ".join(choice for choice, _ in LIBRARY_SORT_CHOICES),
                field="sort",
                value=value,
            )
        )
    return Result.ok(SearchSortOrder(value))


# What /explore/library lists: the catalog's two types. The type facet narrows to
# one of them and nothing else (`_read_library_type`), so every row the library
# renders is a Ku or a PathStep — the two-way pill in `render_explore_card`
# (ui/explore/cards.py) holds for each one.
LIBRARY_ENTITY_TYPES: tuple[EntityType, ...] = (EntityType.KU, EntityType.PATH_STEP)


def _read_library_type(value: str) -> Result[EntityType | None]:
    """Read the library's ``type`` word: one of the catalog's types, or no choice.

    Blank is no choice — the whole catalog. Any other word resolves through
    ``EntityType.from_string`` (aliases are input-only: the panel mints the canonical
    ``ku`` and ``path_step``, and ``ps`` still reads) and must name a type in
    ``LIBRARY_ENTITY_TYPES``. A word naming any other type, or no type at all, is a
    validation error — the door answers it with a bare 400 rather than searching a
    domain the catalog does not carry.
    """
    if not value.strip():
        return Result.ok(None)
    entity_type = EntityType.from_string(value)
    if entity_type not in LIBRARY_ENTITY_TYPES:
        return Result.fail(
            Errors.validation(
                "type must be one of: "
                + ", ".join(catalog_type.value for catalog_type in LIBRARY_ENTITY_TYPES),
                field="type",
                value=value,
            )
        )
    return Result.ok(entity_type)


def _library_search_request(
    q: str,
    entity_type: EntityType | None,
    tag: str,
    sort_order: SearchSortOrder,
    offset: int,
    nous: str = "",
    nous_subtopic: str = "",
    learning_level: LearningLevel | None = None,
) -> SearchRequest:
    """Map the library panel's form params onto THE canonical SearchRequest.

    ``entity_type``, ``sort_order`` and ``learning_level`` are the type, sort and
    level facets as the door read them: ``entity_type`` ``None`` is the whole
    catalog (``LIBRARY_ENTITY_TYPES``), ``learning_level`` ``None`` every level. An
    active tag chip becomes an exact-match tags facet. NOUS topic / sub-topic and
    learning level are graph-derived curriculum facets that filter Ku/PathStep via
    array-membership (SearchRequest.to_property_filters).
    """
    entity_types: list[EntityType | NonEntityDomain] = (
        [entity_type] if entity_type else list(LIBRARY_ENTITY_TYPES)
    )
    return SearchRequest(
        query_text=q.strip() or None,
        entity_types=entity_types,
        tags_contain=[tag] if tag else None,
        nous=nous or None,
        nous_subtopic=nous_subtopic or None,
        learning_level=learning_level,
        sort_order=sort_order,
        limit=LIBRARY_PAGE_SIZE,
        offset=max(offset, 0),
    )


# What the library says when a search found nothing.
_NO_MATCH = "No results match your search."
# What the library says when its search could not run.
_UNAVAILABLE = "Search is unavailable right now. Please try again."


def _library_cards(
    records: Sequence[SearchHit | SearchCard],
    pinned_uids: set[str],
    learning_states: dict[str, str],
    offset: int,
    failed_domains: list[str],
) -> list[FT]:
    """Bare cards + Load-more sentinel for one library page.

    Bare (no grid wrapper) because every consumer swaps innerHTML into — or
    appends within — the ``#explore-grid`` container; a wrapped response would
    nest grid-in-grid. The sentinel is omitted on a short page (no next page),
    and on a page that names a failed kind: that page is not the head of the
    whole list (the merged window moved without the failed kind's rows), so a
    next page would skip or repeat cards. The notice at its head says why, and a
    reload is the remedy.
    """
    cards: list[FT] = [
        render_explore_card(
            record,
            learning_state=learning_states.get(record.uid, ""),
            is_pinned=record.uid in pinned_uids,
        )
        for record in records
    ]
    if failed_domains:
        return [render_library_unsearched_notice(failed_domains), *cards]
    if len(records) == LIBRARY_PAGE_SIZE:
        cards.append(render_load_more(offset + LIBRARY_PAGE_SIZE))
    return cards


# =============================================================================
# API factory
# =============================================================================


def create_explore_api_routes(
    rt: RouteDecorator,
    orchestrator: Any,
    search_router: SearchRouter | None,
) -> None:
    """Register /api/explore/* JSON + HTMX API routes."""
    if orchestrator is None:
        raise RuntimeError("ExploreOrchestrator is required — bootstrap misconfigured")
    if search_router is None:
        raise RuntimeError("SearchRouter is required — bootstrap misconfigured")

    @rt("/api/explore/search")
    async def explore_search(
        request: Request,
        q: str = "",
        type: str = "",
        tag: str = "",
        sort: str = "",
        nous: str = "",
        nous_subtopic: str = "",
        learning_level: str = "",
    ) -> FT | tuple[FT, ...] | Response:
        """One library page of bare cards (+ Load-more sentinel) for HTMX swap.

        ``offset`` is read from the query string. The Load-more sentinel mints it,
        so one that does not read (or is negative) is a bare 400. The panel's
        ``<select>`` options mint the other three words, and a word outside its
        vocabulary is a bare 400 before any search runs: ``type`` names a type in
        ``LIBRARY_ENTITY_TYPES`` (blank is the whole catalog; ``_read_library_type``),
        ``sort`` one of the sorts the panel offers (blank is ``LIBRARY_DEFAULT_SORT``;
        ``_read_library_sort``), ``learning_level`` a ``LearningLevel`` value (blank
        is every level).

        The catalog query runs through SearchRouter.faceted_search (One Path
        Forward) — Neo4j-side text/tag/type/nous/level filtering, sort, and
        pagination. Anonymous browse is supported (Ku/PS are PUBLIC-visibility
        domains), so the richer facets work for non-registered viewers too.

        A search that could not run answers "Search is unavailable right now.";
        one that could not search a kind names it at the head of its cards (with
        no Load more), and says "Nothing found in the kinds that could be
        searched." when the others found nothing. Page two and beyond answer
        either case with "More could not be loaded just now." and a Try again for
        the same offset, never an empty answer.
        """
        user_uid = require_authenticated_user(request) if is_authenticated(request) else None
        offset_read = parse_int_param_strict(
            request.query_params.get("offset"), "offset", 0, default=0
        )
        if offset_read.is_error:
            return refuse_malformed(offset_read.expect_error())
        offset = offset_read.value
        type_read = _read_library_type(type)
        if type_read.is_error:
            return refuse_malformed(type_read.expect_error())
        sort_read = _read_library_sort(sort)
        if sort_read.is_error:
            return refuse_malformed(sort_read.expect_error())
        level_read = parse_enum_param_strict(learning_level, "learning_level", LearningLevel)
        if level_read.is_error:
            return refuse_malformed(level_read.expect_error())

        search_request = _library_search_request(
            q,
            type_read.value,
            tag,
            sort_read.value,
            offset,
            nous,
            nous_subtopic,
            level_read.value,
        )
        result = await search_router.faceted_search(search_request, user_uid)
        if result.is_error:
            logger.error(f"Library search failed: {result.error}")
            return render_load_more_failed(offset) if offset > 0 else EmptyState(_UNAVAILABLE)

        records = result.value.results
        failed = result.value.failed_domains
        if offset > 0 and failed:
            return render_load_more_failed(offset)
        if not records:
            if offset > 0:
                # A whole next page that found nothing ends the pagination quietly.
                return Div()
            if failed:
                return (
                    render_library_unsearched_notice(failed),
                    EmptyState(NOTHING_FOUND_IN_SEARCHED_KINDS, cls="col-span-full"),
                )
            return EmptyState(_NO_MATCH)

        pinned_uids, learning_states = await orchestrator.load_card_decorations(user_uid)
        return tuple(_library_cards(records, pinned_uids, learning_states, offset, failed))

    @rt("/api/explore/subtopics")
    async def explore_subtopics(request: Request, nous: str = "") -> FT:
        """Sub-topic column scoped to the chosen NOUS topic (anonymous cascade).

        The library's public counterpart to the auth-gated /search/subtopics —
        no authentication, because the co-occurrence vocabulary is curriculum-
        wide (SearchRouter.nous_subtopic_map is unscoped). With no NOUS the
        control resets to its disabled "Choose a Nous first" state; a chosen
        topic yields only the sub-topics that CO-OCCUR with it on ≥1 entity.
        """
        if not nous:
            return render_explore_subtopic_inner([], nous_selected=False)

        subtopics: list[str] = []
        map_result = await search_router.nous_subtopic_map()
        if map_result.is_ok and map_result.value:
            subtopics = map_result.value.get(nous, [])

        return render_explore_subtopic_inner(subtopics)

    @rt("/api/explore/graph")
    async def explore_graph(request: Request) -> JSONResponse:
        """Return the user's learning universe as Vis.js {nodes, edges} JSON."""
        from starlette.responses import JSONResponse

        if not is_authenticated(request):
            return JSONResponse({"nodes": [], "edges": []})

        user_uid = require_authenticated_user(request)
        graph_data = await orchestrator.generate_learning_graph(user_uid)
        return JSONResponse(graph_data)

    logger.info(
        "Explore API routes registered: /api/explore/search, "
        "/api/explore/subtopics, /api/explore/graph"
    )


# =============================================================================
# UI factory
# =============================================================================


def create_explore_ui_routes(
    rt: RouteDecorator,
    orchestrator: Any,
    search_router: SearchRouter | None,
) -> None:
    """Create /explore discovery UI routes."""
    if orchestrator is None:
        raise RuntimeError("ExploreOrchestrator is required — bootstrap misconfigured")
    if search_router is None:
        raise RuntimeError("SearchRouter is required — bootstrap misconfigured")

    # -----------------------------------------------------------------
    # GET /explore — Reading-first shell (shell-first pattern)
    # -----------------------------------------------------------------

    @rt("/explore")
    def explore_index(request: Request) -> HtmlDocument:
        """Explore reading surface — shell renders immediately, plan loads via HTMX.

        exploreReading.js is loaded here (in the full-page shell, before Alpine's
        deferred bundle fires alpine:init) so the factory is registered when
        Alpine's MutationObserver initialises the swapped-in fragment.
        """
        content = Div(
            # No defer — must execute before Alpine's deferred bundle fires alpine:init
            Script(src="/static/js/explore-reading.js"),
            content_loading_placeholder("/explore/content", "explore-reading-content"),
        )
        return BasePage(
            content,
            title="Explore",
            page_type=PageType.CUSTOM,
            request=request,
            active_page="explore",
        )

    @rt("/explore/content")
    async def explore_reading_content(request: Request) -> FT:
        """HTMX fragment: reading plan content for /explore."""
        user_uid = require_authenticated_user(request) if is_authenticated(request) else None
        plan = await orchestrator.get_reading_plan(user_uid)
        return Div(
            ExploreReadingView(plan),
            id="explore-reading-content",
        )

    # -----------------------------------------------------------------
    # GET /explore/read/{uid} — KU reader alias
    # -----------------------------------------------------------------

    @rt("/explore/read/{uid}")
    def explore_read_ku(request: Request, uid: str) -> RedirectResponse:
        """KU reader — forwards to the Ku detail page."""
        return RedirectResponse(url=f"/explore/ku/{uid}", status_code=302)

    # -----------------------------------------------------------------
    # GET /explore/graph — Dedicated full-page learning graph
    # -----------------------------------------------------------------

    @rt("/explore/graph")
    def explore_graph_page(request: Request) -> HtmlDocument:
        """Full-page learning graph — the user's knowledge universe."""
        content = Div(
            Div(
                Div(
                    P(
                        "Your knowledge universe — every idea you're studying, every path in progress.",
                        cls="text-sm text-muted-foreground",
                    ),
                    Div(
                        A(
                            "← Reading",
                            href="/explore",
                            cls="text-sm text-muted-foreground hover:text-foreground transition-colors",
                        ),
                        A(
                            "Browse library →",
                            href="/explore/library",
                            cls="text-sm text-muted-foreground hover:text-foreground transition-colors",
                        ),
                        cls="flex items-center gap-6",
                    ),
                    cls="flex items-center justify-between mb-4",
                ),
                ExploreGraphView(mode="hub", height="calc(100vh - 220px)"),
                cls="w-full",
            ),
        )
        return BasePage(
            content,
            title="Learning Graph",
            request=request,
            active_page="explore",
        )

    # -----------------------------------------------------------------
    # GET /explore/library — Demoted bento-grid catalog
    # -----------------------------------------------------------------

    @rt("/explore/library")
    async def explore_library(request: Request, tag: str = "") -> HtmlDocument:
        """Full knowledge catalog — bento card grid with search."""
        user_uid = require_authenticated_user(request) if is_authenticated(request) else None
        sidebar_data = await orchestrator.get_sidebar_data(user_uid) if user_uid else None

        fragment_url = "/explore/library/content"
        if tag:
            fragment_url += f"?tag={tag}"

        content = Div(
            PageHeader("Library", subtitle="Explore all knowledge units and path steps"),
            content_loading_placeholder(fragment_url, "explore-library-content"),
        )
        return render_explore_sidebar_page(
            content=content,
            sidebar_data=sidebar_data,
            request=request,
        )

    @rt("/explore/library/content")
    async def explore_library_content(request: Request, tag: str = "") -> FT:
        """HTMX fragment: bento card grid with search panel.

        First page via SearchRouter.faceted_search (same path as
        /api/explore/search); the facet vocabularies (tags, NOUS topics,
        NOUS sub-topics) all come from the graph — never derived from the
        loaded page — and are unscoped, so anonymous viewers get the same
        facet bar. Tags are ranked most-used first so the visible chip row
        surfaces the densest facets instead of an alphabetical A-C slice.

        A first page that could not be searched says "Search is unavailable right
        now." ("No content yet" is a sound, empty catalog); one that could not
        search a kind names it at the head of its cards, with no Load more.
        """
        user_uid = require_authenticated_user(request) if is_authenticated(request) else None

        search_request = _library_search_request(
            "", None, tag, SearchSortOrder(LIBRARY_DEFAULT_SORT), 0
        )
        result = await search_router.faceted_search(search_request, user_uid)
        records: list[SearchHit | SearchCard] = []
        failed: list[str] = []
        if result.is_error:
            logger.error(f"Library content load failed: {result.error}")
        else:
            records = result.value.results
            failed = result.value.failed_domains

        tags_result = await search_router.tag_frequencies()
        all_tags = (
            [item["tag"] for item in tags_result.value]
            if tags_result.is_ok and tags_result.value
            else []
        )

        # NOUS topic vocabulary (graph-derived, unscoped) feeds the dropdown;
        # the sub-topic list is a render GATE only (empty → no cascade column).
        #
        # ⚠ Pre-existing asymmetry, named rather than inherited silently: the
        # TOPIC vocabulary is :Ku-only (`list_nous_topics` → KuService), while
        # the sub-topic vocabulary below is the merged :Ku + :PathStep one this
        # catalog carries. A topic authored only on PathSteps is therefore
        # missing from this dropdown today. Harmless while every authored topic
        # appears on some Ku; it predates the /search facet redesign (which
        # scoped /search's sub-topics to Ku, leaving this surface merged) and
        # is not what that arc set out to fix.
        topics_result = await orchestrator.list_nous_topics()
        nous_topics = topics_result.value if topics_result.is_ok and topics_result.value else []
        subtopics_result = await search_router.list_nous_subtopics()
        nous_subtopics = (
            subtopics_result.value if subtopics_result.is_ok and subtopics_result.value else []
        )

        pinned_uids, learning_states = await orchestrator.load_card_decorations(user_uid)
        cards = _library_cards(records, pinned_uids, learning_states, 0, failed)

        grid_cls = "grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4"
        if result.is_error:
            grid = EmptyState(_UNAVAILABLE, id="explore-grid")
        elif records:
            grid = Div(*cards, cls=grid_cls, id="explore-grid")
        elif failed:
            grid = Div(
                render_library_unsearched_notice(failed),
                EmptyState(NOTHING_FOUND_IN_SEARCHED_KINDS, cls="col-span-full"),
                cls=grid_cls,
                id="explore-grid",
            )
        else:
            grid = EmptyState(
                "No content yet",
                description="Ingest Ku or PathStep YAML files to populate this page.",
                id="explore-grid",
            )

        return Div(
            render_explore_search_panel(
                all_tags,
                nous_topics=nous_topics,
                nous_subtopics=nous_subtopics,
                active_tag=tag,
            ),
            grid,
            id="explore-library-content",
        )

    logger.info(
        "Explore UI routes registered: /explore, /explore/content, "
        "/explore/read/{uid}, /explore/graph, /explore/library, /explore/library/content"
    )


__all__ = ["create_explore_api_routes", "create_explore_ui_routes"]
