---
name: ui-browser
description: Expert guide for SKUEL's browser interactivity layer — HTMX for server communication + Alpine.js for client-side state. Use when adding dynamic behavior, AJAX requests, reactive UI, client-side toggles, modals, dropdowns, form submissions without page reload, or when the user mentions HTMX, Alpine.js, hypermedia, reactive, client-side state, hx-* attributes, x-data, AJAX, or interactive components.
allowed-tools: Read, Grep, Glob
---

# Browser Interactivity: HTMX + Alpine.js

## Core Philosophy

> "Two tools, one clear boundary — HTMX talks to the server, Alpine manages the client."

| Layer | Tool | Responsibility |
|-------|------|----------------|
| **Server communication** | HTMX | Data fetching, form submission, partial page updates |
| **Client UI state** | Alpine.js | Toggles, modals, dropdowns, animations, gestures |
| **No tool needed** | HTML5 | Progressive enhancement (details/summary, dialog) |

**The Rule:** If it needs the server, use HTMX. If it's purely UI state, use Alpine. If HTML5 native elements suffice, use those.

---

## Decision Table: Alpine vs HTMX

| Scenario | Use | Why |
|----------|-----|-----|
| Load data from server | **HTMX** | Server owns the data |
| Submit a form | **HTMX** | Persistence is server-side |
| Navigate between pages | **HTMX** + standard links | URL/history management |
| Toggle modal open/close | **Alpine** | Pure UI state |
| Animate elements in/out | **Alpine** | Client-side transitions |
| Touch/swipe gestures | **Alpine** | Real-time input handling |
| Dropdown menus | **Alpine** | Instant responsiveness |
| Form field show/hide | **Alpine** | Immediate user feedback |
| Loading indicator during request | **HTMX** (or both) | `hx-indicator` / `hx-disabled-elt`; inline Alpine state only when it drives more than a spinner |
| Search with debounce | **HTMX** | Input triggers server query |
| Infinite scroll | **HTMX** | Load more from server |
| Tab panels (pre-loaded content) | **Alpine** | Toggle visibility only |
| Tab panels (server-fetched) | **HTMX** | Fetch on tab switch |

---

## HTMX: The Request Lifecycle

HTMX extends HTML by giving every element access to the full HTTP protocol.

### Quick Start

```html
<!-- Button that makes a POST, replaces itself with response -->
<button hx-post="/api/like" hx-swap="outerHTML">Like (0)</button>
<!-- Server returns: <button hx-post="/api/like" hx-swap="outerHTML">Like (1)</button> -->
```

### 1. Trigger — When to Request

```html
<!-- Default: click for buttons, submit for forms, change for inputs -->
<button hx-get="/data">Click triggers GET</button>

<!-- Explicit triggers -->
<div hx-get="/data" hx-trigger="mouseenter">Hover to load</div>
<div hx-get="/data" hx-trigger="load">Load on page load</div>
<div hx-get="/data" hx-trigger="revealed">Load when scrolled into view</div>
<div hx-get="/data" hx-trigger="every 5s">Poll every 5 seconds</div>

<!-- Modifiers -->
<input hx-get="/search" hx-trigger="keyup changed delay:300ms" name="q">
<button hx-get="/data" hx-trigger="click once">Load once</button>
```

### 2. Request — What to Send

```html
<!-- Form values sent automatically -->
<input name="search" hx-get="/search" hx-trigger="input changed delay:300ms">

<!-- Include extra inputs -->
<div hx-include="[name='filters']">
  <input name="filters" value="active">
  <button hx-get="/items">Filter</button>
</div>

<!-- Static JSON values -->
<button hx-post="/action" hx-vals='{"status": "complete"}'>Complete</button>

<!-- Dynamic JS values -->
<button hx-post="/action" hx-vals="js:{timestamp: Date.now()}">Action</button>
```

htmx 1.9 evaluates a `js:` value as a bare function, so `this` inside it is the window,
not the element: `js:{q: this.value}` sends `q=undefined`. An element that sends its own
value either carries a `name` (htmx includes it) or, where it must stay out of an
enclosing form's body, is read by a selector, as `EntityPicker`'s search box is
(`ui/patterns/entity_picker.py`; the selector written with `js_literal`).

