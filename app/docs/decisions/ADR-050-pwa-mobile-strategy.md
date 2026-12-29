---
title: "ADR-050: PWA as Mobile Strategy"
updated: 2026-12-28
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

**What was wrong.** The worker kept every ok network-first answer not marked `no-store` under its URL and answered from that cache with no network. Nothing emptied it when an account signed out, and the key held no account: the app's `Vary: Cookie` separates nothing in the Cache API, because the `Request` a worker holds exposes no `Cookie` header. So after a sign-out, and after another account had signed in, the earlier account's pages and fragments were still answered offline on that browser. Measured in Chrome 159 and Firefox 162 against the composed app (the record is the UserContext-fields ledger, [§ The offline cache follows the account, measured](../roadmap/done/usercontext-fields.md#the-offline-cache-follows-the-account-measured-2026-12-25-1923)).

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
- **What is not the worker's.** Back after a sign-out can restore the earlier account's page from the browser's back/forward cache, and htmx keeps page snapshots in `localStorage` under `htmx-history-cache`. Both were measured and are filed in the ledger section above; neither is changed by this amendment, and both are closed by the next one. The sign-out is a `GET` (it also answers `HEAD` and `POST`), so anything on this origin that requests the path ends the session; that is filed there too.

**Browsers.** Run: headless Chrome 159 and headless Firefox 162, on `http://localhost` with the worker registered. Not run: Safari (WebKit) on any device, any mobile browser, and an installed PWA window. The mechanism uses the fetch event, `ExtendableEvent.waitUntil` and `CacheStorage.delete`. The Service Worker specification dispatches a fetch event for a navigation by the registration whose scope holds its URL, whatever the method, which is how the worker sees a sign-in sent from a page it does not control; that is read from the specification for WebKit and measured in the two engines above. The first person to use SKUEL on an iPhone should walk the four steps in [PWA Architecture § Testing Checklist](../architecture/PWA_ARCHITECTURE.md#testing-checklist), item 6.

---

## Amendment (2026-12-25): the page's own memory follows the signed-in account

**What was wrong.** Two things in the browser kept an account's pages through a sign-out, and neither is the worker's. htmx 1.9 keeps a copy of the page in `localStorage['htmx-history-cache']` for Back and Forward (written before a swap that pushes or replaces the address): one store for every tab and account on the origin, holding the ten newest snapshots (one an address), and nothing in htmx removes one when a session ends. The browser keeps whole pages in its back/forward cache. Measured in headless Chrome 159 and Firefox 162 against the composed app: after a sign-out, Back restored the earlier account's page, online and offline; the snapshot outlived the sign-out and the next account's sign-in, and that account's third Back showed the earlier account's task list with no request to the server (the record is the UserContext-fields ledger, [§ Nothing of an account's pages is left in the browser after a sign-out, measured](../roadmap/done/usercontext-fields.md#nothing-of-an-accounts-pages-is-left-in-the-browser-after-a-sign-out-measured-2026-12-25-1924)).

**The rule (ruled 2026-12-25).** Nothing of an account's pages is left in the browser after a sign-out: htmx's snapshots are removed where a session ends or begins; a page the back/forward cache restores is reloaded when the session it was rendered for has ended; Back and Forward inside a session stay as they are.

**The decision.** `static/js/skuel.js`, loaded by every page, does both, with no server change, no header and no cookie. It keeps a random mark in `localStorage` that says only "a session door has been passed since". At a door (a document that holds a sign-in form is shown, that form is sent, the document that answers it loads, a link to the sign-out is followed) it removes htmx's snapshots and writes a new mark. A page the back/forward cache restores compares the mark with the one it loaded with and reloads when they differ or none is kept, so the server answers for the session that is live now. A restored page of no session (one that holds a sign-in form, or a password page) is left as the browser shows it and passes no door: it holds nothing of an account, and a reload of one that answered a refused sign-in stops in Firefox at the question whether to send the form again, behind a hidden page (measured, in the review). A page whose mark is no longer the mark stops writing snapshots (htmx's own `hx-history="false"`): a tab that sees the mark change, which is not reloaded, a restored page on its way to its reload, and the page a sign-out is followed from. The mechanism, its table and its tests: [PWA Architecture § The page's own memory follows the account](../architecture/PWA_ARCHITECTURE.md#the-pages-own-memory-follows-the-account).

**What the documentation says.**

- htmx 1.9, of its snapshots: "Set the `hx-history` attribute to `false` on any element in the current document, or any html fragment loaded into the current document by htmx, to prevent sensitive data being saved to the localStorage cache when htmx takes a snapshot of the page state" ([hx-history](https://v1.htmx.org/attributes/hx-history/)). Its documentation names no way to remove the snapshots already kept, short of keeping none (`historyCacheSize` 0). htmx 2.0.5's changelog: "Local history cache now uses `sessionStorage` rather than `localStorage` so cross-tab contamination doesn't occur".
- web.dev, of the back/forward cache: "it's good to always update the page after a `pageshow` event if `event.persisted` is `true`", with a sample that reloads, and "A reload has the advantage that will still preserve the history (to allow forward navigations), but a redirect may be more appropriate in some cases" ([Back/forward cache](https://web.dev/articles/bfcache)).
- WebKit, of the same event: "Instead of firing only at the single discrete moment when a page is “loaded” the pageshow event is also fired when pages are restored from the Page Cache" ([WebKit Page Cache II](https://webkit.org/blog/516/webkit-page-cache-ii-the-unload-event/)); and, to someone asking for `Cache-Control` to keep a page out of that cache: "Cache-control only affects HTTP cache, and back/forward cache is a completely separate concept. You may want to look into using pagehide/pageshow events" ([WebKit bug 214361](https://bugs.webkit.org/show_bug.cgi?id=214361)).

**Other mechanisms weighed**, each measured in both engines:

- *htmx keeping no snapshot* (`historyCacheSize` 0, or `hx-history="false"` on every page). It closes the snapshot. Back and Forward in a filtered list then ask the server twice each time (about 70 to 85 ms where the snapshot took 20 to 40), and with no network they change the address and leave the list as it was. Back inside a session is the condition this rule keeps.
- *`Cache-Control: no-store` on signed-in pages.* With every page so marked, Firefox still restored the earlier account's list after a sign-out (over http, where it was run). Chrome kept such pages out of the back/forward cache, inside a session too (two requests for each Back between two pages), and the worker keeps no `no-store` answer, so offline reading would end. web.dev: "Making a page ineligible for bfcache through the use of `Cache-Control: no-store` is a bad approach that harms performance for your users."
- *`Clear-Site-Data: "cache"` on the sign-out.* MDN says of it: "Depending on the browser, this might also clear out things like pre-rendered pages, backwards-forwards cache, script caches, WebGL shader caches, or address bar suggestions." Sent on the sign-out's answer, both engines still restored the earlier account's page.
- *Asking the server at each restore* who is signed in. A request at every Back, and an answer of "someone is" leaves the earlier account's page on screen for the next account.

**What it costs the signed-in account.** Nothing online, by measurement: Back and Forward in a filtered list and between two pages make no request and take the time they took, and work offline as before. A sign-in page shown removes the snapshots, so a learner who is signed out and in again starts with none.

**What it does not reach.**

- **A page still on its way when a door is passed.** The mark is read when a page loads and does not say which session the server rendered it for. The door is passed when a sign-in is sent and again when its answer loads, so a page another tab loads as the earlier account in between is not kept as the new session's (measured: it was, before the second passing). A page asked for as the earlier account and parsed only after that answer has loaded, or only after another tab's sign-out has reached the sign-in page, is still taken for a page of the mark it finds: shown, as a tab left open is, and not reloaded on Back until the next door. It needs a navigation in one tab in flight across the other tab's whole round trip. Closing it needs the page to know when it was asked for or which session rendered it: a time kept beside the mark and compared with the navigation's start, or a value from the server; neither is built.
- **A snapshot being written as a door is passed** by a tab left open, in the milliseconds in which another tab passes it, can land after the removal. Removing the snapshots again when the tab sees the mark change was built in the review and taken out: that event can reach a tab the browser had frozen long after the door, and would remove the next session's snapshots.
- **A sign-in answered with a download** (its return address a file): the sign-in page stays, and the door at the answer is passed only by the next page that tab loads. Closing it needs the server to say that a session began, which is a change to what the server sends.
- **A session that ended only on the server**, with no request since: the browser has not been told. The first page navigation or htmx request after it lands on the sign-in page, which is a door; a JSON call answered 401 shows its error and is not one. Asking the server at every Back was weighed above.
- **The sign-out followed with no network.** The snapshots go and Back shows the offline page; the server never hears the sign-out, so that browser is still signed in when the network returns. This protects the offline stretch only.
- **A tab left open** across the next account's sign-in shows the earlier account's page until it is next loaded, and what it then fetches is the new account's. It writes no snapshot. It is not reloaded: text being typed in a tab would be lost whenever a learner signs in again elsewhere.
- **One frame.** The restored page is hidden before the reload is asked for; with the answer held back 1.5 seconds, Chrome painted one frame of the old page first in 5 runs of 6, and Firefox none.
- **Reopening a closed tab, restoring a session**: not driven.

**Browsers.** Run: headless Chrome 159 and headless Firefox 162, on `http://localhost`; a back/forward-cache restore is a real history traversal whose `pageshow` reported `persisted` true. Not run: Safari (WebKit) on any device, any mobile browser, https, a hardware Back gesture, an installed PWA window. The script uses `pageshow` and its `persisted` flag, `localStorage`, the `storage` event and `crypto.getRandomValues`. The first person to use SKUEL on an iPhone should walk the four steps in [PWA Architecture § Testing Checklist](../architecture/PWA_ARCHITECTURE.md#testing-checklist), item 7.

**When htmx is upgraded.** htmx 2 keeps its snapshots in `sessionStorage`, which ends with the tab and is shared with no other. The removal at the doors then removes nothing and the next account in the same tab can still be shown a snapshot: `tests/unit/adapters/test_page_session_doors.py` fails on that upgrade so the decision is made again.

---

## Amendment (2026-12-26): what an account typed and did not send is not put back for the next account

**What was wrong.** A browser keeps, with each entry of a tab's history, what was typed or chosen in the page's form controls, and puts it back when it builds the page again for that entry. It does so whichever session the server answers the request for. The second amendment of 2026-12-25 recorded it as not reached. Measured in headless Chrome 159 and headless Firefox 162 against the composed app, two seeded accounts: the first account types into a form and does not send it, follows a link, signs out; the second signs in on the page that follows and presses Back three times. With the back/forward cache off, Chrome put 11 values of the first account into the second account's life-path vision page (the text, a textarea, a checkbox, a radio, a select and a multiple select, in a form and outside one), 6 into the task form and 1 into the search page; Firefox, with the cache on (through the reload the second amendment added) and off, 13, 6 and 1, the 13 and the 6 including hidden inputs, one of them the task form's goal picker holding the first account's goal. A password, a file and editable text were never put back into a page built again. Chrome with its cache on put nothing back: the restored page is reloaded, and Chrome puts nothing back on a reload.

**The rule (ruled 2026-12-26).** After a session changes hands, no page the next account reaches by Back, Forward, a reload or any other step through the tab's history shows in a form control a value the earlier account typed or chose and did not send, not even for a moment. Inside one session nothing changes: a learner's own typed text is put back as before.

**The decision.** `static/js/skuel.js` asks again, as a new navigation, for a page the browser builds from the tab's history for an entry last shown under another mark. The tab remembers the mark each of its entries was last shown under, in its `sessionStorage`: one item an entry, named by the Navigation API's key and holding the mark; a door passed in the tab removes them all, and no write removes another entry's item (the Navigation API lists only this origin's entries around the current one, so an entry it does not list may still be in the tab, across another site). A page whose navigation timing says `back_forward` or `reload`, where a mark is kept and the tab holds no item for its entry's key with that mark, is hidden as the script runs in the head and at `DOMContentLoaded` calls `location.replace` with its own origin, path and query; the check reads the mark the document found, before any door of its own (a sign-in whose answer was no document is answered by the next document the tab loads, which can be an earlier account's page); a note in `sessionStorage` names the entry asked for, by key and id, for the one document that answers (where the engine names no entry it counts the asks made in a row, and a page built from history is no answer to one); a page put away hidden, its ask unanswered, is asked for again when the back/forward cache shows it. No server change, no header, no cookie, no attribute on any form.

**What the documentation says.**

- The HTML Standard, of what a session history entry holds: "persisted user state, which is implementation-defined, initially null", with the note "For example, some user agents might want to persist the values of form controls" ([Session history entries](https://html.spec.whatwg.org/multipage/browsing-the-web.html#session-history-entries)). A navigation makes a new entry, so its state starts empty; a traversal and a reload keep the entry. The Standard does not say when in a page's load the values land.
- The HTML Standard, of the Navigation API's entry: its `key` is "A user agent-generated random UUID string representing this navigation history entry's place in the navigation history list. This value will be reused by other `NavigationHistoryEntry` instances that replace this one due to "replace" navigations, and will survive reloads and session restores", and its `id` "A user agent-generated random UUID string representing this specific navigation history entry. This value will not be reused by other `NavigationHistoryEntry` instances. This value will survive reloads and session restores" ([The NavigationHistoryEntry interface](https://html.spec.whatwg.org/multipage/nav-history-apis.html#the-navigationhistoryentry-interface)). Measured in both local engines: a reload keeps the key and the id, and `location.replace` keeps the key and changes the id. Read in the Standard: `replaceState` keeps the entry's key and `pushState` makes a new entry with its own; htmx 1.9 writes its own object to `history.state` at both (read in its source).
- MDN's compatibility data, of the Navigation API: Chrome and Edge 102, Firefox 147, Safari 26.2.
- MDN, of `PerformanceNavigationTiming.type`: `navigate`, `reload`, `back_forward`, `prerender`.

**Other mechanisms weighed**, each measured in both engines:

- *Putting each control back to what the server sent, in place.* At `DOMContentLoaded` it is too early in Chrome, which puts the values back after it (11 still shown); at `pageshow` it clears Chrome, and in Firefox a hidden input keeps the earlier account's value, because a hidden input's value is its attribute and nothing on the page says what the server sent.
- *`autocomplete="off"`.* On every form it cleared the controls inside one, hidden inputs included, and left a control outside any form (the search page's checkbox was still put back in Chrome). On every control it reached them all. Either way a learner's own Back to a page built again shows the form empty, and in Firefox a script's reload does too: the condition this rule keeps. A page the back/forward cache restores keeps everything under both.
- *A reload in place of the new navigation.* A reload keeps the entry, and Firefox puts the values back on it.
- *`history.state` as the place to remember.* htmx 1.9 overwrites it with its own object at each push and replace.

**What it costs.** For the next account, one more request for each earlier page it goes Back to. A learner who signs out and in again is not given back what they typed before the sign-out. Back to the sign-in page from the session that began on it is one more request where the browser builds the page again (the entry was last shown before the sign-in, and the server sends a signed-in reader on); nothing typed is lost there. On an engine with no Navigation API every page built from history while a mark is kept is asked for again, so a learner's own typed text is not put back there into a page built again (a page the cache restores is untouched): a decision made for the owner while the arc ran, on the ground that the rule is the security rule and those engines are a year or more old, and one condition in the script to reverse.

**What it does not reach.**

- **A closed tab the next account reopens in Firefox.** Firefox's session store keeps a closed tab's form values and writes them into the page after it has loaded. Measured in Firefox 162, the tab closed on the page typed in, the next account reopening it from the browser's own menu: the eleven values were in the next account's page, before this change and after it. `autocomplete="off"` on every control keeps a value out of that store (read in `SessionStoreUtils.cpp`; measured) at the cost above; on forms alone it does not. A tab closed on a later page put nothing back. Chrome's reopened tab was not driven.
- **Restoring a session when the browser starts again**: not driven in either engine.
- **The ask stopped by hand.** Stop pressed while a page is asking for itself again leaves a blank page until it is reloaded; the reload asks again. On an engine with no Navigation API the note names no entry: a page built from history is never taken for the answer, until three asks in a row have gone unanswered (Back pressed again before each answer, or each ask stopped and the page reloaded); the page after those is shown as the browser built it, so that an engine that reported the answer as built from history would not be asked without end.
- **A tab left open** still shows what the earlier account typed in it, as it shows the rest of that account's page (second amendment of 2026-12-25); reloaded, it is the next account's page with nothing put back.

**Browsers.** Run: headless Chrome 159 and headless Firefox 162, on `http://localhost`, each with the back/forward cache on and off, and each with the Navigation API taken away from the page to stand for an engine without it. Not run: Safari (WebKit) on any device, any mobile browser, https, a hardware Back gesture, an installed PWA window, a person's own reload key in Firefox (the driver's reload and a script's were). The script reads `navigation.currentEntry` and `navigation.entries()`, `performance.getEntriesByType('navigation')`, `sessionStorage`, and calls `location.replace`. The first person to use SKUEL on an iPhone should walk [PWA Architecture § Testing Checklist](../architecture/PWA_ARCHITECTURE.md#testing-checklist), item 8.

---

## References
- [MDN: Progressive Web Apps](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps)
- [web.dev: Web App Manifest](https://web.dev/learn/pwa/web-app-manifest)
- [W3C: Web App Manifest Spec](https://www.w3.org/TR/appmanifest/)
- [MDN: Service Worker API](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API)
