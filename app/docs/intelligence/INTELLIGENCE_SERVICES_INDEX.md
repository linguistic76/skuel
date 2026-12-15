---
title: Intelligence Services - Master Index
updated: 2026-12-15
category: intelligence
status: current
related_skills:
- base-ai-service
- base-analytics-service
tracking: conceptual
last_reviewed: 2026-08-08
review_frequency: annual
---
# Intelligence Services - Master Index

## Overview

SKUEL's intelligence layer provides graph-based analytics and insights across all entity types. The unified architecture uses a **two-tier design** (ADR-024):

- **`BaseAnalyticsService`** - Graph analytics with NO AI dependencies (all domain intelligence services extend this)
- **`BaseAIService`** - Optional AI-powered features (LLM, embeddings), **wired in FULL tier** (ADR-043) — enhances, never required

The app functions fully without any LLM dependencies - AI services enhance but are not required.

**Total Intelligence Services:** 16 — *analytics/core-side inventory* (the `BaseAnalyticsService`, specialized-graph, cross-domain, and lightweight-recommendation services below). The parallel **wired AI tier** (`BaseAIService` subclasses, FULL tier) is counted separately — see below.
- **Activity Domains:** 6 (Tasks, Goals, Habits, Events, Choices, Principles)
- **Shared Knowledge:** 1 (ActivityKnowledgeIntelligenceService — serves all 6 activity domains)
- **Curriculum Domains:** 3 (KU, PS, LP)
- **Corpus Analytics:** 1 (KnowledgeHealthService — whole-subgraph structural gauge, ADR-080 Horizon 1)
- **Cross-Domain Analytics:** 1 (CrossDomainAnalyticsService — every figure derived from the graph at read, no event subscriptions, every tier; `analytics_api.py` endpoints for learning-velocity / productivity / habit-consistency / dashboard)
- **Meta Intelligence:** 1 (UserContext - central intelligence hub)
- **Cross-Cutting:** 1 (Askesis - life context synthesis)
- **Specialized Graph:** 1 (ZPDService - curriculum ZPD graph analytics — FULL tier only)
- **LifePath:** 1 (LifePathIntelligenceService — lightweight recommendation logic, **not** a `BaseAnalyticsService`)

Of these, **11 extend `BaseAnalyticsService`** (6 Activity + 3 Curriculum + shared ActivityKnowledge + corpus KnowledgeHealth). UserContext uses a modular package, Askesis a custom facade, ZPDService a specialized graph service, and CrossDomainAnalyticsService and LifePath are plain classes.

**Scope of this count (to keep it stable):** it lists the services that *produce* domain / cross-domain / corpus analytics, intelligence, or recommendations. It deliberately **excludes** (a) pure infrastructure — `GraphIntelligenceService` (graph queries, in the Dependencies table below); (b) query plumbing — `CrossDomainQueryService`; and (c) the `AnalyticsService` **facade** (`core/services/analytics_service.py`), which aggregates/exposes the services above (e.g. `analyze_knowledge_subgraph_health()`) rather than being a distinct producer.

**Wired AI tier (FULL tier only, ADR-043).** A parallel layer of **8 `BaseAIService` subclasses** is constructed in `services_bootstrap/_ai_wiring.py` when `INTELLIGENCE_TIER=full` and the LLM, embeddings and vector search services are all built — 6 Activity (`TasksAIService` … `PrinciplesAIService`) and 2 Curriculum (`PsAIService`, `LpAIService`), each set on its facade's `.ai` slot; `None` in CORE tier. Their one HTTP door is `adapters/inbound/ai_routes.py` — 34 `POST /api/{domain}/ai/*` routes, CSRF-protected, behind the tier, ownership and LLM-quota gates — and **nothing in `ui/` or `static/` calls any of them**: the tier is staged behind its first UI surface, the case file is [ai-tier-consumer.md](../roadmap/ai-tier-consumer.md). They are **not** counted in the 16 above (which is the analytics/core-side inventory); see [@base-ai-service](../../.claude/skills/base-ai-service/SKILL.md) for the AI-tier reference.

**MOC has no intelligence service.** MOC is emergent identity — any `Entity` with outgoing `ORGANIZES` edges (CLAUDE.md; `docs/architecture/CURRICULUM_GROUPING_PATTERNS.md`). A Ku that organizes others is analyzed as a Ku via `KuIntelligenceService`. See [MOC_INTELLIGENCE.md](./MOC_INTELLIGENCE.md).

**Note:** Finance is a standalone bookkeeping domain (no intelligence service).

**ZPDService** (`core/services/zpd/zpd_service.py`) is a specialized curriculum graph analytics service, distinct from the `BaseAnalyticsService` subclasses. It does NOT extend `BaseAnalyticsService` — it delegates Neo4j queries to `ZPDBackend` (`adapters/persistence/neo4j/zpd_backend.py`) and computes Zone of Proximal Development assessments from the results. Only available in FULL tier; gracefully degrades (returns empty assessment) when curriculum engagement relationships are absent.

**KnowledgeHealthService** (`core/services/analytics/knowledge_health_service.py`, ADR-080 Horizon 1) is a **corpus-level** `BaseAnalyticsService` — it *does* extend the base (no AI, CORE-tier safe), but unlike the 9 per-domain services it reports on the **whole knowledge subgraph** (Ku / PathStep / LearningPath / Exercise) rather than one entity type, and takes no `user_uid`. It consumes raw structural facts from `KnowledgeHealthBackend` (`adapters/persistence/neo4j/backends/curriculum_backends.py`) and derives coverage ratios, a composite **GDS-readiness score**, and human-readable **authoring-guidance flags** (orphan Kus, near-empty prerequisite DAG, missing ORGANIZES/MOC hierarchy). Surfaced via the `AnalyticsService` facade (`analyze_knowledge_subgraph_health()`), admin `/admin/knowledge-health`, `./dev knowledge-health [--json]`, and 6 knowledge-scoped Prometheus gauges (fed by the existing 5-min graph-health poller — no new worker). **A corpus/authoring gauge deliberately excludes user-generated data** (learner-state telemetry edges) and matches knowledge nodes by `entity_type`, not domain label, so user activity never inflates the structural signal.

