// @vitest-environment node
//
// The offline cache follows the signed-in account.
//
// The worker keeps what a session fetched under the URL alone, so it empties
// its runtime cache whenever the session may have changed hands: at a sign-out,
// at a sign-in, and when the sign-in page is shown. From a door the browser
// sends itself until the navigation that follows it, nothing is kept. These cases run the real
// source against the stand-ins in helpers/load-service-worker.js. What a
// browser does with it is walked by hand (docs/architecture/PWA_ARCHITECTURE.md
// § The runtime cache follows the account).

import { describe, expect, it } from 'vitest';

import { loadWorker, SOURCE } from './helpers/load-service-worker.js';

const OFFLINE_PAGE = 'precached /offline.html';
const RUNTIME = `${SOURCE.match(/const CACHE_VERSION = '([^']+)'/)[1]}-runtime`;

const redirect = (to) => () => new Response(null, { status: 303, headers: { Location: to } });
const page = (body) => () => new Response(body, { status: 200 });

/** An installed worker, with account A's session answering on the network. */
async function workerWithSessionOfA() {
  const worker = loadWorker();
  await worker.lifecycle('install');
  worker.answer('/tasks', page('tasks of A'));
  worker.answer('/api/personal-header', page('header of A'));
  worker.answer('/logout', redirect('/login'));
  worker.answer('/login', () => new Response('sign in', { headers: { 'Cache-Control': 'no-store' } }));
  return worker;
}

/**
 * What the worker answers with no network: a fragment's status, then a page's
 * text. The fragment is asked for first: a navigation after a door empties the
 * cache itself, and would hide a door that did not.
 */
async function offline(worker) {
  worker.offline = true;
  const header = await worker.fragment('/api/personal-header');
  const tasks = await worker.navigate('/tasks');
  worker.offline = false;
  return { tasks: await tasks.response.text(), header: header.response.status };
}

const NOTHING_KEPT = { tasks: OFFLINE_PAGE, header: 503 };
const A_KEPT = { tasks: 'tasks of A', header: 200 };

async function openPagesOfA(worker) {
  await worker.navigate('/tasks');
  await worker.fragment('/api/personal-header');
}

/** The same two answers asked for by a page that is already open: no navigation. */
async function fetchFragmentsOfA(worker) {
  await worker.fragment('/tasks');
  await worker.fragment('/api/personal-header');
}

