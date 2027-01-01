---
name: domain-route-config
description: Expert guide for SKUEL's DomainRouteConfig pattern — configuration-driven route registration for *_routes.py files. Use when wiring domain routes, creating new route files, migrating routes to DomainRouteConfig, or when the user mentions DomainRouteConfig, route registration, routes file, domain routes, register_domain_routes, or *_routes.py.
allowed-tools: Read, Grep, Glob
---

# DomainRouteConfig: Configuration-Driven Route Registration

> "Configuration over code for route registration"

DomainRouteConfig eliminates boilerplate in `*_routes.py` files by replacing ~80 lines of manual service extraction, validation, and wiring with a ~15-line declarative config. The majority of `*_routes.py` files use it. All 6 Activity Domains use `create_activity_domain_route_config()`. Six pattern variants (0–5 below) cover the scenarios the pattern serves. All DomainRouteConfig routes are registered without `if services.X:` guards in `_wire_all_routes()` — `register_domain_routes()` handles missing services via soft-fail.

**Three wiring patterns exist** — see `docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md` "Route Wiring Patterns" for when to use each:
- **A — DomainRouteConfig** (default): entity domains, soft-fail on missing service
- **B — Orchestrator-driven**: cross-domain coordination (`explore_routes.py`, `lateral_routes.py`, `library_routes.py`)
- **C — Manual `@rt()`**: structural/infrastructure routes (`home_routes.py`, `today_routes.py`, `settings_routes.py`)

---

## Quick Reference

### The Configuration Fields

| Field | Type | Required | Purpose |
|-------|------|----------|---------|
| `domain_name` | `str` | Yes | Human-readable name for logging (e.g., `"tasks"`) |
| `primary_service_attr` | `str` | Yes | Attribute name on the services container (e.g., `"tasks"` → `services.tasks`) |
| `api_factory` | `Callable[..., None] \| None` | No | Function that registers API routes. Defaults to `None` for UI-only domains |
| `ui_factory` | `Callable[..., None] \| None` | No | Function that registers UI routes. Defaults to `None` for API-only domains |
| `api_related_services` | `dict[str, str]` | No | Service dependencies for the API factory (see Service Mapping Contract) |
| `ui_related_services` | `dict[str, str]` | No | Service dependencies for the UI factory — `{kwarg_name: container_attr}`, injected as named kwargs (same mechanism as `api_related_services`) |
| `crud` | `CRUDRouteConfig \| None` | No | Registers `CRUDRouteFactory` before `api_factory` (Pattern 5) |
| `query` | `QueryRouteConfig \| None` | No | Registers `CommonQueryRouteFactory` before `api_factory` |
| `intelligence` | `IntelligenceRouteConfig \| None` | No | Registers `IntelligenceRouteFactory` before `api_factory` |

`api_factory` and `ui_factory` both default to `None`; provide at least one.

### Import Surface

```python
# For all domains
from adapters.inbound.route_factories import DomainRouteConfig, register_domain_routes

# For Activity Domains — use this instead
from adapters.inbound.route_factories import create_activity_domain_route_config, register_domain_routes
```

All three are exported from `adapters/inbound/route_factories/__init__.py`. The implementation lives in `adapters/inbound/route_factories/domain_route_factory.py`.

---

## Service Mapping Contract

This is the single most important concept in the pattern. The `api_related_services` dict maps **factory parameter names** to **services container attribute names**:

```python
api_related_services={
    "kwarg_name": "container_attr",
}
```

- **Key (`kwarg_name`):** The parameter name the factory function expects
- **Value (`container_attr`):** The attribute on the `services` container to look up

`register_domain_routes()` does `getattr(services, container_attr)` for each entry, then passes the results as keyword arguments to the factory:

```python
# Config declares the mapping:
api_related_services={
    "user_service": "user",    # kwarg name → Services.user (UserService)
    "goals_service": "goals",  # kwarg name → Services.goals
}

# register_domain_routes() resolves it at runtime:
api_factory(
    rt, primary_service,
    user_service=services.user,    # getattr(services, "user")
    goals_service=services.goals,  # getattr(services, "goals")
)
```

