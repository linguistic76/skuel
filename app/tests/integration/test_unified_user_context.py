"""
Integration Tests for UserContext
=========================================

Tests the master user context that provides complete awareness across all domains.

Architecture:
- UserContext is THE read-only aggregate view of user state
- Contains rich domain awareness with UIDs (not just counts)
- Includes intelligence methods for recommendations and analysis
- Cached for performance, invalidated on mutations

Coverage:
- Basic instantiation and defaults
- Intelligence methods (get_ready_to_learn, is_life_aligned)
- Property calculations (mastery_average, overdue_count, etc.)
- Cache validity checks
- Cross-domain relationships
"""

from datetime import datetime, timedelta

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.enums import (
    Domain,
    EnergyLevel,
    EntityStatus,
    GuidanceMode,
    LearningLevel,
    Personality,
    ResponseTone,
)
from core.models.pathways.path_step import PathStep
from core.services.user.unified_user_context import RichUserContext, UserContext
from core.utils.timestamp_helpers import as_stored_clock, local_day_bounds, today_in
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.stored_node import STAMPS


class TestUnifiedUserContextBasics:
    """Test basic instantiation and field validation"""

    def test_create_minimal_context(self):
        """Should create context with only required fields"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
        )

        assert context.user_uid == seed_user_uid("test")
        assert context.username == "testuser"
        assert context.context_version == "3.0"  # Bumped for services layer move
        assert context.active_task_uids == []
        assert context.active_goal_uids == []
        assert context.knowledge_mastery == {}

    def test_create_full_context(self):
        """Should create context with all fields populated"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            email="test@example.com",
            display_name="Test User",
            # Task awareness
            active_task_uids=["task.1", "task.2"],
            current_task_focus="task.1",
            task_priorities={"task.1": 0.9, "task.2": 0.5},
            completed_task_uids={"task.100", "task.101"},
            overdue_task_uids=["task.3"],
            today_task_uids=["task.1"],
            # Goal awareness
            active_goal_uids=["goal.1"],
            primary_goal_focus="goal.1",
            goal_progress={"goal.1": 0.6},
            # Habit awareness
            active_habit_uids=["habit.1", "habit.2"],
            habit_streaks={"habit.1": 30, "habit.2": 7},
            habit_completion_rates={"habit.1": 0.95, "habit.2": 0.75},
            # Knowledge awareness
            knowledge_mastery={"ku.python": 0.8, "ku.testing": 0.6},
            mastered_knowledge_uids={"ku.python"},
            in_progress_knowledge_uids={"ku.testing"},
            # Learning path
            life_path_uid="lp.engineer",
            life_path_alignment_score=0.75,
            # Preferences
            learning_level=LearningLevel.ADVANCED,
            current_energy_level=EnergyLevel.HIGH,
            preferred_personality=Personality.TUTOR,
            preferred_tone=ResponseTone.ENCOURAGING,
            preferred_guidance=GuidanceMode.EXPLORATORY,
        )

        # Verify all fields set correctly
        assert context.user_uid == seed_user_uid("test")
        assert len(context.active_task_uids) == 2
        assert context.task_priorities["task.1"] == 0.9
        assert context.goal_progress["goal.1"] == 0.6
        assert context.habit_streaks["habit.1"] == 30
        assert context.knowledge_mastery["ku.python"] == 0.8
        assert context.life_path_uid == "lp.engineer"
        assert context.learning_level == LearningLevel.ADVANCED

    def test_default_field_types(self):
        """Should initialize all collection fields with correct types"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
        )

        # List fields
        assert isinstance(context.active_task_uids, list)
        assert isinstance(context.active_goal_uids, list)
        assert isinstance(context.active_habit_uids, list)
        assert isinstance(context.upcoming_event_uids, list)

        # Dict fields
        assert isinstance(context.task_priorities, dict)
        assert isinstance(context.knowledge_mastery, dict)
        assert isinstance(context.habit_streaks, dict)
        assert isinstance(context.goal_progress, dict)

        # Set fields
        assert isinstance(context.completed_task_uids, set)
        assert isinstance(context.completed_goal_uids, set)
        assert isinstance(context.mastered_knowledge_uids, set)


class TestCacheValidity:
    """Test cache TTL and validity checks"""

    def test_fresh_context_is_valid(self):
        """Should be valid immediately after creation"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
        )

        assert context.is_cached_valid() is True

    def test_expired_context_is_invalid(self):
        """Should be invalid after TTL expires"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            cache_ttl_seconds=1,  # 1 second TTL
        )

        # Manually set last_refresh to past
        context.last_refresh = datetime.now() - timedelta(seconds=5)

        assert context.is_cached_valid() is False

    def test_custom_ttl(self):
        """Should respect custom TTL settings"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            cache_ttl_seconds=600,  # 10 minutes
        )

        # Set refresh time to 5 minutes ago
        context.last_refresh = datetime.now() - timedelta(minutes=5)

        # Should still be valid (within 10 minute window)
        assert context.is_cached_valid() is True

        # Set refresh time to 11 minutes ago
        context.last_refresh = datetime.now() - timedelta(minutes=11)

        # Should be invalid (outside 10 minute window)
        assert context.is_cached_valid() is False


