"""
User Context Queries - Cypher Query Definitions and Execution
==============================================================

**EXTRACTED (December 2025):** From user_context_builder.py for separation of concerns.

This module contains:
- RICH_CONTEXT_STATEMENTS: the rich context's graph reads — one statement per read
  family (tasks & goals, habits & events, habit adherence, principles & choices,
  principle support, principle choice outcomes, knowledge, curriculum, learner state,
  life-path knowledge), run
  concurrently and merged into one map
- SUBMISSION_STATS_QUERY: the learning-loop tail (submission & feedback stats), its own statement
- ENTRY_KNOWLEDGE_APPLIED_QUERY: the entry→Ku applied-knowledge rows, its own statement
- CONSOLIDATED_QUERY: Standard context query (UIDs, and the small per-entity rows the
  populator reads its verdicts from)
- UserContextQueryExecutor: Query execution with error handling

Why one statement per family and not one: a Cypher statement is served from the server's
plan cache only up to a size — cumulative across MATCHes, WITHs and the RETURN
map — past which it is re-planned on every execution (~0.5 s self-hosted, ~1 s
on AuraDB Free, against ~40 ms of execution), and the planner's cost grows
faster than linearly with statement size, so the cold first build is set by the
largest statement. Each statement here reads one family, carries only its own
names through its WITH lists, and returns the partial of the ``mega_data`` map
it owns; ``tests/integration/test_user_context_plan_cache.py`` pins every one
of them under the edge, and ``test_rich_context_statement_equivalence.py`` pins
what the merged map contains. A new read family is a new registry entry; a key on a
row a statement already projects may join it while the plan-cache guard passes.

A node a statement returns whole is every property but its vector
(``n {.*, embedding: null}``): an embedded node stores ``EmbeddingGeometry.DIMENSION``
floats that no model holds (``core/models/node_state.py``), which returned would be
most of a reply. The override lands on every node, so the key is in each map, with no
value; ``read_rich_context_nodes`` reads the map as the node's model either way.

Architecture:
- Pure query logic, no context population
- Used by UserContextBuilder for orchestration

Protocol: core/ports/user_context_protocols.py (UserContextQueryOperations) —
UserContextBuilder and the UserService facade type their handles against that
port, never against this class (SKUEL023 / ADR-044). The port is an ISP slice:
``fetch_current_ps_uids`` is deliberately absent because nothing calls it.
"""

import asyncio
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple

from adapters.persistence.neo4j.query.cypher import (
    CURRICULUM_COMPOSITION_EDGES,
    build_far_node_clause,
)
from adapters.persistence.neo4j.query.cypher.choice_fragments import (
    build_choice_decided_predicate,
    build_choice_outcome_tally,
    build_choice_pending_predicate,
)
from adapters.persistence.neo4j.query.cypher.habit_fragments import (
    HABIT_WINDOW_END_PARAM,
    HABIT_WINDOW_START_PARAM,
    build_habit_window_completion_stamps,
)
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_state,
)
from adapters.persistence.neo4j.rich_context_reader import read_rich_context_nodes
from core.constants import KnowledgeLinkConfidence
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.pipeline import ReportSource
from core.models.habit.adherence import adherence_window_bounds
from core.models.pathways.knowledge_standing import mastered_edge
from core.models.relationship_names import RelationshipName
from core.models.search_request import REVISION_STATE_TO_DO
from core.models.type_hints import UserUID
from core.ports.query_types import (
    CurrentPathStepItem,
    EnrollmentRow,
    EntryKnowledgeAppliedRow,
    EventStandingRow,
    GoalPaceRow,
    GroupSummary,
    HabitAdherenceRow,
    MasteredPathStepItem,
)
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.sort_functions import get_updated_timestamp
from core.utils.timestamp_helpers import (
    EARLIEST_INSTANT,
    day_of,
    instant_of,
    today_in,
    week_bounds,
)
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.ports import QueryExecutor

logger = get_logger(__name__)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def _sort_by_last_viewed_at(item: Mapping[str, object]) -> datetime:
    """A view's ``last_viewed_at`` as its instant — any stored shape; absent or unreadable first."""
    return instant_of(item["last_viewed_at"], current_zone()) or EARLIEST_INSTANT


def _habit_adherence_row(
    item: Mapping[str, Any],  # boundary: one projected map from a Neo4j record
) -> HabitAdherenceRow:
    """A consolidated ``habit_data`` item's adherence inputs — the streak stays behind."""
    return {
        "uid": item["uid"],
        "completion_stamps": item["completion_stamps"],
        "recurrence_pattern": item["recurrence_pattern"],
        "target_days_per_week": item["target_days_per_week"],
        "created_at": item["created_at"],
        "started_at": item["started_at"],
        "status": item["status"],
        "last_completed": item["last_completed"],
        "recurrence_end_date": item["recurrence_end_date"],
        "is_identity_habit": item["is_identity_habit"],
    }


def _goal_pace_row(
    item: Mapping[str, Any],  # boundary: one projected map from a Neo4j record
) -> GoalPaceRow:
    """A consolidated ``goal_data`` item's pace inputs — the goal type stays behind."""
    return {
        "uid": item["uid"],
        "progress": item["progress"],
        "start_date": item["start_date"],
        "target_date": item["target_date"],
    }


def _event_standing_row(
    item: Mapping[str, Any],  # boundary: one projected map from a Neo4j record
) -> EventStandingRow:
    """A consolidated ``event_standing`` item, key by key."""
    return {
        "uid": item["uid"],
        "event_date": item["event_date"],
        "status": item["status"],
        "recurrence_pattern": item["recurrence_pattern"],
    }


def _enrollment_row(
    item: Mapping[str, Any],  # boundary: one projected map from a Neo4j record
) -> EnrollmentRow:
    """A consolidated ``enrollments`` item, key by key."""
    return {
        "uid": item["uid"],
        "status": item["status"],
        "enrolled_at": item["enrolled_at"],
    }


def today_and_week_params() -> dict[str, str]:
    """``$today``, and ``$week_start`` / ``$week_end``: the Monday and the Sunday of its week.

    Today in the current zone — the context user's (``zone_scope``).
    """
    today = today_in(current_zone())
    monday, sunday = week_bounds(today)
    return {
        "today": today.isoformat(),
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
    }


def habit_window_params() -> dict[str, str]:
    """``$habit_window_start`` / ``$habit_window_end``: the adherence window as of today.

    Today in the current zone — the context user's (``zone_scope``) — whatever
    activity window a rich build was asked for: adherence is "how well is this
    habit kept now", so its window always ends today.
    """
    start, end = adherence_window_bounds(current_zone())
    return {HABIT_WINDOW_START_PARAM: start.isoformat(), HABIT_WINDOW_END_PARAM: end.isoformat()}


def build_consolidated_query_params(
    user_uid: UserUID,
) -> dict[str, Any]:  # boundary: Cypher parameters — strings, lists and numbers by name
    """The parameter map CONSOLIDATED_QUERY runs with — one builder for the
    executor and the plan-cache guard. ``$today`` and the week it is in are days in
    the current zone."""
    return {
        "user_uid": user_uid,
        **today_and_week_params(),
        **habit_window_params(),
        **STATUS_PARAMS,
    }


# =============================================================================
# STATUS-SET PARAMETERS
# =============================================================================

# The rich-context statements and CONSOLIDATED_QUERY express the same status-set
# business rules ("which statuses count as open / overdue-eligible / pending").
# They ride in as parameters computed from EntityStatus so each rule exists
# exactly once and cannot drift between the statements or from the enum.
STATUS_PARAMS: dict[str, Any] = {
    "open_task_statuses": [
        EntityStatus.DRAFT.value,
        EntityStatus.SCHEDULED.value,
        EntityStatus.ACTIVE.value,
        EntityStatus.BLOCKED.value,
    ],
    "overdue_eligible_task_statuses": [
        EntityStatus.DRAFT.value,
        EntityStatus.SCHEDULED.value,
        EntityStatus.ACTIVE.value,
    ],
    "open_ps_statuses": [EntityStatus.DRAFT.value, EntityStatus.ACTIVE.value],
    "status_active": EntityStatus.ACTIVE.value,
    "status_completed": EntityStatus.COMPLETED.value,
    # Events: today's events are what the day holds, done or not, without the
    # cancelled (not closed). The upcoming set is calendar coverage — every event
    # dated today or later, whatever its status — which the habit scheduler and
    # the period counts read; a reader that needs "still to happen" checks the status.
    "closed_statuses": sorted(EntityStatus.closed_values()),
    # The processor_type of an admin-written ActivityReport — the latest-report
    # read in both statements excludes it (Submit & Share arc R11); bound here
    # so the enum stays the one source of the value.
    "human_report_source": ReportSource.HUMAN.value,
}


class FocusKind(NamedTuple):
    """One kind of thing a user focuses on: its label, and the statuses it may hold."""

    label: NeoLabel
    statuses: tuple[str, ...]


# What a user's ``FOCUSES_ON`` edge may point at. A focus is a task the statements
# below list as open, or a goal they list as active: the door that moves the edge
# admits these statuses and no other (``UserBackend.move_focus``), and the populator
# reads a focus only among the uids those lists hold — so the two never disagree
# about which statuses count.
FOCUS_KINDS: Mapping[EntityType, FocusKind] = MappingProxyType(
    {
        EntityType.TASK: FocusKind(NeoLabel.TASK, tuple(STATUS_PARAMS["open_task_statuses"])),
        EntityType.GOAL: FocusKind(NeoLabel.GOAL, (STATUS_PARAMS["status_active"],)),
    }
)

# The uids the user's focus edges point at, as a key on the user's row. One edge
# type reaches a task and a goal; the populator tells them apart by the list that
# holds each uid.
_FOCUS_UIDS = f"[(user)-[:{RelationshipName.FOCUSES_ON.value}]->(focus:Entity) | focus.uid]"
_FOCUS_UIDS_TOKEN = "__FOCUS_UIDS__"


# =============================================================================
# QUERY CONSTANTS
# =============================================================================

# ``__COMPOSITION_EDGES__`` is substituted below with the ONE canonical
# PathStep→Ku alternation — in every statement that rolls activity→knowledge
# edges up to Ku grain (tasks, habits, events, principles, choices; five
# rollups). Substituted rather than interpolated because these statements are
# plain strings full of Cypher map literals, and an f-string would mean
# doubling every brace to share one token.
#
# It must be shared: these rollups and the batched substance scorer
# (PsIntelligenceBackend.fetch_taught_ku_uids_for_steps) score the SAME learner
# against the SAME Kus for the detail pages and the weekly metric respectively.
# A rename that moved one and not the other would put two different personal
# scores on the same knowledge.
_COMPOSITION_EDGES_TOKEN = "__COMPOSITION_EDGES__"

# A revision's state under the one rule (build_revision_state), composed into the
# pending revisions read so it cannot drift from the `/search` card that reads it too.
_REVISION_STATE_TOKEN = "__REVISION_STATE__"
_REVISION_TO_DO_TOKEN = "__REVISION_TO_DO__"

# A choice awaiting its decision (``Choice.is_pending``) — composed into both
# statements that list ``pending_choice_uids``, never restated in either.
_CHOICE_PENDING_TOKEN = "__CHOICE_PENDING__"
_CHOICE_PENDING = build_choice_pending_predicate("choice")

# A decided choice (``Choice.is_decided``) — composed into both statements that list
# ``resolved_choice_uids`` (CONSOLIDATED_QUERY and PRINCIPLES_AND_CHOICES_QUERY), never
# restated in either.
_CHOICE_DECIDED_TOKEN = "__CHOICE_DECIDED__"
_CHOICE_DECIDED = build_choice_decided_predicate("choice")

# One event's standing inputs (``EventStandingRow``) — its day, its status and its
# recurrence pattern, which ``populate_event_standing`` reads into the completed, the
# missed and the recurring events — projected by HABITS_AND_EVENTS_QUERY and
# CONSOLIDATED_QUERY from this one spelling. The day is the first ten characters of the
# stored value, the reading both statements' own date comparisons use. The statements
# carry no verdict: "missed" changes with the day it is asked on.
_EVENT_STANDING_FIELDS_TOKEN = "__EVENT_STANDING_FIELDS__"
_EVENT_STANDING_FIELDS = (
    "uid: event.uid, "
    "event_date: left(toString(event.event_date), 10), "
    "status: event.status, "
    "recurrence_pattern: event.recurrence_pattern"
)

# One enrollment's standing inputs (``EnrollmentRow``) — the path, the status the edge
# holds and when the learner enrolled, which ``populate_path_standing`` reads into the
# completed paths and the current one — projected by CURRICULUM_QUERY and
# CONSOLIDATED_QUERY from this one spelling, each over its own match of the edge.
_ENROLLMENT_FIELDS_TOKEN = "__ENROLLMENT_FIELDS__"
_ENROLLMENT_FIELDS = "uid: lp.uid, status: enrolled.status, enrolled_at: enrolled.enrolled_at"

# How a list of choices turned out (``PrincipleChoiceOutcomes``) — composed, never restated.
_OUTCOME_TALLY_TOKEN = "__OUTCOME_TALLY__"

