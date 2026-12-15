# BaseService Mixins
*Last updated: 2026-11-30*

## Overview

BaseService is composed from **6 focused mixins** following the Single Responsibility Principle (SRP). Each mixin provides a cohesive set of related operations. Every sample in this file runs as written.

The class statement of `/core/services/base_service.py` (its body elided). Old-style type variables let the update type `U` carry a default:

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
    ConversionHelpersMixin[T],
    CrudOperationsMixin[B, T, U],
    SearchOperationsMixin[B, T],
    RelationshipOperationsMixin[B, T],
    TimeQueryMixin[B, T],
    ContextOperationsMixin[B, T],
    Generic[B, T, U],
):
    """Unified base service class for all SKUEL entities."""
```

---

## Mixin Dependency Graph

```
Foundation Layer (No Dependencies):
├── ConversionHelpersMixin    # DTO ↔ Domain conversion
└── CrudOperationsMixin        # CRUD + ownership verification
        │
        ├─────────────────────────────────────┐
        │                                     │
        ▼                                     ▼
Service Layer (Depends on Foundation):
├── SearchOperationsMixin      ← ConversionHelpersMixin (_to_domain_models)
├── RelationshipOperationsMixin (no mixin dependency)
├── TimeQueryMixin             ← ConversionHelpersMixin (_to_domain_models)
└── ContextOperationsMixin     ← CrudOperationsMixin (get)
```

**Key Insight:** ConversionHelpersMixin and CrudOperationsMixin are **foundational** - they depend on no other mixin. SearchOperationsMixin and TimeQueryMixin use ConversionHelpersMixin; ContextOperationsMixin uses CrudOperationsMixin; RelationshipOperationsMixin uses neither.

---

## Mixin Catalog

### 1. ConversionHelpersMixin
**Responsibility:** Reading a node's property map as a domain model, and validation

**Dependencies:** None (foundational)

**Key Methods:**
- `_to_domain_model(data, dto_class, model_class)` - A node's property map → Domain model
- `_to_domain_models(data_list, dto_class, model_class)` - Property maps → Domain models
- `_validate_required_user_uid(user_uid, operation)` - `Result.fail` when `user_uid` is missing

It reads no attribute of the composing class: each call is given the DTO and model classes. A backend read that answers the model (`get`, `find_by`, `list`, `update`, ...) needs neither method; mypy refuses a model passed to one.

**Used By:** SearchOperationsMixin, TimeQueryMixin, HierarchyReadMixin (outside BaseService), and services converting their own reads

**File:** `conversion_helpers_mixin.py`

---

### 2. CrudOperationsMixin
**Responsibility:** Core CRUD operations + ownership-verified CRUD

**Dependencies:** None (foundational)

**Key Methods:**

*Core CRUD:*
- `create(entity)` - Create new entity
- `get(uid)` - Get entity by UID
- `update(uid, updates)` - Update entity
- `delete(uid, cascade)` - Delete entity
- `list(limit, offset, filters, ...)` - List with pagination

*Ownership-Verified CRUD (Multi-Tenant Security):*
- `verify_ownership(uid, user_uid)` - Verify entity ownership
- `get_for_user(uid, user_uid)` - Get only if owned
- `update_for_user(uid, updates, user_uid)` - Update only if owned
- `delete_for_user(uid, user_uid)` - Delete only if owned

**Used By:** ContextOperationsMixin, HierarchyReadMixin (outside BaseService)

**File:** `crud_operations_mixin.py`

---

### 3. SearchOperationsMixin
**Responsibility:** Text search, graph search, and filtering

**Dependencies:** ConversionHelpersMixin (`_to_domain_models`)

**Key Methods:**

*Text Search:*
- `search(query, limit, user_uid)` - Full-text search across configured fields
- `search_by_tags(tags, match_all, limit, user_uid)` - Filter by tag array
- `search_array_field(field, value, limit, user_uid)` - Generic array field search

*Graph Search:*
- `get_by_relationship(related_uid, relationship_type, direction, user_uid)` - Get entities via relationship
- `search_connected_to(query, related_uid, relationship_type, direction, limit, user_uid)` - Search + graph traversal
- `graph_aware_faceted_search(request, user_uid)` - Unified faceted search over a `SearchRequest`

*Filtering:*
- `get_by_status(status, limit, user_uid)` - Filter by status
- `get_by_category(category, user_uid, limit)` - Filter by category
- `list_user_categories(user_uid)` - List unique categories for user
- `count(**filters)` - Count matching entities

**File:** `search_operations_mixin.py`

---

### 4. RelationshipOperationsMixin
**Responsibility:** Graph relationship management and prerequisite traversal

**Dependencies:** None

**Key Methods:**

*Core Relationships:*
- `add_relationship(from_uid, rel_type: RelationshipName, to_uid, properties)` - Create edge (delegates to `relate(...)`; the enum is required, there is no string form)
- `get_relationships(uid, rel_type, direction)` - Get all relationships
- `traverse(start_uid, rel_pattern, max_depth, include_properties)` - Graph traversal

*Prerequisite Operations:*
- `get_prerequisites(uid)` - Get prerequisite entities (configured via DomainConfig)
- `get_enables(uid)` - Get entities this enables (inverse of prerequisites)
- `add_prerequisite(uid, prerequisite_uid)` - Add prerequisite relationship
- `get_hierarchy(uid)` - Get hierarchical structure

**File:** `relationship_operations_mixin.py`

---

### 5. TimeQueryMixin
**Responsibility:** Date-based queries for calendar and scheduling

**Dependencies:** ConversionHelpersMixin (`_to_domain_models`)

**Key Methods:**
- `get_user_items_in_range(user_uid, start_date, end_date)` - Date range query
- `get_upcoming(days_ahead, user_uid)` - Items upcoming within N days
- `get_overdue(user_uid)` - Items past due date
- `get_active(user_uid)` - Non-terminal items for user

**Configuration** (all read from `DomainConfig`):
- `date_field` - the date the range, upcoming and overdue queries filter on
- `completed_statuses` - left out of `get_user_items_in_range` unless `include_completed`
- `temporal_exclude_statuses` - left out of `get_upcoming`, `get_overdue`, `get_active`
- `temporal_secondary_sort` - second sort key of `get_upcoming`, `get_overdue`

**File:** `time_query_mixin.py`

---

### 6. ContextOperationsMixin
**Responsibility:** Content retrieval: an entity with its full body

**Dependencies:** CrudOperationsMixin (`get`)

**Key Methods:**
- `get_with_content(uid)` - Get entity with full content loaded: the entity field the
  service's `_content_field` names (`"content"`) when it is set, otherwise the body on its `:Content` subtree

**Use Cases:**
- The Ku and PathStep reading pages (`ExploreOrchestrator.get_ku_with_content` / `get_ps_with_content`)

**File:** `context_operations_mixin.py`

---

## Composition Pattern

### How Mixins Work Together

`search()` shows the flow. `SearchOperationsMixin.search` asks the backend for rows (`self.backend.text_search_raw(query, self.search_fields, ...)`, the fields read from the config), converts them with `self._to_domain_models(rows, dto_class, model_class)` — ConversionHelpersMixin's — and returns the domain models.

**Key Insight:** Mixins access each other's methods via `self.*` - Python's MRO (Method Resolution Order) ensures the right method is called.

---

## Configuration via DomainConfig

Mixins read configuration from `DomainConfig` via BaseService properties. The fields, the two factories and what each setting drives: `/docs/patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md`.

**Class-Level Configuration:**
`_config` is a **class-level constant** shared by all instances:

```python
from unittest.mock import Mock

