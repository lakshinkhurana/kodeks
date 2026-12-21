# Cloudflare Webhook Relay Runbook

This runbook covers deploying, verifying, monitoring, and rolling back the optional Cloudflare Worker relay (`kodeks-webhook`) in `edge/`.

## Architecture and Secret Boundaries

The Cloudflare Worker exposes `POST /webhook` for GitHub App deliveries, `GET /healthz` unchanged as a configuration-only Worker check, and `GET /backend/healthz` plus `GET /backend/review-healthz` to forward fixed requests to Render `/healthz` and `/review-healthz`. On `POST /webhook`, it authenticates the raw request bytes in memory with `X-Hub-Signature-256` against its own `env.GITHUB_WEBHOOK_SECRET`, discards the raw body, enqueues compact dispatch metadata onto the `kodeks-webhooks` Cloudflare Queue for `pull_request` (`opened` or `synchronize`), default-branch `push` (an optional GitHub App subscription), or signed `ping` events, and returns HTTP `202` after enqueueing.

The Cloudflare Queues consumer generates a fresh signature with `KODEKS_RELAY_SECRET` and sends the compact metadata via `POST` to Render FastAPI at `https://kodeks-api-fr0d.onrender.com/webhook/relay`. FastAPI `/webhook/relay` requires durable MongoDB (`KODEKS_QUEUE_MONGODB_URI`) for `pull_request` jobs and verified `ping` checks, while default-branch `push` handling is best-effort in-memory.

Keep secret boundaries separated across systems.

* **Worker `GITHUB_WEBHOOK_SECRET`** is a new HMAC secret independent of Render's existing `GITHUB_WEBHOOK_SECRET`. Share it with the GitHub App only at cutover.
* **Render `GITHUB_WEBHOOK_SECRET`** stays on Render unchanged for direct `POST /webhook` verification (used for rollback) and for HMAC review deduplication markers.
* **`KODEKS_RELAY_SECRET`** is an HMAC secret shared only between Render FastAPI and the Cloudflare Worker.
* **Cloudflare exclusions** keep GitHub App private keys, AI provider API keys, and MongoDB credentials off Cloudflare entirely. Cloudflare stores only the two HMAC credentials above (`GITHUB_WEBHOOK_SECRET` and `KODEKS_RELAY_SECRET`).

## Queues, Retries, Stale Heads, and Idempotency

* **Bounded retries and dead-letter queue** run in Cloudflare Queues without Cloudflare Workers Cron Triggers. Failed relay handoffs to Render FastAPI make up to 36 retries after the initial attempt (up to 37 total attempts) before moving to `kodeks-webhooks-failed`. On the Cloudflare Free plan, messages in both queues expire after 24 hours.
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

3. Deploy the Cloudflare Worker first (without Cron Triggers) before setting its secrets. Do not switch the GitHub App webhook settings yet.

```bash
npx wrangler@4.176.0 deploy
```

4. Upload each Worker HMAC secret (a new `GITHUB_WEBHOOK_SECRET` distinct from Render's, and the matching `KODEKS_RELAY_SECRET`). Still do not switch GitHub yet; complete `/healthz` and signed `ping` verification first.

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

GitHub Actions (`.github/workflows/render-health.yml`) remains the timer and alert channel. In `lakshinkhurana/kodeks`, it probes Worker `GET /backend/healthz` and `GET /backend/review-healthz`, which forward fixed requests to Render `/healthz` and `/review-healthz`, while Worker `GET /healthz` stays configuration-only and forks retain `KODEKS_RENDER_URL`. No Cron Trigger is provisioned on the Worker now, though a future scheduled trigger can invoke the same Worker `scheduled` entry point for both probes. GitHub `schedule` gaps are possible, uptime is not guaranteed, and Render provides 750 free instance hours shared per month (up to 744 hours for one always-active service in a 31-day month).

Monitor Render `/review-healthz` (directly or via `/backend/review-healthz`), Render application logs, and Cloudflare Queues backlog (`kodeks-webhooks` and `kodeks-webhooks-failed`). If jobs exhaust all 36 retries after the initial attempt (up to 37 total attempts) or expire past the 24-hour Free-plan retention window, trigger manual redelivery from the GitHub App's **Advanced** delivery history (available for 3 days from a delivery) or push a new commit.

## Rollback

To roll back only the health probes to Render directly without touching GitHub App webhook settings or Worker secrets, set the optional `KODEKS_HEALTH_BASE_URL` repository variable to the existing direct `KODEKS_RENDER_URL` value.

Direct Render ingestion at `https://kodeks-api-fr0d.onrender.com/webhook` remains active throughout with Render's original `GITHUB_WEBHOOK_SECRET`, so rollback requires no changes to Render direct verification.

1. Leave Render's `GITHUB_WEBHOOK_SECRET` and direct `POST /webhook` verification unchanged (and keep `/webhook/relay` with `KODEKS_RELAY_SECRET` active while the queue drains).
2. Update the GitHub App webhook URL and webhook secret **together** in one save back to `https://kodeks-api-fr0d.onrender.com/webhook` and Render's original `GITHUB_WEBHOOK_SECRET`.
3. Keep the Cloudflare Worker queue consumer active while `kodeks-webhooks` drains so queued deliveries still reach `/webhook/relay`.
4. Inspect `kodeks-webhooks-failed` (redelivering from GitHub within 3 days if needed) or disable the Worker only after queue depth reaches zero.
