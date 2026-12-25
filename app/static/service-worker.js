/**
 * SKUEL Service Worker
 *
 * Strategy: Network-first for HTML/HTMX (content must be fresh),
 * cache-first for static assets (CSS, JS, vendor libs). The runtime cache
 * (what network-first keeps for offline reading) follows the signed-in
 * account: see the session doors below.
 */

// CACHE_VERSION names both caches. Bump it whenever an asset served
// under /static/ changes at the same URL, or a precached file is added or
// removed: cacheFirst() below caches EVERY /static/ response (PRECACHE_URLS
// membership is not the trigger — page-local bundles such as output.css and
// calendar.css go stale exactly the same way), and `activate` deletes every
// cache whose key differs from the current versioned names, which is the only
// way a stale bundle leaves an installed PWA client. The SW registers through
// the dedicated /service-worker.js route in adapters/inbound/pwa_routes.py;
// cache invalidation is this manual bump (TECHNICAL_DEBT.md item 11).
// What each bump purged: git log -L /CACHE_VERSION/,+1:static/service-worker.js
const CACHE_VERSION = 'skuel-v47';
const STATIC_CACHE = `${CACHE_VERSION}-static`;
const RUNTIME_CACHE = `${CACHE_VERSION}-runtime`;

const PRECACHE_URLS = [
  '/offline.html',
  '/static/css/main.css',
  '/static/css/hierarchy.css',
  '/static/js/skuel.js',
  '/static/icons/icon-192x192.png',
  '/static/icons/icon-512x512.png',
  '/static/vendor/alpinejs/alpine.3.14.8.min.js',
  '/static/vendor/htmx.org/htmx.1.9.10.min.js',
  '/static/vendor/chart.js/chart.umd.js',
  '/static/vendor/chart.js/chartjs-adapter-date-fns.3.min.js',
];

// Install: pre-cache static assets
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

// Activate: clean old cache versions
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== STATIC_CACHE && key !== RUNTIME_CACHE)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

// The runtime cache holds what the signed-in account fetched, under the URL
// alone. It is emptied whenever the session may have changed hands, so no
// account is answered offline with what another fetched:
//   - a request to the sign-out path, when it is seen and again when its
//     answer arrives;
//   - a POST to a sign-in path, when it is seen and again at the next
//     navigation (the redirect that follows a sign-in);
//   - the sign-in page being shown, which a browser holding a session never
//     is (it is redirected away).
// Only a request to this origin is a door. The static cache is never emptied.
const SIGN_OUT_PATH = '/logout';
const SIGN_IN_PATHS = ['/login/submit', '/register/submit'];
const SIGN_IN_PAGE_PATH = '/login';

// How many times the runtime cache was emptied. networkFirst() keeps no
// answer whose request began before the latest one.
let emptied = 0;
let signInSeen = false;

function emptyRuntimeCache() {
  emptied += 1;
  return caches.delete(RUNTIME_CACHE);
}

function showsSignInPage(request, response) {
  const url = new URL(request.url);
  return url.origin === self.location.origin && url.pathname === SIGN_IN_PAGE_PATH &&
    response.ok && !response.redirected;
}

// Fetch handler
self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  const door = url.origin === self.location.origin ? url.pathname : null;

  if (door === SIGN_OUT_PATH) {
    event.waitUntil(emptyRuntimeCache());
    if (request.method === 'GET') {
      event.respondWith(networkFirst(request).finally(emptyRuntimeCache));
    }
    return;
  }

  // The browser sends the sign-in itself: the worker answers no POST.
  if (request.method === 'POST' && SIGN_IN_PATHS.includes(door)) {
    signInSeen = true;
    event.waitUntil(emptyRuntimeCache());
    return;
  }

  // Only handle GET requests
  if (request.method !== 'GET') return;

  if (signInSeen && request.mode === 'navigate') {
    signInSeen = false;
    event.waitUntil(emptyRuntimeCache());
  }

  // Static assets: cache-first
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(cacheFirst(request));
    return;
  }

  // HTML navigation and HTMX fragments: network-first
  if (request.headers.get('accept')?.includes('text/html') ||
      request.headers.get('HX-Request')) {
    event.respondWith(networkFirst(request));
    return;
  }

  // Everything else: network-first
  event.respondWith(networkFirst(request));
});

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(STATIC_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    return new Response('', { status: 503, statusText: 'Service Unavailable' });
  }
}

// A response marked no-store (one account's file at a URL every account
// shares) is never kept, so no later session can be answered with it offline.
function storable(response) {
  return response.ok && !/\bno-store\b/i.test(response.headers.get('Cache-Control') || '');
}

async function networkFirst(request) {
  try {
    const before = emptied;
    const response = await fetch(request);
    if (showsSignInPage(request, response)) await emptyRuntimeCache();
    if (storable(response)) {
      const cache = await caches.open(RUNTIME_CACHE);
      if (emptied === before) cache.put(request, response.clone());
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;

    // Navigation requests get the offline fallback page
    if (request.mode === 'navigate') {
      const offlinePage = await caches.match('/offline.html');
      if (offlinePage) return offlinePage;
    }

    return new Response('', { status: 503, statusText: 'Service Unavailable' });
  }
}
