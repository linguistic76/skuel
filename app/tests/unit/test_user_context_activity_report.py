"""
Unit Tests — UserContextPopulator: activity_report, cross_domain_insights, submission_stats
============================================================================================

populate_activity_report (5 tests):
1. None → all fields remain None
2. Single valid dict → all fields populated correctly
3. Dict with uid=None → skipped (NULL filter guard), fields remain None
4. Dict with user_annotation → annotation field populated
5. Dict without user_annotation key → annotation field stays None

populate_cross_domain_insights (2 tests):
6. None → {"active_count": 0, "top_insights": []}
7. Unsorted insights → top_insights sorted by confidence descending

populate_submission_stats (4 tests):
8. None → all fields remain at defaults
9. Empty dict → counters remain 0
10. Full dict → all 10 fields populated correctly
11. Null exercises in list → filtered out
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from neo4j.time import DateTime as Neo4jDateTime

from core.services.user.unified_user_context import UserContext
from core.services.user.user_context_populator import UserContextPopulator

# =============================================================================
# HELPERS
# =============================================================================


@dataclass
class _StubContext:
    """Minimal stand-in with the activity report and insights fields."""

    latest_activity_report_uid: str | None = None
    latest_activity_report_period: str | None = None
    latest_activity_report_generated_at: datetime | None = None
    latest_activity_report_content: str | None = None
    latest_activity_report_user_annotation: str | None = None
    cross_domain_insights: dict[str, Any] | None = None


def make_context() -> _StubContext:
    return _StubContext()


# =============================================================================
# populate_activity_report TESTS
# =============================================================================


def test_populate_activity_report_empty() -> None:
    """None → all 4 fields remain None."""
    populator = UserContextPopulator()
    ctx = make_context()

    populator.populate_activity_report(ctx, None)

    assert ctx.latest_activity_report_uid is None
    assert ctx.latest_activity_report_period is None
    assert ctx.latest_activity_report_generated_at is None
    assert ctx.latest_activity_report_content is None


def test_populate_activity_report_single() -> None:
    """One valid dict → all 4 fields populated correctly."""
    populator = UserContextPopulator()
    ctx = make_context()
    period_end = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)

    record = {
        "uid": "ku_report_abc123",
        "period": "7d",
        "period_end": "2026-03-01T12:00:00",  # ISO text, as its writer stores it
        "content": "You have been over-committing on tasks this week.",
    }

    populator.populate_activity_report(ctx, record)

    assert ctx.latest_activity_report_uid == "ku_report_abc123"
    assert ctx.latest_activity_report_period == "7d"
    assert ctx.latest_activity_report_generated_at == period_end
    assert ctx.latest_activity_report_content == "You have been over-committing on tasks this week."


def test_populate_activity_report_uid_none_skips() -> None:
    """Dict with uid=None is skipped; fields remain None."""
    populator = UserContextPopulator()
    ctx = make_context()

    record = {"uid": None, "period": "14d", "period_end": None, "content": "Some content"}

    populator.populate_activity_report(ctx, record)

    assert ctx.latest_activity_report_uid is None
    assert ctx.latest_activity_report_period is None
    assert ctx.latest_activity_report_generated_at is None
    assert ctx.latest_activity_report_content is None


def test_populate_activity_report_with_annotation() -> None:
    """Dict includes user_annotation → annotation field populated."""
    populator = UserContextPopulator()
    ctx = make_context()
    period_end = datetime(2026, 3, 1, 12, 0, 0)

    record = {
        "uid": "ku_report_abc123",
        "period": "7d",
        "period_end": period_end,
        "content": "You have been over-committing on tasks this week.",
        "user_annotation": "I think I'm over-committing because of deadline pressure.",
    }

    populator.populate_activity_report(ctx, record)

    assert ctx.latest_activity_report_uid == "ku_report_abc123"
    assert ctx.latest_activity_report_user_annotation == (
        "I think I'm over-committing because of deadline pressure."
    )


def test_populate_activity_report_annotation_none_key_missing() -> None:
    """Dict has no user_annotation key → annotation field stays None."""
    populator = UserContextPopulator()
    ctx = make_context()
    period_end = datetime(2026, 3, 1, 12, 0, 0)

    record = {
        "uid": "ku_report_abc123",
        "period": "7d",
        "period_end": period_end,
        "content": "Some content.",
        # user_annotation key intentionally absent
    }

    populator.populate_activity_report(ctx, record)

    assert ctx.latest_activity_report_uid == "ku_report_abc123"
    assert ctx.latest_activity_report_user_annotation is None


# =============================================================================
# populate_from_consolidated_data — activity_report wiring
# =============================================================================


def test_populate_from_consolidated_data_wires_activity_report() -> None:
    """activity_report key in consolidated data reaches UserContext fields."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    data = {
        "tasks": {},
        "habits": {"adherence": []},
        "goals": {},
        "knowledge": {},
        "events": {},
        "mocs": {},
        "activity_report": {
            "uid": "ku_report_wired_test",
            "period": "7d",
            "period_end": None,
            "content": "Wired through consolidated path.",
        },
    }

    populator.populate_from_consolidated_data(ctx, data)

    assert ctx.latest_activity_report_uid == "ku_report_wired_test"
    assert ctx.latest_activity_report_period == "7d"
    assert ctx.latest_activity_report_content == "Wired through consolidated path."


