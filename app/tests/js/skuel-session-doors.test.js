// @vitest-environment node
/**
 * The page's own memory follows the signed-in account (static/js/skuel.js).
 *
 * htmx keeps page snapshots in localStorage['htmx-history-cache'] and the
 * browser keeps whole pages in its back/forward cache; neither knows a session
 * has ended. skuel.js removes the snapshots and writes a new session mark at a
 * session door, reloads a page the back/forward cache restores under another
 * mark, and stops a page whose mark is no longer the mark from writing snapshots.
 *
 * Each test builds its own jsdom window and evaluates the real file in it, so
 * one page's listeners and mark never reach the next test. jsdom cannot
 * navigate: a reload is read from the "not implemented: navigation" error it
 * reports.
 *
 * See: docs/architecture/PWA_ARCHITECTURE.md § The page's own memory follows the account
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { JSDOM, VirtualConsole } from 'jsdom';
import { describe, expect, it } from 'vitest';

const source = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'static', 'js', 'skuel.js'),
  'utf8',
);

const SNAPSHOTS = 'htmx-history-cache';
const MARK = 'skuel-session-mark';
const SIGN_IN_SENT = 'skuel-sign-in-sent';
const PREFERENCES = {
  'skuel-theme': 'dark',
  'activity-sidebar-collapsed': 'true',
  'skuel-calendar-hidden-types': '["habit"]',
  askesis_model: 'a-model',
};

const SIGN_IN_FORM =
  '<form id="door" action="/login/submit" method="post"><input name="username"></form>';
const REGISTER_FORM =
  '<form id="door" action="/register/submit" method="post"><input name="username"></form>';
const OTHER_FORM = '<form id="other" action="/api/tasks/create" method="post"></form>';
const NAVBAR =
  '<a id="out" href="/logout"><span id="icon">Sign out</span></a><a id="elsewhere" href="/goals">Goals</a>';
const NOT_DOORS =
  '<form id="other-origin" action="https://elsewhere.test/login/submit" method="post"></form>' +
  '<form id="no-action" method="post"></form>' +
  '<form id="no-address" action="https://[" method="post"></form>' +
  '<a id="other-origin-out" href="https://elsewhere.test/logout">Their sign-out</a>' +
  '<a id="longer" href="/logout/all">Longer</a>' +
  '<a id="no-address-link" href="https://[">Broken</a>';

/**
 * One page: the body, what localStorage held before it loaded, whether a sign-in
 * was sent from its tab, whether storage is refused or reads and does not write,
 * whether the script runs only once the document has loaded, and its address.
 */
function page({
  body = '',
  stored = {},
  signInSent = false,
  refused = false,
  unwritable = false,
  loaded = false,
  at = '/tasks',
} = {}) {
  const reloads = [];
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', (error) => {
    (/navigation/i.test(error.message) ? reloads : errors).push(error.message);
  });
  const { window } = new JSDOM(`<!DOCTYPE html><html><head></head><body>${body}</body></html>`, {
    url: 'https://skuel.test' + at,
    runScripts: 'outside-only',
    virtualConsole,
  });
  const storage = window.localStorage;
  const tab = window.sessionStorage;
  for (const [key, value] of Object.entries(stored)) storage.setItem(key, value);
  if (signInSent) tab.setItem(SIGN_IN_SENT, '1');
  if (refused) {
    for (const store of ['localStorage', 'sessionStorage']) {
      Object.defineProperty(window, store, {
        get() {
          throw new window.DOMException('The operation is insecure.', 'SecurityError');
        },
      });
    }
  }
  if (unwritable) {
    window.Storage.prototype.setItem = () => {
      throw new window.DOMException('The quota has been exceeded.', 'QuotaExceededError');
    };
  }
  window.Alpine = { data() {}, store() {} };
  if (loaded) {
    // The parser is done: no DOMContentLoaded is still to come.
    Object.defineProperty(window.document, 'readyState', { value: 'complete' });
    window.eval(source);
  } else {
    window.eval(source);
    window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  }
  return {
    window,
    storage,
    tab,
    reloads,
    errors,
    root: window.document.documentElement,
    restore(persisted = true) {
      window.dispatchEvent(new window.PageTransitionEvent('pageshow', { persisted }));
    },
    send(formId) {
      const form = window.document.getElementById(formId);
      form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    },
    click(id) {
      const target = window.document.getElementById(id);
      target.dispatchEvent(new window.MouseEvent('click', { bubbles: true, cancelable: true }));
    },
    /** What a write in another tab delivers to this one. */
    otherTabWrote(key, newValue) {
      window.dispatchEvent(new window.StorageEvent('storage', { key, newValue }));
    },
  };
}

