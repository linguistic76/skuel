---
title: API Validation Patterns
updated: '2026-12-29'
category: patterns
related_skills:
- pydantic
- skuel-ui
related_docs:
- /docs/architecture/MODEL_ARCHITECTURE.md
- /docs/patterns/ROUTE_FACTORIES.md
- /docs/patterns/ERROR_HANDLING.md
---

# API Validation Patterns

*Created: 2026-01-24 | Updated: 2026-03-23*

## Quick Start

**Skills:** [@pydantic](../../.claude/skills/pydantic/SKILL.md), [@skuel-ui](../../.claude/skills/skuel-ui/SKILL.md)

For hands-on implementation:
1. Invoke `@pydantic` for request model validation patterns
2. Invoke `@skuel-ui` for form handling and error display
3. See [QUICK_REFERENCE.md](../../.claude/skills/pydantic/QUICK_REFERENCE.md) for validation examples
4. Continue below for complete validation strategy

**Related ADRs:** [ADR-092](../decisions/ADR-092-one-model-one-reader.md) - Pydantic at the edge, a frozen model at the core

---

## Core Principle

> "Validate at boundaries, fail fast with clear errors"

SKUEL validates all external input at API boundaries to prevent 500 errors from malformed data. Use appropriate validation strategies based on input type:

- **Query Parameters (GET):** Helper functions with `Result[T]`
- **Request Bodies (POST):** Pydantic request models, read inside the handler by `parse_body` / `parse_json_body` / `parse_form_body`

## Two-Tier Validation Strategy

### Query Parameters: Helper Functions

