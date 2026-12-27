// @vitest-environment node
/**
 * The page's own memory follows the signed-in account (static/js/skuel.js).
 *
 * htmx keeps page snapshots in localStorage['htmx-history-cache'] and the
 * browser keeps whole pages in its back/forward cache; neither knows a session
 * has ended. skuel.js removes the snapshots and writes a new session mark at a
 * session door, reloads a page the back/forward cache restores under another
 * mark, and stops a page whose mark is no longer the mark from writing snapshots.
 * A page the browser builds again for a history entry last shown under another
 * mark is hidden and asked for again, so the browser puts nothing it kept for
 * that entry (text typed into a form and never sent) into the next account's page.
 *
 * Each test builds its own jsdom window and evaluates the real file in it, so
 * one page's listeners and mark never reach the next test. jsdom cannot
 * navigate: a reload, and a page asked for again, is read from the "not
 * implemented: navigation" error it reports. jsdom has no Navigation API and
 * reports no navigation timing: a test that needs an entry's key or the way the
 * document was loaded gives the page both.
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
const ENTRY_SHOWN = 'skuel-entry-shown-';
const ASKED_AGAIN = 'skuel-asked-again';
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
 * And of the tab's history: how the browser loaded the document (`built`:
 * navigate, back_forward or reload), the key of its entry (`entry`, whose id
 * is `id-of-<key>`; none where the engine has no Navigation API), the keys of the tab's entries, and what
 * the tab's sessionStorage held (`tabStored`), or that it is refused while
 * localStorage is not (`tabRefuses`), or kept while localStorage is refused
 * (`tabKept`).
 */
