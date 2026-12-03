"""The step page's Submissions & Feedback section, drawn from its rows.

One list of the learner's turn-ins on the step's exercises: each row stacks its title, its
turn-in note, its badge and links (a line that wraps), then one plain-text line per report.
The exercise's newest turn-in wears the pill's own badge (``ExerciseStanding.derive`` over
that turn-in); every earlier one "Earlier version". An exercise holding more turn-ins than
the list shows gets one line opening its exchange. The integration world that writes each
case through the doors is ``tests/integration/test_step_submissions_section.py``.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, cast

import pytest
from fasthtml.common import to_xml

from core.models.enums.learning_enums import AssessmentOutcome
from core.models.enums.pipeline import ExerciseStanding
from core.ports.query_types import PathStepSubmissionReport, PathStepSubmissionRow
from core.services.user_entry.learning_loop_query import LearningLoopQueryService
from core.utils.result_simplified import Result
from ui.learning_loop.exercise_status import EXERCISE_STANDING_WORDS
from ui.learning_loop.report_words import NO_OUTCOME_WORDS, REPORT_OUTCOME_WORDS, report_words
from ui.learning_loop.submissions_section import (
    EARLIER_VERSION_LABEL,
    NOTHING_TURNED_IN,
    render_ps_submissions_and_feedback,
    submission_badge,
    turn_in_standing,
)


def _report(uid: str, outcome: AssessmentOutcome | None) -> PathStepSubmissionReport:
    return PathStepSubmissionReport(uid=uid, outcome=outcome)


# boundary: the row's field values, each test overriding a few
def _row(**overrides: Any) -> PathStepSubmissionRow:
    base: dict[str, Any] = {  # boundary: a PathStepSubmissionRow being assembled
        "uid": "ue_1",
        "title": "Field notes v1",
        "status": "submitted",
        "created_at": "2026-12-01T10:00:00",
        "revision": 1,
        "exercise_uid": "ex.a.kestrel",
        "exercise_title": "Field notes",
        "reports": [],
        "revision_uid": None,
        "is_newest": True,
        "exercise_turn_ins": 1,
    }
    return cast("PathStepSubmissionRow", base | overrides)


# ============================================================================
# The words
# ============================================================================


def test_every_outcome_has_its_words() -> None:
    assert set(REPORT_OUTCOME_WORDS) == set(AssessmentOutcome)
    assert len(set(REPORT_OUTCOME_WORDS.values())) == len(AssessmentOutcome)


def test_a_report_with_no_outcome_has_words_of_its_own() -> None:
    assert report_words(None) == NO_OUTCOME_WORDS
    assert NO_OUTCOME_WORDS not in REPORT_OUTCOME_WORDS.values()


# ============================================================================
# The badge: the pill's rule over the newest turn-in, "Earlier version" for the rest
# ============================================================================


@pytest.mark.parametrize(
    ("status", "reports", "revision", "standing"),
    [
        ("submitted", [], None, ExerciseStanding.SUBMITTED),
        ("active", [], None, ExerciseStanding.SUBMITTED),
        ("submitted", [AssessmentOutcome.AI_EVALUATED], None, ExerciseStanding.FEEDBACK_AVAILABLE),
        ("completed", [AssessmentOutcome.APPROVED], None, ExerciseStanding.FEEDBACK_AVAILABLE),
        (
            "revision_requested",
            [AssessmentOutcome.NEEDS_REVISION],
            "re_1",
            ExerciseStanding.REVISION_REQUESTED,
        ),
        ("completed", [AssessmentOutcome.NEEDS_REVISION], "re_1", ExerciseStanding.APPROVED),
        ("submitted", [None], None, ExerciseStanding.SUBMITTED),
    ],
    ids=["awaiting", "asks-none", "ai-report", "reported", "revision", "approved", "no-outcome"],
)
def test_the_newest_turn_in_wears_the_pills_badge(
    status: str,
    reports: list[AssessmentOutcome | None],
    revision: str | None,
    standing: ExerciseStanding,
) -> None:
    row = _row(
        status=status,
        reports=[_report(f"er_{i}", o) for i, o in enumerate(reports)],
        revision_uid=revision,
    )

    assert turn_in_standing(row) is standing
    html = to_xml(submission_badge(row))
    assert f'data-exercise-standing="{standing.value}"' in html
    assert EXERCISE_STANDING_WORDS[standing][0] in html


def test_an_earlier_turn_in_reads_earlier_version_and_no_standing() -> None:
    row = _row(status="revision_requested", reports=[_report("er_1", AssessmentOutcome.NEEDS_REVISION)],
               revision_uid="re_1", is_newest=False)  # fmt: skip

    html = to_xml(submission_badge(row))

    assert EARLIER_VERSION_LABEL in html
    assert 'data-earlier-version="true"' in html
    assert "data-exercise-standing" not in html


# ============================================================================
# The list
# ============================================================================


def test_nothing_turned_in_draws_one_line() -> None:
    html = to_xml(render_ps_submissions_and_feedback([]))

    assert NOTHING_TURNED_IN in html.replace("&#x27;", "'")
    assert "My Submissions" not in html


def test_each_turn_in_is_one_row_with_its_reports_as_plain_lines() -> None:
    rows = [
        _row(uid="ue_2", reports=[_report("er_3", AssessmentOutcome.AI_EVALUATED),
                                  _report("er_2", AssessmentOutcome.NEEDS_REVISION)],
             status="revision_requested", revision_uid="re_1"),
        _row(uid="ue_1", is_newest=False, reports=[_report("er_1", None)]),
    ]  # fmt: skip

    html = to_xml(render_ps_submissions_and_feedback(rows))

    assert re.findall(r'data-entry-uid="([^"]+)"', html) == ["ue_2", "ue_1"]
    lines = re.findall(r'<div[^>]*data-report-uid="([^"]+)"[^>]*>(.*?)</div>', html, re.DOTALL)
    assert [uid for uid, _inner in lines] == ["er_3", "er_2", "er_1"]
    words = [
        re.sub(r"<[^>]+>", " ", inner).split("View Report")[0].strip() for _uid, inner in lines
    ]
    assert words == ["AI feedback", "Asked for a revision", NO_OUTCOME_WORDS]
    assert all("rounded-full" not in inner for _uid, inner in lines)
    assert all("/entry-reports/detail?uid=" in inner for _uid, inner in lines)
    assert "2 submissions" in html
    assert "Revise" not in html


def test_a_row_offers_its_submission_and_its_exchange_and_nothing_else() -> None:
    html = to_xml(render_ps_submissions_and_feedback([_row()]))

    hrefs = re.findall(r'href="([^"]+)"', html)
    assert hrefs == ["/gradebook/ue_1", "/exchange?exercise=ex.a.kestrel"]


def test_the_row_stacks_and_wraps_and_a_long_title_breaks() -> None:
    html = to_xml(render_ps_submissions_and_feedback([_row(title="x" * 120)]))

    assert "break-words" in html and "min-w-0" in html
    assert "flex flex-wrap items-center" in html
    assert "shrink-0" not in html


def test_an_exercise_past_the_cap_gets_a_line_opening_its_exchange() -> None:
    rows = [_row(uid=f"ue_{i}", is_newest=i == 0, exercise_turn_ins=13) for i in range(10)]
    rows.append(
        _row(uid="ue_x", exercise_uid="ex.a.hedgerow", exercise_title="Map", exercise_turn_ins=1)
    )

    html = to_xml(render_ps_submissions_and_feedback(rows))

    more = re.findall(r'<p[^>]*data-more-turn-ins="([^"]+)"[^>]*>(.*?)</p>', html, re.DOTALL)
    assert [key for key, _body in more] == ["ex.a.kestrel"]
    assert "3 earlier turn-ins" in more[0][1]
    assert 'href="/exchange?exercise=ex.a.kestrel"' in more[0][1]


def test_one_turn_in_past_the_cap_reads_singular() -> None:
    html = to_xml(render_ps_submissions_and_feedback([_row(exercise_turn_ins=2)]))

    assert "1 earlier turn-in " in html


def test_no_line_when_the_list_shows_every_turn_in() -> None:
    html = to_xml(render_ps_submissions_and_feedback([_row(exercise_turn_ins=1)]))

    assert "data-more-turn-ins" not in html
    assert 'data-entry-uid="ue_1"' in html


# ============================================================================
# The mapper: the read's rows into PathStepSubmissionRow
# ============================================================================


class _Backend:
    def __init__(self, records: list[dict[str, Any]]) -> None:  # boundary: raw read rows
        self.records = records
        self.asked: dict[str, Any] = {}  # boundary: the call's keyword arguments

    # boundary: the backend call's keyword arguments and raw read rows
    async def get_entries_for_path_step(self, **kwargs: Any) -> Result[list[dict[str, Any]]]:
        self.asked = kwargs
        return Result.ok(self.records)


# boundary: raw read rows
def _service(records: list[dict[str, Any]]) -> tuple[LearningLoopQueryService, _Backend]:
    backend = _Backend(records)
    return LearningLoopQueryService(cast("Any", backend)), backend


def test_the_mapper_names_each_column_and_reads_each_outcome() -> None:
    service, backend = _service([
        {"uid": "ue_1", "title": "t", "status": "completed", "created_at": "2026-12-01", "revision": 2,
         "exercise_uid": "ex.a.b", "exercise_title": "E", "revision_uid": "re_1", "is_newest": True,
         "exercise_turn_ins": 4,
         "reports": [{"uid": "er_2", "outcome": "approved"}, {"uid": "er_1", "outcome": None}]},
    ])  # fmt: skip

    (row,) = asyncio.run(service.get_submissions_for_path_step("user_1", "ps.a.b")).value

    assert row["reports"] == [
        {"uid": "er_2", "outcome": AssessmentOutcome.APPROVED},
        {"uid": "er_1", "outcome": None},
    ]
    assert (row["revision"], row["is_newest"], row["exercise_turn_ins"]) == (2, True, 4)
    assert backend.asked["per_exercise"] == 10


def test_the_mapper_refuses_an_outcome_no_enum_member_names() -> None:
    service, _backend = _service([
        {"uid": "ue_1", "exercise_uid": "ex.a.b", "is_newest": True, "exercise_turn_ins": 1,
         "reports": [{"uid": "er_1", "outcome": "nonsense"}]},
    ])  # fmt: skip

    assert asyncio.run(service.get_submissions_for_path_step("user_1", "ps.a.b")).is_error
