---
title: Context-First Relationship Pattern
updated: 2026-12-25
category: patterns
related_skills:
- neo4j-cypher-patterns
- user-context-intelligence
related_docs:
- /docs/architecture/UNIFIED_USER_ARCHITECTURE.md
- /docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md
---
# Context-First Relationship Pattern

**Version:** 2.0.0
**Date:** February 10, 2026
**Status:** Implemented
**Canonical File:** `core/models/context_types.py`

## Related Skills

For implementation guidance, see:
- [@neo4j-cypher-patterns](../../.claude/skills/neo4j-cypher-patterns/SKILL.md)
- [@user-context-intelligence](../../.claude/skills/user-context-intelligence/SKILL.md)

## Executive Summary

The Context-First pattern transforms raw graph entities into personalized, scored, and ranked recommendations by combining entity data with the `UserContext` snapshot. Every relationship query becomes an opportunity to filter by readiness, rank by relevance, and enrich with actionable insights.

**Architecture (February 2026):** A harmonized scoring engine with factory classmethods on frozen dataclasses. All 7 ContextualEntity subclasses have `from_entity_and_context()` classmethods that accept domain-specific parameters and optional score overrides, producing fully-scored frozen instances from a single call.

## The Problem

Relationship services originally returned raw entities with no user awareness:

```python
# Old Pattern (DELETED) - Returned ALL related entities, context-blind
# async def get_task_dependencies(self, task_uid: str) -> Result[list[Task]]:
#     return await self.backend.get_task_dependencies(task_uid)

# What this missed:
# - Is the user ready for these dependencies? (prerequisites met?)
# - Which dependencies align with user's current goals?
# - Which should be prioritized based on user's capacity?
# - Are there knowledge gaps blocking these tasks?
# Replaced by get_task_dependencies_for_user() — One Path Forward.
```

## The Solution: Context-First Pattern

### Core Principle: "Filter by readiness, rank by relevance, enrich with insights"

```python
# Context-aware queries return scored, ranked, enriched results
async def get_actionable_tasks_for_user(
    self,
    context: UserContext,
    limit: int = 10,
) -> Result[list[ContextualTask]]:
    """Tasks the user can start NOW, ranked by priority."""
```

**Naming Convention:** `*_for_user()` suffix indicates context-awareness. Standard methods return raw data; context-first methods return `Contextual*` types.


## Architecture Overview

The Context-First system has three layers:

```
┌─────────────────────────────────────────────────────────┐
│  Layer 1: Scoring Engine (5 pure functions)              │
│  _compute_readiness, _compute_relevance,                 │
│  _compute_urgency, _compute_priority,                    │
│  _compute_blocking_reasons                               │
├─────────────────────────────────────────────────────────┤
│  Layer 2: Factory Classmethods (7 types)                 │
│  ContextualTask.from_entity_and_context()                │
│  ContextualGoal.from_entity_and_context()                │
│  ... one per domain ...                                  │
├─────────────────────────────────────────────────────────┤
│  Layer 3: Service Methods (14 call sites)                │
│  planning_mixin + 5 domain planning services             │
└─────────────────────────────────────────────────────────┘
```

**Key Design Decisions:**
- Scoring functions are module-level pure functions (no `self`, no I/O)
- Factory classmethods live on the frozen dataclasses (SKUEL pattern: logic on types)
- Services are thin callers that extract domain-specific parameters, then delegate to factories
- Override kwargs (`readiness_override`, `relevance_override`, etc.) let services bypass standard computation when they have domain-specific knowledge


## Layer 1: Harmonized Scoring Engine

Three pure functions in `core/models/context_types.py` (`_compute_relevance`, `_compute_urgency`, `_compute_priority`). Same formulas, one location, parameterized for all domains.