def test_populate_from_consolidated_data_no_activity_report() -> None:
    """Missing activity_report key leaves UserContext fields as None."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    data: dict[str, Any] = {
        "tasks": {},
        "habits": {"adherence": []},
        "goals": {},
        "knowledge": {},
        "events": {},
        "mocs": {},
    }

    populator.populate_from_consolidated_data(ctx, data)

    assert ctx.latest_activity_report_uid is None
    assert ctx.latest_activity_report_content is None


# =============================================================================
# populate_from_consolidated_data — principles + choices wiring (ADR-056)
# =============================================================================


def test_populate_from_consolidated_data_wires_principles_and_choices() -> None:
    """CONSOLIDATED_QUERY principles/choices keys reach UserContext at standard depth."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    data = {
        "tasks": {},
        "habits": {"adherence": []},
        "goals": {},
        "knowledge": {},
        "events": {},
        "principles": {"core_uids": ["principle:honesty", "principle:craftsmanship"]},
        "choices": {"pending_uids": ["choice:framework", "choice:role"]},
        "mocs": {},
    }

    populator.populate_from_consolidated_data(ctx, data)

    assert ctx.core_principle_uids == ["principle:honesty", "principle:craftsmanship"]
    assert ctx.pending_choice_uids == ["choice:framework", "choice:role"]


def test_populate_from_consolidated_data_principles_choices_absent() -> None:
    """Missing principles/choices keys leave UserContext fields at defaults."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    data: dict[str, Any] = {
        "tasks": {},
        "habits": {"adherence": []},
        "goals": {},
        "knowledge": {},
        "events": {},
        "mocs": {},
    }

    populator.populate_from_consolidated_data(ctx, data)

    assert ctx.core_principle_uids == []
    assert ctx.pending_choice_uids == []


def test_populate_from_consolidated_data_filters_null_principle_choice_uids() -> None:
    """None entries in core_uids/pending_uids are filtered out."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    data = {
        "tasks": {},
        "habits": {"adherence": []},
        "goals": {},
        "knowledge": {},
        "events": {},
        "principles": {"core_uids": [None, "principle:one", None]},
        "choices": {"pending_uids": ["choice:one", None]},
        "mocs": {},
    }

    populator.populate_from_consolidated_data(ctx, data)

    assert ctx.core_principle_uids == ["principle:one"]
    assert ctx.pending_choice_uids == ["choice:one"]


# =============================================================================
# populate_cross_domain_insights TESTS
# =============================================================================


def test_populate_cross_domain_insights_none() -> None:
    """None → cross_domain_insights = {"active_count": 0, "top_insights": []}."""
    populator = UserContextPopulator()
    ctx = make_context()

    populator.populate_cross_domain_insights(ctx, None)

    assert ctx.cross_domain_insights == {"active_count": 0, "top_insights": []}


