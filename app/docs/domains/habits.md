---
title: Habits Domain
created: 2025-12-04
updated: 2027-01-01
status: current
category: domains
tags:
- habits
- activity-domain
- domain
related_skills:
- activity-domains
---

# Habits Domain

**Type:** Activity Domain (3 of 6)
**UID Prefix:** `habit:`
**Entity Label:** `Habit`
**Config:** `HABITS_CONFIG` (from `core.models.relationship_registry`)

## Purpose

**Skill:** [@activity-domains](../../.claude/skills/activity-domains/SKILL.md)

Habits represent recurring behaviors with streak tracking. They form the "system" that supports goal achievement (per James Clear's Atomic Habits philosophy).

## Key Files

| Component | Location |
|-----------|----------|
| Model | `/core/models/habit/habit.py` |
| Request Models | `/core/models/habit/habit_request.py` |
| Relationships | `/core/services/habits/habit_relationships.py` |
| **Backend** | `/adapters/persistence/neo4j/backends/activity_backends.py` (`HabitsBackend`) |
| Core Service | `/core/services/habits/habits_core_service.py` |
| Search Service | `/core/services/habits/habits_search_service.py` |
| Completion Service | `/core/services/habits/habits_completion_service.py` |
| Completion Exporter | `/core/utils/completion_exporter.py` |
| Progress Service | `/core/services/habits/habits_progress_service.py` |
| Planning Service | `/core/services/habits/habits_planning_service.py` |
| Scheduling Service | `/core/services/habits/habits_scheduling_service.py` |
| Intelligence Service | `/core/services/habits/habits_intelligence_service.py` |
| Learning Service | `/core/services/habits/habits_learning_service.py` |
| Event Handler Service | `/core/services/habits/habit_event_handler_service.py` |
| Facade | `/core/services/habits_service.py` |
| Config | `HABITS_CONFIG` in `/core/models/relationship_registry.py` |
| Events | `/core/events/habit_events.py` |
| UI Routes | `/adapters/inbound/habits_ui.py` |
| View Components | `/ui/activities/habits_views.py` |

## Domain Enums

| Enum | Import | Values | YAML Field |
|------|--------|--------|------------|
| `HabitPolarity` | `core.models.enums` | BUILD, BREAK, NEUTRAL | `polarity` |
| `HabitCategory` | `core.models.enums` | HEALTH, FITNESS, MINDFULNESS, LEARNING, PRODUCTIVITY, CREATIVE, SOCIAL, FINANCIAL, OTHER | `category` |
| `HabitDifficulty` | `core.models.enums` | TRIVIAL, EASY, MODERATE, CHALLENGING, HARD | `difficulty` |
| `CompletionStatus` | `core.models.enums` | DONE, PARTIAL, SKIPPED, MISSED, PAUSED | — (daily tracking) |
| `RecurrencePattern` | `core.models.enums` | DAILY, WEEKLY, MONTHLY, etc. (10 values) | `recurrence_pattern` |
| `TimeOfDay` | `core.models.enums` | EARLY_MORNING, MORNING, AFTERNOON, EVENING, NIGHT, LATE_NIGHT, ANYTIME | `preferred_time` |
| `Priority` | `core.models.enums` | LOW, MEDIUM, HIGH | `priority` |

**See:** [Enum Architecture](../architecture/ENUM_ARCHITECTURE.md)

## Facade Pattern (April 2026)

`HabitsService` is SKUEL's most complex Activity Domain facade: **13 sub-services + 3 facade mixins**.

```python
class HabitsService(
    _CompletionMixin,       # track/untrack, streak/progress/history, reminders
    _EnrichmentMixin,       # analytics + enriched metadata views
    _OrchestrationMixin,    # graph relationships + cross-domain orchestration
    KnowledgeIntelligenceDelegationMixin,
    BaseService[HabitsOperations, Habit],
):
    # Delegation methods (~45) delegate to the 13 sub-services below
    async def get_habit(self, uid: str) -> Result[Habit]:
        return await self.core.get_habit(uid)

    async def complete_habit_with_quality(self, ...) -> Result[Habit]:
        return await self.progress.complete_habit_with_quality(...)

```

**Facade Mixins** (`core/services/habits/`):

| Mixin | File | Methods |
|-------|------|---------|
| `_CompletionMixin` | `_completion_mixin.py` | `track_habit`, `untrack_habit`, `get_habit_streak/progress/history`, `get_completion_calendar`, `set/get/delete_habit_reminder` |
| `_EnrichmentMixin` | `_enrichment_mixin.py` | `get_habit_analytics`, `get_habits_summary_analytics`, `get_habit_trends`, `get_enriched_learning/curriculum/prerequisite_metadata` |
| `_OrchestrationMixin` | `_orchestration_mixin.py` | `create_with_goal_links`, `link_habit_to_knowledge/principle`, `get_skills_developed_by_habits`, `create_habit_with_context` |

**Sub-services** (13, created in `__init__`):

| Sub-service | Purpose |
|-------------|---------|
| `core` | CRUD operations, habit configuration |
| `search` | Text search, filtering, graph-aware queries |
| `progress` | Streaks, consistency, keystone habits |
| `completions` | Record completions, track daily progress |
| `learning` | Learning path integration |
| `planning` | Context-aware habit recommendations (January 2026) |
| `scheduling` | Smart scheduling and capacity management (January 2026) |
| `relationships` | Cross-domain links via `UnifiedRelationshipService` |
| `intelligence` | Pattern analysis, habit stacking recommendations |
| `event_handler` | Event-driven reactive logic (streak + aggregate badges, difficulty) |
| `patterns` | Atomic Habits pattern recognition with confidence scoring |
| `knowledge_intelligence` | Shared singleton — domain-agnostic knowledge intelligence |

Common sub-services created via `create_common_sub_services()` factory (the factory builds `intelligence` only for a domain whose config declares an `intelligence_class`, and Habits declares none, so the facade constructs `HabitsIntelligenceService` itself to pass `cross_domain_query`).

### Cross-Domain Wiring

`HabitsService.goals_service` is post-wired in `services_bootstrap/compose.py` (circular dependency). The facade's staged `create_with_goal_links` uses `self.goals_service` internally — routes do not pass cross-domain services as parameters.

## Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `uid` | `str` | Unique identifier |
| `user_uid` | `str` | Owner user |
| `title` | `str` | Habit title |
| `description` | `str?` | Habit description |
| `recurrence_pattern` | `RecurrencePattern?` | Daily, weekly, custom, … — what adherence is measured against |
| `target_days_per_week` | `int?` | The target for a custom frequency |
| `current_streak` / `best_streak` | `int` | Streak counters, written by the completion doors |
| `total_completions` | `int` | Completion tally |
| `success_rate` | `float?` | **Derived at read, never stored** — the habit's adherence (below), hydrated after the read by `enrich_habits_with_adherence` (the facade's reads carry it); `None` = no rate yet, never 0.0. Kept off the node by the mapper |
| `status` | `EntityStatus` | `is_active()` reads it |
| `priority` | `Priority` | On `UserOwnedEntity` |
| `cue` / `routine` / `reward` | `str?` | The habit loop |

