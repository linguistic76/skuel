"""Journals UI — DNWF workflow page and HTMX stage fragments."""

from typing import TYPE_CHECKING, Any

from fasthtml.common import (
    FT,
    A,
    Button,
    Div,
    Form,
    Input,
    Label,
    Option,
    P,
    Span,
)
from fasthtml.common import Textarea as FTTextarea

from core.constants import LLMDefaults
from ui.canon import CanonSourcesBlock
from ui.components import (
    COMPOSER_FOCUS_RING,
    ButtonT,
    Card,
    CardBody,
    CardHeader,
    CardTitle,
    Select,
    TextArea,
)
from ui.components import Button as StyledButton


def ModelControl(model: str, model_options: list[tuple[str, str]] | None) -> Any:
    """The per-conversation model control for a discussion form/composer.

    A visible ``<select name="model">`` when options are available (the typed
    discussion surfaces — start form + composer); a hidden field carrying the
    resolved model otherwise (the DNWF file/audio door, which has no picker per
    the switcher contract). Either way ``model`` rides the submit, so
    ``/journals/start``, ``/journals/follow-up`` and ``/journals/save`` all receive
    the choice. Switching is free — because the composer form is never reset
    between turns, the select keeps its value and the next turn uses it.
    """
    current = model or LLMDefaults.CHAT_MODEL
    if not model_options:
        return Input(type="hidden", name="model", value=current)
    return Select(
        *[
            Option(label, value=value, selected=(value == current))
            for value, label in model_options
        ],
        name="model",
        aria_label="Model",
        compact=True,
        full_width=False,
        cls="cursor-pointer",
    )


if TYPE_CHECKING:
    from core.models.conversation import ConversationTurn
    from core.models.enums.user_enums import JournalMode
    from core.services.canon import CanonSource
    from core.services.journal.suggestion import SuggestedActivity

# ------------------------------------------------------------------
# Page (GET /journals)
# ------------------------------------------------------------------


def _LoadingIndicator() -> Any:
    return Div(
        P("Processing…", cls="text-sm text-muted-foreground mt-3"),
        id="journal-loading",
        cls="htmx-indicator",
    )


# ------------------------------------------------------------------
# Private chat helpers
# ------------------------------------------------------------------


def _UserBubble(text: str) -> Any:
    """Right-aligned user message bubble appended to #journal-thread."""
    return Div(
        Div(
            text,
            cls=(
                "max-w-[80%] bg-muted rounded-[20px] px-[18px] py-3"
                " text-15 leading-[1.6] text-foreground whitespace-pre-wrap"
            ),
        ),
        cls="flex justify-end py-2",
    )


def _AiBubble(label: str, text: str) -> Any:
    """Left-aligned AI response bubble with avatar, prose, and copy action.

    Each bubble carries its own Alpine copy-state scope — multiple bubbles
    in the same thread each manage their own clipboard toggle independently.
    """
    import json as _json

    from ui.components import Icon

    alpine_data = (
        "{ copied: false,"
        f" responseText: {_json.dumps(text)},"
        "  copy() { navigator.clipboard.writeText(this.responseText)"
        "    .then(() => { this.copied = true;"
        "      setTimeout(() => this.copied = false, 2000); }); } }"
    )

    return Div(
        # Avatar
        Div(
            "J",
            cls=(
                "w-[30px] h-[30px] rounded-full bg-foreground text-background"
                " flex items-center justify-center text-sm font-bold shrink-0"
            ),
        ),
        # Content
        Div(
            Span(label, cls="text-13 font-semibold text-muted-foreground"),
            P(
                text,
                cls="text-15 leading-[1.75] text-foreground whitespace-pre-wrap mt-1",
            ),
            # Copy action
            Div(
                Button(
                    Icon("copy", size=15),
                    type="button",
                    aria_label="Copy response",
                    cls=(
                        "w-[30px] h-[30px] flex items-center justify-center rounded-[7px]"
                        " text-muted-foreground hover:bg-muted hover:text-foreground"
                        " transition-colors"
                    ),
                    **{"@click": "copy()"},  # boundary: fasthtml-elements
                ),
                Span(
                    "Copied!",
                    cls="text-xs text-success",
                    **{"x-show": "copied", "x-cloak": True},  # boundary: fasthtml-elements
                ),
                cls="flex items-center gap-2 mt-3",
            ),
            cls="flex-1 min-w-0",
        ),
        cls="flex gap-4 py-4",
        **{"x-data": alpine_data},
    )


