"""
Composition guard for the cross-layer weekly life summary.
==========================================================

``AnalyticsAggregationService.aggregate_weekly_life_summary`` put the
``Result[dict]`` objects returned by ``AnalyticsMetricsService.calculate_*_metrics``
straight into ``layer1_domains`` and into the returned summary, unwrapping only
``curriculum_metrics``. Every analysis helper below it indexes and ``.get()``s
those arguments, and ``Result`` supports neither — so the very first membership
test, ``if "total_count" in domains["tasks"]``, raised
``TypeError: argument of type 'Result' is not a container or iterable`` and the
method could not return at all. ``detect_cross_domain_patterns`` carried the
identical defect one method down.

**Why the stubs sit where they do.** The bug is a type-seam bug: it lives
exactly at the boundary between the metrics service and the aggregator. So the
metrics service here is the REAL one — it is what wraps in ``Result``, and it is
what computes every number asserted below from real domain-model instances. The
stubs sit one layer further out, at each Layer-1 facade's read of everything the
user owns (``get_user_tasks`` and its five siblings) and the knowledge and journal
reads. The metrics service keeps the things in the period
(``core/services/analytics/period.py``), so the clock is held inside the window
and each seed is dated in it. A test that instead stubbed
``calculate_*_metrics`` to return plain dicts would pass against the bug, which
is the whole reason no existing test caught it.

The curriculum layer has no stub here: its two collaborators are left unwired,
so its metric fails and the layer renders empty. It is guarded over the real LP
and mastery reads in ``tests/integration/routes/test_weekly_summary_curriculum.py``,
and its failure paths below over ``create_autospec`` collaborators, which refuse
a method the real class lacks.

Neo4j is not involved: the queries underneath those delegations are a different
subject, guarded by ``tests/integration/test_knowledge_metrics_learner_scope.py``
and the per-domain analytics pipelines.

Two defects in ``AnalyticsMetricsService`` had to fall before this path could run
end to end, both unconditional for any user holding the entity in question:
``calculate_principle_metrics`` summed ``PrincipleStrength`` enum members, and
``calculate_event_metrics`` compared ``Event.start_time`` (a ``time``) against
``datetime.now()``. Both are pinned below so they cannot come back.

The last three classes here came from the Codex review on #1032: the seam is now
typed against ``AnalyticsMetricsOperations`` (P1), a week with no activity must
not name a top substance driver (P2), and ``upcoming`` must not count an event
already marked completed (P2).
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

import pytest
import time_machine
from neo4j.exceptions import ServiceUnavailable

from core.models.choice.choice import Choice
from core.models.enums import AnalyticsDomain, EntityStatus, PrincipleStrength
from core.models.enums.entity_enums import NO_CATEGORY_LABEL
from core.models.enums.principle_enums import PrincipleCategory
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.ports.analytics_protocols import AnalyticsMetricsOperations
from core.ports.query_types import JournalEntryRow
from core.services.analytics.analytics_aggregation_service import AnalyticsAggregationService
from core.services.analytics.analytics_metrics_service import AnalyticsMetricsService
from core.services.analytics_service import AnalyticsService
from core.services.lp_service import LpService
from core.services.user_progress_service import UserProgressService
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import wall_clock_in
from core.utils.zone_context import current_zone

USER = "user_weekly_summary"

# A 7-day window, which is what the journal metric divides entries by.
START_DATE = date(2026, 8, 1)
END_DATE = date(2026, 8, 7)
WINDOW_DAYS = 7
IN_THE_WINDOW = date(2026, 8, 4)
BEFORE_THE_WINDOW = date(2026, 7, 1)


@pytest.fixture(autouse=True)
def _clock_inside_the_window() -> Iterator[None]:
    """Noon UTC on the window's fourth day: a habit, a principle or a choice made
    "now" is made in the window, and an event two or three days ahead is dated in it
    and still to happen."""
    with time_machine.travel(datetime(2026, 8, 4, 12, 0, tzinfo=UTC), tick=False):
        yield


# ============================================================================
# STUBS — one method each, matching the production signature
# ============================================================================


class _StubDomainService:
    """The single read every ``calculate_*_metrics`` call makes on a Layer-1 facade:
    everything the user owns of that type, whatever its status or its dates. One stub
    stands for any of the six facades, so it answers under each one's name."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items

    async def _everything(self, user_uid: str) -> Result[list[Any]]:  # boundary: any Activity model
        return Result.ok(list(self._items))

    get_user_tasks = _everything
    get_user_habits = _everything
    get_user_goals = _everything
    get_user_events = _everything
    get_user_choices = _everything
    get_user_principles = _everything


class _StubHabitsService(_StubDomainService):
    """Adds the facade's derived-adherence read — the rates the habits facade
    answers (``HabitsService.get_adherence_rates``): 1.0, 0.5 and 0.0, a mean of
    exactly 50 %."""

    async def get_adherence_rates(self, habits: list[Any]) -> Result[dict[str, float]]:
        rates = {"h1": 1.0, "h2": 0.5, "h3": 0.0}
        return Result.ok({habit.uid: rates[habit.uid] for habit in habits})


