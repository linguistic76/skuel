---
title: Secondary Entity Pattern
updated: 2026-11-29
category: patterns
related_skills: []
related_docs:
- /docs/patterns/STANDALONE_SERVICE_PATTERN.md
- /docs/patterns/SERVICE_CONSOLIDATION_PATTERNS.md
---

# Secondary Entity Pattern

When to use a standalone service for entities that track engagement with a primary entity.

---

## Overview

Secondary entities are graph-connected nodes that capture user engagement with a primary entity. They don't need the full `BaseService` machinery because they:

1. Are always queried via their parent entity
2. Don't need CRUD route factories
3. Handle ownership via User relationship, not `verify_ownership()`
4. Have simpler lifecycle (create, query, delete - rarely update)

---

## Examples in SKUEL

| Secondary Entity | Primary Entity | Service | Relationship Pattern |
|------------------|----------------|---------|---------------------|
| `HabitCompletion` | `Habit` | `HabitsCompletionService` | `(User)-[:COMPLETED]->(HabitCompletion)-[:COMPLETION_OF]->(Habit)` |
| `PrincipleReflection` | `Principle` | `PrinciplesReflectionService` | `(User)-[:OWNS]->(PrincipleReflection)-[:REFLECTS_ON]->(Principle)` |

---

## When to Use This Pattern

Use a secondary entity when:

1. **Tracking engagement over time** - Multiple records per primary entity
2. **Rich metadata per occurrence** - Quality scores, notes, timestamps
3. **Analytics required** - Trends, streaks, patterns
4. **Cross-domain triggers** - Links to what caused the engagement

### Contrast with Primary Entities

| Aspect | Primary Entity | Secondary Entity |
|--------|----------------|------------------|
| **Base Class** | `BaseService[Operations, Model]` | Standalone (no inheritance) |
| **Queried via** | Direct UID lookup | Parent entity |
| **CRUD routes** | Factory-generated | Custom minimal |
| **Ownership** | `verify_ownership()` | User relationship |
| **Updates** | Frequent | Rare (usually immutable) |
| **Examples** | Task, Goal, Habit, Principle | HabitCompletion, PrincipleReflection |

---

## Graph Schema

Secondary entities form a chain: **User → Secondary → Primary**

```
(User)-[:OWNS]->(PrincipleReflection)-[:REFLECTS_ON]->(Principle)
                                   |
                                   +-[:TRIGGERED_BY]->(Goal|Habit|Event|Choice)
                                   |
                                   +-[:REVEALS_CONFLICT]->(Principle)
```

```
(User)-[:COMPLETED]->(HabitCompletion)-[:COMPLETION_OF]->(Habit)
```

---

## Service Structure

### Constructor Pattern

Secondary entity services take the secondary backend directly:

```python
class PrinciplesReflectionService:
    """
    Service for principle reflection operations.

    Architecture Note:
        This service intentionally does NOT extend BaseService.
        PrincipleReflection is a "secondary entity" - it tracks engagement
        with a primary entity (Principle). This follows the HabitCompletion
        pattern established in HabitsCompletionService.
    """

    def __init__(
        self,
        backend: BackendOperations[PrincipleReflection],
        event_bus: Any | None = None,
    ) -> None:
        self.backend = backend
        self.event_bus = event_bus
        self.logger = get_logger("principles.reflection")
```

For services that need both primary and secondary access:

```python
class HabitsCompletionService:
    def __init__(
        self,
        habits_backend: BackendOperations[Habit],          # Primary (for validation)
        completions_backend: BackendOperations[HabitCompletion],  # Secondary
        event_bus: Any | None = None,
    ) -> None:
        self.habits_backend = habits_backend
        self.completions_backend = completions_backend
        self.event_bus = event_bus
```

---

## Core Methods

Secondary entity services typically have 4-6 focused methods:

| Method | Purpose |
|--------|---------|
| `save_*()` / `record_*()` | Create secondary record with relationships |
| `get_*_for_{primary}()` | Query by parent entity |
| `get_*_history()` | Time-range queries |
| `calculate_*_trend()` | Analytics over time |
| `get_cross_domain_*()` | Analyze triggers/sources |

### Example: PrinciplesReflectionService