**Use Case:** Simple string inputs from URL query params — and any scalar a handler
parameter carries (a form field, a JSON body's key), which reads the same way.

**The one rule, for every number, flag and date a route reads from the query string or a bound body field:**

- **Missing or blank** → the parameter's default (or "required", a 400, when it has none).
- **Present but malformed** → **400** (`ErrorCategory.VALIDATION`). Never a silent default.
- **Outside its domain bounds** (`min_val` / `max_val` — a month 13, a confidence 1.5,
  a `limit` of 0) → **400**: the value names nothing.
- **Above its cap** (`cap` — a `limit`, a look-back window, a traversal depth past what
  the server will do) → **the cap**. The cap is server policy, not an input error.

**Pattern:** the readers in `route_helpers.py` — `parse_int_param_strict`,
`parse_float_param_strict`, `parse_bool_param_strict`, `parse_date_param_strict`,
`parse_enum_param_strict` (a `StrEnum` member by its value: blank is `None`, any other
word a 400 naming the values that read), `parse_pagination_params` — each return a `Result`, so a route composes them with
`@boundary_handler()` by returning the failure onward. No reader answers a default for
a malformed value. A form the learner types into answers with its banner (200) instead
of a status — `/search/results` (`SearchRequest.from_form_params`, which also drops an
unrecognised enum facet) and the analytics page's custom date range; see § When to Use
Each Pattern.

**Query param helpers live in** `adapters/inbound/route_factories/route_helpers.py` (re-exported from `adapters.inbound.route_factories`). **Body parsing helpers** (`parse_body`, `parse_json_body`, `parse_form_body`) live in `adapters/inbound/form_helpers.py`.

**Example:**
```python
from adapters.inbound.route_factories import parse_bool_param_strict

@rt("/api/context/dashboard")
@boundary_handler()
async def get_context_dashboard_route(request: Request) -> Result[ContextDashboard]:
    user_uid = require_authenticated_user(request)
    params = dict(request.query_params)

    # Missing → True; "maybe" → 400
    include_predictions = parse_bool_param_strict(
        params.get("include_predictions"), "include_predictions", default=True
    )
    if include_predictions.is_error:
        return Result.fail(include_predictions)

    # Enum validation (domain-specific)
    time_window_result = validate_time_window(params.get("time_window", "7d"))
    if time_window_result.is_error:
        return Result.fail(time_window_result)  # 400 with clear error

    return await context_service.get_context_dashboard(
        user_uid=user_uid,
        include_predictions=include_predictions.value,
        time_window=time_window_result.value,
    )
```

**An HTML route** (a page or an HTMX fragment) cannot return the `Result`: it answers
`refuse_malformed(error)` — a bare plain-text 400 with no `X-SKUEL-Refusal` header, so
HTMX leaves its target as it was. The page minted the value (a Load-more sentinel's
`offset`, a tree row's `parent_depth`, a modal's `date`, a `<select>`'s option), so only a
crafted or stale request carries one that does not read — the same answer
`/today/{date_str}/habits` gives a date it cannot read. One route can hold both kinds:
`/ui/analytics/view` refuses its domain and period pickers' words with this 400, and
answers the custom range's typed dates with the form's banner (200); its sibling
`/ui/analytics/download` reads the same query through the same function and answers this
400 for the range too, because the result card mints its link. The search page holds both
too: `GET /search` refuses a Type outside its Type list or a Progress word outside its two
in its address with this 400 (`read_page_address` — SKUEL's links and the address the page
writes back carry neither), while `/search/results`, the form the learner types into,
treats an unknown facet word as no filter.

### Request bodies: one door, two encodings — `parse_body(request, Model)`

A write door is reached by two caller kinds: an API client posts JSON, and an HTMX
form or button posts a browser encoding — htmx url-encodes every body (multipart for a
`Form`, whose FastHTML default enctype is `multipart/form-data`), whatever an
`hx-headers` Content-Type claims. `parse_body` reads the body by its **Content-Type**,
the rule FastHTML itself applies during parameter extraction: a form media type
(`application/x-www-form-urlencoded`, `multipart/form-data`) goes through
`parse_form_body` — a blank control read as its field's default or `None` (§ Form Data
Bodies), a `list[T]` field gathered from every value
its key was posted with (a checkbox group repeats the key), each split from its textarea
string into lines — and anything else through `parse_json_body`; a body with no bytes at all,
whatever type it declares, is the empty field set `{}`, which the schema accepts or
refuses (an optional body stays optional for a client whose default type is JSON).
Both readers end in the same Pydantic validation, so the form's fields and the JSON
client's reach one model and one 400.

`parse_body` is the reader at every door both kinds reach — the CRUD factory's
`/create` and `/update?uid=`, the admin account actions, the two context integrations
(`/api/context/goal/tasks`, `/api/context/habit/complete`). A JSON-only API route may keep
`parse_json_body`; a form-only UI route `parse_form_body`.

### Read the body inside the handler — never `body: Model` in the signature

A route that binds its body to a request model reads it through one of the three readers,
inside the handler, where a rejected field is a `Result` the handler returns — **400**
through `@boundary_handler`.
Declaring the model as a handler parameter (`body: SomeRequest`) instead hands the body
to FastHTML's parameter extraction, which runs **before** the handler and its
`@boundary_handler` wrapper, and coerces each field by calling its annotation before
Pydantic sees it. A `Literal` field raises on any value sent; an enum / `int` / `bool` /
`date` / `dict` field raises on a bad one; a Pydantic constraint failure escapes the same
way. None of those reaches a route-level guard, so each answers **500**.

Some failures happen in parameter extraction whatever the route does, because FastHTML
pre-parses the body there and refuses one it cannot read with its own
`HTTPException(400)`: a malformed JSON body, a JSON array or scalar (it must be an
object), a multipart body with no boundary or one the parser cannot frame, and a
required handler parameter that is absent. Starlette's form reader raises the same 400
when a handler reads such a body later. Both render as plain text, and
`@boundary_handler` re-raises every `HTTPException` (the auth guards' 401/403 depend on
it), so `install_malformed_body_guard`, wired once in bootstrap's `_create_web_app`,
answers each in the `Errors.validation` **400** shape, carrying the framework's detail as
its message. It is registered for status 400 alone and converts only a request that sent
a body FastHTML parses (`application/json`, url-encoded, multipart); a page load missing a
query parameter keeps the plain-text 400. FastHTML matches `application/json` exactly, so
`application/json; charset=utf-8` skips the pre-parse and the route's own reader refuses
it in the same shape.

### Who answers first: a body FastHTML cannot parse, before any door check

FastHTML parses the body before every Beforeware and before the handler (`_wrap_call`
reads it for each), so the parse comes before anything a door checks. A body it cannot
parse (unparseable JSON, a JSON array or scalar, a multipart body it cannot frame) is
refused **400** by `malformed_body_handler` before CSRF and before authentication: an
anonymous caller with no CSRF token who posts `{bad` gets the 400, not 403 or 401. The
400 carries only the framework's detail (`Invalid JSON body`), nothing about the schema.
No line order inside a handler, and no Beforeware, can authenticate first.

Once the body parses, the CRUD factory's `/create` and `/update` doors answer in this order:

| Step | Check | Refusal |
|------|-------|---------|
| 1 | FastHTML's parse (`application/json` exactly, or a form encoding) | 400 `Invalid JSON body` / `JSON body must be an object` / `Invalid form-data: …` |
| 2 | `@csrf_protected` | 403 `CSRF_INVALID` |
| 3 | The role gate where one is set, then `require_authenticated_user` | 401, or 403 for the role |
| 4 | `parse_body` against the schema | 400 naming the field |

A Content-Type that FastHTML does not match exactly (`application/json; charset=utf-8`)
skips step 1, so the same bad body reaches step 4 and is refused there, after CSRF and
authentication. `tests/unit/adapters/test_body_rejection_is_400.py` holds all three orders.

### JSON Bodies: Pydantic Request Models

**Use Case:** Complex structured data from POST request bodies

**Pattern:** Pydantic `BaseModel` classes with field validation

**File Pattern:** `core/models/{domain}/{domain}_request.py` (where {domain} is tasks, goals, habits, etc.)

**Example:**
```python
# core/models/task/task_request.py (abridged — the file carries every field)

from pydantic import Field

from core.models.request_base import UpdateRequestBase

class TaskUpdateRequest(UpdateRequestBase):
    """Request model for updating a task — read by the CRUD factory's `/api/tasks/update?uid=` route."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    actual_minutes: int | None = Field(default=None, ge=0, description="Actual time spent")
    goal_progress_contribution: float | None = Field(default=None, ge=0.0, le=1.0)
```

**A nested sub-model, not a `dict[str, Any]`.** When a body carries a bag of
documented keys, that bag is not genuinely heterogeneous — it is a type nobody
wrote down. Type it as a sub-model so its constraints sit at the boundary and the
service takes explicit params instead of `.get()`-ing keys Pydantic just proved
exist (see [ANY_USAGE_POLICY.md](ANY_USAGE_POLICY.md)).

**Usage in Routes:**
```python
from adapters.inbound.form_helpers import parse_form_body

@rt("/api/teaching/review/{uid}/revision", methods=["POST"])
@csrf_protected
@require_role(UserRole.TEACHER, get_user_service)
async def request_revision(request: Request, uid: str, current_user: Any = None) -> FT:
    parsed = await parse_form_body(request, RequestRevisionRequest)
    if parsed.is_error:
        return Div(P(parsed.expect_error().display_message, cls="text-sm text-error"))
    req = parsed.value

    # The service reads the exercise from the gated detail, never from the form.
    result = await teacher_review_service.request_revision(
        submission_uid=uid, teacher_uid=current_user.uid, notes=req.instructions, ...
    )
```

**Ownership-verified POSTs** verify the owner uid wherever it travels. When it is a model field (`TrackHabitRequest.habit_uid`): `parse_json_body`, then `verify_entity_ownership(habits_service, req.habit_uid, user_uid, "habit")` (`adapters/inbound/habits_api.py`, `POST /api/habits/track`). When it is in the query string (`POST /api/principles/link?uid=`): verify first, then parse — that model's `target_uid` is the link *target*, admitted by the service that writes the edge (exists, right kind, the caller's own or shared content). The JSON readers read the body's bytes (`read_json_body` in `form_helpers.py`): FastHTML merges the query string into the JSON body it parses and caches, so `await request.json()` hands back `?uid=` in place of the body's `uid`. No route calls it (`tests/unit/adapters/test_request_input_census.py`); a JSON body read by hand is `await read_json_body(request)`.

**Benefits:**
- ✅ Automatic structure + type validation via Pydantic
- ✅ Type-safe field access (`req.field` vs `body["field"]`)
- ✅ MyPy catches errors at dev time
- ✅ Self-documenting (model shows expected structure)
- ✅ Clear validation errors with field-level details
- ✅ Consistent error handling via `Result.fail()`
- ✅ No boilerplate — `parse_json_body()` handles JSON parsing + ValidationError → Result conversion

---

### HTML Form Parameters: Model-Level `from_form_params()` Classmethod

**Use Case:** Complex search/filter forms with many checkbox, enum, and optional string parameters that need coercion from raw HTML strings to typed values.

