import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../assets/site.js', import.meta.url), 'utf8');
const start = source.indexOf('// Show progress for validated');
const end = source.indexOf('// Keep the image responsive', start);
assert.ok(start >= 0 && end > start);

test('successful form submission shows progress and Back restores the button', () => {
  const handlers = {};
  const attrs = {};
  const button = {
    textContent: 'Submit enquiry', disabled: false, dataset: {},
    setAttribute(name, value) { attrs[name] = value; },
    removeAttribute(name) { delete attrs[name]; },
  };
  const formAttrs = {};
  const form = {
    matches: () => true,
    querySelector: () => button,
    setAttribute(name, value) { formAttrs[name] = value; },
    removeAttribute(name) { delete formAttrs[name]; },
  };
  button.form = form;
  const document = {
    addEventListener(name, fn) { handlers[name] = fn; },
    querySelectorAll: () => [button],
  };
  const window = { addEventListener(name, fn) { handlers[name] = fn; } };
  runInNewContext(source.slice(start, end), { document, window });
  handlers.submit({ target: form, submitter: button, defaultPrevented: false });
  assert.equal(button.textContent, 'Sending…');
  assert.equal(button.disabled, true);
  assert.equal(formAttrs['aria-busy'], 'true');
  handlers.pageshow();
  assert.equal(button.textContent, 'Submit enquiry');
  assert.equal(button.disabled, false);
  assert.equal(formAttrs['aria-busy'], undefined);
});
