"""
Revised Exercise UI Components
================================

Renderer for the RevisedExercise detail view (/revised-exercises/detail), read by the student
it is addressed to and by the teacher who sent it. List surfaces live on the GradeBook exchange
lines and /exchange threads; every revision its reader may read is on `/search`.

The page says where the revision stands in the words the `/search` card gives the same reader
(``REVISION_BADGE``), and one line saying what that state rests on with the one link that reader
can open. It offers the student the turn-in the state allows; the teacher, no turn-in and no
report (a report is the student's own read).
"""

from typing import Any, assert_never
from urllib.parse import urlencode

from fasthtml.common import FT, H3, A, Div, P, Span

from core.models.enums.learning_enums import FeedbackCategory, RevisionBasis, RevisionTurnIn
from core.models.exercises.revised_exercise import FeedbackPoint, RevisedExercise
from core.models.exercises.revision_turn_in import (
    EXERCISE_REMOVED_FOR_STUDENT,
    SENT_BY_YOU,
    newer_revision_name,
    turn_in_refusal_words,
)
from core.models.search_request import REVISION_STATE_TO_DO, REVISION_STATE_TURNED_IN
from core.ports.query_types import (
    NewerRevision,
    RevisionRestsOn,
    RevisionStanding,
    TurnInRefusalRow,
)
from ui.components import ButtonT
from ui.feedback import Badge, BadgeT
from ui.gradebook.summary import EXERCISE_REMOVED_LABEL
from ui.layout import Size
from ui.learning_loop.revision_badge import revision_badge
from ui.patterns.error_banner import render_error_banner
from ui.patterns.format_date import format_date
from ui.primitives import ButtonLink
from ui.search.links import REVISED_EXERCISES_SEARCH_HREF
from ui.teaching.forms import awaits_review
from ui.user_entry.forms import submit_page_href

# ============================================================================
# DETAIL VIEW
# ============================================================================

# The page's way to every revision its reader may read: the search page opened on
# revised exercises — for the student, the ones sent to them; for the teacher who
# sent this one, the ones they sent.
ALL_YOUR_REVISIONS_LABEL = "All your revisions →"

SUBMIT_REVISION_LABEL = "Submit Revision"
TURN_IN_AGAIN_LABEL = "Turn in again"
VIEW_REPORT_LABEL = "View Report"
VIEW_ORIGINAL_EXERCISE_LABEL = "View Original Exercise"
BACK_TO_THE_EXCHANGE_LABEL = "← Back to the exchange"
BACK_TO_GRADEBOOK_LABEL = "← Back to GradeBook"
BACK_TO_THE_REVIEW_QUEUE_LABEL = "← Review queue"
BACK_TO_THE_REVISION_LABEL = "← Back to the revision"
REVIEW_IT_LABEL = "Review it →"
VIEW_THE_WORK_LABEL = "View the work →"

#: the words of each turn-in a revision offers its student
TURN_IN_LABELS: dict[RevisionTurnIn, str] = {
    RevisionTurnIn.SUBMIT: SUBMIT_REVISION_LABEL,
    RevisionTurnIn.AGAIN: TURN_IN_AGAIN_LABEL,
}

_LINE = "text-sm text-muted-foreground mt-2"


def _link(text: str, href: str) -> FT:
    return A(text, href=href, cls="text-primary underline font-medium")


def _line(kind: str, *parts: Any) -> FT:  # boundary: fasthtml-elements
    """One sentence under the badges, with a handle a test can read (``data-revision-line``)."""
    return P(*parts, cls=_LINE, data_revision_line=kind)


#: the student's line once her teacher approved her work: the state is closed
APPROVED_SENTENCE = "Your teacher approved your work: there is nothing more to turn in."


def student_state_line(standing: RevisionStanding, rests_on: RevisionRestsOn | None) -> FT | None:
    """What the student's state rests on, linking her own entry. Nothing while it is to do.

    The approval keeps its sentence once the approved entry is deleted (it is the revision's
    own stamp) and links nothing. A turn-in or a later version that cannot be read draws no
    line: deleting either re-opens the revision, so only a delete landing inside the standing's
    own read leaves one.
    """
    basis = standing["basis"]
    if basis is RevisionBasis.APPROVED and rests_on is None:
        return _line(basis.value, APPROVED_SENTENCE)
    if rests_on is None or basis is None:
        return None
    href = f"/gradebook/{rests_on['uid']}"
    when = format_date(rests_on["created_at"])
    match basis:
        case RevisionBasis.TURN_IN:
            words = (f"You turned this in on {when}. ", _link("View what you turned in →", href))
        case RevisionBasis.LATER_VERSION:
            words = (
                f"You turned in a newer version of this exercise on {when}. ",
                _link("View it →", href),
            )
        case RevisionBasis.APPROVED:
            words = (f"{APPROVED_SENTENCE} ", _link("View the approved work →", href))
        case _:
            assert_never(basis)
    return _line(basis.value, *words)


