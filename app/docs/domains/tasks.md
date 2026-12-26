---
title: Tasks Domain
created: 2025-12-04
updated: 2026-12-26
status: current
category: domains
tags:
- tasks
- activity-domain
- domain
related_skills:
- activity-domains
---

# Tasks Domain

**Type:** Activity Domain (1 of 6)
**UID Prefix:** `task:`
**Entity Label:** `Task`
**Config:** `TASKS_CONFIG` (from `core.models.relationship_registry`)

## Purpose

**Skill:** [@activity-domains](../../.claude/skills/activity-domains/SKILL.md)

Tasks represent work items with dependencies, deadlines, and knowledge requirements. They are the primary unit of execution in SKUEL.

## Key Files

| Component | Location |
|-----------|----------|
| Model | `/core/models/task/task.py` |
| Request Models | `/core/models/task/task_request.py` |
| Relationships | `/core/services/tasks/task_relationships.py` |
| Core Service | `/core/services/tasks/tasks_core_service.py` |
| Search Service | `/core/services/tasks/tasks_search_service.py` |
| Progress Service | `/core/services/tasks/tasks_progress_service.py` |
| Scheduling Service | `/core/services/tasks/tasks_scheduling_service.py` |
| Intelligence Service | `/core/services/tasks/tasks_intelligence_service.py` (4 mixins, incl. `_dual_track_mixin.py` for ADR-030 productivity) |
| Event Handler Service | `/core/services/tasks/task_event_handler_service.py` |
| Facade | `/core/services/tasks_service.py` |
| Config | `TASKS_CONFIG` in `/core/models/relationship_registry.py` |
| Events | `/core/events/task_events.py` |
| UI Routes | `/adapters/inbound/tasks_ui.py` |
| View Components | `/ui/activities/tasks_views.py` |

## Domain Enums

| Enum | Import | Values | YAML Field |
|------|--------|--------|------------|
| `Priority` | `core.models.enums` | LOW, MEDIUM, HIGH | `priority` |
| `EntityStatus` | `core.models.enums` | DRAFT, SCHEDULED, ACTIVE, PAUSED, BLOCKED, COMPLETED, CANCELLED, POSTPONED, FAILED | `status` |
| `RecurrencePattern` | `core.models.enums` | DAILY, WEEKLY, MONTHLY, etc. (10 values) | `recurrence_pattern` |
| `EnergyLevel` | `core.models.enums` | LOW, MEDIUM, HIGH, VARIABLE | — (scheduling) |

**See:** [Enum Architecture](../architecture/ENUM_ARCHITECTURE.md)

## Facade Pattern (February 2026)

`TasksService` uses explicit `async def` delegation methods:

```python
class TasksService(BaseService[TasksOperations, Task]):
    core: TasksCoreService
    search: TasksSearchService
    progress: TasksProgressService
    scheduling: TasksSchedulingService
    relationships: UnifiedRelationshipService
    intelligence: TasksIntelligenceService  # incl. _DualTrackMixin — assess_productivity_dual_track (ADR-030)
    knowledge_intelligence: KnowledgeIntelligenceOperations  # the shared ActivityKnowledgeIntelligenceService
    event_handler: TaskEventHandlerService
    ai: TasksAIService | None  # FULL tier only

    # Explicit delegation — MyPy-native, no mixin needed
    async def get_task(self, *args: Any, **kwargs: Any) -> Any:
        return await self.core.get_task(*args, **kwargs)

    async def analyze_task_learning_metrics(self, *args: Any, **kwargs: Any) -> Any:
        return await self.intelligence.analyze_task_learning_metrics(*args, **kwargs)
```

**Note (January 2026)**: TasksAnalyticsService removed. KU analytics methods are now direct in TasksService. **Note (March 2026)**: `TasksProductivityService` was shelved 2026-03-28; dual-track productivity assessment (`assess_productivity_dual_track`, ADR-030) lives in `tasks/_dual_track_mixin.py`, mixed into `TasksIntelligenceService` and wired to `GET /self-checkin` in #259. Domain-agnostic knowledge intelligence (suggestions, prerequisites, learning opportunities) extracted to `ActivityKnowledgeIntelligenceService` (`core/services/knowledge/`) — shared across all 6 activity domains. **Note (April 2026)**: `TasksLearningMetricsService` retired — its two methods (`analyze_task_learning_metrics`, `generate_task_knowledge_insights`) folded back into `TasksIntelligenceService` via `_productivity_mixin`, where they sit alongside sibling analytics. The name created false parity with peer domains' `*LearningService` (which handle learning-path integration); removing it restores a consistent sub-service taxonomy across all 6 Activity Domains.

