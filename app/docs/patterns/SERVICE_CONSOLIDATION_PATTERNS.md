---
title: Service Consolidation Patterns
updated: 2026-12-13
category: patterns
related_skills:
- base-analytics-service
- activity-domains
related_docs:
- /docs/decisions/ADR-025-service-consolidation-patterns.md
- /docs/decisions/ADR-031-baseservice-mixin-decomposition.md
- /docs/migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md
---

# Service Consolidation Patterns

Eight patterns to reduce boilerplate in SKUEL services, among them the explicit delegation methods every facade uses (§ 3). Every sample on this page runs as written.

## Quick Start

**Skills:** [@base-analytics-service](../../.claude/skills/base-analytics-service/SKILL.md), [@activity-domains](../../.claude/skills/activity-domains/SKILL.md)

For hands-on implementation:
1. Invoke `@base-analytics-service` for intelligence service patterns
2. Invoke `@activity-domains` for facade delegation patterns
3. See [BASESERVICE_QUICK_START.md](../guides/BASESERVICE_QUICK_START.md) for new developer onboarding
4. Continue below for the consolidation patterns

**Related ADRs:** [ADR-025](../decisions/ADR-025-service-consolidation-patterns.md), [ADR-031](../decisions/ADR-031-baseservice-mixin-decomposition.md)

---

**History:** the services' move onto `DomainConfig` is recorded in the [migration record](../migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md).

---

## Foundational Principle: Harmony Without Over-Generalization

The tactical patterns below (DomainConfig, explicit delegation, factory-created sub-services, etc.) exist in service of one design decision: **all 6 Activity Domains share the same seven common sub-services, and no domain opts out.** `core`, `search`, `relationships`, `intelligence`, `event_handler`, `learning`, `knowledge_intelligence` — every facade fills all seven. `create_common_sub_services()` builds `core`, `search`, `relationships`, `event_handler` and `learning` for all six, and `intelligence` only for the domain whose config declares an `intelligence_class` (Principles) — the other five construct theirs in the facade to pass `cross_domain_query` or a sibling sub-service. It passes `knowledge_intelligence` through: the shared instance every facade's constructor requires.

**The shared shape is a contract for interconnectivity, not a cage.** Unified search, user context aggregation, cross-domain relationship queries, the knowledge substance pipeline, ZPD assessment — these all work because every domain exposes the same surface in the same place. When the system asks "what is this user working on today," the answer doesn't care whether it comes from Tasks, Habits, or Events.

**Inside the shape, each domain keeps its voice.** Habits's `completions`/`patterns`, Events's `habits`, Principles's `alignment`, Tasks's `progress`/`scheduling`/`planning` are specific to their domain and belong nowhere else. Facade mixins (`_OrchestrationMixin`, `_GravityMixin`, etc.) organize domain-specific delegation methods by concern without leaking them into the shared layer.

**The harmony enables the uniqueness.** Without the shared shape, every cross-domain operation fragments into a case statement. Without the domain-specific sub-services, the model collapses into a generic "thing with a status" — exactly the over-generalization to avoid. One shape for what a domain owes the system, total freedom for what it owes itself.

**When adding a capability, ask in this order:**
1. Does it fit in the existing shared shape? (new method on an existing common sub-service)
2. Is it cross-domain infrastructure all 6 will benefit from? (extend `create_common_sub_services()` — raises the floor for every domain, as the April 2026 Tasks learning extraction did)
3. Is it genuinely domain-specific? (new domain-specific sub-service or facade mixin — keep it out of the shared layer)

Never promote a capability only one domain uses into a common sub-service. Never push a genuinely domain-specific concern into a shared sub-service.

**See:** `.claude/skills/activity-domains/SKILL.md` § "Harmony Without Over-Generalization" for the canonical statement with examples.

**Structural contract vs. consultation contract.** Service Consolidation describes the *structural contract* — which 7 sub-services every facade owns and how they are composed. The [Shared Signal Pattern](SHARED_SIGNAL_PATTERN.md) describes the orthogonal *consultation contract* — how a cross-cutting concern (Knowledge today; Calendar and user-capacity next) is injected into each facade as a narrow protocol + delegation mixin. Together, they answer two different questions: "what does a facade own?" and "what does a facade consult?" The `knowledge_intelligence` sub-service sits at the intersection — structurally a common sub-service, functionally the first realization of Shared Signal.

---

## 1. DomainConfig Dataclass

**Status:** ✅ Production

A service's configuration is one immutable `DomainConfig`, set as the class attribute `_config`
and read by the six `BaseService` mixins. Its fields (with their defaults and readers), the two
factories, how a service reads its config, and what stays a class attribute:
[CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md](CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md).

