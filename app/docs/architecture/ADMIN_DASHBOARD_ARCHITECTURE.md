---
title: Admin Dashboard Architecture
updated: 2026-12-03
status: current
category: architecture
tags:
- architecture
- admin
- ui
- dashboard
- security
related:
- ROUTING_ARCHITECTURE.md
- UNIFIED_USER_ARCHITECTURE.md
related_skills:
- ui-orchestrator
---
# Admin Dashboard Architecture

**Last Updated**: April 7, 2026 (AdminOrchestrator — resolved dependency gravity)

## Related Skills

For implementation guidance, see:
- [@chartjs](../../.claude/skills/chartjs/SKILL.md)
- [@ui-orchestrator](../../.claude/skills/ui-orchestrator/SKILL.md)

## Overview

The Admin Dashboard provides a centralized UI for system administration at `/admin`. It follows SKUEL's established UI patterns (SidebarPage, StatsGrid) while enforcing ADMIN-only access through role-based decorators.

The overview page displays quick-action cards (Users, Analytics, Finance, Ingestion) in a 3-column grid. The sidebar provides navigation to 6 sections: Overview, Users, Analytics, System, Finance, and Ingestion.

> **Note:** KU progression tracking is a pedagogical concern — accessible per-student at `/teaching/students/{uid}/submissions?tab=ku` (KU Progress section), not a sysadmin tool.

### User Management Features

The user management section (`/admin/users`) provides:

- **Users table** with inline activity counts (Tasks, Goals, Habits, KUs mastered) per user
- **User detail page** (`/admin/users/{uid}`) focused on account management:
  - **Activity Domains** — Task/Goal/Habit/Event/Choice/Principle counts with active/completed breakdowns
  - **Learning Progress** — KU viewed/in-progress/mastered counts with link to `/teaching/students/{uid}` (student hub)
  - **Session Activity** — Login and session counts
  - Links to `/teaching/students/{uid}` (student hub with HTMX preview blocks: Needs Review, Revision Requested, Completed, KU Progress)
  - Role management and account actions
- **HTMX filtering** — Role and status dropdowns update the table without page reload
- **Data source** — All stats queried via pure Cypher against Neo4j (not UserContext), following the same pattern as the Learning Dashboard