**The mapping is exactly the factory's parameters.** Each key names a parameter, each
parameter after the first two without a default has a key, and no factory takes
`**kwargs` — a sink accepts a mistyped or misrouted key without a word.
`tests/unit/adapters/test_route_factory_signatures.py` binds every module-level config's
mappings against its factories. The query routes' services never ride in the api mapping:
`CommonQueryRouteFactory` takes `services.user`, and `services.goals` / `services.habits`
for a filter the config turns on, straight from the container.

**Service attribute naming convention:**
- Activity domains use short names: `services.tasks`, `services.goals`, `services.habits`
- Shared services use bare names: `services.user`, `services.system`
- Infrastructure: `services.event_bus`, `services.prometheus_metrics`, `services.connection_fetch_backend`

**What these service attributes are:** `services.tasks`, `services.goals`, etc. are `TasksService`/`GoalsService` facade instances. Their `.relationships` attribute is a `UnifiedRelationshipService` (URS) — a shell + 3 focused mixins (`IntelligenceMixin`, `OrderedRelationshipsMixin`, `BatchOperationsMixin` in `core/services/relationships/`). DomainRouteConfig wires the facade; the URS methods are used by intelligence services internally. Public API unchanged across the decomposition.

**None is valid.** If the attribute exists on the container but its value is `None` (e.g. tier-dependent services like `submission_report` in CORE tier), the `None` is passed through silently. The factory must handle optional dependencies with default parameters:

```python
def create_tasks_api_routes(rt, tasks_service, goals_service=None, ...):
    ...  # goals_service may be None
```

**Missing attributes warn.** If `getattr(services, attr)` finds no such attribute (sentinel-based detection), a warning is logged and `None` is passed. This catches stale attr names after renames — e.g. `"assignments"` → `"exercises"`.

---

## Canonical Template

Copy-paste starting point for a new Standard (API + UI) route file:

```python
"""
{Domain} Routes - Configuration-Driven Registration
=================================================

Wires {Domain} API and UI routes using DomainRouteConfig pattern.
"""

from typing import TYPE_CHECKING

from adapters.inbound.fasthtml_types import RouteDecorator
from adapters.inbound.{domain}_api import create_{domain}_api_routes
from adapters.inbound.{domain}_ui import create_{domain}_ui_routes
from adapters.inbound.route_factories import DomainRouteConfig, register_domain_routes

if TYPE_CHECKING:
    from services_bootstrap import Services

{DOMAIN}_CONFIG = DomainRouteConfig(
    domain_name="{domain}",
    primary_service_attr="{domain}",
    api_factory=create_{domain}_api_routes,
    ui_factory=create_{domain}_ui_routes,
    api_related_services={
        # Format: {kwarg_name: container_attr}
        # Each entry is passed to api_factory as: kwarg_name=getattr(services, container_attr)
    },
)


def create_{domain}_routes(rt: RouteDecorator, services: Services | None) -> None:
    """Wire {domain} API and UI routes using configuration-driven registration."""
    register_domain_routes(rt, services, {DOMAIN}_CONFIG)


__all__ = ["create_{domain}_routes"]
```

**Placeholders:** `{domain}` → lowercase, `{Domain}` → capitalized, `{DOMAIN}` → uppercase.

---

## The Pattern Variants

### 0. Activity Domain — THE Standard for the 6 Activity Domains

**When to use:** Any of the 6 Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles). This is the highest-level convenience — pre-populates CRUD, Query, and Intelligence factory configs automatically.

**Exemplar:** `adapters/inbound/tasks_routes.py`

```python
from typing import TYPE_CHECKING

from adapters.inbound.fasthtml_types import RouteDecorator
from adapters.inbound.route_factories import (
    create_activity_domain_route_config,
    register_domain_routes,
)
from adapters.inbound.tasks_api import create_tasks_api_routes
from adapters.inbound.tasks_ui import create_tasks_ui_routes
from core.models.enums.entity_enums import EntityType
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest

if TYPE_CHECKING:
    from services_bootstrap import Services

TASKS_CONFIG = create_activity_domain_route_config(
    EntityType.TASK,
    api_factory=create_tasks_api_routes,
    ui_factory=create_tasks_ui_routes,
    create_schema=TaskCreateRequest,
    update_schema=TaskUpdateRequest,
    request_create_method="create_task",  # REQUIRED — POST /create hands the request to it
    supports_goal_filter=True,
    supports_habit_filter=True,
    api_related_services={
        "connection_fetch_backend": "connection_fetch_backend",  # the card re-render's page links
        "goals_service": "goals",
        "grounding_service": "task_grounding",
    },
    ui_related_services={
        "connection_fetch_backend": "connection_fetch_backend",
        "goals_service": "goals",
        "habits_service": "habits",
    },
    prometheus_metrics_attr="prometheus_metrics",
)


def create_tasks_routes(rt: RouteDecorator, services: Services | None) -> None:
    """Wire tasks API and UI routes using configuration-driven registration."""
    register_domain_routes(rt, services, TASKS_CONFIG)


__all__ = ["create_tasks_routes"]
```