**Readiness and blocking reasons are NOT computed here** — they come from a single
`PrerequisiteChecker.check_prerequisites(...)` call (`core/services/infrastructure/prerequisite_checker.py`).
The factory passes `check.score` as `readiness_score` and `check.blocking_reasons` / `check.missing_knowledge`
straight through. This consolidation (#255) deleted the former inline `_compute_readiness` /
`_compute_blocking_reasons` helpers so the same mastery split drives readiness, gaps, *and* the rich
`learning_requirements` display payload. **See:** [PREREQUISITE_CHECKER_PATTERN.md](PREREQUISITE_CHECKER_PATTERN.md).

### `_compute_relevance(goal_uids, principle_uids, active_goal_uids, primary_goal_focus, principle_priorities) -> float`

Calculates alignment with user's goals and principles.

```python
def _compute_relevance(
    goal_uids: list[str],           # Goals this entity contributes to
    principle_uids: list[str],      # The user's active principles this entity is linked to
    active_goal_uids: set[str],     # User's active goals (from UserContext)
    primary_goal_focus: str | None, # The goal the user marked as primary, while it is active
    principle_priorities: dict[str, float],  # PrincipleStrength.importance() per principle
) -> float:
```

**Scoring logic:**
- **Base:** with goals, the ratio of the entity's goals that are active, +0.2 if the primary goal focus is among them; with none, the neutral 0.5
- **Principle lift:** `base + (1 - base) * held`, where `held` is the importance of the most deeply held linked principle (CORE 1.0 … EXPLORING 0.2) — a principle link never lowers the score, and a second principle neither dilutes nor compounds the first
- **Default (neither):** 0.5

`ContextualTask` and `ContextualHabit` read `principle_uids` off the rich build's `principles_by_task` / `principles_by_habit` (empty at standard depth, so the lift is absent there).

### `_compute_urgency(deadline, is_at_risk, streak_at_risk) -> float`

Calculates time pressure from deadlines and risk flags.

| Condition | Score |
|-----------|-------|
| Overdue (past deadline) | 1.0 |
| Due today | 0.9 |
| Due within 3 days | 0.7 |
| Due within 7 days | 0.5 |
| Due later | 0.2 |
| No deadline | 0.0 |
| `is_at_risk` flag | max(current, 0.8) |
| `streak_at_risk` flag | max(current, 0.85) |

### `_compute_priority(dimensions, weights) -> float`

**N-dimensional weighted sum**, capped at 1.0. This is the key generalization — different domains use different numbers of scoring dimensions:

```python
def _compute_priority(
    dimensions: tuple[float, ...],  # Score values (0.0-1.0 each)
    weights: tuple[float, ...],     # Weights (should sum to ~1.0)
) -> float:
    return min(1.0, sum(d * w for d, w in zip(dimensions, weights)))
```

**Domain Dimensionality:**

| Domain | Dimensions | Default Weights | Rationale |
|--------|-----------|-----------------|-----------|
| Task | 3D: readiness, relevance, urgency | `(0.4, 0.4, 0.2)` | Readiness and relevance equally important |
| Goal | 4D: readiness, relevance, progress, urgency | `(0.3, 0.4, 0.2, 0.1)` | Progress adds momentum dimension |
| Habit | 3D: readiness, relevance, urgency | `(0.3, 0.3, 0.4)` | Urgency-led (streak protection) |
| Knowledge | 3D: readiness, gap, impact | `(0.5, 0.3, 0.2)` | Readiness-led (prerequisites matter most) |
| Knowledge (gaps) | 2D: readiness, relevance | `(0.4, 0.6)` | Relevance-led (blocking goals matters) |

### Blocking reasons — `PrerequisiteResult.blocking_reasons`

Human-readable strings explaining what blocks engagement come from `check_prerequisites`
(`max_blocking_reasons=3` by default), not a local helper:

```python
# Example PrerequisiteResult.blocking_reasons (a required Ku the user has not mastered,
# a required task not completed; no score is quoted):
["Missing knowledge: ku.python.basics",
 "Incomplete prerequisite: task_3f9a0c41d2e87b65"]
```


## Layer 2: Factory Classmethods on Frozen Dataclasses

All 7 ContextualEntity subclasses have a `from_entity_and_context()` classmethod. This is the SKUEL pattern: logic lives on the types, not in the services.

### Base Type: `ContextualEntity`

```python
@dataclass(frozen=True)
class ContextualEntity:
    uid: str
    title: str

    # Context-derived scores (0.0-1.0)
    readiness_score: float = 0.0
    relevance_score: float = 0.0
    priority_score: float = 0.0

    # Context-derived insights
    blocking_reasons: tuple[str, ...] = ()
    unlocks: tuple[str, ...] = ()
    learning_gaps: tuple[str, ...] = ()

    # Metadata
    enriched_at: datetime = field(default_factory=datetime.now)

    # Convenience methods
    def is_ready(self, threshold=PrerequisiteReadiness.SHARE_MET_WHEN_READY) -> bool: ...
    def is_relevant(self, threshold=0.5) -> bool: ...
    def is_high_priority(self, threshold=0.7) -> bool: ...
    def has_blockers(self) -> bool: ...

    # Entity type discriminator for dispatch
    @property
    def entity_type(self) -> str: ...  # "task", "goal", "habit", etc.
```

**Entity Type Discriminator:** All 7 subclasses override `entity_type` for unified dispatch:

| Class | entity_type |
|-------|-------------|
| ContextualTask | `"task"` |
| ContextualKnowledge | `"knowledge"` |
| ContextualGoal | `"goal"` |
| ContextualHabit | `"habit"` |
| ContextualEvent | `"event"` |
| ContextualPrinciple | `"principle"` |
| ContextualChoice | `"choice"` |

### Factory Pattern: `from_entity_and_context()`

Every factory classmethod follows the same structure:

1. Accept `uid`, `title`, `context: "UserContext"` + domain-specific keyword args
2. Accept optional `*_override` kwargs for bypassing standard computation
3. Accept optional `weights` tuple for custom priority weighting
4. Call scoring functions with UserContext fields unpacked
5. Return frozen instance

**Override Pattern:** When a service has domain-specific knowledge that should bypass the standard scoring formula, it passes `*_override` kwargs:

```python
# Standard path — scoring engine computes everything
contextual = ContextualTask.from_entity_and_context(
    uid=task_uid, title=title, context=context,
    goal_uids=goals, prerequisite_knowledge=knowledge,
)

# Override path — service knows better for this specific case
contextual = ContextualTask.from_entity_and_context(
    uid=task_uid, title=title, context=context,
    readiness_override=0.8,        # Learning task — known to be ready
    relevance_override=0.7,        # Always relevant for learning
    priority_override=0.3 * count + 0.4,  # Custom learning impact formula
)
```

### `ContextualTask.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    goal_uids: list[str] | None = None,
    knowledge_uids: list[str] | None = None,
    prerequisite_knowledge: list[str] | None = None,
    prerequisite_tasks: list[str] | None = None,
    deadline: date | None = None,
    estimated_time_minutes: int = 0,
    # Overrides
    readiness_override: float | None = None,
    relevance_override: float | None = None,
    urgency_override: float | None = None,
    priority_override: float | None = None,
    weights: tuple[float, float, float] = (0.4, 0.4, 0.2),
) -> "ContextualTask":
```

**Standard scoring path:** Readiness from prerequisite knowledge/tasks (the share met: a required Ku is met when the learner has mastered it, a required task when it is completed — [PREREQUISITE_CHECKER_PATTERN.md](PREREQUISITE_CHECKER_PATTERN.md)), relevance from goal alignment, urgency from deadline + overdue status, priority from 3D weighted sum.

**Additional fields populated:** `can_start` (readiness >= `PrerequisiteReadiness.SHARE_MET_WHEN_READY`), `is_overdue` (uid in `context.overdue_task_uids`), `contributes_to_goals`, `applies_knowledge`, `blocking_reasons`.

**Call sites (3):**
- `tasks_planning_service.get_task_dependencies_for_user()` — default weights
- `tasks_planning_service.get_actionable_tasks_for_user()` — default weights, a task under `PrerequisiteReadiness.SHARE_MET_WHEN_READY` is left out. Its prerequisites are the Kus it requires (`graph_context["required_knowledge"]`) and the tasks it depends on; the Kus it applies (`graph_context["applied_knowledge"]`) go to `knowledge_uids=` as what the task practises and never withhold it
- `tasks_planning_service.get_learning_tasks_for_user()` — `readiness_override=0.8, priority_override=learning_impact`

### `ContextualKnowledge.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    prerequisite_uids: list[str] | None = None,
    application_task_uids: list[str] | None = None,
    dependent_count: int = 0,
    substance_score: float = 0.0,
    readiness_override: float | None = None,
    relevance_override: float | None = None,
    priority_override: float | None = None,
    weights: tuple[float, ...] = (0.5, 0.3, 0.2),
) -> "ContextualKnowledge":
```

**Standard scoring path:** Mastery (how well) from `context.knowledge_mastery`, prerequisites check (every prerequisite in `context.mastered_knowledge_uids`: the learner has mastered it, whatever it scores), readiness = 1.0 if met else 0.3, relevance = 1.0 - mastery (gap-based), third dimension = `dependent_count/5` (impact). **Supports 2D or 3D weights** — `dims[:len(weights)]` truncation handles both.

**Call sites (3):**
- `ps_context_service.get_ready_to_learn_for_user()` — `weights=(0.5, 0.3, 0.2)`
- `ps_context_service.get_learning_gaps_for_user()` — `relevance_override=goals_blocked_ratio, weights=(0.4, 0.6)` (2D)
- `ps_context_service.get_knowledge_to_reinforce_for_user()` — `readiness_override=0.9`, decay as relevance

### `ContextualGoal.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    contributing_task_uids: list[str] | None = None,
    contributing_habit_uids: list[str] | None = None,
    required_knowledge_uids: list[str] | None = None,
    readiness_override: float | None = None,
    relevance_override: float | None = None,
    urgency_override: float | None = None,
    priority_override: float | None = None,
    weights: tuple[float, ...] = (0.3, 0.4, 0.2, 0.1),
) -> "ContextualGoal":
```

**Standard scoring path (4D):** Readiness from knowledge prerequisites, relevance = 1.0 if active else 0.5, progress from `context.goal_progress`, urgency from deadline + at-risk status. 4D weighted sum with `(readiness, relevance, progress, urgency)`.

**Additional fields populated:** `current_progress`, `days_to_deadline`, `is_at_risk`, `contributing_tasks`, `contributing_habits`, `knowledge_required`, `learning_gaps`.

**Call sites (3):**
- `goals_planning_service.get_advancing_goals_for_user()` — default 4D weights
- `goals_planning_service.get_stalled_goals_for_user()` — readiness is the check's own (the share of the goal's required Kus the user has mastered), `priority_override=0.7*(1-progress)`
- `goals_planning_service.get_achievable_goals_for_user()` — `readiness_override=1.0, priority_override=min(1.0, progress*1.2)` (relevance: the factory's own — 1.0 for an active goal)

### `ContextualHabit.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    supported_goal_uids: list[str] | None = None,
    applied_knowledge_uids: list[str] | None = None,
    is_due_today: bool = False,
    current_streak: int | None = None,
    completion_rate: float | None = None,
    is_keystone: bool | None = None,
    days_since_last: int = 0,
    best_streak: int = 0,
    readiness_override: float | None = None,
    relevance_override: float | None = None,
    urgency_override: float | None = None,
    priority_override: float | None = None,
    weights: tuple[float, float, float] = (0.3, 0.3, 0.4),
) -> "ContextualHabit":
```

**Standard scoring path:** Readiness = 1.0 (habits are always "ready"), relevance from goal alignment (0.6) + streak ratio (0.4), urgency from at-risk flags. Default weights are urgency-led `(0.3, 0.3, 0.4)` because habits are about maintaining streaks.

**Context lookups:** Streak from `context.habit_streaks`, completion rate from `context.habit_completion_rates`, at-risk from `context.at_risk_habits`, keystone from `context.keystone_habits`.

**Call sites (6):**
- `habits_planning_service.get_habit_priorities_for_user()` — `weights=(0.3, 0.3, 0.4)`
- `habits_planning_service.get_actionable_habits_for_user()` — urgency-heavy weights + keystone bonus
- `habits_planning_service.get_learning_habits_for_user()` — `readiness_override=0.8, priority_override=learning_impact`
- `habits_planning_service.get_goal_supporting_habits_for_user()` — `priority_override=goal_support_score`
- `habits_planning_service.get_habit_readiness_for_user()` — `readiness_override=streak/7`
- `planning_mixin.get_at_risk_habits_for_user()` — `readiness_override=1.0, relevance_override=0.9, priority_override=0.95`

### `ContextualEvent.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    days_until: int = 0,
    duration_minutes: int = 0,
    supports_habits: list[str] | None = None,
    applies_knowledge: list[str] | None = None,
) -> "ContextualEvent":
```

**Simplified scoring:** Events use proximity-based scoring. Today's events get maximum priority (0.95), upcoming events get 0.7. No override kwargs — events are straightforward.

**Call sites (1):**
- `planning_mixin.get_upcoming_events_for_user()`

### `ContextualPrinciple.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    alignment_score: float = 0.5,
    days_since_reflection: int = 0,
    alignment_trend: str = "stable",
    attention_reasons: list[str] | None = None,
    suggested_action: str = "",
    connected_task_uids: list[str] | None = None,
    connected_event_uids: list[str] | None = None,
    connected_goal_uids: list[str] | None = None,
    practice_opportunity: str = "",
    priority_override: float | None = None,
    relevance_override: float | None = None,
) -> "ContextualPrinciple":
```

**Two scoring paths:**

1. **Standard path:** Readiness = 1.0, relevance = alignment_score, priority = 0.8 if core else 0.5.

2. **Attention path** (when `days_since_reflection > 0`): Computes `attention_score` as a 3-factor formula:
   - Reflection urgency: `min(1.0, days_since_reflection / 28)` — weight 0.4
   - Alignment weakness: `1.0 - alignment_score` — weight 0.35
   - Trend score: declining=1.0, stable=0.3, improving=0.0 — weight 0.25
   - Priority defaults to `attention_score` when computed

**Call sites (3):**
- `planning_mixin.get_aligned_principles_for_user()` — standard path
- `principles_planning_service.get_principles_needing_attention_for_user()` — attention path
- `principles_planning_service.get_contextual_principles_for_user()` — `relevance_override=accumulated_relevance`

### `ContextualChoice.from_entity_and_context()`

```python
@classmethod
def from_entity_and_context(
    cls, uid: str, title: str, context: "UserContext", *,
    priority_level: str = "medium",
    informed_by_knowledge: list[str] | None = None,
    aligned_principles: list[str] | None = None,
) -> "ContextualChoice":
```

**Simplified scoring:** Readiness = 1.0, relevance = 0.7, priority from enum mapping:

| Priority Level | Score |
|---------------|-------|
| urgent | 0.9 |
| high | 0.7 |
| medium | 0.5 |
| low | 0.3 |

**Call sites (1):**
- `planning_mixin.get_pending_decisions_for_user()`


## Layer 3: Service Integration

The 14 construction sites across 6 service files now delegate to factory classmethods. Each service extracts domain-specific parameters from its data source (rich context, graph queries, or entity attributes) and passes them to the factory.

### Service Architecture

```
UserContext (MEGA-QUERY)
    │
    ├── planning_mixin.py              (6 methods → 6 factories)
    │   get_at_risk_habits_for_user   → ContextualHabit.from_entity_and_context()
    │   get_upcoming_events_for_user  → ContextualEvent.from_entity_and_context()
    │   get_actionable_tasks_for_user → ContextualTask.from_entity_and_context()
    │   get_advancing_goals_for_user  → ContextualGoal.from_entity_and_context()
    │   get_pending_decisions_for_user→ ContextualChoice.from_entity_and_context()
    │   get_aligned_principles_for_user→ContextualPrinciple.from_entity_and_context()
    │
    ├── tasks_planning_service.py      (3 methods → ContextualTask factory)
    ├── goals_planning_service.py      (3 methods → ContextualGoal factory)
    ├── habits_planning_service.py     (5 methods → ContextualHabit factory)
    ├── principles_planning_service.py (2 methods → ContextualPrinciple factory)
    └── ku_graph_service.py            (3 methods → ContextualKnowledge factory)
