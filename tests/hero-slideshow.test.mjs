import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../assets/site.js', import.meta.url), 'utf8');
const marker = '// Homepage image carousel.';
assert.ok(source.includes(marker), 'The homepage carousel was not found');
const carouselCode = source.slice(source.indexOf(marker));

function makeCarousel(reducedMotion = false) {
  const slides = Array.from({ length: 4 }, () => ({
    active: false,
    attrs: {},
    classList: { toggle(_name, value) { this.owner.active = value; } },
    setAttribute(name, value) { this.attrs[name] = value; },
  }));
  for (const slide of slides) slide.classList.owner = slide;
  const dots = slides.map(() => ({
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = value; },
  }));
  const controls = { hidden: true, querySelectorAll: () => dots };
  const toggle = { textContent: '', attrs: {}, setAttribute(name, value) { this.attrs[name] = value; } };
  const root = { querySelectorAll: () => slides, querySelector(selector) {
    return selector === '.hero-media-controls' ? controls : toggle;
  } };
  const handlers = {};
  const timers = new Map();
  let nextTimer = 0;
  const document = { hidden: false, querySelector: () => root, addEventListener(name, callback) { handlers[name] = callback; } };
  const window = {
    matchMedia: () => ({ matches: reducedMotion }),
    addEventListener() {},
    setInterval(callback, delay) { timers.set(++nextTimer, { callback, delay }); return nextTimer; },
    clearInterval(id) { timers.delete(id); },
  };
  runInNewContext(carouselCode, { document, window });
  return {
    slides, dots, controls, toggle, timers,
    tick() { for (const timer of [...timers.values()]) timer.callback(); },
    click(index = null) {
      const button = {
        hasAttribute: name => name === 'data-hero-slide' && index !== null,
        getAttribute: () => String(index),
        closest: () => root,
      };
      handlers.click({ target: { closest: () => button } });
    },
  };
}

test('homepage slideshow advances and selecting a dot holds that photo', () => {
  const gallery = makeCarousel();
  assert.equal(gallery.controls.hidden, false);
  assert.equal(gallery.slides.findIndex(slide => slide.active), 0);
  assert.equal([...gallery.timers.values()][0].delay, 5000);
  assert.equal(gallery.dots[0].attrs['aria-current'], 'true');
  gallery.tick();
  assert.equal(gallery.slides.findIndex(slide => slide.active), 1);
  assert.equal(gallery.slides[1].attrs['aria-hidden'], 'false');
  assert.equal(gallery.dots[1].attrs['aria-current'], 'true');
  gallery.click(3);
  assert.equal(gallery.slides.findIndex(slide => slide.active), 3);
  assert.deepEqual(gallery.dots.map(dot => dot.attrs['aria-current']), ['false', 'false', 'false', 'true']);
  assert.equal(gallery.toggle.textContent, 'Play');
  gallery.tick();
  assert.equal(gallery.slides.findIndex(slide => slide.active), 3);
  gallery.click();
  gallery.tick();
  assert.equal(gallery.slides.findIndex(slide => slide.active), 0);
  assert.equal(gallery.dots[0].attrs['aria-current'], 'true');
});

test('homepage slideshow starts paused for reduced motion', () => {
  const gallery = makeCarousel(true);
  assert.equal(gallery.toggle.textContent, 'Play');
  assert.equal(gallery.timers.size, 0);
  gallery.click(1);
  assert.equal(gallery.slides.findIndex(slide => slide.active), 1);
});
