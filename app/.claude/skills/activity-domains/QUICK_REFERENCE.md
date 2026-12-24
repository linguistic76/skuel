# Activity Domains Quick Reference

> Fast lookup for file locations and domain-specific details.

## File Locations

### Models
| Domain | Model | Request | Update intent |
|--------|-------|---------|---------------|
| Tasks | `core/models/task/task.py` | `task_request.py` | `task_update_intent.py` |
| Goals | `core/models/goal/goal.py` | `goal_request.py` | `goal_update_intent.py` |
| Habits | `core/models/habit/habit.py` | `habit_request.py` | `habit_update_intent.py` |
| Events | `core/models/event/event.py` | `event_request.py` | `event_update_intent.py` |
| Choices | `core/models/choice/choice.py` | `choice_request.py` | `choice_update_intent.py` |
| Principles | `core/models/principle/principle.py` | `principle_request.py` | `principle_update_intent.py` |

### Services
| Domain | Facade | Core | Search | Intelligence |
|--------|--------|------|--------|--------------|
| Tasks | `tasks_service.py` | `tasks/tasks_core_service.py` | `tasks_search_service.py` | `tasks_intelligence_service.py` |
| Goals | `goals_service.py` | `goals/goals_core_service.py` | `goals_search_service.py` | `goals_intelligence_service.py` |
| Habits | `habits_service.py` | `habits/habits_core_service.py` | `habits_search_service.py` | `habits_intelligence_service.py` |
| Events | `events_service.py` | `events/events_core_service.py` | `events_search_service.py` | `events_intelligence_service.py` |
| Choices | `choices_service.py` | `choices/choices_core_service.py` | `choices_search_service.py` | `choices_intelligence_service.py` |
| Principles | `principles_service.py` | `principles/principles_core_service.py` | `principles_search_service.py` | `principles_intelligence_service.py` |

### UI

All 6 Activity Domains support authoring through per-domain create/edit forms (`/{domain}/create`,
`/{domain}/edit?uid=...`). All 6 are pages of the Tasks+ section — one sidebar
(`ui/activities/nav.py`: Today, Weekly, Monthly, the six domain rows, Journal, GradeBook) on every
domain page, the calendar month/week views and `/today`, with the Tasks+ door (→ `/today`) lit in the
chrome. There is no hub page; `/today` is the landing.

| Domain | Routes | Form | Views | Events File |
|--------|--------|------|-------|-------------|
| Tasks | `adapters/inbound/tasks_ui.py` | `ui/activities/tasks_form.py` | `ui/activities/tasks_views.py` | `core/events/task_events.py` |
| Goals | `adapters/inbound/goals_ui.py` | `ui/activities/goals_form.py` | `ui/activities/goals_views.py` | `core/events/goal_events.py` |
| Habits | `adapters/inbound/habits_ui.py` | `ui/activities/habits_form.py` | `ui/activities/habits_views.py` | `core/events/habit_events.py` |
| Events | `adapters/inbound/events_ui.py` | `ui/activities/events_form.py` | `ui/activities/events_views.py` | `core/events/calendar_event_events.py` |
| Choices | `adapters/inbound/choices_ui.py` | `ui/activities/choices_form.py` | `ui/activities/choices_views.py` | `core/events/choice_events.py` |
| Principles | `adapters/inbound/principles_ui.py` | `ui/activities/principles_form.py` | `ui/activities/principles_views.py` | `core/events/principle_events.py` |

**Shared UI utilities:** `ui/activities/_shared.py` — `MetadataField()` (label + value pairs for detail grids), `safe_id()`, `CONNECTION_ICONS`, `ConnectionsSection()` (detail page links, one list per heading), `ConnectionRows()` (list card links, one line per heading), `PriorityBadgeDropdown()`, `ActivityList()`. A priority sort reads `priority_sort_order` (`core/models/enums/activity_enums.py`).

## Domain-Specific Quirks

### Tasks
- `parent_uid` is an edge carrier, not a node property: create writes `(parent)-[:HAS_SUBTASK]->(task)` from it
- `DEPENDS_ON` relationship for task dependencies
- `scheduled_date` vs `due_date` distinction; a task created with neither is due the day it is created (`Task.with_creation_due_date()`), and an update may not clear the last of the two
- A task contributes to any number of goals through `(Task)-[:CONTRIBUTES_TO_GOAL]->(Goal)` edges (the edge events use too); no node property holds them — create takes `contributes_to_goal_uids`, update replaces the set
- A task's principles are `(Task)-[:ALIGNED_WITH_PRINCIPLE]->(Principle)` edges, never a node property — create takes `aligned_principle_uids`, update replaces the set (`[]` clears it)

