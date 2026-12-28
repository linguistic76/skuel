---
title: Principles Domain
created: 2025-12-04
updated: 2026-12-28
status: current
category: domains
tags: [principles, activity-domain, domain, reflections, planning]
---

# Principles Domain

**Type:** Activity Domain (6 of 6)
**UID Prefix:** `principle:`
**Entity Label:** `Principle`
**Config:** `PRINCIPLES_CONFIG` (from `core.models.relationship_registry`)

## Purpose

Principles represent core values and guiding beliefs that inform goals, choices, and habits. They provide the philosophical foundation for decision-making.

## Key Files

| Component | Location |
|-----------|----------|
| Model | `/core/models/principle/principle.py` |
| Request Models | `/core/models/principle/principle_request.py` |
| Relationships | `/core/services/principles/principle_relationships.py` |
| Core Service | `/core/services/principles/principles_core_service.py` |
| Search Service | `/core/services/principles/principles_search_service.py` |
| Alignment Service | `/core/services/principles/principles_alignment_service.py` |
| Learning Service | `/core/services/principles/principles_learning_service.py` |
| Intelligence Service | `/core/services/principles/principles_intelligence_service.py` |
| Intelligence Mixins | `_core_intelligence_mixin.py`, `_alignment_intelligence_mixin.py`, `_influence_mixin.py` |
| Facade Mixins | `_embodiment_mixin.py`, `_gravity_mixin.py`, `_enrichment_mixin.py` |
| Event Handler | `/core/services/principles/principle_event_handler_service.py` |
| Request Models | `/core/models/principle/principle_request.py` |
| **Planning Service** | `/core/services/principles/principles_planning_service.py` |
| Facade | `/core/services/principles_service.py` |
| Config | `PRINCIPLES_CONFIG` in `/core/models/relationship_registry.py` |
| UI Components | `/ui/activities/principles_views.py` |
| Routes | `/adapters/inbound/principles_ui.py` |
| Events | `/core/events/principle_events.py` |
| Context Types | `/core/models/context_types.py` (ContextualPrinciple, PracticeOpportunity) |

## Domain Enums

| Enum | Import | Values | YAML Field |
|------|--------|--------|------------|
| `PrincipleCategory` | `core.models.enums` | SPIRITUAL, ETHICAL, RELATIONAL, PERSONAL, PROFESSIONAL, INTELLECTUAL, HEALTH, CREATIVE | `category` |
| `PrincipleSource` | `core.models.enums` | PHILOSOPHICAL, RELIGIOUS, CULTURAL, PERSONAL, SCIENTIFIC, MENTOR, LITERATURE | `source` |
| `PrincipleStrength` | `core.models.enums` | CORE, STRONG, MODERATE, DEVELOPING, EXPLORING | `strength` |
| `AlignmentLevel` | `core.models.enums` | FLOURISHING, ALIGNED, MOSTLY_ALIGNED, EXPLORING, PARTIAL, DRIFTING, MISALIGNED, UNKNOWN | — (reflection scoring) |
| `TriggerType` | `core.models.enums` | GOAL, HABIT, EVENT, CHOICE, MANUAL | — (what activates a principle) |
| `Priority` | `core.models.enums` | LOW, MEDIUM, HIGH | `priority` |

**See:** [Enum Architecture](../architecture/ENUM_ARCHITECTURE.md)

## Facade Pattern (February 2026, mixins April 2026)

`PrinciplesService` delegates to sub-services + 3 focused mixins for consistency with Habits and Choices:

```python
class PrinciplesService(
    _EmbodimentMixin,     # expressions, alignment history, portfolio, integrity
    _GravityMixin,        # cross-domain links (goals, habits, knowledge, choices)
    _EnrichmentMixin,     # analytics summary, search, sources, prioritization
    KnowledgeIntelligenceDelegationMixin,
    BaseService[PrinciplesOperations, Principle],
):
```

**Facade Mixins** (`core/services/principles/`):
| Mixin | Purpose |
|-------|---------|
| `_EmbodimentMixin` | How values are lived — expressions, alignment history, portfolio, integrity |
| `_GravityMixin` | The gravitational pull — links to goals, habits, knowledge, choices |
| `_EnrichmentMixin` | Analytics and discovery — summary, search, sources, prioritization |

