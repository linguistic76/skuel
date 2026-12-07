/**
 * The Submit form's refusal box, mounted by the real vendored Alpine on the markup the Python
 * renders (tests/js/fixtures/submit-form.html, drift-pinned by tests/unit/ui/test_submit_form.py).
 *
 * A form drawn before its exercise changed is answered by the door: on any 4xx the box inside
 * the form says the door's words (its JSON ``message``) and the file and the typed title stay;
 * a send that lands, or one the server failed (5xx), leaves the box empty.
 */
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { fixture, loadAlpine, settle } from './helpers/load-alpine.js';

const CLOSED =
  'Your teacher approved the work this revision asked you to revise, so it is closed and takes no turn-in.';

let Alpine;

function mount() {
  const host = document.createElement('div');
  host.innerHTML = fixture('submit-form.html');
  document.body.appendChild(host);
  return host;
}

function answer(host, status, body) {
  const form = host.querySelector('form');
  form.dispatchEvent(
    new CustomEvent('htmx:afterRequest', {
      bubbles: true,
      detail: { successful: status < 300, xhr: { status, responseText: body } },
    }),
  );
}

function box(host) {
  return host.querySelector('[data-submit-refusal]');
}

function shown(el) {
  return el.style.display !== 'none';
}

/** x-show reveals one animation frame after the state flips. */
function frames(n = 3) {
  return new Promise((resolve) => {
    const step = (left) => {
      if (left === 0) return resolve();
      requestAnimationFrame(() => step(left - 1));
    };
    step(n);
  });
}

beforeAll(async () => {
  Alpine = await loadAlpine();
});

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the Submit form answers a refusal in the form', () => {
  it('draws nothing before a send', async () => {
    const host = mount();
    await settle();
    expect(box(host).getAttribute('role')).toBe('alert');
    expect(shown(box(host))).toBe(false);
  });

  it('says the door words on a 4xx and keeps the file and the title', async () => {
    const host = mount();
    await settle();
    const scope = Alpine.$data(host.querySelector('[x-data]'));
    const attached = { name: 'draft.md', size: 12 };
    scope.file = attached;
    host.querySelector('[name="title"]').value = 'My second try';

    answer(host, 422, JSON.stringify({ code: 'BUSINESS_REVISION_CLOSED', message: CLOSED }));
    await frames();

    expect(shown(box(host))).toBe(true);
    expect(box(host).textContent.trim()).toBe(CLOSED);
    expect(scope.file).toEqual(attached);
    expect(host.querySelector('[name="title"]').value).toBe('My second try');
    expect(scope.sent).toBe(false);
  });

  it('says it was not sent when a 4xx carries no words', async () => {
    const host = mount();
    await settle();

    answer(host, 403, '<html>forbidden</html>');
    await frames();

    expect(shown(box(host))).toBe(true);
    expect(box(host).textContent.trim()).toBe('Your work was not sent.');
  });

  it('clears the box when the next send lands, and draws none for a 5xx', async () => {
    const host = mount();
    await settle();

    answer(host, 422, JSON.stringify({ message: CLOSED }));
    await frames();
    expect(shown(box(host))).toBe(true);
    answer(host, 201, JSON.stringify({ uid: 'ue_1' }));
    await frames();
    expect(shown(box(host))).toBe(false);

    answer(host, 422, JSON.stringify({ message: CLOSED }));
    await frames();
    answer(host, 500, JSON.stringify({ message: 'An error occurred' }));
    await frames();
    expect(shown(box(host))).toBe(false);
  });
});