from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import create_activity_domain_config

# core/services/tasks/tasks_domain_config.py — the domain's ONE config, built once and
# held by the facade and every sub-service (an Activity Domain's services never build
# their own copy: tests/unit/services/test_activity_domain_config_shared.py)
TASKS_DOMAIN_CONFIG = create_activity_domain_config(
    dto_class=TaskDTO,
    model_class=Task,
    date_field="due_date",  # Used by TimeQueryMixin
    completed_statuses=(  # Used by TimeQueryMixin
        EntityStatus.COMPLETED.value,
        EntityStatus.CANCELLED.value,
    ),
    search_fields=("title", "description"),  # Used by SearchOperationsMixin
)  # prerequisite_relationships: from the relationship registry, for RelationshipOperationsMixin


class TasksSearchService(BaseService["TasksOperations", Task]):
    _config = TASKS_DOMAIN_CONFIG


# Access via classmethod (explicit)
config = TasksSearchService._get_config_cls()

# Or via instance properties (reads class-level config internally)
service = TasksSearchService(backend=Mock())
assert service.search_fields == config.search_fields  # Reads from cls._config
```

**Key Design:** All instances of a service class share the **same immutable `_config` object**. Configuration is defined once at class definition time and never changes per instance.

**Configuration fields used by each mixin:**

| Mixin | DomainConfig Fields |
|-------|---------------------|
| ConversionHelpersMixin | (none - each call is given the DTO and model classes) |
| CrudOperationsMixin | (none - uses validation hooks) |
| SearchOperationsMixin | `dto_class`, `model_class` (the copies `__init__` writes), `search_fields`, `search_order_by`, `category_field`, `graph_enrichment_patterns`, `search_visibility` (from `user_ownership_relationship`), `ownership_property` |
| RelationshipOperationsMixin | `prerequisite_relationships` (the copy `__init__` writes) |
| TimeQueryMixin | `dto_class`, `model_class` (the copies `__init__` writes), `date_field`, `completed_statuses`, `temporal_exclude_statuses`, `temporal_secondary_sort` |
| ContextOperationsMixin | (none - reads the entity field the service's `_content_field` names, `"content"`) |

Every mixin but ConversionHelpersMixin also names the domain through `config_lookup_label` (the config's field, or `model_class.__name__`) in its errors and log lines, and `get_by_relationship` matches on it as the target label.

`BaseService.__init__` copies `dto_class`, `model_class` and `prerequisite_relationships`
onto `_dto_class`, `_model_class` and `_prerequisite_relationships`; every other field is
read from the config itself. No class attribute stands in for a config field
(`tests/unit/services/test_base_service_declares_no_config_twin.py`), and a `BaseService`
method reads every field, none exempt (`tests/unit/services/test_domain_config_fields_are_read.py`).

---

## Testing Mixins

### Unit Testing Individual Mixins

Test a mixin through a minimal `BaseService` subclass on a mock backend. Its `DomainConfig`
is the whole configuration the mixins read:

```python
from unittest.mock import AsyncMock, Mock

