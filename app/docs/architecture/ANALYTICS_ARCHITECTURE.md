---
title: Analytics Architecture - Statistical Aggregation Meta-Service
updated: 2026-12-24
status: current
category: architecture
tags: [architecture, analytics]
related: []
---

# Analytics Architecture - Statistical Aggregation Meta-Service

## Executive Summary

**Analytics is NOT a domain** — it's a **meta-layer statistical aggregation service** that reads from multiple domains to generate quantitative assessments.

**Key Distinction:** Unlike all other SKUEL domains (tasks, goals, habits, etc.), Analytics:
- Does NOT store entities in the graph
- Does NOT create relationships
- Does NOT have a relationship service
- Is purely READ-ONLY (aggregates existing data)
- Spans all domains

---

## The Unique Nature of Analytics

### What Analytics IS

**Analytics is a statistical compiler** — it queries multiple domain services, aggregates their data, and generates quantitative metrics.

```
User Activity Across Domains
    ↓
Analytics Service (Facade Pattern)
    ├── AnalyticsMetricsService → Query domain services
    ├── AnalyticsAggregationService → Synthesize cross-domain data
    └── AnalyticsLifePathService → Track life path alignment
    ↓
Statistical Metrics (NOT graph entities)
```

**Philosophy:** "Listen and respond" — SKUEL provides data when asked, never pushes advice.

### What Analytics is NOT

