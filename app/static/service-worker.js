/**
 * SKUEL Service Worker
 *
 * Strategy: Network-first for HTML/HTMX (content must be fresh),
 * cache-first for static assets (CSS, JS, vendor libs).
 */

// CACHE_VERSION names the static cache. Bump it whenever an asset served
// under /static/ changes at the same URL, or a precached file is added or
// removed: cacheFirst() below caches EVERY /static/ response (PRECACHE_URLS
// membership is not the trigger — page-local bundles such as output.css and
// calendar.css go stale exactly the same way), and `activate` deletes every
// cache whose key differs from the current versioned names, which is the only
// way a stale bundle leaves an installed PWA client. The SW registers through
// the dedicated /service-worker.js route in adapters/inbound/pwa_routes.py;
// cache invalidation is this manual bump (TECHNICAL_DEBT.md item 11).
// What each bump purged: git log -L /CACHE_VERSION/,+1:static/service-worker.js
const CACHE_VERSION = 'skuel-v45';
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

// Fetch handler
self.addEventListener('fetch', (event) => {
  const { request } = event;

  // Only handle GET requests
  if (request.method !== 'GET') return;

  const url = new URL(request.url);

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
    const response = await fetch(request);
    if (storable(response)) {
      const cache = await caches.open(RUNTIME_CACHE);
      cache.put(request, response.clone());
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
