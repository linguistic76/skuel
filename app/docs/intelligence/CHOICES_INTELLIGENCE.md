---
updated: 2026-11-29
---

# ChoicesIntelligenceService - Decision Support & Impact Analysis

## Overview

**Architecture:** Extends `BaseRelationshipAnalyticsService[ChoicesOperations, Choice]`
**Location:** `/core/services/choices/choices_intelligence_service.py` (shell ~170 lines)
**Service Name:** `choices.intelligence`

**File Structure (decomposed March 2026):**
| File | Responsibility |
|------|---------------|
| `choices_intelligence_service.py` | Shell: `__init__` + 3 protocol delegation methods (label attrs resolved via `DomainConfig`); `analyze_learning_patterns()` — delegates to `KnowledgePatternAnalyzer` (June 2026, #368). Route: `GET /api/choices/knowledge-patterns` |
| `_core_intelligence_mixin.py` | `get_decision_intelligence`, `analyze_choice_impact`; inherits `get_with_context` from `core/services/intelligence/_CoreIntelligenceMixin` |
| `_analytics_mixin.py` | `get_quick_decision_metrics`, `batch_analyze_decision_complexity`, `get_decision_patterns`, `get_choice_quality_correlations`, `get_domain_decision_patterns` |
| `_behavioral_signals_mixin.py` | Dual-track assessment, principle analysis, prediction, life-path contribution, `get_zpd_behavioral_signals` (event handlers migrated to `ChoiceEventHandlerService`, March 2026). Single-domain Cypher migrated to `ChoicesBackend` (March 2026); cross-domain queries (spanning 2+ labels: Choice + Principle adherence, conflict counts) migrated to `CrossDomainQueryService` (April 2026) — mixin contains pure business logic only. |

---

## Purpose

ChoicesIntelligenceService provides comprehensive decision intelligence combining graph-based context analysis with impact assessment. It analyzes cross-domain decision impact, provides decision support with principle alignment, generates risk assessments, and identifies opportunities through semantic graph traversal and cascade analysis.

**Version:** 1.0.0 (Extracted from EnhancedChoicesService, October 2025)

---

## Core Methods

### Method 1: get_with_context() (shared mechanism B)

**Purpose:** Get choice with full graph context using pure Cypher graph intelligence.
Inherited from the shared `core/services/intelligence/_CoreIntelligenceMixin` —
routes through `self.relationships.get_with_context` (registry-sourced edge vocabulary).

**Signature:**
```python
async def get_with_context(
    self,
    uid: str,
    depth: int = 2
) -> Result[tuple[Choice, GraphContext]]:
```

**Parameters:**
- `uid` (str) - Choice UID
- `depth` (int, default=2) - Graph traversal depth

**Returns:**
```python
(choice, graph_context)  # Tuple
```

**Query Selection:**
- **RELATIONSHIP** → Related goals, principles, knowledge
- **HIERARCHICAL** → Decision hierarchy and dependencies
- **AGGREGATION** → Impact analysis across domains
- **Default** → Comprehensive decision ecosystem

**Example:**
```python
result = await choices_service.intelligence.get_with_context(
    uid="choice_001",
    depth=2
)

if result.is_ok:
    choice, graph_context = result.value
    print(f"Choice: {choice.title}")
    print(f"Graph nodes: {len(graph_context.all_nodes)}")

    # Extract cross-domain insights
    goals = graph_context.get_nodes_by_domain(Domain.GOALS)
    principles = graph_context.get_nodes_by_domain(Domain.PRINCIPLES)
    knowledge = graph_context.get_nodes_by_domain(Domain.KNOWLEDGE)

    print(f"Related to {len(goals)} goals")
    print(f"Guided by {len(principles)} principles")
```

**Dependencies:**
- GraphIntelligenceService (REQUIRED - uses `@requires_graph_intelligence` decorator)
- Graph context via mechanism B: inherits `get_with_context` from the shared `_CoreIntelligenceMixin` (routes to `self.relationships.get_with_context`, registry-sourced from the domain config)

**Performance:**
- Old approach: ~220ms (3-4 separate queries)
- New approach: ~28ms (single Pure Cypher query)
- 8x faster with single database round trip

---

### Method 2: get_decision_intelligence()

**Purpose:** Get complete decision intelligence for informed choice-making, including context, impact analysis, decision complexity, and recommendations.

**Signature:**
```python
@requires_graph_intelligence("get_decision_intelligence")
async def get_decision_intelligence(
    self,
    choice_uid: str,
    min_confidence: float = 0.7,
    depth: int = 2
) -> Result[DecisionIntelligence]:
```

**Parameters:**
- `choice_uid` (str) - Choice UID
- `min_confidence` (float, default=0.7) - Minimum confidence for graph relationships
- `depth` (int, default=2) - Graph traversal depth

**Returns:**
```python
DecisionIntelligence(
    choice=Choice(...),
    context=DecisionContext(
        goals=[...],         # List[PathAwareGoal]
        principles=[...],    # List[PathAwarePrinciple]
        knowledge=[...]      # List[PathAwareKnowledge]
    ),
    impact=DecisionImpact(
        tasks=[...],         # List (empty for choices)
        goals=[...],         # Affected goals (AFFECTS_GOAL — polarity-free, no conflict split)
        habits=[...]         # List (empty for choices)
    ),
    decision_analysis=DecisionAnalysis(
        complexity=0.8,      # 0.0-1.0 scale
        confidence_needed="high",
        stake_level="medium"
    ),
    recommendations=DecisionRecommendations(
        gather_more_info=True,
        consult_principles=["Core Value 1", "Core Value 2"],
        consider_impact_on=["goal progress", "habit consistency"],
        improvement_opportunities=["Focus on high-strength goals", ...]
    ),
    graph_context=ChoiceGraphContext(
        cascade_impact=CascadeImpact(...),
        path_aware_context=PathAwareContext(...),
        raw_context={...}
    )
)
```

**Example:**
```python
result = await choices_service.intelligence.get_decision_intelligence("choice_001")

if result.is_ok:
    intelligence = result.value

    # Decision context
    context = intelligence.context
    print(f"Related goals: {len(context.goals)}")
    print(f"Guiding principles: {len(context.principles)}")
    print(f"Required knowledge: {len(context.knowledge)}")

    # Impact analysis
    impact = intelligence.impact
    print(f"Will affect {len(impact.goals)} goals")

    # Decision analysis
    analysis = intelligence.decision_analysis
    print(f"Decision complexity: {analysis.complexity:.1f}/10")
    print(f"Stakes: {analysis.stake_level}")

    # Recommendations
    recs = intelligence.recommendations
    if recs.gather_more_info:
        print("Recommendation: Gather more information before deciding")

    for principle in recs.consult_principles:
        print(f"Consult principle: {principle}")
```

**Dependencies:**
- ChoicesOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED — the service is built on `BaseRelationshipAnalyticsService`)
- Uses CrossDomainContextService for typed context retrieval (Phase 3)
- Uses PathAwareAnalyzer for cascade impact calculation (Phase 4)

