---
title: Graph Access Patterns Guide
updated: 2026-12-11
category: patterns
related_skills:
- pytest
- neo4j-cypher-patterns
related_docs: []
---
# Graph Access Patterns Guide

**Status**: Official Architecture Guide

A relationship reaches code one of two ways. A few relationship facts are stored on the entity's
node as properties, and the model carries them (Pattern 1). Every other relationship is an edge,
and only a graph read returns it (Pattern 2). Which one applies is a fact about the field, not a
choice: a model's edge-backed field declares a non-stored `FieldStorage` role
(`core/models/field_storage.py`), and the mapper's writers keep it off the node.

---
## Related Skills

For implementation guidance, see:
- [@neo4j-cypher-patterns](../../.claude/skills/neo4j-cypher-patterns/SKILL.md)
- [@pytest](../../.claude/skills/pytest/SKILL.md)

## Overview

1. **Pattern 1: Properties on the entity** — a stored field such as `source_path_step_uid`, read
   off the model with no query
2. **Pattern 2: Graph reads** — an edge, read by a graph query: the context reader
   `get_with_context`, `GraphIntelligenceService.query_with_intent` / `get_entity_context`, or a
   relationship service's keyed reads

**Architectural Principle:** Models never generate Cypher strings. That lives in the persistence
adapter (`adapters/persistence/neo4j/`). The edge types a cross-domain read follows come from the
registry, `DomainRelationshipConfig.cross_domain_relationship_types`.

---

## Quick Decision Tree

```
┌──────────────────────────────────────┐
│   Need a relationship of an entity?  │
└──────────────┬───────────────────────┘
               │
               ▼
    ┌──────────────────────┐
    │  Is it a property    │ YES → Pattern 1 (the field)
    │  the node stores?    │       instant, no query
    └──────┬───────────────┘
           │ NO — it is an edge
           ▼
    ┌──────────────────────┐
    │  One entity's own    │ YES → Pattern 2: a keyed read
    │  links of one kind?  │       (relationships.get_related_uids)
    └──────┬───────────────┘
           │ NO
           ▼
    ┌──────────────────────┐
    │  Its neighborhood,   │ YES → Pattern 2: get_with_context
    │  across domains?     │       (registry edges) or a lens
    └──────────────────────┘
```

---

## Pattern 1: Properties on the Entity

### What It Is

A relationship fact the node stores. The six Activity models carry `source_path_step_uid`, the
step an engaged activity was spawned from; the PathStep engagement stamps it at spawn
(`core/services/ps_engagement/_spawn_orchestrator.py`). The model's module docstring lists its
stored links ("Cross-domain links (1): source_path_step_uid", `core/models/habit/habit.py`).

⚠ **An edge-backed field is not Pattern 1.** `Task.parent_uid`, `reinforces_habit_uid` and
`contributes_to_goal_uids` are create input: the create path turns each into an edge, and the
mapper never writes them to the node. A task read back has `parent_uid=None` whatever its parent;
its parent is a graph read, `tasks_service.get_parent_task(task_uid)`.

### When to Use

✅ **Use Pattern 1 when the fact is a stored field**:

1. **Instant checks** (did this habit come from a path step?)
2. **Simple queries** (`find_all_by(source_path_step_uid=...)`)
3. **Business logic** (model properties without DB access)
4. **Type safety** (IDE autocomplete, mypy validation)

### Code Examples

#### Example 1: Instant Relationship Check

```python
# File: /core/models/habit/habit.py (excerpt)

class Habit(UserOwnedEntity, entity_type=EntityType.HABIT):
    @property
    def is_from_path_step(self) -> bool:
        """Check if this habit originated from a path step."""
        return self.source_path_step_uid is not None
```

`Event.is_from_path_step` is the same property.

#### Example 2: Simple Query

```python
# File: /core/services/tasks/tasks_search_service.py (excerpt)

class TasksSearchService:
    async def get_tasks_for_path_step(self, step_uid: str, user_uid: UserUID) -> Result[list[Task]]:
        result = await find_all_by(
            self.backend,
            self.logger,
            "Tasks for a path step",
            source_path_step_uid=step_uid,
            user_uid=user_uid,
        )
        if result.is_error:
            return result
        step_tasks = self._to_domain_models(result.value, TaskDTO, Task)
        ...
        return Result.ok(step_tasks)
```

A path step is shared content, so the read is scoped to the viewer as well.

#### Example 3: Pre-Save Validation

