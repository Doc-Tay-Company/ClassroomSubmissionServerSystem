const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const handlers = new Map();
const nodes = new Map();
const node = (id) => {
  if (!nodes.has(id)) {
    const element = { id, dataset: {}, textContent: '', _innerHTML: '', classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(type, fn) { handlers.set(`${id}:${type}`, fn); }, removeAttribute() {},
      querySelectorAll(selector) { return selector === '[data-monitor-remaining]' ? (this.cells || []) : []; } };
    Object.defineProperty(element, 'innerHTML', {
      get() { return this._innerHTML; },
      set(value) {
        this._innerHTML = String(value);
        this.cells = [...this._innerHTML.matchAll(/<td data-monitor-remaining="([^"]+)">([^<]*)<\/td>/g)]
          .map((match) => ({ dataset: { monitorRemaining: match[1] }, textContent: match[2] }));
      },
    });
    nodes.set(id, element);
  }
  return nodes.get(id);
};

const monitorBody = node('monitor-body');
let mono = 0;
let localWall = 1000;
let timerId = 0;
let tick;
let intervalCalls = 0;
let cleared = [];
let monitorRequests = 0;
let responseIndex = 0;
const serverBase = Date.UTC(2026, 11, 5, 1, 0, 0);
const snapshots = [
  {
    occurred_at: new Date(serverBase).toISOString(), online_count: 1, abnormal_count: 0,
    students: [
      { student_id: 'active', full_name: 'Active', logged_in: true, attempt_state: 'active', remaining_seconds: 60,
        ends_at: new Date(serverBase + 60000).toISOString(), submission_count: 0 },
      { student_id: 'done', full_name: 'Done', attempt_state: 'completed', remaining_seconds: 0, ends_at: new Date(serverBase + 60000).toISOString() },
      { student_id: 'expired', full_name: 'Expired', attempt_state: 'awaiting_completion', remaining_seconds: 0, ends_at: new Date(serverBase - 1000).toISOString() },
      { student_id: 'waiting', full_name: 'Waiting', attempt_state: 'not_started', remaining_seconds: null },
    ],
  },
  {
    occurred_at: new Date(serverBase + 2000).toISOString(), online_count: 1, abnormal_count: 0,
    students: [
      { student_id: 'active', full_name: 'Active', logged_in: true, attempt_state: 'active', remaining_seconds: 120,
        ends_at: new Date(serverBase + 122000).toISOString(), submission_count: 0 },
      { student_id: 'done', full_name: 'Done', attempt_state: 'completed', remaining_seconds: 0, ends_at: new Date(serverBase + 60000).toISOString() },
      { student_id: 'expired', full_name: 'Expired', attempt_state: 'awaiting_completion', remaining_seconds: 0, ends_at: new Date(serverBase - 1000).toISOString() },
      { student_id: 'waiting', full_name: 'Waiting', attempt_state: 'not_started', remaining_seconds: null },
    ],
  },
];

const window = {
  performance: { now: () => mono },
  cssEscape: (value) => String(value), cssToast() {}, confirm() { return false; }, prompt() { return null; },
  addEventListener(type, fn) { handlers.set(`window:${type}`, fn); },
  setInterval(fn, ms) { intervalCalls++; assert.strictEqual(ms, 1000); tick = fn; timerId++; return timerId; },
  clearInterval(id) { cleared.push(id); },
  cssRequest: async (url) => {
    if (url === '/api/admin/monitor') { monitorRequests++; return snapshots[Math.min(responseIndex++, snapshots.length - 1)]; }
    throw new Error(`Unexpected request: ${url}`);
  },
};
let resource;
window.cssRealtime = { createResource(name, options) {
  assert.strictEqual(name, 'monitoring');
  resource = { options, async refresh() { await options.apply(await options.fetch()); } };
  return resource;
} };
const document = {
  getElementById(id) { return id === 'monitor-body' ? monitorBody : null; },
  querySelector() { return null; }, querySelectorAll() { return []; },
  body: { addEventListener(type, fn) { handlers.set(`body:${type}`, fn); } },
};
class FakeDate extends Date { static now() { return localWall; } }

vm.runInNewContext(fs.readFileSync('static/js/admin.js', 'utf8'), {
  window, document, Date: FakeDate, Map, Promise, Number, String, Math, FormData: class {}, URLSearchParams,
});

(async () => {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
  assert.strictEqual(intervalCalls, 1, 'one shared countdown interval is created');
  assert.strictEqual(monitorRequests, 1, 'initial authoritative Monitoring fetch occurs once');
  assert(monitorBody.innerHTML.includes(' data-monitor-remaining="active">1:00'), 'active Student is rendered with an absolute-deadline countdown');
  assert(monitorBody.innerHTML.includes('Đã hoàn thành'), 'completed Student keeps the terminal label');
  assert(monitorBody.innerHTML.includes('>00:00</td>'), 'expired attempt awaiting completion keeps the zero-time label');
  assert(monitorBody.innerHTML.includes('Chưa bắt đầu'), 'not-started Student keeps the lifecycle label');

  mono += 1000;
  tick();
  assert.strictEqual(monitorBody.cells.find((cell) => cell.dataset.monitorRemaining === 'active').textContent, '0:59',
    'countdown advances against monotonic time despite a client wall clock far behind server time');
  assert.strictEqual(monitorRequests, 1, 'local countdown tick does not issue an HTTP request');

  mono += 1000;
  await resource.refresh();
  assert.strictEqual(monitorRequests, 2, 'authoritative polling refresh occurs normally');
  assert.strictEqual(monitorBody.cells.find((cell) => cell.dataset.monitorRemaining === 'active').textContent, '2:00',
    'new server deadline replaces the previous countdown reference');
  mono += 1000;
  tick();
  assert.strictEqual(monitorBody.cells.find((cell) => cell.dataset.monitorRemaining === 'active').textContent, '1:59',
    'new deadline continues from the refreshed server timestamp');
  assert.strictEqual(intervalCalls, 1, 'refresh does not create another interval');
  assert.strictEqual(monitorRequests, 2, 'subsequent timer tick remains local-only');

  handlers.get('window:pagehide')();
  assert.deepStrictEqual(cleared, [timerId], 'Monitoring timer is cleaned up when the page is left');
  console.log('PASS Teacher Monitoring live countdown and clock synchronization');
})().catch((error) => { console.error(error); process.exitCode = 1; });