**Decision Intelligence Components:**

**Context Analysis:**
- Supporting goals (positively aligned)
- Conflicting goals (potentially opposing)
- Guiding principles (value alignment)
- Required knowledge (information needs)

**Complexity Calculation:**
Uses `choice.calculate_decision_complexity()` domain method, a 0.0-1.0 score:
```python
complexity = min(
    1.0,
    min(0.3, num_options * 0.1)
    + min(0.3, num_criteria * 0.1)
    + min(0.2, num_stakeholders * 0.1)
    + min(0.2, num_constraints * 0.1),
)
```

**Confidence Levels** (`DecisionComplexity` in `core/constants.py`):
- `complexity > 0.7` → "high" confidence needed
- `0.3 ≤ complexity ≤ 0.7` → "medium" confidence needed
- `complexity < 0.3` → "low" confidence needed

`gather_more_info` is set when `complexity > 0.6` and there is knowledge to consult.

**Stake Levels:**
- `total_impact > 10` → "high" stakes
- `3 ≤ total_impact ≤ 10` → "medium" stakes
- `total_impact < 3` → "low" stakes

---

### Method 3: analyze_choice_impact()

**Purpose:** Analyze cross-domain impact of a choice with detailed domain breakdowns, risk assessment, and opportunity identification.

**Signature:**
```python
@requires_graph_intelligence("analyze_choice_impact")
async def analyze_choice_impact(
    self,
    choice_uid: str,
    depth: int = 2,
    min_confidence: float = 0.7
) -> Result[ChoiceImpactAnalysis]:
```

