# Activity Domains - Implementation Patterns

> Implementation patterns shared across the 6 Activity Domains.

---

## Pattern: Activity Domain Route File

**Problem**: Every Activity Domain needs CRUD, Query, and Intelligence routes registered identically. Writing this manually produces ~80 lines of near-identical boilerplate per domain.

**Solution**: Use `create_activity_domain_route_config` — pre-populates all three factory configs from a single call.

```python
"""
Tasks Routes - Configuration-Driven Registration
==================================================

Factory that wires tasks API and UI routes using DomainRouteConfig.
"""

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
    request_create_method="create_task",  # required: the request-door create primitive
    supports_goal_filter=True,
    supports_habit_filter=True,
    api_related_services={
        "connection_fetch_backend": "connection_fetch_backend",  # the card re-render's page links
        "goals_service": "goals",
        "grounding_service": "task_grounding",
    },
    ui_related_services={
        "connection_fetch_backend": "connection_fetch_backend",
        "goals_service": "goals",  # the form pickers' titles
        "habits_service": "habits",
    },
    prometheus_metrics_attr="prometheus_metrics",
)


def create_tasks_routes(rt: RouteDecorator, services: Services | None) -> None:
    """Wire tasks API and UI routes using configuration-driven registration."""
    register_domain_routes(rt, services, TASKS_CONFIG)


__all__ = ["create_tasks_routes"]
```

**What `create_activity_domain_route_config` registers automatically** (scope `USER_OWNED`):
- `CRUDRouteFactory` — `/api/{domain}/create`, `/get`, `/update`, `/delete`, `/list`
- `CommonQueryRouteFactory` — `/api/{domain}/user`, `/by-status`, plus `/goal` and `/habit` when
  the `supports_*_filter` flags are set
- `IntelligenceRouteFactory` — `/api/{domain}/analytics`, `/context`, `/insights`

**What the domain's `api_factory` (`tasks_api.py`) adds:**
- `create_activity_field_api_routes` — `POST /api/{domain}/{uid}/status` and `/priority` (card swaps)
- `create_activity_hierarchy_api_routes` — children / parent / hierarchy / add-child / remove-child
- `create_activity_link_api_routes` — the cross-domain link POSTs
- Manual domain-specific routes (e.g. `GET /api/tasks/knowledge-priorities`)

---

## Pattern: Adding a Domain-Specific Sub-service

**Problem**: A new capability (e.g., scheduling logic) doesn't fit the generic factory sub-services.

**Solution**: Add to the service `__init__`, then add delegation method to facade.

```python
# 1. In tasks_service.py __init__:
from core.services.tasks.tasks_scheduling_service import TasksSchedulingService

# Sibling injection: a sub-service that CREATES entities receives the core
# sub-service so its creates run through THE create primitive (events, embedding
# request, guarded link edges) — construct it AFTER self.core. Same shape as
# HabitsPatternService(habits_core=...). Sub-services with no create path take
# only the backend.
self.scheduling = TasksSchedulingService(backend=backend, core=self.core)

# 2. Add a typed delegation method to the TasksService facade:
async def create_task_with_context(
    self, task_data: TaskCreateRequest, user_context: UserContext
) -> Result[Task]:
    return await self.scheduling.create_task_with_context(task_data, user_context)

# 3. Callers use the facade:
result = await tasks_service.create_task_with_context(request, user_context)
```

---

## Pattern: Filtered List Queries (`get_filtered_context`)

**Problem**: Intelligence services need a per-domain view (fetch → stats → filter → sort) without knowing each domain's internals.

**Solution**: Eight facades (the 6 Activity facades plus `PsService` and `LpService`) expose `get_filtered_context()` returning `Result[ListContext]`, satisfying the `FilteredContextProvider` protocol. `KuService` and `ExerciseService` have none. Everything after `user_uid` is taken by keyword. A shared skeleton (`build_filtered_context()`) enforces the pattern; a domain provides its stats callable and its `ListView` — the declaration of its groups, facets and sort orders.

