---
title: PWA Architecture
updated: 2026-12-25
status: current
category: architecture
tags: [pwa, service-worker, offline, mobile]
related_skills: [pwa]
related_adrs: [ADR-050]
---
# PWA Architecture

**ADR:** [ADR-050: PWA Mobile Strategy](../decisions/ADR-050-pwa-mobile-strategy.md)
## Related Skills

For implementation guidance, see:
- [@pwa](../../.claude/skills/pwa/SKILL.md)

## Overview

SKUEL is a Progressive Web App (PWA). Users can install it from the browser on any platform — desktop, Android, Linux mobile (postmarketOS, Mobian), iOS. No app store required.

PWA extends SKUEL's existing HTML/HTMX architecture with three capabilities:

| Capability | Mechanism |
|------------|-----------|
| **Installability** | Web app manifest (`/manifest.json`) |
| **Offline support** | Service worker (`/service-worker.js`) |
| **App-like UX** | `display: standalone`, theme color, splash screen |

## Architecture Diagram

```
Browser / Installed PWA
┌──────────────────────────────┐
│  HTML/HTMX (same as web)     │
│  ┌────────────────────────┐  │
│  │   Service Worker        │  │
│  │   ┌──────────────────┐ │  │
│  │   │ Static Cache     │ │  │  cache-first: /static/*
│  │   │ (CSS, JS, icons) │ │  │
│  │   ├──────────────────┤ │  │
│  │   │ Runtime Cache    │ │  │  network-first: HTML, HTMX
│  │   │ (pages, frags)   │ │  │
│  │   └──────────────────┘ │  │
│  └────────────────────────┘  │
└──────────────────────────────┘
              │
              ▼
      FastHTML Backend
      (unchanged — same server)
```

## Service Worker Strategy

**File:** `/static/service-worker.js`

### Caching Strategies

| Request Type | Strategy | Rationale |
|-------------|----------|-----------|
| `/static/*` (CSS, JS, vendor, icons) | **Cache-first** | Versioned assets rarely change; fast loads |
| HTML navigation | **Network-first** | Content must be fresh when online |
| HTMX fragments (`HX-Request` header) | **Network-first** | Partial updates need server state |
| Everything else | **Network-first** | Default to freshness |

A network-first response is kept for offline use only when it is `ok` and not marked `Cache-Control: no-store` (`storable()` in `static/service-worker.js`). A route whose URL serves each account its own content marks its answer `no-store` — the journal download `GET /journals/je-out/{filename}` (`private, no-store`) and `/login` — so no later session on the same browser is answered with it offline (`tests/js/service-worker-no-store.test.js`).

### The runtime cache follows the account

The runtime cache is keyed by the URL alone. The app's answers carry `Vary: Cookie`, and it separates nothing here: the `Request` a worker holds exposes no `Cookie` header, so two accounts' answers at one URL match each other. One browser can hold more than one account over time, so the worker empties the runtime cache, and only that cache, whenever the session may have changed hands (ADR-050, amendment 2026-12-25):

| The moment | What the worker sees | When it empties |
|------------|----------------------|-----------------|
| A sign-out | A request to `/logout` on this origin, under any method | A `GET` (the worker answers it, as it did before): when the request is seen, and again when its answer arrives. Any other method (the browser sends it): when it is seen, and again at the next navigation; nothing is kept in between |
| A sign-in | A `POST` to `/login/submit` or `/register/submit` on this origin | When the POST is seen (the worker does not answer it: the browser sends it), and again at the next navigation, which is the redirect a sign-in is answered with; nothing is kept in between |
| No session is left | The sign-in page `/login` answered `ok` and not redirected | When the answer arrives. A signed-in reader is redirected away from that page, so a browser holding a session is never shown it |

Each emptying raises a count. `networkFirst()` reads the count before it fetches and keeps the answer only if the count has not moved, so an answer that was in flight during an emptying is not put back afterwards. The count is in the worker's memory, which is enough: a fetch in flight keeps the worker alive.

A door the browser sends itself is counted until a navigation follows it, and while any is counted no answer is kept. So what is fetched between a sign-in and its redirect is never in the cache, and two sign-ins sent before either is answered, each answered by one redirect, leave nothing of the first account for the second. A sign-in that is refused (a wrong password) is answered with the form again, at the sign-in's own path, and no navigation follows it; a sign-in sent from that page (its `referrer` is a sign-in path on this origin) takes the refused one's place in the count, so the pages opened after the right password are kept.

