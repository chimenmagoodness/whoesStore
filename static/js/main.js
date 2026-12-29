// Whosestore — Main JS

document.addEventListener('DOMContentLoaded', function () {

  document.addEventListener('submit', async function (event) {
    const form = event.target.closest('form[data-bookmark-toggle]');
    if (!form) return;

    event.preventDefault();
    if (form.dataset.busy === 'true') return;
    const submitButton = form.querySelector('button[type="submit"]');
    if (!submitButton) return;

    form.dataset.busy = 'true';
    submitButton.disabled = true;
    let errorMessage = form.querySelector('[data-bookmark-error]');
    if (!errorMessage) {
      errorMessage = document.createElement('span');
      errorMessage.dataset.bookmarkError = 'true';
      errorMessage.className = 'mt-2 block text-xs text-red-700';
      errorMessage.setAttribute('role', 'status');
      form.appendChild(errorMessage);
    }
    errorMessage.classList.add('hidden');
    errorMessage.textContent = '';

    try {
      const response = await fetch(form.action, {
        method: 'POST',
        body: new FormData(form),
        headers: {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        credentials: 'same-origin',
      });
      if (response.redirected) {
        throw new Error('Please sign in again to update saved products.');
      }
      let result;
      try {
        result = await response.json();
      } catch {
        throw new Error('The saved-product status could not be updated. Please try again.');
      }
      if (!response.ok || typeof result.saved !== 'boolean') {
        throw new Error('The saved-product status could not be updated.');
      }

      document.querySelectorAll('form[data-bookmark-toggle][data-product-id="' + result.product_id + '"]').forEach(function (productForm) {
        const button = productForm.querySelector('button[type="submit"]');
        if (!button) return;
        const bookmarkSavedClasses = (button.dataset.bookmarkSavedClasses || '').split(/\s+/).filter(Boolean);
        const bookmarkUnsavedClasses = (button.dataset.bookmarkUnsavedClasses || '').split(/\s+/).filter(Boolean);
        button.classList.remove.apply(button.classList, bookmarkSavedClasses.concat(bookmarkUnsavedClasses));
        button.classList.add.apply(button.classList, result.saved ? bookmarkSavedClasses : bookmarkUnsavedClasses);
        const label = button.querySelector('[data-bookmark-label]');
        const icon = button.querySelector('[data-bookmark-icon], [data-lucide]');
        if (label) {
          label.textContent = result.saved
            ? button.dataset.bookmarkLabelSaved
            : button.dataset.bookmarkLabelUnsaved;
        }
        if (icon) {
          const updatedIcon = document.createElement('i');
          updatedIcon.dataset.lucide = result.saved
            ? button.dataset.bookmarkIconSaved
            : button.dataset.bookmarkIconUnsaved;
          updatedIcon.dataset.bookmarkIcon = 'true';
          updatedIcon.className = icon.className;
          icon.replaceWith(updatedIcon);
        }
        const ariaLabel = result.saved
          ? button.dataset.bookmarkAriaSaved
          : button.dataset.bookmarkAriaUnsaved;
        if (ariaLabel) button.setAttribute('aria-label', ariaLabel);
        button.setAttribute('aria-pressed', String(result.saved));
      });

      if (!result.saved && form.dataset.bookmarkRemoveCard === 'true') {
        const card = form.closest('[data-bookmark-card]');
        const productList = document.querySelector('[data-saved-products-grid]');
        if (card) card.remove();
        if (productList && !productList.querySelector('[data-bookmark-card]')) {
          productList.classList.add('hidden');
          const emptyState = document.querySelector('[data-saved-products-empty]');
          if (emptyState) emptyState.classList.remove('hidden');
        }
      }
      if (typeof lucide !== 'undefined') lucide.createIcons();
    } catch (error) {
      errorMessage.textContent = error instanceof Error
        ? error.message
        : 'The saved-product status could not be updated.';
      errorMessage.classList.remove('hidden');
      console.error('Unable to update saved product.', error);
    } finally {
      form.dataset.busy = 'false';
      submitButton.disabled = false;
    }
  });

  // Keep landing-page section links active while navigating or scrolling.
  const sectionNavLinks = Array.from(document.querySelectorAll('[data-section-nav]'));
  const landingSections = sectionNavLinks
    .map(function (link) { return document.getElementById(link.dataset.sectionNav); })
    .filter(Boolean);

  if (landingSections.length) {
    function setActiveSection(sectionId) {
      sectionNavLinks.forEach(function (link) {
        const isActive = link.dataset.sectionNav === sectionId;
        link.classList.toggle('is-active', isActive);
        if (isActive) {
          link.setAttribute('aria-current', 'location');
        } else {
          link.removeAttribute('aria-current');
        }
      });
    }

    sectionNavLinks.forEach(function (link) {
      link.addEventListener('click', function () {
        setActiveSection(link.dataset.sectionNav);
      });
    });

    const sectionFromHash = window.location.hash.slice(1);
    if (landingSections.some(function (section) { return section.id === sectionFromHash; })) {
      setActiveSection(sectionFromHash);
    }

    if ('IntersectionObserver' in window) {
      const sectionObserver = new IntersectionObserver(function (entries) {
        const visibleSections = entries
          .filter(function (entry) { return entry.isIntersecting; })
          .sort(function (a, b) { return a.boundingClientRect.top - b.boundingClientRect.top; });
        if (visibleSections.length) setActiveSection(visibleSections[0].target.id);
      }, {
        rootMargin: '-96px 0px -65% 0px',
        threshold: 0,
      });
      landingSections.forEach(function (section) { sectionObserver.observe(section); });
    }
  }

  // ── Overlay Nav Drawer (Slide-Over & Backdrop) ─────────────────────
  const mobileMenuBtn = document.getElementById('mobile-menu-btn');
  const navDrawer = document.getElementById('nav-drawer');
  const navDrawerBackdrop = document.getElementById('nav-drawer-backdrop');
  const navDrawerClose = document.getElementById('nav-drawer-close');

  function openNavDrawer() {
    if (!navDrawer || !navDrawerBackdrop) return;
    navDrawerBackdrop.classList.remove('pointer-events-none', 'opacity-0');
    navDrawerBackdrop.classList.add('opacity-100');
    navDrawer.classList.remove('translate-x-full');
    navDrawer.classList.add('translate-x-0');
    document.body.classList.add('overflow-hidden');
    if (typeof lucide !== 'undefined') {
      lucide.createIcons();
    }
  }

  function closeNavDrawer() {
    if (!navDrawer || !navDrawerBackdrop) return;
    navDrawerBackdrop.classList.remove('opacity-100');
    navDrawerBackdrop.classList.add('opacity-0', 'pointer-events-none');
    navDrawer.classList.remove('translate-x-0');
    navDrawer.classList.add('translate-x-full');
    document.body.classList.remove('overflow-hidden');
  }

  if (mobileMenuBtn) {
    mobileMenuBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      openNavDrawer();
    });
  }

  if (navDrawerClose) {
    navDrawerClose.addEventListener('click', closeNavDrawer);
  }

  if (navDrawerBackdrop) {
    navDrawerBackdrop.addEventListener('click', closeNavDrawer);
  }

  // Close drawer when any navigational link inside is clicked
  if (navDrawer) {
    navDrawer.querySelectorAll('a').forEach(function (link) {
      link.addEventListener('click', function () {
        closeNavDrawer();
      });
    });
  }

  // Responsive account sidebars used on buyer and settings pages.
  document.querySelectorAll('[data-sidebar-toggle]').forEach(function (toggle) {
    const sidebarId = toggle.dataset.sidebarToggle;
    const sidebar = document.getElementById(sidebarId);
    const backdrop = document.querySelector('[data-sidebar-backdrop="' + sidebarId + '"]');
    if (!sidebar || !backdrop) return;

    function closeSidebar() {
      sidebar.classList.add('-translate-x-full');
      backdrop.classList.add('opacity-0', 'pointer-events-none');
      toggle.setAttribute('aria-expanded', 'false');
      document.body.classList.remove('overflow-hidden');
    }

    function openSidebar() {
      sidebar.classList.remove('-translate-x-full');
      backdrop.classList.remove('opacity-0', 'pointer-events-none');
      toggle.setAttribute('aria-expanded', 'true');
      document.body.classList.add('overflow-hidden');
      if (typeof lucide !== 'undefined') lucide.createIcons();
    }

    toggle.addEventListener('click', function () {
      if (toggle.getAttribute('aria-expanded') === 'true') closeSidebar(); else openSidebar();
    });
    backdrop.addEventListener('click', closeSidebar);
    sidebar.querySelectorAll('a').forEach(function (link) { link.addEventListener('click', closeSidebar); });
    sidebar.querySelectorAll('[data-sidebar-close="' + sidebarId + '"]').forEach(function (button) {
      button.addEventListener('click', closeSidebar);
    });
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') closeSidebar(); });
    window.addEventListener('resize', function () { if (window.innerWidth >= 1024) closeSidebar(); });
  });

  const settingsSectionLinks = Array.from(document.querySelectorAll('[data-settings-section-link]'));
  const settingsSections = settingsSectionLinks
    .map(function (link) { return document.getElementById(link.dataset.settingsSectionLink); })
    .filter(Boolean);
  if (settingsSections.length) {
    function setActiveSettingsSection(sectionId) {
      settingsSectionLinks.forEach(function (link) {
        const active = link.dataset.settingsSectionLink === sectionId;
        link.classList.toggle('bg-yellow-100', active);
        link.classList.toggle('text-yellow-950', active);
        link.classList.toggle('text-gray-700', !active);
        if (active) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      });
    }
    const initialSection = window.location.hash.slice(1);
    setActiveSettingsSection(settingsSections.some(function (section) { return section.id === initialSection; }) ? initialSection : settingsSections[0].id);
    if ('IntersectionObserver' in window) {
      const settingsObserver = new IntersectionObserver(function (entries) {
        const visible = entries.filter(function (entry) { return entry.isIntersecting; })
          .sort(function (a, b) { return a.boundingClientRect.top - b.boundingClientRect.top; });
        if (visible.length) setActiveSettingsSection(visible[0].target.id);
      }, {rootMargin: '-120px 0px -65% 0px', threshold: 0});
      settingsSections.forEach(function (section) { settingsObserver.observe(section); });
    }
  }

  // ── Auto-dismiss flash messages ─────────────────────────────────────
  document.querySelectorAll('img').forEach(function (image) {
    image.loading = image.loading || 'lazy';
    image.addEventListener('error', function () {
      if (image.dataset.fallbackApplied) return;
      image.dataset.fallbackApplied = 'true';
      const looksLikeAvatar = image.classList.contains('rounded-full') || image.className.indexOf('avatar') !== -1;
      image.src = looksLikeAvatar ? '/static/images/avatar-placeholder.svg' : '/static/images/product-placeholder.svg';
    });
  });

  document.querySelectorAll('[data-password-toggle]').forEach(function (toggle) {
    toggle.addEventListener('click', function () {
      const input = document.getElementById(toggle.dataset.passwordToggle);
      if (!input) return;
      input.type = input.type === 'password' ? 'text' : 'password';
      toggle.textContent = input.type === 'password' ? 'Show' : 'Hide';
      toggle.setAttribute('aria-label', input.type === 'password' ? 'Show password' : 'Hide password');
    });
  });

  const flashMessages = document.querySelectorAll('[data-flash]');
  flashMessages.forEach(function (msg) {
    setTimeout(function () {
      msg.style.transition = 'opacity 0.5s ease';
      msg.style.opacity = '0';
      setTimeout(function () { msg.remove(); }, 500);
    }, 5000);
  });

  const messageBox = document.getElementById('messages-container');
  const buyerMessageForm = document.getElementById('buyer-message-form');
  const chatForms = Array.from(document.querySelectorAll('form[data-chat-async]'));
  if (buyerMessageForm) chatForms.push(buyerMessageForm);

  function getChatStatus(form) {
    let status = form.querySelector('[data-chat-send-error]');
    if (!status) {
      status = document.createElement('p');
      status.dataset.chatSendError = 'true';
      status.className = 'mt-2 hidden text-xs font-semibold text-red-700';
      status.setAttribute('role', 'alert');
      form.insertAdjacentElement('afterend', status);
    }
    return status;
  }

  async function refreshChatMessages() {
    const response = await fetch(messageBox.dataset.refreshUrl, {
      headers: {'X-Requested-With': 'XMLHttpRequest'},
      credentials: 'same-origin',
    });
    if (!response.ok || response.redirected) {
      throw new Error('Your message was sent, but the chat could not be refreshed.');
    }
    const html = await response.text();
    const parsed = new DOMParser().parseFromString(html, 'text/html');
    const updated = parsed.getElementById('messages-container');
    if (!updated) throw new Error('The chat response was missing its message list.');
    messageBox.innerHTML = updated.innerHTML;
    if (typeof lucide !== 'undefined') lucide.createIcons();
  }

  if (messageBox && messageBox.dataset.refreshUrl) {
    chatForms.forEach(function (form) {
      form.addEventListener('submit', async function (event) {
        event.preventDefault();
        if (form.dataset.busy === 'true') return;

        const submitter = event.submitter;
        const asksAI = (form === buyerMessageForm && form.dataset.autoReply === 'true')
          || (submitter && submitter.value === 'ask_store_ai')
          || (submitter && submitter.name === 'ask_ai');
        const status = getChatStatus(form);
        const submitButtons = Array.from(form.querySelectorAll('button[type="submit"]'));
        const originalDisabledStates = submitButtons.map(function (button) { return button.disabled; });
        form.dataset.busy = 'true';
        submitButtons.forEach(function (button) { button.disabled = true; });
        status.classList.add('hidden');
        status.textContent = '';

        const aiIndicator = document.getElementById('ai-typing-indicator');
        if (asksAI && aiIndicator) {
          aiIndicator.classList.remove('hidden');
          aiIndicator.classList.add('flex');
          messageBox.scrollTop = messageBox.scrollHeight;
        }

        try {
          const formData = new FormData(form);
          if (submitter && submitter.name) formData.append(submitter.name, submitter.value);
          const response = await fetch(form.action, {
            method: 'POST',
            body: formData,
            headers: {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
            credentials: 'same-origin',
          });
          let result;
          try {
            result = await response.json();
          } catch {
            throw new Error('The chat response was invalid. Please try again.');
          }
          if (!response.ok) throw new Error(result.error || 'Your message could not be sent.');

          if (aiIndicator) {
            aiIndicator.classList.add('hidden');
            aiIndicator.classList.remove('flex');
          }
          await refreshChatMessages();
          form.reset();

          if (result.answer) {
            let privateAnswer = form.parentElement.querySelector('[data-chat-private-answer]');
            if (!privateAnswer) {
              privateAnswer = document.createElement('p');
              privateAnswer.dataset.chatPrivateAnswer = 'true';
              privateAnswer.className = 'mt-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950';
              privateAnswer.setAttribute('role', 'status');
              form.insertAdjacentElement('afterend', privateAnswer);
            }
            privateAnswer.textContent = 'Private AI answer: ' + result.answer;
          }
        } catch (error) {
          status.textContent = error instanceof Error ? error.message : 'The chat request failed. Please try again.';
          status.classList.remove('hidden');
        } finally {
          const activeIndicator = document.getElementById('ai-typing-indicator');
          if (activeIndicator) {
            activeIndicator.classList.add('hidden');
            activeIndicator.classList.remove('flex');
          }
          form.dataset.busy = 'false';
          submitButtons.forEach(function (button, index) {
            button.disabled = originalDisabledStates[index];
          });
          messageBox.scrollTop = messageBox.scrollHeight;
        }
      });
    });
  }

  if (messageBox && messageBox.dataset.refreshUrl) {
    window.setInterval(async function () {
      if (chatForms.some(function (form) { return form.dataset.busy === 'true'; })) return;
      try {
        const response = await fetch(messageBox.dataset.refreshUrl, {headers: {'X-Requested-With': 'XMLHttpRequest'}});
        const html = await response.text();
        const parsed = new DOMParser().parseFromString(html, 'text/html');
        const updated = parsed.getElementById('messages-container');
        if (updated && updated.innerHTML !== messageBox.innerHTML) {
          const wasAtBottom = messageBox.scrollHeight - messageBox.scrollTop - messageBox.clientHeight < 48;
          messageBox.innerHTML = updated.innerHTML;
          if (wasAtBottom) messageBox.scrollTop = messageBox.scrollHeight;
          if (typeof lucide !== 'undefined') lucide.createIcons();
        }
      } catch (error) { /* Keep current messages when polling fails. */ }
    }, 4000);
  }

  // ── Escape key closes drawer and all open modals ─────────────────────
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      closeNavDrawer();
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

// Global helper for landing page & product carousels
function scrollCarousel(carouselId, direction) {
  var carousel = document.getElementById(carouselId);
  if (!carousel) return;
  var scrollAmount = carousel.clientWidth * 0.75 * direction;
  carousel.scrollBy({ left: scrollAmount, behavior: 'smooth' });
}

// Close any open <details> dropdown when one of its links is clicked.
document.addEventListener('click', function (event) {
  var link = event.target.closest && event.target.closest('a');
  if (!link) return;
  var details = link.closest('details');
  if (details) details.removeAttribute('open');
});