from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.base_service import BaseService
from core.services.domain_config import DomainConfig
from core.utils.result_simplified import Result


class SearchProbe(BaseService):
    """A minimal service: the mixins read everything from its DomainConfig."""

    _config = DomainConfig(dto_class=TaskDTO, model_class=Task, search_fields=("title",))


async def test_search():
    backend = Mock()
    backend.text_search_raw = AsyncMock(return_value=Result.ok([]))
    service = SearchProbe(backend)

    result = await service.search("test query", user_uid="user_0000000000000001")

    assert result.is_ok
    assert backend.text_search_raw.call_args.args[1] == ("title",)
```

### Integration Testing via BaseService

For integration tests, use an actual service on the composition root's backend (the integration conftest's `production_backends`, built by `create_all_backends`). Tasks are owner-only, so the search names its user; another user's search finds nothing:

```python
from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.services.tasks import TasksSearchService
from tests.helpers.seed_uids import seed_user_uid

OWNER = seed_user_uid("test_123")  # User nodes the conftest's ensure_test_users creates
STRANGER = seed_user_uid("test_456")


async def test_tasks_search_integration(clean_neo4j, production_backends):
    service = TasksSearchService(backend=production_backends["tasks_backend"])
    task = Task(
        uid="task.mixins-readme-urgent",
        user_uid=OWNER,
        title="Urgent report",
        status=EntityStatus.ACTIVE,
    )
    assert (await service.create(task)).is_ok  # CrudOperationsMixin

    mine = await service.search("urgent", user_uid=OWNER)  # SearchOperationsMixin
    theirs = await service.search("urgent", user_uid=STRANGER)

    assert [found.uid for found in mine.value] == ["task.mixins-readme-urgent"]
    assert theirs.value == []
