import test from "node:test";
import assert from "node:assert/strict";
import worker from "../worker.mjs";

const RELAY_URL = "https://kodeks-api-fr0d.onrender.com/webhook/relay";
const makeEnv = (overrides = {}) => {
  const sent = [];
  return { GITHUB_WEBHOOK_SECRET: "gh-secret-test", KODEKS_RELAY_SECRET: "relay-secret-test", RELAY_URL, EVENTS: { sent, async send(m) { sent.push(m); } }, ...overrides };
};
const jsonRes = (body, status = 200, headers = { "Content-Type": "application/json" }) =>
  new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers });
const cleanErr = (err, ...bad) => { assert.ok(err instanceof Error); for (const s of bad) assert.equal(err.message.includes(s), false); return true; };

test("exact routing, 405 Allow GET, 404 non-exact paths, and preserved /healthz", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url) => { calls.push(url); return jsonRes({ status: "ok" }); });
  const env = makeEnv();
  for (const path of ["/backend/healthz", "/backend/review-healthz"]) {
    for (const method of ["POST", "HEAD", "PUT", "DELETE"]) {
      const r = await worker.fetch(new Request(`https://w.example${path}`, { method }), env);
      assert.deepEqual([r.status, r.headers.get("Allow"), r.headers.get("Cache-Control"), await r.text()], [405, "GET", "no-store", '{"status":"method_not_allowed"}']);
    }
  }
  for (const p of ["/backend/healthz/", "/backend/healthz/x", "/backend/review-healthz/", "/review-healthz", "/backend", "/admin", "/toString"]) {
    assert.equal((await worker.fetch(new Request(`https://w.example${p}`), env)).status, 404);
  }
  const healthz = await worker.fetch(new Request("https://w.example/healthz"), env);
  assert.deepEqual([healthz.status, healthz.headers.get("Cache-Control"), await healthz.text()], [200, "no-store", '{"status":"ok"}']);
  assert.equal(calls.length, 0);
});

test("invalid fetch env fails closed with 503 on routes and throws sanitized error in scheduled", async (t) => {
  let fetched = 0;
  t.mock.method(globalThis, "fetch", async () => { fetched += 1; return jsonRes({ status: "ok" }); });
  const badConfigs = [
    {}, makeEnv({ GITHUB_WEBHOOK_SECRET: "  " }), makeEnv({ KODEKS_RELAY_SECRET: "" }),
    makeEnv({ GITHUB_WEBHOOK_SECRET: "same", KODEKS_RELAY_SECRET: " same " }), makeEnv({ EVENTS: {} }),
    makeEnv({ RELAY_URL: "http://kodeks-api-fr0d.onrender.com/webhook/relay" }),
    makeEnv({ RELAY_URL: "https://user:pass@kodeks-api-fr0d.onrender.com/webhook/relay" }),
    makeEnv({ RELAY_URL: "not-a-url" }),
  ];
  for (const env of badConfigs) {
    for (const path of ["/backend/healthz", "/backend/review-healthz"]) {
      const r = await worker.fetch(new Request(`https://w.example${path}`), env);
      assert.deepEqual([r.status, r.headers.get("Cache-Control")], [503, "no-store"]);
    }
    await assert.rejects(() => worker.scheduled({}, env), (e) => cleanErr(e, "user:pass", "onrender.com", "same"));
  }
  assert.equal(fetched, 0);
});

test("success derives HTTPS origin, isolates caller metadata, and returns exact compact JSON", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    calls.push({ url, init });
    return new Response('{\n "status" : "ok" , "extra" : "secret-internal" \n}', { status: 200, headers: { "Content-Type": "Application/JSON; charset=utf-8", "Set-Cookie": "s=1" } });
  });
  const env = makeEnv({ RELAY_URL: "https://kodeks-api-fr0d.onrender.com:8443/v1/relay?t=sec#frag" });
  for (const path of ["/backend/healthz", "/backend/review-healthz"]) {
    const r = await worker.fetch(new Request(`https://w.example${path}?q=leak`, {
      headers: { Authorization: "Bearer secret", Cookie: "a=b", Accept: "text/html", "X-Hub-Signature-256": "sha256=1" },
    }), env);
    assert.deepEqual([r.status, r.headers.get("Content-Type"), r.headers.get("Cache-Control"), r.headers.get("Set-Cookie"), await r.text()], [200, "application/json", "no-store", null, '{"status":"ok"}']);
  }
  assert.deepEqual(calls.map((c) => c.url), ["https://kodeks-api-fr0d.onrender.com:8443/healthz", "https://kodeks-api-fr0d.onrender.com:8443/review-healthz"]);
  for (const { init } of calls) {
    assert.deepEqual([init.method, init.cache, init.redirect, init.body, init.headers], ["GET", "no-store", "manual", undefined, { Accept: "application/json" }]);
    assert.ok(init.signal instanceof AbortSignal);
  }
  assert.equal(env.EVENTS.sent.length, 0);
});

test("real degraded queue returns 503 degraded without leaking origin fields", async (t) => {
  t.mock.method(globalThis, "fetch", async () => jsonRes({ status: "degraded", reason: "backlog" }, 503));
  const r = await worker.fetch(new Request("https://w.example/backend/review-healthz"), makeEnv());
  assert.deepEqual([r.status, r.headers.get("Cache-Control"), await r.text()], [503, "no-store", '{"status":"degraded"}']);
});