# An active habit's adherence inputs (``HabitAdherenceRow``) — its completion
# stamps in the window, the frequency, the creation and start stamps and the schedule end
# ``habit_adherence`` reads, and the status and last completion ``habit_at_risk``
# reads — and its identity mark, which with the frequency sorts it into the context's
# habit lists (``populate_habit_kinds``) — projected by HABIT_ADHERENCE_QUERY
# and CONSOLIDATED_QUERY from this one spelling. The statements carry the count,
# never a rate: the rate is derived at read time by the populator.
_HABIT_ADHERENCE_FIELDS_TOKEN = "__HABIT_ADHERENCE_FIELDS__"
_HABIT_ADHERENCE_FIELDS = (
    f"completion_stamps: {build_habit_window_completion_stamps('user', 'habit')}, "
    "recurrence_pattern: habit.recurrence_pattern, "
    "target_days_per_week: habit.target_days_per_week, "
    "created_at: habit.created_at, "
    "started_at: habit.started_at, "
    "status: habit.status, "
    "last_completed: habit.last_completed, "
    "recurrence_end_date: habit.recurrence_end_date, "
    "is_identity_habit: habit.is_identity_habit"
)

# A node read across an edge from one of the user's entities — or, through shared
# curriculum, a node of a user-owned type — is the anchored user's own or published
# shared content. ``__FAR(alias)__`` in a statement is THE far-node predicate
# (``build_far_node_clause``) for that alias under the statement's ``(user:User)``
# anchor: another user's node, or a draft, is left out as if the edge were absent.
# A statement that carries the token runs with ``FAR_NODE_PARAMS``.
_FAR_NODE_TOKEN = re.compile(r"__FAR\((\w+)\)__")
_FAR_NODE_ANCHOR_OWNERS = "[user.uid]"


def _far_node(alias: str) -> tuple[str, dict[str, str]]:
    return build_far_node_clause(alias, _FAR_NODE_ANCHOR_OWNERS)


FAR_NODE_PARAMS = _far_node("far")[1]


def _far_node_fragment(token: re.Match[str]) -> str:
    return _far_node(token.group(1))[0]


def _tie_far_nodes(statement: str) -> str:
    """Expand every ``__FAR(alias)__`` token in a statement into the far-node predicate."""
    return _FAR_NODE_TOKEN.sub(_far_node_fragment, statement)


# Tasks and goals — one statement because progress_counts spans both and a task's
# row projects the goals it contributes to (contributing_goals).
TASKS_AND_GOALS_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// ====================================================================
// TASKS - Fetch with BOTH UIDs and rich data
// ====================================================================
OPTIONAL MATCH (user)-[:OWNS]->(task:Task)

// Collect UIDs by status (for standard context)
WITH user,
     collect(CASE WHEN task.status IN $open_task_statuses THEN task.uid END) as active_task_uids,
     collect(CASE WHEN task.status = $status_completed THEN task.uid END) as completed_task_uids,
     collect(CASE WHEN task.status IN $overdue_eligible_task_statuses AND task.due_date IS NOT NULL AND date(left(toString(task.due_date), 10)) < date($today) THEN task.uid END) as overdue_task_uids,
     collect(CASE WHEN task.due_date IS NOT NULL AND date(left(toString(task.due_date), 10)) = date($today) THEN task.uid END) as today_task_uids,
     collect(CASE WHEN task.due_date IS NOT NULL AND date($week_start) <= date(left(toString(task.due_date), 10)) <= date($week_end) THEN task.uid END) as this_week_task_uids,
     collect(task) as all_tasks_nodes

// Filter tasks for rich data — the predicate is on the ROW itself (a predicate on the
// neighbourhood OPTIONAL MATCH nulls the subtask and keeps the row): open status always
// included; otherwise touched since $window_start, with NO upper bound — the report
// mapper's own stamps (completion_date …) are the bound, so a task completed inside a
// period but edited after it still reaches it. updated_at is an ISO string, hence the
// datetime() coercion (a bare string >= datetime comparison is null, admitting nothing).
// The comprehension keeps the null-row guard: a user whose tasks are all untouched still
// yields one row, not zero.
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     [t IN all_tasks_nodes WHERE t.status IN $open_task_statuses OR datetime(t.updated_at) >= datetime($window_start)] as window_task_nodes
UNWIND CASE WHEN size(window_task_nodes) > 0 THEN window_task_nodes ELSE [null] END as task
OPTIONAL MATCH (task)-[:HAS_SUBTASK]->(subtask:Task)
WHERE task IS NOT NULL AND __FAR(subtask)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, collect(DISTINCT CASE WHEN subtask IS NOT NULL THEN {uid: subtask.uid, title: subtask.title, status: subtask.status} END) as task_subtasks

OPTIONAL MATCH (task)-[dep_rel:DEPENDS_ON]->(dependency:Task)
WHERE task IS NOT NULL AND coalesce(dep_rel.confidence, 1.0) >= $min_confidence AND __FAR(dependency)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, task_subtasks,
     collect(DISTINCT CASE WHEN dependency IS NOT NULL THEN {uid: dependency.uid, title: dependency.title, confidence: dep_rel.confidence} END) as task_dependencies

// Roll activity→knowledge edges up to atomic Ku grain (ADR-046 § Ku-grain substance):
// keep direct :Ku targets (1-hop) and bridge :PathStep targets to the Kus they
// compose via the canonical curriculum triple (CURRICULUM_COMPOSITION_EDGES)
// (2-hop). DISTINCT per task.
//
// All three edges, not the two this listed until 2026-08-12: the substance write
// fan-out (KuBackend.increment_substance) and the step→Ku readers
// (PsIntelligenceBackend.fetch_taught_ku*) all traverse the triple, so a
// narrower rollup here credited the learner for fewer Kus than the step's own
// composition claims — knowledge reachable only over CONTAINS_KNOWLEDGE scored a
// flat zero for them however much they had applied it.
OPTIONAL MATCH (task)-[app_rel:APPLIES_KNOWLEDGE]->(applied:Entity)
WHERE task IS NOT NULL AND coalesce(app_rel.confidence, 1.0) >= $min_confidence AND __FAR(applied)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, task_subtasks, task_dependencies,
     collect(DISTINCT applied) as applied_nodes
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, task_subtasks, task_dependencies,
     [n IN applied_nodes WHERE n:Ku | {uid: n.uid, title: n.title}] +
     reduce(acc = [], p IN applied_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | {uid: k.uid, title: k.title}])
     as task_knowledge

// A task's knowledge prerequisites: the Kus it requires, at Ku grain as written (an
// edge to anything else is not read, and nothing is rolled down from a step). Applied
// knowledge, above, is what the task practises; this is what it waits on.
OPTIONAL MATCH (task)-[treq_rel:REQUIRES_KNOWLEDGE]->(treq:Ku)
WHERE task IS NOT NULL AND coalesce(treq_rel.confidence, 1.0) >= $min_confidence AND __FAR(treq)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, task_subtasks, task_dependencies, task_knowledge,
     collect(DISTINCT CASE WHEN treq IS NOT NULL THEN {uid: treq.uid, title: treq.title} END) as task_required

// A task contributes to any number of goals: collected per task, so a task with two
// goals is one row carrying both.
OPTIONAL MATCH (task)-[:CONTRIBUTES_TO_GOAL]->(goal:Goal)
WHERE task IS NOT NULL AND __FAR(goal)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     task, task_subtasks, task_dependencies, task_knowledge, task_required,
     collect(DISTINCT CASE WHEN goal IS NOT NULL THEN {uid: goal.uid, title: goal.title, progress: coalesce(goal.progress_percentage, 0.0) / 100.0} END) as task_goals
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     collect(CASE WHEN task IS NOT NULL THEN {
         entity: task {.*, embedding: null},
         graph_context: {
             subtasks: task_subtasks,
             dependencies: task_dependencies,
             applied_knowledge: task_knowledge,
             required_knowledge: task_required,
             contributing_goals: task_goals
         }
     } END) as tasks_rich

// ====================================================================
// GOALS - Fetch with BOTH UIDs and rich data
// ====================================================================
// progress_percentage (0-100) is the Goal's only progress field; every
// progress emitted below is scaled to the 0-1 fraction context.goal_progress speaks.
OPTIONAL MATCH (user)-[:OWNS]->(goal:Goal)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids, tasks_rich,
     collect(CASE WHEN goal.status = $status_active THEN goal.uid END) as active_goal_uids,
     collect(CASE WHEN goal.status = $status_completed THEN goal.uid END) as completed_goal_uids,
     collect(CASE WHEN goal IS NOT NULL THEN {uid: goal.uid, progress: coalesce(goal.progress_percentage, 0.0) / 100.0, start_date: goal.start_date, target_date: goal.target_date} END) as goal_progress_data,
     collect(goal) as all_goals_nodes

// Filter goals for rich data — on the row, as the tasks above: active always included;
// otherwise touched since $window_start (coerced, no upper bound).
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids, tasks_rich,
     active_goal_uids, completed_goal_uids, goal_progress_data,
     [g IN all_goals_nodes WHERE g.status = $status_active OR datetime(g.updated_at) >= datetime($window_start)] as window_goal_nodes
UNWIND CASE WHEN size(window_goal_nodes) > 0 THEN window_goal_nodes ELSE [null] END as goal
OPTIONAL MATCH (goal)-[:HAS_SUBGOAL]->(subgoal:Goal)
WHERE goal IS NOT NULL AND __FAR(subgoal)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids, tasks_rich,
     active_goal_uids, completed_goal_uids, goal_progress_data,
     goal,
     collect(DISTINCT CASE WHEN subgoal IS NOT NULL THEN {uid: subgoal.uid, title: subgoal.title, progress: coalesce(subgoal.progress_percentage, 0.0) / 100.0} END) as goal_subgoals

OPTIONAL MATCH (goal)-[req_rel:REQUIRES_KNOWLEDGE]->(req_ku:Entity)
WHERE goal IS NOT NULL AND coalesce(req_rel.confidence, 1.0) >= $min_confidence AND __FAR(req_ku)__
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids, tasks_rich,
     active_goal_uids, completed_goal_uids, goal_progress_data,
     goal, goal_subgoals,
     collect(DISTINCT CASE WHEN req_ku IS NOT NULL THEN {uid: req_ku.uid, title: req_ku.title, confidence: req_rel.confidence} END) as goal_required_knowledge

WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids, tasks_rich,
     active_goal_uids, completed_goal_uids, goal_progress_data,
     // No milestone_progress: Goal.milestones is stored as a JSON string
     // (neo4j_mapper serializes a list of maps), which Cypher can neither
     // iterate nor count; it is derived from the parsed Goal when needed
     // (GOALS_CONFIG), and the goal's map carries the string for that.
     collect(CASE WHEN goal IS NOT NULL THEN {
         entity: goal {.*, embedding: null},
         graph_context: {
             sub_goals: goal_subgoals,
             required_knowledge: goal_required_knowledge
         }
     } END) as goals_rich

