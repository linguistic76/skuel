"""The exercise pill: where the learner's work on an exercise stands, and its action link.

``ExerciseStanding.derive`` reads the learner's newest turn-in by the GradeBook line's own
rule (``ExchangeStatus.derive``): "Revision Requested" while it waits on the student,
"Feedback Available" once a report stands on it, "Submitted" otherwise; "Approved" when the
teacher approved a turn-in a revision answers. A draft (the vault exercise channel's living
entry) shows "In Progress" only until a turn-in exists. The integration world that writes each
case through the doors is ``tests/integration/test_exercise_pill.py``.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from fasthtml.common import to_xml

from core.models.enums.pipeline import ExchangeStatus, ExerciseStanding
from core.ports.query_types import ExerciseStatusRow
from ui.learning_loop.exercise_status import (
    EXERCISE_STANDING_WORDS,
    SUBMIT_LABEL,
    VIEW_ENTRY_LABEL,
    VIEW_REPORT_LABEL,
    VIEW_REVISION_LABEL,
    VIEW_SUBMISSION_LABEL,
    exercise_action_link,
    exercise_item,
    exercise_standing,
    exercise_standing_badge,
)


# boundary: the row's field values, each test overriding a few
def _row(**overrides: Any) -> ExerciseStatusRow:
    base: dict[str, Any] = {  # boundary: an ExerciseStatusRow being assembled
        "uid": "exercise.demo",
        "title": "Demo",
        "description": None,
        "due_date": None,
        "has_submission": False,
        "submission_uid": None,
        "submission_status": None,
        "has_report": False,
        "report_uid": None,
        "report_outcome": None,
        "revision_uid": None,
        "has_in_progress": False,
        "in_progress_uid": None,
    }
    base.update(overrides)
    assert set(base) == set(ExerciseStatusRow.__annotations__), "a field the row does not have"
    return cast("ExerciseStatusRow", base)


def _turn_in(status: str, **overrides: Any) -> ExerciseStatusRow:
    return _row(
        has_submission=True, submission_uid="ue.turn-in", submission_status=status, **overrides
    )


_REPORTED = {"has_report": True, "report_uid": "er.report"}
_REVISED = {**_REPORTED, "report_outcome": "needs_revision", "revision_uid": "re.revision"}


class TestExerciseStanding:
    def test_no_turn_in_and_no_draft_is_not_submitted(self) -> None:
        assert exercise_standing(_row()) is ExerciseStanding.NOT_SUBMITTED

    def test_a_draft_alone_is_in_progress(self) -> None:
        row = _row(has_in_progress=True, in_progress_uid="ue.vault.tasks-list")
        assert exercise_standing(row) is ExerciseStanding.IN_PROGRESS

    def test_a_turn_in_outranks_a_draft(self) -> None:
        """The draft keeps its intent property once the copy files: the pill reads the turn-in."""
        row = _turn_in("submitted", has_in_progress=True, in_progress_uid="ue.vault.tasks-list")
        assert exercise_standing(row) is ExerciseStanding.SUBMITTED

    @pytest.mark.parametrize("status", ["submitted", "active"])
    def test_a_turn_in_with_no_report_is_submitted(self, status: str) -> None:
        assert exercise_standing(_turn_in(status)) is ExerciseStanding.SUBMITTED

    @pytest.mark.parametrize("outcome", ["approved", "ai_evaluated"])
    def test_a_reported_turn_in_is_feedback_available(self, outcome: str) -> None:
        row = _turn_in("completed", **_REPORTED, report_outcome=outcome)
        assert exercise_standing(row) is ExerciseStanding.FEEDBACK_AVAILABLE

    def test_an_ai_report_on_a_turn_in_awaiting_review_is_feedback_available(self) -> None:
        row = _turn_in("submitted", **_REPORTED, report_outcome="ai_evaluated")
        assert exercise_standing(row) is ExerciseStanding.FEEDBACK_AVAILABLE

    def test_a_turn_in_waiting_on_the_student_is_revision_requested(self) -> None:
        assert exercise_standing(_turn_in("revision_requested", **_REVISED)) is (
            ExerciseStanding.REVISION_REQUESTED
        )

    def test_the_status_decides_not_the_newest_reports_outcome(self) -> None:
        """An AI report newer than the teacher's revision leaves the work waiting on the student."""
        row = _turn_in("revision_requested", **_REPORTED, report_outcome="ai_evaluated",
                       revision_uid="re.revision")  # fmt: skip
        assert exercise_standing(row) is ExerciseStanding.REVISION_REQUESTED

    def test_approved_work_a_revision_answers_is_approved(self) -> None:
        assert exercise_standing(_turn_in("completed", **_REVISED)) is ExerciseStanding.APPROVED

    def test_approved_with_a_written_report_stays_feedback_available(self) -> None:
        """No revision answers it: the teacher's report is the feedback."""
        row = _turn_in("completed", **_REPORTED, report_outcome="approved")
        assert exercise_standing(row) is ExerciseStanding.FEEDBACK_AVAILABLE

    @pytest.mark.parametrize(
        ("status", "has_report"),
        [
            (s, r)
            for s in ("submitted", "active", "completed", "revision_requested")
            for r in (False, True)
        ],
    )
    def test_without_a_revision_the_pill_says_what_the_gradebook_line_says(
        self, status: str, has_report: bool
    ) -> None:
        line = ExchangeStatus.derive(status, has_report=has_report)
        pill = ExerciseStanding.derive(
            has_submission=True, submission_status=status, has_report=has_report,
            answered_by_revision=False, has_in_progress=False,
        )  # fmt: skip
        assert (
            pill
            is {
                ExchangeStatus.WAITING: ExerciseStanding.SUBMITTED,
                ExchangeStatus.FEEDBACK_RECEIVED: ExerciseStanding.FEEDBACK_AVAILABLE,
                ExchangeStatus.REVISION_REQUESTED: ExerciseStanding.REVISION_REQUESTED,
            }[line]
        )


