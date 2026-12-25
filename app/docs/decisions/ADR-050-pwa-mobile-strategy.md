---
title: "ADR-050: PWA as Mobile Strategy"
updated: 2026-12-25
status: current
category: decisions
tags: [adr, decisions, mobile, pwa, service-worker]
related_skills: [pwa, security]
---

# ADR-050: PWA as Mobile Strategy

**Status:** Accepted

**Date:** 2026-03-16

**Decision Type:** Pattern/Practice

---

## Related Skills

For implementation guidance, see:
- [@pwa](../../.claude/skills/pwa/SKILL.md)

## Context

ADR-039 chose Hyperview for mobile: "one backend, two formats" (HTML for web, HXML for mobile). In practice, HXML requires a parallel rendering layer for every UI component — a React Native client, two markup formats to maintain, and app store deployment. For a solo analog-to-digital founder, this is an expensive path with no current consumers (zero routes serve HXML, zero tests exist).

SKUEL's design principles have since crystallized:
- **Open web standards** as the aligning factor — HTML is the format
- **No app store dependency** — not designing for Apple/Google ecosystems
- **Linux mobile support** — PWAs work natively on postmarketOS/Mobian browsers and F-Droid-friendly browsers
- **No design divergence** — one format (HTML), not two (HTML + HXML)

PWA extends SKUEL's existing HTML/HTMX architecture with installability, offline support, and push notifications using pure web standards. No new rendering layer. No React Native dependency.

---

## Decision

**Adopt Progressive Web App (PWA) as SKUEL's mobile strategy. Remove Hyperview groundwork.**

Implementation:
- Web app manifest (`/manifest.json`) for installability
- Service worker with network-first strategy for HTML/HTMX, cache-first for static assets
- Offline fallback page when network is unavailable and no cache exists
- PWA meta tags in base page head

**Hyperview groundwork removed:**
- `core/hxml/` package (element builders)
- `adapters/inbound/negotiation.py` (content negotiation) <!-- historical -->
- `docs/architecture/HYPERVIEW_STRATEGY.md` (strategy doc) <!-- historical -->

---

## Alternatives Considered

### Alternative 1: Hyperview (HXML)
**Description:** Server-rendered HXML for native mobile via React Native + Hyperview client.

**Why superseded:**
- Requires maintaining two rendering formats (HTML + HXML) for every UI component
- Requires React Native client app and app store deployment
- ~158 lines of groundwork code with zero consumers after months
- Contradicts "open web standards" and "no app store dependency" principles
- Locks into Apple/Google ecosystems for distribution

### Alternative 2: Capacitor / Cordova wrapper
**Description:** Wrap the web app in a native shell for app store distribution.

**Why rejected:** Still requires app store deployment. Adds a wrapper layer with no benefit over a PWA. Does not align with open web standards.

### Alternative 3: No mobile strategy (responsive web only)
**Description:** Rely entirely on responsive CSS in mobile browsers.

**Why rejected:** PWA adds installability and offline support with minimal effort on top of what responsive web already provides. The incremental cost is low; the user experience improvement is meaningful.

---

## Consequences

### Positive
- One format (HTML) for all platforms — zero rendering duplication
- No app store dependency — install directly from the browser
- Works on Linux mobile (postmarketOS, Mobian) and F-Droid browsers
- Leverages existing HTMX/FastHTML architecture unchanged
- Offline support via service worker caching
- Push notifications available via Web Push API (future)

### Negative
- iOS PWA support has limitations (no push notifications before iOS 16.4, limited background sync)
- No access to some native device APIs (NFC, Bluetooth, etc.)
- Less discoverable than app store listings

### Risks & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| iOS PWA limitations | Medium | Low | SKUEL targets open platforms; iOS is not the primary audience |
| Browser drops PWA support | Very Low | High | PWA is a W3C standard with broad industry adoption |
| Offline data conflicts | Low | Medium | Network-first strategy ensures fresh data when online |

---

## Implementation Details

### Files
- `static/manifest.json` — Web app manifest
- `static/service-worker.js` — Service worker (network-first HTML, cache-first static)
- `static/offline.html` — Offline fallback page
- `static/icons/` — App icons (192px, 512px, maskable, favicons)
- `ui/layouts/base_page.py` — PWA headers + service worker registration
- `ui/theme.py` — `pwa_headers()` function (pre-existing)

### Service Worker Strategy
- **HTML/HTMX requests:** Network-first, cache response for offline fallback
- **Static assets (`/static/*`):** Cache-first for performance
- **Offline navigation:** Falls back to `/offline.html`
- **Cache versioning:** `CACHE_VERSION` string for cache busting on deploy

---

## Amendment (2026-12-25): the runtime cache follows the signed-in account