RETURN {
    uids: {
        active_task_uids: [uid IN active_task_uids WHERE uid IS NOT NULL],
        completed_task_uids: [uid IN completed_task_uids WHERE uid IS NOT NULL],
        overdue_task_uids: [uid IN overdue_task_uids WHERE uid IS NOT NULL],
        today_task_uids: [uid IN today_task_uids WHERE uid IS NOT NULL],
        this_week_task_uids: [uid IN this_week_task_uids WHERE uid IS NOT NULL],
        active_goal_uids: [uid IN active_goal_uids WHERE uid IS NOT NULL],
        completed_goal_uids: [uid IN completed_goal_uids WHERE uid IS NOT NULL],
        goal_progress: [item IN goal_progress_data WHERE item.uid IS NOT NULL]
    },
    entities: {
        tasks: [item IN tasks_rich WHERE item.entity IS NOT NULL],
        goals: [item IN goals_rich WHERE item.entity IS NOT NULL]
    },
    progress_counts: {
        tasks_completed: size([uid IN completed_task_uids WHERE uid IS NOT NULL]),
        tasks_total: size([uid IN active_task_uids WHERE uid IS NOT NULL]) + size([uid IN completed_task_uids WHERE uid IS NOT NULL]),
        goals_completed: size([uid IN completed_goal_uids WHERE uid IS NOT NULL]),
        goals_total: size([uid IN active_goal_uids WHERE uid IS NOT NULL]) + size([uid IN completed_goal_uids WHERE uid IS NOT NULL])
    }
} as result
""".replace(_COMPOSITION_EDGES_TOKEN, CURRICULUM_COMPOSITION_EDGES)
)

# Habits and events — the practice pair: an event's reinforced_habits are the same
# Habit rows the habits section projects. The events match reads every event the user
# owns, so each has a standing row (``event_standing``: completed long ago, or missed
# last week, is still completed or missed); the two uid lists and the rich rows keep to
# the events dated on or after the window's first day.
# A habit's prerequisites arrive two ways. REQUIRES_PREREQUISITE_HABIT (outgoing) is the
# canonical vocabulary: what HABITS_CONFIG declares in prerequisite_relationship_names,
# what PrerequisiteChecker and HabitsPlanningService read via the ``prerequisite_habits``
# key, and what habit creation writes. The incoming ENABLES_HABIT / PREREQUISITE_FOR pair
# is matched beside it. The pattern comprehension mirrors habit_applied_knowledge; the
# reduce dedupes a habit linked both ways (pure Cypher).
HABITS_AND_EVENTS_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// ====================================================================
// HABITS - Fetch UIDs, metadata, AND rich data with graph neighborhoods
// ====================================================================
OPTIONAL MATCH (user)-[:OWNS]->(habit:Habit)
WHERE habit.status = $status_active OR datetime(habit.updated_at) >= datetime($window_start)
WITH user,
     collect(CASE WHEN habit.status = $status_active THEN habit.uid END) as active_habit_uids,
     collect(CASE WHEN habit.status = $status_active THEN {uid: habit.uid, streak: coalesce(habit.current_streak, 0)} END) as habit_metadata,
     collect(habit) as all_habit_nodes

// Filter habits for rich data (with graph neighborhoods)
UNWIND CASE WHEN size(all_habit_nodes) > 0 THEN all_habit_nodes ELSE [null] END as habit
OPTIONAL MATCH (habit)-[:SUPPORTS_GOAL]->(linked_goal:Goal)
WHERE habit IS NOT NULL AND __FAR(linked_goal)__
WITH user, active_habit_uids, habit_metadata,
     habit, collect(DISTINCT CASE WHEN linked_goal IS NOT NULL THEN {uid: linked_goal.uid, title: linked_goal.title, status: linked_goal.status} END) as habit_linked_goals

// Roll activity→knowledge edges up to atomic Ku grain (ADR-046 § Ku-grain substance).
OPTIONAL MATCH (habit)-[:APPLIES_KNOWLEDGE|REINFORCES_KNOWLEDGE]->(habit_applied:Entity)
WHERE habit IS NOT NULL AND __FAR(habit_applied)__
WITH user, active_habit_uids, habit_metadata,
     habit, habit_linked_goals,
     collect(DISTINCT habit_applied) as habit_applied_nodes
WITH user, active_habit_uids, habit_metadata,
     habit, habit_linked_goals,
     [n IN habit_applied_nodes WHERE n:Ku | {uid: n.uid, title: n.title}] +
     reduce(acc = [], p IN habit_applied_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | {uid: k.uid, title: k.title}])
     as habit_applied_knowledge

// Prerequisites arrive two ways (both spellings of the link, deduped).
OPTIONAL MATCH (prereq_habit:Habit)-[:ENABLES_HABIT|PREREQUISITE_FOR]->(habit)
WHERE habit IS NOT NULL AND __FAR(prereq_habit)__
WITH user, active_habit_uids, habit_metadata,
     habit, habit_linked_goals, habit_applied_knowledge,
     collect(DISTINCT CASE WHEN prereq_habit IS NOT NULL THEN {uid: prereq_habit.uid, title: prereq_habit.title} END) +
     [(habit)-[:REQUIRES_PREREQUISITE_HABIT]->(rp:Habit) WHERE __FAR(rp)__ | {uid: rp.uid, title: rp.title}]
     as habit_prerequisites_raw
WITH user, active_habit_uids, habit_metadata,
     habit, habit_linked_goals, habit_applied_knowledge,
     reduce(acc = [], p IN habit_prerequisites_raw |
            CASE WHEN p IN acc THEN acc ELSE acc + p END) as habit_prerequisites

WITH user, active_habit_uids, habit_metadata,
     collect(CASE WHEN habit IS NOT NULL THEN {
         entity: habit {.*, embedding: null},
         graph_context: {
             linked_goals: habit_linked_goals,
             applied_knowledge: habit_applied_knowledge,
             prerequisites: [p IN habit_prerequisites WHERE p.uid IS NOT NULL]
         }
     } END) as habits_rich

// ====================================================================
// EVENTS - Fetch UIDs AND rich data with graph neighborhoods
// ====================================================================
OPTIONAL MATCH (user)-[:OWNS]->(event:Event)
WITH user, active_habit_uids, habit_metadata, habits_rich, event,
     date(left(toString(event.event_date), 10)) >= date($window_start_day) as in_window
WITH user, active_habit_uids, habit_metadata, habits_rich,
     collect(CASE WHEN in_window
                   AND date(left(toString(event.event_date), 10)) >= date($today) THEN event.uid END) as upcoming_event_uids,
     collect(CASE WHEN in_window
                   AND date(left(toString(event.event_date), 10)) = date($today)
                   AND NOT coalesce(event.status, '') IN $closed_statuses THEN event.uid END) as today_event_uids,
     collect(CASE WHEN event IS NOT NULL THEN {__EVENT_STANDING_FIELDS__} END) as event_standing,
     collect(CASE WHEN in_window THEN event END) as all_event_nodes

// Rich rows for the window's events
UNWIND CASE WHEN size(all_event_nodes) > 0 THEN all_event_nodes ELSE [null] END as event
// Roll activity→knowledge edges up to atomic Ku grain (ADR-046 § Ku-grain substance).
OPTIONAL MATCH (event)-[:APPLIES_KNOWLEDGE]->(event_applied:Entity)
WHERE event IS NOT NULL AND __FAR(event_applied)__
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     event, collect(DISTINCT event_applied) as event_applied_nodes
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     event, (
       [n IN event_applied_nodes WHERE n:Ku | {uid: n.uid, title: n.title}] +
       reduce(acc = [], p IN event_applied_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | {uid: k.uid, title: k.title}])
     )[0..10] as event_applied_knowledge

OPTIONAL MATCH (event)-[:CONTRIBUTES_TO_GOAL]->(event_goal:Goal)
WHERE event IS NOT NULL AND __FAR(event_goal)__
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     event, event_applied_knowledge,
     collect(DISTINCT CASE WHEN event_goal IS NOT NULL THEN {uid: event_goal.uid, title: event_goal.title, status: event_goal.status} END)[0..10] as event_linked_goals

OPTIONAL MATCH (event)-[:CONFLICTS_WITH]-(conflicting_event:Event)
WHERE event IS NOT NULL AND conflicting_event.uid <> event.uid AND __FAR(conflicting_event)__
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     event, event_applied_knowledge, event_linked_goals,
     collect(DISTINCT CASE WHEN conflicting_event IS NOT NULL THEN {uid: conflicting_event.uid, title: conflicting_event.title} END)[0..5] as event_conflicting_events

// Event → Habit reinforcement edge. Loaded into graph_context.reinforced_habits.
OPTIONAL MATCH (event)-[:REINFORCES_HABIT]->(event_reinforced_habit:Habit)
WHERE event IS NOT NULL AND __FAR(event_reinforced_habit)__
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     event, event_applied_knowledge, event_linked_goals, event_conflicting_events,
     collect(DISTINCT CASE WHEN event_reinforced_habit IS NOT NULL THEN {uid: event_reinforced_habit.uid, title: event_reinforced_habit.title} END)[0..10] as event_reinforced_habits

// Aggregate events into rich format
WITH user, active_habit_uids, habit_metadata, habits_rich,
     upcoming_event_uids, today_event_uids, event_standing,
     collect(CASE WHEN event IS NOT NULL THEN {
         entity: event {.*, embedding: null},
         graph_context: {
             applied_knowledge: event_applied_knowledge,
             linked_goals: event_linked_goals,
             conflicting_events: event_conflicting_events,
             reinforced_habits: event_reinforced_habits
         }
     } END) as events_rich

RETURN {
    uids: {
        active_habit_uids: active_habit_uids,
        upcoming_event_uids: upcoming_event_uids,
        today_event_uids: [uid IN today_event_uids WHERE uid IS NOT NULL],
        event_standing: event_standing,
        habit_metadata: habit_metadata
    },
    entities: {
        habits: [item IN habits_rich WHERE item.entity IS NOT NULL],
        events: [item IN events_rich WHERE item.entity IS NOT NULL]
    }
} as result
""".replace(_COMPOSITION_EDGES_TOKEN, CURRICULUM_COMPOSITION_EDGES).replace(
        _EVENT_STANDING_FIELDS_TOKEN, _EVENT_STANDING_FIELDS
    )
)

# Principles and choices — the values pair the populator integrates
# (populate_principle_choice_integration reads both projections together). The choices
# match reads every choice the user owns: the pending and the decided
# (``resolved_choice_uids``, with no window) are listed from all of them, the rich rows
# keep to the pending and the window's.
PRINCIPLES_AND_CHOICES_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// PRINCIPLES - Fetch UIDs AND rich data with graph neighborhoods
// Every owned principle is projected; only an active one is a core principle (the
// standard build's line).
OPTIONAL MATCH (user)-[:OWNS]->(principle:Principle)
WITH user,
     collect(CASE WHEN principle.status = $status_active THEN principle.uid END) as core_principle_uids,
     collect(principle) as all_principle_nodes

// Filter principles for rich data (with graph neighborhoods)
UNWIND CASE WHEN size(all_principle_nodes) > 0 THEN all_principle_nodes ELSE [null] END as principle
// Roll activity→knowledge edges up to atomic Ku grain (ADR-046 § Ku-grain substance).
OPTIONAL MATCH (principle)-[:GROUNDED_IN_KNOWLEDGE]->(principle_grounded:Entity)
WHERE principle IS NOT NULL AND __FAR(principle_grounded)__
WITH user, core_principle_uids,
     principle, collect(DISTINCT principle_grounded) as principle_grounded_nodes
WITH user, core_principle_uids,
     principle, (
       [n IN principle_grounded_nodes WHERE n:Ku | {uid: n.uid, title: n.title}] +
       reduce(acc = [], p IN principle_grounded_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | {uid: k.uid, title: k.title}])
     )[0..10] as principle_grounded_knowledge

OPTIONAL MATCH (principle)-[:INFORMS_CHOICE]->(principle_choice:Choice)
WHERE principle IS NOT NULL AND __FAR(principle_choice)__
WITH user, core_principle_uids,
     principle, principle_grounded_knowledge,
     collect(DISTINCT CASE WHEN principle_choice IS NOT NULL THEN {uid: principle_choice.uid, title: principle_choice.title} END)[0..10] as principle_guided_choices

OPTIONAL MATCH (principle_habit:Habit)-[:EMBODIES_PRINCIPLE]->(principle)
WHERE principle IS NOT NULL AND __FAR(principle_habit)__
WITH user, core_principle_uids,
     principle, principle_grounded_knowledge, principle_guided_choices,
     collect(DISTINCT CASE WHEN principle_habit IS NOT NULL THEN {uid: principle_habit.uid, title: principle_habit.title} END)[0..10] as principle_embodying_habits

OPTIONAL MATCH (principle_task:Task)-[:ALIGNED_WITH_PRINCIPLE]->(principle)
WHERE principle IS NOT NULL AND __FAR(principle_task)__
WITH user, core_principle_uids,
     principle, principle_grounded_knowledge, principle_guided_choices, principle_embodying_habits,
     collect(DISTINCT CASE WHEN principle_task IS NOT NULL THEN {uid: principle_task.uid, title: principle_task.title, status: principle_task.status} END)[0..10] as principle_aligned_tasks

// Aggregate principles into rich format
WITH user, core_principle_uids,
     collect(CASE WHEN principle IS NOT NULL THEN {
         entity: principle {.*, embedding: null},
         graph_context: {
             grounded_knowledge: principle_grounded_knowledge,
             guided_choices: principle_guided_choices,
             embodying_habits: principle_embodying_habits,
             aligned_tasks: principle_aligned_tasks
         }
     } END) as principles_rich

// CHOICES - UIDs over every owned choice; rich data for the pending and the window's
OPTIONAL MATCH (user)-[:OWNS]->(choice:Choice)
WITH user, core_principle_uids, principles_rich,
     collect(CASE WHEN __CHOICE_PENDING__ THEN choice.uid END) as pending_choice_uids,
     collect(CASE WHEN __CHOICE_DECIDED__ THEN choice.uid END) as resolved_choice_uids,
     collect(CASE WHEN __CHOICE_PENDING__
                   OR datetime(choice.created_at) >= datetime($window_start)
                   OR (choice.decided_at IS NOT NULL AND datetime(choice.decided_at) >= datetime($window_start))
              THEN choice END) as all_choice_nodes

// Filter choices for rich data (with graph neighborhoods)
UNWIND CASE WHEN size(all_choice_nodes) > 0 THEN all_choice_nodes ELSE [null] END as choice
// Roll activity→knowledge edges up to atomic Ku grain (ADR-046 § Ku-grain substance).
OPTIONAL MATCH (choice)-[:INFORMED_BY_KNOWLEDGE]->(choice_informing:Entity)
WHERE choice IS NOT NULL AND __FAR(choice_informing)__
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, collect(DISTINCT choice_informing) as choice_informing_nodes
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, (
       [n IN choice_informing_nodes WHERE n:Ku | {uid: n.uid, title: n.title}] +
       reduce(acc = [], p IN choice_informing_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | {uid: k.uid, title: k.title}])
     )[0..10] as choice_informing_knowledge

