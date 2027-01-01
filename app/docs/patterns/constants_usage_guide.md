---
title: Constants Usage Guide
updated: 2027-01-01
category: patterns
related_skills: []
related_docs: []
---

# Constants Usage Guide

**Core Principle:** "Constants define behavior; every layer consumes the same values"

> **Layer note — read before copying a query snippet.** The constants themselves are
> layer-agnostic (`core/constants.py`, imported freely by services *and* backends). But the
> `build_*` query examples below are **backend-layer code**: every real caller of
> `build_semantic_context` / `build_prerequisite_chain` lives under
> `adapters/persistence/neo4j/`. A **service** must not copy them — `core/` may not import
> `adapters/` (SKUEL022) or author Cypher (SKUEL021). From a service, pass the constant to a
> named method instead — `RelationshipOperationsMixin.get_prerequisites` delegates to
> `self.backend.prerequisite_traversal()`:
>
> ```python
> from core.constants import GraphDepth
>
> prereqs = await self.get_prerequisites(uid, depth=GraphDepth.PREREQUISITE_CHAIN)
> ```

**Last Updated:** 2025-11-16

## Overview

SKUEL uses centralized constants in `/core/constants.py` to eliminate magic numbers and provide a single source of truth for numeric thresholds, limits, and configuration values.

This follows the same philosophy as `core/models/enums/` but for numeric constants rather than enumerations.

## Philosophy

**Problem:** Hardcoded magic numbers scattered throughout the codebase
```python
# ❌ BAD - Magic numbers
depth = 3  # What does 3 mean?
confidence = 0.8  # Why 0.8?
limit = 100  # Is this the right limit?
```

**Solution:** Named constants with documentation
```python
# ✅ GOOD - Named constants
from core.constants import GraphDepth, ConfidenceLevel, QueryLimit

depth = GraphDepth.DEFAULT  # Rich bi-directional context
confidence = ConfidenceLevel.STANDARD  # Standard minimum confidence
limit = QueryLimit.COMPREHENSIVE  # Comprehensive results
```

## Benefits

1. **Single Edit Point** - Change threshold once, entire codebase updates
2. **Self-Documenting** - Constant name explains purpose
3. **Discoverability** - All constants visible in one file
4. **Type Safety** - IDE autocomplete works
5. **Consistency** - Same thresholds used everywhere

## Constant Categories

### 1. Graph Traversal Depths (`GraphDepth`)

Controls how deep Neo4j graph queries traverse:

| Constant | Value | Purpose | Use Case |
|----------|-------|---------|----------|
| `DIRECT` | 1 | Direct relationships only | Fast queries, shallow context |
| `NEIGHBORHOOD` | 2 | Local neighborhood | Moderate context |
| `DEFAULT` | 3 | Rich bi-directional context | **SKUEL standard** |
| `PREREQUISITE_CHAIN` | 5 | Deep prerequisite chains | Learning path construction |
| `MAXIMUM` | 10 | Shortest path queries | Maximum allowed depth |

**Usage:**
```python
from adapters.persistence.neo4j.query import (
    build_prerequisite_chain,
    build_semantic_context,
)
from core.constants import GraphDepth
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType

REQUIRES = SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING

# Default semantic queries
query, params = build_semantic_context(
    node_uid="ku.python_basics",
    semantic_types=[REQUIRES],
    depth=GraphDepth.DEFAULT  # ✅ Self-documenting
)

# Prerequisite chains
query, params = build_prerequisite_chain(
    node_uid="ku.advanced_python",
    semantic_types=[REQUIRES],
    depth=GraphDepth.PREREQUISITE_CHAIN  # ✅ Clear intent
)

# Direct relationships only (performance optimization)
query, params = build_semantic_context(
    node_uid=task_uid,
    semantic_types=[REQUIRES],
    depth=GraphDepth.DIRECT  # ✅ Explicit shallow query
)
```

