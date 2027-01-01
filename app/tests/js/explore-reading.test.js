/**
 * Explore reading surface Alpine component (static/js/explore-reading.js).
 *
 * Verifies optimistic save/unsave persistence and that network or HTTP failures
 * both revert the optimistic toggle and surface a user-facing error toast +
 * assertive screen-reader announcement.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadSkuel } from './helpers/load-skuel.js';

const EXPLORE_READING_JS = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'static', 'js', 'explore-reading.js'),
  'utf8',
);

let exploreReadingFactory;
let toasts;
let onToast;
let spoken;

function flushPromises() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

beforeAll(() => {
  loadSkuel();
  window.Alpine = {
    data: (name, factory) => {
      if (name === 'exploreReading') exploreReadingFactory = factory;
    },
  };
  new Function(EXPLORE_READING_JS)();
  document.dispatchEvent(new Event('alpine:init'));
  expect(exploreReadingFactory).toBeTypeOf('function');
});

beforeEach(() => {
  document.body.innerHTML = '<div id="live-region" role="status"></div>';
  toasts = [];
  onToast = (event) => toasts.push(event.detail);
  window.addEventListener('toast', onToast);
  spoken = vi.spyOn(window.SKUEL, 'announce');
  document.cookie = 'skuel_csrf=tok123';
});

afterEach(() => {
  window.removeEventListener('toast', onToast);
  spoken.mockRestore();
  vi.unstubAllGlobals();
});

describe('exploreReading save/unsave feedback', () => {
  it('persists save without error toast when the server answers ok', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);

    const comp = exploreReadingFactory({ saved_uids: [] });
    comp.toggleSave('ku.test.one');
    expect(comp.isSaved('ku.test.one')).toBe(true);

    await flushPromises();

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/user/pins',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(comp.isSaved('ku.test.one')).toBe(true);
    expect(toasts).toEqual([]);
    expect(spoken).not.toHaveBeenCalled();
  });

  it('reverts toggle and notifies on network failure while saving', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    const comp = exploreReadingFactory({ saved_uids: [] });
    comp.toggleSave('ku.test.one');
    expect(comp.isSaved('ku.test.one')).toBe(true);

    await flushPromises();

    expect(comp.isSaved('ku.test.one')).toBe(false);
    expect(toasts).toEqual([
      {
        message: 'Could not save — check your connection and try again.',
        type: 'error',
      },
    ]);
    expect(spoken).toHaveBeenCalledWith(
      'Could not save — check your connection and try again.',
      'assertive',
    );
  });

  it('reverts toggle and notifies on network failure while unsaving', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('NetworkError')));

    const comp = exploreReadingFactory({ saved_uids: ['ku.test.one'] });
    comp.toggleSave('ku.test.one');
    expect(comp.isSaved('ku.test.one')).toBe(false);

    await flushPromises();

    expect(comp.isSaved('ku.test.one')).toBe(true);
    expect(toasts).toEqual([
      {
        message: 'Could not remove saved item — check your connection and try again.',
        type: 'error',
      },
    ]);
    expect(spoken).toHaveBeenCalledWith(
      'Could not remove saved item — check your connection and try again.',
      'assertive',
    );
  });

  it('reverts toggle and notifies on HTTP error status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 503 }));

    const comp = exploreReadingFactory({ saved_uids: [] });
    comp.toggleSave('ku.test.one');
    await flushPromises();

    expect(comp.isSaved('ku.test.one')).toBe(false);
    expect(toasts).toEqual([
      {
        message: 'Could not save — please try again.',
        type: 'error',
      },
    ]);
    expect(spoken).toHaveBeenCalledWith('Could not save — please try again.', 'assertive');
  });
});
