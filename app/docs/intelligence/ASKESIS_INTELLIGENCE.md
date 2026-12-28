---
updated: 2026-12-28
---

# Askesis Intelligence - Cross-Cutting Life Context Synthesis

**Last Updated:** August 31, 2026 (intent activation — PR-2)

## Overview

Askesis is SKUEL's **cross-cutting intelligence system** that synthesizes all entity types to answer the fundamental question: *"What should I work on next?"*

Unlike domain intelligence services that focus on a single domain, Askesis orchestrates across ALL domains to provide holistic life context intelligence.

**Key Distinction:**
- **Domain Intelligence** (Tasks, Goals, etc.): Single-domain analysis and recommendations
- **UserContextIntelligence**: the hub methods — cross-domain synthesis over the user's context
- **Askesis**: Cross-domain SYNTHESIS - actively recommends based on priorities, patterns, and life path alignment

---

## Architecture

### Facade Pattern with 7 Sub-Services (January 2026)

```
AskesisService (Facade - Zero Business Logic)
        ↓
┌────────────────────────────────────────────────────────────────────┐
│ UserStateAnalyzer          │ State assessment, pattern detection   │
│ ActionRecommendationEngine │ Prioritized recommendations           │
│ QueryProcessor             │ RAG pipeline orchestration             │
│ IntentClassifier           │ Embeddings-based intent classification │
│ ResponseGenerator          │ Action and context generation          │
│ EntityExtractor            │ Entity extraction from queries         │
│ ContextRetriever           │ Domain context retrieval               │
└────────────────────────────────────────────────────────────────────┘
        ↓              ↑
        │    state_scoring.py (pure functions)
        ↓
UserContextIntelligenceFactory (13-Domain Synthesis)
```

**Files:**
- Facade: `/core/services/askesis_service.py`
- Sub-services: `/core/services/askesis/` — one module per sub-service
- Pure functions: `/core/services/askesis/state_scoring.py`
- Protocol: `/core/ports/askesis_protocols.py`

### Key Difference from Domain Intelligence

| Aspect | Domain Intelligence | Askesis |
|--------|---------------------|---------|
| **Scope** | Single domain (Tasks, Goals, etc.) | all entity types |
| **Inheritance** | `BaseAnalyticsService[T]` | Custom facade pattern |
| **Entity Focus** | Domain-specific entities | User's complete life context |
| **Primary Question** | "What's happening in this domain?" | "What should I work on next?" |

---

## Core Methods (16 Total)

### State Analysis (3 methods)

| Method | Description |
|--------|-------------|
| `analyze_user_state(context, focus_areas)` | Comprehensive analysis across all domains |
| `identify_patterns(context)` | Detect behavioral and productivity patterns |
| `calculate_system_health(context)` | Health metrics per domain (0.0-1.0) |

### Recommendations (3 methods)

| Method | Description |
|--------|-------------|
| `get_next_best_action(context)` | THE single best action to take now |
| `optimize_workflow(context)` | Workflow improvement suggestions |
| `predict_future_state(context, days)` | State trajectory projection |

### Query Processing (2 methods)

| Method | Description |
|--------|-------------|
| `answer_user_question(user_uid, question)` | RAG-based natural language Q&A |
| `process_query_with_context(user_uid, query, depth)` | Context-enriched query processing |

### 13-Domain Synthesis (8 methods)

| Method | Description |
|--------|-------------|
| `get_daily_work_plan(context)` | **THE FLAGSHIP** - optimal daily plan |
| `get_optimal_next_path_steps(context)` | Prerequisite-aware learning sequence |
| `get_learning_path_critical_path(context)` | Fastest route to life path |
| `get_knowledge_application_opportunities(context, ku_uid)` | Where to apply knowledge |
| `get_unblocking_priority_order(context)` | Learning order by unlock impact |
| `get_cross_domain_synergies(context)` | Detect multi-domain synergies |
| `calculate_life_path_alignment(context)` | 5-dimension alignment scoring |
| `get_schedule_aware_recommendations(context)` | Time-appropriate recommendations |

---

## Priority Hierarchy

When generating recommendations, Askesis follows this priority order:

1. **At-Risk Habits** (Critical) - Prevent streak loss
2. **Unblocking** (High) - Clear blockers for stuck items
3. **Goal Advancement** (Medium) - Progress toward milestones
4. **Foundation Building** (Normal) - Knowledge acquisition
5. **Life Path Alignment** (Background) - Long-term direction