**Parameters:**
- `choice_uid` (str) - Choice UID
- `depth` (int, default=2) - Graph traversal depth
- `min_confidence` (float, default=0.7) - Minimum confidence for relationships

**Returns:**
```python
ChoiceImpactAnalysis(
    choice=Choice(...),
    impact_summary=ImpactSummary(
        total_entities_affected=15,
        domains_affected=["goals", "principles"],
        impact_score=8.5  # 0-10 scale
    ),
    domain_impact=DomainImpactBreakdown(
        goals=DomainImpactDetail(
            affected=[...],      # List[PathAwareGoal]
            count=12,
            severity="high"
        ),
        tasks=DomainImpactDetail(
            affected=[],
            count=0,
            severity="none"
        ),
        habits=DomainImpactDetail(
            affected=[],
            count=0,
            severity="none"
        ),
        principles=DomainImpactDetail(
            affected=[...],      # List[PathAwarePrinciple]
            count=3,
            severity="high"
        )
    ),
    risk_assessment=RiskAssessment(
        risk_level="high",
        risk_factors=[
            "May affect 3 core principles",
            "Impacts 12 goals",
            "High overall impact score"
        ],
        mitigation_suggestions=[
            "Carefully evaluate alignment with principles",
            "Consider phased implementation",
            "Track impact on goal progress"
        ]
    ),
    opportunities=[
        "Opportunity to accelerate multiple goals simultaneously",
        "Opportunity to live more aligned with principles",
        "Focus on high-strength goals (3 connections with path strength > 0.7)"
    ],
    graph_context=ChoiceGraphContext(
        cascade_impact=CascadeImpact(...),
        path_aware_context=PathAwareContext(...),
        raw_context={...}
    )
)
```

**Example:**
```python
result = await choices_service.intelligence.analyze_choice_impact("choice_001")

if result.is_ok:
    impact = result.value

    # Impact summary
    summary = impact.impact_summary
    print(f"Affects {summary.total_entities_affected} entities")
    print(f"Impact score: {summary.impact_score:.1f}/10")
    print(f"Domains: {', '.join(summary.domains_affected)}")

    # Domain breakdown
    domain = impact.domain_impact
    print(f"Goals affected: {domain.goals.count} ({domain.goals.severity})")
    print(f"Principles affected: {domain.principles.count} ({domain.principles.severity})")

    # Risk assessment
    risk = impact.risk_assessment
    print(f"\nRisk level: {risk.risk_level}")
    for factor in risk.risk_factors:
        print(f"  ⚠ {factor}")

    print("\nMitigation:")
    for suggestion in risk.mitigation_suggestions:
        print(f"  → {suggestion}")

    # Opportunities
    print("\nOpportunities:")
    for opp in impact.opportunities:
        print(f"  ✨ {opp}")
```

**Dependencies:**
- ChoicesOperations backend (REQUIRED)
- UnifiedRelationshipService (REQUIRED)
- Uses PathAwareAnalyzer for cascade impact calculation (Phase 4)

