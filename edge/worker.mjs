const MAX_BODY_BYTES = 25 * 1024 * 1024;
const RELAY_TIMEOUT_MS = 85_000;
const HEALTH_TIMEOUT_MS = 70_000;
const BASE_RETRY_SECONDS = 15;
const MAX_RETRY_SECONDS = 1800;

const GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SIG_RE = /^sha256=([0-9a-f]{64})$/i;
const SHA_RE = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i;
const OWNER_RE = /^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,98}[A-Za-z0-9])?$/;
const REPO_RE = /^[A-Za-z0-9._-]{1,100}$/;
const BAD_REF_CHARS_RE = /[\x00-\x1f\x7f-\x9f\s~^:?*[\\]/u;

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });

function isNonBlankString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function isPositiveSafeInt(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function isValidSha(value) {
  return typeof value === "string" && SHA_RE.test(value);
}

function isValidFullName(value) {
  if (typeof value !== "string" || value.length > 201) return false;
  const parts = value.split("/");
  if (parts.length !== 2) return false;
  const [owner, repo] = parts;
  return (
    OWNER_RE.test(owner) &&
    REPO_RE.test(repo) &&
    repo !== "." &&
    repo !== ".."
  );
}

function isValidRef(value, maxLen) {
  if (typeof value !== "string" || value.length === 0 || value.length > maxLen) return false;
  if (!value.isWellFormed() || BAD_REF_CHARS_RE.test(value)) return false;
  if (
    value === "@" ||
    value.startsWith("/") ||
    value.endsWith("/") ||
    value.startsWith(".") ||
    value.endsWith(".") ||
    value.includes("//") ||
    value.includes("..") ||
    value.includes("@{") ||
    value.includes("/.") ||
    value.endsWith(".lock") ||
    value.includes(".lock/")
  ) {
    return false;
  }
  return true;
}

function parseRelayUrl(value) {
  if (!isNonBlankString(value) || /[\x00-\x1f\x7f-\x9f\s]/u.test(value) || /^https:\/\/[^/?#]*@/i.test(value)) {
    return null;
  }
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password) {
      return null;
    }
    return value;
  } catch {
    return null;
  }
}

function parseEvalRepository(value) {
  if (value === undefined) return { valid: true, repo: null };
  if (!isNonBlankString(value) || value !== value.trim() || !isValidFullName(value)) {
    return { valid: false, repo: null };
  }
  return { valid: true, repo: value.toLowerCase() };
}

function isFetchEnvValid(env) {
  if (!isNonBlankString(env?.GITHUB_WEBHOOK_SECRET) || !isNonBlankString(env?.KODEKS_RELAY_SECRET)) {
    return false;
  }
  if (env.GITHUB_WEBHOOK_SECRET.trim() === env.KODEKS_RELAY_SECRET.trim()) return false;
  if (env?.EVENTS == null || typeof env.EVENTS.send !== "function") return false;
  if (!parseEvalRepository(env?.KODEKS_EVAL_REPOSITORY).valid) return false;
  return parseRelayUrl(env.RELAY_URL) !== null;
}

function isQueueEnvValid(env, relayUrl) {
  if (!relayUrl || !isNonBlankString(env?.KODEKS_RELAY_SECRET)) return false;
  if (
    isNonBlankString(env?.GITHUB_WEBHOOK_SECRET) &&
    env.GITHUB_WEBHOOK_SECRET.trim() === env.KODEKS_RELAY_SECRET.trim()
  ) {
    return false;
  }
  return parseEvalRepository(env?.KODEKS_EVAL_REPOSITORY).valid;
}

function jsonResponse(body, status, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function parseSha256Header(header) {
  if (typeof header !== "string") return null;
  const match = SIG_RE.exec(header);
  if (!match) return null;
  const hex = match[1];
  const bytes = new Uint8Array(32);
  for (let i = 0; i < 32; i++) {
    bytes[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return bytes;
}

function bytesToHex(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, "0");
  }
  return out;
}

async function importHmacKey(secret, usage) {
  return crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    [usage],
  );
}

async function verifyGitHubSignature(rawBytes, sigBytes, secret) {
  try {
    const key = await importHmacKey(secret, "verify");
    return await crypto.subtle.verify("HMAC", key, sigBytes, rawBytes);
  } catch {
    return false;
  }
}

