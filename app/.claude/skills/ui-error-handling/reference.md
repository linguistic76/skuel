# ui-error-handling Reference: Patterns, Examples & Anti-Patterns

> On-demand reference for the [`ui-error-handling`](SKILL.md) skill. SKILL.md holds the overview, core concepts (Result[T], error types, safe_form_string), decision trees, the testing checklist, and related docs; this file holds the code-heavy detail — Implementation Patterns, Real-World Examples, and the Common Mistakes & Anti-Patterns before/after recipes.

---

## Implementation Patterns

### Pattern 1: Declared Query Parameters

**Use when:** An Activity list takes filters (status, priority, category, sort)

The list's `ActivityUIConfig` names its `ListView` (the declaration of its groups, facets and
sort orders, `core/utils/activity_list_views.py`) and the facets the page reads. The factory
derives the `(name, default)` pairs from it (`list_view.page_params(*page_facets)`), reads each
from the query string, selects with `list_view.select_page(items, params)`, re-forwards the
non-default ones from the page shell to its content fragment, and pushes them back into the URL
(`HX-Push-Url`) so a filtered view survives a refresh:

```python
# adapters/inbound/goals_ui.py
config = ActivityUIConfig(
    entity_type=EntityType.GOAL,  # /goals, "Goals", the filter bar, the create button
    get_all=goals_service.get_user_goals,
    list_view=GOAL_LIST_VIEW,     # groups active/completed/on_track/wobbly, default target_date order
    page_facets=("category",),    # ?status=active&category=all&sort_by=target_date
    ...
)
```

Outside the Activity lists, query parameters parse through
`adapters/inbound/route_factories/route_helpers.py` (`parse_int_param_strict`,
`parse_bool_param_strict`, `parse_date_param_strict`, `parse_pagination_params`) — a
malformed value is a 400, and an HTML route answers it with `refuse_malformed`.

---

### Pattern 2: The Generated Activity Routes

**Use when:** Building an Activity domain's list or detail pages

**Factory-centralized** (`adapters/inbound/activity_ui_factory.py`): `create_activity_ui_routes()` owns the fetch path for all 6 Activity domains — Result propagation, filtering, connection fetch and the error branch live in the factory's `_fetch_filtered()`, so a domain's `*_ui.py` carries no fetch boilerplate. It generates:

| Route | What it returns | On error |
|-------|-----------------|----------|
| `GET /{domain}` | Page shell inside the Tasks+ sidebar, with a loading placeholder | — (no fetch) |
| `GET /{domain}/content` | Filter bar + list + stats bar, under `id="{domain}-content"` | `render_error_banner()` with the failed read's `display_message`, under the same id |
| `GET /{domain}/list-fragment` | The filtered list only, plus `HX-Push-Url` | the banner under `id="{singular}-list"` |
| `GET /{domain}/detail` + its content fragment | The detail shell, then the owned entity | not-found / not-owned through the ownership read |

```python
# The content fragment's error branch — the shape every Activity list shares
read = await _fetch_filtered(request)  # Result[_FilteredView[E]]
if read.is_error:
    return Div(
        render_error_banner(read.expect_error().display_message), id=f"{domain}-content"
    )
view = read.value  # all_items, filtered, connections_map, param_values
```

The create/edit POSTs stay in the domain's `*_ui.py` — see Example 2.

---

### Pattern 3: Pure Computation Helpers

**Use when:** Processing data (stats, filtering, sorting)

The Activity lists' computation is already pure and shared:

- `core/utils/activity_list_views.py` — `TASK_LIST_VIEW`, `GOAL_LIST_VIEW`, `HABIT_LIST_VIEW`,
  `EVENT_LIST_VIEW`, `CHOICE_LIST_VIEW`, `PRINCIPLE_LIST_VIEW`: each list's groups, facets and
  sort orders, the `list_view` each `ActivityUIConfig` names.
- `core/utils/activity_stats.py` — `compute_task_stats`, `compute_goal_stats`, …: the typed
  stats each domain's stats bar renders (`ui/activities/`), counting the declared groups.