def SessionBackedComposer(
    title: str,
    mode_value: str,
    *,
    session_id: str,
    is_founder: bool = False,
    canon_book_uids: tuple[str, ...] = (),
    summon_canon: bool = False,
    summon_vault: bool = False,
    model: str = LLMDefaults.CHAT_MODEL,
    model_options: list[tuple[str, str]] | None = None,
) -> FT:
    """Just the session-backed composer (``id=journal-composer``) — the *Save* swap.

    ``POST /journals/save`` swaps this in for the ephemeral composer once a chat
    is saved, so further turns append to the stored session (ADR-078 §5). ``model``
    is the saved per-conversation choice the picker restores.
    """
    return _Composer(
        title,
        mode_value,
        session_id=session_id,
        is_founder=is_founder,
        canon_book_uids=canon_book_uids,
        summon_canon=summon_canon,
        summon_vault=summon_vault,
        model=model,
        model_options=model_options,
    )


def _SaveAffordance(session_id: str, transcript_json: str) -> Any:
    """The composer's Save control (ADR-078 §5) — one of three states.

    - **Saved** (``session_id`` set): a static "Saved ✓" pill; the chat is
      already session-backed, so re-saving is a no-op (un-save = the revisit
      row's delete).
    - **Save this chat** (``transcript_json`` set, unsaved): the single explicit
      persistence button — POSTs the ephemeral transcript to ``/journals/save``,
      which swaps this whole composer for its session-backed shape.
    - **None** (neither — the flat file/DNWF door, PR1): no Save yet (PR2 adds it).
    """
    from ui.components import Icon

    if session_id:
        return Span(
            Icon("check", size=14),
            Span("Saved"),
            cls="inline-flex items-center gap-1 text-13 text-success font-medium",
        )
    if transcript_json:
        return Button(
            "Save this chat",
            type="button",
            aria_label="Save this chat",
            hx_post="/journals/save",
            hx_include="closest form",
            hx_target="#journal-composer",
            hx_swap="outerHTML",
            # Save and follow-up are mutually exclusive (Codex #638 P2, both
            # directions): whichever is in flight, the other is DROPPED —
            # ``hx-sync`` on the shared #journal-composer slot is the hard
            # guarantee (a mid-request save can't persist a transcript missing the
            # just-sent pair; a mid-save follow-up can't be lost to the ephemeral
            # path). ``busy`` mirrors that as a visual disable of both buttons.
            hx_sync="#journal-composer:drop",
            **{
                "x-bind:disabled": "busy",
                ":style": "busy ? 'opacity:0.4;pointer-events:none' : ''",
            },
            cls=(
                "text-13 text-muted-foreground hover:text-foreground"
                " underline underline-offset-2 decoration-dotted cursor-pointer"
                " bg-transparent border-0 p-0"
            ),
        )
    return None