## Related Skills

For implementation guidance, see:
- [@base-analytics-service](../../.claude/skills/base-analytics-service/SKILL.md)
- [@base-ai-service](../../.claude/skills/base-ai-service/SKILL.md)

## One Path Forward (ADR-029)

**January 8, 2026:** GraphNativeMixin removed from UserContextIntelligence (366 lines).

**Architecture Alignment:**
- UserContextIntelligence uses **modular mixin architecture** (ADR-021)
- Simple context methods (8 lines) for cached analysis
- Domain services provide fresh Cypher queries when needed
- **No intermediate abstraction layers** - clear two-path model

**Deleted:** GraphNativeMixin with 4 methods creating alternative query paths
**Result:** UserContext methods are simple delegates to underlying data, intelligence services use domain services directly

**See:** [ADR-029](../decisions/ADR-029-graphnative-service-removal.md)

---

## Architecture Pattern

All domain intelligence services follow the `BaseAnalyticsService` pattern (ADR-024) — 11 subclasses in total (see Overview); the five whose reads need a relationship service (Tasks, Goals, Habits, Choices, Principles) extend it through `BaseRelationshipAnalyticsService`, which requires one. Services >350 lines are decomposed into focused mixins:

```python
# Compact service (≤350 lines) — single inheritance
class KnowledgeHealthService(BaseAnalyticsService[KnowledgeHealthOperations, Ku]):
    _service_name = "knowledge_health"

    def __init__(self, backend, coverage=None):
        super().__init__(backend=backend)

# Decomposed service (>350 lines) — shell + mixin files in same package directory
class TasksIntelligenceService(
    _CoreIntelligenceMixin,    # shared get_with_context (mechanism B)
    _AnalyticsMixin,           # behavioral + performance analytics
    _ProductivityMixin,        # analytics engine methods
    _DualTrackMixin,           # assess_productivity_dual_track
    BaseRelationshipAnalyticsService["TasksOperations", Task],
):
    """Shell: __init__ + protocol methods only."""

# PS/LP/KU/Events inherit the generic base directly — no per-package wrapper:
class PsIntelligenceService(
    _CoreIntelligenceMixin[PathStep],  # typed get_with_context() for free
    BaseAnalyticsService["BackendOperations[PathStep]", PathStep],
):
    ...
```

See `/docs/patterns/SERVICE_DECOMPOSITION_RULE.md` for decomposition thresholds (intelligence: ~350 lines, facade: ~700 lines + 4+ coherent methods).

**Exception:** UserContextIntelligence uses a modular package architecture (ADR-021) with mixin composition instead of BaseAnalyticsService inheritance.

**Two-Tier Design:**
| Layer | Base Class | Dependencies | Purpose |
|-------|------------|--------------|---------|
| **Analytics** | `BaseAnalyticsService` | Graph queries + Python | Works without LLM |
| **AI** | `BaseAIService` | LLM + Embeddings | Optional AI features |

### File Naming Convention (Intelligence vs Analytics)

**Why `*_intelligence_service.py` not `*_analytics_service.py`?**