```python
TASK_LIST_VIEW: ListView[Task] = ListView(
    groups={"active": _is_open, "completed": _is_completed, "closed": _is_closed, "overdue": _task_is_overdue},
    stages=("active", "completed", "closed"),  # every task is in exactly one
    facets={"priority": _task_has_priority, ...},
    sorts={"priority": (get_task_urgency, False), "due_date": (..., False), ...},
    default_group="active",
    default_sort="priority",
)

active = TASK_LIST_VIEW.select(tasks, group="active", facets={"priority": "high"})  # rows
count = TASK_LIST_VIEW.count(tasks, "active")                                        # a tile
```

A "today" inside such a helper is the user's day (`today_in(current_zone())`), never the host's.

**Key Features:**
- No `async` (pure computation)
- No `await` (no I/O)
- No service calls (testable with plain data)
- Single responsibility (one function, one job)

---

### Pattern 4: FilteredContextProvider (Service Facade)

**Use when:** Combining I/O + multiple computation steps for list views

All 6 Activity Domain facades implement `get_filtered_context() -> Result[ListContext]`,
delegating to `build_filtered_context()` in `core/services/filtered_context.py`.

**Example:**
```python
from core.ports.query_types import ListContext

# In the service facade:
async def get_filtered_context(
    self,
    user_uid: UserUID,
    *,
    status_filter: str = GOAL_LIST_VIEW.default_group,
    sort_by: str = GOAL_LIST_VIEW.default_sort,
) -> Result[ListContext]:
    """The user's goals as the Goals list shows them, with stats over all of them."""

    async def fetch_all() -> Result[list[Goal]]:
        return await self.core.get_all_for_user(user_uid)

    return await build_filtered_context(
        fetch_all,
        _compute_goal_stats,
        GOAL_LIST_VIEW,          # the declaration the Goals page reads
        group=status_filter,
        sort_by=sort_by,
        compute_metadata=_compute_goal_metadata,
    )
```