def _Composer(
    title: str,
    mode_value: str,
    *,
    session_id: str = "",
    transcript_json: str = "",
    is_founder: bool = False,
    canon_book_uids: tuple[str, ...] = (),
    summon_canon: bool = False,
    summon_vault: bool = False,
    model: str = LLMDefaults.CHAT_MODEL,
    model_options: list[tuple[str, str]] | None = None,
) -> FT:
    """Sticky follow-up form pinned at the bottom of #journal-workspace.

    Two memory shapes, selected by ``session_id`` (ADR-078 §5):

    - **Session-backed** (``session_id`` set — a *saved* discussion): the composer
      carries only the ``session_id``; memory lives in Neo4j
      (:ConversationSession/:ConversationTurn) and the footer shows "Saved ✓".
    - **Ephemeral structured** (no ``session_id`` — every unsaved discussion, both
      doors): a hidden ``transcript_json`` field (id ``journal-transcript``)
      carries the ordered ``{role, content}`` pairs the follow-up route grows via
      an OOB swap; the footer shows *Save this chat*. This dies on reload — the
      ephemeral default. (The typed door opens on the entry→reply pair; the
      file/audio + DNWF doors open on the source→output pair, decision 3.)

    ``is_founder`` renders the "Summon the canon shelf" dial — the quote-on-demand
    surface (ADR-076). Because the composer form is never reset between turns
    (only the textarea is cleared), a checked box persists across follow-ups.

    ``canon_book_uids`` is the discussion's opening book scope (C3); it rides a
    hidden CSV field so every follow-up stays scoped to the same shelf the
    session chose. ``summon_canon`` / ``summon_vault`` pre-check the dials — the
    door's opening grounding (so a Save records the true source selection), or a
    continued session's restored last selection (C3).
    """
    from ui.components import Icon

    # Saved → session id (memory in Neo4j); unsaved → the transcript_json
    # accumulator the OOB swap grows. There is no flat accumulator any more —
    # every unsaved discussion (both doors) is structured (One Path Forward, PR2).
    if session_id:
        context_inputs = [Input(type="hidden", name="session_id", value=session_id)]
    else:
        context_inputs = [
            Input(
                id="journal-transcript",
                type="hidden",
                name="transcript_json",
                value=transcript_json,
            )
        ]

    save_affordance = _SaveAffordance(session_id, transcript_json)

    return Form(
        *context_inputs,
        Input(type="hidden", name="title", value=title),
        Input(type="hidden", name="journal_mode", value=mode_value),
        Input(type="hidden", name="canon_book_uids", value=",".join(canon_book_uids)),
        # The per-conversation model rides every follow-up / Save. A hidden field on
        # the DNWF door (no picker); a visible <select> on the typed discussion.
        *((ModelControl(model, model_options),) if not model_options else ()),
        Div(
            # Raw by design: the composer is borderless inside its own box, which
            # carries the border and the focus ring.
            FTTextarea(
                placeholder="Follow up on this response…",
                name="user_reply",
                rows="3",
                required=True,
                aria_label="Follow up on this response",
                cls=(
                    "w-full border-none outline-hidden bg-transparent resize-none"
                    " text-15 leading-[1.6] text-foreground"
                    " placeholder:text-muted-foreground"
                ),
            ),
            Div(
                # Left cluster: the model switcher (typed discussion only — the
                # DNWF door renders a hidden field above instead), FOUNDER
                # grounding dials (canon ADR-076 → quote + cite the shelf; vault →
                # the user's own non-private notes) and the Save affordance
                # (ADR-078 §5). Unchecked/absent dials → FastHTML binds the flag
                # False. A plain Span placeholder when not FOUNDER keeps the cluster
                # (and the Save link) left-aligned.
                Div(
                    *((ModelControl(model, model_options),) if model_options else ()),
                    (
                        Div(
                            Label(
                                Input(
                                    type="checkbox",
                                    name="summon_canon",
                                    value="true",
                                    checked=summon_canon,
                                    cls="mr-1.5 align-middle",
                                ),
                                "Summon the canon shelf",
                                cls=(
                                    "flex items-center text-13 text-muted-foreground"
                                    " cursor-pointer select-none"
                                ),
                            ),
                            Label(
                                Input(
                                    type="checkbox",
                                    name="summon_vault",
                                    value="true",
                                    checked=summon_vault,
                                    cls="mr-1.5 align-middle",
                                ),
                                "Draw on my vault",
                                cls=(
                                    "flex items-center text-13 text-muted-foreground"
                                    " cursor-pointer select-none"
                                ),
                            ),
                            cls="flex items-center gap-4",
                        )
                        if is_founder
                        else Span()
                    ),
                    *((save_affordance,) if save_affordance is not None else ()),
                    cls="flex items-center gap-4",
                ),
                Div(
                    P(
                        "Thinking…",
                        id="journal-reply-loading",
                        cls="text-sm text-muted-foreground htmx-indicator",
                    ),
                    Button(
                        Icon("arrow-up", size=16, cls="text-background"),
                        type="submit",
                        aria_label="Send follow-up",
                        # Disabled while a save is in flight so a mid-save reply
                        # can't slip out on the ephemeral path (Codex #638 P2);
                        # hx-sync on the form is the hard guarantee behind it.
                        **{
                            "x-bind:disabled": "busy",
                            ":style": "busy ? 'opacity:0.4;pointer-events:none' : ''",
                        },
                        cls=(
                            "w-[34px] h-[34px] rounded-full flex items-center justify-center"
                            " bg-foreground hover:bg-foreground/80 transition-colors"
                        ),
                    ),
                    cls="flex items-center gap-3",
                ),
                cls="flex items-center justify-between gap-3 mt-2",
            ),
            cls=(
                "border border-border rounded-[25px] px-[18px] pt-3 pb-3 bg-background shadow-xs "
                f"{COMPOSER_FOCUS_RING}"
            ),
        ),
        id="journal-composer",
        hx_post="/journals/follow-up",
        hx_target="#journal-thread",
        hx_swap="beforeend",
        hx_indicator="#journal-reply-loading",
        # Follow-up and Save are mutually exclusive: whichever request from this
        # composer is in flight, the other is dropped (Codex #638 P2, both races).
        hx_sync="#journal-composer:drop",
        # After a FOLLOW-UP, clear the textarea and scroll the thread to the
        # bottom. Guard on the request origin (``event.detail.elt === this``, the
        # form) so a Save request bubbling through this same form does NOT wipe an
        # unsent draft when Save fails and keeps the composer (Codex #638 P3).
        # Do NOT call form.reset() — that would clobber the OOB-updated hidden inputs.
        # With no answer from the server (status 0) the text stays, to be sent again.
        hx_on__after_request=(
            "if(event.detail.elt===this && event.detail.xhr.status){"
            "this.querySelector('textarea').value='';"
            "var s=document.getElementById('journal-thread');"
            "if(s){s.scrollTop=s.scrollHeight;}"
            "}"
        ),
        cls="border-t border-border px-6 py-4 bg-background shrink-0",
        # ``busy`` is the visual mirror of hx-sync: true while EITHER the follow-up
        # or the Save request is in flight (both bubble their htmx events to this
        # form), disabling both the send and Save buttons until it settles.
        **{
            "x-data": "{ busy: false }",
            "@htmx:before-request": "busy = true",
            "@htmx:after-request": "busy = false",
        },
    )


