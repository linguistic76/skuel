---
updated: 2026-12-24
---

# Sub-Service Responsibility Catalog

**Purpose:** Quick reference for understanding which sub-service handles which responsibilities across SKUEL's Activity Domain facades.

**Last Updated:** 2026-04-10

---

## Overview

SKUEL's Activity Domain services (Tasks, Goals, Habits, Events, Choices, Principles) use a **facade pattern** with 3-13 specialized sub-services per domain. This catalog maps responsibilities to sub-services so developers can quickly find the right service for their needs.

### Quick Navigation

- [Common Sub-Services](#common-sub-services) - Present in all Activity Domains
- [Domain-Specific Sub-Services](#domain-specific-sub-services) - Unique to certain domains
- [By Responsibility](#by-responsibility) - Find service by what you want to do
- [Access Patterns](#access-patterns) - How to import and use sub-services

---

## Common Sub-Services

These sub-services exist across **all 6 Activity Domains** (Tasks, Goals, Habits, Events, Choices, Principles):

### CoreService

**File:** `{domain}_core_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`
**Protocol:** `{Domain}Operations`

**Responsibility:** CRUD operations and event publishing

**Key Methods:**
- `create()` - Create new entity (calls `_post_create` hook)
- `get()` - Get by UID
- `update()` - Update entity (calls `_post_update` hook)
- `delete()` - Delete entity (calls `_post_delete` hook)
- `list()` - List with filters
- `get_user_{entities}()` - Get all entities for user

**Hooks (override in subclass):**
- `_validate_create()` / `_validate_update()` — sync, pre-operation validation
- `_post_create()` / `_post_update()` / `_post_delete()` — async, post-operation (event publishing)

**When to use:**
- Creating, reading, updating, or deleting entities
- Basic queries without complex graph traversal
- Publishing domain events after state changes (via post-hooks)

**Dependencies:**
- `backend: {Domain}Operations` (e.g., `TasksOperations`, `GoalsOperations`)
- `event_bus: EventBus` (optional)

**Example:**
```python
from core.services.tasks import TasksCoreService

core = TasksCoreService(backend=backend, event_bus=event_bus)
result = await core.create_task(request, user_uid)
```

---

### SearchService

**File:** `{domain}_search_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`
**Protocol:** `{Domain}SearchOperations`

**Responsibility:** Search, discovery, and filtering

**Key Methods:**
- `search()` - Full-text search
- `get_by_status()` - Filter by status
- `get_by_category()` - Filter by category/domain
- `list_user_categories()` - A user's distinct categories
- `search_by_tags()` - Filter by tags
- Domain-specific queries (e.g., `get_tasks_for_goal()`, `get_for_habit()` on Events) — every method per service: [Search Service Methods](SEARCH_SERVICE_METHODS.md) (generated)

**When to use:**
- Finding entities by text query
- Filtering by status, category, or tags
- Domain-specific relationship queries

**Configuration:**
Uses `DomainConfig` for search behavior:
- `search_fields` - Fields to search (default: title, description)
- `search_order_by` - Default sort field
- `category_field` - Field for categorization

**Example:**
```python
from core.services.tasks import TasksSearchService

search = TasksSearchService(backend=backend)
result = await search.search("meditation", limit=10)
tasks_result = await search.get_tasks_for_goal(goal_uid, user_uid)
```

---

### IntelligenceService

**File:** `{domain}_intelligence_service.py`
**Extends:** `BaseAnalyticsService[{Domain}Operations, {Domain}]`
**Protocol:** none per domain — the route-facing slice is `IntelligenceRouteFactory`'s `IntelligenceOperations` (context, insights) and, for the six Activity services, `PerformanceAnalyticsOperations` (analytics)

**Responsibility:** Pure Cypher analytics (NO AI/LLM dependencies)

**Key Methods:**
- `analyze_{domain}_metrics()` - Performance analytics
- `get_with_context()` - Graph context retrieval
- `generate_{domain}_insights()` - Pattern detection

**When to use:**
- Cross-domain graph analysis
- Performance metrics and statistics
- Pattern detection and insights
- Graph traversal with context

**Important:** Intelligence services use BaseAnalyticsService (graph analytics), not BaseAIService (LLM features)

**Example:**
```python
# The user's task analytics over the last 30 days — what GET /api/tasks/analytics returns
analytics_result = await tasks_service.intelligence.get_performance_analytics(user_uid, period_days=30)
```

`analyze_task_learning_metrics()` and `generate_task_knowledge_insights()` (`tasks/_productivity_mixin.py`)
take no user: their one parameter is a placeholder the body ignores, and each reads a page of tasks
across every user (`backend.list`, no owner). Both are staged (`PLANNED_METHODS`, `scripts/detect_bloat.py`), and no door calls them.
They must be scoped to a user before anything calls them.

---

### RelationshipsService (UnifiedRelationshipService)

**File:** `core/services/relationships/unified_relationship_service.py`
**Extends:** N/A (standalone service)
**Protocol:** `RelationshipOperations`

**Responsibility:** Cross-domain graph relationships

**Key Methods:**
- `create_relationship(method_key, from_uid, to_uid, properties, *, far_end)` - The single cross-domain link write path (registry-validated key, fails closed). `far_end` is required: the far end is admitted before the write — it exists, is one of `far_end.labels`, and is owned by `from_uid`'s owner or is published shared content — and the write's statement re-asserts that rule as it merges the edge
- `write_link(method_key, from_uid, to_uid, properties, *, far_end)` → `Result[bool]` - The same write, answering whether it CREATED the edge (no edge of the type joined the pair before, read under the anchor's lock). The knowledge link doors credit substance from it; `create_relationship` answers `True` once the edge is in place
- `admit_far_ends(from_uid, to_uids, far_end)` → `Result[AdmittedFarEnds]` - The admission alone, for a door that must refuse before its first write; the returned proof is a valid `far_end` for writing that same link without a second read
- `replace_relationships(entity_uid, {method_key: [uids]}, *, far_ends)` - Make each key's links exactly the uids given (`[]` clears): one transaction deletes the old edges and writes the new ones, so a refused far end leaves the old links in place (the Events and Tasks update doors). Returns, per key, the far ends it created a link to
- `delete_relationship(method_key, from_uid, to_uid)` - Remove a link
- `links_changed(admitted)` - Announce a link a door wrote on its own statement after admitting here; the writes above announce their own (`EntityLinksChanged`, one per owner — the owner's cached context is dropped)
- `get_related_uids(method_key, entity_uid)` - Query relationships
- `get_with_context()` - Get entity with graph context
- `create_semantic_relationship()` - Create semantic links

**When to use:**
- Creating relationships between entities
- Querying cross-domain connections
- Semantic relationship management

**Configuration:** Uses `DomainRelationshipConfig` from registry (e.g., `TASKS_CONFIG`, `GOALS_CONFIG`)

**Example:**
```python
from core.models.relationship_registry import TASKS_CONFIG
from core.services.mixins.link_edge_guard import KNOWLEDGE_FAR_END
from core.services.relationships import UnifiedRelationshipService

rels = UnifiedRelationshipService(backend=backend, config=TASKS_CONFIG)
result = await rels.create_relationship(
    "knowledge", task_uid, ku_uid, {"knowledge_score_required": 0.8}, far_end=KNOWLEDGE_FAR_END
)
```

---

### ActivityKnowledgeIntelligenceService

**File:** `core/services/knowledge/activity_knowledge_intelligence_service.py`
**Extends:** `BaseAnalyticsService`

**Responsibility:** Domain-agnostic knowledge intelligence for all 6 Activity Domains (shared singleton). Implements `KnowledgeIntelligenceOperations` protocol (4 methods) — the shared half of the ISP split (March 2026).

**Key Methods:**
- `get_knowledge_suggestions()` - Knowledge suggestions from entity patterns
- `generate_knowledge_from_entities()` - Knowledge units from completed entities
- `get_knowledge_prerequisites()` - Knowledge prerequisites for any entity
- `get_learning_opportunities()` - Learning opportunities from entity patterns

**When to use:**
- Analyzing how activities connect to knowledge
- Finding knowledge gaps across all activity domains
- Generating knowledge unit proposals from patterns

**Dependencies:**
- Entity-level backend (`NeoLabel.ENTITY`) — queries across ALL 6 activity domains
- `GraphIntelligenceService` (graph traversal)

**Wiring:** Created once in `services_bootstrap/compose.py`, injected into all 6 Activity Domain facades as `self.knowledge_intelligence`. NOT a per-domain instance — one shared singleton. The 4 delegation methods are provided by `KnowledgeIntelligenceDelegationMixin` (`core/services/mixins/`) — facades inherit it instead of repeating the methods.

**Access:** Via any Activity Domain facade — `service.get_knowledge_suggestions(user_uid)`. The four facade methods are staged: nothing calls them yet (`PLANNED_METHODS`); `ProgressReportGenerator` holds the service directly.

---

## Domain-Specific Sub-Services

These sub-services exist in specific Activity Domains:

### ProgressService

**Domains:** Tasks, Habits, Goals
**File:** `{domain}_progress_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`

**Responsibility:** Progress tracking, completion, and milestones

**Key Methods:**
- `complete_{domain}()` - Mark as complete
- `track_progress()` - Update progress percentage
- `get_completion_stats()` - Completion statistics
- Domain-specific: `check_prerequisites()` (Tasks), `track_streak()` (Habits)

**When to use:**
- Completing entities
- Tracking progress over time
- Calculating completion rates

**Example:**
```python
from core.services.tasks import TasksProgressService

progress = TasksProgressService(backend=backend, event_bus=event_bus)
result = await progress.unblock_task_if_ready(task_uid, user_context)
```

---

### SchedulingService

**Domains:** Tasks, Habits, Goals, Events
**File:** `{domain}_scheduling_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`

**Responsibility:** Smart scheduling and capacity management

**Key Methods:**
- `schedule_{domain}()` - Schedule entity
- `get_capacity_for_date()` - Available capacity
- `suggest_optimal_time()` - Time recommendations
- `reschedule()` - Move to different time

**When to use:**
- Scheduling entities for future dates
- Capacity planning
- Time optimization

**Example:**
```python
from core.services.tasks import TasksCoreService, TasksSchedulingService

# Tasks' scheduling service holds the core sibling: both of its create doors
# delegate to THE create primitive (TasksCoreService.create/create_task) so every
# task gets the same guarded edges, TaskCreated event, and embedding request.
scheduling = TasksSchedulingService(backend=backend, core=core_service)
result = await scheduling.create_task_with_context(request, user_context)
```

---

### PlanningService

**Domains:** Tasks, Habits
**File:** `{domain}_planning_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`

**Responsibility:** Context-aware planning and recommendations

**Key Methods:**
- `get_actionable_{entities}_for_user()` - Ready-to-work entities
- `get_{domain}_dependencies_for_user()` - Prerequisite chains (Tasks supports transitive traversal via `include_transitive=True, max_depth=N`)
- `suggest_{entities}()` - Context-based recommendations

**When to use:**
- Daily planning ("what should I work on?")
- Prerequisite-aware task ordering
- Context-based suggestions

**Example:**
```python
from core.services.tasks import TasksPlanningService

planning = TasksPlanningService(backend=backend, cross_domain_query=cross_domain_query)
result = await planning.get_actionable_tasks_for_user(rich_context, limit=10)
```

---

### EventHandlerService

**Domains:** Tasks, Goals, Habits, Events, Choices, Principles + Learning Loop
**Files:** `task_event_handler_service.py`, `goal_event_handler_service.py`, `habit_event_handler_service.py`, `event_event_handler_service.py`, `choice_event_handler_service.py`, `principle_event_handler_service.py`, `user_entry/learning_loop_handler.py`

**Responsibility:** Event-driven reactive logic (fire-and-forget handlers) with insight persistence to InsightStore

All 6 Activity Domain event handlers and the Learning Loop handler accept an optional `insight_store` parameter. When provided, handlers persist `PersistedInsight` nodes to Neo4j at key decision points — making pattern analysis queryable rather than write-only logs.

**Insight Persistence by Domain:**

| Domain | InsightType | Trigger |
|--------|------------|---------|
| **Tasks** | `COMPLETION_PATTERN` | Overdue task completed |
| **Tasks** | `IMBALANCE_DETECTED` | Priority inflation >60% |
| **Tasks** | `PRINCIPLE_ALIGNMENT` | Completed task aligned with principles |
| **Goals** | `COMPLETION_PATTERN` | Goal abandoned (HIGH for near-miss) |
| **Goals** | `IMBALANCE_DETECTED` | Progress stall (delta <1%) |
| **Goals** | `COMPLETION_PATTERN` | Approaching milestone (25/50/75/100%) |
| **Events** | `IMBALANCE_DETECTED` | Chronic rescheduling (4+ in 30 days) |
| **Events** | `IMBALANCE_DETECTED` | Schedule overcommitted (13+ events/week) |
| **Habits** | `DIFFICULTY_PATTERN` | 3+ consecutive misses |
| **Habits** | `STREAK_PATTERN` | Streak milestones |
| **Choices** | `DECISION_PATTERN` | High-confidence principle-aligned decision |
| **Choices** | `PRINCIPLE_ALIGNMENT` | Complex decision without principle guidance |
| **Principles** | `PRINCIPLE_CONFLICT` | Conflict revealed between principles |
| **Learning Loop** | `LEARNING_PROGRESS` | Submission iteration 2+ for same exercise |
| **Learning Loop** | `COMPLETION_PATTERN` | Feedback turnaround anomaly (fast/slow vs EMA) |
| **Learning Loop** | `MASTERY_ACHIEVED` | Quick mastery (≤2 attempts, <48h) |
| **Learning Loop** | `LEARNING_PROGRESS` | Persistent learner (3+ attempts to mastery) |

**Key Methods (Tasks):**
- `handle_dependent_scheduling()` - TRIGGERS_ON_COMPLETION dependents → scheduled (its own TaskCompleted subscriber)
- `handle_task_completed()` - Duration calibration, overdue detection, principle alignment
- `handle_task_priority_changed()` - Categorization, cascade impact, inflation detection
- `handle_tasks_bulk_completed()` - Batch pattern classification

**Key Methods (Goals):**
- `handle_goal_achieved()` - Recommendations, duration calibration, principle alignment
- `handle_goal_abandoned()` - Abandonment classification, structured logging
- `handle_goal_progress_updated()` - Stall detection, milestone proximity, trigger logging

**Key Methods (Events):**
- `handle_event_completed()` - Attendance time-of-day tracking, goal alignment
- `handle_event_rescheduled()` - Rescheduling pattern detection (rare/occasional/chronic)
- `handle_event_created()` - Scheduling density monitoring, overcommitment warnings

**Key Methods (Choices):**
- `handle_choice_outcome_recorded()` - Outcome quality analysis, principle alignment correlation
- `handle_choice_made()` - Decision pattern tracking, confidence analysis, insight persistence

**Key Methods (Learning Loop):**
- `handle_submission_created()` - Iteration counting and classification
- `handle_report_submitted()` - Feedback turnaround EMA calibration and anomaly detection
- `handle_submission_approved()` - Mastery velocity classification

**When to use:**
- Reacting to domain events with fire-and-forget logic
- Cross-domain insight generation from event context
- Pattern detection that doesn't need to block the original operation

**See:** [INSIGHT_ACTION_TRACKING.md](../patterns/INSIGHT_ACTION_TRACKING.md)

**Example:**
```python
from core.services.tasks import TaskEventHandlerService

handler = TaskEventHandlerService(
    backend=backend, relationship_service=rels, insight_store=insight_store,
)
# Subscribed via event_bus in bootstrap — not called directly

# Learning Loop handler — wired directly (not part of a facade)
from core.services.user_entry import LearningLoopEventHandlerService

handler = LearningLoopEventHandlerService(backend=user_entry_backend, insight_store=insight_store)
# Subscribes to: UserEntryCreated, ReportSubmitted, UserEntryApproved
```

---

### LearningLoopQueryService

**Domain:** Submissions / learning-loop read-side (the `user_entry` package, post-ADR-054)
**File:** `/core/services/user_entry/learning_loop_query.py`
**Package:** `/core/services/user_entry/`

**Responsibility:** Read-only queries that traverse the four-phase learning loop graph (Exercise → UserEntry → EntryReport → RevisedExercise). Interaction nodes provide situated context for each UserEntry. Read-side peer of `LearningLoopEventHandlerService`.

**Rationale:** Isolates learning-loop reads (Interaction/Exercise/Report traversals) from generic entity search, which `UserEntryService` inherits from `BaseService`. New learning-loop reads land here.

**Key Methods:**
- `get_submissions_for_path_step(user_uid, ps_uid, per_exercise=QueryLimit.SMALL, limit=QueryLimit.COMPREHENSIVE)` - The learner's turn-ins on the PathStep's current exercises (the set the exercise pill reads), one row per turn-in with its reports, newest first: at most `per_exercise` (10) per exercise, `limit` (100) in all, each saying whether it is its exercise's newest turn-in and how many the exercise holds. Delegates to `UserEntryBackend.get_entries_for_path_step()`: one statement whose first part binds only what the learner owns (closed by `WITH DISTINCT`), so its cost is bounded by that, whatever the planner's statistics. Powers the PathStep detail page's Submissions & Feedback HTMX fragment.

**Consumers:** `ExploreOrchestrator` (for the PathStep detail page).

**Usage:**
```python
from core.services.user_entry import LearningLoopQueryService

service = LearningLoopQueryService(user_entry_backend=user_entry_backend)
result = await service.get_submissions_for_path_step(user_uid, ps_uid)
```

---

### LearningService

**Domains:** Habits, Choices, Goals
**File:** `{domain}_learning_service.py`
**Extends:** `BaseService[{Domain}Operations, {Domain}]`

**Responsibility:** Learning path integration and knowledge connections

**Key Methods:**
- `link_to_learning_path()` - Connect to LP
- `get_learning_opportunities()` - Find learning connections
- `track_knowledge_application()` - Knowledge usage

**When to use:**
- Integrating domain entities with curriculum (KU/PS/LP)
- Tracking knowledge application
- Finding learning opportunities

---

### CompletionsService

**Domains:** Habits only
**File:** `/core/services/habits/habits_completion_service.py`
**Extends:** Standalone (does NOT extend BaseService — secondary entity pattern)

**Responsibility:** Habit completion tracking and streak management

**Key Methods:**
- `record_completion()` - Log habit completion (the habit's streak is recomputed in the same call)
- `get_completions_for_habit()` - One habit's completions within a date range
- `get_completions_for_habits()` - Several habits' completions within a date range, in one read (the calendar's day read)
- `get_all_completions_for_habit()` - One habit's whole completion history
- `get_completion_stats()` - Counts and rate over a window of days
- `export_completion_history()` - Export as CSV/JSON (delegates formatting to `core/utils/completion_exporter.py`)

**When to use:**
- Recording daily habit completions
- Querying completion history
- Calculating streaks
- Exporting completion data

---

### Event Scheduling Intelligence (on HabitsIntelligenceService)

**Domains:** Habits only
**File:** `/core/services/habits/habits_intelligence_service.py` (method: `get_event_uids_for_habit`)

**Responsibility:** Read-only UserContext intelligence for habit↔event scheduling

**Key Methods:**
- `get_event_uids_for_habit()` - Get upcoming event UIDs from UserContext for a habit

**When to use:**
- Looking up which events reinforce a habit (returns UIDs, not Event objects)
- Cross-domain habit-event integration

---

### AIService (Optional)

**Domains:** All 6 Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles) + PS and LP (Curriculum)
**File:** `{domain}_ai_service.py`
**Extends:** `BaseAIService`

**Responsibility:** LLM-powered features (embeddings, semantic search, generation)

**Key Methods:**
- `generate_embeddings()` - Create vector embeddings
- `semantic_search()` - Vector similarity search
- `suggest_knowledge_connections()` - AI-powered suggestions

**PS-specific methods (PsAIService):**
- `suggest_step_applications(ps_uid)` — LLM categorized by task/habit/goal/real-world. Returns `StepApplicationsResult`.
- `suggest_learning_sequence(ps_uid, max_suggestions=5)` — prerequisite/next-step recommendations. Returns `StepLearningSequenceResult`.
- `search_by_semantic_query(query_text, limit, min_score)` — PathSteps nearest to the query in the vector index (drafts withheld), read back in score order; no keyword fallback.
- `explain_step(ps_uid, target_level)` — 6 target levels: beginner/intermediate/advanced/standard/brief/detailed.
- `suggest_practice_activities(ps_uid)` — JSON-based practice suggestions.
- TypedDicts: `StepApplicationsResult`, `StepLearningSequenceResult` (`core/ports/query_types.py`)

**When to use:**
- Semantic search features
- AI-powered recommendations
- Content generation

**Important:** Optional service - app works without AI features (`INTELLIGENCE_TIER=core` sets `.ai` to `None` on all facades)

---

## By Responsibility

Quick lookup table for finding the right sub-service:

| Responsibility | Sub-Service | Domains |
|----------------|-------------|---------|
| **CRUD operations** | CoreService | All (6) |
| **Search/filtering** | SearchService | All (6) |
| **Graph analytics** | IntelligenceService | All (6) |
| **Cross-domain relationships** | RelationshipsService | All (6) |
| **Completion tracking** | ProgressService | Tasks, Habits, Goals |
| **Scheduling** | SchedulingService | Tasks, Habits, Goals, Events |
| **Context-aware planning** | PlanningService | Tasks, Habits |
| **Learning integration** | LearningService | Habits, Choices, Goals, Events |
| **Cross-domain reads (multi-label Cypher)** | `CrossDomainQueryService` | All Activity Domains — 9 single-Cypher methods, `QueryExecutor` only, frozen typed dataclass returns (`core/services/cross_domain/`) |
| **Habit-specific completions** | CompletionsService | Habits only |
| **Habit-event integration** | EventIntegrationService | Habits only |
| **Event-driven handlers** | EventHandlerService | Tasks, Goals, Habits, Events, Choices, Principles |
| **AI/LLM features** | AIService | All 6 Activity Domains + PS, LP (optional — FULL tier) |
| **LLM routing** | UnifiedLLMCaller | Journals, Reports (routes gpt*/claude* models) |
| **Instruction resolution** | InstructionResolver | Journals, Batch (custom > exercise > mode > default) |
| **Batch audio transcription** | BatchTranscriptionService | Journals batch (Tier 1: audio → txt) |
| **Batch LLM processing** | BatchProcessingService | Journals batch (Tier 2: txt → md) |

---

## Access Patterns

### Pattern 1: Via Facade (Recommended for Production)

**Use the facade** for production code - it provides auto-generated delegation methods:

```python
from core.services.tasks_service import TasksService

# TasksService auto-delegates to sub-services
tasks = TasksService(backend=backend, ...)
result = await tasks.create_task(request, user_uid)  # Delegates to core.create_task()
```

**When to use:**
- Production routes
- Application code
- Any code that needs multiple sub-services

**Benefits:**
- Clean API (50+ methods at facade level)
- Explicit delegation methods — MyPy-native, no parallel protocol file
- Single import point

---

### Pattern 2: Direct Sub-Service Import (Testing/Composition)

**Import sub-services directly** for testing or custom composition:

```python
from core.services.tasks import TasksCoreService, TasksSearchService

# Direct instantiation for testing
core = TasksCoreService(backend=mock_backend)
result = await core.create_task(request, user_uid)
```

**When to use:**
- Unit tests (mock individual sub-services)
- Custom service composition
- Fine-grained control

**Benefits:**
- Easier mocking in tests
- Explicit dependencies
- Fine-grained control

---

### Pattern 3: Factory Pattern (Internal Use)

**Use factory** inside facade `__init__` to create common sub-services:

```python
from core.services.activity_domain_config import create_common_sub_services

common = create_common_sub_services(
    domain="tasks",
    backend=backend,
    graph_intel=graph_intel,
    activity_knowledge_intelligence=activity_knowledge_intelligence,  # required
    event_bus=event_bus,
    insight_store=insight_store,                                      # optional
)

self.core = common.core
self.search = common.search
self.relationships = common.relationships
self.event_handler = common.event_handler              # built for all 6 domains
self.learning = common.learning                        # built for all 6 domains (TasksLearningService here)
self.knowledge_intelligence = common.knowledge_intelligence  # the passed-in singleton
# Tasks' config names no intelligence_class: the facade builds TasksIntelligenceService itself
```

`core`, `search`, `relationships`, `event_handler` and `learning` are always built.
`intelligence` is built only for a domain whose config names an `intelligence_class` (Principles);
`knowledge_intelligence` is the shared instance the facade passes in — its constructor requires one.

**When to use:**
- Implementing new facade services
- Reducing boilerplate in `__init__`

**Benefits:**
- Eliminates ~80 lines of repetitive init code
- Consistent sub-service creation
- Centralized configuration in `ACTIVITY_DOMAIN_CONFIGS` registry

---

## Sub-Service Count by Domain

| Domain | Sub-services | Facade Mixins | Common (factory) | Domain-Specific |
|--------|-------------|---------------|-----------------|-----------------|
| Tasks | 10 | 1 | 7 (core, search, rels, intel, event_handler, learning, knowledge_intelligence) | progress, scheduling, planning |
| Goals | 10 | 1 | 7 | progress, scheduling, planning |
| Habits | 12 | 4 | 7 | progress, scheduling, planning, completions, patterns |
| Events | 10 | 2 | 7 | progress, scheduling, habits |
| Choices | 7 | 1 | 7 | — |
| Principles | 9 | 3 | 7 | alignment, planning |

**Facade Mixins:** Tasks (1: `_OrchestrationMixin`), Goals (1: `_OrchestrationMixin`), Habits (4: `_AdherenceReadsMixin`, `_CompletionMixin`, `_EnrichmentMixin`, `_OrchestrationMixin`), Events (2: `_OrchestrationMixin`, `_SchedulingMixin`), Choices (1: `_OptionManagementMixin`), Principles (3: `_EmbodimentMixin`, `_GravityMixin`, `_EnrichmentMixin`). `_RelationshipMixin` was inlined back into Goals, Tasks, and Choices — it was a thin single-consumer delegation slice. Graph link methods now live directly on the facade.

**Common (all 6 domains, uniform):** core, search, relationships, intelligence, event_handler, learning, knowledge_intelligence — always the same seven slots; `create_common_sub_services()` fills `search`, `relationships`, `event_handler` and `learning` for every domain, `core` for all but Tasks, and `intelligence` for Principles alone (the others build theirs in the facade — `SERVICE_CONSOLIDATION_PATTERNS.md` § Foundational). The shared shape is the contract for interconnectivity (see `.claude/skills/activity-domains/SKILL.md` § "Harmony Without Over-Generalization").

Habits has one event service: `HabitEventHandlerService` (reactive fire-and-forget, auto-wired by
factory as `self.event_handler`). The UserContext lookup of a habit's upcoming events lives on
`HabitsIntelligenceService` as `get_event_uids_for_habit()`; scheduling events from a habit's
recurrence is `HabitEventScheduler.schedule_events_for_habit()`.

**Most Complex:** Habits (12 sub-services + the optional `ai` slot + 4 facade mixins)
**Simplest:** Choices (7 sub-services + the optional `ai` slot + 1 facade mixin)

---

## Decision Tree: Which Sub-Service Should I Use?

```
What do you want to do?
│
├─ Create/Read/Update/Delete an entity?
│  └─ Use: CoreService
│
├─ Search or filter entities?
│  └─ Use: SearchService
│
├─ Analyze performance or get insights?
│  └─ Use: IntelligenceService
│
├─ Create/query cross-domain relationships?
│  └─ Use: RelationshipsService (UnifiedRelationshipService)
│
├─ Complete an entity or track progress?
│  └─ Use: ProgressService
│
├─ Schedule for future date or optimize timing?
│  └─ Use: SchedulingService
│
├─ Get context-aware recommendations?
│  └─ Use: PlanningService
│
├─ Integrate with learning path (KU/PS/LP)?
│  └─ Use: LearningService
│
├─ [Habits only] Track completions and streaks?
│  └─ Use: CompletionsService
│
├─ [Habits only] Sync with Events domain?
│  └─ Use: EventIntegrationService
│
├─ [Habits only] Award achievement badges (streak + aggregate)?
│  └─ Use: EventHandlerService (streak via HabitStreakMilestone, aggregate via HabitCompleted)
│
├─ [Goals only] React to goal events (achievements, abandonment)?
│  └─ Use: EventHandlerService
│
├─ [Choices only] React to choice events (outcomes, decisions)?
│  └─ Use: EventHandlerService
│
└─ [Optional] Use AI/LLM features?
   └─ Use: AIService
```

---

## Common Patterns

### Pattern: Complete an Entity

```python
# The one completion door is the status chokepoint (ADR-087); what a completion
# cascades into runs as TaskCompleted subscribers.
result = await tasks.update_task(task_uid, TaskUpdateIntent(status="completed", actual_minutes=30))
```

**Cascade:**
1. Update Task status to COMPLETED
2. Update UserContext statistics
3. Check and unblock dependent tasks
4. Publish TaskCompleted event

---

### Pattern: Context-Aware Creation

```python
# TasksSchedulingService
result = await tasks.scheduling.create_task_with_context(
    request,
    user_context,
)
```

**Context-aware features:**
1. Prerequisite checking
2. Learning path integration
3. Capacity management
4. Optimal scheduling

---

### Pattern: Graph Analytics

```python
# TasksIntelligenceService — the analytics read is the user's own tasks
analytics_result = await tasks.intelligence.get_performance_analytics(user_uid, period_days=30)
```

**Pure Cypher analytics:**
- No AI/LLM dependencies
- Graph traversal for cross-domain insights
- Performance metrics
- Pattern detection

---

## See Also

- [BaseService Method Index](BASESERVICE_METHOD_INDEX.md) - Complete method listing
- [Service Topology](../architecture/SERVICE_TOPOLOGY.md) - Architecture diagrams
- [Quick Start Guide](../guides/BASESERVICE_QUICK_START.md) - New developer onboarding
- [BaseService Implementation](/core/services/base_service.py) - Source code
- [Example Facade Service](/core/services/tasks_service.py) - Explicit delegation pattern
- [Activity Domain Config](/core/services/activity_domain_config.py) - Factory pattern
