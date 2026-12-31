/**
 * A send that gets no answer from the server, in static/js/skuel.js.
 *
 * htmx fires htmx:afterRequest (status 0) and then htmx:sendError on the element that sent.
 * The person sees one toast and a screen reader hears the same sentence once; the refusal of
 * an earlier send of that form goes; a panel that loads itself, an abort and an answer of any
 * status show nothing.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadSkuel } from './helpers/load-skuel.js';

const SENTENCE =
  'The server did not answer, so this may not have been sent. ' +
  'Anything you typed is still here. Check your connection and try again.';

let toaster;
let spoken;

function fire(elt, name, { verb = 'post', status = 0 } = {}) {
  const target = document.querySelector(elt.getAttribute('hx-target')) ?? elt;
  elt.dispatchEvent(
    new CustomEvent(name, {
      bubbles: true,
      detail: {
        elt,
        target,
        successful: status >= 200 && status < 400,
        requestConfig: { verb },
        xhr: { status, getResponseHeader: () => null },
      },
    }),
  );
}

/** What htmx does with a request the network did not carry. */
function noAnswer(elt, verb = 'post') {
  fire(elt, 'htmx:afterRequest', { verb });
  fire(elt, 'htmx:sendError', { verb });
}

function shown(selector) {
  return document.querySelector(selector).style.display !== 'none';
}

beforeAll(() => {
  const skuel = loadSkuel();
  toaster = skuel.make('toastManager');
  toaster.init();
});

beforeEach(() => {
  vi.useFakeTimers();
  toaster.toasts = [];
  spoken = vi.spyOn(window.SKUEL, 'announce');
  document.body.innerHTML = `
    <div id="live-region"></div>
    <div id="block"><div>
      <div id="beside" role="alert">Due date cannot be before scheduled date</div>
      <form id="sent" hx-target="#block">
        <input name="title" value="What I typed">
        <div id="inside" role="alert">Title is required</div>
        <button id="save" hx-target="#block">Save</button>
      </form>
      <div id="status" role="status">Saved</div>
      <div id="slot"><div id="elsewhere" role="alert">Could not load this panel</div></div>
    </div></div>
    <div id="card">
      <div id="card-refusal" role="alert">This task was not updated</div>
      <form id="defer"><button>Defer</button></form>
    </div>
    <div id="loads" hx-trigger="load"></div>
    <button id="alone">Mark done</button>`;
});

afterEach(() => {
  spoken.mockRestore();
  vi.useRealTimers();
});

describe('what the person sent gets no answer', () => {
  it('shows one error toast, and says the same sentence once', () => {
    noAnswer(document.getElementById('sent'));

    expect(toaster.toasts).toMatchObject([{ message: SENTENCE, type: 'error' }]);
    expect(spoken.mock.calls).toEqual([[SENTENCE, 'assertive']]);
  });

  it('shows it for a button that stands in no form', () => {
    noAnswer(document.getElementById('alone'));

    expect(toaster.toasts).toHaveLength(1);
    expect(shown('#beside')).toBe(true);
  });

  it('does not throw when a button in no form targets a slot holding an alert', () => {
    const errors = [];
    const onError = (event) => {
      errors.push(event.error ?? event.message);
      event.preventDefault();
    };
    window.addEventListener('error', onError);
    try {
      const alone = document.getElementById('alone');
      alone.setAttribute('hx-target', '#slot');
      noAnswer(alone);

      expect(errors).toEqual([]);
      expect(toaster.toasts).toHaveLength(1);
      expect(shown('#elsewhere')).toBe(true);
    } finally {
      window.removeEventListener('error', onError);
    }
  });

  it('keeps the toast ten seconds', () => {
    noAnswer(document.getElementById('sent'));

    vi.advanceTimersByTime(9_900);
    expect(toaster.toasts).toHaveLength(1);
    vi.advanceTimersByTime(100);
    expect(toaster.toasts).toHaveLength(0);
  });

  it('shows one toast after five sends', () => {
    for (let press = 0; press < 5; press += 1) {
      noAnswer(document.getElementById('sent'));
      vi.advanceTimersByTime(500);
    }

    expect(toaster.toasts).toHaveLength(1);
  });

  it('takes the toast away when the same form is sent again, and leaves other toasts', () => {
    noAnswer(document.getElementById('sent'));
    toaster.show('Task created', 'success', 0);

    fire(document.getElementById('sent'), 'htmx:beforeRequest');

    expect(toaster.toasts.map((toast) => toast.message)).toEqual(['Task created']);
  });

  it('keeps the toast while something else is sent and answered', () => {
    noAnswer(document.getElementById('sent'));

    for (const [id, verb] of [['slot', 'get'], ['alone', 'post']]) {
      fire(document.getElementById(id), 'htmx:beforeRequest', { verb });
      fire(document.getElementById(id), 'htmx:afterRequest', { verb, status: 200 });
    }

    expect(toaster.toasts).toHaveLength(1);
  });

  it('shows one toast for two forms, until the last of them is sent again', () => {
    noAnswer(document.getElementById('sent'));
    noAnswer(document.getElementById('alone'));
    expect(toaster.toasts).toHaveLength(1);

    fire(document.getElementById('sent'), 'htmx:beforeRequest');
    expect(toaster.toasts).toHaveLength(1);
    fire(document.getElementById('alone'), 'htmx:beforeRequest');
    expect(toaster.toasts).toHaveLength(0);
  });
});