**One consumer**: `DailyPlanningMixin._query_domain_stats()` (`core/services/user/intelligence/daily_planning.py`), which calls it with `status_filter="all"` for the 6 Activity domains and feeds `_generate_domain_health_warnings()` (aggregate health + cross-domain balance). It returns `None` on a failed read, which its caller treats as "stats unavailable", not zero. The providers reach it as the `filtered_providers` dict built by `_filtered_context_providers()` in `services_bootstrap/_intelligence_hub.py`, which reads two typed sets, so mypy holds every facade it registers to the protocol. UserContext is the broad snapshot (the MEGA-QUERY); `get_filtered_context()` is the per-domain zoom lens.

**The Activity list pages do not call it, and answer in the same words.** `activity_ui_factory.py` fetches with the config's `get_all` (e.g. `goals_service.get_user_goals`) and selects through the config's `list_view` — the same `ListView` (`core/utils/activity_list_views.py`: `TASK_LIST_VIEW` … `PRINCIPLE_LIST_VIEW`) the facade passes to the skeleton and the stat tiles count. "Active", asked of the page, the tile or the facade, is one set — see [Route file convention](#route-file-convention) below.

```python
from core.ports.filtered_context_protocols import FilteredContextProvider
from core.ports.query_types import ListContext  # TypedDict: entities, stats, metadata?

# Intelligence service (domain-agnostic via the protocol):
provider: FilteredContextProvider = self.filtered_providers["habits"]
result = await provider.get_filtered_context(user_uid=user_uid, status_filter="all")
if result.is_error:
    return Result.fail(result)
stats = result.value["stats"]
```

**Method signatures (Activity Domains — 6):**

| Service | Signature |
|---------|-----------|
| `HabitsService` | `get_filtered_context(user_uid, *, status_filter="active", sort_by="streak")` |
| `TasksService` | `get_filtered_context(user_uid, *, project=None, assignee=None, due_filter=None, status_filter="active", sort_by="priority")` |
| `GoalsService` | `get_filtered_context(user_uid, *, status_filter="active", sort_by="target_date")` |
| `EventsService` | `get_filtered_context(user_uid, *, status_filter="upcoming", sort_by="date")` |
| `ChoicesService` | `get_filtered_context(user_uid, *, status_filter="pending", sort_by="deadline")` |
| `PrinciplesService` | `get_filtered_context(user_uid, *, category_filter=None, strength_filter=None, sort_by="strength", status_filter="active")` |

The defaults are written as `{DOMAIN}_LIST_VIEW.default_group` / `.default_sort` — the list page's own. `status_filter` names a group of the declaration (`"all"` is every item); a word naming no group narrows nothing, and an unknown `sort_by` is the default order. A facet value of `None` is no filter; `"all"` means "every value" only in a page's query string (`select_page`) — through the facade it is a value like any other.

**What each group holds** (the declaration is the authority; `tests/unit/utils/test_activity_list_views.py` holds it):

| Domain | Groups | Facets | Orders |
|--------|--------|--------|--------|
| Tasks | `active`, `completed`, `closed`, `overdue` (`Task.is_overdue()`: past due and not in a terminal status) | `priority`, `project`, `assignee`, `due` (today / tomorrow / week / overdue) | `priority`, `due_date`, `title`, `updated`, `created`, `project` |
| Goals | `active`, `completed`, `closed` (`Goal.is_set_aside`), `on_track`, `wobbly` (the two divide the goals under `active`; a goal past its target date is wobbly whatever its progress) | `category` | `target_date`, `priority`, `progress`, `title`, `created` |
| Habits | `active`, `completed`, `closed`, `paused`, `keystone` (`is_identity_habit`) | `category` | `streak`, `name`, `created`, `frequency` |
| Events | `upcoming` (`is_upcoming()`: dated today or later, neither completed nor cancelled), `today` (dated today and not cancelled), `active`, `completed`, `closed`, `scheduled` | — | `date`, `title`, `created`, `start_time` |
| Choices | `pending`, `decided`, `closed` (neither: archived before it was decided) | — | `deadline`, `priority`, `title`, `created` |
| Principles | `active` (paused included), `closed` (archived) | `category`, `strength` | `strength`, `name`, `created` |

**One rule divides every list** (the declaration's `stages`; `ListView.stage_of` raises on an item outside it): `active` is a status that is not terminal (`EntityStatus.is_terminal()`), `completed` is COMPLETED, `closed` is the rest of the terminal statuses (`EntityStatus.is_closed()`: cancelled, failed, archived). Every item is under exactly one of the three tabs; a paused or postponed item stays under Active, wearing its status badge. Principles have no completed status, so two stages; Choices use their own words (`pending`, `decided`, `closed`). The other groups are views across the stages. The six `get_stats_for_user` counts read the same rule in Cypher, and the user context's `today_event_uids` leaves out a cancelled event as the Today tab does; its `upcoming_event_uids` is calendar coverage (every event dated today or later, whatever its status), which the habit scheduler reads.

**Listed as active is not the same as acted on today.** The user context's `active_task_uids` / `active_habit_uids` / `active_goal_uids` / `core_principle_uids` feed the daily plan and leave out what is on hold (a paused habit, a postponed task); `Habit.should_do_today` gates on ACTIVE.

**Pending and decided are Choice predicates, not statuses.** A Choice's legal statuses are `draft`, `active`, `completed` and `archived`. `Choice.is_decided()` (a `decided_at`, or COMPLETED) and `Choice.is_pending()` (not decided and not ARCHIVED) are the one definition; `CHOICE_LIST_VIEW`'s two groups call them — and through it the list page, `compute_choice_stats`, `ChoiceStatsBar` and the facade — and their one Cypher spelling (`build_choice_pending_predicate` / `build_choice_decided_predicate`, `adapters/persistence/neo4j/query/cypher/choice_fragments.py`) is composed by `ChoicesBackend`'s stats and list reads and by UserContext's `pending_choice_uids`. An archived choice that was never decided is neither: it is the list's `closed` group.

**Method signatures (Curriculum — 2):**

| Service | Signature |
|---------|-----------|
| `PsService` | `get_filtered_context(user_uid, *, status_filter="all", sort_by="title")` |
| `LpService` | `get_filtered_context(user_uid, *, status_filter="all", sort_by="title")` |

**Shared skeleton** (`core/services/filtered_context.py`):

Each facade calls `build_filtered_context(fetch_all, compute_stats, view, group=, sort_by=, facets=, compute_metadata=)`:
1. `fetch_all` — async callable returning all entities (one query)
2. `compute_stats` — stats from the full set (pre-selection)
3. `view` — the domain's `ListView`; the skeleton selects with `view.select(items, group=..., sort_by=..., facets=...)`
4. `facets` — the domain's narrowing parameters by declared name (Tasks: `project`, `assignee`, `due`; Principles: `category`, `strength`); a facet with no value narrows nothing
5. `compute_metadata` — optional domain-specific extras (Tasks: project/assignee lists)

**`FilteredContextProvider` protocol** (`core/ports/filtered_context_protocols.py`):

Common params: `user_uid`, `status_filter`, `sort_by`. Concrete facades add domain-specific params with defaults, satisfying structural subtyping.

**`ListContext` TypedDict** (`core/ports/query_types.py`): `entities` (filtered list), `stats` (`dict[str, int | float]` — guaranteed `total` + `active` keys per `BaseStats` contract), `metadata` (`dict[str, Any]`, optional).

**`BaseStats` contract** (`core/ports/query_types.py`): Every `_compute_*_stats()` function returns at least `total: int` and `active: int`. Domain-specific keys (`overdue`, `streaks`, `pending`, `core`, etc.) are additional. Intelligence consumers can rely on `active` for generic health checks without knowing domain-specific keys.

**Consuming a `ListContext`:** `ctx["entities"]` and `ctx["stats"]` are always present; `metadata` is optional (the TypedDict is `total=False` and `build_filtered_context()` only sets it when a `compute_metadata` callable is passed), so read it as `ctx.get("metadata", {})`. `entities` is typed `list[Any]`, so annotate at the call site to narrow: `tasks: list[Task] = ctx["entities"]`.

**Module-level helpers** (Python-side):
- `compute_{domain}_stats(entities)` — the 6 Activity Domain stat functions live in `core/utils/activity_stats.py`, each returning a frozen dataclass (e.g. `TaskStats`, `GoalStats`). Facade-level `_compute_{domain}_stats()` wrappers project these into `dict[str, int | float]` for the `ListContext` contract. PS and LP keep their stats function in their facade file. The Activity stat functions count the declared groups (`TASK_LIST_VIEW.count(tasks, "active")`), so a tile and the tab it links to cannot disagree — `tests/unit/ui/test_activity_tiles_count_their_tabs.py`.
- `{DOMAIN}_LIST_VIEW: ListView[Model]` — `core/utils/activity_list_views.py`, one per Activity Domain: `groups` (name → predicate), `facets` (name → `(item, value) -> bool`), `sorts` (name → `(key, reverse)`), `default_group`, `default_sort`. `ListView` itself is `core/utils/list_view.py`: `members` / `count` / `count_facet` for words named in code (an undeclared word is a `KeyError`), `select` / `narrow` / `sort` / `select_page` for words that arrive with a request. PS and LP declare a private `_PS_LIST_VIEW` / `_LP_LIST_VIEW` in their facade file. Distinct from the UI-layer `FILTER_CONFIGS` dict in `ui/activities/filter_bar.py`, which drives filter-bar rendering and takes its defaults from the declaration.
- `_compute_task_metadata(all_tasks)` — Tasks: project/assignee lists
- `_compute_principle_metadata(_all)` — Principles: categories from `PrincipleCategory` enum
- `_compute_goal_metadata(_all)` — Goals: categories from `_GOAL_CATEGORIES` constant
- `_compute_habit_metadata(_all)` — Habits: categories from `HabitCategory` enum

**Tests:** `tests/unit/utils/test_list_view.py` (the generic), `tests/unit/utils/test_activity_list_views.py` (groups, facets, orders), `tests/unit/services/activity/test_filtered_context_reads_the_list_view.py` (each facade answers in the page's words), `tests/unit/ui/test_activity_tiles_count_their_tabs.py` (tile = tab; the filter bar offers only declared words).

### Route file convention

The six `adapters/inbound/{domain}_ui.py` files:
- **List + detail:** build an `ActivityUIConfig` and call `create_activity_ui_routes(rt, config)`. The config names the domain's `entity_type`, from which the factory takes every name (the `/{plural_slug}` routes, the page title, the link label, the filter bar, the create button), its `list_view` (its `ListView` from `core/utils/activity_list_views.py`) and `page_facets` (the facets the page's filter bar reads: Tasks `priority`; Goals and Habits `category`; Principles `category`, `strength`). The factory reads the query string by `list_view.page_params(*page_facets)` (`status`, the facets, `sort_by`, each with its default), fetches with `get_all(user_uid)`, selects with `list_view.select_page(items, params)`, and renders the filter bar from `FILTER_CONFIGS[entity_type]` (`ui/activities/filter_bar.py`). `list_categories` (Goals, Habits, Principles) merges the user's own categories into the filter bar.
- **Create/edit forms:** `POST /{domain}/create` and `POST /{domain}/edit?uid=` parse with `parse_form_body(request, {Domain}CreateRequest | {Domain}UpdateRequest)` (`adapters/inbound/form_helpers.py`), so Pydantic validates the form. htmx sends the form; a validation failure answers the form's block again under `render_error_banner(err.display_message)` at the refusal's status (`refuse_unavailable`), swapped in where it was, and a write answers `Redirect(...)` to the detail page. A POST htmx did not send gets a 303 and no page. The edit handler checks ownership with `verify_ownership` first, then writes `parsed.value.to_intent()` through the facade's `update_{domain}`.
- **Forms** live in `ui/activities/{domain}_form.py` (`render_activity_form`).

**Route handlers stay thin:** authenticate → parse (`parse_form_body`) → call service → handle error → render.

**Domain-specific analytics** live on the service facade, not in route closures. Example: `PrinciplesService.get_analytics_summary(user_uid)` → `Result[dict]` (total, core_count, adherence, reflections).

---

## Pattern: Enrichment Link Population (DERIVED FROM EDGE fields)

**Problem**: Some scoring fields on frozen domain models aren't persisted — they exist as graph edges. Scorers need the UID in-memory without making N+1 per-entity edge queries.

**Solution**: Module-level enrich helpers batch-look up the edges and return new frozen instances via `dataclasses.replace()`. Called only by the paths that need the derived value; never called on every `get()`/`list()`.

**How it works (the goal-link helpers pick one goal when an entity supports several):**

```python
# core/services/goal_links.py — one function for Tasks, Habits and Events
async def enrich_with_goal_links[E: Entity](
    entities: list[E],
    read_links: Callable[[list[str]], Awaitable[Result[dict[str, list[str]]]]],
    with_goal: Callable[[E, str], E],
    active_goal_uids: list[str] | None = None,
) -> list[E]:
    if not entities:
        return entities
    links = await read_links([entity.uid for entity in entities])
    if links.is_error or not links.value:
        return entities  # fail-soft: return unchanged if edge lookup fails or is empty
    link_map = links.value  # entity_uid -> goal_uids
    return [
        with_goal(entity, pick_goal(link_map[entity.uid], active_goal_uids))
        if entity.uid in link_map
        else entity
        for entity in entities
    ]

# each search service passes its backend read and a typed projection, e.g. Habits:
def _with_goal(habit: Habit, goal_uid: str) -> Habit:
    return replace(habit, supports_goal_uid=goal_uid)
```

**The enrichment helpers:**

| Helper | File | Field populated | Edge |
|--------|------|----------------|------|
| `enrich_with_goal_links(…, get_goal_links_for_tasks, …)` via `TasksSearchService.enrich_with_goal_links` | `goal_links.py` | `Task.contributes_to_goal_uid` | `(Task)-[:CONTRIBUTES_TO_GOAL]->(Goal)` |
| `enrich_with_goal_links(…, get_goal_links_for_habits, …)` via `HabitsSearchService.enrich_with_goal_links` | `goal_links.py` | `Habit.supports_goal_uid` | `(Habit)-[:SUPPORTS_GOAL]->(Goal)` |
| `enrich_events_with_habit_links(backend, events)` (one habit per event, no pick) | `events/_habit_links.py` | `Event.reinforces_habit_uid` | `(Event)-[:REINFORCES_HABIT]->(Habit)` |
| `enrich_with_goal_links(…, get_goal_links_for_events, …)` in `EventsSearchService.get_prioritized` | `goal_links.py` | `Event.contributes_to_goal_uid` | `(Event)-[:CONTRIBUTES_TO_GOAL]->(Goal)` |
| inline in `tasks_search_service.py` | `get_habit_links_for_tasks` | `Task.reinforces_habit_uid` | `(Task)-[:REINFORCES_HABIT]->(Habit)` |

**Rules:**
- Fail-soft by convention — `SKUEL005` suppressed with explanation. A missing edge is common (not all habits support a goal); scoring should degrade gracefully, not error.
- Call before the scoring/prioritization step, not at the top of `get_filtered_context()` or every list fetch.
- Never write the derived field back — it vanishes at the end of the request. The edge IS the persistent state.
- Adding a new enrichment link: add the helper module, call it in the scoring path, declare the field `field(default=None, metadata=PROJECTION_META)` on the model (`core/models/field_storage.py`), which the mapper's writers never store. A link a create request also supplies is dual-role and declares `EDGE_CARRIER_META` instead, as `Task.reinforces_habit_uid` and `Event.reinforces_habit_uid` do.

**A derived measurement, not an edge — `Habit.success_rate`.** Declared the same way
(`PROJECTION_META`, never stored) but hydrated by
`enrich_habits_with_adherence(backend, habits)` (`habits/_adherence.py`) from the window's
`:HabitCompletion` count, and it differs on two rules: it **fails closed** — a failed read fails the
caller, because a reader judging adherence on habits it could not measure would read every one as
unmeasured — and it **is** called on every read the Habits facade hands out (`get`,
`get_for_user`, `list` via `_AdherenceReadsMixin`; `get_habit`, `get_user_habits`, `list_habits`),
because routes serialize it. `None` = no rate yet; every reader decides what that means, never
0.0. Sub-services that read habits off the backend call it themselves before consulting the rate.
At risk is one function over it, `habit_at_risk` (`core/models/habit/adherence.py`).

**See:** `/docs/architecture/CROSS_DOMAIN_UID_PATTERNS.md` — taxonomy of which fields are structural anchors vs enrichment links.

---

## Pattern: Curriculum-Spawned Activity (`engagement_state` + `source_path_step_uid`)

**Problem**: Activities can be created in two fundamentally different contexts: standalone (user creates a task manually) and curriculum-engaged (a student engages a PathStep and the spawn layer creates personalized instances). Both look like the same domain model. The consuming code needs to know which is which.

**The two creation paths:**

**1. PathStep engagement (spawn path)** — `_SpawnOrchestrator` reads the PathStep's `TemplateBundle` and creates one Activity per template:

```
PsEngagementService.engage_pathstep(student_uid, ps_uid)
    → _SpawnOrchestrator.spawn(student_uid, ps_uid, bundle, engagement_uid, anchor)
    → _build(spec, template, student_uid, ps_uid, anchor, template_to_instance)
        → Activity(
              engagement_state=EngagementState.ENGAGED,
              source_path_step_uid=ps_uid,
              ...all authoring fields from template...
          )
        → backend.create_with_spawned_from(instance, template_uid, engagement_uid)
              # atomic: writes node + (instance)-[:SPAWNED_FROM {engagement_uid}]->(template) edge
```

- `engagement_state = EngagementState.ENGAGED` marks the instance as freshly spawned.
- `source_path_step_uid` = the PathStep UID — persisted property (primary read path).
- `(instance)-[:SPAWNED_FROM {engagement_uid}]->(ActivityTemplate)` edge — graph back-reference to the template, stamped with the uid of the `ENGAGED_WITH` edge that spawned it. Complete and abandon reach an engagement's instances by that stamp, never by template.
- Kept at the completion review → `EngagementState.OWNED`: the instance outlives the engagement, and a later engagement of the same step cannot reach it.

**2. Standalone creation** — `service.create_task(request, user_uid)`:

```python
Activity(
    engagement_state=None,       # None = standalone
    source_path_step_uid=None,   # No PS origin
    ...
)
# No SPAWNED_FROM edge created.
```

The path-step scheduling doors (`TasksService.create_task_from_path_step` → `TasksSchedulingService`, and `HabitsSchedulingService`) set `source_path_step_uid` directly without the spawn layer — no `SPAWNED_FROM` edge exists in those cases, which is why the property, not the 2-hop edge, is the universal check.

**Checking curriculum origin in service code:**

```python
# Check on the frozen model (works for both creation paths)
task.source_path_step_uid       # str | None — the PS uid (all 6 models)
task.is_from_path_step          # bool shorthand — Task, Habit and Event only
task.engagement_state           # EngagementState.ENGAGED | EngagementState.OWNED | None

# Check at query time (curriculum-spawned only, excludes direct-set)
# (Task)-[:SPAWNED_FROM]->(TaskTemplate)<-[:HAS_TASK_TEMPLATE]-(PathStep)
# Use this only when you need the template; for existence, use the field.
```

**Spawn layer dependency order** (important when adding a 7th domain):

```
Layer 1: Choice, Habit, Principle   # nothing depends on these within a spawn
Layer 2: Goal                        # may reference Choice (INSPIRED_BY_CHOICE edge)
Layer 3: Event                       # may reference Habit, Goal
Layer 4: Task                        # may reference Goal, Habit, Event
```

`DomainSpawnSpec.layer` in `SPAWN_REGISTRY` drives ordering. A new domain that references layer-N entities must be layer N+1 or higher.

**See:** [TEMPLATES.md](TEMPLATES.md) — template entity structure, TemplateBundle, DomainSpawnSpec registry, and template lifecycle (the template side of this pattern). `ADR-061-spawn-layer-consolidation.md`, `core/services/ps_engagement/_spawn_orchestrator.py`, `/docs/architecture/CROSS_DOMAIN_UID_PATTERNS.md § source_path_step_uid in depth`.

---

**See Also**: [SKILL.md](SKILL.md) for domain overview, [FACADE_PATTERN.md](FACADE_PATTERN.md) for facade architecture