Nothing is read from the runtime cache before the latest emptying has ended. An emptying that fails (a storage error) never changes the answer the server gave; from then on nothing is read from the runtime cache until an emptying succeeds, and one is tried at each navigation.

The signed-in account keeps reading its own pages offline. What the rule costs it: any sign-in attempt empties the cache, a wrong password included; a Sign out pressed with no network empties it although the server never ended the session; any request from this origin to `/logout` empties it. The pages come back as they are next visited online.

What the rule does not reach:

- **A navigation that answers no sign-in, while one is unanswered.** The worker counts: it takes the next navigation for the answer to a door it left to the browser, and cannot tell which navigation answers which door. So a count owed to a sign-in that is still unanswered can be taken by something else, and what is fetched after that and before the sign-in's answer is kept. Three ways, each driven on the stand-in and each needing a second tab acting on this browser inside one sign-in's round trip: a tab navigates under a live session while another tab's sign-in is unanswered; two sign-ins are unanswered and the first is answered by a redirect to a page that redirects again; a refused sign-in's form is sent again while another tab's sign-in is unanswered, after a navigation has already taken the refused one's count. Telling the navigations apart would need the worker to answer the POST itself, or to read `FetchEvent.resultingClientId` (not measured).
- **A door asked for under a percent-encoded spelling.** The worker compares the path as the URL spells it; the server decodes it first. No page of the app spells a door that way.
- **A session that ended without a sign-out, on a browser that stays offline.** The cache is emptied when the sign-in page is next shown or the next sign-in is sent; both need the network.
- **A browser that holds an older worker and never comes online again** keeps that worker's cache. Online, one navigation fetches the new worker, and its `activate` deletes every cache of another version.
- **A cache that could not be emptied, after the worker has been stopped.** The mark that keeps the worker from reading such a cache is in its memory; a worker started later reads the cache again.
- **The page's own memory.** Back after a sign-out can restore the page from the browser's back/forward cache, and htmx keeps page snapshots in `localStorage`; neither is the worker's.

