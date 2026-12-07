const menu = document.querySelector('.menu-toggle');
const nav = document.querySelector('#main-nav');
const dock = document.querySelector('.brand-dock');
if (dock) {
  const currentPath = window.location.pathname.replace(/\/$/, '') || '/';
  dock.querySelectorAll('a').forEach(link => {
    const linkPath = new URL(link.href, window.location.href).pathname.replace(/\/$/, '') || '/';
    if (linkPath === currentPath || (currentPath === '/signup' && linkPath === '/login') ||
        (currentPath === '/owner' && linkPath === '/company')) {
      link.setAttribute('aria-current', 'page');
    }
  });
}
function closeMenu() {
  if (!menu || !nav) return;
  menu.setAttribute('aria-expanded', 'false');
  nav.classList.remove('is-open');
}
if (menu && nav) {
  menu.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') === 'true';
    menu.setAttribute('aria-expanded', String(!open));
    nav.classList.toggle('is-open', !open);
  });
  nav.addEventListener('click', event => {
    if (event.target.closest('a')) closeMenu();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
      const focusWasInMenu = nav.contains(document.activeElement);
      closeMenu();
      if (focusWasInMenu) menu.focus();
    }
  });
}
const contactForm = document.querySelector('#enquiry-form');
if (contactForm) {
  const requestedProduct = new URLSearchParams(window.location.search).get('product');
  if (['200 ml', '500 ml', '1 litre'].includes(requestedProduct)) {
    if (!contactForm.elements.message.value) contactForm.elements.message.value = 'I would like to enquire about ' + requestedProduct + ' water. Please provide bulk availability and packaging information.';
  }
}

// Show progress for validated, normal form submissions and restore it on Back.
document.addEventListener('submit', event => {
  const form = event.target;
  if (event.defaultPrevented || !form.matches('form.enquiry-form[method="post"]')) return;
  const button = event.submitter || form.querySelector('button[type="submit"]');
  if (!button || button.disabled) return;
  button.dataset.elarisOriginalText = button.textContent;
  button.setAttribute('aria-live', 'polite');
  button.textContent = 'Sending…';
  button.disabled = true;
  form.setAttribute('aria-busy', 'true');
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form.enquiry-form button[data-elaris-original-text]').forEach(button => {
    button.textContent = button.dataset.elarisOriginalText;
    delete button.dataset.elarisOriginalText;
    button.disabled = false;
    button.removeAttribute('aria-live');
    button.form?.removeAttribute('aria-busy');
  });
});

// Keep the image responsive to the pointer without moving it on touch devices.
if (typeof window.matchMedia === 'function' &&
    window.matchMedia('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)').matches) {
  let frame = 0;
  let currentHero = null;
  let nextX = 0;
  let nextY = 0;

  document.addEventListener('pointermove', event => {
    const hero = event.target.closest && event.target.closest('.cinema-hero');
    if (!hero) return;
    const bounds = hero.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    currentHero = hero;
    const pointerX = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
    const pointerY = Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height));
    nextX = (pointerX - 0.5) * 16;
    nextY = (pointerY - 0.5) * 10;
    if (frame) return;
    frame = window.requestAnimationFrame(() => {
      frame = 0;
      if (!currentHero || !currentHero.isConnected) return;
      currentHero.style.setProperty('--scene-x', nextX.toFixed(1) + 'px');
      currentHero.style.setProperty('--scene-y', nextY.toFixed(1) + 'px');
    });
  }, { passive: true });

  document.addEventListener('pointerout', event => {
    const hero = event.target.closest && event.target.closest('.cinema-hero');
    if (!hero || (event.relatedTarget && event.relatedTarget.nodeType && hero.contains(event.relatedTarget))) return;
    if (currentHero === hero) currentHero = null;
    hero.style.setProperty('--scene-x', '0px');
    hero.style.setProperty('--scene-y', '0px');
  });
}