```python
from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import create_activity_domain_config


class TasksSearchService(BaseService["TasksOperations", Task]):
    _config = create_activity_domain_config(
        dto_class=TaskDTO,
        model_class=Task,
        date_field="due_date",
        completed_statuses=(EntityStatus.COMPLETED.value,),
    )
```

The time queries read their date field and excluded statuses from it: `get_user_items_in_range` filters on `date_field` and leaves out `completed_statuses` unless asked to include them; `get_upcoming` and `get_overdue` filter on `date_field`, and they and `get_active` leave out `temporal_exclude_statuses`. No class attribute sets their date field or excluded statuses.

### Factory Functions

Use the appropriate factory for your domain type:

| Factory | Use For | Key Difference |
|---------|---------|----------------|
| `create_activity_domain_config()` | Tasks, Goals, Habits, Events, Choices, Principles | `user_ownership_relationship=RelationshipName.OWNS` (search is `OWNER_ONLY`) |
| `create_curriculum_domain_config()` | Ku, PathStep, LearningPath | `user_ownership_relationship=None` unless passed (search is `PUBLIC`) |

A service outside both families builds `DomainConfig` directly: the Exercise, RevisedExercise, UserEntry, Group, Interaction, FormTemplate, FormSubmission and `ContentEnrichmentService` services.

### Activity Domain Factory

```python
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.domain_config import create_activity_domain_config

_config = create_activity_domain_config(
    dto_class=TaskDTO,  # Required: DTO class
    model_class=Task,  # Required: Domain model class
    date_field="due_date",  # Optional: Default "created_at"
    completed_statuses=("completed",),  # Optional: Status values for completion
    category_field="category",  # Optional: Default "category"
    search_fields=("title", "description"),  # Optional: Default ("title", "description")
    search_order_by="created_at",  # Optional: Default "created_at"
)
```

### Curriculum Domain Factory

```python
from core.models.pathways.path_step import PathStep
from core.models.pathways.path_step_dto import PathStepDTO
from core.services.domain_config import create_curriculum_domain_config

_config = create_curriculum_domain_config(
    dto_class=PathStepDTO,
    model_class=PathStep,
    search_fields=("title", "intent", "description"),  # PathStep searches its intent too
    category_field="nous",  # PathStep groups by NOUS topic (the factory's default is "domain")
)
assert _config.search_order_by == "updated_at"  # the curriculum factory's default
```

### DomainConfig Fields Reference

One table, beside the fields' readers: [CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md § DomainConfig](CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md#domainconfig).

### Accessing Config Values in BaseService

`BaseService` reads each field as an attribute of the typed config `_get_config_cls()` returns (`DomainConfig | None`; no class attribute is consulted, and mypy checks every field name) and through the config-resolved properties; `__init__` copies `dto_class`, `model_class` and `prerequisite_relationships` onto `_dto_class`, `_model_class` and `_prerequisite_relationships`:

```python
from unittest.mock import Mock

from core.services.tasks.tasks_search_service import TasksSearchService

service = TasksSearchService(backend=Mock())

config = service._get_config_cls()
assert config is not None
assert config.date_field == "due_date"
assert service.search_fields == ("title", "description")  # a config-resolved property
```

---

## 2. BaseService Mixin Decomposition

`BaseService` is composed of six focused mixins, one concern each (Single Responsibility Principle).

**Decision context:** See [ADR-031](../decisions/ADR-031-baseservice-mixin-decomposition.md) for the full decomposition rationale.

### The Problem

When ADR-031 was decided, `BaseService` had grown to 2,973 lines handling CRUD, search, graph traversal, ownership, progress tracking, and context enrichment - violating SRP and making changes risky for all 6 Activity Domains. ADR-031 split it into seven mixins; the user-progress mixin it listed is no longer one of them.

### The Solution

The class statement of `core/services/base_service.py` (its body elided). Old-style type variables let the update type `U` carry a default, so a service names two type arguments unless it has an update intent of its own:

```python
from typing import Generic, TypeVar

from core.models.protocols import DomainModelProtocol
from core.models.update_contracts import RawChanges, SupportsToChanges
from core.ports import BackendOperations
from core.services.mixins import (
    ContextOperationsMixin,
    ConversionHelpersMixin,
    CrudOperationsMixin,
    RelationshipOperationsMixin,
    SearchOperationsMixin,
    TimeQueryMixin,
)

B = TypeVar("B", bound=BackendOperations)
T = TypeVar("T", bound=DomainModelProtocol)
U = TypeVar("U", bound=SupportsToChanges, default=RawChanges)


class BaseService(
    ConversionHelpersMixin[T],  # DTO conversion, result handling
    CrudOperationsMixin[B, T, U],  # create, get, update, delete, ownership
    SearchOperationsMixin[B, T],  # search, filtering, graph-aware search
    RelationshipOperationsMixin[B, T],  # graph relationships, prerequisites
    TimeQueryMixin[B, T],  # date range, upcoming, overdue, active
    ContextOperationsMixin[B, T],  # get_with_content
    Generic[B, T, U],
):
    """Unified base service, composed of focused mixins."""
```