function checkContentLength(request) {
  const cl = request.headers.get("content-length");
  if (cl === null) return null;
  const trimmed = cl.trim();
  if (!/^\d+$/.test(trimmed)) return 400;
  if (Number(trimmed) > MAX_BODY_BYTES) return 413;
  return null;
}

function bodyErrorResponse(status) {
  return jsonResponse(
    { status: status === 413 ? "payload_too_large" : "bad_request" },
    status,
  );
}

async function readBodyWithLimit(request) {
  if (!request.body) return { bytes: new Uint8Array(0) };

  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      total += value.byteLength;
      if (total > MAX_BODY_BYTES) {
        await Promise.resolve(reader.cancel()).catch(() => {});
        return { errorStatus: 413 };
      }
      chunks.push(value);
    }
  } catch {
    return { errorStatus: 400 };
  }

  if (chunks.length === 0) return { bytes: new Uint8Array(0) };
  if (chunks.length === 1) return { bytes: chunks[0] };
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { bytes };
}

function projectEvent(event, body, rawDelivery) {
  const delivery = typeof rawDelivery === "string" ? rawDelivery.trim().toLowerCase() : "";

  if (event === "ping") {
    if (!GUID_RE.test(delivery)) return { kind: "invalid" };
    return { kind: "accepted", delivery, payload: {} };
  }

  if (event === "push") {
    if (body.deleted !== undefined && typeof body.deleted !== "boolean") return { kind: "invalid" };
    if (body.ref !== undefined && !isValidRef(body.ref, 266)) return { kind: "invalid" };
    if (body.deleted === true) return { kind: "ignored" };

    const repo = body.repository;
    if (!isValidRef(body.ref, 266) || !isPlainObject(repo) || !isValidRef(repo.default_branch, 255)) {
      return { kind: "invalid" };
    }
    if (body.ref !== `refs/heads/${repo.default_branch}`) return { kind: "ignored" };

    if (
      !GUID_RE.test(delivery) ||
      !isValidSha(body.after) ||
      !isPlainObject(body.installation) ||
      !isPositiveSafeInt(body.installation.id) ||
      !isValidFullName(repo.full_name)
    ) {
      return { kind: "invalid" };
    }

    return {
      kind: "accepted",
      delivery,
      payload: {
        ref: body.ref,
        after: body.after,
        installation: { id: body.installation.id },
        repository: {
          full_name: repo.full_name,
          default_branch: repo.default_branch,
        },
      },
    };
  }

  if (typeof body.action !== "string" || body.action.length === 0 || body.action.length > 64) {
    return { kind: "invalid" };
  }
  if (body.action !== "opened" && body.action !== "synchronize") {
    return { kind: "ignored" };
  }

  const repo = body.repository;
  const pr = body.pull_request;
  if (
    !GUID_RE.test(delivery) ||
    !isPlainObject(body.installation) ||
    !isPositiveSafeInt(body.installation.id) ||
    !isPlainObject(repo) ||
    !isValidFullName(repo.full_name) ||
    !isPlainObject(pr) ||
    !isPositiveSafeInt(pr.number) ||
    !isPlainObject(pr.head) ||
    !isValidSha(pr.head.sha) ||
    !isPlainObject(pr.base) ||
    !isValidRef(pr.base.ref, 255)
  ) {
    return { kind: "invalid" };
  }

  return {
    kind: "accepted",
    delivery,
    payload: {
      action: body.action,
      installation: { id: body.installation.id },
      repository: { full_name: repo.full_name },
      pull_request: {
        number: pr.number,
        head: { sha: pr.head.sha },
        base: { ref: pr.base.ref },
      },
    },
  };
}

function retryDelaySeconds(attempts) {
  const attempt = Number.isSafeInteger(attempts) && attempts >= 1 ? attempts : 1;
  return Math.min(MAX_RETRY_SECONDS, BASE_RETRY_SECONDS * 2 ** Math.min(10, attempt - 1));
}

function isEvalPullRequest(bodyData, evalRepo) {
  if (!evalRepo || bodyData.event !== "pull_request") return false;
  const repo = bodyData.payload.repository;
  return isPlainObject(repo) && isValidFullName(repo.full_name) && repo.full_name.toLowerCase() === evalRepo;
}