**Helper Methods:**
```python
# Get human-readable description
description = GraphDepth.get_description(GraphDepth.DEFAULT)
# → "Rich bi-directional context (default)"
```

### 2. Confidence Thresholds (`ConfidenceLevel`)

Semantic relationship confidence filtering (0.0 - 1.0):

| Constant | Value | Label | Purpose |
|----------|-------|-------|---------|
| `VERY_HIGH` | 0.95 | Very High | Expert knowledge |
| `HIGH` | 0.9 | High | Strong connections |
| `GOOD` | 0.85 | Good | Validated relationships |
| `STANDARD` | 0.8 | Standard | **Default minimum** |
| `MEDIUM` | 0.7 | Medium | Useful but uncertain |
| `LOW` | 0.6 | Low | Exploratory |
| `MIN_RELIABLE` | 0.9 | - | Minimum for prerequisites |
| `DEFAULT` | 0.8 | - | Default for general queries |

**Usage:**
```python
from core.constants import ConfidenceLevel

# Filter semantic relationships by confidence
query, params = build_semantic_context(
    node_uid="ku.python",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    min_confidence=ConfidenceLevel.STANDARD  # ✅ Standard filtering
)

# High-confidence prerequisites only
query, params = build_prerequisite_chain(
    node_uid="ku.advanced_ml",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    min_confidence=ConfidenceLevel.MIN_RELIABLE  # ✅ Only reliable
)

# Create relationship with default confidence
await relationship_service.create(
    source_uid=task_uid,
    target_uid=knowledge_uid,
    confidence=ConfidenceLevel.GOOD  # ✅ Named level
)
```

**Helper Methods:**
```python
# Get human-readable label
label = ConfidenceLevel.get_label(0.85)
# → "Good"
```

### 3. Mastery Thresholds (`MasteryLevel`)

Knowledge mastery levels (0.0 - 1.0):

| Constant | Value | Label | Meaning |
|----------|-------|-------|---------|
| `EXPERT` | 0.9 | Expert | Can teach others |
| `PROFICIENT` | 0.8 | Proficient | Comfortable application |
| `COMPETENT` | 0.7 | Competent | Basic understanding |
| `BEGINNER` | 0.5 | Beginner | Familiar but not confident |
| `DEFAULT` | 0.7 | - | Default "mastered" threshold |

**Usage:**
```python
from core.constants import MasteryLevel

# Check if user has mastered knowledge
if user_mastery >= MasteryLevel.COMPETENT:
    # User is ready for advanced content
    ...

# Create path step with mastery threshold
step = PathStep(
    knowledge_uid="ku.python_basics",
    mastery_threshold=MasteryLevel.PROFICIENT  # ✅ Clear expectation
)

# Filter ready-to-learn content
ready_content = await intelligence.get_ready_to_learn(
    user_uid=user_uid,
    threshold=MasteryLevel.DEFAULT  # ✅ Standard threshold
)
```

**Helper Methods:**
```python
# Get human-readable label
label = MasteryLevel.get_label(0.75)
# → "Competent"
```

### 4. Query Limits (`QueryLimit`)

Database query result limits:

| Constant | Value | Purpose | Use Case |
|----------|-------|---------|----------|
| `PREVIEW` | 5 | Quick previews | Dashboard widgets |
| `SMALL` | 10 | Small lists | Sidebar, dropdowns |
| `MEDIUM` | 20 | Medium lists | Search results |
| `LARGE` | 25 | Large lists | Full page listings |
| `DEFAULT` | 50 | Default pagination | **Standard pagination** |
| `COMPREHENSIVE` | 100 | Comprehensive results | Long pages — a page, never "all of them" |
| `BULK` | 1000 | Bulk operations | **Use with caution** |
| `MAXIMUM` | 10000 | Maximum allowed | Whole-set reads (`find_all_by`, which logs a read that fills it) |

