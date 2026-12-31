import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import worker from "../worker.mjs";

const GH_SECRET = "github-webhook-secret-test";
const RELAY_SECRET = "kodeks-relay-secret-test";
const RELAY_URL = "https://kodeks-api-fr0d.onrender.com/webhook/relay";
const DELIVERY_ID = "550e8400-e29b-41d4-a716-446655440000";
const SHA40 = "a".repeat(40);
const SHA64 = "b".repeat(64);

function signHex(secret, raw) {
  return `sha256=${crypto.createHmac("sha256", secret).update(raw).digest("hex")}`;
}

function makeEnv(overrides = {}) {
  const sent = [];
  return {
    GITHUB_WEBHOOK_SECRET: GH_SECRET,
    KODEKS_RELAY_SECRET: RELAY_SECRET,
    RELAY_URL,
    EVENTS: {
      sent,
      async send(msg) {
        sent.push(msg);
      },
    },
    ...overrides,
  };
}

function makeWebhookRequest({
  body,
  event = "ping",
  delivery = DELIVERY_ID,
  secret = GH_SECRET,
  signature,
  extraHeaders = {},
} = {}) {
  const rawBytes = typeof body === "string" ? Buffer.from(body, "utf8") : body;
  const headers = new Headers(extraHeaders);
  if (event !== null) headers.set("X-GitHub-Event", event);
  if (delivery !== null) headers.set("X-GitHub-Delivery", delivery);
  if (signature !== null) {
    headers.set("X-Hub-Signature-256", signature ?? signHex(secret, rawBytes));
  }
  return new Request("https://kodeks-webhook.example/webhook", {
    method: "POST",
    headers,
    body: rawBytes,
  });
}

function makeQueueMessage(body, attempts = 1) {
  const acks = [];
  const retries = [];
  return {
    id: crypto.randomUUID(),
    timestamp: new Date(),
    attempts,
    body,
    ack() {
      acks.push(true);
    },
    retry(opts) {
      retries.push(opts);
    },
    acks,
    retries,
  };
}

async function withMockFetch(mockImpl, fn) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = mockImpl;
  try {
    return await fn();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("GET /healthz returns 200 no-store when bindings are configured", async () => {
  const env = makeEnv();
  const res = await worker.fetch(new Request("https://kodeks-webhook.example/healthz"), env);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await res.json(), { status: "ok" });
});

test("missing or invalid bindings fail closed with 503 on /healthz and /webhook", async () => {
  const badConfigs = [
    {},
    makeEnv({ GITHUB_WEBHOOK_SECRET: "" }),
    makeEnv({ GITHUB_WEBHOOK_SECRET: "   " }),
    makeEnv({ KODEKS_RELAY_SECRET: "" }),
    makeEnv({ GITHUB_WEBHOOK_SECRET: "same-secret", KODEKS_RELAY_SECRET: "same-secret" }),
    makeEnv({ GITHUB_WEBHOOK_SECRET: "same-secret", KODEKS_RELAY_SECRET: " same-secret\n" }),
    makeEnv({ EVENTS: null }),
    makeEnv({ EVENTS: {} }),
    makeEnv({ RELAY_URL: "" }),
    makeEnv({ RELAY_URL: "http://kodeks-api-fr0d.onrender.com/webhook/relay" }),
    makeEnv({ RELAY_URL: "https://user:pass@kodeks-api-fr0d.onrender.com/webhook/relay" }),
    makeEnv({ RELAY_URL: "not-a-url" }),
  ];

  for (const env of badConfigs) {
    const healthRes = await worker.fetch(new Request("https://kodeks-webhook.example/healthz"), env);
    assert.equal(healthRes.status, 503);
    assert.equal(healthRes.headers.get("Cache-Control"), "no-store");

    const webhookRes = await worker.fetch(
      makeWebhookRequest({ body: "{}", event: "ping" }),
      env,
    );
    assert.equal(webhookRes.status, 503);
  }
});

test("routing enforces GET /healthz and POST /webhook only", async () => {
  const env = makeEnv();
  const postHealth = await worker.fetch(
    new Request("https://kodeks-webhook.example/healthz", { method: "POST" }),
    env,
  );
  assert.equal(postHealth.status, 405);
  assert.equal(postHealth.headers.get("Allow"), "GET");

  const getWebhook = await worker.fetch(
    new Request("https://kodeks-webhook.example/webhook", { method: "GET" }),
    env,
  );
  assert.equal(getWebhook.status, 405);
  assert.equal(getWebhook.headers.get("Allow"), "POST");

  const notFound = await worker.fetch(new Request("https://kodeks-webhook.example/other"), env);
  assert.equal(notFound.status, 404);
});

test("POST /webhook rejects missing or invalid signatures with 403 before JSON parsing", async () => {
  const env = makeEnv();

  const cases = [
    { signature: null, body: "{}" },
    { signature: `sha1=${"a".repeat(64)}`, body: "{}" },
    { signature: `sha256=${"a".repeat(63)}`, body: "{}" },
    { signature: `sha256=${"z".repeat(64)}`, body: "{}" },
    { secret: "wrong-secret", body: "{}" },
    { signature: signHex(GH_SECRET, '{"a":1}'), body: '{"a":2}' },
    // Invalid JSON with bad signature must still return 403, not 400
    { secret: "wrong-secret", body: "{not-json" },
  ];

  for (const c of cases) {
    const res = await worker.fetch(makeWebhookRequest(c), env);
    assert.equal(res.status, 403);
  }
  assert.equal(env.EVENTS.sent.length, 0);
});

