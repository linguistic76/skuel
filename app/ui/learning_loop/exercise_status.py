"""Phase 2→3 bridge: the exercise pill — where the learner's work on an exercise stands.

One row per exercise on the PathStep page (``/explore/ps/{uid}``, its exercises fragment) and
on ``/library/exercises``: the exercise's title, the pill, Download and one action link. The
pill is an ``ExerciseStanding`` (``core/models/enums/pipeline.py``), read from the learner's
NEWEST turn-in on the exercise by the GradeBook line's own rule — so the pill and that line
agree, but on approved work ("Approved" beside the GradeBook's "Feedback received"):

    NOT_SUBMITTED       "Not Submitted"       → "Submit →" (the Submit page)
    IN_PROGRESS         "In Progress"         → "View Entry →" (the draft)
    SUBMITTED           "Submitted"           → "View Submission →" (the newest turn-in)
    FEEDBACK_AVAILABLE  "Feedback Available"  → "View Report →" (that turn-in's report)
    REVISION_REQUESTED  "Revision Requested"  → "View Revision →" (the revision answering it)
    APPROVED            "Approved"            → "View Submission →" (the approved work)

A turn-in outranks a draft: the draft keeps its intent property once a turn-in exists, and the
pill reads the turn-in. The row wraps on a narrow screen. Every word here is a placeholder.

Data shape: ExerciseStatusRow TypedDict (core/ports/query_types.py).
"""

from typing import assert_never

from fasthtml.common import FT, A, Div, P, Span

from core.models.enums.pipeline import ExerciseStanding
from core.ports.query_types import ExerciseStatusRow
from ui.components import ButtonT
from ui.feedback import Badge, BadgeT
from ui.layout import Size
from ui.patterns.empty_state import EmptyState
from ui.primitives import ButtonLink
from ui.user_entry.forms import submit_page_href

#: standing -> (the pill's words, its variant, extra classes)
EXERCISE_STANDING_WORDS: dict[ExerciseStanding, tuple[str, BadgeT | None, str]] = {
    ExerciseStanding.NOT_SUBMITTED: ("Not Submitted", BadgeT.neutral, ""),
    ExerciseStanding.IN_PROGRESS: ("In Progress", BadgeT.accent, ""),
    ExerciseStanding.SUBMITTED: ("Submitted", BadgeT.info, ""),
    ExerciseStanding.FEEDBACK_AVAILABLE: ("Feedback Available", BadgeT.success, ""),
    ExerciseStanding.REVISION_REQUESTED: (
        "Revision Requested",
        None,
        "bg-amber-100 dark:bg-amber-400/10 text-amber-800 dark:text-amber-300 border-amber-200 dark:border-amber-400/30",
    ),
    ExerciseStanding.APPROVED: ("Approved", BadgeT.success, ""),
}

SUBMIT_LABEL = "Submit →"
VIEW_ENTRY_LABEL = "View Entry →"
VIEW_SUBMISSION_LABEL = "View Submission →"
VIEW_REPORT_LABEL = "View Report →"
VIEW_REVISION_LABEL = "View Revision →"


def exercise_standing(row: ExerciseStatusRow) -> ExerciseStanding:
    """Where the learner's work on this row's exercise stands (``ExerciseStanding.derive``)."""
    return ExerciseStanding.derive(
        has_submission=row["has_submission"],
        submission_status=row["submission_status"],
        has_report=row["has_report"],
        answered_by_revision=row["revision_uid"] is not None,
        has_in_progress=row["has_in_progress"],
    )


def exercise_standing_badge(standing: ExerciseStanding) -> FT:
    """The pill for ``standing``, carrying ``data-exercise-standing``."""
    label, variant, custom_cls = EXERCISE_STANDING_WORDS[standing]
    return Badge(
        label,
        variant=variant,
        cls=custom_cls,
        size=Size.sm,
        data_exercise_standing=standing.value,
    )


def _report_href(row: ExerciseStatusRow) -> str:
    return f"/entry-reports/detail?uid={row['report_uid']}"


