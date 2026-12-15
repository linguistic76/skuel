"""Activity Domain backends: Habits, Goals, Tasks, Events, Choices, Principles."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from adapters.persistence.neo4j._hierarchy_mixin import HierarchyConfig, _HierarchyMixin
from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from adapters.persistence.neo4j.query.cypher import (
    build_far_node_clause,
    build_owner_uids_expression,
    build_search_visibility_clause,
)
from adapters.persistence.neo4j.query.cypher.choice_fragments import (
    build_choice_decided_predicate,
    build_choice_outcome_tally,
    build_choice_pending_predicate,
)
from adapters.persistence.neo4j.query.cypher.goal_tally_queries import (
    build_contribution_tally_query,
    contribution_tally_params,
)
from adapters.persistence.neo4j.query.cypher.habit_fragments import (
    build_habit_window_completion_stamps,
)
from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.constants import QueryLimit
from core.models.choice.choice import Choice
from core.models.enums import SearchVisibility
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.goal_enums import HabitEssentiality, MeasurementType
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.principle_enums import PrincipleStrength
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.goal.goal_contribution import CONTRIBUTOR_TYPES
from core.models.goal.goal_habit_link import GoalHabitLink
from core.models.habit.habit import Habit
from core.models.habit.learning_state import HABIT_LEARNING_PROPERTIES
from core.models.principle.choice_outcomes import PrincipleChoiceOutcomes
from core.models.principle.principle import DORMANT_STATUSES, Principle
from core.models.relationship_names import RelationshipName
from core.models.task.task import Task
from core.models.type_hints import Neo4jProperties, UserUID
from core.models.update_contracts import GuardedRecompute, GuardedWritePlan
from core.models.user.learning_state import TASK_DURATION_LEARNING_PROPERTIES
from core.ports.query_types import (
    ChoiceStats,
    ContributionTally,
    EventStats,
    GoalsAchievedCount,
    GoalStats,
    HabitStats,
    LinkedHabitTally,
    ParentProgressResult,
    PrincipleStats,
    RequiredKnowledgeTally,
    SupportingHabitWindow,
    TaskStats,
)
from core.utils.error_boundary import safe_backend_operation
from core.utils.exception_types import NEO4J_EXCEPTIONS
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import stored_day_bounds, today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.models.exercises.revised_exercise import RevisedExercise  # noqa: F401
    from core.models.forms.form_template import FormTemplate  # noqa: F401
    from core.models.group.group import Group  # noqa: F401
    from core.models.interaction.interaction import Interaction  # noqa: F401
    from core.models.resource.resource import Resource  # noqa: F401
    from core.ports import (
        ChoicesOperations,
        EventsOperations,
        GoalsOperations,
        HabitsOperations,
        PrinciplesOperations,
        TasksOperations,
    )


#: ``EntityStatus.is_terminal`` as query parameters: what an "active" read leaves out.
#: A read that leaves a status set out compares ``coalesce(n.status, '')``: a node
#: storing no status reads as its type's default, which is never one of these.
_TERMINAL_STATUSES = sorted(EntityStatus.terminal_values())
#: ``Principle.is_dormant`` as query parameters: what a review read leaves out.
_PRINCIPLE_DORMANT_STATUSES = sorted(status.value for status in DORMANT_STATUSES)


async def _count_user_stats(
    backend: UniversalNeo4jBackend[Any],
    user_uid: UserUID,
    entity_type: str,
    cases: dict[str, str],
    extra_params: dict[str, Any] | None = None,
) -> Result[dict[str, int]]:
    """
    Count per-user entity stats in one Cypher aggregate.

    THE shared body of the six domain get_stats_for_user methods — each
    domain supplies a spec dict of {result_key: CASE predicate on ``n``}.
    Predicates are backend-internal literals (injection-safe); any values
    they reference are parameterized via ``extra_params``.
    """
    case_lines = ",\n            ".join(
        f"count(CASE WHEN {predicate} THEN 1 END) AS {key}" for key, predicate in cases.items()
    )
    query = f"""
    MATCH (n:Entity {{user_uid: $user_uid, entity_type: $entity_type}})
    RETURN
        count(n) AS total,
        {case_lines}
    """
    result = await backend.execute_query(
        query, {"user_uid": user_uid, "entity_type": entity_type, **(extra_params or {})}
    )
    if result.is_error:
        return Result.fail(result)
    record = result.value[0] if result.value else {}
    return Result.ok(
        {"total": record.get("total", 0), **{key: record.get(key, 0) for key in cases}}
    )


async def _edge_targets(
    backend: UniversalNeo4jBackend[Any],
    source_entity_type: str,
    rel_type: str,
    source_uids: list[str],
    target_entity_type: str | None = None,
) -> Result[list[tuple[str, str]]]:
    """
    Batch-fetch (source_uid, target_uid) pairs for one edge type.

    THE shared query behind the label-swapped link-map clones
    (task→habit, event→habit, habit→goal, event→goal, task→goal enrichment lookups).
    ``rel_type`` is a RelationshipName value; entity types are parameterized.
    A target is the source owner's own or published shared content
    (``build_far_node_clause``).
    """
    if not source_uids:
        return Result.ok([])

    target_part = "(t:Entity {entity_type: $target_type})" if target_entity_type else "(t:Entity)"
    params: dict[str, Any] = {"uids": source_uids, "source_type": source_entity_type}
    if target_entity_type:
        params["target_type"] = target_entity_type

    far_node, far_node_params = build_far_node_clause("t", "anchor_owners")
    query = f"""
    MATCH (s:Entity {{entity_type: $source_type}})
    WHERE s.uid IN $uids
    WITH s, {build_owner_uids_expression("s")} AS anchor_owners
    MATCH (s)-[:{rel_type}]->{target_part}
    WHERE {far_node}
    RETURN s.uid AS source_uid, t.uid AS target_uid
    """
    result = await backend.execute_query(query, {**params, **far_node_params})
    if result.is_error:
        return Result.fail(result)
    return Result.ok([(row["source_uid"], row["target_uid"]) for row in (result.value or [])])


async def _edge_map_single(
    backend: UniversalNeo4jBackend[Any],
    source_entity_type: str,
    rel_type: str,
    source_uids: list[str],
) -> Result[dict[str, str]]:
    """Edge map for single-valued links: source_uid → target_uid (last row wins)."""
    pairs = await _edge_targets(backend, source_entity_type, rel_type, source_uids)
    if pairs.is_error:
        return Result.fail(pairs)
    return Result.ok(dict(pairs.value))


async def _edge_map_multi(
    backend: UniversalNeo4jBackend[Any],
    source_entity_type: str,
    rel_type: str,
    source_uids: list[str],
    target_entity_type: str | None = None,
) -> Result[dict[str, list[str]]]:
    """Edge map for multi-valued links: source_uid → all linked target_uids."""
    pairs = await _edge_targets(
        backend, source_entity_type, rel_type, source_uids, target_entity_type
    )
    if pairs.is_error:
        return Result.fail(pairs)
    link_map: dict[str, list[str]] = {}
    for source_uid, target_uid in pairs.value:
        link_map.setdefault(source_uid, []).append(target_uid)
    return Result.ok(link_map)


# boundary: the tally statement's row — a driver record under the lock, a plain dict
# from ``execute_query``; narrowed here to the TypedDict both callers hand on.
def _contribution_tally(row: Mapping[str, Any]) -> ContributionTally:
    """The contribution tally statement's row (``{}`` for none) as a ``ContributionTally``."""
    return ContributionTally(
        total_contributions=int(row.get("total_contributions") or 0),
        completed_contributions=int(row.get("completed_contributions") or 0),
    )


# A goal's supporting habits: the goal owner's habits on ``SUPPORTS_GOAL``, each once,
# with their average ``current_streak`` (absent read as 0). One statement for the locked
# recompute and the reconciler's read.
_LINKED_HABIT_TALLY_QUERY = f"""
MATCH (goal:{NeoLabel.ENTITY.value} {{uid: $uid}})
OPTIONAL MATCH (habit:{NeoLabel.ENTITY.value}:{NeoLabel.HABIT.value})-[:{RelationshipName.SUPPORTS_GOAL.value}]->(goal)
WHERE habit.user_uid = goal.user_uid
WITH DISTINCT habit
RETURN count(habit) AS total_habits,
       coalesce(avg(coalesce(habit.current_streak, 0)), 0) AS avg_streak
"""


# boundary: the habit tally statement's row — a driver record under the lock, a plain dict
# from ``execute_query``; narrowed here to the TypedDict both callers hand on.
def _linked_habit_tally(row: Mapping[str, Any]) -> LinkedHabitTally:
    """A supporting-habit tally row as ``LinkedHabitTally``; an absent row reads 0."""
    return LinkedHabitTally(
        total_habits=int(row.get("total_habits") or 0),
        avg_streak=float(row.get("avg_streak") or 0.0),
    )


async def _contributed_goal_uids(
    backend: UniversalNeo4jBackend[Any], contributor_uid: str
) -> Result[list[str]]:
    """A task's or an event's goals — the far ends of its ``CONTRIBUTES_TO_GOAL`` edges.

    Read before a delete, so the goals that lose a contribution can still be announced
    once the node and its edges are gone. The shared query behind the task and event
    backends' ``get_contributed_goal_uids``.
    """
    result = await backend.execute_query(
        f"""
        MATCH (:Entity {{uid: $uid}})-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(goal:{NeoLabel.GOAL.value})
        RETURN DISTINCT goal.uid AS goal_uid
        """,
        {"uid": contributor_uid},
    )
    if result.is_error:
        return Result.fail(result)
    return Result.ok([str(r["goal_uid"]) for r in (result.value or [])])


# The learning properties as a map projection (``h {.completion_hours_json, ...}``).
_HABIT_LEARNING_PROJECTION = ", ".join(f".{name}" for name in HABIT_LEARNING_PROPERTIES)