// ELARIS FAQ assistant.
(() => {
  if (!document.body || document.getElementById('elaris-chat-widget')) return;

  const widget = document.createElement('div');
  widget.id = 'elaris-chat-widget';
  widget.innerHTML = `
    <button id="elaris-chat-launcher" type="button" aria-controls="elaris-chat-box" aria-expanded="false" aria-haspopup="dialog" aria-label="Open ELARIS assistant" title="Ask ELARIS">
      <svg class="elaris-chat-bot-icon" viewBox="0 0 40 40" fill="none" aria-hidden="true" focusable="false"><path d="M20 7v4M16.8 6.5h6.4M9 21v-2a5 5 0 0 1 5-5h12a5 5 0 0 1 5 5v7a5 5 0 0 1-5 5H14a5 5 0 0 1-5-5v-5ZM6 21v5M34 21v5" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="15.7" cy="22" r="1.7" fill="currentColor"/><circle cx="24.3" cy="22" r="1.7" fill="currentColor"/><path d="M16 27h8" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/></svg>
    </button>
    <aside id="elaris-chat-box" role="dialog" aria-labelledby="elaris-chat-title" hidden>
      <div class="elaris-chat-header">
        <div><h2 id="elaris-chat-title">ELARIS Assistant</h2></div>
        <button id="elaris-chat-close" type="button" aria-label="Close FAQ assistant">&times;</button>
      </div>
      <div id="elaris-chat-messages" role="log" aria-live="polite" aria-relevant="additions text"></div>
      <form id="elaris-chat-form">
        <label class="elaris-chat-sr-only" for="elaris-chat-input">Your question for ELARIS</label>
        <input id="elaris-chat-input" type="text" maxlength="500" placeholder="Type a message" autocomplete="off" required>
        <button id="elaris-chat-send" type="submit">Send</button>
      </form>
    </aside>`;
  document.body.appendChild(widget);

  const launcher = widget.querySelector('#elaris-chat-launcher');
  const box = widget.querySelector('#elaris-chat-box');
  const close = widget.querySelector('#elaris-chat-close');
  const messages = widget.querySelector('#elaris-chat-messages');
  const form = widget.querySelector('#elaris-chat-form');
  const input = widget.querySelector('#elaris-chat-input');

  const faqs = [
    {
      id: 'pricing',
      question: 'How can I ask about packaging and pricing?',
      answer: 'For current pricing and availability, share your bottle size, quantity and delivery location with the ELARIS team. You can find the contact details in the website footer.',
      match: /\b(?:price|prices|pricing|rates?|cost|packaging|cases?|availability)\b/,
    },
    {
      id: 'products',
      question: 'What does ELARIS offer?',
      answer: 'ELARIS offers packaged drinking water in 200 ml, 500 ml and 1 litre bottles.',
      match: /\b(?:offer|products?|sizes?|bottles?|drinking water|200 ml|500 ml|1 litre)\b/,
    },
    {
      id: 'business',
      question: 'Can I enquire on behalf of a business?',
      answer: 'Yes. ELARIS welcomes bulk supply and distribution enquiries from businesses. Have your business name, delivery location, quantity and timeline ready when you get in touch.',
      match: /\b(?:business|bulk|dealership|distributorship|distribution|wholesale|retail|hotel|events?)\b/,
    },
    {
      id: 'location',
      question: 'Where is ELARIS located?',
      answer: 'ELARIS is located in Vintoj, near Halol in Panchmahal. The full address is in the website footer.',
      match: /\b(?:where|located|location|address|factory|vintoj|halol)\b/,
    },
  ];

  function scrollToLatest() {
    messages.scrollTop = messages.scrollHeight;
  }

  function addMessage(kind, text) {
    const message = document.createElement('div');
    message.className = 'elaris-chat-message elaris-chat-' + kind;
    message.textContent = text;
    messages.appendChild(message);
    scrollToLatest();
    return message;
  }

  function addOptions(message, options) {
    const actions = document.createElement('div');
    actions.className = 'elaris-chat-options';
    for (const [value, label] of options) {
      const button = document.createElement('button');
      button.className = 'elaris-chat-option';
      button.type = 'button';
      button.dataset.faqTopic = value;
      button.textContent = label;
      actions.appendChild(button);
    }
    message.appendChild(actions);
    scrollToLatest();
    return actions.firstElementChild;
  }

  function showFaqs(text = 'Here are some common questions about ELARIS.') {
    const message = addMessage('bot', text);
    return addOptions(message, faqs.map(({ id, question }) => [id, question]));
  }

  function showAnswer(faq) {
    return addOptions(addMessage('bot', faq.answer), [['menu', 'See all FAQs']]);
  }

  function setOpen(open) {
    box.hidden = !open;
    launcher.setAttribute('aria-expanded', String(open));
    launcher.setAttribute('aria-label', (open ? 'Close' : 'Open') + ' ELARIS assistant');
    if (!open) {
      launcher.focus();
      return;
    }
    if (!messages.childElementCount) {
      addMessage('bot', 'Say hi');
    }
    input.focus();
  }

  launcher.addEventListener('click', () => setOpen(box.hidden));
  close.addEventListener('click', () => setOpen(false));
  if (window.location.hash === '#enquiry-assistant') setOpen(true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !box.hidden) {
      event.preventDefault();
      setOpen(false);
    }
  });

  messages.addEventListener('click', event => {
    const button = event.target.closest('button[data-faq-topic]');
    if (!button || !messages.contains(button)) return;
    if (button.dataset.faqTopic === 'menu') {
      showFaqs().focus();
      return;
    }
    const faq = faqs.find(item => item.id === button.dataset.faqTopic);
    if (faq) {
      addMessage('user', faq.question);
      showAnswer(faq).focus();
    }
  });

  form.addEventListener('submit', event => {
    event.preventDefault();
    const question = input.value.trim();
    if (!question) return;
    addMessage('user', question);
    input.value = '';

    const normalized = question.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    if (/^(?:(?:hi+|hello|hey)(?: there| elaris| team)?|faqs?|help|menu|questions|show (?:faqs?|questions))$/.test(normalized)) {
      showFaqs();
      return;
    }
    const faq = faqs.find(item => item.match.test(normalized));
    if (faq) {
      showAnswer(faq);
    } else {
      showFaqs('I can help with these questions. Pick one to see the answer.');
    }
  });
})();

