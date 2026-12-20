---
title: Configuration-Driven Service Architecture
updated: 2026-12-20
category: patterns
related_skills:
- base-analytics-service
related_docs:
- /docs/decisions/ADR-023-curriculum-baseservice-migration.md
- /docs/decisions/ADR-025-service-consolidation-patterns.md
- /docs/migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md
---
# Configuration-Driven Service Architecture

How a `BaseService` subclass is configured: one frozen `DomainConfig`, set as the class
attribute `_config`, which the six mixins read. Every sample on this page runs as written.

**Decision context:** [ADR-023](../decisions/ADR-023-curriculum-baseservice-migration.md)
(curriculum services moved onto `BaseService`) and
[ADR-025](../decisions/ADR-025-service-consolidation-patterns.md) (the consolidation patterns).

## Related Skills

For implementation guidance, see:
- [@base-analytics-service](../../.claude/skills/base-analytics-service/SKILL.md)

## Core Principle

**Configuration over inheritance.** What makes one domain's generic service different from
another's — the DTO and model its rows convert through, the fields a text search reads, the
date a time query filters on, who may see a search result — is a value in its `DomainConfig`,
not a method on a domain-specific base class. A domain's service extends `BaseService`,
declares its `_config`, and adds only the methods that are its own.

---

## What a Service Declares

One class attribute, `_config`, built by one of the two factories (or, outside their two
families, directly; see § The Two Factories). An Activity Domain builds its config **once**,
in its own module, and the facade and every sub-service hold that one object — modelled on
`core/services/tasks/tasks_domain_config.py` and `core/services/tasks/tasks_search_service.py`:

```python
# core/services/tasks/tasks_domain_config.py — imports no service
TASKS_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=TaskDTO,
    model_class=Task,
    date_field="due_date",
    completed_statuses=(EntityStatus.COMPLETED.value, EntityStatus.CANCELLED.value),
)


# core/services/tasks/tasks_search_service.py (and the facade, and every other sub-service)
class TasksSearchService(BaseService["TasksOperations", Task]):
    _config = TASKS_DOMAIN_CONFIG
```

A range, search or category read answers by the config of whichever service serves it, and
a facade sends range reads to `.core` and upcoming / overdue reads to `.search`. So a
domain's services must not hold separate copies: when they did, the copies drifted (Goals'
core counted a cancelled goal as open, its facade and search did not, and the calendar read
the core's). `tests/unit/services/test_activity_domain_config_shared.py` holds every
`BaseService` under `core/services` that configures an Activity model to its facade's
config object — identity, not equal values.

The config is built once, when the class is defined, and every instance shares it. A
service sets nothing else for the mixins to read: no class attribute stands in for a config
field (`tests/unit/services/test_base_service_declares_no_config_twin.py`).

---

## DomainConfig

`DomainConfig` (`core/services/domain_config.py`) is a frozen dataclass. Each field, its
default, and what in `BaseService` reads it, found by driving the public methods that
`tests/unit/services/test_domain_config_fields_are_read.py` drives (every public method of the
search and time-query mixins, `get_with_content`, `get` and `list`, `get_prerequisites`,
`get_enables` and `get_hierarchy`, and `get_visible_to_user`; no write) on a config that
records each read:

| Field | Default | Read by |
|-------|---------|---------|
| `dto_class` | required | `__init__`, which copies it to `_dto_class`; the search and time-query methods that return domain models convert rows through the copy |
| `model_class` | required | `__init__` (copied to `_model_class`) |
| `config_lookup_label` | `None`, read as `model_class.__name__` | the `config_lookup_label` property: the `LABEL_CONFIGS` key, the resource named in a not-found error and in log lines, and the target label of `get_by_relationship` |
| `date_field` | `"created_at"` | `get_user_items_in_range`, `get_upcoming`, `get_overdue` |
| `completed_statuses` | `()` | `get_user_items_in_range` (left out unless `include_completed`) |
| `search_fields` | `("title", "description")` | `search`, `search_for_user`, `search_connected_to`, `graph_aware_faceted_search` |
| `search_order_by` | `"created_at"` | the same four, plus `search_by_tags` and `search_array_field` |
| `category_field` | `"category"` | `get_by_category`, `list_user_categories`, `list_all_categories` |
| `graph_enrichment_patterns` | `()` | `graph_aware_faceted_search` (the neighbours, `graph_context`, of each hit) |
| `user_ownership_relationship` | `RelationshipName.OWNS` | `DomainConfig.get_search_visibility()`, which derives the search visibility from it: set means `OWNER_ONLY`, `None` means `PUBLIC` |
| `search_visibility` | `None`, derived | `search`, `search_for_user`, `search_connected_to`, `search_by_tags`, `search_array_field`, `get_by_relationship`, `graph_aware_faceted_search`, `get_visible_to_user` |
| `read_visibility` | `None`, the search visibility | `get_visible_to_user` |
| `ownership_property` | `"user_uid"` | the owner arm of the visibility clause, in the same eight methods |
| `temporal_exclude_statuses` | `("completed", "failed", "cancelled", "archived")` | `get_upcoming`, `get_overdue`, `get_active` |
| `temporal_secondary_sort` | `None` | `get_upcoming`, `get_overdue` |
| `prerequisite_relationships` | `()` | `__init__` (copied to `_prerequisite_relationships`); `get_prerequisites`, `get_enables` and `add_prerequisite` read the copy |

`__post_init__` refuses a config whose `search_fields` is empty, whose `ownership_property`
is not a Python identifier (it is interpolated into Cypher as one), whose `search_visibility`
is `OWNER_OR_AUDIENCE` (a read audience, never a search one), or whose
`prerequisite_relationships` or `graph_enrichment_patterns` is not a tuple. Each refusal
names the domain by `config_lookup_label`, else `model_class.__name__`.

The label a domain's backend matches its nodes by is not a config field: it is the label the
backend is built with (`services_bootstrap/_backends.py`).

---

## The Two Factories

| Factory | What it fixes | Used by |
|---------|---------------|---------|
| `create_activity_domain_config()` | `user_ownership_relationship=RelationshipName.OWNS`; `prerequisite_relationships` from the relationship registry | the six Activity domains' config modules (`core/services/<domain>/<domain>_domain_config.py`), one config each, shared by the domain's facade and sub-services |
| `create_curriculum_domain_config()` | `user_ownership_relationship=None` (so search is `PUBLIC`) unless passed; `search_order_by="updated_at"`, `category_field="domain"` unless passed; `prerequisite_relationships` from the registry unless passed | the Ku, PathStep and LearningPath core and search services |

Both default `config_lookup_label` to `model_class.__name__` and refuse a label that is not a
key of `LABEL_CONFIGS` (`core/models/relationship_registry.py`), and both take the
prerequisite types from that registry entry's `prerequisite_relationship_names`. A domain
outside both families builds its `DomainConfig` directly: the Exercise, RevisedExercise,
UserEntry, Group, Interaction, FormTemplate, FormSubmission and `ContentEnrichmentService`
services. Such a config has prerequisite types only if it passes them.

A curriculum service, modelled on `core/services/ps/ps_search_service.py`:

```python
from core.models.pathways.path_step import PathStep
from core.models.pathways.path_step_dto import PathStepDTO
from core.services.base_service import BaseService
from core.services.domain_config import create_curriculum_domain_config


class PsSearchService(BaseService["PsOperations", PathStep]):
    _config = create_curriculum_domain_config(
        dto_class=PathStepDTO,
        model_class=PathStep,
        search_fields=("title", "intent", "description"),
        category_field="nous",  # NOUS topic membership (array: `has` semantics)
    )
```

A config built directly, modelled on `core/services/exercises/exercise_service.py`
(curriculum owned by no user, with the two enrichment patterns its faceted results carry):

```python
from core.models.enums.neo_labels import NeoLabel
from core.models.exercises.exercise import Exercise
from core.models.exercises.exercise_dto import ExerciseDTO
from core.models.relationship_names import RelationshipName
from core.services.domain_config import DomainConfig

EXERCISE_CONFIG = DomainConfig(
    dto_class=ExerciseDTO,
    model_class=Exercise,
    search_fields=("title", "instructions"),
    user_ownership_relationship=None,
    graph_enrichment_patterns=(
        (RelationshipName.REQUIRES_KNOWLEDGE.value, NeoLabel.ENTITY.value, "required_knowledge"),
        (
            RelationshipName.FULFILLS_EXERCISE.value,
            NeoLabel.ENTITY.value,
            "submissions",
            "incoming",
        ),
    ),
)
```

