# Codin-Cool Architecture Design

This document outlines a scalable architecture for the Codin-Cool AI Code Reviewer SaaS, addressing the challenges of handling large pull requests, maintaining responsiveness, and ensuring high code review quality.

## High-Level Architecture

The architecture is divided into three main layers: **Ingestion**, **Processing**, and **Action**.

### 1. Ingestion Layer
*   **API Gateway / Webhook Receiver (FastAPI):** Receives incoming webhooks from GitHub.
*   **Responsibilities:**
    *   Validate the `X-Hub-Signature-256` to ensure the request is genuinely from GitHub.
    *   Extract essential metadata (repo, owner, PR number, installation ID).
    *   **Crucial Step:** Immediately acknowledge the webhook with a `200 OK` response. GitHub expects a response within 10 seconds.
    *   Push the extracted payload to a Message Queue.(remaining , others done)

### 2. Processing Layer (Asynchronous)
*   **Message Queue (e.g., Redis + Celery, RabbitMQ, or AWS SQS):** Decouples webhook ingestion from the heavy LLM processing. This allows the system to scale horizontally by adding more workers if there's a spike in PR activity.
*   **Worker Nodes:**
    *   Consume PR events from the queue.
    *   Fetch the Installation Access Token (from a Token Cache or generate a new one).
    *   Fetch the PR Diff via GitHub API.
    *   **Diff Parsing & Chunking Module** (See below).
    *   **LLM Orchestrator:** Sends prompts to the LLM and aggregates responses.

### 3. Action Layer
*   **GitHub Commenter:** Takes the structured output from the LLM, maps it back to specific files and line numbers in the PR, and posts the review using the GitHub PR Reviews API.

---

## Handling Large Diffs (Chunking Strategy)

LLMs have strict context window limits. A large PR will easily exceed these limits or degrade the model's performance/focus. We need a robust chunking strategy.

### Chunking Levels:
1.  **File-Level Chunking (Default):** Process the diff file by file. This is the most logical boundary for code review. We iterate through the parsed diff and send each file's diff to the LLM independently.
2.  **Hunk/Function-Level Chunking (Fallback):** If a single file's diff is still too large (e.g., a massive refactor in one file), we parse the diff hunks and chunk them logically, aiming to keep related functions/blocks together.
3.  **Excluded Files:** Ignore lockfiles (`package-lock.json`, `poetry.lock`), generated assets, or minified files, as reviewing them wastes tokens and provides no value.

### Context Preservation:
When chunking, the LLM loses global context. To mitigate this:
*   Pass a short summary of the PR title and body along with every chunk.
*   (Advanced) Use an LLM to generate a high-level summary of the entire PR first, and inject that summary into the prompt for each chunk.

---

## Potential Problems & Mitigations

1.  **LLM Hallucinating Line Numbers:**
    *   *Problem:* The LLM might suggest a fix for a line number that doesn't exist or wasn't part of the diff (GitHub only allows inline comments on lines modified in the diff).
    *   *Mitigation:* Use strict JSON output schemas for the LLM. Before posting to GitHub, cross-reference the LLM's returned file paths and line numbers against the parsed diff. Filter out invalid comments.

2.  **Rate Limiting:**
    *   *Problem:* Hitting GitHub API or LLM Provider API rate limits.
    *   *Mitigation:* Implement exponential backoff and retry logic in the Worker nodes. Use a Redis cache for Installation Tokens to avoid unnecessary GitHub Auth calls.

3.  **Webhook Timeouts:**
    *   *Problem:* If the LLM takes 30 seconds to reply, GitHub will timeout the webhook and mark it as failed.
    *   *Mitigation:* Decouple ingestion and processing using the Message Queue as described above.

4.  **Security & Data Privacy:**
    *   *Problem:* We are processing proprietary source code.
    *   *Mitigation:* Ensure zero data retention of diffs in databases/logs after processing is complete. Use secure, enterprise-grade endpoints for LLMs that guarantee data is not used for training.

5.  **Cost Spikes:**
    *   *Problem:* An enormous auto-generated PR (e.g., formatting 10,000 files) could cost a fortune in LLM tokens.
    *   *Mitigation:* Implement a "Max Lines" or "Max Files" threshold. If a PR exceeds this, post a generic comment: *"PR is too large for automated review."* and halt processing.
