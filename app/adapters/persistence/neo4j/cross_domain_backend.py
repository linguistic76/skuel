"""
Cross-Domain Backend
====================

Read-only backend for cross-domain analytics, queries, and graph intelligence.
Does NOT extend UniversalNeo4jBackend — takes a Neo4jQueryExecutor directly.

Shared by CrossDomainAnalyticsService, CrossDomainQueryService and
GraphIntelligenceService. Every analytics figure here is derived from the source
facts on the read that serves it; the backend writes nothing.

See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j._backend_helpers import to_native_datetime
from adapters.persistence.neo4j.query import build_domain_context_with_paths
from adapters.persistence.neo4j.query.cypher import (
    CURRICULUM_COMPOSITION_EDGES,
    build_far_node_clause,
    build_knowledge_read_clause,
    build_publication_clause,
)
from adapters.persistence.neo4j.query.cypher.habit_fragments import (
    build_completion_in_window_predicate,
    build_habit_window_completion_stamps,
)
from core.models.enums import EntityStatus, EntityType
from core.models.enums.curriculum_enums import EnrollmentStatus
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.principle_enums import AlignmentLevel
from core.models.relationship_names import RelationshipName
from core.ports.query_types import (
    AccountMonthRow,
    EntityTypeRow,
    HabitAnalyticsRow,
    JournalEntryRow,
    LearningVelocityRow,
    PrerequisiteGraphRow,
    PresenceMonthRow,
    ProductivityAnalyticsRow,
    SelCategoryRow,
    UserKnowledgeChannelRow,
)
from core.utils.neo4j_temporal import convert_neo4j_date
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import stored_day_bounds
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from core.models.query_types import QueryIntent


# Explicit-intent edge lenses, keyed by QueryIntent value. Lifted verbatim from the
# retired per-intent hard-coded clauses in graph_context_query_builder (direction-aware
# bucketing fold) so an explicit-intent caller (e.g. Tasks "dependencies"→PREREQUISITE,
# "practice"→PRACTICE) keeps its exact edge slice over the shared producer. A generic
# intent (RELATIONSHIP/EXPLORATORY/SPECIFIC/AGGREGATION) is absent here → empty set →
# the producer traverses every edge type. Registry-sourced callers bypass this map.
_INTENT_EDGE_SETS: dict[str, list[str]] = {
    # "hierarchical" used to read ["HAS_CHILD", "PARENT_OF", "CHILD_OF"]. None of
    # the three is a live edge: PARENT_OF and CHILD_OF are not RelationshipName
    # members at all, and HAS_CHILD — though registered, and declared Task→Task
    # in TASKS_CONFIG — has no writer anywhere, not even a docstring example. The
    # live parent→child vocabulary is the six HAS_SUB* edges written by
    # _HierarchyMixin.create_hierarchy_relationship, plus HAS_STEP and ORGANIZES
    # (findings §8; same list as CollabBackend.get_siblings).
    "hierarchical": [
        "HAS_SUBTASK",
        "HAS_SUBGOAL",
        "HAS_SUBHABIT",
        "HAS_SUBEVENT",
        "HAS_SUBCHOICE",
        "HAS_SUBPRINCIPLE",
        "HAS_STEP",
        "ORGANIZES",
    ],
    "prerequisite": ["REQUIRES_KNOWLEDGE", "PREREQUISITE_FOR", "ENABLES"],
    # "practice" used to read ["PRACTICES", "REINFORCES", "APPLIES_KNOWLEDGE"].
    # Neither of the first two is a RelationshipName member nor exists in the
    # live graph — PRACTICES was the writer-less Event→Ku edge retired in the
    # 2026-07-10 audit — so any alternation built from the old list matched only
    # its third arm. This is a Python list rather than a Cypher string, so
    # SKUEL030 cannot see it and it carried no baseline pair (findings §13).
    #
    # REINFORCES repoints to REINFORCES_KNOWLEDGE, NOT REINFORCES_HABIT. Both
    # are registered and live, but they are different edges: REINFORCES_HABIT is
    # (Task|Event)->Habit, while REINFORCES_KNOWLEDGE is Habit->Ku — the
    # knowledge-practice edge HABITS_CONFIG maps and link_habit_to_knowledge
    # writes. This lens finds practice context FOR knowledge, so it must pair
    # with APPLIES_KNOWLEDGE exactly as the canonical
    # `APPLIES_KNOWLEDGE|REINFORCES_KNOWLEDGE` alternation does elsewhere
    # (user_context_queries.py:280, curriculum_backends.py:272). Picking the
    # habit arm would have omitted reinforcing habits while pulling in unrelated
    # task/event→habit links (Codex P2 on #737).
    "practice": ["REINFORCES_KNOWLEDGE", "APPLIES_KNOWLEDGE"],
    "goal_achievement": [
        "SUPPORTS_GOAL",
        "REQUIRES_KNOWLEDGE",
        "SUBGOAL_OF",
        "CONTRIBUTES_TO_GOAL",
    ],
}


# ============================================================================
# MODULE-LEVEL CYPHER CONSTANTS (moved from CrossDomainQueryService)
# ============================================================================

_PRINCIPLE_ALIGNMENT_EVIDENCE_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(p:Entity {{uid: $principle_uid, entity_type: 'principle'}})

CALL (p, u) {{
  MATCH (u)-[:{RelationshipName.OWNS.value}]->(g:Entity {{entity_type: 'goal'}})
  WHERE (p)-[:{RelationshipName.SUPPORTS_GOAL.value}]->(g)
  RETURN collect(DISTINCT {{uid: g.uid, title: g.title}}) AS aligned_goals
}}

CALL (p, u) {{
  MATCH (u)-[:{RelationshipName.OWNS.value}]->(h:Entity {{entity_type: 'habit'}})
  WHERE (p)-[:{RelationshipName.INSPIRES_HABIT.value}]->(h)
     OR (h)-[:{RelationshipName.EMBODIES_PRINCIPLE.value}]->(p)
  RETURN collect(DISTINCT {{uid: h.uid, title: h.title}}) AS aligned_habits
}}

RETURN aligned_goals, aligned_habits
"""

_TASKS_APPLYING_KNOWLEDGE_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(t:Entity {{entity_type: 'task'}})
MATCH (t)-[r:{RelationshipName.APPLIES_KNOWLEDGE.value}|{RelationshipName.REQUIRES_KNOWLEDGE.value}]->(:Entity {{uid: $knowledge_uid}})
RETURN t.uid AS uid, t.title AS title, type(r) AS rel
LIMIT $limit
"""

_GOALS_FOR_TASKS_BATCH_QUERY = f"""
UNWIND $task_uids AS task_uid
MATCH (t:Entity {{uid: task_uid, entity_type: 'task'}})
OPTIONAL MATCH (t)-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(g:Entity {{entity_type: 'goal'}})
WITH task_uid, collect(DISTINCT g) AS goal_nodes
RETURN task_uid AS task_uid,
       [x IN goal_nodes WHERE x IS NOT NULL | {{uid: x.uid, title: x.title}}] AS goals
"""

# A contributing task is open unless it is done, out, or failed — the statuses a task
# stays in once its work is over. DRAFT and POSTPONED are open: the task is still part
# of the goal's plan.
_CLOSED_TASK_STATUSES: list[str] = [
    EntityStatus.COMPLETED.value,
    EntityStatus.CANCELLED.value,
    EntityStatus.FAILED.value,
]

_COUNT_ACTIVE_TASKS_FOR_GOAL_QUERY = f"""
MATCH (t:Entity {{entity_type: 'task'}})-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(g:Entity {{uid: $goal_uid, entity_type: 'goal'}})
WHERE NOT coalesce(t.status, '') IN $closed_statuses
RETURN count(DISTINCT t) AS count
"""

# Each active habit's adherence and at-risk inputs — its window completion
# stamps, cadence, creation and last-completion stamps, schedule end — beside the KUs it
# reinforces. The rate is derived in Python (habit_adherence), never read off
# the node.
_HABIT_KNOWLEDGE_REINFORCEMENT_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(h:Entity {{entity_type: 'habit'}})
WHERE h.status = $active_status
WITH u, h, {build_habit_window_completion_stamps("u", "h", start_param="start_bound", end_param="end_bound")} AS completion_stamps
OPTIONAL MATCH (h)-[:{RelationshipName.REINFORCES_KNOWLEDGE.value}]->(ku:Entity {{entity_type: 'ku'}})
RETURN h.uid AS habit_uid,
       h.current_streak AS current_streak,
       h.status AS status,
       h.recurrence_pattern AS recurrence_pattern,
       h.target_days_per_week AS target_days_per_week,
       h.created_at AS created_at,
       h.started_at AS started_at,
       h.last_completed AS last_completed,
       h.recurrence_end_date AS recurrence_end_date,
       completion_stamps,
       collect(ku.uid) AS ku_uids
"""

