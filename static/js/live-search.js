/*
 * Live search: real-time, in-place filtering for search bars. No page reload.
 *
 * A form marked with data-live-search filters a results container as the user
 * types. The container is found by, in order:
 *   1. a [data-live-results] element inside the form,
 *   2. the selector in the form's data-live-target attribute,
 *   3. the first [data-live-results] element on the page.
 *
 * Each result item must carry [data-live-item]; its searchable text comes from
 * data-live-text (preferred) or its textContent. An optional [data-live-empty]
 * element inside the container is shown when nothing matches.
 */
(function () {
  function debounce(fn, wait) {
    let t;
    return function () {
      clearTimeout(t);
      t = setTimeout(fn, wait);
    };
  }

  function textOf(el) {
    return (el.getAttribute('data-live-text') || el.textContent || '').toLowerCase();
  }

  function initForm(form) {
    if (form.dataset.liveSearchReady === '1') return;
    form.dataset.liveSearchReady = '1';

    const input = form.querySelector(
      'input[type="search"], input[name="q"], input[type="text"], input:not([type])'
    );
    if (!input) return;

    let results = form.querySelector('[data-live-results]');
    if (!results && form.dataset.liveTarget) {
      results = document.querySelector(form.dataset.liveTarget);
    }
    if (!results) results = document.querySelector('[data-live-results]');
    if (!results) return;

    const items = Array.from(results.querySelectorAll('[data-live-item]'));
    if (!items.length) return;

    const empty = results.querySelector('[data-live-empty]');
    const apply = function () {
      const q = input.value.trim().toLowerCase();
      let visible = 0;
      items.forEach(function (item) {
        const match = !q || textOf(item).indexOf(q) !== -1;
        item.classList.toggle('hidden', !match);
        if (match) visible++;
      });
      if (empty) empty.classList.toggle('hidden', visible !== 0);
    };
    input.addEventListener('input', debounce(apply, 120));
    apply();
  }

  function init() {
    document.querySelectorAll('form[data-live-search]').forEach(initForm);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();