The list of doors is JavaScript and the routes are Python: `tests/unit/adapters/test_service_worker_session_doors.py` derives the routes that begin or end a session from the handlers that call `set_current_user` / `clear_current_user` and fails when the worker's list differs. The worker's logic is held by `tests/js/service-worker-session-doors.test.js`, which runs its source against stand-ins; what a browser does with it is walked by hand ([§ Testing Checklist](#testing-checklist), 6).

### Cache Names

```javascript
// One constant to bump; the other two DERIVE from it. The live value is in
// static/service-worker.js — deliberately not repeated here, since a version
// transcribed into a doc goes stale on the next bump.
const CACHE_VERSION = 'skuel-vN';                    // Bump to bust all caches
const STATIC_CACHE = `${CACHE_VERSION}-static`;      // Pre-cached + static assets
const RUNTIME_CACHE = `${CACHE_VERSION}-runtime`;    // Network-first responses
```

### Pre-cached Assets

`PRECACHE_URLS` in `static/service-worker.js` is the list, cached during the `install` event: the offline page, the shared CSS and JS, the app icons and the vendored libraries. It is not repeated here; `tests/unit/ui/test_vendored_asset_pins.py` holds it to the files on disk.

### Offline Behavior

When offline and no cached version exists for a navigation request, the service worker serves `/offline.html` — a self-contained page with no external dependencies that tells the user they're offline.

When offline and a cached version exists, the cached version is served transparently.

### Offline Status Indicator

In addition to the service worker's `/offline.html` fallback for uncached navigation, SKUEL shows a fixed yellow banner at the bottom of every page when the browser is offline. This uses the `offlineIndicator` Alpine.js component (`static/js/skuel.js`) which listens to `online`/`offline` window events and reactively shows/hides the banner. The banner is rendered in `ui/layouts/base_page.py`.

### Cache Busting on Deploy

Change `CACHE_VERSION` in `service-worker.js`. The `activate` event handler deletes all caches that don't match the current version names.

**When a bump is mandatory, not optional:** `cacheFirst()` caches *every*
`/static/` response, not just `PRECACHE_URLS` entries. So **any** change to a
file served under `/static/` — including page-local bundles that were never
precached (`output.css`, `explore-reading.js`) — must bump `CACHE_VERSION` in the same
change, or installed clients keep serving the stale asset indefinitely.
PRECACHE_URLS membership is not the trigger.

## Web App Manifest

**File:** `/static/manifest.json`
**Served at:** `/manifest.json` (root-level route in `adapters/inbound/pwa_routes.py`)

```json
{
  "name": "SKUEL",
  "short_name": "SKUEL",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#ffffff",
  "theme_color": "#2563eb",
  "icons": [...]
}
```

### Icons

| File | Size | Purpose |
|------|------|---------|
| `icon-192x192.png` | 192x192 | Standard app icon |
| `icon-512x512.png` | 512x512 | High-res / splash |
| `icon-512x512-maskable.png` | 512x512 | Adaptive icon (safe zone) |
| `favicon-32x32.png` | 32x32 | Browser tab |
| `favicon-16x16.png` | 16x16 | Browser tab (small) |

**Location:** `/static/icons/`

Current icons are blue placeholders with "S". Replace with branded icons when ready.

## Integration Points

### Base Page (`ui/layouts/base_page.py`)

`build_head()` includes `*pwa_headers()` from `ui/theme.py`:
- `<meta name="theme-color">` — browser chrome color
- `<meta name="apple-mobile-web-app-capable">` — iOS install support
- `<link rel="manifest">` — manifest link
- `<link rel="apple-touch-icon">` — iOS home screen icon
- Favicon links

`BasePage()` body includes service worker registration:
```javascript
if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/service-worker.js');
}
```

### Root-Level Routes (`adapters/inbound/pwa_routes.py`)

Three root-level routes serve PWA files from `/static/`:

| Route | File | Media Type |
|-------|------|------------|
| `/manifest.json` | `static/manifest.json` | `application/manifest+json` |
| `/service-worker.js` | `static/service-worker.js` | `application/javascript` |
| `/offline.html` | `static/offline.html` | `text/html` |

The service worker **must** be served from the root scope (`/`) to control the entire app. Serving from `/static/service-worker.js` would limit its scope to `/static/`.

### Theme (`ui/theme.py`)

`pwa_headers()` generates all PWA-related `<meta>` and `<link>` tags. It accepts `app_name` and `theme_color` parameters.

## File Map

| File | Purpose |
|------|---------|
| `static/manifest.json` | Web app manifest |
| `static/service-worker.js` | Service worker (caching, offline) |
| `static/offline.html` | Offline fallback page |
| `static/icons/` | App icons (5 files) |
| `ui/theme.py` | `pwa_headers()` function |
| `ui/layouts/base_page.py` | PWA header integration + SW registration + offline banner |
| `adapters/inbound/pwa_routes.py` | Root-level PWA routes |

## Adding New Static Assets to Offline Cache

To make a new static asset available offline, add it to `PRECACHE_URLS` in `static/service-worker.js`:

```javascript
const PRECACHE_URLS = [
  '/offline.html',
  '/static/css/main.css',
  // Add new asset here:
  '/static/css/<new-asset>.css',
];
```

Then bump `CACHE_VERSION` to force re-caching.

## Testing Checklist

1. **Installability:** Chrome DevTools -> Application -> Manifest shows valid manifest
2. **Service worker:** DevTools -> Application -> Service Workers shows registered + active
3. **Offline:** DevTools -> Network -> Offline checkbox; cached pages load, uncached shows offline page
4. **HTMX:** With SW active, HTMX partial updates still work (network-first ensures fresh content)
5. **Lighthouse:** Run Lighthouse PWA audit — should pass installability and offline checks
6. **The cache follows the account** (two accounts, one browser; "offline" is airplane mode or DevTools -> Network -> Offline):
   1. Sign in as the first account; open Tasks, one task's page and Insights.
   2. Sign out. Go offline and ask for each of the three addresses again: each shows the offline page, none shows the first account's content.
   3. Go online and sign in as the second account. Go offline and ask for the first account's task page, Tasks and Insights: the offline page each time.
   4. Go online; as the second account open Tasks and Insights. Go offline and open them again: the second account's own content.
