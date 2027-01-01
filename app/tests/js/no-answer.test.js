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

let skuel;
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
  skuel = loadSkuel();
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
  it('goes, in the form and beside it (including stale Saved status), and nothing else does', () => {
    noAnswer(document.getElementById('sent'));

    expect(shown('#inside')).toBe(false);
    expect(shown('#beside')).toBe(false);
    expect(shown('#status')).toBe(false);
    expect(shown('#elsewhere')).toBe(true);
    expect(document.querySelector('[name=title]').value).toBe('What I typed');
  });

  it('goes when the target itself carries role="alert" or role="status" (outerHTML slot)', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="note-form" hx-target="#note-save-status">
        <textarea name="content">My draft</textarea>
        <p id="note-save-status" role="alert">Could not save</p>
        <button type="submit">Save</button>
      </form>`;
    const form = document.getElementById('note-form');

    noAnswer(form);
    expect(shown('#note-save-status')).toBe(false);

    const slot = document.getElementById('note-save-status');
    slot.setAttribute('role', 'status');
    slot.style.display = '';
    slot.textContent = 'Saved ✓';
    noAnswer(form);
    expect(shown('#note-save-status')).toBe(false);
  });

  it('goes when the refusal is nested inside a dedicated separate result slot', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <div class="card">
        <form id="checkin-form" hx-target="#checkin-results">
          <button type="submit">See My Perception Gap</button>
        </form>
      </div>
      <div id="checkin-results">
        <div>
          <h3>Your Perception Gap</h3>
          <div id="nested-alert" role="alert"><p>Could not assess</p></div>
        </div>
      </div>`;

    noAnswer(document.getElementById('checkin-form'));
    expect(shown('#nested-alert')).toBe(false);
  });

  it('never hides #live-region even when target is document.body', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="body-form" hx-target="body"><button type="submit">Go</button></form>`;

    noAnswer(document.getElementById('body-form'));
    expect(shown('#live-region')).toBe(true);
  });

  it('clears reusable hx-swap="none" status text without hiding the container or loading spinners', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="defer-form" hx-post="/today/tasks/t1/defer" hx-swap="none">
        <button type="submit">1d</button>
        <span id="defer-note" role="status" data-defer-note="true">Would pass deadline</span>
        <span id="consent-spinner" role="status" aria-label="Loading" class="htmx-indicator"></span>
      </form>`;
    const form = document.getElementById('defer-form');

    noAnswer(form);

    const note = document.getElementById('defer-note');
    expect(note.textContent).toBe('');
    expect(shown('#defer-note')).toBe(true);
    expect(shown('#consent-spinner')).toBe(true);

    // Subsequent HTTP refusal writes into textContent and stays visible.
    note.textContent = 'No longer on this day';
    expect(shown('#defer-note')).toBe(true);
    expect(note.textContent).toBe('No longer on this day');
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

  it('for a request htmx aborts, and clears aria-busy on the target', () => {
    const form = document.getElementById('sent');
    const block = document.getElementById('block');
    fire(form, 'htmx:beforeRequest');
    expect(block.getAttribute('aria-busy')).toBe('true');

    spoken.mockClear();
    fire(form, 'htmx:afterRequest');
    fire(form, 'htmx:sendAbort');

    expect(block.getAttribute('aria-busy')).toBe('false');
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

describe('field aria-invalid / aria-describedby cleanup', () => {
  it('clears aria-invalid and removes the hidden error id from aria-describedby on htmx:sendError', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <div id="account-card">
        <form id="account-form" hx-target="#account-card">
          <input id="account-display-name" name="display_name"
                 aria-invalid="true"
                 aria-describedby="display_name-help display_name-error" />
          <div id="display_name-help">Shown to teachers</div>
          <div id="display_name-error" role="alert">Enter a valid name</div>
          <input id="only-err" name="email"
                 aria-invalid="true"
                 aria-describedby="email-error" />
          <div id="email-error" role="alert">Email required</div>
          <button type="submit">Save</button>
        </form>
      </div>`;

    noAnswer(document.getElementById('account-form'));

    const displayName = document.getElementById('account-display-name');
    expect(shown('#display_name-error')).toBe(false);
    expect(displayName.hasAttribute('aria-invalid')).toBe(false);
    expect(displayName.getAttribute('aria-describedby')).toBe('display_name-help');

    const email = document.getElementById('only-err');
    expect(shown('#email-error')).toBe(false);
    expect(email.hasAttribute('aria-invalid')).toBe(false);
    expect(email.hasAttribute('aria-describedby')).toBe(false);
  });

  it('formValidator sets and clears aria-invalid and aria-describedby when $el is the input', () => {
    document.body.innerHTML = `
      <form id="validated-form">
        <input name="title" required aria-describedby="title-help" />
        <div id="title-help">Short title</div>
        <div id="title-error" role="alert" style="display:none;"></div>
        <button type="submit">Save</button>
      </form>`;
    const form = document.getElementById('validated-form');
    const input = form.querySelector('input[name="title"]');
    const validator = skuel.make('formValidator');

    const submitEvent = new Event('submit', { cancelable: true });
    Object.defineProperty(submitEvent, 'target', { value: form });
    validator.validate(submitEvent);

    expect(submitEvent.defaultPrevented).toBe(true);
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(input.getAttribute('aria-describedby')).toBe('title-help title-error');
    expect(document.getElementById('title-error').style.display).toBe('block');

    // In Alpine, @input="clearError('title')" binds $el to the input element itself.
    validator.$el = input;
    validator.clearError('title');

    expect(document.getElementById('title-error').style.display).toBe('none');
    expect(input.hasAttribute('aria-invalid')).toBe(false);
    expect(input.getAttribute('aria-describedby')).toBe('title-help');
  });
});

describe('focus restoration on htmx:sendError', () => {
  it('returns focus to the submit button when disabling it while sending dropped focus to body', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="disabled-form" hx-target="#disabled-form" hx-disabled-elt="find button[type=submit]">
        <input name="title" value="Draft" />
        <button id="submit-btn" type="submit">Create Task</button>
      </form>`;
    const form = document.getElementById('disabled-form');
    const btn = document.getElementById('submit-btn');

    btn.focus();
    expect(document.activeElement).toBe(btn);

    fire(form, 'htmx:beforeRequest');
    // Simulate hx-disabled-elt disabling the button while in flight (blurs to body)
    btn.blur();
    btn.disabled = true;
    expect(document.activeElement).toBe(document.body);

    // Simulate htmx re-enabling the button right before firing htmx:sendError
    btn.disabled = false;
    noAnswer(form);

    expect(document.activeElement).toBe(btn);
  });

  it('returns focus to a standalone hx-disabled-elt="this" button when focus fell to body', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <button id="action-btn" hx-post="/api/ku/ku.a/mark-studying" hx-disabled-elt="this">Studying</button>`;
    const btn = document.getElementById('action-btn');

    btn.focus();
    fire(btn, 'htmx:beforeRequest');
    btn.blur();
    btn.disabled = true;
    expect(document.activeElement).toBe(document.body);

    btn.disabled = false;
    noAnswer(btn);

    expect(document.activeElement).toBe(btn);
  });

  it('does not steal focus if the user moved focus to another field while the request was in flight', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="disabled-form" hx-target="#disabled-form" hx-disabled-elt="find button[type=submit]">
        <input id="other-field" name="notes" />
        <button id="submit-btn" type="submit">Create Task</button>
      </form>`;
    const form = document.getElementById('disabled-form');
    const btn = document.getElementById('submit-btn');
    const other = document.getElementById('other-field');

    btn.focus();
    fire(form, 'htmx:beforeRequest');
    btn.disabled = true;
    other.focus();
    expect(document.activeElement).toBe(other);

    btn.disabled = false;
    noAnswer(form);

    expect(document.activeElement).toBe(other);
  });

  it('does not pull focus back on a form that did not disable its submit control', () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="plain-form" hx-target="#plain-form">
        <button id="first-btn" type="submit" value="1d">1d</button>
        <button id="second-btn" type="submit" value="1w">1w</button>
      </form>`;
    const form = document.getElementById('plain-form');
    const second = document.getElementById('second-btn');

    second.focus();
    fire(form, 'htmx:beforeRequest');
    // User clicked empty page background while request was pending.
    second.blur();
    expect(document.activeElement).toBe(document.body);

    noAnswer(form);

    expect(document.activeElement).toBe(document.body);
  });

  it('restores focus when a beforeRequest handler disables the button without hx-disabled-elt', async () => {
    document.body.innerHTML = `
      <div id="live-region" role="status"></div>
      <form id="upload-form" hx-target="#upload-form">
        <button id="upload-btn" type="submit">Process</button>
      </form>`;
    const form = document.getElementById('upload-form');
    const btn = document.getElementById('upload-btn');

    btn.focus();
    fire(form, 'htmx:beforeRequest');
    btn.blur();
    btn.disabled = true;
    await Promise.resolve();
    expect(document.activeElement).toBe(document.body);

    btn.disabled = false;
    noAnswer(form);

    expect(document.activeElement).toBe(btn);
  });
});