**`request_create_method` is required.** It names the facade's request-door create
primitive (`create_task`, `create_goal`, …). `POST /api/{domain}/create` hands the
*validated request* to it instead of converting the request to an entity and calling
`service.create(entity)` — an Activity request carries edge-only link fields (a goal to
fulfil, knowledge to apply) that no entity can carry, and the entity path would drop them
silently. `tests/unit/test_route_create_via_primitive.py` guards it.

**What `create_activity_domain_route_config` registers automatically (before `api_factory`):**
- `CRUDRouteFactory` — create, get, list, update, delete
- `CommonQueryRouteFactory` — `GET /api/{domain}/user`, `GET /api/{domain}/by-status`, and `GET /api/{domain}/goal` / `GET /api/{domain}/habit` when the config sets `supports_goal_filter` / `supports_habit_filter`. It takes `services.user`, and `services.goals` / `services.habits` for an enabled filter, from the container — not from `api_related_services` — and refuses construction when a filter is on and its service is absent, so a goal or habit the caller does not own is always 404
- `IntelligenceRouteFactory` — `GET /api/{domain}/context`, `GET /api/{domain}/analytics`, `GET /api/{domain}/insights`

**What stays in `api_factory`:** `create_activity_field_api_routes` (inline status/priority updates), `create_activity_hierarchy_api_routes`, `create_activity_link_api_routes`, `create_knowledge_patterns_api_route`, and manual routes with custom logic (`verify_entity_ownership` in the handler).

**What `ui_factory` does (inside `create_{domain}_ui_routes`):**
- Creates an `ActivityUIConfig` dataclass (~50 lines) with domain-specific callbacks and components
- Delegates to `create_activity_ui_routes(rt, config)` from `activity_ui_factory.py`
- The shared factory generates 5 routes: `/{domain}`, `/{domain}/content`, `/{domain}/list-fragment`, `/{domain}/detail`, `/{domain}/detail/content`
- Uses `ActivityFilterBar` with per-domain `FilterBarConfig` for config-driven filter bars

---

### 1. Standard (API + UI) — For Non-Activity Domains Without CRUD

**When to use:** Any domain with both API endpoints and UI pages that is NOT an Activity Domain and does NOT use CRUDRouteFactory (e.g., KU, Askesis). For Activity Domains, use Pattern 0. For non-activity domains with CRUDRouteFactory, use Pattern 5.

**Exemplar:** `adapters/inbound/ku_routes.py`

```python
from adapters.inbound.route_factories import DomainRouteConfig, register_domain_routes

KU_CONFIG = DomainRouteConfig(
    domain_name="ku",
    primary_service_attr="ku",
    # Ku API routes are registered inline in ku_ui.py via @rt() — api_factory is
    # optional, so a UI-only domain simply omits it.
    ui_factory=create_ku_ui_routes,
    intelligence=IntelligenceRouteConfig(scope=ContentScope.SHARED),
)
```

---

### 2. API-Only — `ui_factory=None`

**When to use:** Domains that expose only JSON/data endpoints with no server-rendered pages. Examples: Transcription (audio processing), Visualization (chart data), Admin (user management API).

```python
TRANSCRIPTION_CONFIG = DomainRouteConfig(
    domain_name="transcription",
    primary_service_attr="transcription",
    api_factory=create_transcription_api_routes,
    ui_factory=None,  # API-only domain — no UI routes
    api_related_services={},
)
```

`register_domain_routes()` checks `if config.ui_factory:` before calling, so `None` is safe.

---

### 3. UI-Only — omit `api_factory`

**When to use:** Domains that only need server-rendered pages, with no CRUD API of their own. Example: Calendar (month/week views — every read is an HTMX fragment, no JSON API).

