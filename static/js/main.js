// Linkhive — Main JS

document.addEventListener('DOMContentLoaded', function () {

  // ── Mobile Menu Toggle ──────────────────────────────────────────────
  const mobileMenuBtn = document.getElementById('mobile-menu-btn');
  const mobileMenu = document.getElementById('mobile-menu');

  if (mobileMenuBtn && mobileMenu) {
    mobileMenuBtn.addEventListener('click', function () {
      mobileMenu.classList.toggle('hidden');
    });
  }

  // ── Auto-dismiss flash messages ─────────────────────────────────────
  const flashMessages = document.querySelectorAll('[data-flash]');
  flashMessages.forEach(function (msg) {
    setTimeout(function () {
      msg.style.transition = 'opacity 0.5s ease';
      msg.style.opacity = '0';
      setTimeout(function () { msg.remove(); }, 500);
    }, 5000);
  });

  // ── Modal close on Escape key ───────────────────────────────────────
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      document.querySelectorAll('[id$="-modal"]').forEach(function (modal) {
        modal.classList.add('hidden');
      });
    }
  });

  // ── Confirm delete forms ────────────────────────────────────────────
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      const message = form.dataset.confirm || 'Are you sure?';
      if (!confirm(message)) {
        e.preventDefault();
      }
    });
  });

  // ── Copy profile URL to clipboard ──────────────────────────────────
  const copyUrlBtn = document.getElementById('copy-profile-url');
  if (copyUrlBtn) {
    copyUrlBtn.addEventListener('click', function () {
      const url = copyUrlBtn.dataset.url;
      navigator.clipboard.writeText(url).then(function () {
        const original = copyUrlBtn.textContent;
        copyUrlBtn.textContent = '✓ Copied!';
        setTimeout(function () { copyUrlBtn.textContent = original; }, 2000);
      });
    });
  }

  // ── Slug auto-formatter (lowercase, hyphens only) ──────────────────
  const slugInput = document.querySelector('input[name="username_slug"]');
  if (slugInput) {
    slugInput.addEventListener('input', function () {
      this.value = this.value
        .toLowerCase()
        .replace(/[^a-z0-9-]/g, '-')
        .replace(/-{2,}/g, '-');
    });
  }

  // ── Link order: simple drag-hint (visual only) ─────────────────────
  // Full drag-and-drop reorder can be added later with SortableJS
  const linksList = document.getElementById('links-list');
  if (linksList) {
    linksList.querySelectorAll('[draggable="true"]').forEach(function (item) {
      item.addEventListener('dragstart', function () {
        item.classList.add('opacity-50');
      });
      item.addEventListener('dragend', function () {
        item.classList.remove('opacity-50');
      });
    });
  }

});