---

## Dependencies

### Required at Construction (March 2026)

| Dependency | Purpose |
|------------|---------|
| `intelligence_factory` | **REQUIRED** - the hub methods (`UserContextIntelligence`) |
| `graph_intel` | Graph traversal queries |
| `user_service` | UserContext access |
| `llm_service` | Natural language generation |
| `embeddings_service` | Semantic search |
| `knowledge_service` | KU entity extraction |
| `tasks_service` | Task entity extraction |
| `goals_service` | Goal entity extraction |
| `habits_service` | Habit entity extraction |
| `events_service` | Event entity extraction |
| `zpd_service` | Targeted KU readiness assessment (required for guided pipeline — LP gate ensures curriculum exists) |

### Optional

| Dependency | Purpose |
|------------|---------|
| `citation_service` | Evidence transparency (Phase 4C) |
| `ku_service` | PS bundle KU fetching (for ContextRetriever) |
| `lp_service` | PS bundle LP fetching (for ContextRetriever) |
| `principles_service` | PS bundle principle fetching (for ContextRetriever) |

**Note (January 2026):** `learning_orchestrator` and `cascade_manager` were removed per One Path Forward philosophy - unused dependencies eliminated.

---

## Usage Examples

### Get Daily Work Plan

```python
from core.services.askesis_service import AskesisService

# Via services container — MUST use get_rich_unified_context() for full intelligence
askesis = services.askesis
context = await user_service.get_rich_unified_context(user_uid)

# Get THE optimal daily plan
result = await askesis.get_daily_work_plan(
    user_context=context,
    prioritize_life_path=True,
    respect_capacity=True,
)

if result.is_ok:
    plan = result.value
    for item in plan.items:
        print(f"{item.priority}: {item.entity_type} - {item.title}")
```

**Important:** Use `get_rich_unified_context()`, not `get_user_context()`. Standard depth leaves `entities_rich` empty, causing silent degradation of habit momentum, pattern detection, and scheduling signals. The rich context has a 5-minute cache, so there is no performance cost.

### Natural Language Query

```python
# Ask a question about user's state
result = await askesis.answer_user_question(
    user_uid="user_5f2c8e1a9b3d7046",
    question="What tasks should I focus on today?"
)

if result.is_ok:
    answer = result.value
    print(f"Answer: {answer['response']}")
    print(f"Entities: {answer['entities']}")
```

### Cross-Domain Synergies

```python
# Find synergies across domains
result = await askesis.get_cross_domain_synergies(
    user_context=context,
    min_synergy_score=0.5,
)

if result.is_ok:
    for synergy in result.value:
        print(f"{synergy.source_domain} → {synergy.target_domain}")
        print(f"  Score: {synergy.score}, Type: {synergy.synergy_type}")
```

---

## Sub-Service Details

### UserStateAnalyzer

**Purpose:** Assess current user state across all domains

**Key Methods:**
- `analyze_user_state()` - Comprehensive state analysis (returns `AskesisAnalysis`)
- `identify_patterns()` - Behavioral pattern detection
- `calculate_system_health()` - Per-domain health metrics

**`AskesisAnalysis.context_summary`** — per-domain structured dict (tasks, goals, habits, events, knowledge, capacity, life_path) exposed in the API response, read directly from UserContext. (The LLM prompt text reads UserContext through the `ASKESIS_GROUNDING_FIELDS` projection instead — ADR-082 D2.)

**January 2026:** Uses pure functions from `state_scoring.py` (no circular dependency)

### ActionRecommendationEngine

**Purpose:** Generate prioritized action recommendations

**Key Methods:**
- `get_next_best_action()` - Single best action
- `generate_recommendations()` - Multiple recommendations
- `optimize_workflow()` - Workflow suggestions
- `predict_future_state()` - State trajectory

**Priority Algorithm:** At-risk habits > Unblocking > Goal advancement > Foundation

**January 2026:** Uses pure functions from `state_scoring.py` (no circular dependency)

### State Scoring Functions (January 2026)

**Purpose:** Pure functions shared by UserStateAnalyzer and ActionRecommendationEngine

**File:** `/core/services/askesis/state_scoring.py`

**Functions:**
- `score_current_state(user_context)` - Score state quality (0.0-1.0)
- `find_key_blocker(user_context)` - Find most impactful prerequisite blocker
- `calculate_momentum(user_context)` - Overall momentum score (0.0-1.0)
- `calculate_domain_balance(user_context)` - Balance across domains

