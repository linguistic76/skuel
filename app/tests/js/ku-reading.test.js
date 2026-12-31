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
const HTMX_JS = readFileSync(
  join(
    dirname(fileURLToPath(import.meta.url)),
    '..',
    '..',
    'static',
    'vendor',
    'htmx.org',
    'htmx.1.9.10.min.js',
  ),
  'utf8',
);

let Alpine;
let htmx;

function mount({ understoodDisabled = false } = {}) {
  const host = document.createElement('div');
  host.innerHTML = `
    <div id="ku-detail-content" x-data="kuReading()" @keydown.window="onKey($event)">
      <div id="ku-status-control" hx-sync="this:drop" hx-indicator="#ku-status-control">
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
  // HTMX 1.9.10 calls document.evaluate(xpath, node) without the optional type
  // argument that jsdom requires; clearing it selects HTMX's built-in DOM walk.
  document.evaluate = undefined;
  new Function(HTMX_JS)();
  htmx = window.htmx;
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

  it('clears htmx-request and disabled after a non-swapping 503 with vendored HTMX so retry works', async () => {
    const sent = [];
    class FakeXHR {
      constructor() {
        this.headers = {};
        this.status = 0;
        this.responseText = '';
        this.response = '';
        this.readyState = 0;
        this.upload = { addEventListener() {} };
        this._listeners = {};
      }
      open(method, url) {
        this.method = method;
        this.url = url;
      }
      overrideMimeType() {}
      abort() {}
      setRequestHeader(k, v) {
        this.headers[k] = v;
      }
      getResponseHeader() {
        return null;
      }
      getAllResponseHeaders() {
        return '';
      }
      addEventListener(name, fn) {
        (this._listeners[name] ||= []).push(fn);
      }
      _emit(name) {
        const handler = this[`on${name}`];
        if (typeof handler === 'function') handler.call(this, {});
        for (const fn of this._listeners[name] || []) fn.call(this, {});
      }
      send() {
        sent.push(this);
      }
      respond(status, body = '') {
        this.status = status;
        this.responseText = body;
        this.response = body;
        this.readyState = 4;
        this._emit('load');
        this._emit('loadend');
      }
    }

    const origXHR = window.XMLHttpRequest;
    window.XMLHttpRequest = FakeXHR;
    try {
      const host = mount();
      await settle();
      htmx.process(host);

      const control = host.querySelector('#ku-status-control');
      const studyingBtn = host.querySelector('[data-ku-action="studying"]');
      const understoodBtn = host.querySelector('[data-ku-action="understood"]');

      studyingBtn.click();
      expect(sent).toHaveLength(1);
      // In flight: control carries htmx-request, both actionable buttons are disabled.
      expect(control.classList.contains('htmx-request')).toBe(true);
      expect(studyingBtn.classList.contains('htmx-request')).toBe(false);
      expect(studyingBtn.disabled).toBe(true);
      expect(understoodBtn.disabled).toBe(true);

      // Overlapping click and `u` shortcut during flight are dropped.
      understoodBtn.click();
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'u', bubbles: true, cancelable: true }));
      expect(sent).toHaveLength(1);

      // Server fails with 503 (non-swapping): cleanup must clear both htmx-request and disabled.
      sent[0].respond(503, 'Could not update your learning status. Please try again.');

      expect(control.classList.contains('htmx-request')).toBe(false);
      expect(studyingBtn.classList.contains('htmx-request')).toBe(false);
      expect(studyingBtn.disabled).toBe(false);
      expect(understoodBtn.disabled).toBe(false);

      // Retry click succeeds in sending a second request.
      studyingBtn.click();
      expect(sent).toHaveLength(2);
    } finally {
      window.XMLHttpRequest = origXHR;
    }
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
