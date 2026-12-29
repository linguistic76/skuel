---
title: Error Handling Architecture
updated: '2026-12-29'
category: patterns
related_skills:
- result-pattern
- security
- ui-error-handling
related_docs: []
---

# Error Handling Architecture

**Status**: ✅ Migration Complete (September 24, 2025)
**Current Implementation**: `result_simplified.py` with boundary handlers

## Quick Start

**Skills:** [@result-pattern](../../.claude/skills/result-pattern/SKILL.md), [@ui-error-handling](../../.claude/skills/ui-error-handling/SKILL.md)

For hands-on implementation guidance:
1. Invoke `@result-pattern` for Result[T] patterns and error factories
2. See [QUICK_REFERENCE.md](../../.claude/skills/result-pattern/QUICK_REFERENCE.md) for decision trees
3. Continue reading below for architectural context and detailed patterns

**Related ADRs:** [ADR-022](../decisions/ADR-022-graph-native-authentication.md) - Graph-native auth with Result[T]

---

## Core Philosophy: Results Internally, Exceptions at Boundaries

SKUEL follows a clean, predictable error handling pattern:
- **Inside the system**: Use `Result[T]` for all operations
- **At system boundaries**: Convert Results to exceptions or HTTP responses
- **One way forward**: Consistent pattern across all layers
- **No defensive programming**: Never use `hasattr` - use Protocol-based interfaces

## The Result Pattern

### Basic Structure

```python
from core.utils.result_simplified import Result, Errors

# Success
result = Result.ok(value)

# Failure with rich context
result = Result.fail(Errors.validation(
    "Invalid email format",
    field="email",
    value=user_input,
    user_message="Please enter a valid email address"
))

# Check result
if result.is_ok:
    value = result.value
else:
    error = result.error
    print(f"Error: {error.message} (Category: {error.category})")
```

### Error Categories (6 Total)

| Category | Purpose | HTTP Status | Retry Strategy | Example |
|----------|---------|-------------|----------------|---------|
| `VALIDATION` | Invalid input data | 400 Bad Request | User must fix | Missing required field |
| `NOT_FOUND` | Resource doesn't exist | 404 Not Found | No retry | Entity not in database |
| `DATABASE` | Storage layer issues | 503 Service Unavailable | Exponential backoff | Connection timeout |
| `INTEGRATION` | External service issues | 502 Bad Gateway | Circuit breaker | API call failed |
| `BUSINESS` | Domain rule violations | 422 Unprocessable | User must fix | Insufficient balance |
| `SYSTEM` | Unexpected errors | 500 Internal Error | Log and alert | Null pointer exception |

### ErrorContext Structure

```python
@dataclass
class ErrorContext:
    # --- Sent to clients (via to_client_dict()) ---
    category: ErrorCategory              # How to handle
    code: str                           # Searchable (e.g., "DB_CONN_TIMEOUT")
    severity: ErrorSeverity             # Logging level (LOW, MEDIUM, HIGH, CRITICAL)
    user_message: Optional[str]        # Safe for UI (becomes "message" in response)
    timestamp: datetime                 # When it occurred

    # --- Internal only (to_dict() for logging, stripped from HTTP responses) ---
    message: str                         # Developer-facing detail
    details: dict[str, Any]            # Debugging data (field, value, etc.)
    source_location: Optional[str]     # file:function:line
    stack_trace: Optional[str]         # For critical errors
```

**Two serialization methods:**
- `to_dict()` — all fields, for internal logging (`log_if_error()`, structured logs)
- `to_client_dict()` — 5 safe fields only, used by `result_to_response()` at HTTP boundaries

## The Three-Layer Pattern

### Layer 1: Backends (Data Layer)
```python
# Backends ALWAYS return Result[T]
@safe_backend_operation("create_report")
async def create(self, report: Report) -> Result[Report]:
    try:
        node = to_neo4j_node(report, Report)
        result = await self.execute_query(
            "CREATE (r:Report $props) RETURN r",
            props=node
        )
        created = from_neo4j_node(result['r'], Report)
        return Result.ok(created)
    except Neo4jError as e:
        # Automatically wrapped in Result.fail by decorator
        raise
```

### Layer 2: Services (Business Logic)
```python
# Services use Result[T] throughout
class ReportService:
    async def create_report(self, data: dict) -> Result[Report]:
        # Validation returns a Result of a DIFFERENT type (e.g. Result[ValidatedData]).
        # Use Result.fail(...) to propagate across the type boundary —
        # bare `return validation_result` would leak Result[ValidatedData]
        # through a function declaring Result[Report], which mypy's
        # warn_return_any catches in strict modules (core.auth.*, core.ports.*).
        validation_result = self._validate_create(data)
        if validation_result.is_error:
            return Result.fail(validation_result)

        # Backend returns Result[Report] — same generic, so direct return is fine.
        report = Report(**data)
        create_result = await self.backend.create(report)

        if create_result.is_ok:
            # Additional business logic
            await self._send_notification(create_result.value)

        return create_result  # Same Result[Report] type — direct return OK
```

