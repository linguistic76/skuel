/**
 * Ku reader — Alpine factory.
 *
 * Registers Alpine.data('kuReading', factory); paired with
 * x-data="kuReading()" on the content root (ui/explore/ku_detail.py).
 *
 * Owns: mastery level selection for the perception-gap form and keyboard
 * shortcuts (u / Escape). Studying / Understood state is server-owned via
 * HTMX swaps on #ku-status-control; pressing `u` clicks the Understood
 * button so the shortcut takes the same server round-trip. Pin/unpin is
 * handled by PinButton (self-contained HTMX).
 */
(function () {
  'use strict';

  function kuReadingFactory() {
    return {
      mastery: 'familiar',
      note: '',

      onKey: function (e) {
        if (e.metaKey || e.ctrlKey || e.altKey) { return; }
        var target = e.target;
        var tag = (target && target.tagName || '').toLowerCase();
        if (
          tag === 'input' ||
          tag === 'textarea' ||
          tag === 'select' ||
          (target && target.isContentEditable)
        ) {
          return;
        }
        if (e.key === 'u') {
          var btn = this.$root && this.$root.querySelector('[data-ku-action="understood"]');
          if (btn && !btn.disabled) {
            e.preventDefault();
            btn.click();
          }
          return;
        }
        if (e.key === 'Escape') { window.location.href = '/explore'; }
      },
    };
  }

  document.addEventListener('alpine:init', function () {
    window.Alpine.data('kuReading', kuReadingFactory);
  });
})();
