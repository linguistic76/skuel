"""The report page's renderer: the header and the revision box, per state
=========================================================================

``render_entry_report_detail`` draws one EntryReport for the student it was written for, from
the owner read's row (the author's name, the entry it answers, the revision sent with it) and
that revision's standing (``get_revision_standing``'s row, the revision page's own read). The
graph half — every case written through the doors, each link followed, the box held equal to
the revision page per case — is ``tests/integration/test_report_page.py``.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from typing import Any

import pytest
from fasthtml.common import to_xml

from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.learning_enums import AssessmentOutcome, RevisionBasis, RevisionTurnIn
from core.models.enums.pipeline import ReportSource
from core.models.report.entry_report import EntryReport
from core.ports.query_types import ReportRevision, ReportTurnIn
from ui.learning_loop.report import (
    TO_DO_SENTENCE,
    TURN_IN_DELETED,
    VIEW_IT_LABEL,
    VIEW_REVISION_INSTRUCTIONS_LABEL,
    YOUR_TEACHER,
    render_entry_report_detail,
)
from ui.learning_loop.report_words import REPORT_OUTCOME_WORDS
from ui.learning_loop.revised_exercise import (
    SUBMIT_REVISION_LABEL,
    TURN_IN_AGAIN_LABEL,
    student_turn_in,
)
from ui.learning_loop.revision_badge import REVISION_BADGE

TEACHER = "user_00000000000000aa"
STUDENT = "user_00000000000000bb"
WHEN = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
BASIS = {"to_do": None, "turned_in": RevisionBasis.TURN_IN, "closed": RevisionBasis.APPROVED}
REVISION = ReportRevision(
    uid="re_0000000000000003", revision_number=2, original_exercise_uid="ex.a.kestrel"
)
TURN_IN = ReportTurnIn(uid="ue_0000000000000002", version=2, created_at="2026-12-01T10:00:00")
#: a case's changes to a standing row, any field
Overrides = dict[str, Any]  # boundary: a standing row's fields, overridden per case


def _report(**overrides: Any) -> EntryReport:  # boundary: an EntryReport's fields, overridden
    fields: dict[str, Any] = {
        "uid": "er_0000000000000001", "title": "Revision requested on 'Field notes'",
        "user_uid": STUDENT, "author_uid": TEACHER, "created_by": TEACHER,
        "status": EntityStatus.COMPLETED, "processor_type": ReportSource.HUMAN,
        "assessment_outcome": AssessmentOutcome.NEEDS_REVISION,
        "processed_content": "Tighten the second paragraph.", "created_at": WHEN,
        "subject_uid": TURN_IN["uid"],
    }  # fmt: skip
    return EntryReport(entity_type=EntityType.ENTRY_REPORT, **{**fields, **overrides})


# boundary: a standing row, any field overridden per test
def _standing(state: str = "to_do", **overrides: Any) -> dict[str, Any]:
    rests_on = (
        {"uid": "ue_0000000000000004", "status": EntityStatus.SUBMITTED.value,
         "created_at": "2026-12-03T10:00:00", "asks_owner": True, "superseded": False}
        if BASIS[state] else None
    )  # fmt: skip
    return {
        "revision_state": state, "basis": BASIS[state], "rests_on": rests_on,
        "exercise_title": "Field notes", "last_title": "Field notes", "owner_name": "Ms Rivera",
        "addressee_name": "Lee", "owner_role": "teacher", "newer_revision": None,
        "student_exchange": True, "teacher_exchange": True, **overrides,
    }  # fmt: skip


def _page(
    report: EntryReport | None = None,
    *,
    author_name: str | None = "Ms Rivera",
    turn_in: ReportTurnIn | None = TURN_IN,
    standing: dict[str, Any] | None = None,  # boundary: a standing row
    revision: ReportRevision | None = REVISION,
) -> str:
    return to_xml(
        render_entry_report_detail(
            report or _report(),
            author_name=author_name,
            turn_in=turn_in,
            revision=revision if standing is not None else None,
            standing=standing,  # type: ignore[arg-type]
        )
    )


def _plain(markup: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def _box(page: str) -> str:
    start = page.rfind("<div", 0, page.index("data-revision-box="))
    return page[start : page.index("Back to GradeBook", start)]


def _labels(markup: str) -> list[str]:
    return [_plain(label) for label in re.findall(r"<a[^>]*>(.*?)</a>", markup, re.DOTALL)]


def _underlined(markup: str) -> list[str]:
    return [
        tag
        for tag in re.findall(r"<a\b[^>]*>", markup)
        if re.search(r'class="[^"]*\bunderline\b', tag)
    ]


def _meta(page: str, kind: str) -> str:
    found = re.search(rf'<p[^>]*data-report-meta="{kind}"[^>]*>(.*?)</p>', page, re.DOTALL)
    assert found, kind
    return _plain(found.group(1))


# ============================================================================
# The one turn-in decision
# ============================================================================


@pytest.mark.parametrize(
    ("state", "overrides", "exercise", "expected"),
    [
        ("to_do", {}, "ex.a.kestrel", RevisionTurnIn.SUBMIT),
        ("turned_in", {}, "ex.a.kestrel", RevisionTurnIn.AGAIN),
        ("closed", {}, "ex.a.kestrel", None),
        (
            "turned_in",
            {"newer_revision": {"uid": "re_5", "revision_number": 3}},
            "ex.a.kestrel",
            None,
        ),
        ("to_do", {"exercise_title": None}, "ex.a.kestrel", None),
        ("to_do", {}, None, None),
        ("something_else", {}, "ex.a.kestrel", None),
    ],
)
def test_one_decision_offers_the_turn_in_by_the_standing(
    state: str, overrides: Overrides, exercise: str | None, expected: RevisionTurnIn | None
) -> None:
    standing = {**_standing("to_do"), "revision_state": state, **overrides}

    assert student_turn_in(standing, exercise_uid=exercise) is expected  # type: ignore[arg-type]


# ============================================================================
# The box
# ============================================================================


@pytest.mark.parametrize("state", sorted(BASIS))
def test_the_box_names_the_state_in_the_students_words(state: str) -> None:
    box = _box(_page(standing=_standing(state)))
    found = re.search(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', box, re.DOTALL)

    assert found is not None
    assert (found.group(1), _plain(found.group(2))) == (state, REVISION_BADGE[(False, state)][0])
    assert "Revision 2" in _plain(box)


@pytest.mark.parametrize(
    ("state", "overrides", "turn_in"),
    [
        ("to_do", {}, [SUBMIT_REVISION_LABEL]),
        ("turned_in", {}, [TURN_IN_AGAIN_LABEL]),
        ("closed", {}, []),
        ("turned_in", {"newer_revision": {"uid": "re_0000000000000005", "revision_number": 3}}, []),
        ("to_do", {"exercise_title": None}, []),
    ],
)
def test_the_box_offers_the_revision_pages_turn_in(
    state: str, overrides: Overrides, turn_in: list[str]
) -> None:
    box = _box(_page(standing=_standing(state, **overrides)))
    labels = _labels(box)

    assert VIEW_REVISION_INSTRUCTIONS_LABEL in labels
    assert [
        label for label in labels if label in (SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL)
    ] == turn_in


@pytest.mark.parametrize(
    ("state", "overrides", "kinds"),
    [
        ("turned_in", {}, ["turn_in"]),
        ("closed", {}, ["approved"]),
        ("turned_in", {"basis": RevisionBasis.LATER_VERSION}, ["later_version"]),
    ],
)
def test_the_box_carries_the_revision_pages_line(
    state: str, overrides: Overrides, kinds: list[str]
) -> None:
    box = _box(_page(standing=_standing(state, **overrides)))

    assert re.findall(r'data-revision-line="(\w+)"', box) == kinds
    assert TO_DO_SENTENCE not in _plain(box)


def test_an_approval_whose_work_is_deleted_keeps_its_line_without_a_link() -> None:
    """Closed is the revision's own stamp, so it stays closed once the approved entry is
    deleted: the box keeps the revision page's sentence, offers no turn-in and links no entry."""
    box = _box(_page(standing=_standing("closed", rests_on=None)))
    line = re.search(r'<p[^>]*data-revision-line="approved"[^>]*>(.*?)</p>', box, re.DOTALL)

    assert line is not None
    assert _plain(line.group(1)) == (
        "Your teacher approved your work: there is nothing more to turn in."
    )
    assert _underlined(box) == []
    assert not {SUBMIT_REVISION_LABEL, TURN_IN_AGAIN_LABEL} & set(_labels(box))
    assert "bg-muted/30" in box[: box.index(">") + 1]


