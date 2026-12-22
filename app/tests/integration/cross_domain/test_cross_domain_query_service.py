"""
Integration tests for CrossDomainQueryService against real Neo4j.
=================================================================

The unit tests mock ``QueryExecutor`` and verify marshalling. These tests
verify the Cypher itself — the whole reason the service exists.

Fixture graph
-------------
One user (``user.xdq``) owns:

- principle_1 ("Continuous Learning")
    - SUPPORTS_GOAL -> goal_1
    - INSPIRES_HABIT -> habit.1
    - INFORMS_CHOICE -> choice_1
- goal_1 ("Ship v2")
    - goal_1 <-[CONTRIBUTES_TO_GOAL]- task.1 (active)
    - goal_1 <-[CONTRIBUTES_TO_GOAL]- task.2 (active)
- goal_2 ("Stay Healthy") — no task links
- task.1 ("Write tests") — status: active
    - APPLIES_KNOWLEDGE -> ku_1
- task.2 ("Review PR") — status: active
    - REQUIRES_KNOWLEDGE -> ku_1
- task_3 ("Old cleanup") — status: completed (terminal)
    - CONTRIBUTES_TO_GOAL -> goal_1
- habit.1 ("Morning reading") — status: active, streak 12, rate 0.85
    - REINFORCES_KNOWLEDGE -> ku_1
    - REINFORCES_KNOWLEDGE -> ku_2
    - INFORMS_CHOICE -> choice_2 (a habit informer: not a principle)
- habit.2 ("Exercise") — status: active, no KU links
- choice_1 (recent, aligned)
    - principle_1 -[INFORMS_CHOICE]-> it
    - satisfaction_score: 4.5
- choice_2 (recent, no principle — informed by habit.1 only)
- choice_3 (recent, conflicting)
    - CONFLICTS_WITH_PRINCIPLE -> principle_1
- ku_1 ("Python Basics")
- ku_2 ("Neo4j Fundamentals")

All entities are :Entity nodes with ``entity_type`` set, matching
the multi-label convention (domain label + :Entity base).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from core.models.enums.principle_enums import AlignmentLevel
from core.services.cross_domain import CrossDomainQueryService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

USER_UID = seed_user_uid("xdq")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def graph(neo4j_driver, clean_neo4j):
    """Seed the fixture graph described in the module docstring."""
    now = datetime.now(tz=UTC).isoformat()
    recent = (datetime.now(tz=UTC) - timedelta(days=5)).isoformat()

    async with neo4j_driver.session() as s:
        # -- User --
        await s.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid SET u.created_at = datetime($ts)",
            uid=USER_UID,
            ts=now,
        )

        # -- KUs --
        for ku_uid, title in [
            ("ku.python-xdq", "Python Basics"),
            ("ku.neo4j-xdq", "Neo4j Fundamentals"),
        ]:
            await s.run(
                """
                CREATE (k:Entity {
                    uid: $uid, entity_type: 'ku', title: $title,
                    created_at: datetime($ts),
                    updated_at: datetime()
                })
                """,
                uid=ku_uid,
                title=title,
                ts=now,
            )

        # -- Principle --
        await s.run(
            """
            CREATE (p:Entity {
                uid: 'principle.cl-xdq', entity_type: 'principle',
                title: 'Continuous Learning', created_at: datetime($ts),
                updated_at: datetime()
            })
            """,
            ts=now,
        )

        # -- Goals --
        for uid, title in [("goal.ship-xdq", "Ship v2"), ("goal.health-xdq", "Stay Healthy")]:
            await s.run(
                """
                CREATE (g:Entity {
                    uid: $uid, entity_type: 'goal', title: $title,
                    status: 'active', created_at: datetime($ts),
                    updated_at: datetime()
                })
                """,
                uid=uid,
                title=title,
                ts=now,
            )

        # -- Tasks --
        for uid, title, status in [
            ("task.tests-xdq", "Write tests", "active"),
            ("task.review-xdq", "Review PR", "active"),
            ("task.cleanup-xdq", "Old cleanup", "completed"),
        ]:
            await s.run(
                """
                CREATE (t:Entity {
                    uid: $uid, entity_type: 'task', title: $title,
                    status: $status, created_at: datetime($ts),
                    updated_at: datetime()
                })
                """,
                uid=uid,
                title=title,
                status=status,
                ts=now,
            )

        # -- Habits --
        await s.run(
            """
            CREATE (h:Entity {
                uid: 'habit.reading-xdq', entity_type: 'habit',
                title: 'Morning reading', status: 'active',
                current_streak: 12, recurrence_pattern: 'daily',
                created_at: datetime($created), last_completed: $yesterday,
                updated_at: datetime()
            })
            """,
            created=(datetime.now(tz=UTC) - timedelta(days=40)).isoformat(),
            yesterday=(datetime.now(tz=UTC) - timedelta(days=1)).replace(hour=12).isoformat(),
        )
        await s.run(
            """
            CREATE (h:Entity {
                uid: 'habit.exercise-xdq', entity_type: 'habit',
                title: 'Exercise', status: 'active',
                current_streak: 3,
                created_at: datetime($ts),
                updated_at: datetime()
            })
            """,
            ts=now,
        )

        # -- Choices --
        await s.run(
            """
            CREATE (c:Entity {
                uid: 'choice.aligned-xdq', entity_type: 'choice',
                title: 'Pick a book', satisfaction_score: 4.5,
                created_at: datetime($ts),
                updated_at: datetime()
            })
            """,
            ts=recent,
        )
        await s.run(
            """
            CREATE (c:Entity {
                uid: 'choice.plain-xdq', entity_type: 'choice',
                title: 'Go for a walk',
                created_at: datetime($ts),
                updated_at: datetime()
            })
            """,
            ts=recent,
        )
        await s.run(
            """
            CREATE (c:Entity {
                uid: 'choice.conflict-xdq', entity_type: 'choice',
                title: 'Skip studying',
                created_at: datetime($ts),
                updated_at: datetime()
            })
            """,
            ts=recent,
        )

        # ── OWNS edges (user -> every owned entity) ──
        owned = [
            "principle.cl-xdq",
            "goal.ship-xdq",
            "goal.health-xdq",
            "task.tests-xdq",
            "task.review-xdq",
            "task.cleanup-xdq",
            "habit.reading-xdq",
            "habit.exercise-xdq",
            "choice.aligned-xdq",
            "choice.plain-xdq",
            "choice.conflict-xdq",
        ]
        for entity_uid in owned:
            await s.run(
                """
                MATCH (u:User {uid: $user_uid}), (e:Entity {uid: $entity_uid})
                CREATE (u)-[:OWNS]->(e)
                """,
                user_uid=USER_UID,
                entity_uid=entity_uid,
            )

        # ── Domain relationships ──

        # Principle -> Goal: SUPPORTS_GOAL
        await s.run(
            """
            MATCH (p:Entity {uid: 'principle.cl-xdq'}), (g:Entity {uid: 'goal.ship-xdq'})
            CREATE (p)-[:SUPPORTS_GOAL]->(g)
            """,
        )

        # Principle -> Habit: INSPIRES_HABIT
        await s.run(
            """
            MATCH (p:Entity {uid: 'principle.cl-xdq'}), (h:Entity {uid: 'habit.reading-xdq'})
            CREATE (p)-[:INSPIRES_HABIT]->(h)
            """,
        )

        # Task -> Goal: CONTRIBUTES_TO_GOAL
        for task_uid in ("task.tests-xdq", "task.review-xdq", "task.cleanup-xdq"):
            await s.run(
                """
                MATCH (t:Entity {uid: $task_uid}), (g:Entity {uid: 'goal.ship-xdq'})
                CREATE (t)-[:CONTRIBUTES_TO_GOAL]->(g)
                """,
                task_uid=task_uid,
            )

        # Task -> KU: APPLIES_KNOWLEDGE, REQUIRES_KNOWLEDGE
        await s.run(
            """
            MATCH (t:Entity {uid: 'task.tests-xdq'}), (k:Entity {uid: 'ku.python-xdq'})
            CREATE (t)-[:APPLIES_KNOWLEDGE]->(k)
            """,
        )
        await s.run(
            """
            MATCH (t:Entity {uid: 'task.review-xdq'}), (k:Entity {uid: 'ku.python-xdq'})
            CREATE (t)-[:REQUIRES_KNOWLEDGE]->(k)
            """,
        )

        # The reading habit's completions: 24 of the last 30 days (noon UTC, days 1-24 ago),
        # owned by the user — its adherence is derived from these, never stored.
        await s.run(
            """
            MATCH (u:User {uid: $uid})
            UNWIND range(1, 24) AS n
            CREATE (u)-[:OWNS]->(:HabitCompletion {
                uid: 'hc.xdq-' + toString(n), habit_uid: 'habit.reading-xdq', user_uid: u.uid,
                created_at: datetime(), updated_at: datetime(),
                completed_at: toString(localdatetime({
                    date: date() - duration({days: n}), hour: 12
                }))
            })
            """,
            uid=USER_UID,
        )

        # Habit -> KU: REINFORCES_KNOWLEDGE
        await s.run(
            """
            MATCH (h:Entity {uid: 'habit.reading-xdq'}), (k:Entity {uid: 'ku.python-xdq'})
            CREATE (h)-[:REINFORCES_KNOWLEDGE]->(k)
            """,
        )
        await s.run(
            """
            MATCH (h:Entity {uid: 'habit.reading-xdq'}), (k:Entity {uid: 'ku.neo4j-xdq'})
            CREATE (h)-[:REINFORCES_KNOWLEDGE]->(k)
            """,
        )

        # Principle -> Choice: INFORMS_CHOICE, the one principle-choice link.
        await s.run(
            """
            MATCH (c:Entity {uid: 'choice.aligned-xdq'}), (p:Entity {uid: 'principle.cl-xdq'})
            CREATE (p)-[:INFORMS_CHOICE]->(c)
            """,
        )
        # A habit informs a choice over the same edge type; it is not a principle.
        await s.run(
            """
            MATCH (c:Entity {uid: 'choice.plain-xdq'}), (h:Entity {uid: 'habit.reading-xdq'})
            CREATE (h)-[:INFORMS_CHOICE]->(c)
            """,
        )
        # Choice -> Principle: CONFLICTS_WITH_PRINCIPLE
        await s.run(
            """
            MATCH (c:Entity {uid: 'choice.conflict-xdq'}), (p:Entity {uid: 'principle.cl-xdq'})
            CREATE (c)-[:CONFLICTS_WITH_PRINCIPLE]->(p)
            """,
        )

    yield  # graph is ready; clean_neo4j tears it down


@pytest.fixture
def service(neo4j_driver):
    """CrossDomainQueryService wired to a real Neo4j backend."""

    return CrossDomainQueryService(build_production_backends(neo4j_driver)["cross_domain_backend"])


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestPrincipleAlignmentEvidence:
    async def test_finds_aligned_goals_and_habits(self, service, graph):
        result = await service.get_principle_alignment_evidence(
            principle_uid="principle.cl-xdq",
            user_uid=USER_UID,
        )

        assert result.is_ok
        ev = result.value
        assert ev.principle_uid == "principle.cl-xdq"
        assert ev.user_uid == USER_UID

        goal_uids = {g.uid for g in ev.aligned_goals}
        assert goal_uids == {"goal.ship-xdq"}

        habit_uids = {h.uid for h in ev.aligned_habits}
        assert habit_uids == {"habit.reading-xdq"}

        # 2 connections -> score = 2/5 = 0.4
        assert ev.score == pytest.approx(0.4)
        assert ev.alignment_level != AlignmentLevel.UNKNOWN

    async def test_unowned_principle_returns_empty(self, service, graph):
        """Principle that doesn't exist returns zero-score evidence."""
        result = await service.get_principle_alignment_evidence(
            principle_uid="principle.nonexistent",
            user_uid=USER_UID,
        )

        assert result.is_ok
        assert result.value.total_connections == 0
        assert result.value.score == 0.0
        assert result.value.alignment_level == AlignmentLevel.UNKNOWN


