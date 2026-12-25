"""
Unified User Context - The Master Integration Point
====================================================

This is THE way to understand a user's complete state across all domains.
The UserContext wraps around everything, providing rich awareness
of tasks, events, goals, habits, knowledge, principles, and progress.

This context is:
- Cached and maintained for performance (via UserContextCache)
- Built at one of two depths: standard (``build()``) or rich (``build_rich()``,
  which returns a ``RichUserContext``)
- READ-ONLY aggregate view (mutations handled by domain services)
- The primary integration point for all intelligence services

Architecture:
- User exists as both a domain entity AND a context provider
- This file handles the context provider role (read model)
- All services should use this context for user state understanding
- Mutations go through domain services, then cache is invalidated

**Canonical Location (ADR-030):**
This is THE single source for UserContext. The models layer re-exports from here.
See: `/docs/decisions/ADR-030-usercontext-file-consolidation.md`

UserContext Layers (Mental Map)
-------------------------------
Navigation guide for this read model. Each entry points at the
section banner ("# CORE IDENTITY", etc.) used in the class body below —
grep for the banner to jump. Line numbers are deliberately omitted; they
drift as fields are added.

Field blocks (data):

 1. Identity                  → CORE IDENTITY
 2. Activity domains          → TASK / EVENT / GOAL / HABIT AWARENESS
 3. Curriculum & learning     → KNOWLEDGE & LEARNING PATH AWARENESS
 4. Graph-sourced metadata    → GRAPH-SOURCED RELATIONSHIP METADATA
 5. Principles & choices      → PRINCIPLE AWARENESS, CHOICE AWARENESS
 6. Latest activity report    → FEEDBACK DOMAIN
 7. ZPD capstone              → ZPD AWARENESS
                                (rich-only; computed last, reads all prior
                                 fields; None at standard depth or when
                                 INTELLIGENCE_TIER=core)
 8. Learning-loop engagement  → SUBMISSION & FEEDBACK AWARENESS
 9. Progress & capacity       → PROGRESS AWARENESS, WORKLOAD & CAPACITY
10. Preferences               → USER PREFERENCES & STATE
11. Groups                    → GROUP AWARENESS
12. Rich entity data          → RICH GRAPH CONTEXT
                                (entities_rich; rich-only via build_rich())
13. Organizers                → ORGANIZER (EMERGENT MOC) AWARENESS

A declared field is not always a written one. A field marked ``# STAGED:`` is kept
for a capability nothing has built yet, and its comment names the roadmap file that
says what it waits on: PROGRESS AWARENESS and GROUP AWARENESS whole, the counters
of SUBMISSION & FEEDBACK AWARENESS, and single fields in the other blocks. The
fields that have no writer and no mark are listed in
/docs/roadmap/usercontext-fields.md.

Method blocks (read API):

14. Validation                → CONTEXT VALIDATION METHODS (_as_rich)
15. Per-domain queries        → TASK / EVENT / GOAL / HABIT / KNOWLEDGE /
                                PRINCIPLE / WORKLOAD QUERY METHODS
16. Convenience properties    → CONVENIENCE PROPERTIES
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, TypeGuard

from core.models.enums import (
    Domain,
    GuidanceMode,
    LearningLevel,
    Personality,
    ResponseTone,
    TimeOfDay,
)
from core.models.enums.entity_enums import EntityType
from core.models.enums.user_enums import UserRole
from core.models.type_hints import UserUID
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.models.zpd.zpd_assessment import ZPDAssessment
    from core.ports.query_types import (
        CapacityWarnings,
        CrossDomainInsightsData,
        CurrentPathStepItem,
        EntitiesRich,
        GroupSummary,
        MasteredPathStepItem,
        PendingRevisedExerciseItem,
        RichKnowledgeUnitItem,
        RichLearningPathItem,
        RichPathStepItem,
        UnreadRichNode,
        UnsubmittedExerciseItem,
    )
    from core.services.ps_engagement.engagement import Engagement


def _no_rich_entities() -> EntitiesRich:
    """An ``entities_rich`` holding no kind: what a context holds before ``build_rich``."""
    return {}


@dataclass
class UserContext:
    """
    The master context that provides complete awareness of a user's state
    across all domains. This is THE integration point for understanding users.

    This is a READ-ONLY aggregate - mutations happen via domain services.
    After mutations, the cache is invalidated and context is rebuilt.

    MUTATION GOVERNANCE
    -------------------
    While UserContext is declared READ-ONLY, some controlled mutations exist.

    **ALLOWED mutations** (cache-local, non-authoritative):
    - Derived/cached values: life_path_alignment_score, current_workload_score

    **FORBIDDEN mutations** (domain-authoritative state):
    - Task/Goal/Habit/Event UIDs or progress
    - Knowledge mastery, prerequisites
    - Any field the build writes (UserContextBuilder)

    Rule: If a change should persist beyond the current context lifetime,
    it MUST go through the domain service, not be mutated here.

    FIELD STATES
    ------------
    A declared field is not always a written one.

    - Most fields are written by the build and read by production code.
    - A field marked ``# STAGED:`` is kept for a capability nothing has built yet.
      One with no writer holds its default on every context; one the build writes
      has no production reader. Its comment names the roadmap file that says what
      it waits on; the register is /docs/roadmap/staged-context-fields.md.
    - A field with no writer and no mark also holds its default on every context.
      /docs/roadmap/usercontext-fields.md lists each one.

    SERIALIZATION POLICY
    --------------------
    Fields using Domain enum as dict keys (e.g., learning_velocity_by_domain)
    are for in-memory use only. When serializing to JSON or external storage,
    convert enum keys to their string values: {Domain.TECH.value: 0.8}
    """

    # =========================================================================
    # CORE IDENTITY
    # =========================================================================
    user_uid: UserUID
    username: str = ""  # Optional - populated by UserContextBuilder when available
    email: str = ""
    display_name: str = ""
    user_role: UserRole = UserRole.REGISTERED

    # User-level dual-track perception-gap check-ins (ADR-030), keyed by
    # DualTrackDimension value (productivity/engagement/decision_quality). Copied
    # straight off the :User node by UserContextBuilder so the perception-gap
    # aggregator (get_cross_domain_perception_analysis) can fold the user-level
    # dims in alongside the per-entity ones without a second User read.
    dual_track_checkins: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    # Knowledge dual-track (mastery) perception-gap check-ins (ADR-030), keyed by
    # Ku uid. The Knowledge dimension is per-(user, Ku) — a Ku is SHARED, so its
    # mastery check-ins live on the :User node (not the shared :Ku node). Copied off
    # the :User node by UserContextBuilder so the perception-gap aggregator can fold
    # a "Knowledge" bucket in alongside the other dimensions without a second read.
    knowledge_checkins: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    # Context metadata
    context_version: str = "3.0"  # Bumped to 3.0 for services layer move
    last_refresh: datetime = field(default_factory=datetime.now)
    cache_ttl_seconds: int = 300  # 5 minutes default

    # Rich-only derived fields. None at standard depth — populated only by
    # build_rich() via populate_derived_fields() / populate_principle_choice_integration().
    # Reading these at standard depth should raise RichContextRequiredError; the
    # public accessor methods enforce that. The canonical set lives on
    # `RichUserContext.RICH_ONLY_FIELDS`.

    # =========================================================================
    # TASK AWARENESS - Complete task state understanding
    # =========================================================================
    active_task_uids: list[str] = field(default_factory=list)
    # The one task the user marked as their focus, while it is among the open tasks
    # above; None when they marked none, or the marked task is no longer open.
    current_task_focus: str | None = None
    # Each open task's priority as a number: HIGH 1.0, MEDIUM 0.5, LOW 0.25, and 0.5
    # for a task that states none. Written by the rich build, from its task rows; the
    # standard build leaves it empty.
    task_priorities: dict[str, float] = field(default_factory=dict)
    completed_task_uids: set[str] = field(default_factory=set)
    blocked_task_uids: set[str] | None = field(
        default=None
    )  # RICH-ONLY (see RichUserContext.RICH_ONLY_FIELDS)

    # Task-Goal relationships (RICH-ONLY — see RichUserContext.RICH_ONLY_FIELDS)
    tasks_by_goal: dict[str, list[str]] | None = field(default=None)  # goal_uid -> task_uids

    # Task scheduling
    overdue_task_uids: list[str] = field(default_factory=list)
    # Due today, and due from Monday to Sunday of the week today is in, in the
    # user's zone: by due date alone, a completed or cancelled task included.
    today_task_uids: list[str] = field(default_factory=list)
    this_week_task_uids: list[str] = field(default_factory=list)

    # =========================================================================
    # EVENT AWARENESS - Calendar and scheduling state
    # =========================================================================
    # Calendar coverage: every event dated today or later, whatever its status.
    upcoming_event_uids: list[str] = field(default_factory=list)
    # The upcoming events that repeat (a recurrence pattern other than "none"), in the
    # order of upcoming_event_uids. An event is one node on one date: it leaves this
    # list, with the upcoming one, the day after that date.
    recurring_event_uids: list[str] = field(default_factory=list)
    # Dated today, completed or not, without the cancelled: the Events list's Today tab.
    today_event_uids: list[str] = field(default_factory=list)

    # Event participation, each over every event the user owns. Completed: the status
    # is completed, whatever the date. Missed: dated in the seven days before today, in
    # the user's zone, and neither completed nor cancelled; an event dated today is not
    # missed until tomorrow (core/models/event/standing.py).
    completed_event_uids: set[str] = field(default_factory=set)
    missed_event_uids: set[str] = field(default_factory=set)

    # Event-Habit relationships
    events_by_habit: dict[str, list[str]] = field(default_factory=dict)  # habit_uid -> event_uids

    # =========================================================================
    # GOAL AWARENESS - Outcomes and progress
    # =========================================================================
    active_goal_uids: list[str] = field(default_factory=list)
    # The one goal the user marked as primary, while it is among the active goals
    # above; None when they marked none, or the marked goal is no longer active.
    primary_goal_focus: str | None = None
    goal_progress: dict[str, float] = field(default_factory=dict)  # uid -> fraction, 0-1
    # Each active goal's target date; a goal with none is absent.
    goal_deadlines: dict[str, date] = field(default_factory=dict)
    completed_goal_uids: set[str] = field(default_factory=set)

    # Active goals by kind — each lists the active goals whose `goal_type` is
    # LEARNING / OUTCOME / PROCESS; the other kinds (project, milestone, mastery)
    # join none of the three.
    learning_goals: list[str] = field(default_factory=list)
    outcome_goals: list[str] = field(default_factory=list)
    process_goals: list[str] = field(default_factory=list)

    # The active goals with a target date whose progress is under the share of their
    # time already used, or whose date has passed (core/models/goal/pace.py).
    at_risk_goals: list[str] = field(default_factory=list)

    # =========================================================================
    # HABIT AWARENESS - Behavioral patterns and streaks
    # =========================================================================
    active_habit_uids: list[str] = field(default_factory=list)
    habit_streaks: dict[str, int] = field(default_factory=dict)  # uid -> current streak
    habit_completion_rates: dict[str, float] = field(default_factory=dict)  # uid -> rate
    at_risk_habits: list[str] | None = field(
        default=None
    )  # RICH-ONLY (see RichUserContext.RICH_ONLY_FIELDS)

    # The active habits by kind, each list in the order of active_habit_uids:
    # marked as an identity habit; recurring daily, on weekdays or on weekends;
    # recurring weekly or every two weeks. A habit of another recurrence, or of
    # none, is in neither of the last two.
    keystone_habits: list[str] = field(default_factory=list)
    daily_habits: list[str] = field(default_factory=list)
    weekly_habits: list[str] = field(default_factory=list)
    # The habits of daily_habits, in its order, that recur today in the user's zone
    # and hold no completion today: the calendar's own day test
    # (core/models/habit/occurrence.py) over the rows both builds read.
    pending_daily_habits: list[str] = field(default_factory=list)

    # Habit-Goal relationships (RICH-ONLY — see RichUserContext.RICH_ONLY_FIELDS)
    habits_by_goal: dict[str, list[str]] | None = field(default=None)  # goal_uid -> habit_uids

    # =========================================================================
    # KNOWLEDGE & LEARNING PATH AWARENESS
    # =========================================================================
    # The enrolled, uncompleted path holding the step most recently put in progress;
    # with none, the most recently enrolled; None with no such path
    # (core.models.pathways.enrollment.current_learning_path). Written at both depths.
    current_learning_path_uid: str | None = None
    enrolled_path_uids: list[str] = field(default_factory=list)
    # The enrolled paths whose enrollment is marked completed. Written at both depths.
    completed_path_uids: set[str] = field(default_factory=set)

    # Life Path - THE ONE ultimate learning path (converges all learning)
    life_path_uid: str | None = None  # The user's life path (ultimate convergence)
    # Major milestones on the life path.
    # STAGED: nothing writes it, so method 7 reports 0 of 0; it waits on what a life-path
    # milestone is — /docs/roadmap/life-path-milestones.md
    life_path_milestones: list[str] = field(default_factory=list)

    life_path_alignment_score: float = 0.0  # 0.0-1.0: How aligned are activities?
    # The Kus the life path's steps compose, each one's prerequisites (started or not),
    # and the user's goals (every status) that SERVES_LIFE_PATH it; written by the rich
    # build — read the goals through get_life_path_goal_uids()
    life_path_knowledge_uids: set[str] = field(default_factory=set)
    life_path_prerequisites: dict[str, set[str]] = field(default_factory=dict)
    life_path_goal_uids: set[str] = field(default_factory=set)

    # Knowledge. Mastered: the user holds a MASTERED edge to the Ku. In progress: an
    # IN_PROGRESS edge and no MASTERED edge. Both at both depths, sharing no Ku
    # (core.models.pathways.knowledge_standing). knowledge_mastery says how well, never
    # whether: the score of each Ku in either set at rich depth, of each mastered Ku at
    # standard depth.
    knowledge_mastery: dict[str, float] = field(default_factory=dict)  # uid -> score, 0.0-1.0
    mastered_knowledge_uids: set[str] = field(default_factory=set)
    in_progress_knowledge_uids: set[str] = field(default_factory=set)
    current_ps_uids: set[str] = field(default_factory=set)  # Path steps user is studying
    current_path_steps: list[CurrentPathStepItem] = field(
        default_factory=list
    )  # {uid, title} for path steps with IN_PROGRESS relationship
    mastered_ps_uids: set[str] = field(default_factory=set)  # Path steps the user has mastered
    mastered_path_steps: list[MasteredPathStepItem] = field(
        default_factory=list
    )  # {uid, title, entity_type} for path steps with a (derived) MASTERED relationship

    # PS engagement state (per ADR-059) — ps_uid -> Engagement projection of the
    # (User)-[:ENGAGED_WITH]->(PathStep) edge. Populated by build_rich() via
    # PsEngagementService.list_engaged(). None in standard build() path or when
    # list_engaged fails. Consumers must null-check before reading.
    active_ps_engagements: dict[str, Engagement] | None = None

    # Reverse index over active_ps_engagements: spawned instance UID -> ps_uid.
    # Flat lookup so intelligence consumers can ask "did this activity come from
    # a PS engagement?" without scanning every engagement's spawned tuple.
    # Each instance UID is unique to one engagement (engage_pathstep mints fresh
    # `_template_uid` suffixes per spawn), so the mapping is single-valued.
    # Empty dict when active_ps_engagements is None/empty.
    spawned_uid_to_ps_uid: dict[str, str] = field(default_factory=dict)

    # Ku interaction, read off the VIEWED, MARKED_AS_READ and BOOKMARKED edges.
    # STAGED: written at both depths, no production reader; the five wait on a
    # recently-viewed or my-context surface — /docs/roadmap/staged-context-fields.md
    ku_view_counts: dict[str, int] = field(default_factory=dict)  # uid -> total view count
    ku_time_spent_seconds: dict[str, int] = field(default_factory=dict)  # uid -> cumulative seconds
    recently_viewed_ku_uids: list[str] = field(default_factory=list)  # Last 10 viewed KUs (ordered)
    ku_marked_as_read_uids: set[str] = field(default_factory=set)  # KUs marked as read
    ku_bookmarked_uids: set[str] = field(default_factory=set)  # Bookmarked KUs

    # The Kus of ``mastered_knowledge_uids`` whose mastery is dated inside the rich
    # build's window (for momentum). Written by the rich build; the standard build,
    # which has no window, leaves it empty.
    recently_mastered_uids: set[str] = field(default_factory=set)

    # Learning velocity.
    # STAGED: nothing writes it, so calculate_learning_velocity() answers 0.0; it waits on the
    # per-domain progress design — /docs/roadmap/per-domain-progress-design.md
    learning_velocity_by_domain: dict[Domain, float] = field(default_factory=dict)

    # =========================================================================
    # GRAPH-SOURCED RELATIONSHIP METADATA - Data FROM graph edges
    # =========================================================================
    # These fields are read off relationship properties and graph patterns, not node
    # properties alone: relationship semantics (confidence, timestamps) straight from
    # the edges.

    # Knowledge mastery metadata (from [:MASTERED] relationships)
    mastery_timestamps: dict[str, datetime] = field(default_factory=dict)  # uid -> when mastered

    # STAGED: written by the rich build, no production reader; it waits on a reader that
    # weighs mastery by its confidence — /docs/roadmap/staged-context-fields.md
    mastery_confidence_scores: dict[str, float] = field(default_factory=dict)  # uid -> confidence

    ready_to_learn_uids: set[str] = field(default_factory=set)  # Computed from graph pattern
    # Ku -> the knowledge it REQUIRES_KNOWLEDGE, for each Ku the user has mastered or
    # has in progress (the knowledge statement's reach); rich build only.
    ku_prerequisites: dict[str, set[str]] = field(default_factory=dict)

    # STAGED: written by the rich build, no production reader; it waits on a surface that
    # explains why a task is blocked — /docs/roadmap/staged-context-fields.md
    task_dependencies: dict[str, list[str]] = field(default_factory=dict)  # task -> dependencies

    # Task relationship metadata (from [:DEPENDS_ON], [:BLOCKS] relationships)
    task_blockers: dict[str, list[str]] = field(default_factory=dict)  # task -> blockers
    task_knowledge_applied: dict[str, list[str]] = field(default_factory=dict)  # task -> ku_uids

    # Goal progress metadata (from [:REQUIRES_KNOWLEDGE], [:MASTERED] relationships)
    goal_knowledge_required: dict[str, list[str]] = field(default_factory=dict)  # goal -> ku_uids

    # STAGED: written by the rich build, no production reader; the two wait on the goal
    # dashboard's learning contribution — /docs/roadmap/staged-context-fields.md
    goal_knowledge_mastered: dict[str, list[str]] = field(default_factory=dict)  # goal -> ku_uids
    goal_completion_from_graph: dict[str, float] = field(
        default_factory=dict
    )  # Computed from graph

    # Habit reinforcement metadata (from [:APPLIES_KNOWLEDGE], [:REQUIRES_HABIT] relationships)
    habit_knowledge_applied: dict[str, list[str]] = field(default_factory=dict)  # habit -> ku_uids

    # STAGED: written by the rich build, no production reader; no door is named yet —
    # /docs/roadmap/staged-context-fields.md
    habit_prerequisites: dict[str, list[str]] = field(default_factory=dict)  # habit -> habit_uids

    # Event knowledge metadata (from [:APPLIES_KNOWLEDGE] relationships)
    event_knowledge_applied: dict[str, list[str]] = field(default_factory=dict)  # event -> ku_uids

    # UserEntry knowledge metadata (from [:APPLIES_KNOWLEDGE] relationships,
    # written by the EXTRACT_ACTIVITIES pipeline — ADR-069)
    entry_knowledge_applied: dict[str, list[str]] = field(default_factory=dict)  # entry -> ku_uids

    # Choice knowledge metadata (from [:INFORMED_BY_KNOWLEDGE] relationships)
    choice_knowledge_informed: dict[str, list[str]] = field(
        default_factory=dict
    )  # choice -> ku_uids

    # Principle knowledge metadata (from [:GROUNDED_IN_KNOWLEDGE] relationships)
    principle_knowledge_grounded: dict[str, list[str]] = field(
        default_factory=dict
    )  # principle -> ku_uids

    # =========================================================================
    # PRINCIPLE AWARENESS - Values and alignment
    # =========================================================================
    core_principle_uids: list[str] = field(default_factory=list)

    # STAGED: nothing writes or reads it; it waits on a principle focus the user sets —
    # /docs/roadmap/staged-context-fields.md
    current_principle_focus: str | None = None

    # uid -> importance (PrincipleStrength.importance()); written by the rich build
    principle_priorities: dict[str, float] = field(default_factory=dict)
    # active principle uid -> the goals it SUPPORTS_GOAL, any status; written by the rich build
    principle_supported_goals: dict[str, list[str]] = field(default_factory=dict)
    # goal / task / habit uid -> the active principles it is linked to (SUPPORTS_GOAL;
    # ALIGNED_WITH_PRINCIPLE; EMBODIES_PRINCIPLE and INSPIRES_HABIT), every link — the
    # lookups the daily plan and the relevance score read; written by the rich build
    principles_by_goal: dict[str, list[str]] = field(default_factory=dict)
    principles_by_task: dict[str, list[str]] = field(default_factory=dict)
    principles_by_habit: dict[str, list[str]] = field(default_factory=dict)

    # STAGED: nothing writes or reads it; it waits on a reader of a principle's stored
    # conflicting_principles and of CONFLICTS_WITH_PRINCIPLE —
    # /docs/roadmap/staged-context-fields.md
    principle_conflicts: list[tuple[str, str]] = field(default_factory=list)

    # Principle alignment scores.
    # STAGED: nothing writes it, so its readers take their no-data branch; it waits on the
    # per-domain progress design — /docs/roadmap/per-domain-progress-design.md
    principle_alignment_by_domain: dict[Domain, float] = field(default_factory=dict)

    # How many of the user's choices, decided or not, a principle they own informs,
    # whatever that principle's status now: the numerator of principle_integration_score.
    # Written by the rich build, from its principle-choice statement; the standard build
    # leaves it 0.
    decisions_aligned_with_principles: int = 0
    # How many of the user's choices, decided or not, went against a principle they own
    # (the choice page's "Went against" list), whatever that principle's status now.
    # Written by the rich build, from the same statement; the standard build leaves it 0.
    # The two counts do not split the choices between them: a choice holds one link at
    # most to one principle, but one informed by a principle and against another is in
    # both, and most choices are in neither.
    decisions_against_principles: int = 0

    # Principle-choice integration. The four below are RICH-ONLY — see
    # RichUserContext.RICH_ONLY_FIELDS.

    # STAGED: written by the rich build and read only through their accessors, which no
    # production code calls (the ``_or_empty`` ones are registered in scripts/detect_bloat.py,
    # PLANNED_METHODS); the two wait on a profile, Insights or Askesis reader —
    # /docs/roadmap/staged-context-fields.md
    principle_guided_choice_counts: dict[str, int] | None = field(
        default=None
    )  # principle_uid -> count of the user's choices it informs, all time
    principle_choice_satisfaction_avg: dict[str, float] | None = field(
        default=None
    )  # principle_uid -> mean outcome rating of its rated guided choices, as a share of
    # SatisfactionScale.HIGHEST (PrincipleChoiceOutcomes.satisfaction); no entry with none rated

    # None at standard depth distinguishes "not computed" from a legitimate rich-depth 0.0
    # ("no alignment"). The share of the user's choices an owned principle informs, all time.
    principle_integration_score: float | None = field(default=None)  # 0.0-1.0 at rich depth

    # STAGED: written by the rich build and read only through its accessors, which no
    # production code calls (registered with the two above); it waits on the same reader —
    # /docs/roadmap/staged-context-fields.md
    recent_principle_aligned_choices: list[str] | None = field(
        default=None
    )  # Last 10 principle-aligned choice UIDs

    # =========================================================================
    # CHOICE AWARENESS - Decisions pending and resolved
    # =========================================================================
    pending_choice_uids: list[str] = field(default_factory=list)  # Choices awaiting decision
    # Every choice the user has decided (Choice.is_decided): a decision recorded, or
    # the status completed. With no window, and whatever the status since.
    resolved_choice_uids: set[str] = field(default_factory=set)

    # =========================================================================
    # FEEDBACK DOMAIN - Latest activity report reference
    # =========================================================================
    # The most recent ActivityReport the user generated. Written at BOTH depths: the
    # consolidated (standard) statement and the rich build's learner-state statement
    # each carry it. The daily plan reads the uid and the period.
    latest_activity_report_uid: str | None = None
    latest_activity_report_period: str | None = None  # "7d" | "14d" | "30d" | "90d"

    # STAGED: written at both depths, no production reader; the three wait on a reader that
    # reasons over the latest Activity Report — /docs/roadmap/staged-context-fields.md
    latest_activity_report_generated_at: datetime | None = None  # period_end datetime
    latest_activity_report_content: str | None = None  # processed_content for inline reasoning
    latest_activity_report_user_annotation: str | None = (
        None  # Owner's self-reflection (additive mode only)
    )

    # =========================================================================
    # ZPD AWARENESS — Zone of Proximal Development (capstone)
    # =========================================================================
    # Computed as final step of build_rich() — reads all prior fields.
    # None in standard build() path. None when INTELLIGENCE_TIER=core.
    # See: core/models/zpd/zpd_assessment.py, core/services/zpd/zpd_service.py
    zpd_assessment: ZPDAssessment | None = None

    # =========================================================================
    # SUBMISSION & FEEDBACK AWARENESS - Learning loop engagement tracking
    # =========================================================================
    # STAGED: written by the rich build, no production reader; the six are held for the
    # design of an entry waiting for a report —
    # /docs/roadmap/assigned-exercises-after-adr-091.md
    total_submission_count: int = 0
    submissions_in_window: int = 0
    last_submission_date: datetime | None = None
    feedback_received_count: int = 0
    feedback_in_window: int = 0
    pending_feedback_count: int = 0

    # STAGED: written by the rich build, no production reader, and 0 for every user (they
    # count a scope no exercise holds); the two are held for the design of an exercise
    # waiting for a learner — /docs/roadmap/assigned-exercises-after-adr-091.md
    assigned_exercise_count: int = 0
    completed_exercise_count: int = 0

    unsubmitted_exercises: list[UnsubmittedExerciseItem] = field(
        default_factory=list
    )  # Up to 5: {uid, title, due_date}, due_date ASC
    pending_revised_exercises: list[PendingRevisedExerciseItem] = field(
        default_factory=list
    )  # Up to 5: {uid, title, instructions, revision_number, ...}

    # =========================================================================
    # PROGRESS AWARENESS - Unified progress tracking
    # =========================================================================
    # STAGED: the nine fields of this block wait on the per-domain progress design —
    # /docs/roadmap/per-domain-progress-design.md. The rich build writes
    # overall_progress (completed tasks over all tasks) and nothing reads it; nothing
    # writes the other eight, so their readers show the default.
    overall_progress: float = 0.0
    domain_progress: dict[Domain, float] = field(default_factory=dict)
    # Progress velocity (rate of improvement)
    velocity_by_domain: dict[Domain, float] = field(default_factory=dict)
    acceleration_by_domain: dict[Domain, float] = field(
        default_factory=dict
    )  # Is velocity increasing?
    # Consistency metrics
    overall_consistency_score: float = 0.0
    consistency_by_domain: dict[Domain, float] = field(default_factory=dict)
    # Time investment
    time_invested_hours_by_domain: dict[Domain, float] = field(default_factory=dict)
    time_invested_this_week: float = 0.0
    time_invested_this_month: float = 0.0

    # =========================================================================
    # USER PREFERENCES & STATE
    # =========================================================================
    learning_level: LearningLevel = LearningLevel.INTERMEDIATE
    preferred_time: TimeOfDay = TimeOfDay.ANYTIME
    available_minutes_daily: int = 60

    # Interaction preferences.
    # STAGED: nothing writes or reads them; the three wait on a setting for how Askesis
    # speaks to a user — /docs/roadmap/staged-context-fields.md
    preferred_personality: Personality = Personality.KNOWLEDGEABLE_FRIEND
    preferred_tone: ResponseTone = ResponseTone.FRIENDLY
    preferred_guidance: GuidanceMode = GuidanceMode.DIRECT

    # Current state, derived by the builder's last step beside the workload score.
    # The workload score is at its cap (1.0), at both depths.
    is_overwhelmed: bool = False
    # ``blocked_knowledge_uids`` is not empty: a Ku the user has not mastered has an
    # unmastered prerequisite. That reads ``ku_prerequisites``, which the rich build
    # alone writes: False on a standard context, whatever the graph holds.
    is_blocked: bool = False

    # =========================================================================
    # WORKLOAD & CAPACITY
    # =========================================================================
    # What is left of today (items_left_today) over the day's capacity, capped at 1.0:
    # 1.0 is at capacity. Derived by the builder's last step.
    current_workload_score: float = 0.0

    # STAGED: nothing writes or reads them; the three wait on the capacity design —
    # /docs/roadmap/staged-context-fields.md
    recommended_daily_tasks: int = 3
    recommended_daily_events: int = 2
    capacity_by_domain: dict[Domain, float] = field(default_factory=dict)

    # =========================================================================
    # GROUP AWARENESS — Teacher-student group membership
    # =========================================================================
    # STAGED: written at both depths by a statement of their own, no production reader; the
    # two wait on the daily plan, Insights or Askesis knowing a learner's groups —
    # /docs/roadmap/staged-context-fields.md
    # Groups the user belongs to as a member (student role), from
    # (user)-[:MEMBER_OF]->(g:Group).
    user_groups: list[GroupSummary] = field(default_factory=list)
    # Groups the user owns as a teacher, from (user)-[:OWNS]->(g:Group). Empty for
    # non-teachers.
    teacher_groups: list[GroupSummary] = field(default_factory=list)

    # =========================================================================
    # RICH GRAPH CONTEXT (Optional - November 22, 2025)
    # =========================================================================
    # These fields contain FULL entity details WITH graph neighborhoods.
    # Only populated via UserService.get_rich_unified_context() (expensive MEGA-QUERY).
    #
    # Philosophy: "50-100 queries → 1 query"
    # - Standard context: UIDs only (lightweight)
    # - Rich context: Full entities + relationships (comprehensive)
    #
    # Use Cases:
    # - Dashboard views (need full entity data)
    # - Cross-domain intelligence (need relationship semantics)
    # - Deep analytics (need graph patterns)
    #
    # Performance:
    # - MEGA-QUERY fetches everything in ONE database round-trip
    # - 3-4x faster than sequential get_with_context() calls
    # - Cached for 5 minutes (same as standard context)

    # ACTIVITY DOMAINS — unified rich data (all 6 domains, one shape)
    # Populated by build_rich(). Status included on every entity — consumers filter.
    # Active entities always present. Completed entities present if touched within window.
    # Curriculum domains (KU, LP, PS) remain in their own fields below.
    #
    # Keys: "tasks", "goals", "habits", "events", "choices", "principles",
    # "learning_paths", "path_steps", "ku" (EntitiesRich names each key's model)
    # Values: [{"entity": the node read as its model, "graph_context": {...}}, ...]
    entities_rich: EntitiesRich = field(default_factory=_no_rich_entities)

    # The rich-context nodes the mapper refused (each logged at ERROR when read): left
    # out of every list above and below, named here once each.
    unread_rich_nodes: tuple[UnreadRichNode, ...] = ()

    # Rich knowledge data (full KU objects with graph neighborhoods)
    knowledge_units_rich: dict[str, RichKnowledgeUnitItem] = field(default_factory=dict)
    # Key: knowledge_uid
    # Value: {ku: Full KU properties, graph_context: {prerequisites, dependents, related, mastery, etc.}}

    # Rich learning path data (full Lp objects with graph neighborhoods)
    enrolled_paths_rich: list[RichLearningPathItem] = field(default_factory=list)
    # Each dict contains:
    # - path: Full LearningPath entity properties
    # - graph_context: {steps, prerequisite_knowledge, aligned_goals, embodied_principles, milestone_events, progress, etc.}

    # Rich path step data (full Ls objects with graph neighborhoods)
    active_path_steps_rich: list[RichPathStepItem] = field(default_factory=list)
    # Each dict contains:
    # - step: Full PathStep entity properties
    # - graph_context: {knowledge, prerequisites, practice_opportunities, guiding_principles, learning_path, etc.}

    # =========================================================================
    # ORGANIZER (EMERGENT MOC) AWARENESS
    # =========================================================================
    # A "MOC" is not a special entity — any owned Entity with outgoing
    # ORGANIZES edges is an organizer (emergent identity). These fields carry
    # the emergent read-pattern from the MEGA-QUERY; Askesis uses them to
    # nudge users toward organizing their knowledge.

    # Owned entities that organize others (have outgoing ORGANIZES edges)
    active_moc_uids: list[str] = field(default_factory=list)

    # Most recently UPDATED organizers (by updated_at, last 10)
    recently_viewed_moc_uids: list[str] = field(default_factory=list)

    # Cross-domain relationship insights (extracted from MEGA-QUERY).
    # STAGED: written by the rich build, no production reader; it waits on Askesis, the hub
    # methods' second door — /docs/roadmap/staged-context-fields.md
    cross_domain_insights: CrossDomainInsightsData = field(default_factory=dict)  # type: ignore[assignment]  # empty dict is valid runtime default for TypedDict
    # Contains: active_count (the active insights the read returned, at most 10) and
    # top_insights (the five most confident), set by populate_cross_domain_insights.

    # =========================================================================
    # CORE METHODS - Validation and metadata
    # =========================================================================

    def is_cached_valid(self) -> bool:
        """Check if cached context is still valid"""
        if not self.last_refresh:
            return False
        age = (datetime.now() - self.last_refresh).total_seconds()
        return age < self.cache_ttl_seconds

    @property
    def mastery_average(self) -> float:
        """The average score across the knowledge units the score map holds."""
        if not self.knowledge_mastery:
            return 0.0
        return sum(self.knowledge_mastery.values()) / len(self.knowledge_mastery)

    @property
    def concepts_needing_review(self) -> list[str]:
        """The scored knowledge units worth a review: a score from 0.4 up to 0.8.

        A how-well reading of the score, whichever edge holds it: a mastered Ku scored
        in the range is listed.
        """
        return [uid for uid, mastery in self.knowledge_mastery.items() if 0.4 <= mastery < 0.8]

    # =========================================================================
    # CONTEXT VALIDATION METHODS
    # =========================================================================

    def _as_rich(self, operation: str) -> RichUserContext:
        """Guard + narrowing chokepoint for strict rich-only accessors.

        Raises ``RichContextRequiredError`` on a standard-depth context,
        otherwise returns ``self`` narrowed to ``RichUserContext`` so callers
        read the ``RICH_ONLY_FIELDS`` as non-Optional without a separate
        ``assert``.
        """
        if not isinstance(self, RichUserContext):
            from core.errors import RichContextRequiredError

            raise RichContextRequiredError(operation)
        return self

    # =========================================================================
    # TASK QUERY METHODS
    # =========================================================================

    def get_tasks_for_goal(self, goal_uid: str) -> list[str]:
        """Get all tasks contributing to a specific goal. Requires rich context."""
        return self._as_rich("get_tasks_for_goal").tasks_by_goal.get(goal_uid, [])

    def get_tasks_by_goal(self) -> dict[str, list[str]]:
        """Full goal_uid -> task_uids mapping. Requires rich context."""
        return self._as_rich("get_tasks_by_goal").tasks_by_goal

    def tasks_by_goal_or_empty(self) -> dict[str, list[str]]:
        """tasks_by_goal with graceful fallback — empty dict at standard depth."""
        return self.tasks_by_goal if self.tasks_by_goal is not None else {}

    def get_blocked_tasks(self) -> set[str]:
        """Get tasks blocked by prerequisites. Requires rich context."""
        return self._as_rich("get_blocked_tasks").blocked_task_uids

    def blocked_task_uids_or_empty(self) -> set[str]:
        """blocked_task_uids with graceful fallback — empty set at standard depth."""
        return self.blocked_task_uids if self.blocked_task_uids is not None else set()

    # =========================================================================
    # EVENT QUERY METHODS
    # =========================================================================

    def get_events_for_habit(self, habit_uid: str) -> list[str]:
        """Get events that reinforce a specific habit"""
        return self.events_by_habit.get(habit_uid, [])

    # =========================================================================
    # GOAL QUERY METHODS
    # =========================================================================

    def get_goals_nearing_deadline(self, days: int = 30) -> list[str]:
        """Get goals with deadlines within specified days"""
        near_deadline = []
        cutoff_date = today_in(current_zone()) + timedelta(days=days)
        for goal_uid, deadline in self.goal_deadlines.items():
            if deadline <= cutoff_date and goal_uid not in self.completed_goal_uids:
                near_deadline.append(goal_uid)
        return near_deadline

    def get_stalled_goals(self, _threshold_days: int = 14) -> list[str]:
        """Get goals with no recent progress"""
        # Simplified version based on low progress
        return [
            uid
            for uid in self.active_goal_uids
            if self.goal_progress.get(uid, 0) < 0.1  # Less than 10% progress
        ]

    # =========================================================================
    # HABIT QUERY METHODS
    # =========================================================================

    def get_habits_needing_reinforcement(self) -> list[str]:
        """Get habits that need attention to maintain streaks. Requires rich context."""
        return self._as_rich("get_habits_needing_reinforcement").at_risk_habits

    def at_risk_habits_or_empty(self) -> list[str]:
        """at_risk_habits with graceful fallback — empty list at standard depth."""
        return self.at_risk_habits if self.at_risk_habits is not None else []

    def get_habits_for_goal(self, goal_uid: str) -> list[str]:
        """Get habits supporting a specific goal. Requires rich context."""
        return self._as_rich("get_habits_for_goal").habits_by_goal.get(goal_uid, [])

    def get_habits_by_goal(self) -> dict[str, list[str]]:
        """Full goal_uid -> habit_uids mapping. Requires rich context."""
        return self._as_rich("get_habits_by_goal").habits_by_goal

    def habits_by_goal_or_empty(self) -> dict[str, list[str]]:
        """habits_by_goal with graceful fallback — empty dict at standard depth."""
        return self.habits_by_goal if self.habits_by_goal is not None else {}

    # =========================================================================
    # KNOWLEDGE QUERY METHODS
    # =========================================================================

    def get_ready_to_learn(self) -> list[str]:
        """Unmastered knowledge whose prerequisites are all mastered, in uid order.

        Read from ``ready_to_learn_uids``, which the rich build derives over the
        knowledge the user has mastered or has in progress — empty at standard depth.
        """
        return sorted(self.ready_to_learn_uids)

    def unmet_prerequisites(self, ku_uid: str) -> set[str]:
        """The prerequisites of ``ku_uid`` the user has not mastered (empty if none known).

        Answers for the Ku it is asked about, mastered or not.
        """
        return self.ku_prerequisites.get(ku_uid, set()) - self.mastered_knowledge_uids

    def unmet_prerequisites_by_ku(self) -> dict[str, set[str]]:
        """Each blocked Ku -> its unmastered prerequisites.

        A Ku is blocked when the user has not mastered it and has not mastered one of
        its prerequisites. A mastered Ku is absent whatever its prerequisites: the
        user is not held back on what they already have. A Ku with no unmastered
        prerequisite is absent too.
        """
        unmet_by_ku: dict[str, set[str]] = {}
        for ku_uid in self.ku_prerequisites:
            if ku_uid in self.mastered_knowledge_uids:
                continue
            unmet = self.unmet_prerequisites(ku_uid)
            if unmet:
                unmet_by_ku[ku_uid] = unmet
        return unmet_by_ku

    def active_goals_requiring(self, ku_uid: str) -> list[str]:
        """Active goals that REQUIRE_KNOWLEDGE ``ku_uid``, in active-goal order."""
        return [
            goal_uid
            for goal_uid in self.active_goal_uids
            if ku_uid in self.goal_knowledge_required.get(goal_uid, [])
        ]

    def unread_rich_uids(self, kind: EntityType) -> set[str]:
        """The uids of this kind whose node the rich context holds no model for: the mapper
        refused one of its stored values (``unread_rich_nodes``)."""
        return {node.uid for node in self.unread_rich_nodes if node.kind == kind}

    def estimated_minutes(self, uid: str, default: int) -> int:
        """The time a learning candidate is expected to take, in minutes.

        A path step the user has in progress answers with its own
        ``estimated_time_minutes``; anything else — a Ku carries no time estimate —
        answers ``default``, which each caller states.
        """
        for item in self.active_path_steps_rich:
            step = item["step"]
            if step.uid == uid:
                return step.estimated_time_minutes or default
        return default

    def known_or_engaged_ku_uids(self) -> set[str]:
        """All KUs the user has any relationship with (mastered, in-progress, or blocked).

        Used by entity extraction to scope fuzzy-matching to KUs the user actually
        touches, rather than the full graph.
        """
        return (
            self.mastered_knowledge_uids
            | self.in_progress_knowledge_uids
            | self.blocked_knowledge_uids
        )

    def is_life_aligned(self, threshold: float = 0.7) -> bool:
        """
        Check if user is living in alignment with their life path.

        Args:
            threshold: Minimum alignment score (default 0.7 = well practiced)

        Returns:
            True if alignment score >= threshold
        """
        return self.life_path_alignment_score >= threshold

    def get_life_path_gaps(self) -> list[str]:
        """
        The life path's knowledge the user has not mastered.

        The ZPD assessment's blocking gaps that fall in the life path come first, in
        the assessment's order (FULL tier); the rest follow by uid.

        Returns:
            Ku uids from ``life_path_knowledge_uids`` outside ``mastered_knowledge_uids``
        """
        gaps = self.life_path_knowledge_uids - self.mastered_knowledge_uids
        head = (
            list(dict.fromkeys(uid for uid in self.zpd_assessment.blocking_gaps if uid in gaps))
            if self.zpd_assessment is not None
            else []
        )
        return head + sorted(gaps.difference(head))

    def get_life_path_goal_uids(self) -> list[str]:
        """
        The active goals that serve the life path, in ``active_goal_uids`` order.

        A goal serves it through ``SERVES_LIFE_PATH`` to the designated path. While
        none of the user's goals carries that link, an active goal serves it when it
        requires knowledge the life path holds.
        """
        if self.life_path_goal_uids:
            return [uid for uid in self.active_goal_uids if uid in self.life_path_goal_uids]
        return [
            uid
            for uid in self.active_goal_uids
            if not self.life_path_knowledge_uids.isdisjoint(
                self.goal_knowledge_required.get(uid, ())
            )
        ]

    # =========================================================================
    # PRINCIPLE QUERY METHODS
    # =========================================================================

    def get_principle_guided_choice_counts(self) -> dict[str, int]:
        """Counts of principle-guided choices by principle uid. Requires rich context."""
        return self._as_rich("get_principle_guided_choice_counts").principle_guided_choice_counts

    def principle_guided_choice_counts_or_empty(self) -> dict[str, int]:
        """principle_guided_choice_counts with graceful fallback — empty dict at standard depth."""
        return (
            self.principle_guided_choice_counts
            if self.principle_guided_choice_counts is not None
            else {}
        )

    def get_principle_choice_satisfaction_avg(self) -> dict[str, float]:
        """Mean satisfaction of each principle's rated guided choices, by principle uid
        (``PrincipleChoiceOutcomes.satisfaction``). Requires rich context."""
        return self._as_rich(
            "get_principle_choice_satisfaction_avg"
        ).principle_choice_satisfaction_avg

    def principle_choice_satisfaction_avg_or_empty(self) -> dict[str, float]:
        """principle_choice_satisfaction_avg with graceful fallback — empty dict at standard depth."""
        return (
            self.principle_choice_satisfaction_avg
            if self.principle_choice_satisfaction_avg is not None
            else {}
        )

    def get_recent_principle_aligned_choices(self) -> list[str]:
        """Up to 10 recently principle-aligned choice uids. Requires rich context."""
        return self._as_rich(
            "get_recent_principle_aligned_choices"
        ).recent_principle_aligned_choices

    def recent_principle_aligned_choices_or_empty(self) -> list[str]:
        """recent_principle_aligned_choices with graceful fallback — empty list at standard depth."""
        return (
            self.recent_principle_aligned_choices
            if self.recent_principle_aligned_choices is not None
            else []
        )

    def get_principle_integration_score(self) -> float:
        """The share of the user's choices an owned principle informs (0.0-1.0), over
        every owned choice. Requires rich context.

        No graceful accessor: a standard-depth read is a bug, not a degraded path —
        0.0 at rich depth is a legitimate "no alignment" signal and must not be
        conflated with "not computed" at standard depth.
        """
        return self._as_rich("get_principle_integration_score").principle_integration_score

    # =========================================================================
    # WORKLOAD QUERY METHODS
    # =========================================================================

    def items_left_today(self) -> int:
        """How many things are left of today: the one count the workload score divides.

        - the tasks due today that are still open, and the overdue ones
          (``today_task_uids`` lists by due date alone, so a task completed or
          cancelled today is taken out; ``overdue_task_uids`` holds its own rule);
        - today's events that are not marked completed (a cancelled one is not in
          ``today_event_uids``; one whose time has passed unmarked still counts);
        - the daily habits that recur today and are not done (``pending_daily_habits``).

        Each counts one. A task due later, however many are open, is not left of today.
        """
        open_tasks = set(self.active_task_uids)
        tasks = {uid for uid in self.today_task_uids if uid in open_tasks}
        tasks.update(self.overdue_task_uids)
        events = set(self.today_event_uids) - self.completed_event_uids
        return len(tasks) + len(events) + len(self.pending_daily_habits)

    def calculate_current_workload(self) -> float:
        """What is left of today over the day's capacity, 0.0-1.0 (1.0: at capacity).

        The count is ``items_left_today``; the capacity is the day's minutes at
        fifteen minutes an item, never less than one item.
        """
        capacity = self.available_minutes_daily // 15
        return min(1.0, self.items_left_today() / max(capacity, 1))

    def get_capacity_warnings(self) -> CapacityWarnings:
        """Advisory warnings for surfaces that offer NEW work (search, recommendations).

        Empty dict means no concerns — callers put it straight on
        ``SearchResponse.capacity_warnings``. Reads the builder-computed
        ``current_workload_score`` (calculate_current_workload) and the
        overdue backlog; at most two entries (payload shapes:
        ``core/ports/query_types.py`` WorkloadWarning / OverdueTasksWarning):

        - ``workload`` — score ≥ 0.8: approaching (``high``) or at
          (``at_capacity``) the user's daily capacity, with the count the score
          was derived from (``items_left_today``)
        - ``overdue_tasks`` — any overdue tasks outstanding
        """
        warnings: CapacityWarnings = {}

        score = self.current_workload_score
        if score >= 0.8:
            items = self.items_left_today()
            at_capacity = score >= 1.0
            descriptor = "at" if at_capacity else "near"
            noun = "item" if items == 1 else "items"
            warnings["workload"] = {
                "level": "at_capacity" if at_capacity else "high",
                "score": round(score, 2),
                "items_left_today": items,
                "message": (
                    f"You're {descriptor} your daily capacity "
                    f"({items} {noun} left today) — be selective about taking on more."
                ),
            }

        if self.overdue_task_uids:
            count = len(self.overdue_task_uids)
            plural = "s" if count != 1 else ""
            warnings["overdue_tasks"] = {
                "count": count,
                "message": f"{count} task{plural} overdue — consider clearing those first.",
            }

        return warnings

    # =========================================================================
    # CONVENIENCE PROPERTIES (Derived from canonical fields)
    # =========================================================================
    # Per SKUEL's "One Path Forward" philosophy, these are NOT backward
    # compatibility shims. They are convenience methods that:
    # 1. Derive from canonical fields (no separate data storage)
    # 2. Provide meaningful aggregation or transformation
    # 3. Are used in multiple call sites (justifies the abstraction)
    #
    # Properties with 0-1 usages have been removed - call sites updated
    # to use canonical fields directly.

    @property
    def has_overdue_items(self) -> bool:
        """
        Check if user has any overdue tasks.

        Convenience: Derives from overdue_task_uids (2 call sites).
        """
        return len(self.overdue_task_uids) > 0

    @property
    def blocked_knowledge_uids(self) -> set[str]:
        """The Kus the user has not mastered that have an unmastered prerequisite.

        The keys of ``unmet_prerequisites_by_ku``, which holds the rule.
        """
        return set(self.unmet_prerequisites_by_ku())

    def calculate_learning_velocity(self) -> float:
        """
        Calculate overall learning velocity across all domains.

        Convenience: Aggregates learning_velocity_by_domain (5 call sites).
        Provides single scalar for quick velocity assessment.

        Returns:
            Average learning velocity (0.0-1.0)
        """
        if not self.learning_velocity_by_domain:
            return 0.0
        return sum(self.learning_velocity_by_domain.values()) / len(
            self.learning_velocity_by_domain
        )


# =========================================================================
# RICH USER CONTEXT — static-type split
# =========================================================================


@dataclass
class RichUserContext(UserContext):
    """
    UserContext subclass whose type narrows the eight RICH_ONLY_FIELDS
    to their populated container types (no `| None`).

    Richness is determined by subtype membership (`isinstance(ctx, RichUserContext)`),
    so both the static type and the runtime `_as_rich()` guard enforce the same
    contract.

    **When to use:**
    - Builder `build_rich()` / `build_rich_user_context()` return this.
    - Intelligence services that require rich data declare `context: RichUserContext`.
    - Planning methods that need rich-only fields take `context: RichUserContext`.

    **Relationship to rich-only accessors (important):**

    `RichUserContext` is the *compile-time* guard. The `get_X()` /
    `X_or_empty()` accessors on `UserContext` are the *read path*. They serve
    different jobs and both stay in use:

    - The type prevents None-unsafety — mypy sees the narrowed field and
      every method on a `RichUserContext`-typed consumer is provably called
      with rich data.
    - The accessors are the uniform read path for ALL consumers, including
      ones typed against plain `UserContext` that branch on `is_rich()`.
      They also act as the single audit chokepoint if the rich/standard
      contract ever changes.

    Narrowing the parameter type does **not** license inlining
    `self.context.habits_by_goal` in place of `self.context.get_habits_by_goal()`.
    SKUEL018 is name-based by design — it flags direct rich-only field reads
    regardless of receiver type so the read path stays uniform across
    consumers with different static context types. Files typed against
    `RichUserContext` are still expected to go through the accessors; the
    lint whitelist exists only for the accessor definitions themselves and
    for the populator.

    **Internal chokepoint:** strict accessors on ``UserContext`` delegate to
    ``_as_rich(operation)``, which raises ``RichContextRequiredError`` on a
    standard-depth context and otherwise returns ``self`` typed as
    ``RichUserContext``. This collapses the former guard + ``assert`` pair
    into a single expression whose return type carries the invariant.
    ``is_rich()`` remains the external ``TypeGuard``.
    """

    # Narrow rich-only containers from `X | None` to `X`.
    # mypy flags the override as incompatible because `default_factory=...`
    # changes the effective default from None → empty container.
    tasks_by_goal: dict[str, list[str]] = field(default_factory=dict)
    habits_by_goal: dict[str, list[str]] = field(default_factory=dict)
    at_risk_habits: list[str] = field(default_factory=list)
    blocked_task_uids: set[str] = field(default_factory=set)
    principle_guided_choice_counts: dict[str, int] = field(default_factory=dict)
    principle_choice_satisfaction_avg: dict[str, float] = field(default_factory=dict)
    recent_principle_aligned_choices: list[str] = field(default_factory=list)
    principle_integration_score: float = 0.0

    # Canonical set of fields this subclass narrows. Populated only by the
    # rich build path; every entry has a matching `get_X()` strict accessor
    # and (except `principle_integration_score`) a matching `X_or_empty()`
    # graceful accessor on `UserContext`. SKUEL018 references this set by
    # name for its direct-access lint. Living on the subclass matches its
    # role as metadata about what `RichUserContext` itself narrows.
    RICH_ONLY_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "tasks_by_goal",
            "habits_by_goal",
            "at_risk_habits",
            "blocked_task_uids",
            "principle_guided_choice_counts",
            "principle_choice_satisfaction_avg",
            "recent_principle_aligned_choices",
            "principle_integration_score",
        }
    )


def is_rich(ctx: UserContext) -> TypeGuard[RichUserContext]:
    """
    Type guard for opportunistic narrowing.

    Use when you hold a `UserContext` and want to call rich-required methods
    when the context happens to be rich, without a cast:

        if is_rich(ctx):
            # ctx is narrowed to RichUserContext in this block
            plan = await intelligence_factory.create(ctx).get_ready_to_work_on_today()
    """
    return isinstance(ctx, RichUserContext)


# =========================================================================
# EXPORTS
# =========================================================================

__all__ = [
    "UserContext",
    "RichUserContext",
    "is_rich",
]
