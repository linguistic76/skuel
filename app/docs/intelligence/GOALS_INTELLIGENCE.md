---
updated: 2026-12-24
---

# GoalsIntelligenceService - Progress Forecasting & Predictive Analytics

## Overview

**Architecture:** Extends `BaseRelationshipAnalyticsService[GoalsOperations, Goal]`
**Location:** `/core/services/goals/goals_intelligence_service.py` (shell ~100 lines)
**Service Name:** `goals.intelligence`

**File Structure (decomposed April 2026):**
| File | Responsibility |
|------|---------------|
| `goals_intelligence_service.py` | Shell: `__init__` + dataclasses (`GoalPrediction`, `HabitImpactAnalysis`); label attrs resolved via `DomainConfig`; `analyze_learning_patterns()` — delegates to `KnowledgePatternAnalyzer` (June 2026, #368). Route: `GET /api/goals/knowledge-patterns` |
| `_analytics_mixin.py` | `get_performance_analytics`, `get_domain_insights`, `get_goal_progress_dashboard`, `_generate_progress_recommendations`, `get_goal_completion_forecast`, `get_goal_learning_requirements` |
| `_predictive_mixin.py` | `predict_goal_success`, `analyze_habit_impact`, `assess_goal_risk`, `run_scenario_analysis` + all `_calculate_*` / `_identify_*` / `_determine_*` private helpers |
| `_dual_track_mixin.py` | `assess_progress_dual_track`, `_calculate_system_progress`, `_progress_level_to_score`, `_generate_progress_gap_*` |

**Related:** `GoalEventHandlerService` (`/core/services/goals/goal_event_handler_service.py`) — fire-and-forget reactive handlers; persists `COMPLETION_PATTERN` (abandonment, milestones) and `IMBALANCE_DETECTED` (progress stalls) insights to InsightStore (March 2026).

---

## Purpose

GoalsIntelligenceService provides comprehensive goal intelligence combining graph-based context analysis with predictive analytics. It forecasts goal completion, analyzes habit impact, generates progress dashboards, and identifies learning requirements through semantic graph traversal and statistical modeling.

**Version:** 3.0.0 (Analytics merge from GoalAnalyticsService, November 2025)

---

## Core Methods

### Method 1: get_with_context() (shared mechanism B)

**Purpose:** Get goal with full graph context using pure Cypher graph intelligence.
Inherited from the shared `core/services/intelligence/_CoreIntelligenceMixin` —
routes through `self.relationships.get_with_context` (registry-sourced edge vocabulary).

**Signature:**
```python
async def get_with_context(
    self,
    uid: str,
    depth: int = 2
) -> Result[tuple[Goal, GraphContext]]:
```

**Parameters:**
- `uid` (str) - Goal UID
- `depth` (int, default=2) - Graph traversal depth

**Returns:**
```python
(goal, graph_context)  # Tuple
```

**Query Selection:**
- **HIERARCHICAL** → Supporting activities and milestones
- **PREREQUISITE** → Required knowledge and learning paths
- **AGGREGATION** → Progress tracking across all activities
- **Default** → Comprehensive goal ecosystem

**Example:**
```python
result = await goals_service.intelligence.get_with_context(
    uid="goal_001",
    depth=2
)

if result.is_ok:
    goal, graph_context = result.value
    print(f"Goal: {goal.title}")
    print(f"Graph nodes: {len(graph_context.all_nodes)}")
    print(f"Graph relationships: {len(graph_context.all_relationships)}")
```

**Dependencies:**
- GraphIntelligenceService (REQUIRED - uses `@requires_graph_intelligence` decorator)
- Graph context via mechanism B: inherits `get_with_context` from the shared `_CoreIntelligenceMixin` (routes to `self.relationships.get_with_context`, registry-sourced from the domain config)

---

### Method 2: get_goal_progress_dashboard()

**Purpose:** Generate comprehensive goal progress dashboard with supporting activities, habit metrics, learning paths, and actionable recommendations.

**Signature:**
```python
async def get_goal_progress_dashboard(
    self,
    uid: str,
    min_confidence: float = 0.7
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Goal UID
- `min_confidence` (float, default=0.7) - Minimum confidence for graph relationships

**Returns:**
```python
{
    "goal": Goal(...),
    "progress": {
        "percentage": 45.0,
        "status": "active",
        "is_on_track": True,
        "target_date": "2026-03-01",
        "days_remaining": 52
    },
    "supporting_activities": {
        "tasks": [{"uid": "task_001"}, ...],
        "habits": [{"uid": "habit_001"}, ...],
        "learning_paths": [{"uid": "lp.python-basics"}, ...],
        "total_contributions": 8,
        "completed_contributions": 3,
        "active_habits": 2
    },
    "contributions": {
        "contribution_progress": 37.5,
        "habit_contribution": 80.0,
        "learning_contribution": 33.3
    },
    "insights": {
        "needs_more_tasks": False,
        "needs_habit_support": False,
        "has_learning_gaps": True,
        "on_track": True
    },
    "recommendations": [
        "Develop learning paths for required knowledge areas",
        "Focus on completing more supporting tasks to advance progress"
    ],
    "metrics": {
        "task_support_count": 8,
        "habit_support_count": 2,
        "support_coverage": 0.65,
        "has_habit_system": True,
        "has_curriculum_alignment": False,
        "knowledge_requirement_count": 3
    }
}
```

**Two sets, two questions.** The payload reports the goal's tasks in a neighbourhood and its
contributions in a tally, and the two are not the same set:

- `supporting_activities.tasks` / `habits` and `metrics.task_support_count` / `habit_support_count`
  are the **neighbourhood** — the entities the path-aware context reaches at `min_confidence`.
- `supporting_activities.total_contributions` / `completed_contributions` and
  `contributions.contribution_progress` are the **progress tally** — the goal owner's tasks and
  events that `CONTRIBUTES_TO_GOAL` the goal, CANCELLED ones and tasks with
  `completion_updates_goal` false left out, read by `GoalsBackend.get_contribution_tally`. It is the
  statement the recompute writes a TASK_BASED goal's progress from
  (`adapters/persistence/neo4j/query/cypher/goal_tally_queries.py`), and `contribution_progress` is
  the same percentage function (`contribution_progress`): completed over total, `0.0` with no
  counting contribution. Both counts come from the one read, so completed never exceeds total.

A task that opts out of the tally is in the list and in neither count; a contribution below
`min_confidence` is in both counts and not in the list. The tally is read at call time; the stored
`progress.percentage` is written from it by the recompute that `GoalContributionsChanged` triggers
at every door that changes a contribution (`docs/domains/goals.md` § The contribution tally), and
`./dev reconcile-goal-tallies` repairs a goal whose trigger was lost. A goal that is not TASK_BASED
is never written from the tally, so its stored figure and the tally can differ.

**The derived figures** (`core/services/goals/dashboard_figures.py`) are what the owner has done,
never the neighbourhood's size — each over one read the backend makes for the goal:

- `insights.needs_more_tasks` — the tally holds fewer counting contributions than
  `GoalDashboard.MIN_COUNTING_CONTRIBUTIONS` (`core/constants.py`). Three tasks that opt out of
  counting are three neighbours and zero contributions, so the goal still needs tasks.
- `contributions.habit_contribution` — the essentiality-weighted mean adherence of the owner's habits
  that `SUPPORTS_GOAL` the goal, as a percentage. Each habit's adherence is the one read-time
  definition (`habit_adherence`, `core/models/habit/adherence.py`) over the trailing window, from
  the stamps `GoalsBackend.get_supporting_habit_windows` reads under the owner's `OWNS` edge — the
  same stamps the habit's own `success_rate` is derived from. The weight is the edge's
  `essentiality` tier (`HabitEssentiality.get_weight()`, values in `HabitEssentialityWeight`; an
  untagged edge weighs as `supporting`, the tier every link door writes by default). A habit with
  no rate yet is left out of both sides of the mean; `0.0` when no supporting habit has one.
- `contributions.learning_contribution` — the share of the Kus the goal `REQUIRES_KNOWLEDGE` that
  the owner has `MASTERED`, as a percentage (`GoalsBackend.get_required_knowledge_tally`) — the
  per-goal figure the user context carries as `goal_completion_from_graph`, read for one goal.
  `0.0` when the goal requires nothing.

**Example:**
```python
result = await goals_service.intelligence.get_goal_progress_dashboard("goal_001")

if result.is_ok:
    dashboard = result.value
    progress = dashboard["progress"]
    print(f"Progress: {progress['percentage']}%")
    print(f"Days remaining: {progress['days_remaining']}")

    for rec in dashboard["recommendations"]:
        print(f"Recommendation: {rec}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED — the service is built on `BaseRelationshipAnalyticsService`)
- Uses the canonical typed reader `get_cross_domain_context_typed` via
  `BaseAnalyticsService._analyze_entity_with_typed_context` (path-aware context)
- Uses `calculate_goal_progress_metrics()` for goal-support metrics

---

### Method 3: get_goal_completion_forecast()

**Purpose:** Generate goal completion forecast based on progress rate, task velocity and habit consistency.

**What the velocity figures read:**
- `total_tasks` / `completed_tasks` / `task_completion_velocity` — the goal's progress tally (`GoalsBackend.get_contribution_tally`: the contributions that count toward it, the dashboard's `total_contributions` / `completed_contributions`), not the path-aware neighbourhood, whose task entries carry no status.
- `habit_consistency_score` — the supporting habits' essentiality-weighted adherence as a 0-1 rate (`dashboard_figures.habit_support_adherence`, the dashboard's `habit_contribution` before it is scaled to a percentage); 0.5, neutral, when no supporting habit has a rate yet.
- `risk_factors` / `acceleration_opportunities` count the supporting habits the path-aware context (`GoalCrossContext.habits`) reaches.
- `risk_factors`' "Slow progress rate" line is the goal's pace verdict: its progress is under the share of its time already used (`Goal.is_on_track()`, `core/models/goal/pace.py`). The forecast's `on_track` is a separate figure (active and at 10% or more).

