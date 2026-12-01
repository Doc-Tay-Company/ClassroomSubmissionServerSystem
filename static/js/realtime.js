/* WebSocket messages invalidate; every displayed value still comes from HTTP. */
(function (root) {
  const resources = new Map();
  const port = Number(document.querySelector('meta[name="css-ws-port"]')?.content || 0);
  let socket = null;
  let retry = 1000;
  let reconnectTimer = null;
  let ipv6NoticeReported = false;
  const report = (message) => { console.info(`[realtime] ${message}`); };

  function createResource(name, { interval, fetch, apply }) {
    let timer = null, inFlight = null, dirty = false, generation = 0, failures = 0;
    const schedule = (delay) => {
      clearTimeout(timer);
      timer = setTimeout(() => { timer = null; refresh(); }, delay);
    };
    async function refresh(invalidate = false) {
      if (invalidate) generation++;
      if (inFlight) { if (invalidate) dirty = true; return inFlight; }
      inFlight = (async () => {
        let result, succeeded = false, passes = 0, lastError = null;
        do {
          dirty = false;
          const requestGeneration = generation;
          try {
            result = await fetch();
            if (requestGeneration !== generation) { dirty = true; passes++; continue; }
            await apply(result);
            succeeded = true;
            failures = 0;
          } catch (error) {
            lastError = error;
            failures = Math.min(failures + 1, 5);
            report(`${name} synchronization failed; HTTP reconciliation will retry`);
          }
          passes++;
        } while (dirty && passes < 4);
        if (dirty) { dirty = false; setTimeout(() => refresh(true), 0); }
        schedule(succeeded ? interval : Math.min(1000 * (2 ** failures), 10000));
        if (!succeeded && lastError) throw lastError;
        return result;
      })();
      try { return await inFlight; }
      finally { inFlight = null; }
    }
    const resource = { refresh: () => refresh(false), invalidate: () => refresh(true), stop() { clearTimeout(timer); } };
    resources.set(name, resource);
    schedule(interval);
    return resource;
  }

  function dispatch(message) {
    if (message.type === "monitoring_changed") resources.get("monitoring")?.invalidate();
    else if (message.type === "presence_changed") {
      resources.get("accounts")?.invalidate();
      resources.get("monitoring")?.invalidate();
    }
    else if (["student_exam_changed", "student_deadline_changed", "student_completion_changed"].includes(message.type)) {
      resources.get("student_status")?.invalidate();
    }
  }

  function connect() {
    if (!port || !("WebSocket" in root) || document.visibilityState === "prerender") return;
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    const pageHost = location.hostname.toLowerCase();
    // CSP3 doesn't match IPv6 literal hosts. Rewriting one to localhost would
    // make the cookie cross-site under SameSite=Strict, so retain HTTP polling
    // for literal IPv6 access and use a hostname alias for realtime instead.
    if (pageHost.includes(":")) {
      if (!ipv6NoticeReported) {
        report("WebSocket unavailable for a literal IPv6 page host; HTTP reconciliation remains active");
        ipv6NoticeReported = true;
      }
      return;
    }
    try { socket = new WebSocket(`${scheme}//${pageHost}:${port}/`); }
    catch (_) { socket = null; scheduleReconnect(); return; }
    socket.addEventListener("open", () => {
      retry = 1000;
      report("connected; reconciling authoritative HTTP state");
      for (const resource of resources.values()) resource.invalidate();
    });
    socket.addEventListener("message", (event) => {
      try {
        const message = JSON.parse(event.data);
        if (typeof message.type === "string") dispatch(message);
      } catch (_) { /* Ignore malformed invalidations; periodic HTTP polling remains active. */ }
    });
    socket.addEventListener("close", () => { socket = null; scheduleReconnect(); });
    socket.addEventListener("error", () => { try { socket?.close(); } catch (_) {} });
  }
  function scheduleReconnect() {
    if (reconnectTimer || document.visibilityState === "hidden") return;
    reconnectTimer = setTimeout(() => { reconnectTimer = null; connect(); }, retry + Math.floor(Math.random() * 250));
    retry = Math.min(retry * 2, 30000);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      for (const resource of resources.values()) resource.invalidate();
      if (!socket) { clearTimeout(reconnectTimer); reconnectTimer = null; connect(); }
    }
  });
  root.cssRealtime = { createResource, get connected() { return socket?.readyState === WebSocket.OPEN; } };
  connect();
})(window);