Adherence — a habit's completions in the trailing 30-day window (cut short at the day the habit
was created) over what its frequency expects there, at most 1.0; no rate for a quarterly, yearly or
one-time habit, or one with nothing due yet — is derived when it is read, from `:HabitCompletion` nodes
(`core/models/habit/adherence.py`); a value stored at completion time stops being true the next
day without a completion.

**At risk** has one definition, `habit_at_risk` (same module): an active habit that is overdue
for its own cadence (`habit_overdue`, measured from the last day it was kept on its cadence —
the stored streak never decays, so it is not consulted), or whose rate is under 0.5 once the
measured span has asked for at least three completions. A habit with no rate is judged on
lateness alone; one whose `recurrence_end_date` has passed is never at risk, and its rate is
measured only up to that end. The user context's
`at_risk_habits`, `/api/habits/analytics` and the ZPD knowledge signals all call it.

Design and the write-side work it leaves open:
`/docs/roadmap/habit-completion-persistence-bundle.md`.

## Relationships

### Outgoing (Habit → Other)

| Key | Relationship | Target | Description |
|-----|--------------|--------|-------------|
| `knowledge` | `REINFORCES_KNOWLEDGE` | Ku | Knowledge reinforced by habit |
| `principles` | `EMBODIES_PRINCIPLE` | Principle | Principles embodied |
| `supported_goals` | `SUPPORTS_GOAL` | Goal | Goals supported |