@pytest.mark.asyncio
class TestTasksApplyingKnowledge:
    async def test_finds_tasks_for_ku(self, service, graph):
        result = await service.get_tasks_applying_knowledge(
            knowledge_uid="ku.python-xdq",
            user_uid=USER_UID,
        )

        assert result.is_ok
        payload = result.value
        assert payload.knowledge_uid == "ku.python-xdq"

        task_uids = {t.uid for t in payload.tasks}
        assert "task.tests-xdq" in task_uids
        assert "task.review-xdq" in task_uids

        rels = {t.uid: t.relationship for t in payload.tasks}
        assert rels["task.tests-xdq"] == "APPLIES_KNOWLEDGE"
        assert rels["task.review-xdq"] == "REQUIRES_KNOWLEDGE"

    async def test_ku_with_no_tasks_returns_empty(self, service, graph):
        result = await service.get_tasks_applying_knowledge(
            knowledge_uid="ku.neo4j-xdq",
            user_uid=USER_UID,
        )

        assert result.is_ok
        assert result.value.tasks == ()

    async def test_respects_limit(self, service, graph):
        result = await service.get_tasks_applying_knowledge(
            knowledge_uid="ku.python-xdq",
            user_uid=USER_UID,
            limit=1,
        )

        assert result.is_ok
        assert len(result.value.tasks) == 1