```

---

## Creating New Mixins

### Guidelines

1. **Single Responsibility:** Each mixin should have ONE cohesive purpose
2. **Minimal Dependencies:** Prefer depending on foundational mixins only
3. **Document Dependencies:** Use REQUIRES/PROVIDES sections in docstring
4. **Type Parameters:** A mixin takes the type parameters its declarations use — `[B: BackendOperations, T: DomainModelProtocol]` for one that reads `backend`, `[T: DomainModelProtocol]` for `ConversionHelpersMixin`, which reads none
5. **Configuration:** Read a field of the service's `DomainConfig` as an attribute of `self._get_config_cls()` (`DomainConfig | None`, so mypy checks the name), or through the config-resolved properties

### Template

```python
"""
MyFeature Mixin
===============

Brief description of what this mixin provides.

REQUIRES (Mixin Dependencies):
    - ConversionHelpersMixin: Uses _to_domain_models() to read property maps
    - CrudOperationsMixin: Uses get() for entity retrieval

PROVIDES (Methods for Routes/Services):
    - method_one: Description
    - method_two: Description

Methods:
    - method_one: Description
    - method_two: Description
"""

from __future__ import annotations

import builtins
from abc import abstractmethod
from collections.abc import Sequence
from typing import TYPE_CHECKING

from core.models.protocols import DomainModelProtocol, DTOProtocol
from core.models.type_hints import Neo4jProperties
from core.ports import BackendOperations
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from structlog.typing import FilteringBoundLogger


class MyFeatureMixin[B: BackendOperations, T: DomainModelProtocol]:
    """
    Mixin providing my feature operations.

    Required attributes from composing class:
        backend: B - Backend implementation
        logger: FilteringBoundLogger - For logging
        _to_domain_models: Property-map reader (from ConversionHelpersMixin)
        get: Get method (from CrudOperationsMixin)
    """

    # Type hints for required attributes
    backend: B
    logger: FilteringBoundLogger

    # Declare dependencies
    @abstractmethod
    def _to_domain_models(
        self,
        data_list: Sequence[Neo4jProperties],
        dto_class: type[DTOProtocol],
        model_class: type[T],
    ) -> builtins.list[T]:
        """Provided by ConversionHelpersMixin."""
        ...

    @abstractmethod
    async def get(self, uid: str) -> Result[T]:
        """Provided by CrudOperationsMixin."""
        ...

    # Implement methods
    async def my_method(self, uid: str) -> Result[T]:
        """Method implementation."""
        return await self.get(uid)
```

---

## Migration History

### January 2026: Mixin Decomposition
- **Before:** Monolithic `base_service.py` (2,973 lines, as ADR-031 records)
- **After:** focused mixins, one concern each
- **Rationale:** Single Responsibility Principle, improved testability

### Key Design Decisions

1. **Why ConversionHelpersMixin is foundational:**
   - The mixins that read rows (Search, TimeQuery) convert backend data → domain models through it
   - Making it foundational avoids circular dependencies

2. **Why CrudOperationsMixin is separate:**
   - Not all mixins need CRUD (e.g., RelationshipOperationsMixin)
   - CRUD is core but not universal

3. **Why mixins use `self.*` instead of explicit composition:**
   - Python MRO handles method resolution automatically
   - Cleaner syntax: `self.get()` vs `self.crud.get()`
   - Type inference works better with inheritance

---

## Related Documentation

- **Implementation:** `/core/services/base_service.py`
- **Protocols:** `/core/ports/base_service_interface.py`
- **Configuration:** `/core/services/domain_config.py`
- **Quick Start:** `/docs/guides/BASESERVICE_QUICK_START.md`
- **Method Index:** `/docs/reference/BASESERVICE_METHOD_INDEX.md`
- **Configuration doc:** `/docs/patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md`

---

## Summary

**6 Mixins**, each a focused set of methods for one concern:
- Foundation: Conversion + CRUD
- Search: Text + Graph + Filtering
- Relationships: Graph operations + Prerequisites
- Time: Calendar queries
- Context: Entity with its content

Every method each mixin provides, read from the code: `/docs/reference/BASESERVICE_METHOD_INDEX.md` (generated).