OPTIONAL MATCH (choice_principle:Principle)-[:INFORMS_CHOICE]->(choice)
WHERE choice IS NOT NULL AND __FAR(choice_principle)__
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, choice_informing_knowledge,
     collect(DISTINCT CASE WHEN choice_principle IS NOT NULL THEN {uid: choice_principle.uid, title: choice_principle.title} END)[0..10] as choice_guiding_principles

OPTIONAL MATCH (choice)-[:AFFECTS_GOAL]->(choice_goal:Goal)
WHERE choice IS NOT NULL AND __FAR(choice_goal)__
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, choice_informing_knowledge, choice_guiding_principles,
     collect(DISTINCT CASE WHEN choice_goal IS NOT NULL THEN {uid: choice_goal.uid, title: choice_goal.title, status: choice_goal.status} END)[0..10] as choice_affected_goals

OPTIONAL MATCH (choice)-[:OPENS_LEARNING_PATH]->(choice_path:LearningPath)
WHERE choice IS NOT NULL AND __FAR(choice_path)__
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, choice_informing_knowledge, choice_guiding_principles, choice_affected_goals,
     collect(DISTINCT CASE WHEN choice_path IS NOT NULL THEN {uid: choice_path.uid, title: choice_path.title} END)[0..5] as choice_opened_paths

OPTIONAL MATCH (choice_task:Task)-[:IMPLEMENTS_CHOICE]->(choice)
WHERE choice IS NOT NULL AND __FAR(choice_task)__
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     choice, choice_informing_knowledge, choice_guiding_principles, choice_affected_goals, choice_opened_paths,
     collect(DISTINCT CASE WHEN choice_task IS NOT NULL THEN {uid: choice_task.uid, title: choice_task.title, status: choice_task.status} END)[0..10] as choice_implementing_tasks

// Aggregate choices into rich format
WITH user, core_principle_uids, principles_rich,
     pending_choice_uids, resolved_choice_uids,
     collect(CASE WHEN choice IS NOT NULL THEN {
         entity: choice {.*, embedding: null},
         graph_context: {
             informing_knowledge: choice_informing_knowledge,
             guiding_principles: choice_guiding_principles,
             affected_goals: choice_affected_goals,
             opened_paths: choice_opened_paths,
             implementing_tasks: choice_implementing_tasks
         }
     } END) as choices_rich

RETURN {
    uids: {
        core_principle_uids: [uid IN core_principle_uids WHERE uid IS NOT NULL],
        pending_choice_uids: [uid IN pending_choice_uids WHERE uid IS NOT NULL],
        resolved_choice_uids: [uid IN resolved_choice_uids WHERE uid IS NOT NULL]
    },
    entities: {
        principles: [item IN principles_rich WHERE item.entity IS NOT NULL],
        choices: [item IN choices_rich WHERE item.entity IS NOT NULL]
    }
} as result
""".replace(_COMPOSITION_EDGES_TOKEN, CURRICULUM_COMPOSITION_EDGES)
    .replace(_CHOICE_PENDING_TOKEN, _CHOICE_PENDING)
    .replace(_CHOICE_DECIDED_TOKEN, _CHOICE_DECIDED)
)

# Knowledge — every user→Ku edge: mastery / in-progress, viewed, marked as
# read, bookmarked.
KNOWLEDGE_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// ====================================================================
// KNOWLEDGE - Fetch with BOTH UIDs and rich data
// ====================================================================
// :Ku — a PathStep carries both edge types too (IN_PROGRESS = enrollment,
// MASTERED = derived step mastery); the step side is the curriculum read.
OPTIONAL MATCH (user)-[mastered:MASTERED|IN_PROGRESS]->(ku:Entity:Ku)
WITH user,
     collect(CASE WHEN ku IS NOT NULL THEN {
         uid: ku.uid,
         // Which edge the row is: mastered or in progress is the edge, never the score
         edge: type(mastered),
         // MASTERED carries mastery_score; IN_PROGRESS carries progress (0.0-1.0)
         // from KuBackend.mark_in_progress / record_knowledge_progress /
         // UserProgressBackend.record_progress (progress_score covers pre-existing edges).
         // The constants are the last resort for an edge with none.
         score: coalesce(mastered.mastery_score, mastered.progress, mastered.progress_score, CASE WHEN type(mastered) = 'MASTERED' THEN 1.0 ELSE 0.1 END),
         mastered_at: mastered.mastered_at,
         confidence: coalesce(mastered.confidence, 1.0)
     } END) as knowledge_mastery_data,
     collect(ku) as all_knowledge_nodes

// Filter knowledge for rich data (with prerequisites/dependents)
UNWIND CASE WHEN size(all_knowledge_nodes) > 0 THEN all_knowledge_nodes ELSE [null] END as ku
OPTIONAL MATCH (ku)-[prereq_rel:REQUIRES_KNOWLEDGE]->(prereq:Entity)
WHERE ku IS NOT NULL AND coalesce(prereq_rel.confidence, 1.0) >= $min_confidence AND __FAR(prereq)__
WITH user, knowledge_mastery_data,
     ku, collect(DISTINCT CASE WHEN prereq IS NOT NULL THEN {uid: prereq.uid, title: prereq.title, confidence: prereq_rel.confidence} END) as ku_prerequisites

OPTIONAL MATCH (dependent:Entity)-[dep_rel:REQUIRES_KNOWLEDGE]->(ku)
WHERE ku IS NOT NULL AND coalesce(dep_rel.confidence, 1.0) >= $min_confidence AND __FAR(dependent)__
WITH user, knowledge_mastery_data,
     ku, ku_prerequisites,
     collect(DISTINCT CASE WHEN dependent IS NOT NULL THEN {uid: dependent.uid, title: dependent.title, confidence: dep_rel.confidence} END) as ku_dependents

WITH user, knowledge_mastery_data,
     collect(CASE WHEN ku IS NOT NULL THEN {
         uid: ku.uid,
         ku: ku {.*, embedding: null},
         graph_context: {
             prerequisites: ku_prerequisites,
             dependents: ku_dependents
         }
     } END) as knowledge_rich

// ====================================================================
// KU INTERACTION TRACKING (MVP - Phase B)
// ====================================================================
// Track view counts, time spent, and recently viewed KUs from VIEWED relationships
OPTIONAL MATCH (user)-[viewed:VIEWED]->(viewed_ku:Entity)
WITH user, knowledge_mastery_data, knowledge_rich,
     collect(CASE WHEN viewed_ku IS NOT NULL THEN {
         uid: viewed_ku.uid,
         view_count: coalesce(viewed.view_count, 1),
         time_spent_seconds: coalesce(viewed.time_spent_seconds, 0),
         last_viewed_at: viewed.last_viewed_at
     } END) as ku_view_data

// Track marked as read KUs
OPTIONAL MATCH (user)-[:MARKED_AS_READ]->(read_ku:Entity)
WITH user, knowledge_mastery_data, knowledge_rich,
     ku_view_data,
     collect(read_ku.uid) as ku_marked_as_read_uids

// Track bookmarked KUs
OPTIONAL MATCH (user)-[:BOOKMARKED]->(bookmarked_ku:Entity)
WITH user, knowledge_mastery_data, knowledge_rich,
     ku_view_data, ku_marked_as_read_uids,
     collect(bookmarked_ku.uid) as ku_bookmarked_uids

RETURN {
    uids: {
        knowledge_mastery: [item IN knowledge_mastery_data WHERE item.uid IS NOT NULL | {uid: item.uid, edge: item.edge, score: item.score, mastered_at: item.mastered_at, confidence: item.confidence}],
        ku_view_data: [item IN ku_view_data WHERE item.uid IS NOT NULL | {uid: item.uid, view_count: item.view_count, time_spent_seconds: item.time_spent_seconds, last_viewed_at: item.last_viewed_at}],
        ku_marked_as_read_uids: [uid IN ku_marked_as_read_uids WHERE uid IS NOT NULL],
        ku_bookmarked_uids: [uid IN ku_bookmarked_uids WHERE uid IS NOT NULL]
    },
    rich: {
        knowledge: knowledge_rich
    }
} as result
"""
)

# Curriculum structure — enrolled paths, the steps in progress, and the
# user's organizers (emergent MOCs).
CURRICULUM_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// ====================================================================
// LEARNING PATHS - Fetch with BOTH UIDs and rich data
// ====================================================================
OPTIONAL MATCH (user)-[enrolled:ENROLLED_IN|OWNS]->(lp:LearningPath)
WITH user,
     collect(lp.uid) as enrolled_path_uids,
     // a path the user owns without being enrolled in it has no enrollment row
     collect(CASE WHEN type(enrolled) = 'ENROLLED_IN' THEN {__ENROLLMENT_FIELDS__} END) as enrollments,
     collect(lp) as all_lp_nodes

// Filter learning paths for rich data (with graph neighborhoods)
UNWIND CASE WHEN size(all_lp_nodes) > 0 THEN all_lp_nodes ELSE [null] END as lp
// HAS_STEP is the one containment edge (RelationshipName.HAS_STEP), written by
// both ingestion (connections.contains_steps) and the LP step mixin.
OPTIONAL MATCH (lp)-[r_step:HAS_STEP]->(step:PathStep)
WHERE lp IS NOT NULL
WITH user, enrolled_path_uids, enrollments,
     // A path with no HAS_STEP edge yields one unmatched row; collect() drops
     // the null the CASE emits for it, so an empty path collects [] and the
     // derived total_steps / progress_percentage below count real steps only.
     // A step is shared curriculum: this learner has completed it when they
     // hold a MASTERED edge to it (PsMasteryService), never a property on it.
     lp, collect(DISTINCT CASE WHEN step IS NOT NULL THEN {
         uid: step.uid,
         title: step.title,
         completed: EXISTS { (user)-[:MASTERED]->(step) },
         sequence: coalesce(r_step.sequence, step.sequence)
     } END) as lp_steps

OPTIONAL MATCH (lp)-[:REQUIRES_KNOWLEDGE]->(prereq_ku:Entity)
WHERE lp IS NOT NULL AND __FAR(prereq_ku)__
WITH user, enrolled_path_uids, enrollments,
     lp, lp_steps,
     collect(DISTINCT CASE WHEN prereq_ku IS NOT NULL THEN {uid: prereq_ku.uid, title: prereq_ku.title} END) as lp_prereqs

OPTIONAL MATCH (lp)-[:ALIGNED_WITH_GOAL]->(lp_goal:Goal)
WHERE lp IS NOT NULL AND __FAR(lp_goal)__
WITH user, enrolled_path_uids, enrollments,
     lp, lp_steps, lp_prereqs,
     collect(DISTINCT CASE WHEN lp_goal IS NOT NULL THEN {uid: lp_goal.uid, title: lp_goal.title, status: lp_goal.status} END) as lp_goals

OPTIONAL MATCH (lp)-[:EMBODIES_PRINCIPLE]->(lp_principle:Principle)
WHERE lp IS NOT NULL AND __FAR(lp_principle)__
WITH user, enrolled_path_uids, enrollments,
     lp, lp_steps, lp_prereqs, lp_goals,
     collect(DISTINCT CASE WHEN lp_principle IS NOT NULL THEN {uid: lp_principle.uid, title: lp_principle.title} END) as lp_embodied_principles

WITH user, enrolled_path_uids, enrollments,
     collect(CASE WHEN lp IS NOT NULL THEN {
         path: lp {.*, embedding: null},
         graph_context: {
             steps: lp_steps,
             prerequisite_knowledge: lp_prereqs,
             aligned_goals: lp_goals,
             embodied_principles: lp_embodied_principles,
             total_steps: size(lp_steps),
             completed_steps: size([s IN lp_steps WHERE s.completed]),
             progress_percentage: CASE WHEN size(lp_steps) > 0
                 THEN toFloat(size([s IN lp_steps WHERE s.completed])) / size(lp_steps) * 100.0
                 ELSE 0.0 END
         }
     } END) as paths_rich

// ====================================================================
// PATH STEPS - Fetch active steps with rich data
// IN_PROGRESS is the edge the PS enrollment door writes (PsMasteryService).
// ====================================================================
OPTIONAL MATCH (user)-[:IN_PROGRESS]->(ps:PathStep)
// Vault-ingested PathSteps carry no status property (NULL) — treat missing
// status as active; the filter only excludes explicitly terminal states.
WHERE ps.status IS NULL OR ps.status IN $open_ps_statuses
WITH user, enrolled_path_uids, enrollments, paths_rich,
     collect(ps) as all_ps_nodes

// Filter path steps for rich data (with graph neighborhoods)
UNWIND CASE WHEN size(all_ps_nodes) > 0 THEN all_ps_nodes ELSE [null] END as ps
// A prerequisite step is one this learner masters before the step that requires
// it is undertaken: met is their MASTERED edge to it, the one completion edge.
OPTIONAL MATCH (ps)-[:REQUIRES_STEP]->(prereq_step:PathStep)
WHERE ps IS NOT NULL AND __FAR(prereq_step)__
WITH user, enrolled_path_uids, enrollments, paths_rich,
     ps, collect(DISTINCT CASE WHEN prereq_step IS NOT NULL THEN {uid: prereq_step.uid, title: prereq_step.title, completed: EXISTS { (user)-[:MASTERED]->(prereq_step) }} END) as ps_prereq_steps

