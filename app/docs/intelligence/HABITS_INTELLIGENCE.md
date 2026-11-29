---
updated: 2026-11-29
---

# HabitsIntelligenceService - Streak Pattern Analysis & Habit Formation

## Overview

**Architecture:** Extends `BaseRelationshipAnalyticsService[HabitsOperations, Habit]` via mixin decomposition (April 2026)
**Location:** `/core/services/habits/` — 4 files:

| File | Contents |
|------|----------|
| `habits_intelligence_service.py` | Shell: `__init__` + 3 protocol delegation methods (label attrs resolved via `DomainConfig`); `analyze_learning_patterns()` — delegates to `KnowledgePatternAnalyzer` (June 2026, #368). Route: `GET /api/habits/knowledge-patterns` |
| `_behavioral_signals_mixin.py` | `analyze_habit_performance`, `get_habit_knowledge_reinforcement`, `get_habit_goal_support`, and private helpers |
| `_dual_track_mixin.py` | `assess_consistency_dual_track`, `_calculate_system_consistency`, gap insights/recommendations, `get_zpd_knowledge_signals` |

**Service Name:** `habits.intelligence`

---

## Purpose

HabitsIntelligenceService transforms habit execution data into behavioral insights and learning reinforcement analytics. It analyzes streak patterns, calculates consistency scores, tracks knowledge reinforcement through practice, evaluates goal support contributions, and provides habit formation recommendations.

---

## Core Methods

### Method 1: get_with_context() (shared mechanism B)

**Purpose:** Get habit with full graph context using pure Cypher graph intelligence.
Inherited from the shared `core/services/intelligence/_CoreIntelligenceMixin` —
routes through `self.relationships.get_with_context` (registry-sourced edge vocabulary).

**Signature:**
```python
async def get_with_context(
    self,
    uid: str,
    depth: int = 2
) -> Result[tuple[Habit, GraphContext]]:
```

**Parameters:**
- `uid` (str) - Habit UID
- `depth` (int, default=2) - Graph traversal depth

**Returns:**
```python
(habit, graph_context)  # Tuple
```

**Query Selection:**
- **PRACTICE** → Knowledge reinforcement tracking
- **HIERARCHICAL** → Goal support analysis
- **RELATIONSHIP** → Habit ecosystem connections
- **Default** → Knowledge practice context

**Example:**
```python
result = await habits_service.intelligence.get_with_context(
    uid="habit_001",
    depth=2
)

if result.is_ok:
    habit, graph_context = result.value
    print(f"Habit: {habit.name}")

    # Extract cross-domain insights
    knowledge = graph_context.get_nodes_by_domain(Domain.KNOWLEDGE)
    goals = graph_context.get_nodes_by_domain(Domain.GOALS)
    tasks = graph_context.get_nodes_by_domain(Domain.TASKS)

    print(f"Reinforces {len(knowledge)} knowledge areas")
    print(f"Supports {len(goals)} goals")
```

**Dependencies:**
- GraphIntelligenceService (REQUIRED - uses `@requires_graph_intelligence` decorator)
- Graph context via mechanism B: inherits `get_with_context` from the shared `_CoreIntelligenceMixin` (routes to `self.relationships.get_with_context`, registry-sourced from the domain config)

**Performance:**
- Old approach: ~250ms (3-5 separate queries)
- New approach: ~30ms (single APOC query)
- 8-10x faster with single database round trip

---

### Method 2: analyze_habit_performance()

**Purpose:** Analyze habit with knowledge reinforcement and goal support using comprehensive performance analysis. Provides insights into streak score, consistency metrics, reinforcement effectiveness, and actionable recommendations.

**Signature:**
```python
async def analyze_habit_performance(
    self,
    uid: str,
    min_confidence: float = 0.7
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Habit UID
- `min_confidence` (float, default=0.7) - Minimum confidence for graph relationships

**Returns:**
```python
{
    "habit": Habit(...),
    "performance": {
        "knowledge_reinforced": [{"uid": "ku.python-basics"}, ...],
        "supporting_goals": [{"uid": "goal_001"}, ...],
        "streak_score": 0.85,
        "reinforcement_effectiveness": 3.4,   # knowledge areas × adherence; None = no rate yet
        "success_rate": 0.85,                 # the derived adherence (None = no rate yet)
        "total_knowledge_areas": 4,
        "total_goals_supported": 2
    },
    "insights": {
        "high_reinforcement": True,
        "goal_aligned": True,
        "knowledge_builder": True
    },
    "recommendations": {
        "maintain_consistency": False,
        "expand_knowledge_links": False,
        "align_with_more_goals": False
    },
    "metrics": {
        "knowledge_reinforcement_count": 4,
        "goal_support_count": 2,
        "has_goal_connection": True,
        "is_knowledge_builder": True,
        "integration_score": 0.67
    }
}
```

**Example:**
```python
result = await habits_service.intelligence.analyze_habit_performance("habit_001")

if result.is_ok:
    analysis = result.value
    perf = analysis["performance"]

    print(f"Streak: {perf['streak_score']:.0%}")
    print(f"Reinforces {perf['total_knowledge_areas']} knowledge areas")
    print(f"Supports {perf['total_goals_supported']} goals")
    if perf["success_rate"] is not None:
        print(f"Adherence: {perf['success_rate']:.0%}")

    if analysis["insights"]["high_reinforcement"]:
        print("This is a highly effective learning habit!")
```

**Dependencies:**
- HabitsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED — the service is built on `BaseRelationshipAnalyticsService`)
- Uses the canonical typed reader `get_cross_domain_context_typed` via
  `BaseAnalyticsService._analyze_entity_with_typed_context` (path-aware context)
- Uses `calculate_habit_integration_metrics()` for habit-integration metrics

**Performance Metrics Calculation:**
- `streak_score` = current_streak / best_streak (0.0-1.0)
- `success_rate` = `habit.success_rate`, the derived adherence (`None` = no rate yet)
- `reinforcement_effectiveness` = knowledge_count × success_rate (`None` with no rate)
- `high_reinforcement` = reinforcement_effectiveness > 5.0 (False with no rate)
- `maintain_consistency` = success_rate < 0.7, measured only

---

### Method 3: get_habit_knowledge_reinforcement()

**Purpose:** Analyze how this habit reinforces knowledge through practice. Tracks practice frequency, calculates effectiveness scores, analyzes mastery progression, and identifies learning opportunities.

**Signature:**
```python
async def get_habit_knowledge_reinforcement(
    self,
    uid: str,
    depth: int = 2,
    min_confidence: float = 0.7
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Habit UID
- `depth` (int, default=2) - Graph traversal depth
- `min_confidence` (float, default=0.7) - Minimum confidence for relationships

**Returns:**
```python
{
    "habit": Habit(...),
    "knowledge_reinforcement": {
        "reinforced_knowledge": [{"uid": "ku.python-basics"}, ...],
        "practice_frequency": "daily",
        "practice_effectiveness_score": 7.5,
        "mastery_progression": [
            {
                "knowledge_uid": "ku.python-basics",
                "title": "Python Basics",
                "practice_count": 42,
                "estimated_mastery": 0.75
            }
        ],
        "knowledge_coverage": 0.4
    },
    "learning_analysis": {
        "primary_knowledge_areas": ["ku.python-basics", "ku.fasthtml-intro"],
        "skill_development_rate": 0.75,
        "learning_consistency": 0.85
    },
    "metrics": {
        "knowledge_reinforcement_count": 4,
        "is_knowledge_builder": True,
        "integration_score": 0.67
    }
}
```

**Example:**
```python
result = await habits_service.intelligence.get_habit_knowledge_reinforcement("habit_001")

if result.is_ok:
    analysis = result.value
    kr = analysis["knowledge_reinforcement"]

    print(f"Reinforces {len(kr['reinforced_knowledge'])} areas")
    print(f"Practice frequency: {kr['practice_frequency']}")
    print(f"Effectiveness: {kr['practice_effectiveness_score']:.1f}/10")
    print(f"Knowledge coverage: {kr['knowledge_coverage']:.0%}")

    print("\nMastery Progression:")
    for progress in kr["mastery_progression"]:
        print(f"  {progress['knowledge_uid']}: {progress['estimated_mastery']:.0%}")
```

**Dependencies:**
- HabitsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- Uses CrossDomainContextService (Phase 3)

**Practice Effectiveness Calculation:**
```
base_score = success_rate × 5.0          # absent (0) when the habit has no rate yet
knowledge_bonus = min(3.0, knowledge_count × 0.5)
streak_bonus = min(2.0, (streak / 30.0) × 2.0)
practice_effectiveness = base_score + knowledge_bonus + streak_bonus
```

**Mastery Progression:**
- `practice_count` = current_streak (number of consecutive completions)
- `estimated_mastery` = min(1.0, practice_effectiveness × 0.1)

---

### Method 4: get_habit_goal_support()

**Purpose:** Analyze how this habit supports user's goals. Evaluates contribution strength to each goal, calculates goal alignment score, assesses progress impact, and provides optimization recommendations.

**Signature:**
```python
async def get_habit_goal_support(
    self,
    uid: str,
    depth: int = 2,
    min_confidence: float = 0.7
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `uid` (str) - Habit UID
- `depth` (int, default=2) - Graph traversal depth
- `min_confidence` (float, default=0.7) - Minimum confidence for relationships

**Returns:**
```python
{
    "habit": Habit(...),
    "goal_support": {
        "supported_goals": [{"uid": "goal_001"}, {"uid": "goal_002"}],
        "goal_contributions": [
            {
                "goal_uid": "goal_001",
                "goal_title": "goal_001",
                "contribution_strength": 1.7,   # adherence × 2; None = no rate yet
                "estimated_impact": "high"      # "unknown" with no rate
            }
        ],
        "alignment_score": 3.4,                 # goals × 2 × adherence; None = no rate yet
        "total_goals_supported": 2,
        "primary_goal": {"uid": "goal_001"}
    },
    "impact_analysis": {
        "high_impact": False,
        "goal_aligned": True,
        "consistency_matters": True
    },
    "recommendations": {
        "increase_frequency": False,
        "link_more_goals": False,
        "maintain_consistency": True
    },
    "metrics": {
        "goal_support_count": 2,
        "has_goal_connection": True,
        "integration_score": 0.67
    }
}
```

**Example:**
```python
result = await habits_service.intelligence.get_habit_goal_support("habit_001")

if result.is_ok:
    analysis = result.value
    gs = analysis["goal_support"]

    print(f"Supports {gs['total_goals_supported']} goals")
    print(f"Alignment: {gs['alignment_score']:.1f}/10")

    for contrib in gs["goal_contributions"]:
        print(f"\nGoal: {contrib['goal_uid']}")
        print(f"  Contribution strength: {contrib['contribution_strength']:.2f}")
        print(f"  Impact: {contrib['estimated_impact']}")

    if analysis["impact_analysis"]["consistency_matters"]:
        print("\nConsistency is critical for this habit!")
```

**Dependencies:**
- HabitsOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- Uses CrossDomainContextService (Phase 3)

**Goal Contribution Calculation:**
```
rate = habit.success_rate                 # the derived adherence; None = no rate yet
contribution_strength = rate × 2.0        # 0-2 scale; None with no rate
estimated_impact = "unknown" if rate is None
                 | "high"    if rate > 0.7
                 | "medium"  if rate > 0.4
                 | "low"     otherwise
```

**Alignment Score Calculation:**
```
alignment_score = min(10.0, goal_count × 2.0 × rate)   # None with no rate
```

**Impact Analysis:**
- `high_impact` = alignment_score > 7.0 (False with no rate)
- `goal_aligned` = has_goal_connection (from metrics)
- `consistency_matters` = rate > 0.7 (False with no rate)
- recommendations `increase_frequency` (rate < 0.5) and `maintain_consistency` (rate ≥ 0.7)
  read a measured rate only

---

### Method 5: assess_consistency_dual_track() (ADR-030)

**Purpose:** Compare the user's self-assessed consistency with one habit to the consistency the system measures on it, generating perception gap analysis and personalized insights.

**Signature:**
```python
async def assess_consistency_dual_track(
    self,
    habit_uid: str,
    user_uid: UserUID,
    user_consistency_level: ConsistencyLevel,
    user_evidence: str,
    user_reflection: str | None = None,
) -> Result[DualTrackResult[ConsistencyLevel]]:
```

**Parameters:**
- `habit_uid` (str) - The habit assessed
- `user_uid` (str) - User identifier
- `user_consistency_level` (ConsistencyLevel) - User's self-assessed consistency level
- `user_evidence` (str) - User's evidence for their assessment
- `user_reflection` (str, optional) - User's optional reflection

**Returns:**
```python
DualTrackResult[ConsistencyLevel](
    entity_uid="habit_8c2e5a90d14f7b36",
    entity_type="habit",

    # USER-DECLARED (Vision)
    user_level=ConsistencyLevel.ROCK_SOLID,
    user_score=1.0,
    user_evidence="I never miss my morning reading",
    user_reflection="I'm very disciplined with this routine",

    # SYSTEM-CALCULATED (Action)
    system_level=ConsistencyLevel.BUILDING,
    system_score=0.56,  # 0.6 × 0.6 + 0.1 + 0.1
    system_evidence=(
        "Success rate: 60%",
        "Current streak: 8 days",
        "Best streak: 14 days",
        "Building momentum (7+ day streak)",
    ),

    # GAP ANALYSIS
    perception_gap=0.44,
    gap_direction="user_higher",

    # INSIGHTS
    insights=(
        "Your self-assessment is more positive than your habit data suggests (gap: 44%). "
        "Consider: Are you remembering completions that weren't tracked?",
        "This significant gap may indicate memory bias - we often remember doing things "
        "more consistently than we actually did. The data helps ground our perception.",
    ),
    recommendations=(
        "Trust the data - it provides an objective view of your consistency.",
        "Consider setting reminders to help bridge the gap between intention and action.",
    ),
)
```

**ConsistencyLevel Enum:**
```python
class ConsistencyLevel(StrEnum):      # core/models/enums/activity_enums.py
    ROCK_SOLID = "rock_solid"      # to_score 1.0;  from_score >= 0.9
    CONSISTENT = "consistent"      # 0.8;           >= 0.7
    BUILDING = "building"          # 0.6;           >= 0.5
    INCONSISTENT = "inconsistent"  # 0.35;          >= 0.25
    STRUGGLING = "struggling"      # 0.15;          below

    def to_score(self) -> float: ...
    @classmethod
    def from_score(cls, score: float) -> ConsistencyLevel: ...
```

**System Metrics Used** (`_calculate_system_consistency`, `habits/_dual_track_mixin.py`), on the habit with its derived adherence:

`score = min(1.0, success_rate × 0.6 + streak term + 0.1)`, then `ConsistencyLevel.from_score(score)`
- `success_rate`: the habit's derived rate; its term is 0 while the habit has no rate yet
- streak term: +0.2 at a current streak of 21 days or more, +0.1 at 7 or more, −0.1 when the
  streak is 0 after completions, otherwise 0
- a floor of 0.5 while the habit has no rate yet, or has fewer than five completions (early stage)

The example above: `0.6 × 0.6 + 0.1 (an 8-day streak) + 0.1 = 0.56` → BUILDING.

**Example:**
```python
from core.models.enums.activity_enums import ConsistencyLevel

result = await habits_service.intelligence.assess_consistency_dual_track(
    habit_uid=habit.uid,
    user_uid="user_5f2c8e1a9b3d7046",
    user_consistency_level=ConsistencyLevel.ROCK_SOLID,
    user_evidence="I never miss my morning reading",
    user_reflection="I'm very disciplined with this routine",
)

if result.is_ok:
    assessment = result.value
    print(f"User perception: {assessment.user_level.value}")
    print(f"System measurement: {assessment.system_level.value}")

    if assessment.is_self_aware():
        print("Accurate self-assessment!")
    else:
        print(f"Perception gap: {assessment.perception_gap:.0%}")
```

**Dependencies:**
- HabitsOperations backend (REQUIRED)
- Uses `BaseAnalyticsService._dual_track_assessment()` template, which stores each
  assessment as a check-in on the habit (`dual_track_checkins`)

**Route:** the habit detail page's Self-Assessment section,
```
POST /habits/dual-track/results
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
- `self.backend` - HabitsOperations (REQUIRED)
- `self.graph_intel` - GraphIntelligenceService (REQUIRED for graph methods)
- `self.relationships` - UnifiedRelationshipService (REQUIRED — never `None`, typed by `BaseRelationshipAnalyticsService`)

**Domain-Specific Attributes:**
- `self.relationships` - UnifiedRelationshipService backing the inherited mechanism-B `get_with_context` (registry-sourced graph context)

**Logging:**
```python
self.logger.info("Message")  # Logs to: skuel.intelligence.habits.intelligence
```

---

## Integration with HabitsService

### Facade Access

```python
# HabitsService creates intelligence internally
habits_service = HabitsService(
    backend=habits_backend,
    graph_intel=graph_intelligence,
    completions_backend=habit_completions_backend,
    cross_domain_query=cross_domain_query,
    activity_knowledge_intelligence=activity_knowledge_intelligence,
    event_bus=event_bus,
)

# Access via .intelligence attribute
result = await habits_service.intelligence.analyze_habit_performance(
    uid="habit_001"
)
```

---

## Domain-Specific Features

### Streak Pattern Analysis

HabitsIntelligenceService excels at **analyzing consistency patterns** through:

**Streak Metrics:**
- `current_streak` - Consecutive successful completions
- `best_streak` - All-time highest streak
- `streak_score` - Current vs best (0.0-1.0)

**Consistency Is the Derived Adherence:**
```python
rate = habit.success_rate
# completions in the trailing window over what the cadence expects there
# (core/models/habit/adherence.py); None when the habit has no rate yet
```
There is no second consistency score: every formula in this service reads the rate, and a habit
with no rate yet gets `None` (or "unknown"), never 0.0. A keystone habit is an identity habit
(`is_identity_habit`); nothing else promotes one.

**Pattern Detection:**
- At risk is one definition, `habit_at_risk`: an active habit overdue for its own cadence, or with
  adherence under 0.5 once at least three completions were due
- Detects "broken" streaks requiring restart
- Tracks "building momentum" patterns (improving consistency)

### Knowledge Reinforcement Through Practice

Unique capability: **Quantifying learning impact of habit practice**

**Reinforcement Tracking:**
```
REINFORCES_KNOWLEDGE relationships → Knowledge areas being practiced
practice_frequency → How often habit executed
practice_effectiveness → Quality of reinforcement (0-10 scale)
mastery_progression → Estimated skill development over time
```

**Effectiveness Formula:**
```
base_score = consistency × 5.0                 # 0-5 from consistency
knowledge_bonus = min(3.0, knowledge_count × 0.5)  # 0-3 from breadth
streak_bonus = min(2.0, (streak / 30.0) × 2.0)    # 0-2 from persistence
total_effectiveness = base_score + knowledge_bonus + streak_bonus  # 0-10
```

**Mastery Estimation:**
- `practice_count` = current_streak (repetitions)
- `estimated_mastery` = min(1.0, effectiveness × 0.1)
- Caps at 100% to prevent unrealistic projections

### Goal Support Contribution Analysis

**Contribution Metrics:**
```
contribution_strength = success_rate × 2.0  # 0-2 scale per goal; None with no rate
alignment_score = goal_count × 2.0 × success_rate  # 0-10 overall; None with no rate
```

**Criticality Classification:**
- `high_impact` - alignment_score > 7.0 (critical to goal success)
- `goal_aligned` - has_goal_connection (supports at least one goal)
- `consistency_matters` - consistency > 0.7 (high consistency required)

**Recommendations:**
```
increase_frequency: consistency < 0.5
link_more_goals: goal_count < 2
maintain_consistency: consistency >= 0.7
```

### Cross-Domain Context Integration

Uses the path-aware `HabitCrossContext`
(`core/models/graph/path_aware_types.py`) for type-safe, distance/strength-aware
relationship access — built by the canonical typed reader
(`get_cross_domain_context_typed`) and consumed via
`BaseAnalyticsService._analyze_entity_with_typed_context`:

```python
@dataclass(frozen=True)
class HabitCrossContext:
    goals: list[PathAwareGoal]
    knowledge: list[PathAwareKnowledge]
    principles: list[PathAwarePrinciple]
    prerequisites: list[PathAwareHabit]
    # ... distance/strength rollups: max_path_depth, avg_strength(), ...
```

**Habit-integration Metrics (calculate_habit_integration_metrics):**
- `knowledge_reinforcement_count` - Number of KUs reinforced
- `goal_support_count` - Number of goals supported
- `has_goal_connection` - Boolean flag
- `is_knowledge_builder` - Boolean flag (reinforces knowledge)
- `integration_score` - Overall integration level (0.0-1.0)
- `cascade_impact` / `path_aware_context` - rich path-aware rollups

---

## Testing

### Example Test
```python
from unittest.mock import Mock
from core.services.habits.habits_intelligence_service import HabitsIntelligenceService
from core.services.base_analytics_service import BaseRelationshipAnalyticsService

# Create mock services
backend = Mock()
graph_intel = Mock()
relationships = Mock()

# Instantiate service — relationship_service and cross_domain_query are required
service = HabitsIntelligenceService(
    backend=backend,
    relationship_service=relationships,
    cross_domain_query=Mock(),
    graph_intel=graph_intel,
)

# Verify initialization
assert service._service_name == "habits.intelligence"
assert isinstance(service, BaseRelationshipAnalyticsService)
assert service.backend == backend
assert service.graph_intel == graph_intel
assert service.relationships == relationships
```

---

---

## get_zpd_knowledge_signals() (ZPD Bridge — March 2026)

**Purpose:** Extract knowledge reinforcement signals for ZPDService consumption. Queries `REINFORCES_KNOWLEDGE` edges on the user's active habits and computes per-KU reinforcement strength.

**Signature:**
```python
async def get_zpd_knowledge_signals(
    self, user_uid: UserUID
) -> Result[dict[str, Any]]:
```

**Returns:**
```python
{
    "reinforced_ku_uids": list[str],            # KUs reinforced by active habits
    "reinforcement_strength": dict[str, float], # ku_uid → 0.0-1.0 (streak + success rate blend)
    "at_risk_ku_uids": list[str],               # KUs whose reinforcing habit is at risk
                                                # (habit_at_risk — the one definition)
}
```

**Strength formula:** `(min(streak/30, 1.0) × 0.5) + (success_rate × 0.5)`; a habit with no rate
yet reinforces on its streak alone (`min(streak/30, 1.0)`). The rate is derived in
`CrossDomainQueryService.get_habit_knowledge_reinforcement` from the window completion stamps the
statement projects — never read off the node.

**Consumed by:** `ZPDService.assess_zone()` — reinforced KUs count toward current_zone scoring.

**See:** `core/services/zpd/zpd_service.py`

---

## See Also

- `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md` - Master index
- `/docs/decisions/ADR-024-base-intelligence-service-migration.md` - BaseAnalyticsService pattern
- `/core/services/base_analytics_service.py` - Base implementation
- `/core/services/habits_service.py` - HabitsService facade
- `/core/services/habits/habits_planning_service.py` - Context-aware planning (January 2026)
- `/core/services/habits/habits_scheduling_service.py` - Smart scheduling (January 2026)
- `/core/services/relationships/_intelligence_mixin.py` - Typed cross-domain context reader (`get_cross_domain_context_typed`, consumed via `BaseAnalyticsService._analyze_entity_with_typed_context`)
- `/core/models/habit/habit.py` - Habit domain model
- `/docs/domains/habits.md` - Habits domain documentation
