/**
 * Ku reading Alpine component (static/js/ku-reading.js) mounted with real
 * vendored Alpine.
 *
 * Verifies that:
 * - Pressing `u` clicks the server-backed Understood button (`data-ku-action="understood"`)
 *   and never flips button state client-side without a server response.
 * - Pressing `u` when Understood is already active (`disabled`) does nothing.
 * - Pressing `u` inside inputs, textareas, selects, contentEditable elements, or
 *   with modifier keys (Ctrl/Meta/Alt) is ignored.
 * - The component has no optimistic `setStatus` method.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { loadAlpine, settle } from './helpers/load-alpine.js';

const KU_READING_JS = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'static', 'js', 'ku-reading.js'),
  'utf8',
);

let Alpine;

function mount({ understoodDisabled = false } = {}) {
  const host = document.createElement('div');
  host.innerHTML = `
    <div id="ku-detail-content" x-data="kuReading()" @keydown.window="onKey($event)">
      <div id="ku-status-control" hx-sync="this:drop">
        <div role="radiogroup" aria-label="Your status with this idea">
          <button type="button" role="radio" aria-checked="false" data-ku-action="studying"
                  hx-post="/api/ku/ku.test.one/mark-studying" hx-target="#ku-status-control"
                  hx-swap="outerHTML" hx-disabled-elt="#ku-status-control button:not([disabled])">
            Studying
          </button>
          <button type="button" role="radio" aria-checked="${understoodDisabled ? 'true' : 'false'}"
                  data-ku-action="understood" ${understoodDisabled ? 'disabled' : ''}
                  hx-post="/api/ku/ku.test.one/mark-understood" hx-target="#ku-status-control"
                  hx-swap="outerHTML" hx-disabled-elt="#ku-status-control button:not([disabled])">
            Understood
          </button>
        </div>
      </div>
      <input id="text-input" type="text" />
      <textarea id="note-box" x-model="note"></textarea>
      <select id="select-box"><option>a</option></select>
      <div id="editable-box" contenteditable="true"></div>
    </div>
  `;
  document.body.appendChild(host);
  return host;
}

beforeAll(async () => {
  new Function(KU_READING_JS)();
  Alpine = await loadAlpine();
});

afterEach(() => {
  document.body.replaceChildren();
});

describe('kuReading keyboard shortcuts and server-owned status', () => {
  it('clicks the Understood button on `u` and does not flip aria-checked locally', async () => {
    const host = mount();
    await settle();

    const understoodBtn = host.querySelector('[data-ku-action="understood"]');
    const clicked = vi.fn();
    understoodBtn.addEventListener('click', clicked);

    const data = Alpine.$data(host.querySelector('#ku-detail-content'));
    expect(data.setStatus).toBeUndefined();

    const event = new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true });
    window.dispatchEvent(event);

    expect(clicked).toHaveBeenCalledTimes(1);
    expect(event.defaultPrevented).toBe(true);
    // Without a server swap, aria-checked remains false (no optimistic lie).
    expect(understoodBtn.getAttribute('aria-checked')).toBe('false');
  });

  it('does not click Understood on `u` when already understood (disabled)', async () => {
    const host = mount({ understoodDisabled: true });
    await settle();

    const understoodBtn = host.querySelector('[data-ku-action="understood"]');
    const clicked = vi.fn();
    understoodBtn.addEventListener('click', clicked);

    const event = new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true });
    window.dispatchEvent(event);

    expect(clicked).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(false);
    expect(understoodBtn.getAttribute('aria-checked')).toBe('true');
  });

  it('drops `u` while a sibling request disables actionable buttons in flight', async () => {
    const host = mount();
    await settle();

    const control = host.querySelector('#ku-status-control');
    expect(control.getAttribute('hx-sync')).toBe('this:drop');

    // Simulate HTMX applying hx-disabled-elt="#ku-status-control button:not([disabled])"
    // while Studying is in flight.
    const inFlight = control.querySelectorAll('#ku-status-control button:not([disabled])');
    expect(inFlight).toHaveLength(2);
    inFlight.forEach((b) => b.setAttribute('disabled', ''));

    const understoodBtn = host.querySelector('[data-ku-action="understood"]');
    const clicked = vi.fn();
    understoodBtn.addEventListener('click', clicked);

    const event = new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true });
    window.dispatchEvent(event);

    expect(clicked).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(false);
  });

  it.each(['#text-input', '#note-box', '#select-box', '#editable-box'])(
    'ignores `u` when focus is inside %s',
    async (selector) => {
      const host = mount();
      await settle();

      const understoodBtn = host.querySelector('[data-ku-action="understood"]');
      const clicked = vi.fn();
      understoodBtn.addEventListener('click', clicked);

      const target = host.querySelector(selector);
      // jsdom does not always populate isContentEditable from the attribute alone.
      if (selector === '#editable-box') {
        Object.defineProperty(target, 'isContentEditable', { value: true, configurable: true });
      }
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true }));

      expect(clicked).not.toHaveBeenCalled();
    },
  );

  it.each([{ ctrlKey: true }, { metaKey: true }, { altKey: true }])(
    'ignores `u` when a modifier key is held (%o)',
    async (mods) => {
      const host = mount();
      await settle();

      const understoodBtn = host.querySelector('[data-ku-action="understood"]');
      const clicked = vi.fn();
      understoodBtn.addEventListener('click', clicked);

      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true, ...mods }));

      expect(clicked).not.toHaveBeenCalled();
    },
  );
});