function page({
  body = '',
  stored = {},
  signInSent = false,
  refused = false,
  unwritable = false,
  loaded = false,
  at = '/tasks',
  built = undefined,
  entry = undefined,
  entries = undefined,
  tabStored = {},
  tabRefuses = false,
  tabKept = false,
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
  for (const [key, value] of Object.entries(tabStored)) tab.setItem(key, value);
  if (built) {
    window.performance.getEntriesByType = (kind) => (kind === 'navigation' ? [{ type: built }] : []);
  }
  const history = { current: entry, keys: entries || (entry ? [entry] : []), listeners: [] };
  if (entry) {
    window.navigation = {
      get currentEntry() {
        return { key: history.current, id: `id-of-${history.current}` };
      },
      entries: () => history.keys.map((key) => ({ key })),
      addEventListener(type, listener) {
        if (type === 'currententrychange') history.listeners.push(listener);
      },
    };
  }
  if (refused) {
    for (const store of tabKept ? ['localStorage'] : ['localStorage', 'sessionStorage']) {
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
  if (tabRefuses) {
    Object.defineProperty(window, 'sessionStorage', {
      get() {
        throw new window.DOMException('The operation is insecure.', 'SecurityError');
      },
    });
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
    /** htmx pushes an address: the same document, a new entry after this one. */
    pushes(key) {
      history.keys = [...history.keys.slice(0, history.keys.indexOf(history.current) + 1), key];
      history.current = key;
      for (const listener of history.listeners) listener();
    },
    /** The tab's memory of its entries: each entry's key and the mark it was last shown under. */
    shownEntries() {
      const kept = { ...tab };
      return Object.fromEntries(
        Object.keys(kept)
          .filter((item) => item.startsWith(ENTRY_SHOWN))
          .map((item) => [item.slice(ENTRY_SHOWN.length), kept[item]]),
      );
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

const VISION_FORM =
  '<form id="vision" action="/lifepath/vision" method="post"><textarea name="vision_statement"></textarea></form>';
const B_SESSION = { [MARK]: 'mark-of-b' };
const shownUnder = (mark, keys) => Object.fromEntries(keys.map((key) => [ENTRY_SHOWN + key, mark]));

/**
 * A page at an address with a fragment. The page is asked for again by its
 * address without the fragment; jsdom, which loads nothing, moves to that
 * address, and that is how a test reads that the ask was made.
 */
function builtPage(options) {
  const made = page({ at: '/lifepath/vision#typed', ...options });
  return { ...made, askedAgain: () => !made.window.location.href.includes('#') };
}

describe('a page the browser builds again from the tab\'s history', () => {
  it.each(['back_forward', 'reload'])(
    'is hidden at once and asked for again when its entry was last shown under another mark (%s)',
    (built) => {
      const { root, askedAgain, tab, errors } = builtPage({
        body: VISION_FORM,
        stored: B_SESSION,
        built,
        entry: 'entry-a-typed-in',
        entries: ['entry-a-typed-in', 'entry-after'],
        tabStored: shownUnder('mark-of-a', ['entry-a-typed-in']),
      });

      expect(root.hidden).toBe(true);
      expect(askedAgain()).toBe(true);
      expect(tab.getItem(ASKED_AGAIN)).toBe('entry-a-typed-in id-of-entry-a-typed-in');
      expect(errors).toEqual([]);
    },
  );

  it('is hidden as the script runs, before the parser reaches the body, and asked for when it has', () => {
    const { window } = new JSDOM('<!DOCTYPE html><html><head></head><body></body></html>', {
      url: 'https://skuel.test/lifepath/vision#typed',
      runScripts: 'outside-only',
      virtualConsole: new VirtualConsole(),
    });
    window.localStorage.setItem(MARK, 'mark-of-b');
    window.performance.getEntriesByType = () => [{ type: 'back_forward' }];
    window.navigation = { currentEntry: { key: 'k', id: 'i' }, entries: () => [{ key: 'k' }], addEventListener() {} };
    window.Alpine = { data() {}, store() {} };
    Object.defineProperty(window.document, 'readyState', { value: 'loading', configurable: true });

    window.eval(source);
    const whileParsing = [window.document.documentElement.hidden, window.location.hash];
    window.document.dispatchEvent(new window.Event('DOMContentLoaded'));

    expect(whileParsing).toEqual([true, '#typed']);
    expect([window.document.documentElement.hidden, window.location.hash]).toEqual([true, '']);
  });

  it('is asked for by its path and query: the address with its fragment would load nothing', () => {
    const { window, root, askedAgain } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-with-a-fragment',
      at: '/lifepath/vision?from=today#themes',
    });

    expect(root.hidden).toBe(true);
    expect(askedAgain()).toBe(true);
    expect(window.location.pathname + window.location.search).toBe('/lifepath/vision?from=today');
  });

  it('is asked for on this origin, whatever its path: two slashes alone would name another site', () => {
    const { window, root, reloads } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-of-a',
      at: '//elsewhere.test/lifepath/vision?from=today#themes',
    });

    expect(root.hidden).toBe(true);
    expect(window.location.href).toBe('https://skuel.test//elsewhere.test/lifepath/vision?from=today');
    expect(reloads).toEqual([]);
  });

  it.each(['back_forward', 'reload'])(
    'that answers a sign-in is checked against the mark it found, not the one it writes (%s)',
    (built) => {
      // The sign-in's own answer was no document (a download, a stop, Back pressed first), so
      // the next document the tab loads answers it: here, a page an earlier account typed in.
      const { root, askedAgain, storage, tab, shownEntries } = builtPage({
        body: VISION_FORM,
        stored: { [MARK]: 'mark-at-send' },
        signInSent: true,
        built,
        entry: 'entry-a-typed-in',
        tabStored: shownUnder('mark-of-a', ['entry-a-typed-in']),
      });

      expect([root.hidden, askedAgain()]).toEqual([true, true]);
      expect(tab.getItem(ASKED_AGAIN)).toBe('entry-a-typed-in id-of-entry-a-typed-in');
      expect(tab.getItem(SIGN_IN_SENT)).toBeNull();
      expect(storage.getItem(MARK)).not.toBe('mark-at-send');
      expect(shownEntries()).toEqual({});
    },
  );

  it('that answers a sign-in is left as built when its entry was shown under the mark it found', () => {
    const { root, askedAgain, storage, shownEntries } = builtPage({
      stored: { [MARK]: 'mark-at-send' },
      signInSent: true,
      built: 'reload',
      entry: 'entry-shown-at-send',
      tabStored: shownUnder('mark-at-send', ['entry-shown-at-send']),
    });

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
    expect(storage.getItem(MARK)).not.toBe('mark-at-send');
    expect(shownEntries()).toEqual({ 'entry-shown-at-send': storage.getItem(MARK) });
  });

  it('is left as the browser built it when its entry was shown under the live mark', () => {
    const { root, askedAgain, tab } = builtPage({
      body: VISION_FORM,
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-b-typed-in',
      entries: ['entry-b-typed-in', 'entry-after'],
      tabStored: shownUnder('mark-of-b', ['entry-b-typed-in', 'entry-after']),
    });

    expect(root.hidden).toBe(false);
    expect(askedAgain()).toBe(false);
    expect(tab.getItem(ASKED_AGAIN)).toBeNull();
  });

  it('is left as it is when the browser did not build it from history, and is remembered', () => {
    const { root, askedAgain, shownEntries } = builtPage({
      stored: B_SESSION,
      built: 'navigate',
      entry: 'entry-new',
      tabStored: shownUnder('mark-of-a', ['entry-of-a']),
    });

    expect(root.hidden).toBe(false);
    expect(askedAgain()).toBe(false);
    expect(shownEntries()).toEqual({ 'entry-of-a': 'mark-of-a', 'entry-new': 'mark-of-b' });
  });

  it('is not asked for twice: the entry that answers has the key asked for under another id', () => {
    const { root, askedAgain, tab, shownEntries } = builtPage({
      stored: B_SESSION,
      built: 'reload',
      entry: 'entry-asked',
      tabStored: { [ASKED_AGAIN]: 'entry-asked id-of-the-entry-it-replaced' },
    });

    expect(root.hidden).toBe(false);
    expect(askedAgain()).toBe(false);
    expect(tab.getItem(ASKED_AGAIN)).toBeNull();
    expect(shownEntries()).toEqual({ 'entry-asked': 'mark-of-b' });
  });

  it('is asked for again each time an ask is stopped: the entry asked for, loaded again, is never the answer', () => {
    // A stopped ask leaves the old entry in place, and the reload of it finds the note. However
    // many asks were stopped before, the note names the entry's id, so the entry is never shown
    // as the browser built it until another one has replaced it.
    let note = 'entry-asked id-of-entry-asked';
    for (const stopped of [1, 2, 3]) {
      const { root, askedAgain, tab, shownEntries } = builtPage({
        body: VISION_FORM,
        stored: B_SESSION,
        built: 'reload',
        entry: 'entry-asked',
        tabStored: { [ASKED_AGAIN]: note },
      });

      expect([stopped, root.hidden, askedAgain()]).toEqual([stopped, true, true]);
      note = tab.getItem(ASKED_AGAIN);
      expect([stopped, note]).toEqual([stopped, 'entry-asked id-of-entry-asked']);
      expect(shownEntries()).toEqual({});
    }
  });

  it.each([
    ['another entry', 'entry-asked-while-offline id-of-entry-asked-while-offline'],
    ['no entry', 'no-entry 1'],
    ['no entry, three asks in a row', 'no-entry 3'],
  ])('a note that names %s excuses nothing, and is not kept', (_name, note) => {
    const { root, askedAgain, tab } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-of-a',
      tabStored: { [ASKED_AGAIN]: note },
    });

    expect(root.hidden).toBe(true);
    expect(askedAgain()).toBe(true);
    expect(tab.getItem(ASKED_AGAIN)).toBe('entry-of-a id-of-entry-of-a');
  });

  it('a note is taken by the next document, whichever it is', () => {
    const { tab } = builtPage({ stored: B_SESSION, built: 'navigate', entry: 'entry-new', tabStored: { [ASKED_AGAIN]: 'x' } });

    expect(tab.getItem(ASKED_AGAIN)).toBeNull();
  });

  it.each([
    ['a sign-in form', SIGN_IN_FORM, '/login#typed'],
    ['a password page', '', '/forgot-password#typed'],
  ])('that is of no session (%s) is shown as the browser built it, and not asked for', (_name, body, at) => {
    const { root, askedAgain, tab } = builtPage({
      body,
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-of-no-session',
      tabStored: shownUnder('mark-of-a', ['entry-of-no-session']),
      at,
    });

    expect(root.hidden).toBe(false);
    expect(askedAgain()).toBe(false);
    expect(tab.getItem(ASKED_AGAIN)).toBeNull();
  });

  it('is asked for as the script runs, in a document that has already loaded', () => {
    const { root, askedAgain } = builtPage({ stored: B_SESSION, built: 'back_forward', entry: 'entry-of-a', loaded: true });

    expect(root.hidden).toBe(true);
    expect(askedAgain()).toBe(true);
  });

  it('is asked for again when the back/forward cache shows it still hidden: its ask was never answered', () => {
    // Back pressed again before the answer came puts the hidden page away; shown again under
    // the same mark, no DOMContentLoaded comes, and the page would stay blank.
    const { root, askedAgain, tab, window, restore, reloads } = builtPage({
      body: VISION_FORM,
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-put-away-hidden',
    });
    expect([root.hidden, askedAgain()]).toEqual([true, true]);
    tab.removeItem(ASKED_AGAIN);
    window.location.hash = 'typed';

    restore();

    expect([root.hidden, askedAgain(), reloads]).toEqual([true, true, []]);
    expect(tab.getItem(ASKED_AGAIN)).toBe('entry-put-away-hidden id-of-entry-put-away-hidden');
  });

  it('is shown when the cache shows it still hidden and the note can no longer be written', () => {
    const { root, askedAgain, window, restore } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-put-away-hidden',
    });
    window.location.hash = 'typed';
    window.Storage.prototype.setItem = () => {
      throw new window.DOMException('The quota has been exceeded.', 'QuotaExceededError');
    };

    restore();

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
  });

  it.each([
    ['was shown as the browser built it', { tabStored: shownUnder('mark-of-b', ['entry-restored']) }],
    ['is of no session', { body: SIGN_IN_FORM, at: '/login#typed' }],
    ['is only loaded, and not restored', { persisted: false }],
  ])('is not asked for at a pageshow when it %s', (_name, { persisted = true, ...options }) => {
    const { root, askedAgain, window, restore, tab } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-restored',
      ...options,
    });
    const wasHidden = root.hidden;
    tab.removeItem(ASKED_AGAIN);
    window.location.hash = 'typed';

    restore(persisted);

    expect([root.hidden, askedAgain(), tab.getItem(ASKED_AGAIN)]).toEqual([wasHidden, false, null]);
  });

  it('and the back/forward cache\'s reload is one: the reloaded page is asked for again', () => {
    const restored = page({ body: NAVBAR, stored: A_SESSION, entry: 'entry-of-a' });
    restored.storage.setItem(MARK, 'mark-of-b');
    restored.restore();
    expect(restored.reloads).toHaveLength(1);

    const reloaded = builtPage({
      stored: B_SESSION,
      built: 'reload',
      entry: 'entry-of-a',
      tabStored: shownUnder('mark-of-a', Object.keys(restored.shownEntries())),
    });

    expect(reloaded.root.hidden).toBe(true);
    expect(reloaded.askedAgain()).toBe(true);
  });
});