# ------------------------------------------------------------------
# Stage fragments (returned as HTMX swaps to #journal-workspace)
# ------------------------------------------------------------------


def TranscriptReviewFragment(transcript: str, title: str) -> Any:
    """FOUNDER tier: transcript review card shown after audio transcription.

    The user reviews the transcript, then clicks "Scribe →" to begin the
    DNWF interactive workflow (Stage 1 → review → Stage 2 → review → Stage 3).
    """
    return Div(
        Card(
            CardHeader(CardTitle("Transcript")),
            CardBody(
                P(
                    transcript or "(empty transcript)",
                    cls="text-sm whitespace-pre-wrap leading-relaxed font-mono",
                ),
            ),
            cls="mb-6",
        ),
        Form(
            Input(type="hidden", name="raw_entry", value=transcript),
            Input(type="hidden", name="title", value=title),
            StyledButton(
                "Scribe →",
                cls=ButtonT.default,
                hx_post="/journals/stage1",
                hx_target="#journal-workspace",
                hx_swap="outerHTML",
                hx_include="closest form",
                hx_indicator="#journal-loading",
            ),
            _LoadingIndicator(),
        ),
        id="journal-workspace",
        cls="p-6",
    )


def Stage1Fragment(raw_entry: str, title: str, scribe_output: str) -> FT:
    """Fragment returned after Stage 1 — Scribe completes."""
    return Div(
        Card(
            CardHeader(CardTitle("Stage 1 — Scribe")),
            CardBody(
                P(
                    scribe_output,
                    cls="text-sm whitespace-pre-wrap leading-relaxed",
                ),
            ),
            cls="mb-6",
        ),
        _ReviewGate(
            stage_target=2,
            hidden_fields={
                "raw_entry": raw_entry,
                "title": title,
                "scribe_output": scribe_output,
            },
            post_url="/journals/stage2",
            next_label="Thought Partner →",
            review_placeholder="Add notes for the Thought Partner (optional)…",
        ),
        id="journal-workspace",
        cls="p-6",
    )


def Stage2Fragment(
    raw_entry: str,
    title: str,
    scribe_output: str,
    thought_partner_output: str,
) -> FT:
    """Fragment returned after Stage 2 — Thought Partner completes."""
    return Div(
        Card(
            CardHeader(CardTitle("Stage 2 — Thought Partner")),
            CardBody(
                P(
                    thought_partner_output,
                    cls="text-sm whitespace-pre-wrap leading-relaxed",
                ),
            ),
            cls="mb-6",
        ),
        _ReviewGate(
            stage_target=3,
            hidden_fields={
                "raw_entry": raw_entry,
                "title": title,
                "scribe_output": scribe_output,
                "thought_partner_output": thought_partner_output,
            },
            post_url="/journals/stage3",
            next_label="What Is Related →",
            review_placeholder="Reactions or corrections before Stage 3 (optional)…",
        ),
        id="journal-workspace",
        cls="p-6",
    )


def Stage3Fragment(
    raw_entry: str,
    title: str,
    related_output: str,
    is_founder: bool = False,
    transcript_json: str = "",
    summon_canon: bool = False,
    summon_vault: bool = False,
) -> FT:
    """Fragment returned after Stage 3 — What Is Related completes.

    Includes an ephemeral follow-up composer (ADR-078 §5) so the user can keep
    talking after the DNWF completes, and *Save this chat* to keep it. The
    opening pair is source→output (``transcript_json`` = the original entry as the
    user turn, the Stage 3 output as the assistant turn — built by the route).
    ``is_founder`` gates the composer's canon dials; ``summon_canon`` /
    ``summon_vault`` carry the run's grounding so a Save records it (decision 4).
    """
    from core.models.enums.user_enums import JournalMode

    resolved = JournalMode.default()

    return Div(
        Div(
            _AiBubble("Stage 3 — What Is Related", related_output),
            SuggestedActivitiesContainer(raw_entry),
            id="journal-thread",
            cls="flex-1 overflow-y-auto p-6 space-y-6",
        ),
        Div(
            A(
                "Process another file",
                href="/journals",
                cls=(
                    "text-13 text-muted-foreground hover:text-foreground"
                    " transition-colors no-underline"
                ),
            ),
            _Composer(
                title,
                resolved.value,
                transcript_json=transcript_json,
                is_founder=is_founder,
                summon_canon=summon_canon,
                summon_vault=summon_vault,
            ),
            cls="shrink-0",
        ),
        id="journal-workspace",
        cls="flex flex-col h-full",
    )