**Sub-services:**
| Service | Purpose |
|---------|---------|
| `core` | CRUD operations for principles |
| `search` | Text search, filtering, graph-aware queries |
| `alignment` | Graph-based goal/habit alignment assessment, motivational intelligence (via `CrossDomainQueryService`) |
| `learning` | Learning path integration and knowledge framing |
| `relationships` | Cross-domain links via `UnifiedRelationshipService` |
| `intelligence` | Conflict analysis, adherence trends, context enrichment |
| `planning` | Context-aware recommendations (January 2026) |
| `event_handler` | Event-driven cascade analysis and conflict intelligence (March 2026) |

Created via `create_common_sub_services()` factory + domain-specific services in facade `__init__`.

### Facade Aggregation Methods (March 2026)

| Method | Returns | Description |
|--------|---------|-------------|
| `get_analytics_summary(user_uid)` | `Result[dict]` | Analytics: total, core_count, active_count, overall_adherence, recent reflections |
| `get_filtered_context(user_uid, ...)` | `Result[ListContext]` | Filtered + sorted principles with stats |

`get_analytics_summary` orchestrates `core`, `alignment`, and `reflection` sub-services. Extracted from route-level `get_analytics_data` inner function.

### Appends Under the Lock

An expression (`create_principle_expression`, `POST /api/principles/expression?uid=`) and a
reflection's alignment-history entry (`record_principle_reflection`,
`POST /api/principles/reflection`) are each appended to the list as it stands under the
principle's lock: `PrinciplesCoreService.rewrite_principle`, over `rewrite_under_lock`
(ADR-087). The write carries the appended field alone (the reflection also its
`last_review_date`), so two appends at once are both kept and a status changed meanwhile is
never written back. Both announce `PrincipleUpdated`. The staged self-assessment
(`PrinciplesAlignmentService.assess_with_user_input`) appends to the same history under the
same lock (`rewrite_under_lock`).

## Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `uid` | `str` | Unique identifier |
| `user_uid` | `str` | Owner user |
| `title` | `str` | Principle title |
| `description` | `str?` | Principle description |
| `statement` | `str` | Core principle statement |
| `why_important` | `str?` | Why holding this principle matters |
| `source` | `str?` | Source/origin of principle |
| `domain` | `Domain?` | A subject area, or none (no door sets one; `category` answers from `principle_category`) |
| `priority` | `Priority` | Core, Important, Supporting |
| `is_core` | `bool` | Whether this is a core principle |
| `created_at` | `datetime` | When created |

## Relationships

### Outgoing (Principle → Other)

| Key | Relationship | Target | Description |
|-----|--------------|--------|-------------|
| `knowledge` | `GROUNDED_IN_KNOWLEDGE` | Ku | Knowledge that grounds principle (YAML: `connections.grounded_in_knowledge`) |
| `supported_goals` | `SUPPORTS_GOAL` | Goal | Goals this principle supports (YAML: `connections.supports_goal`). One edge per principle ↔ goal link, read from the goal as `supporting_principles` |
| `informed_choices` | `INFORMS_CHOICE` | Choice | Choices this principle informs (YAML: `connections.informs_choice`). One edge per principle ↔ choice link, read from the choice as `informing_principles` |

