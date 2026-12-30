/**
 * The journal upload form's wiring, static/js/journals-upload.js.
 *
 * An answered upload empties the form and reloads the lists beside it. With no answer
 * (status 0) the files stay chosen, to be sent again: skuel.js says what happened.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { beforeAll, beforeEach, expect, it, vi } from 'vitest';

const JOURNALS_UPLOAD_JS = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'static', 'js', 'journals-upload.js'),
  'utf8',
);

const completed = vi.fn();

/** htmx reports the upload's end, and what follows it, on the form. */
function ends(status) {
  const elt = document.getElementById('upload-form');
  const names = ['htmx:afterRequest'];
  if (!status) names.push('htmx:sendError');
  if (status >= 400) names.push('htmx:responseError');
  for (const name of names) {
    elt.dispatchEvent(new CustomEvent(name, { bubbles: true, detail: { elt, xhr: { status } } }));
  }
}

beforeAll(() => {
  new Function(JOURNALS_UPLOAD_JS)();
  window.addEventListener('journals:upload-complete', completed);
});

beforeEach(() => {
  completed.mockClear();
  document.body.innerHTML = `
    <form id="upload-form">
      <input name="note" value="">
      <button type="submit" disabled><span class="btn-label">Processing…</span></button>
    </form>
    <div id="upload-status"><div role="alert">Upload Failed</div></div>`;
  document.querySelector('[name=note]').value = 'chosen';
});

it('keeps what was chosen when the server does not answer', () => {
  ends(0);

  expect(document.querySelector('[name=note]').value).toBe('chosen');
  expect(completed).not.toHaveBeenCalled();
  expect(document.querySelector('button').disabled).toBe(false);
  expect(document.querySelector('.btn-label').textContent).toBe('Process');
  expect(document.getElementById('upload-status').textContent).toBe('');
});

it('keeps the result of an earlier upload, and the draft in it, when the server does not answer', () => {
  document.getElementById('upload-status').innerHTML =
    '<div id="journal-workspace"><textarea id="draft"></textarea></div>';
  document.getElementById('draft').value = 'half a reply';

  ends(0);

  expect(document.getElementById('draft')?.value).toBe('half a reply');
});

it('empties the form and reloads the lists once the server has answered', () => {
  ends(200);

  expect(document.querySelector('[name=note]').value).toBe('');
  expect(completed).toHaveBeenCalledTimes(1);
});

it('names the status of a failed answer', () => {
  ends(500);

  expect(document.getElementById('upload-status').textContent).toContain('Upload failed (500)');
});
