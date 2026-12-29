/* Elegant Profile theme behaviour.
   Path: static/portfolios/themes/elegant_profile/js/theme.js */
(function () {
  'use strict';

  var root = document.documentElement;

  function ready(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }

  ready(function () {
    /* ---- Light / dark toggle ---- */
    var themeBtn = document.querySelector('.ep-theme-toggle');
    if (themeBtn) {
      themeBtn.setAttribute('aria-pressed', root.getAttribute('data-theme') === 'dark');
      themeBtn.addEventListener('click', function () {
        var next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        root.setAttribute('data-theme', next);
        themeBtn.setAttribute('aria-pressed', next === 'dark');
        try { localStorage.setItem('ep-theme', next); } catch (e) {}
      });
    }

    /* ---- Mobile menu ---- */
    var toggle = document.querySelector('.ep-nav-toggle');
    var menu = document.getElementById('ep-nav-menu');
    function setMenu(open) {
      if (!toggle || !menu) return;
      menu.classList.toggle('is-open', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    if (toggle && menu) {
      toggle.addEventListener('click', function () {
        setMenu(toggle.getAttribute('aria-expanded') !== 'true');
      });
      menu.addEventListener('click', function (e) {
        if (e.target.closest('a')) setMenu(false);
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') setMenu(false);
      });
    }

    /* ---- "Show more / Show less" toggles ---- */
    document.querySelectorAll('[data-more-section]').forEach(function (btn) {
      var label = btn.querySelector('.ep-more-label');
      var moreText = btn.getAttribute('data-more-text') || (label ? label.textContent : 'Show more');
      var lessText = btn.getAttribute('data-less-text') || 'Show less';
      btn.addEventListener('click', function () {
        var section = document.getElementById(btn.getAttribute('data-more-section'));
        if (!section) return;
        var expand = btn.getAttribute('aria-expanded') !== 'true';
        section.querySelectorAll('[class*="--more"]').forEach(function (el) {
          el.classList.toggle('hidden', !expand);
        });
        btn.setAttribute('aria-expanded', expand ? 'true' : 'false');
        if (label) label.textContent = expand ? lessText : moreText;
        if (!expand) section.scrollIntoView({ block: 'start' });
      });
    });

    /* ---- Highlight nav link of the section in view ---- */
    var links = Array.prototype.slice.call(document.querySelectorAll('.ep-nav-menu a[href^="#ep-"]'));
    if ('IntersectionObserver' in window && links.length) {
      var map = {};
      links.forEach(function (a) { map[a.getAttribute('href').slice(1)] = a; });
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          links.forEach(function (a) { a.removeAttribute('aria-current'); });
          var a = map[entry.target.id];
          if (a) a.setAttribute('aria-current', 'true');
        });
      }, { rootMargin: '-40% 0px -55% 0px' });
      Object.keys(map).forEach(function (id) {
        var el = document.getElementById(id);
        if (el) io.observe(el);
      });
    }
  });

  /* ---- Contact form: validates, then opens the visitor's mail app ---- */
  window.handleContactForm = function (e) {
    e.preventDefault();
    var form = e.target;
    var status = form.querySelector('.ep-form-status');
    var fields = ['name', 'email', 'message'];
    var firstBad = null;

    function say(msg, isError) {
      if (!status) return;
      status.textContent = msg;
      status.classList.toggle('is-error', !!isError);
    }

    fields.forEach(function (n) {
      var el = form.elements[n];
      var value = (el.value || '').trim();
      var bad = !value || (n === 'email' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value));
      el.setAttribute('aria-invalid', bad ? 'true' : 'false');
      if (bad && !firstBad) firstBad = el;
    });

    if (firstBad) {
      say('Please fill in your name, a valid email and a message.', true);
      firstBad.focus();
      return false;
    }

    var owner = form.getAttribute('data-owner-email');
    if (!owner) {
      say('This page has no contact email set up yet. Try one of the social links instead.', true);
      return false;
    }

    var name = form.elements.name.value.trim();
    var email = form.elements.email.value.trim();
    var subject = (form.elements.subject.value || '').trim() || 'Portfolio inquiry from ' + name;
    var body = form.elements.message.value.trim() + '\n\n' + name + '\n' + email;

    say('Opening your email app with your message ready to send.', false);
    window.location.href = 'mailto:' + encodeURIComponent(owner).replace('%40', '@') +
      '?subject=' + encodeURIComponent(subject) + '&body=' + encodeURIComponent(body);
    return false;
  };
})();