@pytest.mark.asyncio
class TestGoalsForTasksBatch:
    async def test_batch_finds_the_goals_each_task_contributes_to(
        self, service, graph, neo4j_driver
    ):
        # Both tasks CONTRIBUTES_TO_GOAL goal.ship-xdq. A retired FULFILLS_GOAL edge left
        # on task.tests-xdq (the shape a pre-migration graph holds) is not read.
        async with neo4j_driver.session() as s:
            await s.run(
                """
                MATCH (t:Entity {uid: 'task.tests-xdq'}), (g:Entity {uid: 'goal.health-xdq'})
                CREATE (t)-[:FULFILLS_GOAL]->(g)
                """
            )

        result = await service.get_goals_for_tasks_batch(
            task_uids=["task.tests-xdq", "task.review-xdq"]
        )

        assert result.is_ok
        goals_by_task = result.value
        assert {g.uid for g in goals_by_task["task.tests-xdq"]} == {"goal.ship-xdq"}
        assert {g.uid for g in goals_by_task["task.review-xdq"]} == {"goal.ship-xdq"}

    async def test_missing_task_absent_from_map(self, service, graph):
        result = await service.get_goals_for_tasks_batch(task_uids=["task.nonexistent"])

        assert result.is_ok
        assert result.value == {}

    async def test_empty_input_returns_empty_map(self, service, graph):
        result = await service.get_goals_for_tasks_batch(task_uids=[])

        assert result.is_ok
        assert result.value == {}