# The six activity→knowledge channels the Knowledge Substance Philosophy weights,
# UNWINDOWED and status-blind. This is deliberately NOT the MEGA-QUERY's rollup:
# that one exists for planning and admits a row only if it is currently open or
# was touched inside the context window — and unevenly, so an ACTIVE habit counts
# at any age while an event older than the window vanishes entirely. Substance is
# a cumulative quantity (a task you completed last year still applied the
# knowledge), so it cannot be sourced from a planning window.
#
# Channel is keyed on the ACTIVITY's entity_type, not on the edge: tasks, events
# and entries all travel over APPLIES_KNOWLEDGE and are told apart only by what
# sits at the tail.
#
# PathStep targets bridge to the Kus they compose over the canonical triple —
# the same three edges KuBackend.increment_substance fans substance out along and
# PsIntelligenceBackend.fetch_taught_ku* reads back. Matching a narrower set
# here would credit the learner for fewer Kus than the step's own composition
# claims, which reads as "you never applied this" on knowledge they did apply.
# ``$ku_entity_type`` is a parameter, not an interpolated literal: the edge types
# above sit in IDENTIFIER position and must be interpolated, but this one is a
# VALUE compared against a property (CYP003). It is EntityType.KU.value rather
# than 'ku' so a re-normalised discriminator moves both halves at once.
_USER_KNOWLEDGE_CHANNELS_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(a:Entity)
WHERE a.entity_type IN $activity_types
MATCH (a)-[:{RelationshipName.APPLIES_KNOWLEDGE.value}
          |{RelationshipName.REINFORCES_KNOWLEDGE.value}
          |{RelationshipName.INFORMED_BY_KNOWLEDGE.value}
          |{RelationshipName.GROUNDED_IN_KNOWLEDGE.value}]->(target:Entity)
WITH a, collect(DISTINCT target) AS targets
RETURN a.entity_type AS entity_type,
       a.uid AS activity_uid,
       [n IN targets WHERE n.entity_type = $ku_entity_type | n.uid] +
       reduce(acc = [], p IN targets |
              acc + [(p)-[:{CURRICULUM_COMPOSITION_EDGES}]->(k:Entity)
                     WHERE k.entity_type = $ku_entity_type | k.uid])
       AS ku_uids
"""


def _to_prerequisite_graph_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[PrerequisiteGraphRow]:
    """Project raw rows onto PrerequisiteGraphRow (KeyError on alias drift)."""
    return [
        {
            "uid": str(row["uid"]),
            "prerequisites": [str(uid) for uid in row["prerequisites"]],
        }
        for row in records
    ]


def _to_entity_type_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[EntityTypeRow]:
    """Project raw rows onto EntityTypeRow (KeyError on alias drift)."""
    return [
        {
            "uid": str(row["uid"]),
            "entity_type": None if row["entity_type"] is None else str(row["entity_type"]),
        }
        for row in records
    ]


def _to_sel_category_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[SelCategoryRow]:
    """Project raw rows onto SelCategoryRow (KeyError on alias drift).

    Indexing each alias turns a renamed RETURN into a failed ``Result`` at
    the boundary instead of a silently-empty category map downstream.
    """
    return [
        {
            "uid": str(row["uid"]),
            "sel_category": str(row["sel_category"]),
        }
        for row in records
    ]


def _to_user_knowledge_channel_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[UserKnowledgeChannelRow]:
    """Project raw rows onto UserKnowledgeChannelRow (KeyError on alias drift).

    The annotation alone would be an unchecked claim — nothing statically links a
    Cypher alias to a TypedDict key, so a renamed RETURN would type-check while
    the consumer read the missing key as "this learner applied nothing". Indexing
    each alias here turns that into a failed ``Result`` at the boundary.
    """
    return [
        {
            "entity_type": str(row["entity_type"]),
            "activity_uid": str(row["activity_uid"]),
            "ku_uids": [str(uid) for uid in (row["ku_uids"] or []) if uid],
        }
        for row in records
        if row["activity_uid"]
    ]


def _to_journal_entry_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[JournalEntryRow]:
    """Project raw rows onto JournalEntryRow (KeyError on alias drift).

    Same contract as ``_to_user_knowledge_channel_rows``: the annotation alone
    would be an unchecked claim, since nothing statically links a Cypher alias
    to a TypedDict key. ``metadata`` is a Cypher map literal, so its three keys
    are always present on the row — null, not absent — and are carried through
    as-is rather than defaulted, so "no title" stays distinguishable from "".
    """
    return [
        {
            "uid": str(row["uid"]),
            "processed_content": str(row["processed_content"] or ""),
            "metadata": {
                "title": row["metadata"]["title"],
                "summary": row["metadata"]["summary"],
                "themes": row["metadata"]["themes"],
            },
            "created_at": str(row["created_at"]),
        }
        for row in records
        if row["uid"]
    ]


def _to_productivity_analytics_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[ProductivityAnalyticsRow]:
    """Project raw rows onto ProductivityAnalyticsRow (KeyError on alias drift).

    Same contract as the projectors above: nothing statically links a Cypher
    alias to a TypedDict key, so a renamed RETURN would type-check while the
    rate read the missing key as 0 — a confident zero velocity, never an error.
    The two days arrive as Neo4j ``Date`` values (or null) and leave as the
    Python ``date`` a task's ``completion_date`` is.
    """
    return [
        {
            "tasks_completed": int(row["tasks_completed"]),
            "completed_in_window": int(row["completed_in_window"]),
            "first_completed_on": convert_neo4j_date(row["first_completed_on"]),
            "last_completed_on": convert_neo4j_date(row["last_completed_on"]),
        }
        for row in records
    ]


def _to_habit_analytics_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[HabitAnalyticsRow]:
    """Project raw rows onto HabitAnalyticsRow (KeyError on alias drift).

    The sibling of ``_to_productivity_analytics_rows`` — and deliberately a
    *different* row type. The two reads name their numerators differently
    (``completed_in_window`` vs ``completions_in_window``), and a shared
    ``dict[str, Any]`` let a caller read the wrong one as a silent 0; two
    TypedDicts make that a type error. The two moments arrive as Neo4j
    ``DateTime`` values (or null) and leave as aware Python ``datetime``s.
    """
    return [
        {
            "total_completions": int(row["total_completions"]),
            "completions_in_window": int(row["completions_in_window"]),
            "first_completed_at": to_native_datetime(row["first_completed_at"]),
            "last_completed_at": to_native_datetime(row["last_completed_at"]),
        }
        for row in records
    ]


def _to_learning_velocity_rows(
    records: list[dict[str, Any]],  # boundary: raw neo4j-driver rows (AsyncResult.data())
) -> list[LearningVelocityRow]:
    """Project raw rows onto LearningVelocityRow (KeyError on alias drift)."""
    return [
        {
            "total_kus": int(row["total_kus"]),
            "recent_kus": int(row["recent_kus"]),
            "total_hours": None if row["total_hours"] is None else float(row["total_hours"]),
            "paths_completed": int(row["paths_completed"]),
        }
        for row in records
    ]


# A principle informing the user's choice is read only if it is the user's own or published
# shared content — the far-node wall every reader of the edge composes.
_ADHERENCE_PRINCIPLE_WALL, _ADHERENCE_PRINCIPLE_WALL_PARAMS = build_far_node_clause("p", "[u.uid]")

_CHOICE_PRINCIPLE_ADHERENCE_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(c:Entity {{entity_type: 'choice'}})
WHERE datetime(c.created_at) >= datetime() - duration({{days: $period_days}})

OPTIONAL MATCH (p:Entity {{entity_type: 'principle'}})-[:{RelationshipName.INFORMS_CHOICE.value}]->(c)
WHERE {_ADHERENCE_PRINCIPLE_WALL}

WITH c,
     collect(DISTINCT p.uid) AS principle_uids,
     CASE WHEN count(p) > 0 THEN 1 ELSE 0 END AS is_aligned

RETURN
    count(c) AS total_choices,
    sum(is_aligned) AS aligned_count,
    collect({{
        choice_uid: c.uid,
        principles: principle_uids,
        satisfaction: c.satisfaction_score
    }}) AS choice_details
"""