## Event Handler — Insight Persistence (March 2026)

`TaskEventHandlerService` handles fire-and-forget reactive logic and persists structured insights to `InsightStore`:

| Handler | Trigger | InsightType | Impact |
|---------|---------|------------|--------|
| `handle_task_completed` | `event.was_overdue` | `COMPLETION_PATTERN` | MEDIUM |
| `handle_task_priority_changed` | `inflation_ratio > 0.6` | `IMBALANCE_DETECTED` | HIGH |
| `handle_task_completed` | Principle alignment found | `PRINCIPLE_ALIGNMENT` | LOW |

Also handles: duration calibration (EMA on User node), cascade impact analysis and batch pattern classification. A completion generates no Ku: curriculum is authored in the content vault (ADR-091 S8).

**Constructor note:** `TasksService` takes its `event_handler` from the `create_common_sub_services()` factory, like the other five domains; only `core` and `intelligence` are built in the facade.

## Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `uid` | `str` | Unique identifier (indexed) |
| `user_uid` | `str` | Owner user (indexed) |
| `title` | `str` | Task title |
| `description` | `str?` | Optional description |
| `due_date` | `date?` | When task is due (indexed). **Creation rule:** a task created with neither `due_date` nor `scheduled_date` is due the day it is created — `Task.with_creation_due_date()` fills this from `created_at` (or an earlier `completion_date`, for a historical `✅` line), applied on the entity by `TasksCoreService._create_with_links` (both service doors) and the template spawn (`TASK_SPEC.creation_rule`), and on the node by the vault door's post-persist pass (`IngestionWriteBackend.apply_task_creation_due_dates`, over every task the batch persisted — a re-sync that drops the last date line has the day restored). The day lens and calendar place a task by these two fields, so an undated task would render on no day; the update rule (below) keeps it that way. `scripts/backfill_task_creation_due_dates.py` applies the same expression to whatever the graph already holds |
| `scheduled_date` | `date?` | When task is scheduled (indexed). A work date without a deadline is a date — the creation rule leaves it alone (quick-add creates this shape) |
| `completion_date` | `date?` | When task was completed |
| `duration_minutes` | `int` | Estimated duration (default: 30) |
| `actual_minutes` | `int?` | Actual time spent |
| `status` | `EntityStatus` | Draft, Active, Completed, etc. (indexed) |
| `priority` | `Priority` | Low, Medium, High, Urgent (indexed) |
| `project` | `str?` | Project grouping |
| `tags` | `tuple[str, ...]` | Tags for categorization |
| `parent_uid` | `str?` | Parent task UID. NOT a node property — a create-only edge input (`FieldStorage.CREATE_INPUT`): the mapper leaves it out and `TasksCoreService.create` writes `(parent)-[:HAS_SUBTASK]->(task)` from it, for both create doors |
| `contributes_to_goal_uids` | `tuple[str, ...]` | Create-only input: the goals this task contributes to. Never a node property (`FieldStorage.CREATE_INPUT`) — the create primitive (`TasksCoreService._write_link_edges`) writes one `(task)-[:CONTRIBUTES_TO_GOAL]->(goal)` edge per uid, each admitted like every other link (goal must exist, be the caller's, be a Goal). The edges are the one record; the update request's `contributes_to_goal_uids` replaces the set (`[]` clears it, absent leaves it), and the vault authors it as `connections.contributes_to_goal` |
| `contributes_to_goal_uid` | `str?` | Derived at read, never persisted: one of the task's goals (an active one preferred), projected by `enrich_with_goal_links` for the in-memory scorers |
| `recurrence_pattern` | `RecurrencePattern?` | Daily, Weekly, etc. |

## Relationships

### Outgoing (Task → Other)

| Key | Relationship | Target | Description |
|-----|--------------|--------|-------------|
| `knowledge` | `APPLIES_KNOWLEDGE` | Ku | Knowledge applied in this task: the owner's links, and the ones Ku grounding inferred (`inferred: true`, see below) |
| `prerequisite_knowledge` | `REQUIRES_KNOWLEDGE` | Ku | Knowledge required before starting: the task's knowledge prerequisites, each met when the learner has mastered it. The daily plan offers a task at `PrerequisiteReadiness.SHARE_MET_WHEN_READY` of its prerequisites met (these and the tasks it `DEPENDS_ON`); applied knowledge never withholds it. Written by task create and update (`prerequisite_knowledge_uids`, a published Ku the owner can open) and by the goal → tasks door; no page field, vault key or DSL tag writes it |
| `principles` | `ALIGNED_WITH_PRINCIPLE` | Principle | Principles this task is aligned with. Task create's `aligned_principle_uids` writes one edge per uid; the update request's `aligned_principle_uids` replaces the set (`[]` clears it, absent leaves it), each new edge admitted as at create (the principle must exist, be owned by the task's owner or by nobody, and be a Principle). Never a node property (it names no `Task` field, so the mapper's writers refuse it); the principle reads the edge as `aligned_tasks` |
| `enables` | `ENABLES_TASK` | Task | Tasks this enables |
| `triggers` | `TRIGGERS_ON_COMPLETION` | Task | Tasks triggered when complete |
| `unlocks_knowledge` | `UNLOCKS_KNOWLEDGE` | Ku | Knowledge unlocked by completion |
| `contributes_to_goal` | `CONTRIBUTES_TO_GOAL` | Goal | Goals this task contributes to — any number, each counting the task toward its progress (YAML: `connections.contributes_to_goal`) |

**`TRIGGERS_ON_COMPLETION` schedules, it never reopens.** The dependent-scheduling
subscriber (`TaskEventHandlerService.handle_dependent_scheduling`, its own `TaskCompleted`
handler with its own exception boundary) moves a dependent to `scheduled` only when that
dependent is not already in a terminal state (`EntityStatus.terminal_values()`). Reopening a
completed dependent through this path would strip its status while leaving `completion_date`
set, breaking the invariant that the stamp is non-null exactly when the task is completed.
Since ADR-087 the check is a condition the *write* evaluates
(`StatusWriteGuard(refuse_if_prior_in=TERMINAL)`), not a status read beforehand — a
dependent being completed concurrently is exactly what a read-then-write gate misses.

**What the doors do with a caller-supplied `completion_date`.** Both `TaskCreateRequest`
and `TaskUpdateRequest` refuse a date in the future — a task cannot have been completed
on a day that has not arrived, and such a stamp would sit atop every completion-ordered
read and inside every trailing window until its date arrived. Back-dating is untouched:
carrying a historical `✅` date is what the field is for. On update, naming a
non-completed status **clears** the stamp rather than refusing the patch, because the
stamp is null by definition once the task is not completed — the edit form renders
`completion_date` as "Completed on" and prefills it, so a reopen from the status control
would otherwise submit a stale date the user never touched. A patch naming no status resolves
against the prior, so it is judged by the WRITE: the stamp demands a completed prior and
anything else is refused with a message naming the status the write saw
(`docs/roadmap/done/stranded-completion-stamp.md`).

### Inferred knowledge (Ku grounding)

Once the FULL tier's embedding worker has stored a batch of vectors it announces each
(`EmbeddingStored`), and for a task `TaskGroundingService` grounds every pending task of its owner:
it matches each stored vector against the Ku vector index (threshold 0.72, the LLM judge in FULL)
and writes `(task)-[:APPLIES_KNOWLEDGE {inferred: true, confidence, grounded_at}]->(ku)` to each
published Ku it engages — the pass `EntryGroundingService` runs for entries
(`KnowledgeGroundingService`). Each new edge publishes `KnowledgeAppliedInTask`. A task whose pass
failed (the judge, or a write) stays un-stamped, so the owner's next stored task vector retries it.
A cancelled task never grounds. Unchanged text never re-grounds (the worker announces no new vector,
and the pass is hash-stamped); an edit that changes the embedded text does.

- **Removal:** `POST /api/tasks/grounding/remove?uid=&ku_uid=` removes an inferred edge and records
  the Ku in `grounding_rejected_ku_uids`, so no pass re-infers it; the owner's link, or a link
  already removed, answers 404.
- **On the page:** the task's detail page (`TaskConnectionsSection`) marks each inferred link under
  "Knowledge this task applies" with its confidence and a ×. The × posts the removal over HTMX, and
  the door answers with the Connections section read again. A refusal swaps nothing and shows as a
  toast. The list card, the day view and the other five Activity pages show an inferred link as any
  other.
- **The owner's links:** an update whose `applies_knowledge_uids` names an inferred Ku makes the
  link the owner's (the stamp is removed); the update's replace leaves inferred edges in place. A Ku
  the update newly links publishes `KnowledgeAppliedInTask` (bulk for 2+); a Ku already linked, or
  an inferred one it promotes, publishes nothing — the guarded write reports which edges it created.
  The link door (`link_task_to_knowledge`, which goal task generation uses for a generated task's
  subject Ku) and a vault sync of a task file's `connections.applies_knowledge` credit the same
  way: each link their write created, once; a re-sync of an unchanged file credits nothing.
- **CORE:** nothing announces a vector, so a task carries only the knowledge its owner links.
- **Backfill:** `scripts/ground_knowledge.py --source tasks` (dry-run default). Its `--threshold`
  is refused below `KnowledgeLinkConfidence.FLOOR` (0.7), the confidence the rich user context
  reads links at.

### Incoming (Other → Task)

| Key | Relationship | Source | Description |
|-----|--------------|--------|-------------|
| `subtasks` | `HAS_CHILD` | Task | Child tasks |
| `prerequisite_tasks` | `DEPENDS_ON` | Task | Tasks that must complete first |

The user's focus is an edge into the task from its owner, `(User)-[:FOCUSES_ON]->(Task)`, in no
relationship config and no key of this table: see [Focus](#focus).

### Bidirectional

- `DEPENDS_ON` - Task dependencies (both directions)

## Cross-Domain Mappings

| Field | Target Label | Relationships |
|-------|--------------|---------------|
| `prerequisites` | Task | `DEPENDS_ON` |
| `dependents` | Task | `DEPENDS_ON` |
| `required_knowledge` | Ku | `REQUIRES_KNOWLEDGE` |
| `applied_knowledge` | Ku | `APPLIES_KNOWLEDGE` |
| `contributing_goals` | Goal | `CONTRIBUTES_TO_GOAL` |

## Query Intent

**Default:** `QueryIntent.PREREQUISITE`

| Context | Intent |
|---------|--------|
| `context` | `PREREQUISITE` |
| `dependencies` | `PREREQUISITE` |
| `impact` | `HIERARCHICAL` |
| `practice` | `PRACTICE` |

## MEGA-QUERY Sections

The MEGA-QUERY in `/adapters/persistence/neo4j/user_context_queries.py` fetches:

- `active_task_uids` - Active task UIDs
- `completed_task_uids` - Completed task UIDs
- `overdue_task_uids` - Overdue task UIDs
- `today_task_uids` - Tasks due today, by due date alone (a completed or cancelled task included)
- `this_week_task_uids` - Tasks due from Monday to Sunday of the user's week, by due date alone
- `task_priorities` - Each open task's priority as a number, read off the rich task rows (rich build)
- `entities_rich["tasks"]` - Full task data with graph context

## Usage Examples

```python
from core.models.relationship_registry import TASKS_CONFIG
from core.services.relationships import UnifiedRelationshipService

# Create relationship service
tasks_rel = UnifiedRelationshipService(backend, graph_intel, TASKS_CONFIG)

# Get related knowledge
knowledge_uids = await tasks_rel.get_related_uids("knowledge", "task.123")

# Get task with full context
task, context = await tasks_rel.get_entity_with_context("task.123", depth=2)
```

## Search Methods

**Service:** `TasksSearchService` (`/core/services/tasks/tasks_search_service.py`)

Its methods with their real signatures, its search fields, and which of its methods are staged: [Search Service Methods § TasksSearchService](../reference/SEARCH_SERVICE_METHODS.md#taskssearchservice). That catalog is generated from the class, so it lists only what the class has.

## Intelligence Service

`TasksIntelligenceService` provides task-specific behavioral and performance intelligence:

| Method | Description |
|--------|-------------|
| `get_with_context(uid)` | Task with full graph neighborhood |
| `get_behavioral_insights(user_uid)` | Task completion patterns analysis |
| `get_performance_analytics(user_uid)` | Completion rates, trends, duration calibration |
| `get_domain_insights(uid)` | Readiness (knowledge prerequisites) + path-aware cross-domain block |

**Shared knowledge intelligence** (suggestions, prerequisites, learning opportunities) provided by `ActivityKnowledgeIntelligenceService` (`core/services/knowledge/`) — serves all 6 activity domains.

**See:** [Intelligence Services Index](../intelligence/INTELLIGENCE_SERVICES_INDEX.md)

## Events/Publishing

The Tasks domain publishes domain events for cross-service communication:

| Event | Trigger | Data |
|-------|---------|------|
| `TaskCreated` | Task created | `task_uid`, `user_uid`, `title`, `priority`, `domain` |
| `TaskCompleted` | Task moved INTO completed | `task_uid`, `user_uid`, `completion_time_seconds`, `was_overdue` |
| `TaskReopened` | Task moved back OUT of completed | `task_uid`, `user_uid` |
| `TaskUpdated` | Task modified | `task_uid`, `user_uid`, `updated_fields` |
| `TaskDeleted` | Task removed | `task_uid`, `user_uid`, `reason` |
| `TaskPriorityChanged` | Priority changed | `task_uid`, `user_uid`, `old_priority`, `new_priority` |
| `TasksBulkCompleted` | Batch completion | `task_uids` (rows actually written), `user_uid`, `count` |

**Event handling:** Other services subscribe to these events (e.g., UserContext invalidation, PS engagement auto-complete). Goal progress subscribes to none of them: every door that changes a task's goal contributions — a status move between the tally's classes, a goal link or unlink, a create with goals, a delete — also publishes `GoalContributionsChanged`.

**One completion door, and every publish is transition-gated.** `update_task` (the
ADR-087 status chokepoint behind `POST /api/tasks/{uid}/status` and Today's complete) is
THE completion door: the stamp, the `TaskCompleted` publish and everything a completion
cascades into — dependent scheduling, calibration, analytics, context invalidation — run as
that door's subscribers. Goal progress runs from the same write, through the
`GoalContributionsChanged` the door publishes when the task's class in the goal tally moves. The other publishers of `TaskCompleted` are
the per-row fan-out from `complete_tasks_bulk`, the create door for a task born `completed`
(`TasksCoreService._publish_born_completed` — a DSL `- [x]` line or an API create carrying
the status), and the vault door's post-persist announcement
(`UnifiedIngestionService._apply_status_transitions`). All of them publish exactly when the
write moved the task INTO completed and stay silent otherwise — the status chokepoint, the
bulk fan-out and the vault door read the prior under the node's write-lock (which is what
makes a `--force` re-ingest of already-completed files silent), and the create door has no
prior status at all. Re-posting `completed` on a completed task is an ordinary update (the
patch lands and `TaskUpdated` is published) but not a transition, so no `TaskCompleted`
and no fresh stamp follow — which is why no subscriber carries a repeat gate.
**`TasksBulkCompleted` is published alongside the per-row events, not instead of them** — it
carries the shape of the *batch* (size, time of day) for pattern classification. A consumer
that merely counts completions must read the per-row `TaskCompleted`, or it double-counts a
bulk call.


**Productivity figures are derived at read, not stored.** `GET /api/analytics/productivity` reads
the user's tasks currently in `completed` on one traversal: the total, the velocity window inside
it, and the first and last completion day (the earliest and latest `completion_date`). The window
is a subset of the total by construction, and a completed task deleted or reopened leaves every
figure — which a tally maintained from completion events cannot do. No analytics node exists.

**`TaskReopened` is the mirror**, published on a transition OUT of completed by both doors that
can make one: `update_task` (Today's Undo posts the prior status through that chokepoint) and the
vault ingest door — each from the prior status its own write returned (ADR-087). Its subscriber
is context invalidation (the vault door publishes no `TaskUpdated`). Productivity does not
subscribe — its derived figures follow on their own. Goal progress does not subscribe either: a status
write that moves a task between the goal tally's classes (done, not done, out) publishes
`GoalContributionsChanged`, the tally's one trigger, which lowers progress and un-achieves a goal
that falls below 100% (`docs/domains/goals.md` § The contribution tally).

✅ **RESOLVED 2026-08-24.** Reopening in SKUEL now un-checks the Obsidian line and strips the
`✅ date` — checkbox authority runs both directions outbound (ADR-070 Resolved Design Question 2,
amended). ⚠ The trigger is **not** this event: it is the outbound sync pass's STATE predicate
("not completed AND the line is still marked done"), because a reopen is only knowable after the
guarded write returns the prior, so it is a one-shot fact with no retry. Do not make this event
the vault write-back's trigger. Case file (resolved): `docs/roadmap/done/reopen-vault-surface.md` § "`TaskReopened` Has
Zero Subscribers, and a Reopen Has No Vault Surface".

**Neither a reopen nor a repeat complete is a completion moment.** Both leave
`first_completion_at` / `last_completion_at` untouched: those stamps record when the user first
completed something and when they most recently did, and neither a reopen nor a re-post of
`completed` on an already-completed task is either.

**`completion_velocity` is a rate over a fixed trailing window** — tasks whose
`completion_date` falls inside the last `CompletionVelocityWindow.DAYS` calendar days, divided
by that window in weeks. It does not read the two stamps at all. It formerly divided the
lifetime count by the first→last span, a denominator that could only grow (so the metric could
only decay) and that collapsed to zero for a user with a single completion. A user with no
completions in the window reports `0.0`; the cumulative figures beside it are unaffected.

## Update Validation

Tasks carries **two** update business rules (`TasksCoreService._validate_update`):

1. The priority of an **overdue** task cannot be lowered. Raising it, or lowering it on a
   task that is not overdue, is ordinary re-planning. "Overdue" is `Task.is_overdue()` — past
   `due_date` and not in a terminal status (completed, cancelled, failed): a task that is no
   longer to be done is not late.
2. **A task keeps a day** (ruled 2026-09-14): an update may not leave the task with neither
   `due_date` nor `scheduled_date` — the day lens and calendar place a task by exactly those
   two fields. Clearing one while the other stands, or clearing one while setting the other
   in the same update, is allowed; clearing the last one is refused with a 400 (the edit form
   comes back under the banner, swapped in where it was).

`update_task` invokes the hook **explicitly**, the way `HabitsCoreService.update_habit` does,
behind an advisory pre-read gated on the only shapes that can fail it — a priority change, or
a date **clear** (setting a date can never leave a task undated, so a move or a reschedule
reads nothing). The facade overrides `update` / `update_for_user` and routes both to
`update_task`, so the inherited CRUD hook never fires for Tasks — which is why rule 1 was dead
code until 2026-08-23 (cascade-idempotency arc, correction #14). The pre-read is advisory the
way rule 1's is: the guard speaks prior-*status* only (ADR-087), so two concurrent partial
updates each clearing a different date could both pass; the backfill script is the remedy.

**Terminal ≠ frozen.** A second rule refusing *every* change to a
completed/cancelled/archived task was declared here and never had a caller; it was deleted
rather than wired. Wiring it would have refused the status re-post that reopens a task, and
resurrected for Tasks the achievement immutability deliberately removed for Goals (#1124).
The one terminal-state gate Tasks has is the dependent scheduler's write condition
(`TaskEventHandlerService._schedule_dependent`), which declines to *reopen* a finished
dependent — evaluated inside the write (ADR-087).

## Focus

A learner marks one task as their focus and one goal as their primary goal. Each is one edge from
the user, `(User)-[:FOCUSES_ON {set_at}]->(Task)` and `->(Goal)`: at most one to a task and one to
a goal, the kind told by the far end's label in every statement that writes or reads it. `set_at`
is the instant the edge was created (aware UTC); nothing reads it.

**The write keeps it to one.** `UserBackend.move_focus` is the only statement that merges the
type. It takes the user's write lock first, then matches the task the user owns and takes its
lock too, deletes the user's edge to any other task and merges the edge to this one, so two
moves at once leave one edge and the status the move reads is the status it writes by. The
user's lock comes first: the task's lock is what a delete and a vault sync's upsert of the task
take, and a statement that takes it before the user's deadlocks with them. A statement the server ends for a deadlock is sent again by the driver; a task deleted
while the move waits is answered as not found. No generic relationship writer can be handed the
type: the batch builder and the properties writer refuse it by `RelationshipName.is_one_per_user_and_kind`,
no relationship config names it, and the statements behind the link doors and a vault file's link
fields bind no user (`tests/integration/test_focus_edge_has_one_writer.py`).

**The read decides what the focus is.** `UserContext.current_task_focus` is the edge's task while
the context lists it among `active_task_uids` (draft, scheduled, active, blocked);
`primary_goal_focus` is the edge's goal while it is among `active_goal_uids` (active). Nothing
removes the edge when a task is completed, cancelled, paused or postponed: it reads as no focus,
whichever write finished the task (the page's status control, a vault line, a vault file, a
cascade), and reads as the focus again if the task is reopened, unless the focus has moved in
between. The doors admit the same statuses, from the same definition (`FOCUS_KINDS` in
`adapters/persistence/neo4j/user_context_queries.py`): a task or goal outside them is refused
with 422 and nothing is written. Both builds read the edges as one key, `focus_uids`, on the
user's row of a statement they already run.

**The doors** (`adapters/inbound/focus_routes.py`; the same three under `/goals`):

| Route | Method | Description |
|-------|--------|-------------|
| `/api/tasks/{uid}/focus` | POST | This task is the focus, in place of any other. 404 for a task that is not the caller's own, 422 for one that is not open |
| `/api/tasks/{uid}/focus/clear` | POST | This task is the focus no longer. Clears only an edge to this task (a stale page never clears a focus that has moved) and may be pressed twice |
| `/tasks/{uid}/focus` | GET | The detail page's focus section, loaded over HTMX; owner-verified, writes nothing |

`UserService.set_focus` / `clear_focus` own the write and drop the user's cached context at once,
so the Insights header (`GET /api/personal-header`) names the new focus on its next load. Each
write answers the state it left, read in its own statement under the lock; no read follows it.
An HTMX caller is answered with the section; any other caller with the state as JSON. The
section's GET answers 404 for a task that is not the caller's own and a failed read by its own
status.

**The page.** `FocusSection` (`ui/activities/focus_section.py`) sits under the badges of the task
page and the goal page: "Make this my focus", or "This is your focus" with "Clear focus"; when
another task is the focus, a muted "Your focus now:" line links to it. A paused or postponed task
says only an open task can be the focus; a finished one shows no section.

**Readers.** The Insights header's focus line, the dashboard and analysis doors
(`/api/context/dashboard`, `/api/context/analysis`), the daily plan's rationale (it says the
tasks are aligned with the primary goal only when a planned task contributes to it), the
schedule-aware recommendations' goal line, and the relevance score of a contextual entity (+0.2
for one that serves the primary goal).

## UI Routes

Tasks has an active read-focused UI at `/tasks` with HTMX status toggle, priority/status filtering, and knowledge connections.

| Route | Method | Description |
|-------|--------|-------------|
| `/tasks` | GET | Read-focused task list with filtering |
| `/tasks/list-fragment` | GET | HTMX filtered list fragment |
| `/tasks/detail` | GET | Task detail page |
| `/tasks/create` | GET/POST | Create task form |
| `/tasks/edit` | GET/POST | Edit task form |
| `/tasks/subtasks` | GET | HTMX fragment: sub-task list for a parent task |
| `/tasks/subtasks/add` | POST | Create a sub-task inline; returns refreshed fragment |
| `/api/tasks/{uid}/status` | POST | HTMX status toggle (returns `TaskCard`) |
| `/api/tasks/children` | GET | JSON: direct sub-tasks of a parent |
| `/api/tasks/hierarchy` | GET | JSON: full hierarchy context (ancestors, siblings, children) |
| `/api/tasks/add-child` | POST | Add a sub-task relationship between two tasks |
| `/api/tasks/remove-child` | POST | Remove a sub-task relationship |

## Code Examples

### Create a Task

```python
from core.models.task.task_request import TaskCreateRequest
from core.models.enums import Priority
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

result = await tasks_service.create_task(
    TaskCreateRequest(
        title="Review PR #123",
        description="Review and approve the authentication PR",
        priority=Priority.HIGH,
        due_date=today_in(current_zone()) + timedelta(days=1),
        project="skuel-auth",
    ),
    user_uid=user_uid,
)
task = result.value
```

### Link Task to Goal

```python
result = await tasks_service.link_task_to_goal(
    task_uid=task.uid,
    goal_uid="goal.launch-auth-system",
)  # writes (task)-[:CONTRIBUTES_TO_GOAL]->(goal); a task may contribute to several goals
```

### Get a Task's Blocking Chain

```python
# Every task blocking this one, transitively, grouped by depth from the root blockers.
# GET /api/tasks/{uid}/lateral/chain serves the same read as an HTML fragment.
chain = await services.lateral_orchestrator.lateral_service.get_blocking_chain(
    EntityUID(task.uid),
    user_uid=user_uid,
    domain_service=tasks_service,  # verifies the caller owns the task
)
```

## See Also

- [Goals Domain](goals.md) - Tasks contribute to goals
- [Knowledge (KU) Domain](ku.md) - Tasks apply/require knowledge
- [Principles Domain](principles.md) - Tasks align with principles
