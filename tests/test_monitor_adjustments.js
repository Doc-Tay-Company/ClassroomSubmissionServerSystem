const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const handlers = new Map();
const nodes = new Map();
const node = (id) => {
  if (!nodes.has(id)) {
    const value = { id, dataset: {}, textContent: '', innerHTML: '', value: '', disabled: false, hidden: false, open: false,
      classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(type, callback) { handlers.set(`${id}:${type}`, callback); },
      querySelectorAll() { return []; }, replaceChildren(...children) { this.children = children; }, removeAttribute() {},
      showModal() { this.open = true; }, close() { this.open = false; }, focus() { this.focused = true; } };
    nodes.set(id, value);
  }
  return nodes.get(id);
};
const dialog = node('bulk-time-adjust-modal');
const directionControls = [
  { value: 'increase', checked: true, addEventListener(type, cb) { handlers.set(`direction-increase:${type}`, cb); } },
  { value: 'decrease', checked: false, addEventListener(type, cb) { handlers.set(`direction-decrease:${type}`, cb); } },
];
const direction = { get value() { return directionControls.find((item) => item.checked).value; }, forEach(callback) { directionControls.forEach(callback); } };
const minutes = { value: '5', addEventListener(type, cb) { handlers.set(`minutes:${type}`, cb); }, focus() { this.focused = true; } };
const form = node('bulk-time-adjust-form');
form.elements = { direction, minutes };
const closeButtons = [];
dialog.querySelectorAll = () => closeButtons;
let monitorFetches = 0;
const posts = [];
let holdRequest = false;
let resolveRequest;
let response = { applied_count: 2, unchanged_count: 1, skipped_count: 1, requested_minutes: 10, applied: [{ applied_minutes: 8 }], skipped: [{ student_id: 'private-id', reason: 'expired' }] };
let failRequest = false;
let promptValue = '15';
let promptDefault;
const toasts = [];
class FakeFormData { constructor() { this.values = new Map(); } set(key, value) { this.values.set(key, String(value)); } }
const window = {
  performance: { now: () => 0 }, cssEscape: String, cssToast: (...args) => toasts.push(args), confirm: () => false, prompt: (_message, value) => { promptDefault = value; return promptValue; }, addEventListener() {}, setInterval() { return 1; }, clearInterval() {},
  cssRequest: async (url, options = {}) => {
    if (url === '/api/admin/monitor') { monitorFetches++; return { occurred_at: new Date().toISOString(), students: [], online_count: 0 }; }
    if (url === '/api/admin/monitor/adjust-time') {
      posts.push(options.body.values.get('minutes'));
      if (failRequest) throw new Error('Kh\u00f4ng th\u1ec3 \u0111i\u1ec1u ch\u1ec9nh th\u1eddi gian.');
      if (holdRequest) return new Promise((resolve) => { resolveRequest = () => resolve(response); });
      return response;
    }
    if (url.startsWith('/api/admin/students/')) return { changed: true, applied_minutes: 12 };
    throw new Error(`Unexpected request ${url}`);
  },
};
window.cssRealtime = { createResource(name, options) { assert.strictEqual(name, 'monitoring'); return { async refresh() { return options.apply(await options.fetch()); } }; } };
const ids = new Set(['monitor-body', 'bulk-time-adjust-modal', 'bulk-time-adjust-open', 'bulk-time-adjust-form', 'bulk-time-adjust-submit', 'bulk-time-adjust-feedback', 'bulk-time-adjust-error']);
const document = {
  getElementById(id) { return ids.has(id) ? node(id) : null; }, querySelector() { return null; }, querySelectorAll() { return []; }, createElement(tag) { return { tag, textContent: '' }; },
  body: { addEventListener(type, callback) { handlers.set(`body:${type}`, callback); } },
};
vm.runInNewContext(fs.readFileSync('static/js/admin.js', 'utf8'), { window, document, Date, Map, Promise, Number, String, Math, URLSearchParams, FormData: FakeFormData });
const tick = () => new Promise((resolve) => setImmediate(resolve));
(async () => {
  await tick(); await tick();
  const open = handlers.get('bulk-time-adjust-open:click');
  const submit = handlers.get('bulk-time-adjust-form:submit');
  open();
  assert(dialog.open, 'opening control opens modal');
  assert.strictEqual(node('bulk-time-adjust-feedback').textContent, '', 'opening clears prior feedback');
  assert.strictEqual(node('bulk-time-adjust-submit').textContent, 'T\u0103ng 5 ph\u00fat', 'default primary label reflects default minutes');
  minutes.value = '12'; handlers.get('minutes:input')();
  assert.strictEqual(node('bulk-time-adjust-submit').textContent, 'T\u0103ng 12 ph\u00fat', 'primary label follows the input');
  directionControls[0].checked = false; directionControls[1].checked = true; handlers.get('direction-decrease:change')();
  assert.strictEqual(node('bulk-time-adjust-submit').textContent, 'Gi\u1ea3m 12 ph\u00fat', 'primary label follows direction');
  minutes.value = '0'; await submit({ preventDefault() {} });
  assert(dialog.open, 'invalid value does not make a request or close the modal');
  assert.strictEqual(node('bulk-time-adjust-error').textContent, 'Nh\u1eadp s\u1ed1 ph\u00fat nguy\u00ean t\u1eeb 1 \u0111\u1ebfn 1440.');
  minutes.value = '10'; directionControls[1].checked = false; directionControls[0].checked = true;
  holdRequest = true;
  const first = submit({ preventDefault() {} });
  assert(node('bulk-time-adjust-submit').disabled, 'pending request disables duplicate submission');
  let cancelPrevented = false; handlers.get('bulk-time-adjust-modal:cancel')({ preventDefault() { cancelPrevented = true; } });
  assert(cancelPrevented, 'Escape cannot dismiss the dialog while a request is pending');
  await submit({ preventDefault() {} });
  assert.strictEqual(posts.length, 1, 'duplicate submit is ignored');
  resolveRequest(); holdRequest = false; await first;
  assert(!dialog.open, 'success closes modal');
  assert.strictEqual(node('bulk-time-adjust-feedback').textContent, '\u0110\u00e3 điều chỉnh thời gian cho 2 sinh viên đủ điều kiện. 1 bị giới hạn bởi giờ kết thúc · bỏ qua 1 · không đổi 1.');
  assert(!node('bulk-time-adjust-feedback').textContent.includes('private-id'), 'feedback excludes Student IDs');
  assert(!node('bulk-time-adjust-feedback').textContent.includes('expired'), 'feedback excludes per-attempt reasons');
  assert.strictEqual(monitorFetches, 2, 'success refreshes authoritative Monitoring data');
  open(); assert.strictEqual(node('bulk-time-adjust-feedback').textContent, '', 'stale result clears on reopen');
  response = { applied_count: 0, unchanged_count: 0, skipped_count: 4, requested_minutes: 10, applied: [], skipped: [] };
  await submit({ preventDefault() {} });
  assert.strictEqual(node('bulk-time-adjust-feedback').textContent, 'Kh\u00f4ng c\u00f3 sinh vi\u00ean \u0111\u1ee7 \u0111i\u1ec1u ki\u1ec7n \u0111\u1ec3 \u0111i\u1ec1u ch\u1ec9nh th\u1eddi gian.');
  assert.strictEqual(node('bulk-time-adjust-feedback').dataset.tone, 'error', 'zero-applied feedback uses error styling');
  open(); failRequest = true; minutes.value = '7';
  await submit({ preventDefault() {} });
  assert(dialog.open, 'failed request leaves modal available');
  assert.strictEqual(minutes.value, '7', 'failure preserves entered minutes');
  assert.strictEqual(node('bulk-time-adjust-error').textContent, 'Kh\u00f4ng th\u1ec3 \u0111i\u1ec1u ch\u1ec9nh th\u1eddi gian.');
  assert.strictEqual(posts.length, 3, 'only explicit submissions issue requests; no retry is automatic');
  failRequest = false; directionControls[0].checked = false; directionControls[1].checked = true; minutes.value = '4';
  response = { applied_count: 1, unchanged_count: 0, skipped_count: 0, requested_minutes: -4, applied: [{ applied_minutes: -4 }], skipped: [] };
  await submit({ preventDefault() {} });
  assert.strictEqual(posts[3], '-4', 'decrease sends a negative adjustment');
  const clickTarget = { closest(selector) { return selector === '[data-adjust]' ? { dataset: { adjust: 'S1' } } : null; } };
  promptValue = '15';
  await handlers.get('monitor-body:click')({ target: clickTarget });
  assert.strictEqual(promptDefault, '5', 'individual adjustment remains available and defaults to five minutes');
  assert(toasts.some((entry) => String(entry[0]).includes('+12')), 'individual adjustment reports the actual applied amount');
  assert.strictEqual(monitorFetches, 5, 'bulk and individual operations refresh authoritative Monitoring data');
  const template = fs.readFileSync('templates/admin.html', 'utf8');
  assert(template.includes('name="direction" value="increase"') && template.includes('name="direction" value="decrease"'), 'both segmented options are present');
  assert(template.includes('id="bulk-time-adjust-feedback"') && template.includes('aria-live="polite"'), 'success feedback is accessible');
  assert(!template.includes('bulk-time-adjust-skipped-details'), 'no per-attempt details exist in the dialog');
  console.log('PASS Teacher Monitoring bulk time adjustment UI refinement');
})().catch((error) => { console.error(error); process.exitCode = 1; });