**Signature:**
```python
async def get_goal_completion_forecast(
    self,
    uid: str,
    depth: int = 2,
    min_confidence: float = 0.7
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Goal UID
- `depth` (int, default=2) - Graph traversal depth
- `min_confidence` (float, default=0.7) - Minimum confidence for relationships

**Returns:**
```python
{
    "goal": Goal(...),
    "forecast": {
        "estimated_completion_date": "2026-02-15",
        "confidence_level": "high",
        "on_track": True,
        "days_ahead_or_behind": 5,
        "completion_probability": 0.85
    },
    "velocity_metrics": {
        "current_progress_rate": 2.5,
        "task_completion_velocity": 3.2,
        "habit_consistency_score": 0.78,
        "learning_progress_rate": 0.5
    },
    "timeline_analysis": {
        "target_date": "2026-03-01",
        "days_remaining": 52,
        "required_velocity": 1.8,
        "current_pace": "ahead"
    },
    "risk_factors": [
        "Low habit consistency threatening goal achievement"
    ],
    "acceleration_opportunities": [
        "Increase task completion rate by 25%",
        "Add 1 more supporting habit"
    ],
    "metrics": {
        "task_support_count": 8,
        "habit_support_count": 2,
        "support_coverage": 0.65
    },
    "graph_context": {
        "task_support_count": 8,
        "habit_support_count": 2,
        "support_coverage": 0.65
    }
}
```

**Example:**
```python
result = await goals_service.intelligence.get_goal_completion_forecast("goal_001")