describe('a sign-out empties the runtime cache', () => {
  it('answers nothing the session fetched once the account has signed out', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    const signOut = await worker.navigate('/logout');

    expect(signOut.response.status).toBe(303);
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it('keeps no answer that was in flight when the sign-out passed', async () => {
    const worker = await workerWithSessionOfA();
    const release = worker.hold('/tasks');
    const slow = worker.navigate('/tasks');

    await worker.navigate('/logout');
    release();

    expect(await (await slow).response.text()).toBe('tasks of A');
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it('keeps no answer fetched after the sign-out was sent and before it was answered', async () => {
    const worker = await workerWithSessionOfA();
    const release = worker.hold('/logout');
    const signOut = worker.navigate('/logout');

    await openPagesOfA(worker);
    expect(worker.kept('-runtime')).toEqual(['/api/personal-header', '/tasks']);
    release();
    await signOut;

    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it('answers nothing from the cache once the sign-out is sent, before it is answered', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);
    const release = worker.hold('/logout');
    const signOut = worker.navigate('/logout');

    worker.offline = true;
    const header = await worker.fragment('/api/personal-header');
    release();

    expect(header.response.status).toBe(503);
    expect(await (await signOut).response.text()).toBe(OFFLINE_PAGE);
  });

  it.each(['POST', 'HEAD'])('empties at a %s to the sign-out path and leaves it to the browser', async (method) => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    const signOut = await worker.send(method, '/logout');

    expect(signOut.answered).toBe(false);
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it.each(['POST', 'HEAD'])('keeps nothing fetched after a %s to the sign-out path', async (method) => {
    const worker = await workerWithSessionOfA();

    await worker.send(method, '/logout');
    // Fetched under the session, before the server ended it.
    await fetchFragmentsOfA(worker);

    expect(worker.kept('-runtime')).toEqual([]);
  });

  it('empties when the sign-out is pressed with no network', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    worker.offline = true;
    const signOut = await worker.navigate('/logout');

    expect(await signOut.response.text()).toBe(OFFLINE_PAGE);
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });
});

describe('a sign-in empties the runtime cache', () => {
  it.each(['/login/submit', '/register/submit'])('empties at a POST to %s and leaves it to the browser', async (door) => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    const signIn = await worker.send('POST', door, { mode: 'navigate' });

    expect(signIn.answered).toBe(false);
    expect(worker.asked).not.toContain(`POST ${door}`);
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it('keeps no answer of the earlier session that lands after the sign-in was seen', async () => {
    const worker = await workerWithSessionOfA();
    const release = worker.hold('/tasks');
    const slow = worker.navigate('/tasks');

    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    release();
    await slow;

    expect(worker.kept('-runtime')).toEqual([]);
  });

  it('keeps nothing fetched between a sign-in and the navigation that follows it', async () => {
    const worker = await workerWithSessionOfA();

    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    // Fetched under the earlier session, before the server answered the sign-in.
    await fetchFragmentsOfA(worker);

    expect(worker.kept('-runtime')).toEqual([]);
  });

  it('empties again at the navigation that follows the sign-in, and keeps that page', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/today', page('today of B'));

    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    // Asked for under the earlier session, answered after the sign-in's redirect.
    const release = worker.hold('/api/personal-header');
    const slow = worker.fragment('/api/personal-header');
    await worker.navigate('/today');
    release();
    await slow;

    expect(worker.kept('-runtime')).toEqual(['/today']);
    worker.offline = true;
    expect(await (await worker.navigate('/today')).response.text()).toBe('today of B');
  });

  it('counts a refused sign-in and the one sent from its answer as one', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/today', page('today of A'));

    // A wrong password is answered with the form again, at the sign-in's own
    // path: no navigation follows it.
    await worker.send('POST', '/login/submit', { mode: 'navigate', referrer: '/login' });
    await worker.send('POST', '/login/submit', { mode: 'navigate', referrer: '/login/submit' });
    await worker.navigate('/today');
    await fetchFragmentsOfA(worker);

    expect(worker.kept('-runtime')).toEqual(['/api/personal-header', '/tasks', '/today']);
  });

  it("counts a sign-in sent from a sign-in's answer when none is counted", async () => {
    const worker = await workerWithSessionOfA();

    await worker.send('POST', '/login/submit', { mode: 'navigate', referrer: '/login/submit' });
    await fetchFragmentsOfA(worker);

    expect(worker.kept('-runtime')).toEqual([]);
  });

  it.each([
    '/login',
    'https://elsewhere.test/login/submit',
    'https://skuel.test.elsewhere.test/login/submit',
  ])('counts two sign-ins as two when the second is sent from %s', async (from) => {
    const worker = await workerWithSessionOfA();
    worker.answer('/today', page('today of A'));

    await worker.send('POST', '/login/submit', { mode: 'navigate', referrer: '/login' });
    await worker.send('POST', '/login/submit', { mode: 'navigate', referrer: from });
    await worker.navigate('/today');
    await fetchFragmentsOfA(worker);

    expect(worker.kept('-runtime')).toEqual([]);
  });

  it('leaves nothing of the first account when two sign-ins are sent before either is answered', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/today', page('today of A'));

    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    await worker.navigate('/today');
    await fetchFragmentsOfA(worker);
    expect(worker.kept('-runtime')).toEqual([]);

    worker.answer('/today', page('today of B'));
    await worker.navigate('/today');

    expect(worker.kept('-runtime')).toEqual(['/today']);
    worker.offline = true;
    expect(await (await worker.navigate('/today')).response.text()).toBe('today of B');
  });

  it('empties once after a sign-in: the pages opened next stay', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/today', page('today of A'));

    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    await worker.navigate('/today');
    await openPagesOfA(worker);
    await worker.navigate('/today');

    expect(await offline(worker)).toEqual(A_KEPT);
  });
});

describe('the sign-in page being shown empties the runtime cache', () => {
  it('empties when the sign-in page is shown: no session is left in this browser', async () => {
    const worker = await workerWithSessionOfA();

    worker.answer('/login?next=%2Ftasks', page('sign in'));
    await openPagesOfA(worker);

    const shown = await worker.navigate('/login?next=%2Ftasks');

    expect(await shown.response.text()).toBe('sign in');
    expect(await offline(worker)).toEqual(NOTHING_KEPT);
  });

  it('keeps the cache when a signed-in reader is sent on from the sign-in page', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/login', redirect('/today'));
    await openPagesOfA(worker);

    await worker.navigate('/login');

    expect(await offline(worker)).toEqual(A_KEPT);
    expect(worker.deleted).toEqual([]);
  });

  it('keeps the cache when a fetch of the sign-in page was redirected on to another page', async () => {
    const worker = await workerWithSessionOfA();
    worker.answer('/login', () => {
      const followed = new Response('today of A', { status: 200 });
      Object.defineProperty(followed, 'redirected', { value: true });
      return followed;
    });
    await openPagesOfA(worker);

    await worker.fragment('/login');

    expect(await offline(worker)).toEqual(A_KEPT);
    expect(worker.deleted).toEqual([]);
  });

  it('keeps the cache when the sign-in page is asked for with no network', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    worker.offline = true;
    const answer = await worker.navigate('/login');

    expect(await answer.response.text()).toBe(OFFLINE_PAGE);
    expect(await offline(worker)).toEqual(A_KEPT);
    expect(worker.deleted).toEqual([]);
  });
});

