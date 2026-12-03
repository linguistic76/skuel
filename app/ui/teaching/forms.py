"""
Teaching UI Forms
=================

Form components and display helpers for teacher actions — feedback submission,
revision requests, form metadata display, form response rendering, and the search box
over the form templates on /teaching/forms.

Extracted here so route handlers only handle auth, service calls, and delegation.
"""

from typing import Any

from fasthtml.common import FT, A, Div, Form, Input, Label, Option, P, Span, Strong, Template

from core.models.enums.entity_enums import REVIEWABLE_ENTRY_STATUSES, EntityStatus
from core.models.enums.learning_enums import FeedbackCategory
from ui.activities._shared import safe_id
from ui.components import Button, ButtonT, Card, CardBody, Icon, Select
from ui.components import Input as FieldInput
from ui.explore.cards import SEARCH_ICON
from ui.forms import Textarea
from ui.patterns.empty_state import EmptyState
from ui.patterns.format_date import format_date

_REVIEWABLE_VALUES = frozenset(status.value for status in REVIEWABLE_ENTRY_STATUSES)

# The index placeholder in the feedback-point template row; ``revisionForm``
# (static/js/skuel.js) replaces it with the row's index when it adds the row.
FEEDBACK_POINT_INDEX = "__INDEX__"


def _feedback_point_template_row() -> FT:
    """The feedback-point row ``revisionForm`` copies: a category, the gap, a remove button.

    An added row posts ``fp_category_{i}`` and ``fp_detail_{i}`` — the names the
    revision route reads for every ``i`` below ``fp_count``.
    """
    index = FEEDBACK_POINT_INDEX
    return Div(
        Div(
            Select(
                *[
                    Option(category.get_label(), value=category.value)
                    for category in FeedbackCategory
                ],
                name=f"fp_category_{index}",
                aria_label="Feedback category",
            ),
            cls="w-full sm:w-36 shrink-0",
        ),
        Div(
            FieldInput(
                type="text",
                name=f"fp_detail_{index}",
                placeholder="Specific feedback...",
                aria_label="Specific feedback",
                required=True,
            ),
            cls="flex-1 min-w-0",
        ),
        Button(
            Icon("x", size=16),
            type="button",
            size="field",
            cls="shrink-0 text-error hover:bg-accent hover:text-error/80",
            aria_label="Remove feedback point",
            **{"x-on:click": "$el.closest('[data-fp-row]').remove()"},
        ),
        cls="flex flex-wrap gap-2 mb-2 items-start",
        data_fp_row=index,
    )


def render_feedback_submission_form(submission_uid: str, result_id: str) -> Any:
    """Feedback file upload card — its outcome lands in ``#result_id``."""
    input_id = f"feedback_file_{safe_id(submission_uid)}"
    return Card(
        CardBody(
            P(
                "Upload your feedback as a Markdown file (.md).",
                cls="text-sm text-muted-foreground mb-3",
            ),
            Form(
                Div(
                    Label(
                        "Feedback file",
                        fr=input_id,
                        cls="text-sm font-medium mb-1 block",
                    ),
                    Input(
                        type="file",
                        name="feedback_file",
                        id=input_id,
                        accept=".md",
                        required=True,
                        cls="block w-full text-sm file:mr-3 file:py-1 file:px-3 file:rounded-sm file:border-0 file:text-sm file:bg-primary file:text-primary-foreground hover:file:bg-primary/90 cursor-pointer",
                    ),
                    cls="mb-4",
                ),
                Button("Submit Feedback", cls=ButtonT.primary, type="submit"),
                enctype="multipart/form-data",
                hx_post=f"/api/teaching/review/{submission_uid}/report",
                hx_target=f"#{result_id}",
                hx_swap="innerHTML",
                hx_encoding="multipart/form-data",
            ),
        ),
        cls="bg-background shadow-xs mb-3",
    )