def StandardResponseFragment(
    raw_entry: str,
    title: str,
    response_output: str,
    transcript_json: str,
    mode: JournalMode | None = None,
    is_founder: bool = False,
    sources: tuple[CanonSource, ...] | None = None,
    canon_book_uids: tuple[str, ...] = (),
    summon_canon: bool = False,
    summon_vault: bool = False,
    model: str = LLMDefaults.CHAT_MODEL,
    model_options: list[tuple[str, str]] | None = None,
) -> Any:
    """Growing chat thread — opening discussion response with sticky composer.

    The workspace is a flex column with a scrollable #journal-thread and a
    sticky #journal-composer. Follow-ups append new bubbles via
    hx-swap="beforeend" on #journal-thread. ``is_founder`` gates the composer's
    canon/vault dials (ADR-076). ``sources`` (canon books + vault notes the
    grounded opening drew on) render as a clickable citation block under the
    reply, matching the follow-up surface. ``canon_book_uids`` seeds the
    composer so follow-ups keep the session's book scope (C3).

    ``transcript_json`` seeds the composer's ephemeral accumulator (ADR-078 §5):
    the opening user/assistant pair as ordered ``{role, content}`` JSON. The
    discussion is NOT saved — it lives only client-side until the user presses
    *Save this chat* (the composer's Save affordance).

    ``summon_canon`` / ``summon_vault`` pre-check the composer's dials to match the
    opening grounding, so a subsequent *Save* records the source selection the
    door actually used (not an off-by-default one).
    """
    from core.models.enums.user_enums import JournalMode

    resolved = mode or JournalMode.default()
    label = (
        "Daily Notes Workflow" if mode is None else f"Journal Response — {resolved.display_label()}"
    )

    return Div(
        Div(
            _AiBubble(label, response_output),
            *((CanonSourcesBlock(sources, cls="ml-[46px] -mt-2 mb-1"),) if sources else ()),
            SuggestedActivitiesContainer(raw_entry),
            id="journal-thread",
            cls="flex-1 overflow-y-auto p-6 space-y-6",
        ),
        _Composer(
            title,
            resolved.value,
            transcript_json=transcript_json,
            is_founder=is_founder,
            canon_book_uids=canon_book_uids,
            summon_canon=summon_canon,
            summon_vault=summon_vault,
            model=model,
            model_options=model_options,
        ),
        id="journal-workspace",
        cls="flex flex-col h-full",
    )


def DiscussionThreadFragment(
    session_id: str,
    title: str,
    turns: list[ConversationTurn],
    is_founder: bool = False,
    canon_book_uids: tuple[str, ...] = (),
    summon_canon: bool = False,
    summon_vault: bool = False,
    model: str = LLMDefaults.CHAT_MODEL,
    model_options: list[tuple[str, str]] | None = None,
) -> Any:
    """Rehydrated discussion workspace for *continue* (ADR-078 revisit/continue).

    Renders the full stored turn history as bubbles and a session-backed composer
    with the session's last source selection restored (C3). Swaps into
    ``#journal-workspace`` exactly like ``StandardResponseFragment``, so
    follow-ups append to the same ``#journal-thread``.
    """
    from core.models.conversation import ROLE_ASSISTANT
    from core.models.enums.user_enums import JournalMode

    mode = JournalMode.default()
    label = f"Journal Response — {mode.display_label()}"
    bubbles = [
        _AiBubble(label, turn.content) if turn.role == ROLE_ASSISTANT else _UserBubble(turn.content)
        for turn in turns
    ]

    return Div(
        Div(
            *bubbles,
            id="journal-thread",
            cls="flex-1 overflow-y-auto p-6 space-y-6",
            # Land at the latest turn on open, like the composer does per reply.
            **{"x-init": "$el.scrollTop = $el.scrollHeight"},
        ),
        _Composer(
            title,
            mode.value,
            session_id=session_id,
            is_founder=is_founder,
            canon_book_uids=canon_book_uids,
            summon_canon=summon_canon,
            summon_vault=summon_vault,
            model=model,
            model_options=model_options,
        ),
        id="journal-workspace",
        cls="flex flex-col h-full",
    )


# Shown above an upload's result when the account has no journal folders.
UNSAVED_OUTPUT_NOTE = (
    "Not saved as a file: SKUEL has no journal folders it can write to for your account. "
    "Copy the result below, or use Save this chat to keep it."
)