def _teacher_state_line(
    standing: RevisionStanding, rests_on: RevisionRestsOn | None, *, teaches: bool
) -> FT:
    """What the state rests on, in the words of the teacher who sent the revision.

    Its link opens the entry's review page — only where the entry asks her and she holds the
    teaching role the review page requires; it reads "Review it" while the entry awaits her
    review (the review page's own rule, ``awaits_review``) and "View the work" otherwise.

    An entry that cannot be read is named without a link and without its date: the approved
    entry once deleted, and a turn-in or a later version deleted inside the standing's own
    read (deleting either re-opens the revision).
    """
    student = standing["addressee_name"] or "The student"
    basis = standing["basis"]
    if basis is None:
        return _line(REVISION_STATE_TO_DO, f"{student} has not turned this in yet.")
    if rests_on is None:
        match basis:
            case RevisionBasis.TURN_IN:
                gone = f"{student} turned this in."
            case RevisionBasis.LATER_VERSION:
                gone = f"{student} turned in a newer version of the exercise."
            case RevisionBasis.APPROVED:
                gone = f"You approved {student}'s work. It has since been deleted."
            case _:
                assert_never(basis)
        return _line(basis.value, gone)
    when = format_date(rests_on["created_at"])
    match basis:
        case RevisionBasis.TURN_IN:
            lead = f"{student} turned this in on {when}"
        case RevisionBasis.LATER_VERSION:
            lead = f"{student} turned in a newer version of the exercise on {when}"
        case RevisionBasis.APPROVED:
            lead = f"You approved {student}'s work"
        case _:
            assert_never(basis)
    if not rests_on["asks_owner"]:
        return _line(basis.value, f"{lead}, without asking you for a review.")
    if not teaches:
        return _line(basis.value, f"{lead}.")
    label = (
        REVIEW_IT_LABEL
        if awaits_review(rests_on["status"], rests_on["superseded"])
        else VIEW_THE_WORK_LABEL
    )
    return _line(basis.value, f"{lead}. ", _link(label, f"/teaching/review/{rests_on['uid']}"))


def revision_detail_href(uid: str) -> str:
    """The revision page of ``uid``."""
    return f"/revised-exercises/detail?{urlencode({'uid': uid})}"


def _newer_revision_link(successor: NewerRevision) -> FT:
    """The link to a newer revision, named as the revision page names it."""
    name = newer_revision_name(successor["revision_number"])
    return _link(f"Open {name} →", revision_detail_href(successor["uid"]))


def successor_line(standing: RevisionStanding, *, by_owner: bool) -> FT | None:
    """A newer revision sent on the entry this one's state rests on: say so and link it."""
    successor = standing["newer_revision"]
    if successor is None:
        return None
    name = newer_revision_name(successor["revision_number"])
    sent = (
        f"You sent {name} on this turn-in. "
        if by_owner
        else f"Your teacher sent {name} on this turn-in. "
    )
    return P(sent, _newer_revision_link(successor), cls=_LINE, data_revision_note="successor")


def turn_in_withheld(
    revision_uid: str, *, refusal: TurnInRefusalRow | None, sent_by_reader: bool
) -> FT:
    """What the Submit page draws in place of its form for a revision its reader cannot turn in.

    For the teacher who sent it, that only its student turns it in; for that student, the turn-in
    door's refusal in its words, with the newer revision linked when one was sent. Then the way
    back to the revision.
    """
    if sent_by_reader:
        words, kind, newer = SENT_BY_YOU, "sent-by-you", None
    else:
        assert refusal is not None  # the caller draws a form otherwise
        words, kind, newer = (
            turn_in_refusal_words(refusal),
            refusal["refusal"].value,
            refusal["newer_revision"],
        )
    return Div(
        render_error_banner(words, severity="info"),
        P(_newer_revision_link(newer), cls="text-sm mt-3") if newer is not None else None,
        ButtonLink(
            BACK_TO_THE_REVISION_LABEL,
            href=revision_detail_href(revision_uid),
            cls=(ButtonT.ghost, "mt-4"),
            size="sm",
        ),
        data_turn_in_withheld=kind,
    )