### Mixin Responsibilities

| Mixin | Location | Responsibility |
|-------|----------|----------------|
| `ConversionHelpersMixin` | `mixins/conversion_helpers_mixin.py` | DTO conversion, `_to_domain_model`, `_to_domain_models`, `_validate_required_user_uid` |
| `CrudOperationsMixin` | `mixins/crud_operations_mixin.py` | `create`, `get`, `update`, `delete`, `verify_ownership` + pre-validation hooks (`_validate_create`, `_validate_update`) + post-lifecycle hooks (`_post_create`, `_post_update`, `_post_delete`) |
| `SearchOperationsMixin` | `mixins/search_operations_mixin.py` | `search`, `get_by_status`, `graph_aware_faceted_search` |
| `RelationshipOperationsMixin` | `mixins/relationship_operations_mixin.py` | `add_relationship`, `traverse`, `get_prerequisites` |
| `TimeQueryMixin` | `mixins/time_query_mixin.py` | `get_user_items_in_range`, `get_upcoming`, `get_overdue`, `get_active` (config-driven via `date_field` + `temporal_exclude_statuses` + `temporal_secondary_sort` + `completed_statuses`) |
| `ContextOperationsMixin` | `mixins/context_operations_mixin.py` | `get_with_content` |

### Fail-Fast Philosophy

All mixins follow SKUEL's fail-fast philosophy - no fallback paths. A method that would convert rows and finds no DTO or model class answers an error naming them, never a second read path:

```python
from unittest.mock import Mock

from core.services.base_service import BaseService


class Unconfigured(BaseService):
    """No DomainConfig: no DTO or model class to convert rows with."""


result = await Unconfigured(Mock()).get_active("user_0123456789abcdef")

assert result.is_error
assert "must configure dto_class and model_class" in result.expect_error().message
```

### Benefits

- **Single Responsibility**: Each mixin has one reason to change
- **Zero Breaking Changes**: All public methods remain accessible via inheritance
- **Testable Units**: Mixins can be tested in isolation
- **Clear Organization**: Easy to find code by responsibility

### Usage

A service extends `BaseService` and declares its config; every mixin method comes with it:

```python
from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import create_activity_domain_config


class TasksCoreService(BaseService["TasksOperations", Task]):
    _config = create_activity_domain_config(
        dto_class=TaskDTO,
        model_class=Task,
        date_field="due_date",
        completed_statuses=(EntityStatus.COMPLETED.value,),
    )
```

---

## 3. Explicit Delegation Methods (February 2026)

All 9 facade services use explicit `async def` delegation methods — MyPy-native, no mixin needed.

### The Problem (Historical)

`FacadeDelegationMixin` (deleted February 2026) generated delegation methods dynamically via a `_delegations` dict. This required a parallel `facade_protocols.py` file to make the dynamic methods visible to MyPy — a three-way synchronization burden (service class, delegations dict, protocol file).

### The Solution

Two of `TasksService`'s delegations (`core/services/tasks_service.py`), each typed as the sub-service method it calls:

```python
from core.models.task.task import Task
from core.models.type_hints import UserUID
from core.services.base_service import BaseService
from core.services.tasks.tasks_core_service import TasksCoreService
from core.utils.result_simplified import Result


class TasksService(BaseService["TasksOperations", Task]):
    core: TasksCoreService

    # Explicit delegation — MyPy-native, no mixin needed
    async def get_task(self, task_uid: str) -> Result[Task]:
        return await self.core.get_task(task_uid)

    async def get_user_tasks(self, user_uid: UserUID) -> Result[list[Task]]:
        return await self.core.get_user_tasks(user_uid)
```

### How It Works

1. Every delegated method is a real `async def` on the class
2. MyPy sees all methods natively — no protocol workaround required
3. Route files import the concrete service class as the type hint

### Route Files Use Concrete Class Types

A route factory names the facade class itself. The signature of `create_tasks_api_routes` (`adapters/inbound/tasks_api.py`):

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.ports import ConnectionFetchOperations
    from core.services.goals_service import GoalsService
    from core.services.tasks.task_grounding_service import TaskGroundingService
    from core.services.tasks_service import TasksService