**Impact Scoring:**
```python
impact_score = min(10.0,
    (num_goals × 2.5) +
    (num_habits × 2.0) +
    (num_tasks × 1.0) +
    (num_principles × 3.0)
)
```

**Severity Levels:**
- `count > 5` → "high" severity
- `2 < count ≤ 5` → "medium" severity
- `0 < count ≤ 2` → "low" severity
- `count = 0` → "none"

**Risk Level Determination:**
```python
if num_principles > 0:
    risk_level = "high"
elif num_goals > 3:
    risk_level = "medium"
elif impact_score > 7.0:
    risk_level = "high"
else:
    risk_level = "low"
```

---

### Method 4: get_quick_decision_metrics()

**Purpose:** Get quick decision metrics using parallel relationship fetch for fast screening without path metadata.

**Signature:**
```python
async def get_quick_decision_metrics(
    self,
    choice_uid: str
) -> Result[dict[str, Any]]:
```

**Parameters:**
- `choice_uid` (str) - Choice UID

**Returns:**
```python
{
    "choice_uid": "choice_001",
    "relationship_counts": {
        "knowledge": 5,
        "principles": 3,
        "learning_paths": 2,
        "required_knowledge": 4
    },
    "quick_complexity": 7.5,  # 0-10 scale
    "stake_level": "high",
    "needs_full_analysis": True,
    "is_informed": True,
    "is_principle_aligned": True
}
```

**Example:**
```python
# Quick check first (fast - ~160ms)
metrics_result = await choices_service.intelligence.get_quick_decision_metrics("choice_001")
metrics = metrics_result.value

if metrics["needs_full_analysis"]:
    # Only call expensive method when needed (slow - ~250ms)
    intel_result = await choices_service.intelligence.get_decision_intelligence("choice_001")
else:
    # Use quick metrics for simple decisions
    print(f"Simple decision: {metrics['stake_level']} complexity")
```

**Dependencies:**
- UnifiedRelationshipService (REQUIRED)
- Uses `ChoiceRelationships.fetch()` for fast UID retrieval

**Performance Optimization:**
- Reads relationship UIDs only — one query per relationship key
- No path metadata extraction
- Perfect for dashboard quick views and batch analysis

**Quick Complexity Calculation:**
```python
quick_complexity = min(10.0,
    (knowledge_count × 1.5) +
    (principle_count × 2.0) +
    (required_count × 1.0)
)
```

**Full Analysis Threshold:**
```python
needs_full_analysis = (quick_complexity > 6.0) or (principle_count > 2)
```

---

### Method 5: batch_analyze_decision_complexity()

**Purpose:** Analyze decision complexity for many choices at once — one relationship query per key, whatever the number of choices.

**Signature:**
```python
async def batch_analyze_decision_complexity(
    self,
    choice_uids: list[str]
) -> Result[dict[str, dict[str, Any]]]:
```

**Parameters:**
- `choice_uids` (list[str]) - List of choice UIDs

**Returns:**
```python
{
    "choice_001": {
        "complexity": 7.5,
        "total_relationships": 14,
        "is_informed": True,
        "is_principle_aligned": True
    },
    "choice_002": {
        "complexity": 3.2,
        "total_relationships": 5,
        "is_informed": True,
        "is_principle_aligned": False
    },
    ...
}
```

**Example:**
```python
all_choices = ["choice_001", "choice_002", ..., "choice_100"]
batch_result = await choices_service.intelligence.batch_analyze_decision_complexity(all_choices)

if batch_result.is_ok:
    # Filter complex decisions for full analysis
    complex_choices = [
        uid
        for uid, metrics in batch_result.value.items()
        if metrics["complexity"] > 6.0
    ]

    # Only run expensive analysis on subset
    for uid in complex_choices:
        await choices_service.intelligence.get_decision_intelligence(uid)
```

