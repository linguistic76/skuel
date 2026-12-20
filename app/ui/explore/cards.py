"""
Explore Card & Search Panel Components
=======================================

Pure rendering functions for the Explore discovery grid.
No async, no service calls — receives pre-fetched data.
"""

import json
from enum import Enum
from typing import Any

from fasthtml.common import FT, Div, Form, NotStr, Option, P, Span
from fasthtml.common import A as Anchor
from fasthtml.common import Button as HtmlButton
from fasthtml.common import Input as FTInput

from core.models.enums.entity_enums import EntityType
from core.models.enums.learning_enums import LearningLevel
from core.models.search.filter_enums import SearchSortOrder
from core.ports.query_types import SearchCard, SearchHit
from ui.components import Button, Input, Select
from ui.feedback import Badge, BadgeT
from ui.layout import Size
from ui.patterns.unsearched_notice import render_unsearched_notice

# One grid page of the library catalog (bento cards per "Load more" fetch).
LIBRARY_PAGE_SIZE = 24

# Tag chips shown before the "+N more" expander (vocabulary arrives ranked
# most-used first, so the visible row is the densest facets, not A-C).
VISIBLE_TAG_CHIPS = 24

# Search SVG icon (shared)
SEARCH_ICON = NotStr(
    '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" '
    'viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'class="text-muted-foreground shrink-0">'
    '<circle cx="11" cy="11" r="8"/>'
    '<path d="m21 21-4.35-4.35"/>'
    "</svg>"
)


def _shown(value: object) -> str:
    """A metadata value as the card shows it: an enum member as its value."""
    return value.value if isinstance(value, Enum) else str(value)


def render_explore_card(
    item: SearchHit | SearchCard,
    learning_state: str = "",
    is_pinned: bool = False,
) -> FT:
    """Render a single explore card for bento grid layout.

    Args:
        item: A SearchRouter faceted-search result — the entity's model (kind
            "ku" / "path_step"); a card that is only what it shows shows its title,
            kind and description alone.
        learning_state: Learning state label (e.g., "Studying", "In Progress").
        is_pinned: Whether the entity is bookmarked/pinned.

    ⚠ The ``is_ku`` branch below is TWO-WAY and treats "not Ku" as "PathStep".
    That is exactly true of today's catalog and silently wrong for any third
    type — see the comment at the branch before widening the library scope.
    """
    uid = item.uid
    entity = item.entity if isinstance(item, SearchHit) else None
    if isinstance(item, SearchHit):
        title = item.entity.title or uid
        full_desc = item.entity.description or ""
    else:
        title = item.title or uid
        full_desc = item.description or ""
    is_ku = item.kind == EntityType.KU.value

    # Type pill.
    #
    # ⚠ TWO-WAY BY DESIGN, AND A TRAP IF THE CATALOG WIDENS. `LIBRARY_ENTITY_TYPES`
    # (adapters/inbound/explore_ui.py) is the /explore/library catalog, [KU, PATH_STEP],
    # and its search door refuses a `type` naming anything else, so "not Ku" IS
    # PathStep here. Add a third type to that tuple and every row of it renders as a
    # mislabelled "Path Step" card with a dead detail link — LearningPaths live at
    # /lp/{uid}, not /explore/ps/{uid}, and nothing would fail loudly.
    #
    # The fix is available rather than new: `entity_detail_href`
    # (ui/patterns/entity_links.py) already maps every entity_type to its route
    # (learning_path -> /lp). Adopt that shared helper instead of widening this branch
    # to three, and give the pill a real per-type value. The library's subtitle
    # ("Explore all knowledge units and path steps") tracks the catalog too.
    #
    # Why this is a live trap and not history: LearningPath was ruled OFF /search as
    # "navigated, not searched" rather than moved into this catalog, and that ruling is
    # explicitly reversible if the corpus grows.
    # See: docs/roadmap/done/search-facet-redesign.md § the one trap kept.
    if is_ku:
        pill = Badge("Ku", variant=BadgeT.accent, size=Size.sm, cls="shrink-0")
        detail_href = f"/explore/ku/{uid}"
    else:
        pill = Badge(
            "Path Step",
            variant=None,
            cls="bg-teal-100 dark:bg-teal-400/10 text-teal-800 dark:text-teal-300 border-teal-200 dark:border-teal-400/30 shrink-0",
            size=Size.sm,
        )
        detail_href = f"/explore/ps/{uid}"

    # Truncated description — the entity's own; the card shows no content in its place
    desc = full_desc[:120]
    if len(full_desc) > 120:
        desc += "..."

    # Metadata badges — PathStep shows complexity / time / level. A Ku shows none:
    # it has no time or level, and its optional complexity is not displayed.
    meta_parts: list[Any] = []
    if not is_ku:
        complexity = getattr(entity, "complexity", None)
        if complexity:
            meta_parts.append(Span(_shown(complexity), cls="text-xs text-muted-foreground"))
        minutes = getattr(entity, "estimated_time_minutes", None)
        if minutes:
            meta_parts.append(Span(f"{minutes} min", cls="text-xs text-muted-foreground"))
        learning_level = getattr(entity, "learning_level", None)
        if learning_level:
            meta_parts.append(Span(_shown(learning_level), cls="text-xs text-muted-foreground"))

    # Tag chips (max 3)
    tags = (entity.tags if entity is not None else ())[:3]
    tag_chips = [
        Span(
            f"#{tag}",
            cls="text-xs text-muted-foreground/70",
        )
        for tag in tags
    ]

    # Learning state badge
    state_badge = None
    if learning_state:
        state_badge = Badge(learning_state, variant=BadgeT.secondary, size=Size.sm)

    return Div(
        # Header: pill + title
        Div(
            pill,
            Anchor(
                title,
                href=detail_href,
                cls="font-medium text-foreground hover:text-primary transition-colors line-clamp-1",
            ),
            cls="flex items-center gap-2",
        ),
        # Description
        P(desc, cls="text-sm text-muted-foreground mt-1.5 line-clamp-2") if desc else None,
        # Footer: metadata + tags + state
        Div(
            *meta_parts,
            *tag_chips,
            state_badge,
            cls="flex flex-wrap items-center gap-2 mt-2",
        )
        if meta_parts or tag_chips or state_badge
        else None,
        cls="p-4 border border-border rounded-lg bg-background hover:border-foreground/20 transition-colors",
    )


