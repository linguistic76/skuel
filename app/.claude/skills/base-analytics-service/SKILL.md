---
name: base-analytics-service
description: Expert guide for creating and modifying domain analytics services using BaseAnalyticsService. Use when adding analytics methods, implementing KnowledgeIntelligenceOperations or the route factory's IntelligenceOperations / PerformanceAnalyticsOperations protocols, cross-domain context retrieval (mechanism B / get_with_context), or working with the 9 domain intelligence services.
allowed-tools: Read, Grep, Glob
---

# BaseAnalyticsService: Domain Analytics Pattern

> "Graph analytics without AI dependencies"

`BaseAnalyticsService[B, T]` (`core/services/base_analytics_service.py`) is the base of the
eleven analytics services listed below — the nine per-domain `*IntelligenceService` classes and
two shared ones. "Intelligence" names what the user gets; the implementation is graph reads plus
Python, with no LLM and no embeddings.

A class named `*IntelligenceService` is not necessarily a subclass: `GraphIntelligenceService`
and `LifePathIntelligenceService` are plain classes with their own constructors. Check the
bases before applying this skill's conventions to a service.

## Two Base Classes (ADR-024)

| Base class | Purpose | AI dependencies |
|------------|---------|-----------------|
| **`BaseAnalyticsService`** | Graph analytics, pure Python | None — enforced |
| `BaseAIService` | LLM / embedding features | LLM and embeddings; built at FULL tier only |

The separation is executable: `BaseAnalyticsService.__setattr__` raises `AttributeError` on an
attempt to set `llm`, `embeddings`, `llm_service` or `embeddings_service`.

For the AI side see [base-ai-service](../base-ai-service/SKILL.md).

---

## The Subclasses