def test_a_newer_revision_and_a_removed_exercise_are_said() -> None:
    successor = _box(
        _page(
            standing=_standing(
                "turned_in", newer_revision={"uid": "re_0000000000000005", "revision_number": 3}
            )
        )
    )
    removed = _box(_page(standing=_standing("to_do", exercise_title=None)))

    assert 'data-revision-note="successor"' in successor
    assert "Open revision 3 →" in _labels(successor)
    assert 'data-revision-note="exercise-removed"' in removed
    assert TO_DO_SENTENCE not in _plain(removed)


@pytest.mark.parametrize(
    ("state", "overrides", "amber"),
    [
        ("to_do", {}, True),
        ("turned_in", {}, False),
        ("closed", {}, False),
        ("to_do", {"exercise_title": None}, False),
    ],
)
def test_the_box_is_amber_only_while_to_do_and_no_text_link_sits_on_amber(
    state: str, overrides: Overrides, amber: bool
) -> None:
    box = _box(_page(standing=_standing(state, **overrides)))
    tag = box[: box.index(">") + 1]

    assert ("bg-amber-50" in tag) is amber
    assert ("bg-muted/30" in tag) is not amber
    if amber:
        assert TO_DO_SENTENCE in _plain(box)
        assert _underlined(box) == []


def test_no_box_without_a_revision_or_its_standing() -> None:
    assert "data-revision-box=" not in _page(standing=None)
    assert "data-revision-box=" not in to_xml(
        render_entry_report_detail(
            _report(), author_name="Ms Rivera", turn_in=TURN_IN, revision=REVISION, standing=None
        )
    )


