---
title: Intent-Based Graph Traversal
updated: 2026-11-29
category: patterns
related_skills: []
related_docs:
  - /docs/roadmap/intent-traversal-registry-convergence.md
---

# Intent-Based Graph Traversal Pattern

## Overview

One engine reads the graph around an entity:
`GraphIntelligenceService.query_with_intent(domain, node_uid, intent, depth=2, relationship_types=None)`
(`core/services/infrastructure/graph_intelligence_service.py`). It runs
`CrossDomainBackend.query_with_intent` (`adapters/persistence/neo4j/cross_domain_backend.py`), whose
Cypher is the shared producer `build_domain_context_with_paths`
(`adapters/persistence/neo4j/query/cypher/semantic_queries.py`), and turns the rows into a
`GraphContext` (`build_graph_context_from_domain_context`). Every path stays on the center's owner's
nodes and shared content.

Which edges a traversal follows:

- **`relationship_types` given:** exactly those edge types, capped at 100 matched paths.
- **No `relationship_types`:** the intent's edge list in `_INTENT_EDGE_SETS` (the four lenses below).
  A generic intent (`EXPLORATORY`, `SPECIFIC`, `AGGREGATION`, `RELATIONSHIP`) has no list, so the
  traversal follows every edge type, with no cap.

**Core Principle:** "One engine; the registry names the edges."

## The context reader: `get_with_context` (registry-sourced)

Every Activity and curriculum intelligence service inherits `get_with_context(uid, depth=2)` from
`_CoreIntelligenceMixin` (`core/services/intelligence/_core_intelligence_mixin.py`); Habits'
override only adds the habit's derived `success_rate`. It delegates to the domain's
`UnifiedRelationshipService.get_with_context` (`core/services/relationships/_intelligence_mixin.py`),
which reads the entity and calls `query_with_intent` with the domain's registry config
(`DomainRelationshipConfig`, `core/models/relationship_registry.py`):

- `intent` is the config's `default_context_intent`;
- `relationship_types` is the config's `cross_domain_relationship_types`.

So the edges come from the registry, and the intent only labels the result
(`GraphContext.query_intent`). The `/api/{domain}/context` route (`IntelligenceRouteFactory`) is
this read. Code and docs call it **mechanism B**, its name in the
[convergence roadmap](../roadmap/intent-traversal-registry-convergence.md).

## Usage

### Getting an entity with its graph context

```python
from core.utils.result_simplified import Result

# Each Activity and curriculum intelligence service inherits this read: GOALS_CONFIG's
# cross_domain_relationship_types, the result labelled GOALS_CONFIG.default_context_intent
# (GOAL_ACHIEVEMENT).
result = await goals_service.intelligence.get_with_context(goal.uid, depth=2)

# The same read, one layer down.
result = await goals_service.relationships.get_with_context(uid=goal.uid, depth=2)

if result.is_error:
    return Result.fail(result)
goal, context = result.value
# context.all_nodes         — related nodes, reached along the registry's edges
# context.all_relationships — edge data
```

## The generic neighborhood: `get_entity_context`

`GraphIntelligenceService.get_entity_context(entity_uid, depth=2)` reads the entity's stored
`entity_type` for its domain and calls `query_with_intent` with `QueryIntent.RELATIONSHIP` and no
`relationship_types`, so it follows every edge type. Its callers are the Askesis relevance engine
(`ContextRelevanceEngine`), `ActivityKnowledgeIntelligenceService.discover_learning_opportunities`
and the helpers in `core/utils/intelligence_queries.py`.

## QueryIntent Enum

**Location:** `core/models/query_types.py`

```python
class QueryIntent(Enum):
    EXPLORATORY = "exploratory"
    SPECIFIC = "specific"
    HIERARCHICAL = "hierarchical"
    PREREQUISITE = "prerequisite"
    PRACTICE = "practice"
    AGGREGATION = "aggregation"
    RELATIONSHIP = "relationship"
    GOAL_ACHIEVEMENT = "goal_achievement"
```

## Intent clause vocabularies

These are the edge lists of `_INTENT_EDGE_SETS` (`adapters/persistence/neo4j/cross_domain_backend.py`),
which `query_with_intent` selects from for a non-registry caller. The dict is the authority; re-read
it before relying on a row.

- **HIERARCHICAL** — `HAS_SUBTASK`, `HAS_SUBGOAL`, `HAS_SUBHABIT`, `HAS_SUBEVENT`,
  `HAS_SUBCHOICE`, `HAS_SUBPRINCIPLE`, `HAS_STEP`, `ORGANIZES`
- **PREREQUISITE** — `REQUIRES_KNOWLEDGE`, `PREREQUISITE_FOR`, `ENABLES`
- **PRACTICE** — `REINFORCES_KNOWLEDGE`, `APPLIES_KNOWLEDGE`
- **GOAL_ACHIEVEMENT** — `SUPPORTS_GOAL`, `REQUIRES_KNOWLEDGE`, `SUBGOAL_OF`, `CONTRIBUTES_TO_GOAL`
- **else** (EXPLORATORY / SPECIFIC / AGGREGATION / RELATIONSHIP) — generic traversal, no edge filter

A lens applies only when no `relationship_types` is passed, and no caller passes one of these four
today: the context reader always sends the registry's edges, and `get_entity_context` sends
`RELATIONSHIP`. The registry's `intent_mappings`, `get_intent_for_operation()` and the `intent`
argument of `UnifiedRelationshipService.get_with_context` have no caller either.

## Not built

The intent does not yet shape a registry-sourced traversal (depth, direction, which buckets lead),
and there is no per-domain analysis method over it (`get_goal_achievement_analysis` and the like do
not exist). Both are Phases 3–4 of the
[convergence roadmap](../roadmap/intent-traversal-registry-convergence.md), not started.

## Key Files

| Component | File |
|-----------|------|
| `QueryIntent` | `core/models/query_types.py` |
| `query_with_intent`, `get_entity_context` | `core/services/infrastructure/graph_intelligence_service.py` |
| The Cypher, `_INTENT_EDGE_SETS` | `adapters/persistence/neo4j/cross_domain_backend.py` → `build_domain_context_with_paths` (`adapters/persistence/neo4j/query/cypher/semantic_queries.py`) |
| Rows → `GraphContext` | `core/services/infrastructure/graph_record_transformer.py` |
| Registry config (intent + edges) | `core/models/relationship_registry.py` (`DomainRelationshipConfig`: `default_context_intent`, `cross_domain_relationship_types`, `intent_mappings`) |
| The context reader | `core/services/intelligence/_core_intelligence_mixin.py` → `core/services/relationships/_intelligence_mixin.py` |
| `@requires_graph_intelligence` | `core/utils/decorators.py` |