_EVENT_IMPACT_BATCH_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(e:Entity {{entity_type: 'event'}})
WHERE e.status IN ['scheduled', 'active']
  AND date(left(toString(e.event_date), 10)) >= date($start_date)
  AND date(left(toString(e.event_date), 10)) <= date($end_date)
OPTIONAL MATCH (e)-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(g:Entity {{entity_type: 'goal'}})
OPTIONAL MATCH (e)-[:{RelationshipName.APPLIES_KNOWLEDGE.value}]->(k:Entity {{entity_type: 'ku'}})
RETURN e.uid AS event_uid,
       count(DISTINCT g) AS goal_count,
       count(DISTINCT k) AS knowledge_count
"""

_CHOICE_CONFLICT_COUNT_QUERY = f"""
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(c:Entity {{entity_type: 'choice'}})
WHERE datetime(c.created_at) >= datetime() - duration({{days: 30}})
MATCH (c)-[:{RelationshipName.CONFLICTS_WITH_PRINCIPLE.value}]->(:Entity {{entity_type: 'principle'}})
RETURN count(DISTINCT c) AS conflict_count
"""

# Rolling 7-day embodiment rate per principle: for each supplied principle UID,
# find the user-owned habits that EMBODY it, then count HabitCompletions in
# the cutoff window. Return raw counts so the service layer computes the rate
# and clamps to [0, 1]. Principles with no embodying habits are dropped from
# the result (caller should default to 0.0).
_EMBODIMENT_RATES_7D_QUERY = f"""
UNWIND $principle_uids AS pid
MATCH (u:User {{uid: $user_uid}})-[:{RelationshipName.OWNS.value}]->(h:Habit)
      -[:{RelationshipName.EMBODIES_PRINCIPLE.value}]->(p:Principle {{uid: pid}})
WITH pid, collect(DISTINCT h.uid) AS habit_uids
OPTIONAL MATCH (hc:HabitCompletion)
WHERE hc.habit_uid IN habit_uids
  AND datetime(hc.completed_at) >= datetime($cutoff)
RETURN pid AS principle_uid,
       size(habit_uids) AS habit_count,
       count(hc) AS completion_count
