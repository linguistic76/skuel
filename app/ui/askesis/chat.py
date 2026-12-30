# skuel-lint: disable-file=SKUEL014 -- source-kind taxonomy (ku|submission|web), not entity_type
"""Askesis chat shell — three-column full-height layout.

Three zones: conversation sidebar · message thread · composer (inline in thread).
POST /askesis/api/submit → HTMX appends (user_bubble, ai_bubble) to #thread-messages.
Alpine: { sidebarOpen } on shell root; { sourcesOpen } per AI message.
"""

import json
from typing import TYPE_CHECKING, Any

from fasthtml.common import FT, A, Button, Div, Form, Option, P, Span, Template, Textarea
from fasthtml.common import Input as FTInput

from core.constants import LLMDefaults
from ui.alpine import js_literal
from ui.canon import CanonSourcesBlock
from ui.components import COMPOSER_FOCUS_RING, Icon, Input, Select
from ui.patterns.chat_shell import (
    CHAT_SHELL_HEIGHT,
    chat_sidebar,
    chat_sidebar_open_default,
    chat_sidebar_set,
)

if TYPE_CHECKING:
    from core.services.canon import CanonSource

# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC: full chat shell
# ─────────────────────────────────────────────────────────────────────────────


def render_askesis_shell(
    username: str = "User",
    learning_scope_label: str = "Your learning",
    nous_topics: list[str] | None = None,
    nous_subtopic_map: dict[str, list[str]] | None = None,
    initial_question: str = "",
    initial_nous: str = "",
    initial_nous_subtopic: str = "",
    model_options: list[tuple[str, str]] | None = None,
) -> Any:
    """
    Full-height 3-column chat surface for /askesis.

    Its height and sidebar are the chat shell's (``ui/patterns/chat_shell.py``).
    Alpine root state: { sidebarOpen, settingsOpen, responseMode, selectedModel,
    selectedNous, selectedNousSubtopic, nousSubtopicMap }. The ``selected*`` /
    ``responseMode`` / ``selectedModel`` fields live on the root so they persist
    across composer submits (the composer isn't re-rendered on send) — each submit
    carries the scope AND the per-conversation model choice.

    ``selectedModel`` is the LLM switcher (claude.ai pattern): a fresh chat opens on
    the app-safe default (``gpt-4o``, restored from localStorage), switching is free
    (the next turn routes to the new model), and reload = fresh chat (Askesis has no
    durable session). ``model_options`` are the ``(value, label)`` models the wired
    caller can serve — an ``x-init`` guard resets a stale/unavailable stored value to
    the default so the hidden field never submits an option the picker can't show.

    ``nous_subtopic_map`` is the graph-derived nous→sub-topics dependency
    (`SearchRouter.nous_subtopic_map`), inlined into x-data so the sub-topic
    selector offers only the chosen topic's sub-topics (Alpine-native — the
    topic can change via the select OR the chip's ×, which fires no DOM change
    event, so an HTMX-on-change swap would miss it). A root ``x-effect`` clears
    a sub-topic the moment it no longer belongs to the selected topic. Empty
    until the vault carries `nous_subtopic:` data, so the selector fails soft
    to nothing (mechanism ships ahead of content).

    Handoff (from /search "Ask"): ``initial_question`` prefills the composer and
    ``initial_nous`` / ``initial_nous_subtopic`` seed the scope INLINE into
    x-data (never from a window global — the settle-phase race would lose it),
    so the scope chip shows. It prefills only — never auto-submits (see
    ``_composer_form``, Kody #545).
    """
    model_ids = [value for value, _ in (model_options or [])]
    return Div(
        _sidebar(username, learning_scope_label),
        _center_panel(
            nous_topics or [], nous_subtopic_map or {}, initial_question, model_options or []
        ),
        cls=f"flex overflow-hidden bg-background {CHAT_SHELL_HEIGHT}",
        **{
            "x-data": (
                "{ sidebarOpen: " + chat_sidebar_open_default() + ", settingsOpen: false,"
                " responseMode: localStorage.getItem('askesis_mode') || 'direct',"
                " selectedModel: localStorage.getItem('askesis_model') || "
                + js_literal(LLMDefaults.CHAT_MODEL)
                + ","
                " selectedNous: " + json.dumps(initial_nous) + ","
                " selectedNousSubtopic: " + json.dumps(initial_nous_subtopic) + ","
                " nousSubtopicMap: " + json.dumps(nous_subtopic_map or {}) + " }"
            ),
            # Reset a stale/unavailable stored model to the safe default (the picker
            # only offers models the caller can serve), then persist every change so
            # the choice survives a reload (per-conversation, claude.ai pattern).
            "x-init": (
                "if (!" + json.dumps(model_ids) + ".includes(selectedModel))"
                " selectedModel = " + js_literal(LLMDefaults.CHAT_MODEL) + ";"
                " $watch('selectedModel', v => localStorage.setItem('askesis_model', v))"
            ),
            # Sub-topics go deeper into ONE topic: whenever the selected topic
            # changes (select or chip x-button), drop a sub-topic that isn't authored
            # under it — otherwise a stale invisible sub-scope would keep
            # constraining every answer.
            "x-effect": (
                "if (selectedNousSubtopic &&"
                " !(nousSubtopicMap[selectedNous] || []).includes(selectedNousSubtopic))"
                " selectedNousSubtopic = ''"
            ),
        },
    )


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC: HTMX message fragments
# ─────────────────────────────────────────────────────────────────────────────