class TestIntelligenceMethods:
    """Test intelligence and recommendation methods"""

    def test_get_ready_to_learn_reads_the_built_set_in_uid_order(self):
        """get_ready_to_learn() answers the builder's ready_to_learn_uids, sorted."""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            ready_to_learn_uids={"ku.web-dev", "ku.advanced-python"},
        )

        assert context.get_ready_to_learn() == ["ku.advanced-python", "ku.web-dev"]

    def test_unmet_prerequisites_are_the_prerequisites_not_mastered(self):
        """A Ku is blocked while one of its prerequisites is unmastered."""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            ku_prerequisites={
                "ku.advanced-python": {"ku.python"},
                "ku.web-dev": {"ku.python", "ku.html"},
                "ku.python": set(),
            },
            mastered_knowledge_uids={"ku.python"},
        )

        assert context.unmet_prerequisites("ku.web-dev") == {"ku.html"}
        assert context.unmet_prerequisites("ku.advanced-python") == set()
        assert context.unmet_prerequisites("ku.unknown") == set()
        assert context.unmet_prerequisites_by_ku() == {"ku.web-dev": {"ku.html"}}
        assert context.blocked_knowledge_uids == {"ku.web-dev"}

    def test_active_goals_requiring_reads_goal_knowledge_required(self):
        """Only active goals that require the Ku answer, in active-goal order."""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            active_goal_uids=["goal.b", "goal.a"],
            goal_knowledge_required={
                "goal.a": ["ku.python"],
                "goal.b": ["ku.python", "ku.html"],
                "goal_done": ["ku.python"],
            },
        )

        assert context.active_goals_requiring("ku.python") == ["goal.b", "goal.a"]
        assert context.active_goals_requiring("ku.html") == ["goal.b"]

    def test_estimated_minutes_reads_an_in_progress_step_else_the_default(self):
        """A step the user has in progress answers its own minutes; a Ku the default.

        A step that stores no time reads as the model's default, as every read of it does.
        """
        timed = PathStep(uid="ps.test.timed", title="Timed", estimated_time_minutes=25)
        untimed = from_neo4j_node(
            {"uid": "ps.test.untimed", "title": "Untimed", **STAMPS}, PathStep
        )
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            active_path_steps_rich=[
                {"step": timed, "graph_context": {}},
                {"step": untimed, "graph_context": {}},
            ],
        )

        assert context.estimated_minutes("ps.test.timed", 60) == 25
        assert context.estimated_minutes("ps.test.untimed", 60) == 15
        assert context.estimated_minutes("ku.test.atom", 30) == 30

    def test_is_life_aligned_default_threshold(self):
        """Should check alignment against default threshold (0.7)"""
        # High alignment - should pass
        context_aligned = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            life_path_alignment_score=0.8,
        )
        assert context_aligned.is_life_aligned() is True

        # Low alignment - should fail
        context_unaligned = UserContext(
            user_uid=seed_user_uid("test2"),
            username="testuser2",
            life_path_alignment_score=0.5,
        )
        assert context_unaligned.is_life_aligned() is False

    def test_is_life_aligned_custom_threshold(self):
        """Should check alignment against custom threshold"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            life_path_alignment_score=0.6,
        )

        # Fails default threshold (0.7)
        assert context.is_life_aligned() is False

        # Passes custom threshold (0.5)
        assert context.is_life_aligned(threshold=0.5) is True


class TestPropertyCalculations:
    """Test computed properties"""

    def test_mastery_average_empty(self):
        """Should return 0.0 for no knowledge"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            knowledge_mastery={},
        )

        assert context.mastery_average == 0.0

    def test_mastery_average_calculation(self):
        """Should correctly calculate average mastery"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            knowledge_mastery={
                "ku.python": 0.8,
                "ku.testing": 0.6,
                "ku.docker": 0.9,
            },
        )

        # Average of 0.8, 0.6, 0.9 = 0.7666...
        assert context.mastery_average == pytest.approx(0.7667, abs=0.01)

    def test_concepts_needing_review(self):
        """Should identify knowledge in review range (0.4-0.8)"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            knowledge_mastery={
                "ku.mastered": 0.9,  # Above review range
                "ku.needs-review-1": 0.6,  # In review range
                "ku.needs-review-2": 0.5,  # In review range
                "ku.forgotten": 0.2,  # Below review range
            },
        )

        needs_review = context.concepts_needing_review

        assert len(needs_review) == 2
        assert "ku.needs-review-1" in needs_review
        assert "ku.needs-review-2" in needs_review
        assert "ku.mastered" not in needs_review
        assert "ku.forgotten" not in needs_review