test("POST /webhook rejects missing or invalid signature syntax before reading body while preserving 413 on oversize Content-Length", async () => {
  const env = makeEnv();
  const overLimit = 25 * 1024 * 1024 + 1;

  const makeUnreadStream = () => {
    let pulled = 0;
    const stream = new ReadableStream(
      {
        pull(controller) {
          pulled += 1;
          controller.close();
        },
      },
      { highWaterMark: 0 },
    );
    return { stream, getPulled: () => pulled };
  };

  for (const sigHeader of [null, "", `sha1=${"a".repeat(64)}`, "sha256=bad"]) {
    const { stream, getPulled } = makeUnreadStream();
    const headers = new Headers({ "X-GitHub-Event": "ping" });
    if (sigHeader !== null) headers.set("X-Hub-Signature-256", sigHeader);
    const req = new Request("https://kodeks-webhook.example/webhook", {
      method: "POST",
      headers,
      body: stream,
      duplex: "half",
    });
    const res = await worker.fetch(req, env);
    assert.equal(res.status, 403);
    assert.equal(getPulled(), 0);
    assert.equal(req.bodyUsed, false);
  }

  for (const sigHeader of [null, "sha256=bad"]) {
    const { stream, getPulled } = makeUnreadStream();
    const headers = new Headers({
      "Content-Length": String(overLimit),
      "X-GitHub-Event": "ping",
    });
    if (sigHeader !== null) headers.set("X-Hub-Signature-256", sigHeader);
    const req = new Request("https://kodeks-webhook.example/webhook", {
      method: "POST",
      headers,
      body: stream,
      duplex: "half",
    });
    const res = await worker.fetch(req, env);
    assert.equal(res.status, 413);
    assert.equal(getPulled(), 0);
    assert.equal(req.bodyUsed, false);
  }
});

test("POST /webhook verifies signature on exact original bytes", async () => {
  const env = makeEnv();
  const rawBody =
    '{  "action" : "\\u006fpened" , "installation" : { "id" : 7 } , "repository" : { "full_name" : "org/repo" } , "pull_request" : { "number" : 12 , "head" : { "sha" : "' +
    SHA40 +
    '" } , "base" : { "ref" : "main" } } }';
  const req = makeWebhookRequest({
    body: rawBody,
    event: "pull_request",
    delivery: DELIVERY_ID,
  });
  const res = await worker.fetch(req, env);
  assert.equal(res.status, 202);
  assert.deepEqual(await res.json(), { status: "accepted" });
  assert.equal(env.EVENTS.sent.length, 1);
  assert.equal(env.EVENTS.sent[0].payload.action, "opened");
});

test("POST /webhook caps request body at 25 MiB", async () => {
  const env = makeEnv();
  const overLimit = 25 * 1024 * 1024 + 1;

  const headerReq = new Request("https://kodeks-webhook.example/webhook", {
    method: "POST",
    headers: {
      "Content-Length": String(overLimit),
      "X-Hub-Signature-256": `sha256=${"0".repeat(64)}`,
      "X-GitHub-Event": "ping",
    },
  });
  const headerRes = await worker.fetch(headerReq, env);
  assert.equal(headerRes.status, 413);

  let cancelled = false;
  let chunkIndex = 0;
  const stream = new ReadableStream({
    pull(controller) {
      chunkIndex += 1;
      if (chunkIndex <= 25) {
        controller.enqueue(new Uint8Array(1024 * 1024));
      } else if (chunkIndex === 26) {
        controller.enqueue(new Uint8Array(1));
      } else {
        controller.close();
      }
    },
    cancel() {
      cancelled = true;
    },
  });

  const streamReq = new Request("https://kodeks-webhook.example/webhook", {
    method: "POST",
    headers: {
      "X-Hub-Signature-256": `sha256=${"0".repeat(64)}`,
      "X-GitHub-Event": "ping",
    },
    body: stream,
    duplex: "half",
  });
  const streamRes = await worker.fetch(streamReq, env);
  assert.equal(streamRes.status, 413);
  assert.equal(cancelled, true);
});

test("POST /webhook validates headers, JSON, and delivery GUID on actionable events", async () => {
  const env = makeEnv();

  const missingEvent = await worker.fetch(
    makeWebhookRequest({ body: "{}", event: null }),
    env,
  );
  assert.equal(missingEvent.status, 400);

  const badJson = await worker.fetch(
    makeWebhookRequest({ body: "{not-json", event: "ping" }),
    env,
  );
  assert.equal(badJson.status, 400);

  const arrayJson = await worker.fetch(
    makeWebhookRequest({ body: "[]", event: "ping" }),
    env,
  );
  assert.equal(arrayJson.status, 400);

  const badDeliveries = [null, "", "not-a-guid", "550e8400-e29b-41d4-a716-44665544000"];
  for (const delivery of badDeliveries) {
    const res = await worker.fetch(
      makeWebhookRequest({ body: "{}", event: "ping", delivery }),
      env,
    );
    assert.equal(res.status, 400);
  }
  assert.equal(env.EVENTS.sent.length, 0);
});

test("POST /webhook ignores unrelated events, unsupported PR actions, deleted and non-default pushes", async () => {
  const env = makeEnv();

  const cases = [
    makeWebhookRequest({ event: "issues", delivery: null, body: '{"action":"opened"}' }),
    makeWebhookRequest({ event: "check_run", delivery: null, body: "not-even-json" }),
    makeWebhookRequest({
      event: "pull_request",
      delivery: null,
      body: JSON.stringify({ action: "closed" }),
    }),
    makeWebhookRequest({
      event: "pull_request",
      delivery: null,
      body: JSON.stringify({ action: "reopened" }),
    }),
    makeWebhookRequest({
      event: "push",
      delivery: null,
      body: JSON.stringify({
        ref: "refs/heads/main",
        deleted: true,
        after: "0".repeat(40),
        repository: { full_name: "org/repo", default_branch: "main" },
      }),
    }),
    makeWebhookRequest({
      event: "push",
      delivery: null,
      body: JSON.stringify({
        ref: "refs/heads/feature",
        repository: { full_name: "org/repo", default_branch: "main" },
      }),
    }),
    makeWebhookRequest({
      event: "push",
      delivery: null,
      body: JSON.stringify({
        ref: "refs/tags/v1.0.0",
        repository: { full_name: "org/repo", default_branch: "main" },
      }),
    }),
  ];

  for (const req of cases) {
    const res = await worker.fetch(req, env);
    assert.equal(res.status, 202);
    assert.deepEqual(await res.json(), { status: "ignored" });
  }
  assert.equal(env.EVENTS.sent.length, 0);
});