// Prompt visitors who have not already rated the website.
(() => {
  const popup = document.querySelector('#rating-popup');
  if (!popup) return;
  const state = popup.getAttribute('data-rating-state') || 'guest';
  if (state === 'admin' || state === 'disabled') return;
  const form = popup.querySelector('#rating-popup-form');
  const note = popup.querySelector('.rating-popup-note');
  const preview = document.documentElement.getAttribute('data-preview-router') === 'hash';
  const sessionKey = 'elaris-website-rating-prompt-seen';
  const draftKey = 'elaris-website-rating-draft';
  const savedKey = 'elaris-website-rating-submitted';
  let seen = false;
  let previousFocus = null;
  let promptTimer = null;
  const get = key => { try { return sessionStorage.getItem(key); } catch { return null; } };
  const set = (key, value) => { try { sessionStorage.setItem(key, value); } catch {} };
  const remove = key => { try { sessionStorage.removeItem(key); } catch {} };
  const hasSavedGuestRating = () => { try { return localStorage.getItem(savedKey) === '1'; } catch { return false; } };
  const rememberGuestRating = () => { try { localStorage.setItem(savedKey, '1'); } catch {} };

  function show() {
    if (seen) return;
    seen = true;
    previousFocus = document.activeElement;
    set(sessionKey, '1');
    let draft = null;
    try { draft = JSON.parse(get(draftKey) || 'null'); } catch {}
    if (draft && ['1','2','3','4','5'].includes(draft.rating)) {
      const star = form.querySelector('input[name="rating"][value="' + draft.rating + '"]');
      if (star) star.checked = true;
    }
    popup.hidden = false;
  }

  function dismiss() {
    seen = true;
    set(sessionKey, '1');
    const focusWasInside = popup.contains(document.activeElement);
    popup.hidden = true;
    if (focusWasInside && previousFocus && previousFocus.isConnected && typeof previousFocus.focus === 'function') {
      previousFocus.focus();
    }
  }

  popup.querySelectorAll('[data-rating-close]').forEach(button => button.addEventListener('click', dismiss));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !popup.hidden) dismiss();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const rating = form.querySelector('input[name="rating"]:checked');
    if (!rating || !['1','2','3','4','5'].includes(rating.value)) {
      event.preventDefault();
      return;
    }
    set(draftKey, JSON.stringify({ rating: rating.value }));
    if (preview) {
      event.preventDefault();
      note.textContent = 'Open the running website to save your rating.';
      note.hidden = false;
      return;
    }
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      const response = await fetch('/website-rating/token', { credentials: 'same-origin', cache: 'no-store' });
      const csrf = response.headers.get('X-ELARIS-CSRF');
      if (!response.ok || !csrf) throw new Error('Rating session unavailable');
      form.querySelector('input[name="csrf"]').value = csrf;
      form.submit();
    } catch {
      note.textContent = 'We could not save your rating. Please try again.';
      note.hidden = false;
      submit.disabled = false;
    }
  });

  if (!preview && location.hash === '#rating-thanks' && (state === 'rated-guest' || state === 'rated-user')) {
    remove(draftKey);
    if (state === 'rated-guest') rememberGuestRating();
    popup.querySelector('[data-rating-content]').hidden = true;
    popup.querySelector('[data-rating-thanks]').hidden = false;
    popup.setAttribute('aria-labelledby', 'rating-popup-thanks-title');
    popup.setAttribute('aria-describedby', 'rating-popup-thanks-copy');
    show();
    popup.querySelector('#rating-popup-thanks-title').focus();
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, '', location.pathname + (location.search || ''));
    }
  } else if (state === 'rated-guest' || state === 'rated-user' || (state === 'guest' && hasSavedGuestRating())) {
    return;
  } else if (!preview && location.hash === '#rate-website') {
    show();
  } else {
    const schedulePrompt = () => {
      const onAuthPage = /^\/(?:login|signup|auth)(?:\/|$)/.test(location.pathname)
        || (preview && /(?:^|[?&#])page=(?:login|signup)(?:&|$)/.test(location.hash));
      if (onAuthPage) {
        window.clearTimeout(promptTimer);
        promptTimer = null;
      } else if (!seen && !get(sessionKey) && promptTimer === null) {
        promptTimer = window.setTimeout(() => { promptTimer = null; show(); }, 8000);
      }
    };
    schedulePrompt();
    if (preview) window.addEventListener('hashchange', schedulePrompt);
  }
})();

// Automatic, pausable slideshow; works when the preview changes pages too.
(() => {
  let current = 0;
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let playing = !reduceMotion;
  function render() {
    const root = document.querySelector('.el-range-carousel');
    if (!root) return;
    root.querySelectorAll('.el-range-slide').forEach((slide, index) => {
      const active = index === current;
      slide.classList.toggle('is-active', active);
      slide.setAttribute('aria-hidden', String(!active));
    });
    root.querySelectorAll('.el-range-dots span').forEach((dot, index) => dot.classList.toggle('is-active', index === current));
    const button = root.querySelector('.el-range-pause');
    button.textContent = playing ? 'Pause' : 'Play';
    button.setAttribute('aria-label', (playing ? 'Pause' : 'Play') + ' automatic bottle slideshow');
  }
  document.addEventListener('click', event => {
    if (!event.target.closest('.el-range-pause')) return;
    playing = !playing;
    render();
  });
  window.addEventListener('hashchange', render);
  window.setInterval(() => {
    if (!playing || document.hidden || !document.querySelector('.el-range-carousel')) return;
    current = (current + 1) % 3;
    render();
  }, 3000);
  render();
})();

// Homepage image carousel. Controls are delegated so the standalone preview
// can recreate the homepage when visitors navigate back to it.
(() => {
  let current = 0;
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let playing = !reduceMotion;
  let timer;

  function render() {
    const root = document.querySelector('.hero-media');
    if (!root) return;
    const slides = root.querySelectorAll('.hero-media-slide');
    if (!slides.length) return;
    current %= slides.length;
    slides.forEach((slide, index) => {
      const active = index === current;
      slide.classList.toggle('is-active', active);
      slide.setAttribute('aria-hidden', String(!active));
    });
    const controls = root.querySelector('.hero-media-controls');
    const toggle = root.querySelector('[data-hero-action="toggle"]');
    controls.querySelectorAll('[data-hero-slide]').forEach((dot, index) => {
      dot.setAttribute('aria-current', String(index === current));
    });
    controls.hidden = false;
    toggle.textContent = playing ? 'Pause' : 'Play';
    toggle.setAttribute('aria-label', (playing ? 'Pause' : 'Play') + ' image slideshow');
  }

  function schedule() {
    window.clearInterval(timer);
    if (!playing) return;
    timer = window.setInterval(() => {
      if (document.hidden || !document.querySelector('.hero-media')) return;
      current += 1;
      render();
    }, 5000);
  }

  document.addEventListener('click', event => {
    const button = event.target.closest('[data-hero-slide], [data-hero-action="toggle"]');
    if (!button || !button.closest('.hero-media')) return;
    if (button.hasAttribute('data-hero-slide')) {
      current = Number(button.getAttribute('data-hero-slide'));
      playing = false;
    } else {
      playing = !playing;
    }
    render();
    schedule();
  });
  window.addEventListener('hashchange', render);
  render();
  schedule();
})();