❌ **Not a Domain** — Not in `EntityType` or `NonEntityDomain` enum
❌ **Not a Graph Entity** — No `Analytics` nodes stored in Neo4j
❌ **Not Relational** — No analytics relationship service
❌ **Not Write-Heavy** — A report is computed and returned, and the service writes no file ([What Analytics Stores](#what-analytics-stores))
❌ **Not Prescriptive** — Contains ONLY metrics, no AI recommendations

---

## Architecture: 4-Service Facade Pattern

### AnalyticsService (Facade)

**Location:** `/core/services/analytics_service.py`

**Responsibilities:**
1. Orchestrate analytics generation across all domains
2. Delegate to specialized sub-services
3. Render a report's markdown
4. Hold the three staged milestone handlers, which generate and save nothing
5. Maintain the single external entry point

**Key Dependencies:** Takes all domain services as constructor parameters
```python
def __init__(
    self,
    tasks_service=None,
    habits_service=None,
    goals_service=None,
    events_service=None,
    choices_service=None,
    principle_service=None,
    content_enrichment=None,
    ku_service: PsService | None = None,
    lp_service: LpService | None = None,
    user_progress: UserProgressService | None = None,
    lifepath_service=None,
    report_dir: Path | None = None,
    event_bus=None,
    cross_domain_backend=None,
    knowledge_health_backend: KnowledgeHealthOperations | None = None,
    embedding_coverage_backend: EmbeddingCoverageOperations | None = None,
)
```

### AnalyticsMetricsService

**Location:** `/core/services/analytics/analytics_metrics_service.py`

**Responsibilities:**
- Generate domain-specific statistical metrics
- Query individual services for raw data
- Calculate completion rates, totals, averages

**In the period:** each of the six Activity metric functions reads everything the user owns of its type (the facade's whole-set read: `get_user_tasks`, `get_user_goals` …, never a page of 100) and keeps the things in the picked period. What a period holds is one rule, stated in the docstring of `core/services/analytics/period.py` (a thing is in a period when its life overlaps it); read it there. Each function names its type's dates where it calls `standing_in_period`, and the lines below say which dates those are.

**Metrics by Domain:**
- **Tasks:** total_count, completed_count, in_progress_count, pending_count, overdue_count, completion_rate, priority_distribution, avg_completion_time_days — a task begins on its `scheduled_date`, else its `due_date`; the completed figures count the tasks whose `completion_date` is in the period.
- **Habits:** total_active, started_count, current_streaks, best_streaks, consistency_rate, completion_rate — over the habits in play that have begun (`inception_day`: `started_at`, else the day made). `total_active` counts the ones whose status is active (`Habit.is_active`); a paused habit keeps its streaks and its adherence. `started_count` counts the ones that began in the period.
- **Goals:** total_active, total_completed, on_track_count, at_risk_count, avg_progress_percentage, completion_rate — a goal begins on its `start_date`, else its `target_date`. The pace and progress figures are over the goals in play: `avg_progress_percentage` is the mean of `Goal.calculate_progress()` as a percent; `at_risk_count` is the one pace rule (`core/models/goal/pace.py::goal_at_risk`: behind the share of its time already used, or past its target date, as of today in the user's zone); `on_track_count` is every other one. `total_active` counts the ones whose status is active (`Goal.is_active`), so a paused or draft goal is paced and is not under it. `total_completed` counts the goals whose `achieved_date` is in the period, and `completion_rate` is their percent of every goal in the period.
- **Events:** total_count, upcoming_count, completed_count, cancelled_count, total_hours_scheduled, events_by_type — the events dated in the period, whatever their status. Hours add each event's `duration_minutes`, or its start to its end when no duration is stored.
- **Choices:** total_choices, decided_count, reviewed_count, choices_by_domain, decision_quality_avg — a choice is in from the day it was made until it is decided. `decided_count` counts the choices decided in the period (`Choice.is_decided`); `decision_quality_avg` is the mean of `Choice.get_decision_quality_score()` over them, and `None` when there is none: the report shows no number. `reviewed_count` (the "Reviewed" tile) counts the choices holding a review dated in the period (`Choice.reviews`): a review is a point, on the day its instant falls on in the learner's zone; a choice reviewed twice in the period counts once; and it is counted over every choice the learner owns, whatever the choice's own dates or status, so it can exceed `total_choices` (a choice decided last week and reviewed this week is in the second figure for this week and not the first).
- **Principles:** total_principles, active_principles, adopted_count, avg_strength, principles_by_category, alignment_score — a principle is in from its `adopted_date`, else the day it was made. `active_principles` counts the ones in play, a paused principle among them (as the Principles list groups it), so it equals `total_principles`. `adopted_count` counts the ones whose life begins in the period.

The yearly review's achievements (`GET /api/analytics/yearly-review`) are the four counts of what happened in the year: goals achieved (`total_completed`), habits started (`started_count`), principles adopted (`adopted_count`), choices decided (`decided_count`). None is a count of the things in play through the year.
- **Knowledge:** substance_scores, mastery_levels, review_recommendations — **all per-learner.** Selection travels over the learner's engagement edges (curriculum is ownerless), and magnitudes come from their own six activity channels via `core/services/knowledge/user_substance.py`, never from `PathStep.substance_score()`, which is corpus-global. `review_recommendations` replaced the old `decay_warnings` key: it is a personal review list, not a decay prediction, and carries no days-until field because there is no personal clock to predict from — see `knowledge_substance_philosophy.md` § Ruling.
- **Curriculum:** active / completed learning paths, mastered / remaining steps, current_focus (`CurriculumProgressMetrics`). Two reads: the learner's paths with their steps (`LpService.list_user_paths` — enrolled or authored) and the learner's mastered set (`UserProgressService.get_mastered_uids`). A path is completed when it has steps and every one is mastered; step counts are distinct across the learner's paths. A failed read fails the metric — it never reads as zero.
- **Submissions:** reflection_frequency, theme_analysis, metacognition_score

### AnalyticsAggregationService

**Location:** `/core/services/analytics/analytics_aggregation_service.py`

**Responsibilities:**
- Cross-domain synthesis (Life Analytics)
- Detect patterns across multiple domains
- Generate weekly/monthly/quarterly/yearly summaries

**Methods:**
- `aggregate_weekly_life_summary()`
- `aggregate_monthly_life_review()`
- `aggregate_quarterly_progress()`
- `aggregate_yearly_review()`
- `detect_cross_domain_patterns()`

### AnalyticsLifePathService

**Location:** `/core/services/analytics/analytics_life_path_service.py`

**Responsibilities:**
- Calculate life path alignment — over the WHOLE designated path (`HAS_STEP`),
  scored from the learner's own six activity channels
- Identify knowledge gaps (steps under the 0.5 review threshold), each carrying its
  `SubstanceBand` from the raw score
- Decompose alignment by substance channel

**Consumers:** `/lifepath/alignment` (its step-level half — the band counts, the least-lived
steps, the channel shares; the mean is never shown beside the five-dimension score),
`GET /api/analytics/life-path-alignment`, and `ProgressReportGenerator`.

**Explicitly NOT trends.** The `ALIGNMENT_SNAPSHOT` history is written only by
`LifePathCoreService.update_alignment_score`, which stores the *five-dimension*
`LifePathAlignmentService.calculate_alignment` score — a different metric on a
different scale. Reporting a direction from it beside this service's headline
number compared two unrelated figures. A trend surface belongs to the LifePath
domain, next to the metric that writes the history.

**Methods:** `calculate_life_path_alignment()` — the one public entry point. Gap
identification and channel contributions are steps within it, not separate calls.
(This list named three public methods that have never existed.)

**Collaborators:** `PsService` (batched per-learner scoring), `LifePathService`
(designation + composition), `CrossDomainBackend` (the learner's activity
channels). Deliberately NOT `UserService` — a standard `UserContext` leaves
`life_path_uid` unset — and NOT `LpService`, whose model guard rejects a
designated path. **See:** `knowledge_substance_philosophy.md` § Ruling: what
alignment measures.

---

## Analytics Domains Covered

**From `AnalyticsDomain` enum (`core/models/enums/entity_enums.py`)** — the metrics column is a
sample of each member's `get_metrics()`:

| AnalyticsDomain | Domain Queried | Key Metrics |
|-----------------|----------------|-------------|
| `TASKS` | Tasks | completion_rate, overdue_count, priority_distribution |
| `HABITS` | Habits | current_streaks, consistency_rate, completion_rate |
| `GOALS` | Goals | on_track_count, at_risk_count, avg_progress_percentage |
| `EVENTS` | Events | upcoming_count, total_hours_scheduled, events_by_type |
| `CHOICES` | Choices | total_choices, choices_by_domain, decision_quality_avg |
| `PRINCIPLES` | Principles | total_principles, embodied_count, alignment_score_avg |

**Note:** No `ANALYTICS`, `SUBMISSIONS` or `FINANCE` enum values. Submissions are used IN analytics (via `AnalyticsMetricsService`) but don't generate standalone analytics; Finance is the admin-only Firefly III sidecar (ADR-052).

The dashboard (`/ui/analytics`) offers each member in its domain picker and each `AnalyticsPeriod`
(same file) in its period picker — both lists are derived from the enums.

---

## Data Flow: Read-Only Aggregation

```
Domain Services (Source of Truth)
    ↓ read
AnalyticsMetricsService
    ↓ queries — one read per domain: everything the user owns of that type
{Tasks,Habits,Goals,Events,Choices,Principles}Service
    .get_user_tasks(user_uid) … .get_user_principles(user_uid)
    ↓ keep the things in the period (core/services/analytics/period.py)
    ↓ aggregate
Statistical Metrics Dict
    ↓ format
AnalyticsSummary (frozen domain model)
    ↓ render
AnalyticsSummary.markdown_content, returned to the caller
```

**Critical:** Analytics NEVER writes to domain services — strictly read-only.

---

## Why Analytics Has No Relationship Service

**Reason:** Analytics doesn't create relationships. It consumes them.

**Contrast with other domains:**
- **Tasks** → Facade delegates relationship creation to `UnifiedRelationshipService` — creates DEPENDS_ON, CONTRIBUTES_TO_GOAL edges
- **Goals** → Facade delegates relationship creation to `UnifiedRelationshipService` — creates SUPPORTS, REQUIRES edges
- **Analytics** → NO relationship service — only reads existing edges for statistics

**Example:**
```python
# TasksService facade (delegates to UnifiedRelationshipService)
await tasks_service.link_task_to_goal(task_uid, goal_uid)

# AnalyticsMetricsService (reads relationships for metrics)
tasks_for_goal = await tasks_service.get_tasks_for_goal(goal_uid, user_uid)
completion_rate = calculate_completion(tasks_for_goal)
```

---

## Analytics and the Graph

Analytics interacts with the graph in a unique way:

### What Analytics Queries

Analytics queries graph relationships to calculate metrics:
- Task completion rates (via CONTRIBUTES_TO_GOAL edges)
- Goal dependencies (via DEPENDS_ON edges)
- Knowledge application (via APPLIES_KNOWLEDGE edges)
- Life path alignment (via cross-domain edge traversal)

### What Analytics Stores

**A read stores nothing.** `AnalyticsService.generate_report` and its three period wrappers
(`generate_weekly_report`, `generate_monthly_report`, `generate_yearly_report`) compute an
`AnalyticsSummary` and return it. The Analytics page's view door (`GET /ui/analytics/view`)
answers with that report and writes no file. Its download door (`GET /ui/analytics/download`)
answers the same report's markdown as an attachment
(`{domain}-report-{first day}-to-{last day}.md`), computed for that answer and saved nowhere
on the server: a report a learner keeps is the file on their own machine or in their vault.

**A milestone saves nothing.** The three milestone handlers (`handle_goal_achieved`,
`handle_learning_path_completed`, `handle_habit_streak_milestone`) are subscribed to
`GoalAchieved`, `LearningPathCompleted` and `HabitStreakMilestone` and staged: each generates
no report and saves no file, and waits for a place a learner can open a milestone report.
`AnalyticsService._save_report` is the service's one file writer, staged with no caller; it
would write `{report_dir}/{domain}/{first day}_{report uid}.md` (`report_dir` defaults to
`data/reports/`, gitignored, and is not made until the writer writes), a path that names no
user. The four are registered in `PLANNED_METHODS` (`scripts/detect_bloat.py`).

**Analytics are NEVER stored as nodes in Neo4j.**

---

## Architectural Patterns

### 1. Meta-Service (Not a Domain)

Analytics sits ABOVE the domain layer, reading across all of them:

```
Activity Domains (tasks, habits, goals, events, choices, principles)
Curriculum Domains (ku, ps, lp, exercises)
UserEntries + Reports

                    ↓ reads from all ↓

            AnalyticsService (Meta-Layer)
```

### 2. Facade Pattern (3 Sub-Services)

```
AnalyticsService (Facade)
├── AnalyticsMetricsService (domain-specific metrics)
├── AnalyticsAggregationService (cross-domain synthesis)
└── AnalyticsLifePathService (life path alignment)
```

### 3. Read-Only Aggregation

Analytics ONLY reads, NEVER writes:
- ✅ Query domain services
- ✅ Aggregate data
- ✅ Calculate metrics
- ❌ Create entities
- ❌ Modify data
- ❌ Create relationships

### 4. Stateless Generation

Analytics are generated on-demand:
- No cached state
- Fresh data each time
- No stale metrics

---

## Model Layer

### AnalyticsSummary (Domain Model)

**Location:** `/core/models/analytics/analytics.py`

```python
@dataclass(frozen=True)
class AnalyticsSummary:
    uid: str
    user_uid: UserUID
    analytics_domain: AnalyticsDomain
    period_start: date
    period_end: date
    metrics: dict[str, Any]
    generated_at: datetime
    title: str
    markdown_content: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def get_metric(self, key: str, default: Any = None) -> Any: ...
    def get_period_days(self) -> int: ...
    def is_current_period(self) -> bool: ...
    def format_period(self) -> str: ...
```

### No Pydantic Models

Analytics doesn't have external API validation models — generated internally only.

---

## Key Design Decisions

### 1. Why NOT Store Analytics in Neo4j?

**Rationale:**
- Analytics are derived data (not source of truth)
- Storing would create duplication
- Graph queries would be slower than recomputing
- No relationships to other entities (no graph value)

**Alternative:** File-based storage for historical reference

### 2. Why NO Analytics Relationship Service?

**Rationale:**
- Analytics doesn't create relationships
- Analytics consumes relationships for metrics
- No cross-domain edges involving analytics
- Analytics are ephemeral statistical views

### 3. Why NO `EntityType.ANALYTICS` or `NonEntityDomain.ANALYTICS`?

**Rationale:**
- Analytics is not a domain — it's a meta-service
- Domain enums are for entity types (tasks, habits, goals)
- Analytics doesn't have entities
- Including would confuse domain-based routing

---

## Integration Points

### Services That PROVIDE Data to Analytics

| Service | Data Provided | Query Method |
|---------|---------------|--------------|
| TasksService | Task completions, statuses | `get_user_tasks(user_uid)` |
| HabitsService | Habit streaks, adherence | `get_user_habits(user_uid)`, `get_adherence_rates(habits)` |
| GoalsService | Goal progress, pace | `get_user_goals(user_uid)` |
| EventsService | Event completions, schedules | `get_user_events(user_uid)` |
| ChoicesService | Decisions, outcomes | `get_user_choices(user_uid)` |
| PrinciplesService | Principle strength, alignment | `get_user_principles(user_uid)` |
| ContentEnrichment | Submission reflection patterns | Direct submission node query |
| PsService | The learner's engaged knowledge | `find_engaged_steps_in_window`, `count_engaged_knowledge`, `get_user_substance_scores` |
| LpService | The learner's paths and their steps | `list_user_paths(user_uid, limit)` |
| UserProgressService | The learner's mastered set | `get_mastered_uids(user_uid)` |

### Services That COULD Consume Analytics (Future)

| Service | Use Case | Integration Method |
|---------|----------|-------------------|
| CalendarService | Scheduled generation | Trigger on calendar event |
| UserService | Dashboard widgets | Include recent analytics in context |

---

## Distinction from Activity Feedback (`ActivityReport`)

Analytics and `ActivityReport` are often confused — both aggregate activity data — but they serve different purposes:

| | `AnalyticsService` | `ActivityReport` |
|---|---|---|
| **Output** | Ephemeral metrics dict and its markdown | `ACTIVITY_REPORT` entity stored in Neo4j |
| **Trigger** | On-demand query | Scheduled or user-initiated |
| **Scope** | Statistical aggregation (counts, rates) | Qualitative synthesis (LLM or human) |
| **Storage** | None on the server: a learner downloads the markdown | Always Neo4j |
| **Feedback loop** | None | Yes — user annotation feeds next LLM prompt |

**See:** [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) for the `ActivityReport` pattern.

---

## See Also

- [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) — `ActivityReport` and `EntryReport` patterns
- [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) — Submission pipeline, Exercise, visibility model
- [INTELLIGENCE_SERVICES_INDEX.md](../intelligence/INTELLIGENCE_SERVICES_INDEX.md) — Domain intelligence services (extend `BaseAnalyticsService`)
- [Entity Type Architecture](ENTITY_TYPE_ARCHITECTURE.md)