describe('the refusal of an earlier send', () => {
  it('goes, in the form and beside it, and nothing else does', () => {
    noAnswer(document.getElementById('sent'));

    expect(shown('#inside')).toBe(false);
    expect(shown('#beside')).toBe(false);
    expect(shown('#elsewhere')).toBe(true);
    expect(shown('#status')).toBe(true);
    expect(document.querySelector('[name=title]').value).toBe('What I typed');
  });

  it('goes when the button of the form is what sent', () => {
    noAnswer(document.getElementById('save'));

    expect(shown('#beside')).toBe(false);
  });

  it('goes from a slot beside the form that holds only its answers', () => {
    const form = document.getElementById('sent');
    form.setAttribute('hx-target', '#slot');

    noAnswer(form);

    expect(shown('#elsewhere')).toBe(false);
  });

  it('leaves a refusal beside the form that its own answers would not replace', () => {
    noAnswer(document.getElementById('defer'));

    expect(shown('#card-refusal')).toBe(true);
  });

  it('stays while the server answers', () => {
    const form = document.getElementById('sent');
    fire(form, 'htmx:afterRequest', { status: 500 });
    fire(form, 'htmx:responseError', { status: 500 });

    expect(shown('#beside')).toBe(true);
    expect(shown('#inside')).toBe(true);
  });
});

describe('no toast', () => {
  it('for ten panels that did not load', () => {
    const slot = document.getElementById('slot');
    for (let panel = 0; panel < 10; panel += 1) noAnswer(slot, 'get');

    expect(toaster.toasts).toEqual([]);
    expect(shown('#elsewhere')).toBe(true);
  });

  it('for a panel that posts to load itself', () => {
    noAnswer(document.getElementById('loads'));

    expect(toaster.toasts).toEqual([]);
    expect(spoken.mock.calls.flat()).not.toContain(SENTENCE);
  });

  it('for a request htmx aborts', () => {
    const form = document.getElementById('sent');
    fire(form, 'htmx:afterRequest');
    fire(form, 'htmx:sendAbort');

    expect(toaster.toasts).toEqual([]);
    expect(spoken).not.toHaveBeenCalled();
  });

  it.each([400, 403, 404, 422, 500, 503])('for an answer of status %i', (status) => {
    const form = document.getElementById('sent');
    fire(form, 'htmx:afterRequest', { status });
    fire(form, 'htmx:responseError', { status });

    expect(toaster.toasts).toEqual([]);
    expect(spoken.mock.calls.flat()).not.toContain(SENTENCE);
  });
});