test("POST /webhook projects ping to empty payload for no-side-effects verification", async () => {
  const env = makeEnv();
  const res = await worker.fetch(
    makeWebhookRequest({
      event: "ping",
      body: JSON.stringify({
        zen: "Design for failure.",
        hook_id: 999,
        repository: { full_name: "org/secret-repo", private: true },
      }),
    }),
    env,
  );
  assert.equal(res.status, 202);
  assert.deepEqual(await res.json(), { status: "accepted" });
  assert.deepEqual(env.EVENTS.sent, [
    { event: "ping", delivery: DELIVERY_ID, payload: {} },
  ]);
});

test("POST /webhook projects pull_request opened/synchronize and drops large private data", async () => {
  let sendResolved = false;
  const sent = [];
  const env = makeEnv({
    EVENTS: {
      sent,
      async send(msg) {
        await new Promise((resolve) => setTimeout(resolve, 10));
        sent.push(msg);
        sendResolved = true;
      },
    },
  });

  const hugeDescription = "x".repeat(220 * 1024);
  const res = await worker.fetch(
    makeWebhookRequest({
      event: "pull_request",
      body: JSON.stringify({
        action: "synchronize",
        installation: { id: 42, account: { login: "secret-acct" } },
        repository: {
          full_name: "my-org/.github",
          private: true,
          owner: { email: "private@example.com" },
        },
        sender: { login: "alice" },
        organization: { login: "my-org" },
        pull_request: {
          number: 108,
          title: "Confidential PR title",
          body: hugeDescription,
          diff_url: "https://github.com/my-org/.github/pull/108.diff",
          head: { sha: SHA64, ref: "feat/private", label: "my-org:feat/private" },
          base: { ref: "main", sha: SHA40 },
        },
      }),
    }),
    env,
  );

  assert.equal(sendResolved, true);
  assert.equal(res.status, 202);
  assert.deepEqual(await res.json(), { status: "accepted" });
  assert.deepEqual(sent, [
    {
      event: "pull_request",
      delivery: DELIVERY_ID,
      payload: {
        action: "synchronize",
        installation: { id: 42 },
        repository: { full_name: "my-org/.github" },
        pull_request: {
          number: 108,
          head: { sha: SHA64 },
          base: { ref: "main" },
        },
      },
    },
  ]);
  assert.equal(JSON.stringify(sent).includes("Confidential"), false);
  assert.equal(JSON.stringify(sent).includes("xxxx"), false);
});

test("POST /webhook projects default branch push and drops commits/pusher metadata", async () => {
  const env = makeEnv();
  const res = await worker.fetch(
    makeWebhookRequest({
      event: "push",
      body: JSON.stringify({
        ref: "refs/heads/trunk",
        before: SHA40,
        after: SHA40,
        deleted: false,
        pusher: { name: "alice", email: "alice@example.com" },
        commits: [{ id: SHA40, message: "secret commit message" }],
        installation: { id: 77, app_id: 1 },
        repository: {
          full_name: "acme/kodeks-api",
          default_branch: "trunk",
          private: true,
        },
      }),
    }),
    env,
  );

  assert.equal(res.status, 202);
  assert.deepEqual(await res.json(), { status: "accepted" });
  assert.deepEqual(env.EVENTS.sent, [
    {
      event: "push",
      delivery: DELIVERY_ID,
      payload: {
        ref: "refs/heads/trunk",
        after: SHA40,
        installation: { id: 77 },
        repository: {
          full_name: "acme/kodeks-api",
          default_branch: "trunk",
        },
      },
    },
  ]);
});

test("POST /webhook canonicalizes uppercase delivery GUIDs to lowercase for ping, PR, and push", async () => {
  const env = makeEnv();
  const upperDelivery = "550E8400-E29B-41D4-A716-446655440CAF";
  const lowerDelivery = "550e8400-e29b-41d4-a716-446655440caf";

  const pingRes = await worker.fetch(
    makeWebhookRequest({ event: "ping", delivery: upperDelivery, body: "{}" }),
    env,
  );
  assert.equal(pingRes.status, 202);

  const prRes = await worker.fetch(
    makeWebhookRequest({
      event: "pull_request",
      delivery: upperDelivery,
      body: JSON.stringify({
        action: "opened",
        installation: { id: 1 },
        repository: { full_name: "org/repo" },
        pull_request: {
          number: 5,
          head: { sha: SHA40 },
          base: { ref: "main" },
        },
      }),
    }),
    env,
  );
  assert.equal(prRes.status, 202);

  const pushRes = await worker.fetch(
    makeWebhookRequest({
      event: "push",
      delivery: upperDelivery,
      body: JSON.stringify({
        ref: "refs/heads/main",
        after: SHA40,
        installation: { id: 2 },
        repository: { full_name: "org/repo", default_branch: "main" },
      }),
    }),
    env,
  );
  assert.equal(pushRes.status, 202);

  assert.equal(env.EVENTS.sent.length, 3);
  assert.deepEqual(
    env.EVENTS.sent.map((m) => [m.event, m.delivery]),
    [
      ["ping", lowerDelivery],
      ["pull_request", lowerDelivery],
      ["push", lowerDelivery],
    ],
  );
});