def exercise_action_link(row: ExerciseStatusRow, from_ps: str | None = None) -> FT:
    """The row's one action link, by where the work stands.

    Args:
        row: Exercise status data.
        from_ps: Optional PathStep UID — when set, the "Submit →" link
                 includes &from_ps= so the submit page can navigate back.
    """
    standing = exercise_standing(row)
    match standing:
        case ExerciseStanding.NOT_SUBMITTED:
            submit_href = submit_page_href(row["uid"])
            if from_ps:
                submit_href += f"&from_ps={from_ps}"
            return ButtonLink(SUBMIT_LABEL, href=submit_href, cls=ButtonT.primary, size="sm")
        case ExerciseStanding.IN_PROGRESS:
            return ButtonLink(
                VIEW_ENTRY_LABEL,
                href=f"/gradebook/{row['in_progress_uid']}",
                cls=ButtonT.ghost,
                size="sm",
            )
        case ExerciseStanding.SUBMITTED | ExerciseStanding.APPROVED:
            return ButtonLink(
                VIEW_SUBMISSION_LABEL,
                href=f"/gradebook/{row['submission_uid']}",
                cls=ButtonT.ghost,
                size="sm",
            )
        case ExerciseStanding.FEEDBACK_AVAILABLE:
            return ButtonLink(
                VIEW_REPORT_LABEL, href=_report_href(row), cls=ButtonT.ghost, size="sm"
            )
        case ExerciseStanding.REVISION_REQUESTED:
            # The revision answering the turn-in; with none (no door writes that), the report
            # that asked for it, and with neither the turn-in itself: never a link to nothing.
            if row["revision_uid"]:
                return ButtonLink(
                    VIEW_REVISION_LABEL,
                    href=f"/revised-exercises/detail?uid={row['revision_uid']}",
                    cls=ButtonT.ghost,
                    size="sm",
                )
            if row["report_uid"]:
                return ButtonLink(
                    VIEW_REPORT_LABEL, href=_report_href(row), cls=ButtonT.ghost, size="sm"
                )
            return ButtonLink(
                VIEW_SUBMISSION_LABEL,
                href=f"/gradebook/{row['submission_uid']}",
                cls=ButtonT.ghost,
                size="sm",
            )
        case _ as unreachable:
            assert_never(unreachable)


def exercise_item(row: ExerciseStatusRow, from_ps: str | None = None) -> FT:
    """One exercise's row: title, pill, Download and the action link, wrapping when narrow."""
    snippet = (row["description"] or "")[:120]
    if len(row["description"] or "") > 120:
        snippet += "…"

    return Div(
        Div(
            A(
                row["title"] or row["uid"],
                href=f"/exercises/get?uid={row['uid']}",
                cls="text-sm font-medium text-foreground hover:text-primary hover:underline mr-auto",
            ),
            exercise_standing_badge(exercise_standing(row)),
            ButtonLink(
                "Download",
                href=f"/api/exercises/md?uid={row['uid']}",
                cls=ButtonT.ghost,
                size="sm",
            ),
            exercise_action_link(row, from_ps=from_ps),
            cls="flex flex-wrap items-center gap-2",
        ),
        P(snippet, cls="text-xs text-muted-foreground mt-0.5") if snippet else None,
        cls="py-2.5 border-b border-border/50 last:border-0",
        data_exercise_uid=row["uid"],
    )


def render_exercise_list(exercises: list[ExerciseStatusRow], from_ps: str | None = None) -> FT:
    """Render exercises with submission/feedback status.

    Args:
        exercises: Exercise status rows.
        from_ps: Optional PathStep UID for contextual "Submit →" links.
    """
    if not exercises:
        return EmptyState(
            title="No exercises yet",
            description="Exercises appear here when you enroll in a Path Step or are assigned one by a teacher.",
        )

    count_note = Span(
        f"{len(exercises)} exercise{'s' if len(exercises) != 1 else ''}",
        cls="text-xs text-muted-foreground mb-3 block",
    )
    rows = [exercise_item(ex, from_ps=from_ps) for ex in exercises]
    return Div(count_note, Div(*rows))