def create_tasks_api_routes(
    rt: RouteDecorator,
    tasks_service: TasksService,
    goals_service: GoalsService,
    connection_fetch_backend: ConnectionFetchOperations,
    grounding_service: TaskGroundingService | None = None,
) -> None:
    """Register Tasks API routes."""
```

### Underscore Prefix Convention

Parameters with underscore prefix (e.g., `_filters`, `_domain_filter`) indicate **placeholders for future implementation**:

`UserContext.get_stalled_goals` (`core/services/user/unified_user_context.py`) takes a threshold it does not read yet:

```python
def get_stalled_goals(self, _threshold_days: int = 14) -> list[str]:
    """Get goals with no recent progress"""
    # Simplified version based on low progress
    return [
        uid
        for uid in self.active_goal_uids
        if self.goal_progress.get(uid, 0) < 0.1  # Less than 10% progress
    ]
```

**Convention meaning:**
- `_param` = "This parameter exists in the signature but is not yet implemented"
- NOT "This parameter is unused and should be deleted"

### Custom Logic Methods

For methods requiring orchestration across sub-services, write the logic directly. `TasksService.link_task_to_knowledge` reads through `core`, writes through `relationships`, and announces only a link its write created:

```python
from core.models.task.task import Task
from core.services.base_service import BaseService
from core.services.mixins.link_edge_guard import KNOWLEDGE_FAR_END
from core.services.relationships import UnifiedRelationshipService
from core.services.tasks.tasks_core_service import TasksCoreService
from core.utils.result_simplified import Result


class TasksService(BaseService["TasksOperations", Task]):
    core: TasksCoreService
    relationships: UnifiedRelationshipService

    # Custom logic (not a delegation — orchestrates two sub-services)
    async def link_task_to_knowledge(
        self,
        task_uid: str,
        knowledge_uid: str,
        knowledge_score_required: float = 0.8,
        is_learning_opportunity: bool = False,
    ) -> Result[bool]:
        task = await self.core.get_task(task_uid)
        if task.is_error:
            return Result.fail(task)
        created = await self.relationships.write_link(
            "knowledge",
            task_uid,
            knowledge_uid,
            {
                "knowledge_score_required": knowledge_score_required,
                "is_learning_opportunity": is_learning_opportunity,
            },
            far_end=KNOWLEDGE_FAR_END,
        )
        if created.is_error:
            return Result.fail(created)
        if created.value:
            await self.core.publish_knowledge_applied(task.value, [knowledge_uid])
        return Result.ok(True)
```

### Benefits

- **2,422 lines removed** — no mixin, no protocol file, no three-way sync
- **MyPy-native** — all methods visible without workarounds
- **One file** — everything in the service class itself
- **No ceremony** — add a method, it just works

---

## 4. Relationship Registry

`core/models/relationship_registry.py` is the single source of truth for relationship definitions: one `DomainRelationshipConfig` per domain it covers, holding its `UnifiedRelationshipDefinition`s, keyed by Neo4j label in `LABEL_CONFIGS`. `UnifiedRelationshipService` consumes a domain's config directly.

### Generated values for a DomainConfig

Two generator functions, keyed by label, turn a domain's definitions into values a `DomainConfig` can carry:

```python
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import (
    generate_graph_enrichment,
    generate_prerequisite_relationships,
)

task_prerequisites = generate_prerequisite_relationships("Task")  # list[RelationshipName]
task_patterns = generate_graph_enrichment("Task")  # list[tuple[str, str, str, str]]

assert all(isinstance(rel, RelationshipName) for rel in task_prerequisites)
assert all(len(pattern) == 4 for pattern in task_patterns)
```

- `generate_prerequisite_relationships` is live: both factories call it, so a factory-built config carries its domain's prerequisite types (`DomainConfig.prerequisite_relationships`, which `BaseService.__init__` copies onto the service).
- `generate_graph_enrichment` is staged: no config uses it. Faceted search reads `DomainConfig.graph_enrichment_patterns`, which only the Exercise and RevisedExercise configs set, written by hand. The neighbours a generated pattern reaches carry no ownership or publication wall, and the wall comes first: [activity-links-registered-residuals.md](../roadmap/activity-links-registered-residuals.md) § Search enrichment.

### Graph Enrichment Pattern Format

```python
# Format: (relationship_type, target_label, context_name[, direction])
("APPLIES_KNOWLEDGE", "Entity", "applied_knowledge", "outgoing")
```

| Field | Purpose |
|-------|---------|
| `relationship_type` | The Neo4j relationship type |
| `target_label` | The Neo4j label of related nodes |
| `context_name` | The key in `_graph_context` (and `<context_name>_count`) |
| `direction` | `"outgoing"`, `"incoming"`, or `"both"`; a three-element pattern is outgoing |

### Which Labels the Registry Holds

Every key of `LABEL_CONFIGS`, read from the registry rather than copied here (a copied table goes stale):

```python
from core.models.relationship_registry import LABEL_CONFIGS, generate_graph_enrichment