# The Load-more control's look, shared by its "Try again" stand-in.
_PAGE_BUTTON_CLS = (
    "px-4 py-2 text-sm rounded-lg border border-border text-muted-foreground "
    "hover:border-foreground hover:text-foreground transition-colors cursor-pointer"
)


def render_load_more(next_offset: int) -> FT:
    """Sentinel "Load more" button — last child of the card grid.

    Replaces itself (outerHTML swap) with the next page of bare cards plus a
    fresh sentinel, so pages append in place. Filter state rides along via
    ``hx_include`` on the search form; the offset is the button's own
    ``hx_vals`` (filter-triggered requests carry no offset input, so any
    filter change naturally resets to page one).
    """
    return HtmlButton(
        "Load more",
        type="button",
        hx_get="/api/explore/search",
        hx_target="this",
        hx_swap="outerHTML",
        hx_include="#explore-search-form",
        hx_vals=json.dumps({"offset": next_offset}),
        cls=f"col-span-full justify-self-center mt-2 {_PAGE_BUTTON_CLS}",
    )


LOAD_MORE_FAILED_ID = "library-load-more-failed"


def render_load_more_failed(next_offset: int) -> FT:
    """In the sentinel's place when the next page could not be searched whole.

    Says so and offers the same page again: never an empty answer, which would read
    as the end of the list. "Try again" replaces this block (outerHTML swap) with
    what the page answers, as Load more replaces itself.
    """
    return Div(
        P("More could not be loaded just now.", cls="text-sm text-muted-foreground"),
        HtmlButton(
            "Try again",
            type="button",
            hx_get="/api/explore/search",
            hx_target=f"#{LOAD_MORE_FAILED_ID}",
            hx_swap="outerHTML",
            hx_include="#explore-search-form",
            hx_vals=json.dumps({"offset": next_offset}),
            cls=_PAGE_BUTTON_CLS,
        ),
        id=LOAD_MORE_FAILED_ID,
        role="status",
        cls="col-span-full flex flex-col items-center gap-2 mt-2",
    )


# How the library names its kinds in a sentence: the panel's labels, plural.
LIBRARY_KIND_NAMES: dict[str, str] = {
    EntityType.KU.value: "Kus",
    EntityType.PATH_STEP.value: "Path steps",
}