```python
# Core operations
async def save_reflection(self, principle_uid, user_uid, alignment_level, evidence, ...) -> Result[PrincipleReflection]
async def get_reflections_for_principle(self, principle_uid, user_uid, limit) -> Result[list[PrincipleReflection]]

# Analytics
async def get_alignment_trend(self, principle_uid, user_uid, days) -> Result[AlignmentTrend]
async def get_cross_domain_insights(self, principle_uid, user_uid) -> Result[list[CrossDomainInsight]]

# Conflict detection
async def detect_conflicts(self, principle_uid, user_uid) -> Result[list[str]]
```

---

## Event Publishing

Secondary entity services publish domain events for cross-domain reactions:

```python
# PrinciplesReflectionService events
PrincipleReflectionRecorded  # New reflection saved
PrincipleConflictRevealed    # Conflict detected between principles

# HabitsCompletionService events
HabitCompleted               # Single completion
HabitCompletionBulk          # Batch completion
```

---

## Bootstrap Wiring

Secondary entity backends are created alongside primary backends, in
`create_all_backends` (`services_bootstrap/_backends.py`) — the one constructor of
every backend:

```python
# services_bootstrap/_backends.py — create_all_backends

# Primary backend
principles_backend = PrinciplesBackend(
    driver,
    NeoLabel.PRINCIPLE,
    Principle,
    prometheus_metrics=prometheus_metrics,
    base_label=NeoLabel.ENTITY,
)

# Secondary backend — single label
reflection_backend = UniversalNeo4jBackend[PrincipleReflection](
    driver,
    NeoLabel.PRINCIPLE_REFLECTION,
    PrincipleReflection,
    prometheus_metrics=prometheus_metrics,
)

# services_bootstrap/compose.py — the service receives the secondary backend
principles_reflection_service = PrinciplesReflectionService(
    backend=backends["reflection_backend"],
    event_bus=event_bus,
)
```

---

## Facade Integration

Secondary entity services are sub-services of the primary domain facade:

```python
class PrinciplesService(BaseService[PrinciplesOperations, Principle]):
    def __init__(self, ...):
        # Primary sub-services (extend BaseService)
        self.core = PrinciplesCoreService(...)
        self.search = PrinciplesSearchService(...)
        self.intelligence = PrinciplesIntelligenceService(...)

        # Secondary entity service (standalone)
        self.reflection = PrinciplesReflectionService(
            backend=principle_reflection_backend,
            event_bus=event_bus,
        )
```

Access via the facade, on the live instance: `habits_service.completions.record_completion(habit_uid=habit.uid, user_uid=user_uid)`.

> **The Principles example is illustrative, not live.** `PrinciplesReflectionService` is
> not built (`core/services/principles/__init__.py` lists it shelved), so
> `principles_service` has no `reflection` attribute; the backend for its nodes is still
> composed (`reflection_backend`, `services_bootstrap/_backends.py`). The shape is still the
> pattern; `HabitsCompletionService` (`habits_service.completions`) is the live instance of it.

---

## Presentation Delegation

Secondary entity services should NOT contain file format logic (CSV writers, JSON serializers, etc.). Delegate export formatting to pure functions in `core/utils/`:

```python
# core/utils/completion_exporter.py — pure functions, no domain logic
from core.utils.completion_exporter import export_completions_csv, export_completions_json

# Service delegates formatting, keeps orchestration
class HabitsCompletionService:
    def _export_csv(self, completions: list[HabitCompletion]) -> Result[str]:
        return Result.ok(export_completions_csv(completions))
```

The service owns **what** to export (fetching, filtering, date ranges). The exporter owns **how** to format it (StringIO, csv.writer, json.dumps).

---

## When NOT to Use This Pattern

Don't use secondary entities for:

1. **Entities with their own identity** - If users reference it directly, it's primary
2. **Simple status changes** - Use enum fields on primary entity
3. **Single occurrence per primary** - Use a field, not a separate node
4. **No analytics needed** - Simpler to store on primary entity

---

## See Also

- **Standalone services:** `/docs/patterns/STANDALONE_SERVICE_PATTERN.md`
- **Service consolidation:** `/docs/patterns/SERVICE_CONSOLIDATION_PATTERNS.md`
- **Event-driven architecture:** `/docs/patterns/event_driven_architecture.md`