test("POST /webhook accepts repository names with internal consecutive periods", async () => {
  const env = makeEnv();
  const prRes = await worker.fetch(
    makeWebhookRequest({
      event: "pull_request",
      body: JSON.stringify({
        action: "opened",
        installation: { id: 1 },
        repository: { full_name: "org/foo..bar" },
        pull_request: {
          number: 9,
          head: { sha: SHA40 },
          base: { ref: "main" },
        },
      }),
    }),
    env,
  );
  assert.equal(prRes.status, 202);

  const pushRes = await worker.fetch(
    makeWebhookRequest({
      event: "push",
      body: JSON.stringify({
        ref: "refs/heads/main",
        after: SHA40,
        installation: { id: 1 },
        repository: { full_name: "org/foo..bar", default_branch: "main" },
      }),
    }),
    env,
  );
  assert.equal(pushRes.status, 202);
  assert.equal(env.EVENTS.sent.length, 2);
  assert.equal(env.EVENTS.sent[0].payload.repository.full_name, "org/foo..bar");
  assert.equal(env.EVENTS.sent[1].payload.repository.full_name, "org/foo..bar");
});

test("POST /webhook rejects Unicode whitespace, C1 controls, and isolated surrogates in PR/push refs while retaining multilingual refs", async () => {
  const env = makeEnv();
  const badRefs = [
    "main\u00a0dev",
    "main\u2003dev",
    "main\u2028dev",
    "main\u3000dev",
    "main\ufeffdev",
    "main\u0080dev",
    "main\u0085dev",
    "main\u009fdev",
    "main\ud800dev",
    "main\udc00dev",
    "main\udc00\ud800",
    "main\ud83d\ude80\ud83d",
  ];

  for (const badRef of badRefs) {
    const prRes = await worker.fetch(
      makeWebhookRequest({
        event: "pull_request",
        body: JSON.stringify({
          action: "opened",
          installation: { id: 1 },
          repository: { full_name: "org/repo" },
          pull_request: {
            number: 1,
            head: { sha: SHA40 },
            base: { ref: badRef },
          },
        }),
      }),
      env,
    );
    assert.equal(prRes.status, 400);

    const pushExactRes = await worker.fetch(
      makeWebhookRequest({
        event: "push",
        body: JSON.stringify({
          ref: `refs/heads/${badRef}`,
          after: SHA40,
          installation: { id: 1 },
          repository: { full_name: "org/repo", default_branch: badRef },
        }),
      }),
      env,
    );
    assert.equal(pushExactRes.status, 400);

    const pushDefaultRes = await worker.fetch(
      makeWebhookRequest({
        event: "push",
        body: JSON.stringify({
          ref: "refs/heads/main",
          after: SHA40,
          installation: { id: 1 },
          repository: { full_name: "org/repo", default_branch: badRef },
        }),
      }),
      env,
    );
    assert.equal(pushDefaultRes.status, 400);
  }
  assert.equal(env.EVENTS.sent.length, 0);

  const multilingualRef = "release/日本語-café-ветка-🚀";
  const goodPrRes = await worker.fetch(
    makeWebhookRequest({
      event: "pull_request",
      body: JSON.stringify({
        action: "opened",
        installation: { id: 1 },
        repository: { full_name: "org/repo" },
        pull_request: {
          number: 2,
          head: { sha: SHA40 },
          base: { ref: multilingualRef },
        },
      }),
    }),
    env,
  );
  assert.equal(goodPrRes.status, 202);

  const goodPushRes = await worker.fetch(
    makeWebhookRequest({
      event: "push",
      body: JSON.stringify({
        ref: `refs/heads/${multilingualRef}`,
        after: SHA40,
        installation: { id: 1 },
        repository: { full_name: "org/repo", default_branch: multilingualRef },
      }),
    }),
    env,
  );
  assert.equal(goodPushRes.status, 202);

  assert.equal(env.EVENTS.sent.length, 2);
  assert.equal(env.EVENTS.sent[0].payload.pull_request.base.ref, multilingualRef);
  assert.equal(env.EVENTS.sent[1].payload.ref, `refs/heads/${multilingualRef}`);
  assert.equal(env.EVENTS.sent[1].payload.repository.default_branch, multilingualRef);
});

test("POST /webhook rejects invalid PR and push metadata shapes with 400", async () => {
  const env = makeEnv();
  const validPr = () => ({
    action: "opened",
    installation: { id: 1 },
    repository: { full_name: "org/repo" },
    pull_request: {
      number: 2,
      head: { sha: SHA40 },
      base: { ref: "main" },
    },
  });

  const mutations = [
    (p) => { p.installation.id = 0; },
    (p) => { p.installation.id = -5; },
    (p) => { p.installation.id = 1.5; },
    (p) => { p.installation.id = "1"; },
    (p) => { p.installation.id = Number.MAX_SAFE_INTEGER + 1; },
    (p) => { p.pull_request.number = 0; },
    (p) => { p.pull_request.head.sha = "a".repeat(39); },
    (p) => { p.pull_request.head.sha = "a".repeat(41); },
    (p) => { p.pull_request.head.sha = "g".repeat(40); },
    (p) => { p.repository.full_name = "noslash"; },
    (p) => { p.repository.full_name = "a/b/c"; },
    (p) => { p.repository.full_name = "./repo"; },
    (p) => { p.repository.full_name = "../repo"; },
    (p) => { p.repository.full_name = "org/."; },
    (p) => { p.repository.full_name = "org/.."; },
    (p) => { p.repository.full_name = ".org/repo"; },
    (p) => { p.repository.full_name = "org/"; },
    (p) => { p.repository.full_name = "/repo"; },
    (p) => { p.repository.full_name = "org/bad name"; },
    (p) => { p.pull_request.base.ref = ""; },
    (p) => { p.pull_request.base.ref = "a".repeat(300); },
    (p) => { p.pull_request.base.ref = "main..dev"; },
    (p) => { p.pull_request.base.ref = "bad ref"; },
    (p) => { p.pull_request.base.ref = "@"; },
  ];

  for (const mutate of mutations) {
    const payload = validPr();
    mutate(payload);
    const res = await worker.fetch(
      makeWebhookRequest({ event: "pull_request", body: JSON.stringify(payload) }),
      env,
    );
    assert.equal(res.status, 400);
  }

  const badPush = {
    ref: "refs/heads/main",
    after: "bad-sha",
    installation: { id: 1 },
    repository: { full_name: "org/repo", default_branch: "main" },
  };
  const badPushRes = await worker.fetch(
    makeWebhookRequest({ event: "push", body: JSON.stringify(badPush) }),
    env,
  );
  assert.equal(badPushRes.status, 400);
  assert.equal(env.EVENTS.sent.length, 0);
});

