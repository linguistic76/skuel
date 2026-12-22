"""Real-Neo4j round-trip for the edges Goal and Habit creation now writes.

Sibling of ``test_choice_knowledge_edge_roundtrip.py``. The unit suite
(``tests/unit/test_goal_habit_create_edges.py``) stubs the backend, so it proves
the service ASKS for the right edges with the right properties. It cannot prove
the edge is real, correctly oriented, or visible to the readers that were empty
— and "the writer is wired" was never the interesting half of this bug.

What was broken
---------------
Goals  ``parent_goal_uid`` set the ``Goal.fulfills_goal_uid`` node property and
       nothing else. Every hierarchy reader traverses the EDGE instead, so
       ``get_subgoals`` (``GET /api/goals/children``) returned nothing for a goal
       the create form had just given a parent. The reader is exercised here
       directly, not simulated with a hand-written MATCH.

       Goals' own three link lists (required knowledge / guiding principles /
       supporting habits) were dropped the same way.

Habits The four link lists (knowledge / principles / goals / prerequisite habits)
       were dropped entirely. All four name relationships HABITS_CONFIG declares
       and live code reads.

Direction matters and is asserted. All four Habit specs are declared ``outgoing``
from the habit, and the goal hierarchy is ``(parent)-[:HAS_SUBGOAL]->(child)``
with the inverse ``SUBGOAL_OF`` written alongside — but Goals' ``supporting_habits``
is declared INCOMING, so the habit is the source there. An edge written backwards
persists perfectly and reads back empty, which is the failure mode a
direction-blind assertion would miss.

Ownership is asserted here rather than only in the unit suite because the rule is
about DATA the stub cannot model. Every link endpoint is request input, so a
cross-user UID must be refused — and ownership is spelled three ways
(``user_uid`` on UserOwnedEntity, ``owner_uid`` on Exercise and Group, and the
``OWNS`` edge). Reading one spelling makes another user's PERSONAL exercise look
like shared content. The counterpart control matters just as much: a Ku carries
none of the three and MUST stay linkable, so "owned by nobody" has to mean
allowed, not refused.
"""

import pytest
import pytest_asyncio

from adapters.infrastructure.event_bus import InMemoryEventBus
from adapters.persistence.neo4j.backends.activity_backends import GoalsBackend
from core.models.enums import Domain, MeasurementType, Priority, RecurrencePattern
from core.models.goal.goal import Goal
from core.models.goal.goal_request import GoalCreateRequest
from core.models.habit.habit_request import HabitCreateRequest
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import GOALS_CONFIG
from core.services.goals.goals_core_service import GoalsCoreService
from core.services.habits.habits_core_service import HabitsCoreService
from core.services.relationships.unified_relationship_service import UnifiedRelationshipService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_owner, seed_user_uid

VICTIM = seed_user_uid("test_victim")
OWNER = seed_user_uid("test_create_edges")  # owns every minimal activity node


@pytest_asyncio.fixture
async def event_bus():
    return InMemoryEventBus(capture_history=True)