const A_SESSION = { [SNAPSHOTS]: '[{"url":"/tasks","content":"A"}]', [MARK]: 'mark-of-a', ...PREFERENCES };

function preferences(storage) {
  return Object.fromEntries(Object.keys(PREFERENCES).map((key) => [key, storage.getItem(key)]));
}

describe('a session door removes the snapshots and writes a new mark', () => {
  it.each([
    ['the sign-in form', SIGN_IN_FORM],
    ['the registration form', REGISTER_FORM],
  ])('when a document that holds %s is shown', (_name, form) => {
    const { storage } = page({ body: form, stored: A_SESSION });

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    expect(storage.getItem(MARK)).not.toBe('mark-of-a');
    expect(storage.getItem(MARK)).toMatch(/^[0-9a-f]{32}$/);
    expect(preferences(storage)).toEqual(PREFERENCES);
  });

  it('when the script runs in a document that has already loaded', () => {
    const { storage } = page({ body: SIGN_IN_FORM, stored: A_SESSION, loaded: true });

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    expect(storage.getItem(MARK)).not.toBe('mark-of-a');
  });

  it('when a sign-in form is sent', () => {
    const { storage, send } = page({ body: SIGN_IN_FORM });
    const shown = storage.getItem(MARK);
    storage.setItem(SNAPSHOTS, 'written by a tab left open');

    send('door');

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    expect(storage.getItem(MARK)).not.toBe(shown);
  });

  it('when the document that answers a sign-in sent from this tab loads', () => {
    const during = { [SNAPSHOTS]: 'written while the sign-in was unanswered', [MARK]: 'mark-at-send' };
    const { send, tab } = page({ body: SIGN_IN_FORM });
    expect(tab.getItem(SIGN_IN_SENT)).toBeNull();
    send('door');
    expect(tab.getItem(SIGN_IN_SENT)).not.toBeNull();

    const landing = page({ stored: { ...during, ...PREFERENCES }, signInSent: true });

    expect(landing.storage.getItem(SNAPSHOTS)).toBeNull();
    expect(landing.storage.getItem(MARK)).not.toBe('mark-at-send');
    expect(landing.tab.getItem(SIGN_IN_SENT)).toBeNull();
    expect(preferences(landing.storage)).toEqual(PREFERENCES);
    landing.restore();
    expect(landing.reloads).toHaveLength(0);
  });

  it('and that answer is taken once, also where no mark was kept', () => {
    expect(page({ signInSent: true }).tab.getItem(SIGN_IN_SENT)).toBeNull();
  });

  it('when a page loads where no mark is kept yet', () => {
    const { storage, restore, reloads } = page({ stored: { [SNAPSHOTS]: 'from before any mark' } });

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    expect(storage.getItem(MARK)).toMatch(/^[0-9a-f]{32}$/);
    restore();
    expect(reloads).toHaveLength(0);
  });

  it('when a link to the sign-out is followed, from anything inside the link', () => {
    const { storage, click } = page({ body: NAVBAR, stored: A_SESSION });

    click('icon');

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    expect(storage.getItem(MARK)).not.toBe('mark-of-a');
    expect(preferences(storage)).toEqual(PREFERENCES);
  });

  it('and the page a sign-out is followed from writes no snapshot on its way out', () => {
    const { click, root } = page({ body: NAVBAR, stored: A_SESSION });
    expect(root.getAttribute('hx-history')).toBeNull();

    click('icon');

    expect(root.getAttribute('hx-history')).toBe('false');
  });

  it('and nothing else does: a page with no sign-in form, another form sent, another link', () => {
    const { window, storage, send, click } = page({ body: OTHER_FORM + NAVBAR, stored: A_SESSION });

    send('other');
    click('elsewhere');

    expect(storage.getItem(SNAPSHOTS)).toBe(A_SESSION[SNAPSHOTS]);
    expect(storage.getItem(MARK)).toBe('mark-of-a');
    expect(window.sessionStorage.getItem(SIGN_IN_SENT)).toBeNull();
    expect(window.document.documentElement.getAttribute('hx-history')).toBeNull();
  });

  it('nor does the same path on another origin, a longer path, or no address at all', () => {
    const { storage, send, click, errors } = page({ body: NOT_DOORS, stored: A_SESSION });

    for (const form of ['other-origin', 'no-action', 'no-address']) send(form);
    for (const link of ['other-origin-out', 'longer', 'no-address-link']) click(link);

    expect(storage.getItem(SNAPSHOTS)).toBe(A_SESSION[SNAPSHOTS]);
    expect(storage.getItem(MARK)).toBe('mark-of-a');
    expect(errors).toEqual([]);
  });

  it('a door spelled as a whole address on this origin is one', () => {
    const { storage, click } = page({
      body: '<a id="whole" href="https://skuel.test/logout?from=menu">Sign out</a>',
      stored: A_SESSION,
    });

    click('whole');

    expect(storage.getItem(SNAPSHOTS)).toBeNull();
  });

  it('whatever the page does with the event afterwards', () => {
    const { window, storage, send, click } = page({ body: SIGN_IN_FORM + NAVBAR });
    const stop = (event) => {
      event.stopPropagation();
      event.preventDefault();
    };
    window.document.getElementById('door').addEventListener('submit', stop);
    window.document.getElementById('out').addEventListener('click', stop);

    const shown = storage.getItem(MARK);
    send('door');
    const sent = storage.getItem(MARK);
    click('icon');

    expect(sent).not.toBe(shown);
    expect(storage.getItem(MARK)).not.toBe(sent);
  });

  it('the mark is 128 random bits: no two doors write the same one', () => {
    const marks = new Set();
    for (let door = 0; door < 20; door += 1) {
      marks.add(page({ body: SIGN_IN_FORM }).storage.getItem(MARK));
    }
    expect(marks.size).toBe(20);
    for (const mark of marks) expect(mark).toMatch(/^[0-9a-f]{32}$/);
  });
});