def render_user_message(text: str) -> FT:
    """Right-aligned user bubble — appended to #thread-messages via HTMX beforeend."""
    return Div(
        Div(
            text,
            cls="max-w-[80%] bg-muted rounded-[20px] px-[18px] py-3 text-15 leading-[1.6] text-foreground",
        ),
        cls="flex justify-end px-7 py-2",
    )


def render_assistant_message(
    text: str,
    sources: list[dict] | None = None,
    canon_sources: tuple[CanonSource, ...] | None = None,
) -> FT:
    """Left-aligned AI message with avatar, optional sources accordion, and action bar.

    ``canon_sources`` (ADR-077) renders the shared ``CanonSourcesBlock`` — the
    readings the guided prompt drew on, linked to their Resource pages. A
    distinct block from ``_sources_accordion`` (graph-prereq "Sources & Evidence").
    """
    content_nodes: list[Any] = [
        Div(text, cls="text-15 leading-[1.75] text-foreground/80"),
    ]
    if sources:
        content_nodes.append(_sources_accordion(sources))
    if canon_sources:
        content_nodes.append(CanonSourcesBlock(canon_sources, cls="mt-4"))
    content_nodes.append(_action_bar())

    return Div(
        Div(
            "A",
            cls="w-[30px] h-[30px] rounded-full bg-foreground text-background flex items-center justify-center text-sm font-bold shrink-0",
        ),
        Div(*content_nodes, cls="flex-1 min-w-0"),
        cls="flex gap-4 px-7 py-4",
        **{"x-data": "{ sourcesOpen: true }"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# PRIVATE: sidebar
# ─────────────────────────────────────────────────────────────────────────────


def _sidebar(username: str, learning_scope_label: str) -> Any:
    """The Askesis sidebar (``ui/patterns/chat_shell.py``): the open panel holds the
    conversation list and controls; the rail holds expand, New chat and the avatar."""
    return chat_sidebar(
        panel=[
            _sb_header(),
            _sb_new_chat_btn(),
            _sb_search_field(),
            _sb_history(),
            _sb_account_footer(username, learning_scope_label),
        ],
        rail=[
            Button(
                Icon("panel-left-open", size=16),
                cls="w-8 h-8 flex items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground transition-colors",
                type="button",
                aria_label="Expand sidebar",
                **{"@click": chat_sidebar_set(True)},
            ),
            A(
                Icon("square-pen", size=16, cls="text-foreground/70"),
                href="/askesis",
                cls="w-8 h-8 flex items-center justify-center rounded-lg border border-border hover:bg-muted transition-colors",
                aria_label="New chat",
            ),
            Div(cls="flex-1"),
            Div(
                username[0].upper(),
                cls="w-[30px] h-[30px] rounded-full bg-foreground/10 text-foreground flex items-center justify-center text-sm font-semibold",
            ),
        ],
    )


def _sb_header() -> Any:
    return Div(
        Span("Askesis", cls="text-lg font-bold tracking-tight text-foreground"),
        Button(
            Icon("panel-left-close", size=16),
            cls="w-8 h-8 flex items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground transition-colors",
            type="button",
            aria_label="Collapse sidebar",
            **{"@click": chat_sidebar_set(False)},
        ),
        cls="flex items-center justify-between px-4 py-4",
    )


def _sb_new_chat_btn() -> Any:
    return Div(
        # Askesis keeps no session: a new chat is a fresh page.
        A(
            Icon("square-pen", size=17, cls="text-foreground/70 shrink-0"),
            Span("New chat", cls="text-sm font-semibold text-foreground"),
            href="/askesis",
            cls="w-full flex items-center gap-2 px-3 py-[10px] rounded-[10px] border border-border bg-background hover:bg-muted/50 transition-colors shadow-xs",
        ),
        cls="px-3 pb-3",
    )


def _sb_search_field() -> Any:
    return Div(
        Div(
            Icon(
                "search",
                size=15,
                cls="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none",
            ),
            Input(
                type="search",
                placeholder="Search chats",
                aria_label="Search chats",
                compact=True,
                cls="pl-9",
            ),
            cls="relative",
        ),
        cls="px-3 pb-4",
    )


def _sb_history() -> Any:
    """Scrollable conversation history grouped by recency."""
    return Div(
        Div(
            "Today",
            cls="px-3 py-1 text-11 font-semibold text-muted-foreground uppercase tracking-wider",
        ),
        Div(cls="border-t border-border mx-3 mb-1"),
        P(
            "No conversations yet. Start chatting above.",
            cls="px-4 py-3 text-xs leading-snug text-muted-foreground italic",
        ),
        cls="flex-1 overflow-y-auto",
    )


def _sb_account_footer(username: str, learning_scope_label: str) -> Any:
    return Div(
        _response_mode_panel(),
        Div(
            Div(
                username[0].upper(),
                cls="w-[30px] h-[30px] rounded-full bg-foreground/10 text-foreground flex items-center justify-center text-sm font-semibold shrink-0",
            ),
            Div(
                Div(
                    username,
                    cls="text-13 font-semibold text-foreground leading-tight",
                ),
                Div(
                    learning_scope_label,
                    cls="text-11 text-muted-foreground leading-tight truncate",
                ),
                cls="flex-1 min-w-0",
            ),
            Button(
                Icon("settings-2", size=16, cls="text-muted-foreground"),
                cls="hover:text-foreground transition-colors",
                type="button",
                aria_label="Response mode settings",
                **{"@click": "settingsOpen = !settingsOpen"},
            ),
            cls="flex items-center gap-2 px-4 py-3 border-t border-border",
        ),
        cls="relative",
    )


def _response_mode_panel() -> Any:
    """Response mode picker — floats above the account footer row when settingsOpen."""
    modes = [
        ("direct", "Direct", "Clear, informational answers from your curriculum"),
        (
            "socratic",
            "Socratic",
            "Probes your understanding with questions, doesn't give answers",
        ),
        (
            "exploratory",
            "Exploratory",
            "Guided discovery through scaffolding and connections",
        ),
    ]
    return Div(
        Div(
            Span("Response mode", cls="text-13 font-semibold text-foreground"),
            Button(
                Icon("x", size=14),
                cls="text-muted-foreground hover:text-foreground transition-colors",
                type="button",
                aria_label="Close settings",
                **{"@click": "settingsOpen = false"},
            ),
            cls="flex items-center justify-between mb-2",
        ),
        *[_mode_row(v, label, desc) for v, label, desc in modes],
        cls=(
            "absolute bottom-full left-4 right-4 mb-2 z-50"
            " bg-background border border-border rounded-[10px] shadow-lg p-3"
        ),
        **{
            "x-show": "settingsOpen",
            "x-cloak": True,
            "@click.outside": "settingsOpen = false",
            "x-transition:enter": "transition ease-out duration-150",
            "x-transition:enter-start": "opacity-0 translate-y-1",
            "x-transition:enter-end": "opacity-100 translate-y-0",
        },
    )


def _mode_row(value: str, label: str, desc: str) -> Any:
    return Div(
        # Custom radio circle
        Div(
            Div(
                cls="w-2 h-2 rounded-full bg-foreground",
                **{"x-show": f"responseMode === '{value}'"},
            ),
            cls=(
                "w-4 h-4 rounded-full border border-border flex items-center"
                " justify-center shrink-0 transition-colors"
            ),
            **{":class": f"responseMode === '{value}' ? 'border-foreground' : ''"},
        ),
        Div(
            Div(label, cls="text-13 font-semibold text-foreground leading-tight"),
            Div(desc, cls="text-11 text-muted-foreground leading-snug"),
            cls="flex-1",
        ),
        cls=(
            "flex items-start gap-2.5 px-2.5 py-2 rounded-[8px] cursor-pointer"
            " hover:bg-muted transition-colors"
        ),
        **{
            "@click": (
                f"responseMode = '{value}';"
                f" localStorage.setItem('askesis_mode', '{value}');"
                " settingsOpen = false;"
            ),
            ":class": f"responseMode === '{value}' ? 'bg-muted' : ''",
        },
    )


# ─────────────────────────────────────────────────────────────────────────────
# PRIVATE: center panel (thread + composer)
# ─────────────────────────────────────────────────────────────────────────────


def _center_panel(
    nous_topics: list[str],
    nous_subtopic_map: dict[str, list[str]],
    initial_question: str = "",
    model_options: list[tuple[str, str]] | None = None,
) -> Any:
    return Div(
        _top_bar(model_options or []),
        Div(
            Div(
                id="thread-messages",
                cls="space-y-1 py-[30px]",
            ),
            cls="flex-1 overflow-y-auto max-w-[768px] mx-auto w-full",
            id="thread-scroll",
        ),
        _composer_area(nous_topics, nous_subtopic_map, initial_question),
        cls="flex-1 flex flex-col overflow-hidden",
    )


def _top_bar(model_options: list[tuple[str, str]]) -> Any:
    # claude.ai-style model switcher beside the product label. Phase 1 made the
    # OpenAI-backed LLMService multi-provider, so this choice actually routes now —
    # options come from the wired caller (dev with no Anthropic key shows only OpenAI
    # models). The earlier "Sonnet 4.5" button was prototype chrome (wrong model,
    # wrong provider, dead chevron); this is its real replacement.
    return Div(
        Div(
            Span("Askesis", cls="text-15 font-semibold text-foreground px-3 py-1.5"),
            _model_select(model_options),
            cls="flex items-center gap-1",
        ),
        Div(
            _icon_ghost_btn("share", "Share"),
            _icon_ghost_btn("more-horizontal", "More options"),
            cls="flex items-center gap-1",
        ),
        cls="flex items-center justify-between px-5 shrink-0 border-b border-border",
        style="height:56px;",
    )


def _model_select(model_options: list[tuple[str, str]]) -> Any:
    """Model switcher bound to root ``selectedModel`` — the per-conversation choice.

    Options come from the wired caller (``available_chat_models``), so a surface
    with no Anthropic adapter (dev) offers only OpenAI models. Rendered only when the
    list is non-empty — fails soft to no control, exactly like the NOUS scope select.
    """
    if not model_options:
        return None
    return Select(
        *[Option(label, value=value) for value, label in model_options],
        aria_label="Model",
        compact=True,
        full_width=False,
        cls="cursor-pointer",
        **{"x-model": "selectedModel"},
    )


def _composer_area(
    nous_topics: list[str], nous_subtopic_map: dict[str, list[str]], initial_question: str = ""
) -> Any:
    return Div(
        Div(
            _nous_scope_chip(),
            _composer_form(nous_topics, nous_subtopic_map, initial_question),
            P(
                "Askesis answers from the Path Steps you're studying, citing its sources. Verify anything important.",
                cls="text-center text-11 text-muted-foreground mt-2 px-4",
            ),
            cls="max-w-[768px] mx-auto w-full px-4",
        ),
        cls="shrink-0 pb-4 pt-2",
    )


def _nous_scope_chip() -> Any:
    """Visible chip showing the active NOUS scope — bound to root ``selectedNous``.

    Hidden (x-show) until a topic is picked. The × clears the scope.
    """
    return Div(
        Span("Scoped to", cls="text-muted-foreground"),
        Span(
            "",
            cls="font-semibold text-strength-core dark:text-violet-300",
            **{"x-text": "selectedNous"},
        ),
        Button(
            Icon("x", size=12),
            type="button",
            aria_label="Clear topic scope",
            cls="ml-0.5 text-muted-foreground hover:text-foreground",
            **{"@click": "selectedNous = ''"},
        ),
        cls=(
            "flex items-center gap-1.5 w-fit mx-auto mb-2 px-3 py-1 rounded-[18px] text-xs"
            " bg-violet-50 dark:bg-violet-400/10 border border-violet-200 dark:border-violet-400/30"
        ),
        **{"x-show": "selectedNous", "x-cloak": True},
    )


def _nous_scope_select(nous_topics: list[str]) -> Any:
    """Native NOUS topic picker bound to root ``selectedNous`` via x-model.

    Empty option = no scope (answer draws from all topics). Rendered only when
    the vocabulary is available (fails soft to no control on an empty list).
    """
    if not nous_topics:
        return None
    options = [Option("All topics", value="")]
    options.extend(Option(topic, value=topic) for topic in nous_topics)
    return Select(
        *options,
        aria_label="Scope answer to a NOUS topic",
        compact=True,
        full_width=False,
        cls="cursor-pointer max-w-[160px]",
        **{"x-model": "selectedNous"},
    )


def _nous_subtopic_scope_select(nous_subtopic_map: dict[str, list[str]]) -> Any:
    """Native NOUS sub-topic picker (2nd level), dependent on the selected topic.

    Sub-topics go deeper into ONE topic, so the control is disabled until a
    topic is picked, and its options render client-side (Alpine ``x-for``) from
    the root ``nousSubtopicMap`` scoped to ``selectedNous`` — Alpine-native
    because the topic also changes via the chip's × (plain state write, no DOM
    change event for an HTMX trigger to catch). ``:selected`` re-asserts a
    seeded/kept value after ``x-for`` renders the options (``x-model`` alone
    applies before the dynamic options exist and would silently drop it).

    Rendered only when the dependency map has entries — fails soft to no
    control, exactly like ``_nous_scope_select``. Option labels are the raw
    kebab-case slugs, matching the topic picker.
    """
    if not nous_subtopic_map:
        return None
    return Select(
        Option(
            value="",
            **{"x-text": "selectedNous ? 'All sub-topics' : 'Pick a topic first'"},
        ),
        Template(
            Option(
                **{
                    ":value": "sub",
                    "x-text": "sub",
                    ":selected": "selectedNousSubtopic === sub",
                }
            ),
            **{"x-for": "sub in (nousSubtopicMap[selectedNous] || [])", ":key": "sub"},
        ),
        aria_label="Scope answer to a NOUS sub-topic",
        compact=True,
        full_width=False,
        cls="cursor-pointer max-w-[160px]",
        **{"x-model": "selectedNousSubtopic", ":disabled": "!selectedNous"},
    )


def _composer_form(
    nous_topics: list[str], nous_subtopic_map: dict[str, list[str]], initial_question: str = ""
) -> Any:
    # Scope hidden field is Alpine-bound (:value="selectedNous") — the single
    # source of truth, always in sync with the chip/selector at submit time.
    # (No server-side `value`: it would become reset()'s default; and there is no
    # auto-run race to guard against — see the after-request note below.)
    nous_attrs: dict[str, Any] = {":value": "selectedNous"}

    # SECURITY: the /search "Ask" handoff PREFILLS the question + seeds the scope
    # but NEVER auto-submits. A crafted GET /askesis?question=... must not run a
    # prompt in a logged-in victim's session (quota burn / prompt against their
    # knowledge base). The user reviews the prefilled question (scope chip shown)
    # and clicks Send — the default form submit, no `load` trigger. (Kody #545.)
    form_extras: dict[str, Any] = {
        # Clear ONLY the message textarea after a send — NOT this.reset(). reset()
        # restores every field to its server default, desyncing the Alpine-bound
        # hidden fields (mode/nous): e.g. after clearing the scope chip, reset()
        # would restore the handoff nous and silently re-scope the next message
        # (Codex #545 P2). Leaving the :value bindings authoritative avoids that.
        # With no answer from the server (status 0) the question stays, to be sent again.
        "hx-on::after-request": (
            "var ta=this.querySelector('textarea');"
            " if(ta && event.detail.xhr.status){ta.value='';ta.style.height='auto';}"
            " var s=document.getElementById('thread-scroll'); if(s){s.scrollTop=s.scrollHeight;}"
        ),
    }

    # Composer affordances. Enter sends (Shift+Enter = newline) — requestSubmit()
    # fires a real submit event so HTMX's hx-post handles it AND `required`
    # validation still runs. This is a USER keystroke, not an auto-run, so it
    # keeps the "never auto-submit a handoff" guarantee above intact.
    # isComposing / keyCode 229 guard: with a CJK IME, Enter COMMITS the active
    # composition — never treat that Enter as a send, or the box is unusable for
    # Japanese/Chinese/Korean input.
    textarea_extras: dict[str, str | bool] = {
        "onkeydown": (
            "if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing&&event.keyCode!==229)"
            "{event.preventDefault();this.form.requestSubmit();}"
        ),
    }
    # Handoff arrival (/search "Ask"): focus the prefilled question, size the box
    # to its content, and drop the cursor at the end so a single Enter sends it.
    if initial_question:
        textarea_extras["autofocus"] = True
        textarea_extras["x-init"] = (
            "$el.style.height='auto';"
            "$el.style.height=Math.min($el.scrollHeight,200)+'px';"
            "$el.focus();"
            "$el.setSelectionRange($el.value.length,$el.value.length)"
        )

    return Form(
        FTInput(type="hidden", name="mode", **{":value": "responseMode"}),
        # The per-conversation model choice rides every submit (bound to root state);
        # switching the top-bar picker changes only the NEXT turn.
        FTInput(type="hidden", name="model", **{":value": "selectedModel"}),
        # Hidden fields carry the active scope with every submit (bound to root state).
        FTInput(type="hidden", name="nous", **nous_attrs),
        FTInput(type="hidden", name="nous_subtopic", **{":value": "selectedNousSubtopic"}),
        # Raw by design: the composer is borderless inside the form's box, which
        # carries the border and the focus ring.
        Textarea(
            # Server-rendered prefill for the handoff question (empty otherwise).
            initial_question,
            placeholder="Ask about your learning…",
            aria_label="Ask about your learning",
            name="message",
            rows=1,
            cls="w-full border-none outline-hidden bg-transparent resize-none text-15 leading-[1.6] text-foreground placeholder:text-muted-foreground",
            style="max-height:200px; overflow:hidden;",
            oninput="this.style.height='auto'; this.style.height=Math.min(this.scrollHeight,200)+'px'",
            required=True,
            **textarea_extras,
        ),
        Div(
            Div(
                _circle_btn("plus", "Attach", bordered=True),
                _kb_pill(),
                _nous_scope_select(nous_topics),
                _nous_subtopic_scope_select(nous_subtopic_map),
                cls="flex flex-wrap items-center gap-2 min-w-0",
            ),
            Div(
                _circle_btn("mic", "Dictate"),
                _send_btn(),
                cls="flex items-center gap-2 shrink-0",
            ),
            cls="flex items-end justify-between gap-2 mt-2",
        ),
        cls=(
            "border border-border rounded-[25px] px-[18px] pt-[9px] pb-[9px] bg-background "
            f"shadow-md {COMPOSER_FOCUS_RING}"
        ),
        hx_post="/askesis/api/submit",
        hx_target="#thread-messages",
        hx_swap="beforeend",
        **form_extras,
    )


def _kb_pill() -> Any:
    return Button(
        Icon("book-open-text", size=14, cls="shrink-0 text-strength-core dark:text-violet-300"),
        Span("Knowledge base", cls="text-13 font-semibold text-strength-core dark:text-violet-300"),
        cls=(
            "flex items-center gap-1.5 px-3 py-1.5 rounded-[18px] transition-colors"
            " bg-violet-50 dark:bg-violet-400/10 border border-violet-200 dark:border-violet-400/30"
        ),
        type="button",
    )


def _send_btn() -> Any:
    return Button(
        Icon("arrow-up", size=16, cls="text-background"),
        cls="w-[34px] h-[34px] rounded-full flex items-center justify-center bg-foreground hover:bg-foreground/80 transition-colors",
        type="submit",
        aria_label="Send message",
        title="Send (Enter)",
    )


# ─────────────────────────────────────────────────────────────────────────────
# PRIVATE: sources accordion
# ─────────────────────────────────────────────────────────────────────────────


def _sources_accordion(sources: list[dict]) -> Any:
    """Collapsible sources panel. Uses sourcesOpen from the parent AI message x-data."""
    count = len(sources)
    kb_count = sum(1 for s in sources if s.get("kind") in ("ku", "submission"))
    web_count = count - kb_count
    caption_parts: list[str] = []
    if kb_count:
        caption_parts.append(f"{kb_count} from your knowledge base")
    if web_count:
        caption_parts.append(f"{web_count} web")
    caption = " · ".join(caption_parts)

    return Div(
        Button(
            Div(
                Icon("book-open-text", size=16, cls="text-strength-core shrink-0"),
                Span("Sources", cls="text-13 font-semibold text-foreground"),
                Span(
                    str(count),
                    cls="text-11 font-mono px-2 py-0.5 rounded-[20px] bg-muted text-muted-foreground",
                ),
                cls="flex items-center gap-1.5",
            ),
            Div(
                (Span(caption, cls="text-xs text-muted-foreground mr-2") if caption else None),
                Div(
                    Icon(
                        "chevron-down",
                        size=16,
                        cls="text-muted-foreground transition-transform duration-200",
                    ),
                    **{":class": "sourcesOpen ? '' : '-rotate-90'"},
                ),
                cls="flex items-center",
            ),
            cls="w-full flex items-center justify-between px-4 py-3 hover:bg-muted/50 transition-colors",
            type="button",
            **{"@click": "sourcesOpen = !sourcesOpen"},
        ),
        Div(
            *[_source_card(i + 1, s) for i, s in enumerate(sources)],
            cls="border-t border-border",
            **{"x-show": "sourcesOpen", "x-cloak": True},
        ),
        cls="rounded-[13px] border border-border mt-5 overflow-hidden",
    )


def _source_card(n: int, source: dict) -> Any:
    kind = source.get("kind", "web")
    title = source.get("title", "Untitled")
    snippet = source.get("snippet", "")
    origin = source.get("origin", "")

    if kind == "ku":
        icon = Icon("gem", size=14, cls="text-strength-core shrink-0")
    elif kind == "submission":
        icon = Icon("file-text", size=14, cls="text-strength-strong shrink-0")
    else:
        icon = Icon("globe", size=14, cls="text-muted-foreground shrink-0")

    title_row: list[Any] = [
        icon,
        Span(title, cls="text-13 font-semibold text-foreground truncate"),
    ]
    if kind == "web" and source.get("url"):
        title_row.append(Icon("arrow-up-right", size=13, cls="text-muted-foreground shrink-0"))

    return Div(
        Div(
            str(n),
            cls="w-[21px] h-[21px] rounded-[6px] flex items-center justify-center text-11 font-semibold font-mono bg-muted text-muted-foreground shrink-0",
        ),
        Div(
            Div(*title_row, cls="flex items-center gap-1.5"),
            (
                P(
                    snippet,
                    cls="text-xs text-muted-foreground leading-normal line-clamp-2 mt-0.5",
                )
                if snippet
                else None
            ),
            (
                Span(origin, cls="text-11 text-muted-foreground font-mono mt-1 block")
                if origin
                else None
            ),
        ),
        cls="flex gap-3 px-3 py-[11px] hover:bg-muted/50 transition-colors",
    )


# ─────────────────────────────────────────────────────────────────────────────
# PRIVATE: action bar + UI atoms
# ─────────────────────────────────────────────────────────────────────────────


def _action_bar() -> Any:
    return Div(
        _icon_ghost_btn("copy", "Copy"),
        _icon_ghost_btn("thumbs-up", "Good answer"),
        _icon_ghost_btn("thumbs-down", "Bad answer"),
        _icon_ghost_btn("refresh-cw", "Regenerate"),
        cls="flex items-center gap-0.5 mt-3",
    )


def _icon_ghost_btn(icon: str, label: str) -> Any:
    return Button(
        Icon(icon, size=15),
        cls="w-[30px] h-[30px] flex items-center justify-center rounded-[7px] text-muted-foreground hover:bg-muted hover:text-foreground transition-colors",
        type="button",
        aria_label=label,
    )


def _circle_btn(icon: str, label: str, bordered: bool = False) -> Any:
    border_cls = "border border-border" if bordered else ""
    return Button(
        Icon(icon, size=16),
        cls=f"w-[34px] h-[34px] rounded-full flex items-center justify-center text-muted-foreground hover:bg-muted transition-colors {border_cls}".strip(),
        type="button",
        aria_label=label,
    )
