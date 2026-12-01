const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const sockets = [];
class FakeWebSocket {
  static OPEN = 1;
  constructor(url) { this.url = url; this.readyState = 0; this.listeners = {}; sockets.push(this); }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  emit(name, event = {}) { for (const callback of this.listeners[name] || []) callback(event); }
  close() { this.readyState = 3; this.emit("close"); }
}
let timerId = 0;
const document = {
  visibilityState: "visible",
  querySelector: () => ({ content: "8765" }),
  addEventListener() {},
};
const window = { WebSocket: FakeWebSocket, cssRequest: async () => ({}), setTimeout: () => ({ unref() {} }), clearTimeout() {} };
const context = { window, document, WebSocket: FakeWebSocket, location: { protocol: "http:", hostname: "classroom" },
  setTimeout: () => ({ unref() {} }), clearTimeout() {}, console, Math, JSON, CustomEvent: class {},
  Promise, setImmediate, setTimeoutFn: () => ++timerId };
vm.runInNewContext(fs.readFileSync("static/js/realtime.js", "utf8"), context);
const adminSource = fs.readFileSync("static/js/admin.js", "utf8");

async function main() {
  assert.match(adminSource, /createResource\("accounts",\s*\{\s*interval:\s*15000,\s*fetch:\s*\(\) => window\.cssRequest\("\/api\/admin\/accounts"\)/,
    "Accounts uses realtime invalidations plus periodic authorized HTTP reconciliation");
  assert.match(adminSource, /row\.logged_in \? "Online" : "Offline"/,
    "Accounts renders the server-authoritative presence field");
  let calls = 0;
  let resolveFirst;
  const applied = [];
  const resource = window.cssRealtime.createResource("student_status", {
    interval: 5000,
    fetch: () => { calls++; return new Promise((resolve) => { if (calls === 1) resolveFirst = resolve; else resolve({ version: 2 }); }); },
    apply: (value) => applied.push(value.version),
  });
  const inFlight = resource.refresh();
  const pending = resource.invalidate();
  resolveFirst({ version: 1 });
  await Promise.all([inFlight, pending]);
  assert.strictEqual(calls, 2, "notification during an in-flight request triggers a follow-up sync");
  assert.deepStrictEqual(applied, [2], "stale pre-notification response is discarded");

  const socket = sockets[0];
  assert.strictEqual(socket.url, "ws://classroom:8765/", "LAN hostnames use the current page host");
  socket.readyState = FakeWebSocket.OPEN;
  socket.emit("open");
  socket.emit("message", { data: JSON.stringify({ type: "student_deadline_changed" }) });
  assert.strictEqual(window.cssRealtime.connected, true);
  resource.stop();

  let accountCalls = 0;
  const accountStates = [];
  const accounts = window.cssRealtime.createResource("accounts", {
    interval: 15000,
    fetch: async () => { accountCalls++; return { students: [{ student_id: "S1", logged_in: true }] }; },
    apply: (data) => accountStates.push(data.students[0].logged_in),
  });
  await accounts.refresh();
  socket.emit("message", { data: JSON.stringify({ type: "presence_changed" }) });
  await new Promise((resolve) => setImmediate(resolve));
  assert.strictEqual(accountCalls, 2, "Teacher presence invalidation refetches Accounts through HTTP");
  assert.deepStrictEqual(accountStates, [true, true], "authoritative Online status is applied after refresh");
  accounts.stop();

  // A separate page loaded through IPv6 loopback must use a CSP-compatible
  // hostname while preserving the original browser Origin for the handshake.
  const ipv6Sockets = [];
  const ipv6Messages = [];
  class IPv6WebSocket extends FakeWebSocket {
    constructor(url) { super(url); ipv6Sockets.push(this); }
  }
  const ipv6Window = { WebSocket: IPv6WebSocket, cssRequest: async () => ({}), setTimeout: () => ({ unref() {} }), clearTimeout() {} };
  const ipv6Context = { window: ipv6Window, document: { ...document, addEventListener() {} }, WebSocket: IPv6WebSocket,
    location: { protocol: "https:", hostname: "[::1]" }, setTimeout: () => ({ unref() {} }), clearTimeout() {},
    console: { info: (message) => ipv6Messages.push(message) }, Math, JSON, Promise, CustomEvent: class {} };
  vm.runInNewContext(fs.readFileSync("static/js/realtime.js", "utf8"), ipv6Context);
  assert.strictEqual(ipv6Sockets.length, 0, "literal IPv6 access avoids invalid CSP and cross-site cookie rewriting");
  assert(ipv6Messages.some((message) => message.includes("HTTP reconciliation remains active")), "IPv6 fallback is diagnosable");

  for (const file of ["templates/admin.html", "templates/student.html"]) {
    assert.doesNotMatch(fs.readFileSync(file, "utf8"), /\sstyle=/i, `${file} contains no CSP-blocked style attributes`);
  }
  for (const file of ["static/js/admin.js", "static/js/exams.js", "static/js/student-practice.js"]) {
    assert.doesNotMatch(fs.readFileSync(file, "utf8"), /\.style\s*\./, `${file} contains no CSP-blocked style property writes`);
  }
  console.log("Realtime adaptive synchronization tests passed");
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