The naming reflects a semantic distinction:
- **File name** = User-facing capability (what it provides)
- **Base class** = Implementation detail (how it's built)

| Layer | File Pattern | Base Class | Rationale |
|-------|-------------|-----------|-----------|
| **Intelligence** | `*_intelligence_service.py` | `BaseAnalyticsService` | "Intelligence" = insights + recommendations + analysis |
| **AI** | `*_ai_service.py` | `BaseAIService` | "AI" = LLM-powered semantic features |

**The convention:**
- `*IntelligenceService` = Graph analytics (NO AI) - the critical path
- `*AIService` = LLM/embeddings features (OPTIONAL) - the enhancement layer

All 9 domain intelligence services correctly extend `BaseAnalyticsService` (as do the shared `ActivityKnowledgeIntelligenceService` and corpus-level `KnowledgeHealthService`) - the name "Intelligence" describes what users get (actionable insights), while `BaseAnalyticsService` describes how it's implemented (graph queries + Python).

**Benefits:**
- Standardized initialization and logging
- Dependency checks via inline `if not self.graph_intel` / `if not self.relationships` guards
- Consistent error handling via `Result[T]`
- Helper methods (`_fetch_entity_or_fail()`, `_publish_event()`)
- App runs without LLM dependencies (analytics-first design)

---

## Intelligence Protocols

The intelligence protocol layer has two levels:

### Core Protocols (`core/ports/intelligence_protocols.py`)

| Protocol | Methods | Implementor |
|----------|---------|-------------|
| `KnowledgeIntelligenceOperations` | 4 — `get_knowledge_suggestions`, `generate_knowledge_from_entities`, `get_knowledge_prerequisites`, `get_learning_opportunities` | `ActivityKnowledgeIntelligenceService` (shared singleton) |

The per-domain intelligence services share no core protocol — the contract they satisfy is the 3-method route-factory surface below.

### Route Factory Protocol (`adapters/inbound/route_factories/intelligence_route_factory.py`)

The factory's contract is a pair of protocols. All **9** domain intelligence services (6 Activity + KU/PS/LP) implement `IntelligenceOperations`; the **6** Activity services also implement `PerformanceAnalyticsOperations`:

| Protocol | Method | Returns | Purpose |
|----------|--------|---------|---------|
| `IntelligenceOperations` | `get_with_context(uid, depth=2)` | `Result[tuple[T, GraphContext]]` | Entity with full graph neighborhood |
| `IntelligenceOperations` | `get_domain_insights(uid, min_confidence=0.7)` | `Result[dict]` | Domain-specific intelligence and recommendations |
| `PerformanceAnalyticsOperations` | `get_performance_analytics(user_uid, period_days=30)` | `Result[dict]` | The signed-in user's own aggregate — user-owned domains only |

**Analytics is a `USER_OWNED` route.** Shared curriculum has no per-user set to aggregate, so KU, PS and LP have no `get_performance_analytics`, and a factory at `ContentScope.SHARED` registers context and insights and no `/analytics` route.

**All 9 services have routes generated by `IntelligenceRouteFactory`** — the 6 Activity domains (via `create_activity_domain_route_config()`, which defaults `intelligence=IntelligenceRouteConfig()`: context, insights, analytics) plus KU, PS and LP (each `DomainRouteConfig` sets it explicitly at `ContentScope.SHARED`: context, insights). A by-uid curriculum read is anchored — the caller named the entity — so `/api/{ku,path-steps,pathways}/context|insights` answer a draft to any signed-in user. `KuIntelligenceService` has one more door: its `assess_mastery_dual_track` is invoked by the Ku mastery-checkin route (`POST /explore/ku/{uid}/mastery-checkin` → `ExploreOrchestrator.assess_ku_mastery`).

**Implementation Pattern:**
```python
# get_with_context() is inherited from the shared _CoreIntelligenceMixin[T] and routes
# through mechanism B (registry-sourced) — no per-service override, no wiring step. The
# composition root injects a live relationship_service; BaseAnalyticsService stores it
# as self.relationships.
#   class _CoreIntelligenceMixin[T]:
#       @requires_graph_intelligence("get_with_context")
#       async def get_with_context(self, uid, depth=2) -> Result[tuple[T, GraphContext]]:
#           if self.relationships is None:
#               return Result.fail(Errors.system(...))
#           return await self.relationships.get_with_context(uid, depth)
# Edge vocabulary comes from the domain config's cross_domain_relationship_types.
```

**Routes Generated by IntelligenceRouteFactory** (for the 9 wired domains — 6 Activity + KU + PS + LP):
- `GET /api/{domain}/context?uid=...&depth=2`
- `GET /api/{domain}/insights?uid=...&min_confidence=0.7`
- `GET /api/{domain}/analytics?period_days=30` (user_uid from session) — the 6 Activity domains only

**IntelligenceRouteFactory Security:**
- **Content scope** via `scope` parameter (default: `ContentScope.USER_OWNED`)
- Activity Domains verify entity ownership before returning context/insights
- Shared curriculum content uses `scope=ContentScope.SHARED` — KU, PS and LP register the factory at this scope
- Returns 404 (not 403) to prevent UID enumeration attacks

```python
from core.models.enums import ContentScope

# Factory with ownership verification (Activity Domains)
factory = IntelligenceRouteFactory(
    intelligence_service=tasks_service.intelligence,
    domain_name="tasks",
    scope=ContentScope.USER_OWNED,           # Default - ownership verification
    ownership_service=tasks_service,          # Must implement verify_ownership(uid, user_uid)
)

# Factory for shared content (Curriculum)
factory = IntelligenceRouteFactory(
    intelligence_service=ps_service.intelligence,
    domain_name="path-steps",
    scope=ContentScope.SHARED,                # No ownership checks
)
```

**Route Parameter Style:**
`uid` is a bound `str`; every number is read from the query string with a shared reader
(`parse_int_param_strict` / `parse_float_param_strict`): a missing value is the default, an
unreadable or out-of-bounds one a 400, and a `depth` above 10 is 10 — never a typed `int` /
`float` handler parameter:
```python
async def context_route(request: Request, uid: str) -> Result[IntelligencePayload]:
    depth_read = parse_int_param_strict(
        request.query_params.get("depth"), "depth", GraphDepth.DIRECT,
        default=GraphDepth.NEIGHBORHOOD, cap=GraphDepth.MAXIMUM,
    )
    if depth_read.is_error:
        return Result.fail(depth_read)
```

**Rollout Status (current):**

| Service | Protocol Methods | Routes wired (`IntelligenceRouteFactory`) |
|---------|------------------|-------------------------------------------|
| TasksIntelligenceService | ✅ | ✅ |
| GoalsIntelligenceService | ✅ | ✅ |
| HabitsIntelligenceService | ✅ | ✅ |
| EventsIntelligenceService | ✅ | ✅ |
| ChoicesIntelligenceService | ✅ | ✅ |
| PrinciplesIntelligenceService | ✅ | ✅ |
| KuIntelligenceService | ✅ | ✅ |
| PsIntelligenceService | ✅ | ✅ |
| LpIntelligenceService | ✅ | ✅ |

*"Protocol Methods ✅" = the class implements `get_with_context` / `get_domain_insights` — and, for the six Activity services, `get_performance_analytics`. "Routes wired" = an `IntelligenceRouteFactory` is registered so the generic `/api/{domain}/context|insights` routes exist (plus `/analytics` for the six Activity domains) — all 9. Goals additionally has a pilot per-domain orchestrator (`create_goals_intelligence_routes`, `adapters/inbound/orchestration_routes.py`).*

**Placeholder Convention (`_period_days`):**
`get_performance_analytics()` carries an unapplied `_period_days` in **3** services — Habits,
Choices, Principles — where the underscore prefix marks "API contract defined, implementation
deferred". **Goals is not one of them:** it takes a non-underscore `period_days` and filters on it
(though its filter has a separate defect — see the register). **Events** implements period
filtering, in Python, over its `event_date` domain field.

**The register is `docs/reference/PLACEHOLDER_INDEX.md` § "Group A — Period-Based Analytics
Filtering"** — verified coordinates, the reason the placeholder is a user-visible wrong answer, and
the correct fetch helper live there. Do not restate the deferral here; link to it.

`get_domain_insights()` carries an unapplied `_min_confidence` in **4** services — KU, PS, LP,
Events — registered in the same document, § "Group L — Insights Confidence Threshold".

**Tests:** `tests/unit/infrastructure/test_intelligence_route_factory.py` (the factory), `tests/integration/routes/test_intelligence_route_set.py` (the route set per scope, over real HTTP) and `tests/integration/intelligence/` (the services).

---

## Dual-Track Assessment Pattern (ADR-030)

**Added:** January 18, 2026

SKUEL's core philosophy states: **"The user's vision is understood via the words they use to communicate, the UserContext is determined via user's actions."**

The Dual-Track Assessment Pattern implements this philosophy by comparing **user self-assessment (vision)** with **system measurement (action)** to generate perception gap analysis and insights.

### Template Method

`BaseAnalyticsService._dual_track_assessment()` provides a standardized template for all domains:

```python
async def _dual_track_assessment(
    self,
    uid: str,
    user_uid: UserUID,
    # USER-DECLARED (Vision)
    user_level: Any,
    user_evidence: str,
    user_reflection: str | None,
    # SYSTEM CALCULATION
    system_calculator: Callable[
        [Any, UserUID], Awaitable[tuple[Any, float, list[str]]]  # (entity, user_uid)
    ],
    # LEVEL SCORING
    level_scorer: Callable[[Any], float],
    # OPTIONAL CUSTOMIZATION
    entity_type: str = "",
    require_entity: bool = True,          # False for user-level dims (uid == user_uid, no :Entity row)
    insight_generator: Callable[[str, float, str], list[str]] | None = None,
    recommendation_generator: Callable[[str, float, Any, list[str]], list[str]] | None = None,
    store_callback: Callable[[str, DualTrackResult[L]], Awaitable[None]] | None = None,  # persists the snapshot
) -> Result[DualTrackResult[L]]
```

### Generic Result Model

`DualTrackResult[L]` is a generic frozen dataclass that captures both tracks:

```python
@dataclass(frozen=True)
class DualTrackResult(Generic[L]):
    entity_uid: EntityUID
    entity_type: str

    # USER-DECLARED (Vision)
    user_level: L           # Domain-specific level enum
    user_score: float       # 0.0-1.0 normalized
    user_evidence: str
    user_reflection: str | None

    # SYSTEM-CALCULATED (Action)
    system_level: L
    system_score: float
    system_evidence: tuple[str, ...]

    # GAP ANALYSIS
    perception_gap: float   # Absolute difference
    gap_direction: str      # "user_higher" | "system_higher" | "aligned"

    # INSIGHTS
    insights: tuple[str, ...]
    recommendations: tuple[str, ...]
```

### Domain Implementations

**Seven** assessable dimensions implement dual-track assessment — the 6 Activity Domains plus the Knowledge dimension:

| Service | Method | Level Enum | Subject | System Metrics |
|---------|--------|------------|---------|----------------|
| **Principles** | `assess_alignment_dual_track()` | `AlignmentLevel` | per-entity | Goal alignment, choice consistency, habit support, entity count |
| **Goals** | `assess_progress_dual_track()` | `ProgressLevel` | per-entity | Milestone completion, habit support, on-track %, consistency |
| **Habits** | `assess_consistency_dual_track()` | `ConsistencyLevel` | per-entity | Completion rate, streak health, avg streak length, active ratio |
| **Tasks** | `assess_productivity_dual_track()` | `ProductivityLevel` | user-level | Completion rate, on-time %, overdue ratio, knowledge linking |
| **Events** | `assess_engagement_dual_track()` | `EngagementLevel` | user-level | Attendance rate, goal support, habit reinforcement, recency |
| **Choices** | `assess_decision_quality_dual_track()` | `DecisionQualityLevel` | user-level | Outcome quality, principle alignment, decision rate, good-outcome rate |
| **Knowledge** | `KuIntelligenceService.assess_mastery_dual_track()` | `MasteryLevel` | per-(user, Ku) | Substance score (`calculate_user_substance` — how much the Ku is applied across the user's life) |

- **Per-entity** (Goals/Habits/Principles, `require_entity=True`): assesses one entity; persists to the
  entity's inline `dual_track_checkins: tuple[dict]` field.
- **User-level** (Tasks/Events/Choices, `require_entity=False`, `uid == user_uid`): assesses the user
  across all their entities of a kind; persists to `User.dual_track_checkins` (keyed by `DualTrackDimension`).
- **Knowledge** (`require_entity=True` — a Ku *is* an `:Entity`): a Ku is SHARED, so the per-(user, Ku)
  check-in persists to a **separate** `User.knowledge_checkins` field (keyed by Ku UID), never the
  shared `:Ku` node.

**Atomic persistence.** All `store_callback`s route through one node-write-lock appender
(`adapters/persistence/neo4j/_dual_track_checkin_store.py::atomic_append_checkin`), so concurrent
same-subject check-ins can't lose a snapshot. Canonical per-entity callback:
`BaseAnalyticsService._store_dual_track_checkin`; user-level: `UserService.append_dual_track_checkin`;
Knowledge: `UserService.append_knowledge_checkin`.

**Cross-domain synthesis.** `UserContextIntelligence.get_cross_domain_perception_analysis()`
(`PerceptionIntelligenceMixin`) reads all three sources and buckets each domain/dimension as
over-rated / under-rated / accurate — spanning every assessable dimension.

### Level Enums

Most dimensions use a 5-level `StrEnum` with bidirectional conversion methods, all in
`core/models/enums/activity_enums.py` (the Knowledge dimension's `MasteryLevel` lives there too —
distinct from `MasteryImpact`). **Exception: Principles** uses `AlignmentLevel` (8 values, in
`core/models/enums/principle_enums.py`), not a 5-level activity enum:

```python
class ProductivityLevel(StrEnum):
    HIGHLY_PRODUCTIVE = "highly_productive"          # 1.0
    PRODUCTIVE = "productive"                         # 0.8
    MODERATELY_PRODUCTIVE = "moderately_productive"   # 0.6
    STRUGGLING = "struggling"                         # 0.35
    OVERWHELMED = "overwhelmed"                       # 0.15

    def to_score(self) -> float: ...
    @classmethod
    def from_score(cls, score: float) -> "ProductivityLevel": ...
```

### Usage Pattern

```python
# User provides self-assessment (user-level dim — accessed via .intelligence)
result = await tasks_service.intelligence.assess_productivity_dual_track(
    user_uid="user_5f2c8e1a9b3d7046",
    user_productivity_level=ProductivityLevel.HIGHLY_PRODUCTIVE,
    user_evidence="I complete all my tasks on time",
    store_callback=store_callback,  # optional: persists the snapshot
)

if result.is_ok:
    assessment = result.value
    if assessment.has_perception_gap():
        print(f"Gap: {assessment.gap_direction} ({assessment.perception_gap:.0%})")
        for insight in assessment.insights:
            print(f"  - {insight}")
```

### HTTP Surfaces (HTMX, server-rendered)

Dual-track is a server-rendered HTMX surface — each self-rating POSTs a self-rate form and swaps in a
gap card + check-in trend (all `@csrf_protected`, since each persists a check-in):

| Surface | Route | Dimensions |
|---------|-------|-----------|
| Self Check-In page | `POST /self-checkin/results` | user-level (Productivity / Engagement / Decision Quality) |
| Activity detail pages | `POST /{domain}/dual-track/results` | per-entity (Goals / Habits / Principles) |
| Ku detail page | `POST /explore/ku/{uid}/mastery-checkin` | Knowledge (per-Ku mastery) |

The per-entity route is registered by the activity UI factory (`adapters/inbound/activity_ui_factory.py`)
when `ActivityUIConfig.dual_track_assess` is set; the Self Check-In page lives in
`adapters/inbound/self_checkin_routes.py`; the Ku mastery route is wired manually in
`adapters/inbound/learning_loop_routes.py`. Shared UI primitives: `ui/dual_track_card.py` (gap card +
trend), `ui/self_checkin.py`, `ui/explore/ku_mastery.py`.

### See Also

- [ADR-030: Dual-Track Assessment Pattern](../decisions/ADR-030-dual-track-assessment-pattern.md)
- `core/models/shared/dual_track.py` - `DualTrackResult[L]` generic model
- `core/models/enums/activity_enums.py` - Level enums

---

## Shared Intelligence Utilities

**Guide:** [SHARED_INTELLIGENCE_UTILITIES.md](./SHARED_INTELLIGENCE_UTILITIES.md)

The 6 Activity Domain intelligence services share common patterns consolidated into 4 shared utilities + 1 template method:

| Utility | Location | Purpose |
|---------|----------|---------|
| **RecommendationEngine** | `recommendation_engine.py` | Fluent builder for threshold-based recommendations |
| **MetricsCalculator** | `metrics_calculator.py` | Static utility methods for common calculations |
| **PatternAnalyzer** | `pattern_analyzer.py` | Pattern detection in text and data structures |
| **TrendAnalyzer** | `trend_analyzer.py` | Threshold-based trend classification |
| **Template Method** | `BaseAnalyticsService._analyze_entity_with_typed_context()` | Fetch entity → get path-aware typed context → calculate metrics → generate recommendations |

**Consolidation Results:**
- **51 helper methods** analyzed across 6 services
- **~640 lines** consolidated into shared utilities
- **38-49% reduction** in helper code duplication

**Import Pattern:**
```python
from core.services.intelligence import (
    RecommendationEngine,
    MetricsCalculator,
    PatternAnalyzer,
    analyze_completion_trend,
    compare_progress_to_expected,
)
```

---

## Intelligence Services by Domain

### Activity (6)

| Service | Guide | Lines | Key Focus |
|---------|-------|-------|-----------|
| **Tasks** | [TASKS_INTELLIGENCE.md](./TASKS_INTELLIGENCE.md) | ~265 shell + 3 mixins | Behavioral insights, performance analytics, cross-domain context |
| **Goals** | [GOALS_INTELLIGENCE.md](./GOALS_INTELLIGENCE.md) | ~1,139 | Progress forecasting, predictive analytics |
| **Habits** | [HABITS_INTELLIGENCE.md](./HABITS_INTELLIGENCE.md) | ~539 | Streak patterns, habit formation insights |
| **Events** | [EVENTS_INTELLIGENCE.md](./EVENTS_INTELLIGENCE.md) | ~169 shell + 3 mixins | Cross-domain impact, learning practice tracking |
| **Choices** | [CHOICES_INTELLIGENCE.md](./CHOICES_INTELLIGENCE.md) | ~679 | Decision support, outcome analysis |
| **Principles** | [PRINCIPLES_INTELLIGENCE.md](./PRINCIPLES_INTELLIGENCE.md) | ~1,324 | Alignment analysis, conflict detection |

### Shared Knowledge Intelligence (1 service + 1 pattern engine)

*(Counts as **1** in the Overview tally — `ActivityKnowledgeIntelligenceService` is the service; `KnowledgePatternAnalyzer` is a shared pattern engine it and the activity domains consume, not a standalone intelligence service.)*

| Service | Location | Lines | Key Focus |
|---------|----------|-------|-----------|
| **ActivityKnowledgeIntelligenceService** | `/core/services/knowledge/` | ~310 | Knowledge suggestions, prerequisites, learning opportunities — shared across all 6 activity domains |
| **KnowledgePatternAnalyzer** | `/core/services/knowledge/knowledge_pattern_analyzer.py` | ~350 | Generic 5-pattern learning-pattern engine (KNOWLEDGE_BUILDING, CROSS_DOMAIN_APPLICATION, LEARNING_SPIRAL, SKILL_SPECIALIZATION, KNOWLEDGE_BRIDGING) — wired into all 6 activity domain facades via `analyze_learning_patterns()` + `GET /api/{domain}/knowledge-patterns` |

`ActivityKnowledgeIntelligenceService` gives every Activity Domain domain-agnostic suggestions/prerequisites via `PatternAnalyzer` on entity titles and graph traversal. `KnowledgePatternAnalyzer` is a generic dataclass engine typed `Generic[EntityT, RelT]`; `TaskKnowledgeAnalyzer` (`/core/services/tasks/task_knowledge_analyzer.py`) extends it with Task-specific `MASTERY_VALIDATION` pattern and `calculate_knowledge_aware_priority`. All 6 activity domains have knowledge relationships in Neo4j.

**Backend:** Uses `UniversalNeo4jBackend[Entity]` with `NeoLabel.ENTITY` — queries across ALL entity types. `find_by(user_uid=...)` matches the denormalized `user_uid` PROPERTY (not the `(User)-[:OWNS]->` edge); shared entities (PathStep, Ku, etc.) lack `user_uid` and naturally filter out. The property is kept aligned to the canonical `:OWNS` owner by the live write-paths + the 2026-06 backfill (`USER_UID_OWNS_BACKFILL_2026-06.md`). Uses `EntityStatus.COMPLETED` (not `CompletionStatus.DONE`) for completed entity queries.

**Pattern:** This service is the first production realization of the [Shared Signal pattern](../patterns/SHARED_SIGNAL_PATTERN.md) — cross-cutting infrastructure consulted by every Activity Domain facade via a narrow protocol + delegation mixin.

---

### Curriculum (3)

| Service | Guide | Lines | Key Focus |
|---------|-------|-------|-----------|
| **KU** | [KU_INTELLIGENCE.md](./KU_INTELLIGENCE.md) | ~310 | Curriculum usage, ORGANIZES depth, per-user substance, mastery dual-track |
| **PS** | [PS_INTELLIGENCE.md](./PS_INTELLIGENCE.md) | ~670 | Practice completeness, per-user substance, staged readiness and guidance |
| **LP** | [LP_INTELLIGENCE.md](./LP_INTELLIGENCE.md) | 378 (facade) + 2,467 (sub-services) | Learning state analysis, content recommendations, adaptive sequencing |

**MOC has no intelligence service** — it is emergent identity (any `Entity` with `ORGANIZES` edges); a Ku that organizes others is analyzed as a Ku via `KuIntelligenceService`. See [MOC_INTELLIGENCE.md](./MOC_INTELLIGENCE.md).

---

### Meta Intelligence (1)

| Service | Guide | Lines | Key Focus |
|---------|-------|-------|-----------|
| **UserContext** | [USER_CONTEXT_INTELLIGENCE.md](./USER_CONTEXT_INTELLIGENCE.md) | ~3,124 (modular package) | Central hub, daily planning (flagship: `get_ready_to_work_on_today()`) |

---

### Cross-Cutting Intelligence (1)

| Service | Guide | Lines | Key Focus |
|---------|-------|-------|-----------|
| **Askesis** | [ASKESIS_INTELLIGENCE.md](./ASKESIS_INTELLIGENCE.md) | ~1,180 (facade + 5 sub-services) | Life context synthesis; wraps the hub methods (flagship: `get_daily_work_plan()`) |

**Note:** Askesis uses a custom facade pattern (not `BaseAnalyticsService`) because it synthesizes across all entity types rather than managing a single domain's entities.

---

## Common Features

### Inherited from BaseAnalyticsService

All domain intelligence services (except UserContext) inherit from `BaseAnalyticsService`:

**Dependency Checks:** the constructor raises `ValueError` only for a missing `backend`.
A service whose reads need a relationship service — Tasks, Goals, Habits, Choices, Principles —
is built on `BaseRelationshipAnalyticsService`, which takes `relationship_service` with no
default and a type that admits no `None` and declares `relationships` the same way, so MyPy
refuses a typed caller that leaves it out or passes `None` and no read needs a `None` guard.
A method that needs an optional collaborator guards inline and returns a failure, never raises
(`_CoreIntelligenceMixin.get_with_context` is the shared shape):
```python
if self.relationships is None:
    return Result.fail(Errors.system(message="relationship_service required for get_with_context"))
```

**Standard Attributes:**
- `self.backend` - Domain operations (REQUIRED)
- `self.graph_intel` - GraphIntelligenceService (optional, validated on use)
- `self.relationships` - UnifiedRelationshipService (optional)
- `self.event_bus` - EventBus (optional)
- `self.logger` - Hierarchical logger (`skuel.analytics.{domain}`)

**NOTE:** Analytics services explicitly DO NOT have `embeddings` or `llm` attributes. This is intentional - they work without AI dependencies. For AI features, use `BaseAIService`.

**Helper Methods:**
- `_fetch_entity_or_fail()` - The entity the backend reads, or a not-found `Result`
- `_publish_event()` - Publish a finding on the event bus

---

## Usage Patterns

### Access via Facade (Activity & Curriculum Domains)

All Activity and Curriculum domain services create intelligence internally:

```python
# Tasks example
tasks_service = TasksService(
    backend=tasks_backend,
    cross_domain_query=cross_domain_query,
    graph_intel=graph_intelligence,
    activity_knowledge_intelligence=activity_knowledge_intelligence,
)

# Access intelligence
insights = await tasks_service.intelligence.get_behavioral_insights(user_uid)
```

### Direct Instantiation (Meta Services)

UserContextIntelligence is created directly via factory:

```python
from core.services.user.intelligence import UserContextIntelligenceFactory

# Create with required domain services
user_intel = UserContextIntelligenceFactory.create(
    context=user_context,
    tasks_service=tasks_service,
    goals_service=goals_service,
    habits_service=habits_service,
    # ... 10 more required services
)

# Use flagship method
daily_plan = await user_intel.get_ready_to_work_on_today(user_uid)
```

---

## Dependencies

### Infrastructure Services

Intelligence services depend on shared infrastructure:

| Service | Purpose | Used By |
|---------|---------|---------|
| **GraphIntelligenceService** | Graph queries, context retrieval | All services |
| **OpenAIEmbeddingsService** | Semantic search, similarity | KU, LP, Tasks |
| **LLMService** | AI insights, text generation | KU, LP, UserContext |
| **UnifiedRelationshipService** | Relationship queries | Activity domains, Goals (REQUIRED) |

---

## Testing

### Unit Tests
```bash
# Test specific intelligence service
uv run python -m pytest tests/unit/services/test_{domain}_intelligence_service.py -v

# Test all intelligence services
uv run python -m pytest tests/unit/services/ -k "intelligence" -v
```

### Integration Tests
```bash
# Test with real backends
uv run python -m pytest tests/integration/intelligence/ -v

# Test specific method
uv run python -m pytest tests/integration/intelligence/ -k "test_predict_goal_success" -v
```

---

## Implementation Status

- **11 services extend `BaseAnalyticsService`** (6 Activity + KU/PS/LP + shared `ActivityKnowledgeIntelligenceService` + corpus `KnowledgeHealthService`); no service extends a `BaseIntelligenceService` — that name is not in the tree.
- **9 domain services implement the route factory's per-entity pair** (`get_with_context` / `get_domain_insights`); the **6** Activity services add `get_performance_analytics`. All **9** have routes generated; the analytics route exists for the 6 Activity domains alone — § Route Factory Protocol. There is no per-domain core protocol.
- **Context retrieval is mechanism B:** `get_with_context()` is inherited from `_CoreIntelligenceMixin[T]` and routes through `self.relationships.get_with_context`, whose edge vocabulary is `DomainRelationshipConfig.cross_domain_relationship_types` (the registry). Cross-domain analysis runs on `BaseAnalyticsService._analyze_entity_with_typed_context` (+ per-domain `{Domain}CrossContext.from_categorized`). Design record: `/docs/roadmap/intent-traversal-registry-convergence.md`.
- **`ActivityKnowledgeIntelligenceService`** is wired into all 6 Activity Domain facades as `self.knowledge_intelligence` (shared singleton); the 4 delegation methods come from `KnowledgeIntelligenceDelegationMixin` (`core/services/mixins/`). Backend `UniversalNeo4jBackend[Entity]` with `NeoLabel.ENTITY`; type `BaseAnalyticsService[BackendOperations[Entity], Entity]`.
- **Core protocol:** `KnowledgeIntelligenceOperations` (4, satisfied by `ActivityKnowledgeIntelligenceService`).
- **Decomposed services:** `TasksIntelligenceService` (shell + `_core_intelligence_mixin`, `_analytics_mixin`, `_productivity_mixin`) and `EventsIntelligenceService` (shell + `_core_intelligence_mixin`, `_analytics_mixin`, `_behavioral_signals_mixin`) — thresholds in `/docs/patterns/SERVICE_DECOMPOSITION_RULE.md`.
- **Standalone:** UserContextIntelligence (ADR-021, mixin composition, modular package).

---

## Service-Specific Highlights

### Activity Domains

**Tasks:**
- Behavioral insights (completion time, procrastination, peak productivity)
- Performance analytics (completion rates, trends, duration calibration via ADR-048)
- Cross-domain context categorization (unique semantic grouping)
- Knowledge intelligence lives on the shared `ActivityKnowledgeIntelligenceService`, held as `self.knowledge_intelligence`

**Goals:**
- Progress forecasting with velocity metrics
- Predictive analytics (success probability, habit impact, scenarios)
- Completion probability modeling (35% progress + 35% consistency + 15% time + 15% momentum)

**Habits:**
- Streak pattern analysis
- Knowledge reinforcement effectiveness (0-10 scale)
- Goal contribution strength calculation

**Events:**
- Cross-domain impact tracking
- Learning practice verification (knowledge substance philosophy)
- Schedule optimization with actionable insights

**Choices:**
- Decision complexity assessment
- Cascade impact analysis with PathAwareAnalyzer
- Regret minimization through risk assessment

**Principles:**
- Cross-domain alignment measurement
- Multi-principle conflict detection
- Strength analysis (impact score 0-10)

### Curriculum Domains

**KU (Knowledge Units):**
- Semantic relationship analysis with confidence scoring
- Cross-domain knowledge connections
- Knowledge substance tracking (how knowledge is LIVED)
- Per-user substance calculation (`calculate_user_substance`) — no Ku JSON door of its own; the PathStep analogue is `GET /api/path-steps/my-context?uid=`

**PS (Path Steps):**
- Lightweight intelligence (intentional design)
- Practice completeness scoring (1/3 contribution per type)
- Guidance strength calculation (40% principles + 60% choices)

**LP (Learning Paths):**
- Facade over 4 sub-services (LearningStateAnalyzer, LearningRecommendationEngine, ContentAnalyzer, ContentQualityAssessor)
- Learning state analysis (5 readiness states)
- Personalized content recommendations
- Quality assessment and similarity search

**MOC (Maps of Content):**
- No dedicated intelligence service (emergent identity — any `Entity` with `ORGANIZES` edges).
- ORGANIZES relationships are managed by `PsOrganizationService` (`core/services/ps/ps_organization_service.py`); MOC edges are authored via ingestion (`core/services/ingestion/moc_links.py`, `moc: true` frontmatter).
- MOC navigation is surfaced through UserContext (`active_moc_uids`, `recently_viewed_moc_uids`); a Ku that organizes others is analyzed as a Ku via `KuIntelligenceService`.
- See [MOC_INTELLIGENCE.md](./MOC_INTELLIGENCE.md).

### Meta Intelligence

**UserContext:**
- Central intelligence hub answering "What should I work on next?" — the nine hub methods across seven mixins
- **Flagship method:** `get_ready_to_work_on_today()` - Daily planning based on goals, habits, knowledge, exercises, schedule
- Requires twelve domain services (6 Activity + 4 Curriculum + 1 Processing + 1 Temporal)
- Optional: `filtered_providers` dict (the nine `FilteredContextProvider` facades) — consumed by daily planning for domain health warnings (the 6 Activity keys + cross-domain balance checks)
- Doors: the Insights cards (`GET /insights/hub/{question}`), the Ku page (method 3), `/api/context/next-action` (method 5); Askesis' wrappers are the staged second door

---

## See Also

### Architecture Documentation
- `/docs/intelligence/SHARED_INTELLIGENCE_UTILITIES.md` - **Shared utilities consolidation (5-phase guide)**
- `/docs/decisions/ADR-024-base-intelligence-service-migration.md` - Unified base service pattern (now BaseAnalyticsService)
- `/docs/decisions/ADR-021-user-context-intelligence-modularization.md` - UserContext modular package
- `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md` - Domain overview
- `/CLAUDE.md` - Intelligence Services Architecture section

### Implementation
- `/core/services/base_analytics_service.py` - Base class for domain analytics (NO AI deps)
- `/core/services/base_ai_service.py` - Base class for AI-powered features (optional)
- `/core/services/intelligence/` - **Shared utilities package (RecommendationEngine, MetricsCalculator, etc.)**
- `/core/services/infrastructure/graph_intelligence_service.py` - Graph queries
- `/core/services/embeddings_service.py` - Semantic search
- `/core/services/llm_service.py` - AI insights
- `/core/services/llm_caller.py` - UnifiedLLMCaller (routes to OpenAI/Anthropic by model prefix; used by JournalOutputService + EntryReportService)
- `/core/services/user/intelligence/` - UserContextIntelligence modular package

---

## Quick Start

### To add a new intelligence method:

1. Identify the domain (e.g., Tasks)
2. Check if the service is decomposed (Tasks, Events, Goals, Habits — see `SERVICE_DECOMPOSITION_RULE.md`):
   - **Decomposed:** add the method to the appropriate mixin file (e.g., `_analytics_mixin.py` for behavioral metrics)
   - **Single file:** add to `{domain}_intelligence_service.py` directly; extract to a mixin if the file exceeds ~350 lines
3. Follow the pattern:
   ```python
   async def get_new_insight(self, user_uid: UserUID, ...) -> Result[dict[str, Any]]:
       if not self.graph_intel:
           raise ValueError(f"{self.__class__.__name__}.get_new_insight() requires graph_intel")
       # Implementation
       return Result.ok({"insight": data})
   ```
4. Document in `/docs/intelligence/{DOMAIN}_INTELLIGENCE.md`
5. Add tests in `tests/unit/services/test_{domain}_intelligence_service.py`

### To use an intelligence method:

```python
result = await {domain}_service.intelligence.{method_name}(...)
if result.is_ok:
    data = result.value
    # Use data
else:
    error = result.expect_error()
    # Handle error
```

---

## Architecture Summary

**Total Intelligence Services (analytics/core-side):** 16 (see Overview for the full breakdown + scope boundary)
- 11 extend `BaseAnalyticsService` (unified pattern, NO AI deps): 6 Activity + 3 Curriculum (KU/PS/LP) + shared ActivityKnowledge + corpus KnowledgeHealth
- 1 uses modular package architecture (UserContext)
- 1 custom facade (Askesis) · 1 specialized graph service (ZPDService, FULL tier) · 1 cross-domain analytics service (CrossDomainAnalyticsService) · 1 lightweight recommendation service (LifePath)

**Plus a parallel wired AI tier** of 8 `BaseAIService` subclasses (FULL tier only, ADR-043; `services_bootstrap/_ai_wiring.py`), counted separately — see Overview.

**Lines of Intelligence Code** (approximate — `tracking: conceptual`):
- Activity Domains: ~4,434 lines
- Curriculum Domains: KU/PS/LP facades + sub-services
- Meta Intelligence: ~3,124 lines (modular package)

**Intelligence Philosophy:**
- Domain services provide focused, domain-specific intelligence
- UserContext synthesizes cross-domain intelligence for daily planning
- All services return `Result[T]` for consistent error handling
- Fail-fast validation ensures required dependencies are available
- Graph-native relationships eliminate N+1 queries
