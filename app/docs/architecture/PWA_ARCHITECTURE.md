---
title: PWA Architecture
updated: 2027-01-01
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
- **The page's own memory.** The browser's back/forward cache and htmx's history snapshots are not the worker's: [§ The page's own memory follows the account](#the-pages-own-memory-follows-the-account).

The list of doors is JavaScript and the routes are Python: `tests/unit/adapters/test_service_worker_session_doors.py` derives the routes that begin or end a session from the handlers that call `set_current_user` / `clear_current_user` and fails when the worker's list differs. The worker's logic is held by `tests/js/service-worker-session-doors.test.js`, which runs its source against stand-ins; what a browser does with it is walked by hand ([§ Testing Checklist](#testing-checklist), 6).

### The page's own memory follows the account

Three more things in the browser keep an account's pages, and none is the worker's:

- **htmx's history snapshots.** htmx 1.9 writes a copy of the page into `localStorage['htmx-history-cache']` before a swap that pushes or replaces the address, and again when a history restore begins, and shows it on Back and Forward with no request. In SKUEL that is a filtered Activity list (`HX-Push-Url`), the search results and the teacher's forms list (`HX-Replace-Url`), and the detail navigation (`hx-push-url`). The key is one store for every tab and every account on the origin. htmx keeps the ten newest snapshots, one an address, and knows of no session: nothing in it removes one when a session ends.
- **The back/forward cache.** The browser keeps the whole page, as it was, and shows it on Back and Forward with no request.
- **What was typed into a form.** For each entry of a tab's history the browser keeps what was typed or chosen in the page's form controls, and puts it back when it builds the page again for that entry: Back or Forward to a page that is not in its cache, and in Firefox a reload. It does so whichever session the server answers that request for.

`static/js/skuel.js`, which every page loads, makes all three follow the account (ADR-050, second amendment of 2026-12-25 and amendment of 2026-12-26). It keeps a **session mark** in `localStorage['skuel-session-mark']`: 128 random bits from `crypto.getRandomValues`, derived from nothing about the account, the session or the clock. The mark says one thing: a session door has been passed since.

| The moment | What the script sees | What it does |
|------------|----------------------|--------------|
| No session is left, or one is about to begin | A document that holds a form whose `action` is `/login/submit` or `/register/submit` is shown (the sign-in page, the registration page, the landing) | Removes the snapshots and writes a new mark. Each of those pages sends a signed-in reader on, so a browser holding a session is never shown one |
| A sign-in is sent | `submit` on such a form | The same, again: a tab left open may have written since the page was shown. It also notes, in the tab's `sessionStorage`, that a sign-in was sent from this tab |
| A sign-in is answered | The next document that tab loads finds the note | The same, once more, and the note is removed. Between the form being sent and the server answering, another tab can still load a page of the session the sign-in replaces, under the mark written when the form was sent |
| A sign-out is followed | `click` on a link to `/logout` | The same. The page it is followed from keeps the mark it loaded with, and writes no snapshot on its way out |
| Back or Forward restores a page from the back/forward cache | `pageshow` with `persisted` true | Compares the mark with the one the page loaded with. The same: the page is shown as it is. Another, or none: the page saves no more snapshots, is hidden and is reloaded, so the server answers for the session that is live now (the sign-in page when there is none; with no network, the worker's offline page). A page of no session is left out of this: see below |
| Back, Forward or a reload builds a page again for an entry of the tab's history | The navigation timing says `back_forward` or `reload`, a mark is kept, and the tab remembers no showing of this entry under that mark | The page is hidden as the script runs, in the head, and at `DOMContentLoaded` is asked for again as a new navigation that replaces its entry. The new entry holds nothing the browser kept for the old one. See below |
| Another tab passes a door | A `storage` event for the mark | Sets `hx-history="false"` on the document, which htmx reads as "save no snapshot of this page". It removes nothing: the event can reach a tab the browser had frozen long after the door, when the snapshots are the next session's |

Back and Forward inside a session are as they were: no door is passed, so the snapshots stay and the mark is the one each page loaded with (no request, online or offline).

**A restored page of no session is left as the browser shows it**, and passes no door. Two kinds of page hold nothing of an account: one that holds a sign-in form (the sign-in page, the registration page, the landing: each sends a signed-in reader on instead of showing one), and the password pages (`/forgot-password`, `/reset-password`, `/reset-password/submit`: their handlers answer with what the request typed and nothing of a session). There is nothing on them to hide, and reloading one has a cost: a page that answered a refused sign-in or a refused password request answered a POST, Firefox keeps such a page in its back/forward cache, and a reload of it stops at the browser's question whether to send the form again, behind a page already hidden (measured: a wrong password, the registration page, then Back showed a blank page in Firefox). So Back to any of them is what it was before this script: the form, as the browser kept it. Because a restored sign-in page passes no door, going Back to it while signed in and Forward again leaves the snapshots and the mark as they were, and Back inside the session still asks the server nothing.

A document that passes a door for its own session (a sign-in's answer) keeps up with the mark it writes, so the back/forward cache may show it again. A page that loads where no mark is kept writes the first one, and removes the snapshots written before any mark was: the first page loaded after this script arrives clears what earlier sessions left. At a door the old mark is removed before the new one is written, so where a mark cannot be kept (`localStorage` refused, or read and not written) none is left, and a page that finds no mark is reloaded at every restore; htmx keeps no snapshot there either.

**A page built again for an entry last shown under another mark is asked for again** (ADR-050, amendment of 2026-12-26), so the browser does not put back, for the next account, what an earlier account typed or chose and did not send.

- *What the tab remembers.* A page cannot read from its own mark which session its history entry was last shown under, so the tab keeps, in its `sessionStorage`, one item for each of its entries shown: `skuel-entry-shown-<key>`, holding the mark the entry was last shown under. A key is the Navigation API's (`navigation.currentEntry.key`): the browser's own random name for the entry, kept through a reload and through htmx's `replaceState`. (htmx writes its own object to `history.state` at each push and replace, so nothing can be kept there.) A page writes its own entry's item when it loads under the live mark, when it passes a door, and when htmx pushes an address, which makes a new entry (`currententrychange`). The items last until a door is passed in this tab, which removes them all (they are of the mark that ends there), or the tab is closed; no write removes another entry's item, because the Navigation API lists only this origin's entries around the current one, and an entry it does not list may still be in the tab, on the far side of another site. One item an entry and not one list, because Firefox shows a page its back/forward cache restores the `sessionStorage` it had when it was put away (measured in Firefox 162; Chrome 159 shows it the tab's current one): a list such a page wrote back would drop the entries shown since. The items hold nothing else: no address, nothing of the account, nothing typed.
- *The check.* A page whose navigation timing says `back_forward` or `reload`, where a mark is kept and the tab holds no item for the entry's key with that mark, was last shown under another mark. The check is made against the mark the document found, before it passes any door of its own: a sign-in whose answer was no document (a download, a stop, Back pressed before the answer came) is answered by the next document the tab loads, and that can be an earlier account's page built from history. Such a page is hidden at once (`<html hidden>`, set as the script runs in the head: Firefox has the values in place while it parses, Chrome once it has parsed), is not remembered, and at `DOMContentLoaded` calls `location.replace` with its own address: origin, path and query. That is a new navigation: the browser replaces the entry, and the new one holds none of the old one's form values (a reload would keep them). The address goes without its fragment, because a move to the same address with a fragment loads nothing and would leave the page hidden; and it is written whole, because a path that begins with two slashes, given alone, is read as another site's address.
- *The note.* Before it asks, the page writes `sessionStorage['skuel-asked-again']`: the key and the id of the entry asked for. The next document the tab loads reads and removes it. A replaced entry has the old key and a new id, so a document with the key and another id is the answer and is shown, however the engine reports it was loaded: without the note, an engine that reports the answer as built from history would ask for it without end. A document with the key and the same id is the old entry loaded again (the ask was stopped): it is asked for again, each time, and is never shown as the browser built it. Nothing asks without end on its own there: by the HTML Standard an entry that replaces another has a new id (seen in both engines), and each further ask follows a load a person made.
- *A page put away hidden.* A page whose ask is not yet answered when the reader moves on (another address, Back again) can go into the back/forward cache hidden. Shown again under the mark it loaded with, it gets no second `DOMContentLoaded`, so the `pageshow` handler asks for it again there, where no entry is named as the first ask of a new row (driven in Chrome 159, whose cache kept such a page: without this it comes back blank; Firefox 162 built the page again).
- *Inside one session nothing changes.* An entry shown under the live mark is remembered under it, so Back, Forward and reload put back what the learner typed exactly as before. A page the back/forward cache restores is not built again and is not touched by this.
- *A page of no session* (one that holds a sign-in form, a password page) is shown as the browser built it, as it is when the cache restores one.
- *No mark, no check.* Where `localStorage` is refused or does not keep a mark there is no session to tell apart, and a page built from history is left as the browser built it.
- *Where the note cannot be written* (the tab's `sessionStorage` refused) the page is shown as the browser built it. Nothing is left hidden by the script: every hidden page has either asked for itself again or been shown.
- *An engine with no Navigation API* names no entry (the API is in Chrome and Edge from 102, Firefox from 147 and Safari from 26.2, by MDN's compatibility data). There every page built from history while a mark is kept is asked for again, every time: the next account is never shown what the browser kept, and a learner's own typed text is not put back into a page built again on those engines. A page the cache restores is untouched there too. This is one condition in the script (`isShownUnderTheLiveMark`). With no entry to name, the note there counts the asks made in a row (`no-entry <n>`), and a page built from history is never the answer to one: Back pressed again before the answer came builds another entry, and that one is asked for again in its turn. After three such pages in a row the next is shown, so that an engine that reported the answer itself as built from history would not be asked without end. Chrome 159 and Firefox 162, with the API taken away, report the answer as `navigate` every time; Safari was not run.
- *What it costs.* For the next account, one more request for each earlier page it goes Back to. A learner who signs out and in again is not given back what they typed before the sign-out: those entries are of an earlier mark. Back to the sign-in page from the session that began on it costs one more request where the browser builds the page again: the server sends a signed-in reader on, and the page it sends them to is built for an entry last shown before the sign-in. Nothing typed is lost there.

What the two local engines do, measured in headless Chrome 159 and headless Firefox 162 against the composed app with two seeded accounts, each with the back/forward cache on and off: before this, the next account's Back to the life-path vision page, the task form and the search page showed the earlier account's typed text, checkboxes, radios and selections, in a form and out of one (Chrome with the cache off; Firefox with it on, through the reload above, and off), and in Firefox the task form's hidden goal picker held the earlier account's goal. With it, none in any of those walks, none when the next account goes Back before the page that answers its sign-in has come (the earlier account's page then answers the sign-in), and the walk's frames show none while `DOMContentLoaded` is held back 1.5 seconds. Inside one session a page typed in holds what it held before across another site in the same tab (Firefox with its cache off puts nothing back there under any script). A reload keeps the entry's key and id and the ask keeps the key and changes the id (both engines). When the ask finds no server, the worker answers it with the page it kept for the live session (both engines; where it kept none it answers the offline page: read in the worker, not driven), and with no worker the browser shows its own error page (Chrome's "This site can't be reached", Firefox's `about:neterror`): a page is on screen, and the next load is the live account's own. Chrome puts the values back after the parser has finished and before `pageshow`, Firefox as the parser creates each control: read in the source (Chromium `Document::SetParsingState` and `FormController::ScheduleRestore`; Gecko `nsContentUtils::GenerateStateKey`) and seen in the walk's timeline. **Safari is not verified**: no WebKit engine was run.

**A tab left open is not reloaded.** When the next account signs in from another tab, a tab the earlier account left open still shows that account's page until it is next loaded, and what it then fetches is the new account's. Reloading it at the `storage` event would close that, and would also throw away whatever was being typed in a tab whenever a learner signs in again elsewhere, so the script only stops it writing snapshots.

What it does not reach:

- **A page still on its way when a door is passed.** A page reads the mark when it loads, and the mark does not say which session the server rendered the page for. A page one tab asked for as the signed-in account, and which is parsed only after another tab's sign-out has reached the sign-in page (or after the answer of a sign-in posted over that session has loaded), loads under the new mark: it shows that account's page, as any tab left open does, and Back to it is not reloaded until the next door. It needs a navigation in one tab in flight across the other tab's whole round trip.
- **A snapshot being written as a door is passed.** htmx reads its store, builds the snapshot and writes the store back; a tab left open that is doing so in the milliseconds in which another tab passes a door can write after the removal.
- **A sign-in answered with a download.** A sign-in returns its reader to the address they asked for, and that can be a file (`/ui/analytics/download`): the sign-in page stays, so the door at the answer is passed only by the next page that tab loads. Until then a page another tab loaded while that sign-in was unanswered is taken for the new session's.
- **A session that ended only on the server** (expired, or ended from another browser), with no request since. The browser has not been told, so Back still restores the pages it holds. The first page navigation after it is redirected to the sign-in page, and the first htmx request is answered 401, on which the script goes to the sign-in page: each is a door. A JSON call answered 401 (`SKUEL.getJson`, `SKUEL.postJson`, a page's own `fetch`) shows its error and is not one.
- **The sign-out followed with no network.** The script removes the snapshots and Back shows the offline page, and the server never hears the sign-out: when the network returns that browser is still signed in. The same is true of the worker's emptying.
- **One frame.** The restored page is hidden before the reload is asked for; Chrome can still paint one frame of it first.
- **A sign-out that is not a click on a link** (the address typed, a bookmark). The sign-in page it lands on is a door; with no network nothing is.
- **A closed tab the next account reopens in Firefox.** Firefox's session store keeps a closed tab's form values and writes them into the page after it has loaded, by its own path and not the history entry's. Measured in Firefox 162: the earlier account closes the tab on a page it typed in, the next account signs in and reopens that tab from the browser's menu, and the eleven typed and chosen values are in the next account's page, after the page was asked for again. Only an `autocomplete="off"` on each control keeps a value out of that store (read in the source, `SessionStoreUtils.cpp`; measured), and it also ends the learner's own Back; no control carries one. A tab closed on a later page and reopened put nothing back. Chrome's reopened tab and a restored session in either browser were not driven.
- **The ask stopped by hand.** A person who presses Stop while a page is asking for itself again is left with a blank page until they reload it; the reload asks again (the note above).
- **An engine with no Navigation API, after three asks in a row.** The note there names no entry. A page built from history that follows three asks in a row, none of them answered (Back pressed again before each answer came, or each ask stopped and the page reloaded), is shown as the browser built it.
- **What an account typed and sent.** A form's POST itself leaves nothing of the account in the tab's history: no signed-in door answers one with a page, but for the CSRF refusal's, which names no one ([API_VALIDATION_PATTERNS.md](../patterns/API_VALIDATION_PATTERNS.md) § When to Use Each Pattern).
- **Back inside a pushed list in a tab left open across a sign-out.** The snapshots are gone, so htmx asks the server, which answers 401; htmx reports that as `htmx:historyCacheMissLoadError`, which the script's 401 handler does not hear: the address changes and the list on screen stays. Read, not driven.
- **Restoring a session when the browser starts again.** The browser shows what it kept; not driven.

The script's paths are held to the routes by the derivation the worker's are held to (`tests/helpers/session_doors.py`), read by `tests/unit/adapters/test_page_session_doors.py`, which also derives the pages that show a sign-in form and fails if one stops sending a signed-in reader on or is built on no layout that loads the script, fails if a password page the script names answers with anything but a page `AuthComponents` builds or a redirect, and fails when the vendored htmx stops keeping its snapshots where the script removes them (htmx 2 keeps them in `sessionStorage`: decide again then). The script's logic is held by `tests/js/skuel-session-doors.test.js`; what a browser does with it is walked by hand ([§ Testing Checklist](#testing-checklist), 7 and 8).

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

In addition to the service worker's `/offline.html` fallback for uncached navigation, SKUEL shows a sticky yellow banner directly below the top navbar (`sticky top-14 z-30`) on every page when the browser is offline, keeping bottom form buttons and chat composers unobstructed. This uses the `offlineIndicator` Alpine.js component (`static/js/skuel.js`) which listens to `online`/`offline` window events and reactively shows/hides the banner. The banner is rendered in `ui/layouts/base_page.py`.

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
7. **The page's own memory follows the account** (two accounts, one browser; Back is the browser's own button or gesture):
   1. Sign in as the first account. Open Tasks, set the Priority filter, open one task's page. Press Back, then Forward: the filtered list and the task's page, at once, as they were.
   2. Sign out. Press Back three times: the sign-in page each time (offline: the offline page), never the first account's list or task.
   3. Sign in as the second account. Press Back until the browser has no more history: never anything of the first account.
   4. As the second account repeat step 1: Back and Forward show the second account's own list and page, at once.
8. **What was typed and not sent is not put back for the next account** (two accounts, one browser, one tab):
   1. Sign in as the first account. Open the life-path vision page and type a sentence into the box; do not send it. Open Tasks → New task and type a title; do not send it. Follow a link to another page.
   2. Press Back twice, then Forward twice: each form shows what was typed (inside one session nothing changes).
   3. Sign out by the navbar link, and sign in as the second account on the page that follows.
   4. Press Back until the two forms have been passed: each is the second account's own page, its fields empty, with no flash of the first account's text. Reload each: still empty.