describe('the tab remembers the mark each of its entries was last shown under', () => {
  it('holds the entries\' keys and the mark, and nothing else', () => {
    const { tab, shownEntries } = page({
      body: VISION_FORM,
      stored: { ...A_SESSION },
      entry: 'entry-two',
      entries: ['entry-one', 'entry-two'],
      tabStored: shownUnder('mark-of-a', ['entry-one']),
      at: '/tasks/detail?uid=task_of_a',
    });

    expect(shownEntries()).toEqual({ 'entry-one': 'mark-of-a', 'entry-two': 'mark-of-a' });
    expect({ ...tab }).toEqual({ [`${ENTRY_SHOWN}entry-one`]: 'mark-of-a', [`${ENTRY_SHOWN}entry-two`]: 'mark-of-a' });
  });

  it('adds the entry htmx pushes, and removes no other: an entry the Navigation API does not list may be across another site', () => {
    // navigation.entries() lists the entries of this origin around the current one. A page
    // reached again by a link from another site lists itself alone, and the entry typed in
    // before that site is still in the tab's history.
    const { pushes, shownEntries, tab } = page({
      stored: { ...A_SESSION },
      entry: 'entry-after-another-site',
      entries: ['entry-after-another-site'],
      tabStored: {
        ...shownUnder('mark-of-a', ['entry-typed-in-before-another-site']),
        'another-script-item': 'kept',
      },
    });

    pushes('entry-pushed');

    expect(Object.keys(shownEntries()).sort()).toEqual([
      'entry-after-another-site',
      'entry-pushed',
      'entry-typed-in-before-another-site',
    ]);
    expect(tab.getItem('another-script-item')).toBe('kept');
  });

  it('writes its own entry\'s item and no other entry\'s: a page that reads an old store overwrites nothing shown since', () => {
    // Firefox shows a page its back/forward cache restores the sessionStorage it had when it
    // was put away. Such a page sees none of the entries shown since, and must not write them off.
    const { pushes, tab } = page({
      stored: { ...A_SESSION },
      entry: 'entry-two',
      entries: ['entry-one', 'entry-two', 'entry-shown-since'],
      tabStored: shownUnder('mark-of-a', ['entry-one', 'entry-shown-since']),
    });
    const writes = [];
    const store = Object.getPrototypeOf(tab);
    const { setItem, removeItem } = store;
    store.setItem = function (item, value) {
      if (this === tab) writes.push(['set', item]);
      return setItem.call(this, item, value);
    };
    store.removeItem = function (item) {
      if (this === tab) writes.push(['remove', item]);
      return removeItem.call(this, item);
    };

    pushes('entry-pushed');

    expect(writes).toEqual([['set', `${ENTRY_SHOWN}entry-pushed`]]);
  });

  it('a door passed in this tab ends what the tab remembered, and nothing else of the tab\'s', () => {
    const { storage, shownEntries, tab } = page({
      body: SIGN_IN_FORM,
      stored: { ...A_SESSION },
      entry: 'entry-sign-in',
      entries: ['entry-of-a', 'entry-sign-in'],
      tabStored: { ...shownUnder('mark-of-a', ['entry-of-a']), 'another-script-item': 'kept' },
      at: '/login',
    });

    expect(storage.getItem(MARK)).not.toBe('mark-of-a');
    expect(shownEntries()).toEqual({ 'entry-sign-in': storage.getItem(MARK) });
    expect(tab.getItem('another-script-item')).toBe('kept');
  });

  it('the sign-out link is such a door: the page it is followed from is no longer remembered', () => {
    const { click, shownEntries, tab } = page({
      body: NAVBAR,
      stored: { ...A_SESSION },
      entry: 'entry-two',
      tabStored: { ...shownUnder('mark-of-a', ['entry-one']), 'another-script-item': 'kept' },
    });
    expect(shownEntries()).toEqual({ 'entry-one': 'mark-of-a', 'entry-two': 'mark-of-a' });

    click('out');

    expect(shownEntries()).toEqual({});
    expect(tab.getItem('another-script-item')).toBe('kept');
  });

  it('does not remember an entry for a page whose mark has moved on', () => {
    const { storage, pushes, shownEntries } = page({ stored: { ...A_SESSION }, entry: 'entry-one' });
    storage.setItem(MARK, 'mark-of-b');

    pushes('entry-pushed-after-the-door');

    expect(shownEntries()).toEqual({ 'entry-one': 'mark-of-a' });
  });

  it('a page asked for again is not remembered, and hears no pushed entry', () => {
    const { pushes, shownEntries } = builtPage({ stored: B_SESSION, built: 'back_forward', entry: 'entry-of-a' });

    pushes('entry-pushed-while-hidden');

    expect(shownEntries()).toEqual({});
  });

  it('an entry remembered under another name, or with no mark, is not one shown', () => {
    const { root, askedAgain } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry-of-a',
      tabStored: { [`${ENTRY_SHOWN}entry-of-another`]: 'mark-of-b', [`${ENTRY_SHOWN}entry-of-a`]: '' },
    });

    expect(root.hidden).toBe(true);
    expect(askedAgain()).toBe(true);
  });
});

