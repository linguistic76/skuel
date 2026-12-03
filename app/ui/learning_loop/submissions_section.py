"""The step page's Submissions & Feedback section: the learner's turn-ins on the step's exercises.

Served by ``/learning-loop/ps/{ps_uid}/submissions-and-feedback`` under the exercise list on
``/explore/ps/{uid}``. One list, "My Submissions": one row per turn-in of the learner on an
exercise the step lists, wherever it was handed in from (the step page, the revision page, the
vault), newest first, at most ``QueryLimit.SMALL`` per exercise; an exercise holding more gets
one line counting the rest and opening its exchange. A removed exercise's turn-ins are not
listed, as the exercise list draws no pill for it.

Each row stacks: the turn-in's title, the turn-in note, then its badge and its links on a line
that wraps, then one line per report on it. The exercise's newest turn-in wears the pill's own
badge — ``ExerciseStanding.derive`` over the same turn-in, ``EXERCISE_STANDING_WORDS`` — so it
says what the pill above it says; every earlier turn-in on the exercise reads "Earlier
version". A report line says in plain words what the report did, then links it. The section
has no action of its own: the pill's link is the way on. Every word is a placeholder.

Data shape: PathStepSubmissionRow (core/ports/query_types.py).
"""

from fasthtml.common import FT, H3, A, Div, P, Span

from core.models.enums.learning_enums import AssessmentOutcome
from core.models.enums.pipeline import ExerciseStanding
from core.ports.query_types import PathStepSubmissionReport, PathStepSubmissionRow
from ui.feedback import Badge, BadgeT
from ui.layout import Size
from ui.learning_loop.exercise_status import (
    VIEW_REPORT_LABEL,
    VIEW_SUBMISSION_LABEL,
    exercise_standing_badge,
)
from ui.learning_loop.turn_in_label import TurnInNote

#: what each report did, in the past tense — one phrase per outcome
REPORT_OUTCOME_WORDS: dict[AssessmentOutcome, str] = {
    AssessmentOutcome.APPROVED: "Approved the work",
    AssessmentOutcome.NEEDS_REVISION: "Asked for a revision",
    AssessmentOutcome.AI_EVALUATED: "AI feedback",
}
#: a report that records no outcome
NO_OUTCOME_WORDS = "Left feedback"
EARLIER_VERSION_LABEL = "Earlier version"
EXCHANGE_LABEL = "Exchange →"
EXCHANGE_MORE_LABEL = "on its exchange →"
NOTHING_TURNED_IN = "Nothing turned in on this step's exercises yet."

_LINK = "text-xs text-primary hover:underline"


def turn_in_standing(row: PathStepSubmissionRow) -> ExerciseStanding:
    """Where the work stands, by the pill's own rule over this turn-in as the newest."""
    return ExerciseStanding.derive(
        has_submission=True,
        submission_status=row["status"],
        has_report=any(report["outcome"] is not None for report in row["reports"]),
        answered_by_revision=row["revision_uid"] is not None,
        has_in_progress=False,
    )


def submission_badge(row: PathStepSubmissionRow) -> FT:
    """The pill's badge for the exercise's newest turn-in; "Earlier version" for the others."""
    if row["is_newest"]:
        return exercise_standing_badge(turn_in_standing(row))
    return Badge(
        EARLIER_VERSION_LABEL, variant=BadgeT.outline, size=Size.sm, data_earlier_version="true"
    )


def report_words(outcome: AssessmentOutcome | None) -> str:
    """What a report did, in plain words."""
    return REPORT_OUTCOME_WORDS[outcome] if outcome is not None else NO_OUTCOME_WORDS


def _report_line(report: PathStepSubmissionReport) -> FT:
    return Div(
        Span(report_words(report["outcome"]), cls="text-xs text-foreground"),
        A(VIEW_REPORT_LABEL, href=f"/entry-reports/detail?uid={report['uid']}", cls=_LINK),
        cls="flex flex-wrap items-center gap-x-3 gap-y-1",
        data_report_uid=report["uid"],
    )


def _submission_row(row: PathStepSubmissionRow) -> FT:
    """One turn-in: title, note, badge and links, then its reports — stacked, wrapping."""
    note = TurnInNote(row["exercise_title"], row["revision"])
    reports = row["reports"]
    return Div(
        Div(
            row["title"] or row["uid"],
            cls="text-sm font-medium text-foreground min-w-0 break-words",
        ),
        Div(note) if note else None,
        Div(
            submission_badge(row),
            A(VIEW_SUBMISSION_LABEL, href=f"/gradebook/{row['uid']}", cls=_LINK),
            A(EXCHANGE_LABEL, href=f"/exchange?exercise={row['exercise_uid']}", cls=_LINK),
            cls="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1",
        ),
        Div(
            *[_report_line(report) for report in reports],
            cls="mt-2 ml-1 pl-3 border-l-2 border-border/50 flex flex-col gap-1",
        )
        if reports
        else None,
        cls="py-2.5 border-b border-border/50 last:border-0",
        data_entry_uid=row["uid"],
        data_exercise_uid=row["exercise_uid"],
    )


def _more_turn_ins(rows: list[PathStepSubmissionRow]) -> list[FT]:
    """One line per exercise holding more turn-ins than the list shows, opening its exchange."""
    shown: dict[str, int] = {}
    held: dict[str, tuple[int, str]] = {}
    for row in rows:
        key = row["exercise_uid"]
        shown[key] = shown.get(key, 0) + 1
        held[key] = (row["exercise_turn_ins"], row["exercise_title"] or key)
    lines = []
    for key, (total, title) in held.items():
        rest = total - shown[key]
        if rest > 0:
            lines.append(
                P(
                    f"{title}: {rest} earlier turn-in{'s' if rest != 1 else ''} ",
                    A(
                        EXCHANGE_MORE_LABEL,
                        href=f"/exchange?exercise={key}",
                        cls="text-primary hover:underline",
                    ),
                    cls="text-xs text-muted-foreground mt-2",
                    data_more_turn_ins=key,
                )
            )
    return lines


def render_ps_submissions_and_feedback(rows: list[PathStepSubmissionRow]) -> FT:
    """The section's fragment: the list of turn-ins, or one muted line when there is none.

    The page renders the "Submissions & Feedback" heading unconditionally, so an empty
    fragment would read as a headed void.
    """
    if not rows:
        return Div(P(NOTHING_TURNED_IN, cls="text-13 text-muted-foreground"))
    return Div(
        H3("My Submissions", cls="text-base font-semibold mb-2 mt-6"),
        Span(
            f"{len(rows)} submission{'s' if len(rows) != 1 else ''}",
            cls="text-xs text-muted-foreground mb-3 block",
        ),
        Div(*[_submission_row(row) for row in rows]),
        *_more_turn_ins(rows),
    )