class TestThePillsWords:
    def test_every_standing_has_its_words(self) -> None:
        assert set(EXERCISE_STANDING_WORDS) == set(ExerciseStanding)

    @pytest.mark.parametrize("standing", list(ExerciseStanding))
    def test_the_badge_carries_its_standing_and_words(self, standing: ExerciseStanding) -> None:
        html = to_xml(exercise_standing_badge(standing))
        assert f'data-exercise-standing="{standing.value}"' in html
        assert EXERCISE_STANDING_WORDS[standing][0] in html

    def test_approved_wears_the_success_variant(self) -> None:
        assert EXERCISE_STANDING_WORDS[ExerciseStanding.APPROVED][:2] == ("Approved", "success")


class TestTheActionLink:
    def test_not_submitted_opens_the_submit_page_with_the_step(self) -> None:
        html = to_xml(exercise_action_link(_row(), from_ps="ps.demo"))
        assert SUBMIT_LABEL in html
        assert "/submissions/submit?exercise_uid=exercise.demo&amp;from_ps=ps.demo" in html

    def test_a_draft_opens_the_draft(self) -> None:
        html = to_xml(exercise_action_link(_row(has_in_progress=True, in_progress_uid="ue.draft")))
        assert VIEW_ENTRY_LABEL in html and 'href="/gradebook/ue.draft"' in html

    @pytest.mark.parametrize("status", ["submitted", "active"])
    def test_a_turn_in_opens_the_turn_in(self, status: str) -> None:
        html = to_xml(exercise_action_link(_turn_in(status)))
        assert VIEW_SUBMISSION_LABEL in html and 'href="/gradebook/ue.turn-in"' in html

    def test_approved_opens_the_approved_work(self) -> None:
        html = to_xml(exercise_action_link(_turn_in("completed", **_REVISED)))
        assert VIEW_SUBMISSION_LABEL in html and 'href="/gradebook/ue.turn-in"' in html

    def test_feedback_opens_the_report(self) -> None:
        row = _turn_in("completed", **_REPORTED, report_outcome="approved")
        html = to_xml(exercise_action_link(row))
        assert VIEW_REPORT_LABEL in html and 'href="/entry-reports/detail?uid=er.report"' in html

    def test_revision_requested_opens_the_revision(self) -> None:
        html = to_xml(exercise_action_link(_turn_in("revision_requested", **_REVISED)))
        assert VIEW_REVISION_LABEL in html
        assert 'href="/revised-exercises/detail?uid=re.revision"' in html

    def test_revision_requested_with_no_revision_keeps_the_report(self) -> None:
        """No door writes a revision-requested turn-in that no revision answers; if one did,
        the link opens the report that asked for it — never a link to nothing."""
        row = _turn_in("revision_requested", **_REPORTED, report_outcome="needs_revision")
        html = to_xml(exercise_action_link(row))
        assert VIEW_REPORT_LABEL in html and 'href="/entry-reports/detail?uid=er.report"' in html

    def test_revision_requested_with_neither_opens_the_turn_in(self) -> None:
        html = to_xml(exercise_action_link(_turn_in("revision_requested")))
        assert VIEW_SUBMISSION_LABEL in html and 'href="/gradebook/ue.turn-in"' in html


class TestTheRow:
    def test_the_row_wraps_and_names_its_exercise(self) -> None:
        html = to_xml(exercise_item(_row()))
        assert 'data-exercise-uid="exercise.demo"' in html
        assert "flex flex-wrap items-center gap-2" in html