class TestCrossDomainRelationships:
    """Test cross-domain awareness and relationships"""

    def test_tasks_by_goal_relationship(self):
        """Should maintain task-goal relationships"""
        context = RichUserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            tasks_by_goal={
                "goal.1": ["task.1", "task.2"],
                "goal.2": ["task.3"],
            },
        )

        assert context.tasks_by_goal is not None
        assert len(context.tasks_by_goal["goal.1"]) == 2
        assert "task.1" in context.tasks_by_goal["goal.1"]
        assert len(context.tasks_by_goal["goal.2"]) == 1

    def test_habits_by_goal_relationship(self):
        """Should maintain habit-goal relationships"""
        context = RichUserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            habits_by_goal={
                "goal.fitness": ["habit.run", "habit.yoga"],
                "goal.learning": ["habit.read"],
            },
        )

        assert context.habits_by_goal is not None
        assert len(context.habits_by_goal["goal.fitness"]) == 2
        assert "habit.run" in context.habits_by_goal["goal.fitness"]

    def test_events_by_habit_relationship(self):
        """Should maintain event-habit relationships"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            events_by_habit={
                "habit.meditation": ["event.1", "event.2", "event.3"],
            },
        )

        assert len(context.events_by_habit["habit.meditation"]) == 3


class TestWorkloadAndCapacity:
    """Test workload tracking and capacity management"""

    def test_workload_score_calculation(self):
        """Should track current workload"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            current_workload_score=0.75,  # 75% capacity
            recommended_daily_tasks=3,
            recommended_daily_events=2,
        )

        assert context.current_workload_score == 0.75
        assert context.recommended_daily_tasks == 3

    def test_capacity_by_domain(self):
        """Should track capacity across domains"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            capacity_by_domain={
                Domain.TECH: 0.8,
                Domain.PERSONAL: 0.5,
                Domain.HEALTH: 0.3,
            },
        )

        assert context.capacity_by_domain[Domain.TECH] == 0.8
        assert context.capacity_by_domain[Domain.PERSONAL] == 0.5

    def test_overwhelmed_state(self):
        """Should track overwhelmed state"""
        context_normal = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            is_overwhelmed=False,
        )
        assert context_normal.is_overwhelmed is False

        context_overwhelmed = UserContext(
            user_uid=seed_user_uid("test2"),
            username="testuser2",
            is_overwhelmed=True,
        )
        assert context_overwhelmed.is_overwhelmed is True


class TestDomainProgress:
    """Test progress and velocity tracking across domains"""

    def test_domain_progress_tracking(self):
        """Should track progress by domain"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            domain_progress={
                Domain.TECH: 0.75,
                Domain.PERSONAL: 0.60,
                Domain.HEALTH: 0.40,
            },
        )

        assert context.domain_progress[Domain.TECH] == 0.75
        assert context.domain_progress[Domain.PERSONAL] == 0.60

    def test_velocity_tracking(self):
        """Should track velocity by domain"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            velocity_by_domain={
                Domain.TECH: 0.05,  # 5% progress per week
                Domain.PERSONAL: 0.03,
            },
        )

        assert context.velocity_by_domain[Domain.TECH] == 0.05

    def test_acceleration_tracking(self):
        """Should track acceleration (velocity change)"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            acceleration_by_domain={
                Domain.TECH: 0.01,  # Velocity increasing
                Domain.PERSONAL: -0.005,  # Velocity decreasing
            },
        )

        assert context.acceleration_by_domain[Domain.TECH] == 0.01
        assert context.acceleration_by_domain[Domain.PERSONAL] == -0.005

    def test_consistency_tracking(self):
        """Should track consistency by domain"""
        context = UserContext(
            user_uid=seed_user_uid("test"),
            username="testuser",
            overall_consistency_score=0.85,
            consistency_by_domain={
                Domain.TECH: 0.9,
                Domain.HEALTH: 0.7,
            },
        )

        assert context.overall_consistency_score == 0.85
        assert context.consistency_by_domain[Domain.TECH] == 0.9