**Dependencies:**
- UnifiedRelationshipService (REQUIRED)
- Uses `ChoiceRelationships.fetch_many()` — one `batch_get_related_uids` read per key in
  `CHOICE_QUERY_SPECS`, so the query count does not grow with the number of choices
  (pinned by `tests/integration/test_batched_relationship_reads.py`)

---

### Method 6: assess_decision_quality_dual_track() (ADR-030)

**Purpose:** Compare user's self-assessed decision quality with system-measured decision quality metrics, generating perception gap analysis and personalized insights.

**Signature:**
```python
async def assess_decision_quality_dual_track(
    self,
    user_uid: UserUID,
    user_decision_quality_level: DecisionQualityLevel,
    user_evidence: str,
    user_reflection: str | None = None,
    period_days: int = 30,
) -> Result[DualTrackResult[DecisionQualityLevel]]:
```

**Parameters:**
- `user_uid` (str) - User identifier
- `user_decision_quality_level` (DecisionQualityLevel) - User's self-assessed level
- `user_evidence` (str) - User's evidence for their assessment
- `user_reflection` (str, optional) - User's optional reflection
- `period_days` (int, default=30) - Period to analyze for system calculation

**Returns:**
```python
DualTrackResult[DecisionQualityLevel](
    entity_uid="user_5f2c8e1a9b3d7046",
    entity_type="user_choices",

    # USER-DECLARED (Vision)
    user_level=DecisionQualityLevel.EXCELLENT,
    user_score=1.0,  # DecisionQualityLevel.to_score()
    user_evidence="I carefully consider all options before deciding",
    user_reflection="My decisions usually lead to good outcomes",

    # SYSTEM-CALCULATED (Action): 12 choices, 10 decided, five of them rated
    # 5, 4, 4, 3, 2, and 6 of the first 10 decided informed by a principle
    system_level=DecisionQualityLevel.GOOD,
    system_score=0.68,
    system_evidence=(
        "12 choices in period",
        "Decision rate: 83%",
        "Average outcome quality: 65%",
        "6 decisions aligned with principles",
        "Good outcome rate: 60%",
    ),

    # GAP ANALYSIS
    perception_gap=0.32,
    gap_direction="user_higher",

    # INSIGHTS
    insights=(
        "Self-assessment exceeds measured decision quality (gap: 32%).",
        "Consider reviewing past decision outcomes more carefully.",
        "Overconfidence in decision-making may lead to insufficient analysis.",
    ),
    recommendations=(
        "Track decision outcomes more systematically.",
        "Align more decisions with your core principles.",
        "Take more time for complex decisions.",
        "Review outcomes of past decisions to learn from them.",
    ),
)
```

**DecisionQualityLevel Enum:**
```python
class DecisionQualityLevel(StrEnum):
    EXCELLENT = "excellent"                # 0.85+
    GOOD = "good"                          # 0.65-0.85
    ADEQUATE = "adequate"                  # 0.45-0.65
    POOR = "poor"                          # 0.20-0.45
    STRUGGLING = "struggling"              # <0.20

    def to_score(self) -> float: ...
    @classmethod
    def from_score(cls, score: float) -> "DecisionQualityLevel": ...
```

**System Metrics Used** (over the choices created in the window, default 30 days):
- Outcome quality, 35%: the mean of `outcome_quality()` over the decided choices whose outcome is rated, the lowest rating 0.0 and the highest 1.0 (0.0 with none rated)
- Decision rate, 25%: decided choices / choices in the window
- Principle alignment, 25%: of the first 10 decided choices, the share a principle informs (`INFORMS_CHOICE`)
- Good-outcome rate, 15%: rated choices at or above `SatisfactionScale.GOOD` / rated choices (0.5 with none rated)

