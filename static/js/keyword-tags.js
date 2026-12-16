/* Turns <textarea name="target_keywords"> and <textarea name="negative_keywords">
   into a YouTube-style tag input. The textarea stays in the page (hidden) and
   is kept in sync, so the form still posts exactly the same field. */
(function () {
  'use strict';

  var SELECTOR = 'textarea[name="target_keywords"], textarea[name="negative_keywords"]';
  var SEP = '\n';            // how keywords are sent to the server (one per line). Change to ', ' if your form expects commas.
  var MAX_TAG_LENGTH = 100;  // max characters in a single keyword
  var DEFAULT_LIMIT = 2000;  // total characters, used when the textarea has no maxlength

  function injectStyles() {
    if (document.getElementById('lh-tags-style')) return;
    var s = document.createElement('style');
    s.id = 'lh-tags-style';
    s.textContent = [
      '.lh-tagbox{display:flex;flex-wrap:wrap;align-items:center;gap:.375rem;margin-top:.375rem;width:100%;min-height:2.75rem;box-sizing:border-box;border-radius:.75rem;border:1px solid #e2e8f0;background:#fff;padding:.375rem .5rem;cursor:text;transition:border-color .15s,box-shadow .15s}',
      '.lh-tagbox:focus-within{border-color:#facc15;box-shadow:0 0 0 3px rgba(250,204,21,.28)}',
      '.lh-tagbox--invalid{border-color:#f87171!important;box-shadow:0 0 0 3px rgba(248,113,113,.2)!important}',
      '.lh-tag{display:inline-flex;align-items:center;gap:.125rem;max-width:100%;border-radius:9999px;padding:.1875rem .25rem .1875rem .7rem;font-size:.75rem;font-weight:700;line-height:1.1rem;background:#fefce8;color:#854d0e;box-shadow:inset 0 0 0 1px #fde68a;animation:lh-tag-in .14s ease-out}',
      '.lh-tag--neg{background:#fef2f2;color:#b91c1c;box-shadow:inset 0 0 0 1px #fecaca}',
      '.lh-tag__text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
      '.lh-tag__x{display:inline-flex;align-items:center;justify-content:center;width:1.25rem;height:1.25rem;flex:none;border:0;border-radius:9999px;background:transparent;color:inherit;font-size:1rem;line-height:1;cursor:pointer;opacity:.65;transition:opacity .12s,background-color .12s}',
      '.lh-tag__x:hover,.lh-tag__x:focus-visible{opacity:1;background:rgba(0,0,0,.09);outline:none}',
      '.lh-tagbox .lh-tagbox__input{flex:1 1 9rem;min-width:8rem;width:auto!important;margin:0;border:0!important;border-radius:0!important;outline:0!important;box-shadow:none!important;background:transparent!important;padding:.25rem!important;font-size:.8125rem;color:#0f172a}',
      '.lh-tagmeta{display:flex;align-items:center;justify-content:space-between;gap:.5rem;margin-top:.375rem;font-size:.6875rem;color:#64748b}',
      '.lh-tagclear{border:0;background:transparent;padding:.125rem .375rem;border-radius:.375rem;font-size:.6875rem;font-weight:700;color:#64748b;cursor:pointer}',
      '.lh-tagclear:hover{background:#f1f5f9;color:#0f172a}',
      '.lh-tagerr{margin-top:.25rem;font-size:.6875rem;font-weight:600;color:#dc2626}',
      '@keyframes lh-tag-in{from{opacity:0;transform:scale(.85)}to{opacity:1;transform:scale(1)}}',
      '@media (prefers-reduced-motion:reduce){.lh-tag{animation:none}}'
    ].join('\n');
    document.head.appendChild(s);
  }

  function enhance(textarea) {
    if (textarea.dataset.tagsManaged) return;
    textarea.dataset.tagsManaged = '1';

    var negative = textarea.name === 'negative_keywords';
    var limit = textarea.maxLength > 0 ? textarea.maxLength : DEFAULT_LIMIT;
    var tags = [];
    var labelEl = textarea.id ? document.querySelector('label[for="' + textarea.id + '"]') : null;

    /* ── Build the UI ── */
    var box = document.createElement('div');
    box.className = 'lh-tagbox';
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', labelEl ? labelEl.textContent.replace('*', '').trim() : (negative ? 'Negative keywords' : 'Target keywords'));

    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'lh-tagbox__input';
    input.autocomplete = 'off';
    input.setAttribute('autocapitalize', 'off');
    input.setAttribute('enterkeyhint', 'done');
    if (textarea.id) {
      input.id = textarea.id + '_tags';
      if (labelEl) labelEl.setAttribute('for', input.id);   // clicking the label focuses the tag input
    }
    box.appendChild(input);

    var meta = document.createElement('div');
    meta.className = 'lh-tagmeta';
    var info = document.createElement('span');
    var clear = document.createElement('button');
    clear.type = 'button';
    clear.className = 'lh-tagclear';
    clear.textContent = 'Clear all';
    meta.appendChild(info);
    meta.appendChild(clear);

    var err = document.createElement('p');
    err.className = 'lh-tagerr';
    err.hidden = true;
    err.setAttribute('role', 'alert');

    textarea.insertAdjacentElement('beforebegin', box);
    box.insertAdjacentElement('afterend', meta);
    meta.insertAdjacentElement('afterend', err);
    textarea.style.display = 'none';
    textarea.setAttribute('aria-hidden', 'true');
    textarea.tabIndex = -1;

    /* ── Logic ── */
    function clean(raw) { return String(raw).replace(/\s+/g, ' ').trim(); }

    function setError(msg) {
      err.textContent = msg || '';
      err.hidden = !msg;
      box.classList.toggle('lh-tagbox--invalid', !!msg);
    }

    function add(raw) {
      var tag = clean(raw);
      if (!tag) return false;
      if (tag.length > MAX_TAG_LENGTH) { setError('Keywords can be up to ' + MAX_TAG_LENGTH + ' characters.'); return false; }
      var lower = tag.toLowerCase();
      if (tags.some(function (t) { return t.toLowerCase() === lower; })) { setError('\u201c' + tag + '\u201d is already added.'); return true; }
      if (tags.concat(tag).join(SEP).length > limit) { setError('Keyword limit reached. Remove one to add another.'); return false; }
      tags.push(tag);
      setError('');
      return true;
    }

    // Adds every part; returns the ones that could not be added so they stay in the input.
    function consume(parts) {
      var failed = [];
      parts.forEach(function (p) {
        var c = clean(p);
        if (c && !add(c)) failed.push(c);
      });
      return failed;
    }

    function commit() {
      var failed = consume(input.value.split(/[,\n]/));
      input.value = failed.join(' ');
      render();
    }

    function render() {
      Array.prototype.slice.call(box.querySelectorAll('.lh-tag')).forEach(function (el) { box.removeChild(el); });
      tags.forEach(function (tag, i) {
        var chip = document.createElement('span');
        chip.className = 'lh-tag' + (negative ? ' lh-tag--neg' : '');
        var text = document.createElement('span');
        text.className = 'lh-tag__text';
        text.textContent = tag;
        text.title = tag;
        var x = document.createElement('button');
        x.type = 'button';
        x.className = 'lh-tag__x';
        x.textContent = '\u00d7';
        x.setAttribute('aria-label', 'Remove keyword ' + tag);
        x.addEventListener('click', function (ev) {
          ev.stopPropagation();
          tags.splice(i, 1);
          setError('');
          render();
          input.focus();
        });
        chip.appendChild(text);
        chip.appendChild(x);
        box.insertBefore(chip, input);
      });
      textarea.value = tags.join(SEP);
      input.placeholder = tags.length ? 'Add another\u2026' : (negative ? 'e.g. used shoes, then press comma or Enter' : 'e.g. running shoes, then press comma or Enter');
      info.textContent = tags.length
        ? tags.length + (tags.length === 1 ? ' keyword' : ' keywords') + ' \u00b7 comma or Enter adds another'
        : 'Press comma or Enter to add a keyword';
      clear.hidden = !tags.length;
    }

    /* ── Events ── */
    input.addEventListener('input', function () {
      if (!err.hidden) setError('');
      if (/[,\n]/.test(input.value)) {                        // a comma was typed
        var parts = input.value.split(/[,\n]/);
        var rest = parts.pop().replace(/^\s+/, '');           // text after the last comma stays in the box
        var failed = consume(parts);
        input.value = failed.concat(rest ? [rest] : []).join(' ');
        render();
      }
    });

    input.addEventListener('keydown', function (e) {
      if (e.isComposing) return;
      if (e.key === 'Enter') {                                 // never submit the form from the tag box
        e.preventDefault();
        commit();
      } else if (e.key === 'Backspace' && !input.value && tags.length) {
        tags.pop();                                            // remove the last keyword
        setError('');
        render();
      }
    });

    input.addEventListener('paste', function (e) {
      var text = (e.clipboardData || window.clipboardData).getData('text');
      if (!/[,\n]/.test(text)) return;
      e.preventDefault();                                      // pasting "a, b, c" adds all three
      var failed = consume((input.value + text).split(/[,\n]/));
      input.value = failed.join(' ');
      render();
    });

    input.addEventListener('blur', commit);                    // leaving the box adds what you typed

    box.addEventListener('click', function (e) {
      if (!e.target.closest('.lh-tag__x')) input.focus();
    });

    clear.addEventListener('click', function () {
      tags = [];
      setError('');
      render();
      input.focus();
    });

    // The page toggles `required` on the hidden textarea; show a friendly error instead of the browser bubble.
    textarea.addEventListener('invalid', function (e) {
      e.preventDefault();
      setError('Add at least one keyword.');
      input.focus();
    });

    if (textarea.form) textarea.form.addEventListener('submit', commit);

    /* ── Start with any existing keywords ── */
    consume(textarea.value.split(/[,\n]/));
    setError('');
    render();
  }

  function init(root) {
    injectStyles();
    Array.prototype.forEach.call((root || document).querySelectorAll(SELECTOR), enhance);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { init(); });
  } else {
    init();
  }
  window.WhosestoreKeywordTags = { init: init };
})();