class _StubPsService:
    """``PsService``'s three knowledge delegations, as ``AnalyticsMetricsService`` calls them.

    The real Cypher behind these is guarded over a live graph in
    ``tests/integration/test_knowledge_metrics_learner_scope.py`` — including the
    step→Ku resolution that turns a learner's activity channels into the
    per-step scores this hands back ready-made.
    """

    def __init__(
        self, steps: list[PathStep], counts: dict[str, int], substance: dict[str, float]
    ) -> None:
        self._steps = steps
        self._counts = counts
        self._substance = substance

    async def find_engaged_steps_in_window(
        self, user_uid: str, start_date: date, end_date: date, limit: int | None = None
    ) -> Result[list[PathStep]]:
        return Result.ok(list(self._steps))

    async def count_engaged_knowledge(self, user_uid: str) -> Result[dict[str, int]]:
        return Result.ok(dict(self._counts))

    async def get_user_substance_scores(
        self, ps_uids: Any, user_context: Any
    ) -> Result[dict[str, float]]:
        return Result.ok({uid: self._substance[uid] for uid in ps_uids})


class _StubCrossDomainBackend:
    """The two cross-domain reads the metrics service makes — ONE object, as in production.

    ``get_journal_entries_in_range`` returns rows shaped as
    ``_get_journal_reports`` reads them.

    ``get_user_knowledge_channels`` is the learner's activity read UNWINDOWED,
    and returns nothing here: the per-step scores this file asserts on are handed
    back ready-made by ``_StubPsService``, and the real channels→scores join is
    guarded over a live graph in
    ``tests/integration/test_knowledge_metrics_learner_scope.py``. What matters
    at this seam is that the metric sources its channels from the BACKEND at all
    — a UserContext's copies are bounded by the planning window and would drop
    older applications.
    """

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def get_journal_entries_in_range(
        self, user_uid: str, start_datetime: str, end_datetime: str
    ) -> Result[list[dict[str, Any]]]:
        return Result.ok(list(self._records))

    async def get_user_knowledge_channels(
        self, user_uid: str, activity_types: list[str]
    ) -> Result[list[dict[str, Any]]]:
        return Result.ok([])


# ============================================================================
# SEED — every figure asserted below is derivable from this by hand
# ============================================================================


# What the LEARNER's own activity channels score each step at. Two exact values
# landing in different bands: 0.30 in the 0.3-0.6 "applied" band, 0.90 in the
# 0.8+ "embodied" band, averaging 0.60 — so a metric that collapsed the bands,
# or averaged the wrong field, cannot produce those three numbers together.
PERSONAL_SUBSTANCE = {"ps.applied": 0.30, "ps.embodied": 0.90}


def _seed_path_steps() -> list[PathStep]:
    """Two steps whose NODE counters deliberately disagree with the learner.

    Both carry the full set — habits 0.30 (at cap) + entries 0.20 (capped from
    0.21) + events 0.25 (at cap) + tasks 0.15, and ``_decay_weight`` is
    ``e^(-days/30)`` so a same-day timestamp weighs exactly 1.0 — which is
    ``PathStep.substance_score() == 0.90`` for BOTH.

    That is the corpus-global figure: `increment_substance` writes those counters
    with no ``user_uid``, so they pool every learner's activity. The metric
    does not read them, and seeding both steps identically high is
    what makes the assertions below discriminate — a global reading yields
    avg 0.90 with embodied=2/applied=0, a personal one avg 0.60 with
    embodied=1/applied=1.
    """
    now = datetime.now(UTC)
    return [
        PathStep(
            uid=uid,
            title=title,
            times_built_into_habits=3,
            last_built_into_habit_date=now,
            times_reflected_in_entries=3,
            last_reflected_date=now,
            times_practiced_in_events=5,
            last_practiced_date=now,
            times_applied_in_tasks=3,
            last_applied_date=now,
        )
        for uid, title in (("ps.applied", "Applied step"), ("ps.embodied", "Embodied step"))
    ]


