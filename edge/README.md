# Cloudflare Webhook Relay Runbook

This runbook covers deploying, verifying, monitoring, and rolling back the optional Cloudflare Worker relay (`kodeks-webhook`) in `edge/`.

## Architecture and Secret Boundaries

The Cloudflare Worker exposes `POST /webhook` for GitHub App deliveries, `GET /healthz` unchanged as a configuration-only Worker check, and `GET /backend/healthz` plus `GET /backend/review-healthz` to forward fixed requests to Render `/healthz` and `/review-healthz`. On `POST /webhook`, it authenticates the raw request bytes in memory with `X-Hub-Signature-256` against its own `env.GITHUB_WEBHOOK_SECRET`, discards the raw body, enqueues compact dispatch metadata onto the `kodeks-webhooks` Cloudflare Queue for `pull_request` (`opened` or `synchronize`), default-branch `push` (an optional GitHub App subscription), or signed `ping` events, and returns HTTP `202` after enqueueing.

The Cloudflare Queues consumer generates a fresh signature with `KODEKS_RELAY_SECRET` and sends the compact metadata via `POST` to Render FastAPI at `https://kodeks-api-fr0d.onrender.com/webhook/relay`. FastAPI `/webhook/relay` requires durable MongoDB (`KODEKS_QUEUE_MONGODB_URI`) for `pull_request` jobs and verified `ping` checks, while default-branch `push` handling is best-effort in-memory.

When optional `KODEKS_EVAL_REPOSITORY` (`owner/repo`, compared case-insensitively) is configured on the Worker, outgoing queue deliveries for `pull_request` events matching that repository are sent via `POST` to `${origin}/webhook/relay/evaluation` (with the origin derived strictly from the validated `RELAY_URL`, never from webhook payloads or headers) using the same JSON envelope, fresh `sent_at`, `KODEKS_RELAY_SECRET` HMAC signature, timeout, and retry policy. There is **no fallback** to `/webhook/relay`: if `/webhook/relay/evaluation` fails, times out, or returns `404` after a rollback, the queue retries via `kodeks-webhooks` (and dead-letters to `kodeks-webhooks-failed` after 36 retries). Ordinary repositories' `pull_request` events, all `push` events (including on `KODEKS_EVAL_REPOSITORY`), and `ping` events remain routed to `RELAY_URL` (`/webhook/relay`).

Keep secret boundaries separated across systems.

* **Worker `GITHUB_WEBHOOK_SECRET`** is a new HMAC secret independent of Render's existing `GITHUB_WEBHOOK_SECRET`. Share it with the GitHub App only at cutover.
* **Render `GITHUB_WEBHOOK_SECRET`** stays on Render unchanged for direct `POST /webhook` verification (used for rollback) and for HMAC review deduplication markers.
* **`KODEKS_RELAY_SECRET`** is an HMAC secret shared only between Render FastAPI and the Cloudflare Worker.
* **Cloudflare exclusions** keep GitHub App private keys, AI provider API keys, and MongoDB credentials off Cloudflare entirely. Cloudflare stores only the two HMAC credentials above (`GITHUB_WEBHOOK_SECRET` and `KODEKS_RELAY_SECRET`).

## Queues, Retries, Stale Heads, and Idempotency

* **Bounded retries and dead-letter queue** handle webhook relay retries in Cloudflare Queues independently of the five-minute health-check Cron Trigger. Failed relay handoffs to Render FastAPI make up to 36 retries after the initial attempt (up to 37 total attempts) before moving to `kodeks-webhooks-failed`. On the Cloudflare Free plan, messages in both queues expire after 24 hours.
* **Idempotency** relies on MongoDB `review_jobs` deduplication by repository, PR number, and head SHA plus the HMAC review marker generated with Render `GITHUB_WEBHOOK_SECRET` before posting PR reviews.
* **Stale head checks** run in Render FastAPI before expensive work and before publishing, skipping PR commits or default-branch heads that have already been superseded while queued or retrying.

## Provision and Deploy

Run all Wrangler commands from `edge/` using `npx wrangler@4.176.0`. Store secrets via `wrangler secret put` (or the Cloudflare dashboard) so secret values stay out of `wrangler.toml`, `.dev.vars`, `.env` files, and version control.

1. Confirm Render already has `GITHUB_WEBHOOK_SECRET` (kept for direct `POST /webhook` verification), `KODEKS_QUEUE_MONGODB_URI` (required for `pull_request` and verified `ping`), and the new `KODEKS_RELAY_SECRET` configured.
2. Provision the main queue and dead-letter queue in Cloudflare Queues from `edge/`.

```bash
cd edge
npx wrangler@4.176.0 queues create kodeks-webhooks
npx wrangler@4.176.0 queues create kodeks-webhooks-failed
```

3. Set `RELAY_URL` in `edge/wrangler.toml` to your own Render `/webhook/relay` URL before deploying a fork or a fresh install. The Worker uses its HTTPS origin for health checks. Deploy from `edge/` with the single five-minute UTC schedule already in the file. Avoid adding a duplicate dashboard trigger. Keep the GitHub App pointed at its current URL until verification succeeds.

```bash
npx wrangler@4.176.0 deploy
```