test("POST /webhook returns 503 when EVENTS.send rejects", async () => {
  const env = makeEnv({
    EVENTS: {
      async send() {
        await Promise.resolve();
        throw new Error("queue outage");
      },
    },
  });
  const res = await worker.fetch(
    makeWebhookRequest({ event: "ping", body: "{}" }),
    env,
  );
  assert.equal(res.status, 503);
});

test("queue signs exact UTF-8 envelope with fresh sent_at and acks 202 accepted", async () => {
  const env = { KODEKS_RELAY_SECRET: RELAY_SECRET, RELAY_URL };
  const calls = [];
  const origDateNow = Date.now;
  let nowCall = 0;

  try {
    Date.now = () => {
      nowCall += 1;
      return nowCall === 1 ? 1_700_000_000_500 : 1_700_000_042_900;
    };

    await withMockFetch(async (url, init) => {
      calls.push({ url, init });
      if (calls.length === 1) {
        return new Response(JSON.stringify({ status: "unavailable" }), { status: 503 });
      }
      return new Response(JSON.stringify({ status: "accepted" }), {
        status: 202,
        headers: { "Content-Type": "application/json" },
      });
    }, async () => {
      const eventBody = {
        event: "pull_request",
        delivery: DELIVERY_ID,
        payload: {
          action: "opened",
          installation: { id: 1 },
          repository: { full_name: "org/repo" },
          pull_request: { number: 3, head: { sha: SHA40 }, base: { ref: "main" } },
        },
      };

      const msg1 = makeQueueMessage(eventBody, 1);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg1] }, env);
      assert.equal(msg1.acks.length, 0);
      assert.deepEqual(msg1.retries, [{ delaySeconds: 15 }]);

      const msg2 = makeQueueMessage(eventBody, 2);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg2] }, env);
      assert.equal(msg2.acks.length, 1);
      assert.equal(msg2.retries.length, 0);
    });
  } finally {
    Date.now = origDateNow;
  }

  assert.equal(calls.length, 2);
  const expectedSentAt = [1_700_000_000, 1_700_000_042];
  for (let i = 0; i < calls.length; i++) {
    const { url, init } = calls[i];
    assert.equal(url, RELAY_URL);
    assert.equal(init.method, "POST");
    assert.equal(init.redirect, "manual");
    assert.ok(init.signal instanceof AbortSignal);
    assert.equal(init.headers["Content-Type"], "application/json");
    assert.equal(typeof init.body, "string");

    const parsed = JSON.parse(init.body);
    assert.deepEqual(Object.keys(parsed), ["event", "delivery", "payload", "sent_at"]);
    assert.equal(parsed.sent_at, expectedSentAt[i]);

    const expectedSig = signHex(RELAY_SECRET, Buffer.from(init.body, "utf8"));
    assert.equal(init.headers["X-Kodeks-Signature-256"], expectedSig);
    assert.match(expectedSig, /^sha256=[0-9a-f]{64}$/);
  }
  assert.notEqual(
    calls[0].init.headers["X-Kodeks-Signature-256"],
    calls[1].init.headers["X-Kodeks-Signature-256"],
  );
});

