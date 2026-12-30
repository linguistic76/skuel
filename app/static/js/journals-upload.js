/**
 * Journal upload form — HTMX lifecycle handlers.
 *
 * Paired with ui/journals/forms.py (render_upload_form / upload_form_script):
 * client-side preflight (no file selected), submit-button busy state, form
 * reset + the journals:upload-complete event once the server has answered, and an
 * inline error for an HTTP failure.
 */
(function () {
    'use strict';

    // The page shell can be re-swapped by HTMX (which re-executes scripts) —
    // the listeners live on document.body, so wire them exactly once.
    if (window.__skuelJournalsUploadWired) return;
    window.__skuelJournalsUploadWired = true;

    function setStatus(html) {
        var status = document.getElementById('upload-status');
        if (status) status.innerHTML = html;
    }

    document.body.addEventListener('htmx:beforeRequest', function (evt) {
        var form = evt.detail.elt;
        if (form.id !== 'upload-form') return;
        var fileInput = document.getElementById('file-input');
        var folderInput = document.getElementById('folder-input');
        var hasFiles = (fileInput && fileInput.files.length > 0) ||
                       (folderInput && folderInput.files.length > 0);
        if (!hasFiles) {
            evt.preventDefault();
            setStatus('<p class="text-error text-sm text-center mt-2">Please select a file first.</p>');
            return;
        }
        var count = (fileInput ? fileInput.files.length : 0) +
                    (folderInput ? folderInput.files.length : 0);
        var btn = form.querySelector('button[type="submit"]');
        if (btn) {
            btn.disabled = true;
            var label = btn.querySelector('.btn-label');
            if (label) label.textContent = count > 1
                ? 'Processing ' + count + ' files...'
                : 'Processing...';
        }
    });

    document.body.addEventListener('htmx:afterRequest', function (evt) {
        var form = evt.detail.elt;
        if (form.id !== 'upload-form') return;
        var btn = form.querySelector('button[type="submit"]');
        if (btn) {
            btn.disabled = false;
            var label = btn.querySelector('.btn-label');
            if (label) label.textContent = 'Process';
        }
        // With no answer the files stay chosen, to be sent again, and skuel.js says so
        // on the page. The status of an earlier upload goes; its result, which can
        // hold a transcript and a draft reply, stays.
        if (!evt.detail.xhr.status) {
            if (!document.querySelector('#upload-status #journal-workspace')) setStatus('');
            return;
        }
        form.reset();
        window.dispatchEvent(new CustomEvent('journals:upload-complete'));
    });

    document.body.addEventListener('htmx:responseError', function (evt) {
        var form = evt.detail.elt;
        if (form.id !== 'upload-form') return;
        console.error('[Journals] Request failed:', evt.detail.xhr.status);
        setStatus('<p class="text-error text-sm text-center mt-2">Upload failed (' +
            evt.detail.xhr.status + '). Please try again.</p>');
    });
})();
