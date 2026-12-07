import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../assets/site.js', import.meta.url), 'utf8');
const start = source.indexOf('// Prompt visitors who have not already rated');
const end = source.indexOf('// Automatic, pausable slideshow', start);
assert.ok(start >= 0 && end > start);
const code = source.slice(start, end);

function popupHarness({ hash = '', preview = false, state = 'guest', saved = false } = {}) {
  const events = {};
  const windowEvents = {};
  const timers = new Map();
  let timerId = 0;
  const store = new Map();
  const persistent = new Map(saved ? [['elaris-website-rating-submitted', '1']] : []);
  const location = { hash, pathname: '/' };
  const document = {
    activeElement: null,
    documentElement: { getAttribute: () => preview ? 'hash' : null },
    addEventListener(name, callback) { events[name] = callback; },
    querySelector: () => popup,
  };
  const origin = { isConnected: true, focus() { document.activeElement = this; } };
  const title = { focus() { document.activeElement = this; } };
  const close = { addEventListener(name, callback) { this[name] = callback; } };
  const form = { addEventListener(name, callback) { this[name] = callback; }, querySelector() { return null; } };
  const content = { hidden: false };
  const thanks = { hidden: true };
  const note = { hidden: true };
  const popup = {
    hidden: true,
    attrs: {},
    getAttribute(name) { return name === 'data-rating-state' ? state : this.attrs[name]; },
    setAttribute(name, value) { this.attrs[name] = value; },
    contains(element) { return element === close || element === title; },
    querySelector(selector) {
      return ({
        '#rating-popup-form': form,
        '.rating-popup-note': note,
        '[data-rating-content]': content,
        '[data-rating-thanks]': thanks,
        '#rating-popup-thanks-title': title,
      })[selector];
    },
    querySelectorAll() { return [close]; },
  };
  document.activeElement = origin;
  const window = {
    setTimeout(callback) { timers.set(++timerId, callback); return timerId; },
    clearTimeout(id) { timers.delete(id); },
    addEventListener(name, callback) { windowEvents[name] = callback; },
  };
  const sessionStorage = {
    getItem: key => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: key => store.delete(key),
  };
  const localStorage = {
    getItem: key => persistent.get(key) ?? null,
    setItem: (key, value) => persistent.set(key, value),
  };
  runInNewContext(code, { document, window, location, sessionStorage, localStorage });
  return { popup, close, origin, title, content, thanks, document, location, timers, windowEvents, persistent };
}

test('rating popup restores focus when closed', () => {
  const h = popupHarness();
  assert.equal(h.timers.size, 1);
  [...h.timers.values()][0]();
  assert.equal(h.popup.hidden, false);
  h.document.activeElement = h.close;
  h.close.click();
  assert.equal(h.popup.hidden, true);
  assert.equal(h.document.activeElement, h.origin);
});

test('rating confirmation announces its visible heading and message', () => {
  const h = popupHarness({ hash: '#rating-thanks', state: 'rated-user' });
  assert.equal(h.popup.hidden, false);
  assert.equal(h.content.hidden, true);
  assert.equal(h.thanks.hidden, false);
  assert.equal(h.popup.attrs['aria-labelledby'], 'rating-popup-thanks-title');
  assert.equal(h.popup.attrs['aria-describedby'], 'rating-popup-thanks-copy');
  assert.equal(h.document.activeElement, h.title);
});

test('an admin or a visitor who already rated is not prompted', () => {
  for (const state of ['admin', 'rated-user', 'rated-guest']) {
    const h = popupHarness({ state });
    assert.equal(h.timers.size, 0);
    assert.equal(h.popup.hidden, true);
  }
  const guest = popupHarness({ saved: true });
  assert.equal(guest.timers.size, 0);
  const differentUser = popupHarness({ state: 'user', saved: true });
  assert.equal(differentUser.timers.size, 1);
});

test('a saved anonymous rating is remembered only after server confirmation', () => {
  const confirmed = popupHarness({ hash: '#rating-thanks', state: 'rated-guest' });
  assert.equal(confirmed.persistent.get('elaris-website-rating-submitted'), '1');
  assert.equal(confirmed.popup.hidden, false);
  const unconfirmed = popupHarness({ hash: '#rating-thanks', state: 'guest' });
  assert.equal(unconfirmed.persistent.size, 0);
  assert.equal(unconfirmed.popup.hidden, true);
});

test('preview schedules the rating prompt after leaving sign-in', () => {
  const h = popupHarness({ hash: '#page=login', preview: true });
  assert.equal(h.timers.size, 0);
  h.location.hash = '#page=water';
  h.windowEvents.hashchange();
  assert.equal(h.timers.size, 1);
  [...h.timers.values()][0]();
  assert.equal(h.popup.hidden, false);
});
