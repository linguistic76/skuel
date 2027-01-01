---
name: pwa
description: >-
  Expert guide for SKUEL's Progressive Web App — service worker, web app
  manifest, offline support, caching strategies, and session-scoped runtime
  cache clearing. Use when working on PWA installability, service workers,
  offline fallbacks, or mobile web behavior.
---

# PWA (Progressive Web App) Skill

## Quick Reference

SKUEL is a PWA — installable from the browser, works offline, no app store. One format (HTML), one backend, open web standards.

**ADR:** [ADR-050](/docs/decisions/ADR-050-pwa-mobile-strategy.md)
**Architecture:** [PWA Architecture](/docs/architecture/PWA_ARCHITECTURE.md)

## File Map

| File | Purpose |
|------|---------|
| `static/manifest.json` | Web app manifest (installability) |
| `static/service-worker.js` | Caching + offline support |
| `static/offline.html` | Offline fallback (self-contained) |
| `static/icons/` | App icons (192px, 512px, maskable, favicons) |
| `ui/theme.py` | `pwa_headers()` — meta tags + manifest link |
| `ui/layouts/base_page.py` | Integrates `pwa_headers()` + SW registration + offline banner |
| `adapters/inbound/pwa_routes.py` | Root-level routes for manifest, SW, offline |

## Service Worker Caching Strategies

```
/static/*  ──→  Cache-first   (fast loads, assets rarely change)
HTML pages ──→  Network-first (fresh content when online, cache when offline)
HTMX frags ──→  Network-first (partial updates need server state)
Offline    ──→  /offline.html (self-contained fallback)
```

A network-first response marked `Cache-Control: no-store` is never kept (`storable()`), so a
URL that serves each account its own content (the journal download, `/login`) cannot answer a
later session offline.

### The runtime cache follows the signed-in account