// The step's practice for this learner: their own Activities from it. A step names
// Activities at the template grain only; engaging it gives the learner their own
// Habit and Task, each stamped with the step (source_path_step_uid). Read from the
// learner's OWNS edges, so no other user's Activity can reach the projection.
OPTIONAL MATCH (user)-[:OWNS]->(ps_habit:Habit)
WHERE ps IS NOT NULL AND ps_habit.source_path_step_uid = ps.uid
WITH user, enrolled_path_uids, enrollments, paths_rich,
     ps, ps_prereq_steps,
     collect(DISTINCT CASE WHEN ps_habit IS NOT NULL THEN {uid: ps_habit.uid, title: ps_habit.title} END) as ps_habits

OPTIONAL MATCH (user)-[:OWNS]->(ps_task:Task)
WHERE ps IS NOT NULL AND ps_task.source_path_step_uid = ps.uid
WITH user, enrolled_path_uids, enrollments, paths_rich,
     ps, ps_prereq_steps, ps_habits,
     collect(DISTINCT CASE WHEN ps_task IS NOT NULL THEN {uid: ps_task.uid, title: ps_task.title, status: ps_task.status} END) as ps_tasks

// USES_KU is THE canonical composition edge (PathStep composes atomic Kus);
// TEACHES was a phantom name with no RelationshipName entry and no writer.
// entity_type rides along so consumers split Ku vs PathStep targets by
// label-derived type, never by UID prefix (ADR-013 never-sniff rule);
// rel_type rides along so consumers can separate composition (USES_KU/
// TRAINS_KU/CONTAINS_KNOWLEDGE) from prerequisite/enabled neighbors.
// The composition edges are the step's own contents and ride along with the step the
// learner holds; a prerequisite or enabled neighbour is other curriculum, and is tied.
OPTIONAL MATCH (ps)-[ps_ku_r:USES_KU|TRAINS_KU|CONTAINS_KNOWLEDGE|REQUIRES_KNOWLEDGE|ENABLES_KNOWLEDGE]->(ps_ku:Entity)
WHERE ps IS NOT NULL AND (NOT type(ps_ku_r) IN ['REQUIRES_KNOWLEDGE', 'ENABLES_KNOWLEDGE'] OR __FAR(ps_ku)__)
WITH user, enrolled_path_uids, enrollments, paths_rich,
     ps, ps_prereq_steps, ps_habits, ps_tasks,
     collect(DISTINCT CASE WHEN ps_ku IS NOT NULL THEN {uid: ps_ku.uid, title: ps_ku.title, domain: ps_ku.domain, entity_type: ps_ku.entity_type, rel_type: type(ps_ku_r)} END) as ps_knowledge

OPTIONAL MATCH (lp_parent:LearningPath)-[:HAS_STEP]->(ps)
WHERE ps IS NOT NULL
WITH user, enrolled_path_uids, enrollments, paths_rich,
     collect(CASE WHEN ps IS NOT NULL THEN {
         step: ps {.*, embedding: null},
         graph_context: {
             prerequisite_steps: ps_prereq_steps,
             practice_habits: ps_habits,
             practice_tasks: ps_tasks,
             knowledge_relationships: ps_knowledge,
             learning_path: CASE WHEN lp_parent IS NOT NULL
                 THEN {uid: lp_parent.uid, name: lp_parent.title}
                 ELSE null END,
             total_prerequisites: size(ps_prereq_steps),
             total_practice_opportunities: size(ps_habits) + size(ps_tasks),
             is_sequenced: lp_parent IS NOT NULL
         }
     } END) as steps_rich

// ====================================================================
// MOCs - Maps of Content (emergent — any Entity with ORGANIZES relationships)
// ====================================================================
OPTIONAL MATCH (user)-[:OWNS]->(moc:Entity)-[:ORGANIZES]->(:Entity)
WITH user, enrolled_path_uids, enrollments, paths_rich,
     steps_rich,
     collect(DISTINCT moc.uid) as active_moc_uids,
     collect(DISTINCT CASE WHEN moc IS NOT NULL THEN {uid: moc.uid, updated: moc.updated_at} END) as moc_metadata

RETURN {
    uids: {
        enrolled_path_uids: enrolled_path_uids,
        enrollments: enrollments,
        active_moc_uids: [uid IN active_moc_uids WHERE uid IS NOT NULL],
        moc_metadata: [item IN moc_metadata WHERE item.uid IS NOT NULL]
    },
    entities: {
        learning_paths: [item IN paths_rich WHERE item.path IS NOT NULL | {entity: item.path, graph_context: item.graph_context}],
        path_steps: [item IN steps_rich WHERE item.step IS NOT NULL | {entity: item.step, graph_context: item.graph_context}]
    },
    rich: {
        learning_paths: [item IN paths_rich WHERE item.path IS NOT NULL],
        path_steps: [item IN steps_rich WHERE item.step IS NOT NULL]
    }
} as result
""".replace(_ENROLLMENT_FIELDS_TOKEN, _ENROLLMENT_FIELDS)
)

# Learner state — the designated life path, the latest activity report and
# the active insights. The group most likely to grow (the ZPD capstone's own
# reads are the next candidates), which is why it is a statement of its own.
LEARNER_STATE_QUERY: str = """
MATCH (user:User {uid: $user_uid})
// ====================================================================
// LIFE PATH - Fetch user's designated life path
// The ULTIMATE_PATH edge IS the designation — it carries the alignment score
// and nothing on the node marks it (LifePathBackend.designate_life_path /
// update_alignment_score). The node stays an ordinary :LearningPath with
// entity_type 'learning_path', so predicating on 'life_path' here would match
// zero rows and report every designated learner as having no life path.
// ====================================================================
OPTIONAL MATCH (user)-[lp_rel:ULTIMATE_PATH]->(life_path:Entity)
WITH user,
     life_path.uid AS life_path_uid,
     lp_rel.designated_at AS life_path_designated_at,
     lp_rel.alignment_score AS life_path_alignment_score

// ====================================================================
// ACTIVITY REPORT - Latest report for intelligence reasoning
// ====================================================================
// The user owns an admin's report about them too (Submit & Share arc R11); it is a
// review, not the user's own generation, so it never stands in as the
// latest report. Null-safe: rows written before processor_type carry none.
OPTIONAL MATCH (user)-[:OWNS]->(ar:ActivityReport)
WHERE coalesce(ar.processor_type, '') <> $human_report_source
WITH user, life_path_uid, life_path_designated_at, life_path_alignment_score,
     ar
ORDER BY datetime(ar.period_end) DESC
WITH user, life_path_uid, life_path_designated_at, life_path_alignment_score,
     collect(ar)[0] AS latest_ar

// ====================================================================
// ACTIVE INSIGHTS - For cross_domain_insights intelligence field
// ====================================================================
// The predicate belongs to the OPTIONAL MATCH: a WHERE after the WITH filters
// ROWS, and a learner whose every insight is dismissed, actioned or expired then
// has no row left for the grouped aggregation below — the statement returns
// nothing, and the life path and activity report above go with it.
OPTIONAL MATCH (user)-[:HAS_INSIGHT]->(ins:Insight)
WHERE NOT ins.dismissed AND NOT ins.actioned
  AND (ins.expires_at IS NULL OR datetime(ins.expires_at) > datetime())
WITH user, life_path_uid, life_path_designated_at, life_path_alignment_score,
     latest_ar,
     [x IN collect(CASE WHEN ins IS NOT NULL THEN {
         uid: ins.uid,
         type: ins.insight_type,
         title: ins.title,
         impact: ins.impact,
         confidence: coalesce(ins.confidence, 0.0)
     } ELSE null END) WHERE x IS NOT NULL][0..10] AS active_insights_raw


RETURN {
    uids: {
        focus_uids: __FOCUS_UIDS__
    },
    life_path: {
        uid: life_path_uid,
        designated_at: life_path_designated_at,
        alignment_score: life_path_alignment_score
    },
    activity_report: CASE WHEN latest_ar IS NOT NULL THEN {
        uid: latest_ar.uid,
        period: latest_ar.time_period,
        period_end: latest_ar.period_end,
        content: latest_ar.processed_content,
        user_annotation: latest_ar.user_annotation
    } ELSE null END,
    active_insights_raw: active_insights_raw
} as result
""".replace(_FOCUS_UIDS_TOKEN, _FOCUS_UIDS)

# Habit adherence — per active habit, its completions inside the trailing
# adherence window plus the frequency the rate is measured against. Its own
# statement: a read of the :HabitCompletion family, which no other statement
# touches. ``habit_metadata`` (habits & events) carries the same habits' streaks.
HABIT_ADHERENCE_QUERY: str = """
MATCH (user:User {uid: $user_uid})
OPTIONAL MATCH (user)-[:OWNS]->(habit:Habit)
WHERE habit.status = $status_active
WITH user,
     collect(CASE WHEN habit IS NOT NULL THEN {uid: habit.uid, __HABIT_ADHERENCE_FIELDS__} END) as habit_adherence
RETURN {
    uids: {
        habit_adherence: habit_adherence
    }
} as result
""".replace(_HABIT_ADHERENCE_FIELDS_TOKEN, _HABIT_ADHERENCE_FIELDS)

# Principle support — what each of the user's active principles is linked to: the
# goals it supports (``(Principle)-[:SUPPORTS_GOAL]->(Goal)``, the one edge both
# link doors write, ADR-090), the tasks aligned with it
# (``(Task)-[:ALIGNED_WITH_PRINCIPLE]->(Principle)``) and the habits that carry it,
# both facts of the pair (``(Habit)-[:EMBODIES_PRINCIPLE]->(Principle)``,
# ``(Principle)-[:INSPIRES_HABIT]->(Habit)``, ADR-090 §3). Its own statement, the
# links unsliced: the ranking lookups built from it must see every link, where the
# principles row's display projections stop at ten. Only an active principle guides
# (the standard build's ``core_principle_uids`` holds the same line); every status
# of goal, task and habit is carried and a reader keeps the ones it ranks. A habit
# and a PathStep write SUPPORTS_GOAL too, so the near end is the owned
# ``:Principle``; another user's node is left out by ``__FAR(...)__``.
PRINCIPLE_SUPPORT_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
// One hop per link, each from the bound principle: a pattern the planner could start
// from the edge lets it scan every edge of that type instead.
OPTIONAL MATCH (user)-[:OWNS]->(principle:Principle)
WHERE principle.status = $status_active
OPTIONAL MATCH (principle)-[:SUPPORTS_GOAL]->(goal:Goal)
WHERE __FAR(goal)__
WITH user, principle, collect(DISTINCT goal.uid) as goal_uids
OPTIONAL MATCH (task:Task)-[:ALIGNED_WITH_PRINCIPLE]->(principle)
WHERE __FAR(task)__
WITH user, principle, goal_uids, collect(DISTINCT task.uid) as task_uids
OPTIONAL MATCH (embodying:Habit)-[:EMBODIES_PRINCIPLE]->(principle)
WHERE __FAR(embodying)__
WITH user, principle, goal_uids, task_uids, collect(DISTINCT embodying.uid) as embodying_uids
OPTIONAL MATCH (principle)-[:INSPIRES_HABIT]->(inspired:Habit)
WHERE __FAR(inspired)__
WITH user, principle, goal_uids, task_uids, embodying_uids,
     collect(DISTINCT inspired.uid) as inspired_uids
WITH user, principle, goal_uids, task_uids, embodying_uids + inspired_uids as habit_uids
WITH user,
     collect(CASE WHEN principle IS NOT NULL
                   AND size(goal_uids) + size(task_uids) + size(habit_uids) > 0
              THEN {uid: principle.uid, goal_uids: goal_uids, task_uids: task_uids, habit_uids: habit_uids}
              END) as principle_support
RETURN {
    rich: {
        principle_support: principle_support
    }
} as result
"""
)

# Principle choice outcomes — how the choices each owned principle informs turned out
# (``PrincipleChoiceOutcomes``, every status of principle, all time), how many of
# the user's choices any owned principle informs, and how many went against one
# (``CONFLICTS_WITH_PRINCIPLE``, choice → principle). Its own statement, the links
# unsliced: the principles row's ``guided_choices`` is a display projection stopped at
# ten, so a count or an average over it stops there too. The tally is
# ``build_choice_outcome_tally``, the principle page's own read composes the same one.
# A principle that informs nothing has no row; the counts are over every owned choice,
# not the window's.
PRINCIPLE_CHOICE_OUTCOMES_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
OPTIONAL MATCH (user)-[:OWNS]->(principle:Principle)
OPTIONAL MATCH (principle)-[:INFORMS_CHOICE]->(choice:Choice)
WHERE __FAR(choice)__
WITH user, principle, collect(DISTINCT choice) as guided
WITH user,
     collect(CASE WHEN principle IS NOT NULL AND size(guided) > 0
              THEN {uid: principle.uid, __OUTCOME_TALLY__}
              END) as principle_choice_outcomes