async function deliverMessage(msg, relayUrl, signingKey, evalTarget = null) {
  const bodyData = msg?.body;
  if (
    !isPlainObject(bodyData) ||
    !isNonBlankString(bodyData.event) ||
    typeof bodyData.delivery !== "string" ||
    !isPlainObject(bodyData.payload)
  ) {
    return false;
  }

  const targetUrl =
    evalTarget && isEvalPullRequest(bodyData, evalTarget.repo)
      ? evalTarget.relayUrl
      : relayUrl;

  const envelope = JSON.stringify({
    event: bodyData.event,
    delivery: bodyData.delivery,
    payload: bodyData.payload,
    sent_at: Math.floor(Date.now() / 1000),
  });

  let sigHex;
  try {
    const sigBuffer = await crypto.subtle.sign("HMAC", signingKey, encoder.encode(envelope));
    sigHex = bytesToHex(new Uint8Array(sigBuffer));
  } catch {
    return false;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error("Relay timeout")), RELAY_TIMEOUT_MS);
  try {
    const res = await fetch(targetUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Kodeks-Signature-256": `sha256=${sigHex}`,
      },
      body: envelope,
      redirect: "manual",
      signal: controller.signal,
    });
    if (res.redirected || res.status !== 202) {
      await Promise.resolve(res.body?.cancel?.()).catch(() => {});
      return false;
    }
    const parsed = await res.json();
    return isPlainObject(parsed) && parsed.status === "accepted";
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function cancelBody(res) {
  try { Promise.resolve(res?.body?.cancel?.()).catch(() => {}); } catch {}
}

async function readJsonWithAbort(res, signal) {
  let onAbort;
  const aborted = new Promise((_, reject) => {
    onAbort = () => { cancelBody(res); reject(signal.reason ?? new Error("Backend timeout")); };
    if (signal.aborted) onAbort();
    else signal.addEventListener("abort", onAbort, { once: true });
  });
  try {
    return await (signal.aborted ? aborted : Promise.race([res.json(), aborted]));
  } finally {
    signal.removeEventListener("abort", onAbort);
  }
}

async function probeBackend(env, targetPath) {
  const relayUrl = isFetchEnvValid(env) ? parseRelayUrl(env.RELAY_URL) : null;
  if (!relayUrl) return { ok: false, httpStatus: 503, status: "misconfigured" };

  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(new Error("Backend timeout")); }, HEALTH_TIMEOUT_MS);

  try {
    const res = await fetch(`${new URL(relayUrl).origin}${targetPath}`, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      redirect: "manual",
      signal: controller.signal,
    });
    const mediaType = (res.headers?.get?.("content-type") ?? "").split(";", 1)[0].trim().toLowerCase();
    if (res.redirected || res.type === "opaqueredirect" || (res.status !== 200 && res.status !== 503) || mediaType !== "application/json") {
      cancelBody(res);
      return { ok: false, httpStatus: 502, status: "unavailable" };
    }
    const parsed = await readJsonWithAbort(res, controller.signal);
    if (res.status === 200 && isPlainObject(parsed) && parsed.status === "ok") return { ok: true, httpStatus: 200, status: "ok" };
    if (res.status === 503 && isPlainObject(parsed) && parsed.status === "degraded") return { ok: false, httpStatus: 503, status: "degraded" };
    return { ok: false, httpStatus: 502, status: "unavailable" };
  } catch {
    return timedOut ? { ok: false, httpStatus: 504, status: "timeout" } : { ok: false, httpStatus: 502, status: "unavailable" };
  } finally {
    clearTimeout(timer);
  }
}

const checkBackendHealthz = (env) => probeBackend(env, "/healthz");
const checkBackendReviewHealthz = (env) => probeBackend(env, "/review-healthz");
const BACKEND_PROBES = {
  "/backend/healthz": checkBackendHealthz,
  "/backend/review-healthz": checkBackendReviewHealthz,
};