class TestUserContextBuilder:
    """Test UserContextBuilder builds context from real Neo4j data"""

    # This is the fixed version of the test - consolidates all entity creation into ONE session

    @pytest.mark.asyncio
    async def test_context_builder_integration(self, user_service, clean_neo4j):
        """Verify UserContextBuilder correctly populates context from real services."""
        from datetime import time, timedelta

        from core.models.enums import (
            EntityStatus,
            Priority,
            RecurrencePattern,
        )
        from core.models.user.user import User

        # Setup: Create test user directly via Cypher (bypassing UserService serialization bug)
        test_user_uid = seed_user_uid("context_builder_test")
        driver = user_service.context_builder._query_executor.executor.driver

        # Clean up any existing test data from previous runs
        async with driver.session() as session:
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                OPTIONAL MATCH (u)-[r]-()
                DETACH DELETE r, u
                """,
                user_uid=test_user_uid,
            )
            await session.run(
                """
                MATCH (n)
                WHERE n.uid STARTS WITH 'task.builder-'
                   OR n.uid STARTS WITH 'habit.builder-'
                   OR n.uid STARTS WITH 'goal.builder-'
                   OR n.uid STARTS WITH 'event.builder-'
                   OR n.uid STARTS WITH 'ku.builder-'
                DETACH DELETE n
                """
            )

        # Create user directly in Neo4j via Cypher
        async with driver.session() as session:
            await session.run(
                """
                CREATE (u:User {
                    uid: $uid,
                    title: $title,
                    email: $email,
                    display_name: $display_name,
                    created_at: datetime(),
                    updated_at: datetime()
                })
                """,
                uid=test_user_uid,
                title="Context Builder Test User",
                email="test@context.com",
                display_name="Context Builder Test User",
            )

        # Verify user exists in Neo4j
        async with driver.session() as session:
            user_check = await session.run(
                "MATCH (u:User {uid: $user_uid}) RETURN u.uid as uid, u.title as title",
                user_uid=test_user_uid,
            )
            user_record = await user_check.single()
            if not user_record:
                raise ValueError(f"User {test_user_uid} not found in Neo4j!")
            print(f"\n✅ User verified in Neo4j: {user_record['uid']} - {user_record['title']}\n")

        # Create User object for context building (needed by builder.build_user_context())
        test_user = User(
            uid=test_user_uid,
            title="Context Builder Test User",
            email="test@context.com",
        )

        # Create all test entities in a SINGLE session to avoid transaction isolation
        async with driver.session() as session:
            # Tasks (MEGA-QUERY expects status IN ['draft', 'scheduled', 'active', 'blocked'])
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                CREATE (t1:Task {
                    uid: $uid1,
                    title: 'Test Task 1',
                    user_uid: $user_uid,
                    status: $status,
                    priority: $priority,
                    due_date: date($due_date),
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (t2:Task {
                    uid: $uid2,
                    title: 'Test Task 2',
                    user_uid: $user_uid,
                    status: $status,
                    priority: $priority,
                    due_date: date($today),
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (u)-[:OWNS]->(t1)
                CREATE (u)-[:OWNS]->(t2)
                """,
                uid1="task.builder-1",
                uid2="task.builder-2",
                user_uid=test_user_uid,
                status="active",
                priority=Priority.HIGH.value,
                due_date=(today_in(current_zone()) + timedelta(days=5)).isoformat(),
                today=today_in(current_zone()).isoformat(),
            )

            # Habit
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                CREATE (h:Habit {
                    uid: $uid,
                    title: 'Test Habit',
                    user_uid: $user_uid,
                    status: $status,
                    recurrence_pattern: $frequency,
                    current_streak: $streak,
                    created_at: datetime() - duration({days: 60}),
                    updated_at: datetime()
                })
                CREATE (u)-[:OWNS]->(h)
                """,
                uid="habit.builder-1",
                user_uid=test_user_uid,
                status="active",
                frequency=RecurrencePattern.DAILY.value,
                streak=15,
            )
            # Its streak, as completion records: the last 15 days at noon in the
            # current zone, on the stored clock — 15 of the window's 30 days.
            zone = current_zone()
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                UNWIND $stamps AS stamp
                CREATE (hc:HabitCompletion {uid: 'hc.builder.' + left(stamp, 10), habit_uid: $habit_uid,
                                            user_uid: $user_uid, completed_at: stamp,
                                            created_at: stamp, updated_at: stamp})
                CREATE (u)-[:OWNS]->(hc)
                """,
                user_uid=test_user_uid,
                habit_uid="habit.builder-1",
                stamps=[
                    as_stored_clock(
                        local_day_bounds(today_in(zone) - timedelta(days=n), zone)[0]
                        + timedelta(hours=12)
                    ).isoformat()
                    for n in range(15)
                ],
            )

            # Goal
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                CREATE (g:Goal {
                    uid: $uid,
                    title: 'Test Goal',
                    user_uid: $user_uid,
                    status: $status,
                    progress_percentage: $progress_percentage,
                    target_date: date($target_date),
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (u)-[:OWNS]->(g)
                """,
                uid="goal.builder-1",
                user_uid=test_user_uid,
                status=EntityStatus.ACTIVE.value,
                progress_percentage=60.0,
                target_date=(today_in(current_zone()) + timedelta(days=30)).isoformat(),
            )

            # Event
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                CREATE (e:Event {
                    uid: $uid,
                    title: 'Test Event',
                    user_uid: $user_uid,
                    status: $status,
                    event_date: date($event_date),
                    start_time: time($start_time),
                    end_time: time($end_time),
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (u)-[:OWNS]->(e)
                """,
                uid="event.builder-1",
                user_uid=test_user_uid,
                status=EntityStatus.SCHEDULED.value,
                event_date=(today_in(current_zone()) + timedelta(days=2)).isoformat(),
                start_time=time(14, 0).isoformat(),
                end_time=time(15, 0).isoformat(),
            )

            # Knowledge
            await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                CREATE (k:Entity:Ku {
                    entity_type: 'ku',
                    uid: $uid,
                    title: 'Test Knowledge',
                    description: 'Test content',
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (u)-[:MASTERED {mastery_score: $score}]->(k)
                """,
                uid="ku.builder-1",
                user_uid=test_user_uid,
                score=0.9,
            )

        # Verify entities exist before calling builder (debug query)
        async with driver.session() as session:
            verify_result = await session.run(
                """
                MATCH (u:User {uid: $user_uid})
                OPTIONAL MATCH (u)-[:OWNS]->(t:Task)
                OPTIONAL MATCH (u)-[:OWNS]->(h:Habit)
                OPTIONAL MATCH (u)-[:OWNS]->(g:Goal)
                OPTIONAL MATCH (u)-[:OWNS]->(e:Event)
                OPTIONAL MATCH (u)-[:MASTERED]->(k:Entity)
                RETURN
                    count(DISTINCT t) as task_count,
                    count(DISTINCT h) as habit_count,
                    count(DISTINCT g) as goal_count,
                    count(DISTINCT e) as event_count,
                    count(DISTINCT k) as knowledge_count
                """,
                user_uid=test_user_uid,
            )
            verify_record = await verify_result.single()
            print("\n=== Entity Verification ===")
            print(f"Tasks: {verify_record['task_count']}")
            print(f"Habits: {verify_record['habit_count']}")
            print(f"Goals: {verify_record['goal_count']}")
            print(f"Events: {verify_record['event_count']}")
            print(f"Knowledge: {verify_record['knowledge_count']}")
            print("==========================\n")

        # Test: Build context using UserContextBuilder
        builder = user_service.context_builder
        context_result = await builder.build_user_context(test_user_uid, test_user)

        # Verify result is ok and unwrap
        assert context_result.is_ok, f"Failed to build context: {context_result.error}"
        context = context_result.value

        # Verify context is populated with real UIDs from Neo4j
        assert context.user_uid == test_user_uid
        assert context.username == "Context Builder Test User"
        assert context.email == "test@context.com"

        # Verify task data
        assert len(context.active_task_uids) == 2
        assert "task.builder-1" in context.active_task_uids
        assert "task.builder-2" in context.active_task_uids
        assert "task.builder-2" in context.today_task_uids  # Due today

        # Verify habit data
        assert len(context.active_habit_uids) == 1
        assert "habit.builder-1" in context.active_habit_uids
        assert context.habit_streaks["habit.builder-1"] == 15
        assert context.habit_completion_rates["habit.builder-1"] == 0.5  # 15 of 30 days

        # Verify goal data
        assert len(context.active_goal_uids) == 1
        assert "goal.builder-1" in context.active_goal_uids
        assert context.goal_progress["goal.builder-1"] == 0.6

        # Verify event data
        assert len(context.upcoming_event_uids) == 1
        assert "event.builder-1" in context.upcoming_event_uids

        # Verify knowledge data
        assert len(context.mastered_knowledge_uids) == 1
        assert "ku.builder-1" in context.mastered_knowledge_uids
        assert context.knowledge_mastery["ku.builder-1"] == 0.9

    @pytest.mark.asyncio
    async def test_context_builder_empty_user(self, user_service, clean_neo4j):
        """
        Verify builder handles user with no domain entities gracefully.
        """
        # Create user with no tasks/habits/goals
        user_result = await user_service.create_user(
            username="empty_context",
            email="empty@test.com",
            display_name="Empty User",
        )
        assert user_result.is_ok
        test_user = user_result.value
        test_user_uid = test_user.uid

        # Build context for user with no entities
        builder = user_service.context_builder
        context_result = await builder.build_user_context(test_user_uid, test_user)

        # Verify result is ok and unwrap
        assert context_result.is_ok, f"Failed to build context: {context_result.error}"
        context = context_result.value

        # Verify context has empty collections (not errors)
        assert context.user_uid == test_user_uid
        assert context.active_task_uids == []
        assert context.active_goal_uids == []
        assert context.active_habit_uids == []
        assert context.upcoming_event_uids == []
        assert context.mastered_knowledge_uids == set()
        assert context.knowledge_mastery == {}
        assert context.current_workload_score == 0.0  # No workload


class TestEntitiesRichField:
    """entities_rich field: populated by build_rich / build_rich_user_context."""

    def test_entities_rich_defaults_to_empty_dict(self):
        """UserContext.entities_rich is an empty dict by default."""
        context = UserContext(user_uid=seed_user_uid("test"), username="testuser")
        assert context.entities_rich == {}

    @pytest.mark.asyncio
    async def test_build_rich_user_context_entities_rich_is_dict(self, user_service, clean_neo4j):
        """build_rich_user_context() → entities_rich is a dict."""
        from core.models.user.user import User

        user_uid = seed_user_uid("ar_no_period")
        driver = user_service.context_builder._query_executor.executor.driver
        async with driver.session() as session:
            await session.run(
                "CREATE (u:User {uid: $uid, title: 'AR No Period', "
                "email: 'ar_no_period@test.com', created_at: datetime(), updated_at: datetime()})",
                uid=user_uid,
            )

        test_user = User(uid=user_uid, title="AR No Period", email="ar_no_period@test.com")
        builder = user_service.context_builder
        result = await builder.build_rich_user_context(user_uid, test_user)

        assert result.is_ok, f"build_rich_user_context failed: {result.error}"
        assert isinstance(result.value.entities_rich, dict)

    @pytest.mark.asyncio
    async def test_build_rich_with_window_populates_entities_rich(self, user_service, clean_neo4j):
        """build_rich_user_context(window='7d') → entities_rich has correct structure."""
        from datetime import timedelta

        from core.models.user.user import User

        user_uid = seed_user_uid("ar_with_period")
        driver = user_service.context_builder._query_executor.executor.driver

        async with driver.session() as session:
            await session.run(
                """
                CREATE (u:User {uid: $uid, title: 'AR With Period',
                    email: 'ar_with_period@test.com',
                    created_at: datetime(), updated_at: datetime()})
                WITH u
                CREATE (t:Task {
                    uid: $task_uid,
                    title: 'Recent Task',
                    user_uid: $uid,
                    status: 'completed',
                    priority: 'high',
                    due_date: date($due_date),
                    created_at: datetime(),
                    updated_at: datetime()
                })
                CREATE (u)-[:OWNS]->(t)
                """,
                uid=user_uid,
                task_uid="task.ar-recent-1",
                due_date=(today_in(current_zone()) + timedelta(days=1)).isoformat(),
            )

        test_user = User(uid=user_uid, title="AR With Period", email="ar_with_period@test.com")
        builder = user_service.context_builder
        result = await builder.build_rich_user_context(user_uid, test_user, window="7d")

        assert result.is_ok, f"build_rich_user_context failed: {result.error}"
        ctx = result.value

        # entities_rich has the expected domain keys
        assert "tasks" in ctx.entities_rich
        assert "goals" in ctx.entities_rich
        assert "habits" in ctx.entities_rich
        assert "events" in ctx.entities_rich
        assert "choices" in ctx.entities_rich
        assert "principles" in ctx.entities_rich

        # The recently-updated task appears in the window
        tasks = ctx.entities_rich["tasks"]
        assert len(tasks) == 1
        item = tasks[0]
        assert "entity" in item
        assert "graph_context" in item
        assert item["entity"].uid == "task.ar-recent-1"
        assert item["entity"].title == "Recent Task"
        assert item["entity"].status is EntityStatus.COMPLETED