# ============================================================================
# The header
# ============================================================================


@pytest.mark.parametrize(
    ("report", "author_name", "expected"),
    [
        (_report(), "Ms Rivera", "From Ms Rivera · 02 Dec 2026"),
        (_report(), "rhoward", "From rhoward · 02 Dec 2026"),
        (_report(), None, f"From {YOUR_TEACHER} · 02 Dec 2026"),
        (
            _report(processor_type=ReportSource.LLM, author_uid=None, created_by=None),
            None,
            "02 Dec 2026",
        ),
    ],
)
def test_the_author_line_names_the_author_and_never_the_owner(
    report: EntryReport, author_name: str | None, expected: str
) -> None:
    page = _page(report, author_name=author_name)

    assert _meta(page, "author") == expected
    assert STUDENT not in page


@pytest.mark.parametrize(
    ("turn_in", "expected", "linked"),
    [
        (TURN_IN, "For your turn-in v2 of 01 Dec 2026. View it →", True),
        (ReportTurnIn(uid="ue_0000000000000009", version=None, created_at="2026-12-01T10:00:00"),
         "For your entry of 01 Dec 2026. View it →", True),
        (None, TURN_IN_DELETED, False),
    ],
)  # fmt: skip
def test_the_turn_in_line_opens_the_entry_the_report_answers(
    turn_in: ReportTurnIn | None, expected: str, linked: bool
) -> None:
    page = _page(turn_in=turn_in)
    line = re.search(r'<p[^>]*data-report-meta="turn-in"[^>]*>(.*?)</p>', page, re.DOTALL)

    assert line is not None
    assert _plain(line.group(1)) == expected
    hrefs = re.findall(r'href="([^"]*)"', line.group(1))
    assert hrefs == ([f"/gradebook/{turn_in['uid']}"] if linked and turn_in else [])
    if linked:
        assert VIEW_IT_LABEL in _labels(line.group(1))


@pytest.mark.parametrize("outcome", list(AssessmentOutcome))
def test_the_header_says_what_the_report_did_in_the_sections_words(
    outcome: AssessmentOutcome,
) -> None:
    page = _page(_report(assessment_outcome=outcome))
    found = re.search(r'data-report-outcome="(\w+)"[^>]*>(.*?)</span>', page, re.DOTALL)

    assert found is not None
    assert (found.group(1), _plain(found.group(2))) == (
        outcome.value,
        REPORT_OUTCOME_WORDS[outcome],
    )


def test_a_report_with_no_outcome_wears_no_outcome_badge() -> None:
    page = _page(_report(assessment_outcome=None, processor_type=ReportSource.LLM, author_uid=None))

    assert "data-report-outcome=" not in page


@pytest.mark.parametrize("state", sorted(BASIS))
def test_no_raw_id_reaches_the_reader(state: str) -> None:
    page = _page(standing=_standing(state))
    shown = _plain(re.sub(r'href="[^"]*"', "", page))

    assert re.findall(r"\b[a-z]{2,12}_[0-9a-f]{16}\b", shown) == []