⚠️ **`x-show` hides a control; it does not withhold it.** An `hx-include` that
names a field keeps sending it while Alpine has it hidden, so a filter the user
cannot see still narrows (or empties) every result set. htmx skips **disabled**
elements, so drive both from ONE predicate — hidden and withheld stay in step:

```python
_filter_select(name, options, attrs={"x-bind:disabled": f"!isFilterVisible('{name}')"})
# ... on the same wrapper: x_show=f"isFilterVisible('{name}')"
```

Disable rather than clear when the value should come back with its scope; clear
only when it should not. And note the binding lands **one request late**: Alpine
flushes effects a frame after the synchronous `change` handlers, so the request
that triggers the switch still carries the old value. When that matters, apply
the same predicate imperatively from an `x-on:change.capture` handler on a
common ancestor — capture beats the changed control's own htmx listener by spec,
which is the only ordering guarantee when both listeners sit on the target.

A **dependent** control that another request re-renders (the classic
parent-select → child-select swap) has the same problem on a longer clock: it is
stale from the moment its INPUT changes, not from the moment its response lands,
and every other control keeps including it meanwhile. Invalidate it where the
parent changes rather than waiting for the swap.

### 3. HTTP Verbs

```html
<button hx-get="/resource">GET — retrieve</button>
<form hx-post="/resource">POST — create</form>
<form hx-put="/resource/1">PUT — replace</form>
<button hx-patch="/resource/1" hx-vals='{"field": "value"}'>PATCH — update</button>
<button hx-delete="/resource/1" hx-confirm="Delete?">DELETE — remove</button>
```