4. Upload a new Worker `GITHUB_WEBHOOK_SECRET` distinct from Render's and the shared `KODEKS_RELAY_SECRET`. Until both secrets, the `EVENTS` binding, a valid HTTPS `RELAY_URL` (no credentials or whitespace/control characters), and optional `KODEKS_EVAL_REPOSITORY` (if set, must be a trimmed `owner/repo` string; blank, whitespace, non-string, or invalid values fail closed) are configured, GET requests to `/healthz`, `/backend/healthz` and `/backend/review-healthz` return HTTP 503 with status `misconfigured`, `POST /webhook` returns HTTP 503 with status `unavailable`, `scheduled()` throws an error (so Cloudflare records a failed run), and `queue()` retries all messages without calling `fetch`. Verify `/healthz` and a signed `ping` before switching GitHub.

```bash
npx wrangler@4.176.0 secret put GITHUB_WEBHOOK_SECRET
npx wrangler@4.176.0 secret put KODEKS_RELAY_SECRET
```

## End-to-End Verification and Cutover

Before changing the GitHub App settings, verify `/healthz` and the full relay path with a signed `ping` request.

1. Request `GET https://<your-worker-url>/healthz` to confirm the Worker configuration check passes.
2. Send a signed `POST` request to `https://<your-worker-url>/webhook` with these inputs.
   * Header `X-GitHub-Event: ping`
   * Header `X-GitHub-Delivery: <uuid>` using a valid fresh GUID
   * Header `Content-Type: application/json`
   * Header `X-Hub-Signature-256: sha256=<hex>` computed over the exact raw JSON body bytes using the Worker `GITHUB_WEBHOOK_SECRET`
   * Raw JSON body such as `{"zen":"relay-check"}`
3. Confirm the Worker returns HTTP `202`.
4. Check Render logs for `Accepted relay ping` containing that exact delivery GUID.
5. Once verified, update the GitHub App webhook URL (`https://<your-worker-url>/webhook`) and webhook secret (the Worker's `GITHUB_WEBHOOK_SECRET`) **together** in one save.

## Monitoring and Redelivery

The Cloudflare Worker runs a single existing five-minute UTC Cron Trigger (`*/5 * * * *`) via `scheduled()`. It probes `/healthz` then `/review-healthz` sequentially against the `RELAY_URL` origin, and a failed `/healthz` check stops early and skips the `/review-healthz` queue probe.

GitHub Actions (`.github/workflows/render-health.yml`) serves as a separate backup health monitor and failure notification channel. In `lakshinkhurana/kodeks`, it probes Worker `GET /backend/healthz` and `GET /backend/review-healthz`, while Worker `GET /healthz` stays configuration-only and forks retain `KODEKS_RENDER_URL`. GitHub `schedule` gaps are possible, GitHub does not report every Cloudflare Cron failure, and uptime is not guaranteed. Render provides 750 free instance hours shared per month (up to 744 hours for one always-active service in a 31-day month).

Check Cloudflare **Cron Events** for scheduled probe runs, and separately monitor Render `/review-healthz` (directly or via `/backend/review-healthz`), Render application logs, and Cloudflare Queues backlog (`kodeks-webhooks` and `kodeks-webhooks-failed`). If webhook relay jobs exhaust all 36 retries after the initial attempt (up to 37 total attempts) or expire past the 24-hour Free-plan retention window, trigger manual redelivery from the GitHub App's **Advanced** delivery history (available for 3 days from a delivery) or push a new commit.

## Rollback

To roll back only the GitHub workflow health probes to Render directly without touching GitHub App webhook settings or Worker secrets, set the optional `KODEKS_HEALTH_BASE_URL` repository variable to the existing direct `KODEKS_RENDER_URL` value.

Direct Render ingestion at `https://kodeks-api-fr0d.onrender.com/webhook` remains active throughout with Render's original `GITHUB_WEBHOOK_SECRET`, so rollback requires no changes to Render direct verification.

1. Leave Render's `GITHUB_WEBHOOK_SECRET` and direct `POST /webhook` verification unchanged (and keep `/webhook/relay` with `KODEKS_RELAY_SECRET` active while the queue drains).
2. Update the GitHub App webhook URL and webhook secret **together** in one save back to `https://kodeks-api-fr0d.onrender.com/webhook` and Render's original `GITHUB_WEBHOOK_SECRET`.
3. Keep the Cloudflare Worker queue consumer active while `kodeks-webhooks` drains so queued deliveries still reach `/webhook/relay`.
4. Inspect `kodeks-webhooks-failed` (redelivering from GitHub within 3 days if needed) or disable the Worker only after queue depth reaches zero.

### Evaluation Fencing Deployment and Rollback Ordering

* **Deploy order:** Deploy Render support for `POST /webhook/relay/evaluation` before (or with) enabling `KODEKS_EVAL_REPOSITORY` on the Worker. If `KODEKS_EVAL_REPOSITORY` is active while Render lacks `/webhook/relay/evaluation` (returning `404`), the Worker does **not** fall back to `/webhook/relay` and retries matching `pull_request` messages in `kodeks-webhooks` (up to 36 retries before `kodeks-webhooks-failed`).
* **Rollback order:** Never remove `KODEKS_EVAL_REPOSITORY` on the Worker or remove `/webhook/relay/evaluation` fencing or legacy guards on Render until **all** pending, retrying, and manual redelivery messages in both Cloudflare Queues (`kodeks-webhooks` and `kodeks-webhooks-failed`) are completely drained and reconciled. Removing `KODEKS_EVAL_REPOSITORY` or `/webhook/relay/evaluation` guards while benchmark deliveries are still queued or redelivering would send them to `/webhook/relay` instead of failing closed.