**Detail:** `api_factory` defaults to `None`. Simply omit it. `register_domain_routes()` skips API wiring and `api_related_services` extraction when `api_factory` is `None`.

**Exemplar:** `adapters/inbound/calendar_routes.py`

```python
CALENDAR_CONFIG = DomainRouteConfig(
    domain_name="calendar",
    primary_service_attr="calendar",
    ui_factory=create_calendar_ui_routes,
)
```

Note: `primary_service_attr` doesn't have to match the domain name — a UI-only domain can back onto another domain's service.

---

### 4. Multi-Factory — DomainRouteConfig + manual extension

**When to use:** Domains where DomainRouteConfig handles the standard API + UI routes, but additional routes (from a third factory) need to be registered outside the config. The pattern composes: config handles 80%, custom logic adds the rest.

**Exemplar:** `adapters/inbound/insights_routes.py`

```python
from adapters.inbound.insights_api import create_insights_api_routes
from adapters.inbound.insights_history_ui import create_insights_history_routes
from adapters.inbound.insights_ui import create_insights_ui_routes
from adapters.inbound.route_factories import DomainRouteConfig, register_domain_routes

INSIGHTS_CONFIG = DomainRouteConfig(
    domain_name="insights",
    primary_service_attr="insight_store",
    api_factory=create_insights_api_routes,
    ui_factory=create_insights_ui_routes,
    api_related_services={},
    ui_related_services={
        "user_service": "user",
        "context_intelligence": "context_intelligence",
        "ku_service": "ku",
    },
)


def create_insights_routes(rt: RouteDecorator, services: Services | None) -> None:
    # Standard routes via config
    register_domain_routes(rt, services, INSIGHTS_CONFIG)

    # Additional history routes registered manually
    if services and services.insight_store:
        create_insights_history_routes(rt, services.insight_store)
```

The manual block follows the same service-null-guard pattern that `register_domain_routes()` uses internally: check `services` and the specific service before calling the factory.

---

### 5. Config-Driven CRUDRouteConfig — Role-Gated Non-Activity Domains

**When to use:** Non-activity domains that need CRUDRouteFactory with role-based access control. Ku, PathStep and LearningPath register no CRUD factory — they are created by vault ingestion; all three carry `intelligence=` (Ku beside its UI factory, PathStep and LearningPath beside their API factories). The `crud` field on `DomainRouteConfig` auto-registers create/get/list/update/delete routes before `api_factory` runs. The `intelligence` field auto-registers the context and insights routes, plus analytics at `USER_OWNED` scope. The API factory then only needs domain-specific routes.

**CRUDRouteConfig fields:**

| Field | Type | Default | Purpose |
|-------|------|---------|---------|
| `create_schema` | `type` | required | Pydantic model for create validation |
| `update_schema` | `type` | required | Pydantic model for update validation. For Activity Domains this is the `*UpdateRequest`, which the generated update route turns into the typed `*UpdateIntent` via `to_intent()` (ADR-066); other domains fall back to a `RawChanges` patch. |
| `uid_prefix` | `str \| None` | `None` | Prefix of the uid the entity path generates (e.g., `"ft"`, `"group"`); unread when `request_create_method` is set |
| `scope` | `ContentScope` | `USER_OWNED` | Ownership model |
| `require_role` | `UserRole \| None` | `None` | Role gate for mutations (and reads if `role_gates_reads=True`) |
| `role_gates_reads` | `bool` | `True` | When False, get/list skip role check |
| `user_service_attr` | `str \| None` | `None` | Services container attr for role checks |
| `prometheus_metrics_attr` | `str \| None` | `None` | Services container attr for HTTP instrumentation |
| `entity_converter` | `Callable \| None` | `None` | Explicit request→entity converter (else `CONVERTER_REGISTRY`) |
| `request_create_method` | `str \| None` | `None` | Name of the service's request-door create primitive; when set, create skips the entity conversion (every Activity Domain sets it) |

**IntelligenceRouteConfig fields:**

| Field | Type | Default | Purpose |
|-------|------|---------|---------|
| `scope` | `ContentScope` | `USER_OWNED` | Ownership model for intelligence routes. Use `SHARED` for Curriculum domains. |

**The CRUDRouteConfig configurations in use:**