for label, config in LABEL_CONFIGS.items():
    print(
        label,
        len(generate_graph_enrichment(label)),  # one-hop patterns (staged)
        len(config.prerequisite_relationship_names),
        len(config.enables_relationship_names),
    )
```

### Adding New Relationships

To add a new relationship pattern:

1. Add a `UnifiedRelationshipDefinition` to the domain's `DomainRelationshipConfig.relationships` tuple in `/core/models/relationship_registry.py`
2. Use `RelationshipName` enum — add a new enum value if needed

A definition as `TASKS_CONFIG` holds it:

```python
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import UnifiedRelationshipDefinition

UnifiedRelationshipDefinition(
    RelationshipName.APPLIES_KNOWLEDGE,
    "Entity",  # target_label
    "outgoing",  # direction
    "applied_knowledge",  # context_field_name
    "knowledge",  # method_key
    use_confidence=True,
    yaml_field_path="connections.applies_knowledge",
    page_heading="Knowledge this task applies",
)
```

---

## 5. Domain-Specific Factories (Curriculum)

Specialized factory functions for curriculum domains with complex initialization requirements.

### The Problem

Activity domains use `create_common_sub_services()` with standard signatures. Some curriculum domains have non-standard requirements:

- **PS**: 12 factory slots (`PsSubServices`) built in a fixed order — `semantic` takes `intelligence`, `organization` takes `core` — plus `progress`, built in the facade
- **LP**: 5 sub-services + cross-domain dependency (requires `ps_service`)
- **KU**: Uses generic `create_curriculum_sub_services()` factory (4 sub-services)

### The Solution

Domain-specific factory functions in `/core/services/curriculum_domain_config.py`:

```python
from core.services.curriculum_domain_config import (
    LpSubServices,
    PsSubServices,
    create_lp_sub_services,
    create_ps_sub_services,
)
```

### PS Factory

The call `PsService.__init__` makes (`core/services/ps_service.py`), here on stand-ins (`Mock()`) for the backends and services the composition root passes it:

```python
from unittest.mock import Mock

from core.services.curriculum_domain_config import PsSubServices, create_ps_sub_services
from core.services.ps.ps_progress_service import PsProgressService

backend, graph_intel, ps_intelligence_backend = Mock(), Mock(), Mock()
event_bus = None

subs: PsSubServices = create_ps_sub_services(
    backend=backend,
    _chunking_service=None,
    graph_intel=graph_intel,
    event_bus=event_bus,
    user_service=None,
    _vector_search_service=None,
    _embeddings_service=None,
    ps_intelligence_backend=ps_intelligence_backend,
)

# PsService assigns each of the 12 slots (self.core = subs.core, ..., self.organization =
# subs.organization) and builds progress itself, outside the factory:
progress = PsProgressService(backend=backend, event_bus=event_bus)
```

**Creation Order (the factory's fixed sequence):**
1. `UnifiedRelationshipService` (needed by intelligence)
2. `PsIntelligenceService` (takes `relationships`)
3. `PsCoreService` (backend only)
4. `PsSearchService`, `PsGraphService`, `PsSemanticService` (takes `intelligence`), `PsPracticeService`, `PsMasteryService`, `PsAdaptiveService`, `PsApplicationDiscoveryService`, `PsContextService`, `PsOrganizationService` (takes `core`)

### KU — Generic Factory

KU uses `create_curriculum_sub_services()` for 4 standard sub-services:

The call `KuService.__init__` makes, on stand-ins:

```python
from unittest.mock import Mock

from core.services.curriculum_domain_config import (
    CurriculumCommonSubServices,
    create_curriculum_sub_services,
)
from core.services.ku.ku_intelligence_service import KuIntelligenceService

common: CurriculumCommonSubServices[KuIntelligenceService] = create_curriculum_sub_services(
    backend=Mock(),
    graph_intel=Mock(),
    event_bus=None,
)
# KuService assigns common.core, common.search (the sub-service ATTRIBUTE SearchRouter
# resolves), common.relationships and common.intelligence to the same-named attributes.
```

### LP Factory

The call `LpService.__init__` makes, on stand-ins (the real `ps_service` is the composition root's `PsService`):

```python
from unittest.mock import Mock