**Example:**
```python
result = await choices_service.intelligence.assess_decision_quality_dual_track(
    user_uid="user_5f2c8e1a9b3d7046",
    user_decision_quality_level=DecisionQualityLevel.EXCELLENT,
    user_evidence="I carefully consider all options before deciding",
    user_reflection="My decisions usually lead to good outcomes",
    period_days=30,
)

if result.is_ok:
    assessment = result.value

    if assessment.gap_direction == "aligned":
        print("Your self-assessment matches your actual decision quality!")
    elif assessment.gap_direction == "user_higher":
        print("You may be overestimating your decision quality.")
    else:
        print("You may be underestimating your decision quality!")

    for insight in assessment.insights:
        print(f"Insight: {insight}")
```

**Dependencies:**
- ChoicesOperations backend (REQUIRED)
- Uses `BaseAnalyticsService._dual_track_assessment()` template

**API Endpoint:**
```
POST /api/choices/assess-decision-quality
```

**See:** [ADR-030: Dual-Track Assessment Pattern](../decisions/ADR-030-dual-track-assessment-pattern.md)

---

### Method 7: get_decision_patterns()

**Purpose:** Analyze user's decision-making patterns over a time window.

**Signature:**
```python
async def get_decision_patterns(
    self, user_uid: UserUID, days: int = 90
) -> Result[dict[str, Any]]:
```

**Returns:** `decision_metrics` (frequency, principle alignment %, goal orientation %), `decision_quality`, `patterns` (trend, strategic vs tactical), `recommendations`.

`decision_quality` averages what the choices store: `average_confidence` over the choices with a `decision_confidence` (`choices_with_confidence`), `average_satisfaction` over those with a `satisfaction_score` as a share of the scale's top (`choices_with_satisfaction`). With none recorded an average is `None`, not 0.0.

**Staged:** none of methods 7-9 has a caller yet (`PLANNED_METHODS` in `scripts/detect_bloat.py`).

---

### Method 8: get_choice_quality_correlations()

**Purpose:** Correlations between decision-quality measures over a window. None is computed yet: `correlations` is `{}` with a `reason`, beside the window's counts of choices with a recorded satisfaction and a stated confidence (`choices_with_satisfaction`, `choices_with_confidence`).

**Signature:**
```python
async def get_choice_quality_correlations(
    self, user_uid: UserUID, days: int = 90
) -> Result[dict[str, Any]]:
```

---

### Method 9: get_domain_decision_patterns()

**Purpose:** Analyze decision-making frequency and quality broken down by domain. Each domain's `avg_quality_score` is the mean of `Choice.get_decision_quality_score()` over its decided choices (`decided_count`), `None` with none decided.

**Signature:**
```python
async def get_domain_decision_patterns(
    self, user_uid: UserUID, days: int = 90
) -> Result[dict[str, Any]]:
```

---

### Method 10: analyze_principle_adherence()

**Purpose:** Analyze how consistently the user's choices align with their stated principles over a time period. Pure Cypher query (`CrossDomainBackend.get_choice_principle_adherence`) — reads the principles that inform each choice created within the window (`(Principle)-[:INFORMS_CHOICE]->(Choice)`, whichever page made the link).

**Signature:**
```python
async def analyze_principle_adherence(
    self, user_uid: UserUID, period_days: int = 90
) -> Result[dict[str, Any]]:
```

**Returns:** `overall_adherence_score` (0.0–1.0), `principle_breakdown` (per-principle aligned count + avg satisfaction), `most_aligned_principle`, `recommendations`.

---

### Method 11: get_zpd_behavioral_signals() (ZPD Bridge — March 2026)

**Purpose:** Extract behavioral readiness signals for ZPDService consumption. Aggregates choice history into signals that indicate the user's readiness to engage with new knowledge.

**Signature:**
```python
async def get_zpd_behavioral_signals(
    self, user_uid: UserUID
) -> Result[dict[str, Any]]:
```