**Usage:**
```python
from core.constants import QueryLimit

# Dashboard preview
recent_tasks = await tasks_service.list(
    limit=QueryLimit.PREVIEW  # ✅ Quick 5-item preview
)

# Search results page
results = await search_service.search(
    query=search_query,
    limit=QueryLimit.MEDIUM  # ✅ 20 results per page
)

# Analytics over everything the user owns — a whole set, not a page
# (core/services/whole_set_read.py)
all_tasks = await find_all_by(
    self.backend, self.logger, "Task analytics", user_uid=user_uid
)  # ✅ QueryLimit.MAXIMUM, a warning logged at the cap

# Admin bulk export
export_data = await admin_service.export(
    limit=QueryLimit.BULK  # ✅ Explicit bulk operation
)
```

**Helper Methods:**
```python
# Get human-readable description
description = QueryLimit.get_description(QueryLimit.PREVIEW)
# → "Preview (quick glance)"
```

### 5. Askesis Token Budgets (`AskesisTokenBudget`)

Character budgets for Askesis LLM context construction (~4 chars ≈ 1 token). Prevents unbounded context growth in the RAG pipeline:

| Constant | Value | Purpose |
|----------|-------|---------|
| `MAX_CURRICULUM_CHARS` | 10000 | Cap for `PsBundle.curriculum_context_text` |
| `MAX_LLM_CONTEXT_CHARS` | 12000 | Cap for `ResponseGenerator.build_llm_context()` output |
| `MAX_USER_PROMPT_CURRICULUM_CHARS` | 10000 | Cap for curriculum injected into guided pipeline user prompt |

**Usage:**
```python
from core.constants import AskesisTokenBudget
from core.utils.text_truncation import truncate_to_budget

truncated = truncate_to_budget(raw_context, AskesisTokenBudget.MAX_LLM_CONTEXT_CHARS)
```

Truncation uses `core/utils/text_truncation.py` which cuts at sentence/paragraph boundaries and appends "...".

**Prompt input (`PromptInput`):** the eight domain AI services bound entity text with the same helper, one field at a time — `BaseAIService._bounded` cuts a field at `FIELD_MAX_CHARS` (2000, the largest `max_length` an Activity request model sets on a text field), and `_generate_insight` refuses an assembled prompt over `PROMPT_MAX_CHARS` (20000) instead of cutting it. See the base-ai-service skill § The Helpers. The doors that build their own prompt from a whole document a user wrote — the journal stages and batch compile, an entry's LLM processing, the two EntryReport doors, the DSL bridge, the transcript editor — bound each document at `DOCUMENT_MAX_CHARS` (40000) with `truncate_to_budget` where it enters the prompt; the LifePath vision reader bounds the vision statement at `FIELD_MAX_CHARS`.

### 6. Askesis Pipeline Timeouts (`AskesisPipelineTimeout`)

Timeout limits (in seconds) for the Askesis RAG pipeline. Prevents unbounded hangs from slow Neo4j queries or unresponsive LLM APIs. Added March 2026.

| Constant | Value | Purpose |
|----------|-------|---------|
| `ANSWER_QUESTION_SECONDS` | 30 | Timeout for `answer_user_question()` pipeline |
| `PROCESS_QUERY_SECONDS` | 30 | Timeout for `process_query_with_context()` pipeline |

**Usage:**
```python
import asyncio
from core.constants import AskesisPipelineTimeout

result = await asyncio.wait_for(
    self._answer_user_question_pipeline(user_uid, question),
    timeout=AskesisPipelineTimeout.ANSWER_QUESTION_SECONDS,
)
```

On timeout, `TimeoutError` is caught and converted to `Result.fail(Errors.system(...))` with a user-friendly message.

### 7. Query Processor Confidence (`QueryProcessorConfidence`)

Dynamic confidence scoring for RAG pipeline responses:

| Constant | Value | Purpose |
|----------|-------|---------|
| `BASE` | 0.70 | Starting confidence |
| `CONTEXT_BONUS` | 0.10 | Bonus when context was retrieved |
| `CITATION_BONUS` | 0.05 | Bonus when citations are included |
| `ENTITY_BONUS` | 0.05 | Bonus when entities were extracted |
| `MAX` | 0.95 | Maximum confidence cap |