### Goals
- Has `GoalTimeframe` enum (DAILY → MULTI_YEAR)
- Milestones stored as embedded `tuple[Milestone, ...]` on the Goal (not graph nodes)
- `progress_percentage` (0-100) is the one stored progress field; `calculate_progress()` returns it as 0.0-1.0
- `GoalAchieved` fires on the transition into completed, decided by the guarded write

### Habits
- Tracks the habit loop: `cue`, `routine`, `reward`
- `HabitCompletion` entities for daily tracking — user-owned (`user_uid` + `:OWNS`)
- `current_streak` and `best_streak` fields
- Due/overdue come from backwards-looking frequency windows, not a due-date column

### Events
- Event file is `calendar_event_events.py` (not `event_events.py`)
- `event_type: EventType | None`
- Supports `CONFLICTS_WITH` relationship

### Choices
- `options: tuple[ChoiceOption, ...]` on the model (`list[ChoiceOptionRequest]` on the request, default empty; a supplied set holds at least 2); the create form omits them, and the detail page adds and removes them (`POST /api/choices/{uid}/options`, `.../options/{option_uid}/remove`)
- `ChoicesService.make_decision()` (via `_OptionManagementMixin`) records the selected option once, one of the choice's own; the detail page's decide form posts `POST /api/choices/{uid}/decide`. A decided choice is done for its PathStep engagement
- A decided choice closes and reopens from its list card (the status door) but never goes back to `draft`, and its type stays frozen with its options (`update_choice`, asked of the locked choice). `evaluate_choice_outcome()` records how a decided choice turned out (satisfaction 1-5, what happened, lessons), open or closed, from the detail page's form (`POST /api/choices/{uid}/outcome`); a later one replaces it
- A PathStep-spawned choice starts an undecided `draft` without the template's rationale (`CHOICE_SPEC.uncopied_fields`)
- `reviews: tuple[ChoiceReview, ...]` is the review log: `add_review()` appends one dated note under the choice's lock (`rewrite_under_lock`) from the detail page's "Add review" box (`POST /api/choices/{uid}/reviews`), on a choice in any state; at most 100 a choice, each 1 to 1,000 characters (`ChoiceReviewLimits`), never edited or removed. No file holds it: a choice file naming `reviews:` is refused (`APP_WRITTEN_FIELDS`)

### Principles
- Reflection: `POST /api/principles/reflection` → `record_principle_reflection()` appends a dated entry to the principle's `alignment_history` (no node of its own) and publishes `PrincipleReflectionRecorded`; it and the expression append (`POST /api/principles/expression?uid=`) are planned from the principle under its lock (`rewrite_principle`, over `rewrite_under_lock`) and write their own fields alone
- Has an `is_active: bool` field alongside its `status`
- `PrincipleCategory` enum for categorization

## Status Enums

All six domains use `EntityStatus` (`core/models/enums/entity_enums.py`). The legal set is
`EntityType.<T>.valid_statuses()` and a new entity's status is `EntityType.<T>.default_status()` —
the enum is the authority; this table is a snapshot of it.

| Domain | Default | Legal `EntityStatus` values |
|--------|---------|-----------------------------|
| Tasks | DRAFT | DRAFT, SCHEDULED, ACTIVE, PAUSED, BLOCKED, COMPLETED, FAILED, CANCELLED, POSTPONED |
| Goals | DRAFT | DRAFT, ACTIVE, PAUSED, COMPLETED, FAILED, CANCELLED, ARCHIVED |
| Habits | ACTIVE | ACTIVE, PAUSED, COMPLETED, CANCELLED, ARCHIVED (`is_active` is the property `status == ACTIVE`) |
| Events | SCHEDULED | SCHEDULED, ACTIVE, COMPLETED, CANCELLED |
| Choices | DRAFT | DRAFT, ACTIVE, COMPLETED, ARCHIVED |
| Principles | ACTIVE | ACTIVE, PAUSED, ARCHIVED (the status is the one record of whether a principle is held) |

## Common Imports

```python
# Models
from core.models.task.task import Task
from core.models.task.task_request import TaskCreateRequest

# Shared enums
from core.models.enums import Priority, Domain, EntityStatus

# Results
from core.utils.result_simplified import Result

# Relationship service
from core.services.relationships import UnifiedRelationshipService
```

## Filtered List Query Method

