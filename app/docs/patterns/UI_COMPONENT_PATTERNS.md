---
title: UI Component Patterns
updated: '2027-01-01'
category: patterns
related_skills:
  - accessibility-guide
  - ui-css
  - ui-browser
  - skuel-ui
related_docs: []
---
# UI Component Patterns

*Last updated: 2026-02-01*

**Core Principle:** "BasePage for consistency, custom layouts for special cases"

## Quick Start

**Core Skills:** [@skuel-ui](../../.claude/skills/skuel-ui/SKILL.md), [@ui-css](../../.claude/skills/ui-css/SKILL.md), [@ui-browser](../../.claude/skills/ui-browser/SKILL.md)

**Advanced Skills:** [@accessibility-guide](../../.claude/skills/accessibility-guide/SKILL.md)

For hands-on implementation:
1. Invoke `@skuel-ui` for BasePage patterns, page types, navigation, sidebars, and forms
2. Invoke `@ui-css` for Tailwind + `ui.components` styling
3. Invoke `@ui-browser` for HTMX server communication and Alpine.js client-side state
4. Invoke `@accessibility-guide` for WCAG 2.1 Level AA compliance
5. Continue below for complete component architecture

**Related Documentation:**
- [/ui/patterns/sidebar.py](/ui/patterns/sidebar.py) - `SidebarItem` / `SidebarLink`, the sidebar building blocks
- [/ui/activities/nav.py](/ui/activities/nav.py) - `render_activity_sidebar_page()`, the sidebar page wrapper every activity domain page, the calendar views and Today use — one list (`ACTIVITY_SIDEBAR_ITEMS`)

---

## Overview

SKUEL uses a layered UI component architecture built on its own pure-Tailwind + Alpine.js component layer (`ui.components`, ADR-071). This document explains the component system and how to use it.

**Key Files:**
- `/ui/` - SKUEL UI design system (components, patterns, layouts, tokens)
- `/ui/layouts/base_page.py` - Unified page wrapper
- `/ui/layouts/page_types.py` - Page type definitions (STANDARD vs CUSTOM)
- `/ui/layouts/navbar.py`, `/ui/layouts/nav_config.py` - The global chrome (navbar + bottom nav) and its one spec
- `/ui/tokens.py` - Spacing, container, and styling tokens
- `/core/utils/palette.py` - Centralized hex color constants (`SemanticColor`, `ChartColor`, `RelationshipColor`, `FrequencyColor`, `StrengthColor`, `CalendarFallback`) and `rgba(hex, alpha)` for Chart.js configs — core and UI both import them from here
- `/ui/feedback.py`, `/ui/layout.py` — pure Tailwind wrappers; `ButtonLink` in `ui/primitives.py` (also pure Tailwind)
- `/ui/forms/` — pure Tailwind wrappers; the former `buttons.py` + `cards.py` wrappers were deleted in PR E — `Button`/`ButtonT`/`Card*` now live in `ui.components`
- `/ui/data.py` — pure Tailwind wrappers
- `/ui/components/` - **SKUEL-owned Tailwind component layer (ADR-071, complete).** Pure Tailwind + Alpine.js, no UIkit/MonsterUI/DaisyUI. `ui/theme.py` is also pure Tailwind (loads compiled `output.css`).

---

## Unified UX Design System

**Core Principle:** Two controlled page paradigms with consistent spacing and container widths.

### Page Types

| Type | Sidebar | Container | Use Case |
|------|---------|-----------|----------|
| `STANDARD` | None | `max-w-6xl` centered | Most pages (MOC roots, forms, settings, reading pages) |
| `CUSTOM` | Page manages its own layout | Flexible | `SidebarPage` (every sidebar section), the Explore reading column, chat pages |

Both render under the same chrome — the navbar above, the bottom nav below `sm` — and `BasePage` pads for the bottom nav on every page (`pb-[calc(4rem+env(safe-area-inset-bottom))]`).

### The Global Chrome (`ui/layouts/navbar.py`, spec in `ui/layouts/nav_config.py`)

One navbar for every role, one rule: the chrome carries **one door per section**, lit for the whole section by a section key; a section's pages are its sidebar's rows, lit by slug. A door's href may sit in a sidebar only as its first row (Tasks+ → `/today`) — the one sanctioned overlap; Library and Submissions land outside their sidebars, PathSteps has none. `tests/unit/ui/test_navbar.py` pins it, including an anti-duplication invariant over every `*_SIDEBAR_ITEMS`.