def render_library_unsearched_notice(kinds: list[str]) -> FT:
    """The polite warning at the head of the card grid naming the kinds a search could
    not search: a grid child spanning every column, inside ``#explore-grid``, so the
    next search's swap replaces it."""
    return render_unsearched_notice(
        kinds, LIBRARY_KIND_NAMES, notice_id="library-unsearched", cls="col-span-full"
    )


def _tag_chip(tag: str, active_tag: str, in_overflow: bool) -> FT:
    """One clickable tag chip; overflow chips render x-cloaked behind the expander."""
    overflow_attrs: dict[str, str | bool] = (
        {"x-show": "showAllTags", "x-cloak": True} if in_overflow else {}
    )
    return Span(
        f"#{tag}",
        cls=(
            "cursor-pointer text-xs px-2 py-0.5 rounded-full border transition-colors select-none "
            + (
                "border-foreground text-foreground bg-accent"
                if tag == active_tag
                else "border-border text-muted-foreground hover:border-foreground hover:text-foreground"
            )
        ),
        # json.dumps → properly-escaped JS string literal so tags containing
        # quotes/specials can't break out of (or inject into) the Alpine expression.
        **{"x-on:click": f"setTag({json.dumps(tag)})"},
        **overflow_attrs,
    )


# The catalog's sort vocabulary — the SINGLE source for both the dropdown
# options and the door's read. RELEVANCE is deliberately absent: for a
# cross-domain (All Types) text query it is the one sort that bypasses the
# pageable faceted sweep for SearchRouter._cross_domain_search's scored text
# sweep (capped at ~limit//6 minimal records, no offset), starving the card grid.
# The door (`_read_library_sort`, adapters/inbound/explore_ui.py) refuses any sort
# outside this vocabulary, RELEVANCE included, with a bare 400.
LIBRARY_SORT_CHOICES: list[tuple[str, str]] = [
    (SearchSortOrder.CREATED_DESC.value, "Newest First"),
    (SearchSortOrder.CREATED_ASC.value, "Oldest First"),
    (SearchSortOrder.UPDATED_DESC.value, "Recently Updated"),
    (SearchSortOrder.TITLE_ASC.value, "Title A–Z"),
]
LIBRARY_SORT_VALUES = frozenset(value for value, _ in LIBRARY_SORT_CHOICES)

# The library's browse default when no explicit sort is chosen. Shared with the
# door, whose read answers it for a blank sort, so the pre-selected <option> and a
# request with no sort can't drift — otherwise the rendered control would say one
# thing while blank-browse requests sent another (a NOUS/tag/Load-more interaction
# would serialize the browser's first <option>). Must be one of LIBRARY_SORT_CHOICES.
LIBRARY_DEFAULT_SORT = SearchSortOrder.CREATED_DESC.value

# Every named control in the library facet bar. Used to build the NOUS
# dropdown's hx-include: HTMX auto-serializes the triggering control, so NOUS
# carries every OTHER filter EXCEPT its stale dependent (nous_subtopic), which a
# fresh NOUS topic invalidates. Mirrors /search's _get_hx_include contract.
_LIBRARY_FILTER_NAMES = ("q", "type", "nous", "nous_subtopic", "sort", "learning_level", "tag")


def _explore_hx_include(*exclude: str) -> str:
    """CSV of ``[name='…']`` selectors for every library filter minus ``exclude``."""
    excluded = set(exclude)
    return ", ".join(f"[name='{n}']" for n in _LIBRARY_FILTER_NAMES if n not in excluded)


NOUS_SUBTOPIC_COLUMN_ID = "explore-nous-subtopic-column"


def render_explore_subtopic_inner(subtopics: list[str], *, nous_selected: bool = True) -> FT:
    """Inner sub-topic ``<select>`` for the library cascade (HTMX-swapped fragment).

    Mirrors the /search cascade contract (ui.search.components.render_nous_subtopic_inner)
    but styled for the library panel and wired to the anonymous /api/explore/*
    endpoints. Sub-topics narrow WITHIN a chosen NOUS topic, so:
      * ``nous_selected=False`` (initial render, or the "All Nous" option) → a
        disabled "Choose a Nous first" placeholder, never the flat cross-topic list.
      * a chosen topic with no co-occurring sub-topics → a disabled "All Sub-topics"
        (fail-soft: the column stays present so the HTMX target never vanishes).
    Both non-selected states carry only the empty value, so no stale sub-topic
    ever rides a search request. Changing it re-runs /api/explore/search.
    """
    if not nous_selected:
        options = [Option("Choose a Nous first", value="")]
    else:
        options = [Option("All Sub-topics", value="")] + [
            Option(sub.replace("-", " ").title(), value=sub) for sub in subtopics
        ]
    return Select(
        *options,
        name="nous_subtopic",
        full_width=False,
        cls="cursor-pointer",
        disabled=not nous_selected or not subtopics,
        hx_get="/api/explore/search",
        hx_target="#explore-grid",
        hx_trigger="change",
        hx_include="closest form",
    )


