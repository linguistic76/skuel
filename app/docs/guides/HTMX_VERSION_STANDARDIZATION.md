---
title: HTMX Version Standardization Guide
updated: 2026-12-19
status: current
category: guides
tags:
- htmx
- fasthtml
- navigation
- layout
- critical
related:
- UI_COMPONENT_PATTERNS.md
- ALPINE_JS_ARCHITECTURE.md
- FASTHTML_ROUTE_REGISTRATION.md
related_skills:
- ui-browser
---

# HTMX Version Standardization Guide

## Overview

**Skill:** [@ui-browser](../../.claude/skills/ui-browser/SKILL.md)

SKUEL standardizes on **HTMX 1.9.10** across all pages. This guide explains why version consistency matters and how to implement it correctly.

## The Problem

FastHTML's `fast_app()` puts an HTMX script in its default headers: HTMX 4 from FastHTML 0.15, HTMX 2.0.7 with `htmx4=False`, which SKUEL's `fast_app()` call sets (`scripts/dev/bootstrap.py`). When a route returns a `Div` (or any non-Html element) to a request without `HX-Request`, FastHTML automatically wraps it with those default headers, so SKUEL's wrapped fragments carry HTMX 2.0.7.

This creates a **version mismatch** when some pages explicitly use HTMX 1.9.x while others get the default 2.0.7.

### Symptoms of Version Mismatch

If you observe these behaviors, suspect HTMX version inconsistency:

| Symptom | Description |
|---------|-------------|
| **Page reloads but stays** | Clicking navbar links reloads the page but URL doesn't change |
| **Multiple clicks required** | Navigation works after 2-3 clicks |
| **Inconsistent behavior** | Some pages navigate correctly, others don't |
| **No JS errors** | Browser console shows no errors |

### Root Cause

```
Page A (explicit Html)     Page B (returns Div)
├── HTMX 1.9.10            ├── HTMX 2.0.7 (FastHTML's default headers)
├── Navigation works       ├── Navigation broken
└── Explicit headers       └── Auto-wrapped headers
```

When navigating from Page A to Page B (or vice versa), the different HTMX versions handle link clicks differently, causing navigation failures.

## The Solution

**All pages must return complete `Html(...)` documents with explicit headers.**

### Correct Pattern: Use `BasePage` (Preferred)

```python
from ui.layouts.base_page import BasePage

# BasePage handles the entire Html document — head, navbar, body, modals, ARIA
return BasePage(content, title="My Page", request=request)
```

### Correct Pattern: Use `build_head()` (For Custom Layouts)

If you need a custom layout that can't use `BasePage`, use `build_head()` — the single source of truth for `<head>` content. Never manually construct the head.

```python
from fasthtml.common import Html, Body
from ui.layouts.base_page import build_head

def my_page(content, title="My Page"):
    return Html(
        build_head(title),  # Canonical head with correct versions
        Body(content, cls="bg-background"),
    )
```

### Incorrect Pattern

```python
# BAD: Returns Div - FastHTML wraps with HTMX 2.0.7
def my_page(content):
    return Div(
        navbar,
        content,
        cls="min-h-screen",
    )  # Navigation WILL break!
```

## Activity Domain Pattern

All Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles) share one wrapper — there are no per-domain layout modules:

```python
from ui.activities.nav import render_activity_sidebar_page

return render_activity_sidebar_page(
    content=content,
    active="tasks",
    request=request,
)
```

`render_activity_sidebar_page()` delegates to `SidebarPage`, which builds on `BasePage(CUSTOM)` — so every activity page gets the same complete `Html` document.

### Key Files

| File | Purpose |
|------|---------|
| `/ui/layouts/base_page.py` | `BasePage` + `build_head()` — canonical head builder |
| `/ui/patterns/sidebar.py` | `SidebarPage` — sidebar layout on top of `BasePage(CUSTOM)` |
| `/ui/activities/nav.py` | `render_activity_sidebar_page()` — shared Activity Domain wrapper |

## Version Matrix

SKUEL uses these specific versions for stability:

| Component | Version | Source | Notes |
|-----------|---------|--------|-------|
| **HTMX** | 1.9.10 | Self-hosted | `/static/vendor/htmx.org/` — vendored so the script is same-origin (a cross-site script host trips Firefox's cookie rejection); version constant `HTMX_VERSION` in `ui/theme.py` |
| **Alpine.js** | 3.14.8 | Self-hosted | `/static/vendor/alpinejs/` |
| **Lucide** | 1.22.0 | Build input only | `/static/vendor/lucide/` feeds `scripts/gen_icons.py`; icons are server-rendered inline SVG, no runtime reaches the browser (ADR-072) |
| **Tailwind** | CLI-compiled | `static/css/output.css` | Utility classes (no browser JIT, ADR-071) |
| **Components** | — | `ui.components` + `skuel_headers()` | SKUEL-owned pure Tailwind (ADR-071) |

## Why HTMX 1.9.10?

SKUEL chose HTMX 1.9.10 over 2.0.x for these reasons:

1. **Stability** - 1.9.x is mature and well-tested
2. **Existing code** - Working pages (Search, Askesis, Calendar) already used 1.9.x
3. **Breaking changes** - HTMX 2.0 introduced behavioral changes
4. **Consistency** - Single version eliminates mismatch issues

## SKUEL Pages

Pages using `skuel_headers()` from `ui.theme` get standardized headers including HTMX 1.9.10:

```python
from fasthtml.common import fast_app
from ui.theme import skuel_headers
from ui.components import Card, CardBody

app, rt = fast_app(hdrs=skuel_headers())

@rt("/")
def homepage():
    return Card(CardBody(...))  # skuel_headers() handles HTMX
```

**Key:** All SKUEL pages use `skuel_headers()` for consistent versioning across the application.

## Debugging Navigation Issues

### Step 1: Check Page Return Type

```python
# In your route handler, verify return type
@rt("/my-page")
async def my_page(request):
    result = build_page_content(...)
    print(f"Return type: {type(result)}")  # Should be Html, not Div
    return result
```

### Step 2: Inspect Page Source

In browser, view page source and search for `htmx`:
- Should find: `/static/vendor/htmx.org/htmx.1.9.10.min.js`
- Problem if: `htmx.org@2.0` (FastHTML's CDN default) or no HTMX script

### Step 3: Check Layout Function

Verify your layout function returns `Html`:

```python
# Check the return type annotation
def create_my_page(...) -> "FT":  # FT could be Html or Div
    return Html(...)  # Must be Html, not Div
```

### Step 4: Trace the Call Chain

```
Route handler
    └── Layout function (should return Html)
        └── create_activity_page() or similar
            └── Html(Head(...), Body(...))
```

## Migration Checklist

When fixing a page with navigation issues:

- [ ] Identify the route handler
- [ ] Find what layout function it uses
- [ ] Verify layout returns `Html` (not `Div`)
- [ ] Check headers include HTMX 1.9.10
- [ ] Test navigation from that page
- [ ] Test navigation TO that page from other pages

## Common Mistakes

### Mistake 1: Custom Layout Returning Div

```python
# WRONG
class MyLayout:
    def render(self, content):
        return Div(navbar, content)  # Returns Div!

# RIGHT
class MyLayout:
    def render(self, content):
        return Html(
            Head(...),
            Body(navbar, content),
        )
```

### Mistake 2: Forgetting HTMX Script

```python
# WRONG - missing HTMX
Head(
    Script(src="/static/vendor/alpinejs/alpine.3.14.8.min.js"),
    # No HTMX script!
)

# RIGHT
Head(
    Script(src="/static/vendor/htmx.org/htmx.1.9.10.min.js"),
    Script(src="/static/vendor/alpinejs/alpine.3.14.8.min.js"),
)
```

### Mistake 3: Wrong HTMX Version

```python
# WRONG - using 2.0.x, and from a CDN
Script(src="https://unpkg.com/htmx.org@2.0.0")

# RIGHT - the vendored 1.9.10
Script(src="/static/vendor/htmx.org/htmx.1.9.10.min.js")
```

### Mistake 4: Not Using Shared Layout

```python
# WRONG - custom implementation with manual head
def tasks_page(content):
    return Html(Head(...), Body(...))  # Duplicates build_head()

# RIGHT - delegate to the shared page wrapper
from ui.layouts.base_page import BasePage

def tasks_page(content, request=None):
    return BasePage(content=content, title="Tasks", request=request, active_page="activity")
```

### Mistake 5: Constructing Head Manually

```python
# WRONG - manual head construction (versions will drift)
Head(
    # Headers are loaded via skuel_headers() — do not add script tags manually
    Script(src="/static/vendor/htmx.org/htmx.1.9.10.min.js"),
    ...
)

# RIGHT - use build_head() from base_page
from ui.layouts.base_page import build_head
build_head("Page Title")  # Single source of truth for all <head> content
```

## Historical Context

### January 2026 Fix

The navbar navigation bug was traced to HTMX version mismatch:

1. **Working pages** (Search, Askesis, Calendar) created their own `Html` documents with HTMX 1.9.x
2. **Broken pages** (Activity domains) returned `Div` and got HTMX 2.0.7 from FastHTML defaults
3. **Fix:** Changed all Activity Domain layouts to return `Html` with explicit HTMX 1.9.10

**Files Modified:**
- the former `activity_layout.py` (Activity Domain layout, deleted when the Activity Domain CRUD UI was shelved) - Returns `Html` instead of `Div`
- the former Tasks `layout.py` (shelved and deleted with it) - Delegates to `create_activity_page()`
- `ui/layouts/navbar.py` - Previously added `hx-boost="false"` as defensive measure (later removed — hx-boost was never being set)

## See Also

- `/docs/patterns/UI_COMPONENT_PATTERNS.md` - Page Layout Architecture section
- `/docs/architecture/ALPINE_JS_ARCHITECTURE.md` - Alpine.js + HTMX coordination
- `/docs/patterns/FASTHTML_ROUTE_REGISTRATION.md` - Route patterns