def FileOutputFragment(
    title: str,
    output_filename: str | None,
    response_output: str,
    is_founder: bool = False,
    transcript_json: str = "",
    summon_canon: bool = False,
    summon_vault: bool = False,
) -> Any:
    """Shown after an uploaded journal file is processed.

    With ``output_filename`` the output was saved to the account's own je_out/:
    the user downloads the file or opens it in Obsidian, and the prose is NOT
    displayed inline (it can be very long). je_out/ is excluded from vault sync —
    users decide what enters their vault. With ``None`` the account has no
    journal folders and nothing was written, so the prose is shown here, under a
    note saying so — this page and *Save this chat* are where it lives.

    Includes an ephemeral follow-up composer (ADR-078 §5) for in-session
    questions about the output, and *Save this chat* to keep the conversation.
    The opening pair is source→output (``transcript_json`` = the file's source
    text/transcript as the user turn, the compiled ``_out.md`` as the assistant
    turn — built by the route so the per-mode pairing lives in one place).
    ``summon_canon`` / ``summon_vault`` carry the upload's coarse grounding so a
    Save records the source selection the door used (decision 4).
    """
    import json as _json
    import urllib.parse

    from core.models.enums.user_enums import JournalMode
    from ui.components import Icon

    composer = _Composer(
        title,
        JournalMode.default().value,
        transcript_json=transcript_json,
        is_founder=is_founder,
        summon_canon=summon_canon,
        summon_vault=summon_vault,
    )

    if output_filename is None:
        return _output_workspace(
            (
                Div(
                    Div(
                        Icon("info", size=18, cls="text-muted-foreground shrink-0"),
                        P(UNSAVED_OUTPUT_NOTE, cls="text-sm flex-1 min-w-0"),
                        cls="flex items-center gap-3",
                    ),
                    cls="rounded-xl border border-border bg-muted/40 px-4 py-3 mb-5",
                ),
                _AiBubble("Daily Notes Workflow", response_output),
            ),
            composer,
        )

    safe_href = urllib.parse.quote(output_filename, safe="")
    alpine_data = (
        "{ copied: false,"
        f" responseText: {_json.dumps(response_output)},"
        "  copy() { navigator.clipboard.writeText(this.responseText)"
        "    .then(() => { this.copied = true;"
        "      setTimeout(() => this.copied = false, 2000); }); } }"
    )

    return _output_workspace(
        (
            # Saved banner + download
            Div(
                Div(
                    Icon("file-check", size=18, cls="text-success shrink-0"),
                    Div(
                        P(
                            "Your file is automatically saved in your Journal Output folder.",
                            cls="text-sm font-semibold",
                        ),
                        cls="flex-1 min-w-0",
                    ),
                    Button(
                        Icon("download", size=14),
                        Span("Download"),
                        type="button",
                        cls=(
                            "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[8px]"
                            " text-sm font-medium bg-foreground text-background"
                            " hover:bg-foreground/85 transition-colors border-0 cursor-pointer"
                        ),
                        **{
                            "@click": f"window.location.href='/journals/je-out/{safe_href}'"
                        },  # boundary: fasthtml-elements
                    ),
                    cls="flex items-center gap-3",
                ),
                cls="rounded-xl border border-border bg-muted/40 px-4 py-3 mb-5",
            ),
            # Avatar + mode label + copy action (no prose — file is the artifact)
            Div(
                Div(
                    "J",
                    cls=(
                        "w-[30px] h-[30px] rounded-full bg-foreground text-background"
                        " flex items-center justify-center text-sm font-bold shrink-0"
                    ),
                ),
                Div(
                    Span(
                        "Daily Notes Workflow",
                        cls="text-13 font-semibold text-muted-foreground",
                    ),
                    Div(
                        Button(
                            Icon("copy", size=15),
                            type="button",
                            aria_label="Copy output",
                            cls=(
                                "w-[30px] h-[30px] flex items-center justify-center rounded-[7px]"
                                " text-muted-foreground hover:bg-muted hover:text-foreground"
                                " transition-colors"
                            ),
                            **{"@click": "copy()"},  # boundary: fasthtml-elements
                        ),
                        Span(
                            "Copied!",
                            cls="text-xs text-success",
                            **{"x-show": "copied", "x-cloak": True},  # boundary: fasthtml-elements
                        ),
                        cls="flex items-center gap-2 mt-2",
                    ),
                    cls="flex-1 min-w-0",
                ),
                cls="flex gap-4 py-2",
                **{"x-data": alpine_data},
            ),
        ),
        composer,
    )


def _output_workspace(thread: tuple[FT, ...], composer: FT) -> FT:
    """The ``#journal-workspace`` shell of a file result: the thread, then the composer."""
    return Div(
        Div(*thread, id="journal-thread", cls="flex-1 overflow-y-auto p-6"),
        composer,
        id="journal-workspace",
        cls="flex flex-col h-full",
    )


