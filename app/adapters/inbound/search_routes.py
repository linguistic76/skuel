"""
Search Routes — Configuration-Driven Registration
===================================================

FastHTML routes for the search page (query box + horizontal filter bar).

Security:
- All search routes require authentication (January 2026 hardening)
- No fallback to default user - search is user-scoped

Architecture:
    - UI Components: /ui/search/components.py
    - CSS: /static/css/search.css
    - JavaScript: `searchFilters` Alpine component in /static/js/skuel.js

Philosophy: "Users can handle complexity, but they need visual calm to process it."
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urlencode

# FT must be a RUNTIME import in route modules — @rt resolves handler
# annotations at registration time (#601: TYPE_CHECKING-only FT kills bootstrap).
from fasthtml.common import FT, HttpHeader
from starlette.responses import Response

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.route_factories import (
    DomainRouteConfig,
    parse_bool_param_strict,
    parse_int_param_strict,
    refuse_malformed,
    register_domain_routes,
    split_csv,
)
from core.config.intelligence_tier import IntelligenceTier
from core.models.enums.entity_enums import EntityType, NonKuDomain
from core.models.relationship_names import RelationshipName
from core.models.search_request import (
    REVISION_STATE_TO_DO,
    REVISION_STATE_TURNED_IN,
    SEARCH_LIMIT_MAX,
    SearchRequest,
)
from core.models.type_hints import UserUID
from core.orchestrator.search_router import CURRICULUM_FACET_DOMAINS
from core.services.intelligence_tier_service import get_user_intelligence_tier
from core.utils.result_simplified import Errors, Result
from ui.layouts.base_page import HtmlDocument
from ui.search.components import (
    ENTITY_TYPE_CHOICES,
    render_empty_search_prompt,
    render_nous_subtopic_inner,
    render_search_error,
    render_search_page_with_navbar,
    render_search_results,
)

if TYPE_CHECKING:
    from core.orchestrator.search_router import SearchRouter
    from services_bootstrap import Services

from core.utils.logging import get_logger

logger = get_logger("skuel.routes.search")


# ============================================================================
# /search RESULT SCOPE
# ============================================================================

# What `/search` searches with no Type chosen: the 6 Activity Domains + Ku —
# your lived activity, plus the knowledge behind it. Excluded deliberately:
# PATH_STEP and LEARNING_PATH (the /explore/library catalog carries Ku + PathStep
# with richer facets; LPs are navigated from /learning-paths, not searched), and
# EXERCISE / USER_ENTRY (learning output, whose home is the profile hub).
#
# The scope lives HERE, at the entry point, and not in SearchRouter's shared
# sweep default: /explore and /explore/library share `faceted_search` and must
# keep the merged Ku + PathStep catalog untouched.
#
# See: docs/roadmap/done/search-facet-redesign.md.
SEARCH_PAGE_ENTITY_TYPES: tuple[EntityType, ...] = (
    EntityType.TASK,
    EntityType.GOAL,
    EntityType.HABIT,
    EntityType.EVENT,
    EntityType.CHOICE,
    EntityType.PRINCIPLE,
    EntityType.KU,
)

# Kinds `/search` searches only when the Type names them, never with no Type:
# the revised exercises the reader may read (the ones they sent, or the ones
# addressed to them — OWNER_OR_ADDRESSEE). With nothing typed the Type lists
# them all. The search with no Type stays the seven kinds above: its scored
# text sweep would carry none of what a revision's card shows, and it would
# send one more statement on every keystroke for every reader.
SEARCH_PAGE_NAMED_ONLY: tuple[EntityType, ...] = (EntityType.REVISED_EXERCISE,)


# The facet vocabularies follow the result scope, or the facets lie: a NOUS
# sub-topic authored only on a PathStep is offerable here but unreachable, which
# is a facet option guaranteed to return zero — the same defect class as the
# Relevance label this redesign is careful about.
#
# DERIVED from the result scope above rather than restated, so the facet scope
# cannot drift from it: whichever curriculum domains `/search` returns are
# exactly the ones its vocabularies aggregate. Today that is Ku alone.
# `/explore/library` keeps the merged default, because its catalog carries both.
#
# See: docs/roadmap/done/search-facet-redesign.md — a facet's scope follows the domains it filters.
SEARCH_PAGE_FACET_DOMAINS: tuple[EntityType, ...] = tuple(
    entity_type
    for entity_type in CURRICULUM_FACET_DOMAINS
    if entity_type in SEARCH_PAGE_ENTITY_TYPES
)


def scope_to_search_page(request: SearchRequest) -> SearchRequest:
    """Narrow a `/search` request to the domains the page actually offers.

    Without this an unfiltered page inherits SearchRouter's cross-domain sweep
    default — every searchable domain except UserEntry — so Exercises,
    RevisedExercises, PathSteps and LearningPaths come back as results that no
    facet on the page can filter to or away. Removal is from the RESULTS, not
    just the filter, which is why this narrows the request rather than only the
    dropdown.

    A type the request names is kept when it is in the scope or in
    ``SEARCH_PAGE_NAMED_ONLY``; a request that names none gets the scope alone.
    An entity type outside both narrows the page to nothing, so it is dropped
    and the full scope applies — the same way the form boundary already treats
    an unrecognized one (`SearchRequest.from_form_params` parses it to no filter
    at all).

    Emits canonical `EntityType` values: `entity_types` is a machine channel,
    and `use_enum_values=True` means a validated request carries value strings.
    """
    in_scope = [entity_type.value for entity_type in SEARCH_PAGE_ENTITY_TYPES]
    allowed = frozenset(in_scope) | {entity_type.value for entity_type in SEARCH_PAGE_NAMED_ONLY}
    requested = [
        parsed.value
        for raw in request.entity_types
        if (parsed := EntityType.from_string(str(raw))) is not None and parsed.value in allowed
    ]
    return request.model_copy(update={"entity_types": requested or in_scope})


def _kind_listed_whole(request: SearchRequest) -> str | None:
    """The kind a scoped `/search` request lists whole, or None.

    A request lists a kind whole when it names that one Type and nothing else
    narrows it: no query text, no property facet, no relationship flag, no tag.
    The results page says so when such a list is empty.
    """
    if len(request.entity_types) != 1:
        return None
    if request.model_copy(update={"entity_types": []}).has_any_criteria():
        return None
    parsed = EntityType.from_string(str(request.entity_types[0]))
    return parsed.value if parsed is not None else None


# ============================================================================
# THE PAGE'S ADDRESS
# ============================================================================

#: The results one search on the page asks for unless the request names a limit.
SEARCH_PAGE_LIMIT = 20

#: The longest query text the page's address carries; a longer one is cut to it.
SEARCH_PAGE_QUERY_MAX = 200

#: The Progress words the page's address may name (the Progress control's values).
SEARCH_PAGE_REVISION_STATES = (REVISION_STATE_TO_DO, REVISION_STATE_TURNED_IN)


@dataclass(frozen=True)
class SearchPageAddress:
    """What the search page's address chooses: a Type, a Progress, the query text.

    Three names, and only these: ``entity_type`` (a value of the page's Type list),
    ``revision_state`` (only with the revised-exercise Type) and ``query``. Sort and
    the other filters are neither read from the address nor written to it.
    """

    entity_type: str | None = None
    revision_state: str | None = None
    query: str = ""

    @property
    def chooses_anything(self) -> bool:
        return bool(self.entity_type or self.revision_state or self.query)

    def url(self) -> str:
        """The page address that draws this choice: ``/search`` when it chooses nothing."""
        words = {
            name: value
            for name, value in (
                ("entity_type", self.entity_type),
                ("revision_state", self.revision_state),
                ("query", self.query),
            )
            if value
        }
        return f"/search?{urlencode(words)}" if words else "/search"


def _page_type(word: str) -> str | None:
    """The page's Type value ``word`` names — an input alias reads as its Type — or None."""
    parsed = EntityType.from_string(word)
    return parsed.value if parsed is not None and parsed.value in ENTITY_TYPE_CHOICES else None


def _address(type_value: str | None, state: str, query: str | None) -> SearchPageAddress:
    """The address for a Type already read: Progress kept with the revised-exercise Type
    only (with another Type or none it is no filter), the query trimmed and cut."""
    keeps_state = type_value == EntityType.REVISED_EXERCISE.value and state in (
        SEARCH_PAGE_REVISION_STATES
    )
    return SearchPageAddress(
        entity_type=type_value,
        revision_state=state if keeps_state else None,
        query=(query or "").strip()[:SEARCH_PAGE_QUERY_MAX],
    )


def read_page_address(
    entity_type: str | None, revision_state: str | None, query: str | None
) -> Result[SearchPageAddress]:
    """Read what ``GET /search``'s address chooses.

    A blank word chooses nothing. A Type outside the page's Type list, or a Progress
    word outside its two, is a validation error: the page answers it a bare 400
    (``refuse_malformed``) — the links SKUEL writes and the address the page writes
    back carry neither, so only a hand-made address does.
    """
    type_word = (entity_type or "").strip()
    type_value = _page_type(type_word) if type_word else None
    if type_word and type_value is None:
        return Result.fail(
            Errors.validation(
                "entity_type names no type the search page offers",
                field="entity_type",
                value=type_word,
            )
        )
    state = (revision_state or "").strip()
    if state and state not in SEARCH_PAGE_REVISION_STATES:
        return Result.fail(
            Errors.validation(
                "revision_state must be one of: " + ", ".join(SEARCH_PAGE_REVISION_STATES),
                field="revision_state",
                value=state,
            )
        )
    return Result.ok(_address(type_value, state, query))


def results_address(
    entity_type: str | None, revision_state: str | None, query: str | None
) -> SearchPageAddress:
    """The address for what the page's controls sent, written back after each results
    answer. A Type outside the page's Type list, or a Progress word outside its two, is
    left out — the page's controls send neither — so the address never carries a word
    ``read_page_address`` would refuse."""
    type_word = (entity_type or "").strip()
    return _address(
        _page_type(type_word) if type_word else None, (revision_state or "").strip(), query
    )


def _read_entity_types(value: str) -> Result[list[EntityType | NonKuDomain]]:
    """Read ``POST /api/search/unified``'s ``entity_types``: a comma-separated list of types.

    A blank list is no filter (the router's cross-domain sweep). Each word is
    read by ``EntityType.from_string`` or ``NonKuDomain.from_string``, so any spelling
    either accepts names its type (aliases are input-only: ``ps`` is ``path_step``). A
    word neither reads (``tasks``, plural) names no type, and the list is refused with a
    validation error naming every such word: a list is searched as written or not at all.
    """
    named: list[EntityType | NonKuDomain] = []
    outside: list[str] = []
    for word in split_csv(value):
        entity_type = EntityType.from_string(word) or NonKuDomain.from_string(word)
        if entity_type is None:
            outside.append(word)
        else:
            named.append(entity_type)
    if outside:
        return Result.fail(
            Errors.validation(
                "entity_types names no entity type: " + ", ".join(outside),
                field="entity_types",
                value=", ".join(outside),
            )
        )
    return Result.ok(named)


# ============================================================================
# API FACTORY
# ============================================================================


def create_search_api_routes(
    rt: RouteDecorator,
    search_router: SearchRouter,
    ku_service: Any = None,
    intelligence_tier: IntelligenceTier | None = None,
    user_service: Any = None,
) -> None:
    """Create search routes with SearchRouter dependency."""

    async def _caller_ai_enabled(user_uid: str) -> bool:
        """Per-user AI tier gate (ADR-043) for the "Ask" affordance.

        Fail-secure: missing deps or an unresolvable caller mean the Ask button
        does not render. ``/askesis`` re-enforces the same gate at submit time.
        """
        if user_service is None or intelligence_tier is None:
            return False
        caller = await user_service.get_user(user_uid)
        if caller.is_error or caller.value is None:
            return False
        return bool(get_user_intelligence_tier(intelligence_tier, caller.value.role).ai_enabled)

    async def _search_and_render(search_request: SearchRequest, user_uid: UserUID) -> FT:
        """Run one search the page asked for — narrowed to the page's scope — and draw it.

        ``search_request`` has criteria (the blank state draws the prompt instead).
        """
        # Narrow to what /search searches (6 Activity Domains + Ku, and a kind the Type
        # names) BEFORE the router runs: the scope defines the result set, it is not a
        # filter the reader chose.
        scoped = scope_to_search_page(search_request)
        result = await search_router.faceted_search(scoped, user_uid)
        if result.is_error:
            logger.error(f"Search failed: {result.error}")
            return render_search_error(f"Search error: {result.expect_error().display_message}")
        return render_search_results(
            result.value, viewer_uid=user_uid, listed_kind=_kind_listed_whole(scoped)
        )

    @rt("/search")
    async def search_page(
        request: Request,
        entity_type: str | None = None,
        revision_state: str | None = None,
        query: str | None = None,
    ) -> HtmlDocument | Response:
        """Main search page with unified BasePage layout.

        The address chooses a Type, a Progress and the query text
        (``read_page_address``): the page draws them chosen, with what their search
        answers in place of the prompt. A word outside the page's vocabularies is a
        bare 400.
        """
        user_uid = require_authenticated_user(request)
        address_read = read_page_address(entity_type, revision_state, query)
        if address_read.is_error:
            return refuse_malformed(address_read.expect_error())
        address = address_read.value

        # NOUS topic vocabulary is derived from the graph (anchors guarantee
        # completeness) — never hardcoded, so the facet can't drift from the
        # vault. A fetch failure degrades to an empty dropdown, not a 500.
        nous_topics: list[str] = []
        if ku_service is not None:
            topics_result = await ku_service.list_nous_topics()
            if topics_result.is_ok and topics_result.value:
                nous_topics = topics_result.value

        # NOUS sub-topic (2nd taxonomy level) vocabulary, scoped to the
        # curriculum domains THIS page returns (SEARCH_PAGE_FACET_DOMAINS — Ku
        # alone today). SearchRouter aggregates each domain's own-label pairs;
        # `/explore/library` asks the same method for the merged Ku + PathStep
        # vocabulary its catalog carries.
        # Render GATE only: the control starts disabled ("Choose a Nous first")
        # and scopes via /search/subtopics once a topic is picked — which asks
        # for the SAME scope, keeping this flat list a superset of that map.
        # Empty until the vault carries `nous_subtopic:` data, so the facet
        # fails soft to no control (mechanism ships ahead of content).
        nous_subtopics: list[str] = []
        subtopics_result = await search_router.list_nous_subtopics(SEARCH_PAGE_FACET_DOMAINS)
        if subtopics_result.is_ok and subtopics_result.value:
            nous_subtopics = subtopics_result.value

        # Tag vocabulary for the Tags facet. `tags` is an Entity base field and
        # the facet becomes a WHERE clause on EVERY swept domain, so the scope
        # is the page's FULL result set (SEARCH_PAGE_ENTITY_TYPES), not the
        # curriculum subset the NOUS vocabularies use — otherwise six of the
        # seven domains in the results contribute nothing to their own dropdown
        # and nobody can filter by a tag on their own Tasks.
        #
        # The caller is passed because the Activity Domains are OWNER_ONLY:
        # SearchRouter counts their tags for THIS user alone and skips them
        # entirely without a user_uid. Curriculum stays corpus-wide.
        # Ruled 2026-08-26; see docs/roadmap/done/search-facet-redesign.md
        # (ruling 6).
        all_tags: list[str] = []
        tags_result = await search_router.list_tags(SEARCH_PAGE_ENTITY_TYPES, user_uid)
        if tags_result.is_ok and tags_result.value:
            all_tags = tags_result.value

        ask_enabled = await _caller_ai_enabled(user_uid)

        results: FT | None = None
        if address.chooses_anything:
            chosen = SearchRequest.from_form_params(
                query=address.query,
                user_uid=user_uid,
                entity_type=address.entity_type,
                revision_state=address.revision_state,
                limit=SEARCH_PAGE_LIMIT,
            )
            if chosen.has_any_criteria():
                results = await _search_and_render(chosen, user_uid)

        return render_search_page_with_navbar(
            request,
            nous_topics=nous_topics,
            nous_subtopics=nous_subtopics,
            all_tags=all_tags,
            ask_enabled=ask_enabled,
            entity_type=address.entity_type,
            revision_state=address.revision_state,
            query=address.query,
            results=results,
        )

    @rt("/search/subtopics")
    @boundary_handler()
    async def search_subtopics(request: Request, nous: str | None = None) -> tuple[FT, FT]:
        """Re-render the sub-topic select scoped to the chosen NOUS topic.

        Powers the dependent nous→sub-topic dropdown: when the NOUS select
        changes it fires ``change from:[name='nous']`` at the sub-topic column,
        which fetches this fragment. With a topic selected, only the sub-topics
        that CO-OCCUR with it on ≥1 entity **within this page's result scope**
        (graph-derived co-occurrence map — the taxonomy never leaves the vault,
        and every offered pair has at least one match HERE, not merely somewhere
        in the catalog); with no ``nous`` (the "All Nous" option) the control
        resets to its disabled "Choose a Nous first" state — sub-topics narrow
        within a chosen topic, so a flat cross-topic list is never offered.
        Fail-soft: an unknown topic yields a disabled "All Sub-topics".

        This is where the sub-topic OPTIONS come from; ``search_page``'s flat
        list only gates whether the column exists. Both pass
        ``SEARCH_PAGE_FACET_DOMAINS`` — scoping one alone would let the gate and
        the options disagree.
        """
        require_authenticated_user(request)

        if not nous:
            return render_nous_subtopic_inner([], nous_selected=False)

        subtopics: list[str] = []
        map_result = await search_router.nous_subtopic_map(SEARCH_PAGE_FACET_DOMAINS)
        if map_result.is_ok and map_result.value:
            subtopics = map_result.value.get(nous, [])

        return render_nous_subtopic_inner(subtopics)

    @rt("/search/results")
    @boundary_handler()
    async def search_results(
        request: Request,
        query: str = "",
        # Scope filters
        entity_type: str | None = None,
        sort_order: str = "relevance",
        # Tag facet (CSV of exact tag values)
        tags: str | None = None,
        # Common filters (NEW)
        status: str | None = None,
        priority: str | None = None,
        # Domain-specific filters (NEW)
        frequency: str | None = None,
        event_type: str | None = None,
        urgency: str | None = None,
        strength: str | None = None,
        # Knowledge filters
        sel_category: str | None = None,
        learning_level: str | None = None,
        content_type: str | None = None,
        educational_level: str | None = None,
        # Graph relationship filters
        ready_to_learn: str | None = None,
        builds_on_mastered: str | None = None,
        in_active_path: str | None = None,
        supports_goals: str | None = None,
        builds_on_habits: str | None = None,
        applied_in_tasks: str | None = None,
        aligned_with_principles: str | None = None,
        next_logical_step: str | None = None,
        # NOUS topic filter
        nous: str | None = None,
        # NOUS sub-topic filter (2nd taxonomy level)
        nous_subtopic: str | None = None,
        # Pedagogical filters
        not_yet_viewed: str | None = None,
        viewed_not_mastered: str | None = None,
        ready_to_review: str | None = None,
        # Semantic search filter
        enable_semantic_boost: str | None = None,
        # A revised exercise's progress: "to_do" or "turned_in"
        revision_state: str | None = None,
    ) -> FT | tuple[FT, HttpHeader] | Response:
        """Execute search and return HTML results. Requires authentication.

        ``limit`` is read from the query string (default 20; one that does not read,
        or is below 1, is a bare 400 — the search form never sends one; above 200
        is 200).

        Every answer drawn in the results region also replaces the page's address
        (``HX-Replace-Url``) with the Type, Progress and query text the controls sent
        (``results_address``), so a reload and a bookmark draw what is on screen and
        Back leaves the page in one press. Sort and the other filters are not written.

        The handler binds the names the page sends (``ALL_FILTER_NAMES``) and reads
        ``limit`` itself; it reads no other word of the query string. So a saved link
        that carries ``enable_learning_aware`` or ``prefer_unmastered`` is answered as the
        same link without it — ``faceted_search``, the search run here, reads neither.
        """
        user_uid = require_authenticated_user(request)
        limit_read = parse_int_param_strict(
            request.query_params.get("limit"),
            "limit",
            1,
            default=SEARCH_PAGE_LIMIT,
            cap=SEARCH_LIMIT_MAX,
        )
        if limit_read.is_error:
            return refuse_malformed(limit_read.expect_error())
        limit = limit_read.value

        logger.info(
            f"Search params: query={query}, entity_type={entity_type!r}, "
            f"status={status!r}, priority={priority!r}"
        )

        address = HttpHeader(
            "HX-Replace-Url", results_address(entity_type, revision_state, query).url()
        )

        # Build SearchRequest — all normalization (empty→None, checkbox→bool,
        # enum parsing, extended_facets assembly) lives on the model
        try:
            search_request = SearchRequest.from_form_params(
                query=query,
                user_uid=user_uid,
                entity_type=entity_type,
                sort_order=sort_order,
                tags=tags,
                status=status,
                priority=priority,
                frequency=frequency,
                event_type=event_type,
                urgency=urgency,
                strength=strength,
                sel_category=sel_category,
                learning_level=learning_level,
                content_type=content_type,
                educational_level=educational_level,
                ready_to_learn=ready_to_learn,
                builds_on_mastered=builds_on_mastered,
                in_active_path=in_active_path,
                supports_goals=supports_goals,
                builds_on_habits=builds_on_habits,
                applied_in_tasks=applied_in_tasks,
                aligned_with_principles=aligned_with_principles,
                next_logical_step=next_logical_step,
                nous=nous,
                nous_subtopic=nous_subtopic,
                not_yet_viewed=not_yet_viewed,
                viewed_not_mastered=viewed_not_mastered,
                ready_to_review=ready_to_review,
                enable_semantic_boost=enable_semantic_boost,
                revision_state=revision_state,
                limit=limit,
            )
        except ValueError as e:
            logger.error(f"Invalid filter value: {e}")
            return (
                render_search_error("Invalid filter selection. Please try again.", "warning"),
                address,
            )

        # Blank initial state (no query AND no filters) → prompt, not a search.
        # A filter alone IS a valid search (filter-only faceted search), so this
        # branch lives on the built request, not on the raw query string — and the
        # page's scope is applied after it (inside ``_search_and_render``), so the
        # scope cannot turn the blank state into a search.
        if not search_request.has_any_criteria():
            return render_empty_search_prompt(), address

        return await _search_and_render(search_request, user_uid), address

    # ========================================================================
    # UNIFIED SEARCH API ENDPOINT
    # ========================================================================

    @rt("/api/search/unified", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def unified_search_api(
        request: Request,
        query: str = "",
        entity_types: str = "",  # Comma-separated: "ku,task,goal"
        connected_to: str | None = None,
        relationship: str | None = None,
        direction: str = "outgoing",
        tags: str = "",  # Comma-separated: "python,ml"
        tags_match_all: str | bool = "",
        limit: str | int = "",
    ) -> Result[dict[str, Any]]:
        """
        Unified search API combining text, graph, and array search.

        This endpoint combines three search capabilities:
        - Text search on configured fields
        - Graph-aware filtering (relationship traversal)
        - Tag/array filtering (AND/OR semantics)

        Args:
            query: Text search query
            entity_types: Comma-separated entity types (ku,task,goal,habit,event,choice,
                principle); any spelling ``EntityType.from_string`` or
                ``NonKuDomain.from_string`` reads; blank for the cross-domain sweep
            connected_to: UID of entity to traverse from (graph filter)
            relationship: Relationship type name (e.g., ENABLES, REQUIRES_KNOWLEDGE)
            direction: outgoing, incoming, or both
            tags: Comma-separated tags to filter by
            tags_match_all: True = AND semantics, False = OR semantics (default
                False)
            limit: Total result limit (default 50; above 200 is 200) — the router
                derives each domain's budget from it

        A blank query, a direction outside the three, a ``tags_match_all`` /
        ``limit`` that does not read (or a ``limit`` below 1), or an ``entity_types``
        word that names no type (``_read_entity_types``) is a 400, and no search runs.

        Returns:
            {
                "query": str,
                "total_count": int,
                "results_by_domain": {
                    "ku": [{"uid": str, "title": str, ...}, ...],
                    "task": [...],
                },
                "top_results": [...], # Merged top results across domains
                "failed_domains": ["task"], # kinds whose search failed, sorted; [] when none
            }

            When every kind it searched failed, a 503 (the database error).

        Example:
            POST /api/search/unified
            {
                "query": "machine learning",
                "entity_types": "ku,task",
                "connected_to": "ku.python-basics",
                "relationship": "ENABLES",
                "tags": "python,beginner"
            }
        """
        user_uid = require_authenticated_user(request)

        if not query.strip():
            return Result.fail(Errors.validation("query is required", field="query"))

        # Validate graph-traversal direction at the boundary — SearchRequest narrows
        # connected_direction to a Literal, so an invalid value would otherwise raise an
        # unhandled Pydantic ValidationError during model construction.
        if direction not in ("outgoing", "incoming", "both"):
            return Result.fail(
                Errors.validation(
                    "direction must be 'outgoing', 'incoming', or 'both'",
                    field="direction",
                    value=direction,
                )
            )
        match_all = parse_bool_param_strict(tags_match_all, "tags_match_all", default=False)
        if match_all.is_error:
            return Result.fail(match_all)
        total_limit = parse_int_param_strict(limit, "limit", 1, default=50, cap=SEARCH_LIMIT_MAX)
        if total_limit.is_error:
            return Result.fail(total_limit)

        parsed_entity_types = _read_entity_types(entity_types)
        if parsed_entity_types.is_error:
            return Result.fail(parsed_entity_types)

        # Parse relationship
        parsed_relationship = None
        if relationship:
            try:
                parsed_relationship = RelationshipName(relationship)
            except ValueError:
                logger.warning(f"Unknown relationship: {relationship}")

        # Parse tags
        parsed_tags = None
        if tags.strip():
            parsed_tags = split_csv(tags) or None

        # Build request (SearchRequest is THE canonical model). The
        # authenticated user scopes every strategy — user-owned domains are
        # owner-only, exercises resolve curriculum/ownership/sharing.
        search_request = SearchRequest(
            query_text=query,
            entity_types=parsed_entity_types.value,
            connected_to_uid=connected_to,
            connected_relationship=parsed_relationship,
            connected_direction=cast("Literal['outgoing', 'incoming', 'both']", direction),
            tags_contain=parsed_tags,
            tags_match_all=match_all.value,
            limit=total_limit.value,
            user_uid=user_uid,
        )

        # Execute search
        result = await search_router.advanced_search(search_request)

        if result.is_error:
            logger.error(f"Unified search failed: {result.error}")
            return Result.fail(result)

        # Format response
        unified_result = result.value
        response: dict[str, Any] = {
            "query": unified_result.query,
            "total_count": unified_result.total_count,
            "results_by_domain": {},
            "top_results": [],
            "failed_domains": [kind.value for kind in unified_result.failed_domains],
        }

        # Convert results by domain
        for et, items in unified_result.results_by_domain.items():
            response["results_by_domain"][et.value] = [item.to_dict() for item in items]

        # Add top results (sorted by combined score) - property returns top 10
        response["top_results"] = unified_result.top_results

        return Result.ok(response)

    # ========================================================================
    # INTELLIGENT SEARCH API ENDPOINT
    # ========================================================================

    @rt("/api/search/intelligent", methods=["GET"])
    @boundary_handler()
    async def intelligent_search_api(
        request: Request,
        q: str = "",
    ) -> Result[dict[str, Any]]:
        """
        Cross-domain natural-language search with semantic filter extraction.

        Extracts domain routing, priority, and status signals from the query text,
        then dispatches to the appropriate domain search services.

        Args:
            q: Natural language search query
            limit: Maximum total results (default 50; one that does not read, or
                is below 1, is a 400; above 200 is 200)

        Returns:
            {
                "query": str,
                "total_count": int,
                "results_by_domain": {"task": [...], "goal": [...], ...},
                "top_results": [...],
                "failed_domains": ["task"], # kinds whose search failed, sorted; [] when none
            }

            When every kind it searched failed, a 503 (the database error).
        """
        user_uid = require_authenticated_user(request)

        if not q.strip():
            return Result.fail(Errors.validation(message="q is required", field="q", value=None))

        limit = parse_int_param_strict(
            request.query_params.get("limit"), "limit", 1, default=50, cap=SEARCH_LIMIT_MAX
        )
        if limit.is_error:
            return Result.fail(limit)
        result = await search_router.intelligent_search(q, user_uid=user_uid, limit=limit.value)

        if result.is_error:
            logger.error(f"Intelligent search failed: {result.error}")
            return Result.fail(result)

        unified = result.value
        return Result.ok(
            {
                "query": unified.query,
                "total_count": unified.total_count,
                "results_by_domain": {
                    et.value: [item.to_dict() for item in items]
                    for et, items in unified.results_by_domain.items()
                },
                "top_results": [item.to_dict() for item in unified.top_results],
                "failed_domains": [kind.value for kind in unified.failed_domains],
            }
        )


SEARCH_CONFIG = DomainRouteConfig(
    domain_name="search",
    primary_service_attr="search_router",
    api_factory=create_search_api_routes,
    # KuService supplies the derived NOUS topic vocabulary for the filter bar;
    # intelligence_tier + user_service gate the FULL-tier "Ask" (Askesis) button.
    api_related_services={
        "ku_service": "ku",
        "intelligence_tier": "intelligence_tier",
        "user_service": "user",
    },
)


def create_search_routes(rt: RouteDecorator, services: Services) -> None:
    """Wire search routes via DomainRouteConfig."""
    register_domain_routes(rt, services, SEARCH_CONFIG)


__all__ = ["create_search_routes"]