@pytest_asyncio.fixture
async def goals_service(neo4j_driver, clean_neo4j, event_bus):
    # Multi-label (:Goal:Entity) to match production — the relationship registry keys
    # its edge validation off the domain label.
    backend = build_production_backends(neo4j_driver)["goals_backend"]
    return GoalsCoreService(backend=backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def habits_service(neo4j_driver, clean_neo4j, event_bus):
    backend = build_production_backends(neo4j_driver)["habits_backend"]
    return HabitsCoreService(backend=backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def test_user_uid(neo4j_driver, clean_neo4j):
    uid = seed_user_uid("test_create_edges")
    async with neo4j_driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid ON CREATE SET u.created_at = datetime()",
            uid=uid,
        )
    return uid


def goal_request(**overrides):
    defaults = {
        "title": "Parent goal",
        "description": "Umbrella goal for the quarter",
        "domain": Domain.TECH,
        "priority": Priority.HIGH,
        "measurement_type": MeasurementType.NUMERIC,
        "target_value": 100.0,
    }
    defaults.update(overrides)
    return GoalCreateRequest(**defaults)


async def _create_node(neo4j_driver, uid: str, labels: str, entity_type: str, title: str) -> None:
    """Persist a minimal target node so the batch's registry validation passes."""
    async with neo4j_driver.session() as session:
        await session.run(
            f"MERGE (n:{labels} {{uid: $uid}}) "
            "ON CREATE SET n.entity_type = $entity_type, n.title = $title, n.user_uid = $owner, "
            "n.created_at = datetime(), n.updated_at = datetime()",
            uid=uid,
            entity_type=entity_type,
            title=title,
            owner=seed_owner(labels, OWNER),
        )


@pytest.mark.asyncio
class TestGoalHierarchyEdgeRoundTrip:
    """The HAS_SUBGOAL edge must be real and visible to the hierarchy readers."""

    async def test_subgoal_is_visible_to_the_children_reader(
        self, goals_service, test_user_uid
    ) -> None:
        """``get_subgoals`` — what ``GET /api/goals/children`` calls — must find it.

        This is the assertion the whole change exists for: before it, the property
        was set and this read returned an empty list.
        """
        parent = await goals_service.create_goal(goal_request(), test_user_uid)
        assert parent.is_ok, f"parent create failed: {parent.error}"

        child = await goals_service.create_goal(
            goal_request(title="Subgoal", parent_goal_uid=parent.value.uid), test_user_uid
        )
        assert child.is_ok, f"subgoal create failed: {child.error}"

        children = await goals_service.get_subentities(parent.value.uid)
        assert children.is_ok, f"get_subgoals failed: {children.error}"
        assert [g.uid for g in children.value] == [child.value.uid], (
            "the parent's children read is empty — the subgoal reached the graph as a "
            "node property with no HAS_SUBGOAL edge behind it"
        )

    async def test_parent_reader_resolves_the_other_way(self, goals_service, test_user_uid) -> None:
        """``get_parent_goal`` traverses the INVERSE edge, written in the same MERGE.

        Asserting only the forward direction would pass against a create that wrote
        HAS_SUBGOAL and skipped SUBGOAL_OF, leaving ``/api/goals/parent`` broken.
        """
        parent = await goals_service.create_goal(goal_request(), test_user_uid)
        child = await goals_service.create_goal(
            goal_request(title="Subgoal", parent_goal_uid=parent.value.uid), test_user_uid
        )

        found = await goals_service.get_parent_entity(child.value.uid)
        assert found.is_ok, f"get_parent_goal failed: {found.error}"
        assert found.value is not None, "the subgoal has no parent via SUBGOAL_OF"
        assert found.value.uid == parent.value.uid

    async def test_progress_weight_persists_on_the_edge(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """``progress_weight`` is an EDGE property — it must be readable off the edge.

        Read with an explicit MATCH because no goal reader consumes it yet (Tasks'
        ``calculate_parent_progress`` is the only weighted-progress query today).
        That is exactly why it needs pinning: nothing else would notice it vanishing.
        """
        parent = await goals_service.create_goal(goal_request(), test_user_uid)
        child = await goals_service.create_goal(
            goal_request(
                title="Quarter-weight subgoal",
                parent_goal_uid=parent.value.uid,
                progress_weight=0.25,
            ),
            test_user_uid,
        )
        assert child.is_ok, f"subgoal create failed: {child.error}"

        async with neo4j_driver.session() as session:
            result = await session.run(
                "MATCH (p {uid: $parent})-[r:HAS_SUBGOAL]->(c {uid: $child}) "
                "RETURN r.progress_weight AS weight",
                parent=parent.value.uid,
                child=child.value.uid,
            )
            row = await result.single()

        assert row is not None, "no HAS_SUBGOAL edge between the two goals"
        assert row["weight"] == 0.25

    async def test_another_users_goal_cannot_become_a_parent(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """A cross-user HAS_SUBGOAL edge must never reach the graph.

        ``parent_goal_uid`` is request input and the hierarchy backend matches on UID
        and label alone. The victim's context rebuild starts from the goals they OWN
        and traverses HAS_SUBGOAL without filtering the child's owner, so this edge
        would inject the attacker's goal into the victim's cached context.
        ``POST /api/goals/add-child`` — the pre-existing door onto the same write —
        already verifies both endpoints. (Codex, #965.)
        """
        async with neo4j_driver.session() as session:
            await session.run(
                "MERGE (u:User {uid: $victim}) ON CREATE SET u.title = $victim ON CREATE SET u.created_at = datetime()",
                victim=VICTIM,
            )
        victim = await goals_service.create_goal(
            goal_request(title="Victim's private goal"), VICTIM
        )
        assert victim.is_ok, f"victim goal create failed: {victim.error}"

        attacker = await goals_service.create_goal(
            goal_request(title="Attacker's goal", parent_goal_uid=victim.value.uid),
            test_user_uid,
        )
        assert attacker.is_ok, "the attacker's own goal is legitimate and is created"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (p {uid: $parent})-[r:HAS_SUBGOAL]->(c {uid: $child}) "
                    "RETURN count(r) AS n",
                    parent=victim.value.uid,
                    child=attacker.value.uid,
                )
            ).single()

        assert row["n"] == 0, (
            "a cross-user HAS_SUBGOAL edge was written — the attacker's goal is now "
            "reachable from the victim's owned goal"
        )

        children = await goals_service.get_subentities(victim.value.uid)
        assert children.is_ok
        assert children.value == [], "the victim's children read exposes the attacker's goal"

    async def test_link_lists_round_trip_in_the_registry_direction(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """The three link lists persist — with SUPPORTS_GOAL pointing INTO the goal.

        Direction is the whole risk here: GOALS_CONFIG declares ``supporting_habits``
        incoming, so the habit is the source. An edge written the other way persists
        perfectly and is invisible to every tier read. (Codex, #965.)
        """
        await _create_node(neo4j_driver, "ku.goal-link-abc", "Entity:Ku", "ku", "Systems")
        async with neo4j_driver.session() as session:
            await session.run(
                "MERGE (p:Entity:Principle {uid: 'principle.goal-link-abc'}) ON CREATE SET p.created_at = datetime(), p.updated_at = datetime() "
                "ON CREATE SET p.entity_type = 'principle', p.title = 'Consistency', "
                "p.user_uid = $user "
                "MERGE (h:Entity:Habit {uid: 'habit.goal-link-abc'}) ON CREATE SET h.created_at = datetime(), h.updated_at = datetime() "
                "ON CREATE SET h.entity_type = 'habit', h.title = 'Daily review', "
                "h.user_uid = $user",
                user=test_user_uid,
            )

        goal = await goals_service.create_goal(
            goal_request(
                title="Linked goal",
                required_knowledge_uids=["ku.goal-link-abc"],
                supporting_principle_uids=["principle.goal-link-abc"],
                supporting_habit_uids=["habit.goal-link-abc"],
            ),
            test_user_uid,
        )
        assert goal.is_ok, f"create_goal failed: {goal.error}"

        knowledge = await goals_service.backend.get_relationships(
            goal.value.uid, rel_type=RelationshipName.REQUIRES_KNOWLEDGE, direction="outgoing"
        )
        assert knowledge.is_ok, f"REQUIRES_KNOWLEDGE read failed: {knowledge.error}"
        assert [r["target_uid"] for r in knowledge.value] == ["ku.goal-link-abc"]

        # SUPPORTS_GOAL is INCOMING, from the habit and from the principle: one edge
        # type, two kinds of source. Every edge touching the goal, by source kind.
        async with neo4j_driver.session() as session:
            result = await session.run(
                "MATCH (g:Goal {uid: $uid})-[r]-(other) "
                "WHERE NOT other:User "
                "RETURN type(r) AS rel, startNode(r).uid AS source, endNode(r).uid AS target, "
                "[l IN labels(other) WHERE l <> 'Entity'] AS kinds",
                uid=goal.value.uid,
            )
            edges = sorted(
                [(row["rel"], row["source"], row["target"], row["kinds"]) async for row in result]
            )
        assert edges == sorted(
            [
                ("REQUIRES_KNOWLEDGE", goal.value.uid, "ku.goal-link-abc", ["Ku"]),
                ("SUPPORTS_GOAL", "habit.goal-link-abc", goal.value.uid, ["Habit"]),
                ("SUPPORTS_GOAL", "principle.goal-link-abc", goal.value.uid, ["Principle"]),
            ]
        ), (
            "the link lists did not produce (habit)-[:SUPPORTS_GOAL]->(goal) and "
            f"(principle)-[:SUPPORTS_GOAL]->(goal): {edges}"
        )

        # Each reader returns its own kind: no habit view carries the principle.
        relationships = UnifiedRelationshipService[GoalsBackend, Goal](
            backend=goals_service.backend, config=GOALS_CONFIG, graph_intel=None
        )
        for key in ("supporting_habits", "essential_habits", "critical_habits", "optional_habits"):
            habits = await relationships.get_related_uids(key, goal.value.uid)
            assert habits.is_ok, f"{key} read failed: {habits.error}"
            assert "principle.goal-link-abc" not in habits.value, key
        supporting_habits = await relationships.get_related_uids(
            "supporting_habits", goal.value.uid
        )
        assert supporting_habits.value == ["habit.goal-link-abc"]
        principles = await relationships.get_related_uids("supporting_principles", goal.value.uid)
        assert principles.is_ok, f"supporting_principles read failed: {principles.error}"
        assert principles.value == ["principle.goal-link-abc"]

    @pytest.mark.parametrize(
        ("uid", "ownership_clause", "owns_edge"),
        [
            pytest.param(
                "exercise.owner-prop",
                "e.owner_uid = $victim",
                False,
                id="owner_uid-property",
                marks=pytest.mark.stores_undeclared_key(
                    "an exercise owned by the owner_uid spelling the owner read still reads"
                ),
            ),
            pytest.param(
                "exercise.owns-edge", "e.title = 'Private drill'", True, id="OWNS-edge-only"
            ),
        ],
    )
    async def test_another_users_exercise_is_not_mistaken_for_shared(
        self, goals_service, neo4j_driver, test_user_uid, uid, ownership_clause, owns_edge
    ) -> None:
        """Ownership is spelled three ways; reading only ``user_uid`` leaks the other two.

        ``Exercise`` is ``Curriculum``, NOT ``UserOwnedEntity``: an exercise a user owns —
        a shape no door writes (ADR-091), which the owner read still reads — carries
        ``owner_uid`` or an ``OWNS`` edge, no ``user_uid``. A guard that treats "no
        user_uid" as "shared content" would link another user's private exercise, and
        REQUIRES_KNOWLEDGE accepts any ``:Entity`` target, so the goal context query would
        hand back its uid and title.

        Both spellings are exercised because either alone would let the other through.
        """
        async with neo4j_driver.session() as session:
            await session.run(
                "MERGE (u:User {uid: $victim}) ON CREATE SET u.title = $victim ON CREATE SET u.created_at = datetime()",
                victim=VICTIM,
            )
            await session.run(
                f"MERGE (e:Entity:Exercise {{uid: $uid}}) ON CREATE SET e.created_at = datetime(), e.updated_at = datetime() "
                f"ON CREATE SET e.entity_type = 'exercise', e.title = 'Private drill', "
                f"{ownership_clause}",
                uid=uid,
                victim=VICTIM,
            )
            if owns_edge:
                await session.run(
                    "MATCH (u:User {uid: $victim}), (e {uid: $uid}) MERGE (u)-[:OWNS]->(e)",
                    uid=uid,
                    victim=VICTIM,
                )

        goal = await goals_service.create_goal(
            goal_request(title="Goal citing a private exercise", required_knowledge_uids=[uid]),
            test_user_uid,
        )
        assert goal.is_ok, "the caller's own goal is legitimate and is created"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (g {uid: $goal})-[r:REQUIRES_KNOWLEDGE]->(e {uid: $target}) "
                    "RETURN count(r) AS n",
                    goal=goal.value.uid,
                    target=uid,
                )
            ).single()

        assert row["n"] == 0, (
            "another user's private exercise was linked — its ownership is not spelled "
            "user_uid, so an absent entry was read as 'shared content'"
        )

    async def test_a_same_user_non_habit_cannot_support_the_goal(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """``supporting_habit_uids`` holding the caller's own GOAL must write nothing.

        Ownership cannot catch this — the node is the caller's. Nor can the registry:
        the supplied UID becomes the edge SOURCE, and the batch validator keys its
        target-label rule off the source's own config, which permits SUPPORTS_GOAL from
        a Goal. The edge would then be read back under ``supporting_habits`` as if it
        were a habit. (Codex, #965.)
        """
        other = await goals_service.create_goal(goal_request(title="Not a habit"), test_user_uid)
        assert other.is_ok

        goal = await goals_service.create_goal(
            goal_request(
                title="Goal with a bogus supporter", supporting_habit_uids=[other.value.uid]
            ),
            test_user_uid,
        )
        assert goal.is_ok, "the caller's own goal is legitimate and is created"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH ()-[r:SUPPORTS_GOAL]->(g {uid: $goal}) RETURN count(r) AS n",
                    goal=goal.value.uid,
                )
            ).single()

        assert row["n"] == 0, (
            "a non-Habit node was linked as a supporting habit — it would be reported "
            "under supporting_habits and corrupt planning and progress context"
        )

    async def test_a_dangling_uid_does_not_lose_the_valid_links(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """One stale UID must not take the request's valid links down with it.

        ``create_relationships_batch`` validates ALL before creating ANY, and this
        create logs its failure rather than propagating it — so a single nonexistent
        UID would silently discard every other link while the create still returned
        success. Not an attack: a deleted Ku still named in a form does this.
        Asserted at the graph, since the return value cannot show it. (Codex, #965.)
        """
        await _create_node(neo4j_driver, "ku.still-here", "Entity:Ku", "ku", "Systems")

        goal = await goals_service.create_goal(
            goal_request(
                title="Goal with one stale link",
                required_knowledge_uids=["ku.deleted-long-ago", "ku.still-here"],
            ),
            test_user_uid,
        )
        assert goal.is_ok, f"create_goal failed: {goal.error}"

        async with neo4j_driver.session() as session:
            rows = await (
                await session.run(
                    "MATCH (g {uid: $goal})-[:REQUIRES_KNOWLEDGE]->(k) RETURN k.uid AS uid",
                    goal=goal.value.uid,
                )
            ).values()

        assert [row[0] for row in rows] == ["ku.still-here"], (
            "the live knowledge link was lost — a dangling UID in an all-or-nothing "
            f"batch discards every valid link alongside it. Got: {rows}"
        )

    async def test_parentless_goal_gets_no_hierarchy_edge(
        self, goals_service, neo4j_driver, test_user_uid
    ) -> None:
        """Positive control against a create that links unconditionally."""
        goal = await goals_service.create_goal(goal_request(title="Standalone"), test_user_uid)
        assert goal.is_ok, f"create failed: {goal.error}"

        async with neo4j_driver.session() as session:
            result = await session.run(
                "MATCH (g {uid: $uid})-[r:HAS_SUBGOAL|SUBGOAL_OF]-() RETURN count(r) AS n",
                uid=goal.value.uid,
            )
            row = await result.single()

        assert row["n"] == 0, "a goal with no parent still acquired a hierarchy edge"


@pytest.mark.asyncio
class TestHabitLinkEdgeRoundTrip:
    """The four link lists must persist as real, correctly-oriented edges."""

    async def test_all_four_link_lists_round_trip(
        self, habits_service, neo4j_driver, test_user_uid
    ) -> None:
        """RED before the fix: every one of these lists was silently discarded."""
        await _create_node(neo4j_driver, "ku.habit-link-abc", "Entity:Ku", "ku", "Deep Work")
        await _create_node(
            neo4j_driver, "principle.habit-link-abc", "Entity:Principle", "principle", "Focus"
        )
        await _create_node(neo4j_driver, "goal.habit-link-abc", "Entity:Goal", "goal", "Ship it")
        await _create_node(neo4j_driver, "habit.prereq-abc", "Entity:Habit", "habit", "Wake at six")

        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Morning deep work",
                description="Ninety minutes before email",
                recurrence_pattern=RecurrencePattern.DAILY,
                target_days_per_week=7,
                linked_knowledge_uids=["ku.habit-link-abc"],
                linked_principle_uids=["principle.habit-link-abc"],
                linked_goal_uids=["goal.habit-link-abc"],
                prerequisite_habit_uids=["habit.prereq-abc"],
            ),
            test_user_uid,
        )
        assert result.is_ok, f"create_habit failed: {result.error}"
        habit = result.value

        for relationship, target in (
            (RelationshipName.REINFORCES_KNOWLEDGE, "ku.habit-link-abc"),
            (RelationshipName.EMBODIES_PRINCIPLE, "principle.habit-link-abc"),
            (RelationshipName.SUPPORTS_GOAL, "goal.habit-link-abc"),
            (RelationshipName.REQUIRES_PREREQUISITE_HABIT, "habit.prereq-abc"),
        ):
            # direction="outgoing" is the assertion, not a filter: every one of the
            # four specs is declared outgoing from the habit, so an edge written
            # backwards would persist and read back empty here.
            edges = await habits_service.backend.get_relationships(
                habit.uid, rel_type=relationship, direction="outgoing"
            )
            assert edges.is_ok, f"{relationship.value} read failed: {edges.error}"
            assert [r["target_uid"] for r in edges.value] == [target], (
                f"{relationship.value} did not round-trip to {target}: {edges.value}"
            )

    async def test_supports_goal_carries_the_essentiality_tier(
        self, habits_service, neo4j_driver, test_user_uid
    ) -> None:
        """GOALS_CONFIG resolves the habit tiers by filtering SUPPORTS_GOAL on this property.

        An unstamped edge is not merely untidy — it disappears from every filtered
        tier read. Pinned against the value ``link_goal_to_habit`` writes by default.
        """
        await _create_node(neo4j_driver, "goal.essentiality-abc", "Entity:Goal", "goal", "Ship")

        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Weekly review",
                recurrence_pattern=RecurrencePattern.WEEKLY,
                target_days_per_week=1,
                linked_goal_uids=["goal.essentiality-abc"],
            ),
            test_user_uid,
        )
        assert result.is_ok, f"create_habit failed: {result.error}"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (h {uid: $habit})-[r:SUPPORTS_GOAL]->(g {uid: $goal}) "
                    "RETURN r.essentiality AS essentiality, r.weight AS weight",
                    habit=result.value.uid,
                    goal="goal.essentiality-abc",
                )
            ).single()

        assert row is not None, "no SUPPORTS_GOAL edge was written"
        assert row["essentiality"] == "supporting"
        assert row["weight"] == 1.0

    async def test_prerequisite_edge_reaches_the_rich_user_context(
        self, habits_service, user_service, neo4j_driver, test_user_uid
    ) -> None:
        """The canonical prerequisite edge must be visible to the context rebuild.

        The MEGA-QUERY collected prerequisites only through the incoming
        ``ENABLES_HABIT|PREREQUISITE_FOR`` pair, while ``REQUIRES_PREREQUISITE_HABIT``
        (outgoing) is what HABITS_CONFIG declares canonical, what PrerequisiteChecker
        reads, and what ``path_aware_types`` already documents this field as carrying.
        Nothing wrote that edge until habit creation did, so the omission was free —
        and it is the reader `HabitCreated` drives. (Codex, #965.)
        """
        from core.models.user.user import User

        await _create_node(
            neo4j_driver, "habit.ctx-prereq-abc", "Entity:Habit", "habit", "Wake at six"
        )

        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Morning run",
                recurrence_pattern=RecurrencePattern.DAILY,
                target_days_per_week=7,
                prerequisite_habit_uids=["habit.ctx-prereq-abc"],
            ),
            test_user_uid,
        )
        assert result.is_ok, f"create_habit failed: {result.error}"

        async with neo4j_driver.session() as session:
            await session.run(
                "MATCH (u:User {uid: $user}), (h {uid: $habit}) MERGE (u)-[:OWNS]->(h)",
                user=test_user_uid,
                habit=result.value.uid,
            )

        context = await user_service.context_builder.build_rich_user_context(
            test_user_uid, User(uid=test_user_uid, title="Edge tester")
        )
        assert context.is_ok, f"build_rich_user_context failed: {context.error}"

        habit_entry = next(
            (
                entry
                for entry in context.value.entities_rich.get("habits", [])
                if entry["entity"].uid == result.value.uid
            ),
            None,
        )
        assert habit_entry is not None, "the newly created habit is absent from entities_rich"
        prereq_uids = [p["uid"] for p in habit_entry["graph_context"]["prerequisites"]]
        assert "habit.ctx-prereq-abc" in prereq_uids, (
            "REQUIRES_PREREQUISITE_HABIT is invisible to the rich context — the rebuild "
            f"HabitCreated triggers would cache empty prerequisites. Got: {prereq_uids}"
        )

    async def test_another_users_entities_cannot_be_linked(
        self, habits_service, neo4j_driver, test_user_uid
    ) -> None:
        """Cross-user link targets must be refused, while the shared Ku still links.

        Both halves matter. The refusal is the security property; the shared Ku is the
        reason the rule is written against the DATA (does this target carry a
        ``user_uid`` at all?) rather than a hand-listed set of user-owned types — Kus
        carry none, and a blunt "every target must be mine" rule would break the most
        common link of the four. (Codex, #965.)
        """
        # Victim-owned goal and principle; a shared Ku with no user_uid at all.
        async with neo4j_driver.session() as session:
            await session.run(
                "MERGE (g:Entity:Goal {uid: 'goal.victim-owned'}) ON CREATE SET g.created_at = datetime(), g.updated_at = datetime() "
                "ON CREATE SET g.entity_type = 'goal', g.title = 'Victim goal', "
                "g.user_uid = $victim "
                "MERGE (p:Entity:Principle {uid: 'principle.victim-owned'}) ON CREATE SET p.created_at = datetime(), p.updated_at = datetime() "
                "ON CREATE SET p.entity_type = 'principle', p.title = 'Victim principle', "
                "p.user_uid = $victim",
                victim=VICTIM,
            )
        await _create_node(neo4j_driver, "ku.shared-link", "Entity:Ku", "ku", "Deep Work")

        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Mixed links",
                recurrence_pattern=RecurrencePattern.DAILY,
                target_days_per_week=7,
                linked_goal_uids=["goal.victim-owned"],
                linked_principle_uids=["principle.victim-owned"],
                linked_knowledge_uids=["ku.shared-link"],
            ),
            test_user_uid,
        )
        assert result.is_ok, "the caller's own habit is legitimate and is created"

        for relationship in (
            RelationshipName.SUPPORTS_GOAL,
            RelationshipName.EMBODIES_PRINCIPLE,
        ):
            edges = await habits_service.backend.get_relationships(
                result.value.uid, rel_type=relationship, direction="outgoing"
            )
            assert edges.is_ok
            assert edges.value == [], (
                f"a cross-user {relationship.value} edge reached the graph: {edges.value}"
            )

        knowledge = await habits_service.backend.get_relationships(
            result.value.uid,
            rel_type=RelationshipName.REINFORCES_KNOWLEDGE,
            direction="outgoing",
        )
        assert knowledge.is_ok
        assert [r["target_uid"] for r in knowledge.value] == ["ku.shared-link"], (
            "the shared Ku was refused — the ownership rule must let unowned content "
            "through, or it breaks the most common habit link"
        )

    async def test_a_non_habit_prerequisite_is_rejected(
        self, habits_service, neo4j_driver, test_user_uid
    ) -> None:
        """``prerequisite_habit_uids`` must hold Habits — a Task UID writes nothing.

        Every reader restricts REQUIRES_PREREQUISITE_HABIT targets to ``:Habit``, so a
        same-user Task UID used to pass batch validation (the registry said the generic
        ``Entity``) and write an edge nothing could ever use. Enforced by narrowing the
        registry spec, so the EXISTING validator catches it rather than a second
        hand-written check on this one path. (Codex, #965.)

        Asserted at the graph, not on the return value: the batch is all-or-nothing and
        its failure is logged rather than propagated, so a passing ``create_habit`` says
        nothing about what was written.
        """
        async with neo4j_driver.session() as session:
            await session.run(
                "MERGE (t:Entity:Task {uid: 'task.not-a-habit'}) ON CREATE SET t.created_at = datetime(), t.updated_at = datetime() "
                "ON CREATE SET t.entity_type = 'task', t.title = 'Not a habit', "
                "t.user_uid = $user",
                user=test_user_uid,
            )

        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Habit with a bogus prerequisite",
                recurrence_pattern=RecurrencePattern.DAILY,
                target_days_per_week=7,
                prerequisite_habit_uids=["task.not-a-habit"],
            ),
            test_user_uid,
        )
        assert result.is_ok, "the habit itself is legitimate and is created"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (h {uid: $uid})-[r:REQUIRES_PREREQUISITE_HABIT]->() "
                    "RETURN count(r) AS n",
                    uid=result.value.uid,
                )
            ).single()

        assert row["n"] == 0, (
            "a REQUIRES_PREREQUISITE_HABIT edge was written to a non-Habit target — "
            "every reader filters on :Habit, so the edge is silently unusable"
        )

    async def test_linkless_habit_creates_no_edges(
        self, habits_service, neo4j_driver, test_user_uid
    ) -> None:
        """Positive control: the batch is skipped, and nothing else sneaks an edge in."""
        result = await habits_service.create_habit(
            HabitCreateRequest(
                title="Stretch",
                recurrence_pattern=RecurrencePattern.DAILY,
                target_days_per_week=7,
            ),
            test_user_uid,
        )
        assert result.is_ok, f"create_habit failed: {result.error}"

        async with neo4j_driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (h {uid: $uid})-[r:REINFORCES_KNOWLEDGE|EMBODIES_PRINCIPLE"
                    "|SUPPORTS_GOAL|REQUIRES_PREREQUISITE_HABIT]->() RETURN count(r) AS n",
                    uid=result.value.uid,
                )
            ).single()

        assert row["n"] == 0, "a habit with no link lists still acquired link edges"
