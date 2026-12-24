"""Five context fields about events and choices, written from what the builds read.

    recurring_event_uids                the upcoming events that repeat, in their order
    missed_event_uids                   the events of the seven days before today that
                                        are neither completed nor cancelled
    completed_event_uids                the events whose status is completed
    resolved_choice_uids                the choices the statement found decided
    decisions_aligned_with_principles   the choices a principle of the user's informs
                                        (rich build)

The standard build and the rich build hand the populator the same event row
(``EventStandingRow``) through two methods; each event test runs through both. The
rules themselves are ``core/models/event/standing.py``'s, tabled in
``tests/unit/models/test_event_standing.py``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from adapters.persistence.neo4j import user_context_queries
from adapters.persistence.neo4j.query.cypher.choice_fragments import (
    build_choice_decided_predicate,
    build_choice_pending_predicate,
)
from core.services.user import UserContext
from core.services.user.user_context_populator import UserContextPopulator
from core.services.user_stats_types import _compute_domain_stats_from_context
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.ports.query_types import EventStandingRow

    Build = Callable[[list[str], list[EventStandingRow]], UserContext]

DAY = timedelta(days=1)


def _row(
    uid: str,
    days_from_today: int | None,
    status: str | None = "scheduled",
    recurrence_pattern: str | None = None,
) -> EventStandingRow:
    """A row as both statements project it: the day as its first ten characters."""
    today = today_in(current_zone())
    return {
        "uid": uid,
        "event_date": (
            (today + days_from_today * DAY).isoformat() if days_from_today is not None else None
        ),
        "status": status,
        "recurrence_pattern": recurrence_pattern,
    }


def _standard(upcoming: list[str], rows: list[EventStandingRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_from_consolidated_data(
        context,
        {
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
            "events": {"upcoming_uids": upcoming, "today_uids": [], "standing": rows},
        },
    )
    return context


def _rich(upcoming: list[str], rows: list[EventStandingRow]) -> UserContext:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_standard_fields(
        context,
        {
            "upcoming_event_uids": upcoming,
            "event_standing": rows,
            "goal_progress": [],
            "habit_adherence": [],
        },
    )
    return context


BOTH_BUILDS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


# --------------------------------------------------------------------------------------
# recurring_event_uids
# --------------------------------------------------------------------------------------


@BOTH_BUILDS
def test_recurring_is_the_upcoming_events_that_repeat_in_their_order(build: Build) -> None:
    rows = [
        _row("weekly", 2, recurrence_pattern="weekly"),
        _row("once", 3),
        _row("none", 4, recurrence_pattern="none"),
        _row("daily_completed", 1, status="completed", recurrence_pattern="daily"),
        _row("monthly_cancelled", 5, status="cancelled", recurrence_pattern="monthly"),
    ]

    context = build(["monthly_cancelled", "once", "daily_completed", "none", "weekly"], rows)

    assert context.recurring_event_uids == ["monthly_cancelled", "daily_completed", "weekly"]


@BOTH_BUILDS
def test_a_repeating_event_that_is_not_upcoming_is_not_recurring(build: Build) -> None:
    context = build(["ahead"], [_row("ahead", 2), _row("behind", -3, recurrence_pattern="weekly")])

    assert context.recurring_event_uids == []


@BOTH_BUILDS
def test_an_upcoming_event_with_no_row_is_not_recurring(build: Build) -> None:
    context = build(["no_row", "weekly"], [_row("weekly", 2, recurrence_pattern="weekly")])

    assert context.recurring_event_uids == ["weekly"]


# --------------------------------------------------------------------------------------
# missed_event_uids and completed_event_uids
# --------------------------------------------------------------------------------------


@BOTH_BUILDS
def test_missed_is_the_seven_days_before_today_neither_completed_nor_cancelled(
    build: Build,
) -> None:
    rows = [
        _row("eight_back", -8),
        _row("seven_back", -7),
        _row("yesterday", -1),
        _row("yesterday_active", -1, status="active"),
        _row("yesterday_no_status", -1, status=None),
        _row("yesterday_completed", -1, status="completed"),
        _row("yesterday_cancelled", -1, status="cancelled"),
        _row("today", 0),
        _row("tomorrow", 1),
        _row("no_date", None),
    ]

    context = build([], rows)

    assert context.missed_event_uids == {
        "seven_back",
        "yesterday",
        "yesterday_active",
        "yesterday_no_status",
    }


@BOTH_BUILDS
def test_completed_is_every_completed_event_whatever_its_date(build: Build) -> None:
    rows = [
        _row("long_ago", -400, status="completed"),
        _row("tomorrow", 1, status="completed"),
        _row("no_date", None, status="completed"),
        _row("scheduled", -1),
        _row("cancelled", -1, status="cancelled"),
        _row("no_status", -1, status=None),
    ]

    context = build([], rows)

    assert context.completed_event_uids == {"long_ago", "tomorrow", "no_date"}


@BOTH_BUILDS
def test_no_event_leaves_the_three_empty(build: Build) -> None:
    context = build([], [])

    assert context.recurring_event_uids == []
    assert context.missed_event_uids == set()
    assert context.completed_event_uids == set()


@BOTH_BUILDS
def test_an_event_whose_day_cannot_be_read_is_not_missed(build: Build) -> None:
    row = _row("unreadable", -1)
    row["event_date"] = "not a day"

    assert build([], [row]).missed_event_uids == set()


# --------------------------------------------------------------------------------------
# resolved_choice_uids and decisions_aligned_with_principles
# --------------------------------------------------------------------------------------


def test_the_standard_build_reads_the_decided_choices_the_statement_found() -> None:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_from_consolidated_data(
        context,
        {
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
            "choices": {"pending_uids": ["c3"], "resolved_uids": {"c1", "c2"}},
        },
    )

    assert context.resolved_choice_uids == {"c1", "c2"}
    assert context.pending_choice_uids == ["c3"]


def test_the_rich_build_reads_the_decided_choices_the_statement_found() -> None:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_standard_fields(
        context,
        {
            "pending_choice_uids": ["c3"],
            "resolved_choice_uids": ["c1", "c2", None],
            "goal_progress": [],
            "habit_adherence": [],
        },
    )

    assert context.resolved_choice_uids == {"c1", "c2"}
    assert context.pending_choice_uids == ["c3"]


def test_both_builds_statements_compose_the_one_decided_predicate() -> None:
    """Neither restates it, and each lists the pending and the decided from one read of
    every choice the user owns: no ``WHERE`` cuts that read to a window first."""
    decided = build_choice_decided_predicate("choice")
    pending = build_choice_pending_predicate("choice")

    for statement in (
        user_context_queries.CONSOLIDATED_QUERY,
        user_context_queries.PRINCIPLES_AND_CHOICES_QUERY,
    ):
        assert "OPTIONAL MATCH (user)-[:OWNS]->(choice:Choice)\nWITH user, " in statement, (
            "the choices read is not cut before the lists are collected"
        )
        assert (
            f"collect(CASE WHEN {decided} THEN choice.uid END) as resolved_choice_uids" in statement
        )
        assert (
            f"collect(CASE WHEN {pending} THEN choice.uid END) as pending_choice_uids" in statement
        )


def test_both_builds_statements_project_the_one_event_row() -> None:
    fields = user_context_queries._EVENT_STANDING_FIELDS
    projection = f"collect(CASE WHEN event IS NOT NULL THEN {{{fields}}} END) as event_standing"

    for statement in (
        user_context_queries.CONSOLIDATED_QUERY,
        user_context_queries.HABITS_AND_EVENTS_QUERY,
    ):
        assert projection in statement
        assert "OPTIONAL MATCH (user)-[:OWNS]->(event:Event)\nWITH user, " in statement, (
            "the events read is not cut before the rows are collected"
        )


def test_no_statement_is_left_with_a_token_unreplaced() -> None:
    statements = dict(user_context_queries.RICH_CONTEXT_STATEMENTS)
    statements["CONSOLIDATED_QUERY"] = user_context_queries.CONSOLIDATED_QUERY
    assert [name for name, text in statements.items() if "__" in text] == []


@pytest.mark.parametrize(
    ("owned", "informed", "against", "score"),
    [(15, 6, 2, 0.4), (3, 3, 3, 1.0), (4, 0, 1, 0.0), (0, 0, 0, 0.0)],
    ids=["some", "every choice", "none informed", "no choice"],
)
def test_aligned_is_the_integration_scores_numerator(
    owned: int, informed: int, against: int, score: float
) -> None:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_principle_choice_integration(
        context,
        [],
        {
            "principle_choice_outcomes": [],
            "choices_owned": owned,
            "choices_principle_informed": informed,
            "choices_against_a_principle": against,
        },
    )

    assert context.decisions_aligned_with_principles == informed
    assert context.principle_integration_score == pytest.approx(score)
    # its own count, and no part of the score
    assert context.decisions_against_principles == against


def test_a_statement_that_answers_no_against_count_leaves_it_zero() -> None:
    context = UserContext(user_uid="u")
    UserContextPopulator().populate_principle_choice_integration(context, [], {})
    assert context.decisions_against_principles == 0


def test_a_context_no_rich_build_filled_counts_no_aligned_choice() -> None:
    assert UserContext(user_uid="u").decisions_aligned_with_principles == 0
    assert UserContext(user_uid="u").decisions_against_principles == 0


# --------------------------------------------------------------------------------------
# The profile hub's counts
# --------------------------------------------------------------------------------------


def test_the_profile_hub_counts_attended_events_and_pending_and_resolved_choices() -> None:
    context = UserContext(user_uid="u")
    context.completed_event_uids = {"e1", "e2", "e3"}
    context.pending_choice_uids = ["c1", "c2"]
    context.resolved_choice_uids = {"c3"}

    stats = _compute_domain_stats_from_context(context)

    assert stats.events.attended == 3
    assert (stats.choices.pending, stats.choices.resolved) == (2, 1)


def test_the_profile_hub_counts_nothing_for_a_learner_with_nothing() -> None:
    stats = _compute_domain_stats_from_context(UserContext(user_uid="u"))

    assert stats.events.attended == 0
    assert (stats.choices.pending, stats.choices.resolved) == (0, 0)