---

## How a Service Reads Its Config

- `_get_config_cls()` (a classmethod) returns the class's `_config`, typed
  `DomainConfig | None`: `None` when the class has none.
- Every read of a field is an attribute of that config (`config.date_field`), so mypy checks
  the name: a misspelt or retired field is a type error. With no config, each read answers
  its own value ([§ Without a config](#without-a-config)).
- Config-resolved properties answer the rest: `search_fields`, `search_order_by`,
  `category_field`, `graph_enrichment_patterns`, `search_visibility`, `read_visibility`,
  `ownership_property`, `config_lookup_label`, `dto_class`,
  `model_class`. Each is a `cached_property`.
- `__init__` copies three fields onto the instance — `dto_class` to `_dto_class`,
  `model_class` to `_model_class`, `prerequisite_relationships` to
  `_prerequisite_relationships` — and the mixins read those copies.

A mixin reads the config through these and never through a class attribute of its own
(`core/services/mixins/README.md` § Creating New Mixins). Read from a constructed service:

```python
from unittest.mock import Mock

from core.models.enums import SearchVisibility
from core.models.pathways.path_step_dto import PathStepDTO
from core.models.relationship_registry import generate_prerequisite_relationships
from core.services.ps.ps_search_service import PsSearchService

service = PsSearchService(backend=Mock())

assert service.search_fields == ("title", "intent", "description")
assert service.search_order_by == "updated_at"  # the curriculum factory's default
assert service.search_visibility is SearchVisibility.PUBLIC  # derived: no ownership relationship
assert service._dto_class is PathStepDTO  # the copy __init__ wrote
assert service._prerequisite_relationships == tuple(
    generate_prerequisite_relationships("PathStep")
)
```

### What stays a class attribute, and why

| Attribute | Why it is not a config field |
|-----------|------------------------------|
| `_config` | It is the config. A `ClassVar` shared by every instance. |
| `_service_name` | The logger name, when a subclass wants a hierarchical one (`"goals.progress"`); `__init__`'s `service_name` argument wins over it, and the class name is the fallback. It configures logging, not the mixins. |
| `_content_field` | The entity field `get_with_content` reads before it falls back to the body on the entity's `:Content` subtree. `BaseService` sets `"content"`, and no class under `core/` overrides it. |
| `_dto_class`, `_model_class`, `_prerequisite_relationships` | Instance copies `__init__` writes from the config. A class body never sets them. |

`UnifiedRelationshipService` is the one `BaseService` subclass with no `DomainConfig`: its
`dto_class` and `model_class` properties answer from the `DomainRelationshipConfig` it is
constructed with, it sets `_dto_class` and `_model_class` from it, and every other
config-resolved value is the no-config one.

---

## What the Configuration Drives

### Search

The text, tag, array and relationship searches and the faceted search compose their
scoping from `search_visibility` and `ownership_property`
([SEARCH_ARCHITECTURE.md](../architecture/SEARCH_ARCHITECTURE.md) § Ownership Scoping): an
`OWNER_ONLY` domain answers only the caller's own rows, and a `PUBLIC` domain answers
published shared content to anyone. `search()` takes the caller as `user_uid`; on an
`OWNER_ONLY` domain a call without one matches nothing.

### Graph-aware faceted search

`graph_aware_faceted_search(request, user_uid)` takes a `SearchRequest` and the caller (or
`None`, which only a `PUBLIC` domain accepts). Each result is a `SearchHit`
(`core/ports/query_types.py`): the entity's model, as the backend's faceted read reads it,
and its kind; a domain whose config sets `graph_enrichment_patterns` holds, per pattern, the
one-hop neighbours (`graph_context`, each a `GraphNeighbour` holding its title). Only the
Exercise and RevisedExercise configs set patterns, so no other domain's hit holds
neighbours. Run here on a stand-in backend that answers one exercise:

```python
from unittest.mock import AsyncMock, Mock

from core.models.exercises.exercise import Exercise
from core.models.search_request import SearchRequest
from core.ports.query_types import FacetedRecord, GraphNeighbour
from core.services.exercises.exercise_service import ExerciseService
from core.utils.result_simplified import Result

backend = Mock()
backend.faceted_search_raw = AsyncMock(
    return_value=Result.ok(
        [
            FacetedRecord(
                entity=Exercise(uid="exercise.reflect", title="Reflect"),
                neighbours={
                    "required_knowledge": (GraphNeighbour(title="Attention"),),
                    "submissions": (),
                },
                row_facts=None,
            )
        ]
    )
)
service = ExerciseService(backend)

result = await service.graph_aware_faceted_search(SearchRequest(query_text="reflect"), None)

[hit] = result.value
assert hit.kind == "exercise"
assert [neighbour.title for neighbour in hit.graph_context["required_knowledge"]] == ["Attention"]
assert hit.graph_context["submissions"] == ()
```

The patterns' neighbours carry no ownership or publication wall; the registered blockers
to giving any other domain patterns are in
[activity-links-registered-residuals.md](../roadmap/activity-links-registered-residuals.md)
§ Search enrichment.

### Ownership-verified CRUD

`verify_ownership`, `get_for_user`, `update_for_user` and `delete_for_user` are on every
`BaseService`. No config field enables them: they read the entity's own `user_uid` (or a
Group's `owner_uid`) and answer not-found when it is not the caller's. A type with neither
field (Ku, LearningPath, Exercise) answers a system error.

### Prerequisites

`get_prerequisites(uid, depth)`, `get_enables(uid, depth)` and
`add_prerequisite(entity_uid, prerequisite_uid)` walk the `_prerequisite_relationships`
copy. A domain with none gets an empty list from the two reads and a business error
(`prerequisites_not_supported`) from the write.

### Content

`get_with_content(uid)` returns the entity with its body: the field `_content_field` names,
when the entity has a value there, and otherwise the body on its `:Content` subtree
(`backend.get_content`).

### Time queries

`get_user_items_in_range`, `get_upcoming`, `get_overdue` and `get_active` read `date_field`,
`completed_statuses`, `temporal_exclude_statuses` and `temporal_secondary_sort`. A domain
whose `date_field` is `"created_at"` gets an empty list from `get_upcoming` and
`get_overdue`: a creation date has no upcoming. Habits and Principles override the three
temporal reads.

### Without a config

A service with no `_config` still constructs (the backend is the one required argument),
and fails closed: search visibility defaults to `OWNER_ONLY`; the searches, `get_by_status`,
`get_all_for_user`, `get_by_category`, `get_user_items_in_range` and `get_active` answer an
error naming the missing configuration; and `get_upcoming` and `get_overdue` answer an empty
list, because the date field falls back to `"created_at"`.

```python
from unittest.mock import Mock

from core.models.enums import SearchVisibility
from core.services.base_service import BaseService


class Unconfigured(BaseService):
    """No _config: nothing to convert rows with."""


service = Unconfigured(Mock())

assert service.search_visibility is SearchVisibility.OWNER_ONLY
result = await service.search("anything", user_uid="user_0123456789abcdef")
assert result.is_error  # "... is not configured for search operations"
```

---

## History

Curriculum services once extended a separate `CurriculumBaseService`; ADR-023 moved them
onto `BaseService` and records what that deleted
([ADR-023](../decisions/ADR-023-curriculum-baseservice-migration.md)). Services once set their
configuration as class attributes; the migration onto `DomainConfig` replaced them
([DOMAINCONFIG_MIGRATION_COMPLETE.md](../migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md)).

---

## See Also

- **The mixins that read the config:** `/core/services/mixins/README.md`
- **Every method they provide:** [BASESERVICE_METHOD_INDEX.md](../reference/BASESERVICE_METHOD_INDEX.md) (generated)
- **Consolidation patterns:** [SERVICE_CONSOLIDATION_PATTERNS.md](SERVICE_CONSOLIDATION_PATTERNS.md)
- **Search scoping:** [SEARCH_ARCHITECTURE.md](../architecture/SEARCH_ARCHITECTURE.md)
- **Protocol architecture:** [protocol_architecture.md](protocol_architecture.md)