Eight facades (the 6 Activity facades + PS, LP; not Ku or Exercise) expose `get_filtered_context()` → `Result[ListContext]`, satisfying the `FilteredContextProvider` protocol. Uses shared `build_filtered_context()` skeleton. Stats always include `total` + `active` (BaseStats contract). Its one caller is daily planning's domain-health warnings; the Activity list pages fetch with the UI factory's `get_all` and select through the same `ListView` declaration the facade reads (`core/utils/activity_list_views.py`), so both answer in the same words.

```python
result = await habits_service.get_filtered_context(user_uid)
if result.is_error:
    return Result.fail(result)
habits, stats = result.value["entities"], result.value["stats"]
# stats["total"], stats["active"] — guaranteed on ALL domains
# Tasks metadata: ["metadata"]["projects"], ["metadata"]["assignees"]
# Principles/Goals/Habits metadata: ["metadata"]["categories"]
```

The defaults are the list page's (`{DOMAIN}_LIST_VIEW.default_group` / `.default_sort`):

| Service | Default sort | Default group | Other groups | Facets |
|---------|-------------|---------------|--------------|--------|
| Tasks | `priority` | `active` | `completed`, `closed`, `overdue` | `priority`, `project`, `assignee`, `due` |
| Goals | `target_date` | `active` | `completed`, `closed`, `on_track`, `wobbly` | `category` |
| Habits | `streak` | `active` | `completed`, `closed`, `paused`, `keystone` | `category` |
| Events | `date` | `upcoming` | `today`, `active`, `completed`, `closed`, `scheduled` | — |
| Choices | `deadline` | `pending` (a Choice predicate, not a status — see PATTERNS.md) | `decided`, `closed` | — |
| Principles | `strength` | `active` | `closed` | `category`, `strength` |
| PS / LP | `title` | `all` | PS: `published`, `draft`, `archived` | — |

`active` is a status that is not terminal (a paused, postponed, scheduled, draft or blocked item is active), `completed` is COMPLETED, `closed` is cancelled, failed or archived; every item is in exactly one of them (Choices: `pending` / `decided` / `closed`; Principles: `active` / `closed`). `all` is every item, on every list; a word that names no group narrows nothing.

Module-level helpers: **Activity domain stats** (`compute_{domain}_stats` for 6 Activity Domains) live in `core/utils/activity_stats.py`, returning frozen dataclasses; facade wrappers project to dicts. Groups, facets and sort orders are one `ListView` per domain (`TASK_LIST_VIEW` … `PRINCIPLE_LIST_VIEW` in `core/utils/activity_list_views.py`; the generic is `core/utils/list_view.py`) — the stats count its groups, the list page and the facade select through it. PS and LP declare a private one in their facade file. Facade files keep `_compute_*_stats` wrappers and `_compute_*_metadata` (Tasks/Principles/Goals/Habits). **Cross-domain reads** go through `CrossDomainQueryService` (`core/services/cross_domain/`) — 9 methods, one backend query per call, returns frozen typed dataclasses. **UI-layer:** `ActivityList(items, domain, card_fn, connections_map)` in `ui/activities/_shared.py` — generic list renderer used by all 6 `{Domain}List` functions. `FILTER_CONFIGS: dict[EntityType, FilterBarConfig]` in `ui/activities/filter_bar.py` — centralised filter bar configs for all 6 Activity Domains.

**Key files:** `core/utils/activity_list_views.py` (the six declarations), `core/services/filtered_context.py` (skeleton), `core/ports/filtered_context_protocols.py` (protocol), `core/ports/query_types.py` (ListContext + BaseStats)

**See:** `PATTERNS.md` → "Filtered List Queries" section

---

## Bootstrap Location

All services wired in: `services_bootstrap/`

```python
# compose_services() in services_bootstrap/compose.py calls
# _create_activity_services() in services_bootstrap/_activity_services.py:
activity_services = _create_activity_services(
    tasks_backend=tasks_backend, events_backend=events_backend,
    habits_backend=habits_backend, habit_completions_backend=habit_completions_backend,
    goals_backend=goals_backend, choices_backend=choices_backend,
    principles_backend=principles_backend,
    # ... shared deps: graph_intelligence, cross_domain_query, event_bus, ...
)
# AI wired separately by _wire_ai_services() in services_bootstrap/_ai_wiring.py
# Event subscriptions wired by _wire_event_subscribers() in services_bootstrap/_event_wiring.py
```

## Documentation

| Domain | Doc File |
|--------|----------|
| Tasks | `/docs/domains/tasks.md` |
| Goals | `/docs/domains/goals.md` |
| Habits | `/docs/domains/habits.md` |
| Events | `/docs/domains/events.md` |
| Choices | `/docs/domains/choices.md` |
| Principles | `/docs/domains/principles.md` |
