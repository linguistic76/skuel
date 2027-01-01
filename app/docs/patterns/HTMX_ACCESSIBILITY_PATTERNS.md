---
title: HTMX Accessibility Patterns
updated: '2027-01-01'
category: patterns
related_skills:
- accessibility-guide
- ui-browser
related_docs: []
---
# HTMX Accessibility Patterns

**WCAG Level:** AA

---
## Related Skills

For implementation guidance, see:
- [@accessibility-guide](../../.claude/skills/accessibility-guide/SKILL.md)
- [@ui-browser](../../.claude/skills/ui-browser/SKILL.md)

## Overview

SKUEL provides automatic screen reader announcements for HTMX operations through:

1. **`data-announce` / `data-announce-loading` HTML attributes** - Added to HTMX elements
2. **`static/js/skuel.js`** - Reads attributes on HTMX events, writes to live region
3. **`#live-region`** - ARIA live region in `base_page.py` for announcements

In most cases, no extra code is needed — the auto-detection system infers announcements from URL path patterns.

---

## Auto-Detection (Zero Extra Code)

The JavaScript listener reads the HTMX request URL and auto-detects the operation type:

Auto-detection applies to mutations only (non-GET requests) — GET fragment
loads swap silently unless they carry `data-announce`.

| URL Pattern | Loading Announcement | Success Announcement |
|-------------|---------------------|---------------------|
| `/create` | "Creating..." | "Created successfully" |
| `/update`, `/edit`, `/save` | "Updating..." | "Updated successfully" |
| `/delete`, `/remove` | "Deleting..." | "Deleted successfully" |
| `/complete` | "Completing..." | "Completed successfully" |
| `/upload` | "Uploading..." | "Uploaded successfully" |
| `/track` | "Tracking..." | "Tracked successfully" |
| `/enroll` | "Enrolling..." | "Enrolled successfully" |
| `/status` | "Updating status..." | "Status updated" |

The table mirrors `ANNOUNCE_ROUTES` in `static/js/skuel.js`; the match is a substring test
on the request path, and every segment listed is carried by at least one registered
mutation route (`/api/tasks/create`, `POST /api/tasks/{uid}/status`, `POST /api/habits/track`,
`POST /api/pathways/enroll/{uid}`, `POST /api/user-entries/upload`, `POST /explore/ps/{uid}/complete`).
A request whose path matches nothing announces the generic "Loading..." in flight and nothing
on success unless it carries `data-announce`.

```python
# No extra code needed — URL path triggers auto-detection
Form(
    Input(name="title", placeholder="Task title"),
    Button("Create Task"),
    hx_post="/api/tasks/create",   # ← "/create" triggers auto-detection
    hx_target="#task-list",
)
# Screen reader hears: "Creating..." → "Created successfully"
```

---

## Custom Announcements

Override auto-detection with `data-announce` and `data-announce-loading` attributes:

```python
# Custom success and loading messages
Button(
    "Mark as Complete",
    hx_post=f"/explore/ps/{uid}/complete",
    hx_target="#ps-detail",
    **{"data-announce": "Great job! Path step completed.",
       "data-announce-loading": "Marking path step as complete"},
)
# Screen reader hears: "Marking path step as complete..." → "Great job! Path step completed."
```

```python
# Success announcement only (loading uses auto-detection)
Div(
    P("Loading...", cls="text-center py-8"),
    hx_get="/path-steps/content",
    hx_trigger="load",
    hx_swap="innerHTML",
    **{"data-announce": "Path steps loaded"},
)
```

---

## How the System Works

### JavaScript Event Handlers (`static/js/skuel.js`)

1. **`htmx:beforeRequest`** — Sets `aria-busy="true"` on target, announces loading state
   - Checks `data-announce-loading` attribute first
   - Falls back to URL path auto-detection

2. **`htmx:afterSwap`** — Clears `aria-busy`, announces success
   - Returns after clearing `aria-busy` when `event.detail.successful` is false — a
     swapped refusal (item 4) is not a success and must not read as "Status updated"
   - Checks `data-announce` on triggering element first
   - Checks `data-announce` in swapped content second
   - Falls back to URL path auto-detection