def render_explore_search_panel(
    all_tags: list[str],
    nous_topics: list[str] | None = None,
    nous_subtopics: list[str] | None = None,
    active_tag: str = "",
) -> FT:
    """Search + filter panel for the explore index.

    Adapts the /search facet bar to the public curriculum catalog: TYPE (Ku /
    Path Step), NOUS topic + the dependent SUB-TOPIC cascade, a full SORT, and a
    "More filters" disclosure (learning level). Every facet is anonymous-safe —
    the NOUS/sub-topic vocabularies are graph-derived and unscoped, and the
    cascade fetches the anonymous /api/explore/subtopics endpoint (never the
    auth-gated /search/subtopics). Tags stay the primary discovery UX as chips.

    Args:
        all_tags: Available tag strings (without leading #), pre-ranked by the
            caller (most-used first via SearchRouter.tag_frequencies). The
            first VISIBLE_TAG_CHIPS render immediately; the rest sit behind a
            "+N more" expander so the full vocabulary stays reachable.
        nous_topics: NOUS topic vocabulary (graph-derived). Empty → the NOUS
            dropdown offers only "All Nous" (facet fails soft to no filtering).
        nous_subtopics: Flat sub-topic vocabulary — a RENDER GATE only. Empty →
            the SUB-TOPIC column is omitted entirely (mechanism ships ahead of
            vault content); the actual per-topic options come from the cascade.
        active_tag: Pre-selected tag from the URL (e.g. from ?tag=attention).
            Threaded into the Alpine factory so sort/search HTMX requests
            preserve the filter rather than resetting to tag=''.
    """
    nous_topics = nous_topics or []
    nous_subtopics = nous_subtopics or []
    # An option value is a machine channel: the canonical EntityType value.
    type_options = [
        Option("All Types", value=""),
        Option("Ku", value=EntityType.KU.value),
        Option("Path Step", value=EntityType.PATH_STEP.value),
    ]

    # SORT options from the shared catalog vocabulary; the default
    # (LIBRARY_DEFAULT_SORT) is pre-selected so blank-browse interactions serialize
    # it rather than the browser's first <option>. RELEVANCE is excluded by
    # construction (see LIBRARY_SORT_CHOICES), and the door refuses it.
    sort_options = [
        Option(label, value=value, **({"selected": True} if value == LIBRARY_DEFAULT_SORT else {}))
        for value, label in LIBRARY_SORT_CHOICES
    ]

    nous_options = [Option("All Nous", value="")] + [
        Option(topic.title(), value=topic) for topic in nous_topics
    ]

    learning_level_options = [Option("All Levels", value="")] + [
        Option(level.value.title(), value=level.value) for level in LearningLevel
    ]

    visible_tags = all_tags[:VISIBLE_TAG_CHIPS]
    overflow_tags = all_tags[VISIBLE_TAG_CHIPS:]

    tag_chips: list[FT] = [_tag_chip(tag, active_tag, in_overflow=False) for tag in visible_tags]
    tag_chips += [_tag_chip(tag, active_tag, in_overflow=True) for tag in overflow_tags]
    if overflow_tags:
        tag_chips.append(
            HtmlButton(
                type="button",
                cls=(
                    "cursor-pointer text-xs px-2 py-0.5 rounded-full border border-dashed "
                    "border-border text-muted-foreground hover:border-foreground "
                    "hover:text-foreground transition-colors select-none"
                ),
                **{
                    "x-on:click": "showAllTags = !showAllTags",
                    "x-text": f"showAllTags ? 'Show fewer' : '+{len(overflow_tags)} more'",
                },
            )
        )

    # NOUS: changing the topic invalidates the old sub-topic, so this request
    # carries every OTHER filter EXCEPT nous_subtopic (HTMX auto-includes NOUS
    # itself). The sub-topic column resets independently via its own trigger.
    nous_select = Select(
        *nous_options,
        name="nous",
        full_width=False,
        cls="cursor-pointer",
        hx_get="/api/explore/search",
        hx_target="#explore-grid",
        hx_trigger="change",
        hx_include=_explore_hx_include("nous", "nous_subtopic"),
    )

    # SUB-TOPIC cascade column — render GATE: only appears once the vault carries
    # any nous_subtopic data. Stable container re-fetches the anonymous
    # /api/explore/subtopics fragment when NOUS changes (pure HTMX, no Alpine).
    subtopic_column = (
        Div(
            render_explore_subtopic_inner([], nous_selected=False),
            id=NOUS_SUBTOPIC_COLUMN_ID,
            hx_get="/api/explore/subtopics",
            hx_trigger="change from:[name='nous']",
            hx_target=f"#{NOUS_SUBTOPIC_COLUMN_ID}",
            hx_swap="innerHTML",
            hx_include="[name='nous']",
        )
        if nous_subtopics
        else None
    )

    learning_level_select = Select(
        *learning_level_options,
        name="learning_level",
        full_width=False,
        cls="cursor-pointer",
        hx_get="/api/explore/search",
        hx_target="#explore-grid",
        hx_trigger="change",
        hx_include="closest form",
    )

    # Desktop/mobile-agnostic disclosure — mirrors /search's "More filters".
    more_filters_toggle = Button(
        "More filters",
        type="button",
        size="field",
        cls=(
            "border border-dashed border-border text-muted-foreground "
            "hover:border-foreground hover:text-foreground cursor-pointer shrink-0"
        ),
        **{
            "x-on:click": "moreFilters = !moreFilters",
            "x-text": "moreFilters ? 'Fewer filters' : 'More filters'",
        },
    )

    return Div(
        Form(
            # Row 1: search input
            Div(
                Span(
                    SEARCH_ICON,
                    cls="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none",
                ),
                Input(
                    name="q",
                    type="search",
                    placeholder="Search knowledge units and path steps...",
                    autocomplete="off",
                    aria_label="Search knowledge units and path steps",
                    cls="pl-9",
                    x_model="query",
                    x_ref="searchInput",
                    hx_get="/api/explore/search",
                    hx_target="#explore-grid",
                    hx_trigger="input delay:250ms",
                    hx_include="closest form",
                ),
                cls="relative",
            ),
            # Row 2: facet dropdowns — TYPE · NOUS · SUB-TOPIC · SORT + More filters
            Div(
                Select(
                    *type_options,
                    name="type",
                    full_width=False,
                    cls="cursor-pointer",
                    hx_get="/api/explore/search",
                    hx_target="#explore-grid",
                    hx_trigger="change",
                    hx_include="closest form",
                ),
                nous_select,
                subtopic_column,
                Select(
                    *sort_options,
                    name="sort",
                    full_width=False,
                    cls="cursor-pointer",
                    hx_get="/api/explore/search",
                    hx_target="#explore-grid",
                    hx_trigger="change",
                    hx_include="closest form",
                ),
                more_filters_toggle,
                cls="flex flex-wrap items-center gap-2",
            ),
            # Row 2b: "More filters" advanced disclosure (learning level).
            # style=display:none avoids a flash before Alpine resolves x-show.
            Div(
                learning_level_select,
                cls="flex flex-wrap items-center gap-2 pt-1",
                style="display:none",
                x_show="moreFilters",
            ),
            # Row 3: tags — nested Alpine scope for the expander; setTag stays
            # reachable from the parent exploreSearch scope. Starts expanded
            # when the active tag would otherwise be hidden in the overflow.
            Div(
                *tag_chips,
                cls="flex flex-wrap gap-1.5",
                **(
                    {
                        "x_data": "{ showAllTags: "
                        + json.dumps(bool(active_tag) and active_tag in overflow_tags)
                        + " }"
                    }
                    if overflow_tags
                    else {}
                ),
            )
            if tag_chips
            else None,
            # Hidden input for active tag
            FTInput(name="tag", type="hidden", **{"x-bind:value": "activeTag"}),
            cls="flex flex-col gap-3",
            id="explore-search-form",
        ),
        cls="p-4 mb-5 border border-border rounded-xl bg-background flex flex-col gap-3",
        x_data=f"exploreSearch({json.dumps(active_tag)})",
    )