A `knowledge` link earns substance (`KnowledgeBuiltIntoHabit`, bulk for 2+;
`times_built_into_habits` on the Ku) at each door that writes it — `create_habit`'s
`linked_knowledge_uids`, `POST /api/habits/link-knowledge` and a vault sync of
`connections.reinforces_knowledge` — for the links its write created, once. Re-linking a Ku
the habit already reinforces credits nothing, and the link door answers `{"linked": true}`
either way.

### Incoming (Other → Habit)

| Key | Relationship | Source | Description |
|-----|--------------|--------|-------------|
| `prerequisite_habits` | `REQUIRES_PREREQUISITE_HABIT` | Habit | Required prerequisite habits |
| `reinforcing_tasks` | `REINFORCES_HABIT` | Task | Tasks that reinforce this habit |
| `reinforcing_events` | `REINFORCES_HABIT` | Event | Events where this habit is practiced |
| `enabling_habits` | `ENABLES_HABIT` | Habit | Habits that enable this one |

### Derived fields (populated at fetch time, never persisted)

| Field | Edge | Populated by |
|-------|------|--------------|
| `supports_goal_uid` | `(Habit)-[:SUPPORTS_GOAL]->(Goal)` | `enrich_with_goal_links()` |

The helper is `core/services/goal_links.py` (one projection for Tasks, Habits and Events) and is called by `HabitsSearchService.get_prioritized()` before scoring so the priority scorer can read the edge-derived field rather than using streak presence as a proxy for goal linkage.

## Cross-Domain Mappings

| Field | Target Label | Relationships |
|-------|--------------|---------------|
| `knowledge` | Ku | `REINFORCES_KNOWLEDGE` |
| `goals` | Goal | `SUPPORTS_GOAL` |
| `principles` | Principle | `EMBODIES_PRINCIPLE` |
| `prerequisites` | Habit | `REQUIRES_PREREQUISITE_HABIT` |

## Query Intent

**Default:** `QueryIntent.PRACTICE`

| Context | Intent |
|---------|--------|
| `context` | `PRACTICE` |
| `practice` | `PRACTICE` |
| `impact` | `HIERARCHICAL` |

## MEGA-QUERY Sections

- `active_habit_uids` - Active habit UIDs
- `habit_metadata` - Streak per active habit `{uid, streak}`
- `habit_adherence` - Per active habit, its completions in the adherence window, its frequency
  and its identity mark (`HABIT_ADHERENCE_QUERY`, its own statement)
- `habit_streaks` - Current streaks dict
- `habit_completion_rates` - Adherence per active habit, derived by the populator from
  `habit_adherence` with `habit_adherence()` — never read off the node
- `entities_rich["habits"]` - Full habit data with graph context

## Habit Loop (Atomic Habits)

The habit model carries three fields of the habit loop (`Habit.cue` / `routine` / `reward`; there is no craving field):

| Component | Field | Description |
|-----------|-------|-------------|
| **Cue** | `cue` | The trigger that initiates the behavior |
| **Routine** | `routine` | The actual behavior/action |
| **Reward** | `reward` | The benefit received |

## Scoring Weights