if result.is_ok:
    forecast = result.value
    print(f"Estimated completion: {forecast['forecast']['estimated_completion_date']}")
    print(f"Confidence: {forecast['forecast']['confidence_level']}")
    print(f"Completion probability: {forecast['forecast']['completion_probability']:.0%}")

    print("\nRisk Factors:")
    for risk in forecast["risk_factors"]:
        print(f"  - {risk}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- GoalsProgressService - for velocity calculations (domain-specific)
- `BaseAnalyticsService._analyze_entity_with_typed_context` (path-aware context)

---

### Method 4: get_goal_learning_requirements()

**Purpose:** Analyze goal's learning requirements including required knowledge areas, current mastery status, available learning paths, and knowledge gaps. The three returned blocks are produced by the shared `build_learning_requirements` helper, so the mastery split is **truthful**: when `user_context` is supplied, `mastered_knowledge` holds the requirements the user has mastered (the Kus in `mastered_knowledge_uids`, whatever they score), `knowledge_gaps` the rest, and `ready_to_start` is true when no gap is left (via `PrerequisiteChecker.check_prerequisites`). Context-free callers get every requirement as an open gap. **See:** [PREREQUISITE_CHECKER_PATTERN.md](../patterns/PREREQUISITE_CHECKER_PATTERN.md).

**Signature:**
```python
async def get_goal_learning_requirements(
    self,
    uid: str,
    depth: int = 2,
    min_confidence: float = 0.7,
    user_context: UserContext | None = None,
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Goal UID
- `depth` (int, default=2) - Graph traversal depth
- `min_confidence` (float, default=0.7) - Minimum confidence for relationships
- `user_context` (`UserContext | None`, default=None) - When supplied, the mastery split is real; when None, every requirement is an open gap

**Returns:**
```python
{
    "goal": Goal(...),
    "knowledge_requirements": {
        "required_knowledge": [{"uid": "ku.python-basics"}, ...],
        "mastered_knowledge": [],
        "knowledge_gaps": [{"uid": "ku.python-basics"}, ...],
        "total_required": 3,
        "total_mastered": 0,
        "mastery_percentage": 0.0
    },
    "learning_paths": {
        "available_paths": [{"uid": "lp.python-basics"}, ...],
        "recommended_path": {"uid": "lp.python-basics"},
        "estimated_learning_time": 6  # hours
    },
    "learning_analysis": {
        "ready_to_start": False,
        "has_prerequisites": True,
        "learning_in_progress": False,
        "knowledge_complete": False
    },
    "recommendations": [
        "Master 3 knowledge areas before starting this goal",
        "Create a learning path to systematically acquire required knowledge"
    ],
    "metrics": {
        "knowledge_requirement_count": 3,
        "learning_path_count": 1,
        "has_curriculum_alignment": True
    },
    "graph_context": {
        "knowledge_requirement_count": 3,
        "learning_path_count": 1,
        "has_curriculum_alignment": True
    }
}
```

**Example:**
```python
result = await goals_service.intelligence.get_goal_learning_requirements("goal_001")

if result.is_ok:
    learning = result.value
    req = learning["knowledge_requirements"]
    print(f"Required knowledge: {req['total_required']}")
    print(f"Mastery: {req['mastery_percentage']}%")

    paths = learning["learning_paths"]
    print(f"Available paths: {len(paths['available_paths'])}")
    print(f"Estimated time: {paths['estimated_learning_time']} hours")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- Uses CrossDomainContextService (Phase 3)

---

### Method 5: predict_goal_success()

**Purpose:** Predict probability of successfully achieving a goal using multiple factors including progress, habit consistency, time remaining, and historical patterns.

**Signature:**
```python
async def predict_goal_success(
    self,
    goal_uid: str,
    lookback_days: int = 30,
) -> Result[GoalPrediction]:
```

**Parameters:**
- `goal_uid` (str) - Goal to analyze
- `lookback_days` (int, default=30) - Days of history to consider

**Cross-domain dependency:** Uses `self.habits_service` (post-wired at bootstrap) to fetch supporting habits from graph relationships. Enhanced analysis when available; works without it.

**Returns:**
```python
GoalPrediction(
    goal_uid="goal_001",
    goal_title="Launch MVP",
    success_probability=0.75,
    predicted_completion_date=date(2026, 2, 28),
    confidence_level="high",
    risk_factors=[
        "Less than 30 days remaining - time pressure high"
    ],
    success_factors=[
        "Ahead of schedule",
        "Strong habit consistency",
        "Over halfway to goal"
    ],
    recommended_actions=[
        "Maintain current momentum",
        "Consider optimizing long habit sessions"
    ],
    trend="improving"
)

# risk_level is a derived property on GoalPrediction:
prediction.risk_level  # "high" (<0.5), "medium" (<0.75), "low" (>=0.75)
```

`risk_factors`' "Behind schedule" line is the goal's pace verdict, not the progress factor: the
goal's progress is under the share of its time already used, by any amount float rounding does
not account for (`Goal.is_on_track()`,
`core/models/goal/pace.py`), whatever the goal's status. A goal with no target date or no start
date is never behind. `risk_level` comes from the success probability and can read "high" for a
goal that is on its pace.

**Example:**
```python
result = await goals_service.intelligence.predict_goal_success(
    goal_uid="goal_001",
    lookback_days=30,
)

if result.is_ok:
    prediction = result.value
    print(f"Success probability: {prediction.success_probability:.0%}")
    print(f"Risk level: {prediction.risk_level}")
    print(f"Predicted completion: {prediction.predicted_completion_date}")
    print(f"Trend: {prediction.trend}")

    print("\nSuccess Factors:")
    for factor in prediction.success_factors:
        print(f"  {factor}")

    print("\nRecommendations:")
    for action in prediction.recommended_actions:
        print(f"  {action}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- `self.habits_service` (post-wired, optional - enhanced analysis if available)

**Merged from GoalAnalyticsService (November 2025):**
This method combines four probability factors using weighted model:
- **Progress factor** (35%) - Current vs expected progress
- **Consistency factor** (35%) - Habit performance
- **Time factor** (15%) - Time pressure
- **Momentum factor** (15%) - Recent trends

---

### Method 6: analyze_habit_impact()

**Purpose:** Analyze the impact of each habit on goal success, identifying critical habits and consistency gaps.

**Signature:**
```python
async def analyze_habit_impact(
    self,
    goal_uid: str,
) -> Result[list[HabitImpactAnalysis]]:
```

**Parameters:**
- `goal_uid` (str) - Goal to analyze

**Cross-domain dependency:** Uses `self.habits_service` (post-wired at bootstrap). Fails with system error if unavailable.

**Returns:**
```python
[
    HabitImpactAnalysis(
        habit_uid="habit_001",
        habit_title="Daily coding practice",
        impact_score=0.72,
        criticality="important",
        current_consistency=0.72,
        required_consistency=0.8,
        consistency_gap=0.08
    ),
    ...
]
```

**Example:**
```python
result = await goals_service.intelligence.analyze_habit_impact(
    goal_uid="goal_001",
)

if result.is_ok:
    analyses = result.value
    for analysis in analyses:
        print(f"Habit: {analysis.habit_title}")
        print(f"  Impact score: {analysis.impact_score:.2f}")
        print(f"  Criticality: {analysis.criticality}")
        print(f"  Current consistency: {analysis.current_consistency:.0%}")
        print(f"  Consistency gap: {analysis.consistency_gap:.0%}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- `self.habits_service` (post-wired, REQUIRED - fails if unavailable)

**Impact Calculation:**
```
impact_score = weight × consistency
criticality = "critical" (weight ≥ 1.5)
            | "important" (weight ≥ 1.0)
            | "supportive" (weight < 1.0)
```

---

### Method 7: assess_goal_risk()

**Purpose:** Assess risk factors for goal achievement. Derives risk level from success probability prediction.

**Signature:**
```python
async def assess_goal_risk(
    self,
    goal_uid: str,
) -> Result[dict[str, Any]]:
```

**Returns:** `{"goal_uid", "risk_level", "risk_factors", "recommended_actions", "trend"}`

Risk level thresholds: `success_probability < 0.5` → "high", `< 0.75` → "medium", `>= 0.75` → "low"

---

### Method 8: run_scenario_analysis()

**Purpose:** Run what-if scenario with adjusted habit consistencies to explore optimization opportunities.

**Signature:**
```python
async def run_scenario_analysis(
    self,
    goal_uid: str,
    consistency_adjustments: dict[str, float],
) -> Result[GoalPrediction]:
```

**Parameters:**
- `goal_uid` (str) - Goal to analyze
- `consistency_adjustments` (dict[str, float]) - Dict of habit_uid → new_consistency (0.0-1.0)

**Cross-domain dependency:** Uses `self.habits_service` (post-wired at bootstrap). Fails with system error if unavailable.

**Returns:**
```python
GoalPrediction(
    goal_uid="goal_001",
    goal_title="Launch MVP (Scenario)",
    success_probability=0.82,
    predicted_completion_date=date(2026, 2, 20),
    confidence_level="medium",
    risk_factors=[],
    success_factors=[],
    recommended_actions=["This is a what-if scenario"],
    trend="stable"
)
```

**Example:**
```python
# Test scenario: Improve habit consistency by 20%
adjustments = {
    "habit_001": 0.85,  # Increase from 0.65 to 0.85
    "habit_002": 0.90,  # Increase from 0.70 to 0.90
}

result = await goals_service.intelligence.run_scenario_analysis(
    goal_uid="goal_001",
    consistency_adjustments=adjustments,
)

if result.is_ok:
    scenario = result.value
    print(f"Scenario success probability: {scenario.success_probability:.0%}")
    print(f"Original completion: 2026-02-28")
    print(f"Scenario completion: {scenario.predicted_completion_date}")
    print(f"Days saved: {(date(2026, 2, 28) - scenario.predicted_completion_date).days}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- `self.habits_service` (post-wired, REQUIRED - fails if unavailable)

**Note:** Adjustments are in-memory only - does not modify actual habit data.

---

### Method 9: assess_progress_dual_track() (ADR-030)

**Purpose:** Compare the user's self-assessed progress on one goal with the progress the system measures on it, generating perception gap analysis and personalized insights.

**Signature:**
```python
async def assess_progress_dual_track(
    self,
    goal_uid: str,
    user_uid: UserUID,
    user_progress_level: ProgressLevel,
    user_evidence: str,
    user_reflection: str | None = None,
) -> Result[DualTrackResult[ProgressLevel]]:
```

**Parameters:**
- `goal_uid` (str) - The goal assessed
- `user_uid` (str) - User identifier
- `user_progress_level` (ProgressLevel) - User's self-assessed progress level
- `user_evidence` (str) - User's evidence for their assessment
- `user_reflection` (str, optional) - User's optional reflection

**Returns:**
```python
DualTrackResult[ProgressLevel](
    entity_uid="goal_3f9a1c27b8e04d65",
    entity_type="goal",

    # USER-DECLARED (Vision)
    user_level=ProgressLevel.STEADY,
    user_score=0.75,
    user_evidence="I'm making steady progress on this goal",
    user_reflection="Feeling confident about reaching my target",

    # SYSTEM-CALCULATED (Action) — 30% done where the timeline expects 55%
    system_level=ProgressLevel.SLOW,
    system_score=0.545,  # 30 ÷ 55
    system_evidence=(
        "Current progress: 30%",
        "Expected progress: 55%",
    ),

    # GAP ANALYSIS
    perception_gap=0.205,  # 0.75 − 0.545
    gap_direction="user_higher",

    # INSIGHTS
    insights=(
        "Your self-assessment is more optimistic than the metrics suggest (gap: 20%). "
        "Consider: Are there recent setbacks not reflected in your perception?",
    ),
    recommendations=(
        "Review your goal milestones and update progress tracking.",
        "Break down remaining work into smaller, trackable tasks.",
    ),
)
```

**ProgressLevel Enum:**
```python
class ProgressLevel(StrEnum):         # core/models/enums/activity_enums.py
    ON_TRACK = "on_track"      # to_score 1.0;  from_score >= 0.85
    STEADY = "steady"          # 0.75;          >= 0.6
    SLOW = "slow"              # 0.5;           >= 0.4
    STALLED = "stalled"        # 0.25;          >= 0.2
    REGRESSING = "regressing"  # 0.1;           below

    def to_score(self) -> float: ...
    @classmethod
    def from_score(cls, score: float) -> ProgressLevel: ...
```

**System Metrics Used** (`_calculate_system_progress`, `goals/_dual_track_mixin.py`):

`score = min(progress ÷ expected × status factor, 1.0)`, then ×0.7 when the goal is overdue,
then `ProgressLevel.from_score(score)`
- progress: the goal's progress percentage
- expected: the share of the days from `start_date` to `target_date` already gone, as a
  percentage (50 when either date is unset); when expected is 0 or less (the start date has
  not passed), `progress ÷ expected` is 1.0 if the goal has any progress and 0.5 if it has none
- status factor: paused 0.7, cancelled 0.2, otherwise 1.0
- overdue: past the target date

The example above: `min(30 ÷ 55 × 1.0, 1.0) = 0.545` → SLOW.

**Example:**
```python
from core.models.enums.activity_enums import ProgressLevel

result = await goals_service.intelligence.assess_progress_dual_track(
    goal_uid=goal.uid,
    user_uid="user_5f2c8e1a9b3d7046",
    user_progress_level=ProgressLevel.STEADY,
    user_evidence="I'm making steady progress on this goal",
    user_reflection="Feeling confident about reaching my target",
)

if result.is_ok:
    assessment = result.value
    if assessment.has_perception_gap():
        print(f"Gap detected: {assessment.gap_direction}")
        print(f"  User thinks: {assessment.user_level.value}")
        print(f"  System shows: {assessment.system_level.value}")
```

**Dependencies:**
- GoalsOperations backend (REQUIRED)
- Uses `BaseAnalyticsService._dual_track_assessment()` template, which stores each
  assessment as a check-in on the goal (`dual_track_checkins`)

**Route:** the goal detail page's Self-Assessment section,
```
POST /goals/dual-track/results
```
(`adapters/inbound/activity_ui_factory.py`).

**See:** [ADR-030: Dual-Track Assessment Pattern](../decisions/ADR-030-dual-track-assessment-pattern.md)

---

## BaseAnalyticsService Features

### Inherited Infrastructure

**Required relationship service:**
- Built on `BaseRelationshipAnalyticsService` — the constructor takes `relationship_service`
  with no default and a type that admits no `None`, so MyPy refuses a caller that leaves it
  out or passes `None`

**Standard Attributes:**
- `self.backend` - GoalsOperations (REQUIRED)
- `self.graph_intel` - GraphIntelligenceService (REQUIRED for graph methods)
- `self.relationships` - UnifiedRelationshipService (REQUIRED — never `None`, typed by `BaseRelationshipAnalyticsService`)

**Domain-Specific Attributes:**
- `self.progress` - GoalsProgressService for velocity calculations
- `self.relationships` - UnifiedRelationshipService backing the inherited mechanism-B `get_with_context` (registry-sourced graph context)

**Logging:**
```python
self.logger.info("Message")  # Logs to: skuel.intelligence.goals.intelligence
```

---

## Integration with GoalsService

### Facade Access

```python
from core.services.goals_service import GoalsService

# GoalsService creates intelligence internally
goals_service = GoalsService(
    backend=goals_backend,
    graph_intel=graph_intelligence,
    cross_domain_query=cross_domain_query,
    activity_knowledge_intelligence=activity_knowledge_intelligence,
    event_bus=event_bus,
)

# Access via .intelligence attribute
result = await goals_service.intelligence.predict_goal_success(
    goal_uid=goal.uid,
    lookback_days=30,
)
```

---

## Domain-Specific Features

### Progress Forecasting

GoalsIntelligenceService excels at **predicting future outcomes** using:
- **Velocity tracking** - Daily progress rate, task completion velocity
- **Habit analysis** - Consistency trends, streak momentum
- **Timeline analysis** - Days remaining, required velocity
- **Statistical modeling** - Weighted factor combination with non-linear scaling

### Predictive Analytics (v3.0.0)

Merged from GoalAnalyticsService (November 2025), provides:

**Success Prediction:**
- Combines 4 factors: progress (35%), consistency (35%), time (15%), momentum (15%)
- Non-linear scaling prevents over-confident predictions
- Caps probability at 95% max, 5% min

**Habit Impact Analysis:**
- Calculates impact_score = weight × consistency
- Identifies critical habits (weight ≥ 1.5)
- Detects consistency gaps (required_consistency - current_consistency)

**Scenario Analysis:**
- What-if modeling with adjusted habit consistencies
- In-memory adjustments (doesn't modify actual data)
- Comparative predictions (original vs scenario)

### Graph-Native Relationships

Uses `GoalRelationships.fetch()` for typed relationship access:
- `supporting_habit_uids` - Habits supporting goal
- `supporting_principle_uids` - Principles supporting goal
- `required_knowledge_uids` - Knowledge needed for goal
- `aligned_learning_path_uids` - Learning paths aligned with goal

It carries no task list: a goal's contributing tasks are read through the registry's
`contributing_tasks` view.

### Canonical Cross-Domain Reader

Uses the single path-aware typed reader
(`UnifiedRelationshipService.get_cross_domain_context_typed` via
`BaseAnalyticsService._analyze_entity_with_typed_context`) with:
- Path-aware `GoalCrossContext` (`core/models/graph/path_aware_types.py`) — typed,
  distance/strength-aware field access
- `calculate_goal_progress_metrics()` - goal-support metrics
- `goal_recommendations()` / `goal_learning_recommendations()` - recommendation generation

---

## Testing

### Unit Tests
```bash
# _PredictiveMixin — forecasting and progress-percent units
uv run python -m pytest tests/unit/services/goals/test_predictive_progress_units.py -v
```

### Integration Tests
```bash
# GoalsIntelligenceService against a real backend
uv run python -m pytest tests/integration/test_convergence_2b_goals_habits.py -v

# Analytics pipeline end to end
uv run python -m pytest tests/integration/test_goals_analytics_pipeline.py -v
```

### Example Test
```python
from unittest.mock import Mock
from core.services.goals.goals_intelligence_service import GoalsIntelligenceService
from core.services.base_analytics_service import BaseRelationshipAnalyticsService

# Create mock services
backend = Mock()
graph_intel = Mock()
relationships = Mock()

# Instantiate service — relationship_service is required (no default)
service = GoalsIntelligenceService(
    backend=backend,
    relationship_service=relationships,
    graph_intel=graph_intel,
)

# Verify initialization
assert service._service_name == "goals.intelligence"
assert isinstance(service, BaseRelationshipAnalyticsService)
assert service.backend == backend
assert service.graph_intel == graph_intel
assert service.relationships == relationships
```

---

## See Also

- `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md` - Master index
- `/docs/decisions/ADR-024-base-intelligence-service-migration.md` - BaseAnalyticsService pattern
- `/core/services/base_analytics_service.py` - Base implementation
- `/core/services/goals_service.py` - GoalsService facade
- `/core/services/goals/goals_progress_service.py` - Velocity calculations
- `/core/services/relationships/_intelligence_mixin.py` - Typed cross-domain context reader (`get_cross_domain_context_typed`, consumed via `BaseAnalyticsService._analyze_entity_with_typed_context`)