def FollowUpFragment(
    user_reply: str,
    ai_text: str,
    title: str,
    mode: JournalMode,
    sources: tuple[CanonSource, ...] | None = None,
    transcript_json: str | None = None,
) -> tuple[FT, ...]:
    """Returned by the follow-up route — appended to #journal-thread via beforeend.

    Returns the chat bubbles (main swap). ``sources`` (canon draws) render as a
    clickable citation block after the reply.

    The composer's memory model selects whether an OOB accumulator swap is emitted
    (ADR-078 §5):

    - **Session-backed** (``transcript_json is None`` — a saved discussion): memory
      lives in Neo4j, so no OOB swap; the bubbles alone are appended.
    - **Ephemeral structured** (``transcript_json`` set — any unsaved discussion,
      both doors): one OOB input replaces the composer's ``#journal-transcript``
      hidden field with the grown ``{role, content}`` transcript.
    """
    label = f"Journal Response — {mode.display_label()}"
    oob_inputs: tuple[FT, ...] = ()
    if transcript_json is not None:
        oob_inputs = (
            Input(
                id="journal-transcript",
                type="hidden",
                name="transcript_json",
                value=transcript_json,
                hx_swap_oob="true",
            ),
        )
    return (
        _UserBubble(user_reply),
        _AiBubble(label, ai_text),
        # Canon sources render aligned under the AI response (past the avatar).
        *((CanonSourcesBlock(sources, cls="ml-[46px] mt-1 mb-3"),) if sources else ()),
        *oob_inputs,
    )


def FollowUpErrorFragment(message: str) -> FT:
    """Error notification appended to #journal-thread when a follow-up call fails.

    Unlike ErrorFragment, this carries no id and no workspace-level swap — it is
    appended via hx-swap="beforeend" and sits inline in the conversation thread.
    """
    from ui.components import Icon

    return Div(
        Icon("alert-circle", size=15, cls="text-error shrink-0"),
        P(message, cls="text-sm text-error"),
        cls="flex items-center gap-2 py-3 px-1 text-error",
    )


def ErrorFragment(message: str) -> FT:
    """Error state fragment for any stage failure."""
    return Div(
        Card(
            CardBody(
                P("Something went wrong.", cls="text-sm font-semibold text-error mb-1"),
                P(message, cls="text-xs text-muted-foreground"),
            ),
        ),
        StyledButton(
            "Start over",
            cls=ButtonT.ghost,
            hx_get="/journals",
            hx_target="#journal-workspace",
            hx_swap="outerHTML",
            cls_="mt-4",
        ),
        id="journal-workspace",
        cls="p-6",
    )


def PeriodicNoteFragment(entry_uid: str, title: str, content: str) -> Any:
    """Editable periodic note (daily / weekly / monthly / quarterly / yearly).

    Mirrors the Obsidian Calendar plugin's periodic-note UX: open the note for
    a day, week, or month, read what is already there, edit it, and save. The
    existing ``content`` prefills the textarea; the Save button POSTs to
    ``/journals/{uid}/note`` via HTMX. The CSRF token rides the request header
    (attached by ``static/js/skuel.js``), matching the other journal HTMX forms.
    """
    return Div(
        Div(
            P(title or "Note", cls="text-xl font-bold text-foreground mb-4"),
            Form(
                TextArea(
                    content,
                    name="content",
                    placeholder="Write your note for this period…",
                    rows="18",
                    cls="resize-y",
                ),
                Div(
                    P("", id="note-save-status", cls="text-13 text-success"),
                    Button(
                        "Save",
                        type="submit",
                        cls=(
                            "inline-flex items-center px-4 py-2 rounded-[10px]"
                            " bg-foreground text-background text-sm font-semibold"
                            " hover:bg-foreground/85 transition-colors border-0 cursor-pointer"
                        ),
                    ),
                    cls="flex items-center justify-end gap-3 mt-3",
                ),
                hx_post=f"/journals/{entry_uid}/note",
                hx_target="#note-save-status",
                hx_swap="outerHTML",
            ),
            cls="max-w-[760px] mx-auto w-full",
        ),
        id="journal-workspace",
        cls="flex-1",
    )


# ------------------------------------------------------------------
# Shared helpers
# ------------------------------------------------------------------


# ------------------------------------------------------------------
# Suggested activities panel (prose + suggestions model)
# ------------------------------------------------------------------


def SuggestedActivitiesContainer(content: str) -> Any:
    """Lazy-loading placeholder for the "Suggested activities" panel.

    Posts the reflection *content* to ``/journals/suggest-activities`` on load;
    the endpoint runs the bridge and returns the rendered panel, swapped into
    this container's innerHTML. Zero-persistence (ADR-073): there is no stored
    entry — the text travels in the request body. The CSRF token rides the HTMX
    request header (attached by ``static/js/skuel.js``).
    """
    import json as _json

    return Div(
        P("Finding activities…", cls="text-13 text-muted-foreground"),
        id="suggested-activities",
        cls="mt-2 rounded-[12px] border border-border bg-muted/50 px-4 py-3",
        hx_post="/journals/suggest-activities",
        hx_trigger="load",
        hx_vals=_json.dumps({"content": content}),
        hx_swap="innerHTML",
    )