export default {
  async fetch(request, env) {
    const pathname = new URL(request.url).pathname;

    if (pathname === "/healthz") {
      if (request.method !== "GET") {
        return jsonResponse({ status: "method_not_allowed" }, 405, { Allow: "GET" });
      }
      if (!isFetchEnvValid(env)) {
        return jsonResponse({ status: "misconfigured" }, 503, { "Cache-Control": "no-store" });
      }
      return jsonResponse({ status: "ok" }, 200, { "Cache-Control": "no-store" });
    }

    if (Object.hasOwn(BACKEND_PROBES, pathname)) {
      if (request.method !== "GET") {
        return jsonResponse({ status: "method_not_allowed" }, 405, { Allow: "GET", "Cache-Control": "no-store" });
      }
      const result = await BACKEND_PROBES[pathname](env);
      return jsonResponse({ status: result.status }, result.httpStatus, { "Cache-Control": "no-store" });
    }

    if (pathname !== "/webhook") {
      return jsonResponse({ status: "not_found" }, 404);
    }

    if (request.method !== "POST") {
      return jsonResponse({ status: "method_not_allowed" }, 405, { Allow: "POST" });
    }

    if (!isFetchEnvValid(env)) {
      console.error("Webhook worker misconfigured");
      return jsonResponse({ status: "unavailable" }, 503, { "Cache-Control": "no-store" });
    }

    const clErrorStatus = checkContentLength(request);
    if (clErrorStatus) {
      return bodyErrorResponse(clErrorStatus);
    }

    const sigBytes = parseSha256Header(request.headers.get("X-Hub-Signature-256"));
    if (!sigBytes) {
      console.warn("Webhook signature verification failed");
      return jsonResponse({ status: "forbidden" }, 403);
    }

    const bodyResult = await readBodyWithLimit(request);
    if (bodyResult.errorStatus) {
      return bodyErrorResponse(bodyResult.errorStatus);
    }

    const verified = await verifyGitHubSignature(
      bodyResult.bytes,
      sigBytes,
      env.GITHUB_WEBHOOK_SECRET,
    );
    if (!verified) {
      console.warn("Webhook signature verification failed");
      return jsonResponse({ status: "forbidden" }, 403);
    }

    const rawEvent = request.headers.get("X-GitHub-Event");
    const event = typeof rawEvent === "string" ? rawEvent.trim() : "";
    if (!event) {
      return jsonResponse({ status: "bad_request" }, 400);
    }
    if (event !== "pull_request" && event !== "push" && event !== "ping") {
      return jsonResponse({ status: "ignored" }, 202);
    }

    let body;
    try {
      body = JSON.parse(decoder.decode(bodyResult.bytes));
    } catch {
      return jsonResponse({ status: "bad_request" }, 400);
    }
    if (!isPlainObject(body)) {
      return jsonResponse({ status: "bad_request" }, 400);
    }

    const result = projectEvent(event, body, request.headers.get("X-GitHub-Delivery"));
    if (result.kind === "invalid") {
      return jsonResponse({ status: "bad_request" }, 400);
    }
    if (result.kind === "ignored") {
      return jsonResponse({ status: "ignored" }, 202);
    }

    try {
      await env.EVENTS.send({
        event,
        delivery: result.delivery,
        payload: result.payload,
      });
    } catch {
      console.error("Failed to enqueue webhook event");
      return jsonResponse({ status: "unavailable" }, 503);
    }

    return jsonResponse({ status: "accepted" }, 202);
  },

  async queue(batch, env) {
    const messages = Array.isArray(batch?.messages) ? batch.messages : [];
    if (messages.length === 0) return;

    const relayUrl = parseRelayUrl(env?.RELAY_URL);
    if (!isQueueEnvValid(env, relayUrl)) {
      console.error("Relay worker misconfigured");
      for (const msg of messages) {
        msg?.retry?.({ delaySeconds: retryDelaySeconds(msg?.attempts) });
      }
      return;
    }

    let signingKey;
    try {
      signingKey = await importHmacKey(env.KODEKS_RELAY_SECRET, "sign");
    } catch {
      console.error("Relay signing key initialization failed");
      for (const msg of messages) {
        msg?.retry?.({ delaySeconds: retryDelaySeconds(msg?.attempts) });
      }
      return;
    }

    const evalRepo = parseEvalRepository(env?.KODEKS_EVAL_REPOSITORY).repo;
    const evalTarget = evalRepo
      ? { repo: evalRepo, relayUrl: `${new URL(relayUrl).origin}/webhook/relay/evaluation` }
      : null;

    for (const msg of messages) {
      const ok = await deliverMessage(msg, relayUrl, signingKey, evalTarget);
      if (ok) {
        msg.ack();
      } else {
        msg.retry({ delaySeconds: retryDelaySeconds(msg?.attempts) });
      }
    }
  },

  async scheduled(_controller, env) {
    for (const [path, check] of [["/healthz", checkBackendHealthz], ["/review-healthz", checkBackendReviewHealthz]]) {
      const result = await check(env);
      if (!result.ok) throw new Error(`Backend ${path} check failed: ${result.status}`);
    }
  },
};