from core.services.curriculum_domain_config import LpSubServices, create_lp_sub_services

subs: LpSubServices = create_lp_sub_services(
    backend=Mock(),
    ps_service=Mock(),  # Cross-domain dependency
    graph_intel=Mock(),
    event_bus=None,
    progress_backend=None,
    user_service=None,
)
# LpService assigns subs.core, subs.search, subs.relationships, subs.intelligence and
# subs.progress to the same-named attributes.
```

**Creation Order (handles cross-domain dependency):** the `LpBackend` all five share is built in the composition root; then
1. `LpSearchService`, `UnifiedRelationshipService`
2. `LpCoreService` (backend only)
3. `LpProgressService`
4. `LpIntelligenceService` (reads `ps_service.intelligence`)

### Factory Return Types

```python
from dataclasses import dataclass

from core.services.lp.lp_core_service import LpCoreService
from core.services.lp.lp_intelligence_service import LpIntelligenceService
from core.services.lp.lp_progress_service import LpProgressService
from core.services.lp.lp_search_service import LpSearchService
from core.services.ps.ps_adaptive_service import PsAdaptiveService
from core.services.ps.ps_application_discovery_service import PsApplicationDiscoveryService
from core.services.ps.ps_context_service import PsContextService
from core.services.ps.ps_core_service import PsCoreService
from core.services.ps.ps_graph_service import PsGraphService
from core.services.ps.ps_intelligence_service import PsIntelligenceService
from core.services.ps.ps_mastery_service import PsMasteryService
from core.services.ps.ps_organization_service import PsOrganizationService
from core.services.ps.ps_practice_service import PsPracticeService
from core.services.ps.ps_search_service import PsSearchService
from core.services.ps.ps_semantic_service import PsSemanticService
from core.services.relationships import UnifiedRelationshipService


@dataclass
class PsSubServices:
    core: PsCoreService
    search: PsSearchService
    graph: PsGraphService
    semantic: PsSemanticService
    practice: PsPracticeService
    mastery: PsMasteryService
    relationships: UnifiedRelationshipService
    intelligence: PsIntelligenceService
    adaptive: PsAdaptiveService
    application_discovery: PsApplicationDiscoveryService
    context_service: PsContextService
    organization: PsOrganizationService

@dataclass
class LpSubServices:
    core: LpCoreService
    search: LpSearchService
    relationships: UnifiedRelationshipService
    intelligence: LpIntelligenceService
    progress: LpProgressService