> **Rule:** if the sub-call's `Result[X]` matches the function's `Result[X]`, `return sub_result` is fine. If the generics differ (`Result[Other]` → `Result[X]`), wrap with `Result.fail(sub_result)`. See [result-pattern Pattern 3 — Cross-Type Error Propagation](../../.claude/skills/result-pattern/SKILL.md#pattern-3-cross-type-error-propagation).

### Layer 3: Routes (System Boundary)
```python
from adapters.inbound.form_helpers import parse_json_body

# Routes use @boundary_handler to convert Results
@rt("/api/transcriptions", methods=["POST"])
@boundary_handler(success_status=201)
async def create_transcription(request):
    user_uid = require_authenticated_user(request)
    # parse_json_body handles JSON parsing + ValidationError → Result
    parsed = await parse_json_body(request, TranscriptionCreateRequest)
    if parsed.is_error:
        return parsed  # 400 with validation details (VALIDATION category, per the table above)

    # Service returns Result
    result = await transcription_service.create(parsed.value, user_uid)

    # boundary_handler automatically converts:
    # - Result.ok() → (json_body, success_status)
    # - Result.fail() → (error_json, error_status)
    return result
```

### Layer 4: UI Routes (Activity Domains)

*Added: 2026-01-24*

**Pattern:** "Result[T] propagation, visible error banners"

The six Activity domains' list and detail UI routes are generated by one factory,
`create_activity_ui_routes()` (`adapters/inbound/activity_ui_factory.py`); each
`{domain}_ui.py` supplies an `ActivityUIConfig`. The page shell answers at once with a
loading placeholder, and the HTMX fragment it loads owns the fetch. A failed fetch
renders a banner in the fragment's slot instead of an empty list:

```python
# activity_ui_factory.py — _fetch_filtered(), shared by the content and list fragments
async def _fetch_filtered(request: Request) -> Result[_FilteredView[E]]:
    user_uid = require_authenticated_user(request)
    result = await config.get_all(user_uid)
    if result.is_error:
        return Result.fail(result)
    filtered = config.list_view.select_page(result.value, param_values)
    ...
    return Result.ok(_FilteredView(result.value, filtered, connections_map, param_values))

# the /{domain}/content fragment
read = await _fetch_filtered(request)
if read.is_error:
    # Same id as the shell's placeholder, so the swap lands the banner in place
    return Div(
        render_error_banner(read.expect_error().display_message), id=f"{domain}-content"
    )
view = read.value
return Div(
    ActivityFilterBar(filter_config, view.param_values),
    config.list_component(view.filtered, view.connections_map),
    config.stats_component(view.all_items),
    id=f"{domain}-content",
)
```

`render_error_banner(user_message, technical_details=None, severity="error",
show_details=False, polite=False)` lives in `ui/patterns/error_banner.py`; `render_inline_error(message)`
beside it is the one-line form for a form field or a small HTMX fragment.

**A door renders an error's `display_message`, never its `message` or `str(error)`.** The
developer `message` of a SYSTEM error is the raw text of whatever exception the service met
(`with_error_handling` sets it to `str(e)`), and `str(error)` adds the severity, the code and
the server path of the line that built it. `display_message` is the factory's `user_message`
— every `Errors` factory sets one, and for a validation, business or forbidden refusal it is
the message itself, so an actionable reason reads the same. The boundary's `X-Toast-Message`
header carries it too. The developer text goes to the logs, or into `technical_details`
(shown only in debug). `tests/unit/adapters/test_error_render_census.py` reads
`adapters/inbound/` and `ui/` by syntax tree and fails on a raw render.

**Benefits:**
- **User-visible errors** - a failed fetch renders a banner, never an empty list
- **Consistency** - one factory renders every Activity domain's error state, so the pattern
  cannot drift per domain

**Implementation Status:**
- ✅ All 6 Activity Domains — one implementation, the factory above
- ✅ Insights — error-first check on the page, its count and the active total; a failed read renders the banner
- ✅ Teaching — `render_error_banner()` for all queue/exercise/student/class error states (2026-03-18)
- ✅ Study — HTMX fragments preserve target `id` with `render_inline_error()`; replaced silent fallbacks (2026-03-19)
- ✅ KU — Error banner on Ku list failure vs empty state for no data (2026-03-18)
- ✅ Admin — `render_error_banner()` for user-not-found pages; warning banners for stats, system status (2026-03-19)
- ✅ Submissions — `render_inline_error()` for HTMX fragments (category selector, tags manager, shared users) (2026-03-19)
- ✅ Journals — `render_inline_error()` for report loading, download auth, file-not-found errors (2026-03-19)
- ✅ Exercises — `render_error_banner()` for dashboard errors; `render_inline_error()` for edit/view not-found (2026-03-19)
- ✅ Habits — `render_inline_error()` for completion, pattern analysis, goal system/velocity/impact errors (2026-03-19)
- ✅ Goals — `render_error_banner()` for full-page not-found (2026-03-19; the gantt-view half was removed with `goals_ui.py`'s rebuild in `ed8cbeadf`, 2026-03-30)
- ✅ Calendar — `render_inline_error()` for reschedule validation errors (2026-03-19)
- ✅ Activities — `render_inline_error()` for preview card loading failures (2026-03-19)
- ✅ Form Submissions — `render_error_banner()` for full-page errors; `EmptyState` for empty form data (2026-03-19)
- ✅ LifePath — `EmptyState` with CTA for no matching Learning Paths (2026-03-19)
- ✅ Analytics — `EmptyState` for no Life Path, no domain activity, no weekly data (2026-03-19)
- ✅ Activity Review — `render_inline_error()` for missing UID and context builder errors (2026-03-19)

**Components:** `render_error_banner()`, `render_inline_error()` from `ui/patterns/error_banner.py`; `EmptyState` from `ui/patterns/empty_state.py`.

**Pattern:** Full-page errors use `render_error_banner()`. HTMX fragment errors use `render_inline_error()` (compact, with `role="alert"` for WCAG). Empty data states use `EmptyState()`.

**Activity dashboards and detail pages are factory-generated** (`adapters/inbound/activity_ui_factory.py`): fetch + Result propagation and the not-found path (`render_error_banner()` inside the generated fragment) are centralized in `create_activity_ui_routes()` — routes never hand-roll them. (The former `ui_helpers.py` shared-helper module in `adapters/inbound/` was deleted 2026-08 once the factory left it with zero consumers.)

**Reference:** See `/docs/patterns/UI_COMPONENT_PATTERNS.md` for full implementation details.

## Key Components

### 1. Result Type (`/core/utils/result_simplified.py`)
- Type-safe container for success or failure
- 59% code reduction from original implementation
- Rich error information with ErrorContext
- Prevents double-wrapping

### 2. Error Boundary Utilities (`/adapters/inbound/boundary.py` + `/core/utils/error_boundary.py`)
```python
# Decorator for routes - converts Result to HTTP
@boundary_handler(success_status=200)
async def route_handler(request):
    return await service.operation()  # Returns Result

# Decorator for backends - catches exceptions
@safe_backend_operation("operation_name")
async def backend_method(self):
    # Exceptions automatically wrapped in Result.fail()

# Manual conversion when needed
response = result_to_response(result)  # → JSONResponse; ok-values (incl. frozen
# domain models, enums, datetimes) are serialized JSON-safely via jsonable_content()
exception = result_to_exception(result)  # → Exception (rarely needed)

# Fetch + null-check guard (/adapters/inbound/result_helpers.py)
from adapters.inbound.result_helpers import require_found
return require_found(await service.get(uid), "Entity", uid)  # error check + None→404
# Overloaded: accepts Result[T | None] (backend-style) and Result[T] (service-style).
# Keep it on the non-nullable shape too — defense in depth at the boundary.
```

#### Status handlers: what a raised refusal is answered

A raised `HTTPException` is answered by the handler registered for its status code. The app
registers two kinds, both in `_create_web_app` (`scripts/dev/bootstrap.py`): the 400 guard
(`install_malformed_body_guard`, a body FastHTML could not read answered in the validation
shape) and the status pages (`install_status_pages`, `/adapters/inbound/status_pages.py`):

| Status | Raised by | A page navigation is shown | Every other request |
|---|---|---|---|
| 404 | the router (no route owns the address), a missing `/static` file, a path parameter FastHTML cannot cast, a handler's own `HTTPException(404)` | the Page Not Found page (`render_404_page`) | `404 Not Found`, `text/plain` |
| 405 | the router (a method the route does not take) | a page at 405, `Allow` kept | `Method Not Allowed`, `text/plain`, `Allow` kept |
| 401 | `require_authenticated_user` | 303 to `/login?next=<the address>` | `Authentication required`, `text/plain` |
| 403 | the role gates | a page at 403 that names no role | `Requires <role> role or higher`, `text/plain` |

A page navigation is a GET or HEAD whose `Accept` names `text/html`, with no `HX-Request`, to an
address outside `/api` and `/static` (`is_page_navigation`). Every answer carries
`Vary: Accept, HX-Request` (the session middleware adds `Cookie`), and every branch a
`Content-Type`: FastHTML's own 404 handler, which this one replaces, sends none, and a browser
holding the PWA's service worker shows its "This site can't be reached" screen for it. No
first-party code raises a 404; one that did would be answered as an unknown address is (pinned in
`tests/unit/adapters/test_status_pages.py`).

Only a **raised** refusal reaches a handler. An answer a route **returns** is sent as it is:
`refuse` / `refuse_not_found` keep their own rendered page (the section's chrome and its
banner, `X-SKUEL-Refusal: rendered`), and a bare `Response("…", 404)` stays plain text. A route
that wraps its guard in a catch-all swallows the raise before any handler sees it.
`@csrf_protected` returns its 403 too: `CSRF_INVALID` in JSON with a toast, or, for a form the
browser itself sent, a page. `is_page_navigation` is GET and HEAD only, so it asks the part of that
rule that is not about the method (`asks_for_a_page`).

### 3. Error Factory Methods
```python
# Validation errors - 400
Errors.validation(message, field=None, value=None, user_message=None)

# Resource not found - 404
Errors.not_found(resource, identifier=None, *, reason=None)

# Database errors - 503
Errors.database(operation, message, query=None, **details)

# External service errors - 502
Errors.integration(service, message, status_code=None, **details)

# Business rule violations - 422
Errors.business(rule, message, **details)

# System/unexpected errors - 500
Errors.system(message, exception=None, **details)
```

#### `Errors.not_found`: a name, a key, and a private reason

`resource` is the **name** of what was looked up (`"Task"`, `"PathStep"`,
`"Group membership"`), never a sentence. The factory interpolates it into three
places: the client-facing `user_message` ("The requested Task could not be found",
the JSON body's `message` and the `X-Toast-Message` header), the developer `message`
("Task not found: t1", for logs) and the client-visible `code`. The code is normalised
to `NOT_FOUND_` + the name with each run of non-word characters as `_`
(`"Group membership"` → `NOT_FOUND_GROUP_MEMBERSHIP`). `identifier` is the
lookup key.

`reason` is the internal diagnosis ("not owned by caller", "not submitted to
this teacher's groups"). It lands in `details["reason"]` **only**. `details`
never reaches a client (`to_client_dict()` drops it), so logs and tests can see
which branch fired while the client can't.

That split is how an ownership-gated read keeps **404 parity**. Every refusal
branch passes the same `resource` and `identifier`, and only `reason` differs.
A foreign entity then answers byte-for-byte like a missing one, so a UID can't
be probed for existence:

```python
# Missing (get) and foreign (verify_ownership) — identical to the client
Errors.not_found(self.config_lookup_label, uid)
Errors.not_found(self.config_lookup_label, uid, reason="not owned by caller")

# ❌ A sentence as resource: "The requested Teacher t1 does not have review
#    access to submission s1 could not be found", code with spaces and UIDs
Errors.not_found(f"Teacher {teacher_uid} does not have review access to submission {uid}")
# ✅
Errors.not_found("Submission", uid, reason=f"teacher {teacher_uid} has no review access")
```

SKUEL037 enforces the shape in `core/`, `adapters/` and `ui/`. It rejects an
f-string, a call, a built string or a literal containing "found" as `resource`,
and an `identifier` whose text contains "not found". See
[linter_rules.md](linter_rules.md).

### 4. Event Handler Decorator (`@safe_event_handler`)

For event handlers that should log errors but not propagate them (event-driven architecture):

```python
from core.utils.error_boundary import safe_event_handler

class PsService:
    @safe_event_handler("knowledge.applied_in_task")
    async def handle_knowledge_applied_in_task(self, event) -> None:
        """
        Handle KnowledgeAppliedInTask event.

        The decorator provides:
        - Structured logging with event context on failure
        - Error categorization for monitoring
        - Consistent error handling across all event handlers
        """
        await self.increment_substance_metric(
            knowledge_uid=event.knowledge_uid,
            metric="times_applied_in_tasks",
            timestamp_field="last_applied_date",
            timestamp=event.occurred_at,
        )
        self.logger.debug(
            f"Substance updated: {event.knowledge_uid} applied in task {event.task_uid}"
        )
```

**Why event handlers don't propagate errors:**
- Event handlers run asynchronously
- The event bus may have multiple handlers for the same event
- One handler failing shouldn't prevent other handlers from running

### 5. Structured Logging for Exception Blocks

When exception blocks must remain (graceful degradation, internal helpers), use structured logging:

```python
# ❌ WRONG - Unstructured logging
except Exception as e:
    logger.error(f"Failed to load data: {e}")
    return []

# ✅ CORRECT - Structured logging with context
except Exception as e:
    logger.error(
        "Failed to load data - returning empty",
        extra={
            "user_uid": user_uid,
            "error_type": type(e).__name__,
            "error_message": str(e),
        },
    )
    return []
```

**Standard fields for structured exception logging:**
| Field | Purpose |
|-------|---------|
| `error_type` | Exception class name (e.g., `"ValueError"`) |
| `error_message` | String representation of exception |
| `user_uid` | User context if available |
| `entity_uid` | Entity being operated on |
| `operation` | Operation that failed |
| Additional context | Domain-specific fields |

This enables:
- Log aggregation and filtering by error type
- Monitoring dashboards and alerting
- Easier debugging with full context

## Fail-Fast Philosophy for Required Dependencies
*Last updated: January 2026*

**Core Principle:** "All dependencies are REQUIRED - no graceful degradation"

SKUEL distinguishes between **bootstrap dependencies** (must exist) and **runtime operations** (may fail with `Result[T]`):

| Layer | Pattern | Handling |
|-------|---------|----------|
| **Bootstrap** | Factory/service exists | Fail-fast at startup if missing |
| **Runtime** | Methods return `Result[T]` | Propagate to HTTP boundary (500) |
| **UI** | Components expect data | No None handling, no fallbacks |

### Anti-Pattern: Graceful Degradation

```python
# ❌ WRONG - Graceful degradation violates fail-fast
async def _get_intelligence_data(context):
    if not services.context_intelligence:  # Silent failure
        logger.debug("Intelligence factory not available")
        return {"daily_plan": None, "alignment": None}  # Fallback

    try:
        plan = await intelligence.get_ready_to_work_on_today()
        return {"daily_plan": plan.value if plan.is_ok else None}
    except Exception as e:
        logger.debug(f"Failed: {e}")  # Silent failure
        return {"daily_plan": None}
```

**Problems:**
- Factory check enables "soft failures" - hides bootstrap problems
- try/except swallows errors - debugging nightmare
- None fallbacks propagate to UI - more defensive code needed

### Correct Pattern: Fail-Fast + Result Propagation

```python
# ✅ CORRECT - Fail-fast + Result[T] propagation
async def _get_intelligence_data(context: UserContext) -> Result[dict[str, Any]]:
    """Get intelligence data. Returns Result[T] for proper error propagation."""
    # Factory is REQUIRED (bootstrap dependency) - no graceful degradation
    intelligence = services.context_intelligence.create(context)

    # Methods return Result[T] - propagate errors
    plan_result = await intelligence.get_ready_to_work_on_today()
    if plan_result.is_error:
        return Result.fail(plan_result)

    alignment_result = await intelligence.calculate_life_path_alignment()
    if alignment_result.is_error:
        return Result.fail(alignment_result)

    return Result.ok({
        "daily_plan": plan_result.value,
        "alignment": alignment_result.value,
    })
```

**Benefits:**
- No factory check - if factory doesn't exist, we have a bootstrap bug
- No try/except - Result pattern handles errors explicitly
- Errors propagate to HTTP boundary where they become 500 responses

### UI Components: Expect Data

```python
# ❌ WRONG - Optional parameters with fallbacks
def OverviewView(
    context: UserContext,
    daily_plan: "DailyWorkPlan | None" = None,  # Optional
    alignment: "LifePathAlignment | None" = None,
) -> FT:
    if daily_plan is None:
        return Div(P("Loading..."))  # Fallback UI

# ✅ CORRECT - Required parameters
def OverviewView(
    context: UserContext,
    daily_plan: "DailyWorkPlan",  # Required
    alignment: "LifePathAlignment",  # Required
) -> FT:
    # Component expects data - if None reaches here, it's a bug
    return Div(
        _daily_work_plan_card(daily_plan),
        _alignment_breakdown(alignment),
    )
```

**Key Distinction:** Empty list `[]` is valid data (user has no synergies). The fix removes `| None`, NOT empty checks.

### Route Handler Pattern

```python
@rt("/today")
async def today_page(request: Request) -> HtmlDocument | Response:
    user_uid = require_authenticated_user(request)
    context = await _get_user_context(user_uid)

    # Result propagation at HTTP boundary
    intel_result = await _get_intelligence_data(context)
    if intel_result.is_error:
        return JSONResponse(
            {"error": str(intel_result.error)},
            status_code=500,  # Fail clearly at boundary
        )

    intel_data = intel_result.value
    content = OverviewView(
        context,
        daily_plan=intel_data["daily_plan"],
        alignment=intel_data["alignment"],
    )
    # ...
```

**See:**
- `/adapters/inbound/user_profile_ui.py` - Profile Hub implementation

---

## Common Patterns

### Pattern 1: Chain Operations
```python
async def complex_operation(self, data: dict) -> Result[Output]:
    # Validation
    validation = self._validate(data)
    if not validation.is_ok:
        return validation

    # Permission check
    permission = await self._check_permissions(data)
    if not permission.is_ok:
        return permission

    # Main operation
    result = await self._perform_operation(data)
    if not result.is_ok:
        return result

    # Format output
    return Result.ok(self._format_output(result.value))
```

### Pattern 2: Early Return
```python
async def get_entity(self, uid: str) -> Result[Entity]:
    # Check existence
    get_result = await self.backend.get(uid)
    if not get_result.is_ok:
        return get_result  # Propagate backend error

    if not get_result.value:
        return Result.fail(Errors.not_found("Entity", uid))

    # Process entity
    entity = get_result.value
    processed = self._process(entity)
    return Result.ok(processed)
```

### Pattern 3: Collect Multiple Results
```python
async def batch_operation(self, ids: List[str]) -> Result[List[Entity]]:
    results = []
    errors = []

    for id in ids:
        result = await self.get_entity(id)
        if result.is_ok:
            results.append(result.value)
        else:
            errors.append(f"{id}: {result.error.message}")

    if errors:
        return Result.fail(Errors.business(
            "Batch operation partially failed",
            failed_ids=errors,
            successful_count=len(results)
        ))

    return Result.ok(results)
```

### Pattern 4: Transaction Pattern
```python
async def transactional_operation(self) -> Result[bool]:
    tx = await self.begin_transaction()

    try:
        # Multiple operations in transaction
        step1 = await self.operation1(tx)
        if not step1.is_ok:
            await tx.rollback()
            return step1

        step2 = await self.operation2(tx, step1.value)
        if not step2.is_ok:
            await tx.rollback()
            return step2

        await tx.commit()
        return Result.ok(True)

    except Exception as e:
        await tx.rollback()
        return Result.fail(Errors.database(
            "transaction",
            f"Transaction failed: {e}"
        ))
```

## Debugging Features

### Searchable Error Codes
Every error has a unique, searchable code:
```bash
# Find all database connection errors
grep "DB_CONNECTION" logs/*.log

# Find validation errors for specific field
grep "VALIDATION_FIELD_EMAIL" logs/*.log

# Find all critical errors (severity renders lowercase in "[{severity}]")
grep '\[critical\]' logs/*.log
```

### Source Location Tracking (Internal Only)
Errors automatically capture origin for server-side debugging (stripped from client responses):
```python
error.source_location
# "core/services/user_entry/user_entry_service.py:create_entry:45"
```

### Rich Context for Debugging
```python
Errors.database(
    operation="connection",
    message="Connection timeout after 3 retries",
    host="neo4j://localhost:7687",
    timeout=30,
    retry_count=3,
    last_error="Connection refused",
    connection_pool_size=10,
    active_connections=10
)
```

### Logging Integration
```python
result = await some_operation()

# Automatic logging with appropriate level
result.log_if_error("Failed to process user request")
# - CRITICAL → logger.critical()
# - HIGH → logger.error()
# - MEDIUM → logger.warning()
# - LOW → logger.info()
```

## Best Practices

### DO ✅
- Return `Result.ok(None)` for "not found" (not an error at backend level)
- Use `Result.fail()` for actual errors
- Propagate Results through service layers
- Convert to responses only at boundaries
- Use specific error factories (validation_error, database_error, etc.)
- Include debugging context in details dict
- Provide user_message for validation/business errors
- Handle errors by category, not specific types

### DON'T ❌
- Mix Result and exceptions in same layer
- Catch exceptions in services (use Result)
- Return Result from routes (convert at boundary)
- Lose error context when propagating
- Use generic errors when specific ones exist
- Create custom error classes
- Use hasattr to check for error attributes
- Expose internal error details to users

## Migration Impact & Metrics

### Code Reduction
- **Lines of code**: 891 → 369 (59% reduction)
- **Error categories**: 23 → 6 (74% reduction)
- **Error classes**: 11 → 1 (91% reduction)
- **Total migration**: ~8,000 lines updated

### Backends Migrated (✅ Complete)
- journals_neo4j_backend.py
- tasks_neo4j_backend.py
- events_neo4j_backend.py
- habits_neo4j_backend.py
- finance_neo4j_backend.py
- users_neo4j_backend.py

### Services Migrated (✅ Complete)
- journal_core_service.py
- tasks_service.py
- events_service.py
- habits_service.py
- finance_service.py
- unified_knowledge_service.py

### Routes Migrated (✅ Complete)
- user_entry_routes.py
- tasks_routes.py
- events_routes.py
- habits_routes.py
- finance_routes.py
- knowledge_routes.py

## Performance Benefits

1. **No exception stack unwinding** inside system
2. **Faster error propagation** through Result chain
3. **Less memory overhead** from exception objects
4. **Better branch prediction** with consistent patterns
5. **Compile-time optimization** possible with Result type

## Testing Benefits

```python
# Easy to test error paths
async def test_validation_error():
    # Mock backend to return specific error
    mock_backend.get.return_value = Result.fail(
        Errors.not_found("Report", "123")
    )

    result = await service.get_report("123")

    assert not result.is_ok
    assert result.error.category == ErrorCategory.NOT_FOUND
    assert "123" in result.error.message
```

## Safe Form Parsing Pattern

**Context:** a form read by hand (`form_data = await request.form()`) hands each field over
as `str | UploadFile | None` — missing, empty, or text where a number belongs — and a bare
`int(form_data.get(...))` answers that with a `ValueError` or `TypeError`, a 500.

The helpers in `adapters/inbound/form_helpers.py` never raise:

- `safe_form_string(value, default="")` — a `str` comes back stripped (an empty one stays
  `""`); anything else is `default`
- `safe_form_bool(value, default=False)` — `"true"`, `"1"`, `"yes"`, `"on"` (any case) are
  `True`, any other `str` is `False`; a non-`str` is `default`

Each answers a bad value with its `default`, so on a write each is a silent default
unless the caller checks first — see § Guarding Enum Constructor Calls: a write refuses
a bad value. A number a write stores has no form helper for that reason: read the form
into a request model, as `/settings/save` (`adapters/inbound/settings_routes.py`) does —
`parse_form_body(request, UserPreferencesFormRequest)` refuses an unreadable or
out-of-range number, a value outside its vocabulary, or a missing field (400, nothing
saved).

A body with a request model needs none of these: read it through `parse_form_body` /
`parse_body` and a bad field is a validation failure.

### Safe Enum Parsing for HTML Forms

**Context:** a form read by hand (`await request.form()`, not one of the body readers) hands
over `str | UploadFile | None`, and an unselected `<select>` sends `""`.
`form_data.get("field", "default")` uses the default only when the key is *missing* — the
empty string passes through. `safe_form_string` strips it to `""`, which is falsy, so the
caller can branch on it (`adapters/inbound/askesis_ui.py`):

```python
mode_str = safe_form_string(form_data.get("mode", ""))
preferred_mode: GuidanceMode | None = (
    GuidanceMode(mode_str) if mode_str in GuidanceMode._value2member_map_ else None
)
```

A body read through `parse_form_body` / `parse_body` needs none of this: the reader reads
a blank as the field's default or as `None` before the request model sees it (`API_VALIDATION_PATTERNS.md` § Form Data Bodies).

### Guarding Enum Constructor Calls

Where the enum is parsed decides who answers a bad value:

- **An enum in a request body** is the request model's job. Read the body through
  `parse_body` / `parse_json_body` / `parse_form_body`, and a bad value is a failed
  validation `Result` — a 400 at an API route through `@boundary_handler`, an error banner
  over the form where a form page's door answers it again. No guard in the handler.
- **An enum in a query string or a bound field** is read by `parse_enum_param_strict`
  (`route_helpers.py`): blank is no choice, and any other word that is not a member's
  value is a validation error naming the values that read. A read facet is no
  exception — a word outside its vocabulary names nothing to filter by, and searching
  without it answers a question the client did not ask. The library's learning-level
  facet (`/api/explore/search`, `adapters/inbound/explore_ui.py`) is an HTML route, so it
  answers the failure with `refuse_malformed` — a bare 400 — and no search runs:

  ```python
  level_read = parse_enum_param_strict(learning_level, "learning_level", LearningLevel)
  if level_read.is_error:
      return refuse_malformed(level_read.expect_error())
  ```

  `/search/results` still drops an unrecognised facet: it builds its request with
  `SearchRequest.from_form_params`, whose facet parse answers an unknown value with no
  filter (see `API_VALIDATION_PATTERNS.md` § When to Use Each Pattern).
- **A handler that constructs the enum from a raw value on a write** catches the
  `ValueError` the constructor raises (a crafted form can post `level=evil`) and refuses
  visibly — the dual-track assess route (`adapters/inbound/activity_ui_factory.py`) stores
  a check-in, so an unknown level is a banner, and nothing is written:

  ```python
  try:
      level = level_enum(level_raw)
  except ValueError:
      return Div(render_error_banner("Please choose a rating first."))
  ```

**Never silently default.** Replacing a bad value with a default stores a choice the user
did not make on a write, and searches for one on a read.

A client's datetime is an instant and has no form helper: a request model types it
`ClientDateTime` (`core/models/request_base.py`), which reads an offset-less value on the
current zone's clock.

**See Also:** `/docs/patterns/API_VALIDATION_PATTERNS.md` for Pydantic request model validation (JSON bodies)

---

## Optional Features Are Typed Absence, Not Caught Exceptions

An optional capability is a typed `None`, never an exception class caught broadly: every
Activity Domain and Curriculum facade carries `.ai` as `None` in CORE tier (ADR-043), and a
caller checks `if service.ai is None` before the call — a configuration gap is a branch, a
computation failure is a `Result.fail()` propagated to the boundary. There is no layer that
turns `AttributeError` / `TypeError` / `KeyError` into "basic mode": those are bugs, and
SKUEL017 rejects the bare `except Exception` such a layer would need outside an annotated
`# safety-net:` boundary (see § Narrowing Exception Catches). Missing REQUIRED dependencies
fail at bootstrap (CLAUDE.md § Fail-Fast Dependency Philosophy), never at request time.

---

## Integration with Other Patterns

### Works with Generic Programming
```python
class BaseService[T]:
    async def get(self, uid: str) -> Result[T]:
        # Generic Result handling
```

### Works with Repository Pattern
```python
class Repository[T]:
    async def find(self, spec: QuerySpec) -> Result[List[T]]:
        # Repository returns Results
```

### Works with Relationship-Centric Architecture
```python
async def add_relationship(
    self, from_uid: str, rel_type: str, to_uid: str
) -> Result[Relationship]:
    # Graph operations return Results
```

## Narrowing Exception Catches
*Added: March 2026*

**Core Principle:** "Catch specific exception types, not bare `except Exception`"

Bare `except Exception` catches mask bugs and make debugging harder. SKUEL provides centralized exception tuples in `core/utils/exception_types.py` for narrowing catches to specific, knowable exception types.

### Exception Type Groups

```python
from core.utils.exception_types import (
    NEO4J_EXCEPTIONS,           # Neo4jError, DriverError, ServiceUnavailable, etc.
    OPENAI_EXCEPTIONS,          # APIError, APIConnectionError, APITimeoutError, RateLimitError
    ANTHROPIC_EXCEPTIONS,       # Same set for Anthropic
    LLM_EXCEPTIONS,             # All OpenAI + Anthropic combined
    DEEPGRAM_EXCEPTIONS,        # DeepgramApiError, DeepgramError (no-op if deepgram not installed)
    FILE_IO_EXCEPTIONS,         # FileNotFoundError, PermissionError, OSError, etc.
    PARSING_EXCEPTIONS,         # ValueError, KeyError, JSONDecodeError, YAMLError
    DATA_CONVERSION_EXCEPTIONS, # ValueError, TypeError, AttributeError, KeyError, ZeroDivisionError
    CONFIG_EXCEPTIONS,          # FileNotFoundError, JSONDecodeError, ValueError, OSError, etc.
)
```

Beside the tuples, `UNNAMEABLE_PATH_ERRNOS` (`ENAMETOOLONG`, `ELOOP`) names the `OSError.errno` values of a path no file can be at. Caught under `FILE_IO_EXCEPTIONS`, such a path is the caller's failure (`Errors.validation`), not an I/O one (`Errors.system`).

### Pattern: Narrowed Catch with Safety Net

```python
from core.utils.exception_types import NEO4J_EXCEPTIONS

try:
    result = await self.backend.execute_query(query, params)
    return Result.ok(result)
except NEO4J_EXCEPTIONS as e:
    return Result.fail(Errors.database(operation="query", message=str(e)))
except Exception as e:  # safety-net: catch unexpected errors
    logger.error(f"Unexpected {type(e).__name__} in query: {e}")
    return Result.fail(Errors.system(message="Unexpected error", exception=e))
```

### Several Types in One Clause (PEP 758)

SKUEL targets Python 3.15. From Python 3.14 (PEP 758), a clause that binds no name may list its exception types without parentheses. `ruff format` (`target-version = "py315"`) writes one form per case:

```python
except ValueError, TypeError:            # binds no name: no parentheses
except (ValueError, TypeError) as e:     # binds a name: parentheses required
except (*NEO4J_EXCEPTIONS, ValueError):  # unpacks a tuple: parentheses required
```

`except ValueError, TypeError:` catches both types. It binds nothing: only `as` binds a name.

**Unpack a tuple constant to combine it.** `except NEO4J_EXCEPTIONS, ValueError:` is a tuple holding a tuple, which Python refuses with a `TypeError` when an exception reaches the clause; mypy reports it under `misc`. mypy accepts the unpacking only for a fixed-length tuple (`NEO4J_EXCEPTIONS`, `DATA_CONVERSION_EXCEPTIONS`); a variadic one such as `LLM_EXCEPTIONS` takes its own `except` clause.

**Enforcement:** `ruff format --check` (`./dev quality`, the CI lint job) holds the form. A formatter override is the one way past it, so `TestPep758ExceptConsistency` in `tests/unit/test_no_legacy_patterns.py` asks Ruff which `except` headers it leaves unformatted (`# fmt: skip`, `# fmt: off`, `# yapf: disable`) and fails on any, in every tracked Python file. A stdlib-only script that must run under a bare `python3` older than 3.14 (`scripts/audit_untracked_refs.py`) keeps to one type per clause instead.

### When to Keep Broad Catches

Some catches must remain broad. Annotate with a suppression comment:

| Context | Comment | Why |
|---------|---------|-----|
| Event handlers | `# intentional-broad: event handler must not propagate` | One handler failing must not block others |
| Monadic boundaries | `# intentional-broad: monadic boundary catches all transform errors` | `Result.map()`, `Result.and_then()` |
| Metrics wrappers | `# intentional-broad: metrics must not break request` | Re-raises after recording |
| Generic decorators | `# intentional-broad: generic error-handling decorator` | `@with_error_handling` catches all |
| CLI entrypoints | `# intentional-broad: CLI entrypoint` | Top-level must catch everything |

### `safe_backend_operation` Behavior

The `@safe_backend_operation` decorator catches `NEO4J_EXCEPTIONS` first (→ `Errors.database()`), then the mapper's refusals (`UnreadableValueError` — a stored value a read cannot read, or a value a write would store that no read could read back → `Errors.system()` whose message names the class, uid, field and reason), and falls back to a safety-net `except Exception` (→ `Errors.system()` with `type(e).__name__` logged).

**Enforcement:** SKUEL017 linter rule flags bare `except Exception` without `# intentional-broad:` or `# safety-net:` comment. **Status:** ✅ Zero violations (March 2026). Persistence layer (19 files) uses `NEO4J_EXCEPTIONS`; API/UI boundaries (16 files) use `# safety-net:` annotations.

**See:** `/docs/patterns/linter_rules.md` (SKUEL017), `/core/utils/exception_types.py`

## File Locations

- **Current Implementation**: `/core/utils/result_simplified.py`
- **Exception Type Groups**: `/core/utils/exception_types.py`
- **Retry Decorator**: `/core/utils/retry.py` — `async_retry(exceptions=..., max_attempts=3, base_delay=1.0)`
- **Boundary Utilities**: `/adapters/inbound/boundary.py`
- **Error Boundary Decorators**: `/core/utils/error_boundary.py`
- **Migration Guide**: `/core/utils/result_migration_guide.md`
- **Tests**: `/tests/unit/test_result_simplified.py`

## Future Enhancements

1. **Telemetry Integration**: Send error metrics to monitoring
2. **Circuit Breakers**: For integration errors
3. **Error Aggregation**: Collect multiple validation errors

## Conclusion

The "Results internally, exceptions at boundaries" pattern with simplified Result[T] provides:

- **Clean architecture**: Clear separation of concerns
- **Predictable behavior**: No surprise exceptions
- **Rich error context**: Excellent debugging capabilities
- **Type safety**: Explicit error handling
- **Performance**: No exception overhead internally
- **Testability**: Easy to test error paths
- **One way forward**: Consistent pattern everywhere

This error handling architecture aligns perfectly with SKUEL's principles of clean, maintainable code with a single clear path forward, while providing enterprise-grade debugging and monitoring capabilities.

---

*Last Updated: After completing migration to Result pattern across all services and adding relationship-centric architecture support*