**Usage:**
```python
from core.constants import QueryProcessorConfidence

confidence = QueryProcessorConfidence.calculate(
    has_context=True, has_citations=False, has_entities=True
)  # → 0.85
```

### 8. Intelligence Thresholds (`IntelligenceThreshold`)

AI/ML confidence thresholds:

| Constant | Value | Purpose |
|----------|-------|---------|
| `AUTO_PUBLISH` | 0.8 | Auto-publish generated content |
| `HIGH_CONFIDENCE_MIN` | 0.75 | Minimum high confidence |
| `HIGH_CONFIDENCE_MAX` | 0.87 | Maximum high confidence |
| `STYLE_CONFIDENCE` | 0.6 | Learning style matching |
| `CROSS_DOMAIN` | 0.6 | Cross-domain relationships |
| `MIN_RECOMMENDATION` | 0.7 | Minimum for recommendations |

**Usage:**
```python
from core.constants import IntelligenceThreshold

# Auto-publish high-confidence content
if generation_confidence >= IntelligenceThreshold.AUTO_PUBLISH:
    await publish(content)

# Learning style matching
if style_match >= IntelligenceThreshold.STYLE_CONFIDENCE:
    recommend_content(content)

# Cross-domain relationships
relationships = await find_cross_domain(
    threshold=IntelligenceThreshold.CROSS_DOMAIN
)
```

### 9. Report Time Periods (`ReportTimePeriod`)

Valid time period strings for activity reports and review — shared vocabulary
used by `ActivityReportService` and `ProgressReportGenerator`:

