"""The revision page's renderer, per reader and state
====================================================

``render_revised_exercise_detail`` draws a revision for the student it is addressed to or the
teacher who sent it, from the revision and its standing (``get_revision_standing``'s row). The
graph half — every case written through the doors, each link followed — is
``tests/integration/test_revision_page.py``.
"""

from __future__ import annotations

import html
import re
from types import SimpleNamespace
from typing import Any

import pytest
from fasthtml.common import to_xml

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.learning_enums import FeedbackCategory, RevisionBasis
from core.models.exercises.revised_exercise import FeedbackPoint
from ui.learning_loop.revised_exercise import (
    ALL_YOUR_REVISIONS_LABEL,
    BACK_TO_GRADEBOOK_LABEL,
    BACK_TO_THE_EXCHANGE_LABEL,
    BACK_TO_THE_REVIEW_QUEUE_LABEL,
    REVIEW_IT_LABEL,
    SUBMIT_REVISION_LABEL,
    TURN_IN_AGAIN_LABEL,
    VIEW_ORIGINAL_EXERCISE_LABEL,
    VIEW_REPORT_LABEL,
    VIEW_THE_WORK_LABEL,
    render_revised_exercise_detail,
)
from ui.learning_loop.revision_badge import REVISION_BADGE
from ui.teaching.forms import awaits_review, render_review_actions

BASIS = {"to_do": None, "turned_in": RevisionBasis.TURN_IN, "closed": RevisionBasis.APPROVED}
STATES = tuple(BASIS)
#: the pages a state line's link opens: the student's entry, the teacher's review of it
_ENTRY_PAGES = ("/gradebook/", "/teaching/review/")


# boundary: a revision's fields, any of them overridden per test
def _revision(**overrides: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "uid": "re_0000000000000002", "title": "Revision 2", "instructions": "Add the dates.",
        "revision_number": 2, "original_exercise_uid": "ex.a.kestrel", "report_uid": "er_1",
        "created_at": None, "feedback_points": (), "revision_rationale": None,
        "student_uid": "user_student", "user_uid": "user_teacher",
    }  # fmt: skip
    return SimpleNamespace(**{**fields, **overrides})


# boundary: an entry row, any field overridden per test
def _rests_on(**overrides: Any) -> dict[str, Any]:
    return {
        "uid": "ue_0000000000000001", "status": EntityStatus.SUBMITTED.value,
        "created_at": "2026-12-01T10:00:00", "asks_owner": True, "superseded": False,
        **overrides,
    }  # fmt: skip


# boundary: a standing row, any field overridden per test
def _standing(state: str = "to_do", **overrides: Any) -> dict[str, Any]:
    standing: dict[str, Any] = {
        "revision_state": state, "basis": BASIS[state],
        "rests_on": _rests_on() if BASIS[state] else None,
        "exercise_title": "Field notes on the kestrel", "last_title": "Field notes on the kestrel",
        "owner_name": "Ms Rivera", "addressee_name": "Lee", "owner_role": "teacher",
        "newer_revision": None, "student_exchange": True, "teacher_exchange": True,
    }  # fmt: skip
    return {**standing, **overrides}


# boundary: a standing row and revision fields, as the helpers above build them
def _page(
    standing: dict[str, Any], *, by_owner: bool, teaches: bool | None = None, **revision: Any
) -> str:
    return to_xml(
        render_revised_exercise_detail(
            _revision(**revision),
            standing,
            by_owner=by_owner,
            teaches=by_owner if teaches is None else teaches,
        )
    )