```

### Domain Planning Service Pattern

Planning services iterate over UserContext data, extract domain-specific parameters, and call the factory:

```python
# goals_planning_service.py — get_advancing_goals_for_user()
for goal_uid in context.active_goal_uids:
    goal_data = rich_goals_by_uid[goal_uid]
    graph_ctx = goal_data.get("graph_context", {})

    # Extract domain-specific parameters from rich context
    knowledge_uids = [k.get("uid") for k in graph_ctx.get("required_knowledge", [])]
    contributing_tasks = context.tasks_by_goal.get(goal_uid, [])
    contributing_habits = context.habits_by_goal.get(goal_uid, [])

    # Delegate to factory — scoring engine handles the rest
    contextual = ContextualGoal.from_entity_and_context(
        uid=goal_uid,
        title=goal_dict.get("title", str(goal_uid)),
        context=context,
        contributing_task_uids=contributing_tasks,
        contributing_habit_uids=contributing_habits,
        required_knowledge_uids=knowledge_uids,
    )
    advancing_goals.append(contextual)
```

### Override Pattern in Practice

Services use overrides when they have domain-specific scoring knowledge:

```python
# Stalled goals — inverted priority (more stalled = higher priority)
contextual = ContextualGoal.from_entity_and_context(
    uid=goal_uid, title=title, context=context,
    relevance_override=0.7,
    priority_override=0.7 * (1 - progress),  # Inversely proportional to progress
)