| Factor | Weight | Description |
|--------|--------|-------------|
| `consistency` | 0.4 | Streak and completion rate |
| `goals` | 0.3 | Goal support strength |
| `knowledge` | 0.2 | Knowledge reinforcement |
| `habits` | 0.1 | Related habit support |
| `tasks` | 0.0 | Not directly related to tasks |

## Search Methods

**Service:** `HabitsSearchService` (`/core/services/habits/habits_search_service.py`)

Its methods with their real signatures, its search fields, and which of its methods are staged: [Search Service Methods § HabitsSearchService](../reference/SEARCH_SERVICE_METHODS.md#habitssearchservice). That catalog is generated from the class, so it lists only what the class has.

## Intelligence Service

`HabitsIntelligenceService` provides habit analysis and insights:

| Method | Description |
|--------|-------------|
| `get_with_context(uid)` | Habit with full graph neighborhood (shared mechanism B) |
| `get_performance_analytics(user_uid)` | `/api/habits/analytics` — average adherence over the habits with a rate, at-risk count (`habit_at_risk`) |
| `assess_consistency_dual_track(habit_uid, user_uid, level, evidence)` | Self-assessed vs measured consistency (the measured side reads the derived rate) |
| `get_zpd_knowledge_signals(user_uid)` | Kus reinforced by active habits, their strength, and the at-risk ones |
| `analyze_habit_performance(habit_uid)` | Performance + knowledge-reinforcement analysis |

Stacking suggestions live on `HabitsSchedulingService.suggest_habit_stacking`; pattern insights
on `HabitsPatternService.analyze_patterns` (the detail page's insights fragment).

**See:** [Intelligence Services Index](../intelligence/INTELLIGENCE_SERVICES_INDEX.md)

## Planning Service (January 2026)

`HabitsPlanningService` provides context-aware habit recommendations based on UserContext.

**Philosophy:** "Filter by readiness, rank by relevance, enrich with insights"

### Methods

| Method | Description |
|--------|-------------|
| `get_habit_priorities_for_user(context)` | Habits ranked by urgency (streak risk) and importance |
| `get_actionable_habits_for_user(context)` | Habits due today that haven't been completed |
| `get_learning_habits_for_user(context)` | Habits that reinforce knowledge being learned |
| `get_goal_supporting_habits_for_user(context)` | Habits that contribute to active goals |
| `get_habit_readiness_for_user(habit_uid, context)` | Readiness assessment with blocking reasons |

### Frequency Window Logic (Due/Overdue)

Unlike deadline-based domains (Goals, Events, Choices), Habits use **backwards-looking** frequency windows to determine due/overdue status. The shared `FREQUENCY_WINDOWS_DAYS` dict and `get_frequency_window_days()` helper from `core/utils/timestamp_helpers.py` eliminate duplication across three methods:

| Frequency | Window (days) | "Due" when | "Overdue" when |
|-----------|--------------|------------|----------------|
| `daily` | 1 | `days_since_last >= 1` | `days_since_last > 1` |
| `weekly` | 7 | `days_since_last >= 7` | `days_since_last > 7` |
| `monthly` | 30 | `days_since_last >= 30` | `days_since_last > 30` |

**Methods using this logic:**
- `_is_habit_due_in_window()` — used by the `get_upcoming()` override
- `_is_habit_overdue()` — used by the `get_overdue()` override
- `get_user_due_today()` — the read behind `GET /api/habits/due-today`. The daily plan and
  the schedule-aware recommendations do not use it: they offer a habit by the calendar's rule
  for the day (`CalendarService.habit_items_for_day`)

**Never-completed habits** are always considered due. Unknown frequencies default to daily.

**See:** `/docs/architecture/SEARCH_ARCHITECTURE.md` → "Temporal Scoring Patterns" for how this relates to deadline proximity scoring in other domains.

### Habits-Specific Scoring

| Factor | Calculation | Description |
|--------|-------------|-------------|
| **Urgency** | `(streak_factor × 0.3) + (at_risk_factor × 0.7)` | Based on streak risk |
| **Readiness** | `1.0` if scheduled for today, `0.0` otherwise | Based on frequency pattern |
| **Relevance** | Goal support + identity alignment + keystone status | Based on alignment |

### Prerequisites

Unlike tasks which require knowledge mastery, habits require **prerequisite habits** to be established (streak >= 7 days).

## Scheduling Service (January 2026)

`HabitsSchedulingService` provides smart habit scheduling, frequency optimization, and capacity management.

**Pattern Source:** `TasksSchedulingService`

### Methods

| Method | Description |
|--------|-------------|
| `check_habit_capacity(user_uid)` | Can user handle another habit? (effort load check) |
| `create_habit_with_context(data, context)` | Context-validated habit creation with capacity checking |
| `suggest_habit_frequency(user_uid, category)` | Recommend optimal frequency based on history |
| `optimize_habit_schedule(habit_uid, context)` | Suggest schedule adjustments based on patterns |
| `suggest_habit_stacking(user_uid)` | Find established habits to stack with (James Clear pattern) |
| `create_habit_from_path_step(step_uid, context)` | Generate practice habit from curriculum |
| `get_habit_load_by_day(user_uid)` | Calculate effort distribution across the week |

### Habit Load Capacity

Unlike Events which check calendar conflicts, Habits checks **effort load**:

```python
# Each habit has an effort score based on difficulty + duration
effort = base_difficulty_score × max(1, duration_minutes / 15)

# Users have maximum load capacity (default: 25)
remaining_capacity = max_load - sum(active_habit_efforts)
can_add = proposed_effort <= remaining_capacity
```

### Habit Stacking (James Clear Pattern)

"After [CURRENT HABIT], I will [NEW HABIT]"

Finds established habits (streak >= 7 days) that can serve as anchors:
- Same `TimeOfDay` slot, or both in the routine-anchor pair (MORNING / EVENING)
- Complementary category (not duplicate)
- High success rate

## Events/Publishing

The Habits domain publishes domain events for cross-service communication:

| Event | Trigger | Data |
|-------|---------|------|
| `HabitCreated` | Habit created | `habit_uid`, `user_uid`, `title` |
| `HabitCompleted` | Daily completion recorded | `habit_uid`, `user_uid`, `completion_date` |
| `HabitStreakBroken` | Streak reset to zero | `habit_uid`, `user_uid`, `previous_streak` |
| `HabitMissed` | Expected completion missed | `habit_uid`, `user_uid`, `missed_date` |

**Event handling:** Other services subscribe to these events (e.g., UserContext invalidation, goal progress updates, knowledge substance updates).

## UI Routes

`adapters/inbound/habits_ui.py` registers the list page (`/habits`, with `/habits/content` and `/habits/list-fragment` HTMX fragments), the detail page (`/habits/detail?uid=`) and the dual-track self-rate POST through `create_activity_ui_routes`; `create_habits_ui_routes` then registers the `/habits/insights-fragment` card and the `/habits/create` and `/habits/edit` forms (GET + POST) itself. API routes live in `habits_api.py`.

## Code Examples

### Create a Habit

```python
from core.models.habit.habit_request import HabitCreateRequest
from core.models.enums.scheduling_enums import RecurrencePattern

result = await habits_service.create_habit(
    HabitCreateRequest(
        title="Morning Reading",
        description="Read for 30 minutes each morning",
        recurrence_pattern=RecurrencePattern.DAILY,
        cue="After morning coffee",
        routine="Read current book",
        reward="Check off habit, feel accomplished",
    ),
    user_uid=user_uid,
)
habit = result.value
```

### Record Completion

```python
from core.utils.timestamp_helpers import now_utc

result = await habits_service.completions.record_completion(
    habit_uid=habit.uid,
    user_uid=user_uid,          # required — the completion is recorded against the owner
    completed_at=now_utc(),
    notes="Finished chapter 5 of Atomic Habits",
)
```

**By its day, or by its instant.** The two request doors — `POST /api/habits/track`, and
the calendar's `POST /cal/habit/{uid}/complete` through
`CalendarService.record_habit_occurrence` — reach the writer above through
`HabitsService.track_habit`, which decides `completed_at` from the request's date. Its
docstring holds the rule (`core/services/habits/_completion_mixin.py`): a day with no time is
a day in the user's zone, a string with a time is an instant.

**`HabitCompletion` is user-owned.** `user_uid` is a required field, so the
property is written AND `_create_node` writes the
`(User)-[:OWNS]->(:HabitCompletion)` edge with it — the property==`:OWNS`
invariant every other user-owned entity holds. User-scoped reads therefore filter
on `user_uid` directly (`additional_filters={"user_uid": ...}` on
`completions_backend.find_by_date_range`, walked page by page), with no walk over
the user's habits. `find_by_date_range` also tolerates both `completed_at` storage
shapes (ISO string and native temporal), as does a `find_by(completed_at__gte=...)`
range: `completed_at` is an instant field, so the range compares instants
(neo4j-cypher-patterns Pattern 10b).

⚠️ **History, so the old shape is not reintroduced.** Until 2026-08-20 the field
did not exist, so neither ownership mechanism did: `find_by(user_uid=...)`
compared against null and returned **zero rows with no error** — a silent wrong
answer, not a failure. `get_today_completions` and `get_badge_progress` were
silently returning 0; `export_completion_history` had been rewritten to walk the
user's habits instead. That workaround is gone (it was an N+1 standing in for a
missing field), and a regression test pins all three reads to `user_uid` scoping.

### Link Habit to Goal

The link is written from the goal's side, into the goal's habit system:

```python
from core.models.enums.goal_enums import HabitEssentiality

result = await goals_service.link_goal_to_habit(
    goal_uid=goal.uid,
    habit_uid=habit.uid,
    essentiality=HabitEssentiality.ESSENTIAL,  # ESSENTIAL, CRITICAL, SUPPORTING, OPTIONAL
)
```

### Get Habit Stacking Recommendations

```python
# FULL tier: the model's ideas for what to stack before or after this habit.
# `.ai` is None at CORE; the analytics answer there is suggest_habit_stacking (below).
if habits_service.ai is not None:
    result = await habits_service.ai.suggest_habit_stack(habit.uid)
    recommendations = result.value["stacking_suggestions"]
    # Each: {"before": ..., "after": ..., "reason": ...}
```

### Get Prioritized Habits for Today (Planning Service)

```python
# Get habits ranked by urgency and importance
result = await habits_service.get_habit_priorities_for_user(
    context=user_context,
    limit=10,
)
prioritized_habits = result.value
# Returns ContextualHabit objects with:
# - readiness_score, relevance_score, priority_score
# - is_at_risk, is_keystone, current_streak
# - supports_goals, applies_knowledge
```

### Check Habit Capacity (Scheduling Service)

```python
# Before creating a new habit, check if user has capacity
capacity = await habits_service.check_habit_capacity(
    user_uid=user_uid,
    proposed_difficulty=HabitDifficulty.MODERATE,
    proposed_duration=15,
)

if capacity.value["can_add_habit"]:
    # User has room for another habit
    pass
else:
    print(f"Load: {capacity.value['load_percentage']}%")
    print(capacity.value["recommendations"])
```

### Suggest Habit Stacking (Scheduling Service)

```python
# Find established habits to stack with a new habit
result = await habits_service.suggest_habit_stacking(
    user_uid=user_uid,
    new_habit_time="morning",
    new_habit_category=HabitCategory.LEARNING,
)

for suggestion in result.value:
    print(f'After "{suggestion["anchor_habit_name"]}", I will [NEW HABIT]')
    print(f"  Stacking score: {suggestion['stacking_score']}")
```

## See Also

- [Goals Domain](goals.md) - Habits support goals
- [Principles Domain](principles.md) - Habits embody principles
- [Knowledge (KU) Domain](ku.md) - Habits reinforce knowledge