```

### When to Use Each Factory

| Domain | Factory | Reason |
|--------|---------|--------|
| **KU** | `create_curriculum_sub_services(backend, graph_intel, event_bus)` | Standard 4-service pattern |
| **PS** | `create_ps_sub_services()` | 12 factory slots + non-standard wiring (PathStep IS curriculum content) |
| **LP** | `create_lp_sub_services()` | 5 services + cross-domain dependency |

### Benefits

1. **Encapsulation**: Complex initialization logic in one place
2. **Testability**: Factory functions are independently testable
3. **Single Responsibility**: Facades orchestrate, factories construct
4. **Documentation**: Factory docstrings explain initialization order
5. **Consistency**: All curriculum domains now follow factory pattern

---

## 6. Cross-Domain Read Consolidation (April 2026)

**Problem:** Cross-domain reads were scattered across domain backends and services. Each domain had its own N+1 pattern: fetch all entities of one type, then fan-out queries for related entities in another type, then join in Python. This is the relational-brain pattern — treating the graph like SQL tables you join in application code. Cross-domain Cypher lived on the wrong domain's backend (e.g., `ChoicesBackend` knew about Principles, `GoalsBackend` knew about Tasks).

**Solution:** `CrossDomainQueryService` (`core/services/cross_domain/cross_domain_query_service.py`) — 9 methods, each running exactly one Cypher query across 2+ domain labels, returning a typed result built from `cross_domain_types.py`: a frozen dataclass (six methods), a tuple of them (`get_habit_knowledge_reinforcement`), or a `dict` keyed by uid (`get_embodiment_rates_7d` → `dict[str, float]`; `get_goals_for_tasks_batch` → `dict[str, tuple[AlignedEntity, ...]]`).

**Rules (enforced at the top of the file):**
- Methods MUST touch 2+ domain labels
- Takes only a `CrossDomainBackendOperations` backend, never per-domain backends
- One Cypher per call, no N+1
- Returns a typed result (never `dict[str, Any]`): a frozen dataclass or tuple of them, or — for the two batch/keyed reads — a `dict` keyed by uid with typed values

**Methods:**
| Method | Domains Crossed |
|--------|----------------|
| `get_principle_alignment_evidence` | Principle + Goal + Habit |
| `get_embodiment_rates_7d` | Principle + Habit (+ completions) — returns `dict[str, float]` keyed by principle uid |
| `get_tasks_applying_knowledge` | Task + Ku |
| `get_goals_for_tasks_batch` | Task + Goal — returns `dict[str, tuple[AlignedEntity, ...]]` keyed by task uid |
| `count_active_tasks_for_goal` | Goal + Task |
| `get_habit_knowledge_reinforcement` | Habit + Ku |
| `get_choice_principle_adherence` | Choice + Principle |
| `get_choice_conflict_count` | Choice + Principle |
| `get_event_impact_batch` | Event + Goal + Ku |

**What it replaced:** ~790 lines of N+1 queries, fan-out loops, and misplaced cross-domain Cypher from 6 Activity Domain backends and services (174 lines from activity domain backends, 375 lines from Choices `_behavioral_signals_mixin.py`, 86 lines from `events_intelligence_service.py`, 84 lines from `goals_search_service.py`, etc.).

**Bootstrap:** Wired in `services_bootstrap/compose.py` before activity services — `CrossDomainQueryService(cross_domain_backend)`.

---

## 7. Activity Stats Consolidation (April 2026)

**Problem:** Duplicated stats-building logic across 6 Activity Domain facade files. Each facade had its own `_compute_{domain}_stats()` function with similar patterns (counting active, completed, overdue, etc.) but subtly different implementations.

**Solution:** `core/utils/activity_stats.py` — 6 frozen dataclasses (`TaskStats`, `GoalStats`, `HabitStats`, `EventStats`, `ChoiceStats`, `PrincipleStats`) with corresponding `compute_{domain}_stats()` pure functions. No I/O. The facade-level `_compute_{domain}_stats()` wrappers remain as thin dict projections for the `ListContext` contract.

**Key fields per dataclass:**
- `TaskStats`: `total, active, completed, overdue`
- `GoalStats`: `total, active, completed, on_track, wobbly_count, overdue_count, behind_count`
- `HabitStats`: `total, active, streaks, avg_streak, keystone_count`
- `EventStats`: `total, active, scheduled, today, upcoming, completed`
- `ChoiceStats`: `total, active, pending, decided`
- `PrincipleStats`: `total, core, active`

**A figure that has a tab counts that tab.** Each function counts the groups of the domain's list declaration (`TASK_LIST_VIEW.count(tasks, "active")`, `core/utils/activity_list_views.py`) — the same `ListView` the list page selects through — so a tile and the tab it links to are one set by construction. Held by `tests/unit/ui/test_activity_tiles_count_their_tabs.py`.

---

## 8. Facade Mixin Decomposition (April 2026)

**Problem:** Facade files (500-900 lines) mix delegation methods with domain-specific logic (option management, relationship linking, analytics enrichment). Hard to navigate and inconsistent across domains.

**Solution:** Extract related groups of facade methods into `_*_mixin.py` files within the domain package. The facade inherits from the mixins — public API is unchanged, but methods are organized by concern. Mixins declare class-level attributes for the facade members they read (populated by the facade `__init__`), each typed as what the facade holds there, imported under `TYPE_CHECKING`: a sub-service names its class, `logger` is `FilteringBoundLogger`, `relationships` is `UnifiedRelationshipService[Any, Any, Any]` (`# boundary: service-registry` — the factories build it that way), and a facade method the mixin calls is a `Callable` (`get_task: Callable[[str], Awaitable[Result[Task]]]`), which mypy then holds the facade's own method to.

**Pattern:**
```python
# core/services/choices/_option_management_mixin.py
from __future__ import annotations

from typing import TYPE_CHECKING

from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from core.models.choice.choice import Choice
    from core.models.choice.choice_request import ChoiceOptionRequest
    from core.services.choices.choices_core_service import ChoicesCoreService


class _OptionManagementMixin:
    # Populated by ChoicesService.__init__
    core: ChoicesCoreService

    async def add_option(self, choice_uid: str, option: ChoiceOptionRequest) -> Result[Choice]:
        return await self.core.add_option(choice_uid=choice_uid, option=option)

# core/services/choices_service.py (its runtime imports)
from core.models.choice.choice import Choice
from core.models.choice.choice_update_intent import ChoiceUpdateIntent
from core.services.base_service import BaseService
from core.services.mixins import KnowledgeIntelligenceDelegationMixin


class ChoicesService(
    _OptionManagementMixin,
    KnowledgeIntelligenceDelegationMixin,
    BaseService["ChoicesOperations", Choice, ChoiceUpdateIntent],
): ...
```