# Learning tasks — known readiness, custom learning impact formula
contextual = ContextualTask.from_entity_and_context(
    uid=task.uid, title=task.title, context=context,
    readiness_override=0.8,        # Learning tasks are known-ready
    relevance_override=0.7,        # Always relevant for learning
    priority_override=min(1.0, learning_impact * 0.3 + 0.4),
)

# Achievable goals — near completion boost
contextual = ContextualGoal.from_entity_and_context(
    uid=goal_uid, title=title, context=context,
    readiness_override=1.0,        # Always ready (near completion)
    relevance_override=0.9,        # High relevance (finish line)
    priority_override=min(1.0, progress * 1.2),  # Progress-proportional priority
)
```


## Aggregate Types

### `ContextualDependencies`

Container for categorized dependency analysis:

```python
@dataclass(frozen=True)
class ContextualDependencies:
    entity_uid: EntityUID
    entity_type: str  # "Task", "Goal", "Habit", etc.

    # Categorized by readiness
    ready_dependencies: tuple[ContextualEntity, ...]
    blocked_dependencies: tuple[ContextualEntity, ...]

    # Aggregated insights
    total_blocking_items: int = 0
    recommended_next_action: str = ""
```

Used by `TasksPlanningService.get_task_dependencies_for_user()` to return ready vs. blocked dependencies with an actionable recommendation. Supports transitive traversal (`include_transitive=True, max_depth=N`) via variable-length `DEPENDS_ON*1..N` Cypher paths.

### `PracticeOpportunity`

Separate frozen dataclass (not a ContextualEntity subclass) for principle practice opportunities:

```python
@dataclass(frozen=True)
class PracticeOpportunity:
    principle_uid: str
    principle_name: str
    activity_type: str   # "task", "event", "goal", "habit"
    activity_uid: str
    activity_title: str
    opportunity_type: str  # "direct_alignment", "practice_context", "reflection_trigger"
    guidance: str
