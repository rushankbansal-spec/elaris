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
    if (event.key === 'Escape') closeMenu();
  });
}
const contactForm = document.querySelector('#enquiry-form');
if (contactForm) {
  const requestedProduct = new URLSearchParams(window.location.search).get('product');
  if (['200 ml', '500 ml', '1 litre'].includes(requestedProduct)) {
    contactForm.elements.message.value = 'I would like to enquire about ' + requestedProduct + ' packaged drinking water. Please provide bulk availability and packaging information.';
  }
  contactForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!contactForm.reportValidity()) return;
    const values = new FormData(contactForm);
    const subject = 'ELARIS — Business enquiry';
    const body = [
      'Name: ' + values.get('name'),
      'Email: ' + values.get('email'),
      'Business: ' + (values.get('company') || 'Not provided'),
      '',
      'Requirements:',
      values.get('message')
    ].join('\n');
    document.querySelector('#form-note').textContent = 'Opening your email app. Please review and send your enquiry there.';
    window.location.href = 'mailto:elarisfoodsandbeverages@gmail.com?subject=' + encodeURIComponent(subject) + '&body=' + encodeURIComponent(body);
  });
}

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

// ELARIS enquiry assistant; only the visitor can choose to open WhatsApp.
(() => {
  if (!document.body || document.getElementById('elaris-chat-widget')) return;

  // Update this number if the official WhatsApp number changes.
  const ELARIS_WHATSAPP = '916353472789';
  const widget = document.createElement('div');
  widget.id = 'elaris-chat-widget';
  widget.innerHTML = `
    <button id="elaris-chat-launcher" type="button" aria-controls="elaris-chat-box" aria-expanded="false" aria-haspopup="dialog">
      <span class="elaris-chat-dot" aria-hidden="true"></span> ELARIS Enquiry
    </button>
    <aside id="elaris-chat-box" role="dialog" aria-labelledby="elaris-chat-title" hidden>
      <div class="elaris-chat-header">
        <div><h2 id="elaris-chat-title">ELARIS Assistant</h2><p>Gujarat &middot; Business &amp; Bulk Desk</p></div>
        <button id="elaris-chat-close" type="button" aria-label="Close enquiry assistant">&times;</button>
      </div>
      <div id="elaris-chat-messages" role="log" aria-live="polite" aria-relevant="additions text"></div>
      <form id="elaris-chat-form" hidden>
        <label class="elaris-chat-sr-only" for="elaris-chat-input">Your enquiry details</label>
        <input id="elaris-chat-input" type="text" maxlength="240" placeholder="City and approx. quantity" required>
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
  const preview = document.documentElement.getAttribute('data-preview-router') === 'hash';
  const enquiryTopics = {
    dealership: 'Dealership / Distributorship',
    bulk: 'Bulk Order',
    hospitality: 'Hotel / Restaurant Partnership',
    corporate: 'Corporate Requirements',
    general: 'General Product Enquiry',
    prices: 'Price List & Sample Request',
  };
  const pageTopics = [
    ['water', 'Our water'], ['contact', 'Prices & availability'],
    ['business', 'Business enquiries'], ['company', 'About ELARIS'],
    ['owner', 'Meet the managing director'], ['faq', 'FAQs'], ['contact', 'Contact us'],
  ];
  let selectedTopic = '';
  let initialized = false;

  function scrollToLatest() {
    messages.scrollTop = messages.scrollHeight;
  }

  function addMessage(kind, text) {
    const bubble = document.createElement('div');
    bubble.className = 'elaris-chat-message elaris-chat-' + kind;
    bubble.textContent = text;
    messages.appendChild(bubble);
    scrollToLatest();
    return bubble;
  }

  function addChoices(bubble, choices) {
    const wrapper = document.createElement('div');
    wrapper.className = 'elaris-chat-options';
    choices.forEach(([value, label]) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'elaris-chat-option';
      button.dataset.topic = value;
      button.textContent = label;
      wrapper.appendChild(button);
    });
    bubble.appendChild(wrapper);
    scrollToLatest();
  }

  function showMainMenu() {
    form.hidden = true;
    selectedTopic = '';
    const bubble = addMessage('bot', 'Welcome to ELARIS Foods & Beverages LLP. How can we assist you today?');
    addChoices(bubble, [
      ['dealership', 'Dealership'], ['bulk', 'Bulk Order'],
      ['hospitality', 'Hotel / Restaurant'], ['corporate', 'Corporate'],
      ['general', 'Product enquiry'], ['sizes', 'Sizes & Quality'],
      ['browse', 'Browse website'],
    ]);
  }

  function setOpen(open) {
    box.hidden = !open;
    launcher.setAttribute('aria-expanded', String(open));
    if (open) {
      if (!initialized) { initialized = true; showMainMenu(); }
      close.focus();
    } else {
      launcher.focus();
    }
  }

  launcher.addEventListener('click', () => setOpen(box.hidden));
  close.addEventListener('click', () => setOpen(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !box.hidden) { event.preventDefault(); setOpen(false); }
  });

  messages.addEventListener('click', event => {
    const pageLink = event.target.closest('a[data-elaris-page]');
    if (pageLink) { setOpen(false); return; }
    const button = event.target.closest('button[data-topic]');
    if (!button || !messages.contains(button)) return;
    const topic = button.dataset.topic;
    const label = button.textContent;
    const wrapper = button.closest('.elaris-chat-options');
    if (wrapper) wrapper.remove();
    form.hidden = true;
    addMessage('user', label);

    if (topic === 'restart') { showMainMenu(); return; }
    if (topic === 'sizes') {
      const bubble = addMessage('bot', 'ELARIS packaged drinking water is featured in 200 ml, 500 ml and 1 L sizes. Please ask our team about current product information, quality details and availability. Would you like pricing or to enquire about a sample?');
      addChoices(bubble, [['prices', 'Request Price List'], ['dealership', 'Apply for Dealership'], ['restart', 'Main menu']]);
      return;
    }
    if (topic === 'browse') {
      const bubble = addMessage('bot', 'Explore ELARIS:');
      const links = document.createElement('div');
      links.className = 'elaris-chat-options';
      pageTopics.forEach(([page, labelText]) => {
        const link = document.createElement('a');
        link.className = 'elaris-chat-option';
        link.setAttribute('data-elaris-page', page);
        link.href = page === 'faq' ? (preview ? '#page=home' : '/#faq') : (preview ? '#page=' + page : '/' + page); if (page === 'faq' && preview) link.setAttribute('data-faq-jump', 'true');
        link.textContent = labelText;
        links.appendChild(link);
      });
      bubble.appendChild(links);
      addChoices(bubble, [['restart', 'Main menu']]);
      return;
    }
    if (!enquiryTopics[topic]) { showMainMenu(); return; }
    selectedTopic = enquiryTopics[topic];
    const prompts = { dealership: 'Enter your business name, city, areas served and distribution requirements:', bulk: 'Enter your city, bottle size and estimated quantity:', hospitality: 'Enter your venue or business name, city and expected requirements:', corporate: 'Enter your organisation, city and expected requirements:', general: 'Enter your city and product question:', prices: 'Enter your city and the product or quantity you are interested in:' };
    addMessage('bot', prompts[topic] || 'Enter your city and requirements:');
    input.placeholder = 'Enter your details';
    form.hidden = false;
    input.focus();
    scrollToLatest();
  });

  form.addEventListener('submit', event => {
    event.preventDefault();
    const details = input.value.trim();
    if (!details || !selectedTopic) return;
    addMessage('user', details);
    input.value = '';
    form.hidden = true;
    const text = 'Hello ELARIS Team,\n*Enquiry Type:* ' + selectedTopic + '\n*Enquiry details:* ' + details + '\nPlease share details.';
    const bubble = addMessage('bot', 'Your enquiry is ready for +91 63534 72789. Continue to WhatsApp to review and send it.');
    const encodedMessage = encodeURIComponent(text);
    const mobile = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent) || !!(navigator.userAgentData && navigator.userAgentData.mobile);
    const appLink = 'https://wa.me/' + ELARIS_WHATSAPP + '?text=' + encodedMessage;
    const webLink = 'https://web.whatsapp.com/send?phone=' + ELARIS_WHATSAPP + '&text=' + encodedMessage;
    const link = document.createElement('a');
    link.className = 'elaris-chat-wa';
    link.href = mobile ? appLink : webLink;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = mobile ? 'Open WhatsApp chat' : 'Open WhatsApp Web chat';
    bubble.appendChild(link);
    if (!mobile) {
      bubble.appendChild(document.createElement('br'));
      const app = document.createElement('a');
      app.className = 'elaris-chat-wa';
      app.href = appLink;
      app.target = '_blank';
      app.rel = 'noopener noreferrer';
      app.textContent = 'Open WhatsApp app instead';
      bubble.appendChild(app);
    }
    addChoices(bubble, [['restart', 'Start another enquiry']]);
    scrollToLatest();
  });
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
  }, 5000);
  render();
})();