@pytest.mark.asyncio
class TestCountActiveTasksForGoal:
    async def test_counts_open_contributing_tasks_and_no_events(self, service, graph, neo4j_driver):
        """Open = any status but COMPLETED, CANCELLED and FAILED; only TASKS block.

        goal.ship-xdq's contributors, by ``CONTRIBUTES_TO_GOAL`` unless noted:
        - task_tests (active), task_review (active) -> counted
        - task_draft (draft), task_postponed (postponed) -> counted: still part of the plan
        - task_cleanup (completed), task_failed (failed), task_cancelled (cancelled) -> not
        - event_open (an active event) -> not: an event does not block cancelling a goal
        - task_retired (active, a retired FULFILLS_GOAL edge) -> not: the edge is not read

        4 — a rule reading FULFILLS_GOAL counts 1, and one counting only
        ACTIVE/SCHEDULED/BLOCKED/PAUSED over these edges counts 2.
        """
        async with neo4j_driver.session() as s:
            for uid, entity_type, status, edge in [
                ("task.draft-xdq", "task", "draft", "CONTRIBUTES_TO_GOAL"),
                ("task.postponed-xdq", "task", "postponed", "CONTRIBUTES_TO_GOAL"),
                ("task.failed-xdq", "task", "failed", "CONTRIBUTES_TO_GOAL"),
                ("task.cancelled-xdq", "task", "cancelled", "CONTRIBUTES_TO_GOAL"),
                ("event.open-xdq", "event", "active", "CONTRIBUTES_TO_GOAL"),
                ("task.retired-xdq", "task", "active", "FULFILLS_GOAL"),
            ]:
                await s.run(
                    f"""
                    MATCH (g:Entity {{uid: 'goal.ship-xdq'}})
                    CREATE (c:Entity {{uid: $uid, entity_type: $entity_type, title: $uid,
                                       status: $status, user_uid: $user_uid, created_at: datetime(), updated_at: datetime()}})
                    CREATE (c)-[:{edge}]->(g)
                    """,
                    uid=uid,
                    entity_type=entity_type,
                    status=status,
                    user_uid=USER_UID,
                )

        result = await service.count_active_tasks_for_goal(goal_uid="goal.ship-xdq")

        assert result.is_ok
        assert result.value.count == 4

    async def test_goal_with_no_tasks(self, service, graph):
        result = await service.count_active_tasks_for_goal(goal_uid="goal.health-xdq")

        assert result.is_ok
        assert result.value.count == 0

    async def test_nonexistent_goal(self, service, graph):
        result = await service.count_active_tasks_for_goal(goal_uid="goal.nonexistent")

        assert result.is_ok
        assert result.value.count == 0


