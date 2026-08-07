# Codin-Cool Architecture Design

This document outlines a scalable architecture for the Codin-Cool AI Code Reviewer SaaS, addressing the challenges of handling large pull requests, maintaining responsiveness, and ensuring high code review quality.

## High-Level Architecture

The architecture is divided into three main layers: **Ingestion**, **Processing**, and **Action**.

## Current Implementation Status

This section describes the repository as it exists today. The layer descriptions below remain the target architecture; a capability is not considered complete merely because it is described there.

| Capability | Status | Current implementation / gap |
| --- | --- | --- |
| FastAPI webhook receiver | Complete | `POST /webhook` accepts requests and returns a 2xx response. |
| PR-action filtering and metadata extraction | Complete | Handles `opened` and `synchronize`; extracts installation ID, repository full name, and PR number. |
| Webhook signature verification | Partial | HMAC verification exists when `GITHUB_WEBHOOK_SECRET` is configured, but the request JSON is parsed and action-filtered before verification. A missing secret intentionally skips verification for local development. |
| Immediate acknowledgement | Partial | The endpoint returns `200 OK`, but it first obtains an installation token and fetches the diff, so GitHub can still time out. |
| Delivery deduplication and head-SHA handling | Pending | No delivery ID, idempotency key, or head-SHA check is stored. |
| Durable queue and worker process | Pending | `BackgroundTasks` is used only after fetching the diff; there is no Redis/Celery/RabbitMQ/SQS queue, persistence, retry queue, or dead-letter queue. |
| GitHub App authentication | Complete | App JWT exchange is implemented and installation tokens are cached in memory until five minutes before expiry. |
| PR diff retrieval | Complete | Raw unified diffs are fetched with the installation token. |
| LLM review request | Partial | A raw diff is sent with a JSON-output prompt and request/error handling. The response is returned as text, not parsed into validated review comments. |
| LLM retry policy | Partial | The reviewer identifies retryable failures, and graph-docstring generation retries rate limits/server errors. There is no job-level retry orchestration. |
| Function graph and generated docstrings | Complete, standalone | The AST graph tool discovers functions/calls, extracts or generates docstrings, writes JSON, and has focused tests. It is not yet invoked by the PR-review pipeline. |
| Diff parsing, chunking, and file exclusions | Pending | The complete raw diff is appended to one prompt. |
| Changed-line validation | Pending | Returned paths and line numbers are not checked against the PR diff. |
| GitHub PR review/comment posting | Pending | No GitHub Reviews API client or posting flow exists. |
| End-to-end automated tests | Partial | Focused graph tests exist. Webhook, GitHub client, reviewer, queue, and comment-posting integration tests are still absent. |

### Current Request Path

```text
GitHub -> FastAPI webhook
FastAPI -> parse/filter payload -> optional signature verification
FastAPI -> GitHub App token -> fetch raw PR diff -> print diff
FastAPI -> BackgroundTasks -> fetch diff again -> LLM request
FastAPI -> GitHub: 200 OK
```

The next implementation milestone is to replace the synchronous token/diff work in this request path with durable enqueueing, then move the existing token, diff, and LLM work into a worker.

### 1. Ingestion Layer

* **API Gateway / Webhook Receiver (FastAPI):** Receives incoming webhooks from GitHub.
* **Responsibilities:**
  * Read the raw body and validate `X-Hub-Signature-256` **before** parsing or acting on its JSON payload.
  * Accept only `pull_request` webhooks with an `opened` or `synchronize` action. Ignore all other events with a successful 2xx response.
  * Extract the minimum job context: GitHub delivery ID, installation ID, repository full name, PR number, action, and PR head SHA. Do not fetch a token, diff, or call an LLM in the request handler.
  * Deduplicate deliveries. Store the delivery ID (or a deterministic key of repository, PR number, and head SHA) with a short TTL before enqueueing, so GitHub retries and duplicate deliveries do not produce duplicate reviews.
  * Push a versioned, validated job payload to a durable Message Queue. The job must contain only identifiers and metadata, never installation tokens or raw source code.
  * Return `202 Accepted` immediately after the job is durably queued. GitHub accepts any 2xx response, while the service should target a response time well below GitHub's 10-second timeout.

#### Ingestion Job Contract

```json
{
  "schema_version": 1,
  "delivery_id": "github-delivery-uuid",
  "event": "pull_request",
  "action": "synchronize",
  "installation_id": 12345,
  "repository": "owner/repository",
  "pull_number": 42,
  "head_sha": "commit-sha"
}
```