**Pattern:** A `@classmethod` on the Pydantic model that encapsulates all form-specific normalization (empty string → None, checkbox string → bool, string → enum). The regular constructor stays clean for API/JSON use.

**Example:**
```python
class SearchRequest(BaseModel):
    status: EntityStatus | None = None
    ready_to_learn: bool = False
    # ... 25+ fields

    @classmethod
    def from_form_params(cls, *, status: str | None = None, ready_to_learn: str | None = None, ...) -> "SearchRequest":
        """Build from raw HTML form strings."""
        def _none_if_empty(v: str | None) -> str | None:
            return None if not v or v.strip() == "" else v

        def _checkbox_to_bool(v: str | None) -> bool:
            return v == "true" if v else False

        status = _none_if_empty(status)
        return cls(
            status=EntityStatus(status) if status else None,
            ready_to_learn=_checkbox_to_bool(ready_to_learn),
            ...
        )
```

**Usage in Routes:**
```python
@rt("/search/results")
async def search_results(request: Request, query: str = "", status: str | None = None, ...):
    user_uid = require_authenticated_user(request)
    search_request = SearchRequest.from_form_params(query=query, user_uid=user_uid, status=status, ...)
    result = await search_router.faceted_search(search_request, user_uid)
```

**Benefits:**
- ✅ Route handler stays thin — no inline normalization logic
- ✅ Model owns its own coercion rules (single source of truth)
- ✅ Regular constructor unaffected (JSON/API callers use it directly)
- ✅ Testable independently of HTTP layer

**Real-world usage:** `SearchRequest.from_form_params()` in `core/models/search_request.py` — handles 25+ form parameters for the search page.

---

### Form Data Bodies: `parse_form_body()` Helper

**Use Case:** POST form data (not JSON) that should be validated as a structured Pydantic model. Replaces manual `(body.get("field") or "").strip()` + enum try/except + required-field checks.

**Helper:** `parse_form_body()` from `adapters/inbound/form_helpers.py` — converts form fields to a dict (stripping strings), then validates via Pydantic.