**Note (June 2026):** `_RelationshipMixin` was inlined back into Goals, Tasks, and Choices — it was a thin (<130 lines) single-consumer delegation slice with methods that just forwarded to `self.relationships`. The floor rule in `SERVICE_DECOMPOSITION_RULE.md` now codifies when to inline vs. extract.

**Adoption** (the bases of each `{Domain}Service` and `{Domain}IntelligenceService` class):

| Domain | Facade Mixins | Intelligence Mixins |
|--------|--------------|-------------------|
| Tasks | 1 (`_OrchestrationMixin`) | 4 (`_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_ProductivityMixin`, `_DualTrackMixin`) |
| Goals | 1 (`_OrchestrationMixin`) | 4 (`_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_PredictiveMixin`, `_DualTrackMixin`) |
| Habits | 4 (`_AdherenceReadsMixin`, `_CompletionMixin`, `_EnrichmentMixin`, `_OrchestrationMixin`) | 3 (`_CoreIntelligenceMixin`, `_BehavioralSignalsMixin`, `_DualTrackMixin`) |
| Events | 2 (`_OrchestrationMixin`, `_SchedulingMixin`) | 3 (`_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_BehavioralSignalsMixin`) |
| Choices | 1 (`_OptionManagementMixin`) | 3 (`_CoreIntelligenceMixin`, `_AnalyticsMixin`, `_BehavioralSignalsMixin`) |
| Principles | 3 (`_EmbodimentMixin`, `_GravityMixin`, `_EnrichmentMixin`) | 3 (`_CoreIntelligenceMixin`, `_AlignmentIntelligenceMixin`, `_InfluenceMixin`) |

**Key rules:**
- Mixin files are prefixed with `_` (private, not exported from `__init__.py`)
- Each mixin declares the facade attributes it reads, typed as the facade holds them, and only those: a declaration no method of the mixin reads is deleted (`tests/unit/services/test_mixin_declarations_are_read.py`), and no facade mixin declares a bare `Any` (`tests/unit/services/test_declaration_only_any.py`)
- The facade's `__init__` populates those attributes — no `__init__` in mixins
- Public API unchanged — callers don't know about the decomposition
- **Shared `_CoreIntelligenceMixin[T]`:** `core/services/intelligence/_core_intelligence_mixin.py` owns the `get_with_context()` delegation, routing through `self.relationships.get_with_context` (mechanism B — edge vocabulary from `DomainRelationshipConfig.cross_domain_relationship_types`; the `GraphContextLoader`/`self.context_loader` path was deleted in #241). Generic in the domain model so subclasses get `Result[tuple[T, GraphContext]]` for free. Tasks, Goals, Habits, PS, LP, and KU intelligence services inherit it directly; Events, Choices, and Principles keep a per-package wrapper only because they add real domain methods (performance/decision/alignment lenses). The domain-named aliases (`get_goal_with_context`, etc.) were deleted in the tasks bloat campaign — generic `get_with_context` is the one path.

---

## Quick Reference

| Pattern | File | Import |
|---------|------|--------|
| DomainConfig | `/core/services/domain_config.py` | `from core.services.domain_config import DomainConfig, create_activity_domain_config` |
| BaseService Mixins | `/core/services/mixins/` | `from core.services.mixins import ConversionHelpersMixin, CrudOperationsMixin, ...` |
| Explicit Delegation | `/core/services/tasks_service.py` | Explicit `async def` methods on facade class (no import needed) |
| Relationship Registry | `/core/models/relationship_registry.py` | `from core.models.relationship_registry import generate_graph_enrichment` |
| PS/LP Factories | `/core/services/curriculum_domain_config.py` | `from core.services.curriculum_domain_config import create_ps_sub_services, create_lp_sub_services` |
| Cross-Domain Reads | `/core/services/cross_domain/cross_domain_query_service.py` | `from core.services.cross_domain import CrossDomainQueryService` |
| Activity Stats | `/core/utils/activity_stats.py` | `from core.utils.activity_stats import compute_task_stats, TaskStats` |
| Facade Mixins | `/core/services/{domain}/_*_mixin.py` | `from core.services.{domain}._orchestration_mixin import _OrchestrationMixin` |

---

## See Also

- **Decision context:** [ADR-025](../decisions/ADR-025-service-consolidation-patterns.md) - Why these patterns were chosen
- **Mixin decomposition:** [ADR-031](../decisions/ADR-031-baseservice-mixin-decomposition.md) - BaseService mixin architecture
- **BaseService:** `/core/services/base_service.py` - Uses DomainConfig, composed of mixins
- **Example facade:** `/core/services/tasks_service.py` - Explicit delegation pattern