OPTIONAL MATCH (user)-[:OWNS]->(owned_choice:Choice)
WITH user, principle_choice_outcomes, collect(owned_choice) as owned_choices
RETURN {
    rich: {
        principle_choice_outcomes: principle_choice_outcomes,
        choices_owned: size(owned_choices),
        choices_principle_informed: size([c IN owned_choices WHERE EXISTS {
            MATCH (user)-[:OWNS]->(:Principle)-[:INFORMS_CHOICE]->(c)
        }]),
        choices_against_a_principle: size([c IN owned_choices WHERE EXISTS {
            MATCH (user)-[:OWNS]->(:Principle)<-[:CONFLICTS_WITH_PRINCIPLE]-(c)
        }])
    }
} as result
""".replace(_OUTCOME_TALLY_TOKEN, build_choice_outcome_tally("guided"))
)

# Life-path knowledge — what the designated life path (``(user)-[:ULTIMATE_PATH]->``,
# the edge that IS the designation) asks the learner to know, and which of the
# learner's goals serve it. The knowledge is every Ku a step of the path composes
# (``HAS_STEP``, then the canonical composition triple — the same definition
# ``LifePathBackend`` counts alignment by), each with its prerequisites read as the
# knowledge statement reads a started Ku's (``REQUIRES_KNOWLEDGE`` at or above
# ``$min_confidence``), so a Ku the learner has not started is ordered too. The goals
# are the learner's own that carry ``SERVES_LIFE_PATH`` to that path, every status; a
# goal linked to any other path reads as serving none. A draft step, Ku or
# prerequisite is left out by ``__FAR(...)__``, as everywhere in the context.
LIFE_PATH_KNOWLEDGE_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})
OPTIONAL MATCH (user)-[:ULTIMATE_PATH]->(life_path:Entity)
OPTIONAL MATCH (life_path)-[:HAS_STEP]->(step:PathStep)-[:__COMPOSITION_EDGES__]->(ku:Ku)
WHERE __FAR(step)__ AND __FAR(ku)__
WITH user, life_path, collect(DISTINCT ku) as kus
UNWIND CASE WHEN size(kus) > 0 THEN kus ELSE [null] END as ku
OPTIONAL MATCH (ku)-[prereq_rel:REQUIRES_KNOWLEDGE]->(prereq:Entity)
WHERE ku IS NOT NULL AND coalesce(prereq_rel.confidence, 1.0) >= $min_confidence AND __FAR(prereq)__
WITH user, life_path, ku, collect(DISTINCT prereq.uid) as prerequisite_uids
WITH user, life_path,
     collect(CASE WHEN ku IS NOT NULL THEN {uid: ku.uid, prerequisite_uids: prerequisite_uids} END) as knowledge
OPTIONAL MATCH (user)-[:OWNS]->(goal:Goal)-[:SERVES_LIFE_PATH]->(life_path)
WITH knowledge, collect(DISTINCT goal.uid) as goal_uids
RETURN {
    rich: {
        life_path_knowledge: knowledge,
        life_path_goal_uids: goal_uids
    }
} as result
""".replace(_COMPOSITION_EDGES_TOKEN, CURRICULUM_COMPOSITION_EDGES)
)

# The rich context's graph reads, one statement per read family, in ONE tuple:
# ``execute_mega_query`` runs every entry concurrently and merges the partial maps
# into the one ``mega_data`` map the populator reads, and
# tests/integration/test_user_context_plan_cache.py derives its parametrization
# from it — a statement registered here is guarded by construction. A new read
# family is a new entry (its own statement, its own ``RETURN`` partial); a key on a
# row a statement already projects may join it while that guard passes. The rule
# protects a statement's size: past a limit the server re-plans it on every execution.
RICH_CONTEXT_STATEMENTS: tuple[tuple[str, str], ...] = (
    ("tasks_and_goals", TASKS_AND_GOALS_QUERY),
    ("habits_and_events", HABITS_AND_EVENTS_QUERY),
    ("habit_adherence", HABIT_ADHERENCE_QUERY),
    ("principles_and_choices", PRINCIPLES_AND_CHOICES_QUERY),
    ("principle_support", PRINCIPLE_SUPPORT_QUERY),
    ("principle_choice_outcomes", PRINCIPLE_CHOICE_OUTCOMES_QUERY),
    ("knowledge", KNOWLEDGE_QUERY),
    ("curriculum", CURRICULUM_QUERY),
    ("learner_state", LEARNER_STATE_QUERY),
    ("life_path_knowledge", LIFE_PATH_KNOWLEDGE_QUERY),
)


# The reads below run beside the registry's statements, gathered by
# build_rich_user_context; each has its own executor method and result
# contract (a stats map; typed EntryKnowledgeAppliedRow rows; typed
# MasteredPathStepItem rows), like the current-path-step and group reads.
# The plan-cache guard covers them too.

# Mastered steps — (User)-[:MASTERED]->(PathStep), derived by PsMasteryService
# when a step's last Ku is mastered. Its own read: mastery retires the step's
# IN_PROGRESS enrollment (so the curriculum section does not carry it) and a
# step is not a Ku (so the knowledge section does not either).
MASTERED_PATH_STEPS_QUERY: str = """
MATCH (user:User {uid: $user_uid})-[:MASTERED]->(ps:Entity:PathStep)
RETURN ps.uid AS uid, ps.title AS title, ps.entity_type AS entity_type
ORDER BY ps.title
"""

# The learning-loop tail — submission & feedback stats, assigned and revised
# exercises. Returns exactly the map populate_submission_stats consumes.
SUBMISSION_STATS_QUERY: str = """
MATCH (user:User {uid: $user_uid})

// ====================================================================
// SUBMISSION & FEEDBACK STATS - Learning loop engagement tracking
// ====================================================================
OPTIONAL MATCH (user)-[:OWNS]->(sub:Entity)
WHERE sub.entity_type = 'user_entry'
  AND NOT sub.pipeline IN ['reference', 'knowledge']
WITH user,
     count(CASE WHEN sub.pipeline IS NOT NULL AND sub.pipeline <> 'transcribe_and_structure' THEN 1 END) AS total_submission_count,
     count(CASE WHEN datetime(sub.created_at) >= datetime($window_start) THEN 1 END) AS submissions_in_window,
     max(datetime(sub.created_at)) AS last_submission_date,
     collect(sub.uid) AS all_submission_uids

// Feedback received for user's submissions
OPTIONAL MATCH (user)-[:OWNS]->(owned_sub:Entity)<-[:REPORT_FOR]-(fb:Entity)
WHERE owned_sub.entity_type = 'user_entry'
WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date, all_submission_uids,
     count(fb) AS feedback_received_count,
     count(CASE WHEN datetime(fb.created_at) >= datetime($window_start) THEN 1 END) AS feedback_in_window,
     collect(DISTINCT owned_sub.uid) AS submissions_with_feedback

// Pending feedback = submissions without any feedback
WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date,
     feedback_received_count, feedback_in_window,
     size([uid IN all_submission_uids WHERE NOT uid IN submissions_with_feedback]) AS pending_feedback_count

// Assigned exercises and unsubmitted exercises
OPTIONAL MATCH (user)-[:MEMBER_OF]->(grp:Group)<-[:SHARED_WITH_GROUP]-(ex:Entity {entity_type: 'exercise', scope: 'assigned'})
WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date,
     feedback_received_count, feedback_in_window, pending_feedback_count,
     count(ex) AS assigned_exercise_count,
     // ex IS NOT NULL first: NOT over a pattern whose endpoint is null is true, so a
     // learner with no assigned exercise would otherwise collect one phantom map
     // and read completed_exercise_count = 0 - 1.
     collect(CASE WHEN ex IS NOT NULL AND NOT (:Entity {user_uid: user.uid})-[:FULFILLS_EXERCISE]->(ex) THEN {
         uid: ex.uid,
         title: coalesce(ex.title, 'Untitled Exercise'),
         due_date: ex.due_date
     } END) AS unsubmitted_raw

WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date,
     feedback_received_count, feedback_in_window, pending_feedback_count,
     assigned_exercise_count,
     assigned_exercise_count - size([x IN unsubmitted_raw WHERE x IS NOT NULL]) AS completed_exercise_count,
     [x IN unsubmitted_raw WHERE x IS NOT NULL][0..5] AS unsubmitted_exercises

// REVISED EXERCISES — teacher-created revisions addressed to this student and still
// to do under the one rule (build_revision_state): not turned in, the entry it answers not
// approved. Newest first (a tie broken by uid, so two reads agree) before the cut at five.
OPTIONAL MATCH (re:RevisedExercise {student_uid: user.uid})
WHERE __REVISION_STATE__ = '__REVISION_TO_DO__'
WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date,
     feedback_received_count, feedback_in_window, pending_feedback_count,
     assigned_exercise_count, completed_exercise_count, unsubmitted_exercises, re
ORDER BY datetime(re.created_at) DESC, re.uid DESC
WITH user,
     total_submission_count, submissions_in_window,
     last_submission_date,
     feedback_received_count, feedback_in_window, pending_feedback_count,
     assigned_exercise_count, completed_exercise_count, unsubmitted_exercises,
     [x IN collect(CASE WHEN re IS NOT NULL THEN {
         uid: re.uid,
         title: coalesce(re.title, 'Revision'),
         instructions: re.instructions,
         original_exercise_uid: re.original_exercise_uid,
         report_uid: re.report_uid,
         revision_number: re.revision_number,
         created_at: re.created_at
     } END) WHERE x IS NOT NULL][0..5] AS pending_revised_exercises

RETURN {
    total_submission_count: total_submission_count,
    submissions_in_window: submissions_in_window,
    last_submission_date: last_submission_date,
    feedback_received_count: feedback_received_count,
    feedback_in_window: feedback_in_window,
    pending_feedback_count: pending_feedback_count,
    assigned_exercise_count: assigned_exercise_count,
    completed_exercise_count: completed_exercise_count,
    unsubmitted_exercises: unsubmitted_exercises,
    pending_revised_exercises: pending_revised_exercises
} AS submission_stats
""".replace(_REVISION_STATE_TOKEN, build_revision_state("re")).replace(
    _REVISION_TO_DO_TOKEN, REVISION_STATE_TO_DO
)


# The entry→Ku applied-knowledge rows (ADR-069). Returns one row per entry.
ENTRY_KNOWLEDGE_APPLIED_QUERY: str = _tie_far_nodes(
    """
MATCH (user:User {uid: $user_uid})

// ENTRY KNOWLEDGE APPLIED — (UserEntry)-[:APPLIES_KNOWLEDGE]->(Ku)
// Written by the owner's @ku references (ADR-069) and the grounding pass; read here for the
// substance "entries" channel and the ZPD entry_application signal.
// Same Ku-grain rollup as the MEGA-QUERY task subquery (ADR-046).
OPTIONAL MATCH (user)-[:OWNS]->(entry:UserEntry)-[entry_app_rel:APPLIES_KNOWLEDGE]->(entry_applied:Entity)
WHERE coalesce(entry_app_rel.confidence, 1.0) >= $min_confidence AND __FAR(entry_applied)__
WITH user, entry, collect(DISTINCT entry_applied) AS entry_applied_nodes
WHERE entry IS NOT NULL
RETURN {
    uid: entry.uid,
    ku_uids: [n IN entry_applied_nodes WHERE n:Ku | n.uid] +
             reduce(acc = [], p IN entry_applied_nodes | acc + [(p)-[:__COMPOSITION_EDGES__]->(k:Ku) WHERE __FAR(k)__ | k.uid])
} AS entry
""".replace(_COMPOSITION_EDGES_TOKEN, CURRICULUM_COMPOSITION_EDGES)
)