"""

# Local alias for the enum used within this backend's queries.
# (FULL_ALIGNMENT_CONNECTION_COUNT moved to core.constants.CrossDomainImpactScore —
# a magic number belongs in core, not re-exported up across the boundary; SKUEL022.)
ALIGNMENT_LEVEL = AlignmentLevel


class CrossDomainBackend:
    """
    Read-only cross-domain backend for analytics, queries, and graph intelligence.

    Does NOT extend UniversalNeo4jBackend — these are cross-entity queries
    that touch 2+ domain labels and don't fit the single-entity-type model.

    One instance is shared by CrossDomainAnalyticsService,
    CrossDomainQueryService, and GraphIntelligenceService.
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor

    # ====================================================================
    # ANALYTICS — CrossDomainAnalyticsService methods
    # ====================================================================

    async def get_learning_velocity_metrics(
        self, user_uid: str, start_date: str
    ) -> Result[list[LearningVelocityRow]]:
        """The user's mastery counts since ``start_date`` and their completed paths, in one row.

        Masteries come from the user's own MASTERED edges. The "when was this
        mastered" stamp is coalesced across the four MASTERED writers, which
        disagree on its name. Creation stamps come first (`mastered_at` /
        `achieved_at`) — all ON CREATE for the same event, and exactly one writer
        creates any given edge, so coalesce picks the only non-null rather than
        hiding a newer one. `last_practiced` is the deliberate LAST fallback, and
        it is required: `UserBackend.record_knowledge_mastery` — the writer
        behind the pathways progress route — stamps no creation timestamp at all,
        only `last_practiced`; without this arm its edges would read as undated
        and drop out of every velocity window. Ordering it last keeps it from
        overriding a real creation stamp on the writers that set both. The stamp
        is read through `datetime()` because the writer decides its storage type.

        Scoped to `:Ku`: a PathStep carries a MASTERED edge too (derived by
        `PsMasteryService` when its last Ku is mastered), and counting it here
        would double every completed step into `kus_mastered_per_week`.

        **`total_kus` and `recent_kus` count the same edges**, so the service's
        `previous = total - recent` can never go negative.

        `time_to_mastery_hours` is written by just one writer; sum() ignores the
        nulls from the others.

        **`paths_completed` is the user's enrollments in `completed`** — the
        status the progress recount writes onto the `ENROLLED_IN` edge in the
        same statement that records the last Ku mastered
        (`_LpProgressMixin.record_enrollment_progress`).

        Anchored on the User, every other match OPTIONAL: a valid user always
        yields exactly one row, and an unknown one none.
        """
        return await self.executor.execute(
            query=f"""
            MATCH (u:User {{uid: $user_uid}})
            OPTIONAL MATCH (u)-[m:MASTERED]->(:Entity:Ku)
            WITH u, m,
                 datetime(coalesce(m.mastered_at, m.achieved_at, m.last_practiced))
                     AS mastered_when
            WITH u,
                 count(m) AS total_kus,
                 count(CASE WHEN mastered_when >= datetime($start_date) THEN 1 END)
                     AS recent_kus,
                 sum(CASE WHEN mastered_when >= datetime($start_date)
                          THEN m.time_to_mastery_hours END) AS total_hours
            RETURN total_kus, recent_kus, total_hours,
                   COUNT {{
                       (u)-[enrollment:{RelationshipName.ENROLLED_IN.value}]->(:LearningPath)
                       WHERE enrollment.status = $completed
                   }} AS paths_completed
            """,
            params={
                "user_uid": user_uid,
                "start_date": start_date,
                "completed": EnrollmentStatus.COMPLETED.value,
            },
            processor=_to_learning_velocity_rows,
            operation="get_learning_velocity_metrics",
        )

    async def get_productivity_analytics(
        self, user_uid: str, window_start: str, window_end: str
    ) -> Result[list[ProductivityAnalyticsRow]]:
        """The user's task-completion figures, derived from their tasks in one row.

        Four figures from one traversal of the tasks the user currently owns in
        ``completed``: ``tasks_completed`` (all of them), ``completed_in_window``
        (those whose completion day falls inside the window — the numerator of
        ``completion_velocity``, ``CrossDomainAnalyticsService.get_productivity_metrics``),
        and ``first_completed_on`` / ``last_completed_on`` (the earliest and
        latest completion day). One traversal, so the window is a subset of the
        total by construction and the days belong to tasks the total counts. A
        task deleted or reopened leaves every figure on the next read, with no
        one having to hear about it.

        **No figure depends on anything but the tasks.** Every match is OPTIONAL
        and the aggregation always yields exactly one row, so a user whose
        completions came through a door that announces nothing still gets real
        figures, and a user with no tasks gets zeros and null days.

        ``window_start`` and ``window_end`` are ISO ``YYYY-MM-DD`` dates and the
        window is inclusive of both (``CompletionVelocityWindow.start_date`` /
        ``.end_date``). The upper bound is not decoration: a lower-bound-only
        predicate counts a future-dated stamp in *every* window from now until
        its date arrives — a permanent inflation, silently. Both task doors
        refuse a future ``completion_date``, so no new row carries one — but a
        trailing window ends where the present does regardless of what the
        writers promise, and any such stamp already in the graph is contained
        here rather than upstream. The same end bounds the two days: a stamp
        after it is not a completion that has happened yet.

        Every figure but the total reads the task's canonical completion stamp
        and nothing else: ``Task.completion_date``, written at the six update
        chokepoints (``core/services/completion_stamp.py``). A completed task
        carrying no stamp is in the total (it *is* completed) but **in no window
        and on no day** rather than assumed recent — the same judgement
        ``get_recent_activities`` makes, for the same reason: an absent row is
        honest, an invented date is not.

        ``date(left(toString(...), 10))`` normalises the stamp before comparing,
        the same shape ``_EVENT_IMPACT_BATCH_QUERY`` uses. The stamp is an ISO
        date **string** on every row of the live graph (the mapper
        ``isoformat()``s the ``date`` the stamp helper produces) — but the
        writer, not this reader, decides the storage type. A bare ``toString()``
        comparison survives that for the *lower* bound, where zero-padded ISO
        orders correctly, and quietly fails for the upper one: a datetime-typed
        stamp stringifies with a time component, which sorts *after* the bare end
        date and drops a row that belongs inside. Truncating to the calendar day
        on both sides removes the asymmetry and matches what the window means.

        Ownership is the universal ``(:User)-[:OWNS]->`` edge (ADR-086), the
        same traversal every other per-user analytic in this backend uses, not
        the ``user_uid`` property the invariant pairs it with.
        """
        return await self.executor.execute(
            query=f"""
            OPTIONAL MATCH (u:User {{uid: $user_uid}})
            OPTIONAL MATCH (u)-[:{RelationshipName.OWNS.value}]->(t:Task {{status: $completed_status}})
            WITH t, date(left(toString(t.completion_date), 10)) AS completed_on
            WITH t, completed_on,
                 CASE WHEN completed_on <= date($window_end) THEN completed_on END AS completed_by_now
            RETURN count(t) AS tasks_completed,
                   count(CASE WHEN completed_on >= date($window_start)
                               AND completed_on <= date($window_end) THEN 1 END)
                       AS completed_in_window,
                   min(completed_by_now) AS first_completed_on,
                   max(completed_by_now) AS last_completed_on
            """,
            params={
                "user_uid": user_uid,
                "window_start": window_start,
                "window_end": window_end,
                "completed_status": EntityStatus.COMPLETED.value,
            },
            processor=_to_productivity_analytics_rows,
            operation="get_productivity_analytics",
        )

    async def get_habit_analytics(
        self, user_uid: str, window_start: str, window_end: str
    ) -> Result[list[HabitAnalyticsRow]]:
        """The user's habit-completion figures, derived from their completion records in one row.

        Four figures from one traversal of the user's ``:HabitCompletion``
        records: ``total_completions`` (all of them), ``completions_in_window``
        (those completed inside the window — the numerator of
        ``consistency_score``, ``CrossDomainAnalyticsService.get_habit_consistency``),
        and ``first_completed_at`` / ``last_completed_at`` (the earliest and
        latest moment). One traversal, so the window is a subset of the total by
        construction. Every completion door writes a record — the bulk door
        included — so every completion it writes reaches every figure.

        **No figure depends on anything but the records.** Every match is
        OPTIONAL and the aggregation always yields exactly one row, so a user
        with no records gets zeros and null moments.

        ``window_start`` and ``window_end`` are ISO ``YYYY-MM-DD`` dates and the
        window is inclusive of both (``HabitConsistencyWindow.start_date`` /
        ``.end_date``). Membership is the completion record's own
        ``completed_at``, on the day it falls on in the current zone: it is
        compared with the window's bounds — the first instant of its first day
        and the first instant after its last, read on the stored clock
        (``stored_day_bounds``) — so the comparison means what the window
        means. The upper bound is load-bearing:
        ``TrackHabitRequest`` accepts any ISO date with no upper bound and the
        calendar's day-scoped complete door bounds ``on_date`` to genuine
        occurrence days without bounding it at today, so a future-stamped record
        is reachable — and a lower-bound-only predicate would count it in every
        window from now until its date arrived. The same end bounds the two
        moments: a record after it has not happened yet. A record with no
        ``completed_at`` is in the total and names no moment.

        ``datetime()`` reads the stamp before comparing or ordering, because the
        writer decides the storage type, not this reader. ``completed_at`` is an
        ISO datetime **string** on every live row (the mapper ``isoformat()``s the
        ``datetime`` the model carries), but a temporally-typed value has to keep
        comparing correctly rather than silently matching nothing — which would
        read as "this user was less consistent", never as an error. The bounds
        cross the driver as ISO strings read through ``datetime()`` too, which
        keeps the two operands the same temporal type.

        Ownership is the universal ``(:User)-[:OWNS]->`` edge (ADR-086), so one
        user's completions cannot reach another's figures.
        """
        start_bound, end_bound = stored_day_bounds(
            date.fromisoformat(window_start), date.fromisoformat(window_end), current_zone()
        )
        return await self.executor.execute(
            query=f"""
            OPTIONAL MATCH (u:User {{uid: $user_uid}})
            OPTIONAL MATCH (u)-[:{RelationshipName.OWNS.value}]->(hc:HabitCompletion)
            WITH hc,
                 CASE WHEN datetime(hc.completed_at) < datetime($end_bound)
                      THEN datetime(hc.completed_at) END AS completed_by_now
            RETURN count(hc) AS total_completions,
                   count(CASE WHEN {build_completion_in_window_predicate("hc", "start_bound", "end_bound")}
                              THEN 1 END) AS completions_in_window,
                   min(completed_by_now) AS first_completed_at,
                   max(completed_by_now) AS last_completed_at
            """,
            params={
                "user_uid": user_uid,
                "start_bound": start_bound.isoformat(),
                "end_bound": end_bound.isoformat(),
            },
            processor=_to_habit_analytics_rows,
            operation="get_habit_analytics",
        )

    # ====================================================================
    # CROSS-DOMAIN QUERIES — CrossDomainQueryService methods
    # ====================================================================

    async def get_principle_alignment_evidence(
        self, principle_uid: str, user_uid: str
    ) -> Result[list[dict[str, Any]]]:
        """Find goals and habits aligned with a principle via explicit edges."""
        return await self.executor.execute_query(
            _PRINCIPLE_ALIGNMENT_EVIDENCE_QUERY,
            {"principle_uid": principle_uid, "user_uid": user_uid},
        )

    async def get_embodiment_rates_7d(
        self, principle_uids: list[str], user_uid: str, cutoff: datetime
    ) -> Result[list[dict[str, Any]]]:
        """Per-principle habit-completion counts over the window ending now.

        The cutoff crosses the driver as an ISO string and is read through
        ``datetime()``, as the stored ``completed_at`` is. Bound raw, a naive
        ``datetime`` would arrive as a LOCAL DATETIME, which never compares with a
        zoned DATETIME — every completion would fall outside the window.
        """
        return await self.executor.execute_query(
            _EMBODIMENT_RATES_7D_QUERY,
            {
                "principle_uids": principle_uids,
                "user_uid": user_uid,
                "cutoff": cutoff.isoformat(),
            },
        )

    async def get_tasks_applying_knowledge(
        self, knowledge_uid: str, user_uid: str, limit: int
    ) -> Result[list[dict[str, Any]]]:
        """Find tasks engaging with a knowledge unit via APPLIES/REQUIRES_KNOWLEDGE."""
        return await self.executor.execute_query(
            _TASKS_APPLYING_KNOWLEDGE_QUERY,
            {"knowledge_uid": knowledge_uid, "user_uid": user_uid, "limit": limit},
        )

    async def get_goals_for_tasks_batch(self, task_uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Find the goals each task contributes to — one round-trip for N tasks."""
        return await self.executor.execute_query(
            _GOALS_FOR_TASKS_BATCH_QUERY,
            {"task_uids": task_uids},
        )

    async def count_active_tasks_for_goal(self, goal_uid: str) -> Result[list[dict[str, Any]]]:
        """Count the open tasks contributing to a goal (CONTRIBUTES_TO_GOAL)."""
        return await self.executor.execute_query(
            _COUNT_ACTIVE_TASKS_FOR_GOAL_QUERY,
            {"goal_uid": goal_uid, "closed_statuses": _CLOSED_TASK_STATUSES},
        )

    async def get_habit_knowledge_reinforcement(
        self, user_uid: str, window_start: str, window_end: str
    ) -> Result[list[dict[str, Any]]]:
        """Fetch active habits with their reinforced KUs and their adherence inputs.

        ``window_start`` / ``window_end`` are the adherence window's inclusive ISO
        dates, bound as ``[start, end)`` on the stored clock like
        ``get_habit_window_completions``; each row carries the habit's in-window
        completion stamps (owner-scoped, ``habit_fragments``) for the caller to
        count.
        """
        start_bound, end_bound = stored_day_bounds(
            date.fromisoformat(window_start), date.fromisoformat(window_end), current_zone()
        )
        return await self.executor.execute_query(
            _HABIT_KNOWLEDGE_REINFORCEMENT_QUERY,
            {
                "user_uid": user_uid,
                "active_status": EntityStatus.ACTIVE.value,
                "start_bound": start_bound.isoformat(),
                "end_bound": end_bound.isoformat(),
            },
        )

    async def get_user_knowledge_channels(
        self, user_uid: str, activity_types: list[str]
    ) -> Result[list[UserKnowledgeChannelRow]]:
        """One row per activity of the learner's that names knowledge.

        PathStep targets are already bridged to the Kus they compose. The
        cumulative, unwindowed source for per-user substance — see
        ``_USER_KNOWLEDGE_CHANNELS_QUERY`` for why the MEGA-QUERY's rollup cannot
        serve that purpose.

        ``activity_types`` comes from the caller rather than being hardcoded
        here: the set of channels is a Knowledge Substance Philosophy decision
        that lives in ``core.services.knowledge.user_substance``, and a second
        copy in the persistence layer is how the two drift.
        """
        return await self.executor.execute(
            query=_USER_KNOWLEDGE_CHANNELS_QUERY,
            params={
                "user_uid": user_uid,
                "activity_types": activity_types,
                "ku_entity_type": EntityType.KU.value,
            },
            processor=_to_user_knowledge_channel_rows,
            operation="get_user_knowledge_channels",
        )

    async def get_choice_principle_adherence(
        self, user_uid: str, period_days: int
    ) -> Result[list[dict[str, Any]]]:
        """Get choice-principle adherence data over a period."""
        return await self.executor.execute_query(
            _CHOICE_PRINCIPLE_ADHERENCE_QUERY,
            {
                "user_uid": user_uid,
                "period_days": period_days,
                **_ADHERENCE_PRINCIPLE_WALL_PARAMS,
            },
        )

    async def get_choice_conflict_count(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Count recent choices with principle conflicts."""
        return await self.executor.execute_query(
            _CHOICE_CONFLICT_COUNT_QUERY,
            {"user_uid": user_uid},
        )

    async def get_event_impact_batch(
        self, user_uid: str, start_date: date, end_date: date
    ) -> Result[list[dict[str, Any]]]:
        """Batch-fetch goal + knowledge counts for events in a date range."""
        return await self.executor.execute_query(
            _EVENT_IMPACT_BATCH_QUERY,
            {
                "user_uid": user_uid,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        )

    # ====================================================================
    # GRAPH INTELLIGENCE — GraphIntelligenceService methods
    # ====================================================================

    async def find_knowledge_hubs(
        self,
        domain_filter: str,
        params: dict[str, Any],
    ) -> Result[list[dict[str, Any]]]:
        """Find highly connected knowledge units using degree centrality."""
        # Discovery: an unanchored centrality ranking — a browse surface.
        # `MATCH (ku:Entity)` ranked EVERY entity type as a "knowledge hub" and
        # returned uid/title/domain for each, so a busy Task or another user's
        # UserEntry surfaced as knowledge. Type + audience + publication now come
        # from the one knowledge-read composition point.
        # Carried on its own WITH rather than folded into ``domain_filter``:
        # that fragment is caller-supplied and may be empty, and a MATCH takes
        # only one WHERE.
        published, published_params = build_knowledge_read_clause("ku")
        query = f"""
        MATCH (ku:Entity)
        {domain_filter}
        WITH ku WHERE {published}
        OPTIONAL MATCH (ku)-[r WHERE coalesce(r.confidence, 1.0) >= $min_confidence]-()
        WITH ku, count(r) as total_connections
        WHERE total_connections >= $min_connections

        // Count incoming and outgoing separately
        OPTIONAL MATCH (ku)<-[r_in WHERE coalesce(r_in.confidence, 1.0) >= $min_confidence]-()
        WITH ku, total_connections, count(r_in) as incoming_count
        OPTIONAL MATCH (ku)-[r_out WHERE coalesce(r_out.confidence, 1.0) >= $min_confidence]->()
        WITH ku, total_connections, incoming_count, count(r_out) as outgoing_count

        RETURN ku.uid as uid,
               ku.title as title,
               ku.domain as domain,
               total_connections,
               incoming_count,
               outgoing_count,
               toFloat(total_connections) as centrality_score
        ORDER BY total_connections DESC
        LIMIT $limit
        """
        return await self.executor.execute_query(query, {**params, **published_params})

    async def find_similar_knowledge(
        self, uid: str, min_similarity: float, limit: int
    ) -> Result[list[dict[str, Any]]]:
        """Find similar knowledge units via Jaccard similarity on shared neighbors.

        A DISCOVERY surface — it surfaces knowledge the caller never referenced —
        so draft curriculum is withheld here as it is in search, the catalogues
        and vector similarity. Composes the shared predicate (NULL-tolerant).
        """
        published, published_params = build_publication_clause("ku2")
        return await self.executor.execute_query(
            f"""
            // Find shared neighbors (any relationship direction)
            MATCH (ku1:Entity {{uid: $uid}})-[]-(shared)-[]-(ku2:Entity)
            WHERE ku1 <> ku2
            WITH ku1, ku2, count(DISTINCT shared) as shared_count

            // Count ku1's total neighbors
            MATCH (ku1)-[]-(ku1_neighbor)
            WITH ku1, ku2, shared_count, count(DISTINCT ku1_neighbor) as ku1_degree

            // Count ku2's total neighbors
            MATCH (ku2)-[]-(ku2_neighbor)
            WITH ku1, ku2, shared_count, ku1_degree,
                 count(DISTINCT ku2_neighbor) as ku2_degree

            // Calculate Jaccard similarity
            WITH ku2, shared_count, ku1_degree, ku2_degree,
                 toFloat(shared_count) / (ku1_degree + ku2_degree - shared_count) as similarity

            // Discovery surface — surfaces knowledge the caller never referenced,
            // so draft curriculum must not appear. NULL-tolerant (Codex #1006).
            WHERE similarity >= $min_similarity AND {published}

            RETURN ku2.uid as uid,
                   ku2.title as title,
                   ku2.domain as domain,
                   similarity,
                   shared_count,
                   (ku1_degree + ku2_degree - shared_count) as total_neighbors
            ORDER BY similarity DESC
            LIMIT $limit
            """,
            {
                "uid": uid,
                "min_similarity": min_similarity,
                "limit": limit,
                **published_params,
            },
        )

    async def analyze_prerequisite_depth(self, uid: str) -> Result[list[dict[str, Any]]]:
        """Analyze prerequisite chain depth and complexity for a knowledge unit."""
        return await self.executor.execute_query(
            """
            // Find all prerequisite paths
            MATCH path = (end:Entity {uid: $uid})<-[:REQUIRES_KNOWLEDGE*]-(start)
            WHERE NOT (start)<-[:REQUIRES_KNOWLEDGE]-()

            WITH path,
                 length(path) as depth,
                 [node in nodes(path) | node.uid] as path_uids

            // Aggregate statistics
            WITH collect(DISTINCT path) as all_paths,
                 max(depth) as max_depth,
                 avg(depth) as avg_depth,
                 collect(DISTINCT path_uids[size(path_uids)-1]) as root_uids

            RETURN max_depth,
                   avg_depth,
                   size(all_paths) as total_paths,
                   root_uids,
                   max_depth * size(all_paths) as complexity_score
            """,
            {"uid": uid},
        )

    async def find_learning_clusters(
        self,
        domain_filter: str,
        params: dict[str, Any],
    ) -> Result[list[dict[str, Any]]]:
        """Find tightly connected knowledge clusters via triangle density."""
        # Discovery: an unanchored cluster listing — same ruling as
        # find_knowledge_hubs, including the entity_type scope.
        published, published_params = build_knowledge_read_clause("ku")
        query = f"""
        // Find knowledge units with neighbors
        MATCH (ku:Entity)
        {domain_filter}
        WITH ku WHERE {published}
        MATCH (ku)-[r]-(neighbor:Entity)
        WITH ku, count(DISTINCT neighbor) as neighbor_count
        WHERE neighbor_count >= 2

        // Count triangles (ku-n1-n2-ku closed patterns)
        MATCH (ku)-[]-(n1:Entity)-[]-(n2:Entity)-[]-(ku)
        WHERE n1 <> n2 AND id(n1) < id(n2)
        WITH ku, neighbor_count, count(*) as triangles

        // Calculate clustering coefficient (density)
        WITH ku, neighbor_count, triangles,
             toFloat(triangles) / (neighbor_count * (neighbor_count - 1) / 2) as density

        WHERE density >= $min_density

        RETURN ku.uid as uid,
               ku.title as title,
               ku.domain as domain,
               neighbor_count,
               triangles,
               density
        ORDER BY density DESC, neighbor_count DESC
        LIMIT $limit
        """
        return await self.executor.execute_query(query, {**params, **published_params})

    async def calculate_knowledge_importance(self, uid: str) -> Result[list[dict[str, Any]]]:
        """Calculate composite importance score for a knowledge unit."""
        return await self.executor.execute_query(
            """
            MATCH (ku:Entity {uid: $uid})

            // Metric 1: Degree centrality
            OPTIONAL MATCH (ku)-[r]-()
            WITH ku, count(r) as degree,
                 avg(coalesce(r.confidence, 1.0)) as avg_confidence

            // Metric 2: Prerequisite importance (how many depend on this)
            OPTIONAL MATCH (ku)<-[:REQUIRES_KNOWLEDGE*]-(dependent)
            WITH ku, degree, avg_confidence, count(DISTINCT dependent) as dependents

            // Metric 3: Clustering coefficient
            OPTIONAL MATCH (ku)-[]-(n1)-[]-(n2)-[]-(ku)
            WHERE n1 <> n2 AND id(n1) < id(n2)
            WITH ku, degree, avg_confidence, dependents, count(*) as triangles

            // Calculate composite score
            WITH ku,
                 degree,
                 dependents,
                 triangles,
                 avg_confidence,
                 CASE WHEN degree >= 2
                      THEN toFloat(triangles) / (degree * (degree - 1) / 2)
                      ELSE 0.0
                 END as clustering

            RETURN toFloat(degree) as degree_centrality,
                   toFloat(dependents) as prerequisite_importance,
                   clustering as cluster_coefficient,
                   avg_confidence,
                   (degree * 0.3 + dependents * 0.4 + clustering * 10 * 0.3) as importance_score
            """,
            {"uid": uid},
        )

    async def query_with_intent(
        self,
        intent: QueryIntent,
        depth: int,
        uid: str,
        relationship_types: list[str] | None = None,
    ) -> Result[list[dict[str, Any]]]:
        """Build an intent graph-context traversal over the shared producer and run it.

        Direction-aware bucketing (Convergence Phase 2): the intent path now runs the SAME
        incident-edge-attributed producer (``build_domain_context_with_paths``) as the
        bucketed cross-domain-context reader — no parallel flat Cypher. The edge vocabulary
        is registry-sourced (``relationship_types``, mechanism B) when supplied; otherwise
        the intent selects a slice from ``_INTENT_EDGE_SETS`` (the explicit-intent lenses
        lifted verbatim from the retired hard-coded clauses), and a generic intent
        (``RELATIONSHIP``/``EXPLORATORY``/…) → empty set → every edge type.

        The pre-aggregation ``limit=100`` is applied **only on the registry-sourced path**
        (``relationship_types`` supplied) — the sole branch the retired builder genuinely
        capped (``_build_filtered_context_query``). The explicit-intent branches
        (HIERARCHICAL/PREREQUISITE/PRACTICE/GOAL_ACHIEVEMENT) had NO cap, and the generic
        branch's trailing LIMIT was a post-aggregation no-op (effectively unbounded), so
        capping them here would silently drop nodes for explicit-intent callers on dense
        graphs (the regression Codex caught on PR #243). Faithful = cap only what was
        capped.

        Returns one record ``{center_uid, domain_context}``; ``domain_context`` is the
        attributed node list the service-layer transformer de-dups into a ``GraphContext``.
        The producer ties every node to the center's owner, and the cap is applied to
        the tied rows — another user's nodes take none of the 100.
        See: /docs/roadmap/intent-traversal-registry-convergence.md
        """
        from core.utils.type_converters import get_enum_value

        registry_sourced = bool(relationship_types)
        edge_set = relationship_types or _INTENT_EDGE_SETS.get(get_enum_value(intent), [])
        query, params = build_domain_context_with_paths(
            node_uid=uid,
            node_label=None,
            relationship_types=edge_set,
            depth=depth,
            min_confidence=0.0,
            bidirectional=True,
            limit=100 if registry_sourced else None,
        )
        return await self.executor.execute_query(query, params)

    async def get_entity_type(self, uid: str) -> Result[list[EntityTypeRow]]:
        """Read an entity's stored ``entity_type`` and uid — no row when no entity has the uid."""
        return await self.executor.execute(
            query="""
            MATCH (n:Entity {uid: $uid})
            RETURN n.uid AS uid, n.entity_type AS entity_type
            """,
            params={"uid": uid},
            processor=_to_entity_type_rows,
            operation="get_entity_type",
        )

    async def get_sel_categories(self, uids: list[str]) -> Result[list[SelCategoryRow]]:
        """Batch-read the ``sel_category`` field for a set of entity UIDs.

        The field-based grouping for cross-domain pattern analysis — UID
        strings are opaque and never encode a category (ADR-013 never-sniff).
        Entities without a ``sel_category`` are omitted (deliberately
        unassigned is valid — the rawness principle).
        """
        return await self.executor.execute(
            query="""
            UNWIND $uids AS uid
            MATCH (n:Entity {uid: uid})
            WHERE n.sel_category IS NOT NULL
            RETURN n.uid AS uid, n.sel_category AS sel_category
            """,
            params={"uids": uids},
            processor=_to_sel_category_rows,
            operation="get_sel_categories",
        )

    async def get_ku_titles_and_tags(self) -> Result[list[dict[str, Any]]]:
        """Get all Ku titles and tags for skill vocabulary derivation."""
        return await self.executor.execute_query(
            """
            MATCH (k:Ku:Entity)
            RETURN k.title AS title, k.tags AS tags
            """,
            {},
        )

    async def get_prerequisite_graph(
        self, ku_uids: list[str]
    ) -> Result[list[PrerequisiteGraphRow]]:
        """Get prerequisite edges between a set of KUs for topological sorting."""
        return await self.executor.execute(
            query="""
            UNWIND $ku_uids AS ku_uid
            MATCH (ku:Entity {uid: ku_uid})
            OPTIONAL MATCH (ku)-[:REQUIRES_KNOWLEDGE]->(prereq:Entity)
            WHERE prereq.uid IN $ku_uids
            RETURN ku.uid AS uid, collect(prereq.uid) AS prerequisites
            """,
            params={"ku_uids": ku_uids},
            processor=_to_prerequisite_graph_rows,
            operation="get_prerequisite_graph",
        )

    async def get_user_learning_state(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Get mastered KUs and enrolled learning paths for a user."""
        return await self.executor.execute_query(
            """
            MATCH (u:User {uid: $user_uid})
            OPTIONAL MATCH (u)-[:MASTERED]->(ku:Entity:Ku)
            WITH u, collect(DISTINCT ku.uid) as mastered
            OPTIONAL MATCH (u)-[:ENROLLED_IN]->(lp:LearningPath)
            OPTIONAL MATCH (lp)-[:HAS_STEP]->(step:PathStep)
            WITH u, mastered, lp, count(DISTINCT step) AS total_steps
            WITH u, mastered,
                 collect(DISTINCT {
                     path_uid: lp.uid,
                     total_steps: total_steps,
                     title: lp.title
                 }) as paths
            RETURN mastered, paths
            """,
            {"user_uid": user_uid},
        )

    async def get_knowledge_patterns(self, entity_uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Analyze knowledge patterns across a set of entities."""
        return await self.executor.execute_query(
            """
            MATCH (e:Entity)
            WHERE e.uid IN $entity_uids
            OPTIONAL MATCH (e)-[:APPLIES_KNOWLEDGE|REQUIRES_KNOWLEDGE]->(ku:Entity)
            WITH ku, count(DISTINCT e) as usage_count
            WHERE ku IS NOT NULL
            RETURN
                collect({
                    uid: ku.uid,
                    title: ku.title,
                    usage_count: usage_count,
                    domain: ku.domain
                }) as knowledge_units
            """,
            {"entity_uids": entity_uids},
        )

    async def find_cross_domain_connections(
        self, entity_uid: str, target_domains: list[str]
    ) -> Result[list[dict[str, Any]]]:
        """An entity's links to nodes carrying any of the labels ``target_domains`` names.

        One row, ``connections``: each link's far node uid and labels, and its edge type.
        """
        return await self.executor.execute_query(
            """
            MATCH (source:Entity {uid: $entity_uid})
            MATCH (source)-[r]-(target)
            WHERE any(label IN labels(target) WHERE label IN $target_domains)
            RETURN
                collect({
                    target_uid: target.uid,
                    target_labels: labels(target),
                    relationship_type: type(r)
                }) as connections
            """,
            {"entity_uid": entity_uid, "target_domains": target_domains},
        )

    # ========================================================================
    # ADMIN STATS — System-wide aggregation queries (from AdminStatsService)
    # ========================================================================

    async def get_entity_system_metrics(self) -> Result[list[dict[str, Any]]]:
        """System-wide learning metrics: Ku totals and Ku interaction counts.

        Every arm is ``:Ku`` — a PathStep carries the same four edges (the
        page-load view, a bookmark, the enrollment, the derived mastery) and
        is not a knowledge unit. Each count binds its relationship and counts
        THAT: ``count(*)`` after an OPTIONAL MATCH that matched nothing counts
        the one null row and reads 1 where the truth is 0.
        """
        return await self.executor.execute_query(
            """
            OPTIONAL MATCH (ku:Entity:Ku)
            WITH count(DISTINCT ku) AS total_kus
            OPTIONAL MATCH (:User)-[v:VIEWED]->(:Entity:Ku)
            WITH total_kus, count(v) AS total_viewed
            OPTIONAL MATCH (:User)-[p:IN_PROGRESS]->(:Entity:Ku)
            WITH total_kus, total_viewed, count(p) AS total_in_progress
            OPTIONAL MATCH (:User)-[m:MASTERED]->(:Entity:Ku)
            WITH total_kus, total_viewed, total_in_progress, count(m) AS total_mastered
            OPTIONAL MATCH (:User)-[b:BOOKMARKED]->(:Entity:Ku)
            WITH total_kus, total_viewed, total_in_progress, total_mastered,
                 count(b) AS total_bookmarked
            OPTIONAL MATCH (u:User)
                WHERE EXISTS { (u)-[:VIEWED|IN_PROGRESS|MASTERED|BOOKMARKED]->(:Entity:Ku) }
            RETURN total_kus, total_viewed, total_in_progress, total_mastered,
                   total_bookmarked, count(DISTINCT u) AS users_with_progress
            """
        )

    async def get_all_users_progress(self) -> Result[list[dict[str, Any]]]:
        """Per-user KU progress summary for admin dashboard."""
        return await self.executor.execute_query(
            """
            MATCH (u:User)
            OPTIONAL MATCH (u)-[:VIEWED]->(ku1:Entity:Ku)
            WITH u, count(DISTINCT ku1) AS viewed_count
            OPTIONAL MATCH (u)-[:IN_PROGRESS]->(ku2:Entity:Ku)
            WITH u, viewed_count, count(DISTINCT ku2) AS in_progress_count
            OPTIONAL MATCH (u)-[:MASTERED]->(ku3:Entity:Ku)
            WITH u, viewed_count, in_progress_count, count(DISTINCT ku3) AS mastered_count
            OPTIONAL MATCH (u)-[:BOOKMARKED]->(ku4:Entity:Ku)
            WITH u, viewed_count, in_progress_count, mastered_count,
                 count(DISTINCT ku4) AS bookmarked_count
            RETURN u.uid AS uid,
                   u.display_name AS display_name,
                   u.title AS username,
                   u.role AS role,
                   viewed_count,
                   in_progress_count,
                   mastered_count,
                   bookmarked_count,
                   (viewed_count + in_progress_count + mastered_count) AS total_interactions
            ORDER BY total_interactions DESC
            """
        )

    async def get_user_ku_detail(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Detailed KU progress for one user — the four Ku interaction lists.

        ``:Ku`` on every arm (a PathStep carries the same edges and is not a
        Ku); each collect is null-guarded, so a list with no matches is ``[]``
        rather than one all-null map.
        """
        return await self.executor.execute_query(
            """
            MATCH (u:User {uid: $user_uid})

            OPTIONAL MATCH (u)-[v:VIEWED]->(vku:Entity:Ku)
            WITH u, collect(DISTINCT CASE WHEN vku IS NOT NULL THEN {
                uid: vku.uid, title: vku.title,
                view_count: v.view_count,
                first_viewed_at: toString(v.first_viewed_at),
                last_viewed_at: toString(v.last_viewed_at)
            } END) AS viewed_kus

            OPTIONAL MATCH (u)-[p:IN_PROGRESS]->(pku:Entity:Ku)
            WITH u, viewed_kus, collect(DISTINCT CASE WHEN pku IS NOT NULL THEN {
                uid: pku.uid, title: pku.title,
                started_at: toString(p.started_at),
                progress_score: coalesce(p.progress, p.progress_score)
            } END) AS progress_kus

            OPTIONAL MATCH (u)-[m:MASTERED]->(mku:Entity:Ku)
            WITH u, viewed_kus, progress_kus, collect(DISTINCT CASE WHEN mku IS NOT NULL THEN {
                uid: mku.uid, title: mku.title,
                mastered_at: toString(m.mastered_at),
                mastery_score: m.mastery_score,
                method: m.method
            } END) AS mastered_kus

            OPTIONAL MATCH (u)-[b:BOOKMARKED]->(bku:Entity:Ku)
            WITH viewed_kus, progress_kus, mastered_kus, collect(DISTINCT CASE WHEN bku IS NOT NULL THEN {
                uid: bku.uid, title: bku.title,
                bookmarked_at: toString(b.bookmarked_at)
            } END) AS bookmarked_kus

            RETURN viewed_kus, progress_kus, mastered_kus, bookmarked_kus
            """,
            {"user_uid": user_uid},
        )

    async def get_user_submissions_detail(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Exercise submissions for a user with linked exercise and report count."""
        return await self.executor.execute_query(
            """
            MATCH (u:User {uid: $user_uid})-[:OWNS]->(sub:Entity:UserEntry)
            WHERE EXISTS { (sub)-[:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->() }
            OPTIONAL MATCH (sub)-[:FULFILLS_EXERCISE]->(ex:Entity)
            OPTIONAL MATCH (report:Entity {entity_type: 'entry_report'})-[:REPORT_FOR]->(sub)
            RETURN sub.uid AS submission_uid,
                   sub.title AS title,
                   sub.status AS status,
                   toString(sub.created_at) AS submitted_at,
                   ex.uid AS exercise_uid,
                   ex.title AS exercise_title,
                   count(report) AS report_count
            ORDER BY datetime(submitted_at) DESC
            """,
            {"user_uid": user_uid},
        )

    async def get_user_detail_stats(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Cross-domain activity stats for a specific user."""
        return await self.executor.execute_query(
            """
            MATCH (u:User {uid: $user_uid})

            OPTIONAL MATCH (u)-[:OWNS]->(t:Task)
            WITH u, count(DISTINCT t) AS tasks_total
            OPTIONAL MATCH (u)-[:OWNS]->(tc:Task)
                WHERE tc.status IN ['completed', 'done']
            WITH u, tasks_total, count(DISTINCT tc) AS tasks_completed

            OPTIONAL MATCH (u)-[:OWNS]->(g:Goal)
            WITH u, tasks_total, tasks_completed, count(DISTINCT g) AS goals_total
            OPTIONAL MATCH (u)-[:OWNS]->(ga:Goal)
                WHERE ga.status IN ['active', 'in_progress']
            With u, tasks_total, tasks_completed, goals_total,
                 count(DISTINCT ga) AS goals_active

            OPTIONAL MATCH (u)-[:OWNS]->(h:Habit)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 count(DISTINCT h) AS habits_total
            OPTIONAL MATCH (u)-[:OWNS]->(ha:Habit)
                WHERE ha.status IN ['active', 'in_progress']
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, count(DISTINCT ha) AS habits_active

            OPTIONAL MATCH (u)-[:OWNS]->(e:Event)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, count(DISTINCT e) AS events_total

            OPTIONAL MATCH (u)-[:OWNS]->(c:Choice)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total,
                 count(DISTINCT c) AS choices_total

            OPTIONAL MATCH (u)-[:OWNS]->(p:Principle)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total, choices_total,
                 count(DISTINCT p) AS principles_total

            OPTIONAL MATCH (u)-[:VIEWED]->(kv:Entity:Ku)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total, choices_total,
                 principles_total, count(DISTINCT kv) AS ku_viewed
            OPTIONAL MATCH (u)-[:IN_PROGRESS]->(kp:Entity:Ku)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total, choices_total,
                 principles_total, ku_viewed,
                 count(DISTINCT kp) AS ku_in_progress
            OPTIONAL MATCH (u)-[:MASTERED]->(km:Entity:Ku)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total, choices_total,
                 principles_total, ku_viewed, ku_in_progress,
                 count(DISTINCT km) AS ku_mastered

            OPTIONAL MATCH (u)-[:HAS_SESSION]->(s:Session)
            WITH u, tasks_total, tasks_completed, goals_total, goals_active,
                 habits_total, habits_active, events_total, choices_total,
                 principles_total, ku_viewed, ku_in_progress, ku_mastered,
                 count(DISTINCT s) AS session_count
            OPTIONAL MATCH (u)-[:HAD_AUTH_EVENT]->(ae:AuthEvent)
                WHERE ae.event_type = 'LOGIN_SUCCESS'
            RETURN tasks_total, tasks_completed, goals_total, goals_active,
                   habits_total, habits_active, events_total, choices_total,
                   principles_total, ku_viewed, ku_in_progress, ku_mastered,
                   session_count, count(DISTINCT ae) AS login_count
            """,
            {"user_uid": user_uid},
        )

    async def get_activity_entity_counts(self) -> Result[list[dict[str, Any]]]:
        """Every task, habit and goal on the graph: any status, any age."""
        return await self.executor.execute_query(
            """
            OPTIONAL MATCH (t:Task)
            WITH count(t) AS tasks
            OPTIONAL MATCH (h:Habit)
            WITH tasks, count(h) AS habits
            OPTIONAL MATCH (g:Goal)
            RETURN tasks, habits, count(g) AS goals
            """
        )

    async def get_accounts_by_signup_month(self) -> Result[list[AccountMonthRow]]:
        """Accounts grouped by the UTC month they were created in, oldest first.

        One row per month that has an account, each with how many of its
        accounts are deactivated. ``created_at`` is read as stored (an ISO
        stamp in UTC, or a datetime): its first seven characters are the month.
        An account with no stamp is a row whose month is null.
        """
        result = await self.executor.execute_query(
            """
            MATCH (u:User)
            WITH substring(toString(u.created_at), 0, 7) AS month,
                 coalesce(u.is_active, true) AS active
            RETURN month, count(*) AS new_accounts,
                   sum(CASE WHEN active THEN 0 ELSE 1 END) AS deactivated
            ORDER BY month
            """
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                AccountMonthRow(
                    month=None if row["month"] is None else str(row["month"]),
                    new_accounts=int(row["new_accounts"]),
                    deactivated=int(row["deactivated"]),
                )
                for row in result.value or []
            ]
        )

    async def get_presence_by_month(
        self, months: list[str], month_after: dict[str, str]
    ) -> Result[list[PresenceMonthRow]]:
        """Users present in each of ``months``, their days active, and who came back.

        ``month_after`` names, for each month key, the key of the month that
        follows it. A month's days active are the sum over its present users.
        A month no one was present in has no row.
        """
        result = await self.executor.execute_query(
            f"""
            MATCH (u:User)-[p:{RelationshipName.PRESENT_IN.value}]->(m:{NeoLabel.MONTH.value})
            WHERE m.key IN $months
            OPTIONAL MATCH (u)-[:{RelationshipName.PRESENT_IN.value}]->
                           (after:{NeoLabel.MONTH.value} {{key: $month_after[m.key]}})
            RETURN m.key AS month, count(u) AS present, count(after) AS returned,
                   sum(coalesce(p.days, 0)) AS days_active
            ORDER BY month
            """,
            {"months": months, "month_after": month_after},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                PresenceMonthRow(
                    month=str(row["month"]),
                    present=int(row["present"]),
                    returned=int(row["returned"]),
                    days_active=int(row["days_active"]),
                )
                for row in result.value or []
            ]
        )

    async def get_user_role_counts(self) -> Result[list[dict[str, Any]]]:
        """User counts grouped by role."""
        return await self.executor.execute_query(
            """
            MATCH (u:User)
            RETURN u.role AS role, count(u) AS cnt
            """
        )

    async def get_users_with_activity_counts(
        self, where_str: str, params: dict[str, Any]
    ) -> Result[list[dict[str, Any]]]:
        """Users list with entity counts for admin table.

        Args:
            where_str: Pre-built WHERE clause (parameterized, no user input interpolation)
            params: Query parameters for the WHERE clause
        """
        return await self.executor.execute_query(
            f"""
            MATCH (u:User)
            WHERE {where_str}

            OPTIONAL MATCH (u)-[:OWNS]->(t:Task)
            WITH u, count(DISTINCT t) AS task_count
            OPTIONAL MATCH (u)-[:OWNS]->(g:Goal)
            With u, task_count, count(DISTINCT g) AS goal_count
            OPTIONAL MATCH (u)-[:OWNS]->(h:Habit)
            WITH u, task_count, goal_count, count(DISTINCT h) AS habit_count
            OPTIONAL MATCH (u)-[:MASTERED]->(km:Entity:Ku)
            WITH u, task_count, goal_count, habit_count,
                 count(DISTINCT km) AS ku_mastered

            RETURN u.uid AS uid,
                   u.title AS username,
                   u.display_name AS display_name,
                   u.email AS email,
                   u.role AS role,
                   u.is_active AS is_active,
                   u.last_login_at AS last_login_at,
                   task_count, goal_count, habit_count, ku_mastered
            ORDER BY u.title
            """,
            params,
        )

    async def get_recent_activities(self, user_uid: str) -> Result[list[dict[str, Any]]]:
        """Recent activities across tasks, knowledge, and goals for a user.

        Up to 5 most-recent per leg (completed tasks, mastered knowledge,
        completed goals), 20 overall, newest first. Legs with no matches
        contribute nothing — plain MATCH inside the subquery, because the
        previous OPTIONAL MATCH + collect({map}) shape emitted a phantom
        all-null activity row per empty leg.

        Completion time is the domain's canonical stamp and nothing else:
        Task = completion_date, Goal = achieved_date. Every transition into
        completed stamps one (``core/services/completion_stamp.py``, wired at
        the six update chokepoints), and history was frozen once by
        ``scripts/backfill_activity_completion_stamps.py``. A completed row
        that still carries no stamp is **excluded**, not approximated: the
        former ``updated_at`` fallback was mutable, so editing a
        long-completed entity re-dated its completion and bounced it to the
        top here. An absent row is honest; a wrong date is not.

        The legs order by one instant: a completion day is its first
        instant in the user's zone, beside the instant ``mastered_at``.
        """
        return await self.executor.execute_query(
            """
            MATCH (u:User {uid: $user_uid})
            CALL (u) {
                MATCH (u)-[:OWNS]->(t:Task {status: $completed_status})
                WITH t, toString(t.completion_date) AS ts
                WHERE ts IS NOT NULL
                RETURN {
                    type: 'task',
                    action: 'completed',
                    entity_uid: t.uid,
                    entity_title: t.title,
                    timestamp: ts
                } AS activity,
                datetime({date: date(left(ts, 10)), timezone: $zone}) AS at
                ORDER BY at DESC
                LIMIT 5
              UNION ALL
                MATCH (u)-[m:MASTERED]->(ku:Entity:Ku)
                WHERE m.mastered_at IS NOT NULL
                RETURN {
                    type: 'knowledge',
                    action: 'mastered',
                    entity_uid: ku.uid,
                    entity_title: ku.title,
                    timestamp: toString(m.mastered_at)
                } AS activity,
                datetime(m.mastered_at) AS at
                ORDER BY at DESC
                LIMIT 5
              UNION ALL
                MATCH (u)-[:OWNS]->(g:Goal {status: $completed_status})
                WITH g, toString(g.achieved_date) AS ts
                WHERE ts IS NOT NULL
                RETURN {
                    type: 'goal',
                    action: 'completed',
                    entity_uid: g.uid,
                    entity_title: g.title,
                    timestamp: ts
                } AS activity,
                datetime({date: date(left(ts, 10)), timezone: $zone}) AS at
                ORDER BY at DESC
                LIMIT 5
            }
            RETURN activity
            ORDER BY at DESC
            LIMIT 20
            """,
            {
                "user_uid": user_uid,
                "completed_status": EntityStatus.COMPLETED.value,
                "zone": current_zone().key,
            },
        )

    async def get_journal_entries_in_range(
        self,
        user_uid: str,
        start_datetime: str,
        end_datetime: str,
    ) -> Result[list[JournalEntryRow]]:
        """Get journal source entries within a date range.

        After ADR-054 the former `:JeInput` nodes are `:UserEntry` with
        `pipeline='transcribe_and_structure'` — the audio source of the
        journal flow. The LLM-structured child (pipeline='none', linked via
        TRANSFORMS) is intentionally not included here: analytics consumes
        the source's `processed_content` (transcript) plus the metadata
        fields the migration preserved on the source node.
        """
        return await self.executor.execute(
            query="""
            MATCH (j:UserEntry {user_uid: $user_uid})
            WHERE j.pipeline = 'transcribe_and_structure'
              AND datetime(j.created_at) >= datetime($start_datetime)
              AND datetime(j.created_at) <= datetime($end_datetime)
            RETURN j.uid as uid,
                   coalesce(j.processed_content, j.content) as processed_content,
                   {title: j.title, summary: j.summary, themes: j.key_topics} as metadata,
                   j.created_at as created_at
            ORDER BY datetime(j.created_at) DESC
            """,
            params={
                "user_uid": user_uid,
                "start_datetime": start_datetime,
                "end_datetime": end_datetime,
            },
            processor=_to_journal_entry_rows,
            operation="get_journal_entries_in_range",
        )


__all__ = [
    "ALIGNMENT_LEVEL",
    "CrossDomainBackend",
]
