---
updated: 2026-12-08
---

# SKUEL Troubleshooting Guide

**Last Updated**: 2026-01-31

This document covers common issues encountered during development and deployment of SKUEL.

---

## Table of Contents

1. [Server Startup Issues](#server-startup-issues)
2. [Route Registration Issues](#route-registration-issues)
3. [Import Errors](#import-errors)
4. [Service Dependency Issues](#service-dependency-issues)
5. [Type Annotation Issues](#type-annotation-issues)

---

## Server Startup Issues

### Port Already in Use

**Symptom**: `ERROR: [Errno 98] error while attempting to bind on address ('0.0.0.0', 8000): address already in use`

**Cause**: Another SKUEL server instance is already running on port 8000

**Solution**:
```bash
# Kill all processes using port 8000
lsof -ti:8000 | xargs kill -9 2>/dev/null || true

# Or kill by process name
pkill -9 -f "uvicorn" 2>/dev/null || true
pkill -9 -f "python main.py" 2>/dev/null || true

# Wait and restart
sleep 2
./dev serve
```

**Prevention**: Always kill existing servers before starting a new one during development.

---

## Route Registration Issues

### 404 on Valid Routes

**Symptom**: HTTP 404 on routes that should exist (e.g., `/tasks`, `/habits`, `/goals`)

**Diagnostic Steps**:
```bash
# 1. Check if server started successfully
grep "Application startup complete" /tmp/server.log

# 2. Check if routes were registered (per-router lines + the wiring summary)
grep -E "routes registered" /tmp/server.log

# 3. Test the endpoint
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://localhost:8000/tasks
# Expected: 401 (auth required) or 200 (success)
# Bad: 404 (route doesn't exist)
```

**Common Causes**:

1. **UI routes not registered** (only API routes)
   - **Example**: Tasks routes (fixed 2026-01-31)
   - **Solution**: Ensure the domain's route config names both `create_*_api_routes` (`api_factory`) and `create_*_ui_routes` (`ui_factory`)

2. **DomainRouteConfig not called**
   - **Symptom**: Routes defined in code but never registered
   - **Solution**: Check `bootstrap.py` calls `register_domain_routes()` or direct factory functions

3. **Missing route imports**
   - **Symptom**: ImportError in bootstrap
   - **Solution**: Add missing import in `_wire_all_routes()` function

**Fix Template** (the Tasks routes):
```python
# In /adapters/inbound/tasks_routes.py — the config names BOTH factories
TASKS_CONFIG = create_activity_domain_route_config(
    domain_name="tasks",
    primary_service_attr="tasks",
    api_factory=create_tasks_api_routes,
    ui_factory=create_tasks_ui_routes,  # ✅ Without it, only the API routes register
    # ... schemas, related services
)


def create_tasks_routes(rt, services):
    register_domain_routes(rt, services, TASKS_CONFIG)


# In /scripts/dev/bootstrap.py (_wire_all_routes) — one call per domain
from adapters.inbound.tasks_routes import create_tasks_routes

create_tasks_routes(rt, services)
```

---

### 401 vs 404 - Understanding the Difference

**401 Unauthorized**: Route exists, but requires authentication
- **Meaning**: ✅ Route registered successfully, user needs to log in
- **Action**: Navigate to `/` and sign in

**404 Not Found**: Route doesn't exist
- **Meaning**: ❌ Route was never registered in bootstrap
- **Action**: Check route registration in `bootstrap.py`

These are the answers to `curl` (it sends `Accept: */*`). A browser opening the same address is a
page navigation and is shown a page instead: the sign-in page (303 to `/login?next=…`) where curl
gets 401, the Page Not Found page (still a real 404) where curl gets 404. Read the status, not the
page: the status handlers are `adapters/inbound/status_pages.py` ([ERROR_HANDLING.md § Status
handlers](patterns/ERROR_HANDLING.md#status-handlers-what-a-raised-refusal-is-answered)).

**Quick Test**:
```bash
# Test without auth
curl -s -w "HTTP %{http_code}\n" http://localhost:8000/tasks

# 401 = Good (route exists, need auth)
# 404 = Bad (route not registered)
```

---

## Import Errors

### FastHTML Components Import

**Symptom**: `ImportError: cannot import name 'X' from 'ui.daisy_components'` or `ModuleNotFoundError: No module named 'ui.daisy_components'`

**Cause**: the former `daisy_components.py` UI module was decomposed into 8 focused modules (March 2026). Standard HTML/FastHTML primitives (`H1`, `Div`, `Span`, etc.) were never part of SKUEL's wrappers.

**Solution**:
```python
# ❌ WRONG — modules no longer exist (deleted PR E)
from ui.daisy_components import Button, ButtonT, Card, Progress
from ui.buttons import Button, ButtonT   # deleted
from ui.cards import Card, CardBody     # deleted

# ✅ CORRECT — everything imports from ui.components (pure Tailwind, ADR-071)
from ui.components import Button, ButtonT, Card, CardBody
from ui.primitives import ButtonLink  # A() wrapper for button-styled nav links
from ui.feedback import Progress, ProgressT
from ui.forms import Input, LabelInput, LabelTextArea, LabelSelect, Select, Textarea
from ui.layout import Container, DivHStacked, Size
# Modals: use plain Alpine.js x-show + Div with Tailwind (no ui.modals)
from ui.data import Divider, DividerSplit, DividerT, Table, TableFromDicts, TableFromLists, TableT

# Standard HTML/FastHTML elements always come from fasthtml.common
from fasthtml.common import Div, H1, H2, H3, Option, P, Span
```

**Rule**: SKUEL component wrappers live in `ui/{module}.py` (all re-exported from `ui.components`, pure Tailwind per ADR-071). Standard HTML/FastHTML components come from `fasthtml.common`. See: `/docs/ui/COMPONENT_CATALOG.md` for the full module map.

---

### `cls=None` Renders Literal "None" in HTML

**Symptom**: HTML output contains `class="... None"` — the word "None" appears as a CSS class.

**Cause**: A raw FT element renders `cls=None` as the literal string `"None"`. Passing `cls=my_var or None` when `my_var` is empty triggers this.

**Solution**: SKUEL's `ui.components` (`CardBody`, `CardTitle`, `CardHeader`, etc.) handle this automatically via `_cls()`. If building a raw FT element directly, omit `cls` or pass `cls=""`:
```python
# ❌ WRONG — renders class="None"
Div(*c, cls=None)

# ✅ CORRECT
CardBody(*c)        # ui.components handle cls=None safely
Div(*c, cls="")     # Empty string is safe on raw elements
```

---

### Missing Type Imports

**Symptom**: `NameError: name 'Any' is not defined`

**Cause**: Used `Any` in type hint without importing from `typing`

**Solution**:
```python
# ❌ WRONG
def my_function(param: Any):  # Any not imported
    pass

# ✅ CORRECT
from typing import Any

def my_function(param: Any):
    pass
```

**Common Missing Imports**:
- `Any`, `Optional`, `Union`, `List`, `Dict` → `from typing import ...`
- `Protocol` → `from typing import Protocol`
- `Callable` → `from typing import Callable`

---

## Service Dependency Issues

### Service Not Available in Bootstrap

**Symptom**: `AttributeError: 'ServiceContainer' object has no attribute 'tasks'`

**Cause**: Service not initialized in `services_bootstrap/compose.py` or initialization failed

**Diagnostic**:
```bash
# Check service composition logs
grep "Service composition" /tmp/server.log
grep "✅.*service created" /tmp/server.log

# Look for specific service
grep -i "tasks.*service" /tmp/server.log
```

**Solution**:
1. Verify service is created in `services_bootstrap/compose.py`
2. Check for errors during service initialization
3. Ensure all dependencies of the service are available

---

### Circular Dependencies

**Symptom**: ImportError or AttributeError during service composition

**SKUEL Pattern**: Services are composed in dependency order in `services_bootstrap/compose.py`

**Solution**:
1. Check dependency graph - services must be created before their dependents
2. Use protocol interfaces instead of concrete types to break cycles
3. Inject dependencies via constructor, not imports

---

## Type Annotation Issues

### Forward References — Never Quote an Annotation

Python 3.14 evaluates annotations lazily (PEP 649), so a forward reference needs no quotes and
`X | None` is always the form — `Optional[...]` buys nothing. Ruff's **UP037 is live**: a quoted
annotation is a lint error, and `./dev quality` rewrites it (ADR-067 § Deferred).

```python
# ❌ WRONG — UP037 rewrites this
def my_function() -> "FT" | None: ...

# ✅ CORRECT — lazily evaluated, FT may be a TYPE_CHECKING-only import
def my_function() -> FT | None: ...
```

**Symptom**: `NameError: name 'X' is not defined` raised from a `__annotate__` frame — at
bootstrap, or the moment something reads a signature.

**Cause**: `X` is imported only under `TYPE_CHECKING` and something evaluated the annotation in
VALUE format. Two things do: FastHTML's `@rt` registration (`signature_ex(..., eval_str=True)`
on every handler) and any `inspect.signature()` / `typing.get_type_hints()` /
`cls.__annotations__` reader left on 3.14's default.

**Solution** — fix the reader or the import, never re-quote:
- A `@rt()` handler's parameter and return types must be real imports.
- A reader that needs only names/kinds/defaults asks for
  `inspect.signature(f, annotation_format=Format.FORWARDREF)` (`from annotationlib import Format`).
- A reader that needs the types supplies the namespace:
  `get_type_hints(cls, globalns=ns, format=Format.FORWARDREF)` and asserts nothing stays a
  `ForwardRef` (see `tests/unit/adapters/test_route_service_attribute_contract.py`).

---

### TYPE_CHECKING Pattern

**Best Practice**: Use `TYPE_CHECKING` for imports only needed for type hints — and leave the
annotation unquoted (see above). TC002/TC003 are permanently ignored, so ruff never *moves* an
import under `TYPE_CHECKING` for you: do it only where nothing evaluates the annotation.

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from expensive.module import ExpensiveType

def my_function(param: ExpensiveType) -> None:  # lazily evaluated — no quotes
    pass
```

---

## Common Error Patterns

### Error: "Routes registered but 404 on access"

**Checklist**:
1. [ ] Both API and UI routes registered?
2. [ ] Route path matches test URL?
3. [ ] Authentication required? (401 vs 404)
4. [ ] Server restarted after code changes?

### Error: "Server starts but crashes on first request"

**Common Causes**:
1. Service dependency missing (check logs)
2. Import error in route handler
3. Protocol mismatch (service doesn't implement expected interface)

**Diagnostic**:
```bash
# Test a simple endpoint first
curl http://localhost:8000/

# Then test the failing endpoint
curl -v http://localhost:8000/tasks

# Check logs for exceptions
tail -100 /tmp/server.log | grep -A10 "Error\|Exception"
```

---

## Quick Diagnostic Checklist

When server won't start or routes don't work:

```bash
# 1. Clear port
lsof -ti:8000 | xargs kill -9 2>/dev/null || true

# 2. Start server with logging
./dev serve > /tmp/server.log 2>&1 &

# 3. Wait for startup
sleep 25

# 4. Check startup success
grep "Application startup complete" /tmp/server.log

# 5. Check route registration
grep -E "routes registered" /tmp/server.log

# 6. Test endpoints
curl -s -w "HTTP %{http_code}\n" http://localhost:8000/
curl -s -w "HTTP %{http_code}\n" http://localhost:8000/tasks

# 7. Check for errors
grep -E "Error|Exception|Failed" /tmp/server.log | tail -20
```

---

## Getting Help

If issues persist:

1. **Check logs**: Look for ERROR or WARNING messages in server output
2. **Verify environment**: Ensure `.env` file has required variables
3. **Test services**: Use `uv run pytest tests/integration/ -v` to verify core functionality
4. **Consult docs**: Check `/docs/` for architecture and pattern guides
5. **Search issues**: Look in `/docs/migrations/` and completion documents for similar problems

---

## Version History

- **2026-01-31**: Initial version covering Phase 1 deployment issues
  - Port already in use
  - Embeddings service optional
  - Tasks UI routes missing
  - Import errors (Any, forward references, FastHTML components)