```

Used by `PrinciplesPlanningService.get_principle_practice_opportunities_for_user()`. This is the only planning method that does NOT use a factory classmethod — it constructs a different type entirely.


## Integration with UserContextIntelligence

**Location:** `core/services/user/intelligence/` (modular package)

The Context-First types are the output of intelligence methods. The nine hub methods produce `DailyWorkPlan`, `LifePathAlignment`, and other aggregate types that contain `ContextualTask`, `ContextualHabit`, `ContextualGoal`, and `ContextualKnowledge` instances.

### DailyWorkPlan (THE FLAGSHIP OUTPUT)

```python
@dataclass(frozen=True)
class DailyWorkPlan:
    # Contextual items (enriched with user context via factories)
    contextual_tasks: tuple[ContextualTask, ...]
    contextual_habits: tuple[ContextualHabit, ...]
    contextual_goals: tuple[ContextualGoal, ...]
    contextual_knowledge: tuple[ContextualKnowledge, ...]

    # Capacity metrics
    estimated_time_minutes: int = 0
    fits_capacity: bool = True
    workload_utilization: float = 0.0
```

**Flow:**
```
UserContext (MEGA-QUERY)
    → Planning Services call factory classmethods
    → ContextualTask/Goal/Habit/Knowledge instances
    → DailyWorkPlan aggregates ranked items
    → UserContextIntelligence.get_ready_to_work_on_today()
    → UI renders personalized daily plan
