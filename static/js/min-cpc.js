/* Minimum CPC bid: NGN 20, or the equivalent in the ad currency. */
(function () {
  'use strict';

  var MIN_CPC_NGN = 20;
  var MIN_AD_NGN = 10000;      // the existing minimum deposit / campaign spend, in NGN

  function run() {
    var data = document.getElementById('cpc-min-data');
    var bid = document.querySelector('[name="max_cpc"]');
    if (!data || !bid) return;

    var budget = document.querySelector('[name="campaign_budget"]');
    var wrap = bid.closest('#search-targeting-fields, [data-cpc-field]');
    var currency = (data.dataset.currency || '').toUpperCase();

    // Prefer a server-supplied minimum; otherwise derive it from the minimum deposit.
    var explicit = parseFloat(data.dataset.minCpc);
    var minAd = parseFloat(data.dataset.minAd);
    var raw = explicit > 0 ? explicit
            : minAd > 0 ? minAd * MIN_CPC_NGN / MIN_AD_NGN
            : currency === 'NGN' ? MIN_CPC_NGN
            : 0.01;
    var minCpc = Math.ceil(Number((raw * 100).toFixed(6))) / 100;   // round UP to the cent

    var fmt = function (v) {
      return new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v);
    };
    var label = (currency ? currency + ' ' : '') + fmt(minCpc);

    function note(after, cls, id) {
      var p = document.createElement('p');
      p.id = id;
      p.className = cls;
      after.insertAdjacentElement('afterend', p);
      return p;
    }

    var hint = note(bid, 'mt-1 text-[11px] leading-relaxed text-slate-500', 'cpc-min-hint');
    hint.textContent = 'Minimum bid: ' + label + ' per click.';
    var error = note(hint, 'mt-1 hidden text-[11px] font-semibold text-red-600', 'cpc-min-error');
    error.setAttribute('role', 'alert');
    if (budget) {
      note(budget, 'mt-1 text-[11px] leading-relaxed text-slate-500', 'cpc-budget-hint').textContent =
        'Must be at least your CPC bid.';
    }
    bid.placeholder = 'Min ' + fmt(minCpc);

    function check() {
      // The search fields are hidden for non-search placements; never block the form because of them.
      var hidden = !!wrap && wrap.classList.contains('hidden');
      var v = parseFloat(bid.value);
      var tooLow = !hidden && bid.value !== '' && (isNaN(v) || v < minCpc);
      var msg = tooLow ? 'The minimum CPC bid is ' + label + '.' : '';

      if (hidden) bid.removeAttribute('min'); else bid.min = String(minCpc);
      bid.setCustomValidity(msg);
      bid.style.borderColor = msg ? '#f87171' : '';
      error.textContent = msg;
      error.classList.toggle('hidden', !msg);

      if (budget) {
        if (hidden) budget.removeAttribute('min');
        else budget.min = String(!isNaN(v) && v >= minCpc ? v : minCpc);   // budget can't be below the bid
      }
    }

    bid.addEventListener('input', check);
    bid.addEventListener('blur', check);
    if (wrap && window.MutationObserver) {
      new MutationObserver(check).observe(wrap, { attributes: true, attributeFilter: ['class'] });
    }
    check();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run);
  else run();
})();