**In a caller** (the daily-planning intelligence reads it — `core/services/user/intelligence/daily_planning.py`; the Activity list pages use the factory's `get_all` and select through the same `ListView`):
```python
result = await tasks_service.get_filtered_context(user_uid, status_filter=status_filter, sort_by=sort_by)
if result.is_error:
    return Result.fail(result)
ctx = result.value
tasks: list[Task] = ctx["entities"]   # annotate to narrow: entities is list[Any]
stats = ctx["stats"]                  # dict[str, int | float]
```

**Key Features:**
- **Service owns orchestration** (not route-level helpers)
- **`ListContext` TypedDict** with `entities`, `stats: dict[str, int | float]`, `metadata`
- **`ListContext` is a TypedDict** — `entities`/`stats` always present, `metadata` optional (`ctx.get("metadata", {})`); annotate `entities` to narrow it from `list[Any]`
- **Pure computation callables** passed to generic `build_filtered_context()`

See: `core/services/filtered_context.py`, `core/ports/query_types.py:ListContext`

---

### Pattern 5: A Hand-Written Page Route

**Use when:** A page outside the generated Activity routes fetches its own data

The shell renders at once inside the page chrome; its content fragment fetches, checks the
`Result` before touching `.value`, and answers under the placeholder's `id` either way — so a
failure lands where the content would have, and navigation still works:

```python
# adapters/inbound/exercises_ui.py
@rt("/exercises/get/content", methods=["GET"])
@ui_boundary_handler("Error loading exercise", fragment_id="exercise-detail-content")
async def exercise_detail_content_fragment(
    request: Request, uid: str, from_ps: str = ""
) -> FT | FtResponse:
    user_uid = require_authenticated_user(request)

    def render_refusal(message: str) -> FT:
        return Div(
            render_error_banner(message),
            ButtonLink("← Back to Library", href="/library", cls=ButtonT.ghost),
            id="exercise-detail-content",
        )

    result = await exercises_service.get_exercise_for_user(uid, user_uid)
    if result.is_error:
        return refuse(result.expect_error(), render_refusal, "Exercise")
    if not result.value:
        return refuse_not_found(render_refusal("Exercise not found"))
    return render_exercise_student_detail(result.value, from_ps=from_ps)
```

The shell (`GET /exercises/get?uid=`) is a `BasePage` holding
`content_loading_placeholder(f"/exercises/get/content?{urlencode(query)}", "exercise-detail-content")`.
`@ui_boundary_handler` catches what escapes the fragment and renders the same banner under the same
id. The shell reads nothing, so it carries no boundary: the only thing that could fail in it is
`BasePage` itself, which the failure would have to rebuild.

A page route that does read answers its crash in its own shell. Name the shell once and hand it to
the boundary as `page=` — the success path, a failed `Result` and an escaped exception all build
the page through it, so a sidebar page keeps its sidebar and the section stays lit:

```python
# adapters/inbound/activity_review_ui.py
def _queue_page(request: Request, content: FT) -> HtmlDocument:
    return activity_review_sidebar_page("queue", content, request, page_title="Review Queue")

@rt("/activity-review/queue")
@require_admin(get_user_service)
@ui_boundary_handler("Could not load the review queue", page=_queue_page)
async def activity_review_queue_page(request: Request, current_user: Any = None) -> FT:
    result = await orchestrator.get_pending_reviews(UserUID(current_user.uid))
    if result.is_error:
        return _queue_page(request, render_error_banner("Could not load the review queue", ...))
    ...
    return _queue_page(request, content)
```

`page=` and `fragment_id=` together are refused at decoration (a route is one or the other), as is
a `page=` handler that takes no `request`. Should the shell itself fail while rendering the crash,
the bare banner answers.

---

### Pattern 6: HTMX Fragment Route

**Use when:** Returning a fragment that HTMX swaps into a target

Return the error under the target's `id`, so it lands where the content would have — never a
full page inside a fragment:

```python
if result.is_error:
    return Div(render_inline_error("Could not load data"), id="content-section")
```

---

### Pattern 7: Form Binding

**Use when:** A POST takes a form

Bind the whole form to the domain's Pydantic request model with `parse_form_body` and answer the
form again under the failure's `display_message`, for htmx's swap — see Example 2. No signed-in
door answers a form's POST with a page. Field and cross-field
rules live on the model (`Field` constraints, validators), so every door that binds the model —
the form, the JSON API, the vault — enforces the same rule. There is no separate
`validate_*_form_data()` layer.

---

### Pattern 8: Error Banner Component

**Use when:** Rendering errors to users (all error cases)

**Two components for different contexts:**

| Component | Use case | Output |
|-----------|----------|--------|
| `render_error_banner()` | Full-page errors, dashboard failures | Alert box with icon, optional technical details |
| `render_inline_error()` | HTMX fragments, form fields, compact spaces | Small `P` with `role="alert"` |

**Import:** `from ui.patterns.error_banner import render_error_banner, render_inline_error`

**Usage:**
```python
# Full-page error (main route)
if result.is_error:
    return BasePage(
        render_error_banner(result.expect_error().display_message),
        title="Error",
        request=request,
    )

# HTMX fragment error (compact, accessible)
if result.is_error:
    return render_inline_error("Could not load data")

# HTMX fragment with target ID preservation
if result.is_error:
    return Div(render_inline_error("Report not found"), id="content-section")

# With severity levels (full banner only)
render_error_banner("Some data may be incomplete", severity="warning")
```

**Choosing between them:**
- **`render_error_banner()`** — full Alert component, use for page-level errors where space is available
- **`render_inline_error()`** — compact `P` element with WCAG attributes, use for HTMX fragment returns, form field errors, and anywhere a full alert would be visually heavy

**Styling:**
- `render_error_banner()`: SKUEL `Alert` from `ui.components` (red background, error icon), severity variants via `AlertT`
- `render_inline_error()`: `text-error text-sm` with `role="alert"`
- The role is set automatically by `Alert` in render_error_banner — `role="alert"` for `error` / `warning`, `role="status"` for `info` (do NOT pass `role` as a kwarg — causes duplicate kwarg TypeError, and never add `aria-live` beside it)

---

### Pattern 9: Dashboard Partial Failure Banners

**Use when:** A dashboard page makes multiple independent service calls and some may fail while others succeed.

**Key Insight:** Dashboards aggregate data from multiple services. A failure in one section should not blank the entire page. Return `tuple[data, bool]` from helpers where the bool indicates an error, then conditionally render warning banners per section.

**Helper pattern:**
```python
async def _get_user_stats(services) -> tuple[dict, bool]:
    """Returns (stats_dict, had_error)."""
    stats = {"total": 0, "admins": 0, ...}
    result = await services.user.list_users(...)
    if result.is_error:
        return stats, True
    # ... populate stats ...
    return stats, False
```

**Consumer pattern:**
```python
user_stats, stats_error = await _get_user_stats(services)

# Conditional banner per section
Card(
    H2("User Statistics"),
    render_error_banner("User statistics unavailable", severity="warning")
    if stats_error
    else AdminUIComponents.render_user_stats(user_stats),
)
```

**Applied to:**
- Admin dashboard: system status, user stats, detail stats, KU metrics, user progress (each independent)
- Teaching dashboard: dashboard stats banner above zero-state dashboard
- Independent partial results: N independent calls with a `partial_errors` list (see Pattern 10)

---

### Pattern 10: Independent Partial Results (Intelligence)

**Use when:** Multiple async calls are independent and expensive — a single failure should not block the rest.

**Key Insight:** Instead of a cascading fail-on-first-error chain, call each method independently, collect partial errors, and let the UI render whatever succeeded.

```python
daily_plan = alignment = synergies = path_steps = None
partial_errors: list[str] = []

plan_result = await intelligence.get_ready_to_work_on_today()
if plan_result.is_error:
    partial_errors.append("Daily plan unavailable")
else:
    daily_plan = plan_result.value

# ... same for alignment, synergies, path_steps ...

if all(v is None for v in [daily_plan, alignment, synergies, path_steps]):
    return Result.fail(Errors.system("All intelligence calls failed"))

return Result.ok({
    "daily_plan": daily_plan, "alignment": alignment,
    "synergies": synergies, "path_steps": path_steps,
    "partial_errors": partial_errors,
})
```

**Consumer renders only successful sections:**
```python
partial_errors = intel_data.get("partial_errors", [])
sections = [_chart_visualizations_section()]

if partial_errors:
    sections.append(render_error_banner(
        "Some intelligence features are temporarily unavailable",
        severity="warning",
    ))

if intel_data.get("alignment") is not None:
    sections.append(_alignment_breakdown(intel_data["alignment"]))
# ... conditionally append each section ...
```

**Applied to:** no live endpoint composes several intelligence calls into one fragment today; the pattern is the reference for the next multi-call fragment

---

## Real-World Examples

### Example 1: Tasks List (Generated Routes)
**Files:** `/adapters/inbound/tasks_ui.py`, `/adapters/inbound/activity_ui_factory.py`

```python
# adapters/inbound/tasks_ui.py — the domain supplies data, filters and components
config = ActivityUIConfig(
    entity_type=EntityType.TASK,  # every name: /tasks, "Tasks", the link label, the filter bar
    get_all=tasks_service.get_user_tasks,
    get_owned=tasks_service.verify_ownership,
    backend=connection_fetch_backend,
    list_view=TASK_LIST_VIEW,
    page_facets=("priority",),
    list_component=TaskList,
    stats_component=TaskStatsBar,
    detail_component=TaskDetailView,
)
create_activity_ui_routes(rt, config)
```

The factory's content fragment checks the fetch's `Result`, renders a banner under
`id="tasks-content"` on failure, and otherwise returns the filter bar, the filtered list and the
stats bar (computed over the unfiltered set).

**Pattern:** Declared params, pure helpers, one generated error branch

---

### Example 2: Form Validation (the Activity create forms)
**File:** `/adapters/inbound/activity_ui_factory.py` (`create_activity_form_routes`, `create_submit`)

Bespoke `validate_*_form_data()` functions are gone. Form validation is
`parse_form_body(request, PydanticRequestModel)` — field rules live on the
Pydantic request model (`core/models/choice/choice_request.py`). htmx sends the
form (`hx-post` to its own `action`, `hx-target` the form's block), and the
handler answers the block again under an error banner on failure:

```python
from fasthtml.common import FtResponse, Redirect

from adapters.inbound.form_helpers import parse_form_body, posted_form_values
from adapters.inbound.route_factories import refuse_unavailable
from ui.patterns.activity_form_helper import FormFill, render_activity_form_block

async def create_submit(request: Request) -> FtResponse | Redirect:
    user_uid = require_authenticated_user(request)

    async def refused(error: ErrorContext) -> FtResponse | Redirect:
        if not request.headers.get("HX-Request"):
            return Redirect(f"/{domain}/create")  # scripting off: a 303, never a page
        # the form again, holding what was posted
        values = await posted_form_values(request, forms.create_request)
        fill = FormFill(values=values, picked=await _picked(values, user_uid))
        block = render_activity_form_block(forms.create_form(fill), error.display_message)
        return refuse_unavailable(block, error)  # the refusal's status + X-SKUEL-Refusal

    parsed = await parse_form_body(request, forms.create_request)
    if parsed.is_error:
        return await refused(parsed.expect_error())
    created = await forms.create(parsed.value, user_uid)
    if created.is_error:
        return await refused(created.expect_error())
    return Redirect(f"/{domain}/detail?uid={created.value.uid}")
```

`Redirect` is FastHTML's: the `HX-Redirect` header to an htmx request, a 303 to
any other. The answer to a POST is never a whole page: a browser keeps a form
POST's answer in the tab's history and can show it, or send the POST again,
under whoever signs in next (`/docs/patterns/API_VALIDATION_PATTERNS.md` § When
to Use Each Pattern). The same shape serves the life-path vision and
designation forms and the period report's.

**Pattern:** Pydantic request model owns the field rules; the route owns the error rendering; a refused form keeps what was typed and is swapped in where it was

---

## Common Mistakes & Anti-Patterns

### Mistake 1: Silent Failure (Returning Empty List)

**Why it's wrong:**
```python
# ❌ DON'T DO THIS
async def get_all_tasks(user_uid):
    try:
        result = await tasks_service.get_user_tasks(user_uid)
        return result.value if not result.is_error else []  # Silent failure
    except Exception:
        return []  # User sees empty list, no debugging info
```

**Problems:**
- User sees empty list (thinks they have no tasks)
- No error message (confusing UX)
- No logging (impossible to debug)
- Silent failure (errors hidden)

**Correct approach:**
```python
# ✅ DO THIS — the service already returns a Result; the route shows its failure
result = await tasks_service.get_user_tasks(user_uid)
if result.is_error:
    return Div(render_error_banner(result.expect_error().display_message), id="tasks-content")
tasks = result.value
```

No wrapper helper and no broad `try`: the service turned its failures into the `Result`, and
SKUEL017 rejects an unannotated `except Exception`.

---

### Mistake 2: Accessing .value Without Error Check

**Why it's wrong:**
```python
# ❌ DON'T DO THIS
result = await tasks_service.get_user_tasks(user_uid)
tasks = result.value  # None on failure — the page renders "no tasks" or crashes later
return TaskList(tasks)
```

**Problems:**
- Crashes on error (AttributeError or similar)
- No user-visible error message
- Poor UX (white screen of death)

**Correct approach:**
```python
# ✅ DO THIS
result = await tasks_service.get_user_tasks(user_uid)

# CHECK FIRST
if result.is_error:
    return Div(render_error_banner(result.expect_error().display_message), id="tasks-content")

# Extract .value only after error check
return TaskList(result.value)
```

---

### Mistake 3: Mixed I/O and Computation (God Helper)

**Why it's wrong:**
```python
# ❌ DON'T DO THIS
async def get_filtered_tasks(...) -> Result[tuple[list, dict]]:
    """90-line god helper doing 5 things."""
    # 1. Fetch (I/O) - 10 lines
    tasks_result = await get_all_tasks(user_uid)

    # 2. Calculate stats (computation) - 15 lines
    stats = {"total": len(tasks), "completed": ...}

    # 3. Filter by project (computation) - 10 lines
    if project:
        tasks = [t for t in tasks if t.project == project]

    # 4. Filter by status (computation) - 15 lines
    if status == "active":
        tasks = [t for t in tasks if ...]

    # 5. Sort (computation + complex logic) - 30 lines
    if sort_by == "due_date":
        tasks = sorted(tasks, key=get_due_date_key)
    # ... more sorting options

    return Result.ok((tasks, stats))
```

**Problems:**
- Cannot unit test computation without async mocks
- 90 lines doing 5 distinct things
- Hard to modify one aspect without affecting others
- Single Responsibility Principle violated

**Correct approach — split the I/O from the computation:**
```python
# ✅ DO THIS — the service fetches; pure functions select, sort and count
result = await tasks_service.get_user_tasks(user_uid)        # I/O, Result[list[Task]]
if result.is_error:
    return Div(render_error_banner(result.expect_error().display_message), id="tasks-content")
all_tasks = result.value
filtered = TASK_LIST_VIEW.select(                                             # pure
    all_tasks, group=status_filter, sort_by=sort_by, facets={"priority": priority_filter}
)
stats = compute_task_stats(all_tasks)                                         # pure
```

For the Activity lists this split is already the factory's (`get_all` + `list_view` + the stats
bar); a service that needs all three in one call uses `build_filtered_context()`
(`core/services/filtered_context.py`, Pattern 4).

---

### Mistake 4: Validating Beside the Request Model

**Why it's wrong:**
```python
# ❌ DON'T DO THIS — a bespoke validator the other doors never run
def validate_task_form_data(form_data: dict) -> Result[None]:
    if not form_data.get("title"):
        return Errors.validation("Task title is required")
    ...
```

**Problems:**
- The JSON API and the vault bind the same request model and never see this rule
- Two statements of one rule drift apart
- The form route grows a validation layer the model already has

**Correct approach:**
```python
# ✅ DO THIS — the rule lives on the model; the route renders the failure
parsed = await parse_form_body(request, TaskCreateRequest)
if parsed.is_error:
    fill = FormFill(values=await posted_form_values(request, TaskCreateRequest))
    content = Div(
        PageHeader("New Task"),
        render_error_banner(parsed.expect_error().display_message),
        TaskCreateForm(fill),
        cls="space-y-6",
    )
    return render_activity_sidebar_page(content, active="tasks", request=request)
```

A rule the user must be able to read goes on the model as a `Field` constraint or a validator,
with a message written for the user.

---

### Mistake 5: Inconsistent Error Messages

**Why it's wrong:**
```python
# ❌ DON'T DO THIS
if result.is_error:
    return Div("Error!", cls="text-red-500")  # Inconsistent styling

if other_result.is_error:
    return P(f"Failed: {other_result.error}")  # Different structure

if third_result.is_error:
    return render_error_banner(third_result.expect_error().display_message)  # Only this one is correct
```

**Problems:**
- Inconsistent UX (different styles for same concept)
- Some errors miss styling (just plain text)
- Hard to find all error rendering code

**Correct approach:**
```python
# ✅ DO THIS - Always use render_error_banner, with the error's safe message
if result.is_error:
    return render_error_banner(result.expect_error().display_message)

if other_result.is_error:
    return render_error_banner("Failed to process your request")
```

**Consistency:** All errors use same component (alert, emoji, styling)

---

### Mistake 6: Forgetting to Log Errors

**Why it's wrong:**
```python
# ❌ DON'T DO THIS
result = await tasks_service.get_user_tasks(user_uid)
if result.is_error:
    return render_error_banner("Failed to load tasks")  # nothing in the logs says why
```

**Problems:**
- No debugging info (can't trace failures)
- No context (which user? what operation?)
- Silent errors (only user sees message)

**Correct approach:**
```python
# ✅ DO THIS — log the error with its context, then render the safe message
result = await tasks_service.get_user_tasks(user_uid)
if result.is_error:
    error = result.expect_error()
    logger.warning(
        "Failed to load tasks",
        extra={"user_uid": user_uid, "error_code": error.code, "error": error.message},
    )
    return render_error_banner(error.display_message)
```