test("redirects, HTML, bad headers/JSON, non-200, and network errors return 502 unavailable", async (t) => {
  let impl, redirectCancelled = false;
  t.mock.method(globalThis, "fetch", (...args) => impl(...args));
  const env = makeEnv();
  const cases = [
    async () => ({ status: 302, headers: new Headers(), body: { cancel() { redirectCancelled = true; } } }),
    async () => new Response(null, { status: 307, headers: { Location: "https://evil.example" } }),
    async () => ({ status: 200, redirected: true, headers: new Headers({ "Content-Type": "application/json" }), json: async () => ({ status: "ok" }) }),
    async () => ({ status: 200, type: "opaqueredirect", headers: new Headers({ "Content-Type": "application/json" }), json: async () => ({ status: "ok" }) }),
    async () => ({ status: 200, headers: new Headers(), json: async () => ({ status: "ok" }) }),
    async () => jsonRes("<html>wake</html>", 200, { "Content-Type": "text/html; charset=utf-8" }),
    async () => jsonRes('{"status":"ok"}', 200, { "Content-Type": "text/plain" }),
    async () => jsonRes("<html>bad</html>", 200, { "Content-Type": "application/json" }),
    async () => jsonRes({ status: "degraded" }, 200),
    async () => jsonRes("<html>503</html>", 503, { "Content-Type": "text/html" }),
    async () => jsonRes({ status: "ok" }, 503),
    async () => jsonRes({ status: "error" }, 500),
    async () => { throw new TypeError(`failed ${RELAY_URL}`); },
  ];
  for (const fn of cases) {
    impl = fn;
    const r = await worker.fetch(new Request("https://w.example/backend/healthz"), env);
    assert.deepEqual([r.status, r.headers.get("Cache-Control"), await r.text()], [502, "no-store", '{"status":"unavailable"}']);
  }
  assert.equal(redirectCancelled, true);
});

test("70s timeout covers fetch and response body, returning 504 and clearing timers", async (t) => {
  const env = makeEnv(), timers = [], cleared = [];
  let mode = "noop", fireManual, impl, bodyCancelled = false;
  t.mock.method(globalThis, "fetch", (...args) => impl(...args));
  t.mock.method(globalThis, "setTimeout", (fn, ms) => {
    const h = { ms, cleared: false };
    timers.push(h);
    const fire = () => { if (!h.cleared) fn(); };
    if (mode === "microtask") queueMicrotask(fire);
    else if (mode === "manual") fireManual = fire;
    return h;
  });
  t.mock.method(globalThis, "clearTimeout", (h) => { if (h && typeof h === "object") { h.cleared = true; cleared.push(h); } });

  impl = async () => jsonRes({ status: "ok" });
  assert.equal((await worker.fetch(new Request("https://w.example/backend/healthz"), env)).status, 200);

  mode = "microtask";
  impl = (_u, init) => new Promise((_, reject) => init.signal.addEventListener("abort", () => reject(init.signal.reason), { once: true }));
  const r1 = await worker.fetch(new Request("https://w.example/backend/healthz"), env);
  assert.deepEqual([r1.status, r1.headers.get("Cache-Control"), await r1.text()], [504, "no-store", '{"status":"timeout"}']);

  mode = "manual";
  impl = async () => ({ status: 200, headers: new Headers({ "Content-Type": "application/json" }), body: { cancel() { bodyCancelled = true; } }, json() { queueMicrotask(fireManual); return new Promise(() => {}); } });
  const r2 = await worker.fetch(new Request("https://w.example/backend/review-healthz"), env);
  assert.deepEqual([r2.status, r2.headers.get("Cache-Control"), await r2.text(), bodyCancelled], [504, "no-store", '{"status":"timeout"}', true]);
  assert.deepEqual(cleared, timers);
  assert.ok(timers.every((h) => h.ms === 70_000 && h.cleared));
});

test("scheduled checks /healthz then /review-healthz, silent on ok, throws sanitized errors", async (t) => {
  const env = makeEnv(), logs = [];
  for (const m of ["log", "info", "warn", "error"]) t.mock.method(console, m, (...a) => logs.push([m, ...a]));
  let calls = [], impl;
  t.mock.method(globalThis, "fetch", (url, init) => { calls.push(url); return impl(url, init); });

  impl = async () => jsonRes({ status: "ok" });
  await worker.scheduled({ scheduledTime: 1_700_000_000_000, cron: "" }, env);
  assert.deepEqual(calls, ["https://kodeks-api-fr0d.onrender.com/healthz", "https://kodeks-api-fr0d.onrender.com/review-healthz"]);
  assert.equal(logs.length, 0);

  calls = [];
  impl = async () => { throw new Error(`leak ${RELAY_URL} ${env.KODEKS_RELAY_SECRET}`); };
  await assert.rejects(() => worker.scheduled({}, env), (e) => cleanErr(e, "onrender.com", env.KODEKS_RELAY_SECRET));
  assert.deepEqual(calls, ["https://kodeks-api-fr0d.onrender.com/healthz"]);

  calls = [];
  impl = async (url) => url.endsWith("/healthz") ? jsonRes({ status: "ok" }) : jsonRes({ status: "degraded", reason: "store_unavailable" }, 503);
  await assert.rejects(() => worker.scheduled({}, env), (e) => cleanErr(e, "store_unavailable", "onrender.com"));
  assert.deepEqual(calls, ["https://kodeks-api-fr0d.onrender.com/healthz", "https://kodeks-api-fr0d.onrender.com/review-healthz"]);
  assert.equal(env.EVENTS.sent.length, 0);
});