- **Section doors — `ICON_NAV_ITEMS`, rendered twice from one spec:** the centre text links at `sm+` and the bottom-nav icon tabs below `sm` (`create_bottom_nav`). In order: **Tasks+** (→ `/today`, `page_keys={"activity"}`, `Icon("activity")`) · **Library** (→ `/explore/library`, lit on `{"explore", "library"}`) · **PathSteps** (→ `/path-steps`) · **Submissions** (→ `/submissions`). Identical for every authenticated role; an anonymous visitor gets the two `requires_auth=False` doors. Centre links are `px-2` — with the icon cluster a member's bar is exactly full at 640.
- **Role doors — `MAIN_NAV_ITEMS`:** Teaching (`/teaching/students`, teachers and admins) and Admin (`/admin`) are centre links at `lg+` (`hidden lg:block` — measured: a teacher's bar needs 758px, an admin's 829px, so they cannot sit in the bar below `lg` in any font) and `lg:hidden` rows on `/settings` (`role_nav_rows()`).
- **Right icon cluster:** Search (`/search`, magnifier — the bare page, lit on `active_page="search"`; `hidden min-[375px]:inline-flex sm:hidden md:inline-flex`, because below 375px the five icons fill the bar and from sm to md the centre links do, and `search_row()` on `/settings` is its door exactly there, `flex min-[375px]:hidden sm:flex md:hidden`; `min-[375px]` stays an arbitrary variant, since a named theme breakpoint would also add a step to `container`) · Askesis (`/askesis`, flame) · Insights (`/insights`, lightbulb — lit on `active_page="insights"`, the Insights pages and `/ui/analytics*`; `inline-flex sm:hidden md:inline-flex`, because from sm the centre links and sign-out fill the bar, and `insights_row()` on `/settings` is its door from sm to md) · Shared-inbox (`/profile/shared`) · notification bell (badge lazy-loaded from `/api/navbar/notification-badge`) · avatar → `/settings` (`page_key="settings"`; the display name's first letter, read from the graph on each request through `AuthState.display_name`, on a colour derived from the uid, so a rename changes the letter on the next page and never the colour) · Sign out (`hidden sm:inline-flex`). The phone's sign-out is `signout_row()` on `/settings` (`sm:hidden`) — exactly one sign-out door at every width; `signout_row()`, `insights_row()`, `search_row()` and `role_nav_rows()` live in `navbar.py` and render first on `ui/settings/page.py`, in that order, outside any HTMX fragment or `x-cloak`.
- **Brand:** "SKUEL" → `/explore` (authenticated) or `/` (anonymous). **Landing:** `/` → 303 `/today` for every role; the login/register/reset redirects go there too (the login to its `next` instead, when a signed-out page navigation sent the reader and `next` is a path on this site).
- **Geometry:** the navbar wrapper is `h-14` border included (the inner row is `h-full`); the desktop sidebar is `top-14` so it meets the bar exactly; the bottom nav is `min-h-16` with `padding-bottom: env(safe-area-inset-bottom)` so the inset grows the bar instead of squeezing its content.
- **What the chrome does not have:** no dropdown, no hamburger, no drawer, no admin fork, no Calendar icon, no Today tab, no Search tab or centre link (`/search` is a utility, not a section: an icon and a `/settings` row, above), no `href="#"`. The periodic notes are reached from the Tasks+ sidebar's Journal row and, inside a note, the period rail.

The measurements behind these choices and the rulings they overturned are the arc record, `docs/roadmap/done/tasks-plus-one-chrome.md`.

**Background convention:** All layout surfaces (navbar, sidebars, body) are `bg-background`. Edges are defined by 1px borders (`border-b border-border` on navbar, `border-r border-border` on sidebars, CSS `border-right` on custom sidebars), not color contrast. Only interactive states (active nav links, hover) use tinted backgrounds.

### BasePage Usage

```python
from ui.layouts.base_page import BasePage
from ui.layouts.page_types import PageType

# Standard page (most common)
return BasePage(
    content,
    title="Tasks",
    request=request,
    active_page="tasks",
)

# Sidebar page — the Tasks+ section (ui/activities/nav.py); icon is a Lucide name
from ui.patterns.sidebar import SidebarItem, SidebarPage

items = [
    SidebarItem("Tasks", "/tasks", "tasks", icon="check-square"),
    SidebarItem("Goals", "/goals", "goals", icon="target"),
]
return SidebarPage(
    content=my_content,
    items=items,
    active="tasks",
    title="Tasks+",
    storage_key="activity-sidebar",
    request=request,
    active_page="activity",
    badges=True,
)
```

### Unified Sidebar Pattern (Tailwind + Alpine.js)

Every sidebar section (Tasks+, Library, Submissions, Teaching, Explore, Admin, Finance, LifePath, Activity Review) uses the single `SidebarPage()` component from `ui/patterns/sidebar.py`. The GradeBook has no sidebar of its own — it is a Tasks+ page.

**Key Features:**
- One component for every sidebar section — the improvement lands in the shared component, never a per-section fork
- Desktop: Fixed `<nav>` sidebar (default 256px, configurable via `sidebar_width` param — Explore uses `w-96`/384px for graph) with smooth collapse to 48px edge; the current row carries `aria-current="page"`
- Below lg: the **section nav** — `<nav aria-label="{title}"><ul role="list">` of `shrink-0` `<li><a>` page links in a scrolling row, current page `aria-current="page"` (a nav list, not an ARIA tabs widget); a parse-time inline script centres the current link and stamps `data-overflow`/`data-at-end` for the `.section-nav` right-edge fade (`input.css`); no items → no row. No drawer/overlay: the siblings stay visible and the row works without JS
- Alpine.js `collapsibleSidebar` + `Alpine.store()` for shared reactive state
- localStorage persistence of collapsed state
- Screen reader announcements on toggle

**Core API:**
```python
from ui.patterns.sidebar import SidebarItem, SidebarPage

items = [
    SidebarItem("Submit", "/submissions/submit", "submit", icon="send"),
    SidebarItem("History", "/submissions/history", "history", icon="clock"),
    SidebarItem("GradeBook", "/gradebook", "gradebook", icon="clipboard-check"),
]

return SidebarPage(
    content=main_content,
    items=items,
    active="submit",
    title="Study",
    storage_key="study-sidebar",
    request=request,
    active_page="study",
)
```

`icon` is a lucide name from the committed registry (`ui/components/_icon_data.py`) — an unregistered name (an emoji, a typo) renders the `help-circle` fallback.

**Extension Points:**
- `extra_sidebar_sections` — additional content below nav items (Explore uses for graph hero + filtered lists)
- `item_renderer` / `mobile_item_renderer` — custom render functions (the teaching student page's same-page tab rows); the default renderer adds a `sidebar-badge-{slug}` slot only when `badges=True`
- `badges` — opt into the badge loader (`GET /api/sidebar/badges`, `hx-trigger="intersect once"` on the desktop `<nav>`); Tasks+ is the one sidebar that passes it
- `sidebar_width` — custom width class (`w-64` default, `w-80`, `w-96`). Explore uses `w-96` (384px) to accommodate the Vis.js graph hero. Width config auto-derives collapse offset and content margin.
- `description` field on SidebarItem — two-line layout (Askesis uses for subtitles)

**Files:**
- `/ui/patterns/sidebar.py` - `SidebarItem`, `SidebarNav`, `SidebarPage`
- `/static/js/skuel.js` - `collapsibleSidebar` Alpine component

**See:** `@skuel-ui` for complete implementation guide

#### Configuration-Driven Domain Stats

**Core Principle:** "Configuration over repetition for domain statistics"

The Tasks+ sidebar badges (`GET /api/sidebar/badges`, `adapters/inbound/sidebar_badges_ui.py`) use a configuration-driven pattern to calculate each domain row's statistics (count, active count, health status) from `UserContext`: the handler iterates `ACTIVITY_SIDEBAR_ITEMS` and emits one OOB badge fragment for every slug `DOMAIN_STATS_CONFIG` knows — exactly the six Activity Domains, drift-pinned both ways by `tests/unit/adapters/test_sidebar_badges_handler.py`.

**Pattern Benefits:**
- **DRY Compliance:** 80-line if-elif block reduced to 11-line config lookup (86% reduction)
- **Type Safety:** Protocol-based configuration with MyPy enforcement
- **Maintainability:** Adding new domains requires only config changes, no route logic changes
- **SKUEL012 Compliant:** Uses named functions instead of lambdas

**Configuration Structure:**

```python
from ui.activities.domain_stats_config import DOMAIN_STATS_CONFIG

# Configuration lookup replaces if-elif blocks
config = DOMAIN_STATS_CONFIG.get("tasks")
if config:
    count = config.count_fn(context)           # Total items
    active = config.active_fn(context)         # Active/pending items
    status_args = config.status_args_fn(context)  # Args for status calculator
    status = config.status_fn(*status_args)    # "healthy" | "warning" | "critical"
```

**Adding a New Domain:**

```python
# 1. Add extractor functions in /ui/activities/domain_stats_config.py
def projects_count(ctx: UserContext) -> int:
    """Calculate total project count."""
    return len(ctx.active_project_uids) + len(ctx.completed_project_uids)

def projects_active(ctx: UserContext) -> int:
    """Calculate active project count."""
    return len(ctx.active_project_uids)

def projects_status_args(ctx: UserContext) -> tuple[int]:
    """Extract status args for projects."""
    return (len(ctx.overdue_projects),)

# 2. Add configuration entry
DOMAIN_STATS_CONFIG["projects"] = DomainStatsConfig(
    count_fn=projects_count,
    active_fn=projects_active,
    status_fn=DomainStatus.calculate_projects_status,
    status_args_fn=projects_status_args,
)

# 3. Add the SidebarItem to ACTIVITY_SIDEBAR_ITEMS — the handler emits
#    exactly rows ∩ config, so a config entry with no row (or a row with no
#    config) fails the drift test
```

**Edge Cases Handled:**
- **Habits:** `active = count` (special case - all active habits are counted)
- **Events:** Status reads `(len(ctx.missed_event_uids),)` over the 7-day missed window (>2 critical, 1–2 warning, 0 healthy)
- **Principles:** Uses int values for decisions, not UID lists
- **Rows without a config** (Today, Weekly, Monthly, Journal, GradeBook): no badge slot is rendered and no fragment is emitted

**Files:**
- `/core/services/user/domain_health.py` - `DomainStatus` class (the six `calculate_*_status()` methods)
- `/ui/activities/domain_stats_config.py` - Configuration and extractor functions (imports `DomainStatus` from core)
- `/adapters/inbound/sidebar_badges_ui.py` - The `/api/sidebar/badges` handler
- `/ui/activities/badges.py` - `CountBadge` + `HealthIndicator` renderers
- `/tests/unit/ui/test_domain_stats_config.py`, `/tests/unit/adapters/test_sidebar_badges_handler.py`

**Type Safety:**
```python
from ui.activities.domain_stats_config import DomainStatsConfig

@dataclass(frozen=True)
class DomainStatsConfig:
    count_fn: Callable[[UserContext], int]
    active_fn: Callable[[UserContext], int]
    status_fn: Callable[..., str]   # arity varies (1 or 2 ints); called as status_fn(*status_args)
    status_args_fn: Callable[[UserContext], tuple[int, ...]]
```

### Design Tokens

**The shell owns the gutter.** `BasePage(STANDARD)` pads its column with `Spacing.PAGE` and `SidebarPage` pads its own; a body handed to either pads none of its sides, top or bottom, and puts no margin at its top or bottom edge — a second `px-4` puts 32px of gutter before the first card at 375px. Spacing between siblings belongs to their parent (`space-y-*`, or `gap-*` when a child can be hidden), which adds none at its own edges. Only a `PageType.CUSTOM` body pads itself. `tests/unit/ui/test_page_gutters.py` holds every shelled body to this, with no exceptions.

```python
from ui.tokens import Spacing, Container, Card

# Container widths
Container.STANDARD  # "max-w-6xl mx-auto" — the STANDARD shell's own width
Container.NARROW    # "max-w-4xl mx-auto"
Container.WIDE      # "max-w-7xl mx-auto"

# Spacing patterns
Spacing.PAGE        # "p-4 sm:p-6 lg:p-8" — the STANDARD shell's own padding, never a body's
Spacing.SECTION     # "space-y-8"
Spacing.CONTENT     # "space-y-4"

# Card styling
Card.BASE           # "bg-background border border-border rounded-lg"
Card.INTERACTIVE    # Card.BASE + hover shadow
Card.PADDING        # "p-6"
```

### Page Header & Section Header

Adopted across all 6 Activity Domain dashboards, Study hub, Curriculum hub, Admin dashboard, Analytics, Calendar, LifePath, Timeline, Finance (all 6 sections), Pathways (4 pages), Askesis (3 pages), Form Submissions, Submissions, User Profile, and Preferences. Every `SidebarPage` content area starts with a `PageHeader`. `SectionHeader` adopted across ~7 files (~10 usages) — groups, insights, exercises, analytics, admin, ingestion, curriculum adaptive. Never use raw `H2()` for section headers outside cards.

```python
from ui.patterns import PageHeader, SectionHeader

# Page header with optional subtitle and actions
PageHeader("Tasks", subtitle="Manage your daily tasks")
PageHeader("Goals", subtitle="Track and achieve your goals")

# Section header with optional action link
SectionHeader("Recent Tasks")
SectionHeader("Active Goals", action=ButtonLink("View All", href="/goals", cls=ButtonT.ghost, size="xs"))
```

---

## Import Pattern (SKUEL Components)

> **ADR-071 complete.** All UI is SKUEL-owned pure Tailwind + Alpine.js — import from
> `ui.components` (which re-exports the wrapper modules below). `from monsterui.franken import ...`
> no longer works. See `/docs/decisions/ADR-071-skuel-tailwind-component-layer.md`.

```python
# Pure HTML elements from FastHTML
from fasthtml.common import H1, H2, H3, P, A, Form, Li, Ul

# ui.components — the unified import surface (Button/ButtonT, Card family, and more)
from ui.components import Button, ButtonT, Card, CardBody, CardTitle
from ui.primitives import ButtonLink
from ui.enum_helpers import get_submission_status_badge_class
from ui.feedback import Alert, AlertT, Badge, BadgeT, Loading, Progress, ProgressT, RadialProgress
from ui.forms import Checkbox, Input, LabelCheckbox, LabelInput, LabelSelect, LabelTextArea, Radio, Range, Select, Textarea, Toggle
from ui.layout import Container, DivCentered, DivFullySpaced, DivHStacked, DivVStacked, Grid, Size
from ui.patterns.modal import AlpineModal  # Standardized Alpine.js modal wrapper
from ui.data import Divider, DividerSplit, DividerT, Table, TableFromDicts, TableFromLists, TableT
# Standard FastHTML elements — always from fasthtml.common
from fasthtml.common import Div, Option, Span, Tbody, Td, Th, Thead, Tr

# App-level headers (FastHTML fast_app hdrs=)
from ui.theme import chartjs_headers, skuel_headers
```

---

## Theme Headers

`skuel_headers()` is the app-level header set — bootstrap passes it to `fast_app`, with
`chartjs_headers()`:

```python
from fasthtml.common import fast_app
from ui.theme import chartjs_headers, skuel_headers

app, rt = fast_app(hdrs=(*skuel_headers(), *chartjs_headers()))
```

Its only parameters are the vendored versions, `htmx_version` and `alpine_version`
(defaulting to `HTMX_VERSION` / `ALPINE_VERSION`). There is no theme parameter: dark mode is
the `dark` class on `<html>`, which `dark_mode_script()` (loaded by `build_head()`) restores
from `localStorage` or the system preference. The browser's own drawing (picker icons, popups,
checkboxes, radios, spinners, scrollbars) follows `color-scheme`, which `static/css/input.css`
sets on the same switch point: `light` on `:root`, `dark` on `.dark`.

**What `skuel_headers()` includes, in order:**
- Compiled Tailwind CSS — `static/css/output.css` (committed minified — rebuild with `./dev css-prod`; `./dev css-build` is the unminified dev build)
- HTMX 1.9.10 (self-hosted)
- Alpine.js 3.14.8 (self-hosted, `defer`)
- `static/css/main.css` and `static/js/skuel.js` (the shared Alpine components)

The viewport and charset meta tags are not in it — `build_head()` emits them.

Icons are server-rendered inline SVG via `Icon()` (`ui/components/icon.py`) — no lucide
runtime is loaded; there is no `data-lucide` / `createIcons()` client scan.

### `build_head()` — Canonical `<head>` for Full Documents

Pages that return complete `Html()` documents (rather than partial HTMX fragments) use `build_head()` from `base_page.py`. This is the **single source of truth** for all `<head>` content — `BasePage` and `AuthPage` both delegate to it. Never construct a `Head(...)` manually. Never hand-assemble `<link>` tags in raw HTML strings.

`build_head()` emits the charset and viewport meta tags and the dark-mode restore script, then `skuel_headers()` (compiled Tailwind, self-hosted HTMX and Alpine.js, `main.css`, `skuel.js`), the vendored Vis.js Network, `hierarchy.css`, any `extra_css` / `extra_scripts`, and `pwa_headers()` — no CDN dependency, no browser JIT.

```python
# Pass extra_css / extra_scripts to BasePage — they are forwarded to build_head()
return BasePage(
    content,
    title="Calendar",
    page_type=PageType.CUSTOM,
    request=request,
    extra_css=["/static/css/calendar.css"],
    extra_scripts=["/static/vendor/chart.js/chart.umd.js"],
)
```

`extra_scripts` render **after** `skuel.js`. A page library is still defined before any
Alpine component initialises, because Alpine loads with `defer`: every blocking script in
the `<head>`, the page's own included, runs before Alpine starts.

### `AuthPage()` — Unauthenticated Pages

Login, registration, and landing pages use `AuthPage()` instead of `BasePage()`. It loads the full SKUEL CSS stack (compiled Tailwind `output.css`) via `build_head()` but renders no navbar, no modals, no toasts, no PWA components.

```python
from ui.layouts.base_page import AuthPage

# Login page route handler
return AuthPage(
    login_form_content,  # FT component tree
    title="Sign In",
)
```

Auth page content uses the same SKUEL component wrappers as the rest of the app (`LabelInput`, `Button`, `Card`, `Checkbox`). This ensures consistent styling — no parallel CSS classes, no raw HTML strings.

---

## Type-Safe Variants

SKUEL uses Python enums for type-safe component variants:

### Buttons

`ButtonT` is a `StrEnum` of Tailwind class strings. Style via **`cls=`** (not `variant=`);
geometry via the **`size=`** string kwarg. Its style members are `default`, `primary`,
`secondary`, `ghost`, `destructive`, `link` (no `error`/`success`/`warning`/`accent`/`outline`).
A size sets a minimum height (`min-h-*` plus the padding that lets one line of its text fill
it), never a height, so a label that wraps at a phone width grows its button instead of
spilling out of it. A button that stands in a row of fields takes `size="field"` — the field
heights as its minimum, 44px on phones and 40px from `md` (`min-h-11 md:min-h-10`): the
Explore and `/search` "More filters" toggles, Today's "Add task", the remove button of a
feedback point. As with the fields, a caller's `cls` carries style only (colour, border, hover,
`gap-*`, `shrink-0`) — never a second height, padding or text size.