test("queue retries on 503, 502, 200, ignored, invalid JSON, redirect, network error, and 85s timeout with capped exponential backoff", async () => {
  const env = { KODEKS_RELAY_SECRET: RELAY_SECRET, RELAY_URL };
  const sampleBody = { event: "ping", delivery: DELIVERY_ID, payload: {} };

  const retryCases = [
    { attempts: 1, expectedDelay: 15, fetchImpl: async () => new Response("", { status: 503 }) },
    { attempts: 2, expectedDelay: 30, fetchImpl: async () => new Response("", { status: 502 }) },
    {
      attempts: 3,
      expectedDelay: 60,
      fetchImpl: async () => new Response('{"status":"accepted"}', { status: 200 }),
    },
    {
      attempts: 4,
      expectedDelay: 120,
      fetchImpl: async () => new Response('{"status":"ignored"}', { status: 202 }),
    },
    {
      attempts: 5,
      expectedDelay: 240,
      fetchImpl: async () => new Response("not-json", { status: 202 }),
    },
    {
      attempts: 6,
      expectedDelay: 480,
      fetchImpl: async () => new Response(null, { status: 302, headers: { location: "https://evil.test" } }),
    },
    {
      attempts: 7,
      expectedDelay: 960,
      fetchImpl: async () => ({
        status: 202,
        redirected: true,
        async json() {
          return { status: "accepted" };
        },
      }),
    },
    {
      attempts: 8,
      expectedDelay: 1800,
      fetchImpl: async () => {
        throw new TypeError("network down");
      },
    },
    {
      attempts: 36,
      expectedDelay: 1800,
      fetchImpl: async () => new Response("", { status: 502 }),
    },
  ];

  for (const c of retryCases) {
    await withMockFetch(c.fetchImpl, async () => {
      const msg = makeQueueMessage(sampleBody, c.attempts);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.equal(msg.acks.length, 0);
      assert.deepEqual(msg.retries, [{ delaySeconds: c.expectedDelay }]);
    });
  }

  // Verify 85s timeout aborts fetch and retries
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const recordedDelays = [];
  try {
    globalThis.setTimeout = (fn, ms) => {
      recordedDelays.push(ms);
      const handle = { cleared: false };
      queueMicrotask(() => {
        if (!handle.cleared) fn();
      });
      return handle;
    };
    globalThis.clearTimeout = (handle) => {
      if (handle && typeof handle === "object") handle.cleared = true;
    };

    await withMockFetch(async (_url, init) => {
      return await new Promise((_, reject) => {
        init.signal.addEventListener(
          "abort",
          () => reject(init.signal.reason ?? new Error("aborted")),
          { once: true },
        );
      });
    }, async () => {
      const msg = makeQueueMessage(sampleBody, 1);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.deepEqual(recordedDelays, [85_000]);
      assert.equal(msg.acks.length, 0);
      assert.deepEqual(msg.retries, [{ delaySeconds: 15 }]);
    });
  } finally {
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test("queue handles mixed batch results and misconfigured env safely", async () => {
  const env = { KODEKS_RELAY_SECRET: RELAY_SECRET, RELAY_URL };
  const msgs = [
    makeQueueMessage({ event: "ping", delivery: DELIVERY_ID, payload: {} }, 1),
    makeQueueMessage({ event: "push", delivery: DELIVERY_ID, payload: { ref: "refs/heads/main" } }, 2),
    makeQueueMessage({ event: "ping", delivery: DELIVERY_ID, payload: {} }, 3),
  ];

  let idx = 0;
  await withMockFetch(async () => {
    idx += 1;
    if (idx === 1) return new Response('{"status":"accepted"}', { status: 202 });
    if (idx === 2) return new Response("", { status: 502 });
    return new Response('{"status":"ignored"}', { status: 202 });
  }, async () => {
    await worker.queue({ queue: "kodeks-webhooks", messages: msgs }, env);
  });

  assert.equal(msgs[0].acks.length, 1);
  assert.equal(msgs[0].retries.length, 0);
  assert.equal(msgs[1].acks.length, 0);
  assert.deepEqual(msgs[1].retries, [{ delaySeconds: 30 }]);
  assert.equal(msgs[2].acks.length, 0);
  assert.deepEqual(msgs[2].retries, [{ delaySeconds: 60 }]);

  // Misconfigured queue env must retry without calling fetch
  let fetchCalled = false;
  const badMsg = makeQueueMessage({ event: "ping", delivery: DELIVERY_ID, payload: {} }, 1);
  await withMockFetch(async () => {
    fetchCalled = true;
    return new Response('{"status":"accepted"}', { status: 202 });
  }, async () => {
    await worker.queue(
      { queue: "kodeks-webhooks", messages: [badMsg] },
      { KODEKS_RELAY_SECRET: "", RELAY_URL },
    );
    await worker.queue(
      { queue: "kodeks-webhooks", messages: [badMsg] },
      { KODEKS_RELAY_SECRET: RELAY_SECRET, RELAY_URL: "http://insecure.example/relay" },
    );
  });
  assert.equal(fetchCalled, false);
  assert.equal(badMsg.acks.length, 0);
  assert.deepEqual(badMsg.retries, [{ delaySeconds: 15 }, { delaySeconds: 15 }]);
});

test("queue routes matching pull_request for KODEKS_EVAL_REPOSITORY case-insensitively to /webhook/relay/evaluation with valid envelope and HMAC", async () => {
  const env = {
    KODEKS_RELAY_SECRET: RELAY_SECRET,
    RELAY_URL: "https://kodeks-api-fr0d.onrender.com:8443/v1/webhook/relay?ignored=1#frag",
    KODEKS_EVAL_REPOSITORY: "Bench-Org/Eval-Repo",
  };
  const calls = [];
  const origDateNow = Date.now;
  Date.now = () => 1_700_000_123_900;

  try {
    await withMockFetch(async (url, init) => {
      calls.push({ url, init });
      return new Response(JSON.stringify({ status: "accepted" }), {
        status: 202,
        headers: { "Content-Type": "application/json" },
      });
    }, async () => {
      const msg = makeQueueMessage({
        event: "pull_request",
        delivery: DELIVERY_ID,
        payload: {
          action: "opened",
          installation: { id: 99 },
          repository: { full_name: "bench-org/EVAL-repo" },
          pull_request: { number: 17, head: { sha: SHA40 }, base: { ref: "main" } },
        },
      }, 1);

      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.equal(msg.acks.length, 1);
      assert.equal(msg.retries.length, 0);
    });
  } finally {
    Date.now = origDateNow;
  }

  assert.equal(calls.length, 1);
  const { url, init } = calls[0];
  assert.equal(url, "https://kodeks-api-fr0d.onrender.com:8443/webhook/relay/evaluation");
  assert.equal(init.method, "POST");
  assert.equal(init.redirect, "manual");
  assert.ok(init.signal instanceof AbortSignal);
  assert.equal(init.headers["Content-Type"], "application/json");

  const parsed = JSON.parse(init.body);
  assert.deepEqual(parsed, {
    event: "pull_request",
    delivery: DELIVERY_ID,
    payload: {
      action: "opened",
      installation: { id: 99 },
      repository: { full_name: "bench-org/EVAL-repo" },
      pull_request: { number: 17, head: { sha: SHA40 }, base: { ref: "main" } },
    },
    sent_at: 1_700_000_123,
  });
  assert.equal(
    init.headers["X-Kodeks-Signature-256"],
    signHex(RELAY_SECRET, Buffer.from(init.body, "utf8")),
  );
});

test("queue does not fall back to /webhook/relay when /webhook/relay/evaluation returns 404, 5xx, bad response, network error, or timeout", async () => {
  const env = {
    KODEKS_RELAY_SECRET: RELAY_SECRET,
    RELAY_URL,
    KODEKS_EVAL_REPOSITORY: "bench-org/eval-repo",
  };
  const evalPrBody = {
    event: "pull_request",
    delivery: DELIVERY_ID,
    payload: {
      action: "synchronize",
      installation: { id: 12 },
      repository: { full_name: "Bench-Org/Eval-Repo" },
      pull_request: { number: 4, head: { sha: SHA64 }, base: { ref: "main" } },
    },
  };

  const failureCases = [
    { attempts: 1, expectedDelay: 15, fetchImpl: async () => new Response("Not Found", { status: 404 }) },
    { attempts: 2, expectedDelay: 30, fetchImpl: async () => new Response("", { status: 503 }) },
    { attempts: 3, expectedDelay: 60, fetchImpl: async () => new Response("", { status: 500 }) },
    {
      attempts: 4,
      expectedDelay: 120,
      fetchImpl: async () => new Response('{"status":"accepted"}', { status: 200 }),
    },
    {
      attempts: 5,
      expectedDelay: 240,
      fetchImpl: async () => new Response('{"status":"ignored"}', { status: 202 }),
    },
    {
      attempts: 6,
      expectedDelay: 480,
      fetchImpl: async () => new Response(null, { status: 302, headers: { location: RELAY_URL } }),
    },
    {
      attempts: 7,
      expectedDelay: 960,
      fetchImpl: async () => {
        throw new TypeError("connection reset");
      },
    },
  ];

  for (const c of failureCases) {
    const calledUrls = [];
    await withMockFetch(async (url, init) => {
      calledUrls.push(url);
      return await c.fetchImpl(url, init);
    }, async () => {
      const msg = makeQueueMessage(evalPrBody, c.attempts);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.deepEqual(calledUrls, ["https://kodeks-api-fr0d.onrender.com/webhook/relay/evaluation"]);
      assert.equal(msg.acks.length, 0);
      assert.deepEqual(msg.retries, [{ delaySeconds: c.expectedDelay }]);
    });
  }

  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const recordedDelays = [];
  const timeoutUrls = [];
  try {
    globalThis.setTimeout = (fn, ms) => {
      recordedDelays.push(ms);
      const handle = { cleared: false };
      queueMicrotask(() => {
        if (!handle.cleared) fn();
      });
      return handle;
    };
    globalThis.clearTimeout = (handle) => {
      if (handle && typeof handle === "object") handle.cleared = true;
    };

    await withMockFetch(async (url, init) => {
      timeoutUrls.push(url);
      return await new Promise((_, reject) => {
        init.signal.addEventListener(
          "abort",
          () => reject(init.signal.reason ?? new Error("aborted")),
          { once: true },
        );
      });
    }, async () => {
      const msg = makeQueueMessage(evalPrBody, 1);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.deepEqual(recordedDelays, [85_000]);
      assert.deepEqual(timeoutUrls, ["https://kodeks-api-fr0d.onrender.com/webhook/relay/evaluation"]);
      assert.equal(msg.acks.length, 0);
      assert.deepEqual(msg.retries, [{ delaySeconds: 15 }]);
    });
  } finally {
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test("queue keeps ordinary pull_request, push (including eval repo), and ping on configured RELAY_URL", async () => {
  const envWithEval = {
    KODEKS_RELAY_SECRET: RELAY_SECRET,
    RELAY_URL,
    KODEKS_EVAL_REPOSITORY: "bench-org/eval-repo",
  };
  const calledUrls = [];
  const msgs = [
    makeQueueMessage({
      event: "pull_request",
      delivery: DELIVERY_ID,
      payload: {
        action: "opened",
        installation: { id: 1 },
        repository: { full_name: "Bench-Org/Eval-Repo" },
        pull_request: { number: 1, head: { sha: SHA40 }, base: { ref: "main" } },
      },
    }),
    makeQueueMessage({
      event: "pull_request",
      delivery: DELIVERY_ID,
      payload: {
        action: "opened",
        installation: { id: 1 },
        repository: { full_name: "ordinary-org/ordinary-repo" },
        pull_request: { number: 2, head: { sha: SHA40 }, base: { ref: "main" } },
      },
    }),
    makeQueueMessage({
      event: "push",
      delivery: DELIVERY_ID,
      payload: {
        ref: "refs/heads/main",
        after: SHA40,
        installation: { id: 1 },
        repository: { full_name: "Bench-Org/Eval-Repo", default_branch: "main" },
      },
    }),
    makeQueueMessage({
      event: "ping",
      delivery: DELIVERY_ID,
      payload: {},
    }),
    makeQueueMessage({
      event: "pull_request",
      delivery: DELIVERY_ID,
      payload: {
        action: "opened",
        installation: { id: 1 },
        repository: null,
        pull_request: { number: 3, head: { sha: SHA40 }, base: { ref: "main" } },
      },
    }),
  ];

  await withMockFetch(async (url) => {
    calledUrls.push(url);
    return new Response('{"status":"accepted"}', { status: 202 });
  }, async () => {
    await worker.queue({ queue: "kodeks-webhooks", messages: msgs }, envWithEval);
  });

  assert.deepEqual(calledUrls, [
    "https://kodeks-api-fr0d.onrender.com/webhook/relay/evaluation",
    RELAY_URL,
    RELAY_URL,
    RELAY_URL,
    RELAY_URL,
  ]);
  for (const msg of msgs) {
    assert.equal(msg.acks.length, 1);
    assert.equal(msg.retries.length, 0);
  }

  // When KODEKS_EVAL_REPOSITORY is unset (undefined), matching repo PR goes to RELAY_URL
  const unsetUrls = [];
  const unsetMsg = makeQueueMessage(msgs[0].body);
  await withMockFetch(async (url) => {
    unsetUrls.push(url);
    return new Response('{"status":"accepted"}', { status: 202 });
  }, async () => {
    await worker.queue(
      { queue: "kodeks-webhooks", messages: [unsetMsg] },
      { KODEKS_RELAY_SECRET: RELAY_SECRET, RELAY_URL, KODEKS_EVAL_REPOSITORY: undefined },
    );
  });
  assert.deepEqual(unsetUrls, [RELAY_URL]);
  assert.equal(unsetMsg.acks.length, 1);
});

test("malformed KODEKS_EVAL_REPOSITORY fails closed on /healthz, /webhook, /backend/*, scheduled(), and queue() without network calls", async () => {
  const badValues = [
    "",
    "   ",
    " org/repo",
    "org/repo ",
    "\torg/repo\n",
    null,
    123,
    true,
    {},
    "noslash",
    "a/b/c",
    "org/.",
    "org/..",
    ".org/repo",
    "org/bad name",
    "https://github.com/org/repo",
  ];

  let fetchCalls = 0;
  await withMockFetch(async () => {
    fetchCalls += 1;
    return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
  }, async () => {
    for (const badRepo of badValues) {
      const env = makeEnv({ KODEKS_EVAL_REPOSITORY: badRepo });

      const healthRes = await worker.fetch(new Request("https://kodeks-webhook.example/healthz"), env);
      assert.equal(healthRes.status, 503);
      assert.equal(healthRes.headers.get("Cache-Control"), "no-store");
      assert.deepEqual(await healthRes.json(), { status: "misconfigured" });

      const webhookRes = await worker.fetch(makeWebhookRequest({ event: "ping", body: "{}" }), env);
      assert.equal(webhookRes.status, 503);
      assert.equal(webhookRes.headers.get("Cache-Control"), "no-store");
      assert.deepEqual(await webhookRes.json(), { status: "unavailable" });
      assert.equal(env.EVENTS.sent.length, 0);

      for (const path of ["/backend/healthz", "/backend/review-healthz"]) {
        const backendRes = await worker.fetch(new Request(`https://kodeks-webhook.example${path}`), env);
        assert.equal(backendRes.status, 503);
        assert.equal(backendRes.headers.get("Cache-Control"), "no-store");
        assert.deepEqual(await backendRes.json(), { status: "misconfigured" });
      }

      await assert.rejects(() => worker.scheduled({}, env), (err) => {
        assert.ok(err instanceof Error);
        if (typeof badRepo === "string" && badRepo.trim()) {
          assert.equal(err.message.includes(badRepo.trim()), false);
        }
        return true;
      });

      const msg = makeQueueMessage({ event: "ping", delivery: DELIVERY_ID, payload: {} }, 2);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.equal(msg.acks.length, 0);
      assert.deepEqual(msg.retries, [{ delaySeconds: 30 }]);
    }
  });
  assert.equal(fetchCalls, 0);
});

test("RELAY_URL validation rejects embedded whitespace/credentials and never accepts dynamic hosts from webhooks", async () => {
  const badRelayUrls = [
    "https://kodeks-api-fr0d.onrender.com\t/webhook/relay",
    "https://kodeks-api-fr0d.onrender.com/webhook/relay\n",
    "https://kodeks-api-fr0d.onrender.com/bad path",
    "https://kodeks-api-fr0d.onrender.com/bad\u0085path",
    "https://user@evil.example/webhook/relay",
    "https://@evil.example/webhook/relay",
  ];

  let badFetchCalls = 0;
  await withMockFetch(async () => {
    badFetchCalls += 1;
    return new Response('{"status":"accepted"}', { status: 202 });
  }, async () => {
    for (const badUrl of badRelayUrls) {
      const env = makeEnv({ RELAY_URL: badUrl });
      const healthRes = await worker.fetch(new Request("https://kodeks-webhook.example/healthz"), env);
      assert.equal(healthRes.status, 503);
      const webhookRes = await worker.fetch(makeWebhookRequest({ event: "ping", body: "{}" }), env);
      assert.equal(webhookRes.status, 503);
      const msg = makeQueueMessage({ event: "ping", delivery: DELIVERY_ID, payload: {} }, 1);
      await worker.queue({ queue: "kodeks-webhooks", messages: [msg] }, env);
      assert.deepEqual(msg.retries, [{ delaySeconds: 15 }]);
    }
  });
  assert.equal(badFetchCalls, 0);

  // Spoofed headers and payload URLs cannot redirect relay destination away from configured RELAY_URL
  const env = makeEnv({ KODEKS_EVAL_REPOSITORY: "bench-org/eval-repo" });
  const webhookReq = makeWebhookRequest({
    event: "pull_request",
    body: JSON.stringify({
      action: "opened",
      relay_url: "https://evil.example/steal",
      installation: { id: 5 },
      repository: {
        full_name: "Bench-Org/Eval-Repo",
        url: "https://evil.example/repo",
        html_url: "https://evil.example/html",
      },
      pull_request: {
        number: 8,
        url: "https://evil.example/pr",
        head: { sha: SHA40 },
        base: { ref: "main" },
      },
    }),
    extraHeaders: {
      Host: "evil.example",
      "X-Forwarded-Host": "evil.example",
      Origin: "https://evil.example",
      Referer: "https://evil.example/hook",
    },
  });

  const acceptRes = await worker.fetch(webhookReq, env);
  assert.equal(acceptRes.status, 202);
  assert.equal(env.EVENTS.sent.length, 1);

  const deliveredUrls = [];
  const queuedMsg = makeQueueMessage({
    ...env.EVENTS.sent[0],
    relay_url: "https://evil.example/tampered",
  });
  await withMockFetch(async (url) => {
    deliveredUrls.push(url);
    return new Response('{"status":"accepted"}', { status: 202 });
  }, async () => {
    await worker.queue({ queue: "kodeks-webhooks", messages: [queuedMsg] }, env);
  });
  assert.deepEqual(deliveredUrls, ["https://kodeks-api-fr0d.onrender.com/webhook/relay/evaluation"]);
  assert.equal(queuedMsg.acks.length, 1);
});