def removed_line(standing: RevisionStanding, *, by_owner: bool) -> FT:
    """The exercise is gone: a turn-in can no longer reach the teacher."""
    if by_owner:
        student = standing["addressee_name"] or "The student"
        text = (
            f"This exercise was removed, so {student} can no longer turn in work that reaches you."
        )
    else:
        text = EXERCISE_REMOVED_FOR_STUDENT
    return P(text, cls=_LINE, data_revision_note="exercise-removed")


def student_turn_in(
    standing: RevisionStanding, *, exercise_uid: str | None
) -> RevisionTurnIn | None:
    """The turn-in a revision offers the student it is addressed to — the one decision the
    revision page and the report page's revision box both read.

    ``SUBMIT`` while it is to do, ``AGAIN`` once turned in; none once it is closed, once a newer
    revision was sent on the turn-in its state rests on, or once its exercise is removed (or it
    names none: a turn-in could reach no teacher).
    """
    if not exercise_uid or not standing["exercise_title"] or standing["newer_revision"] is not None:
        return None
    state = standing["revision_state"]
    if state == REVISION_STATE_TO_DO:
        return RevisionTurnIn.SUBMIT
    if state == REVISION_STATE_TURNED_IN:
        return RevisionTurnIn.AGAIN
    return None


def _feedback_section(
    # boundary: the model's own field type — a parsed FeedbackPoint, or a stored row it could not parse
    feedback_points: tuple[FeedbackPoint, ...] | tuple[Any, ...],
) -> FT | None:
    if not feedback_points:
        return None
    point_items = []
    for fp in feedback_points:
        category = getattr(fp, "category", None)
        detail = getattr(fp, "detail", "") or ""
        if isinstance(category, FeedbackCategory):
            category_label = category.get_label()
            category_color = category.get_color()
        else:
            category_label = str(category or "")
            category_color = "#6B7280"
        point_items.append(
            Div(
                Span(
                    category_label,
                    cls="text-xs font-medium px-2 py-0.5 rounded-sm",
                    style=f"background-color: {category_color}20; color: {category_color}",
                ),
                P(detail, cls="text-sm mt-1"),
                cls="mb-3",
            )
        )
    return Div(H3("Feedback Points", cls="font-semibold mb-3"), *point_items, cls="mb-6")