def _links(markup: str) -> list[tuple[str, str]]:
    found = re.findall(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', markup, re.DOTALL)
    return [
        (html.unescape(re.sub(r"<[^>]+>", "", label)).strip(), html.unescape(href))
        for href, label in found
    ]


def _labels(markup: str) -> list[str]:
    return [label for label, _href in _links(markup)]


def _line(markup: str) -> str | None:
    found = re.search(r'<p[^>]*data-revision-line="(\w+)"[^>]*>(.*?)</p>', markup, re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", "", found.group(2))).strip() if found else None


# ============================================================================
# 1. The state, in the card's words
# ============================================================================


@pytest.mark.parametrize(("read_by_teacher", "state"), sorted(REVISION_BADGE))
def test_the_badge_is_the_cards_words_for_the_reader(read_by_teacher: bool, state: str) -> None:
    text, _variant = REVISION_BADGE[(read_by_teacher, state)]

    markup = _page(_standing(state), by_owner=read_by_teacher)

    found = re.search(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', markup, re.DOTALL)
    assert found and (found.group(1), found.group(2).strip()) == (state, text)


def test_a_student_to_do_has_no_line_and_her_teacher_reads_one() -> None:
    assert _line(_page(_standing("to_do"), by_owner=False)) is None
    assert _line(_page(_standing("to_do"), by_owner=True)) == "Lee has not turned this in yet."


@pytest.mark.parametrize("by_owner", [False, True], ids=["student", "teacher"])
def test_a_basis_the_rule_does_not_name_is_never_drawn_as_another(by_owner: bool) -> None:
    standing = _standing("turned_in", basis="approved-ish")

    with pytest.raises(AssertionError):
        _page(standing, by_owner=by_owner)


@pytest.mark.parametrize(
    ("basis", "words"),
    [
        (RevisionBasis.TURN_IN, "You turned this in on 01 Dec 2026."),
        (
            RevisionBasis.LATER_VERSION,
            "You turned in a newer version of this exercise on 01 Dec 2026.",
        ),
        (
            RevisionBasis.APPROVED,
            "Your teacher approved your work: there is nothing more to turn in.",
        ),
    ],
)
def test_each_basis_draws_its_own_line(basis: RevisionBasis, words: str) -> None:
    state = "closed" if basis is RevisionBasis.APPROVED else "turned_in"
    markup = _page(_standing(state, basis=basis), by_owner=False)

    found = re.search(r'data-revision-line="(\w+)"[^>]*>(.*?)</p>', markup, re.DOTALL)
    assert found and found.group(1) == basis.value
    assert html.unescape(found.group(2)).strip().startswith(words)


# ============================================================================
# 2-3. The turn-in, by state; the teacher none, and no report
# ============================================================================


@pytest.mark.parametrize(
    ("state", "button"),
    [("to_do", SUBMIT_REVISION_LABEL), ("turned_in", TURN_IN_AGAIN_LABEL), ("closed", None)],
)
def test_the_student_is_offered_the_turn_in_the_state_allows(
    state: str, button: str | None
) -> None:
    labels = _labels(_page(_standing(state), by_owner=False))

    assert [label for label in labels if label in (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)] == (
        [button] if button else []
    )


def test_turn_in_again_is_secondary_and_submit_revision_primary() -> None:
    to_do = _page(_standing("to_do"), by_owner=False)
    turned_in = _page(_standing("turned_in"), by_owner=False)

    submit = re.search(rf'<a[^>]*class="([^"]*)"[^>]*>\s*{SUBMIT_REVISION_LABEL}', to_do)
    again = re.search(rf'<a[^>]*class="([^"]*)"[^>]*>\s*{TURN_IN_AGAIN_LABEL}', turned_in)
    assert submit and again
    assert "bg-primary" in submit.group(1) and "bg-primary" not in again.group(1)


@pytest.mark.parametrize("state", STATES)
def test_the_teacher_is_shown_no_turn_in_and_no_report_where_her_student_is(state: str) -> None:
    student = _labels(_page(_standing(state), by_owner=False))
    teacher = _labels(_page(_standing(state), by_owner=True))

    assert VIEW_REPORT_LABEL in student
    assert not {SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL, VIEW_REPORT_LABEL} & set(teacher)


@pytest.mark.parametrize("state", STATES)
def test_no_turn_in_once_the_exercise_is_removed(state: str) -> None:
    present = _labels(_page(_standing(state), by_owner=False))
    removed = _page(
        _standing(state, exercise_title=None, last_title="Count the swallows"), by_owner=False
    )

    assert not {SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL} & set(_labels(removed))
    assert VIEW_ORIGINAL_EXERCISE_LABEL in present and VIEW_ORIGINAL_EXERCISE_LABEL not in _labels(
        removed
    )
    assert 'data-revision-note="exercise-removed"' in removed


@pytest.mark.parametrize("state", ["to_do", "turned_in"])
def test_no_turn_in_once_a_newer_revision_was_sent_on_its_turn_in(state: str) -> None:
    successor = {"uid": "re_0000000000000005", "revision_number": 3}
    markup = _page(_standing(state, newer_revision=successor), by_owner=False)

    assert not {SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL} & set(_labels(markup))
    assert ("Open revision 3 →", "/revised-exercises/detail?uid=re_0000000000000005") in _links(
        markup
    )


@pytest.mark.parametrize(
    ("by_owner", "sentence"),
    [
        (False, "Your teacher sent revision 3 on this turn-in."),
        (True, "You sent revision 3 on this turn-in."),
    ],
)
def test_the_successor_is_named_in_its_readers_words(by_owner: bool, sentence: str) -> None:
    successor = {"uid": "re_0000000000000005", "revision_number": 3}
    markup = _page(_standing("turned_in", newer_revision=successor), by_owner=by_owner)

    found = re.search(r'data-revision-note="successor"[^>]*>(.*?)</p>', markup, re.DOTALL)
    assert found and sentence in html.unescape(found.group(1))


# ============================================================================
# 9. The teacher's link word
# ============================================================================


# boundary: each case overrides some fields of an entry row
@pytest.mark.parametrize(
    ("rests_on", "label"),
    [
        ({"status": EntityStatus.SUBMITTED.value}, REVIEW_IT_LABEL),
        ({"status": EntityStatus.ACTIVE.value}, REVIEW_IT_LABEL),
        ({"status": EntityStatus.SUBMITTED.value, "superseded": True}, VIEW_THE_WORK_LABEL),
        ({"status": EntityStatus.REVISION_REQUESTED.value}, VIEW_THE_WORK_LABEL),
        ({"status": EntityStatus.COMPLETED.value}, VIEW_THE_WORK_LABEL),
    ],
)
def test_the_teachers_link_reads_review_it_only_while_the_entry_awaits_review(
    rests_on: dict[str, Any], label: str
) -> None:
    markup = _page(_standing("turned_in", rests_on=_rests_on(**rests_on)), by_owner=True)

    assert (label, "/teaching/review/ue_0000000000000001") in _links(markup)
    assert label == (
        REVIEW_IT_LABEL
        if awaits_review(rests_on["status"], rests_on.get("superseded", False))
        else VIEW_THE_WORK_LABEL
    )


def test_a_turn_in_that_asks_no_one_is_named_without_a_link() -> None:
    markup = _page(_standing("turned_in", rests_on=_rests_on(asks_owner=False)), by_owner=True)

    assert _line(markup) == "Lee turned this in on 01 Dec 2026, without asking you for a review."
    assert not [href for _label, href in _links(markup) if href.startswith("/teaching/review/")]


#: (basis, the student's line, the teacher's line) where the entry the state rests on cannot be
#: read: the approved entry once deleted (the approval is the revision's own stamp, so the state
#: stays closed); a turn-in or a later version only when the entry is deleted between the
#: standing's read and the read of the entry, since deleting either re-opens the revision.
UNREAD = [
    (
        RevisionBasis.APPROVED,
        "Your teacher approved your work: there is nothing more to turn in.",
        "You approved Lee's work. It has since been deleted.",
    ),
    (RevisionBasis.TURN_IN, None, "Lee turned this in."),
    (RevisionBasis.LATER_VERSION, None, "Lee turned in a newer version of the exercise."),
]


@pytest.mark.parametrize(("basis", "student", "teacher"), UNREAD)
def test_a_line_whose_entry_cannot_be_read_keeps_its_state_and_links_nothing(
    basis: RevisionBasis, student: str | None, teacher: str
) -> None:
    state = "closed" if basis is RevisionBasis.APPROVED else "turned_in"
    standing = _standing(state, basis=basis, rests_on=None)

    for by_owner, words in ((False, student), (True, teacher)):
        markup = _page(standing, by_owner=by_owner)
        kind = re.search(r'<p[^>]*data-revision-line="(\w+)"', markup)

        assert _line(markup) == words
        assert (kind.group(1) if kind else None) == (None if words is None else basis.value)
        opens = [href for _label, href in _links(markup) if href.startswith(_ENTRY_PAGES)]
        assert opens == []


@pytest.mark.parametrize("status", [s.value for s in EntityStatus])
@pytest.mark.parametrize("superseded", [False, True])
def test_awaits_review_is_the_review_pages_own_rule(status: str, superseded: bool) -> None:
    actions = to_xml(render_review_actions("ue_1", status, None, superseded))

    assert awaits_review(status, superseded) == ("Request Revision" in actions)


# ============================================================================
# 4. The way back, per reader; an owner without the teaching role
# ============================================================================


@pytest.mark.parametrize(
    ("by_owner", "exchange", "back"),
    [
        (False, True, (BACK_TO_THE_EXCHANGE_LABEL, "/exchange?exercise=ex.a.kestrel")),
        (False, False, (BACK_TO_GRADEBOOK_LABEL, "/gradebook")),
        (
            True,
            True,
            (BACK_TO_THE_EXCHANGE_LABEL, "/exchange?exercise=ex.a.kestrel&student=user_student"),
        ),
        (True, False, (BACK_TO_THE_REVIEW_QUEUE_LABEL, "/teaching/queue")),
    ],
)
def test_the_way_back_is_the_exchange_while_it_opens(
    by_owner: bool, exchange: bool, back: tuple[str, str]
) -> None:
    key = "teacher_exchange" if by_owner else "student_exchange"
    links = _links(_page(_standing("to_do", **{key: exchange}), by_owner=by_owner))

    assert [link for link in links if link[0].startswith("←")] == [back]
    assert (ALL_YOUR_REVISIONS_LABEL, "/search?entity_type=revised_exercise") in links


@pytest.mark.parametrize("state", STATES)
def test_an_owner_without_the_teaching_role_is_shown_no_teaching_link(state: str) -> None:
    teaching = _links(_page(_standing(state), by_owner=True, teaches=True))
    member = _links(_page(_standing(state), by_owner=True, teaches=False))

    assert any(href.startswith(("/exchange", "/teaching/")) for _label, href in teaching)
    assert not [
        href
        for _label, href in member
        if href.startswith(("/exchange", "/teaching/", "/gradebook"))
    ]
    assert (ALL_YOUR_REVISIONS_LABEL, "/search?entity_type=revised_exercise") in member


# ============================================================================
# 5. The exercise heads the page
# ============================================================================


@pytest.mark.parametrize(
    ("by_owner", "line"), [(False, "Revision 2 · from Ms Rivera"), (True, "Revision 2 · to Lee")]
)
def test_the_exercises_title_heads_the_page_with_the_cards_line(by_owner: bool, line: str) -> None:
    markup = _page(_standing("to_do"), by_owner=by_owner)

    heading = re.search(r'data-revision-heading="1"[^>]*>(.*?)</p>', markup)
    assert heading and heading.group(1) == "Field notes on the kestrel"
    assert line in html.unescape(markup)
    assert "Revision #2" not in markup and "ex.a.kestrel</" not in markup


def test_a_removed_exercise_is_named_by_its_last_title_and_said_removed() -> None:
    markup = _page(
        _standing("to_do", exercise_title=None, last_title="Count the swallows"), by_owner=False
    )

    heading = re.search(r'data-revision-heading="1"[^>]*>(.*?)</p>', markup)
    assert heading and heading.group(1) == "Count the swallows"
    assert 'data-exercise-removed="1"' in markup and "Exercise removed" in markup


def test_with_no_title_left_the_revision_names_itself_once() -> None:
    markup = _page(_standing("to_do", exercise_title=None, last_title=None), by_owner=False)

    heading = re.search(r'data-revision-heading="1"[^>]*>(.*?)</p>', markup)
    assert heading and heading.group(1) == "Revision 2"
    assert "Revision 2 ·" not in html.unescape(markup)


def test_typed_feedback_points_render_category_label_and_detail() -> None:
    markup = _page(
        _standing("to_do"),
        by_owner=False,
        feedback_points=(
            FeedbackPoint(category=FeedbackCategory.DEPTH, detail="Explore the turning point."),
        ),
    )

    assert "Feedback Points" in markup
    assert FeedbackCategory.DEPTH.get_label() in markup
    assert "Explore the turning point." in markup