```


## Complete Call Site Reference

| # | Service | Method | Factory | Key Overrides |
|---|---------|--------|---------|---------------|
| 1 | planning_mixin | `get_at_risk_habits_for_user` | ContextualHabit | readiness=1.0, relevance=0.9, priority=0.95 |
| 2 | planning_mixin | `get_upcoming_events_for_user` | ContextualEvent | days_until |
| 3 | planning_mixin | `get_actionable_tasks_for_user` | ContextualTask | overdue boost |
| 4 | planning_mixin | `get_advancing_goals_for_user` | ContextualGoal | progress, at-risk |
| 5 | planning_mixin | `get_pending_decisions_for_user` | ContextualChoice | priority_level |
| 6 | planning_mixin | `get_aligned_principles_for_user` | ContextualPrinciple | alignment_score |
| 7 | tasks_planning | `get_task_dependencies_for_user` | ContextualTask | — |
| 8 | tasks_planning | `get_actionable_tasks_for_user` | ContextualTask | readiness filter |
| 9 | tasks_planning | `get_learning_tasks_for_user` | ContextualTask | readiness=0.8, priority=impact |
| 10 | goals_planning | `get_advancing_goals_for_user` | ContextualGoal | — |
| 11 | goals_planning | `get_stalled_goals_for_user` | ContextualGoal | priority=0.7*(1-progress) |
| 12 | goals_planning | `get_achievable_goals_for_user` | ContextualGoal | readiness=1.0, priority=progress*1.2 |
| 13 | habits_planning | `get_habit_priorities_for_user` | ContextualHabit | weights=(0.3,0.3,0.4) |
| 14 | habits_planning | `get_actionable_habits_for_user` | ContextualHabit | urgency-heavy + keystone |
| 15 | habits_planning | `get_learning_habits_for_user` | ContextualHabit | priority=learning_impact |
| 16 | habits_planning | `get_goal_supporting_habits_for_user` | ContextualHabit | priority=goal_support |
| 17 | habits_planning | `get_habit_readiness_for_user` | ContextualHabit | readiness=streak/7 |
| 18 | principles_planning | `get_principles_needing_attention` | ContextualPrinciple | attention path |
| 19 | principles_planning | `get_contextual_principles` | ContextualPrinciple | relevance=accumulated |
| 20 | ps_context | `get_ready_to_learn_for_user` | ContextualKnowledge | weights=(0.5,0.3,0.2) |
| 21 | ps_context | `get_learning_gaps_for_user` | ContextualKnowledge | 2D weights=(0.4,0.6) |
| 22 | ps_context | `get_knowledge_to_reinforce` | ContextualKnowledge | readiness=0.9 |

**Exception (stays direct):** `principles_planning_service.get_principle_practice_opportunities_for_user()` constructs `PracticeOpportunity` (different type, not ContextualEntity).


## Key Implementation Files

| File | Purpose |
|------|---------|
| `core/models/context_types.py` | Scoring engine + 7 types + factories (canonical) |
| `core/services/tasks_service.py` … `core/services/principles_service.py` (the 6 Activity facades) | the 6 daily-plan methods (`get_actionable_tasks_for_user` … `get_aligned_principles_for_user`) — Tasks, Goals, Habits and Principles delegate to the planning services below; Events and Choices answer on the facade itself |
| `core/services/tasks/tasks_planning_service.py` | 3 task planning methods |
| `core/services/goals/goals_planning_service.py` | 3 goal planning methods |
| `core/services/habits/habits_planning_service.py` | 5 habit planning methods |
| `core/services/principles/principles_planning_service.py` | 2 principle planning methods + 1 direct |
| `core/services/ps/ps_context_service.py` | 3 knowledge planning methods |
| `core/utils/sort_functions.py` | Sorting helpers (`get_priority_score`, etc.) |
| `core/services/infrastructure/prerequisite_checker.py` | `PrerequisiteChecker.check_prerequisites` (readiness + blocking reasons — the single mastery split for all context-first types and planning/scheduling) + `build_learning_requirements` (Goal+Task lens) |


## Implementation History

| Version | Date | Change |
|---------|------|--------|
| 1.0.0 | November 2025 | Original design: manual scoring in `_enrich_with_context()`, inline formulas |
| 1.1.0 | January 2026 | Protocol compliance update, package restructuring |
| **2.0.0** | **February 2026** | **Harmonized scoring engine + factory classmethods. 18 construction sites consolidated into 7 factory methods. One scoring engine, parameterized for all domains.** |
| **2.1.0** | **April 2026** | **Retired `ContextFirstMixin` adapter. Its 4 `_enrich_*_with_context` methods had zero call sites (services call factory classmethods directly). 22 live call sites across 6 service files remain.** |
| **2.2.0** | **June 2026** | **Mastery-gap lens consolidated onto `PrerequisiteChecker` (#254/#255). Deleted the inline `_compute_readiness` / `_compute_blocking_reasons` pure functions; readiness, gaps, and the new `learning_requirements` payload now derive from one `check_prerequisites` split. `ContextualGoal`/`ContextualTask` gained a `learning_requirements` field.** |

**See also:**
- `/docs/patterns/PREREQUISITE_CHECKER_PATTERN.md` — readiness + learning-requirements lens
- `/docs/architecture/UNIFIED_USER_ARCHITECTURE.md` — UserContext architecture
- `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md` — Intelligence service catalog
- `/docs/patterns/protocol_architecture.md` — Protocol-based architecture