```python
# Admin-only shared content (FormTemplate)
crud=CRUDRouteConfig(
    scope=ContentScope.SHARED,
    require_role=UserRole.ADMIN,
    user_service_attr="user",  # Services.user
)

# Teacher mutations, any-auth reads (Groups)
crud=CRUDRouteConfig(
    scope=ContentScope.USER_OWNED,
    require_role=UserRole.TEACHER,
    role_gates_reads=False,    # Students can GET groups
    user_service_attr="user",  # Services.user
)
```

**Exemplars:** `groups_routes.py`, `form_templates_routes.py`

**Intelligence without CRUD:** Ku, PathStep and LearningPath register only the two
shared intelligence routes — context and insights; a `SHARED` config has no
analytics route:

```python
# adapters/inbound/path_steps_routes.py
PS_CONFIG = DomainRouteConfig(
    domain_name="path-steps",
    primary_service_attr="ps",
    api_factory=create_path_steps_api_routes,
    ui_factory=create_path_steps_ui_routes,
    ui_related_services={
        "ps_engagement_service": "ps_engagement",
        "tasks_service": "tasks",
    },
    intelligence=IntelligenceRouteConfig(scope=ContentScope.SHARED),
)
```

**Service requirements:** The service must implement `create()`, `get()`, `update()`, `delete()`, `list()` (inherited from `BaseService`). For `scope=USER_OWNED`, also needs `get_for_user()`, `update_for_user()`, `delete_for_user()` (inherited from `CrudOperationsMixin`). Override these when the domain model uses a different ownership field (e.g., Group uses `owner_uid` instead of `user_uid`).

**ConversionServiceV2:** Without `request_create_method`, the create route converts the request to an entity: add a `{entity}_create_to_pure()` classmethod and register it in `ConversionServiceV2.CONVERTER_REGISTRY` (keyed by schema type, e.g., `GroupCreateRequest: ConversionServiceV2.group_create_to_pure`), or pass an explicit `entity_converter`. Updates need no converter: a `SupportsToIntent` schema supplies `to_intent()` (ADR-066); any other falls back to a `RawChanges` patch from `model_dump(exclude_unset=True)`.

---

## Factory Signature Requirements

All API and UI factories wired via DomainRouteConfig MUST match these signatures exactly. `register_domain_routes()` calls them positionally for the first 2 args (`rt`, the primary service), then passes related services as kwargs.

### API Factory

```python
def create_{domain}_api_routes(
    rt: RouteDecorator,                          # Route decorator
    {domain}_service: ServiceType,               # Primary service (positional)
    # Related services as keyword args, injected by name via api_related_services:
    goals_service: GoalsService | None = None,
    habits_service: HabitsService | None = None,
) -> None:                                       # @rt() registers on definition — nothing to return
    ...
```

### UI Factory

```python
def create_{domain}_ui_routes(
    rt: RouteDecorator,                          # Route decorator
    {domain}_service: ServiceType,               # Primary service (positional)
    connection_fetch_backend: ConnectionFetchOperations,  # related service, injected by name via ui_related_services
    goals_service: GoalsService | None = None,   # optional related services default to None
) -> None:                                       # @rt() registers on definition — nothing to return
    ...
```

**Key requirements:**
1. Positional order: `rt`, then the primary service
2. Optional related services default to `None` (they may not be bootstrapped yet); always-present infrastructure (e.g. `connection_fetch_backend`) can be a required param with no default
3. **Return nothing:** sub-factories (`DomainRouteConfig.api_factory`/`ui_factory` are `Callable[..., None]`), `register_domain_routes()`, and the top-level `create_{domain}_routes` all return `None` — `@rt()` registers the handler when applied, so there is no route list to hand up.
4. Related services are explicit **named** kwargs injected via `api_related_services` / `ui_related_services` — `register_domain_routes()` passes `primary_service` + those kwargs, never a whole `services` container. A `services: Any = None` or `user_service: Any = None` parameter still found on some factories is vestigial (commented "kept for DomainRouteConfig signature compat"); don't copy it. (A whole-`services` container is the separate Orchestrator/Manual hub convention — see Anti-Pattern #1.)

---

## Anti-Patterns

### 1. Putting the full services container in a factory