**Design:** Eliminates circular dependency between UserStateAnalyzer and ActionRecommendationEngine

### QueryProcessor (March 2026 - LP-Scoped, GuidanceMode-Aware)

**Purpose:** RAG pipeline orchestration (~500 lines)

**Key Methods:**
- `answer_user_question()` - Full RAG with guided pipeline
- `process_query_with_context()` - Context-enriched processing with guided pipeline

Both methods run the same PS-first pipeline: enrollment gate (an active PathStep OR an enrolled Learning Path unlocks Askesis — systems-review Arc B, July 2026) → intent classification → PS bundle loading → ZPD evidence → GuidanceMode determination → guided system prompt → LLM generation. Falls back to standard global RAG when no PS bundle is available.

**January 2026 Decomposition:** Intent classification and response generation extracted to separate services.

**Pipeline:** IntentClassifier → EntityExtractor → ContextRetriever → ZPDService → ResponseGenerator → LLM

**March 2026:** Uses `get_rich_unified_context()` for full `entities_rich` population. `zpd_service` required (not optional).

### IntentClassifier (March 2026 - Embeddings + Pedagogical)

**Purpose:** Embeddings-based intent classification + deterministic pedagogical intent

**Key Methods:**
- `classify_intent()` - Query intent classification via embeddings
- `classify_pedagogical_intent()` - Deterministic decision tree for Socratic tutoring
- `determine_guidance_mode()` - Maps PedagogicalIntent → GuidanceMode (returns `GuidanceDetermination`)

**Intent Classification Strategy:**
1. Create query embedding
2. Compare to INTENT_EXEMPLARS (pre-computed exemplar embeddings)
3. Return intent with highest average similarity (≥0.35 gate — `IntelligenceThreshold.INTENT_CLASSIFICATION`, moved from the unreachable 0.65 in PR-2, 2026-08-31; an `AGGREGATION` verdict routes to the tool-selection branch — answered by a vetted user-scoped count tool or explicitly declined, first slice 2026-08-31)
4. Default to `QueryIntent.SPECIFIC` if low confidence (no keyword fallback — embeddings required)

**Guidance Determination:** PedagogicalIntent → GuidanceMode mapping: ASSESS_UNDERSTANDING/PROBE_DEEPER → SOCRATIC, SCAFFOLD/SURFACE_CONNECTION → EXPLORATORY, REDIRECT_TO_CURRICULUM/OUT_OF_SCOPE → DIRECT, ENCOURAGE_PRACTICE → ENCOURAGING.

**Intent Types:** HIERARCHICAL, PREREQUISITE, PRACTICE, EXPLORATORY, RELATIONSHIP, AGGREGATION, SPECIFIC

### ResponseGenerator (March 2026 - Actions + Guided Prompts)

**Purpose:** Generate actions, LLM-friendly context, and GuidanceMode-aware system prompts

**Key Methods:**
- `build_llm_context()` - Render the user-state block (ADR-082 grounding projection + workload/curriculum) for the LLM
- `build_guided_system_prompt()` - Build mode-specific system prompt from GuidanceDetermination (4 builders: DIRECT, SOCRATIC, EXPLORATORY, ENCOURAGING)
- `generate_actions()` - Generate suggested actions from user context
- `generate_suggested_actions()` - Generate actions from query context

**Context Selection:** Selects relevant UserContext sections based on classified intent (not keyword heuristics)

### EntityExtractor

**Purpose:** Extract entities from natural language

**Key Methods:**
- `extract_entities_from_query()` - Multi-domain extraction, in memory against the rich context (no graph reads per question); every match carries the node's `entity_type`
- `extract_from_bundle()` - PS-scoped extraction for the Socratic pipeline
- `_fuzzy_match()` - Flexible entity matching (exact / significant word / acronym)

**Strategies:** Exact match, partial word match, acronym match

### ContextRetriever (March 2026 - Retrieval + PS Bundle Loading)

**Purpose:** Retrieve domain-specific context and load PS bundles for guided pipeline

**Key Methods:**
- `get_learning_context()` - Learning-focused context
- `analyze_knowledge_gaps()` - Gap identification with prerequisite analysis
- `retrieve_relevant_context()` - Multi-domain context
- `choose_path_step()` - Choose the step in progress to guide on: engaged first, then not engaged, the first that reads as a PathStep (ADR-059); names the steps passed over
- `load_ps_bundle()` - Load the complete PS bundle around the chosen step + service lookups (absorbed from LSContextLoader, March 2026)