def SuggestedActivitiesPanel(
    items: list[SuggestedActivity] | None = None,
    *,
    unavailable: bool = False,
    error: bool = False,
) -> FT:
    """Inner content of the suggestions panel — copyable, domain-tagged DSL lines.

    States: bridge-unavailable note (CORE tier, or FULL without an OpenAI key),
    error, empty, or a list of suggestion rows. The panel is inert — copying a
    line creates nothing; entities exist only after the user pastes a line into
    a synced folder.
    """
    items = items or []

    header = Div(
        P("Suggested activities", cls="text-sm font-semibold text-foreground"),
        P(
            "Copy any line into a Periodic Note or your activity notes folder. "
            "Nothing is saved automatically.",
            cls="text-xs text-muted-foreground mt-1 leading-snug",
        ),
        cls="mb-3",
    )

    if unavailable:
        body: Any = P(
            "Suggestions aren't available right now. You can still type @context() "
            'lines yourself, e.g. "- [ ] Call hosting provider @context(task) '
            '@priority(2)" — types: task, habit, goal, event, principle, choice.',
            cls="text-xs text-muted-foreground leading-snug",
        )
    elif error:
        body = P(
            "Couldn't generate suggestions just now — your reflection is unaffected.",
            cls="text-xs text-muted-foreground leading-snug",
        )
    elif not items:
        body = P(
            "No activities recognised yet — write a bit more, or tag them yourself.",
            cls="text-xs text-muted-foreground leading-snug",
        )
    else:
        body = Div(*[_suggestion_row(item) for item in items], cls="space-y-2")

    return Div(header, body)


def _suggestion_row(item: SuggestedActivity) -> Any:
    """One copyable suggestion: domain chip + copy button + the canonical DSL line."""
    import json as _json

    from ui.components import Icon

    alpine_data = (
        "{ copied: false,"
        f" line: {_json.dumps(item.dsl_line)},"
        "  copy() { navigator.clipboard.writeText(this.line)"
        "    .then(() => { this.copied = true;"
        "      setTimeout(() => this.copied = false, 2000); }); } }"
    )

    return Div(
        Div(
            Span(
                item.domain,
                cls=(
                    "text-10 font-semibold uppercase tracking-wide px-1.5 py-0.5"
                    " rounded-[4px] bg-foreground/10 text-foreground/70 shrink-0"
                ),
            ),
            Button(
                Icon("copy", size=13),
                Span(
                    "Copied!",
                    cls="text-10 text-success",
                    **{"x-show": "copied", "x-cloak": True},  # boundary: fasthtml-elements
                ),
                type="button",
                aria_label="Copy activity line",
                cls=(
                    "ml-auto inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[6px]"
                    " text-muted-foreground hover:bg-muted hover:text-foreground transition-colors"
                ),
                **{"@click": "copy()"},  # boundary: fasthtml-elements
            ),
            cls="flex items-center gap-2 mb-1",
        ),
        P(
            item.dsl_line,
            cls="text-xs font-mono leading-snug text-foreground/80 wrap-break-word",
        ),
        cls="rounded-[10px] border border-border bg-background px-3 py-2",
        **{"x-data": alpine_data},  # boundary: fasthtml-elements
    )


def _ReviewGate(
    stage_target: int,
    hidden_fields: dict[str, str],
    post_url: str,
    next_label: str,
    review_placeholder: str,
) -> Any:
    hidden_inputs = [Input(type="hidden", name=k, value=v) for k, v in hidden_fields.items()]
    return Form(
        *hidden_inputs,
        Div(
            Label("Review notes", cls="text-sm font-medium"),
            TextArea(
                name="review_notes",
                placeholder=review_placeholder,
                rows="4",
                cls="mt-1 resize-y",
            ),
            cls="mb-4",
        ),
        # Grounding dials: unchecked → the param is omitted from the POST and
        # FastHTML binds the flag False (a normal, ungrounded stage). Canon →
        # curated book passages voice-infuse the response (ADR-076); vault →
        # the user's own non-private notes do (canon P3). hx_include="closest
        # form" (on the button below) carries them. Wired once here for both stages.
        Label(
            Input(
                type="checkbox",
                name="summon_canon",
                value="true",
                cls="mr-2 align-middle",
            ),
            "Summon the canon shelf",
            cls="flex items-center text-sm text-muted-foreground mb-2 cursor-pointer",
        ),
        Label(
            Input(
                type="checkbox",
                name="summon_vault",
                value="true",
                cls="mr-2 align-middle",
            ),
            "Draw on my vault",
            cls="flex items-center text-sm text-muted-foreground mb-4 cursor-pointer",
        ),
        StyledButton(
            next_label,
            cls=ButtonT.default,
            hx_post=post_url,
            hx_target="#journal-workspace",
            hx_swap="outerHTML",
            hx_include="closest form",
            hx_indicator="#journal-loading",
        ),
        _LoadingIndicator(),
        cls="mb-4",
    )