**What was wrong.** The worker kept every ok network-first answer not marked `no-store` under its URL and answered from that cache with no network. Nothing emptied it when an account signed out, and the key held no account: the app's `Vary: Cookie` separates nothing in the Cache API, because the `Request` a worker holds exposes no `Cookie` header. So after a sign-out, and after another account had signed in, the earlier account's pages and fragments were still answered offline on that browser. Measured in Chrome 159 and Firefox 162 against the composed app (the record is the UserContext-fields ledger, [§ The offline cache follows the account, measured](../roadmap/usercontext-fields.md#the-offline-cache-follows-the-account-measured-2026-12-25-1923)).

**The rule (ruled 2026-12-25).** The runtime cache is emptied at sign-out and when another account signs in; the signed-in account keeps offline reading of its own pages; the static cache is untouched; no answer fetched before an emptying is kept after it; caches of an earlier version go when the new worker activates.

**The decision.** The worker watches the session doors itself and empties its own runtime cache: at any request to the sign-out path (when seen, and again when answered), at a POST to a sign-in path (when seen, and again at the next navigation), and when the sign-in page is shown, which only a browser holding no session is. The worker answers a `GET` to the sign-out path and so sees its answer arrive; it answers no other method and no sign-in, so from such a request until the navigation that follows it no answer is kept (a refused sign-in is answered with the form and no navigation; the sign-in sent from that page takes its place). Nothing is read from the cache while an emptying is under way, nor after one that failed until one succeeds; a failed emptying never changes the answer the server gave. It compares the request's origin with its own (`self.location.origin`) and then the path, so a request to another origin whose path is `/logout` empties nothing. No server change, no marker on answers, no new cookie. The mechanism, its table and its tests: [PWA Architecture § The runtime cache follows the account](../architecture/PWA_ARCHITECTURE.md#the-runtime-cache-follows-the-account). `CACHE_VERSION` is bumped, so the caches that held answers across accounts are deleted when the new worker activates.

**Why not the `Clear-Site-Data` header.** It is the platform's own answer to "sign-out clears the site", and it does not fit this cache. Measured on a 303 over `http://localhost`, in both engines:

- `Clear-Site-Data: "cache"` leaves Cache Storage as it was (the static and the runtime cache both remain). MDN describes the directive as clearing "locally cached data (the browser cache, see HTTP caching)".
- `Clear-Site-Data: "storage"` deletes every cache, the static one included, clears `localStorage` (the theme and sidebar choices), and unregisters the worker; in Chrome the navigation did not finish in 20 seconds when the answer passed through the worker.

It cannot name one cache, and it cannot catch a sign-in. The W3C draft adds that the header is "only respected on responses fetched over network, and not those served by a service worker", so a worker that answers the sign-out would have to step aside for it.

**Other mechanisms weighed.** A page telling the worker by `postMessage`: the sign-in pages do not register the worker, and a session that ended without a sign-out has no page to speak. The server marking every signed-in answer with an account marker: a header on every answer and more worker code, and it still needs the sign-out watch and the guard against answers in flight.

**What the rule costs the signed-in account (accepted).**

- Any sign-in attempt empties the cache, a wrong password included, because the worker empties when the POST is seen and cannot read who is signing in.
- A Sign out pressed with no network empties the cache although the server never ended the session.
- Any request from this origin to `/logout` empties it, whatever sent it.

The pages come back as they are next visited online.

**What the rule does not reach.**

- **Two tabs inside one sign-in.** The worker does not see a sign-in's answer; it counts the sign-ins it has seen and takes the next navigation for the answer to one. For an earlier account's answer to be kept through a sign-in, all of this must happen: a session is live in this browser (the earlier account's, or one that a sign-in in one tab has just begun); a sign-in is sent from another tab; and after the worker has seen that POST and before the server has answered it, a navigation that is not its answer takes its count, and the first tab then fetches more. What it fetches, until the server answers, is kept. Three such navigations were driven on the stand-in: the first tab navigating; with two sign-ins unanswered, the first one's redirect leading to a page that redirects again; and, after a navigation has taken a refused sign-in's count, that form sent again while another tab's sign-in is unanswered. With no such navigation nothing fetched in between is kept. Closing it exactly needs the worker to tell the sign-in's own redirect from another tab's navigation: by answering the POST itself, which this decision does not allow, or by `FetchEvent.resultingClientId`, which was not measured.
- **A session that ended without a sign-out, where nobody signs in after.** The ruled rule names the sign-out and the next sign-in. The sign-in page being shown closes most of the rest online: a browser whose session was revoked or has expired is sent to that page at its next visit, and the cache is emptied then. A browser that stays offline keeps the cache readable until it next reaches the server.
- **A cache that could not be emptied, once the worker has been stopped.** If `caches.delete` fails, the worker reads nothing from the runtime cache until an emptying succeeds; that mark is in its memory, and a worker the browser starts later reads the cache again. A durable mark would be written to the same storage that has just failed, and was not built.
- **A browser that never comes online again** keeps the older worker and its cache; nothing reaches it. Online, one navigation to any page of the app, the sign-in page included, fetches the new worker, and its activation deletes the caches of every other version (measured in both engines).
- **A door under a percent-encoded spelling.** The worker compares the path as the URL spells it and the server decodes it first, so a sign-in posted to an encoded spelling of the path empties nothing. No page of the app sends one; someone who types one has the browser in hand and can read its cache without it. Read, not run.
- **What is not the worker's.** Back after a sign-out can restore the earlier account's page from the browser's back/forward cache, and htmx keeps page snapshots in `localStorage` under `htmx-history-cache`. Both were measured and are filed in the ledger section above; neither is changed here. The sign-out is a `GET` (it also answers `HEAD` and `POST`), so anything on this origin that requests the path ends the session; that is filed there too.

**Browsers.** Run: headless Chrome 159 and headless Firefox 162, on `http://localhost` with the worker registered. Not run: Safari (WebKit) on any device, any mobile browser, and an installed PWA window. The mechanism uses the fetch event, `ExtendableEvent.waitUntil` and `CacheStorage.delete`. The Service Worker specification dispatches a fetch event for a navigation by the registration whose scope holds its URL, whatever the method, which is how the worker sees a sign-in sent from a page it does not control; that is read from the specification for WebKit and measured in the two engines above. The first person to use SKUEL on an iPhone should walk the four steps in [PWA Architecture § Testing Checklist](../architecture/PWA_ARCHITECTURE.md#testing-checklist), item 6.

---

## References
- [MDN: Progressive Web Apps](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps)
- [web.dev: Web App Manifest](https://web.dev/learn/pwa/web-app-manifest)
- [W3C: Web App Manifest Spec](https://www.w3.org/TR/appmanifest/)
- [MDN: Service Worker API](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API)