**Internal Methods:**
- `_find_similar_chunks()` - Chunk-level vector search routed through `SearchRouter.retrieve_scoped_chunks()` (THE single path for external chunk retrieval), which calls `Neo4jVectorSearchService.find_similar_chunks_by_text` (cosine ≥0.6, intent-aware `chunk_types` filter, optional facet `scope`); returns chunk text + owning PathStep for citation
- `_analyze_blocked_knowledge_prerequisites()` - Gap analysis via `KuBackend.get_unmastered_prerequisites()` + `count_dependents()`
- `_identify_quick_wins_and_high_impact()` - Classification by prerequisite count:
  - **Quick wins**: 0-1 prerequisites (easy to start)
  - **High impact**: Many dependents (unblocks the most)
- `_fetch_path_steps()`, `_fetch_kus()`, `_fetch_entities_by_uid()` - Parallel entity fetching via `asyncio.gather()`
- `_fetch_cited_resources()` - Resources via `PsBackend.get_cited_resources()` (each a `CitedResource` row holding the Resource model); a failed read cites nothing, and the bundle still builds

**PS bundle deps** are lookup slices (`core/services/askesis/types.py`). The curriculum handles ps_service and lp_service use `EntityLookup[T]` (async `get(uid) -> Result[T]`, a miss an error); the four activity handles habits_service, tasks_service, events_service and principles_service use `VisibleEntityLookup[T]` (`get_visible_to_user`, ADR-085); `ku_service` takes `KuLookup[Ku | None]`, because `KuService` names its getter `get_ku` and answers a miss with `ok(None)`. **Parameterize at every site** (`EntityLookup[Task]`, not bare): `Result` is invariant, so the type parameter is the only way the model survives the round trip, and an unparameterized handle makes `.value.title` unchecked again. These are *lookup slices*, never a domain's `*Operations` port — those are backend protocols no facade satisfies.

**Backend deps** for graph queries: `ku_backend` (`KuOperations`, the Ku facade's backend) and `ps_backend` (`KnowledgeContextOperations`, the PathStep backend's two knowledge-context reads, handed over by the composition root).

**Search dep:** `search_router` is post-wired in compose (typed against the `ScopedChunkRetrievalOperations` ISP slice), never a constructor param — ContextRetriever does not hold `Neo4jVectorSearchService` itself.

**Graph Integration:** Uses PsBackend for learning context queries, KuBackend for prerequisite analysis, and SearchRouter → `Neo4jVectorSearchService` for chunk-level vector similarity (`contentchunk_embedding_idx`).

---

## entities_rich — Required for Full Intelligence (March 2026)

`entities_rich` is an `EntitiesRich` TypedDict on `UserContext`, populated only when using `build_rich()` / `get_rich_unified_context()`. Keys: `"tasks"`, `"goals"`, `"habits"`, `"events"`, `"choices"`, `"principles"`, `"learning_paths"`, `"path_steps"`, `"ku"`; each item's `entity` is the node's model (`RichEntityItem[T]`).

Intelligence mixins that depend on `entities_rich`:
- `TemporalMomentumMixin` — habit streak tracking, at-risk detection
- `DomainBalanceMixin` — cross-domain activity ratios
- `PatternDetectionMixin` — recurrence + momentum signals

If `entities_rich` is empty, these mixins return empty signals and the daily plan degrades silently. Always use `get_rich_unified_context()` for Askesis routes — standard `get_user_context()` is for ownership checks and lightweight queries only.

---

## Entity Type Naming (March 2026, updated April 2026)

The entity types used in Askesis intelligence:

- **Activity (6):** Tasks, Goals, Habits, Events, Choices, Principles
- **Curriculum (3):** KU, PS, LP
- **Learning Loop (3):** UserEntry, EntryReport, Interaction
- **Cross-Cutting:** Calendar (aggregation system, not an entity type)

> Pre-February 2026: "Processing Domains" were called "Assignments, Journals, Reports". These were renamed in the Reports → Submissions + Reports migration (February 2026) and the EntityType rename (`AI_FEEDBACK → ACTIVITY_REPORT`, `FEEDBACK_REPORT → ENTRY_REPORT`) in March 2026.

---

## Feedback Services (March 2026)

The former `ActivityReviewService` was split into two focused services:

| Service | Protocol | `services.` attr | Responsibility |
|---------|----------|-----------------|----------------|
| `ActivityReportService` | `ActivityReportOperations` | `activity_report` | Processor-neutral CRUD: `create_snapshot`, `submit_feedback`, `persist`, `get_history`, `annotate`, `get_annotation` |
| `ReviewQueueService` | `ReviewQueueOperations` | `review_queue` | `ReviewRequest` node management: `request_review`, `get_pending_request`, `get_pending_reviews`, `is_pending_for`, `answer_request` |

---

## Protocol Interface

```python
from core.ports import AskesisOperations

# Type-safe dependency
def process_user(askesis: AskesisOperations) -> Result[...]:
    return await askesis.get_daily_work_plan(context)
```

**Sub-protocols (ISP):**
- `AskesisStateAnalysisOperations` (3 methods)
- `AskesisRecommendationOperations` (3 methods)
- `AskesisQueryOperations` (2 methods)
- `AskesisDomainSynthesisOperations` (8 methods)

---

## Relationship to UserContextIntelligence

| Aspect | UserContextIntelligence | Askesis |
|--------|------------------------|---------|
| **Architecture** | Modular mixin package | Facade with sub-services |
| **Core Question** | "What is my current state?" | "What should I do next?" |
| **Methods** | the nine hub methods | 17 members of `AskesisOperations`, eight of them wrappers onto hub methods |
| **Factory Pattern** | Creates instances per-request | Uses factory for synthesis |
| **Statefulness** | Stateless analysis | Maintains session context |

**Integration:** Askesis uses `UserContextIntelligenceFactory` to build the hub from a rich context and ask a hub method; its wrappers are the staged second door onto them (`/docs/roadmap/askesis-intelligence-doors.md`).

---

## Testing

```bash
# Unit tests
uv run pytest tests/unit -k askesis -v

# Integration tests (the live ones skip: they need --live-ai, a paid provider run —
# TESTING.md § The Test App's Tier)
uv run pytest tests/integration -k askesis -v

# Protocol compliance
uv run python -c "
from core.ports import AskesisOperations
from core.services.askesis_service import AskesisService
print('Protocol defined correctly')
"
```

---

## Facade-Level Intelligence (January 2026)

### Prerequisite Ordering

`AskesisService._order_by_prerequisites()` implements **Kahn's algorithm** for topological sort:

**Purpose:** Order KU UIDs so prerequisites come before dependents

**Algorithm:**
1. Query REQUIRES_KNOWLEDGE relationships from Neo4j
2. Build adjacency list and in-degree map
3. Start with nodes having zero in-degree (no prerequisites)
4. Process queue, decrementing in-degrees as nodes complete
5. Return ordered list (or original if cycle detected)

**Use Cases:**
- `get_optimal_learning_sequence()` - Orders learning recommendations
- `get_unblocking_priority_order()` - Orders by unlock impact
- Any method needing prerequisite-aware sequencing

---

## Implementation Completeness

### Functionality Status (March 2026)

| Component | Status | Notes |
|-----------|--------|-------|
| **IntentClassifier** | 100% | 7 intent types, 48 exemplars + GuidanceDetermination |
| **EntityExtractor** | 100% | Multi-domain extraction + bundle-scoped extraction |
| **ContextRetriever** | 100% | Semantic search, gap analysis, PS bundle loading (parallel fetching) |
| **QueryProcessor** | 100% | LP-scoped, GuidanceMode-aware pipeline in both entry points |
| **ResponseGenerator** | 100% | Action generation, context building, 4 guided system prompt builders |
| **UserStateAnalyzer** | 100% | State scoring via pure functions |
| **ActionRecommendationEngine** | 100% | Priority-based recommendations |
| **Facade (AskesisService)** | ~95% | Prerequisite ordering implemented |

**Overall:** ~95% functional

**Remaining Work:**
- Citation service integration (Phase 4C - planned)
- Advanced cross-domain synergy detection enhancements

---

## Related Documentation

- **Architecture:** [ASKESIS_ARCHITECTURE.md](../architecture/ASKESIS_ARCHITECTURE.md)
- **Search Integration:** [SEARCH_ARCHITECTURE.md](../architecture/SEARCH_ARCHITECTURE.md) — SearchRouter, the single path Askesis retrieves chunks through
- **Protocol Definition:** `/core/ports/askesis_protocols.py`
- **ADR-021:** UserContext Intelligence Modularization
- **ADR-029:** GraphNative Service Removal