```python
# BAD — factory reaches into the container itself
def create_tasks_api_routes(rt, services):
    tasks_service = services.tasks        # ← breaks the contract
    goals_service = services.goals

# GOOD — services extracted by config, injected as kwargs
def create_tasks_api_routes(rt, tasks_service, goals_service=None):
    ...
```

DomainRouteConfig's purpose is to own service extraction. Factories that do their own `getattr(services, ...)` defeat the pattern entirely.

### 2. Mismatched container_attr in service mapping

```python
# BAD — "goals" is the container attr, not "goals_service"
api_related_services={
    "goals_service": "goals_service",  # ← services.goals_service doesn't exist → warning, then None
}

# GOOD — match the actual attribute name on services
api_related_services={
    "goals_service": "goals",          # ← services.goals (the real attr)
}
```

`register_domain_routes()` logs a warning naming the attribute and passes `None` as the kwarg. Registration goes on, and the routes behave as if the service doesn't exist.

### 3. Collecting the handlers a factory already registered

```python
# BAD — the list is dead: @rt registered get_tasks when it was applied,
# and nothing reads what the factory returns
def create_tasks_api_routes(rt, tasks_service) -> list[Any]:
    @rt("/api/tasks")
    async def get_tasks(): ...
    return [get_tasks]

# GOOD — register and return nothing
def create_tasks_api_routes(rt, tasks_service) -> None:
    @rt("/api/tasks")
    async def get_tasks(): ...
```

`DomainRouteConfig.api_factory` / `ui_factory` are `Callable[..., None]`; `register_domain_routes()` and the top-level `create_{domain}_routes()` return `None` too — the same rule at every layer (see `/docs/patterns/FASTHTML_ROUTE_REGISTRATION.md`).

### 4. Forgetting the null guard in UI-only domains

```python
# BAD — if someone removes the null guard from domain_route_factory.py:
# config.api_factory(rt, ...)  # TypeError when api_factory is None

# The `if config.api_factory:` guard in register_domain_routes() MUST stay:
if config.api_factory:
    config.api_factory(rt, primary_service, **api_related)
```

Don't refactor `register_domain_routes()` without preserving both null guards (api_factory and ui_factory).

---

## Key Source Files

| File | Role |
|------|------|
| `adapters/inbound/route_factories/domain_route_factory.py` | The dataclasses + `register_domain_routes()` + `create_activity_domain_route_config()` — source of truth |
| `adapters/inbound/route_factories/__init__.py` | Export surface: `DomainRouteConfig`, `register_domain_routes` |
| `adapters/inbound/tasks_routes.py` | Exemplar: Activity Domain (Pattern 0) |
| `adapters/inbound/ku_routes.py` | Exemplar: UI-only factory plus `intelligence=` (Ku's JSON routes register inside the UI factory) |
| `adapters/inbound/calendar_routes.py` | Exemplar: UI-only pattern |
| `adapters/inbound/insights_routes.py` | Exemplar: Multi-factory pattern |
| `docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md` | Canonical pattern documentation |
| `docs/migrations/DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md` | Migration history and stats |

---

## Related Skills

- **[fasthtml](../fasthtml/SKILL.md)** — DomainRouteConfig is route infrastructure built on FastHTML's decorator-based registration. Read fasthtml first if you're new to SKUEL routes.
- **[python](../python/SKILL.md)** — Dataclass patterns, typing conventions used by the config.
- **[result-pattern](../result-pattern/SKILL.md)** — Factories called by DomainRouteConfig return `Result[T]` from services internally; `@boundary_handler` converts at route boundaries.

## Deep Dive Resources

**Patterns:**
- [DOMAIN_ROUTE_CONFIG_PATTERN.md](/docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md) — Canonical pattern doc: the wiring patterns, worked examples, current users, troubleshooting
- [ROUTE_FACTORIES.md](/docs/patterns/ROUTE_FACTORIES.md) — Endpoint-level factories (CRUDRouteFactory, create_activity_field_api_routes) that are called *inside* the factories wired by DomainRouteConfig
- [FASTHTML_ROUTE_REGISTRATION.md](/docs/patterns/FASTHTML_ROUTE_REGISTRATION.md) — Why routes register via decorator side effects (the reason every factory returns `None`)

**Migration:**
- [DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md](/docs/migrations/DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md) — Phase 3 migration record (a 2026-02-03 snapshot, not a live backlog)