**A blank control** (a select left at its blank `-- Select --` option, an empty number
box) is the field's default when the field has a default and its type does not take
`None`, as the one rule for request values reads a blank. The reader puts the default in
the body as if it had been chosen, so a field validator that reads another field refuses
a default that does not fit (a weekly habit targets one day, not the default seven).
Every other blank
is `None` (a `list[T]` field's is an empty list): a required field left blank is refused,
and a field whose type takes `None` gets `None`. On an edit form that is the explicit
clear; on a create form it is `None` even where the default is something else
(`GoalCreateRequest.start_date`, which a JSON body that omits it gets as today). The rule
is `parse_form_body`'s own (`_blank_is_default_names` in `adapters/inbound/form_helpers.py`).
A JSON body is not read this way: `null` is `null`.

**Example Request Model:**
```python
# core/models/teaching/teaching_request.py
class RequestRevisionRequest(BaseModel):
    instructions: str = Field(..., min_length=1, description="Revision instructions")
    revision_rationale: str | None = Field(default=None, description="Why this revision")
    fp_count: int = Field(default=0, ge=0, le=20, description="Number of feedback points")
```

**Usage in Routes:**
```python
from adapters.inbound.form_helpers import parse_form_body

@rt("/api/teaching/review/{uid}/revision", methods=["POST"])
@boundary_handler()
async def request_revision(request: Request, uid: str) -> Result[Any]:
    parsed = await parse_form_body(request, RequestRevisionRequest)
    if parsed.is_error:
        return Result.fail(parsed)
    req = parsed.value

    return await service.request_revision(report_uid=uid, notes=req.instructions)
```

**Benefits:**
- ✅ Replaces 20-30 lines of imperative form parsing with 3 lines
- ✅ Required fields, enum coercion, cross-field validation all in the model
- ✅ A blank control is its field's default or `None`, by the rule above
- ✅ Same Result[T] error flow as `parse_json_body()`

**When to use `parse_form_body()` vs `safe_form_string()`:**
- `parse_form_body()` — structured form data with multiple fields, validation rules, enum parsing
- `safe_form_string()` — individual field extraction in UI routes where Pydantic is overkill

**Real-world usage:** `teaching_api.py` — `RequestRevisionRequest` on the revision route.

---

### Required and Bounded Parameters

**Use Case:** A parameter the route cannot do without, or one with domain bounds.

**Helpers:** `parse_date_param_strict()` and `parse_int_param_strict()` with no `default`
make the parameter required — missing is a 400 ("… is required"). `min_val` / `max_val`
are inclusive domain bounds.

**Usage in Routes:**
```python
from adapters.inbound.route_factories import parse_date_param_strict, parse_int_param_strict

@rt("/api/analytics/quarterly-progress")
@boundary_handler()
async def get_quarterly(request: Request) -> Result[Any]:
    user_uid = require_authenticated_user(request)

    year_result = parse_int_param_strict(request.query_params.get("year"), "year", 2000, 2100)
    if year_result.is_error:
        return Result.fail(year_result)
    quarter_result = parse_int_param_strict(request.query_params.get("quarter"), "quarter", 1, 4)
    if quarter_result.is_error:
        return Result.fail(quarter_result)

    return await service.generate_quarterly_progress(user_uid, year_result.value, quarter_result.value)
```

**Real-world usage:** `analytics_summary_api.py` — 4 routes using `parse_date_param_strict()` and `parse_int_param_strict()` for date/period validation.

---

## Validation Error Responses

### Query Parameter Errors (400 Bad Request)

```python
# Helper function returns Result.fail()
return Result.fail(
    Errors.validation(
        message="time_window must be one of: ['7d', '30d', '90d']",
        field="time_window",
        value="invalid",
    )
)
```

**HTTP Response (client-safe — internal details stripped):**
```json
{
  "category": "validation",
  "code": "VALIDATION_FIELD_TIME_WINDOW",
  "message": "time_window must be one of: ['7d', '30d', '90d']",
  "severity": "low",
  "timestamp": "2026-01-15T10:30:00+00:00"
}
```

---

### Body Errors on an API Route (400 Bad Request)

This is the shape a route gets when it returns the failed `Result` onward — an
API route under `@boundary_handler`, or either of the two JSON bindings above.
A rejected body is malformed input, not a rule violation, so it carries the same
status and the same client-safe envelope as a rejected query parameter: **400**.
422 is reserved for `ErrorCategory.BUSINESS`, a well-formed request that breaks
a domain rule.

A form page's door that unwraps the failure instead answers the form again, a
fragment under its banner and no envelope at all, at the same **400** — see the
form-body row in [When to Use Each Pattern](#when-to-use-each-pattern) below.
The answer's shape is the consumer's, not the helper's.

Pydantic composes its per-field detail into the single `message` string; the
envelope keys are whatever `ErrorContext.to_client_dict()` emits, never
Pydantic's own `detail` array.

**Request:** `title` is abbreviated below — the placeholder stands for that
many literal `x` characters, one over `max_length`. Both blocks come from the
same run.

```json
{
  "title": "<201 x's>",
  "actual_minutes": -1
}
```

**HTTP Response (400):**
```json
{
  "category": "validation",
  "code": "VALIDATION_FIELD_BODY",
  "message": "2 validation errors for TaskUpdateRequest\ntitle\n  String should have at most 200 characters [type=string_too_long, input_value='xxxxxxxxxxxxxxxxxxxxxxxx...xxxxxxxxxxxxxxxxxxxxxxx', input_type=str]\n    For further information visit https://errors.pydantic.dev/2.14/v/string_too_long\nactual_minutes\n  Input should be greater than or equal to 0 [type=greater_than_equal, input_value=-1, input_type=int]\n    For further information visit https://errors.pydantic.dev/2.14/v/greater_than_equal",
  "severity": "low",
  "timestamp": "2026-01-15T10:30:00+00:00"
}
```

---

## Pydantic Request Model Patterns

### Basic Fields

```python
class MyRequest(BaseModel):
    # Required field
    title: str

    # Optional field with default
    description: str = ""

    # Optional field (None allowed)
    due_date: date | None = None

    # Field with validation
    priority: int = Field(ge=1, le=5, description="Priority 1-5")
```

### Enum Fields (Literal Types)

```python
from typing import Literal

QualityLiteral = Literal["poor", "fair", "good", "excellent"]

class QualityRatingRequest(BaseModel):
    quality: QualityLiteral = Field(
        default="good",
        description="Quality rating"
    )
```

**Benefits:**
- Type-safe at dev time (MyPy validates)
- Clear error messages ("Input should be 'poor', 'fair', 'good' or 'excellent'")
- No manual validation needed

A `Literal` or an enum field works on a model read through a reader
(`parse_body` / `parse_json_body` / `parse_form_body`) — the reader hands Pydantic the raw
value, and a bad one is a 400. It is one more reason never to declare the model as a
handler parameter (§ Read the body inside the handler).

**⚠️ HTML Form Gotcha:** a `<select>` left at a blank option (`value=""`) posts an empty
string. The form readers read it as the field's default or `None` (§ Form Data Bodies). A form read by hand does
not: `dict.get("field", "default")` uses the default only when the key is *missing*, so
the empty string passes through. Strip it with `safe_form_string()` and branch on the
empty result:

```python
from adapters.inbound.form_helpers import safe_form_string

mode_str = safe_form_string(form_data.get("mode", ""))  # "" when unselected
```

See `/docs/patterns/ERROR_HANDLING.md` → "Safe Enum Parsing for HTML Forms" for the full pattern.

### Complex Fields

```python
class GoalTaskGenerationRequest(BaseModel):
    # Any dict (flexible)
    context_preferences: dict[str, Any] = Field(
        default_factory=dict,
        description="Preferences for task generation"
    )

    # Structured dict (typed)
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="String metadata only"
    )

    # List of items
    tags: list[str] = Field(
        default_factory=list,
        description="Tags for categorization"
    )
```

### Field Validators

```python
from pydantic import field_validator

class TaskCreateRequest(BaseModel):
    title: str
    due_date: date | None = None

    @field_validator('title')
    @classmethod
    def title_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError('Title cannot be empty or whitespace')
        return v.strip()

    @field_validator('due_date')
    @classmethod
    def due_date_not_past(cls, v: date | None) -> date | None:
        if v and v < today_in(current_zone()):
            raise ValueError('Due date cannot be in the past')
        return v
```

### Cross-Field Validators

Use `@model_validator(mode="after")` when a rule spans multiple fields. The validator runs after all field validators succeed, so fields are already their final types.

```python
from pydantic import model_validator

class TaskCreateRequest(BaseModel):
    scheduled_date: date | None = None
    due_date: date | None = None

    @model_validator(mode="after")
    def validate_due_after_scheduled(self) -> "TaskCreateRequest":
        """Due date must not be before scheduled date."""
        if self.due_date and self.scheduled_date:
            if self.due_date < self.scheduled_date:
                raise ValueError("Due date cannot be before scheduled date")
        return self
```

A `mode="after"` failure is a model-level Pydantic error — `loc` is empty, not a
field name. From there it follows the same split as any other rejected body: an
API route that returns the failed `Result` onward answers 400 with the JSON
envelope, while a form page's door answers 400 with the form again under its
banner.

---

## When to Use Each Pattern

| Input Type | Pattern | HTTP Status | Use Case |
|------------|---------|------------|----------|
| **Query Params (GET)** | `parse_*_param_strict` with a `default` | 400 | Booleans, numbers, dates, pagination — missing is the default, malformed is refused |
| **Required Params (GET)** | `parse_*_param_strict` with no `default` | 400 | Required dates, bounded integers |
| **HTML Form Params (GET)** | `Model.from_form_params()` classmethod | 200 (banner) | Many checkbox/enum/optional string params needing coercion |
| **Bodies at a door both callers reach (POST)** | `parse_body(request, Model)` — JSON or form by Content-Type | 400 | CRUD factory create/update, admin account actions, the context integrations: API clients and HTMX forms |
| **JSON Bodies (POST)** | `parse_json_body(request, Model)` | 400 | JSON-only API routes |
| **Form Data Bodies (POST)** | `parse_form_body(request, Model)` | 400 | Form-only UI routes |
| **Path Params** | No shared helper — each route coerces or 404s | varies | Used on UI routes; query params preferred for new API routes |

**Why the path-params row says "varies".** Path params are used — the day
lens, the calendar, the journals periodics, `/explore/{uid}` and two `/api/`
routes among them — so this row is a preference, not an absence. There is no
shared validation helper behind them, and the routes genuinely disagree:
`/today/{date_str}` coerces an unparseable date to today and carries on, while
`POST /today/tasks/{uid}/defer` answers **404** for a uid the caller does not own.
One cell cannot describe both; read the route.

**What the form-body row's 400 carries.** `parse_form_body` returns a `Result`
and picks no status — the consumer does, and both consumers answer 400. An API
route that returns the failed `Result` through `@boundary_handler` answers the
JSON envelope above. A form page's door (the Activity domains' create/edit
routes, `create_activity_form_routes`) is sent by htmx and answers the form
again: `refuse_unavailable(block, error)`, the form's block under
`render_error_banner`, holding what was posted (`posted_form_values`), at the
refusal's status and marked `X-SKUEL-Refusal: rendered` so htmx swaps it in
where the block was. The learner is sent back to the field they got wrong, in
place.

**No signed-in door answers a form's POST with a page.** A browser keeps the
answer to a form POST in the tab's history: after a sign-out and another
account's sign-in on the same browser, Back can show that answer, or offer to
send the POST again under the new session. So a door a signed-in learner's form
posts to answers nothing a browser could keep:

| The POST | A write | A refusal |
|----------|---------|-----------|
| sent by htmx (the form's `hx-post`) | `Redirect(landing)`: the `HX-Redirect` header, no body | the fragment above, at the refusal's status |
| not sent by htmx (scripting off: the form's `method` and `action`) | `Redirect(landing)`: a 303, no body | a 303 with no body, back to the form's own page |

`Redirect` is FastHTML's own (`fasthtml.common`): it answers the header to an
htmx request and the 303 to any other, so a handler returns it once. The
handler reads `HX-Request` only to choose the refusal's answer. The form's page
starts the form again, without what was typed and without the reason: nothing
a learner typed is kept in the session, a cookie or an address. The doors: the
life-path vision and designation (`adapters/inbound/lifepath_ui.py`), the
period report (`POST /activity-reports/for`) and the six Activity domains'
create and edit. `tests/unit/adapters/test_route_handler_returns.py` refuses a
route registered for an unsafe method and not for GET that declares
`HtmlDocument` (the sign-in doors, which begin a session, are left out);
`tests/integration/routes/test_no_post_answers_a_document.py` sends both kinds
of POST at every door.

**The one page a form's POST can be answered with is the CSRF refusal.** A form
the browser itself sent (no htmx, no script) whose token is not the session's is
answered a 403 page, "This form was not sent" (`form_not_sent_answer`,
`adapters/inbound/status_pages.py`). It may be a page because it holds nothing
of the account: no name, no navigation, nothing that was typed. It has to be
one, because the check runs before the handler and does not know which page the
form was on, so there is nowhere to send the reader; the page says how to get
back to the form.

**Why the form-params row has no error status.** It is the one UI-route pattern
in the table. `from_form_params()` drops an unrecognised facet silently, and a
value it does reject raises a `ValidationError` — a `ValueError` subclass, which
is what lets `/search/results` catch it and answer with `render_search_error`, an
FT node FastHTML serves as **200**. No status is chosen anywhere on that path, so
a reader looking for a 4xx to branch on will not find one.

**SKUEL Preference:** Query parameters over path parameters for all routes. See [ROUTE_NAMING_CONVENTION.md](ROUTE_NAMING_CONVENTION.md).

---

## Where the Request Model Stops

A Pydantic request model is the edge: it validates what the client sent, and nothing stands
between it and the frozen model ([ADR-092](../decisions/ADR-092-one-model-one-reader.md) D4).

- **A create builds the frozen model from the validated request.** For the six Activity domains
  the route hands the request to the service's create door (`create_task(request, user_uid)`,
  named by the domain's `request_create_method`), which builds the model and writes the links
  only the request carries (a task's two knowledge lists, its principles and its prerequisites).
  A link the model carries in a field it never stores (`FieldStorage.CREATE_INPUT` or
  `EDGE_CARRIER`, such as a task's `contributes_to_goal_uids`) is written by the create path
  every door shares.
- **An update turns the request into a patch at the route.** An Activity domain's
  `*UpdateRequest` becomes its typed intent (`to_intent()`, ADR-066), which the service takes; a
  request with no intent (groups, form templates) becomes a `RawChanges` patch of the fields it
  sets.

```
create: API request → Pydantic model → service create door → frozen model
update: API request → Pydantic model → *UpdateIntent or RawChanges → service
```

**Flow Example:**
```python
# The edge — validates structure and constraints
class TaskUpdateRequest(UpdateRequestBase):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    actual_minutes: int | None = Field(default=None, ge=0)

    def to_intent(self) -> TaskUpdateIntent: ...  # the typed patch the service takes

# Route reads the body → constructs model → hands the service a typed intent
# (the CRUD factory's /update door does the same through update_for_user, which checks ownership)
@rt("/api/tasks/update", methods=["POST"])
async def update_task(request: Request, uid: str) -> Result[Task]:
    result = await parse_body(request, TaskUpdateRequest)
    if result.is_error:
        return Result.fail(result)
    return await tasks_service.update_task(uid, result.value.to_intent())

# Service layer takes the intent — the update's Pydantic model stops at the route
async def update_task(self, task_uid: str, intent: TaskUpdateIntent) -> Result[Task]:
    # Business logic — returns the frozen domain model
    ...
```

See [MODEL_ARCHITECTURE.md](../architecture/MODEL_ARCHITECTURE.md) for the frozen models a request
becomes.

---

## File Organization

### Request Models Location

```
core/models/{domain}/
├── {domain}.py                 # The frozen domain model
├── {domain}_request.py         # Pydantic request models
└── {domain}_update_intent.py   # The typed update patch (the six Activity Domains)
```

**Example (context-aware models dissolved into domain request files):**
```
core/models/task/task_request.py      # TaskCreateRequest, TaskUpdateRequest
core/models/goal/goal_request.py      # ContextualGoalTaskGenerationRequest
core/models/habit/habit_request.py    # ContextualHabitCompletionRequest
core/models/auth/auth_request.py      # RegistrationRequest, LoginRequest, ResetPasswordRequest
```

**Standalone request files** (domains without a directory):
```
core/models/lifepath_request.py       # CaptureVisionRequest, DesignateLifePathRequest
core/models/insight_request.py        # BulkInsightUidsRequest, SnoozeInsightRequest
core/models/user_pins_request.py      # PinEntityRequest, ReorderPinsRequest
core/models/entity_requests.py        # SmartDismissRequest, progress report, hierarchy and link models
```

**Two domains differ.** Curriculum has no create or update request: it is authored in the
content vault ([ADR-091](../decisions/ADR-091-one-door-for-curriculum.md)), and
`core/models/pathways/pathways_request.py` holds only the learner's filter and progress
requests. The invoice's requests (`InvoiceCreateRequest`, `InvoiceUpdateRequest`,
`LineItemInput`) sit beside its model in `core/models/finance/invoice.py`; bookkeeping is a
Firefly III sidecar (ADR-052).

**Note:** Auth request models validate HTML form data (not JSON bodies), but follow the same Pydantic pattern. Form data is extracted with `safe_form_string()` then passed to the model constructor — passwords and reset tokens are wrapped in `pydantic.SecretStr` on the way in, so the model's `repr` and `model_dump()` cannot disclose them. See `/docs/patterns/AUTH_PATTERNS.md` § Secret-bearing fields are unprintable.

### Route Files

```
adapters/inbound/
├── {domain}_routes.py     # Route registration
├── {domain}_api.py        # API routes (uses request models)
└── {domain}_ui.py         # UI routes
```

---

## Common Patterns

### Integer Query Parameters

**Use Case:** Pagination (`limit`, `offset`), time windows (`days`, `days_back`), depth controls

**Pattern:** `parse_int_param_strict(value, field, min_val=None, max_val=None, *, default, cap=None)`

```python
from adapters.inbound.route_factories import parse_int_param_strict

params = request.query_params
limit = parse_int_param_strict(params.get("limit"), "limit", 1, default=50, cap=500)
if limit.is_error:
    return Result.fail(limit)
month = parse_int_param_strict(params.get("month"), "month", 1, 12, default=None)
if month.is_error:
    return Result.fail(month)
```

**Behavior:**
- Missing key, empty or blank string → `default` (`None` is a legal default: "not asked")
- No `default` given → missing is a 400 ("… is required")
- Non-integer (`"abc"`, `"3.14"`), or a boolean → 400
- Below `min_val` or above `max_val` → 400
- Above `cap` → `cap`
- Valid integer → returned as-is

**Caps vs domain bounds** — every bound a route passes today:

| Parameter | Default | Bound (400 outside) | Cap (clamps above) | Used By |
|-----------|---------|-----|-----|---------|
| `limit` (general) | 50-100 | ≥ 1 | 500 where capped | The CRUD factory's `/list`, invoices, path-step related/root-organizers, transcriptions; uncapped on admin users, user entries, active insights, form submissions, the goals planning reads, path-step curriculum |
| `limit` (search) | 20-50 | ≥ 1 | 100 / 200 | The CRUD factory's `/search` and `/api/path-steps/search` (100); `/search/results`, `/api/search/unified` and `/api/search/intelligent` (`SEARCH_LIMIT_MAX`, 200 — what `SearchRequest` accepts) |
| `limit` (critical tasks) | 5 | ≥ 1 | 50 | `/goals/critical-tasks` |
| `offset` | 0 | ≥ 0 | — | Pagination, Load-more |
| `days` / `days_back` / `lookback_days` / `timeframe_days` | 30-90 | ≥ 1 | 365 | Analytics, habit history, goal prediction, knowledge patterns |
| `period_days` | 30 / 90 | ≥ 1 | — | Intelligence analytics |
| `days_ahead` | 0 (the scheduler's horizon) | ≥ 0 | 90 | `/habits/schedule-events` |
| `depth` | 2 / 3 | ≥ 1 | 10 (`GraphDepth.MAXIMUM`) | Graph traversal — the intelligence `/context` route, the lateral `/graph` route, `/api/path-steps/prerequisites` (default 10, the prerequisite gate's depth) |
| `parent_depth` | 0 | ≥ -1 | — | The step tree's lazy load |
| `year` / `month` | the current one | 1-9998 / 1-12 | — | `/api/habits/completion-calendar` |
| `min_usage` | 1 | ≥ 0 | — | Tag usage filters |

### Float Query Parameters

**Pattern:** `parse_float_param_strict(value, field, *, default, min_val=None, max_val=None)`
— the same rule with no cap: missing or blank is `default`; text that is not a number, a
boolean, a non-finite number, or one outside `[min_val, max_val]` is a 400.

```python
from adapters.inbound.route_factories import parse_float_param_strict

min_confidence = parse_float_param_strict(
    params.get("min_confidence"), "min_confidence", default=0.7, min_val=0.0, max_val=1.0
)
```

A confidence or similarity threshold is bounded 0.0-1.0 (the intelligence `/insights`
route, `/api/choices/aligned-with-principle`, `/api/path-steps/related`'s `threshold`); a
goal-progress threshold (`/api/goals/stalled`, `/achievable`) is unbounded.

**Anti-Pattern:**
```python
# BAD: Crashes with ValueError on non-numeric input → 500 error
limit = int(params.get("limit", 50))

# BAD: a value the client sent replaced by one it did not
try:
    period_days = int(period_str)
except ValueError:
    period_days = 90

# GOOD: the default when missing, a 400 when malformed, the cap when too large
limit = parse_int_param_strict(params.get("limit"), "limit", 1, default=50, cap=500)
```

**Location:** `adapters/inbound/route_factories/route_helpers.py`
**Tests:** `tests/unit/adapters/test_route_helpers.py`; through the real routes,
`tests/integration/routes/test_door_validation.py`

---

### A Value FastHTML Binds From a Body

A handler parameter FastHTML binds — a form field, a JSON body's key — is typed `str` (or
a `str`-first union: FastHTML converts by the first member that is not `None`, and a
JSON number arrives as the number) and read by the same readers: `parse_bool_param_strict`
takes `True` / `False` as well as their words, `parse_int_param_strict` an `int` as well as
its text. A typed `bool` / `int` / `float` / `date` / enum parameter outside the path is
never declared — FastHTML would answer an unreadable value with a 500 or a bare 404
before the handler runs (`tests/unit/adapters/test_request_input_census.py` walks every
registered handler).

### A Number a Write Stores

A write reads its number through the same `parse_float_param_strict`. The lateral edge
creators read `confidence` / `strength` / `synergy_score` through `parse_edge_score`
(`lateral_route_factory.py`), this helper over 0.0-1.0.

### Boolean Query Parameters

```python
from adapters.inbound.route_factories import parse_bool_param_strict

include_insights = parse_bool_param_strict(
    params.get("include_insights"), "include_insights", default=True
)
```

**Handles:** `true/1/yes/on` → `True`, `false/0/no/off` → `False` (any case), missing or
blank → default, anything else → 400.

---

### Date Query Parameters

```python
from adapters.inbound.route_factories import parse_date_param_strict

# Optional: missing is the default (here "no date"); "2026-13-01" is a 400
on_date = parse_date_param_strict(params.get("date"), "date", default=None)

# Required: missing is a 400 too
result = parse_date_param_strict(params.get("start_date"), "start_date")
if result.is_error:
    return Result.fail(result)  # 400 with field-level error
```

---

### Comma-Separated List Parameters

```python
from adapters.inbound.route_factories import parse_csv_query_param, split_csv

# From query params dict
tags = parse_csv_query_param(params, "tags")  # ["python", "ml"]

# From a string variable
status_filter = split_csv(status)  # strips whitespace, filters empties
```

Any text reads as a list, so a CSV parameter has no malformed value: missing or blank is `[]`.

---

### Pagination Parameters

```python
from adapters.inbound.route_factories import parse_pagination_params

page = parse_pagination_params(params, default_limit=100, max_limit=500)
if page.is_error:
    return Result.fail(page)
# page.value.limit  — ≥ 1 (else 400), above max_limit → max_limit
# page.value.offset — ≥ 0 (else 400)
```

---

### Timeframe String Parameters

```python
from core.utils.validation_helpers import parse_timeframe_days

# Parse "90d" → 90, with fallback default
lookback_days = parse_timeframe_days(timeframe, default=90)
```

A service-side reader (Habits' `get_habit_trends`), not a door: no route reads a query
parameter through it. A door reads a day count with `parse_int_param_strict`.

**Handles:**
- `"30d"` → `30`
- `"7d"` → `7`
- `"invalid"` → Uses default
- `""` → Uses default

**Location:** `core/utils/validation_helpers.py`

---

### Enum Query Parameters

```python
# Helper function
def validate_time_window(time_window: str) -> Result[str]:
    """Validate time_window against whitelist."""
    allowed_windows = ["7d", "30d", "90d"]

    if time_window not in allowed_windows:
        return Result.fail(
            Errors.validation(
                message=f"time_window must be one of: {allowed_windows}",
                field="time_window",
                value=time_window,
            )
        )

    return Result.ok(time_window)

# Usage in route
time_window_result = validate_time_window(params.get("time_window", "7d"))
if time_window_result.is_error:
    return time_window_result  # Early return with 400 error
```

---

### Optional JSON Fields with Defaults

```python
class GroupCreateRequest(BaseModel):
    # Required — the one field a group cannot do without
    name: str = Field(..., min_length=1, max_length=200)

    # Optional with None (explicitly nullable)
    description: str | None = Field(default=None, max_length=2000)
    max_members: int | None = Field(default=None, ge=1, le=500)
```

**Request Handling:**
```json
// All valid:
{"name": "Physics 101"}                              // Uses all defaults
{"name": "Physics 101", "max_members": 30}           // Partial
{"name": "Physics 101", "max_members": 30, "description": "..."}  // Full
```

---

## Migration Guide

### From Manual Parsing to Pydantic

**Before (Manual):**
```python
@rt("/api/tasks/update", methods=["POST"])
async def update_task(request: Request, uid: str) -> Result[Task]:
    body = await request.json()  # Manual parsing

    title = body.get("title")
    actual_minutes = body.get("actual_minutes")

    # No validation!
    # Malformed JSON → 500
    # Wrong types → silent data loss
```

**After (parse_body helper):**
```python
from adapters.inbound.form_helpers import parse_body

@rt("/api/tasks/update", methods=["POST"])
async def update_task(request: Request, uid: str) -> Result[Task]:
    result = await parse_body(request, TaskUpdateRequest)
    if result.is_error:
        return Result.fail(result)
    return await tasks_service.update_task(uid, result.value.to_intent())
```

**For ownership-verified routes whose owner uid is a model field** (parse first, then verify — `POST /api/habits/track`; a query-string owner uid is verified before parsing, as `POST /api/principles/link?uid=` does):
```python
@rt("/api/habits/track", methods=["POST"])
@csrf_protected
@boundary_handler(success_status=201)
async def habit_track(request: Request) -> Result[dict[str, Any]]:
    user_uid = require_authenticated_user(request)
    parsed = await parse_json_body(request, TrackHabitRequest)
    if parsed.is_error:
        return Result.fail(parsed)
    req = parsed.value
    ownership_error = await verify_entity_ownership(habits_service, req.habit_uid, user_uid, "habit")
    if ownership_error:
        return ownership_error
    ...
```

**For form data** (replace manual `(body.get("field") or "").strip()` patterns):
```python
from adapters.inbound.form_helpers import parse_form_body

async def request_revision(request: Request) -> Result[Any]:
    parsed = await parse_form_body(request, RequestRevisionRequest)
    if parsed.is_error:
        return Result.fail(parsed)
    req = parsed.value
    return await service.request_revision(instructions=req.instructions, ...)
```

**Steps:**
1. Create Pydantic model in `core/models/{domain}/{domain}_request.py`
2. Use `parse_json_body()` or `parse_form_body()` — handles parsing + ValidationError → Result
3. Access fields via `req.field` instead of `body["field"]`
4. Remove manual validation code (required checks, type coercion, enum try/except)

---

## Testing Validation

### Unit Tests for Helpers

Tests in `tests/unit/adapters/test_route_helpers.py` cover the shared query-param readers:

```python
def test_parse_bool_param_strict():
    assert parse_bool_param_strict("true", "flag", default=False).value is True
    assert parse_bool_param_strict("0", "flag", default=True).value is False
    assert parse_bool_param_strict(None, "flag", default=True).value is True
    assert parse_bool_param_strict("maybe", "flag", default=True).is_error

def test_parse_date_param_strict():
    result = parse_date_param_strict("2026-03-18", "start_date")
    assert result.is_ok
    result = parse_date_param_strict("bad", "start_date")
    assert result.is_error

def test_parse_csv_query_param():
    assert parse_csv_query_param({"tags": "a, b, c"}, "tags") == ["a", "b", "c"]
    assert parse_csv_query_param({}, "tags") == []
```

### Unit Tests for Pydantic Models

```python
from pydantic import ValidationError
from core.models.task.task_request import TaskUpdateRequest

def test_task_update_request_valid():
    req = TaskUpdateRequest(title="Write the report", actual_minutes=30)
    assert req.actual_minutes == 30

def test_task_update_request_invalid():
    with pytest.raises(ValidationError, match="greater than or equal to 0"):
        TaskUpdateRequest(actual_minutes=-1)

def test_task_update_request_defaults():
    req = TaskUpdateRequest()
    assert req.title is None
    assert req.actual_minutes is None
```

Live counterpart: `tests/unit/docs/test_api_validation_status_docs.py`, which derives
the 400 example above from this very model.

---

## Shared Helpers

### Request Body Helpers

**Location:** `adapters/inbound/form_helpers.py`

| Helper | Returns | Use Case |
|--------|---------|----------|
| `parse_body(request, schema)` | `Result[T]` | JSON or form by Content-Type → Pydantic model; the door both callers reach |
| `parse_json_body(request, schema)` | `Result[T]` | JSON body → Pydantic model with Result[T] wrapping |
| `parse_form_body(request, schema)` | `Result[T]` | Form data → Pydantic model (a blank control is its field's default or `None`, `list[T]` split) |

### Query Param Helpers

**Location:** `adapters/inbound/route_factories/route_helpers.py`
**Tests:** `tests/unit/adapters/test_route_helpers.py`

| Helper | Returns | Use Case |
|--------|---------|----------|
| `parse_int_param_strict(value, field, min_val, max_val, *, default, cap)` | `Result[int]` | Integer: default when missing (required with no default), 400 when malformed or out of bounds, `cap` clamps |
| `parse_float_param_strict(value, field, *, default, min_val, max_val)` | `Result[float]` | Finite number: default when missing, 400 when malformed, non-finite or out of bounds |
| `parse_bool_param_strict(value, field, *, default)` | `Result[bool]` | `true/1/yes/on`, `false/0/no/off`; default when missing, 400 otherwise |
| `parse_date_param_strict(value, field, *, default)` | `Result[date]` / `Result[date \| None]` | ISO date: default when missing (required with no default), 400 when malformed |
| `parse_pagination_params(params, ...)` | `Result[PaginationParams]` | Limit+offset pair: `limit` ≥ 1 capped at `max_limit`, `offset` ≥ 0 |
| `parse_csv_query_param(params, key)` | `list[str]` | Comma-separated list from params dict (no malformed value) |
| `split_csv(value)` | `list[str]` | Comma-separated list from a string variable |
| `refuse_malformed(error)` | `Response` | The bare plain-text 400 an HTML route answers for a malformed parameter |

**One rule for every reader:** missing or blank is the default, malformed or out of bounds is a 400, and only a cap clamps.

## Reference Implementations

**Teaching API** (`adapters/inbound/teaching_api.py`):
- The revision route uses `parse_form_body()` with `RequestRevisionRequest` — the review form posts
  multipart, and the exercise comes from the gated detail read, never the form
- The feedback route reads its `.md` upload from the multipart form directly

**Activity Domain APIs** (habits, principles — the hand-written ownership-verified POSTs):
- owner uid in the model (`habits/track`): `parse_json_body()` first, then `verify_entity_ownership()` on that field; owner uid in the query (`principles/link?uid=`): verify first, then parse
- Example: `POST /api/habits/track` above; `create_activity_link_api_routes` is the config-driven form of the same order (`CrossDomainLinkSpec.owner_uid_field`)

**Groups API** (`adapters/inbound/groups_api.py`):
- Uses `parse_json_body()` for create, update, add_member, remove_member routes

**Finance API** (`adapters/inbound/finance_api.py`):
- Uses `parse_json_body()` for invoice creation
- Request model: `InvoiceCreateRequest` in `core/models/finance/invoice.py`

**Insights API** (`adapters/inbound/insights_api.py`):
- Uses `parse_json_body()` for bulk dismiss/action, smart dismiss, snooze
- Request models: `BulkInsightUidsRequest`, `SnoozeInsightRequest` in `core/models/insight_request.py`

**LifePath API** (`adapters/inbound/lifepath_api.py`):
- Uses `parse_json_body()` for vision capture, life path designation
- Request models: `CaptureVisionRequest`, `DesignateLifePathRequest` in `core/models/lifepath_request.py`

**User Entry API** (`adapters/inbound/user_entry_api.py`):
- Uses `parse_json_body()` for create, form submit, and process
- Request models: `UserEntryCreateRequest`, `UserEntryProcessRequest` in `core/models/user_entry/user_entry_request.py`; `FormSubmitRequest` in `core/models/forms/form_submission_request.py`

**User Pins API** (`adapters/inbound/user_pins_api.py`):
- Uses `parse_json_body()` for pin and reorder operations
- Request models: `PinEntityRequest`, `ReorderPinsRequest` in `core/models/user_pins_request.py`

**Search Routes** (`adapters/inbound/search_routes.py`):
- Reads `POST /api/search/unified`'s `entity_types` through `_read_entity_types` (`split_csv()`, then each word an `EntityType` or `NonEntityDomain`; a word naming no type is a 400) and its `tags` through `split_csv()`
- Uses `SearchRequest.from_form_params()` — model-level classmethod handles 25+ form params

**Analytics Summary API** (`adapters/inbound/analytics_summary_api.py`):
- Uses `parse_date_param_strict()` and `parse_int_param_strict()` from shared helpers
- 4 routes using these for date/period validation

---

## Related Documentation

- [MODEL_ARCHITECTURE.md](../architecture/MODEL_ARCHITECTURE.md) - The frozen models a request becomes
- [ROUTE_FACTORIES.md](ROUTE_FACTORIES.md) - CRUDRouteFactory uses Pydantic
- [ERROR_HANDLING.md](ERROR_HANDLING.md) - Result[T] pattern for errors
- [FASTHTML_ROUTE_REGISTRATION.md](FASTHTML_ROUTE_REGISTRATION.md) - Route patterns

---

## Key Takeaways

1. **Validate Early:** Catch errors at API boundaries, not deep in service logic
2. **Fail Fast:** Return a clear 400 the moment input is rejected
3. **Use Right Tool:**
   - Simple inputs → Helper functions
   - Complex data → Pydantic models
4. **Type Safety:** Let MyPy catch errors at dev time
5. **Self-Document:** Models and helpers clarify expected inputs
6. **DRY:** Reuse validation logic across routes

**Anti-Patterns:**
- ❌ Manual JSON parsing without validation
- ❌ Accepting invalid data and handling downstream
- ❌ Silent failures (accepting bad data without error)
- ❌ Returning 500 for validation errors
- ❌ Repeated validation logic in every route
- ❌ Manual `try: req = Model(**body) except ValidationError` — use `parse_json_body()` instead
- ❌ Manual `(body.get("field") or "").strip()` + `if not field:` chains — use `parse_form_body()` instead
- ❌ Manual `validate_*_form_data()` functions that duplicate constraints already on the Pydantic model (two sources of truth — and they diverge)