**Returns:**
```python
{
    "principle_adherence_score": float,    # 0.0-1.0 — values clarity
    "decision_consistency_score": float,   # 0.0-1.0 — decision maturity
    "active_conflict_count": int,          # unresolved principle tensions (last 30d)
    "high_quality_decision_rate": float,   # recent decision quality trend
}
```

**Consumed by:** `ZPDService.assess_zone()` → `ZPDAssessment.behavioral_readiness`

**See:** `core/services/zpd/zpd_service.py`

---

## BaseAnalyticsService Features

### Inherited Infrastructure

ChoicesIntelligenceService extends `BaseRelationshipAnalyticsService[ChoicesOperations, Choice]` — the `BaseAnalyticsService` that requires a relationship service — for graph analytics WITHOUT AI dependencies (ADR-024).

**Architecture Enforcement:**
- `__slots__` guard prevents llm/embeddings attributes (see BaseAnalyticsService lines 70-100)
- Analytics services work WITHOUT AI - pure graph queries and Python calculations only
- AI features go in separate BaseAIService subclasses (not used for Choices)

**Required relationship service:**
- Built on `BaseRelationshipAnalyticsService` — the constructor takes `relationship_service`
  with no default and a type that admits no `None`, so MyPy refuses a caller that leaves it
  out or passes `None`

**Standard Attributes (from BaseAnalyticsService):**
- `self.backend` - ChoicesOperations (REQUIRED)
- `self.graph_intel` - GraphIntelligenceService (REQUIRED for graph methods)
- `self.relationships` - UnifiedRelationshipService (REQUIRED)
- `self.event_bus` - Event bus for publishing choice events (optional)
- `self.logger` - Hierarchical logger instance

**NO AI Attributes:**
- ❌ NO `self.llm` - BaseAnalyticsService __slots__ prevents this
- ❌ NO `self.embeddings` - BaseAnalyticsService __slots__ prevents this
- All analytics work via graph queries, not AI

**Domain-Specific Attributes:**
- `self.relationships` - UnifiedRelationshipService backing the inherited mechanism-B `get_with_context` (registry-sourced graph context)
- `self.cross_domain_query` - CrossDomainQueryService for cross-domain reads

**Dual-Track Assessment Template:**
- `_dual_track_assessment()` - Template method for vision vs. action gap analysis
- Used by `assess_decision_quality_dual_track()` (Method 6)
- Returns `DualTrackResult[DecisionQualityLevel]` with perception gap

**Logging:**
```python
self.logger.info("Message")  # Logs to: skuel.intelligence.choices.intelligence
```

---

## Integration with ChoicesService

### Facade Access

```python
# ChoicesService creates intelligence internally
choices_service = ChoicesService(
    backend=choices_backend,
    graph_intel=graph_intelligence,
    cross_domain_query=cross_domain_query,
    activity_knowledge_intelligence=activity_knowledge_intelligence,
    event_bus=event_bus,
)

# Access via .intelligence attribute
result = await choices_service.intelligence.get_decision_intelligence(
    choice_uid="choice_001"
)
```

---

## Domain-Specific Features

### Decision Support

ChoicesIntelligenceService excels at **informed decision-making** through:
- **Context gathering** - Related goals, guiding principles, required knowledge
- **Impact analysis** - Cross-domain cascade effects
- **Complexity assessment** - Quantified decision difficulty
- **Recommendation generation** - Principle consultation, information gathering

### Impact Analysis

Provides detailed impact breakdown with:
- **Domain-specific severity** - Per-domain impact levels
- **Cascade analysis** - Direct and indirect effects
- **Risk assessment** - Potential negative consequences
- **Opportunity identification** - Positive leverage points

### Path-Aware Intelligence (Phase 4)

Uses `PathAwareAnalyzer` for:
- **Path strength calculation** - Connection quality scoring
- **Cascade impact** - Multi-hop effect analysis
- **Strong connection detection** - High-value relationship identification
- **Recommendation generation** - Path-strength-based suggestions

