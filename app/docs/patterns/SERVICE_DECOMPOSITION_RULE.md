---
updated: 2026-11-29
---

# Service Decomposition Rule

**Line counts guide and suggest; coherence determines.** The two thresholds in this document
(~350 intelligence / ~700 facade) are **advisory signals**, never extraction mandates:
tripping one triggers a merit check (thin-method ratio, coherent clusters), not automatic
extraction. The determining test is always: **4+ coherent extractable methods whose
extraction genuinely improves the host**. *"Over the threshold but coherent" is a valid,
documented end state* — prefer raising a threshold over forcing a split. Files that tripped
a signal, were merit-checked, and were judged coherent as-is are recorded in
[Deliberately Long](#deliberately-long-judged-2026-07-23--do-not-re-flag) below so future
surveys don't re-flag them.

## Mixin vs Sub-Service Rule

### When to create an Intelligence Mixin

An intelligence service **file exceeding ~350 lines** is the signal to run the merit check;
extract into mixins only when the methods group into coherent analytical concerns:

| Mixin | Contents |
|-------|----------|
| `_core_intelligence_mixin.py` | Per-package wrapper over generic `_CoreIntelligenceMixin[T]` — only where the domain adds real methods (Events/Choices/Principles); Tasks/Goals/Habits inherit the shared mixin directly (domain-named aliases were deleted in the tasks bloat campaign) |
| `_analytics_mixin.py` | Performance dashboards, batch analysis, metrics |
| `_predictive_mixin.py` | Forecasting, success probability, scenario analysis |
| `_behavioral_signals_mixin.py` | Dual-track assessment, ZPD signals, behavioral patterns |
| `_productivity_mixin.py` | TaskKnowledgeAnalyzer delegation (learning patterns, mastery progression, task insights) |

The shell `{domain}_intelligence_service.py` becomes a thin import + delegation class (~150-200 lines). `get_with_context()` is inherited from `_CoreIntelligenceMixin[T]` — services implement only `get_performance_analytics`, `get_domain_insights`, and `__init__`.

**Pattern (established in Goals, April 2026; applied to Tasks and Events, April 2026):**

```python
class TasksIntelligenceService(
    _CoreIntelligenceMixin,   # context retrieval (mechanism B)
    _AnalyticsMixin,          # behavioral + performance analytics
    _ProductivityMixin,       # analytics engine methods
    _DualTrackMixin,          # productivity dual-track assessment
    BaseRelationshipAnalyticsService["TasksOperations", Task],
):
    """Shell: __init__ + protocol methods only."""
```

### When to create a Facade Mixin

A facade **file exceeding ~700 lines** is the signal to run the merit check. Extract only
when BOTH also hold:
1. **4+ methods share a coherent domain theme**, AND
2. The extracted unit is either **reused across domains**, **independently testable**, or **prevents the host file from becoming unreadable**

A facade over the signal that fails this test stays whole and gets a row in
[Deliberately Long](#deliberately-long-judged-2026-07-23--do-not-re-flag) instead.

**Floor rule — prefer inlining when most are true:**
- The file is under ~250 lines
- It has a single consumer
- It mostly delegates to one dependency
- It exists only to satisfy a previous line-count rule
- The reader must open it nearly every time they inspect the host

| Mixin | Theme | Example Methods |
|-------|-------|-----------------|
| `_orchestration_mixin.py` | Multi-service coordination | `create_*_with_context`, attendee management, status transitions |
| `_scheduling_mixin.py` | Time/recurrence operations | `check_conflicts`, `create_recurring_instances` |
| `_completion_mixin.py` | Completion cascade logic | `complete_*_with_cascade`, quality scoring |

**Note:** `_relationship_mixin.py` was **inlined back** into Goals, Tasks, and Choices services (June 2026) — it was a thin single-consumer delegation slice that added MRO complexity without payoff. The graph link methods now live directly on the facade.

**Pattern (applied to Events, April 2026):**

```python
class EventsService(
    _OrchestrationMixin,              # status, attendees, linking, context-aware creation
    _SchedulingMixin,                 # conflict detection, recurring instances
    KnowledgeIntelligenceDelegationMixin,
    BaseService["EventsOperations", Event],
):
    """Shell: __init__ + thin delegation methods (~50) + get_filtered_context."""
```

### When to keep as explicit delegation on the facade

- Thin 1-3 line pass-throughs to a single sub-service
- Methods that don't cluster into a domain-coherent group of 4+
- Any method in a facade below the ~700-line signal
- Any facade over the signal whose methods are mostly thin delegation (see Deliberately Long)

### Sub-service (not a mixin)

A full class with its own backend access, injected as `self.progress`, `self.scheduling`, etc. Create when:
- Operations form a complete functional domain needing independent data access
- Logic exceeds ~200 lines (not just delegation)
- Testable in isolation

## Current State (July 2026)

| Domain | Intelligence Decomposed | Facade Decomposed |
|--------|------------------------|-------------------|
| Tasks  | ✅ `_core_intelligence_mixin`, `_analytics_mixin`, `_productivity_mixin` | `_orchestration_mixin` |
| Goals  | ✅ `_core_intelligence_mixin`, `_analytics_mixin`, `_predictive_mixin`, `_dual_track_mixin` | `_orchestration_mixin` |
| Habits | ✅ 3 mixins | `_completion_mixin`, `_enrichment_mixin`, `_orchestration_mixin` |
| Events | ✅ `_core_intelligence_mixin`, `_analytics_mixin`, `_behavioral_signals_mixin` | `_orchestration_mixin`, `_scheduling_mixin` |
| Choices | ✅ 3 mixins | `_option_management_mixin`, `_enrichment_mixin` |
| Principles | ✅ 3 mixins | `_embodiment_mixin`, `_gravity_mixin`, `_enrichment_mixin` |

Beyond the six domains: `lp/lp_intelligence_service.py` (970 lines) had its directly-implemented path-analysis
block (validation, blockers, optimal path, knowledge scope, practice gaps + the two
module-level helpers serving only that block) extracted July 2026 into
`lp/_path_analysis_mixin.py` (~435 lines). Deliberately NOT extracted: the adaptive
block (3 methods, ~125 lines — below the 250 floor, single-consumer) and the thin
sub-service delegation + content blocks (pass-throughs belong on the facade). The
shell lands ~580 lines — over the advisory 350 signal, coherent, documented (see
Deliberately Long below).
`calendar_optimization_service.py` (975 lines, only 8/27 methods thin) was decomposed
July 2026 along both of its seams: the domain models (2 enums + 6 dataclasses,
~200 lines) moved to `core/models/calendar_optimization.py` (the #791 models-out
motion), and the strategy cluster — the `_apply_optimization_strategy` dispatcher,
its five `_apply_*_strategy` implementations, and the two match-quality scorers only
they consume — moved to `calendar_optimization_strategies.py`
(`_SchedulingStrategiesMixin`, ~300 lines: 8 coherent methods, self-contained, clears
the floor test because it is real computation, not delegation). The same pass deleted
dead residue orphaned by bloat campaign 18's method deletions (`CognitiveLoadType`,
`CognitiveLoadBalance`, `DomainLoadInfo`, `OptimalLoadDistribution`, `HourLoadInfo` —
dataclasses/TypedDicts are outside the bloat detector's scope, so they survived the
method sweep). The shell lands ~540 lines of orchestration + slot/load analysis +
scoring.
`user_service.py` (1040 lines) — a facade whose docstring claimed "zero business
logic" while two clusters had accreted real logic — was decomposed July 2026 into
`user/_admin_lifecycle_mixin.py` (~320 lines: update_role, list_users,
deactivate_user, activate_user, hard_delete_user — admin authorization + the atomic
role-change/deactivation + session-revocation reasoning) and
`user/_context_planning_mixin.py` (~290 lines: get_user_context, _build_user_context,
peek_cached_context, get_rich_unified_context, get_profile_hub_data,
get_daily_work_plan — context building, rich-context cache orchestration, and the
planning-intelligence bridge). Both clusters pass the 4+ coherence test (contrast
tasks_service's 2 fat methods, which failed it). The facade lands ~500 lines of
delegation + wiring — what its docstring always claimed it was.

## Deliberately Long (judged 2026-07-23 — do not re-flag)

Surveyed with line counts + AST thin-method analysis ("thin" = ≤2 non-docstring statements,
pure delegation). Each file tripped a threshold, was merit-checked, and was judged coherent
as-is — the amended rule working as intended. Do not re-flag these in future bloat surveys;
re-open a row only if the file itself starts causing pain.

| File | Lines | Evidence |
|------|-------|----------|
| `core/services/ps_service.py` | 1085 | 91 methods, 78 thin (86%) + 101-line `__init__` — canonical pure-delegation facade |
| `core/services/tasks_service.py` | 1087 | 49/61 methods thin; already has `_OrchestrationMixin`; only 2 fat methods — fails the 4+ coherence test |
| `core/services/ps/ps_intelligence_service.py` | 621 | Pattern-conformant (`_CoreIntelligenceMixin` + `BaseAnalyticsService`); single coherent readiness/practice theme |
| `core/services/lp/lp_intelligence_service.py` | ~580 | Post-split shell (judged 2026-07-24, after `_path_analysis_mixin` extraction): remainder is thin sub-service delegation + the ~125-line adaptive block (below the 250 floor) — coherent as-is |

## Mixin Class Template

A mixin's host decides its shape. A facade mixin declares the facade attributes its methods
read, each with the type the facade gives it; an intelligence mixin inherits the analytics
base its host is built on and declares only what the host sets beyond that base.

### Facade mixin — host `{Domain}Service`

```python
"""
{Theme} Mixin — {Domain}Service
===============================

{One-sentence summary of what this mixin provides}.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

class _{Theme}Mixin:
    """
    {Theme} for {Domain}Service.

    Declares class-level attributes used by these methods so mypy
    resolves them without runtime cost.
    """

    # Populated by {Domain}Service.__init__ / BaseService.
    # Each attribute names the type its host gives it, never `Any`: the mixin does not
    # own the object, but it calls through it, and `Any` leaves every one of those calls
    # unchecked. `backend` takes the host's `core/ports` protocol. Resolve the host by
    # import, not by class name (four different `_AnalyticsMixin` classes exist), and
    # declare only what the mixin's methods read.
    backend: {Domain}Operations
    core: {Domain}CoreService
    logger: FilteringBoundLogger  # structlog.typing — what get_logger returns

    # Facade-method hook: an async facade method satisfies a Callable[..., Awaitable[...]]
    # declaration, so calls from the mixin stay checked against the facade's signature.
    get_entity: Callable[[EntityUID], Awaitable[Result[Entity | None]]]
```

Two tests hold both rules under `core/services/`, each against the sites it names:
`tests/unit/services/test_declaration_only_any.py` refuses any other declaration typed `Any` or
`Any | None` (the two it names are `CommonSubServices` slots, each tagged `# boundary:`), and
`tests/unit/services/test_mixin_declarations_are_read.py` refuses any other declaration no
method of its mixin reads (the five it names are in the ADR-031 `BaseService` mixin family).

### Intelligence mixin — host `{Domain}IntelligenceService`

```python
class _{Theme}Mixin(BaseAnalyticsService[{Domain}Operations, {Model}]):
    """
    {Theme} for {Domain}IntelligenceService.

    Inherits the analytics base its host is built on, so the attributes and
    helpers these methods read carry the base's types; it declares only what
    its host sets beyond the base.
    """

    # Populated by {Domain}IntelligenceService.__init__
    progress: {Domain}ProgressService | None
```

`self.relationships` is optional on `BaseAnalyticsService`. A mixin whose reads need one, and
its host, are built on `BaseRelationshipAnalyticsService[{Domain}Operations, {Model}]` instead:
its constructor takes `relationship_service` with no default and a type that admits no `None`,
and its `relationships` admits no `None`, so MyPy refuses a caller that leaves the service out
and every read is checked against the service itself.
