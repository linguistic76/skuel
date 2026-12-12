// @vitest-environment node
//
// The service worker keeps no response marked no-store.
//
// One account's journal download is served at a URL every account shares
// (/journals/je-out/{filename}), marked `Cache-Control: private, no-store`. A
// worker that kept it would answer a later session on the same browser with it
// while offline. The worker runs here against recording stand-ins for its
// globals (self, caches, fetch); Node supplies Request and Response.

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const SOURCE = readFileSync(resolve(__dirname, '../../static/service-worker.js'), 'utf8');

function loadWorker(answer) {
  const handlers = {};
  const stored = [];
  const self = {
    addEventListener: (type, handler) => {
      handlers[type] = handler;
    },
    skipWaiting: () => Promise.resolve(),
    clients: { claim: () => Promise.resolve() },
  };
  const caches = {
    open: async () => ({
      put: async (request) => {
        stored.push(new URL(request.url).pathname);
      },
      addAll: async () => {},
    }),
    match: async () => undefined,
    keys: async () => [],
    delete: async () => true,
  };
  const fetch = async () => answer.clone();
  new Function('self', 'caches', 'fetch', SOURCE)(self, caches, fetch);
  return { handlers, stored };
}

async function get(worker, path) {
  let pending;
  worker.handlers.fetch({
    request: new Request(`https://skuel.test${path}`, { headers: { accept: '*/*' } }),
    respondWith: (promise) => {
      pending = promise;
    },
  });
  return pending;
}

describe('service worker runtime cache', () => {
  it('keeps an ordinary response', async () => {
    const worker = loadWorker(new Response('a page', { status: 200 }));

    const response = await get(worker, '/journals');

    expect(await response.text()).toBe('a page');
    expect(worker.stored).toEqual(['/journals']);
  });

  it('never keeps a response marked no-store', async () => {
    const worker = loadWorker(
      new Response('the owner’s note', {
        status: 200,
        headers: { 'Cache-Control': 'private, no-store' },
      }),
    );

    const response = await get(worker, '/journals/je-out/memo_out.md');

    expect(await response.text()).toBe('the owner’s note');
    expect(worker.stored).toEqual([]);
  });
});