A principle ↔ goal link and a principle ↔ choice link are each one stored edge, whichever door made
it. `POST /api/principles/link` (`link_type=goal` or `choice`) writes it from this side;
`POST /api/goals/link-principle` and `POST /api/choices/link-principle` (and the goal's and choice's
frontmatter fields) write the same edge from the other, so both pages show it. Writing the
principle ↔ choice link from either side removes a mark that the choice went against the same
principle (one list at a time, the latest write winning); a file's line older than the mark does not
([Choices § Mark a Principle the Choice Went Against](choices.md#mark-a-principle-the-choice-went-against)).

### Incoming (Other → Principle)

| Key | Relationship | Source | Description |
|-----|--------------|--------|-------------|
| `embodying_habits` | `EMBODIES_PRINCIPLE` | Habit | Habits that embody this principle. Learning paths write `EMBODIES_PRINCIPLE` too (`connections.embodied_principles`); this view lists habits only |
| `supporting_principles` | `SUPPORTS_PRINCIPLE` | Principle | Related principles that support |
| `conflicting_principles` | `CONFLICTS_WITH_PRINCIPLE` | Principle | Potentially conflicting principles |
| `choices_gone_against` | `CONFLICTS_WITH_PRINCIPLE` | Choice | The owner's choices marked as going against this principle. Read-only here: the mark is made and removed on the choice's page, or in the choice's file (`connections.went_against`). The type is shared with `conflicting_principles`; each view names its kind, so a keyed read returns choices only or principles only |
| `aligned_tasks` | `ALIGNED_WITH_PRINCIPLE` | Task | Tasks aligned with principle |
| `demonstrating_events` | `DEMONSTRATES_PRINCIPLE` | Event | Events where this principle is practiced — the one event ↔ principle link, read from the event as `demonstrated_principles` |

### Bidirectional

- `SUPPORTS_PRINCIPLE` - Principle support relationships
- `CONFLICTS_WITH_PRINCIPLE` - Principle conflicts (principle ↔ principle). From a choice the same type is one-way: the choice went against the principle

## Cross-Domain Mappings

| Field | Target Label | Relationships |
|-------|--------------|---------------|
| `knowledge` | Ku | `GROUNDED_IN_KNOWLEDGE` |
| `supported_goals` | Goal | `SUPPORTS_GOAL` |
| `informed_choices` | Choice | `INFORMS_CHOICE` |
| `habits` | Habit | `EMBODIES_PRINCIPLE` |
| `tasks` | Task | `ALIGNED_WITH_PRINCIPLE` |

## Query Intent

**Default:** `QueryIntent.HIERARCHICAL`

| Context | Intent |
|---------|--------|
| `context` | `HIERARCHICAL` |
| `impact` | `HIERARCHICAL` |

## MEGA-QUERY Sections

- `core_principle_uids` - Core principle UIDs
- `entities_rich["principles"]` - Full principle data with graph context

## Scoring Weights

| Factor | Weight | Description |
|--------|--------|-------------|
| `alignment` | 0.5 | How aligned actions are |
| `goals` | 0.3 | Goal guidance strength |
| `knowledge` | 0.2 | Knowledge grounding |
| `habits` | 0.0 | Via embodiment |
| `tasks` | 0.0 | Via alignment |

## Principle Philosophy

Principles in SKUEL are:

1. **Foundational** - They ground decision-making
2. **Living** - They are embodied through habits
3. **Guiding** - They direct goals and choices
4. **Knowledge-based** - They are grounded in understanding

## Principle Conflict Detection

The `CONFLICTS_WITH_PRINCIPLE` relationship helps identify when principles may be in tension, enabling thoughtful resolution.

A choice carries the same edge type toward a principle it went against (the owner's mark on the choice's page or a line in the choice's file). The principle's page lists those choices under "Choices that went against this principle", apart from the choices it informs and from the principles it conflicts with; a choice is in at most one of the first two for a given principle. See [Choices § Mark a Principle the Choice Went Against](choices.md#mark-a-principle-the-choice-went-against).

## Search Methods

**Service:** `PrinciplesSearchService` (`/core/services/principles/principles_search_service.py`)

Its methods with their real signatures, its search fields, and which of its methods are staged: [Search Service Methods § PrinciplesSearchService](../reference/SEARCH_SERVICE_METHODS.md#principlessearchservice). That catalog is generated from the class, so it lists only what the class has.

## Intelligence Service (mixins April 2026)

`PrinciplesIntelligenceService` delegates to 3 focused mixins:

```python
class PrinciplesIntelligenceService(
    _CoreIntelligenceMixin,          # protocol bridges + graph context
    _AlignmentIntelligenceMixin,     # alignment assessment, dual-track, adherence trends
    _InfluenceMixin,                 # conflict detection, impact metrics, choice guidance
    BaseRelationshipAnalyticsService[PrinciplesOperations, Principle],
):
```

**Intelligence Mixins** (`core/services/principles/`):
| Mixin | Purpose |
|-------|---------|
| `_CoreIntelligenceMixin` | `get_performance_analytics`, `get_domain_insights`; inherits `get_with_context` from shared base |
| `_AlignmentIntelligenceMixin` | `assess_principle_alignment`, `assess_alignment_dual_track`, `get_principle_adherence_trends`, helpers |
| `_InfluenceMixin` | `get_principle_conflict_analysis`, `get_quick_principle_impact`, `batch_analyze_principle_adoption`, `get_choice_guidance_effectiveness` |

**See:** [Intelligence Services Index](../intelligence/INTELLIGENCE_SERVICES_INDEX.md)

## Planning Service (January 2026)

`PrinciplesPlanningService` provides context-aware principle recommendations following the `TasksPlanningService` pattern.

**Philosophy:** "Filter by attention needed, rank by relevance, enrich with insights"

**Pattern:** Context-First - All methods use `UserContext` for personalization.

### Planning Methods

| Method | Description |
|--------|-------------|
| `get_principles_needing_attention_for_user(context, limit)` | Principles that need review/practice |
| `get_contextual_principles_for_user(context, limit)` | Principles relevant to today's activities |
| `get_principle_practice_opportunities_for_user(context, principle_uid, limit)` | Activities that strengthen alignment |

### get_principles_needing_attention_for_user()

**THE KEY METHOD** - Surfaces principles that need attention based on:
- Days since last reflection (> 14 days triggers attention)
- Low alignment scores (< 0.5)
- Declining alignment trends
- High priority but underengaged

Returns `list[ContextualPrinciple]` sorted by attention urgency.

This method, `get_contextual_principles_for_user()` and `get_principle_practice_opportunities_for_user()` pass over a principle the rich context could not read (named in `UserContext.unread_rich_nodes`), never standing in an "Unknown" principle for it.

### get_contextual_principles_for_user()

Finds the user's active principles relevant to today — the daily plan's principle slot (method 1, via `get_aligned_principles_for_user`):
- Linked to an open task due today (`ALIGNED_WITH_PRINCIPLE`, through `principles_by_task`): +0.3 per task
- Supporting an active goal (`SUPPORTS_GOAL`, through `principles_by_goal`): +0.2 per goal
- Weighted by how deeply each is held: × (0.5 + `principle_priorities`) — CORE ×1.5 … EXPLORING ×0.7; a tie goes to the lower uid

Events are not read: `DEMONSTRATES_PRINCIPLE` has no writer (no link door on either end, no ingestion field).

Returns `list[ContextualPrinciple]` with connected activity UIDs.

### get_principle_practice_opportunities_for_user()

Identifies activities that could strengthen principle alignment:
- Today's open tasks aligned with each principle (`principles_by_task`)
- Prioritizes principles with low alignment (practice what you need)

Returns `list[PracticeOpportunity]` with guidance text.

### Context Types

**ContextualPrinciple** (`/core/models/context_types.py`):

| Field | Type | Description |
|-------|------|-------------|
| `uid` | `str` | Principle UID |
| `title` | `str` | Principle title |
| `attention_score` | `float` | How urgently needs attention (0-1) |
| `relevance_score` | `float` | Relevance to today's activities (0-1) |
| `alignment_score` | `float` | Current alignment level (0-1) |
| `alignment_trend` | `str` | "improving", "declining", "stable" |
| `days_since_reflection` | `int` | Days since last reflection |
| `attention_reasons` | `tuple[str, ...]` | Why principle needs attention |
| `suggested_action` | `str` | Actionable recommendation |
| `connected_task_uids` | `tuple[str, ...]` | Today's tasks connected to principle |
| `connected_goal_uids` | `tuple[str, ...]` | Active goals connected to principle |
| `practice_opportunity` | `str` | Description of practice opportunity |

**PracticeOpportunity** (`/core/models/context_types.py`):

| Field | Type | Description |
|-------|------|-------------|
| `principle_uid` | `str` | Principle this strengthens |
| `principle_name` | `str` | Principle name |
| `activity_type` | `str` | "task", "event", "goal", "habit" |
| `activity_uid` | `str` | Activity UID |
| `activity_title` | `str` | Activity title |
| `opportunity_type` | `str` | "direct_alignment", "practice_context", "reflection_trigger" |
| `guidance` | `str` | Actionable suggestion for user |

### Code Examples

```python
# Get principles needing attention
result = await principles_service.get_principles_needing_attention_for_user(
    context=user_context,
    limit=5,
)
for principle in result.value:
    print(f"{principle.title}: {principle.suggested_action}")
    # "Continuous Learning: Schedule time to reflect on this principle today"

# Get principles relevant to today
result = await principles_service.get_contextual_principles_for_user(
    context=user_context,
    limit=3,
)
for principle in result.value:
    print(f"{principle.title}: {principle.practice_opportunity}")
    # "Integrity: Connected to 2 tasks and 1 event today"

# Get practice opportunities
result = await principles_service.get_principle_practice_opportunities_for_user(
    context=user_context,
    principle_uid="principle.integrity",  # Optional, omit for all
    limit=5,
)
for opp in result.value:
    print(f"{opp.activity_title}: {opp.guidance}")
    # "Review quarterly budget: This task directly embodies your principle."
```

### Attention Score Calculation

The attention score (0-1) determines how urgently a principle needs attention:

| Factor | Weight | Description |
|--------|--------|-------------|
| Reflection gap | 0.4 | Days since reflection / (threshold × 2) |
| Alignment weakness | 0.35 | 1.0 - alignment_score |
| Trend decline | 0.25 | 1.0 if declining, 0.3 if stable, 0.0 if improving — the trend compares the last two dated `alignment_history` entries |

**Threshold:** Principles with attention_score < 0.3 are considered healthy.

### UserContext Fields Used

The planning service extracts data from `UserContext`:

| Field | Usage |
|-------|-------|
| `core_principle_uids` | Target principles for analysis |
| `entities_rich["principles"]` | Rich data with graph context |
| `principle_priorities` | How deeply each principle is held (`strength` → `PrincipleStrength.importance()`, rich build) — a "deeply held, but low alignment" reason |
| `today_task_uids` | Today's scheduled tasks |
| `active_goal_uids` | Current active goals |
| `principles_by_task` / `principles_by_goal` | Each task / goal → the active principles it is linked to (rich build, the `principle_support` statement; every link, unsliced) |
| `entities_rich["tasks"]` | Today's task titles for practice opportunities |

## Events/Publishing

The Principles domain publishes domain events for cross-service communication:

| Event | Trigger | Data |
|-------|---------|------|
| `PrincipleCreated` | Principle created | `principle_uid`, `user_uid`, `title` |
| `PrincipleUpdated` | Principle modified | `principle_uid`, `user_uid`, `changed_fields` |
| `PrincipleStrengthChanged` | Strength level changed | `principle_uid`, `user_uid`, `old_strength`, `new_strength` |
| `PrincipleReflectionRecorded` | Reflection saved | `reflection_uid`, `principle_uid`, `alignment_level` |
| `PrincipleConflictRevealed` | Conflict detected | `principle_uid`, `conflicting_principle_uid` |

**Event handling:** `PrincipleEventHandlerService` subscribes to `PrincipleStrengthChanged`, `PrincipleReflectionRecorded`, and `PrincipleConflictRevealed` for cascade analysis, cross-domain insights, and conflict resolution guidance. Other services subscribe for UserContext invalidation.

## UI Routes

`adapters/inbound/principles_ui.py` registers the list page (`/principles`, with `/principles/content` and `/principles/list-fragment` HTMX fragments), the detail page (`/principles/detail?uid=`) and the dual-track self-rate POST through `create_activity_ui_routes`; `create_principles_ui_routes` then registers the `/principles/choice-outcomes` section the detail page HTMX-loads (how the choices the principle informs turned out, `PrincipleChoiceOutcomes`) and the `/principles/create` and `/principles/edit` forms (GET + POST) itself. API routes live in `principles_api.py`.

## Code Examples

### Create a Principle

```python
from core.models.enums.principle_enums import PrincipleCategory
from core.models.principle.principle_request import PrincipleCreateRequest

request = PrincipleCreateRequest(
    title="Continuous Learning",
    statement="Commit to lifelong learning and growth",
    category=PrincipleCategory.INTELLECTUAL,
    why_important="Knowledge compounds over time, leading to wisdom",
)
result = await principles_service.create_principle(request, user_uid)
principle = result.value
```

### Record a Reflection

```python
from core.models.enums.principle_enums import AlignmentLevel

result = await principles_service.record_principle_reflection(
    principle_uid=principle.uid,
    user_uid=user_uid,
    alignment_level=AlignmentLevel.ALIGNED.value,
    evidence="Spent 2 hours studying new Python patterns today",
    trigger_type="habit",
    trigger_uid="habit.daily-learning",
)
# Publishes PrincipleReflectionRecorded; supply conflicting_principle_uid
# to also publish PrincipleConflictRevealed.
```

### Get Alignment Trend

```python
# How the activity that expresses the principle has moved over the window
result = await principles_service.get_principle_adherence_trends(
    principle_uid=principle.uid,
    days=30,
)
trends = result.value["trends"]
print(f"Trend: {trends['trajectory']}, {trends['average_weekly_activities']:.1f} a week")
```

The direction of the reflections themselves — whether the last two dated entries in the
principle's alignment history rose, fell or held — is each `ContextualPrinciple`'s
`alignment_trend` (`get_principles_needing_attention_for_user`, above).

### Assess Goal Alignment

```python
result = await principles_service.assess_goal_alignment(
    goal_uid="goal.learn-rust",
    user_uid=user_uid,
)
assessment = result.value
print(f"Overall alignment: {assessment.overall_alignment}")
for alignment in assessment.principle_alignments:
    ...
```

The evidence is the graph: a principle is aligned with a goal it supports
(`(Principle)-[:SUPPORTS_GOAL]->(Goal)`), whichever page made the link.

---

## API Routes (June 2026)

All ownership-verified unless otherwise noted.

| Route | Method | Description |
|-------|--------|-------------|
| `/api/principles/expression?uid=` | POST | Append a lived expression (context + behavior) |
| `/api/principles/portfolio` | GET | Authenticated user's complete principle portfolio |
| `/api/principles/integrity?uid=` | GET | Action-alignment integrity score for a principle |
| `/api/principles/link?uid=` | POST | Link the principle (query `uid`) to the body's `target_uid` — a goal / habit / Ku / principle / choice, per `link_type` (`PrincipleLinkType`). The target is admitted by the service: it exists, is of that kind, and is the caller's own or shared content; anything else is 404 |
| `/api/principles/links?uid=&link_type=` | GET | Cross-domain links (all, or one `PrincipleLinkType`; any other value is 400) |
| `/api/principles/impact?uid=` | GET | Quick impact metrics (adoption level, counts) |
| `/api/principles/batch-impact` | POST | Parallel adoption analysis for N principles |
| `/api/principles/choice-effectiveness?uid=` | GET | How the choices this principle informs turned out, all time (`PrincipleChoiceOutcomes`): count, how many are rated, and over the rated ones only the average satisfaction and good-outcome rate (`null` with none rated) (`INFORMS_CHOICE`, whichever page made the link). The principle page's outcome section (`GET /principles/choice-outcomes`) reads the same tally |
| `/api/principles/reflection` | POST | Record alignment evidence; publishes events |
| `/api/principles/link-knowledge` | POST | Link principle to a Ku (GROUNDED_IN_KNOWLEDGE); a `knowledge_uid` that is not a Ku is 404 |
| `/api/principles/children?uid=` | GET | Direct sub-principles |
| `/api/principles/parent?uid=` | GET | Immediate parent principle |
| `/api/principles/hierarchy?uid=` | GET | Full ancestor/sibling/child context |
| `/api/principles/remove-child` | POST | Remove a sub-principle relationship |

**Reflection request body** (`PrincipleReflectionRequest`):
```json
{
  "principle_uid": "principle.integrity",
  "alignment_level": "aligned",
  "evidence": "Kept my commitment despite pressure to cut corners",
  "trigger_type": "choice",
  "trigger_uid": "choice:...",
  "conflicting_principle_uid": null,
  "reflection_quality_score": 0.8
}
```
Publishes `PrincipleReflectionRecorded`. Supply `conflicting_principle_uid` to also fire `PrincipleConflictRevealed`.

---

## See Also

- [Goals Domain](goals.md) - Principles guide goals
- [Choices Domain](choices.md) - Principles inform choices
- [Habits Domain](habits.md) - Habits embody principles
- [Knowledge (KU) Domain](ku.md) - Principles grounded in knowledge
- [Intelligence Services Index](../intelligence/INTELLIGENCE_SERVICES_INDEX.md) - PrinciplesIntelligenceService