CONSOLIDATED_QUERY: str = (
    """
// Start with user node
MATCH (user:User {uid: $user_uid})

// Tasks - parallel collection with conditional aggregation
OPTIONAL MATCH (user)-[:OWNS]->(task:Task)
WITH user,
     collect(CASE WHEN task.status IN $open_task_statuses THEN task.uid END) as active_task_uids,
     collect(CASE WHEN task.status = $status_completed THEN task.uid END) as completed_task_uids,
     collect(CASE WHEN task.status IN $overdue_eligible_task_statuses AND task.due_date IS NOT NULL AND date(left(toString(task.due_date), 10)) < date($today) THEN task.uid END) as overdue_task_uids,
     collect(CASE WHEN task.due_date IS NOT NULL AND date(left(toString(task.due_date), 10)) = date($today) THEN task.uid END) as today_task_uids,
     collect(CASE WHEN task.due_date IS NOT NULL AND date($week_start) <= date(left(toString(task.due_date), 10)) <= date($week_end) THEN task.uid END) as this_week_task_uids

// Habits - parallel collection with metrics
OPTIONAL MATCH (user)-[:OWNS]->(habit:Habit)
WHERE habit.status = $status_active
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     collect(habit.uid) as active_habit_uids,
     collect(CASE WHEN habit IS NOT NULL THEN {uid: habit.uid, streak: coalesce(habit.current_streak, 0), __HABIT_ADHERENCE_FIELDS__} END) as habit_data

// Goals - parallel collection with status and progress
OPTIONAL MATCH (user)-[:OWNS]->(goal:Goal)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     collect(CASE WHEN goal.status = $status_active THEN goal.uid END) as active_goal_uids,
     collect(CASE WHEN goal.status = $status_completed THEN goal.uid END) as completed_goal_uids,
     collect(CASE WHEN goal IS NOT NULL THEN {uid: goal.uid, progress: coalesce(goal.progress_percentage, 0.0) / 100.0, start_date: goal.start_date, target_date: goal.target_date, goal_type: goal.goal_type} END) as goal_data

// Knowledge - both edges, each row naming its own (:Ku — a PathStep carries
// the same edges and is not a knowledge unit). The score is read off a
// MASTERED row only.
OPTIONAL MATCH (user)-[mastered:MASTERED|IN_PROGRESS]->(ku:Entity:Ku)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     collect(CASE WHEN ku IS NOT NULL THEN {uid: ku.uid, edge: type(mastered), score: coalesce(mastered.mastery_score, 1.0)} END) as knowledge_data

// KU Tracking - view counts, time spent, marked as read, bookmarked (Phase B)
OPTIONAL MATCH (user)-[viewed:VIEWED]->(viewed_ku:Entity)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     collect(CASE WHEN viewed_ku IS NOT NULL THEN {uid: viewed_ku.uid, view_count: coalesce(viewed.view_count, 1), time_spent_seconds: coalesce(viewed.time_spent_seconds, 0), last_viewed_at: viewed.last_viewed_at} END) as ku_view_data

OPTIONAL MATCH (user)-[:MARKED_AS_READ]->(read_ku:Entity)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data,
     collect(read_ku.uid) as ku_marked_as_read_uids

OPTIONAL MATCH (user)-[:BOOKMARKED]->(bookmarked_ku:Entity)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids,
     collect(bookmarked_ku.uid) as ku_bookmarked_uids

// Learning Paths - parallel collection
OPTIONAL MATCH (user)-[enrolled:ENROLLED_IN]->(lp:LearningPath)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     collect(lp.uid) as enrolled_path_uids,
     collect(CASE WHEN lp IS NOT NULL THEN {__ENROLLMENT_FIELDS__} END) as enrollments

// MOCs - emergent identity (any Entity with ORGANIZES relationships)
OPTIONAL MATCH (user)-[:OWNS]->(moc:Entity)-[:ORGANIZES]->(:Entity)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     collect(DISTINCT moc.uid) as active_moc_uids,
     collect(DISTINCT CASE WHEN moc IS NOT NULL THEN {uid: moc.uid, updated: moc.updated_at} END) as moc_data

// Events - every event the user owns: the lists by date, and each event's standing row
OPTIONAL MATCH (user)-[:OWNS]->(event:Event)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     active_moc_uids, moc_data,
     collect(CASE WHEN date(left(toString(event.event_date), 10)) >= date($today) THEN event.uid END) as upcoming_event_uids,
     collect(CASE WHEN date(left(toString(event.event_date), 10)) = date($today)
                   AND NOT coalesce(event.status, '') IN $closed_statuses THEN event.uid END) as today_event_uids,
     collect(CASE WHEN event IS NOT NULL THEN {__EVENT_STANDING_FIELDS__} END) as event_standing

// Principles - active principles guide daily decisions
OPTIONAL MATCH (user)-[:OWNS]->(principle:Principle)
WHERE principle.status = $status_active
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     active_moc_uids, moc_data,
     upcoming_event_uids, today_event_uids, event_standing,
     collect(principle.uid) as core_principle_uids

// Choices - the pending ones block forward motion; the decided ones are resolved
OPTIONAL MATCH (user)-[:OWNS]->(choice:Choice)
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     active_moc_uids, moc_data,
     upcoming_event_uids, today_event_uids, event_standing,
     core_principle_uids,
     collect(CASE WHEN __CHOICE_PENDING__ THEN choice.uid END) as pending_choice_uids,
     collect(CASE WHEN __CHOICE_DECIDED__ THEN choice.uid END) as resolved_choice_uids

// ACTIVITY REPORT - Latest report for standard context (an admin's report
// the user owns is a review, not their generation — same rule as LEARNER_STATE)
OPTIONAL MATCH (user)-[:OWNS]->(ar:ActivityReport)
WHERE coalesce(ar.processor_type, '') <> $human_report_source
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     active_moc_uids, moc_data,
     upcoming_event_uids, today_event_uids, event_standing,
     core_principle_uids, pending_choice_uids, resolved_choice_uids,
     ar
ORDER BY datetime(ar.period_end) DESC
WITH user, active_task_uids, completed_task_uids, overdue_task_uids, today_task_uids, this_week_task_uids,
     active_habit_uids, habit_data,
     active_goal_uids, completed_goal_uids, goal_data,
     knowledge_data,
     ku_view_data, ku_marked_as_read_uids, ku_bookmarked_uids,
     enrolled_path_uids, enrollments,
     active_moc_uids, moc_data,
     upcoming_event_uids, today_event_uids, event_standing,
     core_principle_uids, pending_choice_uids, resolved_choice_uids,
     collect(ar)[0] AS latest_ar

// Final aggregation - return all domain data
RETURN
    active_task_uids,
    completed_task_uids,
    overdue_task_uids,
    today_task_uids,
    this_week_task_uids,
    active_habit_uids,
    habit_data,
    active_goal_uids,
    completed_goal_uids,
    goal_data,
    knowledge_data,
    ku_view_data,
    ku_marked_as_read_uids,
    ku_bookmarked_uids,
    enrolled_path_uids,
    enrollments,
    active_moc_uids,
    moc_data,
    upcoming_event_uids,
    today_event_uids,
    event_standing,
    core_principle_uids,
    pending_choice_uids,
    resolved_choice_uids,
    __FOCUS_UIDS__ AS focus_uids,
    CASE WHEN latest_ar IS NOT NULL THEN {
        uid: latest_ar.uid,
        period: latest_ar.time_period,
        period_end: latest_ar.period_end,
        content: latest_ar.processed_content,
        user_annotation: latest_ar.user_annotation
    } ELSE null END AS latest_ar
""".replace(_CHOICE_PENDING_TOKEN, _CHOICE_PENDING)
    .replace(_CHOICE_DECIDED_TOKEN, _CHOICE_DECIDED)
    .replace(_HABIT_ADHERENCE_FIELDS_TOKEN, _HABIT_ADHERENCE_FIELDS)
    .replace(_EVENT_STANDING_FIELDS_TOKEN, _EVENT_STANDING_FIELDS)
    .replace(_ENROLLMENT_FIELDS_TOKEN, _ENROLLMENT_FIELDS)
    .replace(_FOCUS_UIDS_TOKEN, _FOCUS_UIDS)
)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def empty_context_data() -> dict[str, Any]:
    """Return empty context data structure."""
    return {
        "tasks": {
            "active_uids": [],
            "completed_uids": set(),
            "overdue_uids": [],
            "today_uids": [],
            "this_week_uids": [],
        },
        "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
        "goals": {
            "active_uids": [],
            "completed_uids": set(),
            "goal_progress": {},
            "goal_types": {},
            "pace": [],
        },
        "knowledge": {
            "knowledge_edges": [],
            "enrolled_path_uids": [],
            "enrollments": [],
            "knowledge_mastery": {},
            "ku_view_counts": {},
            "recently_viewed_ku_uids": [],
            "ku_marked_as_read_uids": set(),
        },
        "events": {"upcoming_uids": [], "today_uids": [], "standing": []},
        "principles": {"core_uids": []},
        "choices": {"pending_uids": [], "resolved_uids": set()},
        "mocs": {"active_uids": [], "recently_viewed_uids": []},
        "focus_uids": [],
        "submission_stats": {
            "total_submission_count": 0,
            "submissions_in_window": 0,
            "last_submission_date": None,
            "feedback_received_count": 0,
            "feedback_in_window": 0,
            "pending_feedback_count": 0,
            "assigned_exercise_count": 0,
            "completed_exercise_count": 0,
            "unsubmitted_exercises": [],
        },
    }


def merge_partial_context(
    # boundary: the nested {uids, entities, rich, …} map spanning every domain — the
    # tier-C ruling on UserContextQueryOperations.execute_mega_query's return (a
    # TypedDict was tried there and cost 28 MyPy errors in the builder alone); each
    # partial is the subset of that map one statement owns, and this is its writer.
    mega_data: dict[str, Any],
    partial: dict[str, Any],
) -> None:
    """Fold one statement's ``RETURN`` partial into the merged ``mega_data`` map.

    The top-level keys are the map's sections; a section several statements
    contribute to (``uids``, ``entities``, ``rich``) is merged key by key, and a
    section one statement owns outright (``progress_counts``, ``life_path``, ``activity_report``,
    ``active_insights_raw``) is taken as is.
    """
    for key, value in partial.items():
        present = mega_data.get(key)
        if isinstance(value, dict) and isinstance(present, dict):
            present.update(value)
        else:
            mega_data[key] = value


# =============================================================================
# QUERY EXECUTOR
# =============================================================================