def render_revision_request_form(submission_uid: str, result_id: str) -> Any:
    """The one revision request form — the review page and the per-student panel.

    Posts ``instructions`` (required), the feedback points (rows
    ``revisionForm`` clones from the template row, ``fp_count`` = rows added,
    removed ones included) and an optional
    ``revision_rationale``: the route files a RevisedExercise beside the
    report, on the exercise the gated detail names. Offered only where the
    teacher may request a revision (``render_review_actions``).
    """
    dom = safe_id(submission_uid)
    exercise_fields: list[Any] = [
        Div(
            Label("Feedback points", cls="text-sm font-medium mb-1 block"),
            P(
                "Categorize the specific gaps in the student's work.",
                cls="text-xs text-muted-foreground mb-2",
            ),
            Div(id=f"fp-rows-{dom}", **{"x-ref": "fpRows"}),
            # "+ Add feedback point" appends a copy of this row; template content
            # is not part of the form, so the placeholder row never posts.
            Template(_feedback_point_template_row(), **{"x-ref": "fpRowTemplate"}),
            Div(
                Button(
                    "+ Add feedback point",
                    cls=ButtonT.ghost,
                    size="sm",
                    type="button",
                    **{"@click": "addPoint()"},  # fasthtml dynamic-attr splat
                ),
                cls="mb-2",
            ),
            Input(
                type="hidden",
                name="fp_count",
                value="0",
                **{"x-bind:value": "added"},
            ),
            cls="mb-3",
            **{"x-data": "revisionForm()"},
        ),
        Div(
            Label(
                "Revision rationale",
                fr=f"revision_rationale_{dom}",
                cls="text-sm font-medium mb-1 block",
            ),
            P(
                "Optional: explain why this revision is needed.",
                cls="text-xs text-muted-foreground mb-1",
            ),
            Textarea(
                name="revision_rationale",
                id=f"revision_rationale_{dom}",
                placeholder="Why is this revision needed?",
                rows=3,
            ),
            cls="mb-3",
        ),
    ]
    intro = "Ask the student to revise — they get revised instructions to answer."

    return Card(
        CardBody(
            P(intro, cls="text-sm text-muted-foreground mb-3"),
            Form(
                Div(
                    Label(
                        "Revision instructions",
                        fr=f"revision_instructions_{dom}",
                        cls="text-sm font-medium mb-1 block",
                    ),
                    Textarea(
                        name="instructions",
                        id=f"revision_instructions_{dom}",
                        placeholder="What should the student do differently?",
                        rows=4,
                        required=True,
                    ),
                    cls="mb-3",
                ),
                *exercise_fields,
                Button("Request Revision", cls=ButtonT.secondary, type="submit"),
                hx_post=f"/api/teaching/review/{submission_uid}/revision",
                hx_target=f"#{result_id}",
                hx_swap="innerHTML",
            ),
        ),
        cls="bg-background shadow-xs",
    )


def render_waiting_actions(submission_uid: str, result_id: str) -> Any:
    """Waiting-for-resubmit card — Approve is the one valid teacher action.

    A revision-requested entry accepts no feedback and no further revision
    request (both write ops gate on ``REVIEWABLE_ENTRY_STATUSES``);
    ``approve_report`` closes the loop without a resubmit (allowed only from
    ``revision_requested``).
    """
    return Card(
        CardBody(
            P("Waiting for the student to resubmit.", cls="text-sm font-medium mb-1"),
            P(
                "Their resubmission arrives as a new version in Needs review. "
                "Approve instead to accept the work as it stands and close the loop.",
                cls="text-sm text-muted-foreground mb-3",
            ),
            Button(
                "Approve",
                cls=ButtonT.primary,
                type="button",
                hx_post=f"/api/teaching/review/{submission_uid}/approve",
                hx_target=f"#{result_id}",
                hx_swap="innerHTML",
                hx_confirm="Approve this submission?",
            ),
        ),
        cls="bg-background shadow-xs",
    )