**Send the verb the route registers.** Most SKUEL mutations are `POST` routes (the CRUD
factory's `/api/{domain}/delete?uid=`, the field doors `/api/{domain}/{uid}/{field}`); a few
register `DELETE` or `PATCH` instead (`/api/user/pins/{uid}`, the lateral-relationship and
hierarchy doors). Read the route's `methods=` before you pick `hx-post` or `hx-delete`: a verb
the route doesn't register answers 405. A route registered without `methods=` also answers
`GET`, so never register a new mutation that way (the CRUD factory's own `/update` and
`/delete` doors still are: an open issue, not a pattern).

### 4. Swap — Where to Put the Response

```html
<!-- innerHTML (default) — replace element's content -->
<div hx-get="/content" hx-swap="innerHTML">Content replaced here</div>

<!-- outerHTML — replace entire element -->
<button hx-get="/new-button" hx-swap="outerHTML">I get replaced</button>

<!-- beforeend — append inside element -->
<ul hx-post="/items" hx-swap="beforeend"><li>New items after me</li></ul>

<!-- afterend — insert after element -->
<div hx-get="/sibling" hx-swap="afterend">Sibling added after</div>

<!-- delete — remove the target element, whatever the (2xx) response body -->
<button hx-post="/api/groups/delete?uid=group_1" hx-target="#group-group_1" hx-swap="delete">Removes the card</button>

<!-- none — side effects only (analytics, etc.) -->
<button hx-post="/track" hx-swap="none">Track only</button>
```

**4xx/5xx responses are not swapped** (HTMX 1.x default) — with one SKUEL opt-in. An
ownership refusal answers **404** and a backend failure its own status, whatever the body
(OWNERSHIP_VERIFICATION.md); when that body is meant for the slot (the banner a top-level
fragment renders), the route builds it through `refuse(...)` (or `refuse_not_found` /
`refuse_unavailable`), which adds `X-SKUEL-Refusal: rendered`, and the parse-time
`htmx:beforeSwap` listener in `static/js/skuel.js` sets `shouldSwap` for an error response
carrying that header. A plain-text error (a nested fragment, a crafted POST) leaves the
target untouched, as before. The `htmx:afterSwap` announcer stays silent when
`event.detail.successful` is false, so a swapped refusal never reads as "Status updated".
Never mint the header by hand.

**A form a signed-in learner types into is sent by htmx, and its POST is never answered
with a page.** A browser keeps the answer to a form POST in the tab's history and can show
it, or send the POST again, under whoever signs in next. The form carries `hx_post` to its
own `action` (`method` and `action` stay for a browser with scripting off), an `hx_target`
that holds the form and its banner, and `hx_disabled_elt="find button[type=submit]"`; a
form that hosts htmx widgets adds `hx_disinherit="*"`. The door answers a refusal with
`refuse_unavailable(the form again, error)` and a write with FastHTML's `Redirect(landing)`
(`HX-Redirect` to htmx, a 303 to any other sender); a POST htmx did not send gets a 303
and no body either way. See `/docs/patterns/API_VALIDATION_PATTERNS.md` § When to Use Each
Pattern.

**A send can get no answer at all.** `static/js/skuel.js` says so on the page for every htmx
form and button (`htmx:sendError`); add no message of your own. An `htmx:afterRequest`
handler runs then too, with `event.detail.xhr.status` at `0`: one that empties a field or a
form checks the status first, or it throws away what was typed.

### 5. Target — Which Element to Update

```html
<!-- By CSS selector -->
<button hx-get="/content" hx-target="#content-area">Load into #content-area</button>

<!-- Relative -->
<button hx-delete="/item" hx-target="closest tr">Remove parent row</button>
<button hx-get="/data" hx-target="next .preview">Update next sibling</button>

<!-- Self -->
<div hx-get="/self-update" hx-target="this">Updates itself</div>
```

### 6. Inheritance — What an Element Takes From Its Ancestors

htmx hands most attributes down: an element that sends a request and does not carry
`hx-target`, `hx-swap`, `hx-select` or `hx-disabled-elt` itself uses the nearest ancestor's. A
form's attributes therefore reach every element inside it that sends a request of its own. A
relative selector is resolved from the element that sends the request, so a form's
`hx-disabled-elt="find button[type=submit]"`, inherited by a search box inside it, finds
nothing and htmx 1.9 throws before the request is sent.

`hx-disinherit` on an ancestor stops it (`"*"` for every attribute, or a list of names); the
ancestor keeps the attributes for its own request. `EntityPicker` carries `hx-disinherit="*"` on
its root, so its search takes nothing from the form around it. A widget that sends its own
request inside someone else's form does the same.

### 7. History — What Back and Forward Show

An answer that pushes or replaces the address (`HX-Push-Url` on the Activity lists'
`list-fragment`, `HX-Replace-Url` on search and the teacher's forms list, `hx-push-url` on the
detail navigation) makes htmx 1.9 save a copy of the page first, in
`localStorage['htmx-history-cache']`, and Back and Forward then show the copy with no request
(a copy that is missing is asked for with `HX-History-Restore-Request: true`, and the full page
is the answer). That store is one for every tab and every account on the origin. htmx keeps
the ten newest copies (one an address) and knows of no session.

`static/js/skuel.js` removes the copies where a session may change hands (a document that
holds a sign-in form is shown, that form is sent and its answer loads, a link to `/logout` is
followed), reloads a page the browser's back/forward cache restores after such a moment, and
sets `hx-history="false"` on a page that is no longer of the live session (a tab left open
through one, a restored page about to reload), which htmx reads as "save no copy of this
page". It also asks again, as a new navigation, for a page the browser builds from the tab's
history for an entry last shown before such a moment, so the browser puts none of the earlier
account's typed form values back; a page shown since is left alone, and a learner's own typed
text comes back on Back as before. A new push or replace, and a new form, need nothing for
this. Do not turn the copies off
(`historyCacheSize: 0`, `hx-history="false"` on a page): Back in a filtered list then asks the
server twice and shows nothing new with no network. **See:**
`/docs/architecture/PWA_ARCHITECTURE.md` § The page's own memory follows the account.

---

## HTMX & Alpine.js Pattern Recipes

Copy-paste recipes live in **[patterns-reference.md](patterns-reference.md)**:
- **HTMX** — active search, infinite scroll, click-to-edit, form submission, file upload, out-of-band swaps, response headers, shell-first loading, loading states, accessibility.
- **Alpine.js** — AlpineModal, collapsible sections, tabs (the canonical `:style` pattern), click-outside dropdowns, conditional fields, touch swipe, event & transition modifiers.

---

## Alpine.js: Client-Side Reactivity

### Loading Alpine

A page never emits the Alpine tag itself. `skuel_headers()` (`ui/theme.py`) is the one
place that writes the vendored, version-pinned `alpine.{ALPINE_VERSION}.min.js` tag (with
`defer`), and `build_head()` delivers it to every `BasePage` / `AuthPage`. An upgrade moves
the `ALPINE_VERSION` constant, the vendored file, and the versioned filename in
`static/service-worker.js`'s `PRECACHE_URLS` (plus a `CACHE_VERSION` bump) together.

### Directive Reference

| Directive | Purpose | Example |
|-----------|---------|---------|
| `x-data` | Initialize component state | `x-data="{ count: 0 }"` |
| `x-show` | Toggle CSS display (stays in DOM) | `x-show="open"` |
| `x-if` | Conditional rendering (DOM add/remove) | `<template x-if="show">` |
| `x-for` | Loop/repeat elements | `<template x-for="item in items">` |
| `@click` / `x-on:click` | Event listener | `@click="toggle()"` |
| `x-model` | Two-way data binding | `x-model="name"` |
| `:class` / `x-bind:class` | Dynamic class | `:class="{ active: open }"` |
| `x-text` | Set text content | `x-text="message"` |
| `x-transition` | Enter/leave animation | `x-transition` |
| `x-ref` | Element reference | `x-ref="input"` → `$refs.input` |
| `x-cloak` | Hide until Alpine initializes | CSS rule in `static/css/main.css`: `[x-cloak] { display: none !important }` |
| `x-init` | Run on initialization | `x-init="fetchData()"` |

### Magic Properties

| Property | Purpose |
|----------|---------|
| `$el` | Element evaluating the CURRENT expression — in a method called from a descendant's `x-on:click`, `$el` is that descendant, NOT the component root |
| `$root` | The `x-data` root element — use this to `querySelector` within the component |
| `$refs` | Named element references |
| `$store` | Global Alpine store |
| `$watch` | Watch data changes |
| `$dispatch` | Dispatch custom event |
| `$nextTick` | Run after DOM update |

**`$el` vs `$root` gotcha:** a component method that does `this.$el.querySelector(...)` works when invoked during `init()` (there `$el` IS the root) but silently scopes to the triggering element when invoked from a descendant's event handler — queries return null and reads come back empty. Bug class caught live on /search's Ask button (`askHref`, 2026-07-07). Rule: `this.$root` for component-scoped queries; `this.$el` only when you mean "the element this expression is on."

### x-show vs x-if

```html
<!-- x-show: Element stays in DOM, just hidden — use for frequent toggles -->
<div x-show="tab === 'settings'">Fast toggle (good for modals)</div>

<!-- x-if: Element added/removed from DOM — use for rare, heavy components -->
<template x-if="showExpensiveWidget">
  <div>Rarely shown, destroyed when hidden</div>
</template>
```

---

## SKUEL Component Architecture

Named Alpine components live in a `/static/js/` bundle, never inline in a template. `skuel.js` holds the **shared** ones:

<!-- alpine-registry:begin -->

| Component | Purpose | Key State |
|-----------|---------|-----------|
| `searchFilters()` | Search filter bar — two mutually exclusive scope facets (Type / Nous), subtopic faucet, Ask href | `entityType`, `nousTopic`, `showAdvanced` |
| `calendarLegend` | Calendar legend type filters (toggle hide/show + hover spotlight, localStorage) | `hidden`, `spotlight` |
| `collapsible(initial)` | Expand/collapse | `expanded` |
| `chartVis(url)` | Chart.js | `chart`, `loading`, `error` |
| `collapsibleSidebar(key, defaultCollapsed)` | Sidebar collapse + localStorage | reads `Alpine.store(key)` |
| `relationshipGraph(uid, type)` | Vis.js lateral relationships | `network`, `loading` |
| `exploreGraph(mode, uid, type)` | Explore sidebar Vis.js graph | `network`, `filter`, `expanded` |
| `offlineIndicator` | PWA offline status banner | `isOffline` |
| `toastManager()` | Toast notifications | queue, auto-dismiss |
| `entityPicker()` | Entity UID picker with search | query, results |
| `formValidator()` | Client-side form validation | field errors |
| `hierarchyTree()` | Tree view: expand/collapse, keyboard nav, drag-drop | node state |
| `domainFilter` | Client-side list sort + filter presets | `sortBy`, `filterPreset`, `showAll` |
| `bulkInsightManager` | Multi-select + bulk actions on insight cards | `selectedUids`, `selectAllChecked` |
| `insightDetailModal(uid)` | Insight detail modal | `isOpen`, `loading` |
| `alpineModal` | Dialog behaviour for the `AlpineModal` wrapper (mounted by it): focus in, Tab trap, focus restore | `modalShown`, `modalOpener` |
| `insightFiltersDebounced(filters)` | Insight filter form, navigates on apply | `filters`, `loading` |
| `exploreSearch(tag)` | Explore sidebar tag/text search | `query`, `activeTag`, `moreFilters` |
| `revisionForm` | Revision feedback-point form: `addPoint()` copies the server `<template x-ref="fpRowTemplate">` row into `fpRows` | `added` (= `fp_count`) |
| `batchTranscribe` | Admin batch transcription console | job/progress state |
| `userFolderTranscribe` | User vault `je_in`→`je_out` transcription | job/progress state |
| `submit(feedback, aiDisabled)` | Submit page: the feedback answer, the class select, the collapsed Share with, the uploader | `feedback`, `teacherGroup`, `shareOpen`, `file`, `sent` |

<!-- alpine-registry:end -->

The table above is the complete **shared** registry: every component `skuel.js` registers. It is machine-checked: `tests/unit/docs/test_alpine_docs_registry.py` fails if this table names a component `skuel.js` no longer registers, or omits one it does. No count is written here on purpose; the table is the count.

`skuel.js` is not the only registrar. Page-local bundles register their own components, loaded only by their own routes. They are enumerated once, in [ALPINE_JS_ARCHITECTURE.md § Available Components](../../../docs/architecture/ALPINE_JS_ARCHITECTURE.md#available-components), which is machine-checked; this file deliberately does not repeat the list. Grep `Alpine.data('` across `/static/js/*.js` for the source of truth; grepping `skuel.js` alone under-reports.

**Usage in FastHTML:**
```python
Div(
    content,
    **{"x-data": "searchFilters()"},  # Reference centralized component
)
```

**Adding new components:** define inside the `alpine:init` listener of a `/static/js/` bundle, never inline in a template. Use `skuel.js` when more than one page needs the component; add a page-local bundle when exactly one surface does (see the [page-local inventory](../../../docs/architecture/ALPINE_JS_ARCHITECTURE.md#available-components)). State that lives and dies with a single element needs no registered component at all — an inline `x-data="{ open: false }"` object is correct there.

---

## FastHTML Integration

Alpine attributes use `**kwargs` in FastHTML (dashes become underscores, or use string keys):

```python
# Via **kwargs with string keys (preferred for Alpine)
Div(
    Button("Toggle", **{"@click": "open = !open"}),
    Div("Content", **{"x-show": "open", "x-transition": ""}),
    **{"x-data": "{ open: false }"}
)

# For x-data referencing skuel.js component
Div(
    content,
    **{"x-data": "collapsible(true)"},  # initiallyOpen=True
)
```

### Splat vs underscore-kwarg — and the mypy `arg-type` rule

FastHTML maps `_`→`-`: a **single** underscore → one hyphen (`hx_get`→`hx-get`, `x_show`→`x-show`, `x_ref`→`x-ref`), a **double** underscore → two hyphens (`hx_on__after_request`→`hx-on--after-request`). So **prefer the underscore kwarg** whenever the rendered attribute name is reachable by that mapping — it needs no `**{}` splat. The `**{"...": ...}` splat is required **only** for attribute names no `_`→`-` mapping can produce:

| Attribute shape | Example | Kwarg form? |
|-----------------|---------|-------------|
| Plain hyphen (HTMX/Alpine) | `hx-get`, `x-show`, `x-model`, `hx-target` | ✅ `hx_get=`, `x_show=`, … (no splat) |
| HTMX `hx-on::` event | `hx-on::after-request` | ✅ `hx_on__after_request=` — `__`→`--`, and htmx treats `hx-on--evt` as identical to `hx-on::evt` (its colon-free form; verified in htmx 1.9.10) |
| Alpine colon | `x-on:click`, `:class` / `x-bind:class` | ❌ splat only — Alpine has **no** dash form (`x_on_click`→`x-on-click` and `x_on__click`→`x-on--click` are both broken directives) |
| Alpine at-shorthand | `@click`, `@click.outside` | ❌ splat only (`@` not a valid identifier) |
| Alpine dot-modifier | `@click.stop`, `x-on:keyup.debounce.500ms` | ❌ splat only |

The split is by **library**, not by punctuation: HTMX defines a colon-free double-dash alias for `hx-on`, so its event handlers are reducible; Alpine parses on the colon exclusively, so its `x-on:` / `x-bind:` / `@` / `.modifier` attrs are genuinely irreducible.

**Why it matters for types:** a `**dict[str, str]` splat into a **SKUEL FT component** whose keyword slots are not all `str` trips mypy `arg-type`, because the dict's `str` values spill onto those slots: `Input`'s `full_width: bool`, `Badge`'s `variant: BadgeT | None` / `size: Size | None`. Measured: `Input(**{"x-on:input": ...})` and `Badge(..., **{"@click": ...})` fail; `Button(..., **{"@click": ...})` passes, because its `cls` and `size` slots both accept `str`. The fix follows the table:

- **Reducible attrs (plain-hyphen + HTMX `hx-on::`) → use the underscore kwarg.** No splat, no suppression. (e.g. `Button("Back", hx_get="/tasks", hx_target="body")`, *not* `**{"hx-get": …}`; `Form(..., hx_on__after_request=expr)`, *not* `**{"hx-on::after-request": expr}`.)
- **Irreducible Alpine attrs (colon / at / dot) → keep the splat + a surgical ignore:** `**{"x-on:click": expr},  # type: ignore[arg-type]  # fasthtml dynamic-attr splat`.

⚠️ **Write every data value into an Alpine/htmx expression with `ui.alpine.js_literal` / `alpine_call`.** An Alpine attribute is *JS source* that Alpine evaluates as statements, so a value hand-quoted into it ends its string at its first quote and the rest runs — a query parameter or a uid authored in a vault file is enough. `js_literal` writes the value as JSON (a JS literal), `alpine_call(name, *args)` spells a call with literal arguments, and FastHTML's attribute escaping handles the JSON's quotes:

  ```python
  from ui.alpine import alpine_call, js_literal

  # ✅ tag="it's"  →  setTag("it's"), escaped for the attribute, decoded by the browser
  **{"x-on:click": alpine_call("setTag", tag)}
  **{":class": f"{alpine_call('isSaved', uid)} ? 'text-primary' : ''"}
  x_data=alpine_call("insightFiltersDebounced", {"search": search, "domain": domain})
  **{"@click": f"activeTab = {js_literal(uid)}"}
  # ❌  setTag('it's')  — the apostrophe ends the JS string; the click throws / injects
  **{"x-on:click": f"setTag('{tag}')"}
  ```

  `tests/unit/ui/test_alpine_expression_census.py` fails on any other value interpolated into an expression attribute (`x-*`, `@…`, `:…`, `hx-vals`, `hx-trigger`, `hx-on…`, `on<event>`) under `ui/` and `adapters/` until it is encoded or listed in its census with the reason it cannot carry a quote — an enum value, a number, JavaScript written in the code. The census does not see JavaScript handed in through a helper's parameter (`SelectableOptionRow(selected_expr=…)`): encode the value where that text is written.

⚠️ **A colon/`@` Alpine directive written as an underscore-kwarg renders DEAD, silently.** `x_on_click="open()"` → `x-on-click="open()"`, which Alpine never binds — no error, the click just does nothing. Always use the splat form for colon/`@`/dot attrs. Detect regressions: `grep -rn "x_on_\|x_bind_" ui/ adapters/inbound/`.

⚠️ **Add the ignore only where mypy reports the error.** `arg-type` is enforced on all first-party trees and `warn_unused_ignores = true`, so an ignore on a splat that type-checks (a `Button` splat) is itself an `[unused-ignore]` error. See `docs/patterns/ANY_USAGE_POLICY.md` § FastHTML boundary surfaces.

---

## Semantic HTML Foundation

HTMX enhances HTML — use semantic elements, not div soup:

```html
<!-- Structure elements -->
<header>  <nav aria-label="...">  <main>  <article>  <section>  <aside>  <footer>

<!-- Interactive elements (use these before reaching for custom JS) -->
<details><summary>Expandable</summary>Content</details>  <!-- No JS needed -->
<dialog>  <!-- Native modal -->

<!-- Tables (with proper semantics) -->
<table>
  <caption>User List</caption>
  <thead><tr><th scope="col">Name</th></tr></thead>
  <tbody hx-target="closest tr" hx-swap="outerHTML">
    <tr><td>Alice</td><td><button hx-delete="/users/1">Delete</button></td></tr>
  </tbody>
</table>
```

---

## Anti-Patterns

```html
<!-- ❌ Alpine fetching server data -->
<div x-data x-init="fetch('/api/users').then(...)">
<!-- ✅ Let HTMX handle server data -->
<div hx-get="/api/users" hx-trigger="load">

<!-- ❌ Both Alpine and HTMX controlling same visibility -->
<div x-show="visible" hx-get="/content">
<!-- ✅ Clear responsibility -->
<div x-data="{ loading: false }" @htmx:before-request="loading = true">
    <span x-show="loading">...</span>
    <div hx-get="/content" hx-trigger="load">...content...</div>
</div>

<!-- ❌ Unnecessary x-data nesting -->
<nav x-data="{ open: false }">
  <div x-data="{ dropdown: false }">  <!-- Can't easily access open -->
<!-- ✅ Single state container -->
<nav x-data="{ open: false, dropdown: false }">

<!-- ❌ Using GET for a mutation -->
<form hx-get="/tasks/create">
<!-- ✅ The verb the route registers — POST for /tasks/create -->
<form hx-post="/tasks/create">

<!-- ❌ Alpine inline component (use skuel.js instead) -->
<script>Alpine.data('myWidget', ...)</script>  <!-- In template -->
<!-- ✅ Add to a /static/js/ bundle: skuel.js if shared, page-local if one surface -->

<!-- ❌ Re-processing swapped content from an htmx:load listener: HTMX already
     processes hx-* attributes on swap, and Alpine 3's MutationObserver
     initializes new x-data trees automatically. Calling htmx.process() from
     htmx:load re-fires every hx-trigger="load" request — every fragment fetched
     twice; calling Alpine.initTree() there is redundant -->
<script>document.body.addEventListener('htmx:load', () => htmx.process(document.body))</script>
<!-- ✅ No glue code: let HTMX and Alpine handle their own initialization -->

<!-- ❌ Seeding x-data from a window global set by a sibling inline script
     in an HTMX fragment: htmx defers inline-script evaluation to the settle
     phase, but Alpine initializes the swapped tree first — the global is
     still undefined at init (broke PS "Start learning", 2026-07-05) -->
<script>window.SEED = {...}</script>
<div x-data="myWidget(window.SEED)">
<!-- ✅ Inline the JSON in the x-data expression (FastHTML: x-data=f"myWidget({json.dumps(seed)})") -->
<div x-data="myWidget({uid: 'ps.x', status: 'read'})">

<!-- ❌ x-for on a live element — children's loop-var expressions evaluate
     unscoped (ReferenceError) -->
<li x-for="dep in blocking" x-text="dep.title">
<!-- ✅ x-for lives on <template> -->
<template x-for="dep in blocking" :key="dep.uid"><li x-text="dep.title"></li></template>
```

---

## Key Files

| File | Purpose |
|------|---------|
| `/static/js/skuel.js` | The **shared** Alpine.data() components |
| `/static/js/{explore-reading,ku-reading,ps-detail}.js` | Page-local bundles, one component each |
| `/static/vendor/alpinejs/alpine.3.14.8.min.js` | Alpine.js (self-hosted) |
| `/ui/layouts/base_page.py` | HTMX + Alpine included automatically |

## See Also

- `skuel-ui` — SKUEL-specific patterns using HTMX + Alpine (forms, navigation, sidebars)
- `ui-css` — CSS layer and Tailwind utilities for styling interactive components
- `chartjs` — Chart.js visualization via `chartVis()` Alpine component
- HTMX Docs: https://htmx.org/docs/
- Alpine.js Docs: https://alpinejs.dev/