def test_populate_cross_domain_insights_sorted() -> None:
    """3 insights unsorted by confidence → top_insights sorted descending."""
    populator = UserContextPopulator()
    ctx = make_context()

    insights = [
        {
            "uid": "ins_a",
            "type": "habit_gap",
            "title": "Low streak",
            "impact": "medium",
            "confidence": 0.6,
        },
        {
            "uid": "ins_b",
            "type": "goal_risk",
            "title": "Goal at risk",
            "impact": "high",
            "confidence": 0.9,
        },
        {
            "uid": "ins_c",
            "type": "knowledge_gap",
            "title": "Gap found",
            "impact": "low",
            "confidence": 0.3,
        },
    ]

    populator.populate_cross_domain_insights(ctx, insights)

    assert ctx.cross_domain_insights is not None
    assert ctx.cross_domain_insights["active_count"] == 3
    top = ctx.cross_domain_insights["top_insights"]
    assert len(top) == 3
    assert top[0]["uid"] == "ins_b"  # confidence 0.9
    assert top[1]["uid"] == "ins_a"  # confidence 0.6
    assert top[2]["uid"] == "ins_c"  # confidence 0.3


# =============================================================================
# populate_submission_stats TESTS
# =============================================================================


def test_populate_submission_stats_none() -> None:
    """None → all submission fields remain at defaults."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    populator.populate_submission_stats(ctx, None)

    assert ctx.total_submission_count == 0
    assert ctx.submissions_in_window == 0
    assert ctx.last_submission_date is None
    assert ctx.feedback_received_count == 0
    assert ctx.feedback_in_window == 0
    assert ctx.pending_feedback_count == 0
    assert ctx.assigned_exercise_count == 0
    assert ctx.completed_exercise_count == 0
    assert ctx.unsubmitted_exercises == []


def test_populate_submission_stats_zero_counts() -> None:
    """Empty stats dict → all counters remain 0."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    populator.populate_submission_stats(ctx, {})

    assert ctx.total_submission_count == 0
    assert ctx.feedback_received_count == 0
    assert ctx.unsubmitted_exercises == []


def test_populate_submission_stats_populated() -> None:
    """Full stats dict → all fields populated correctly."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    # max(datetime(sub.created_at)): the driver's native, read as an aware instant.
    last_date = datetime(2026, 3, 5, 14, 30, 0, tzinfo=UTC)
    stats = {
        "total_submission_count": 12,
        "submissions_in_window": 4,
        "last_submission_date": Neo4jDateTime.from_native(last_date),
        "feedback_received_count": 8,
        "feedback_in_window": 2,
        "pending_feedback_count": 4,
        "assigned_exercise_count": 6,
        "completed_exercise_count": 4,
        "unsubmitted_exercises": [
            {"uid": "ex_1", "title": "Write haiku", "due_date": "2026-03-10"},
            {"uid": "ex_2", "title": "Read chapter", "due_date": None},
        ],
    }

    populator.populate_submission_stats(ctx, stats)

    assert ctx.total_submission_count == 12
    assert ctx.submissions_in_window == 4
    assert ctx.last_submission_date == last_date
    assert ctx.feedback_received_count == 8
    assert ctx.feedback_in_window == 2
    assert ctx.pending_feedback_count == 4
    assert ctx.assigned_exercise_count == 6
    assert ctx.completed_exercise_count == 4
    assert len(ctx.unsubmitted_exercises) == 2
    assert ctx.unsubmitted_exercises[0]["uid"] == "ex_1"
    assert ctx.unsubmitted_exercises[0]["due_date"] == "2026-03-10"
    assert ctx.unsubmitted_exercises[1]["due_date"] is None


def test_populate_submission_stats_filters_null_exercises() -> None:
    """Exercises with None uid are filtered out."""
    populator = UserContextPopulator()
    ctx = UserContext(user_uid="user_test")

    stats = {
        "total_submission_count": 1,
        "unsubmitted_exercises": [
            None,
            {"uid": None, "title": "Bad", "due_date": None},
            {"uid": "ex_valid", "title": "Good", "due_date": None},
        ],
    }

    populator.populate_submission_stats(ctx, stats)

    assert len(ctx.unsubmitted_exercises) == 1
    assert ctx.unsubmitted_exercises[0]["uid"] == "ex_valid"