def awaits_review(status: str | None, superseded: bool) -> bool:
    """Whether the review page offers its feedback and revision forms for an entry.

    The one rule for "this entry awaits the teacher's review": a reviewable status
    (``REVIEWABLE_ENTRY_STATUSES``) on a copy no newer version supersedes. The review page's
    actions read it, and the revision page names its teacher's link by it.
    """
    return not superseded and status in _REVIEWABLE_VALUES


def render_review_actions(
    submission_uid: str, status: str, revision_refusal: str | None, superseded: bool
) -> Any:
    """The one action rule for a submission under review — both teacher surfaces.

    Actions follow the writers' guards, so no form is offered that the
    service must refuse: feedback and a revision request from
    ``REVIEWABLE_ENTRY_STATUSES``, Approve from ``revision_requested``. The
    revision form is replaced by ``revision_refusal``, the service's sentence
    for why this teacher may not request one (no exercise, or the exercise
    names another teacher). A superseded copy — a newer version the teacher
    can see was handed in — is history and takes none. Every form reports into
    the one result target this renders, keyed by the submission so two panels
    on a page never collide.
    """
    result_id = f"review-result-{safe_id(submission_uid)}"
    if superseded:
        return P(
            "A newer version of this work has been handed in — this copy is history.",
            cls="text-sm text-muted-foreground italic",
        )
    if awaits_review(status, superseded):
        actions: Any = Div(
            render_feedback_submission_form(submission_uid, result_id),
            render_revision_request_form(submission_uid, result_id)
            if revision_refusal is None
            else P(revision_refusal, cls="text-sm text-muted-foreground italic"),
        )
    elif status == EntityStatus.REVISION_REQUESTED.value:
        actions = render_waiting_actions(submission_uid, result_id)
    else:
        return P(
            "This submission is not awaiting review.",
            cls="text-sm text-muted-foreground italic",
        )
    return Div(actions, Div(id=result_id, cls="mt-4"))


def form_data_preview(form_data: dict[str, Any] | None, max_fields: int = 3) -> str:
    """Build a short preview string from form_data for submission list cards."""
    if not form_data:
        return "No data"
    items = list(form_data.items())[:max_fields]
    parts = [f"{k}: {v}" for k, v in items if v is not None]
    preview = " · ".join(parts)
    if len(form_data) > max_fields:
        preview += f" (+{len(form_data) - max_fields} more)"
    return preview or "No data"


def render_form_data_detail(
    form_data: dict[str, Any] | None,
    form_schema: tuple[dict[str, Any], ...] | None = None,
) -> FT:
    """Render form_data as read-only key-value pairs, using schema labels if available."""
    if not form_data:
        return EmptyState("No form data")

    label_map: dict[str, str] = {}
    if form_schema:
        for spec in form_schema:
            name = spec.get("name", "")
            label_map[name] = spec.get("label", name)

    rows = []
    for key, value in form_data.items():
        label = label_map.get(key, key)
        display_value = str(value) if value is not None else "—"
        rows.append(
            Div(
                Strong(label, cls="text-sm text-foreground"),
                P(display_value, cls="text-sm text-muted-foreground mt-0.5"),
                cls="py-2 border-b border-border last:border-0",
            )
        )
    return Div(*rows)


def render_submission_metadata(submission: Any, template: Any | None) -> FT:
    """Metadata panel for a form submission detail page (template, submitted by, date)."""
    meta_items = [
        Div(
            Strong("Submitted by", cls="text-sm"),
            P(submission.user_uid or "Unknown", cls="text-sm text-muted-foreground mt-0.5"),
            cls="py-2",
        ),
        Div(
            Strong("Date", cls="text-sm"),
            P(
                format_date(submission.created_at, "%Y-%m-%d %H:%M", empty="—"),
                cls="text-sm text-muted-foreground mt-0.5",
            ),
            cls="py-2",
        ),
    ]
    if template:
        meta_items.insert(
            0,
            Div(
                Strong("Template", cls="text-sm"),
                P(template.title, cls="text-sm text-muted-foreground mt-0.5"),
                cls="py-2",
            ),
        )
    return Div(*meta_items, cls="border border-border rounded-sm p-4 mb-6")