3. **`htmx:responseError` / `htmx:sendError` / `htmx:sendAbort`** — Clears `aria-busy`, announces errors
   - 404: "Item not found"
   - 403: "Permission denied"
   - Uses `assertive` priority (immediate)
   - `sendAbort` clears `aria-busy="false"` on the target without announcing an error or showing a toast
   - `sendError` is a request that got no answer. What the person sent is spoken for on the
     page: one `error` toast for ten seconds (`toastManager`), and the same sentence in the
     live region. The toast goes when the same form or button is sent again. Any refusal or
     status note of an earlier send (`role="alert"` or `role="status"` in the request's
     target: on the target itself, in the form, right beside it, or inside a dedicated
     result slot) is hidden (along with `aria-invalid` / `aria-describedby` on fields whose
     error element was hidden), focus returns to the control that sent if disabling it
     blurred focus to the page, and what was typed stays
   - A panel that loads itself (a GET, or a POST with `hx-trigger="load"`) is announced
     ("Network error. Please check your connection."), with no toast. Where the service
     worker is in control it answers a GET itself (its copy, or a 503), so `responseError`
     speaks instead

4. **`htmx:beforeSwap`** — Opts a rendered refusal into the swap
   - An error response (4xx/5xx) carrying `X-SKUEL-Refusal: rendered` (minted only by
     `refuse` / `refuse_not_found` / `refuse_unavailable`) has `shouldSwap` set, so the
     banner replaces the slot instead of leaving the skeleton; `isError` stays true
   - The banner is `role="alert"`, so it announces itself on insertion — with an
     `outerHTML` swap the `responseError` fires on the detached node
   - See `/docs/patterns/OWNERSHIP_VERIFICATION.md` § UI Routes

### Manual Trigger (JavaScript)

```javascript
// Announce directly from JS
window.SKUEL.announce('Test message', 'polite');

// Check live region content
document.getElementById('live-region').textContent;
```

---

## ARIA Attributes

Use direct ARIA attributes for static content (not HTMX-triggered):

```python
# Errors and critical alerts — role="alert" is implicitly assertive; never add an
# aria-live beside a role, it contradicts the role's own politeness
Div(
    P("Session expired"),
    role="alert",
)

# Non-critical status that appears dynamically — role="status" is implicitly polite
Div(
    P("Saved"),
    role="status",
)

# Busy states
Div(
    id="task-list",
    **{"aria-busy": "true"},  # Set during loading, cleared by JS
)
```

---

## Best Practices

### URLs Should Match Operation

Design API URLs to use recognizable path segments (`/create`, `/update`, `/delete`, `/complete`) so auto-detection works without extra attributes.

### Use `data-announce` for Context-Specific Messages

When the auto-detected message wouldn't be user-friendly:
```python
# Auto-detection would say "Updated successfully" — too generic
Button(
    "Save this chat",
    hx_post="/journals/save",
    **{"data-announce": "Chat saved"},
)
```

### Don't Skip Announcements for Mutations

```python
# Bad - no announcement, screen reader user has no feedback
Button("Create", hx_post="/api/tasks/create")

# Good - auto-detection handles it via URL
Button("Create", hx_post="/api/tasks/create", hx_target="#task-list")
```

---

## Testing

### Manual Testing with Screen Reader

1. **Enable Screen Reader:** NVDA (Windows), VoiceOver (macOS: Cmd+F5), Orca (Linux)
2. **Trigger HTMX form submission** — listen for loading announcement
3. **Listen for success announcement** after swap completes
4. **Open DevTools** — inspect target element, verify `aria-busy="true"` appears/disappears

### Browser Console Testing

```javascript
// Manually trigger announcement
window.SKUEL.announce('Test message', 'polite');

// Check live region
document.getElementById('live-region').textContent;
```

---

## WCAG Compliance

**Success Criteria Met:**

- ✅ **4.1.3 Status Messages (Level AA)** — Screen reader announcements via live region
- ✅ **1.3.1 Info and Relationships (Level A)** — ARIA attributes (`aria-busy`, `role="status"`)
- ✅ **3.3.1 Error Identification (Level A)** — Specific error messages for failures

---

## Key Files

- **JavaScript:** `/static/js/skuel.js` — HTMX event handlers + `window.SKUEL.announce()`
- **Live Region:** `/ui/layouts/base_page.py` — `#live-region` aria live region
- **Error Banners:** `/ui/patterns/error_banner.py` — `role="alert"` banners (the role comes from `Alert`, which follows the variant)
