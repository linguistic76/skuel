"""
Explore Ku Detail — Reading-First Design
=========================================

Reading-column layout for /explore/ku/{uid}/content: a calm centered
column with real reading typography. The article is the title, the Ku's
description as its lead, the meta row (reading time and the reader's
status and pin controls), the lesson body, and the end-of-read marker;
the mastery self-check and the other sections follow it.

No async, no service calls — receives pre-fetched data.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from fasthtml.common import (
    FT,
    H1,
    A,
    Article,
    Button,
    Div,
    Header,
    Li,
    NotStr,
    P,
    Section,
    Span,
    Ul,
)

from core.models.enums import EntityType
from core.models.type_hints import EntityUID
from ui.components import Icon
from ui.explore.ku_mastery import render_ku_mastery_section
from ui.library.resource_chip import resource_chip
from ui.patterns.detail_nav import (
    detail_back_link,
    detail_footer_nav,
    render_entity_not_found,
)
from ui.patterns.entity_links import entity_detail_href
from ui.patterns.pin_button import PinButton
from ui.patterns.relationships import EntityRelationshipsSection

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from core.ports.query_types import CitedResource
    from ui.page_contexts import RelatedConceptChip

_COLUMN_CLS = "mx-auto max-w-[700px] px-4 sm:px-6 pt-6 sm:pt-9 pb-28"

KU_STATUS_CONTROL_ID = "ku-status-control"
KuLearningStatus = Literal["none", "studying", "understood"]

# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def render_ku_not_found(uid: str) -> FT:
    """Render the not-found state for a Ku detail fragment."""
    return render_entity_not_found(
        entity_label="Knowledge unit",
        uid=uid,
        back_href="/explore",
        back_label="Explore",
        column_cls=_COLUMN_CLS,
        content_id="ku-detail-content",
        uid_label="KU",
    )


def render_ku_detail_content(
    *,
    ku: Any,
    uid: str,
    content_html: str,
    learning_state: dict[str, bool],
    is_pinned: bool,
    user_uid: str | None,
    mastery_checkins: list[dict] | None = None,
    resources: list[CitedResource] | None = None,
    show_related: bool = False,
) -> FT:
    """Reading-first Ku detail content fragment.

    Serves as the HTMX fragment for GET /explore/ku/{uid}/content.
    The Alpine component (kuReading) is registered in ku-reading.js,
    loaded in the shell before the fragment arrives.

    The description is the lead, in plain text under the title, and the
    lesson body (``content_html``) renders below the meta row; neither
    stands in for the other. With no body the page has no body section and
    no reading time; with neither, one line says nothing is written yet.

    Args:
        resources: Curated Resources this Ku cites (CITES_RESOURCE) — rendered
            as reference chips in a bottom-of-page "Resources" section, mirroring
            the PathStep detail page. SKUEL points at the source; the human reads it.
        show_related: Mount the lazy "Related concepts" fragment (vector
            similarity). FULL tier only — False (section absent) when the
            vector search service is unavailable.
    """
    status: KuLearningStatus = (
        "understood"
        if learning_state.get("is_understood")
        else "studying"
        if learning_state.get("is_studying")
        else "none"
    )

    title = getattr(ku, "title", uid) or uid
    description = (getattr(ku, "description", None) or "").strip()
    reading_minutes = _reading_minutes(content_html)

    post_read: list[FT] = (
        [
            render_ku_mastery_section(uid, mastery_checkins or []),
            _application_placeholder(uid),
            _relationships_section(uid),
        ]
        if user_uid
        else [_relationships_section(uid)]
    )
    if resources:
        post_read.append(_resources_section(resources))
    if show_related:
        post_read.append(_related_placeholder(uid))

    return Div(
        detail_back_link("Explore", "/explore", htmx=True),
        Article(
            _article_header(uid, title, description, reading_minutes, user_uid, status, is_pinned),
            _body(content_html, description),
            _end_of_read_marker(),
        ),
        *post_read,
        detail_footer_nav("Back to Explore", "/explore", htmx=True),
        id="ku-detail-content",
        cls=_COLUMN_CLS,
        **{
            "x-data": "kuReading()",
            "@keydown.window": "onKey($event)",
        },
    )


# ---------------------------------------------------------------------------
# Article header
# ---------------------------------------------------------------------------


def _article_header(
    uid: str,
    title: str,
    description: str,
    reading_minutes: int | None,
    user_uid: str | None,
    status: KuLearningStatus = "none",
    is_pinned: bool = False,
) -> FT:
    """The kind label, the title, the lead, then the meta row when it holds anything."""
    meta_items = _meta_items(uid, reading_minutes, user_uid, status, is_pinned)
    return Header(
        Div(
            Span(
                Icon("info", cls="w-3 h-3"),
                " Knowledge",
                cls="inline-flex items-center gap-1.5 font-mono text-10 font-medium tracking-widest uppercase text-muted-foreground",
            ),
            cls="flex flex-wrap items-center gap-2.5 mb-3",
        ),
        H1(title, cls="skuel-title font-bold"),
        _lead(description) if description else None,
        Div(*meta_items, id="ku-meta", cls="flex flex-wrap items-center gap-x-4 gap-y-2 mt-4")
        if meta_items
        else None,
        cls="mb-7",
    )


def _lead(description: str) -> FT:
    """The description as the page's lead: plain text, with the step page hero's look."""
    return P(
        description,
        id="ku-lead",
        cls="mt-[13px] text-base leading-[1.55] text-foreground/75 max-w-[62ch]",
    )


def _reading_minutes(content_html: str) -> int | None:
    """Minutes to read the lesson body at 150 words a minute; None with no body."""
    word_count = len((content_html or "").split())
    return max(1, round(word_count / 150)) if word_count else None


def _meta_items(
    uid: str,
    reading_minutes: int | None,
    user_uid: str | None,
    status: KuLearningStatus,
    is_pinned: bool,
) -> list[FT]:
    """The reading time, when there is a body, and the signed-in reader's status and pin
    controls; the "·" separator only when both are there."""
    reading: list[FT] = (
        [Span(f"{reading_minutes} min read", cls="font-mono text-xs text-muted-foreground")]
        if reading_minutes is not None
        else []
    )
    controls: list[FT] = (
        [
            render_ku_status_control(uid, status),
            PinButton(entity_uid=EntityUID(uid), is_pinned=is_pinned),
        ]
        if user_uid
        else []
    )
    separator: list[FT] = (
        [Span("·", cls="text-muted-foreground/40")] if reading and controls else []
    )
    return [*reading, *separator, *controls]


def render_ku_status_control(
    uid: str,
    status: KuLearningStatus,
    feedback: str | None = None,
) -> FT:
    """Server-rendered Studying / Understood control shared by initial render and POST swaps.

    Each click posts via HTMX and swaps ``#ku-status-control`` with the server's persisted
    state. The active button is disabled (no client-side clearing / no regression). Optional
    ``feedback`` renders beside the control with ``role="alert"`` on refusals (5-Ku cap,
    already mastered, not found).
    """

    def _btn(label: str, val: Literal["studying", "understood"], endpoint: str) -> FT:
        if status == val:
            return Button(
                label,
                type="button",
                role="radio",
                disabled=True,
                cls="px-2.5 py-1 rounded-md text-xs font-medium transition-colors bg-foreground text-background",
                **{
                    "aria-checked": "true",
                    "data-ku-action": val,
                },
            )
        return Button(
            label,
            type="button",
            role="radio",
            hx_post=endpoint,
            hx_target=f"#{KU_STATUS_CONTROL_ID}",
            hx_swap="outerHTML",
            hx_disabled_elt=f"#{KU_STATUS_CONTROL_ID} button:not([disabled])",
            cls="px-2.5 py-1 rounded-md text-xs font-medium transition-colors text-muted-foreground hover:text-foreground cursor-pointer",
            **{
                "aria-checked": "false",
                "data-ku-action": val,
            },
        )

    parts: list[FT] = [
        Div(
            _btn("Studying", "studying", f"/api/ku/{uid}/mark-studying"),
            _btn("Understood", "understood", f"/api/ku/{uid}/mark-understood"),
            cls="inline-flex items-center rounded-lg border border-border p-0.5 bg-muted shrink-0",
            role="radiogroup",
            **{"aria-label": "Your status with this idea"},
        )
    ]
    if feedback:
        parts.append(
            P(
                feedback,
                role="alert",
                cls="text-xs text-error font-medium m-0 basis-full sm:basis-auto",
            )
        )
    return Div(
        *parts,
        id=KU_STATUS_CONTROL_ID,
        hx_sync="this:drop",
        hx_indicator=f"#{KU_STATUS_CONTROL_ID}",
        cls="inline-flex flex-wrap items-center gap-2",
    )


# ---------------------------------------------------------------------------
# Reading body
# ---------------------------------------------------------------------------


_NOTHING_WRITTEN = "Nothing is written for this idea yet."


def _body(content_html: str, description: str) -> FT | None:
    """The lesson body; with neither a body nor a description, the line saying nothing is
    written yet; with only a description, nothing (the lead is the page's text)."""
    if content_html:
        return Div(NotStr(content_html), cls="skuel-prose mt-7")
    if description:
        return None
    # A plain paragraph, never a ``skuel-prose`` block, so it cannot be read as a lesson body.
    return P(_NOTHING_WRITTEN, cls="mt-7 text-sm text-muted-foreground")


def _end_of_read_marker() -> FT:
    return Div(
        Span(cls="h-px flex-1 bg-border"),
        Icon("check-circle", cls="w-4 h-4 text-muted-foreground/60"),
        Span(cls="h-px flex-1 bg-border"),
        id="ku-end-of-read",
        cls="flex items-center gap-3 my-9",
    )


# ---------------------------------------------------------------------------
# Relationships section
# ---------------------------------------------------------------------------


def _relationships_section(uid: str) -> FT:
    return Section(
        Div(
            "Relationships",
            id="rel-heading",
            cls="font-mono text-11 font-medium tracking-[0.09em] uppercase text-muted-foreground mb-3.5",
        ),
        EntityRelationshipsSection(entity_uid=EntityUID(uid), entity_type="ku"),
        cls="mb-9",
        role="region",
        **{"aria-labelledby": "rel-heading"},
    )


# ---------------------------------------------------------------------------
# Resources section
# ---------------------------------------------------------------------------


def _resources_section(resources: list[CitedResource]) -> FT:
    """Curated Resources this Ku cites (CITES_RESOURCE edges).

    Each chip links to the in-app Resource detail page (the citation click
    destination); the external source link lives there. Parity with the
    PathStep "Resources" section. See ui/library/resource_chip.
    """
    return Section(
        Div(
            "Resources",
            id="res-heading",
            cls="font-mono text-11 font-medium tracking-[0.09em] uppercase text-muted-foreground mb-3.5",
        ),
        Div(
            *[resource_chip(cited) for cited in resources],
            cls="flex flex-wrap gap-2",
        ),
        cls="mb-9",
        role="region",
        **{"aria-labelledby": "res-heading"},
    )


# ---------------------------------------------------------------------------
# Where you can apply this (hub method 3 — signed-in readers only)
# ---------------------------------------------------------------------------

# The kinds method 3 answers with, in reading order: its key, the kind, the label.
_APPLICATION_KINDS: tuple[tuple[str, EntityType, str], ...] = (
    ("tasks", EntityType.TASK, "Tasks"),
    ("goals", EntityType.GOAL, "Goals"),
    ("habits", EntityType.HABIT, "Habits"),
    ("events", EntityType.EVENT, "Events"),
    ("choices", EntityType.CHOICE, "Choices"),
    ("principles", EntityType.PRINCIPLE, "Principles"),
)

_APPLICATION_ID = "ku-apply-fragment"
_SECTION_LABEL_CLS = (
    "font-mono text-11 font-medium tracking-[0.09em] uppercase text-muted-foreground mb-3.5"
)


def _application_placeholder(uid: str) -> FT:
    """Lazy HTMX mount for "Where you can apply this"; the fragment replaces it whole."""
    return Div(
        id=_APPLICATION_ID,
        **{
            "hx-get": f"/explore/ku/{uid}/apply",
            "hx-trigger": "load",
            "hx-swap": "outerHTML",
        },
    )


def _application_section(*body: FT) -> FT:
    return Section(
        Div("Where you can apply this", id="ku-apply-heading", cls=_SECTION_LABEL_CLS),
        *body,
        id=_APPLICATION_ID,
        cls="mb-9",
        role="region",
        **{"aria-labelledby": "ku-apply-heading"},
    )


def render_ku_application_opportunities(
    opportunities: Mapping[str, Sequence[str]], titles: Mapping[str, str]
) -> FT:
    """The reader's activities linked to this Ku, grouped by kind, each linked to its page.

    ``opportunities`` is method 3's answer (``{"tasks": [uid, ...], ...}``); a kind
    with nothing is left out, and nothing at all says so. ``titles`` names each uid;
    a uid without one stands as itself.
    """
    groups = [
        Div(
            Div(label, cls="text-13 font-semibold text-foreground mb-1.5"),
            Ul(
                *[
                    Li(_application_link(entity_type, uid, titles), cls="text-sm")
                    for uid in opportunities[key]
                ],
                cls="space-y-1",
            ),
        )
        for key, entity_type, label in _APPLICATION_KINDS
        if opportunities.get(key)
    ]
    if not groups:
        return _application_section(
            P(
                "Nothing you track is linked to this concept yet — link a task, habit, "
                "goal, choice or principle to it and it shows here.",
                cls="text-sm text-muted-foreground",
            )
        )
    return _application_section(Div(*groups, cls="grid gap-4 sm:grid-cols-2"))


def render_ku_application_error(message: str) -> FT:
    """The section with its client-safe error line, in place of the answer."""
    return _application_section(P(message, cls="text-sm text-muted-foreground"))


def _application_link(entity_type: EntityType, uid: str, titles: Mapping[str, str]) -> FT:
    text = titles.get(uid) or uid
    href = entity_detail_href(entity_type.value, uid)
    if href is None:
        return Span(text, cls="text-foreground")
    return A(text, href=href, cls="text-foreground hover:underline")


# ---------------------------------------------------------------------------
# Related concepts section (vector similarity — read-time lens)
# ---------------------------------------------------------------------------


def _related_placeholder(uid: str) -> FT:
    """Lazy HTMX mount for the Related-concepts section.

    The fragment returns the full section (heading included) or an empty div,
    so an empty/failed lookup leaves no orphaned heading behind.
    """
    return Div(
        id="ku-related-fragment",
        **{
            "hx-get": f"/explore/ku/{uid}/related",
            "hx-trigger": "load",
            "hx-swap": "outerHTML",
        },
    )


def render_ku_related_concepts(related: list[RelatedConceptChip]) -> FT:
    """Related concepts — vector-similar Kus as reading-page chips.

    Read-time lens over embeddings: no edges exist or are created for these
    neighbours. Ordered by similarity (scores not shown); each chip links to
    the neighbour's reading page. Empty input collapses to an empty div so
    the section vanishes entirely rather than rendering a bare heading.
    """
    items = [r for r in related if r.get("uid")]
    if not items:
        return Div(id="ku-related-fragment")
    return Section(
        Div(
            "Related concepts",
            id="ku-related-heading",
            cls="font-mono text-11 font-medium tracking-[0.09em] uppercase text-muted-foreground mb-3.5",
        ),
        Div(
            *[
                A(
                    r.get("title") or r["uid"],
                    href=f"/explore/ku/{r['uid']}",
                    cls=(
                        "inline-flex items-center px-3 py-1.5 rounded-full border "
                        "border-border bg-muted/40 text-13 font-medium "
                        "text-foreground hover:bg-accent hover:text-accent-foreground"
                    ),
                )
                for r in items
            ],
            cls="flex flex-wrap gap-2",
        ),
        id="ku-related-fragment",
        cls="mb-9",
        role="region",
        **{"aria-labelledby": "ku-related-heading"},
    )


__all__ = [
    "KU_STATUS_CONTROL_ID",
    "KuLearningStatus",
    "render_ku_application_error",
    "render_ku_application_opportunities",
    "render_ku_detail_content",
    "render_ku_not_found",
    "render_ku_related_concepts",
    "render_ku_status_control",
]