describe('an engine with no Navigation API', () => {
  it.each(['back_forward', 'reload'])('asks again for every page it builds from history (%s)', (built) => {
    const { root, askedAgain, tab } = builtPage({ body: VISION_FORM, stored: B_SESSION, built });

    expect(root.hidden).toBe(true);
    expect(askedAgain()).toBe(true);
    expect({ ...tab }).toEqual({ [ASKED_AGAIN]: 'no-entry 1' });
  });

  it('shows the document that answers: the one it did not build from history, which takes the note', () => {
    const answer = builtPage({ stored: B_SESSION, built: 'navigate', tabStored: { [ASKED_AGAIN]: 'no-entry 1' } });
    const fresh = builtPage({ stored: B_SESSION, built: 'navigate' });

    expect([answer.root.hidden, answer.askedAgain(), answer.tab.getItem(ASKED_AGAIN)]).toEqual([false, false, null]);
    expect([fresh.root.hidden, fresh.askedAgain()]).toEqual([false, false]);
  });

  it.each([
    ['back_forward', 'no-entry 1', 'no-entry 2'],
    ['reload', 'no-entry 1', 'no-entry 2'],
    ['back_forward', 'no-entry 2', 'no-entry 3'],
    ['reload', 'no-entry 2', 'no-entry 3'],
  ])(
    'takes no page it built from history for the answer to an ask (%s after %s): Back again before the answer came builds another entry',
    (built, waiting, written) => {
      const { root, askedAgain, tab } = builtPage({
        body: VISION_FORM,
        stored: B_SESSION,
        built,
        tabStored: { [ASKED_AGAIN]: waiting },
      });

      expect([root.hidden, askedAgain()]).toEqual([true, true]);
      expect(tab.getItem(ASKED_AGAIN)).toBe(written);
    },
  );

  it.each(['back_forward', 'reload'])(
    'shows the page that follows three asks in a row (%s): an engine that reports the answer as built from history is not asked without end',
    (built) => {
      const { root, askedAgain, tab } = builtPage({ stored: B_SESSION, built, tabStored: { [ASKED_AGAIN]: 'no-entry 3' } });

      expect([root.hidden, askedAgain(), tab.getItem(ASKED_AGAIN)]).toEqual([false, false, null]);
    },
  );

  it.each(['no-entry', 'no-entry x', 'x 3'])(
    'counts a note it cannot read (%s) as no ask',
    (note) => {
      const { root, askedAgain, tab } = builtPage({ stored: B_SESSION, built: 'back_forward', tabStored: { [ASKED_AGAIN]: note } });

      expect([root.hidden, askedAgain()]).toEqual([true, true]);
      expect(tab.getItem(ASKED_AGAIN)).toBe('no-entry 1');
    },
  );

  it('asks again, as the first ask of a row, for a page put away hidden that the cache shows again', () => {
    // The count the page read as it loaded is of asks other documents have since taken.
    const { root, askedAgain, tab, window, restore } = builtPage({
      stored: B_SESSION,
      built: 'back_forward',
      tabStored: { [ASKED_AGAIN]: 'no-entry 2' },
    });
    expect(tab.getItem(ASKED_AGAIN)).toBe('no-entry 3');
    tab.removeItem(ASKED_AGAIN);
    window.location.hash = 'typed';

    restore();

    expect([root.hidden, askedAgain(), tab.getItem(ASKED_AGAIN)]).toEqual([true, true, 'no-entry 1']);

    // Shown by the cache again, its ask interrupted again: still the first of a row.
    tab.removeItem(ASKED_AGAIN);
    window.location.hash = 'typed';

    restore();

    expect([root.hidden, askedAgain(), tab.getItem(ASKED_AGAIN)]).toEqual([true, true, 'no-entry 1']);
  });

  it('takes a note that names an entry for no answer', () => {
    const { root, askedAgain } = builtPage({ stored: B_SESSION, built: 'reload', tabStored: { [ASKED_AGAIN]: 'entry id' } });

    expect([root.hidden, askedAgain()]).toEqual([true, true]);
  });

  it('leaves alone a page whose way of loading the engine does not report', () => {
    const { root, askedAgain } = builtPage({ body: VISION_FORM, stored: B_SESSION });

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
  });
});