The runtime cache is keyed by URL alone (`Vary: Cookie` separates nothing in the Cache API: a
worker's `Request` exposes no `Cookie` header), so the worker empties it, and never the static
cache, whenever the session may have changed hands (ADR-050, amendment 2026-12-25):

- a request to `/logout` on this origin, any method: when it is seen and again when it is answered;
- a `POST` to `/login/submit` or `/register/submit`: when it is seen (the worker does not answer
  it) and again at the next navigation, the redirect a sign-in is answered with; nothing is kept
  in between (the same for a sign-out under any method but `GET`, which the browser sends too).
  A refused sign-in is answered with the form and no navigation: the sign-in sent from that
  page takes its place in the count;
- the sign-in page `/login` answered ok and not redirected: only a browser with no session is
  shown it.

`networkFirst()` keeps no answer whose request began before the latest emptying, so one in
flight is not put back, and reads nothing from the cache while an emptying is under way or
after one that failed (until one succeeds, tried at each navigation). The signed-in account keeps offline reading of its own pages. Three
costs to it, accepted:

- Any sign-in attempt empties the cache, a wrong password included.
- A Sign out pressed with no network empties the cache although the server never ended the session.
- Any request from this origin to `/logout` empties it.

**A new route that begins or ends a session** (a handler that calls `set_current_user` or
`clear_current_user`) must be in the worker's `SIGN_IN_PATHS` / `SIGN_OUT_PATH`:
`tests/unit/adapters/test_service_worker_session_doors.py` derives the routes from source and
fails when the two differ. A sign-in door is a `POST` only; the sign-in page must keep
redirecting a signed-in reader. Do not reach for the `Clear-Site-Data` header: `"cache"` does
not touch Cache Storage and `"storage"` deletes the static cache, `localStorage` and the
worker's registration (measured; the ADR amendment has both).

What the rule does not reach (another tab navigating inside one sign-in; a browser that stays
offline): [PWA Architecture § The runtime
cache follows the account](/docs/architecture/PWA_ARCHITECTURE.md#the-runtime-cache-follows-the-account).

### The page's own memory follows the signed-in account

The worker's cache is not the only thing in the browser that keeps a page. htmx 1.9 keeps
snapshots for Back and Forward in `localStorage['htmx-history-cache']` (one store for every tab
and account; htmx keeps the ten newest and knows of no session), and the browser keeps whole pages in its back/forward
cache. `static/js/skuel.js` makes both follow the account (ADR-050, second amendment of
2026-12-25), at the same doors, read from the page. The browser also keeps, for each entry of
a tab's history, what was typed or chosen in the page's form controls, and puts it back when
it builds the page again; the script keeps that from the next account too (ADR-050, amendment
of 2026-12-26):

- a document that holds a form posting to `/login/submit` or `/register/submit` is shown, that
  form is sent, the document that answers it loads (a note in the tab's `sessionStorage`), or
  a link to `/logout` is followed: the snapshots are removed and a new random mark is written
  to `localStorage['skuel-session-mark']`. A page that loads where no mark is kept writes the
  first one;
- a page restored from the back/forward cache (`pageshow`, `persisted`) under another mark than
  the one it loaded with, or under none, is hidden and reloaded; under the same mark it is
  shown as it is. A page of no session is never hidden or reloaded and passes no door: one
  that holds a sign-in form, and the password pages the script names (`NO_SESSION_PATHS`).
  A new page a signed-out reader reaches by POST and that holds no sign-in form belongs in
  that list, and `tests/unit/adapters/test_page_session_doors.py` holds what may be in it;
- a page the browser builds again from the tab's history (navigation timing `back_forward` or
  `reload`) for an entry that was last shown under another mark is hidden as the script runs
  and, at `DOMContentLoaded`, asked for again with `location.replace` (its origin, path and query):
  the new entry holds none of the form values the browser kept for the old one. The tab
  remembers, in `sessionStorage`, one item for each of its entries shown
  (`skuel-entry-shown-<the Navigation API key>`, holding the mark it was last shown under),
  and nothing else; a door passed in the tab removes those items, and no write removes
  another entry's (the Navigation API does not list an entry across another site); the check
  reads the mark the document found, before any door of its own;
  `sessionStorage['skuel-asked-again']` names
  the entry asked for (key and id) for the one document that answers. An entry shown under the
  live mark is left as the browser built it, so a learner's own typed text comes back as
  before. On an engine with no Navigation API (before Chrome 102, Firefox 147, Safari 26.2)
  every page built from history while a mark is kept is asked for again (the note counts the
  asks in a row there, and the page after three unanswered ones is shown); a page put away
  hidden, its ask unanswered, is asked for again when the back/forward cache shows it;
- a page whose mark is no longer the mark sets `hx-history="false"` on its document, so it
  writes no more snapshots: a tab that sees the mark change (`storage` event; it is not
  reloaded, typed text would be lost, and it removes nothing: the snapshots may by then be
  the next session's), a restored page on its way to its reload, and the page a sign-out is
  followed from.

Back and Forward inside a session make no request, online or offline, as before.

**`skuel.js` is precached**, so a change to it needs a `CACHE_VERSION` bump. **The doors are the
worker's doors**: `tests/unit/adapters/test_page_session_doors.py` holds the script's
`SIGN_IN_PATHS` / `SIGN_OUT_PATH` to the routes by the worker test's derivation
(`tests/helpers/session_doors.py`), derives the pages that show a sign-in form (each must send
a signed-in reader on and be built on `AuthPage` or `BasePage`, which load the script), and
fails when the vendored htmx stops keeping its snapshots where the script removes them (htmx 2
uses `sessionStorage`: decide again at that upgrade). Do not reach for `Cache-Control: no-store`
or `Clear-Site-Data: "cache"` to keep a page out of the back/forward cache: both were measured
and neither does it (the ADR amendment has them).

What it does not reach (a session ended only on the server; a sign-out followed offline; a tab
left open; a page in flight across another tab's door; one frame in Chrome; a closed tab the
next account reopens in Firefox, whose session store writes the typed values in after load;
Safari, which was not run): [PWA Architecture § The page's own memory follows the
account](/docs/architecture/PWA_ARCHITECTURE.md#the-pages-own-memory-follows-the-account).
Do not reach for `autocomplete="off"` to keep typed text from the next account: on a form it
does not reach a control outside one, and on every control it also ends the learner's own
Back (both measured).

A non-ok answer (404, 401, 403, 405) is passed through as it is and never cached. Every answer
a navigation can receive must carry a `Content-Type`: Chrome refuses an untyped one the worker
passes through and shows its own "This site can't be reached (ERR_INVALID_RESPONSE)" screen
(measured with FastHTML's built-in 404, which SKUEL's status handlers replace — every branch of
`adapters/inbound/status_pages.py` answers a type). The worker registers on any `BasePage`,
signed in or not (the sign-in pages, `AuthPage`, do not register it), so a browser that has opened
one page in the page shell holds it.

### Key Constants

```javascript
// The live value is in static/service-worker.js; bump this one, the other two derive.
const CACHE_VERSION = 'skuel-vN';   // Bump to bust all caches on deploy
const STATIC_CACHE = `${CACHE_VERSION}-static`;
const RUNTIME_CACHE = `${CACHE_VERSION}-runtime`;
```

### Pre-cached Assets (install event)

`PRECACHE_URLS` in `static/service-worker.js` is the list — read it there, never
from this page. It covers the offline page, the shared CSS/JS, the app icons and
every vendored library. A list here went stale the moment the vendor entries were
added (this page carried 7 of 14 for months), and the cost of a wrong one is not
cosmetic: `install` calls `cache.addAll()`, which rejects **wholesale** on a
single 404, so one bad path breaks service-worker install for every client.

`tests/unit/ui/test_vendored_asset_pins.py` pins the real list to the files on
disk and to `ui/theme.py`'s version constants.

## Common Tasks

### Adding a new static asset to offline cache

1. Add the path to `PRECACHE_URLS` in `static/service-worker.js`
2. Bump `CACHE_VERSION` (e.g., `'skuel-v9'` → `'skuel-v10'`) — read the current value from the file, never from this page

### Changing any `/static/` file — bump `CACHE_VERSION`

`cacheFirst()` caches **every** `/static/` response, not just `PRECACHE_URLS`
entries. So editing any file served under `/static/` — page-local bundles like
`explore-reading.js` and the generated `output.css` included — requires bumping
`CACHE_VERSION` in the same change, or installed clients keep serving the stale
asset indefinitely. PRECACHE_URLS membership is not the trigger.

### Forcing cache refresh on deploy

Change `CACHE_VERSION` in `static/service-worker.js`. The `activate` handler automatically deletes old caches.

### Adding PWA headers to a new page type

```python
from ui.theme import pwa_headers

# In any <head> builder:
Head(
    *pwa_headers(),
    # ... other elements
)
```

`pwa_headers()` returns: theme-color meta, apple-mobile-web-app meta, manifest link, icon links.

### Updating the manifest

Edit `static/manifest.json`. Key fields:
- `name` / `short_name` — app name
- `start_url` — entry point when installed
- `display` — `standalone` (no browser chrome) or `minimal-ui`
- `theme_color` — browser chrome / status bar color
- `icons` — array of icon objects (need 192px + 512px minimum)

### Replacing placeholder icons

Replace files in `static/icons/` with branded versions. Required sizes:
- `icon-192x192.png` — standard icon
- `icon-512x512.png` — high-res / splash screen
- `icon-512x512-maskable.png` — adaptive icon with safe zone padding
- `favicon-32x32.png` and `favicon-16x16.png` — browser tab

## Root-Level Routes

The service worker must be served from root scope (`/service-worker.js`, not `/static/service-worker.js`) to control the entire app. Three routes in `adapters/inbound/pwa_routes.py`, registered in Section 4 of `_wire_all_routes()`:

```python
# adapters/inbound/pwa_routes.py
from starlette.responses import FileResponse

from adapters.inbound.fasthtml_types import Request, RouteDecorator

_static_dir = Path.cwd() / "static"

def create_pwa_routes(rt: RouteDecorator) -> None:
    @rt("/manifest.json")
    def pwa_manifest(request: Request) -> FileResponse:
        return FileResponse(_static_dir / "manifest.json", media_type="application/manifest+json")

    @rt("/service-worker.js")
    def pwa_service_worker(request: Request) -> FileResponse:
        return FileResponse(_static_dir / "service-worker.js", media_type="application/javascript")

    @rt("/offline.html")
    def pwa_offline(request: Request) -> FileResponse:
        return FileResponse(_static_dir / "offline.html", media_type="text/html")
```

## Offline Status Indicator

When the browser loses connectivity, a sticky yellow banner appears directly below the top navbar on every page: "You are offline. Some features may be unavailable." It auto-dismisses when connectivity returns and never covers bottom form submit buttons or chat composers.

**Implementation:**
- Alpine.js component `offlineIndicator` in `static/js/skuel.js` — listens to `online`/`offline` window events
- Banner rendered in `ui/layouts/base_page.py` with `x-data="offlineIndicator"` / `x-show="isOffline"`
- Separate from the service worker's `/offline.html` fallback (which handles uncached navigation requests)

## Testing

1. **Manifest:** Chrome DevTools → Application → Manifest
2. **Service Worker:** DevTools → Application → Service Workers (registered + active)
3. **Offline:** DevTools → Network → Offline checkbox
   - Cached pages load from cache
   - Uncached pages show offline fallback
4. **HTMX:** Verify partial updates still work with SW active
5. **Lighthouse:** Run PWA audit — should pass installability + offline
6. **The cache follows the account:** two accounts in one browser, four steps
   ([PWA Architecture § Testing Checklist](/docs/architecture/PWA_ARCHITECTURE.md#testing-checklist), item 6).
   `tests/js/service-worker-session-doors.test.js` runs the worker's source against stand-ins
   (`tests/js/helpers/load-service-worker.js`); a stand-in proves the worker's logic, not a
   browser's, so a change to the rule is walked in a real browser too. Safari and an installed
   PWA window have not been walked.

## Design Decisions

- **Network-first for HTML** — SKUEL is server-rendered, not SPA. Content must be fresh when online.
- **Cache-first for static** — CSS/JS/vendor assets are versioned and rarely change mid-session.
- **No app store** — aligns with open web standards, Linux mobile support (postmarketOS, Mobian).
- **No second rendering format** — PWA uses the same HTML as web.

## Deep Dive Resources

- [PWA Architecture](/docs/architecture/PWA_ARCHITECTURE.md) — full architecture doc
- [ADR-050](/docs/decisions/ADR-050-pwa-mobile-strategy.md) — decision record
- [MDN: Progressive Web Apps](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps)
- [MDN: Service Worker API](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API)