class HabitsBackend(_HierarchyMixin[Habit], UniversalNeo4jBackend[Habit]):
    """
    Domain backend for Habit entities.

    Extends UniversalNeo4jBackend[Habit] with:
    - _HierarchyMixin: subhabit hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_habit(uid)          → get_or_fail() wrapper (NotFound as error)
    - get_user_habits(uid)    → alias for inherited list_by_user()
    - get_stats_for_user(uid) → habit count stats (total/active/streaks)
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBHABIT.value,
        inverse_rel=RelationshipName.SUBHABIT_OF.value,
        node_label=NeoLabel.HABIT,
        domain_name="subhabit",
    )

    async def get_habit(self, habit_id: str) -> Result[Habit]:
        """Get habit by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(habit_id)

    async def get_user_habits(self, user_uid: UserUID) -> Result[list[Habit]]:
        """Get all habits for a user. Alias for list_by_user."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    @safe_backend_operation("get_active_habits_prioritized")
    async def get_active_habits_prioritized(
        self,
        user_uid: UserUID,
        terminal_statuses: list[str],
        limit: int = 20,
    ) -> Result[list[Habit]]:
        """Get active habits for a user, pre-sorted for prioritization.

        Fetches habits not in terminal statuses, sorted by streak-at-risk
        first, then by streak length and recency. A streak is at risk when the
        habit was last completed before ``$today_start`` — the first instant of
        today in the current zone (the request's, or the context user's under
        ``zone_scope``), read on the stored clock — never the database server's
        UTC ``date()``.

        Args:
            user_uid: Owner of the habits.
            terminal_statuses: Status values to exclude.
            limit: Maximum results.

        Returns:
            Result containing the habits.
        """
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(h:Habit)
        WHERE NOT h.status IN $terminal_statuses
        RETURN h
        ORDER BY
            CASE WHEN h.current_streak > 0 AND datetime(h.last_completed) < datetime($today_start) THEN 0 ELSE 1 END,
            h.current_streak DESC,
            datetime(h.created_at) DESC
        LIMIT $fetch_limit
        """
        zone = current_zone()
        today = today_in(zone)
        today_start, _ = stored_day_bounds(today, today, zone)
        result = await self.execute_query(
            query,
            {
                "user_uid": user_uid,
                "terminal_statuses": terminal_statuses,
                "fetch_limit": limit,
                "today_start": today_start.isoformat(),
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["h"]), self.entity_class) for row in (result.value or [])]
        )

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[HabitStats]:
        """Count habit stats: total, active (a status that is not terminal), streaks."""
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.HABIT.value,
            {
                "active": "NOT coalesce(n.status, '') IN $terminal_statuses",
                "streaks": "n.current_streak > 0",
            },
            extra_params={"terminal_statuses": _TERMINAL_STATUSES},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("HabitStats", result.value))

    async def get_user_badges(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Get all badges earned by a user via EARNED_BADGE relationships."""
        query = f"""
        MATCH (user:User {{uid: $user_uid}})-[r:{RelationshipName.EARNED_BADGE.value}]->(badge:Achievement)
        RETURN badge.badge_id as badge_id,
               badge.name as badge_name,
               badge.description as description,
               badge.tier as tier,
               r.earned_at as earned_at,
               r.streak_length as streak_length,
               r.habit_uid as habit_uid
        ORDER BY datetime(r.earned_at) DESC
        """
        result = await self.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return result
        return Result.ok(result.value or [])

    async def get_habit_badges(self, habit_uid: str) -> Result[list[Neo4jProperties]]:
        """Get all badges unlocked by a specific habit via UNLOCKED_ACHIEVEMENT."""
        query = f"""
        MATCH (habit:Habit {{uid: $habit_uid}})-[:{RelationshipName.UNLOCKED_ACHIEVEMENT.value}]->(badge:Achievement)
        RETURN badge.badge_id as badge_id,
               badge.name as badge_name,
               badge.description as description,
               badge.tier as tier
        ORDER BY badge.tier
        """
        result = await self.execute_query(query, {"habit_uid": habit_uid})
        if result.is_error:
            return result
        return Result.ok(result.value or [])

    async def check_badge_already_earned(
        self, user_uid: UserUID, habit_uid: str, badge_id: str
    ) -> Result[bool]:
        """Check if user has already earned this badge for this habit."""
        query = f"""
        MATCH (user:User {{uid: $user_uid}})-[r:{RelationshipName.EARNED_BADGE.value}]->(badge:Achievement {{badge_id: $badge_id}})
        WHERE r.habit_uid = $habit_uid
        RETURN count(r) > 0 as already_earned
        """
        result = await self.execute_query(
            query,
            {"user_uid": user_uid, "habit_uid": habit_uid, "badge_id": badge_id},
        )
        if result.is_error or not result.value:
            return Result.ok(False)
        return Result.ok(result.value[0].get("already_earned", False))

    async def award_badge(
        self,
        user_uid: UserUID,
        habit_uid: str,
        badge_id: str,
        badge_name: str,
        badge_description: str,
        badge_tier: str,
        streak_length: int,
        occurred_at: str,
    ) -> Result[bool]:
        """Create achievement record and link to user and habit."""
        query = f"""
        // Get or create achievement badge
        MERGE (badge:Achievement {{badge_id: $badge_id}})
        ON CREATE SET
            badge.name = $badge_name,
            badge.description = $badge_description,
            badge.tier = $badge_tier,
            badge.created_at = datetime()

        // Get user and habit
        WITH badge
        MATCH (user:User {{uid: $user_uid}})
        MATCH (habit:Habit {{uid: $habit_uid}})

        // Idempotent EARNED_BADGE relationship
        MERGE (user)-[r:{RelationshipName.EARNED_BADGE.value} {{
            habit_uid: $habit_uid
        }}]->(badge)
        ON CREATE SET
            r.earned_at = datetime($occurred_at),
            r.streak_length = $streak_length

        // Also link achievement to the habit for context
        MERGE (habit)-[:{RelationshipName.UNLOCKED_ACHIEVEMENT.value}]->(badge)

        RETURN badge.badge_id as badge_id
        """
        result = await self.execute_query(
            query,
            {
                "user_uid": user_uid,
                "habit_uid": habit_uid,
                "badge_id": badge_id,
                "badge_name": badge_name,
                "badge_description": badge_description,
                "badge_tier": badge_tier,
                "streak_length": streak_length,
                "occurred_at": occurred_at,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(True)

    async def check_user_badge_earned(self, user_uid: UserUID, badge_id: str) -> Result[bool]:
        """Check if user has earned a badge (cross-habit, no habit_uid filter)."""
        query = f"""
        MATCH (user:User {{uid: $user_uid}})-[:{RelationshipName.EARNED_BADGE.value}]->(badge:Achievement {{badge_id: $badge_id}})
        RETURN count(*) > 0 as already_earned
        """
        result = await self.execute_query(query, {"user_uid": user_uid, "badge_id": badge_id})
        if result.is_error or not result.value:
            return Result.ok(False)
        return Result.ok(result.value[0].get("already_earned", False))

    async def award_user_badge(
        self,
        user_uid: UserUID,
        badge_id: str,
        badge_name: str,
        badge_description: str,
        badge_tier: str,
        badge_category: str,
        threshold_value: int,
        occurred_at: str,
    ) -> Result[bool]:
        """Create achievement record linked to user only (cross-habit badges)."""
        query = f"""
        MERGE (badge:Achievement {{badge_id: $badge_id}})
        ON CREATE SET
            badge.name = $badge_name,
            badge.description = $badge_description,
            badge.tier = $badge_tier,
            badge.category = $badge_category,
            badge.created_at = datetime()

        WITH badge
        MATCH (user:User {{uid: $user_uid}})

        MERGE (user)-[r:{RelationshipName.EARNED_BADGE.value} {{
            badge_category: $badge_category
        }}]->(badge)
        ON CREATE SET
            r.earned_at = datetime($occurred_at),
            r.threshold_value = $threshold_value

        RETURN badge.badge_id as badge_id
        """
        result = await self.execute_query(
            query,
            {
                "user_uid": user_uid,
                "badge_id": badge_id,
                "badge_name": badge_name,
                "badge_description": badge_description,
                "badge_tier": badge_tier,
                "badge_category": badge_category,
                "threshold_value": threshold_value,
                "occurred_at": occurred_at,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(True)

    async def get_user_badge_stats(self, user_uid: UserUID) -> Result[Neo4jProperties]:
        """Get aggregated habit stats for badge evaluation in a single query.

        Returns:
            Dict with total_completions, high_quality_completions,
            max_identity_votes, established_identity_count.
        """
        query = """
        MATCH (user:User {uid: $user_uid})-[:OWNS]->(h:Habit:Entity)
        WITH user,
             sum(coalesce(h.total_completions, 0)) AS total_completions,
             max(CASE WHEN h.is_identity_habit = true
                 THEN coalesce(h.identity_votes_cast, 0) ELSE 0 END) AS max_identity_votes,
             sum(CASE WHEN h.is_identity_habit = true
                 AND coalesce(h.identity_votes_cast, 0) >= 50 THEN 1 ELSE 0 END
             ) AS established_identity_count
        OPTIONAL MATCH (user)-[:OWNS]->(hc:HabitCompletion)
        WHERE hc.quality IS NOT NULL AND hc.quality >= 4
        RETURN total_completions,
               count(hc) AS high_quality_completions,
               max_identity_votes,
               established_identity_count
        """
        result = await self.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok(
                {
                    "total_completions": 0,
                    "high_quality_completions": 0,
                    "max_identity_votes": 0,
                    "established_identity_count": 0,
                }
            )
        return Result.ok(result.value[0])

    async def get_habit_learning_states(
        self, user_uid: UserUID
    ) -> Result[dict[str, Neo4jProperties]]:
        """Each of the user's habits' learning properties (ADR-048), raw, keyed by habit uid.

        One statement for every habit the user owns (``OWNS``). A property the handlers
        have not written yet reads ``None``. The properties are the ones
        ``HABIT_LEARNING_PROPERTIES`` names — read here because the ``Habit`` model
        declares none of them.
        """
        result = await self.execute_query(
            f"""
            MATCH (:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(h:Entity:Habit)
            RETURN h.uid AS uid, h {{{_HABIT_LEARNING_PROJECTION}}} AS state
            """,
            {"user_uid": user_uid},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok({str(row["uid"]): dict(row["state"]) for row in result.value or []})

    @safe_backend_operation("update_habit_learning_state")
    async def update_habit_learning_state(
        self,
        habit_uid: str,
        plan: Callable[[Neo4jProperties], Neo4jProperties],
    ) -> Result[Neo4jProperties]:
        """Write one habit's learning properties from the ones it holds, under its write-lock.

        A completion's learning is a read-modify-write — the histogram, the running
        average and the count each build on what is stored. The node's write-lock is
        taken (an ``_hl_lock`` sentinel) BEFORE the read, in one explicit transaction
        with the write, so a second learning write on the same habit waits for this one
        to commit and then reads what it wrote: two completions in flight never build on
        the same old state. The sentinel is removed by the write.

        Explicit transaction, not a managed ``execute_write``: a completion's learning is
        not idempotent (the count goes up by one), so a retried commit could count it
        twice; at-most-once surfaces a transient failure as ``Result.fail`` instead.

        Args:
            habit_uid: The habit to write.
            plan: Pure: the habit's learning properties as locked (each
                ``HABIT_LEARNING_PROPERTIES`` key, ``None`` where unwritten) → the
                properties to write, every key one of ``HABIT_LEARNING_PROPERTIES``.

        Returns:
            The properties written (``{}`` when ``plan`` wrote nothing), or
            ``Result.fail(not_found)`` when no habit has that uid.
        """
        lock_query = f"""
        MATCH (h:Entity:Habit {{uid: $uid}})
        SET h.`_hl_lock` = $lock_token
        RETURN h {{{_HABIT_LEARNING_PROJECTION}}} AS state
        """
        write_query = """
        MATCH (h:Entity:Habit {uid: $uid})
        SET h += $properties
        REMOVE h.`_hl_lock`
        """
        async with self.driver.session() as session:
            tx = await session.begin_transaction()
            try:
                locked = await (
                    await tx.run(lock_query, {"uid": habit_uid, "lock_token": uuid4().hex})
                ).single()
                if locked is None:
                    await tx.rollback()
                    return Result.fail(Errors.not_found("Habit", habit_uid))
                properties = plan(dict(locked["state"]))
                unknown = set(properties) - set(HABIT_LEARNING_PROPERTIES)
                if unknown:
                    await tx.rollback()
                    return Result.fail(
                        Errors.validation(
                            f"Not a habit learning property: {', '.join(sorted(unknown))}",
                            field="properties",
                        )
                    )
                if not properties:
                    await tx.rollback()
                    return Result.ok({})
                await tx.run(write_query, {"uid": habit_uid, "properties": properties})
                await tx.commit()
            except NEO4J_EXCEPTIONS:
                await tx.rollback()
                raise
        return Result.ok(properties)

    async def get_habit_window_completions(
        self, habit_uids: list[str], window_start: str, window_end: str
    ) -> Result[dict[str, list[object]]]:
        """Each habit's completions in the trailing window, as their ``completed_at``
        stamps — the per-habit sibling of ``CrossDomainBackend.get_habit_analytics``'
        per-user count.

        The numerator of a habit's adherence
        (``core.models.habit.adherence.habit_adherence``, which counts the stamps'
        days over the span it measures). ``window_start`` and
        ``window_end`` are inclusive ISO ``YYYY-MM-DD`` dates
        (``adherence_window_days``), turned into the same ``[start, end)``
        stored-clock bounds and compared through the same predicate
        (``habit_fragments``), so a future-stamped completion is outside the
        window and a stamp's storage type cannot change the answer.

        A completion counts for a habit when the habit's owner owns it (``OWNS``,
        ADR-086) and it names the habit — the owner is read from the habit, so
        another user's record carrying the same ``habit_uid`` never counts.
        Every requested habit that has an owner gets an entry, empty included; a
        uid that matches no owned habit is absent.
        """
        start_bound, end_bound = stored_day_bounds(
            date.fromisoformat(window_start), date.fromisoformat(window_end), current_zone()
        )
        stamps = build_habit_window_completion_stamps(
            "owner", "habit", start_param="start_bound", end_param="end_bound"
        )
        result = await self.execute_query(
            f"""
            MATCH (owner:User)-[:{RelationshipName.OWNS.value}]->(habit:Entity:Habit)
            WHERE habit.uid IN $habit_uids
            RETURN habit.uid AS uid, {stamps} AS completion_stamps
            """,
            {
                "habit_uids": habit_uids,
                "start_bound": start_bound.isoformat(),
                "end_bound": end_bound.isoformat(),
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            {str(row["uid"]): list(row["completion_stamps"]) for row in result.value or []}
        )

    async def get_goal_links_for_habits(
        self, habit_uids: list[str]
    ) -> Result[dict[str, list[str]]]:
        """Map habit_uid → list of supporting goal_uids via SUPPORTS_GOAL edges (batch).

        Batch-lookup of the SUPPORTS_GOAL edge, used to enrich habits with
        their derived ``supports_goal_uid`` field for scoring. Returns all
        linked goals per habit so the enricher can prefer active ones.
        """
        return await _edge_map_multi(
            self,
            "habit",
            RelationshipName.SUPPORTS_GOAL.value,
            habit_uids,
            target_entity_type="goal",
        )


class GoalsBackend(_HierarchyMixin[Goal], UniversalNeo4jBackend[Goal]):
    """
    Domain backend for Goal entities.

    Extends UniversalNeo4jBackend[Goal] with:
    - _HierarchyMixin: subgoal hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_goal(uid)          → get_or_fail() wrapper (NotFound as error)
    - get_user_goals(uid)    → alias for inherited list_by_user()
    - get_stats_for_user(uid) → goal count stats (total/active/completed)
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBGOAL.value,
        inverse_rel=RelationshipName.SUBGOAL_OF.value,
        node_label=NeoLabel.ENTITY,
        domain_name="subgoal",
    )

    async def get_goal(self, goal_id: str) -> Result[Goal]:
        """Get goal by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(goal_id)

    async def get_user_goals(self, user_uid: UserUID) -> Result[list[Goal]]:
        """Get all goals for a user. Returns flat list (not paginated tuple)."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[GoalStats]:
        """Count goal stats: total, active (a status that is not terminal), completed."""
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.GOAL.value,
            {
                "active": "NOT coalesce(n.status, '') IN $terminal_statuses",
                "completed": f"n.status = '{EntityStatus.COMPLETED.value}'",
            },
            extra_params={"terminal_statuses": _TERMINAL_STATUSES},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("GoalStats", result.value))

    async def count_goals_achieved(
        self,
        *,
        user_uid: UserUID,
        since: date | None = None,
        until: date | None = None,
    ) -> Result[GoalsAchievedCount]:
        """Count the user's achieved goals, optionally bounded by achievement date.

        The ownership edge is non-optional in the MATCH — ``(u:User {uid:
        $user_uid})-[:OWNS]->`` — so even a mis-selected call can only ever read
        the requesting user's subgraph (the Askesis tool-selection safety
        contract; ``user_uid`` is injected server-side by the executor, never
        model-supplied).

        One domain, one field: Goal's completion stamp is ``achieved_date``, a
        ``date`` persisted as an ISO STRING (``neo4j_mapper`` serializes with
        ``.isoformat()``), so bounds are bound as ISO date strings and compare
        lexicographically — correct here because both operands share the
        date-only shape, which makes a same-day ``until`` inclusive. A sibling
        on a ``completed_at`` (datetime) domain must widen its ``until`` to the
        day's end AND normalise offsets before this comparison is sound — see
        docs/roadmap/askesis-tool-selection-queries.md § 3.

        The applied bounds are returned WITH the count (``GoalsAchievedCount``)
        so the answer can state the scope it actually filtered on.
        """
        cypher = f"""
        MATCH (u:{NeoLabel.USER.value} {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(g:{NeoLabel.GOAL.value})
        WHERE g.achieved_date IS NOT NULL
          AND ($since IS NULL OR g.achieved_date >= $since)
          AND ($until IS NULL OR g.achieved_date <= $until)
        RETURN count(g) AS total
        """
        params = {
            "user_uid": user_uid,
            "since": since.isoformat() if since else None,
            "until": until.isoformat() if until else None,
        }
        result = await self.execute_query(cypher, params)
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(
            GoalsAchievedCount(
                total=int(rows[0]["total"]) if rows else 0,
                since=params["since"],
                until=params["until"],
            )
        )

    async def link_to_designated_life_path(self, goal_uid: str, life_path_uid: str) -> Result[bool]:
        """Link the goal to ``life_path_uid`` when that is its owner's designated life path.

        One statement: the designation (the owner's ``ULTIMATE_PATH`` edge) is read
        under the write, the ``SERVES_LIFE_PATH`` edge is merged, and the goal's links to
        any other path are deleted — a goal serves one life path. Returns False, writing
        nothing, when the path is not the owner's designated one or the goal is nobody's.
        """
        cypher = f"""
        MATCH (owner:{NeoLabel.USER.value})-[:{RelationshipName.OWNS.value}]->(goal:{NeoLabel.GOAL.value} {{uid: $goal_uid}})
        MATCH (owner)-[:{RelationshipName.ULTIMATE_PATH.value}]->(path:{NeoLabel.ENTITY.value} {{uid: $life_path_uid}})
        MERGE (goal)-[:{RelationshipName.SERVES_LIFE_PATH.value}]->(path)
        WITH goal, path
        OPTIONAL MATCH (goal)-[other_link:{RelationshipName.SERVES_LIFE_PATH.value}]->(other_path)
        WHERE other_path <> path
        DELETE other_link
        RETURN count(DISTINCT path) AS linked
        """
        result = await self.execute_query(
            cypher, {"goal_uid": goal_uid, "life_path_uid": life_path_uid}
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(bool(rows) and int(rows[0]["linked"]) > 0)

    async def _find_linked_goals(
        self,
        target_uid: str,
        user_uid: UserUID,
        target_type: EntityType,
        relationship: RelationshipName,
    ) -> Result[list[str]]:
        """UIDs of the user's goals a given activity entity links to.

        GOALS_CONFIG declares both activity links INCOMING to Goal, so the activity is
        the edge's source: ``(target)-[relationship]->(goal)``. The target's
        ``entity_type`` is a guard, not a lookup key — ``uid`` already pins the node, so
        a uid/type mismatch correctly yields no goals.
        """
        query = f"""
        MATCH (target:Entity {{uid: $target_uid, entity_type: $target_type}})-[:{relationship.value}]->(goal:Entity {{entity_type: $goal_type}})
        WHERE goal.user_uid = $user_uid
        RETURN goal.uid as goal_uid
        """
        result = await self.execute_query(
            query,
            {
                "target_uid": target_uid,
                "user_uid": user_uid,
                "target_type": target_type.value,
                "goal_type": EntityType.GOAL.value,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok([record["goal_uid"] for record in (result.value or [])])

    async def find_contributed_goals(
        self, contributor_uid: str, user_uid: UserUID
    ) -> Result[list[str]]:
        """UIDs of the user's goals a task or event contributes to.

        ``(contributor)-[:CONTRIBUTES_TO_GOAL]->(Goal)``, where the contributor is a task
        or an event (``CONTRIBUTOR_TYPES``) — the edges a goal's tally counts.
        """
        query = f"""
        MATCH (c:Entity {{uid: $contributor_uid}})-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(goal:Entity {{entity_type: $goal_type}})
        WHERE c.entity_type IN $contributor_types AND goal.user_uid = $user_uid
        RETURN DISTINCT goal.uid AS goal_uid
        """
        result = await self.execute_query(
            query,
            {
                "contributor_uid": contributor_uid,
                "user_uid": user_uid,
                "contributor_types": [t.value for t in CONTRIBUTOR_TYPES],
                "goal_type": EntityType.GOAL.value,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok([record["goal_uid"] for record in (result.value or [])])

    async def recompute_progress_from_contributions[P: GuardedWritePlan](
        self,
        goal_uid: str,
        plan: Callable[[Goal, ContributionTally], P | None],
    ) -> Result[GuardedRecompute[Goal, P] | None]:
        """Recompute a goal from the tasks and events that contribute to it, under its lock.

        The tally is the goal owner's ``CONTRIBUTES_TO_GOAL`` contributors less the ones
        left out (``build_contribution_tally_query``, the statement
        :meth:`get_contribution_tally` also runs). Lock, tally, plan and write are one
        transaction (``_recompute_with_status_guard``), so a second recompute of this
        goal counts after this one commits.
        """

        def plan_from_row(goal: Goal, row: Mapping[str, Any]) -> P | None:
            return plan(goal, _contribution_tally(row))

        return await self._recompute_with_status_guard(
            goal_uid,
            build_contribution_tally_query(),
            contribution_tally_params(),
            plan_from_row,
        )

    async def get_contribution_tally(self, goal_uid: str) -> Result[ContributionTally]:
        """A goal's contribution tally as it stands now — a read; no lock, no write.

        The statement :meth:`recompute_progress_from_contributions` counts with
        (``build_contribution_tally_query``), so a reader reports by the membership rule
        the goal's stored figure was written by. A goal with no counting contribution —
        or no goal — reads 0 / 0.
        """
        result = await self.execute_query(
            build_contribution_tally_query(),
            {**contribution_tally_params(), "uid": goal_uid},
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(_contribution_tally(rows[0] if rows else {}))

    @safe_backend_operation("get_supporting_habit_windows")
    async def get_supporting_habit_windows(
        self, goal_uid: str, window_start: str, window_end: str
    ) -> Result[list[SupportingHabitWindow]]:
        """The goal owner's habits that support the goal, with each edge's
        ``essentiality`` and the habit's completions in the adherence window.

        ``(Habit)-[:SUPPORTS_GOAL]->(Goal)`` over the owner's habits — the owner is
        read off the goal, as the contribution tally's is, so another user's habit
        never counts toward this goal. The stamps are the same list expression
        :meth:`HabitsBackend.get_habit_window_completions` projects
        (``build_habit_window_completion_stamps``) over the same ``[start, end)``
        stored-clock bounds, read under the owner's ``OWNS`` edge (ADR-086): one
        definition of "a completion in the window" for the habit's own rate and
        for its share of the goal's figure. ``window_start`` / ``window_end`` are
        inclusive ISO ``YYYY-MM-DD`` dates (``adherence_window_days``).

        One row per supporting habit, however many edges join it; a goal with no
        supporting habit — or no goal — reads an empty list.
        """
        start_bound, end_bound = stored_day_bounds(
            date.fromisoformat(window_start), date.fromisoformat(window_end), current_zone()
        )
        stamps = build_habit_window_completion_stamps(
            "owner", "habit", start_param="start_bound", end_param="end_bound"
        )
        result = await self.execute_query(
            f"""
            MATCH (goal:{NeoLabel.ENTITY.value} {{uid: $uid}})
            WITH goal, goal.user_uid AS owner_uid
            MATCH (habit:{NeoLabel.ENTITY.value}:{NeoLabel.HABIT.value} {{user_uid: owner_uid}})-[edge:{RelationshipName.SUPPORTS_GOAL.value}]->(goal)
            OPTIONAL MATCH (owner:{NeoLabel.USER.value} {{uid: owner_uid}})
            WITH habit, owner, head(collect(edge.essentiality)) AS essentiality
            RETURN habit, essentiality, {stamps} AS completion_stamps
            ORDER BY habit.uid
            """,
            {
                "uid": goal_uid,
                "start_bound": start_bound.isoformat(),
                "end_bound": end_bound.isoformat(),
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                SupportingHabitWindow(
                    habit=from_neo4j_node(dict(row["habit"]), Habit),
                    essentiality=(
                        str(row["essentiality"]) if row.get("essentiality") is not None else None
                    ),
                    completion_stamps=list(row.get("completion_stamps") or []),
                )
                for row in (result.value or [])
            ]
        )

    async def get_habit_system(self, goal_uid: str) -> Result[list[GoalHabitLink]]:
        """The habits that support the goal, each at its tier.

        ``(Habit)-[:SUPPORTS_GOAL]->(Goal)`` over the goal owner's habits — the owner is
        read off the goal, so another user's habit never shows, and the ``Habit`` label
        keeps a principle's support of the goal out. A habit joined by more than one
        edge is listed once, at the first edge's tier. Ordered by tier (essential
        first), then title; a goal with none, or no goal, reads an empty list.
        """
        result = await self.execute_query(
            f"""
            MATCH (goal:{NeoLabel.ENTITY.value} {{uid: $uid}})
            MATCH (habit:{NeoLabel.ENTITY.value}:{NeoLabel.HABIT.value} {{user_uid: goal.user_uid}})-[edge:{RelationshipName.SUPPORTS_GOAL.value}]->(goal)
            WITH habit, head(collect(edge.essentiality)) AS essentiality
            RETURN habit.uid AS habit_uid, habit.title AS title, essentiality
            """,
            {"uid": goal_uid},
        )
        if result.is_error:
            return Result.fail(result)
        links = [
            GoalHabitLink(
                habit_uid=str(row["habit_uid"]),
                title=str(row.get("title") or ""),
                essentiality=HabitEssentiality.from_stored(
                    str(row["essentiality"]) if row.get("essentiality") is not None else None
                ),
            )
            for row in (result.value or [])
        ]
        return Result.ok(sorted(links, key=GoalHabitLink.listing_order))

    async def get_required_knowledge_tally(self, goal_uid: str) -> Result[RequiredKnowledgeTally]:
        """How many Kus the goal ``REQUIRES_KNOWLEDGE`` and how many its owner has ``MASTERED``.

        Mastery is the owner's ``(User)-[:MASTERED]->(Ku)`` edge — the edge the
        user context's ``mastered_knowledge_uids`` is read from — and the owner is
        the goal's ``user_uid``. A Ku is counted once however many edges require it.
        An aggregate over no match is a row of zeros, so a goal that requires
        nothing (or no goal) reads 0 / 0.
        """
        result = await self.execute_query(
            f"""
            MATCH (goal:{NeoLabel.ENTITY.value} {{uid: $uid}})
            OPTIONAL MATCH (goal)-[:{RelationshipName.REQUIRES_KNOWLEDGE.value}]->(ku:{NeoLabel.ENTITY.value} {{entity_type: $ku_type}})
            WITH goal, collect(DISTINCT ku) AS required
            RETURN size(required) AS required_knowledge,
                   size([ku IN required WHERE EXISTS {{
                       MATCH (:{NeoLabel.USER.value} {{uid: goal.user_uid}})-[:{RelationshipName.MASTERED.value}]->(ku)
                   }}]) AS mastered_knowledge
            """,
            {"uid": goal_uid, "ku_type": EntityType.KU.value},
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        row = rows[0] if rows else {}
        return Result.ok(
            RequiredKnowledgeTally(
                required_knowledge=int(row.get("required_knowledge") or 0),
                mastered_knowledge=int(row.get("mastered_knowledge") or 0),
            )
        )

    async def list_goals_by_measurement(
        self, measurement_type: MeasurementType
    ) -> Result[list[tuple[str, UserUID]]]:
        """Every goal of one measurement type as ``(goal_uid, owner_uid)`` — the
        reconciler's work list."""
        result = await self.execute_query(
            """
            MATCH (goal:Entity {entity_type: $goal_type, measurement_type: $measurement_type})
            WHERE goal.user_uid IS NOT NULL
            RETURN goal.uid AS goal_uid, goal.user_uid AS user_uid
            ORDER BY goal_uid
            """,
            {
                "goal_type": EntityType.GOAL.value,
                "measurement_type": measurement_type.value,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [(str(r["goal_uid"]), UserUID(str(r["user_uid"]))) for r in (result.value or [])]
        )

    async def find_linked_goals_for_habit(
        self, habit_uid: str, user_uid: UserUID
    ) -> Result[list[str]]:
        """Goal UIDs a habit supports — ``(Habit)-[:SUPPORTS_GOAL]->(Goal)``."""
        return await self._find_linked_goals(
            habit_uid, user_uid, EntityType.HABIT, RelationshipName.SUPPORTS_GOAL
        )

    async def recompute_progress_from_linked_habits[P: GuardedWritePlan](
        self,
        goal_uid: str,
        plan: Callable[[Goal, LinkedHabitTally], P | None],
    ) -> Result[GuardedRecompute[Goal, P] | None]:
        """Recompute a goal from the habits that support it, read under the goal's lock.

        The tally is ``(Habit)-[:SUPPORTS_GOAL]->(Goal)`` over the goal owner's habits
        (the owner read off the goal, as the contribution tally's is), each habit once,
        with their average ``current_streak`` (absent read as 0). The habit sibling of
        :meth:`recompute_progress_from_contributions`.
        """
        params: Neo4jProperties = {}

        def plan_from_row(goal: Goal, row: Mapping[str, Any]) -> P | None:
            return plan(goal, _linked_habit_tally(row))

        return await self._recompute_with_status_guard(
            goal_uid, _LINKED_HABIT_TALLY_QUERY, params, plan_from_row
        )

    async def get_linked_habit_tally(self, goal_uid: str) -> Result[LinkedHabitTally]:
        """A goal's supporting-habit tally as it stands now — a read; no lock, no write.

        The statement :meth:`recompute_progress_from_linked_habits` counts with, so the
        reconciler compares the stored figure against the membership rule it was
        written by. A goal with no supporting habit — or no goal — reads 0 habits.
        """
        result = await self.execute_query(_LINKED_HABIT_TALLY_QUERY, {"uid": goal_uid})
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(_linked_habit_tally(rows[0] if rows else {}))

    async def get_achievement_context(
        self, goal_uid: str, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:
        """Fetch goal properties and related entities for recommendation generation.

        Returns goal domain/type/timeframe plus related knowledge units, habits,
        and principles — all the context needed to generate next-step recommendations
        after a GoalAchieved event.

        Args:
            goal_uid: UID of the achieved goal
            user_uid: Owner of the goal

        Returns:
            Result containing a list with one record (or empty list if not found)
        """
        query = f"""
        MATCH (goal:Entity {{uid: $goal_uid, user_uid: $user_uid, entity_type: $goal_type}})

        OPTIONAL MATCH (goal)-[:{RelationshipName.REQUIRES_KNOWLEDGE.value}]->(ku:Entity {{entity_type: $ku_type}})
        WITH goal, collect(DISTINCT {{uid: ku.uid, title: ku.title}}) as knowledge_units

        OPTIONAL MATCH (habit:Entity {{entity_type: $habit_type}})-[:{RelationshipName.SUPPORTS_GOAL.value}]->(goal)
        WITH goal, knowledge_units, collect(DISTINCT {{uid: habit.uid, title: habit.title}}) as habits

        OPTIONAL MATCH (principle:Entity {{entity_type: $principle_type}})-[:{RelationshipName.SUPPORTS_GOAL.value}]->(goal)
        WITH goal, knowledge_units, habits, collect(DISTINCT {{uid: principle.uid, title: principle.title}}) as principles

        RETURN goal.uid as uid,
               goal.title as title,
               goal.domain as domain,
               goal.goal_type as goal_type,
               goal.timeframe as timeframe,
               knowledge_units,
               habits,
               principles
        """
        return await self.execute_query(
            query,
            {
                "goal_uid": goal_uid,
                "user_uid": user_uid,
                "goal_type": EntityType.GOAL.value,
                "ku_type": EntityType.KU.value,
                "habit_type": EntityType.HABIT.value,
                "principle_type": EntityType.PRINCIPLE.value,
            },
        )


class TasksBackend(_HierarchyMixin[Task], UniversalNeo4jBackend[Task]):
    """
    Domain backend for Task entities.

    Extends UniversalNeo4jBackend[Task] with:
    - _HierarchyMixin: subtask hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_task(uid)              → get_or_fail() wrapper (NotFound as error)
    - get_contributed_goal_uids(uid) → the goals the task contributes to
    - get_stats_for_user(…)      → task count stats (total/completed/overdue)
    - calculate_parent_progress(…) → weighted subtask completion percentage
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBTASK.value,
        inverse_rel=RelationshipName.SUBTASK_OF.value,
        node_label=NeoLabel.ENTITY,
        domain_name="subtask",
    )

    async def get_task(self, task_id: str) -> Result[Task]:
        """Get task by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(task_id)

    async def get_contributed_goal_uids(self, contributor_uid: str) -> Result[list[str]]:
        """UIDs of the goals the task contributes to (``CONTRIBUTES_TO_GOAL``)."""
        return await _contributed_goal_uids(self, contributor_uid)

    async def get_user_tasks(self, user_uid: UserUID) -> Result[list[Task]]:
        """Get all tasks for a user. Alias for list_by_user."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    @safe_backend_operation("get_tasks_reinforcing_habit")
    async def get_tasks_reinforcing_habit(
        self, habit_uid: str, user_uid: str
    ) -> Result[list[Task]]:
        """Return the user's tasks linked to a habit via REINFORCES_HABIT.

        Graph-native reverse traversal of ``(Task)-[:REINFORCES_HABIT]->(Habit)``,
        anchored at the habit; the tasks returned are ``user_uid``'s own
        (``build_search_visibility_clause``, OWNER_ONLY).
        """
        owned = build_search_visibility_clause(
            SearchVisibility.OWNER_ONLY, entity_alias="t", has_user=True
        )
        assert owned is not None  # OWNER_ONLY always emits a predicate under has_user
        owner_clause, owner_params = owned
        query = f"""
        MATCH (h:Entity {{uid: $habit_uid}})<-[:REINFORCES_HABIT]-(t:Entity {{entity_type: 'task'}})
        WHERE {owner_clause}
        RETURN t
        """
        result = await self.execute_query(
            query, {"habit_uid": habit_uid, "user_uid": user_uid, **owner_params}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["t"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_tasks_contributing_to_goal")
    async def get_tasks_contributing_to_goal(
        self, goal_uid: str, user_uid: str
    ) -> Result[list[Task]]:
        """Return the user's tasks that contribute to a goal (CONTRIBUTES_TO_GOAL).

        Graph-native reverse traversal of ``(Task)-[:CONTRIBUTES_TO_GOAL]->(Goal)``,
        anchored at the goal; the tasks returned are ``user_uid``'s own
        (``build_search_visibility_clause``, OWNER_ONLY).
        """
        owned = build_search_visibility_clause(
            SearchVisibility.OWNER_ONLY, entity_alias="t", has_user=True
        )
        assert owned is not None  # OWNER_ONLY always emits a predicate under has_user
        owner_clause, owner_params = owned
        query = f"""
        MATCH (g:Entity {{uid: $goal_uid}})<-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]-(t:Entity {{entity_type: 'task'}})
        WHERE {owner_clause}
        RETURN DISTINCT t
        """
        result = await self.execute_query(
            query, {"goal_uid": goal_uid, "user_uid": user_uid, **owner_params}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["t"]), self.entity_class) for row in (result.value or [])]
        )

    async def get_goal_links_for_tasks(self, task_uids: list[str]) -> Result[dict[str, list[str]]]:
        """Map task_uid → the goal_uids it contributes to, for the given tasks (batch).

        Batch-lookup of the CONTRIBUTES_TO_GOAL edge, used to populate the derived
        ``Task.contributes_to_goal_uid`` field for the in-memory scorers. Returns all
        linked goals per task so the enricher can prefer an active one.
        """
        return await _edge_map_multi(
            self, "task", RelationshipName.CONTRIBUTES_TO_GOAL.value, task_uids
        )

    async def get_habit_links_for_tasks(self, task_uids: list[str]) -> Result[dict[str, str]]:
        """Map task_uid → reinforced habit_uid for the given tasks.

        Batch reverse-lookup of the REINFORCES_HABIT edge, used to populate the
        derived ``Task.reinforces_habit_uid`` field for in-memory scorers.
        """
        return await _edge_map_single(
            self, "task", RelationshipName.REINFORCES_HABIT.value, task_uids
        )

    # ========================================================================
    # LEARNING LOOP METHODS (ADR-048)
    # ========================================================================

    async def get_user_learning_state(self, user_uid: UserUID) -> Result[dict[str, Any]]:
        """Get learning state properties from User node for duration calibration."""
        query = """
        MATCH (u:User {uid: $user_uid})
        RETURN u.task_duration_ratio AS task_duration_ratio,
               u.task_completion_count AS task_completion_count,
               u.task_duration_updated_at AS task_duration_updated_at
        """
        result = await self.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok({})
        return Result.ok(result.value[0])

    async def update_user_learning_state(
        self, user_uid: UserUID, properties: dict[str, Any]
    ) -> Result[bool]:
        """Write a learner's task-duration learning state on their User node.

        ADR-048 state the ``User`` model does not declare: every key must be one of
        ``TASK_DURATION_LEARNING_PROPERTIES``, or nothing is written and the write
        answers a validation error naming each other key.
        """
        unknown = set(properties) - TASK_DURATION_LEARNING_PROPERTIES
        if unknown:
            return Result.fail(
                Errors.validation(
                    f"Not a task-duration learning property: {', '.join(sorted(unknown))}",
                    field="properties",
                )
            )
        query = """
        MATCH (u:User {uid: $user_uid})
        SET u += $properties
        RETURN u.uid
        """
        result = await self.execute_query(query, {"user_uid": user_uid, "properties": properties})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(Errors.not_found(resource="User", identifier=user_uid))
        return Result.ok(True)

    async def set_predicted_duration(self, task_uid: str, minutes: int) -> Result[bool]:
        """Store a task's calibrated duration as ``predicted_duration_minutes``.

        ADR-048 learning state, which the ``Task`` model does not declare: written by
        this statement alone, never through the model's write (which refuses a key that
        names no field).
        """
        query = f"""
        MATCH (t:{NeoLabel.ENTITY.value}:{NeoLabel.TASK.value} {{uid: $task_uid}})
        SET t.predicted_duration_minutes = $minutes
        RETURN t.uid
        """
        result = await self.execute_query(query, {"task_uid": task_uid, "minutes": int(minutes)})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(Errors.not_found(resource="Task", identifier=task_uid))
        return Result.ok(True)

    # ========================================================================
    # HIERARCHY EXTENSIONS (Task-specific)
    # ========================================================================

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[TaskStats]:
        """Count task stats via Cypher COUNT — no entity deserialization.

        A task is overdue when its ``due_date`` is before ``$today`` — today in
        the current zone, the same day the Today page and ``Task.is_overdue`` read —
        and its status is not terminal, as ``Task.is_overdue`` rules.
        """
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.TASK.value,
            {
                "completed": f"n.status = '{EntityStatus.COMPLETED.value}'",
                "overdue": (
                    "n.due_date IS NOT NULL"
                    " AND date(left(toString(n.due_date), 10)) < date($today)"
                    " AND NOT coalesce(n.status, '') IN $terminal_statuses"
                ),
            },
            extra_params={
                "today": today_in(current_zone()).isoformat(),
                "terminal_statuses": _TERMINAL_STATUSES,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("TaskStats", result.value))

    @safe_backend_operation("get_assigned_tasks")
    async def get_assigned_tasks(
        self,
        user_uid: UserUID,
        include_completed: bool = False,
        limit: int = 100,
    ) -> Result[list[Task]]:
        """Get tasks assigned to a user via ASSIGNED_TO relationship.

        Args:
            user_uid: Target user UID.
            include_completed: Whether to include completed tasks.
            limit: Maximum results.

        Returns:
            Result containing the tasks.
        """
        status_filter = "" if include_completed else "AND t.status <> 'completed'"
        query = f"""
        MATCH (t:Entity)-[:{RelationshipName.ASSIGNED_TO.value}]->(u:User {{uid: $user_uid}})
        WHERE t.uid IS NOT NULL {status_filter}
        RETURN t
        ORDER BY datetime(t.created_at) DESC
        LIMIT $limit
        """
        result = await self.execute_query(query, {"user_uid": user_uid, "limit": limit})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["t"]), self.entity_class) for row in (result.value or [])]
        )

    async def calculate_parent_progress(self, parent_uid: str) -> Result[ParentProgressResult]:
        """Calculate parent task progress based on weighted subtask completion."""
        query = f"""
        MATCH (parent:Entity {{uid: $parent_uid}})
        MATCH (parent)-[r:{RelationshipName.HAS_SUBTASK.value}]->(child:Entity)

        WITH parent,
             count(child) as total_subtasks,
             count(CASE WHEN child.status = 'completed' THEN 1 END) as completed_subtasks,
             sum(r.progress_weight) as total_weight,
             sum(
               CASE WHEN child.status = 'completed'
               THEN r.progress_weight
               ELSE 0
               END
             ) as completed_weight

        RETURN
          total_subtasks,
          completed_subtasks,
          total_weight,
          completed_weight,
          CASE WHEN total_weight > 0
            THEN (completed_weight / total_weight) * 100.0
            ELSE 0.0
          END as progress_percentage
        """

        result = await self.execute_query(query, {"parent_uid": parent_uid})

        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok(
                {
                    "total_weight": 0.0,
                    "completed_weight": 0.0,
                    "progress_percentage": 0.0,
                    "total_subtasks": 0,
                    "completed_subtasks": 0,
                }
            )

        record = result.value[0]
        return Result.ok(
            {
                "total_weight": record["total_weight"] or 0.0,
                "completed_weight": record["completed_weight"] or 0.0,
                "progress_percentage": record["progress_percentage"] or 0.0,
                "total_subtasks": record["total_subtasks"],
                "completed_subtasks": record["completed_subtasks"],
            }
        )

    async def get_transitive_dependencies(
        self, task_uid: str, rel_type: RelationshipName, max_depth: int
    ) -> Result[list[str]]:
        """Get transitive dependency UIDs via variable-length path traversal."""
        safe_depth = max(1, min(max_depth, 10))
        query = f"""
        MATCH (root:Entity {{uid: $task_uid}})-[:{rel_type}*1..{safe_depth}]->(dep:Entity)
        WHERE dep.uid <> $task_uid
        RETURN DISTINCT dep.uid AS uid
        """
        result = await self.execute_query(query, {"task_uid": task_uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok([record["uid"] for record in result.value])

    async def dependency_path_exists(
        self, from_uid: str, to_uid: str, rel_type: RelationshipName
    ) -> Result[bool]:
        """Report whether a directed ``rel_type`` path exists from ``from_uid`` to ``to_uid``.

        UNBOUNDED reachability — unlike ``get_transitive_dependencies`` (capped at 10
        for the planner), the cycle guard must see arbitrarily-long chains, or it would
        admit a cycle that closes beyond the cap. Variable-length paths never reuse a
        relationship, so this terminates even on an already-cyclic graph; ``EXISTS``
        short-circuits at the first path found.
        """
        query = f"""
        MATCH (start:Entity {{uid: $from_uid}})
        RETURN EXISTS {{
            MATCH (start)-[:{rel_type}*1..]->(:Entity {{uid: $to_uid}})
        }} AS reachable
        """
        result = await self.execute_query(query, {"from_uid": from_uid, "to_uid": to_uid})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok(False)
        return Result.ok(bool(result.value[0]["reachable"]))


class EventsBackend(_HierarchyMixin[Event], UniversalNeo4jBackend[Event]):
    """
    Domain backend for Event entities.

    Extends UniversalNeo4jBackend[Event] with:
    - _HierarchyMixin: subevent hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_event(uid)             → get_or_fail() wrapper (NotFound as error)
    - get_contributed_goal_uids(uid) → the goals the event contributes to
    - get_user_events(uid)       → alias for inherited list_by_user()
    - get_stats_for_user(uid)    → event count stats (total/scheduled/today)
    - get_goal_links_for_events(…)    → batch map event_uid → contributed goal_uid
    - get_habit_links_for_events(…)   → batch map event_uid → reinforced habit_uid
    - add_attendee/remove_attendee    → (User)-[:ATTENDS]->(Event) pair (ADR-086, staged)
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBEVENT.value,
        inverse_rel=RelationshipName.SUBEVENT_OF.value,
        node_label=NeoLabel.ENTITY,
        domain_name="subevent",
    )

    async def get_event(self, event_id: str) -> Result[Event]:
        """Get event by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(event_id)

    async def get_contributed_goal_uids(self, contributor_uid: str) -> Result[list[str]]:
        """UIDs of the goals the event contributes to (``CONTRIBUTES_TO_GOAL``)."""
        return await _contributed_goal_uids(self, contributor_uid)

    async def get_user_events(self, user_uid: UserUID) -> Result[list[Event]]:
        """Get all events for a user. Alias for list_by_user."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    @safe_backend_operation("get_events_in_range")
    async def get_events_in_range(
        self,
        start_date: str,
        end_date: str,
        user_uid: UserUID | None = None,
        limit: int = 100,
    ) -> Result[list[Event]]:
        """Get events within a date range.

        Args:
            start_date: ISO date string (inclusive).
            end_date: ISO date string (inclusive).
            user_uid: Optional user filter.
            limit: Maximum results.

        Returns:
            Result containing the events.
        """
        user_clause = "AND e.user_uid = $user_uid" if user_uid else ""
        query = f"""
        MATCH (e:Entity)
        WHERE date(left(toString(e.event_date), 10)) >= date($start_date)
          AND date(left(toString(e.event_date), 10)) <= date($end_date)
          {user_clause}
        RETURN e
        ORDER BY e.event_date ASC, e.start_time ASC
        LIMIT $limit
        """
        params: dict[str, object] = {
            "start_date": start_date,
            "end_date": end_date,
            "limit": limit,
        }
        if user_uid:
            params["user_uid"] = user_uid
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["e"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_recurring_events")
    async def get_recurring_events(
        self, user_uid: UserUID | None = None, limit: int = 100
    ) -> Result[list[Event]]:
        """Get events with a recurrence pattern.

        Args:
            user_uid: Optional user filter.
            limit: Maximum results.

        Returns:
            Result containing the recurring events.
        """
        user_clause = "AND e.user_uid = $user_uid" if user_uid else ""
        query = f"""
        MATCH (e:Entity {{entity_type: 'event'}})
        WHERE e.recurrence_pattern IS NOT NULL
          {user_clause}
        RETURN e
        ORDER BY e.event_date ASC
        LIMIT $limit
        """
        params: dict[str, object] = {"limit": limit}
        if user_uid:
            params["user_uid"] = user_uid
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["e"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_events_on_date")
    async def get_events_on_date(
        self, event_date: str, user_uid: UserUID, exclude_uid: str
    ) -> Result[list[Event]]:
        """Get events on a specific date for a user, excluding one event.

        Used for conflict detection.

        Args:
            event_date: ISO date string.
            user_uid: Owner of the events.
            exclude_uid: Event UID to exclude from results.

        Returns:
            Result containing the events.
        """
        query = """
        MATCH (e:Entity)
        WHERE date(left(toString(e.event_date), 10)) = date($event_date)
          AND e.user_uid = $user_uid
          AND e.uid <> $event_uid
          AND NOT e.status IN ['cancelled']
        RETURN e
        """
        result = await self.execute_query(
            query,
            {
                "event_date": event_date,
                "user_uid": user_uid,
                "event_uid": exclude_uid,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["e"]), self.entity_class) for row in (result.value or [])]
        )

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[EventStats]:
        """Count event stats: total, scheduled, today.

        "Today" reads ``event_date``, the event's calendar day, against ``$today``
        — today in the current zone — and leaves out a cancelled event, as the
        Events list's Today tab does. ``start_time`` is a LOCAL TIME — a time of
        day with no date in it.
        """
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.EVENT.value,
            {
                "scheduled": f"n.status = '{EntityStatus.SCHEDULED.value}'",
                "today": (
                    "n.event_date IS NOT NULL"
                    " AND date(left(toString(n.event_date), 10)) = date($today)"
                    " AND NOT coalesce(n.status, '') IN $closed_statuses"
                ),
            },
            extra_params={
                "today": today_in(current_zone()).isoformat(),
                "closed_statuses": sorted(EntityStatus.closed_values()),
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("EventStats", result.value))

    async def count_recent_reschedules(self, user_uid: UserUID) -> Result[int]:
        """Count events rescheduled in the last 30 days.

        ``rescheduled_at`` is written by ``EventsCoreService.update_event`` when an
        update moves ``event_date``: an aware UTC instant stored as an ISO string, so
        ``datetime()`` reads it as the true moment and the window is measured against
        the database's clock.
        """
        query = """
        MATCH (e:Entity {user_uid: $user_uid, entity_type: 'event'})
        WHERE e.rescheduled_at IS NOT NULL
          AND datetime(e.rescheduled_at) >= datetime() - duration('P30D')
        RETURN count(e) as reschedule_count
        """
        result = await self.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        row = result.value[0] if result.value else {}
        return Result.ok(row.get("reschedule_count", 0) if isinstance(row, dict) else 0)

    async def count_events_in_date_range(
        self, user_uid: UserUID, start_date: str, end_date: str
    ) -> Result[int]:
        """Count events in a date range."""
        query = """
        MATCH (e:Entity {user_uid: $user_uid, entity_type: 'event'})
        WHERE date(left(toString(e.event_date), 10)) >= date($start_date) AND date(left(toString(e.event_date), 10)) <= date($end_date)
        RETURN count(e) as event_count
        """
        result = await self.execute_query(
            query, {"user_uid": user_uid, "start_date": start_date, "end_date": end_date}
        )
        if result.is_error:
            return Result.fail(result)
        row = result.value[0] if result.value else {}
        return Result.ok(row.get("event_count", 0) if isinstance(row, dict) else 0)

    async def get_goal_celebration_stats(
        self, user_uid: UserUID, start_date: str
    ) -> Result[dict[str, Any]]:
        """Aggregate completed events that celebrate goals since ``start_date``.

        Graph-native: counts events with a ``(Event)-[:CELEBRATES_GOAL]->(Goal)``
        edge rather than reading a property. Returns total completed events, the
        count celebrating ≥1 goal, and the distinct goal uids celebrated.
        """
        query = """
        MATCH (e:Entity {user_uid: $user_uid, entity_type: 'event', status: 'completed'})
        WHERE date(left(toString(e.event_date), 10)) >= date($start_date)
        OPTIONAL MATCH (e)-[:CELEBRATES_GOAL]->(g:Goal)
        RETURN count(DISTINCT e) AS total_completed,
               count(DISTINCT CASE WHEN g IS NOT NULL THEN e.uid END) AS milestone_count,
               collect(DISTINCT g.uid) AS goal_uids_raw
        """
        result = await self.execute_query(query, {"user_uid": user_uid, "start_date": start_date})
        if result.is_error:
            return Result.fail(result)
        row = result.value[0] if result.value else {}
        goal_uids = [uid for uid in (row.get("goal_uids_raw") or []) if uid is not None]
        return Result.ok(
            {
                "total_completed": int(row.get("total_completed", 0) or 0),
                "milestone_count": int(row.get("milestone_count", 0) or 0),
                "goal_uids": goal_uids,
            }
        )

    async def get_habit_links_for_events(self, event_uids: list[str]) -> Result[dict[str, str]]:
        """Map event_uid → reinforced habit_uid for the given events (batch).

        Reverse-lookup of the REINFORCES_HABIT edge, used to enrich events with
        their derived ``reinforces_habit_uid`` field on fallback (non-rich) paths.
        """
        return await _edge_map_single(
            self, "event", RelationshipName.REINFORCES_HABIT.value, event_uids
        )

    async def get_goal_links_for_events(
        self, event_uids: list[str]
    ) -> Result[dict[str, list[str]]]:
        """Map event_uid → list of contributed goal_uids for the given events (batch).

        Batch-lookup of the CONTRIBUTES_TO_GOAL edge, used to enrich events with
        their derived ``contributes_to_goal_uid`` field for scoring. Returns all
        linked goals per event so the enricher can prefer active ones.
        """
        return await _edge_map_multi(
            self, "event", RelationshipName.CONTRIBUTES_TO_GOAL.value, event_uids
        )

    # ------------------------------------------------------------------
    # Attendance (ADR-086) — the dedicated (User)-[:ATTENDS]->(Event) pair.
    # STAGED: no route reaches the service triple that calls these yet.
    # ------------------------------------------------------------------

    async def add_attendee(
        self,
        event_uid: str,
        attendee_uid: UserUID,
        actor_uid: UserUID,
        role: str,
        status: str,
        set_status_on_match: bool = False,
    ) -> Result[str]:
        """Upsert the ``(User)-[:ATTENDS]->(Event)`` edge (idempotent MERGE).

        The GroupBackend.add_member shape applied to attendance (ADR-086):
        ``joined_at``/``added_by``/``role``/``status`` are set ``ON CREATE`` only —
        re-adding never rewrites ``joined_at`` (it records when the edge was first
        created, i.e. the invite or self-add moment). ``set_status_on_match=True``
        additionally transitions an *existing* edge's ``status`` — the target user
        accepting their own attendance (the only actor allowed to transition; the
        service layer enforces the consent state machine before calling this).

        Returns the edge's status after the write.
        """
        on_match_clause = "ON MATCH SET r.status = $status" if set_status_on_match else ""
        query = f"""
        MATCH (u:User {{uid: $attendee_uid}})
        MATCH (e:{self.label} {{uid: $event_uid}})
        MERGE (u)-[r:{RelationshipName.ATTENDS.value}]->(e)
        ON CREATE SET r.joined_at = datetime($now),
                      r.added_by = $actor_uid,
                      r.role = $role,
                      r.status = $status
        {on_match_clause}
        RETURN r.status AS status
        """
        result = await self.execute_query(
            query,
            {
                "attendee_uid": attendee_uid,
                "event_uid": event_uid,
                "actor_uid": actor_uid,
                "role": role,
                "status": status,
                "now": datetime.now().isoformat(),
            },
        )
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(Errors.not_found("User or Event", f"{attendee_uid} / {event_uid}"))
        return Result.ok(str(result.value[0]["status"]))

    async def remove_attendee(
        self,
        event_uid: str,
        attendee_uid: UserUID,
        only_if_status: str | None = None,
    ) -> Result[bool]:
        """Delete the ``(User)-[:ATTENDS]->(Event)`` edge.

        With ``only_if_status`` the delete is guarded to edges in that status —
        the organizer's revoke path may only remove a still-``invited`` edge
        (ADR-086); the target's own removal passes ``None`` (any status).

        Returns whether an edge was deleted (``False`` when absent or guarded out).
        """
        status_clause = "WHERE r.status = $only_if_status" if only_if_status else ""
        query = f"""
        MATCH (u:User {{uid: $attendee_uid}})-[r:{RelationshipName.ATTENDS.value}]->(e:{self.label} {{uid: $event_uid}})
        {status_clause}
        DELETE r
        RETURN count(r) AS deleted
        """
        params: dict[str, object] = {"attendee_uid": attendee_uid, "event_uid": event_uid}
        if only_if_status:
            params["only_if_status"] = only_if_status
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        row = result.value[0] if result.value else {}
        deleted = int(row.get("deleted", 0) or 0) if isinstance(row, dict) else 0
        return Result.ok(deleted > 0)


class ChoicesBackend(_HierarchyMixin[Choice], UniversalNeo4jBackend[Choice]):
    """
    Domain backend for Choice entities.

    Extends UniversalNeo4jBackend[Choice] with:
    - _HierarchyMixin: subchoice hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_choice(uid)                      → get_or_fail() wrapper (NotFound as error)
    - get_user_choices(uid)                → alias for inherited list_by_user()
    - get_stats_for_user(uid)              → choice count stats (total/pending/decided)

    Pending and decided are the model's predicates (``Choice.is_pending`` /
    ``Choice.is_decided``), composed from ``query/cypher/choice_fragments.py``.
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBCHOICE.value,
        inverse_rel=RelationshipName.SUBCHOICE_OF.value,
        node_label=NeoLabel.ENTITY,
        domain_name="subchoice",
        entity_type=EntityType.CHOICE,
    )

    async def get_choice(self, choice_id: str) -> Result[Choice]:
        """Get choice by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(choice_id)

    async def get_user_choices(self, user_uid: UserUID) -> Result[list[Choice]]:
        """Get all choices for a user. Alias for list_by_user."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[ChoiceStats]:
        """Count choice stats: total, pending, decided."""
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.CHOICE.value,
            {
                "pending": build_choice_pending_predicate("n"),
                "decided": build_choice_decided_predicate("n"),
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("ChoiceStats", result.value))

    @safe_backend_operation("get_pending_choices")
    async def get_pending_choices(
        self, user_uid: UserUID, limit: int = 100
    ) -> Result[list[Choice]]:
        """Get the choices a user has yet to decide (``Choice.is_pending``).

        Args:
            user_uid: Owner of the choices.
            limit: Maximum results.

        Returns:
            Result containing the choices.
        """
        query = f"""
        MATCH (c:Entity {{entity_type: 'choice'}})
        WHERE c.user_uid = $user_uid
          AND {build_choice_pending_predicate("c")}
        RETURN c
        ORDER BY datetime(c.decision_deadline) ASC, datetime(c.created_at) DESC
        LIMIT $limit
        """
        result = await self.execute_query(query, {"user_uid": user_uid, "limit": limit})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["c"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_choices_needing_decision")
    async def get_choices_needing_decision(
        self, user_uid: UserUID, end_date: str
    ) -> Result[list[Choice]]:
        """Get the pending choices whose decision is due by a deadline.

        Args:
            user_uid: Owner of the choices.
            end_date: ISO date string — choices whose deadline falls on this day
                or before it, in the current zone.

        Returns:
            Result containing the choices.
        """
        query = f"""
        MATCH (c:Entity {{entity_type: 'choice'}})
        WHERE c.user_uid = $user_uid
          AND datetime(c.decision_deadline) < datetime($end_bound)
          AND {build_choice_pending_predicate("c")}
        RETURN c
        ORDER BY datetime(c.decision_deadline) ASC
        """
        last_day = date.fromisoformat(end_date[:10])
        _, end_bound = stored_day_bounds(last_day, last_day, current_zone())
        result = await self.execute_query(
            query, {"user_uid": user_uid, "end_bound": end_bound.isoformat()}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["c"]), self.entity_class) for row in (result.value or [])]
        )


class PrinciplesBackend(_HierarchyMixin[Principle], UniversalNeo4jBackend[Principle]):
    """
    Domain backend for Principle entities.

    Extends UniversalNeo4jBackend[Principle] with:
    - _HierarchyMixin: subprinciple hierarchy (get children/parent/hierarchy, create/remove, cycle detection)
    - get_principle(uid)                        → get_or_fail() wrapper (NotFound as error)
    - get_user_principles(uid)                  → alias for inherited list_by_user()
    - get_stats_for_user(uid)                   → principle count stats (total/core/active)
    """

    _hierarchy_config = HierarchyConfig(
        forward_rel=RelationshipName.HAS_SUBPRINCIPLE.value,
        inverse_rel=RelationshipName.SUBPRINCIPLE_OF.value,
        node_label=NeoLabel.PRINCIPLE,
        domain_name="subprinciple",
    )

    async def get_principle(self, principle_uid: str) -> Result[Principle]:
        """Get principle by ID. Returns error if not found (contrast with get() → None)."""
        return await self.get_or_fail(principle_uid)

    async def get_user_principles(self, user_uid: UserUID) -> Result[list[Principle]]:
        """Get all principles for a user. Alias for list_by_user."""
        return await self.list_by_user(user_uid, limit=QueryLimit.MAXIMUM)

    async def get_stats_for_user(self, user_uid: UserUID) -> Result[PrincipleStats]:
        """Count principle stats: total, core, active.

        Active is the Principles list's Active tab: a status that is not terminal.
        """
        result = await _count_user_stats(
            self,
            user_uid,
            EntityType.PRINCIPLE.value,
            {
                "core": f"n.strength = '{PrincipleStrength.CORE.value}'",
                "active": "NOT coalesce(n.status, '') IN $terminal_statuses",
            },
            extra_params={"terminal_statuses": _TERMINAL_STATUSES},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(cast("PrincipleStats", result.value))

    @safe_backend_operation("get_user_items_in_range")
    async def get_user_items_in_range(
        self,
        user_uid: UserUID,
        start_date: date,
        end_date: date,
        include_completed: bool = False,
    ) -> Result[list[Principle]]:
        """Get principles adopted within a date range.

        A principle's status lifecycle (ACTIVE / PAUSED / ARCHIVED) has no completed
        state: here "completed" means a principle no longer held — an archived one.

        Args:
            user_uid: Owner of the principles.
            start_date: Lower bound on adopted_date (inclusive).
            end_date: Upper bound on adopted_date (inclusive).
            include_completed: When True, archived principles are included.

        Returns:
            Result containing principles adopted in the given range.
        """
        query = """
        MATCH (n:Principle)
        WHERE n.user_uid = $user_uid
          AND date(left(toString(n.adopted_date), 10)) >= date($start_date)
          AND date(left(toString(n.adopted_date), 10)) <= date($end_date)
        """
        if not include_completed:
            query += "  AND NOT coalesce(n.status, '') IN $terminal_statuses\n"
        query += """
        RETURN n
        ORDER BY datetime(n.created_at) DESC
        LIMIT $limit
        """
        params: dict[str, object] = {
            "user_uid": user_uid,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "limit": 1000,
            "terminal_statuses": _TERMINAL_STATUSES,
        }
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["n"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_principles_needing_review")
    async def get_principles_needing_review(
        self,
        cutoff_date: str,
        user_uid: UserUID | None = None,
        limit: int = 100,
        prioritize_never_reviewed: bool = False,
    ) -> Result[list[Principle]]:
        """Get active principles whose last_review_date is before cutoff.

        Args:
            cutoff_date: ISO date string — principles reviewed before this are included.
            user_uid: Optional user filter.
            limit: Maximum results.
            prioritize_never_reviewed: If True, never-reviewed principles sort first.

        Returns:
            Result containing the principles.
        """
        user_clause = "AND p.user_uid = $user_uid" if user_uid else ""
        if prioritize_never_reviewed:
            order_clause = """
            ORDER BY
                CASE WHEN p.last_review_date IS NULL THEN 0 ELSE 1 END,
                p.last_review_date ASC
            """
        else:
            order_clause = "ORDER BY p.last_review_date ASC"

        query = f"""
        MATCH (p:Principle)
        WHERE NOT coalesce(p.status, '') IN $dormant_statuses
          AND (p.last_review_date IS NULL
               OR date(left(toString(p.last_review_date), 10)) < date($cutoff_date))
          {user_clause}
        RETURN p
        {order_clause}
        LIMIT $limit
        """
        params: dict[str, object] = {
            "cutoff_date": cutoff_date,
            "limit": limit,
            "dormant_statuses": _PRINCIPLE_DORMANT_STATUSES,
        }
        if user_uid:
            params["user_uid"] = user_uid
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["p"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_principles_due_for_review")
    async def get_principles_due_for_review(
        self,
        cutoff_date: str,
        user_uid: UserUID | None = None,
        limit: int = 100,
    ) -> Result[list[Principle]]:
        """Get active principles due for review (last_review_date <= cutoff).

        Unlike get_principles_needing_review (strict <), this uses <= for
        "due soon" semantics.

        Args:
            cutoff_date: ISO date string.
            user_uid: Optional user filter.
            limit: Maximum results.

        Returns:
            Result containing the principles.
        """
        user_clause = "AND p.user_uid = $user_uid" if user_uid else ""
        query = f"""
        MATCH (p:Principle)
        WHERE NOT coalesce(p.status, '') IN $dormant_statuses
          AND (p.last_review_date IS NULL
               OR date(left(toString(p.last_review_date), 10)) <= date($cutoff_date))
          {user_clause}
        RETURN p
        ORDER BY p.last_review_date ASC
        LIMIT $limit
        """
        params: dict[str, object] = {
            "cutoff_date": cutoff_date,
            "limit": limit,
            "dormant_statuses": _PRINCIPLE_DORMANT_STATUSES,
        }
        if user_uid:
            params["user_uid"] = user_uid
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["p"]), self.entity_class) for row in (result.value or [])]
        )

    @safe_backend_operation("get_related_principles_by_traversal")
    async def get_related_principles_by_traversal(
        self, uid: str, depth: int, limit: int = 10
    ) -> Result[list[Principle]]:
        """Get the source principle's owner's principles related to it via RELATED_TO.

        The traversal reaches up to ``depth`` hops; a principle another user owns
        is never answered, though an edge reaches it.

        Args:
            uid: Source principle UID.
            depth: Maximum traversal depth (clamped 1-5).
            limit: Maximum results.

        Returns:
            Result containing the related principles.
        """
        depth = max(1, min(depth, 5))
        query = f"""
        MATCH (source:Principle {{uid: $uid}})
        OPTIONAL MATCH (source)-[:{RelationshipName.RELATED_TO.value}*1..{depth}]-(related:Principle)
        WHERE NOT coalesce(related.status, '') IN $terminal_statuses
          AND related.uid <> $uid
          AND related.user_uid = source.user_uid
        WITH DISTINCT related
        WHERE related IS NOT NULL
        RETURN related
        ORDER BY related.strength DESC
        LIMIT $limit
        """
        result = await self.execute_query(
            query, {"uid": uid, "limit": limit, "terminal_statuses": _TERMINAL_STATUSES}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                from_neo4j_node(dict(row["related"]), self.entity_class)
                for row in (result.value or [])
            ]
        )

    @safe_backend_operation("get_principles_by_category")
    async def get_principles_by_category(
        self, category: str, exclude_uid: str, limit: int = 10
    ) -> Result[list[Principle]]:
        """Get the active principles in a category that the excluded principle's owner holds.

        Args:
            category: The ``principle_category`` value to match.
            exclude_uid: The principle whose owner is read; never answered itself.
            limit: Maximum results.

        Returns:
            Result containing the principles.
        """
        query = """
        MATCH (source:Principle {uid: $uid})
        MATCH (p:Principle)
        WHERE p.principle_category = $category
          AND p.user_uid = source.user_uid
          AND p.uid <> $uid
          AND NOT coalesce(p.status, '') IN $terminal_statuses
        RETURN p
        ORDER BY p.strength DESC
        LIMIT $limit
        """
        result = await self.execute_query(
            query,
            {
                "category": category,
                "uid": exclude_uid,
                "limit": limit,
                "terminal_statuses": _TERMINAL_STATUSES,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["p"]), self.entity_class) for row in (result.value or [])]
        )

    async def get_principle_choice_outcomes(
        self, principle_uid: str, user_uid: UserUID
    ) -> Result[PrincipleChoiceOutcomes]:
        """How the user's choices this principle informs turned out, all time, whichever
        page made the link. A principle that informs none is the zero tally."""
        query = f"""
        MATCH (principle:Principle {{uid: $principle_uid}})
        OPTIONAL MATCH (principle)-[:{RelationshipName.INFORMS_CHOICE.value}]->(choice:Choice)
        WHERE choice.user_uid = $user_uid
        WITH collect(DISTINCT choice) AS guided
        RETURN {{{build_choice_outcome_tally("guided")}}} AS outcomes
        """
        result = await self.execute_query(
            query, {"principle_uid": principle_uid, "user_uid": user_uid}
        )
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok(PrincipleChoiceOutcomes())
        return Result.ok(PrincipleChoiceOutcomes.from_row(result.value[0]["outcomes"]))


if TYPE_CHECKING:
    # mypy holds each backend to the protocol its services type against, signatures
    # included. Its runtime twin: tests/unit/adapters/test_backend_protocol_conformance.py.
    _TASKS_IS_ITS_PROTOCOL: type[TasksOperations] = TasksBackend
    _GOALS_IS_ITS_PROTOCOL: type[GoalsOperations] = GoalsBackend
    _HABITS_IS_ITS_PROTOCOL: type[HabitsOperations] = HabitsBackend
    _EVENTS_IS_ITS_PROTOCOL: type[EventsOperations] = EventsBackend
    _CHOICES_IS_ITS_PROTOCOL: type[ChoicesOperations] = ChoicesBackend
    _PRINCIPLES_IS_ITS_PROTOCOL: type[PrinciplesOperations] = PrinciplesBackend