def render_revised_exercise_detail(
    revision: RevisedExercise,
    standing: RevisionStanding,
    *,
    by_owner: bool,
    teaches: bool,
) -> FT:
    """Render a revision for its reader: the student it is addressed to, or the teacher who sent it.

    Headed by the exercise it revises — its title, else its last title and "Exercise removed" —
    with "Revision N · from <teacher>" (to the student) or "· to <student>" (to the teacher)
    beneath, as its `/search` card; the state badge in that reader's words (none once the
    exercise is removed) and the line saying what it rests on; a line naming the newer revision
    sent on that turn-in, and one saying the exercise was removed. The student is offered "Submit Revision" while it is to do and "Turn in
    again" once turned in — neither once it is closed, once a newer revision was sent on its
    turn-in or once the exercise is gone — and the report. The way back is the exchange the
    revision belongs to, while it has something to show; else the GradeBook (the student) or the
    review queue (the teacher). An owner without the teaching role (``teaches`` false) is shown
    no link a teaching page would refuse her.

    Args:
        revision: The RevisedExercise, as the audience read admitted it.
        standing: ``get_revision_standing``'s row for it.
        by_owner: The reader is the teacher who sent it (its owner), not its student.
        teaches: The owner holds the teaching role (ignored for the student).
    """
    number = revision.revision_number or 1
    own_title = revision.title or f"Revision {number}"
    removed = not standing["exercise_title"]
    exercise_title = standing["exercise_title"] or standing["last_title"]
    state = standing["revision_state"]
    rests_on = standing["rests_on"]
    exercise_uid = revision.original_exercise_uid or ""

    meta_parts: list[str] = []
    if exercise_title:
        meta_parts.append(f"Revision {number}")
    name = standing["addressee_name"] if by_owner else standing["owner_name"]
    if name:
        meta_parts.append(f"to {name}" if by_owner else f"from {name}")
    date_str = format_date(revision.created_at)
    if date_str:
        meta_parts.append(date_str)

    badges: list[FT] = []
    # A removed exercise's revision takes no turn-in: it is in no state a badge could name.
    state_badge = None if removed else revision_badge(state, read_by_teacher=by_owner, size=Size.sm)
    if state_badge is not None:
        badges.append(state_badge)
    if removed:
        badges.append(
            Badge(
                EXERCISE_REMOVED_LABEL,
                variant=BadgeT.outline,
                size=Size.sm,
                data_exercise_removed="1",
            )
        )

    state_line = (
        _teacher_state_line(standing, rests_on, teaches=teaches)
        if by_owner
        else student_state_line(standing, rests_on)
    )
    successor_note = successor_line(standing, by_owner=by_owner)
    removed_note = removed_line(standing, by_owner=by_owner) if removed else None

    instructions = revision.instructions or ""
    instructions_section = Div(
        H3("Revision Instructions", cls="font-semibold mb-3"),
        P(instructions, cls="text-sm whitespace-pre-wrap leading-relaxed")
        if instructions
        else render_error_banner(
            "Revision instructions are missing — this revision may have incomplete data.",
            severity="warning",
        ),
        cls="mb-6",
    )
    rationale_section = (
        Div(
            H3("Revision Rationale", cls="font-semibold mb-3"),
            P(revision.revision_rationale, cls="text-sm whitespace-pre-wrap leading-relaxed"),
            cls="mb-6",
        )
        if revision.revision_rationale
        else None
    )

    links: list[FT] = []
    if exercise_uid and not removed:
        links.append(
            ButtonLink(
                VIEW_ORIGINAL_EXERCISE_LABEL,
                href=f"/exercises/get?{urlencode({'uid': exercise_uid})}",
                cls=ButtonT.ghost,
                size="sm",
            )
        )
    if not by_owner:
        turn_in = student_turn_in(standing, exercise_uid=exercise_uid)
        if turn_in is not None:
            links.append(
                ButtonLink(
                    TURN_IN_LABELS[turn_in],
                    href=submit_page_href(revision.uid),
                    cls=ButtonT.primary if turn_in is RevisionTurnIn.SUBMIT else ButtonT.ghost,
                    size="sm",
                )
            )
        if revision.report_uid:
            links.append(
                ButtonLink(
                    VIEW_REPORT_LABEL,
                    href=f"/entry-reports/detail?{urlencode({'uid': revision.report_uid})}",
                    cls=ButtonT.ghost,
                    size="sm",
                )
            )

    back_links: list[FT] = []
    if not by_owner:
        if standing["student_exchange"] and exercise_uid:
            back_links.append(
                ButtonLink(
                    BACK_TO_THE_EXCHANGE_LABEL,
                    href=f"/exchange?{urlencode({'exercise': exercise_uid})}",
                    cls=ButtonT.ghost,
                )
            )
        else:
            back_links.append(
                ButtonLink(BACK_TO_GRADEBOOK_LABEL, href="/gradebook", cls=ButtonT.ghost)
            )
    elif teaches:
        if standing["teacher_exchange"] and exercise_uid and revision.student_uid:
            query = urlencode({"exercise": exercise_uid, "student": revision.student_uid})
            back_links.append(
                ButtonLink(BACK_TO_THE_EXCHANGE_LABEL, href=f"/exchange?{query}", cls=ButtonT.ghost)
            )
        else:
            back_links.append(
                ButtonLink(
                    BACK_TO_THE_REVIEW_QUEUE_LABEL, href="/teaching/queue", cls=ButtonT.ghost
                )
            )
    back_links.append(
        ButtonLink(ALL_YOUR_REVISIONS_LABEL, href=REVISED_EXERCISES_SEARCH_HREF, cls=ButtonT.ghost)
    )

    return Div(
        Div(
            P(exercise_title or own_title, cls="text-xl font-bold mb-1", data_revision_heading="1"),
            P(" · ".join(meta_parts), cls="text-sm text-muted-foreground") if meta_parts else None,
            Div(*badges, cls="flex flex-wrap gap-2 mt-2") if badges else None,
            state_line,
            successor_note,
            removed_note,
            cls="mb-6",
        ),
        instructions_section,
        _feedback_section(revision.feedback_points),
        rationale_section,
        Div(*links, cls="flex flex-wrap gap-2 mb-6") if links else None,
        Div(*back_links, cls="mt-6 flex flex-wrap gap-2"),
    )