**Path-Aware Types:**
```python
from core.models.graph.path_aware_types import (
    PathAwareGoal,          # Goal with distance, path_strength, via_relationships
    PathAwarePrinciple,     # Principle with path metadata
    PathAwareKnowledge,     # Knowledge with path metadata
    ChoiceCrossContext      # Strongly-typed choice context
)
```

### Graph-Native Relationships

Uses `ChoiceRelationships.fetch()` for typed relationship access:
- `informed_by_knowledge_uids` - Knowledge informing decision
- `informing_principle_uids` - Principles that inform the decision (`INFORMS_CHOICE`, principles only)
- `opens_learning_path_uids` - Learning paths enabled by choice
- `required_knowledge_uids` - Knowledge needed for decision

**Relationship Analysis Methods:**
```python
# Check decision quality
is_informed = rels.is_informed_decision()        # Has knowledge?
is_aligned = rels.is_principle_aligned()         # Has principles?
total_knowledge = rels.total_knowledge_count()   # Knowledge + required
```

### CrossDomainContextService (Phase 3)

Uses typed context retrieval with:
- `ChoiceCrossContext` - Type-safe field access
- `affected_goals` - the single polarity-free `AFFECTS_GOAL` relationship (there is no
  supporting-vs-conflicting goal split; no conflicting-goal edge exists)
- Cascade impact calculation
- Path-aware recommendation generation

> **Reads the real `CHOICES_CONFIG` buckets, de-duped by strongest path (PR #218).**
> `analyze_choice_impact` (the `/api/choices/insights` path) and `get_decision_intelligence`
> build their `PathAwareGoal`/`PathAwarePrinciple`/`PathAwareKnowledge` lists from
> `get_cross_domain_context`'s `context_field_name` buckets — `affected_goals`,
> `informing_principles` (`INFORMS_CHOICE` from a principle — one edge whichever page made the
> link), `informed_by_knowledge` — NOT generic domain keys (which the config never emits and
> left these methods silently empty pre-#218). Because the producer query returns one
> entry per *path* (not per uid), the `_union_path_buckets`/`_path_rank` helpers (`core/models/graph/path_aware_types.py`) de-dup by uid
> keeping the lowest-`distance`/highest-`path_strength` entry. See the gotcha box in
> `docs/patterns/UNIFIED_RELATIONSHIP_SERVICE.md`.

---

## Testing

### Unit Tests
```bash
uv run python -m pytest tests/unit/services/choices/ -v
```

### Integration Tests
```bash
# Test with real backend
uv run python -m pytest tests/integration -k choices -v

# Test specific method
uv run python -m pytest tests/integration -k "test_get_decision_intelligence" -v
```

### Example Test
```python
from unittest.mock import Mock
from core.services.choices.choices_intelligence_service import ChoicesIntelligenceService

# Create mock services
backend = Mock()
graph_intel = Mock()
relationships = Mock()
cross_domain_query = Mock()

# Instantiate service — relationship_service and cross_domain_query are required
service = ChoicesIntelligenceService(
    backend=backend,
    relationship_service=relationships,
    cross_domain_query=cross_domain_query,
    graph_intel=graph_intel,
)

# Verify initialization
assert service._service_name == "choices.intelligence"
assert service.backend == backend
assert service.graph_intel == graph_intel
assert service.relationships == relationships
```

---

## See Also

- `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md` - Master index
- `/docs/decisions/ADR-024-base-intelligence-service-migration.md` - BaseAnalyticsService pattern
- `/core/services/base_analytics_service.py` - Base implementation (NO AI deps)
- `/core/services/choices_service.py` - ChoicesService facade
- `/core/services/base_analytics_service.py` (`_analyze_entity_with_typed_context`) - Phase 3 typed cross-domain context retrieval
- `/core/services/intelligence/path_aware_analyzer.py` - Phase 4 cascade analysis