Eleven classes extend the base. Five of them extend it through
`BaseRelationshipAnalyticsService[B, T]` (same module), the base for a service whose reads need
a relationship service: its constructor takes `relationship_service` with no default and a type
that admits no `None`, and it declares `relationships` the same way (see
[Dependency Guards](#dependency-guards)).

### Nine per-domain services

| Domain | Service | Analytics base | Bases before it |
|--------|---------|----------------|-----------------|
| Tasks | `TasksIntelligenceService` | `BaseRelationshipAnalyticsService` | `_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_ProductivityMixin`, `_DualTrackMixin` |
| Goals | `GoalsIntelligenceService` | `BaseRelationshipAnalyticsService` | `_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_PredictiveMixin`, `_DualTrackMixin` |
| Habits | `HabitsIntelligenceService` | `BaseRelationshipAnalyticsService` | `_CoreIntelligenceMixin`, `_BehavioralSignalsMixin`, `_DualTrackMixin` |
| Events | `EventsIntelligenceService` | `BaseAnalyticsService` | `_CoreIntelligenceMixin` (events wrapper), `_AnalyticsMixin`, `_BehavioralSignalsMixin` |
| Choices | `ChoicesIntelligenceService` | `BaseRelationshipAnalyticsService` | `_CoreIntelligenceMixin` (choices wrapper), `_AnalyticsMixin`, `_BehavioralSignalsMixin` |
| Principles | `PrinciplesIntelligenceService` | `BaseRelationshipAnalyticsService` | `_CoreIntelligenceMixin` (principles wrapper), `_AlignmentIntelligenceMixin`, `_InfluenceMixin` |
| KU | `KuIntelligenceService` | `BaseAnalyticsService` | `_CoreIntelligenceMixin[Ku]` |
| PS | `PsIntelligenceService` | `BaseAnalyticsService` | `_CoreIntelligenceMixin[PathStep]` |
| LP | `LpIntelligenceService` | `BaseAnalyticsService` | `_CoreIntelligenceMixin[LearningPath]`, `_PathAnalysisMixin` |

The mixin files sit beside the service in its package (`core/services/{domain}/`). Mixin names
repeat across packages — `tasks._AnalyticsMixin` and `goals._AnalyticsMixin` are different
classes. When to extract one: [SERVICE_DECOMPOSITION_RULE.md](/docs/patterns/SERVICE_DECOMPOSITION_RULE.md).

A domain mixin inherits the analytics base its host is built on —
`class _AnalyticsMixin(BaseRelationshipAnalyticsService[GoalsOperations, Goal])` — so
`self.backend`, `self.relationships`, `self.logger` and the base's helpers carry the base's
types, and it declares only what its host sets beyond the base (`progress`,
`_knowledge_analyzer`). A mixin of one of the five that reads no relationship service (each
`_DualTrackMixin`, `tasks._AnalyticsMixin`, `habits._BehavioralSignalsMixin`, the Choices and
Principles core wrappers) stays on `BaseAnalyticsService`; its host lists the relationship base,
so the host's MRO holds both. The Events, KU, PS and LP mixins stay on `BaseAnalyticsService`
with their hosts.

The shared `_CoreIntelligenceMixin[T]` serves every domain, so it names no domain's base and
**declares no `relationships` attribute**. It sits ahead of every analytics base in its hosts'
MRO, so a declaration there would be the one MyPy reads at every host, and a `| None` one would clash
with the relationship base's. Its `get_with_context` reads the attribute through a read-only
protocol self-type (`self: _HoldsRelationships`, whose `relationships` property admits `None`),
which a host on either base satisfies.

The second type parameter is the domain's own model. The first is the backend protocol:
the Activity services name their `*Operations` protocol; KU and PS use
`BackendOperations[Ku]` / `BackendOperations[PathStep]`; LP uses `LpOperations`.

### Two that are not per-domain

| Service | What it is |
|---------|------------|
| `ActivityKnowledgeIntelligenceService` (`core/services/knowledge/`) | One shared instance, `BaseAnalyticsService[BackendOperations[Entity], Entity]`, wired into all six Activity facades as `knowledge_intelligence`. Satisfies `KnowledgeIntelligenceOperations`. |
| `KnowledgeHealthService` (`core/services/analytics/knowledge_health_service.py`) | Corpus-level gauge over the knowledge subgraph (ADR-080). Its one method takes no `user_uid`. The constructor takes the structural `backend` (required) and `coverage`, an optional `EmbeddingCoverageOperations` probe; it passes no `graph_intel` or relationship service to the base. Exposed through the `AnalyticsService` facade as `analyze_knowledge_subgraph_health()`. |

`analyze_knowledge_subgraph_health()` reads the structural measurement and, when `coverage` is
wired, the embedding-coverage counts. A failure of either read fails the report. Without
`coverage` the report has no `embedding_coverage` block and no retrievability flag —
`AnalyticsService` wires both, so construct the service with both. The probe counts nodes whose
`embedding` is null; it is a graph read, not an embedding client.

Two rules `KnowledgeHealthService` illustrates: a corpus gauge **excludes user-generated data**
(learner-state edges), and it **matches knowledge
nodes by `entity_type`, not by domain label** — an API-created path step is
`:Entity {entity_type: 'path_step'}`, so a label-only match drops it.

### Not subclasses

`UserContextIntelligence` (mixin composition — see
[user-context-intelligence](../user-context-intelligence/SKILL.md)), `GraphIntelligenceService`
(the graph-query infrastructure the subclasses receive as `graph_intel`), `ZPDService`,
`CrossDomainAnalyticsService`, `LifePathIntelligenceService` and the Askesis facade do not
extend this base.

---

## Class Attributes

```python
class BaseAnalyticsService(Generic[B, T]):
    __slots__ = ("backend", "event_bus", "graph_intel", "insight_store", "logger", "relationships")

    _service_name: ClassVar[str | None] = None
```

| Attribute | Purpose | In use |
|-----------|---------|--------|
| `_service_name` | Logger name: `skuel.analytics.{_service_name}`; falls back to the class name | All eleven. The nine per-domain values are `"{domain}.intelligence"` (`"tasks.intelligence"`, `"ku.intelligence"`); the shared two are `"knowledge.activity_intelligence"` and `"knowledge_health"`. |

There is no class flag for a required dependency — a required relationship service is the
relationship base's type, not a ClassVar — and no `_require_graph_intel` or `_event_handlers`
ClassVar. A service that
subscribes to an event does so in `services_bootstrap/_event_wiring.py`, like every other
subscriber.

A subclass that declares no `__slots__` has a `__dict__`, so it may set its own attributes
(`self.cross_domain_query`, `self._knowledge_analyzer`). The `__setattr__` guard still applies
to the four AI names.

---

## Initialization

### The base constructor

```python
def __init__(
    self,
    backend: B,
    graph_intel: GraphIntelligenceService | None = None,
    relationship_service: UnifiedRelationshipService[Any, Any, Any] | None = None,  # boundary: service-registry
    event_bus: Any | None = None,  # boundary: EventBusOperations
    insight_store: Any | None = None,  # boundary: InsightStore
) -> None: ...
```

- `backend` is required; a falsy backend raises `ValueError`.
- The keyword is `relationship_service`; the attribute it is stored on is `self.relationships`.
- There is no `embeddings_service` or `llm_service` parameter.

### A subclass constructor

Subclass signatures differ — each takes what its methods need. A service on
`BaseRelationshipAnalyticsService` (Tasks, Goals, Habits, Choices, Principles) takes
`relationship_service` right after `backend`, with no default and a type that admits no `None`,
as the relationship base's own constructor does, so MyPy refuses a caller that leaves it out or
passes `None`. Habits also requires a `CrossDomainQueryService` and takes no event bus:

```python
class HabitsIntelligenceService(
    _CoreIntelligenceMixin,
    _BehavioralSignalsMixin,
    _DualTrackMixin,
    BaseRelationshipAnalyticsService[HabitsOperations, Habit],
):
    _service_name = "habits.intelligence"

    def __init__(
        self,
        backend: HabitsOperations,
        # boundary: service-registry
        relationship_service: UnifiedRelationshipService[Any, Any, Any],
        cross_domain_query: CrossDomainQueryService,
        graph_intel: GraphIntelligenceService | None = None,
        insight_store: InsightStore | None = None,
    ) -> None:
        super().__init__(
            backend=backend,
            graph_intel=graph_intel,
            relationship_service=relationship_service,
            insight_store=insight_store,
        )
        self.cross_domain_query = cross_domain_query
```

Call `super().__init__()` first: it validates the backend, stores the services and creates the
logger.

`CrossDomainQueryService` takes a `CrossDomainBackendOperations` backend. No Cypher is written
in `core/` (SKUEL021).

### Attributes after init

| Attribute | Type | May be `None` |
|-----------|------|---------------|
| `self.backend` | `B` | no |
| `self.graph_intel` | `GraphIntelligenceService` | yes |
| `self.relationships` | `UnifiedRelationshipService` | yes on `BaseAnalyticsService`; no on `BaseRelationshipAnalyticsService` |
| `self.event_bus` | event bus | yes |
| `self.insight_store` | `InsightStore` | yes |
| `self.logger` | logger | no |

### Who constructs it

| Domain | Built by |
|--------|----------|
| Tasks, Goals, Habits, Events, Choices | The facade's own `__init__` (`self.intelligence = TasksIntelligenceService(...)`) — each needs an argument the common factory does not have. |
| Principles | `create_common_sub_services()` — the one Activity domain whose `ActivityDomainConfig.intelligence_class` is set. |
| KU, PS, LP | The curriculum sub-service factories in `core/services/curriculum_domain_config.py`. |

Whether the factory builds `intelligence` is a property of the domain's config, not a choice
the facade makes.

---

## Dependency Guards

There are no `_require_*()` guard methods. Three mechanisms exist:

**1. Type — a service whose reads need a relationship service is built on
`BaseRelationshipAnalyticsService`.**

```python
class _AnalyticsMixin(BaseRelationshipAnalyticsService[GoalsOperations, Goal]):
    async def _read(self, uid: str) -> GoalRelationships:
        return await GoalRelationships.fetch(uid, self.relationships)  # never None here
```

Its constructor takes `relationship_service` with no default and a type that admits no `None`,
and it declares `relationships: UnifiedRelationshipService[Any, Any, Any]`, so MyPy refuses a
typed caller that leaves the service out or passes `None` and checks every read against the
service itself: no read asserts the attribute and no read guards it. Nothing refuses at runtime
— an untyped caller's `None` meets an `AttributeError` at the first read; every app writer is
typed. `tests/unit/services/test_analytics_relationships_required.py` holds the base's and each
service's signature, the attribute, the shared mixin's lack of a declaration, and the absence of
the retired assert and class flag under `core/`.

**2. Decorator — return `Result.fail` when `graph_intel` is missing.**

```python
from core.utils.decorators import requires_graph_intelligence

@requires_graph_intelligence("get_with_context")
async def get_with_context(self, uid: str, depth: int = 2) -> Result[tuple[T, GraphContext]]: ...
```

**3. Inline check — return `Result.fail`.**

```python
if self.relationships is None:
    return Result.fail(
        Errors.system(
            message="relationship_service required for get_with_context",
            operation="get_with_context",
        )
    )
```

This check is for a class on `BaseAnalyticsService`, whose `relationships` admits `None` — the
shared `_CoreIntelligenceMixin`'s `get_with_context` keeps it for the Events, KU, PS and LP
hosts, and `_analyze_entity_with_typed_context` on the base keeps it for the same reason. A
class on the relationship base needs neither.

---

## Helper Methods

### `_to_domain_model(dto_or_dict, dto_class, model_class)`

Returns the domain model from a model (passed through), a DTO (`model_class.from_dto`), or a
dict (`dto_class(**d)` then `from_dto`).

### `_publish_event(event)`

`await publish_event(self.event_bus, event, self.logger)`. An analytics service publishes
findings; it does not perform the domain write — completing a task is the Tasks core service's
job.

### `_fetch_entity_or_fail(uid)`

`backend.get(uid)` plus the not-found guard: `Result.ok(entity)` or a failed `Result`.

---

## The Three Route-Facing Methods

The nine per-domain services have the two per-entity methods; the six Activity services add
the per-user aggregate. The two shared services have none of the three. The contract is a pair
of protocols in `adapters/inbound/route_factories/intelligence_route_factory.py`:
`IntelligenceOperations` (`get_with_context`, `get_domain_insights`) and
`PerformanceAnalyticsOperations` (`get_performance_analytics`). No service names either as a
base, and the factory calls the methods positionally. `core/ports` declares no protocol for
the per-domain services.

| Method | Provided by |
|--------|-------------|
| `get_with_context(uid, depth=2)` | Inherited from `_CoreIntelligenceMixin` — never written per service |
| `get_domain_insights(uid, min_confidence=0.7)` | Each of the nine services |
| `get_performance_analytics(user_uid, period_days=30)` | Each of the six Activity services. KU, PS and LP have no such method: shared curriculum has no per-user set to aggregate |

What each service does with the two optional parameters:

| Service | `period_days` | `min_confidence` |
|---------|---------------|------------------|
| Tasks | applied in Python — keeps the tasks created inside the window | forwarded to the cross-domain read |
| Goals | applied — a date-range read | forwarded to `get_goal_progress_dashboard` |
| Events | applied — a date window | **not applied** — declared `_min_confidence` |
| Habits | **not applied** — declared `_period_days` | forwarded; defaults to `ConfidenceLevel.MEDIUM` |
| Choices | **not applied** — declared `_period_days` | forwarded; defaults to `ConfidenceLevel.MEDIUM` |
| Principles | **not applied** — declared `_period_days` | forwarded |
| KU, PS, LP | — (no analytics method) | **not applied** — declared `_min_confidence` |

- The underscore prefix marks a parameter that is accepted and not applied. The register is
  `docs/reference/PLACEHOLDER_INDEX.md`.
- A payload that echoes `period_days` has not necessarily applied it.
- Tasks' `get_domain_insights` takes an extra optional `user_context`.
- The analytics route exists at `ContentScope.USER_OWNED` alone. A USER_OWNED factory with
  analytics enabled refuses to construct over a service with no `get_performance_analytics`;
  a SHARED factory registers context and insights.

**Whole-set reads.** `find_by(limit=100, **filters)` returns a page unless the caller writes a
limit. A method that counts or averages everything a user owns reads through
`find_all_by(self.backend, self.logger, "<what is computed>", user_uid=...)`
(`core/services/whole_set_read.py`): `QueryLimit.MAXIMUM` rows, and a logged warning when a read
fills that cap. Tasks, Habits, Events, Choices and Principles `get_performance_analytics` do;
Goals reads `find_by_date_range(limit=QueryLimit.MAXIMUM)` and passes the rows to
`warn_if_capped`. `tests/unit/services/test_whole_set_read.py` fails on a new call that takes a
backend door's default page.

Routes: eight domains have them (the six Activity domains, PS and LP). KU implements the
methods and has no generated routes. See [PROTOCOL_INTEGRATION.md](PROTOCOL_INTEGRATION.md).

---

## Cross-Domain Context (Mechanism B)

`get_with_context()` lives on the shared `_CoreIntelligenceMixin[T]`
(`core/services/intelligence/_core_intelligence_mixin.py`). It routes through
`self.relationships.get_with_context(uid, depth)`, whose edge vocabulary is the domain's
`DomainRelationshipConfig.cross_domain_relationship_types` — the registry. There is no loader
object and no wiring step beyond the constructor, which must be given both dependencies the
method needs: `graph_intel` (the decorator fails the call without it) and `relationship_service`
(the inline check fails the call without it).

| Services | How they inherit |
|----------|------------------|
| KU, PS, LP | `_CoreIntelligenceMixin[Model]` — typed return `Result[tuple[Model, GraphContext]]` |
| Tasks, Goals, Habits | The shared mixin, unparameterized |
| Events, Choices, Principles | A per-package `_CoreIntelligenceMixin` that subclasses the shared one and adds domain methods |

There are no domain-named variants (`get_goal_with_context`): `get_with_context` is the one
path.

The traversal is undirected — it follows relationships both into and out of the origin entity,
so an inbound edge can bring a node into the `GraphContext`. What it returns is tied to the
origin's owner: every node on a path is that owner's or published shared content (Ku, PathStep,
LearningPath, … — a draft is left out under an owned origin), so two users who link the same Ku do not appear in each other's context, and
a shared origin has only shared content around it. The method checks nothing about the caller:
on a `USER_OWNED` route the factory verifies ownership of the origin before calling it; a
`SHARED` route verifies nothing, and neither does a caller that reaches the method directly.

## Cross-Domain Analysis: `_analyze_entity_with_typed_context()`

The template for "fetch the entity, read its typed cross-domain context, compute metrics,
produce recommendations". All six Activity services use it.

```python
async def get_goal_progress_dashboard(self, uid: str) -> Result[dict[str, Any]]:  # boundary: analysis envelope
    return await self._analyze_entity_with_typed_context(
        uid=uid,
        metrics_fn=calculate_goal_progress_metrics,
        recommendations_fn=goal_recommendations,
        min_confidence=0.7,
    )
```

- The context comes from `UnifiedRelationshipService.get_cross_domain_context_typed(entity_uid,
  depth=2, min_confidence=0.7)` — the path-aware types in
  `core/models/graph/path_aware_types.py`, built per domain by
  `{Domain}CrossContext.from_categorized`.
- `metrics_fn(entity, context) -> dict` and `recommendations_fn(entity, context, metrics) ->
  list[str]` live in `core/services/intelligence/metrics_calculators.py`.
- Extra keyword arguments (`depth`, `min_confidence`) are forwarded to the reader.
- The envelope is `{"entity", "metrics", "recommendations", "context"}`.

**Failure policy.** A missing entity, a missing relationship service, or a failed context read
returns `Result.fail`. An entity with no edges yields an `ok` result with an empty context.

**`depth` is transitive.** Entities up to `depth` hops away are bucketed by the edge incident to
each, and each entry carries its `distance`. Pass `depth=1` to count direct relationships only.

**Buckets are de-duplicated by the typed context, not by the producer.** A node reachable by
several paths appears once per path in the raw buckets. `from_categorized` keeps one entry per
uid — the strongest path (lowest `distance`, then highest `path_strength`; `_path_rank` and
`_union_path_buckets` in `path_aware_types.py`). Code that reads raw buckets and skips this
inflates every count. See
[UNIFIED_RELATIONSHIP_SERVICE.md](/docs/patterns/UNIFIED_RELATIONSHIP_SERVICE.md).

## Relationship Reads

```python
knowledge_result = await self.relationships.get_related_uids("knowledge", habit.uid)
goals_result = await self.relationships.get_related_uids("supported_goals", habit.uid)
```

`get_related_uids(relationship_key, entity_uid)` takes a **config method key** and a uid. The
relationship type, direction and any edge filter come from the registry spec for that key. It
does not take a `RelationshipName` or a `direction=` argument. The keys are per domain — the two
above are Habits keys; read the domain's relationship config for the rest.

---

## Dual-Track Assessment (ADR-030-dual-track-assessment-pattern.md)

`_dual_track_assessment()` compares the user's self-rating (vision) with a system measurement
(action) and returns a `DualTrackResult[L]` carrying both, the perception gap and its
direction.

```python
async def assess_alignment_dual_track(
    self,
    principle_uid: str,
    user_uid: UserUID,
    user_alignment_level: AlignmentLevel,
    user_evidence: str,
    user_reflection: str | None = None,
) -> Result[DualTrackResult[AlignmentLevel]]:
    return await self._dual_track_assessment(
        uid=principle_uid,
        user_uid=user_uid,
        user_level=user_alignment_level,
        user_evidence=user_evidence,
        user_reflection=user_reflection,
        system_calculator=self._calculate_system_alignment_for_dual_track,
        level_scorer=self._alignment_level_to_score,
        entity_type=EntityType.PRINCIPLE.value,
        insight_generator=principle_gap_insights,
        recommendation_generator=principle_gap_recommendations,
        store_callback=self._store_dual_track_checkin,
    )
```

- `system_calculator(entity, user_uid)` returns `(level, score, evidence)`. An exception it
  raises is caught and returned as `Result.fail(Errors.system(...))`.
- The gap is `user_score - system_score`. Under 0.15 in magnitude the direction is `aligned`;
  otherwise `user_higher` or `system_higher`.
- `recommendations` is capped at four.

### Seven dimensions, three subjects

| Subject | Dimensions | `require_entity` | Persisted to |
|---------|------------|------------------|--------------|
| Per-entity | Goals, Habits, Principles | `True` | The entity's `dual_track_checkins`, via `self._store_dual_track_checkin` |
| User-level | Tasks (productivity), Events (engagement), Choices (decision quality) | `False`, `uid == user_uid` | `User.dual_track_checkins`, keyed by `DualTrackDimension`, via `UserService.append_dual_track_checkin` |
| Per-(user, Ku) | Knowledge — `KuIntelligenceService.assess_mastery_dual_track` | `True` | `User.knowledge_checkins`, keyed by Ku uid, via `UserService.append_knowledge_checkin` |

A Ku is shared, so its check-ins live on the user, never on the `:Ku` node.

### `store_callback`

`store_callback(uid, result)` runs after the result is built, so it sees the system level,
score and gap. A failure inside it is logged and swallowed: **the assessment returns
`Result.ok` whether or not the check-in was stored.** A caller that must know the snapshot
persisted cannot learn it from the result.

Every callback ends in one appender —
`adapters/persistence/neo4j/_dual_track_checkin_store.py::atomic_append_checkin` — which does
the read-modify-write of the JSON log under the node's write lock, capped at
`DualTrackCheckin.HISTORY_LIMIT` (20). Do not write a check-in with a plain `get()` then
`update()`: two concurrent check-ins would lose one.

### HTTP surfaces

| Surface | Route | Dimensions |
|---------|-------|------------|
| Self Check-In page | `POST /self-checkin/results` | user-level |
| Activity detail pages | `POST /{domain}/dual-track/results` | per-entity |
| Ku detail page | `POST /explore/ku/{uid}/mastery-checkin` | Knowledge |

Each is `@csrf_protected`.

---

## Shared Utilities

```python
from core.services.intelligence import (
    MetricsCalculator,
    PatternAnalyzer,
    RecommendationEngine,
    Trend,
    analyze_completion_trend,
    compare_progress_to_expected,
)
```

`RecommendationEngine` is a fluent builder: `with_metrics(...)`, `add_threshold_check(...)`,
`add_conditional(...)`, `add_message(...)`, `build()`. Worked examples are in
[PATTERNS.md](PATTERNS.md).

---

## Adding a Method

1. Find the service. If it is decomposed, put the method in the mixin whose subject it shares;
   otherwise in the service file.
2. Return `Result[T]`. Propagate a failed read with `Result.fail(result)`.
3. Guard an optional dependency with one of the three mechanisms above.
4. A method with no `await` is `def` (SKUEL029).
5. Add the facade delegation if callers reach it through the facade.
6. No Cypher in the service — a new read is a backend method (SKUEL021).

## Anti-Patterns

### Skipping `super().__init__()`

```python
# WRONG - no backend validation, no logger, no handler registration
def __init__(self, backend: HabitsOperations) -> None:
    self.backend = backend
```

### Reaching for an AI service

```python
# WRONG - raises AttributeError at construction
self.llm = llm_service
```

Put the feature on the domain's `*AIService`.

### Turning a failed read into an empty answer

```python
# WRONG - "no linked knowledge" and "the read failed" become the same answer
knowledge = await self.relationships.get_related_uids("knowledge", habit_uid)
return Result.ok({"knowledge_uids": knowledge.value if knowledge.is_ok else []})

# CORRECT
knowledge = await self.relationships.get_related_uids("knowledge", habit_uid)
if knowledge.is_error:
    return Result.fail(knowledge)
return Result.ok({"knowledge_uids": knowledge.value})
```

### Raising instead of returning

```python
# WRONG
raise ValueError("uid required")

# CORRECT
return Result.fail(Errors.validation(message="uid required", field="uid"))
```

`Errors` and `Result` both come from `core.utils.result_simplified`.

---

## Key Source Files

| File | Purpose |
|------|---------|
| `core/services/base_analytics_service.py` | The base class |
| `core/services/intelligence/_core_intelligence_mixin.py` | Shared `get_with_context()` |
| `core/services/intelligence/metrics_calculators.py` | `metrics_fn` / `recommendations_fn` per domain |
| `core/services/intelligence/` | `RecommendationEngine`, `MetricsCalculator`, `PatternAnalyzer`, trend functions |
| `core/models/graph/path_aware_types.py` | Path-aware cross-domain context types |
| `core/models/graph_context.py` | `GraphContext` |
| `core/ports/intelligence_protocols.py` | `KnowledgeIntelligenceOperations` |
| `adapters/inbound/route_factories/intelligence_route_factory.py` | `IntelligenceOperations`, `PerformanceAnalyticsOperations`, `IntelligenceRouteFactory` |
| `core/services/activity_domain_config.py` | `create_common_sub_services()`, `intelligence_class` |
| `core/services/{domain}/{domain}_intelligence_service.py` | The nine services |

## Related Skills

- **[base-ai-service](../base-ai-service/SKILL.md)** — the AI tier
- **[user-context-intelligence](../user-context-intelligence/SKILL.md)** — the cross-domain hub
- **[activity-domains](../activity-domains/SKILL.md)** — the facades that hold `.intelligence`
- **[result-pattern](../result-pattern/SKILL.md)** — `Result[T]`
- **[neo4j-cypher-patterns](../neo4j-cypher-patterns/SKILL.md)** — where queries are written

## Deep Dive Resources

- [INTELLIGENCE_SERVICES_INDEX.md](/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md) — the inventory
- [SERVICE_CONSOLIDATION_PATTERNS.md](/docs/patterns/SERVICE_CONSOLIDATION_PATTERNS.md) — facades and sub-services
- [SERVICE_DECOMPOSITION_RULE.md](/docs/patterns/SERVICE_DECOMPOSITION_RULE.md) — when to extract a mixin
- [ADR-024](/docs/decisions/ADR-024-base-intelligence-service-migration.md) — the analytics / AI separation
- [ADR-031](/docs/decisions/ADR-031-baseservice-mixin-decomposition.md) — mixin decomposition
- [ADR-080](/docs/decisions/ADR-080-auradb-three-horizon-strategy.md) — the knowledge-health gauge

## See Also

- [QUICK_REFERENCE.md](QUICK_REFERENCE.md) — locations, imports, signatures
- [PATTERNS.md](PATTERNS.md) — worked examples from the live services
- [PROTOCOL_INTEGRATION.md](PROTOCOL_INTEGRATION.md) — the protocols and the route factory
