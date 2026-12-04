"""What a report did, in plain words — one table, read by the two surfaces that say it so.

The step page's Submissions & Feedback section writes it as each report's line
(``ui/learning_loop/submissions_section.py``); the report page (``/entry-reports/detail``,
``ui/learning_loop/report.py``) wears it as the header's outcome badge. Past tense: the words
say what the report did when it was written, whatever has happened since. Every word is a
placeholder.
"""

from core.models.enums.learning_enums import AssessmentOutcome

#: what each report did, in the past tense — one phrase per outcome
REPORT_OUTCOME_WORDS: dict[AssessmentOutcome, str] = {
    AssessmentOutcome.APPROVED: "Approved the work",
    AssessmentOutcome.NEEDS_REVISION: "Asked for a revision",
    AssessmentOutcome.AI_EVALUATED: "AI feedback",
}
#: a report that records no outcome
NO_OUTCOME_WORDS = "Left feedback"


def report_words(outcome: AssessmentOutcome | None) -> str:
    """What a report did, in plain words."""
    return REPORT_OUTCOME_WORDS[outcome] if outcome is not None else NO_OUTCOME_WORDS


__all__ = ["NO_OUTCOME_WORDS", "REPORT_OUTCOME_WORDS", "report_words"]