def render_form_responses_section(
    form_data: dict[str, Any] | None,
    form_schema: tuple[dict[str, Any], ...] | None = None,
) -> FT:
    """Responses panel for a form submission detail page."""
    return Div(
        P("Responses", cls="text-base font-semibold mb-3"),
        render_form_data_detail(form_data, form_schema),
        cls="border border-border rounded-sm p-4",
    )


# ============================================================================
# FORM TEMPLATE LIST (/teaching/forms) — the search box and its sentences
# ============================================================================

#: The list region on /teaching/forms. The search box swaps its content.
FORM_TEMPLATE_LIST_ID = "form-template-list"
#: The longest query the search box sends; the door cuts a longer one to this length.
FORM_TEMPLATE_QUERY_MAX = 200
#: The list's own content, answered for a query as the teacher types.
FORM_TEMPLATE_LIST_FRAGMENT = "/teaching/forms/list-fragment"


def render_form_template_search(query: str) -> FT:
    """The search box above the form template list, holding ``query``.

    As the teacher types it fetches the list's content for the query and swaps it into
    ``#form-template-list`` (the region itself stays, so the after-swap announcer reads the
    new sentence); Enter does the same. Both sync on the form, so a new request replaces
    one still in flight, whichever of the two sent it. Without JS the form GETs
    ``/teaching/forms?q=``, which draws the same list.
    """
    swap: dict[str, Any] = {  # boundary: fasthtml-elements (htmx attributes)
        "hx_get": FORM_TEMPLATE_LIST_FRAGMENT,
        "hx_target": f"#{FORM_TEMPLATE_LIST_ID}",
        "hx_swap": "innerHTML",
    }
    return Form(
        Label("Search form templates", fr="form-template-search", cls="sr-only"),
        Div(
            Span(SEARCH_ICON, cls="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"),
            FieldInput(
                type="search",
                id="form-template-search",
                name="q",
                value=query,
                placeholder="Search titles and instructions",
                autocomplete="off",
                maxlength=str(FORM_TEMPLATE_QUERY_MAX),
                cls="pl-9",
                hx_trigger="input changed delay:300ms",
                hx_sync="closest form:replace",
                **swap,
            ),
            cls="relative flex-1 min-w-0",
        ),
        action="/teaching/forms",
        method="get",
        role="search",
        id="form-template-search-form",
        hx_trigger="submit",
        hx_sync="this:replace",
        cls="flex items-center gap-2 w-full mb-4",
        **swap,
    )


def render_form_template_match_count(count: int, query: str, *, capped: bool) -> FT:
    """How many templates match ``query``, above the cards; the announcer reads it aloud.

    ``capped`` says the search answered as many templates as it may, so more may match:
    the line then says these are the first ``count``, never that ``count`` match.
    """
    if capped:
        line = f"Showing the first {count} templates that match \u201c{query}\u201d"
    else:
        noun, verb = ("template", "matches") if count == 1 else ("templates", "match")
        line = f"{count} {noun} {verb} \u201c{query}\u201d"
    return P(
        line,
        id="form-template-match-count",
        data_announce=line,
        cls="text-sm text-muted-foreground mb-3",
    )


def render_form_template_no_match(query: str) -> FT:
    """No template matches ``query`` — said aloud, with the way back to the full list.

    Different words from the empty state of a corpus with no templates at all.
    """
    sentence = f"No form templates match \u201c{query}\u201d."
    return Div(
        P(
            sentence,
            id="form-template-no-match",
            data_announce=sentence,
            cls="text-sm text-muted-foreground",
        ),
        A(
            "Clear search",
            href="/teaching/forms",
            cls="text-sm underline hover:text-foreground mt-1 inline-block",
        ),
    )