describe('an emptying that fails or is slow', () => {
  it('still delivers the sign-in page when the cache cannot be emptied', async () => {
    const worker = await workerWithSessionOfA();
    worker.storageFails = true;

    const shown = await worker.navigate('/login');

    expect(await shown.response.text()).toBe('sign in');
  });

  it("still delivers the sign-out's answer when the cache cannot be emptied", async () => {
    const worker = await workerWithSessionOfA();
    worker.storageFails = true;

    const signOut = await worker.navigate('/logout');

    expect(signOut.response.status).toBe(303);
  });

  it('reads nothing from a cache it could not empty, and reads again once it has', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    worker.storageFails = true;
    await worker.navigate('/logout');
    expect(worker.kept('-runtime')).toEqual(['/api/personal-header', '/tasks']);
    expect(await offline(worker)).toEqual(NOTHING_KEPT);

    worker.storageFails = false;
    await openPagesOfA(worker);
    expect(await offline(worker)).toEqual(A_KEPT);
  });

  it('reads nothing from the cache while an emptying is under way', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    const release = worker.holdStorage();
    const signOut = worker.send('POST', '/logout');
    worker.offline = true;
    const asked = worker.navigate('/tasks');
    await new Promise((resolve) => { setTimeout(resolve, 5); });
    release();

    expect(await (await asked).response.text()).toBe(OFFLINE_PAGE);
    await signOut;
  });
});

describe('nothing else empties the runtime cache', () => {
  it('keeps the signed-in account reading its own pages offline', async () => {
    const worker = await workerWithSessionOfA();
    await openPagesOfA(worker);

    expect(await offline(worker)).toEqual(A_KEPT);
    expect(worker.deleted).toEqual([]);
  });

  it.each([
    ['POST', '/api/tasks/create'],
    ['POST', '/login'],
    ['GET', '/login/submit'],
    ['GET', '/register/submit'],
    ['GET', '/logout/all'],
    ['GET', '/api/logout'],
    ['GET', 'https://elsewhere.test/logout'],
    ['POST', 'https://elsewhere.test/login/submit'],
    ['GET', 'https://elsewhere.test/login'],
  ])('keeps the cache at a %s to %s', async (method, url) => {
    const worker = await workerWithSessionOfA();
    worker.answer(url, page('some other answer'));
    await openPagesOfA(worker);

    await worker.send(method, url, { mode: 'navigate' });
    await worker.navigate('/tasks');

    expect(await offline(worker)).toEqual(A_KEPT);
    expect(worker.deleted).toEqual([]);
  });
});

describe('the static cache', () => {
  it('is left whole by every emptying', async () => {
    const worker = await workerWithSessionOfA();
    const precached = worker.kept('-static');
    expect(precached).toContain('/offline.html');

    await worker.navigate('/logout');
    await worker.send('POST', '/login/submit', { mode: 'navigate' });
    await worker.navigate('/login');

    expect(worker.kept('-static')).toEqual(precached);
    expect(new Set(worker.deleted)).toEqual(new Set([RUNTIME]));
    expect(worker.deleted.length).toBeGreaterThanOrEqual(4);
  });

  it('still answers a static file from the cache after an emptying', async () => {
    const worker = await workerWithSessionOfA();
    await worker.navigate('/logout');

    worker.offline = true;
    const script = await worker.send('GET', '/static/js/skuel.js');

    expect(await script.response.text()).toBe('precached /static/js/skuel.js');
  });
});

describe('activation', () => {
  it('deletes the caches of the version that kept answers across accounts', async () => {
    const worker = loadWorker();
    worker.seed('skuel-v46-runtime', '/tasks', 'tasks of an earlier account');
    worker.seed('skuel-v46-static', '/static/js/skuel.js', 'an old script');
    await worker.lifecycle('install');

    await worker.lifecycle('activate');

    expect(worker.cacheNames().filter((name) => name.startsWith('skuel-v46-'))).toEqual([]);
    expect(worker.kept('-static')).toContain('/offline.html');
    worker.offline = true;
    expect(await (await worker.navigate('/tasks')).response.text()).toBe(OFFLINE_PAGE);
  });
});