describe('a page built from history where nothing can be remembered', () => {
  it('is left as the browser built it where localStorage is refused: no mark, no session to tell apart', () => {
    const { root, askedAgain, errors } = builtPage({ body: VISION_FORM, refused: true, built: 'back_forward', entry: 'entry' });

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
    expect(errors).toEqual([]);
  });

  it('is left as the browser built it, and not asked for, where the tab\'s own store would take the note', () => {
    const { root, askedAgain, tab, errors } = builtPage({
      body: VISION_FORM,
      refused: true,
      tabKept: true,
      built: 'back_forward',
      entry: 'entry',
    });

    expect([root.hidden, askedAgain(), tab.getItem(ASKED_AGAIN)]).toEqual([false, false, null]);
    expect(errors).toEqual([]);
  });

  it('is left as the browser built it where the store reads and does not write', () => {
    const { root, askedAgain, errors } = builtPage({
      body: VISION_FORM,
      stored: B_SESSION,
      unwritable: true,
      built: 'back_forward',
      entry: 'entry',
    });

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
    expect(errors).toEqual([]);
  });

  it('a page loaded anew runs its script whole where the tab\'s own store is refused', () => {
    const { root, errors, storage } = page({
      body: VISION_FORM,
      stored: { ...A_SESSION },
      entry: 'entry',
      tabRefuses: true,
      at: '/lifepath/vision',
    });

    expect(errors).toEqual([]);
    expect([root.hidden, storage.getItem(MARK)]).toEqual([false, 'mark-of-a']);
  });

  it('is shown, not left hidden, where the mark is kept and the tab\'s own store is refused', () => {
    const { root, askedAgain, errors } = builtPage({
      body: VISION_FORM,
      stored: B_SESSION,
      built: 'back_forward',
      entry: 'entry',
      tabRefuses: true,
    });

    expect([root.hidden, askedAgain()]).toEqual([false, false]);
    expect(errors).toEqual([]);
  });
});