```python
# Primary action — cls=, not variant=
Button("Submit", cls=ButtonT.primary)

# Secondary/Ghost
Button("Cancel", cls=ButtonT.ghost)
Button("Back", cls=ButtonT.secondary)

# Destructive (was ButtonT.error)
Button("Delete", cls=ButtonT.destructive)

# With size (string: "xs" | "sm" | "md" | "lg" | "xl" | "field")
Button("Small", cls=ButtonT.primary, size="sm")
Button("Large", cls=ButtonT.primary, size="lg")

# Beside a field: the field heights (44px on phones, 40px from md)
Button("More filters", cls=(ButtonT.ghost, "shrink-0"), size="field")

# Bordered/outline style is the default variant
Button("Outline", cls=ButtonT.default)

# With HTMX
Button("Load more", cls=ButtonT.ghost, hx_get="/api/explore/search", hx_vals='{"offset": 24}', hx_target="this", hx_swap="outerHTML")
```

> For status-colored success/warning/error UI, use **badges/alerts** (`ui.feedback`), which
> keep `variant=` and the full color enum (see [Badges](#badges) / [Alerts](#alerts)) — the
> button and feedback enums are deliberately different.

### Alerts

```python
Alert("Operation successful!", variant=AlertT.success)
Alert("Warning: Check your input", variant=AlertT.warning)
Alert("Error occurred", variant=AlertT.error)
Alert("Info message", variant=AlertT.info)
```

### Badges

Three badge components in `ui/feedback`:

```python
from ui.feedback import Badge, BadgeT, StatusBadge, PriorityBadge

# StatusBadge — for any EntityStatus value (delegates to EntityStatus.get_badge_class())
StatusBadge("active")              # canonical green
StatusBadge("submitted")           # canonical yellow
StatusBadge("revision_requested")  # canonical yellow

# PriorityBadge — for priority values
PriorityBadge("high")    # error variant
PriorityBadge("medium")  # warning variant

# Badge — for everything else (category labels, entity types, counts)
Badge("Active", variant=BadgeT.success)
Badge("Pending", variant=BadgeT.warning)
Badge("5", variant=BadgeT.primary, size=Size.sm)
Badge("Ku", variant=BadgeT.accent, size=Size.sm)  # entity type pill
Badge("Path Step", variant=None, cls="bg-teal-100 dark:bg-teal-400/10 text-teal-800 dark:text-teal-300 border-teal-200 dark:border-teal-400/30", size=Size.sm)
```

### Progress

```python
Progress(value=75, variant=ProgressT.primary)
Progress(value=100, variant=ProgressT.success)
Progress(value=40, variant=ProgressT.neutral)   # no verdict: a goal set aside
RadialProgress(75, cls="text-success")   # color via cls; variant= is reserved/unused
```

---

## Card Pattern

**Always wrap card content in `CardBody`:**

```python
Card(
    CardBody(
        H2("Title"),
        P("Description"),
        Button("Action", cls=ButtonT.primary)
    ),
    cls="hover:shadow-lg"  # Additional classes optional
)
```

### Card with Actions

`CardActions` is deleted — use `CardFooter`, the body's sibling (add `justify-end` for right-aligned actions):

```python
Card(
    CardBody(
        CardTitle("Task Name"),
        P("Task description here", cls="text-muted-foreground"),
    ),
    CardFooter(
        Button("Edit", cls=ButtonT.ghost, size="sm"),
        Button("Complete", cls=ButtonT.primary, size="sm"),
        cls="justify-end gap-2",
    ),
)
```

### Card Styling

`Card` has **no `variant=`** (`CardT` is deleted). The base is a bordered, rounded surface;
adjust emphasis with Tailwind classes via `cls=`:

```python
# Default card (base bordered surface)
Card(CardBody(...))

# Emphasis / muted / danger — semantic-token border + background via cls
Card(CardBody(...), cls="border-primary")
Card(CardBody(...), cls="bg-muted")
Card(CardBody(...), cls="border-error")

# Hover effect (lift + shadow on hover)
Card(CardBody(...), cls="hover:shadow-md transition-shadow")
```

---

## Form Components

### Basic Form

```python
from fasthtml.common import Form

Form(
    LabelInput("Email", type="email", name="email", placeholder="Enter email"),
    LabelInput("Password", type="password", name="password"),
    LabelCheckbox("Remember me", name="remember"),
    Button("Sign In", cls=ButtonT.primary, type="submit"),
    hx_post="/login",
    hx_target="#result",
)
```

### Select and Textarea

```python
from fasthtml.common import Option

LabelSelect(
    Option("Select...", value=""),
    Option("High", value="high"),
    Option("Medium", value="medium"),
    Option("Low", value="low"),
    label="Priority",
    name="priority",
)

LabelTextArea("Description", name="description", rows="4", placeholder="Enter description...")
```

### Input Sizing

`Input` and `Select` own their geometry: 44px on phones, 40px from `md` up. One
keyword swaps it — `compact=True`, the dense chat-chrome size (44px on phones,
32px with 13px text from `md`) used by the Askesis and Journals pickers and the
chat-history fields. Width is `full_width` (default `True`; `False` sizes the
field to its content). A caller's `cls` carries layout only — margin, `flex-1`,
`min-w-0`, a `max-w-*` cap, an icon inset like `pl-9` — never a second height,
padding, text size, border or background: two utilities for one property are
decided by their order in `output.css`, not by the caller.

```python
Input(name="q", type="search", cls="pl-9")                     # room for a leading icon
Select(*options, name="model", compact=True, full_width=False)  # a chat-toolbar picker
```

**The fields are the components.** Every visible text, search, number or date
`Input` and every `Select` in `ui/` and `adapters/inbound/` is the `ui.components`
one. `tests/unit/ui/test_form_fields_use_components.py` fails on a raw `fasthtml`
`Input` / `Select` outside `ui/components/` — by name, by `*`, or as `fh.Input`.
A raw `Input` of type `hidden`, `checkbox`, `radio` or `file` is exempt; its type
must be a literal at the call (`Input(type="hidden", **attrs)`), never inside a
spread dict.

**Textareas are `TextArea`** (`min-h-[80px]`, the field look); `rows=` sets the height, and
`cls` is layout only (`mt-1`, `resize-y`). The one raw `Textarea` shape is the chat composer
(Askesis, the journal follow-up, the journal landing): a borderless textarea inside its own
bordered box, which carries `COMPOSER_FOCUS_RING` from `ui.components` so keyboard focus is
visible on the box. The guard does not scan textareas; the sites are pinned one by one in
`tests/unit/ui/test_form_field_sites.py`.

**A repeated row is a server `<template>`.** When a script adds rows (invoice line items, a
teacher's feedback points), the server renders one row of the components inside a
`<template>` with an index placeholder, and the script copies it and fills the index — the
row's classes and options (e.g. the `FeedbackCategory` values) are never re-typed in JS.
Template content is not part of the form, so the placeholder row never posts.

---

## Layout Helpers

### Flex Layouts

```python
# Horizontal stack
DivHStacked(
    Button("Left"),
    Button("Right"),
    gap=2
)

# Vertical stack
DivVStacked(
    H1("Title"),
    P("Description"),
    gap=4
)

# Space between (e.g., header with title and actions)
DivFullySpaced(
    H2("Dashboard"),
    Button("Add New", cls=ButtonT.primary),
)

# Centered content
DivCentered(
    Loading(size=Size.lg),
    cls="h-screen"
)
```

### Grid Layout

```python
# Responsive grid (1 col mobile, 2 on sm, 3 on lg+)
Grid(
    Card(CardHeader(CardTitle("Card 1")), CardBody(P("Content"))),
    Card(CardHeader(CardTitle("Card 2")), CardBody(P("Content"))),
    Card(CardHeader(CardTitle("Card 3")), CardBody(P("Content"))),
    cols=3,
    gap=4
)

# Fixed columns (no responsive)
Grid(
    Card(...), Card(...),
    cols=2,
    responsive=False
)
```

### Container

```python
Container(
    H1("Page Title"),
    P("Content"),
    size="7xl"  # max-width
)
```

---

## Modal Pattern — AlpineModal

Use `AlpineModal` from `ui/patterns/modal.py` for all Alpine.js-controlled modals. It standardizes the backdrop overlay, click-outside-to-close, transitions, `x-cloak` and the dialog behaviour: the box is `role="dialog"` with `aria-modal="true"` and `aria-labelledby` naming the caller's heading (`title_id`); the shared `alpineModal` component (`static/js/skuel.js`) moves focus to the first control once the dialog is displayed, keeps Tab and Shift+Tab inside it and returns focus to the opener on close; Escape and a backdrop click run `close`. Callers add none of it.

```python
from ui.patterns.modal import AlpineModal

# Simple modal controlled by Alpine.js boolean
AlpineModal(
    H3("Confirm Delete", id="confirm-delete-title"),
    P("Are you sure you want to delete this item?"),
    Div(
        Button("Cancel", cls=ButtonT.ghost,
               **{"@click": "showConfirm = false"}),
        Button("Delete", cls=ButtonT.destructive,
               hx_delete="/api/transcriptions/delete?uid=tr_123",
               hx_target="#transcription-list"),
        cls="flex gap-2 justify-end mt-4",
    ),
    show="showConfirm",
    close="showConfirm = false",
    title_id="confirm-delete-title",
    max_width="max-w-lg",
)

# Scrollable modal with custom id
AlpineModal(
    H2(detail.title, id="detail-modal-title"),
    *detail_content,
    show="isOpen",
    close="close()",
    title_id="detail-modal-title",
    max_width="max-w-2xl",
    scrollable=True,
    id="detail-modal",
)

# Open modal
Button("Delete",
       **{"@click": "showConfirm = true"},
       cls=ButtonT.destructive)
```

**Parameters:**
- `show` — Alpine.js expression for visibility (e.g. `"isOpen"`, `"shareModal"`)
- `close` — Alpine.js expression to close (e.g. `"close()"`, `"shareModal = false"`)
- `title_id` — id of the heading inside the modal that names the dialog; unique on the page (build it from the uid when the modal repeats)
- `max_width` — Tailwind max-width class (default: `"max-w-md"`)
- `scrollable` — Whether content scrolls at 80vh (default: `False`)
- `id` — Optional DOM id

**Adopted in:** calendar (item details, not found), teaching new group, gradebook share panel, insight card, add relationship.

---

## Data Display

### Tables

**Prefer `TableFromDicts`** for data-driven tables. Pre-render components (Badge, Button) into dict values:

```python
from ui.data import TableFromDicts, TableT

def _cell_render(k, v):
    if k == "Name": return Td(v, cls="font-medium")
    return Td(v)

TableFromDicts(
    header_data=["Name", "Status", "Actions"],
    body_data=[
        {
            "Name": "Task 1",
            "Status": Badge("Active", variant=BadgeT.success),
            "Actions": Button("Edit", cls=ButtonT.ghost, size="xs"),
        },
        {
            "Name": "Task 2",
            "Status": Badge("Pending", variant=BadgeT.warning),
            "Actions": Button("Edit", cls=ButtonT.ghost, size="xs"),
        },
    ],
    body_cell_render=_cell_render,
    cls=(TableT.striped,),
)
```

Manual `Table(Thead(...), Tbody(...))` is only needed for non-data-driven layouts (hardcoded rows, dynamic column counts, headerless tables). The one sanctioned case in the tree: `ui/patterns/relationships/alternatives_grid.py` — a transposed comparison grid whose column headers are the entities themselves (one `Th` per alternative), so rows are attributes rather than records and `TableFromDicts`' dict-per-row model cannot express it.

---

## Loading States

```python
# CSS-only spinner — no variant param; use size to control dimensions
Loading()              # md (default)
Loading(size=Size.sm)
Loading(size=Size.lg)

# HTMX loading indicator
Button("Save",
       cls=ButtonT.primary,
       hx_post="/settings/save",
       hx_indicator="#loading")

Div(Loading(size=Size.sm), id="loading", cls="htmx-indicator")
```

---

## SKUEL-Specific Patterns

### Activity Domain Card

```python
def TaskCard(task: Task) -> Any:
    """Render a task card with status and actions."""
    return Card(
        CardBody(
            DivFullySpaced(
                CardTitle(H4(task.title)),
                Badge(task.status.value, variant=_status_badge(task.status)),
            ),
            P(task.description or "No description", cls="text-muted-foreground text-sm"),
            DivHStacked(
                Badge(task.priority.value, variant=_priority_badge(task.priority)),
                Span(f"Due: {task.due_date}", cls="text-xs text-muted-foreground/50") if task.due_date else None,
                gap=2
            ),
        ),
        CardFooter(
            Button("Edit", cls=ButtonT.ghost, size="sm",
                   hx_get=f"/tasks/edit?uid={task.uid}", hx_target="#modal"),
            Button("Complete", cls=ButtonT.primary, size="sm",
                   hx_post=f"/api/tasks/{task.uid}/status", hx_vals='{"status": "completed"}',
                   hx_target=f"#task-{safe_id(task.uid)}", hx_swap="outerHTML"),
            cls="justify-end gap-2",
        ),
        cls=f"border-l-4 {_priority_border(task.priority)}"
    )
```

### Empty State

**Location:** `/ui/patterns/empty_state.py`

Adopted across ~75 usages in ~38 files (Activity Domains, Curriculum, Study, Admin, Finance, Teaching, Explore, Search, Notifications, Insights, Profile, etc.). No hand-rolled empty states remain.

```python
from ui.patterns.empty_state import EmptyState

# Primary list view — full CTA
EmptyState(
    title="No tasks found",
    description="Create one to get started!",
    action_text="Create task",
    action_href="/tasks",
)

# Secondary section — title only
EmptyState(title="No feedback yet")

# With icon
EmptyState(title="No habits for today!", icon="🎉")
```

**Usage rules:** Primary list views get full CTA. Secondary sections get title only. Tiny inline indicators (sidebar `<li>`, analytics cards) stay as `P()` — `EmptyState`'s centred title block is too heavy for compact contexts. `EmptyState` pads none of its edges: what holds it spaces it (the page shell at a body's edge, a card's padding inside a card).

### Learning Loop Fragments (PathStep Detail)

**Location:** `ui/learning_loop/` — shared exercise status helpers + the PathStep submissions renderer.

The PS detail page (`ui/explore/ps_detail.py`, `_learning_loop_section`) HTMX-loads two of the `/learning-loop/ps/{ps_uid}/*` fragment routes for a signed-in user: `/exercises` and `/submissions-and-feedback` (`create_learning_loop_fragment_routes` in `learning_loop_routes.py`). Renderers in `ui/learning_loop/`:

- `exercise_status.py` — `render_exercise_list()`, the pill (`ExerciseStanding`, its words in `EXERCISE_STANDING_WORDS`), action links with `from_ps` context. Shared with Library exercises tab (`/library/exercises`).
- `submissions_section.py` — `render_ps_submissions_and_feedback()` (what the fragment returns): one list of the learner's turn-ins on the step's exercises, a stacked row each — the newest turn-in on an exercise wears the pill's badge (`exercise_standing_badge`), every other "Earlier version" — with one plain-text line per report (`REPORT_OUTCOME_WORDS`, keyed by `AssessmentOutcome`, in `report_words.py` — the report page's header outcome badge reads the same table) and, past ten on an exercise, a line opening its exchange.

---

## Common Anti-Patterns

### Don't Use Raw `H1()`/`H2()` for Page Headers

Page and section headers must use `PageHeader()` — not raw `H1()`/`H2()` with ad-hoc Tailwind classes. This ensures consistent typography (`text-2xl font-bold text-foreground`), spacing (`mb-8`), and subtitle/actions layout across all pages.

```python
# BAD: Hand-rolled header with inconsistent styling
H1("Pathways Dashboard", cls="text-3xl font-bold text-primary")
P("Track your learning journey", cls="text-lg text-muted-foreground mt-2")

# GOOD: PageHeader with consistent styling
PageHeader("Pathways Dashboard", subtitle="Track your learning journey")

# GOOD: PageHeader with right-aligned actions
PageHeader("Invoices", actions=Span(f"{count} total", cls="text-sm text-muted-foreground"))
```

**Skip PageHeader for:** error page headings inside Cards (use `CardHeader(CardTitle(...))`), modal titles, sub-section headings within CardBody, and genuinely custom layouts with badges/progress indicators below the title.

### Use Semantic Card Structure — Never Raw H2/H3 Inside Card()

Card titles must use `CardHeader(CardTitle(...))` — never raw `H2()` or `H3()` directly inside `Card()`:

```python
# CORRECT — semantic SKUEL card structure
Card(
    CardHeader(CardTitle("Learning Overview")),
    CardBody(content),
)

# WRONG — bypasses CardHeader/CardTitle styling
Card(
    H2("Learning Overview", cls="text-xl font-semibold mb-4"),
    content,
    cls="bg-background shadow-sm p-6",
)
```

Import from `ui.components`: `Card, CardBody, CardHeader, CardTitle` (M5 ✅). Base padding and background are built into the component classes — add layout-only classes like `mb-6` to `Card()`. Each part (`CardHeader`, `CardBody`, `CardFooter`) pads all four sides; a body or footer directly after another part drops its top, because that part's bottom padding already spaces them. A padding class in a part's `cls` that compiles before the part's own `p-6` (`p-4`, `p-5`, …) never applies, and the guard refuses it by reading `output.css`'s order (`tests/unit/ui/test_card_part_padding.py`).

**Adoption status:** All card titles across ~12 files use semantic `CardHeader(CardTitle(...))`. Zero raw H2/H3 inside Card.

### Don't Use Raw `A()` for Action CTAs

Action links (Submit, View Report, Download, View all) must use `ButtonLink()` — not raw `A()` with ad-hoc Tailwind. Raw `A()` is reserved for entity title links, breadcrumbs, sidebar navigation, and inline contextual text links (e.g. links inside a paragraph sentence).

**Data-sourced hrefs must pass `safe_external_url()`** (`ui/primitives.py`): any URL that originates from stored data (e.g. Resource `source_url` from vault descriptors) is scheme-allowlisted to http/https before reaching an `href` — a `javascript:`/`data:` value renders as plain text instead of a link (stored-XSS class, Kody #502). Hardcoded route paths don't need it.

**Adoption status:** Used across ~45 files. No raw `A()` action CTAs remain.

```python
# BAD: Ad-hoc styled text link for a CTA
A("Submit →", href="/submissions/submit", cls="text-xs text-primary hover:underline")

# GOOD: ButtonLink with semantic style (cls=) + geometry (size=)
ButtonLink("Submit →", href="/submissions/submit", cls=ButtonT.primary, size="sm")
```

**ButtonLink style/size convention:**

| Action Type | `cls` | `size` | Examples |
|---|---|---|---|
| Primary CTA | `ButtonT.primary` | `"sm"` | Submit, Start Ingestion |
| View/Navigate | `ButtonT.ghost` | `"sm"` | View Report, Download, Back |
| "View all" section links | `ButtonT.ghost` | `"xs"` | View all →, See all |

### Don't Use Raw `Span()` for Status Badges

All status/category pill badges must use `Badge()`, `StatusBadge()`, or `PriorityBadge()` from `ui/feedback` — not raw `Span()` with hand-rolled Tailwind color classes. This ensures consistent sizing (`inline-flex items-center rounded-full border font-medium`), spacing, and color semantics. No hand-rolled `Span()` status or count pill remains — all use `Badge()`/`StatusBadge()`/`PriorityBadge()` (including finance health tier and invoice status, explore type pills, teaching status, the knowledge-health readiness pill, the perception-gap pills). One coloured tag is still hand-rolled: the Explore reading plan's capability label (`ui/explore/reading_plan.py`), a square-cornered monospace tag — a shape `Badge` does not render. `tests/unit/ui/test_status_pills_are_badges.py` pins each converted pill to `Badge()`.

```python
# BAD: Hand-rolled badge with duplicated CSS
Span("Submitted", cls="bg-blue-100 text-blue-800 border border-blue-200 text-xs font-medium px-2 py-0.5 rounded-full")

# GOOD: StatusBadge for EntityStatus values (canonical colors from EntityStatus.get_badge_class())
StatusBadge("submitted")

# BAD: Custom color dict mapping statuses to Tailwind classes
_STATUS_COLORS = {"active": "bg-green-100 ...", "blocked": "bg-red-100 ..."}
Span(label, cls=_STATUS_COLORS[status])

# GOOD: Badge with variant for non-EntityStatus categories
Badge("Feedback Available", variant=BadgeT.success, size=Size.sm)
Badge("Revision Requested", variant=None, cls="bg-amber-100 dark:bg-amber-400/10 text-amber-800 dark:text-amber-300 border-amber-200 dark:border-amber-400/30", size=Size.sm)
```

**Badge selection convention:**

| What you're displaying | Component | Example |
|---|---|---|
| EntityStatus value (active, submitted, completed, ...) | `StatusBadge(status)` | `StatusBadge("active")` |
| Priority value (high, medium, low, ...) | `PriorityBadge(priority)` | `PriorityBadge("high")` |
| Priority on an Activity card (inline-editable) | `PriorityBadgeDropdown(...)` from `ui/activities/_shared` | `PriorityBadgeDropdown(task.uid, "high", domain="tasks", singular="task")` |
| Category/type label with a BadgeT color match | `Badge(label, variant=BadgeT.xxx)` | `Badge("Ku", variant=BadgeT.accent)` |
| Category/type label with a custom color | `Badge(label, variant=None, cls="...")` — the light fill with its dark twin | `Badge("Path Step", variant=None, cls="bg-teal-100 dark:bg-teal-400/10 ...")` |

### Don't Hand-Roll Stat Grids

Statistics grids must use `StatsGrid()`/`StatItem()` from `ui/patterns/stats_grid.py` — not raw `Div()` + grid + Tailwind stat layouts. This ensures consistent card styling, trend indicators, and responsive column behavior.

```python
# BAD: Hand-rolled stat grid with duplicated layout
Div(
    Div(P("Total"), P("42", cls="text-2xl font-bold"), cls="bg-background p-4 rounded-lg"),
    Div(P("Active"), P("18", cls="text-2xl font-bold"), cls="bg-background p-4 rounded-lg"),
    cls="grid grid-cols-3 gap-4",
)

# GOOD: StatsGrid with StatItem frozen dataclass
StatsGrid([
    StatItem(label="Total", value="42"),
    StatItem(label="Active", value="18", trend="up"),
], cols=2)
```

**Adoption status:** Used across ~16 files (insights, pathways, analytics, finance, admin). No hand-rolled stat grids remain.

### Don't Hand-Roll Modals

All Alpine.js-controlled modals must use `AlpineModal()` from `ui/patterns/modal.py` — not raw `Div()` with manual backdrop, `fixed inset-0`, and onclick handlers. `AlpineModal` standardizes backdrop overlay, click-outside-to-close, `x-cloak`, transitions and the dialog role, Escape and focus handling (see § Modal).

```python
# BAD: Hand-rolled modal with manual DOM removal
Div(
    Div(
        Div(*content, cls="bg-background rounded-lg p-6 max-w-md"),
        cls="fixed inset-0 flex items-center justify-center bg-black bg-opacity-50 z-50",
        onclick="if(event.target === this) document.getElementById('my-modal').remove()",
    ),
    id="my-modal",
)

# GOOD: AlpineModal with Alpine.js state
AlpineModal(
    H3("Details", id="details-title"),
    *content,
    show="isOpen",
    close="isOpen = false",
    title_id="details-title",
    max_width="max-w-md",
)
```

**For HTMX-inserted modals** (server returns modal HTML), use the auto-open pattern:

```python
Div(
    AlpineModal(H2(title, id="my-modal-title"), *content, show="open",
        close="open = false; $nextTick(() => document.getElementById('my-modal')?.remove())",
        title_id="my-modal-title", max_width="max-w-2xl", scrollable=True),
    x_data="{ open: true }",
    id="my-modal",
)
```

**Adoption status:** Six call sites (calendar ×2, teaching, gradebook sharing, insights, lateral relationships). No hand-rolled Python modals remain.

### Don't Hand-Roll Raw Utility Classes on Wrappers

```python
# BAD: Redundant - the Button component already encodes its own Tailwind classes
Button("Click", cls="bg-blue-600 text-white px-4 py-2 rounded")

# GOOD: Use the variant enum
Button("Click", cls=ButtonT.primary)
```

### Import Components from `ui.components`

```python
# GOOD: Import from SKUEL's pure-Tailwind component layer (ADR-071)
from ui.components import Button, ButtonT, Card, CardBody
from ui.primitives import ButtonLink  # A() wrapper for button-styled nav links

# BAD: monsterui no longer exists — this import fails
# from monsterui.franken import Button, ButtonT
```

### Do Use Tailwind for Custom Styling

```python
# GOOD: Tailwind for layout customization
Card(
    CardBody(...),
    cls="mt-4 hover:shadow-lg transition-shadow"
)
```

### Do Add `cls` for Additional Classes

```python
# GOOD: Extra classes via cls parameter (Button merges style + extras into one cls)
Button("Full Width", cls=f"{ButtonT.primary} w-full")
Badge("New", variant=BadgeT.error, cls="animate-pulse")
```

---

## Responsive Patterns

### Mobile-First Grid

```python
Grid(
    Card(...), Card(...), Card(...),
    cols=3,  # 1 on mobile, 2 on sm, 3 on md+
    responsive=True  # Default
)
```

### Hide/Show by Breakpoint

```python
# Show only on mobile
Div(..., cls="lg:hidden")

# Hide on mobile, show on desktop
Div(..., cls="hidden lg:block")
```

### Sidebar for Navigation

Use `SidebarPage` from `ui/patterns/sidebar.py` for all sidebar pages. Desktop: collapsible fixed sidebar. Below lg: the section nav — a scrolling `<nav>` list of the same links.

---

## Activity Domain UI Error Handling Pattern

*Added: 2026-01-24*

**Core Principle:** "Result[T] propagation, visible error banners"

All Activity domain UI routes (Tasks, Goals, Habits, Events, Choices, Principles) are
generated by `create_activity_ui_routes()` (`adapters/inbound/activity_ui_factory.py`), so
a failed fetch renders a banner in the fragment's slot instead of an empty list — one
implementation for all six. The live code and its excerpt are in
[ERROR_HANDLING.md § Layer 4](ERROR_HANDLING.md#layer-4-ui-routes-activity-domains).

### Benefits

1. **User-visible errors** - Clear error messages instead of empty lists
2. **Safe to show** - the banner renders the error's user-facing `display_message`; the factory
   passes no `technical_details`, so no internal detail reaches the page
3. **Consistency** - one factory renders every Activity domain's error state

### Implementation Status

**Activity Domains:** all six, through the one factory above.

**Non-Activity Domains** (render_error_banner standardized, 2026-03-18):

| Domain | Status | Notes |
|--------|--------|-------|
| Teaching | ✅ Complete | 10 error sites, fixed `.is_ok` → `.is_error` (SKUEL003) |
| Study | ✅ Complete | 12 error sites, HTMX fragments preserve target `id` |
| KU | ✅ Complete | Error banner vs empty state distinction |
| Admin | ✅ Complete | Per-section warning banners via `tuple[data, bool]` helpers |
| Insights | ✅ Complete | Error state with load-more pagination |
| Analytics | ✅ Complete | the result fragment's refusals → `render_inline_error()`; the alignment and weekly-summary pages' failures → `render_error_banner` in the page shell; PageHeader adopted |
| LifePath | ✅ Complete | a refused vision is its form again with `render_error_banner` and the learner's text, swapped in where the form was; a refused designation is the banner and the way back, swapped in for the recommendations block; neither door answers a POST with a page; PageHeader adopted |
| Calendar | ✅ Complete | Custom `Html(Head, Body)` wrapper → `BasePage`, PageHeader adopted |

**Shared error/fetch handling lives in the factory** (`/adapters/inbound/activity_ui_factory.py`): not-found and fetch-error states render `render_error_banner()` inside the generated fragments.

**Reference Files:**
- `/adapters/inbound/activity_ui_factory.py` - the Activity pattern (each `{domain}_ui.py` is its config)
- `/adapters/inbound/teaching_ui.py` - Section pattern: `/teaching/students` landing → child pages with the teaching sidebar (`ui/teaching/nav.py`) + nested student hub at `/teaching/students/{uid}` (BasePage, HTMX preview blocks) → student submissions with Alpine section sidebar. All HTML construction delegated to `ui/teaching/` — routes only do auth + service call + delegation.
- `/adapters/inbound/user_entry_ui.py` - HTMX fragments with error banners
- `/adapters/inbound/admin_dashboard_ui.py` - Per-section partial failure banners via `tuple[data, bool]` helpers
- `/adapters/inbound/insights_ui.py` - Error state with pagination

### Activity Domain Detail Page Pattern

All 6 Activity Domain detail pages are generated by `create_activity_ui_routes` (`adapters/inbound/activity_ui_factory.py`) from a domain's `ActivityUIConfig`; no domain writes its own detail route.

**The two routes:**
- `/{domain}/detail?uid=` — the shell, inside `render_activity_sidebar_page`. It authenticates and echoes the uid into a loading placeholder for the fragment. It reads nothing; a missing uid renders an error banner.
- `/{domain}/detail/content?uid=` — the HTMX fragment. It authenticates and makes the one read, `config.get_owned(uid, user_uid)`. A failed read goes through `refuse`, which renders the error in the fragment's slot at the status the failure earns: 404 for a foreign or missing uid, the fault's own for a backend failure.

**What a domain supplies:**
1. `get_owned` — `service.verify_ownership`, or `service.get_for_user` where the facade hydrates derived fields the page shows (Habits)
2. `detail_component(entity, connections)` — the page body, in `ui/activities/{domain}_views.py`
3. No padding on the body's outer element, and no margin at its top or bottom edge — the page shell owns the gutter (`tests/unit/ui/test_page_gutters.py`)
4. `EntityRelationshipsSection(entity_uid=..., entity_type=..., authoring=True)` in that body, for lateral relationships

**Route thinning rule:** A hand-written route handles auth + service call + layout assembly. Trivial layout glue (a `Div` wrapper, `Container`/`Spacing` tokens) may remain inline; non-trivial blocks (forms, multi-section panels, display helpers) **must** go in the domain's `ui/` package. A route file importing `Form`, `Input`, `Label`, or `Textarea` directly is a signal that HTML construction is leaking into routing: extract those blocks to a `render_*` function.

**Business logic extraction rule (ADR-044):** Raw Cypher queries, domain filtering/sorting, and workflow bucketing must not live in route or UI view files. Cross-domain connection fetching runs below the hexagonal boundary in `ConnectionFetchBackend` (`adapters/persistence/neo4j/connection_fetch_backend.py`), behind the `ConnectionFetchOperations` port — UI factories receive the port as `ActivityUIConfig.backend` and call `config.backend.fetch_entity_connections(NeoLabel.from_entity_type(config.entity_type), uids)`; what a page shows is the registry's page views (`page_heading`, ADR-090 §2). An Activity list's groups, facets and sort orders are declared once per domain as a `ListView` (`core/utils/activity_list_views.py`) and read by the list page, its stat tiles and the facade alike. Domain predicate methods (`is_overdue()`, `is_identity_habit`, `is_upcoming()`, `is_today()`, `is_deadline_past()`) live on domain models, not as UI helpers.

**Teaching UI as canonical example:** `ui/teaching/forms.py` holds the review actions — `render_review_actions()` (the one action rule) over `render_feedback_submission_form()`, `render_revision_request_form()` and `render_waiting_actions()` — plus `render_submission_metadata()` and `render_form_responses_section()`; `ui/teaching/detail.py` composes them into `render_review_body()`, which the review page and the per-student panel both render. The review routes build no form themselves. Dict→dataclass converters live in `ui/teaching/types.py`; submission bucketing lives in `TeacherOrchestrator.get_bucketed_student_submissions()`.

**Exercises UI as second example:** `ui/exercises/detail.py` holds `render_exercise_student_detail()` and `ui/exercises/inline_form.py` the inline form; `exercises_ui.py` is pure auth + service call + delegation.

**Explore UI:** `ui/explore/cards.py` holds `render_explore_card()` and `render_explore_search_panel()`. Filtering and sorting are no longer a UI concern at all — the former `filters.py` module went when `/explore/library` was consolidated onto `SearchRouter.faceted_search`. Sidebar data aggregation moved to `ExploreOrchestrator.get_sidebar_data()`. `render_explore_sidebar_page()` accepts pre-fetched `sidebar_data: dict[str, Any] | None` instead of raw services.

**LifePath UI:** `ui/lifepath/` — `dashboard.py` (dashboard content + daily focus), `vision.py` (vision form + recommendations page), `alignment.py` (the alignment page: the 5-dimension breakdown, then the path's steps by substance band and where the practice comes from), `nav.py` (sidebar items + page wrapper). `lifepath_ui.py` is ~175 lines — pure auth + service call + delegation.

**Askesis UI:** `ui/askesis/` — `welcome.py` (centered welcome + chat form), `chat.py` (message bubbles), `settings.py` (settings form), `nav.py` (sidebar items + page wrapper). Dissolved `AskesisUI` class. `askesis_ui.py` is ~168 lines.

**Activity Review UI:** `ui/activity_review/` — `cards.py` (queue items + snapshot domain cards), `forms.py` (snapshot form + feedback form with Script sync), `types.py` (domain choices config), `nav.py` (sidebar). `activity_review_ui.py` is ~266 lines.

**Analytics UI:** `ui/analytics/` — `dashboard.py` (dashboard + period fields + the result card with its download link), `domain_metrics.py` (7 per-domain metric renderers), `life_summary.py` (weekly cross-layer summary). `adapters/inbound/analytics_ui.py` holds the routes and their query readers.

**Ingestion UI:** `ui/ingestion/` — `dashboard.py` (form groups, ingestion cards, results display + JS handlers). `ingestion_ui.py` is ~59 lines — pure admin auth + delegation.

**System UI:** `ui/system/` — `landing.py` (login landing page with hero + form), `error_pages.py` (the Page Not Found page and the pages at 403 and 405, one builder: the page shell, a heading, one line, Go Home and — for 404 and 405 — Search; no address and no role named). No route serves them: the status handlers draw them for a page navigation (`adapters/inbound/status_pages.py`, see [ERROR_HANDLING.md § Status handlers](ERROR_HANDLING.md#status-handlers-what-a-raised-refusal-is-answered)). `system_ui.py` — `/` is a 303 to `/today` for every authenticated role, the landing for anyone else.

**Reference:** the detail routes in `create_activity_ui_routes` (`adapters/inbound/activity_ui_factory.py`).

**Shared metadata helper:** All 6 detail views use `MetadataField(label, *value)` from `ui/activities/_shared.py` for label+value pairs in metadata grids, schedule sections, philosophical context, etc. Accepts variadic children for complex values (stars + score, lists, links).

```python
from ui.activities._shared import MetadataField
# Simple
MetadataField("Due Date", Span(str(task.due_date), cls=due_cls))
# Complex (multiple children)
MetadataField("Satisfaction",
    Span(stars, cls="text-warning text-xl"),
    Span(f" {score}/5", cls="text-muted-foreground text-sm"),
)
```

**Domain-specific content (preserved during harmonization):**
- **Choices** — Options listing, "Make Decision" button (when pending), conditional "Add Option", priority/domain/type metadata badges
- **Principles** — Strength indicator, reflection cards, "View History"/"View All" HTMX fragment swaps (uses `id="view-content"` on content wrapper)
- **Goals** — Confidence bar, guidances, target date, progress tracking

**What was removed:**
- `GoalUIComponents.render_goal_detail()` — inlined into `goals_ui.py` route handler
- `PrinciplesViewComponents.render_principle_detail()` — inlined into `principles_ui.py` route handler
- Duplicate `/choices/{uid}` route (`view_choice`) — removed in favor of existing `choice_detail_view`

---

## Activity Domain Filtered List Queries

*Added: 2026-01-24 | Updated: 2026-03-13 (single-fetch architecture — 1 query per page load)*

**Core Principle:** "One query per page load; compute stats and apply filters in Python from the fetched set"

### Problem: Multiple Redundant Queries

**Before:** Each page load ran 2-4 separate Neo4j queries — a Cypher COUNT for stats, a filtered entity fetch, and (for Tasks) two additional queries for project/assignee dropdown lists. These were parallelized with `asyncio.gather()` but still hit the database multiple times.

### Solution: Single-Fetch `get_filtered_context()` with `FilteredContextProvider` Protocol

The six Activity facades plus `PsService` and `LpService` expose `get_filtered_context()` returning `Result[ListContext]`, satisfying the `FilteredContextProvider` protocol. Each facade delegates to a shared skeleton (`build_filtered_context()` in `core/services/filtered_context.py`) with a domain-specific stats callable and the domain's `ListView`.

```python
# Shared skeleton orchestrates: fetch → stats → select (group, facets, sort) → return
# The words it answers are the list's declaration: TASK_LIST_VIEW (core/utils/activity_list_views.py)
async def get_filtered_context(
    self, user_uid, *, project=None, assignee=None, due_filter=None,
    status_filter=TASK_LIST_VIEW.default_group, sort_by=TASK_LIST_VIEW.default_sort,
):
    async def fetch_all():
        return await self.core.get_all_for_user(user_uid)

    return await build_filtered_context(
        fetch_all,
        _compute_task_stats,
        TASK_LIST_VIEW,
        group=status_filter,
        sort_by=sort_by,
        facets={"project": project, "assignee": assignee, "due": due_filter},
        compute_metadata=_compute_task_metadata,  # Tasks only: projects/assignees
    )
```

**One declaration per list (`ListView`, `core/utils/list_view.py`):** a list's *groups* (the Status tabs: `active`, `completed`, `overdue`, …), its *facets* (parameters that narrow a group: `priority`, `category`, `strength`, …), its *sort orders*, and the default group and order. The six Activity declarations (`TASK_LIST_VIEW` … `PRINCIPLE_LIST_VIEW`) live in `core/utils/activity_list_views.py`; three readers share each one, so they cannot disagree about what "active" means:

| Reader | Reads |
|--------|-------|
| The list page (`activity_ui_factory.py`) | `view.page_params(*page_facets)` for its query string, `view.select_page(items, params)` for the rows |
| The stat tiles (`core/utils/activity_stats.py`) | `view.count(items, group)` / `view.count_facet(...)` — a tile counts the rows its tab lists |
| The facade's `get_filtered_context()` | `view.select(items, group=, sort_by=, facets=)` through `build_filtered_context()` |

**Every item is under exactly one of three tabs** (the declaration's `stages`): `active` is a status that is not terminal, `completed` is COMPLETED, `closed` is cancelled, failed or archived (`EntityStatus.is_closed()`). A paused or postponed item stays under Active, wearing its status badge; nothing is listed under All alone. Principles have no completed status (two stages); Choices use `pending` / `decided` / `closed`. The remaining groups (`overdue`, `on_track`, `today`, `keystone`, …) are views across the stages. `ListView.stage_of(item)` raises on an item outside the division; `tests/unit/utils/test_activity_list_views.py` walks every legal status through it.

A word named in code that the declaration does not hold is a `KeyError`; a word arriving with a request that names nothing narrows nothing (unknown group → every item, unknown order → the default order). The filter bar (`ui/activities/filter_bar.py`) takes its defaults from the same declaration. Held by `tests/unit/ui/test_activity_tiles_count_their_tabs.py` (each linked tile's number equals the rows its link lists; the filter bar offers only declared words).

**`FilteredContextProvider` protocol** (`core/ports/filtered_context_protocols.py`): Common params `user_uid`, `status_filter`, `sort_by`. The one caller is the daily plan (`DailyPlanningMixin._query_domain_stats`), through the protocol, for `stats`. No route calls it: the Activity list pages fetch with their config's `get_all` and select through the same `ListView`.

**`ListContext` TypedDict** (`core/ports/query_types.py`): `entities` (filtered list), `stats` (dict[str, int | float] — guaranteed `total` + `active` per `BaseStats` contract), `metadata` (dict[str, Any], optional).

**Metadata**: Tasks returns `projects`/`assignees`; Principles, Goals, Habits return `categories` (derived from domain enums — `PrincipleCategory`, `_GOAL_CATEGORIES`, `HabitCategory`). No caller reads `metadata` today; create forms import the enum directly.

**Consuming a `ListContext`:** `ctx["entities"]` and `ctx["stats"]` are always present; `metadata` is optional (the TypedDict is `total=False` and `build_filtered_context()` only sets it when a `compute_metadata` callable is passed), so read it as `ctx.get("metadata", {})`. `entities` is typed `list[Any]`, so annotate at the call site to narrow: `tasks: list[Task] = ctx["entities"]`.

**Module-level helpers** (Python-side, in each `*_service.py` facade file):
- `_compute_{domain}_stats(entities)` — stats from full set (every provider; guaranteed `total` + `active`)
- `_compute_task_metadata(all_tasks)` — Tasks: project/assignee lists
- `_compute_principle_metadata`, `_compute_goal_metadata`, `_compute_habit_metadata` — categories from enums

**Curriculum providers:** `PsService` and `LpService` declare their own private `ListView` (`_PS_LIST_VIEW`, `_LP_LIST_VIEW`) in the facade file — no page reads them. Shared sort keys (`get_event_sort_datetime()`, `get_sequence_attr()`, `get_task_urgency()`, …) live in `core/utils/sort_functions.py`.

**Intelligence integration:** `UserContextIntelligence.filtered_providers` dict maps domain names to `FilteredContextProvider` facades, enabling on-demand per-domain queries. UserContext is the broad snapshot; `get_filtered_context()` is the zoom lens.

**Tests:** `tests/unit/utils/test_list_view.py` (the generic), `tests/unit/utils/test_activity_list_views.py` (what each group, facet and order holds), `tests/unit/services/activity/test_filtered_context_reads_the_list_view.py` (each facade answers in the page's words).

### Typed Context Methods (Non-Activity Domains)

Domains outside the Activity pattern use the same principle — service methods return typed context dicts, routes stay thin:

**Finance** (`FinanceService`): 4 typed context methods (`get_dashboard_context`, `get_budgets_context`, `get_reports_context`, `get_analytics_context`) return domain-specific `TypedDict`s (`FinanceDashboardContext`, etc.). Defined in `core/services/finance_service.py`.


**Insights** (`insights_ui.py`): `insights_dashboard` and `load_more_insights` parse their filters through one reader (`parse_active_insight_filter`, shared with `GET /api/insights/active`) and pass them to `InsightStore.get_active_insights`, which filters and pages in Cypher; `_load_more_query()` carries the filters to the next page.

**Pattern:** Routes should only do: authenticate → parse → call service → handle error → render. Data assembly, computation, and reshaping belong in service methods. Entity filtering/sorting is the domain's `ListView` declaration (`core/utils/activity_list_views.py`), not UI view code. Cross-domain connection fetching lives below the boundary in `ConnectionFetchBackend` (behind the `ConnectionFetchOperations` port), not in route files — what it reads is the registry's page views (ADR-090 §2).

### Route-Level Conventions

*Updated: 2026-09-30*

Module-level helpers keep route handlers thin. The form readers in `form_helpers.py`:

| Helper | Purpose | Callers |
|--------|---------|---------|
| `parse_form_body(request, Model)` | The whole form validated into its Pydantic request model, as a `Result` | `activity_ui_factory` (the create / edit forms of the 6 Activity Domains), `activity_reports_ui`, `settings_routes`; the API modules `exercises_api`, `teaching_api`, `user_pins_api` |
| `posted_form_values(request, Model)` | What a form posted for each field of the model, as text — the values a refused submit's form shows back (`FormFill.values`) | `activity_ui_factory` |
| `safe_form_string()`, `safe_form_bool()` | One raw field, typed `str \| UploadFile \| None`, read with a default | `auth_ui`, `lifepath_ui`, `askesis_ui` |

```python
# Route handler stays thin (tasks_ui.py, abridged):
parsed = await parse_form_body(request, TaskCreateRequest)
if parsed.is_error:
    return ...  # the form's block again under render_error_banner(...), for htmx's swap
result = await tasks_service.core.create_task(parsed.value, user_uid)
```

### Form Validation Pattern

**Principle:** Pydantic is the sole validation layer. Do not duplicate field constraints in manual functions.

Field-level constraints (`min_length`, `max_length`, required) live on the request model. Cross-field rules use `@model_validator`. Route handlers catch `PydanticValidationError` and render a user-friendly error banner — no 500s reach the user.

```python
# core/models/task/task_request.py
from pydantic import model_validator

class TaskCreateRequest(CreateRequestBase):
    title: str = Field(min_length=1, max_length=200)
    scheduled_date: date | None = None
    due_date: date | None = None

    @model_validator(mode="after")
    def validate_due_after_scheduled(self) -> "TaskCreateRequest":
        """Cross-field rule: due date must not precede scheduled date."""
        if self.due_date and self.scheduled_date:
            if self.due_date < self.scheduled_date:
                raise ValueError("Due date cannot be before scheduled date")
        return self
```

Pydantic errors surface as banners — route handlers catch validation errors:

```python
except PydanticValidationError as e:
    first_error = e.errors()[0]
    field = str(first_error["loc"][-1]) if first_error.get("loc") else None
    msg = first_error.get("msg", "Validation error")
    return render_error_banner(f"{field}: {msg}" if field else msg)
```

**Anti-pattern (eliminated March 2026):** `validate_*_form_data()` functions that duplicated constraints already enforced by Pydantic. These created two sources of truth and introduced bugs (e.g. `validate_principle_form_data` said `max_length=200` while `PrincipleCreateRequest` correctly said `max_length=100`).

### Type Protocols for FastHTML

**Pattern:** Add Protocol types for better type safety:

```python
from typing import Protocol

class RouteDecorator(Protocol):
    """Protocol for FastHTML route decorator."""
    def __call__(self, path: str, methods: list[str] | None = None) -> Any:
        ...

class Request(Protocol):
    """Protocol for Starlette Request (lightweight type hint)."""
    query_params: dict[str, str]
    headers: _HeadersLike
    method: str
    url: _URLLike
    path_params: dict[str, str]
    client: _ClientLike | None
    async def form(self) -> _FormDataLike: ...
    async def json(self) -> Any: ...
```

### Implementation Status

All 6 Activity domains refactored (2026-01-24):

| Domain | Orchestrator | Pure Functions | Validation | Status |
|--------|--------------|----------------|------------|--------|
| Tasks | 90 → 18 lines (80%) | 3 | ✅ | ✅ Complete |
| Goals | 56 → 25 lines (55%) | 3 | ✅ | ✅ Complete |
| Habits | 55 → 25 lines (55%) | 3 | ✅ | ✅ Complete |
| Events | 90 → 18 lines (80%) | 4 | ✅ | ✅ Complete |
| Choices | 59 → 18 lines (69%) | 3 | ✅ | ✅ Complete |
| Principles | 87 → 31 lines (64%) | 4 | ✅ | ✅ Complete |

**Results:**
- **437 lines** monolithic code → **135 lines** orchestration + **302 lines** pure helpers
- **18+ testable functions** created (no async/mocking needed)
- **67% average** complexity reduction

### Testing Strategy

Pure functions are now unit-testable:

The one helper here that is real is `compute_task_stats`, which was extracted out of
the UI layer entirely and now lives in `core/utils/activity_stats.py`, returning a frozen
`TaskStats` rather than a dict. The rest of this block is **illustrative shape**, not
current API — `apply_task_filters` and `TaskCreateRequest` name no live symbol.

```python
from core.utils.activity_stats import TaskStats, compute_task_stats

def test_compute_task_stats_empty_list():
    assert compute_task_stats([]) == TaskStats(total=0, active=0, completed=0, overdue=0)

def test_apply_task_filters_status():
    tasks = [Mock(status=EntityStatus.COMPLETED), Mock(status=EntityStatus.ACTIVE)]
    filtered = apply_task_filters(tasks, status_filter="active")
    assert len(filtered) == 1

def test_task_create_request_empty_title():
    with pytest.raises(ValidationError):
        TaskCreateRequest(title="")

def test_task_create_request_due_before_scheduled():
    with pytest.raises(ValidationError, match="Due date cannot be before scheduled date"):
        TaskCreateRequest(
            title="My task",
            scheduled_date=date(2026, 3, 10),
            due_date=date(2026, 3, 5),
        )
```

### Cross-Domain Consistency Tests

`tests/unit/ui/test_cross_domain_consistency.py` verifies that all 6 activity domain views and 4 hub pages use shared components consistently. No DB, no mocks — renders components and checks output.

| Test Class | What It Catches |
|------------|----------------|
| `TestImportConsistency` | Dropped import of PageHeader, EmptyState, StatsGrid, or EntityRelationshipsSection |
| `TestEmptyStateConsistency` | `*List([])` replaced with bare `Div("No items")` instead of `EmptyState(...)` |
| `TestStatsBarConsistency` | `*StatsBar([])` using custom layout instead of `StatsGrid` |
| `TestDetailViewConsistency` | Detail view missing PageHeader or EntityRelationshipsSection |
| `TestHubPageConsistency` | Hub page (Activity, GradeBook, Library, Student) missing PageHeader |

```bash
uv run pytest tests/unit/ui/test_cross_domain_consistency.py -v
```

### Benefits

1. **Testability**: Pure functions testable without database/async
2. **Readability**: Clear separation of I/O vs computation
3. **Maintainability**: Single Responsibility Principle enforced
4. **UX**: Clear validation messages via Pydantic — caught by route handlers and rendered as error banners
5. **Type Safety**: Protocol types for FastHTML components

### Reference Files

**Complete implementations:**
- `/adapters/inbound/tasks_ui.py` - Reference (all patterns)
- All 6 Activity domain files - See `/docs/migrations/ACTIVITY_UI_CODE_QUALITY_IMPROVEMENTS_2026-01-24.md`

---

## Shared Components

All live in `/ui/patterns/` or `/ui/feedback.py`.

| Component | Purpose | Notes |
|-----------|---------|-------|
| `PageHeader` | Page title + subtitle + actions (`flex-wrap` — the actions drop under the title on narrow screens) | Adopted across all 6 Activity Domain dashboards, Admin, Analytics, Calendar, LifePath, Finance, Pathways, Askesis, Form Submissions, Submissions, Settings. **Never use raw `H1()`/`H2()` for page headers.** |
| `SectionHeader` | Section titles | ~8 files. **Never use raw `H2()` for section headers outside cards.** |
| `CardHeader` / `CardTitle` | Semantic card titles from `ui/cards` | **Never use raw `H2()`/`H3()` directly inside `Card()`.** Canonical pattern: `Card(CardHeader(CardTitle("…")), CardBody(content))`. |
| `EmptyState` | Empty-list placeholder | ~75 usages across ~38 files. **Never hand-roll `Div(P("No …"))` for empty states.** |
| `CardGenerator` | THE single card component | Detail cards, list cards, teaching rows, insight cards. Supports subtitle, metadata, extra, header_badges with FT pass-through. |
| `StatsGrid` / `StatItem` | Statistics grids | ~16 files. **Never hand-roll `Div()` + grid + Tailwind stat layouts.** |
| `ButtonLink` | Action CTAs | ~45 files. **Never use raw `A()` for action links.** `ButtonT.primary` for CTAs, `ButtonT.ghost` for navigation. |
| `StatusBadge` / `Badge` / `PriorityBadge` | All badges | From `ui/feedback`. **Never raw `Span()` with hand-rolled Tailwind.** `StatusBadge` for `EntityStatus` values, `Badge` for category/type pills, `PriorityBadge` for priorities. |
| `render_error_banner` / `render_inline_error` | Accessible error states | Adopted across 25+ route files. |
| `AlpineModal` | Standardized Alpine.js modal dialog | 6 call sites. **Never hand-roll modals with raw `Div()` + `fixed inset-0` + onclick handlers.** Provides backdrop, transitions, click-outside-to-close, dialog role, focus handling and Escape. |

---

## Page Contexts

TypedDicts in `/ui/page_contexts.py` define route → UI contracts with typed entities — e.g. `TodayPageContext`, which `TodayOrchestrator.build_context()` produces and `TodayPage(ctx)` consumes (`list[Task]`, `list[Event]`, …). **NOT in `core/ports/`** — page contexts are UI concerns.

---

## Key UI Files

**Layout & navigation:**
- `/ui/layouts/base_page.py`, `/ui/layouts/navbar.py`, `/ui/layouts/nav_config.py` (the chrome's one spec)
- `/ui/settings/page.py` — the `/settings` shell (phone chrome rows first, then the preferences editor from `/ui/settings/preferences.py`)
- `/ui/patterns/sidebar.py`, `/ui/patterns/modal.py` (AlpineModal)
- `/ui/profile/shared_view.py` — the shared-with-me inbox (`/profile/shared`, the one `/profile/*` page)
- `/ui/patterns/` — `PageHeader`, `form_generator`, `card_generator`, etc.

**Explore:**
- `/ui/explore/reading_plan.py` — reading-column view for `/explore` (server-rendered; Alpine: greeting/save/disclosure/keyboard)
- `/static/js/explore-reading.js` — `exploreReading` Alpine factory
- `/ui/explore/nav.py` — graph-centered sidebar (used by `/explore/library`; KU and PS detail pages use `BasePage(CUSTOM)` with no sidebar)
- `/ui/explore/graph.py` — `ExploreGraphView` Vis.js component
- `/ui/explore/cards.py` — card rendering + search panel (library catalog)
- `/ui/explore/ku_detail.py`, `/ui/explore/ps_detail.py` — extracted from `explore_ui.py`

**Exercises & learning loop:**
- `/ui/exercises/detail.py`, `/ui/exercises/inline_form.py`
- `/ui/learning_loop/` — exercise status pills, PS submissions/feedback renderers (shared with Library)

**Teaching:**
- `/ui/teaching/nav.py`, `/ui/teaching/student_hub.py`, `/ui/teaching/types.py`

**Domain-specific UI packages (extracted from their `*_ui.py` modules):**
- `/ui/lifepath/` (dashboard, vision form, alignment)
- `/ui/askesis/` (welcome, chat, settings)
- `/ui/activity_review/` (cards, forms, nav)
- `/ui/analytics/` (dashboard, domain_metrics, life_path, life_summary)
- `/ui/ingestion/` (ingestion dashboard)
- `/ui/system/` (landing page, 404)
- `/ui/journals/` (cards, components, forms)
- `/ui/insights/` (components, filters, insight_card)
- `/ui/pathways/` (components)
- `/ui/notifications/` (cards)
- `/ui/calendar/` (components)
- `/ui/finance/` (components, invoice_views, layout, section_views, types)
- `/ui/vault/` (sync_fragments — vault sync/preview buttons, privacy wall, consent form, stats/preview/error fragments; routes stay in `vault_routes.py`)

**Sections:**
- `/ui/activities/nav.py` — Tasks+ sidebar (`ACTIVITY_SIDEBAR_ITEMS`, the one `badges=True` sidebar); `/ui/activities/badges.py` + `domain_stats_config.py` — its badge renderers and extractors
- `/ui/workbench/nav.py` — Submissions sidebar; `/ui/library/nav.py` — Library sidebar

**Shared:**
- `/ui/primitives.py` — `icon_tile`, `section_label`, `primary_btn`, `card_row`, `SelectableOptionRow`, `dropdown_menu`, `dropdown_separator`, `UploadDropzone`, `SelectedFileCard`: low-level building blocks from the /submit and Askesis UX redesigns; use these instead of duplicating class strings. `SelectableOptionRow` consolidates the icon+title+subtitle+checkmark pattern (active: `SELECTION_TINT`, hover: `hover:bg-muted` live here only). `dropdown_menu`/`dropdown_separator` are the canonical Alpine dropdown shell. `UploadDropzone`/`SelectedFileCard` are the canonical drag-drop empty/filled file-upload states.
- `/ui/page_contexts.py`, `/ui/tokens.py` (spacing/layout)
- `/core/utils/palette.py` (centralized hex colors, imported directly by core and UI)
- `/core/services/visualization_service.py` (pure Chart.js + Frappe Gantt formatter — no domain deps; import it directly from `core`). Vis.js payloads come from `LateralRelationshipService`, not from here.
- `/core/services/analytics/visualization_aggregation_service.py` (data fetching + aggregation for visualization endpoints — delegates formatting to `VisualizationService`)
- `/adapters/inbound/activity_ui_factory.py` — `ActivityUIConfig` + shared 5-route factory for all 6 Activity Domains, and `ActivityFormConfig` + `create_activity_form_routes` for their create / edit form pages (each `{domain}_ui.py` builds the two configs and delegates here); the generated shells light the domain's own Tasks+ row (`config.entity_type.plural_slug()` is the slug — Events included)

---

## See Also

- `/.claude/skills/ui-css/SKILL.md` - Tailwind + `ui.components` component reference
- `/.claude/skills/fasthtml/SKILL.md` - FastHTML framework guide
- `/.claude/skills/ui-browser/SKILL.md` - HTMX + Alpine.js for UI state
- `/docs/patterns/ERROR_HANDLING.md` - Result[T] error handling
- `/docs/migrations/ACTIVITY_UI_ERROR_HANDLING_REFACTORING_2026-01-24.md` - P0 security fixes
- `/docs/migrations/ACTIVITY_UI_CODE_QUALITY_IMPROVEMENTS_2026-01-24.md` - Pure helpers & validation