@pytest.fixture
def metrics() -> AnalyticsMetricsService:
    """The real metrics service over stubbed edges."""
    upcoming = datetime.now() + timedelta(days=2)

    return AnalyticsMetricsService(
        # Layer 1 — 2 tasks, 3 habits, 2 goals, 2 events, 1 choice, 2 principles
        tasks_service=_StubDomainService(
            [
                Task(
                    uid="t1",
                    title="Ship report",
                    user_uid=USER,
                    status=EntityStatus.COMPLETED,
                    due_date=IN_THE_WINDOW,
                    completion_date=IN_THE_WINDOW,
                ),
                Task(
                    uid="t2",
                    title="Draft outline",
                    user_uid=USER,
                    status=EntityStatus.ACTIVE,
                    due_date=IN_THE_WINDOW,
                ),
            ]
        ),
        habits_service=_StubHabitsService(
            [
                Habit(uid="h1", title="Morning pages", user_uid=USER),
                Habit(uid="h2", title="Evening walk", user_uid=USER),
                Habit(uid="h3", title="Reading", user_uid=USER),
            ]
        ),
        goals_service=_StubDomainService(
            [
                Goal(
                    uid="g1",
                    title="Learn Cypher",
                    user_uid=USER,
                    status=EntityStatus.ACTIVE,
                    start_date=BEFORE_THE_WINDOW,
                ),
                Goal(
                    uid="g2",
                    title="Run 10k",
                    user_uid=USER,
                    status=EntityStatus.COMPLETED,
                    start_date=BEFORE_THE_WINDOW,
                    achieved_date=IN_THE_WINDOW,
                ),
            ]
        ),
        events_service=_StubDomainService(
            [
                Event(
                    uid="e1",
                    title="Retrospective",
                    user_uid=USER,
                    event_date=date(2026, 8, 3),
                    start_time=datetime(2026, 8, 3, 9, 0).time(),
                    duration_minutes=30,
                    status=EntityStatus.COMPLETED,
                ),
                Event(
                    uid="e2",
                    title="Study block",
                    user_uid=USER,
                    event_date=upcoming.date(),
                    start_time=upcoming.time(),
                    duration_minutes=60,
                ),
            ]
        ),
        choices_service=_StubDomainService(
            [Choice(uid="c1", title="Pick a thesis topic", user_uid=USER)]
        ),
        principle_service=_StubDomainService(
            [
                Principle(
                    uid="p1", title="Honesty", user_uid=USER, strength=PrincipleStrength.CORE
                ),
                Principle(
                    uid="p2", title="Curiosity", user_uid=USER, strength=PrincipleStrength.MODERATE
                ),
            ]
        ),
        # Layer 2 — presence is all calculate_journal_metrics checks before
        # reaching for the cross-domain backend.
        content_enrichment=object(),
        # Layer 0
        ku_service=_StubPsService(
            _seed_path_steps(), {"total": 4, "mastered": 1}, PERSONAL_SUBSTANCE
        ),
        cross_domain_backend=_StubCrossDomainBackend(
            [
                {
                    "uid": "rep1",
                    "processed_content": "x" * 1000,
                    "metadata": {"themes": ["learning"], "action_items": ["read chapter 2"]},
                    "created_at": "2026-08-02T10:00:00",
                },
                {
                    "uid": "rep2",
                    "processed_content": "y" * 1000,
                    "metadata": {"themes": ["learning", "rest"], "action_items": []},
                    "created_at": "2026-08-05T10:00:00",
                },
            ]
        ),
    )


@pytest.fixture
def aggregation(metrics: AnalyticsMetricsService) -> AnalyticsAggregationService:
    return AnalyticsAggregationService(metrics_service=metrics)