The queue implementation can begin with Redis plus a worker library, but it must provide acknowledgement only after a job is persisted. FastAPI `BackgroundTasks` is useful for local experiments but is not a durable queue: an application restart can lose accepted work.

### 2. Processing Layer (Asynchronous)

* **Message Queue (e.g., Redis + Celery, RabbitMQ, or AWS SQS):** Decouples webhook ingestion from the heavy LLM processing. This allows the system to scale horizontally by adding more workers if there's a spike in PR activity.
* **Worker Nodes:**
  * Consume and acknowledge PR events from the queue only after processing succeeds or the job is moved to a dead-letter/retry state.
  * Fetch the Installation Access Token from a token cache or generate a new one.
  * Re-fetch PR metadata and verify that the queued `head_sha` is still current. Superseded jobs should stop without posting a review.
  * Fetch the PR Diff via GitHub API.
  * **Diff Parsing & Chunking Module** (see below).
  * **Codebase Context Builder:** Generates or loads the function-call graph and docstring context for the repository revision, then supplies only relevant neighbours to each review chunk.
  * **LLM Orchestrator:** Sends prompts to the LLM, aggregates responses, and applies bounded exponential backoff for transient provider failures.

### 3. Action Layer

* **GitHub Commenter:** Takes the structured output from the LLM, maps it back to specific files and line numbers in the PR, validates it against changed lines, and posts the review using the GitHub PR Reviews API.
* **Review idempotency:** Record the reviewed head SHA and GitHub review ID. A retried job must update or skip its prior result rather than create duplicate comments.

### Delivery Sequence

```text
GitHub -> FastAPI: signed pull_request webhook
FastAPI -> deduplication store: claim delivery
FastAPI -> durable queue: enqueue validated job
FastAPI -> GitHub: 202 Accepted

Worker -> GitHub: token, PR metadata, and diff
Worker -> graph/context builder: relevant codebase context
Worker -> LLM: chunked review requests
Worker -> validator: retain only changed-file, changed-line comments
Worker -> GitHub: create or update PR review
```

---

## Handling Large Diffs (Chunking Strategy)

LLMs have strict context window limits. A large PR will easily exceed these limits or degrade the model's performance and focus. We need a robust chunking strategy.

### Chunking Levels

1. **File-Level Chunking (Default):** Process the diff file by file. This is the most logical boundary for code review. Iterate through the parsed diff and send each file's diff to the LLM independently.
2. **Hunk/Function-Level Chunking (Fallback):** If a single file's diff is still too large, parse the diff hunks and chunk them logically, aiming to keep related functions and blocks together.
3. **Excluded Files:** Ignore lockfiles (`package-lock.json`, `poetry.lock`), generated assets, or minified files, as reviewing them wastes tokens and provides no value.

### Context Preservation

When chunking, the LLM loses global context. To mitigate this:

* Pass a short summary of the PR title and body along with every chunk.
* Use the function graph to include bounded, directly connected callers and callees when a changed function has cross-file effects.
* For especially large PRs, generate a high-level summary once and inject that summary into each chunk prompt.

---

## Potential Problems and Mitigations

1. **LLM Hallucinating Line Numbers**
   * **Problem:** The LLM might suggest a fix for a line number that does not exist or was not part of the diff. GitHub only allows inline comments on lines modified in the diff.
   * **Mitigation:** Use strict JSON output schemas. Before posting, cross-reference the returned file paths and line numbers against the parsed diff and filter invalid comments.

2. **Rate Limiting**
   * **Problem:** Hitting GitHub API or LLM provider API rate limits.
   * **Mitigation:** Implement bounded exponential backoff and retry logic in workers. Cache installation tokens and use queue retry/dead-letter handling for exhausted jobs.

3. **Webhook Timeouts**
   * **Problem:** If the LLM takes 30 seconds to reply, GitHub will time out the webhook and mark it as failed.
   * **Mitigation:** Keep the request path limited to signature verification, deduplication, and durable enqueueing. All GitHub API and LLM work belongs in workers.

4. **Security and Data Privacy**
   * **Problem:** The system processes proprietary source code.
   * **Mitigation:** Do not persist raw diffs in the queue or logs. Limit stored job data to identifiers, use secure LLM endpoints, and define a retention policy for review artifacts.

5. **Cost Spikes**
   * **Problem:** An enormous auto-generated PR, such as formatting 10,000 files, could cost a fortune in LLM tokens.
   * **Mitigation:** Implement maximum file and line thresholds. If a PR exceeds them, post a generic comment that it is too large for automated review and halt processing.
