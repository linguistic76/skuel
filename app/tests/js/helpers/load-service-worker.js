/**
 * Test loader for static/service-worker.js.
 *
 * The worker's real source runs in Node against stand-ins for its three
 * globals; Node supplies Request and Response.
 *
 *   caches  holds what is put, answers match(), and records each delete();
 *           delete() can be made to fail (a storage error) and can be held.
 *           A handle writes to the cache it was opened on: a put through a
 *           handle taken before a delete lands in a cache no name reaches any
 *           more, and a handle opened after a delete makes the cache anew. Both
 *           are what Chrome and Firefox do. Entries are keyed by URL alone (the
 *           stand-in does not model Vary).
 *   fetch   answers a path with the response set for it, can be offline (every
 *           request fails), and can hold one path's answer until released.
 *   self    records the worker's listeners.
 *
 * A stand-in proves the worker's logic, not a browser's.
 *
 * Usage:
 *   const worker = loadWorker();
 *   worker.answer('/tasks', () => new Response('tasks'));
 *   await worker.navigate('/tasks');
 *   worker.offline = true;
 *   const answer = await worker.navigate('/tasks');
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const WORKER_PATH = join(
  dirname(fileURLToPath(import.meta.url)),
  '..', '..', '..', 'static', 'service-worker.js',
);

export const SOURCE = readFileSync(WORKER_PATH, 'utf8');
export const ORIGIN = 'https://skuel.test';

const urlOf = (request) => (typeof request === 'string' ? new URL(request, ORIGIN).href : request.url);

export function loadWorker(source = SOURCE) {
  const handlers = {};
  const stores = new Map();
  const answers = new Map();
  const gates = new Map();
  let storageGate;

  const worker = {
    handlers,
    offline: false,
    /** While true, caches.delete() rejects and deletes nothing. */
    storageFails: false,
    /** Every name passed to caches.delete(), in order. */
    deleted: [],
    /** Every request the worker sent to the network, as "METHOD /path". */
    asked: [],

    /** The network's answer for a path on this origin: a function returning a Response. */
    answer(path, make) {
      answers.set(new URL(path, ORIGIN).href, make);
    },

    /** Hold the network's answer for a path; the returned function lets it through. */
    hold(path) {
      let release;
      gates.set(new URL(path, ORIGIN).href, new Promise((resolve) => { release = resolve; }));
      return release;
    },

    /** Hold every caches.delete() begun from now; the returned function lets them through. */
    holdStorage() {
      let release;
      storageGate = new Promise((resolve) => { release = resolve; });
      return () => { storageGate = undefined; release(); };
    },

    cacheNames: () => [...stores.keys()],

    /** The paths one cache holds, by the end of its name ("-static" or "-runtime"). */
    kept(suffix) {
      const paths = [];
      for (const [name, store] of stores) {
        if (name.endsWith(suffix)) paths.push(...[...store.keys()].map((url) => new URL(url).pathname));
      }
      return paths.sort();
    },

    /** Put an entry into a named cache by hand (a cache an earlier version left). */
    seed(name, path, body) {
      if (!stores.has(name)) stores.set(name, new Map());
      stores.get(name).set(new URL(path, ORIGIN).href, new Response(body));
    },

    /**
     * Send the worker one fetch event. Resolves once everything the worker
     * asked the browser to wait for has settled, to `{ answered, response }`:
     * `answered` is false when the worker left the request to the browser.
     */
    async send(method, url, { mode = 'cors', headers = { accept: '*/*' }, referrer } = {}) {
      const request = new Request(new URL(url, ORIGIN).href, { method, headers });
      // Node's Request refuses mode "navigate"; a browser's navigation carries it.
      Object.defineProperty(request, 'mode', { value: mode });
      // The page that sent the request, as a browser reports it.
      if (referrer !== undefined) {
        Object.defineProperty(request, 'referrer', { value: new URL(referrer, ORIGIN).href });
      }
      let pending;
      const waited = [];
      handlers.fetch({
        request,
        respondWith: (promise) => { pending = Promise.resolve(promise); },
        waitUntil: (promise) => { waited.push(promise); },
      });
      await Promise.all(waited);
      return { answered: pending !== undefined, response: await pending };
    },

    navigate: (url) => worker.send('GET', url, { mode: 'navigate', headers: { accept: 'text/html' } }),
    fragment: (url) => worker.send('GET', url, { headers: { 'HX-Request': 'true' } }),

    /** Run a lifecycle listener ("install" or "activate") to the end. */
    async lifecycle(type) {
      const waited = [];
      handlers[type]({ waitUntil: (promise) => { waited.push(promise); } });
      await Promise.all(waited);
    },
  };

  const handleOn = (store) => ({
    put: async (request, response) => { store.set(urlOf(request), response); },
    addAll: async (urls) => {
      for (const url of urls) store.set(urlOf(url), new Response(`precached ${url}`));
    },
    match: async (request) => store.get(urlOf(request))?.clone(),
  });

  const caches = {
    open: async (name) => {
      if (!stores.has(name)) stores.set(name, new Map());
      return handleOn(stores.get(name));
    },
    match: async (request) => {
      for (const store of stores.values()) {
        const hit = store.get(urlOf(request));
        if (hit) return hit.clone();
      }
      return undefined;
    },
    keys: async () => [...stores.keys()],
    delete: async (name) => {
      worker.deleted.push(name);
      await storageGate;
      if (worker.storageFails) throw new DOMException('the delete failed', 'UnknownError');
      return stores.delete(name);
    },
  };

  const fetch = async (request) => {
    worker.asked.push(`${request.method} ${new URL(request.url).pathname}`);
    if (worker.offline) throw new TypeError('Failed to fetch');
    const make = answers.get(request.url);
    const response = make ? make() : new Response('not found', { status: 404 });
    await gates.get(request.url);
    if (worker.offline) throw new TypeError('Failed to fetch');
    return response;
  };

  const self = {
    addEventListener: (type, handler) => { handlers[type] = handler; },
    skipWaiting: () => Promise.resolve(),
    clients: { claim: () => Promise.resolve() },
    location: { origin: ORIGIN },
  };

  new Function('self', 'caches', 'fetch', source)(self, caches, fetch);
  return worker;
}