---

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         ADMIN DASHBOARD                                  │
│                         /admin/*                                         │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      SECURITY LAYER                                      │
│                                                                          │
│   @require_admin(get_user_service)                                      │
│       ↓                                                                  │
│   Validates: 1. Authenticated (401 if not)                              │
│              2. ADMIN role (403 if not)                                 │
│              3. Injects current_user into handler                       │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      UI LAYER                                            │
│                                                                          │
│   ┌─────────────────────────────────────────────────────────────────┐   │
│   │ AdminLayout (ui/admin/layout.py)                                │   │
│   │                                                                  │   │
│   │   ┌──────────────┐    ┌────────────────────────────────────┐   │   │
│   │   │   Sidebar    │    │         Main Content               │   │   │
│   │   │              │    │                                    │   │   │
│   │   │  Overview    │    │   AdminUIComponents                │   │   │
│   │   │  Users       │    │   AdminAnalyticsComponents         │   │   │
│   │   │  Analytics   │    │   AdminSystemComponents            │   │   │
│   │   │  System      │    │                                    │   │   │
│   │   │  Finance →   │    │   (from ui/admin/)        │   │   │
│   │   │  Ingestion → │    │                                    │   │   │
│   │   └──────────────┘    └────────────────────────────────────┘   │   │
│   └─────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      ORCHESTRATOR LAYER                                  │
│                                                                          │
│   AdminOrchestrator  (core/orchestrator/admin_orchestrator.py)          │
│   ├─ get_system_status()          → SystemService.get_health_status()   │
│   ├─ get_full_health_status()     → SystemService (with error guard)    │
│   ├─ get_user(uid)                → UserService.get_user()              │
│   ├─ get_users_with_activity_counts() → AdminStatsService               │
│   ├─ get_user_role_counts()       → AdminStatsService                   │
│   ├─ get_user_detail_stats(uid)   → AdminStatsService                   │
│   └─ get_analytics_data()         → AdminAnalyticsData: growth,        │
│                                      retention, role counts, activity   │
│                                      totals, search gaps/event total    │
│                                                                          │
│   user_service property           → exposed for @require_admin          │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      SERVICE LAYER                                       │
│                                                                          │
│   UserService          SystemService         AdminStatsService            │
│   ├─ list_users()      ├─ get_health_status()  ├─ get_user_detail_stats()│
│   ├─ get_user()        └─ get_health_summary() ├─ get_users_with_activity_counts()│
│   ├─ update_role()                             ├─ get_entity_system_metrics()│
│   ├─ deactivate_user()                         ├─ get_all_users_progress()│
│   └─ activate_user()                           ├─ get_user_ku_detail()   │
│                                                ├─ get_activity_entity_counts()│
│                                                └─ get_user_role_counts() │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## File Structure

```
/home/mike/skuel/app/
├── ui/admin/
│   ├── layout.py                # ADMIN_SIDEBAR_ITEMS, create_admin_page
│   ├── pages.py                 # Page trees per route + the HTMX fragments (account_fragment, …)
│   ├── views.py                 # AdminUIComponents, AdminAnalyticsComponents, AdminSystemComponents, AdminLearningComponents
│   ├── prereq_views.py          # Prerequisite-edge suggestion queue components
│   └── types.py                 # UserCardData (+ from_user)
│
├── adapters/inbound/
│   ├── admin_api.py             # API routes (/api/admin/users/*)
│   ├── admin_routes.py          # DomainRouteConfig wiring of admin_api
│   └── admin_dashboard_ui.py    # UI routes (/admin/*)
│
└── scripts/dev/bootstrap.py     # create_admin_dashboard_routes registration
```

---

## Route Structure

| Route | Method | Purpose | File |
|-------|--------|---------|------|
| `/admin` | GET | Overview dashboard | `adapters/inbound/admin_dashboard_ui.py` |
| `/admin/users` | GET | User management list | `adapters/inbound/admin_dashboard_ui.py` |
| `/admin/users/{uid}` | GET | User detail view — details, stats, the Account card | `adapters/inbound/admin_dashboard_ui.py` |
| `/admin/users/partial` | GET | HTMX filtered list | `adapters/inbound/admin_dashboard_ui.py` |
| `/admin/analytics` | GET | Analytics dashboard | `adapters/inbound/admin_dashboard_ui.py` |
| `/admin/system` | GET | System health | `adapters/inbound/admin_dashboard_ui.py` |

### Existing API Endpoints (Reused)

| Route | Method | Purpose | File |
|-------|--------|---------|------|
| `/api/admin/users` | GET | List users (JSON) | `adapters/inbound/admin_api.py` |
| `/api/admin/users/get?uid=` | GET | Get user (JSON) | `adapters/inbound/admin_api.py` |
| `/api/admin/users/role?uid=` | POST | Change role — body `{"role": …}`, JSON or form | `adapters/inbound/admin_api.py` |
| `/api/admin/users/deactivate?uid=` | POST | Deactivate — body `{"reason": …}`, optional | `adapters/inbound/admin_api.py` |
| `/api/admin/users/activate?uid=` | POST | Activate | `adapters/inbound/admin_api.py` |

The three account actions answer two callers through one door each: a JSON client
reads a JSON payload; the user detail page posts its form with `HX-Request` and reads
back the rendered account card (`ui/admin/pages.py::account_fragment`) — the card that
is the request's target, plus the header's role/status badges out of band
(`hx-swap-oob`) — with the outcome in `X-Toast-Message`. A uid no user has is the
rendered not-found refusal at 404 (`refuse`, OWNERSHIP_VERIFICATION § UI Routes); any
other failure stays the JSON error envelope, whose toast headers the page surfaces
while the card stays in place. The body is read by Content-Type (`parse_body`,
API_VALIDATION_PATTERNS § Request bodies), so the form's multipart fields and a
client's JSON reach the same Pydantic model.

---

## Component Architecture

### Admin layout (ui/admin/layout.py)

`create_admin_page(content, active_section, admin_username, title, request)` renders through
the shared `SidebarPage` (`storage_key="admin-sidebar"`, `active_page="admin"`) with the admin
section list — `SidebarItem` rows whose `icon` is a Lucide name:

```python
ADMIN_SIDEBAR_ITEMS: list[SidebarItem] = [
    SidebarItem("Overview", "/admin", "overview", icon="layout-dashboard"),
    SidebarItem("Users", "/admin/users", "users", icon="users"),
    SidebarItem("Analytics", "/admin/analytics", "analytics", icon="trending-up"),
    SidebarItem("Knowledge Health", "/admin/knowledge-health", "knowledge-health", icon="stethoscope"),
    SidebarItem("Prereq Edges", "/admin/prereq-suggestions", "prereq", icon="link"),
    SidebarItem("Transcription", "/admin/batch-transcribe", "transcription", icon="mic"),
    SidebarItem("System", "/admin/system", "system", icon="settings"),
    SidebarItem("Finance", "/finance/invoices", "finance", icon="wallet", badge_text="→", hx_attrs={"target": "_blank"}),
    SidebarItem("Ingestion", "/ingest", "ingestion", icon="folder-input", badge_text="→", hx_attrs={"target": "_blank"}),
]
# KU progress accessible per-student at /teaching/students/{uid}/submissions?tab=ku
```

### AdminUIComponents (ui/admin/views.py)

User management UI components:

| Method | Purpose |
|--------|---------|
| `render_role_badge(role)` | Color-coded role badge (admin=red, teacher=orange, etc.) |
| `render_status_badge(is_active)` | Active/Inactive status indicator |
| `render_user_status_badges(user, oob=)` | Both badges in the page header's slot; `oob=True` marks them `hx-swap-oob` for an action's response |
| `render_users_table(users)` | Dense table with activity count columns (Tasks, Goals, Habits, KUs) |
| `render_user_activity_stats(stats, uid)` | User detail stats: activity domains + learning + sessions |
| `render_account_card(user)` | The detail page's Account card: role form + activate/deactivate, id `account_card_id(uid)` — the target every account action swaps |
| `render_role_change_form(user)` | Role select + Save, posts to `/api/admin/users/role?uid=` targeting the account card |
| `render_user_stats(stats)` | Stats cards (total, by role) |
| `render_role_filter(role)` | Role filter dropdown |
| `render_status_filter(status)` | Status filter dropdown |

### AdminAnalyticsComponents

| Method | Purpose |
|--------|---------|
| `render_analytics_dashboard(data)` | The five cards, from an `AdminAnalyticsData`; a field that is None renders that card's error |
| `render_growth(growth)` | Account totals + the twelve-month table (new accounts, change, running total) |
| `render_retention(retention)` | The twelve-month presence table ("2 of 3 (67%)") |
| `render_user_distribution(stats)` | Role distribution bars |
| `render_activity_stats(activity)` | All-time task / habit / goal totals |
| `render_search_gaps(gaps, event_total)` | Zero/low-result search queue table + running `:SearchEvent` total vs the Phase-2 trigger |

### AdminLearningComponents (ui/admin/views.py)

KU learning progression components — **used by the Teaching student submissions page** (`/teaching/students/{uid}/submissions?tab=ku`), not by admin routes.

| Method | Purpose |
|--------|---------|
| `render_ku_system_metrics(metrics)` | System-wide KU stats cards (total KUs, viewed, in progress, mastered) |
| `render_user_progress_table(users)` | All-users KU progress table with mastery counts |
| `render_user_ku_summary(summary)` | Individual user KU summary cards |
| `render_user_ku_detail_list(ku_list)` | Per-KU detail table for a user (status, views, time spent) |

**AdminStatsService** (`core/services/admin_stats_service.py`):

Cross-domain aggregation queries, injected with the `CrossDomainBackend` (plus an optional `SearchEventBackend` for the discovery-analytics read side). Registered on `Services` dataclass as `services.admin_stats`.

| Method | Purpose |
|--------|---------|
| `get_user_detail_stats(user_uid)` | 14-field user stats: activity counts, learning, sessions |
| `get_users_with_activity_counts(role_filter, active_only)` | All users with task/goal/habit/KU counts for list table |
| `get_entity_system_metrics()` | Aggregate KU counts, VIEWED/IN_PROGRESS/MASTERED totals |
| `get_all_users_progress()` | Per-user KU progress (mastered, in_progress, viewed counts) |
| `get_user_ku_detail(user_uid)` | Detailed KU list for a user with relationship data |
| `get_activity_entity_counts()` | Every Task, Habit and Goal on the graph (any status, any age) via a single Cypher COUNT query |
| `get_growth()` | `GrowthReport`: new accounts per UTC month for the trailing twelve months, the change from the month before, the running total, deactivated accounts |
| `get_retention()` | `RetentionReport`: users present per UTC month and how many were present the month after, and the days active summed over the present users, read from the `PRESENT_IN` record |
| `get_user_role_counts()` | User counts grouped by role via single Cypher GROUP BY query |
| `get_search_gaps(max_result_count, days, limit)` | Zero/low-result search queue (content authoring) — empty list when no search-event backend is wired |
| `get_search_event_total()` | Running `:SearchEvent` count vs the 1,000+ Phase-2 analytics trigger |

**`get_user_detail_stats` returns:**

```python
Result[dict[str, int]]  # Keys:
{
    "tasks_total": 0, "tasks_completed": 0,       # OWNS → Task
    "goals_total": 0, "goals_active": 0,           # OWNS → Goal
    "habits_total": 0, "habits_active": 0,          # OWNS → Habit
    "events_total": 0,                              # OWNS → Event
    "choices_total": 0,                             # OWNS → Choice
    "principles_total": 0,                          # OWNS → Principle
    "ku_viewed": 0, "ku_in_progress": 0,            # VIEWED/IN_PROGRESS → Ku
    "ku_mastered": 0,                               # MASTERED → Ku
    "session_count": 0,                             # HAS_SESSION → Session
    "login_count": 0,                               # HAD_AUTH_EVENT → AuthEvent
}
```

All methods read through those backends (pure Cypher, no APOC — SKUEL001 compliant). Each returns `Result[T]` with proper error propagation.

### AdminSystemComponents

| Method | Purpose |
|--------|---------|
| `render_health_dashboard(data)` | System health view |
| `render_overall_status(status)` | Status indicator (healthy/warning/critical) |
| `render_component_health_card(name, data)` | Individual component status |
| `render_components_grid(components)` | Grid of component cards |
| `render_health_summary(summary)` | Stats cards for components |

---

## Security Model

### Role-Based Access Control

All admin routes use `@require_admin` decorator:

```python
get_user_service = make_service_getter(services.user)

@rt("/admin/users")
@require_admin(get_user_service)
@boundary_handler()
async def admin_users_list(request: Request, current_user: Any = None):
    # current_user is injected by decorator
    # Guaranteed to be ADMIN role
    ...
```

### Role Hierarchy

```
REGISTERED (0) < MEMBER (1) < TEACHER (2) < ADMIN (3)
```

### HTTP Status Codes

| Status | Condition |
|--------|-----------|
| 200 | Success |
| 401 | Not authenticated |
| 403 | Authenticated but not ADMIN |
| 404 | User not found |

### Reaching the dashboard

Every role lands on `/today` after login (`/` is a 303 to it; ADR-058, amended 2026-09-19; a sign-in sent from a signed-out page navigation returns to that page instead, amended 2026-12-03) and sees the one chrome. The dashboard's doors are the role-gated `MAIN_NAV_ITEMS` in `ui/layouts/nav_config.py`:
- **Admin** → `/admin` (dashboard, user management, analytics, system health) — admins only
- **Teaching** → `/teaching/students` (Students, Groups, Review Queue, Forms) — teachers and admins

Both render as centre links in the navbar at lg+ and as `lg:hidden` rows on `/settings` below that width (the avatar is the door to `/settings` at every width). There is no admin-specific navbar, hamburger or home hub.

**How `is_admin` is determined:**

- **The doors (navbar, `/settings` rows):** the session's `is_admin` flag, written at login from `user.can_manage_users()` (`auth_ui.py`). `AuthContextMiddleware` mirrors it into `auth_state_var` on every request (`get_is_admin(request)`), and the chrome reads it through `current_auth_state()` — no DB call.
- **The flag can't outlive the role:** a role change goes through `update_role_and_revoke_sessions`, which revokes every live session in the same write, so the next request signs in again and gets a fresh flag.
- **Access (`/admin/*`):** `@require_admin` decides on its own, looking the user up on every request and injecting `current_user`. A hidden door is not the gate.

---

## HTMX Integration

The dashboard uses HTMX for dynamic updates without full page reloads:

### User Filtering

```html
<!-- Role filter triggers partial update -->
<select hx-get="/admin/users/partial"
        hx-target="#user-list"
        hx-trigger="change"
        hx-include="[name='status']">
```

### Account Card (role + status)

```html
<!-- The role form (AdminUIComponents.render_role_change_form) -->
<form hx-post="/api/admin/users/role?uid={uid}"
      hx-swap="outerHTML"
      hx-target="#account-card-{uid}">
    <select name="role">…</select> <button type="submit">Save role</button>
</form>

<!-- The status button, in the same card -->
<button hx-post="/api/admin/users/deactivate?uid={uid}"
        hx-confirm="Are you sure you want to deactivate this user?"
        hx-swap="outerHTML"
        hx-target="#account-card-{uid}">Deactivate account</button>
```

The response to either is the account card again (swapped over the target) followed by
the header badges with `hx-swap-oob="true"`, so the form's selected role, the button's
direction and the header all describe the stored user after one request.

---

## Data Flow Example: Change User Role

```
1. Admin opens /admin/users/{uid}; the Account card renders the role form
   │
   ▼
2. Admin selects new role, clicks Save role
   │
   ▼
3. HTMX POST /api/admin/users/role?uid={uid} (multipart form, HX-Request)
   │
   ▼
4. parse_body reads the form; API validates, calls UserService.update_role()
   │
   ▼
5. Server returns the account card + oob header badges (X-Toast-Message)
   │
   ▼
6. HTMX replaces #account-card-{uid}; the header badges swap on their own id
```

### Data Flow: User Detail Statistics

```
1. Admin navigates to /admin/users/{uid}
   │
   ├─ UserService.get_user(uid) → user identity
   └─ services.admin_stats.get_user_detail_stats(uid) → Result[dict]
         └─ Single Cypher query with incremental WITHs:
            OWNS → Task/Goal/Habit/Event/Choice/Principle (counts)
            VIEWED/IN_PROGRESS/MASTERED → Ku (learning)
            HAS_SESSION/HAD_AUTH_EVENT → Session/AuthEvent (activity)
   │
   ▼
2. AdminUIComponents.render_user_activity_stats(stats, uid)
   │
   ├─ Activity Domains section (6 stat cards via StatsGrid)
   ├─ Learning Progress section (3 stat cards + link → /teaching/students/{uid})
   └─ Session Activity section (2 stat cards)

3. "Student Work" card links out to:
   └─ /teaching/students/{uid}  (student hub: Needs Review, Revision Requested, Completed, KU Progress HTMX preview blocks)
```

**Design decision: AdminStatsService vs UserContext**

The admin user detail page uses `AdminStatsService` (cross-domain aggregation queries) rather than `UserContext` because:
- **UserContext** is designed for the logged-in user's intelligence ("What should I work on?")
- **Admin inspection** needs simple counts ("What has this user done?")
- Dedicated queries are lighter (14 fields against the whole UserContext snapshot)
- Queries span User, Activity, Learning, and Session nodes — no single domain backend covers them

---

## Patterns Used

### 1. Layout Pattern (SidebarPage)

Sidebar + content layout with:
- Collapsible sidebar on desktop
- Overlay drawer on mobile
- localStorage persistence for sidebar state

### 2. Component Composition (StatsGrid)

Reuses stats cards pattern:

```python
AdminUIComponents.render_user_stats(stats)
# Uses StatsGrid with typed StatItem instances internally
```

### 3. Service Getter Pattern (SKUEL012)

No lambdas in route decorators — use `make_service_getter`:

```python
# ✅ Correct
get_user_service = make_service_getter(services.user)

@require_admin(get_user_service)

# ❌ Wrong (SKUEL012 violation)
@require_admin(lambda: services.user)
```

### 4. Partial Failure Banners

Service methods return `Result[T]`. Routes conditionally render `render_error_banner(msg, severity="warning")` per section on failure.

`AdminOrchestrator.get_system_status()` returns `dict[str, Any]` — never raises. On error it returns `{"status": "unknown", "healthy": False}`. Routes check the `healthy` key:

```python
system_status = await orchestrator.get_system_status()

system_status_content = (
    render_error_banner("System status unavailable", severity="warning")
    if not system_status.get("healthy", True)
    else _render_system_summary(system_status)
)
```

`get_analytics_data()` is partial-failure tolerant — it returns a typed `AdminAnalyticsData` whose field is `None` for each read that failed, and that card renders its own error. A failed read is never shown as zero:

```python
analytics_data = await orchestrator.get_analytics_data()
AdminAnalyticsComponents.render_analytics_dashboard(analytics_data)
```

**Applied to:** system status (overview), user stats (users list), activity entity counts + search gaps/event total (analytics), detail stats (user detail). KU metrics + user progress are handled per-student in the Teaching UI (`/teaching/students/{uid}/submissions?tab=ku`).

**March 2026 — Service extraction:** `_get_user_stats` helper deleted. User role counts and activity entity counts now use efficient Cypher COUNT queries on `AdminStatsService` (`get_user_role_counts`, `get_activity_entity_counts`) instead of fetching full entity lists just to count them.

### 5. Result[T] with @boundary_handler

All API routes return Result[T], converted to HTTP at boundaries:

```python
@rt("/admin/users")
@require_admin(get_user_service)
@boundary_handler()  # Converts Result[T] → HTTP response
async def admin_users_list(request: Request, current_user: Any = None):
    # Return Result.ok(...) or Result.fail(...)
```

---

## Adding New Admin Sections

To add a new admin section — `/admin/logs` does not exist; the example below adds it:

### 1. Add Navigation Item

```python
# ui/admin/layout.py
ADMIN_SIDEBAR_ITEMS = [
    ...
    SidebarItem("Logs", "/admin/logs", "logs", icon="clipboard-list"),
]
```

### 2. Add Components (if needed)

```python
# ui/admin/views.py
class AdminLogsComponents:
    @staticmethod
    def render_log_entry(log: dict) -> FT:
        ...
```

### 3. Add Route

```python
# adapters/inbound/admin_dashboard_ui.py
@rt("/admin/logs")
@require_admin(get_user_service)
@boundary_handler()
async def admin_logs(request: Request, current_user: Any = None):
    content = Div(...)
    return create_admin_page(
        content=content,
        active_section="logs",
        admin_username=current_user.display_name,
        title="Logs",
    )
```

---

## Related Documentation

- **User Roles**: `/docs/decisions/ADR-018-user-roles-four-tier-system.md`
- **Route Patterns**: `/docs/patterns/ROUTE_FACTORIES.md`
- **StatsGrid**: `/ui/patterns/stats_grid.py` (typed statistics display)
- **SidebarPage**: `/ui/patterns/sidebar.py` (the unified sidebar layout `create_admin_page` composes)

---

## Key Files Quick Reference

| File | Purpose |
|------|---------|
| `ui/admin/layout.py` | ADMIN_SIDEBAR_ITEMS, create_admin_page |
| `ui/admin/pages.py` | Page trees per route, `account_fragment` |
| `ui/admin/views.py` | User/Analytics/System/Learning UI components |
| `ui/admin/types.py` | `UserCardData`, the view model of a `User` |
| `adapters/inbound/admin_dashboard_ui.py` | Dashboard UI routes |
| `adapters/inbound/admin_api.py` | API routes (JSON, or the rendered account card to HTMX) |
| `adapters/inbound/auth/roles.py` | @require_admin decorator |
| `scripts/dev/bootstrap.py` | Route registration (`create_admin_dashboard_routes`) |