@pytest.mark.asyncio
class TestWeeklyLifeSummaryComposition:
    """The summary must compose plain dicts carrying the metrics' real values."""

    async def test_metrics_service_still_returns_result(
        self, metrics: AnalyticsMetricsService
    ) -> None:
        """The seam this whole file guards.

        Every assertion below is only evidence because the metrics service hands
        the aggregator a ``Result``. If that contract is ever changed to a plain
        dict, the unwrapping becomes dead and these tests would keep passing for
        the wrong reason — so pin the seam itself, at all three layers.
        """
        assert isinstance(await metrics.calculate_task_metrics(USER, START_DATE, END_DATE), Result)
        assert isinstance(
            await metrics.calculate_knowledge_metrics(USER, START_DATE, END_DATE), Result
        )
        assert isinstance(await metrics.calculate_curriculum_metrics(USER), Result)
        assert isinstance(
            await metrics.calculate_journal_metrics(USER, START_DATE, END_DATE), Result
        )

    async def test_total_activity_score_is_a_number_with_the_derived_value(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """``_calculate_total_activity`` is where the ``Result`` first raised.

        Per-domain scores, each capped at 100 and averaged over the six domains
        that contributed:

            tasks       2 x 10  =  20
            habits      3 x 15  =  45
            goals       1 x 20  =  20   (g2 is COMPLETED, so not active)
            events      1.5h x 2 =  3.0 (30 + 60 minutes scheduled)
            choices     1 x 25  =  25
            principles  2 x 15  =  30
                                --------
                        143 / 6 =  23.8
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        total = summary["total_activity_score"]
        assert isinstance(total, float | int)
        assert not isinstance(total, Result)
        assert total == 23.8

    async def test_substance_metrics_is_a_plain_dict_with_real_values(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """Layer 0's ``substance_metrics`` reaches the summary unwrapped.

        The bands and the average are computed by the real metrics service from
        the LEARNER's scores for the two seeded path steps (0.30 applied, 0.90
        embodied). Both steps' node counters read 0.90 — the corpus-global
        figure — so avg 0.90 with embodied=2 here means the metric read
        ``PathStep.substance_score()``.
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        substance = summary["layer_0_knowledge"]["substance_metrics"]
        assert isinstance(substance, dict)
        assert substance["total_knowledge_units"] == 2
        assert substance["avg_substance_score"] == 0.6
        assert substance["theoretical_knowledge"] == 0
        assert substance["applied_knowledge"] == 1
        assert substance["practiced_knowledge"] == 0
        assert substance["embodied_knowledge"] == 1
        assert substance["knowledge_by_domain"] == {
            NO_CATEGORY_LABEL: {"count": 2, "avg_substance": 0.6}
        }
        assert substance["date_range"] == f"{START_DATE} to {END_DATE}"

    async def test_no_layer_carries_a_result_object(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """All seven unwrap sites, not just the one that happened to raise first.

        ``curriculum_progress`` was the only one already unwrapped; a fix applied
        to ``tasks`` alone (the domain named in the traceback) would leave the
        other five in place, and nothing downstream re-raises on them.
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        for domain, payload in summary["layer_1_activities"].items():
            assert isinstance(payload, dict), f"{domain} is {type(payload).__name__}"

        assert isinstance(summary["layer_0_knowledge"]["substance_metrics"], dict)
        assert isinstance(summary["layer_0_knowledge"]["curriculum_progress"], dict)
        assert isinstance(summary["layer_2_reflection"], dict)

    async def test_layer_1_values_reach_the_summary(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """The six domain dicts carry the metrics service's own numbers.

        Asserting the identities, not merely non-emptiness: an aggregator that
        substituted empty dicts for failed layers would satisfy "is a dict".
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)
        layer1 = summary["layer_1_activities"]

        assert layer1["tasks"]["total_count"] == 2
        assert layer1["tasks"]["completed_count"] == 1
        assert layer1["tasks"]["completion_rate"] == 50.0
        assert layer1["habits"]["total_active"] == 3
        assert layer1["habits"]["consistency_rate"] == 50.0
        assert layer1["goals"]["total_active"] == 1
        assert layer1["goals"]["total_completed"] == 1
        assert layer1["events"]["total_count"] == 2
        assert layer1["events"]["total_hours_scheduled"] == 1.5
        assert layer1["events"]["upcoming_count"] == 1
        assert layer1["choices"]["total_choices"] == 1
        assert layer1["principles"]["active_principles"] == 2
        # CORE (rank 5) and MODERATE (rank 3), as a fraction of CORE: (1.0 + 0.6) / 2
        assert layer1["principles"]["alignment_score"] == 80.0

    async def test_layer_2_values_reach_the_summary(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """Journal reflection, likewise by identity.

        Curriculum progress is guarded over the real LP and mastery reads in
        ``tests/integration/routes/test_weekly_summary_curriculum.py``.
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        journal = summary["layer_2_reflection"]
        assert journal["total_entries"] == 2
        assert journal["avg_entry_length"] == 1000
        assert journal["reflection_frequency"] == round(2 / WINDOW_DAYS, 2)
        assert journal["top_themes"] == ["learning", "rest"]
        assert journal["action_items_identified"] == 1

    async def test_cross_layer_insights_render_from_the_unwrapped_dicts(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """The synthesis step is annotated ``dict`` and was handed three ``Result``s.

        Its breakdown line is a percentage split, so it must sum to 100 — the raw
        ``contribution_estimate`` is ``activity_count x weight``, an unbounded
        magnitude that as a bare "%" printed values over 100.
        """
        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)
        correlation = summary["cross_layer_insights"]["knowledge_activity_correlation"]

        # habits 3 x 0.10 = 0.30, tasks 2 x 0.05 = 0.10, events 2 x 0.05 = 0.10
        assert correlation["top_substance_driver"] == "habits"
        assert correlation["avg_substance_score"] == 0.6
        assert "Habits: 60%, Tasks: 20%, Events: 20%" in correlation["insight"]

        assert isinstance(summary["summary"], str)
        assert "Most active domain" in summary["summary"]

    async def test_downstream_reviews_read_the_key_the_summary_writes(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """Monthly/quarterly/yearly all reach into the weekly summary's Layer-1 dict.

        They read it as ``["domains"]``, a key ``aggregate_weekly_life_summary``
        has never returned — a ``KeyError`` that only became reachable once the
        ``Result`` defect stopped raising first. ``layer_1_activities`` is the
        documented shape (``adapters/inbound/analytics_summary_api.py``), so the
        readers move, not the writer.
        """
        monthly = await aggregation.aggregate_monthly_life_review(USER, START_DATE, END_DATE)
        # The one active goal has no target date: it is never behind its pace.
        assert monthly["goal_progress_analysis"]["on_track"] == 1
        assert monthly["goal_progress_analysis"]["at_risk"] == 0
        assert monthly["monthly_trends"]["completion_trends"]["tasks"] == 50.0

        quarterly = await aggregation.aggregate_quarterly_progress(USER, START_DATE, END_DATE)
        assert quarterly["strategic_insights"]["principle_alignment"] == 80.0

        yearly = await aggregation.aggregate_yearly_review(USER, START_DATE, END_DATE)
        # One goal achieved in the window; the three habits and two principles made in
        # it; the one choice not decided.
        assert yearly["year_achievements"] == {
            "goals_completed": 1,
            "habits_established": 3,
            "principles_defined": 2,
            "key_decisions": 0,
        }

    async def test_the_year_s_achievements_count_what_happened_in_the_year(
        self, metrics: AnalyticsMetricsService
    ) -> None:
        """A habit or a principle from an earlier year is in the year and was not
        established in it; a choice still open is in the year and is not a decision."""
        earlier = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        in_the_window = datetime(2026, 8, 4, 9, 0, tzinfo=UTC)
        metrics.habits = _StubHabitsService(
            [
                Habit(uid="h1", title="Morning pages", user_uid=USER, created_at=earlier),
                Habit(uid="h2", title="Evening walk", user_uid=USER, created_at=earlier),
                Habit(uid="h3", title="Reading", user_uid=USER),
            ]
        )
        metrics.principles = _StubDomainService(
            [
                Principle(uid="p1", title="Honesty", user_uid=USER, created_at=earlier),
                Principle(uid="p2", title="Curiosity", user_uid=USER),
                Principle(uid="p3", title="Rest", user_uid=USER),
            ]
        )
        metrics.choices = _StubDomainService(
            [
                Choice(uid="c1", title="Pick a thesis topic", user_uid=USER, created_at=earlier),
                Choice(uid="c2", title="Pick a supervisor", user_uid=USER),
                Choice(
                    uid="c3",
                    title="Pick a method",
                    user_uid=USER,
                    created_at=earlier,
                    decided_at=in_the_window,
                ),
            ]
        )

        yearly = await AnalyticsAggregationService(metrics_service=metrics).aggregate_yearly_review(
            USER, START_DATE, END_DATE
        )

        layer_1 = yearly["layer_1_activities"]
        assert layer_1["habits"]["total_active"] == 3
        assert layer_1["principles"]["total_principles"] == 3
        assert layer_1["choices"]["total_choices"] == 3
        assert yearly["year_achievements"] == {
            "goals_completed": 1,
            "habits_established": 1,
            "principles_defined": 2,
            "key_decisions": 1,
        }
        assert "Habits established: 1." in yearly["year_summary"]

    async def test_cross_domain_patterns_unwraps_the_same_way(
        self, aggregation: AnalyticsAggregationService
    ) -> None:
        """The sibling method carried the identical defect — ``Result`` has no ``.get``."""
        patterns = await aggregation.detect_cross_domain_patterns(USER, START_DATE, END_DATE)

        assert patterns["choice_principle_alignment"] == {
            "alignment_score": 80.0,
            "choices_count": 1,
            "principles_count": 2,
        }
        assert patterns["goal_habit_support"]["goals_active"] == 1
        assert patterns["time_allocation"]["total_scheduled_hours"] == 1.5
        assert patterns["domain_balance"]["most_active_domain"] == "habits"

    async def test_a_failed_layer_degrades_to_an_empty_dict(
        self, metrics: AnalyticsMetricsService, aggregation: AnalyticsAggregationService
    ) -> None:
        """The fail-soft half of the contract this file's header states.

        Unwrapping must not turn a failed metric into a raise: the layer renders
        empty and the rest of the summary still composes. Knowledge is the right
        probe — it is the one Layer-0 metric that propagates a read failure
        rather than reporting zeros.
        """
        metrics.ku_service = None  # calculate_knowledge_metrics now returns Result.fail

        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        assert summary["layer_0_knowledge"]["substance_metrics"] == {}
        # The surviving layers are untouched.
        assert summary["total_activity_score"] == 23.8
        assert summary["layer_1_activities"]["tasks"]["total_count"] == 2


@pytest.mark.asyncio
class TestNoActivityClaimsNoDriver:
    """A week with nothing in it must not name a top substance driver.

    ``substance_drivers`` always carries all three keys, so ``max()`` never falls
    through to its ``default=(None, {})`` and always returned a domain — at a
    contribution of 0.0. The rendered advice was "Prioritize habits activities to
    make knowledge real" to a learner who logged nothing, and
    ``top_substance_driver`` said "habits", which the weekly summary text repeats.
    The "No significant activity detected" branch existed for exactly this state
    and was unreachable.

    Raised by Codex on #1032 (P2). It is a defect of this PR, not before it: until
    the Result fix the method raised and rendered nothing at all.
    """

    @staticmethod
    def _empty_layer1() -> dict[str, dict[str, Any]]:
        """The shape a zero-activity week produces — also the fail-soft shape."""
        return {
            domain: {} for domain in ("tasks", "habits", "goals", "events", "choices", "principles")
        }

    async def test_zero_activity_names_no_driver(self) -> None:
        service = AnalyticsAggregationService(metrics_service=AnalyticsMetricsService())

        correlation = service._correlate_knowledge_activities({}, self._empty_layer1())

        assert correlation["top_substance_driver"] == "none"
        assert correlation["insight"] == (
            "No significant activity detected for knowledge embodiment"
        )
        # No domain is named anywhere in the rendered line.
        for domain in ("habits", "tasks", "events"):
            assert domain not in correlation["insight"].lower()

    async def test_a_single_active_domain_still_names_it(self) -> None:
        """The guard keys on the total, not on "all three present" — one is enough."""
        layer1 = self._empty_layer1()
        layer1["events"] = {"total_count": 4}

        correlation = AnalyticsAggregationService(
            metrics_service=AnalyticsMetricsService()
        )._correlate_knowledge_activities({}, layer1)

        assert correlation["top_substance_driver"] == "events"
        assert "Events: 100%" in correlation["insight"]

    async def test_the_summary_text_does_not_repeat_a_phantom_driver(self) -> None:
        """``_generate_cross_layer_summary_text`` reads the same key straight through."""
        service = AnalyticsAggregationService(metrics_service=AnalyticsMetricsService())
        insights = service._synthesize_cross_layer_insights(
            layer1_domains=self._empty_layer1(),
            knowledge_metrics={},
            journal_metrics={},
            curriculum_metrics={},
        )

        text = service._generate_cross_layer_summary_text(
            [{"domain": "tasks", "activity_score": 0}], {}, {}, insights
        )

        assert "Top substance driver: none." in text


@pytest.mark.asyncio
class TestUpcomingEventsAgreeWithTheModel:
    """``upcoming`` must not count an event that is completed or cancelled.

    ``Event.is_upcoming()`` is "still to happen: not completed, not cancelled", so
    without the status guard a future-dated COMPLETED or CANCELLED event lands in
    both ``upcoming_count`` and its own figure and analytics disagrees with the
    event views.

    Only the status half of ``is_upcoming()`` is borrowed: it delegates to
    ``is_past()``, which compares whole dates and calls an undated event not-past.
    These tests pin that divergence deliberately — the comparison here stays
    time-precise.

    Raised by Codex on #1032 (P2).
    """

    @staticmethod
    async def _event_metrics(events: list[Event]) -> dict[str, Any]:
        service = AnalyticsMetricsService(events_service=_StubDomainService(events))
        result = await service.calculate_event_metrics(USER, START_DATE, END_DATE)
        assert result.is_ok
        return result.value

    async def test_a_completed_future_event_is_not_upcoming(self) -> None:
        future = datetime.now() + timedelta(days=3)
        metrics = await self._event_metrics(
            [
                Event(
                    uid="e_done",
                    title="Ran early",
                    user_uid=USER,
                    event_date=future.date(),
                    start_time=future.time(),
                    duration_minutes=60,
                    status=EntityStatus.COMPLETED,
                )
            ]
        )

        assert metrics["completed_count"] == 1
        assert metrics["upcoming_count"] == 0

    async def test_a_cancelled_future_event_is_not_upcoming(self) -> None:
        future = datetime.now() + timedelta(days=3)
        metrics = await self._event_metrics(
            [
                Event(
                    uid="e_cancelled",
                    title="Called off",
                    user_uid=USER,
                    event_date=future.date(),
                    start_time=future.time(),
                    duration_minutes=60,
                    status=EntityStatus.CANCELLED,
                )
            ]
        )

        assert metrics["upcoming_count"] == 0

    async def test_an_open_future_event_still_counts(self) -> None:
        future = datetime.now() + timedelta(days=3)
        metrics = await self._event_metrics(
            [
                Event(
                    uid="e_open",
                    title="Study block",
                    user_uid=USER,
                    event_date=future.date(),
                    start_time=future.time(),
                    duration_minutes=60,
                )
            ]
        )

        assert metrics["upcoming_count"] == 1
        assert metrics["completed_count"] == 0

    async def test_earlier_today_is_not_upcoming(self) -> None:
        """The precision ``is_upcoming()`` would have cost: it compares whole dates.

        An event's date and start time are a wall time on the user's calendar, so
        "three hours ago" is read off the wall clock in the user's zone.
        """
        earlier = wall_clock_in(current_zone()) - timedelta(hours=3)
        metrics = await self._event_metrics(
            [
                Event(
                    uid="e_past_today",
                    title="Morning standup",
                    user_uid=USER,
                    event_date=earlier.date(),
                    start_time=earlier.time(),
                    duration_minutes=15,
                )
            ]
        )

        assert metrics["upcoming_count"] == 0


def test_the_real_metrics_service_satisfies_the_protocol() -> None:
    """The seam is now typed, so the runtime and the annotation must agree.

    ``AnalyticsAggregationService.__init__`` typed its collaborator ``Any``, which
    erased the ``Result`` return of all fifteen ``calculate_*_metrics`` calls and
    is why the defect this file guards was invisible to mypy at every site. The
    protocol is ``runtime_checkable``, so this also catches a method being renamed
    out from under the annotation.

    Raised by Codex on #1032 (P1).
    """
    assert isinstance(AnalyticsMetricsService(), AnalyticsMetricsOperations)


@pytest.mark.asyncio
class TestCurriculumMetricsFailures:
    """A failed read fails the curriculum metric — it never reads as an empty section.

    The collaborators are ``create_autospec`` of the real classes: a method the
    class lacks raises ``AttributeError`` at the call, as it would in production.
    """

    @staticmethod
    def _service(
        paths: Result[list[LearningPath]], mastered: Result[set[str]]
    ) -> AnalyticsMetricsService:
        lp_service = create_autospec(LpService, instance=True)
        lp_service.list_user_paths.return_value = paths
        user_progress = create_autospec(UserProgressService, instance=True)
        user_progress.get_mastered_uids.return_value = mastered
        return AnalyticsMetricsService(lp_service=lp_service, user_progress=user_progress)

    async def test_a_failed_path_read_fails_the_metric(self) -> None:
        service = self._service(
            Result.fail(Errors.database(operation="list_user_paths", message="down")),
            Result.ok(set()),
        )

        result = await service.calculate_curriculum_metrics(USER)

        assert result.is_error
        assert result.expect_error().message == "down"

    async def test_a_failed_mastery_read_fails_the_metric(self) -> None:
        service = self._service(
            Result.ok([LearningPath(uid="lp.one", title="One")]),
            Result.fail(Errors.database(operation="get_mastered_uids", message="down")),
        )

        result = await service.calculate_curriculum_metrics(USER)

        assert result.is_error
        assert result.expect_error().message == "down"

    async def test_reads_that_succeed_produce_the_section(self) -> None:
        """The control: the same two collaborators, both reads ok."""
        service = self._service(
            Result.ok([LearningPath(uid="lp.one", title="One")]), Result.ok(set())
        )

        result = await service.calculate_curriculum_metrics(USER)

        assert result.is_ok
        assert result.value["active_learning_paths"] == 1
        assert result.value["current_focus"] == {
            "lp_uid": "lp.one",
            "lp_title": "One",
            "progress": 0.0,
        }

    async def test_unwired_collaborators_fail_the_metric(self) -> None:
        result = await AnalyticsMetricsService().calculate_curriculum_metrics(USER)

        assert result.is_error

    async def test_the_focus_is_ranked_on_the_exact_ratio(self) -> None:
        """98 of 99 and 99 of 100 both round to 0.99; the second is further along."""

        def path(uid: str, total: int) -> LearningPath:
            steps = [PathStep(uid=f"{uid}.s{i}", title=f"Step {i}") for i in range(total)]
            return LearningPath(uid=uid, title=uid, metadata={"steps": steps})

        lower = path("lp.a", 99)
        higher = path("lp.b", 100)
        mastered = {f"lp.a.s{i}" for i in range(98)} | {f"lp.b.s{i}" for i in range(99)}
        service = self._service(Result.ok([lower, higher]), Result.ok(mastered))

        result = await service.calculate_curriculum_metrics(USER)

        assert result.is_ok
        assert result.value["current_focus"] == {
            "lp_uid": "lp.b",
            "lp_title": "lp.b",
            "progress": 0.99,
        }


class _FailingDomainService[T]:
    """Stub domain facade whose read of everything the user owns fails with a database
    error, under each of the six facades' names."""

    def __init__(self, message: str = "read failed") -> None:
        self._message = message

    async def _everything(self, user_uid: str) -> Result[list[T]]:
        return Result.fail(Errors.database(operation="find_all_by", message=self._message))

    get_user_tasks = _everything
    get_user_habits = _everything
    get_user_goals = _everything
    get_user_events = _everything
    get_user_choices = _everything
    get_user_principles = _everything


class _FailingJournalBackend:
    """Stub cross-domain backend whose journal range read fails."""

    def __init__(self, *, raise_exc: Exception | None = None) -> None:
        self._raise_exc = raise_exc

    async def get_journal_entries_in_range(
        self, user_uid: str, start_datetime: str, end_datetime: str
    ) -> Result[list[JournalEntryRow]]:
        if self._raise_exc is not None:
            raise self._raise_exc
        return Result.fail(
            Errors.database(operation="get_journal_entries_in_range", message="journal read failed")
        )


_LAYER1_METHODS: list[tuple[str, str, str]] = [
    ("tasks_service", "calculate_task_metrics", "total_count"),
    ("habits_service", "calculate_habit_metrics", "total_active"),
    ("goals_service", "calculate_goal_metrics", "total_active"),
    ("events_service", "calculate_event_metrics", "total_count"),
    ("choices_service", "calculate_choice_metrics", "total_choices"),
    ("principle_service", "calculate_principle_metrics", "total_principles"),
]


@pytest.mark.asyncio
class TestRangeReadFailuresPropagate:
    """A failed read or unavailable service fails the metric instead of reporting zeros."""

    @pytest.mark.parametrize(("kwarg", "method_name", "_zero_key"), _LAYER1_METHODS)
    async def test_layer1_read_error_propagates(
        self, kwarg: str, method_name: str, _zero_key: str
    ) -> None:
        service = AnalyticsMetricsService(**{kwarg: _FailingDomainService("unreadable node")})

        result = await getattr(service, method_name)(USER, START_DATE, END_DATE)

        assert result.is_error
        assert result.expect_error().message == "unreadable node"

    @pytest.mark.parametrize(("kwarg", "method_name", "zero_key"), _LAYER1_METHODS)
    async def test_layer1_nothing_owned_still_returns_zero_metrics(
        self, kwarg: str, method_name: str, zero_key: str
    ) -> None:
        service = AnalyticsMetricsService(**{kwarg: _StubDomainService([])})

        result = await getattr(service, method_name)(USER, START_DATE, END_DATE)

        assert result.is_ok
        assert result.value[zero_key] == 0

    async def test_a_principle_with_no_category_is_counted_under_the_shared_label(self) -> None:
        principles = [
            Principle(uid="principle_00000000000000a1", user_uid=USER, title="Honesty"),
            Principle(
                uid="principle_00000000000000a2",
                user_uid=USER,
                title="Rest",
                principle_category=PrincipleCategory.ETHICAL,
            ),
        ]
        service = AnalyticsMetricsService(principle_service=_StubDomainService(principles))

        result = await service.calculate_principle_metrics(USER, START_DATE, END_DATE)

        assert result.is_ok, result.expect_error()
        assert result.value["principles_by_category"] == {NO_CATEGORY_LABEL: 1, "ethical": 1}

    @pytest.mark.parametrize(("_kwarg", "method_name", "_zero_key"), _LAYER1_METHODS)
    async def test_unwired_layer1_service_fails_the_metric(
        self, _kwarg: str, method_name: str, _zero_key: str
    ) -> None:
        service = AnalyticsMetricsService()

        result = await getattr(service, method_name)(USER, START_DATE, END_DATE)

        assert result.is_error

    async def test_goal_metrics_counts_completed_goals_when_no_active_goals(self) -> None:
        completed = [
            Goal(
                uid="g_done",
                title="Done goal",
                user_uid=USER,
                status=EntityStatus.COMPLETED,
                start_date=BEFORE_THE_WINDOW,
                achieved_date=IN_THE_WINDOW,
            )
        ]
        service = AnalyticsMetricsService(goals_service=_StubDomainService(completed))

        result = await service.calculate_goal_metrics(USER, START_DATE, END_DATE)

        assert result.is_ok
        assert result.value["total_active"] == 0
        assert result.value["total_completed"] == 1
        assert result.value["completion_rate"] == 100.0

    async def test_journal_range_read_error_propagates(self) -> None:
        service = AnalyticsMetricsService(
            content_enrichment=object(),
            cross_domain_backend=_FailingJournalBackend(),
        )

        result = await service.calculate_journal_metrics(USER, START_DATE, END_DATE)

        assert result.is_error
        assert result.expect_error().message == "journal read failed"

    async def test_journal_neo4j_exception_propagates(self) -> None:
        service = AnalyticsMetricsService(
            content_enrichment=object(),
            cross_domain_backend=_FailingJournalBackend(raise_exc=ServiceUnavailable("neo4j down")),
        )

        result = await service.calculate_journal_metrics(USER, START_DATE, END_DATE)

        assert result.is_error
        assert "neo4j down" in result.expect_error().message

    async def test_journal_unwired_cross_domain_backend_fails_the_metric(self) -> None:
        service = AnalyticsMetricsService(content_enrichment=object(), cross_domain_backend=None)

        result = await service.calculate_journal_metrics(USER, START_DATE, END_DATE)

        assert result.is_error

    async def test_journal_empty_range_still_returns_zero_metrics(self) -> None:
        service = AnalyticsMetricsService(
            content_enrichment=object(),
            cross_domain_backend=_StubCrossDomainBackend([]),
        )

        result = await service.calculate_journal_metrics(USER, START_DATE, END_DATE)

        assert result.is_ok
        assert result.value["total_entries"] == 0

    async def test_failed_layer1_domain_degrades_to_empty_dict_in_weekly_summary(
        self, metrics: AnalyticsMetricsService, aggregation: AnalyticsAggregationService
    ) -> None:
        metrics.principles = _FailingDomainService("corrupt principle node")

        summary = await aggregation.aggregate_weekly_life_summary(USER, START_DATE, END_DATE)

        assert summary["layer_1_activities"]["principles"] == {}
        assert summary["layer_1_activities"]["tasks"]["total_count"] == 2
        # Average over the 5 surviving domains: (20 + 45 + 20 + 3 + 25) / 5 = 22.6
        assert summary["total_activity_score"] == 22.6

    async def test_generate_report_fails_and_writes_no_file_on_read_error(
        self, tmp_path: Path
    ) -> None:
        analytics_service = AnalyticsService(
            principle_service=_FailingDomainService("unreadable principle"),
            report_dir=tmp_path,
        )

        result = await analytics_service.generate_report(
            USER, AnalyticsDomain.PRINCIPLES, START_DATE, END_DATE
        )

        assert result.is_error
        assert result.expect_error().message == "unreadable principle"
        assert list(tmp_path.rglob("*.md")) == []