@pytest.mark.asyncio
class TestHabitKnowledgeReinforcement:
    async def test_returns_habits_with_ku_links(self, service, graph):
        result = await service.get_habit_knowledge_reinforcement(user_uid=USER_UID)

        assert result.is_ok
        rows = result.value

        # Only habit_reading has KU links; habit_exercise has none (filtered out)
        assert len(rows) == 1
        row = rows[0]
        assert row.habit_uid == "habit.reading-xdq"
        assert row.current_streak == 12
        # Derived from the 24 completions in the window, not read off the node.
        assert row.success_rate == pytest.approx(24 / 30)
        assert row.at_risk is False
        assert set(row.ku_uids) == {"ku.python-xdq", "ku.neo4j-xdq"}

    async def test_user_with_no_habits(self, service, graph):
        result = await service.get_habit_knowledge_reinforcement(user_uid=seed_user_uid("nobody"))

        assert result.is_ok
        assert result.value == ()


@pytest.mark.asyncio
class TestChoicePrincipleAdherence:
    async def test_counts_aligned_vs_total(self, service, graph):
        result = await service.get_choice_principle_adherence(
            user_uid=USER_UID,
            period_days=90,
        )

        assert result.is_ok
        adh = result.value
        assert adh.total_choices == 3
        assert adh.aligned_count == 1  # only choice_aligned is informed by a principle

        # Verify per-choice detail
        detail_map = {d.choice_uid: d for d in adh.choice_details}
        assert "choice.aligned-xdq" in detail_map
        aligned = detail_map["choice.aligned-xdq"]
        assert "principle.cl-xdq" in aligned.principle_uids
        assert aligned.satisfaction == pytest.approx(4.5)

        # The habit-informed choice has empty principle_uids
        plain = detail_map["choice.plain-xdq"]
        assert plain.principle_uids == ()

    async def test_period_filter_excludes_old_choices(self, service, graph, neo4j_driver):
        """Create an old choice and verify it's excluded by period_days."""
        old_ts = (datetime.now(tz=UTC) - timedelta(days=200)).isoformat()
        async with neo4j_driver.session() as s:
            await s.run(
                """
                CREATE (c:Entity {
                    uid: 'choice.old-xdq', entity_type: 'choice',
                    title: 'Ancient choice', created_at: datetime($ts),
                    updated_at: datetime()
                })
                """,
                ts=old_ts,
            )
            await s.run(
                """
                MATCH (u:User {uid: $user_uid}), (c:Entity {uid: 'choice.old-xdq'})
                CREATE (u)-[:OWNS]->(c)
                """,
                user_uid=USER_UID,
            )

        result = await service.get_choice_principle_adherence(
            user_uid=USER_UID,
            period_days=90,
        )

        assert result.is_ok
        # Still 3 — the old choice is outside the 90-day window
        assert result.value.total_choices == 3

    async def test_user_with_no_choices(self, service, graph):
        result = await service.get_choice_principle_adherence(
            user_uid=seed_user_uid("nobody"),
            period_days=90,
        )

        assert result.is_ok
        assert result.value.total_choices == 0


@pytest.mark.asyncio
class TestChoiceConflictCount:
    async def test_counts_conflicting_choices(self, service, graph):
        result = await service.get_choice_conflict_count(user_uid=USER_UID)

        assert result.is_ok
        assert result.value.conflict_count == 1  # choice.conflict-xdq

    async def test_user_with_no_conflicts(self, service, graph):
        result = await service.get_choice_conflict_count(user_uid=seed_user_uid("nobody"))

        assert result.is_ok
        assert result.value.conflict_count == 0