def build_mega_query_params(
    user_uid: UserUID,
    min_confidence: float = KnowledgeLinkConfidence.FLOOR,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[str, Any]:
    """The complete parameter map every ``RICH_CONTEXT_STATEMENTS`` entry runs with.

    Always carries ``$window_start`` / ``$window_end`` (default: the trailing
    30 days), ``$window_start_day`` (the day the window starts on, which an
    event's calendar ``event_date`` is compared with), ``$today`` and its week
    (``today_and_week_params``), the
    adherence window (``habit_window_params``) and the status vocabulary; one
    map for every
    statement (a parameter a statement does not read is fine in Cypher, a
    missing one is a ``ParameterMissing`` error), and one builder so the
    executor and the plan-cache guard run the statements the same way.
    ``$today``, its week and ``$window_start_day`` are days in the current zone: the
    context user's, since every context build runs in that user's zone
    (``zone_scope``).
    """
    zone = current_zone()
    effective_end = window_end or datetime.now()
    effective_start = window_start or (effective_end - timedelta(days=30))
    return {
        "user_uid": user_uid,
        **today_and_week_params(),
        "min_confidence": min_confidence,
        "window_start": effective_start.isoformat(),
        "window_start_day": day_of(effective_start, zone).isoformat(),
        "window_end": effective_end.isoformat(),
        **habit_window_params(),
        **STATUS_PARAMS,
        **FAR_NODE_PARAMS,
    }


class UserContextQueryExecutor:
    """
    Execute user context queries against Neo4j.

    Separated from context building for cleaner architecture.
    Contains only query execution logic, no result processing.
    """

    def __init__(self, executor: QueryExecutor) -> None:
        """
        Initialize query executor.

        Args:
            executor: QueryExecutor for database queries

        Raises:
            ValueError: If executor is None
        """
        if not executor:
            raise ValueError("QueryExecutor is required for query execution")
        self.executor = executor

    @with_error_handling("execute_mega_query", error_type="database", uid_param="user_uid")
    async def execute_mega_query(
        self,
        user_uid: UserUID,
        min_confidence: float = KnowledgeLinkConfidence.FLOOR,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> Result[dict[str, Any]]:
        """
        Run the rich context's graph reads — every ``RICH_CONTEXT_STATEMENTS``
        entry concurrently, each in a session of its own — and merge their
        partial maps into the one ``mega_data`` map the populator reads:
        ``uids`` / ``entities`` / ``rich`` / ``life_path`` / ``progress_counts`` /
        ``activity_report`` / ``active_insights_raw``. The wall cost is the
        slowest statement, not the sum.

        Every node the statements return is read as its model before the map is
        returned (``read_rich_context_nodes``); the nodes the mapper refused are
        ``unread_rich_nodes``.

        Always passes $window_start and $window_end to every statement. These
        control which completed/past entities are included in ``entities``
        alongside the always-present active entities.

        Every statement anchors on ``MATCH (user:User {uid: $user_uid})`` and
        aggregates with ``user`` as its only grouping key, so each returns
        exactly one row for a user that exists and none for one that does not.
        No row from every statement is the unknown-user sentinel; a row from
        some statements but not others is a statement whose aggregation
        collapsed — the silent-empty shape — and fails the read loudly.

        Args:
            user_uid: User identifier
            min_confidence: Minimum relationship confidence (default
                ``KnowledgeLinkConfidence.FLOOR``)
            window_start: Activity window start datetime (default: 30d ago)
            window_end: Activity window end datetime (default: now)

        Returns:
            Result containing the merged map, ``{"uids": {}, "entities": {}, "rich": {},
            "unread_rich_nodes": ()}`` for an unknown user
        """
        params = build_mega_query_params(
            user_uid, min_confidence, window_start=window_start, window_end=window_end
        )

        results = await asyncio.gather(
            *(self.executor.execute_query(query, params) for _, query in RICH_CONTEXT_STATEMENTS)
        )

        # boundary: the port's tier-C return shape (see merge_partial_context)
        mega_data: dict[str, Any] = {}
        answered: list[str] = []
        for (name, _), result in zip(RICH_CONTEXT_STATEMENTS, results, strict=True):
            if result.is_error:
                return Result.fail(result)
            records = result.value or []
            if not records:
                continue
            answered.append(name)
            merge_partial_context(mega_data, records[0]["result"])

        if not answered:
            return Result.ok({"uids": {}, "entities": {}, "rich": {}, "unread_rich_nodes": ()})
        if len(answered) != len(RICH_CONTEXT_STATEMENTS):
            silent = [name for name, _ in RICH_CONTEXT_STATEMENTS if name not in answered]
            return Result.fail(
                Errors.database(
                    operation="execute_mega_query",
                    message=(
                        f"rich-context statements {silent} returned no row for {user_uid} "
                        f"while {answered} did — an aggregation collapsed to zero rows"
                    ),
                )
            )
        read_rich_context_nodes(mega_data)
        return Result.ok(mega_data)

    @with_error_handling("fetch_submission_stats", error_type="database", uid_param="user_uid")
    async def fetch_submission_stats(
        self, user_uid: UserUID, window_start: datetime
    ) -> Result[dict[str, Any]]:
        """
        Fetch the learner's submission & feedback stats — the learning-loop tail.

        Counts of submissions and feedback (total and within the window from
        ``window_start``), pending feedback, assigned / completed / unsubmitted
        exercises and pending revised exercises — the map
        ``populate_submission_stats`` consumes. Empty when the user does not exist.

        Args:
            user_uid: User identifier
            window_start: Start of the activity window the in-window counts use
        """
        result = await self.executor.execute_query(
            SUBMISSION_STATS_QUERY,
            {"user_uid": user_uid, "window_start": window_start.isoformat()},
        )
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok(dict(records[0]["submission_stats"]) if records else {})

    @with_error_handling(
        "fetch_entry_knowledge_applied", error_type="database", uid_param="user_uid"
    )
    async def fetch_entry_knowledge_applied(
        self, user_uid: UserUID, min_confidence: float = KnowledgeLinkConfidence.FLOOR
    ) -> Result[list[EntryKnowledgeAppliedRow]]:
        """
        Fetch the learner's entry→Ku applied-knowledge rows (ADR-069 read side).

        One row per UserEntry that APPLIES_KNOWLEDGE at or above ``min_confidence``,
        with the PathStep→Ku rollup applied — the shape
        ``populate_entry_knowledge_applied`` consumes.

        Args:
            user_uid: User identifier
            min_confidence: Minimum relationship confidence (default
                ``KnowledgeLinkConfidence.FLOOR``)
        """
        result = await self.executor.execute_query(
            ENTRY_KNOWLEDGE_APPLIED_QUERY,
            {"user_uid": user_uid, "min_confidence": min_confidence, **FAR_NODE_PARAMS},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                EntryKnowledgeAppliedRow(
                    uid=str(record["entry"]["uid"]),
                    ku_uids=[str(uid) for uid in record["entry"]["ku_uids"] or []],
                )
                for record in result.value or []
            ]
        )

    @with_error_handling("fetch_current_ps_uids", error_type="database", uid_param="user_uid")
    async def fetch_current_ps_uids(self, user_uid: UserUID) -> Result[list[str]]:
        """Fetch PathStep UIDs the user is actively studying."""
        result = await self.fetch_current_path_steps(user_uid)
        if result.is_error:
            return Result.fail(result)
        return Result.ok([item["uid"] for item in result.value])

    @with_error_handling("fetch_current_path_steps", error_type="database", uid_param="user_uid")
    async def fetch_current_path_steps(
        self, user_uid: UserUID
    ) -> Result[list[CurrentPathStepItem]]:
        """The path steps the user holds in progress, by title.

        Each row carries when the step was put in progress and the uids of the learning
        paths holding it, which ``current_learning_path`` reads against the user's
        enrollments.
        """
        query = """
        MATCH (user:User {uid: $user_uid})-[held:IN_PROGRESS]->(ps:Entity:PathStep)
        RETURN ps.uid as uid, ps.title as title, held.started_at as started_at,
               [(lp:LearningPath)-[:HAS_STEP]->(ps) | lp.uid] as path_uids
        ORDER BY ps.title
        """
        result = await self.executor.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok(
            [
                CurrentPathStepItem(
                    uid=str(r["uid"]),
                    title=str(r.get("title", "Untitled")),
                    started_at=r["started_at"],
                    path_uids=[str(uid) for uid in r["path_uids"]],
                )
                for r in records
            ]
        )

    @with_error_handling("fetch_mastered_path_steps", error_type="database", uid_param="user_uid")
    async def fetch_mastered_path_steps(
        self, user_uid: UserUID
    ) -> Result[list[MasteredPathStepItem]]:
        """The steps the learner has mastered — a read beside the MEGA-QUERY.

        A mastered step holds no IN_PROGRESS edge (mastery retires the enrollment)
        and is not a Ku, so neither the curriculum section nor the knowledge
        section carries it; this is where Askesis finds a completed step the
        learner asks about by name.
        """
        result = await self.executor.execute_query(
            MASTERED_PATH_STEPS_QUERY, {"user_uid": user_uid}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                MasteredPathStepItem(
                    uid=str(r["uid"]),
                    title=str(r.get("title") or "Untitled"),
                    entity_type=str(r.get("entity_type") or EntityType.PATH_STEP.value),
                )
                for r in (result.value or [])
            ]
        )

    @with_error_handling("fetch_user_groups", error_type="database", uid_param="user_uid")
    async def fetch_user_groups(self, user_uid: UserUID) -> Result[dict[str, Any]]:
        """
        Fetch group memberships and ownerships.

        Returns a dict with:
        - user_groups: groups the user is a MEMBER_OF (student role)
        - teacher_groups: groups the user OWNS (teacher role) with member counts
        """
        query = """
        MATCH (user:User {uid: $user_uid})
        OPTIONAL MATCH (user)-[:MEMBER_OF]->(mg:Group)
        WITH user, collect(DISTINCT CASE WHEN mg IS NOT NULL THEN {
            uid: mg.uid,
            name: coalesce(mg.name, 'Untitled Group'),
            role: 'student',
            member_count: 0,
            is_active: coalesce(mg.is_active, true)
        } END) AS member_groups_raw
        OPTIONAL MATCH (user)-[:OWNS]->(og:Group)
        OPTIONAL MATCH (og)<-[:MEMBER_OF]-(member:User)
        WITH user, member_groups_raw, og,
             count(DISTINCT member) AS member_count
        WITH user, member_groups_raw,
             collect(DISTINCT CASE WHEN og IS NOT NULL THEN {
                 uid: og.uid,
                 name: coalesce(og.name, 'Untitled Group'),
                 role: 'owner',
                 member_count: member_count,
                 is_active: coalesce(og.is_active, true)
             } END) AS teacher_groups_raw
        RETURN
            [x IN member_groups_raw WHERE x.uid IS NOT NULL] AS user_groups,
            [x IN teacher_groups_raw WHERE x IS NOT NULL AND x.uid IS NOT NULL] AS teacher_groups
        """
        result = await self.executor.execute_query(query, {"user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok(
                {
                    "user_groups": [],
                    "teacher_groups": [],
                }
            )
        record = records[0]
        return Result.ok(
            {
                "user_groups": [
                    GroupSummary(
                        uid=str(g["uid"]),
                        name=str(g.get("name", "Untitled Group")),
                        role=str(g.get("role", "student")),
                        member_count=int(g.get("member_count") or 0),
                        is_active=bool(g.get("is_active", True)),
                    )
                    for g in (record.get("user_groups") or [])
                ],
                "teacher_groups": [
                    GroupSummary(
                        uid=str(g["uid"]),
                        name=str(g.get("name", "Untitled Group")),
                        role=str(g.get("role", "owner")),
                        member_count=int(g.get("member_count") or 0),
                        is_active=bool(g.get("is_active", True)),
                    )
                    for g in (record.get("teacher_groups") or [])
                ],
            }
        )

    @with_error_handling("execute_consolidated_query", error_type="database", uid_param="user_uid")
    async def execute_consolidated_query(self, user_uid: UserUID) -> Result[dict[str, Any]]:
        """
        Execute the consolidated query for standard context (UIDs only).

        This is the simpler query path, without rich entity data. Its ``$today``
        is today in the current zone — the context user's (``zone_scope``).

        Args:
            user_uid: User identifier

        Returns:
            Result containing structured domain data
        """
        params = build_consolidated_query_params(user_uid)

        result = await self.executor.execute_query(CONSOLIDATED_QUERY, params)
        if result.is_error:
            return Result.fail(result)

        records = result.value or []
        record = records[0] if records else None

        if not record:
            return Result.ok(empty_context_data())

        # Extract and structure all domain data
        return Result.ok(
            {
                "tasks": {
                    "active_uids": [uid for uid in (record["active_task_uids"] or []) if uid],
                    "completed_uids": {uid for uid in (record["completed_task_uids"] or []) if uid},
                    "overdue_uids": [uid for uid in (record["overdue_task_uids"] or []) if uid],
                    "today_uids": [uid for uid in (record["today_task_uids"] or []) if uid],
                    "this_week_uids": [uid for uid in (record["this_week_task_uids"] or []) if uid],
                },
                "habits": {
                    "active_uids": [uid for uid in (record["active_habit_uids"] or []) if uid],
                    "habit_streaks": {
                        item["uid"]: item["streak"]
                        for item in (record["habit_data"] or [])
                        if item and item.get("uid") is not None
                    },
                    "adherence": [
                        _habit_adherence_row(item)
                        for item in (record["habit_data"] or [])
                        if item and item.get("uid") is not None
                    ],
                },
                "goals": {
                    "active_uids": [uid for uid in (record["active_goal_uids"] or []) if uid],
                    "completed_uids": {uid for uid in (record["completed_goal_uids"] or []) if uid},
                    "goal_progress": {
                        item["uid"]: item["progress"]
                        for item in (record["goal_data"] or [])
                        if item and item.get("uid") is not None
                    },
                    "goal_types": {
                        item["uid"]: item.get("goal_type")
                        for item in (record["goal_data"] or [])
                        if item and item.get("uid") is not None
                    },
                    "pace": [
                        _goal_pace_row(item)
                        for item in (record["goal_data"] or [])
                        if item and item.get("uid") is not None
                    ],
                },
                "knowledge": {
                    "knowledge_edges": [
                        (item["uid"], item["edge"])
                        for item in (record["knowledge_data"] or [])
                        if item and item.get("uid") is not None
                    ],
                    "enrolled_path_uids": [
                        uid for uid in (record["enrolled_path_uids"] or []) if uid
                    ],
                    "enrollments": [
                        _enrollment_row(item) for item in (record["enrollments"] or [])
                    ],
                    "knowledge_mastery": {
                        item["uid"]: item["score"]
                        for item in (record["knowledge_data"] or [])
                        if item and item.get("uid") is not None and mastered_edge(item["edge"])
                    },
                    "ku_view_counts": {
                        item["uid"]: item["view_count"]
                        for item in (record["ku_view_data"] or [])
                        if item and item.get("uid") is not None
                    },
                    "recently_viewed_ku_uids": [
                        item["uid"]
                        for item in sorted(
                            [
                                i
                                for i in (record["ku_view_data"] or [])
                                if i and i.get("uid") and i.get("last_viewed_at")
                            ],
                            key=_sort_by_last_viewed_at,
                            reverse=True,
                        )
                    ][:10],
                    "ku_marked_as_read_uids": {
                        uid for uid in (record["ku_marked_as_read_uids"] or []) if uid
                    },
                    "ku_bookmarked_uids": {
                        uid for uid in (record["ku_bookmarked_uids"] or []) if uid
                    },
                    "ku_time_spent_seconds": {
                        item["uid"]: item.get("time_spent_seconds", 0)
                        for item in (record["ku_view_data"] or [])
                        if item and item.get("uid") is not None
                    },
                },
                "events": {
                    "upcoming_uids": record["upcoming_event_uids"] or [],
                    "today_uids": [uid for uid in (record["today_event_uids"] or []) if uid],
                    "standing": [
                        _event_standing_row(item)
                        for item in (record["event_standing"] or [])
                        if item and item.get("uid") is not None
                    ],
                },
                "principles": {
                    "core_uids": [uid for uid in (record["core_principle_uids"] or []) if uid],
                },
                "choices": {
                    "pending_uids": [uid for uid in (record["pending_choice_uids"] or []) if uid],
                    "resolved_uids": {uid for uid in (record["resolved_choice_uids"] or []) if uid},
                },
                "mocs": {
                    "active_uids": [uid for uid in (record["active_moc_uids"] or []) if uid],
                    "recently_viewed_uids": [
                        item["uid"]
                        for item in sorted(
                            [i for i in (record["moc_data"] or []) if i and i.get("uid")],
                            key=get_updated_timestamp,
                            reverse=True,
                        )[:10]
                    ],
                },
                "focus_uids": [uid for uid in (record["focus_uids"] or []) if uid],
                "activity_report": record.get("latest_ar"),
            }
        )
