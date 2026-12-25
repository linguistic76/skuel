// @vitest-environment node
//
// The service worker keeps no response marked no-store.
//
// One account's journal download is served at a URL every account shares
// (/journals/je-out/{filename}), marked `Cache-Control: private, no-store`. A
// worker that kept it would answer a later session on the same browser with it
// while offline. The worker's real source runs here against the stand-ins in
// helpers/load-service-worker.js.

import { describe, expect, it } from 'vitest';

import { loadWorker } from './helpers/load-service-worker.js';

describe('service worker runtime cache', () => {
  it('keeps an ordinary response', async () => {
    const worker = loadWorker();
    worker.answer('/journals', () => new Response('a page', { status: 200 }));

    const { response } = await worker.send('GET', '/journals');

    expect(await response.text()).toBe('a page');
    expect(worker.kept('-runtime')).toEqual(['/journals']);
  });

  it('never keeps a response marked no-store', async () => {
    const worker = loadWorker();
    worker.answer(
      '/journals/je-out/memo_out.md',
      () => new Response('the owner’s note', {
        status: 200,
        headers: { 'Cache-Control': 'private, no-store' },
      }),
    );

    const { response } = await worker.send('GET', '/journals/je-out/memo_out.md');

    expect(await response.text()).toBe('the owner’s note');
    expect(worker.kept('-runtime')).toEqual([]);
  });
});