describe('a page the back/forward cache restores', () => {
  it('reloads, hidden and writing no snapshot, when the mark is not the one it loaded with', () => {
    const { storage, restore, reloads, root } = page({ stored: A_SESSION });
    storage.setItem(MARK, 'mark-of-the-next-session');

    restore();

    expect(root.hidden).toBe(true);
    expect(root.getAttribute('hx-history')).toBe('false');
    expect(reloads).toHaveLength(1);
  });

  it('reloads when the mark it loaded with is gone', () => {
    const { storage, restore, reloads } = page({ stored: A_SESSION });
    storage.removeItem(MARK);

    restore();

    expect(reloads).toHaveLength(1);
  });

  it('is shown as it is while its own session is the live one', () => {
    const { restore, reloads, root } = page({ stored: A_SESSION });

    restore();

    expect(root.hidden).toBe(false);
    expect(root.getAttribute('hx-history')).toBeNull();
    expect(reloads).toHaveLength(0);
  });

  it('is left alone on a pageshow that restores nothing', () => {
    const { storage, restore, reloads, root } = page({ stored: A_SESSION });
    storage.setItem(MARK, 'mark-of-the-next-session');

    restore(false);

    expect(root.hidden).toBe(false);
    expect(reloads).toHaveLength(0);
  });

  it('that holds a sign-in form is left as it is, whatever the mark, and passes no door', () => {
    const { storage, restore, reloads, root } = page({ body: SIGN_IN_FORM, stored: A_SESSION });
    storage.setItem(MARK, 'mark-of-the-next-session');
    storage.setItem(SNAPSHOTS, 'written by the next session');

    restore();

    expect(root.hidden).toBe(false);
    expect(root.getAttribute('hx-history')).toBeNull();
    expect(reloads).toHaveLength(0);
    expect(storage.getItem(MARK)).toBe('mark-of-the-next-session');
    expect(storage.getItem(SNAPSHOTS)).toBe('written by the next session');

    storage.removeItem(MARK);
    restore();
    expect(reloads).toHaveLength(0);
  });

  it.each(['/forgot-password', '/reset-password?token=t', '/reset-password/submit'])(
    'at %s, a password page, is left as it is, whatever the mark',
    (at) => {
      const { storage, restore, reloads, root } = page({ stored: A_SESSION, at });
      storage.setItem(MARK, 'mark-of-the-next-session');

      restore();

      expect(root.hidden).toBe(false);
      expect(reloads).toHaveLength(0);
    },
  );

  it.each(['/forgot-password/sent', '/reset', '/account/forgot-password'])(
    'at %s, which is no password page, reloads',
    (at) => {
      const { storage, restore, reloads } = page({ stored: A_SESSION, at });
      storage.setItem(MARK, 'mark-of-the-next-session');

      restore();

      expect(reloads).toHaveLength(1);
    },
  );

  it('reloads after its own sign-out link was followed', () => {
    const { click, restore, reloads } = page({ body: NAVBAR, stored: A_SESSION });

    click('icon');
    reloads.length = 0;
    restore();

    expect(reloads).toHaveLength(1);
  });

  it('is shown as it is when it is the sign-in page a session was begun from', () => {
    const { send, restore, reloads, root } = page({ body: SIGN_IN_FORM, stored: A_SESSION });

    send('door');
    restore();

    expect(root.hidden).toBe(false);
    expect(reloads).toHaveLength(0);
  });
});

