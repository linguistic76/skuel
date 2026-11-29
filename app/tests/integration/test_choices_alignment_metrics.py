"""
Real-Neo4j guard for the Choices alignment metrics.
===================================================

``get_decision_patterns`` counted principle- and goal-aligned choices with::

    sum(1 for c in choices if getattr(c, "aligned_principles", None))
    sum(1 for c in choices if getattr(c, "related_goals", None))

Neither name is a field on ``Choice`` or ``ChoiceDTO``, so the ``None`` default made both
sums **structurally 0 for every input** — no error, no warning. ``principle_aligned_percentage``,
``goal_oriented_percentage``, ``principle_alignment_score`` and the ``strategic_vs_tactical``
band derived from them were therefore pinned at 0.0 / "tactical" for every user forever.
The data was never on the row: it lives on edges — ``(Principle)-[:INFORMS_CHOICE]->``
for principles, ``AFFECTS_GOAL`` for goals — which is what the fix reads.

Most of these are RED before the fix (measured: 0.0 where a fraction is expected,
``"tactical"`` where ``"balanced"`` is, ``None`` where a principle UID is), because the
pre-fix code returns 0.0 for *any* seeding — there is no seeding that distinguishes it.
That also means "assert non-zero" is enough here, unlike the window bug in the sibling
file, whose failure mode was an over-return that "assert non-empty" would have passed.

Two tests are not RED, and both exist to stop the others being satisfied by a constant:
``test_unlinked_user_still_reports_zero`` (a real 0.0 must stay 0.0) and
``test_service_refuses_to_construct_without_relationships`` (a 0.0 that is really a
missing dependency must never be reported as an answer at all).

The seeding carries four controls, one per way a fix can be wrong:

- ``align.c-bare`` — in the window, no edges. Keeps the percentages fractional, so a fix
  that counted every choice reads 1.0 instead of 3/5.
- ``align.c-old`` — outside the window, fully linked. Fails the counts if the alignment
  read escapes the ``days`` window that #859 established.
- ``align.c-informed`` — informed *only* by a habit and a PathStep. ``INFORMS_CHOICE``
  has three kinds of source, so a read that does not name ``Principle`` counts it as
  principle-aligned (5/6, not 3/6). The habit and the PathStep each inform four choices
  — more than any principle — so the same read would also make one of them the most
  common "principle". ``align.c-mixed`` carries a principle beside them: its informers
  are that principle alone.

See: tests/integration/test_choices_analytics_window.py (the window half, same fixture shape)
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio

from core.services.activity_domain_config import ACTIVITY_DOMAIN_CONFIGS
from core.services.choices.choices_intelligence_service import ChoicesIntelligenceService
from core.services.relationships import UnifiedRelationshipService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

USER = seed_user_uid("choice_alignment")

PRINCIPLE_ONLY = "align.c-principle"  # p1 -[:INFORMS_CHOICE]-> it
GOAL_ONLY = "align.c-goal"  # -[:AFFECTS_GOAL]-> g1
BOTH = "align.c-both"  # informed by p1, p2; -> g1
BARE = "align.c-bare"  # no edges — keeps the percentages fractional
MIXED = "align.c-mixed"  # informed by p1, a habit and a PathStep
NON_PRINCIPLE = "align.c-informed"  # informed by a habit and a PathStep only
OUT_OF_WINDOW = "align.c-old"  # 200 days old, fully linked — window control

P1 = "align.p1"
P2 = "align.p2"
P3 = "align.p3"  # only ever linked to the out-of-window choice
G1 = "align.g1"
HABIT = "align.h1"  # informs four in-window choices — more than any principle
PATH_STEP = "align.s1"  # likewise


@pytest.mark.asyncio
class TestChoicesAlignmentMetrics:
    """Principle/goal alignment must be read from edges, not from absent Choice fields."""

    @pytest_asyncio.fixture
    async def intelligence(self, neo4j_driver, clean_neo4j):
        """Seed seven choices with a known edge layout and return the intelligence service."""
        now = datetime.now(UTC)
        in_window = (now - timedelta(days=10)).isoformat()
        out_window = (now - timedelta(days=200)).isoformat()

        async with neo4j_driver.session() as session:
            await session.run("MERGE (u:User {uid: $u}) ON CREATE SET u.title = $u", u=USER)
            await session.run(
                """
                UNWIND $choices AS c
                CREATE (n:Entity:Choice {uid: c.uid, user_uid: $u, entity_type: 'choice',
                                         title: c.uid, status: 'active', domain: 'personal',
                                         created_at: c.created_at})
                """,
                u=USER,
                choices=[
                    {"uid": PRINCIPLE_ONLY, "created_at": in_window},
                    {"uid": GOAL_ONLY, "created_at": in_window},
                    {"uid": BOTH, "created_at": in_window},
                    {"uid": BARE, "created_at": in_window},
                    {"uid": MIXED, "created_at": in_window},
                    {"uid": NON_PRINCIPLE, "created_at": in_window},
                    {"uid": OUT_OF_WINDOW, "created_at": out_window},
                ],
            )
            await session.run(
                """
                UNWIND $principles AS p
                CREATE (n:Entity:Principle {uid: p, user_uid: $u, entity_type: 'principle', title: p})
                """,
                u=USER,
                principles=[P1, P2, P3],
            )
            await session.run(
                "CREATE (n:Entity:Goal {uid: $g, user_uid: $u, title: $g})", g=G1, u=USER
            )
            await session.run(
                "CREATE (n:Entity:Habit {uid: $h, user_uid: $u, entity_type: 'habit', title: $h})",
                h=HABIT,
                u=USER,
            )
            await session.run(
                """
                CREATE (n:Entity:PathStep {uid: $s, entity_type: 'path_step',
                                           publication_state: 'published', title: $s})
                """,
                s=PATH_STEP,
            )
            # One edge per principle-choice link, (Principle)-[:INFORMS_CHOICE]->(Choice),
            # whichever door wrote it. p1 informs three in-window choices, p2 one — so p1
            # wins the most_common aggregation. p3 informs the out-of-window choice only.
            # The habit and the PathStep inform four in-window choices each: more than p1,
            # so a read that counted them as principles would name one the most common.
            await session.run(
                """
                UNWIND $pairs AS e
                MATCH (s:Entity {uid: e[0]}), (c:Entity {uid: e[1]})
                CREATE (s)-[:INFORMS_CHOICE]->(c)
                """,
                pairs=[
                    [P1, PRINCIPLE_ONLY],
                    [P1, BOTH],
                    [P2, BOTH],
                    [P1, MIXED],
                    [P3, OUT_OF_WINDOW],
                    *(
                        [informer, choice]
                        for informer in (HABIT, PATH_STEP)
                        for choice in (MIXED, NON_PRINCIPLE, GOAL_ONLY, PRINCIPLE_ONLY)
                    ),
                ],
            )
            await session.run(
                """
                UNWIND $pairs AS e
                MATCH (c:Entity {uid: e[0]}), (g:Entity {uid: e[1]})
                CREATE (c)-[:AFFECTS_GOAL]->(g)
                """,
                pairs=[[GOAL_ONLY, G1], [BOTH, G1], [OUT_OF_WINDOW, G1]],
            )

        # Backend and relationship service constructed as the composition root builds them
        # (services_bootstrap/_backends.py + create_common_sub_services), so the test
        # exercises the production label pair and the production registry config.
        backend = build_production_backends(neo4j_driver)["choices_backend"]
        # boundary: service-registry — mirrors the parameterisation the composition root
        # produces (``create_common_sub_services``); annotated because mypy cannot infer the
        # type arguments from these constructor arguments.
        relationships: UnifiedRelationshipService[Any, Any, Any] = UnifiedRelationshipService(
            backend=backend,
            config=ACTIVITY_DOMAIN_CONFIGS["choices"].relationship_config,
            graph_intel=None,
        )
        return ChoicesIntelligenceService(
            backend=backend,
            cross_domain_query=None,
            relationship_service=relationships,
        )

    async def test_principle_alignment_is_read_from_edges(self, intelligence):
        """3 of the 6 in-window choices are informed by a principle."""
        result = await intelligence.get_decision_patterns(USER, days=30)
        assert result.is_ok, f"get_decision_patterns failed: {result}"

        metrics = result.value["decision_metrics"]
        assert metrics["total_choices"] == 6, "window control: the 200-day-old choice leaked in"
        assert metrics["principle_aligned_percentage"] == pytest.approx(3 / 6), (
            "0.0 = still reading the non-existent Choice.aligned_principles field; "
            "5/6 = counting a habit or PathStep informer as a principle; "
            "1.0 = counting every choice regardless of links"
        )

    async def test_goal_orientation_is_read_from_edges(self, intelligence):
        """2 of the 6 in-window choices carry an AFFECTS_GOAL edge. Pre-fix: 0.0."""
        result = await intelligence.get_decision_patterns(USER, days=30)

        assert result.value["decision_metrics"]["goal_oriented_percentage"] == pytest.approx(2 / 6)

    async def test_principle_alignment_score_tracks_the_percentage(self, intelligence):
        """decision_quality.principle_alignment_score is the same ratio. Pre-fix: 0.0."""
        result = await intelligence.get_decision_patterns(USER, days=30)

        quality = result.value["decision_quality"]
        assert quality["principle_alignment_score"] == pytest.approx(3 / 6)

    async def test_strategic_band_is_no_longer_pinned_to_tactical(self, intelligence):
        """The band is derived from goal_oriented_percentage, so it was always 'tactical'.

        At 1/3 the band is "balanced" — the assertion that matters is that the band can
        now move off the floor at all.
        """
        result = await intelligence.get_decision_patterns(USER, days=30)

        assert result.value["patterns"]["strategic_vs_tactical"] == "balanced"

    async def test_most_common_principle_is_aggregated(self, intelligence):
        """p1 informs three in-window choices, p2 one. Pre-fix: hardcoded None.

        The habit and the PathStep inform four each; neither is a principle, so neither
        may win the tally.
        """
        result = await intelligence.get_decision_patterns(USER, days=30)

        assert result.value["patterns"]["most_common_principle"] == P1

    async def test_alignment_read_stays_inside_the_window(self, intelligence):
        """Widening to 365 days admits the fully-linked old choice and moves every metric."""
        wide = await intelligence.get_decision_patterns(USER, days=365)

        metrics = wide.value["decision_metrics"]
        assert metrics["total_choices"] == 7
        assert metrics["principle_aligned_percentage"] == pytest.approx(4 / 7)
        assert metrics["goal_oriented_percentage"] == pytest.approx(3 / 7)

    async def test_only_principles_are_read_as_informers(self, intelligence):
        """A choice's informing principles are its principle informers and nothing else.

        The public dict only exposes the aggregates, so this reads the helper directly:
        a habit or PathStep informing the choice is not one of its principles.
        """
        links, _goals = (
            await intelligence._fetch_alignment_links(
                [BOTH, MIXED, NON_PRINCIPLE, PRINCIPLE_ONLY, BARE]
            )
        ).value

        # Compared as a sorted list: the order inside each list comes from Neo4j's
        # collect(), which is not guaranteed.
        assert sorted(links[BOTH]) == [P1, P2]
        assert links[MIXED] == [P1], "a habit or PathStep informer read as a principle"
        assert links[NON_PRINCIPLE] == [], "a habit or PathStep informer read as a principle"
        assert links[PRINCIPLE_ONLY] == [P1]
        assert links[BARE] == []

    async def test_service_refuses_to_construct_without_relationships(self, neo4j_driver):
        """No relationship service is a wiring bug, and it is caught at construction.

        The parameter has no default, so MyPy refuses a typed caller that omits it; an
        untyped one that passes ``None`` meets ``BaseAnalyticsService``'s refusal here.

        Every metric this service reports is a graph read, so without the relationship
        service each one returns an empty result indistinguishable from a real zero — the
        defect this module was rewritten to remove. `_require_relationships = True` makes
        `BaseAnalyticsService` refuse the construction, rather than letting four methods
        each invent their own degraded answer.

        Failing here rather than at read time also matters because
        `analyze_learning_patterns` is route-reachable (`GET /api/choices/knowledge-patterns`):
        a read-time raise would turn a mis-wired service into a 500 on a live route.
        """
        backend = build_production_backends(neo4j_driver)["choices_backend"]

        with pytest.raises(ValueError, match="requires relationship_service"):
            ChoicesIntelligenceService(
                backend=backend, relationship_service=None, cross_domain_query=None
            )

    async def test_unlinked_user_still_reports_zero(self, intelligence, neo4j_driver):
        """A choice with no edges reports 0.0 — the fix must not manufacture alignment."""
        other = seed_user_uid("choice_alignment_empty")
        async with neo4j_driver.session() as session:
            await session.run("MERGE (u:User {uid: $u}) ON CREATE SET u.title = $u", u=other)
            await session.run(
                """
                CREATE (n:Entity:Choice {uid: 'align.c-lonely', user_uid: $u,
                                         entity_type: 'choice', title: 'lonely',
                                         status: 'active', domain: 'personal',
                                         created_at: $c})
                """,
                u=other,
                c=(datetime.now(UTC) - timedelta(days=3)).isoformat(),
            )

        result = await intelligence.get_decision_patterns(other, days=30)

        metrics = result.value["decision_metrics"]
        assert metrics["total_choices"] == 1
        assert metrics["principle_aligned_percentage"] == 0.0
        assert metrics["goal_oriented_percentage"] == 0.0
        assert result.value["patterns"]["most_common_principle"] is None
        assert result.value["patterns"]["strategic_vs_tactical"] == "tactical"
