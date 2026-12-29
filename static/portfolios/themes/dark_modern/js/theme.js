document.addEventListener('DOMContentLoaded', function() {
  const nav = document.querySelector('.dm-nav');
  const navToggle = document.querySelector('.dm-nav-toggle');
  const navMenu = document.querySelector('.dm-nav-menu');
  const navLinks = document.querySelectorAll('.dm-nav-link');

  if (navToggle && navMenu) {
    navToggle.addEventListener('click', function() {
      const expanded = navToggle.getAttribute('aria-expanded') === 'true';
      navToggle.setAttribute('aria-expanded', !expanded);
      navMenu.classList.toggle('is-open');
      document.body.classList.toggle('dm-nav-open');
    });
  }

  navLinks.forEach(link => {
    link.addEventListener('click', function() {
      navMenu.classList.remove('is-open');
      navToggle.setAttribute('aria-expanded', 'false');
      document.body.classList.remove('dm-nav-open');
    });
  });

  window.addEventListener('scroll', function() {
    if (window.scrollY > 20) {
      nav.classList.add('scrolled');
    } else {
      nav.classList.remove('scrolled');
    }
  });

  const sections = document.querySelectorAll('section[id]');
  const observerOptions = { rootMargin: '-50% 0px -50% 0px', threshold: 0 };
  const observer = new IntersectionObserver(function(entries) {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        const id = entry.target.getAttribute('id');
        navLinks.forEach(link => {
          link.classList.toggle('is-active', link.getAttribute('href') === '#' + id);
        });
      }
    });
  }, observerOptions);
  sections.forEach(section => observer.observe(section));

  document.querySelectorAll('a[href^="#"]').forEach(anchor => {
    anchor.addEventListener('click', function(e) {
      const targetId = this.getAttribute('href');
      if (targetId === '#') return;
      const target = document.querySelector(targetId);
      if (target) {
        e.preventDefault();
        const navHeight = nav ? nav.offsetHeight : 0;
        const targetPosition = target.getBoundingClientRect().top + window.scrollY - navHeight;
        window.scrollTo({ top: targetPosition, behavior: 'smooth' });
      }
    });
  });

  window.handleContactForm = function(event) {
    event.preventDefault();
    const form = event.target;
    const name = form.name.value.trim();
    const email = form.email.value.trim();
    const subject = form.subject.value.trim() || 'Portfolio Inquiry';
    const message = form.message.value.trim();
    if (!name || !email || !message) return;
    const ownerEmail = form.dataset.ownerEmail || '';
    const body = encodeURIComponent(`Name: ${name}\nEmail: ${email}\n\n${message}`);
    const mailtoLink = `mailto:${ownerEmail}?subject=${encodeURIComponent(subject)}&body=${body}`;
    window.location.href = mailtoLink;
  };

  const animateElements = document.querySelectorAll('.dm-section, .dm-project-card, .dm-skill-card, .dm-experience-item, .dm-service-card, .dm-testimonial-card');
  const animateObserver = new IntersectionObserver(function(entries) {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        animateObserver.unobserve(entry.target);
      }
    });
  }, { threshold: 0.1, rootMargin: '0px 0px -50px 0px' });
  animateElements.forEach(el => animateObserver.observe(el));

  const heroScroll = document.querySelector('.dm-hero-scroll');
  if (heroScroll) {
    heroScroll.addEventListener('click', function() {
      const nextSection = document.querySelector('#dm-about') || document.querySelector('#dm-expertise') || document.querySelector('#dm-projects');
      if (nextSection) {
        const navHeight = nav ? nav.offsetHeight : 0;
        const targetPosition = nextSection.getBoundingClientRect().top + window.scrollY - navHeight;
        window.scrollTo({ top: targetPosition, behavior: 'smooth' });
      }
    });
  }
});