describe('a page left open in another tab', () => {
  it('writes no snapshot once the mark changes, and is not reloaded', () => {
    const { otherTabWrote, root, reloads } = page({ stored: A_SESSION });
    expect(root.getAttribute('hx-history')).toBeNull();

    otherTabWrote(MARK, 'mark-of-the-next-session');

    expect(root.getAttribute('hx-history')).toBe('false');
    expect(root.hidden).toBe(false);
    expect(reloads).toHaveLength(0);
  });

  it('and leaves the snapshots there are: they may be the next session\'s', () => {
    const { otherTabWrote, storage } = page({ stored: A_SESSION });
    storage.setItem(MARK, 'mark-of-the-next-session');
    storage.setItem(SNAPSHOTS, 'written by the next session');

    otherTabWrote(MARK, 'mark-of-the-next-session');

    expect(storage.getItem(SNAPSHOTS)).toBe('written by the next session');
    expect(storage.getItem(MARK)).toBe('mark-of-the-next-session');
  });

  it('goes on writing snapshots, and keeps the ones written, when another key changes', () => {
    const { otherTabWrote, root, storage } = page({ stored: A_SESSION });

    otherTabWrote('skuel-theme', 'light');

    expect(root.getAttribute('hx-history')).toBeNull();
    expect(storage.getItem(SNAPSHOTS)).toBe(A_SESSION[SNAPSHOTS]);
  });
});

describe('a browser whose localStorage reads and does not write', () => {
  it('is left with no mark at a door, and the page reloads when it is restored', () => {
    const { storage, click, restore, reloads, errors } = page({
      body: NAVBAR,
      stored: A_SESSION,
      unwritable: true,
    });

    restore();
    expect(reloads).toHaveLength(0);

    click('icon');
    expect(storage.getItem(MARK)).toBeNull();
    expect(storage.getItem(SNAPSHOTS)).toBeNull();
    restore();
    expect(reloads).toHaveLength(1);
    expect(errors).toEqual([]);
  });

  it('reloads every page the back/forward cache restores when no mark was ever kept', () => {
    const { restore, reloads, errors } = page({ body: NAVBAR, unwritable: true });

    restore();

    expect(reloads).toHaveLength(1);
    expect(errors).toEqual([]);
  });
});

describe('a browser that refuses localStorage', () => {
  it('loads, passes a door and follows a sign-out without an error', () => {
    const { send, click, errors } = page({ body: SIGN_IN_FORM + NAVBAR, refused: true });

    send('door');
    click('icon');

    expect(errors).toEqual([]);
  });

  it('reloads every page the back/forward cache restores', () => {
    const { restore, reloads, root } = page({ refused: true });

    restore();

    expect(root.hidden).toBe(true);
    expect(reloads).toHaveLength(1);
  });
});