A rule over the entity's own fields needs no read. The request model holds it, so a bad request is
refused before any service runs:

```python
# File: /core/models/task/task_request.py (excerpt)

class TaskCreateRequest(CreateRequestBase):
    @model_validator(mode="after")
    def validate_due_after_scheduled(self) -> TaskCreateRequest:
        """Due date must not be before scheduled date."""
        if self.due_date and self.scheduled_date and self.due_date < self.scheduled_date:
            raise ValueError("Due date cannot be before scheduled date")
        return self
```

---

## Pattern 2: Graph Reads

### What It Is

An edge is read by a query that infrastructure builds. The cross-domain reader is
`get_with_context`, inherited by every Activity and curriculum intelligence service from
`_CoreIntelligenceMixin`: it delegates to the domain's `UnifiedRelationshipService`, which
traverses the registry's edge types for the domain. For an explicit lens, a caller passes a
`QueryIntent` to `GraphIntelligenceService.query_with_intent`.
[INTENT_BASED_TRAVERSAL](INTENT_BASED_TRAVERSAL.md) describes the engine.

### When to Use

✅ **Use Pattern 2 when you need**:

1. **Any edge** (a parent, a goal a task contributes to, the knowledge it applies)
2. **Multi-hop traversal** (prerequisites of prerequisites)
3. **Cross-domain context** (Task → Knowledge → Goal)
4. **Analytics** (scores over an entity's links)
5. **Intelligence features** (Askesis context, recommendations)

### Architectural Separation

The **registry** supplies the edge vocabulary, infrastructure **builds queries**:

| Responsibility | Location | Example |
|---------------|----------|---------|
| Source edge vocabulary | `DomainRelationshipConfig.cross_domain_relationship_types` | Registry single source of truth |
| Build Cypher query | `semantic_queries.build_domain_context_with_paths()` | THE shared incident-edge-attributed producer (both graph readers); returns the center's owner's nodes and shared content only (published, under an owned center) |
| Execute query | `GraphIntelligenceService.query_with_intent()` | Runs against Neo4j; with no `relationship_types`, the intent's edge list from `cross_domain_backend._INTENT_EDGE_SETS` |
| Orchestrate flow | `_CoreIntelligenceMixin.get_with_context()` → `UnifiedRelationshipService.get_with_context()` | Reads the entity, then its registry-sourced context |

This separation means domain models have zero Cypher dependencies — if the persistence layer changed from Neo4j to PostgreSQL, the domain models wouldn't need to change.

### Code Examples

#### Example 1: Cross-Domain Context

```python
from core.models.enums import Domain
from core.utils.result_simplified import Result

# The registry's edges for Tasks (TASKS_CONFIG.cross_domain_relationship_types), two hops
result = await tasks_service.intelligence.get_with_context(task_uid, depth=2)
if result.is_error:
    return Result.fail(result)

task, context = result.value
knowledge = context.get_nodes_by_domain(Domain.KNOWLEDGE)  # the Kus it reaches
summary = context.get_summary()  # the counts, the domains involved, the depth reached
```

`GraphContext` (`core/models/graph_context.py`) holds `all_nodes`, `all_relationships`,
`total_nodes`, `total_relationships`, `domains_involved` and `max_depth_reached`.

#### Example 2: An Explicit Lens

```python
from core.models.enums import Domain
from core.models.query_types import QueryIntent

# PREREQUISITE follows REQUIRES_KNOWLEDGE / PREREQUISITE_FOR / ENABLES, three hops
context_result = await graph_intel.query_with_intent(
    domain=Domain.TASKS,
    node_uid=task_uid,
    intent=QueryIntent.PREREQUISITE,
    depth=3,
)
```

No caller selects a lens today: the context reader sends the registry's edges.

#### Example 3: Knowledge Around a Center, for Askesis

```python
# File: /core/services/askesis/context_relevance_engine.py (excerpt)

class ContextRelevanceEngine:
    async def _published_knowledge_around(self, center_uid: str) -> Result[list[_ReachedKnowledge]]:
        context_result = await self.graph_intel.get_entity_context(
            EntityUID(center_uid), GraphDepth.DIRECT
        )
        ...
```

`get_entity_context` follows every edge type (`QueryIntent.RELATIONSHIP`). A read repeated for many
entities runs a bounded number at once with `gather_bounded`, as
`ActivityKnowledgeIntelligenceService.discover_learning_opportunities` does.

---

## Using Both Patterns Together

### Example: Knowledge Impact of a Task

The task's own fields (Pattern 1) and the knowledge it links, read from its edges (Pattern 2).
This method is staged: no door calls it yet (`PLANNED_METHODS`, `scripts/detect_bloat.py`).

```python
# File: /core/services/tasks/_orchestration_mixin.py (excerpt)

class _OrchestrationMixin:
    async def analyze_task_knowledge_impact(self, task_uid: str) -> Result[dict[str, Any]]:
        ...
        task_result = await self.get_task(task_uid)
        if task_result.is_error:
            return Result.fail(task_result)

        task = task_result.value

        # GRAPH-NATIVE: Fetch relationship data from graph
        rels = await TaskRelationships.fetch(task.uid, self.relationships)

        knowledge_uids = rels.get_combined_knowledge_uids()
        impact_analysis = {
            "task_uid": task.uid,
            "title": task.title,
            "knowledge_complexity_score": task.calculate_knowledge_complexity(knowledge_uids),
            "learning_impact_score": task.calculate_learning_impact(knowledge_uids),
            "is_knowledge_bridge": task.is_knowledge_bridge(),
            "validates_mastery": task.validates_knowledge_mastery(),
            "combined_knowledge_uids": knowledge_uids,
        }

        return Result.ok(impact_analysis)
```

### Depth on Demand

A reader that goes deeper takes `depth`. The `/api/{domain}/context` route reads it from the query
string (default `GraphDepth.NEIGHBORHOOD`; below `GraphDepth.DIRECT` a 400, above
`GraphDepth.MAXIMUM` the cap) and passes it to `get_with_context(uid, depth)`.

---

## Pattern Selection Matrix

| Use Case | Pattern | Why |
|----------|---------|-----|
| Did this habit come from a path step? | **P1** | `source_path_step_uid` is stored |
| A learner's tasks from one step | **P1** | One query on a stored field |
| A rule over the entity's own fields | **P1** | The request model, before any read |
| A task's parent or subtasks | **P2** | `HAS_SUBTASK` is an edge |
| The goals a task contributes to | **P2** | `CONTRIBUTES_TO_GOAL` is an edge |
| Cross-domain context | **P2** | `get_with_context`, registry edges |
| Askesis knowledge around a center | **P2** | `get_entity_context` |
| Knowledge impact of a task | **P1 + P2** | Its fields and its knowledge edges |

---

## Code Review Checklist

When reviewing code that accesses relationships, ask:

### Pattern 1 Usage

- [ ] Is the field stored on the node (no non-stored `FieldStorage` role on its declaration)?
- [ ] Would a DB query be unnecessary overhead?
- [ ] Is this for validation or business logic?

**If YES to all** → Pattern 1 is correct

### Pattern 2 Usage

- [ ] Is the relationship an edge?
- [ ] Does this need multi-hop traversal or cross-domain context?
- [ ] Do the edge types come from the registry, or from an explicit `QueryIntent`?

**If YES** → Pattern 2 is correct

### Anti-Patterns

- [ ] Reading an edge-backed field off a read entity (`task.parent_uid` is always `None`)
- [ ] A graph query for a fact the node stores (use Pattern 1)
- [ ] A query per entity in a loop where one read serves them all
- [ ] Domain model generating Cypher strings (move to infrastructure)

---

## Performance Considerations

### Pattern 1 Performance

**Optimal for**:
- Instant checks (no DB query)
- Simple queries (one query on a stored property)
- Validation (pre-save, no round-trip)

**Not suitable for**: anything stored as an edge.

### Pattern 2 Performance

**Optimal for**:
- Multi-hop traversal (one query instead of a query per hop)
- Cross-domain context (one traversal)
- Analytics over an entity's links

**Costs**: a graph query per read; a read repeated for many entities runs a bounded number at once
(`gather_bounded`).

---

## Migration Guide

### From Pattern 1 to Pattern 2

A field the mapper skips is not on the node. A read entity carries one only where its read derives
it from the edge (a task's `contributes_to_goal_uid`, by `enrich_with_goal_links`), and no read
derives `parent_uid`:

```python
# Bad: parent_uid is an edge, never on the node, so this is always None
parent_uid = task.parent_uid
```

```python
# Good: the edge, read
parent_result = await tasks_service.get_parent_task(task.uid)
```

### From Pattern 2 to Pattern 1

A graph query for a fact the node stores:

```python
# Good: the stored field, no query
from_step = habit.is_from_path_step
```

---

## FAQ

### Q: When should I add a new UID field vs. using an edge?

**A:** An edge, unless the fact is a stamp the entity carries for life and reads constantly, as
`source_path_step_uid` is. The graph-native rule is that a relationship is an edge: a field kept
on the model for create input declares `CREATE_INPUT_META` (`core/models/field_storage.py`), and
the create path writes the edge.

### Q: Can I mix both patterns in the same method?

**A:** Yes: `analyze_task_knowledge_impact` (above) scores a task from its fields and from the
knowledge edges it reads.

### Q: How do I decide query depth for Pattern 2?

**A:** Use the `GraphDepth` constants (`core/constants.py`):

- **`DIRECT` (1)**: Immediate neighbors only
- **`NEIGHBORHOOD` (2)**: Neighbors + their neighbors — `get_with_context`'s default
- **`DEFAULT` (3)**: Rich context
- **`PREREQUISITE_CHAIN` (5)**: Prerequisite chains
- **`MAXIMUM` (10)**: The cap the context route accepts

### Q: Should domain models build Cypher queries?

**A:** No. The edge types come from the registry (`DomainRelationshipConfig.cross_domain_relationship_types`)
or from a `QueryIntent` a caller passes, and infrastructure turns them into Cypher
(`build_domain_context_with_paths`, run by `GraphIntelligenceService.query_with_intent`). This keeps
the core free of persistence technology dependencies.

### Q: What if a relationship doesn't exist in the model?

**A:** Then it is an edge, read by Pattern 2. A new relationship is an edge and a registry entry
(`core/models/relationship_registry.py`), not a model field.

### Q: How do I test Pattern 2 code?

**A:** Mock the GraphIntelligenceService and assert the traversal the code asked for. The
canonical Pattern 2 reader, `get_with_context()`, reaches it through the domain's
relationship service with the registry's edge vocabulary:

```python
from unittest.mock import AsyncMock, Mock

import pytest

from core.models.enums import Domain
from core.models.graph_context import GraphContext
from core.models.relationship_registry import TASKS_CONFIG
from core.models.task.task import Task
from core.ports.domain_protocols import TasksOperations
from core.services.infrastructure.graph_intelligence_service import GraphIntelligenceService
from core.services.tasks_service import TasksService
from core.utils.result_simplified import Result
from tests.helpers.knowledge_intelligence_stand_in import UnconsultedKnowledgeIntelligence

TASK_UID = "task_0123456789abcdef"


@pytest.fixture
def mock_graph_intelligence():
    mock = AsyncMock(spec=GraphIntelligenceService)
    mock.query_with_intent.return_value = Result.ok(
        Mock(spec=GraphContext, total_nodes=0, total_relationships=0)
    )
    return mock


async def test_task_context_traverses_the_registry_vocabulary(mock_graph_intelligence):
    backend = Mock(spec=TasksOperations)
    backend.get.return_value = Result.ok(
        Task(uid=TASK_UID, title="Draft the report", user_uid="user_0123456789abcdef")
    )
    service = TasksService(
        backend=backend,
        cross_domain_query=AsyncMock(),
        graph_intel=mock_graph_intelligence,
        activity_knowledge_intelligence=UnconsultedKnowledgeIntelligence(),
    )

    result = await service.intelligence.get_with_context(TASK_UID)

    assert result.is_ok
    mock_graph_intelligence.query_with_intent.assert_awaited_once_with(
        domain=Domain.TASKS,
        node_uid=TASK_UID,
        intent=TASKS_CONFIG.default_context_intent,
        depth=2,
        relationship_types=TASKS_CONFIG.cross_domain_relationship_types,
    )
```

---

## Related Documentation

- **Query Infrastructure**: `/adapters/persistence/neo4j/query/cypher/semantic_queries.py` (`build_domain_context_with_paths`, the context producer); `/adapters/persistence/neo4j/cross_domain_backend.py` (`_INTENT_EDGE_SETS`)
- **Graph Intelligence**: `/core/services/infrastructure/graph_intelligence_service.py` (`query_with_intent`, `get_entity_context`); cross-domain reader `core/services/intelligence/_core_intelligence_mixin.py` (`get_with_context`)
- **The non-stored fields**: `/core/models/field_storage.py` (`FieldStorage`, read by the mapper's writers in `/adapters/persistence/neo4j/neo4j_mapper.py`)
- **CLAUDE.md**: Section on "Search & Query Architecture"