| Constant | Value | Purpose |
|----------|-------|---------|
| `WEEK` | `"7d"` | 7-day review window |
| `TWO_WEEKS` | `"14d"` | 14-day review window |
| `MONTH` | `"30d"` | 30-day review window |
| `QUARTER` | `"90d"` | 90-day review window |
| `DEFAULT` | `"7d"` | Default period string (the request form's preselected option) |
| `DAYS` | `dict[str, int]` | Trailing token → day count — half the vocabulary; `core/utils/report_periods.py` resolves these beside the calendar tokens, and an unknown token fails there (no default day count) |
| `MIN_REPORT_COOLDOWN_MINUTES` | `60` | Minimum gap between on-demand `ACTIVITY_REPORT` generations (rate limiting) |

**Usage:**
```python
from core.constants import ReportTimePeriod

from core.utils.report_periods import resolve_report_period
from core.utils.timestamp_helpers import now_utc
from core.utils.zone_context import current_zone

# A calendar period's days are the report user's, in their zone.
now = now_utc()
period = resolve_report_period(time_period, now, current_zone())  # UnknownReportPeriodError on a bad token
start_date, end_date = period.start, period.data_cutoff(now)
```

### 10. ZPD Weights (`ZPDWeights`)

Weights and thresholds for the Zone of Proximal Development model — tunable
as SKUEL accumulates real learning-outcome data. All live in one place so the
model can be adjusted without grepping the service.

| Constant | Value | Purpose |
|----------|-------|---------|
| `MIN_KU_THRESHOLD` | 3 | Minimum curriculum KUs before ZPD runs |
| `UNBLOCK_PRIORITY` | 0.9 | Fixed priority for blocking-gap actions |
| `SIGNAL_TYPE_COUNT` | 4 | Possible signal types per KU (normalises signal_strength) |
| `BEHAVIORAL_NEUTRAL_DEFAULT` | 0.5 | Behavioral readiness when intelligence unavailable |
| `LEARN_READINESS` | 0.5 | Learn-action: readiness weight |
| `LEARN_ALIGNMENT` | 0.3 | Learn-action: life-path alignment weight |
| `LEARN_BEHAVIORAL` | 0.2 | Learn-action: behavioral readiness weight |
| `REINFORCE_GAP` | 0.4 | Reinforce-action: evidence-gap weight |
| `REINFORCE_ALIGNMENT` | 0.3 | Reinforce-action: alignment weight |
| `REINFORCE_BEHAVIORAL` | 0.3 | Reinforce-action: behavioral weight |
| `BEHAVIORAL_CHOICES_WEIGHT` | 0.65 | Choices share of behavioral readiness |
| `BEHAVIORAL_HABITS_WEIGHT` | 0.35 | Habits share of behavioral readiness |
| `CHOICES_ADHERENCE` | 0.35 | Choices sub-weight: principle adherence |
| `CHOICES_CONSISTENCY` | 0.35 | Choices sub-weight: decision consistency |
| `CHOICES_QUALITY` | 0.20 | Choices sub-weight: high-quality rate |
| `CHOICES_CONFLICT_PENALTY_PER` | 0.05 | Penalty per active conflict |
| `CHOICES_CONFLICT_PENALTY_CAP` | 0.25 | Max conflict penalty |
| `HABITS_AT_RISK_PENALTY_PER` | 0.05 | Penalty per at-risk KU in current zone |
| `HABITS_AT_RISK_PENALTY_CAP` | 0.20 | Max at-risk penalty |

**Usage:**
```python
from core.constants import ZPDWeights

# Guard
if ku_count < ZPDWeights.MIN_KU_THRESHOLD:
    return Result.ok(empty_assessment())

# Learn-action priority
priority = (
    readiness * ZPDWeights.LEARN_READINESS
    + alignment * ZPDWeights.LEARN_ALIGNMENT
    + behavioral * ZPDWeights.LEARN_BEHAVIORAL
)
```

**See:** `core/services/zpd/zpd_service.py`, `docs/roadmap/done/zpd-service-architecture.md`

**Next-step ranking (`NextStepRanking`):** what goal alignment adds to a recommended step's
`priority_score` in `UserContextIntelligence.get_optimal_next_path_steps` when the caller
passes `consider_goals` — `GOAL_WEIGHT_PER_GOAL` (0.1) per goal the step serves, up to
`GOAL_WEIGHT_MAX` (0.3). One weight for every candidate source. See the
user-context-intelligence skill's MIXIN_ARCHITECTURE.md.

### 11. Relationship Strength — REMOVED (2026-06, #259)

The per-edge default-confidence constant class `core.constants.RelationshipStrength`
(`APPLIES_KNOWLEDGE=0.85`, `DEVELOPS_KNOWLEDGE=0.9`, `DEFAULT=0.7`, …) was **deleted** — it
was never imported and no writer set a `confidence` property from it. Knowledge edges are
written without a default-confidence property.

The only live `RelationshipStrength` is the **categorical** `StrEnum` in
`core/models/graph_context.py` (`WEAK` / `MODERATE` / `STRONG` / `CRITICAL`), used to describe
graph-context relationships — not a float confidence. Do not import `RelationshipStrength`
from `core.constants`.

## Migration

### Manual Migration

**Before:**
```python
# Hardcoded magic numbers
query, params = build_semantic_context(
    node_uid="ku.python",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    depth=3,  # What does 3 mean?
    min_confidence=0.8  # Why 0.8?
)

results = await backend.find_by(
    user_uid=user_uid,
    limit=100  # Arbitrary limit
)
```

**After:**
```python
from core.constants import GraphDepth, ConfidenceLevel, QueryLimit

# Named constants with clear intent
query, params = build_semantic_context(
    node_uid="ku.python",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    depth=GraphDepth.DEFAULT,  # Rich bi-directional context
    min_confidence=ConfidenceLevel.STANDARD  # Standard filtering
)

results = await backend.find_by(
    user_uid=user_uid,
    limit=QueryLimit.COMPREHENSIVE  # A page of 100 — a whole set reads through find_all_by
)
```

## Best Practices

### 1. Always Use Constants for Standard Values

```python
# ❌ BAD - Magic numbers
depth = 3
confidence = 0.8
limit = 100

# ✅ GOOD - Named constants
from core.constants import GraphDepth, ConfidenceLevel, QueryLimit

depth = GraphDepth.DEFAULT
confidence = ConfidenceLevel.STANDARD
limit = QueryLimit.COMPREHENSIVE
```

### 2. Document Custom Values

If you need a custom value that's not in constants:

```python
# Custom threshold for specific business logic
EXPERIMENTAL_THRESHOLD = 0.65  # Temporary lower threshold for testing

# But prefer adding to constants if it's reusable:
# → Add to IntelligenceThreshold class instead
```

### 3. Use Helper Methods

```python
from core.constants import GraphDepth, ConfidenceLevel

# Get human-readable descriptions
depth_desc = GraphDepth.get_description(GraphDepth.PREREQUISITE_CHAIN)
confidence_label = ConfidenceLevel.get_label(0.85)

# Use in logging/debugging
logger.info(f"Querying at {depth_desc} with {confidence_label} confidence")
```

### 4. Import at Module Level

```python
# ✅ GOOD - Import at top of file
from core.constants import (
    GraphDepth,
    ConfidenceLevel,
    QueryLimit,
    MasteryLevel,
)

# ❌ BAD - Don't import inline
def my_function():
    from core.constants import GraphDepth  # Repeated import
    ...
```

## Examples

### Example 1: Semantic Query with Standard Values

```python
from core.constants import GraphDepth, ConfidenceLevel, QueryLimit

# Build semantic context with standard values
query, params = build_semantic_context(
    node_uid="ku.python_basics",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    depth=GraphDepth.DEFAULT,  # Rich context
    min_confidence=ConfidenceLevel.STANDARD  # Standard filtering
)

# Execute with reasonable limit
results = await backend.execute_query(query, params)
top_results = results[:QueryLimit.MEDIUM]  # 20 results
```

### Example 2: Learning Path Construction

```python
from core.constants import GraphDepth, ConfidenceLevel, MasteryLevel

# Find prerequisite chains for learning path
query, params = build_prerequisite_chain(
    node_uid="ku.advanced_ml",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    depth=GraphDepth.PREREQUISITE_CHAIN,  # Deep traversal
    min_confidence=ConfidenceLevel.MIN_RELIABLE  # Only reliable prerequisites
)

# Check if user is ready
if user_mastery >= MasteryLevel.COMPETENT:
    # Offer advanced content
    ...
```

### Example 3: Intelligence Service

```python
from core.constants import (
    ConfidenceLevel,
    IntelligenceThreshold,
    QueryLimit,
)

# Get high-confidence recommendations
recommendations = await intelligence_service.get_recommendations(
    user_uid=user_uid,
    min_confidence=IntelligenceThreshold.MIN_RECOMMENDATION,
    limit=QueryLimit.SMALL  # 10 recommendations
)

# Auto-publish if confidence is high enough
if recommendation.confidence >= IntelligenceThreshold.AUTO_PUBLISH:
    await publish_recommendation(recommendation)
```

## Testing

When testing, you can still use explicit values if needed for clarity:

```python
# Tests can use explicit values for clarity
def test_confidence_filtering():
    # Explicit value to verify exact filtering behavior
    results = filter_by_confidence(relationships, min_confidence=0.75)

    # Or use constants for semantic clarity
    from core.constants import ConfidenceLevel
    results = filter_by_confidence(relationships, min_confidence=ConfidenceLevel.MEDIUM)
```

## See Also

- **Dynamic Enum Pattern:** `/docs/architecture/ENUM_ARCHITECTURE.md` (§ Dynamic Enum Patterns; quick reference in `/CLAUDE.md` § Dynamic Enum Pattern)
- **Constants Module:** `/core/constants.py`
- **Shared Enums:** `/core/models/enums/`
