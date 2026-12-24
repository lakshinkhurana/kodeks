# KODEKS

> **Context-Aware, Reconstructive Code Review Engine for GitHub**

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**KODEKS** is an event-driven GitHub App that conducts context-aware, automated code reviews on pull requests. Unlike traditional AI review tools that evaluate code diffs in isolation, KODEKS combines **AST-based static code analysis** with **large language models (Google Gemini)** to provide architecturally grounded feedback, automated inline GitHub comments, and maintainer notification digests.

[Walk through a Kodeks review across two Python files](https://lakshin-khurana.vercel.app/projects/kodeks/) and toggle between the suggested fix and the calling code. Visit the [Kodeks AI code review landing page](https://lakshinkhurana.github.io/kodeks/).

See [review data handling](docs/data-handling.md) before enabling reviews, especially for private repositories.

---

## System Architecture & Pipeline

KODEKS operates on an asynchronous, event-driven pipeline designed for sub-second webhook ingestion, resilient background execution, and strict hallucination filtering.

```mermaid
flowchart TD
    GH[GitHub Webhook Event] -->|Direct HMAC-SHA256 /webhook| API[FastAPI Webhook Gateway]
    GH -->|Optional Edge /webhook| EDGE["Cloudflare Worker and Queue"]
    EDGE -->|KODEKS_RELAY_SECRET /webhook/relay| API
    EDGE -->|Immediate 202 Accepted| GH
    API -->|Immediate 202 Accepted| GH
    API -->|Async Background Task| WORKER[Review Pipeline Worker]

    subgraph Auth & Extraction
        WORKER --> AUTH[GitHub App JWT Auth]
        AUTH -->|Installation Access Token| GH_API[GitHub REST API]
        GH_API -->|Fetch PR Diff| DIFF[Diff Parser]
        DIFF -->|Changed Files & Line Bounds| VALID[Diff Line Validator]
    end

    subgraph Architectural Context Engine
        DIFF -->|Changed Files| SOT_QUERY[SOT Store Query]
        REPO_AST[Repository AST & Call Graph] -->|Static Analysis| SOT_STORE[(Source of Truth Store)]
        SOT_STORE -->|Impacted Regions & Upstream Callers| SOT_QUERY
        SOT_QUERY -->|Bounded Context Snippet| PROMPT_BUILDER[Prompt Assembler]
    end

    subgraph LLM & Validation
        DIFF -->|Patch Data| PROMPT_BUILDER
        PROMPT_BUILDER -->|Diff + Architectural Context| LLM[Google Gemini API]
        LLM -->|Structured JSON Review| PARSER[Comment Parser]
        PARSER --> VALID
        VALID -->|Prune Hallucinations & Invalid Lines| CLEAN_COMMENTS[Validated Comments]
    end

    subgraph Dispatch
        CLEAN_COMMENTS -->|Submit Inline Review| GH_REVIEW[GitHub PR Review API]
        CLEAN_COMMENTS -->|Maintainer Digest| EMAIL[SMTP Email Notifier]
    end
```

---

## How It Works

### 1. Webhook Ingestion & Cryptographic Authentication
* **FastAPI Gateway (`main.py`):** Receives GitHub webhook events (`pull_request: opened, synchronize`). Validates payload authenticity using HMAC-SHA256 signature verification (`X-Hub-Signature-256`).
* **Non-blocking Dispatch:** Accepts verified GitHub events into the review queue before responding with HTTP `202 Accepted`.
* **JWT Token Exchange (`core/github_auth.py`):** Generates short-lived RS256 JWT tokens using the GitHub App's private `.pem` key to obtain scoped installation access tokens.

For deployments that buffer deliveries ahead of Render cold starts, an optional Cloudflare Worker relay (`edge/`) accepts `POST /webhook` with its own `GITHUB_WEBHOOK_SECRET`, queues compact event metadata, and returns HTTP `202` before forwarding signed metadata with `KODEKS_RELAY_SECRET` to FastAPI `POST /webhook/relay`. That relay path requires `KODEKS_QUEUE_MONGODB_URI` on Render while direct `POST /webhook` stays active for fallback or rollback. See [edge/README.md](edge/README.md) for deployment, verification, and rollback steps.

The service runs two jobs at a time across reviews and default-branch indexing. Set `KODEKS_QUEUE_MONGODB_URI` to enable the durable review queue. It uses the URI's database, or `kodeks` by default, and stores job identifiers and status in `review_jobs`. It retries transient GitHub read and model failures up to three total attempts and retains terminal jobs for seven days. Use a dedicated database user with access to that database.

Without that URI, the queue holds up to 100 waiting jobs in memory. Pending in-memory jobs can be lost on restart. A full queue or storage outage returns HTTP 503. GitHub records failed deliveries and [requires explicit redelivery](https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries).

The Cloudflare Worker independently checks Render `/healthz` then `/review-healthz` every five minutes. GitHub Actions (`.github/workflows/render-health.yml`) serves as a separate backup health monitor and failure notification channel via Worker `/backend/healthz` and `/backend/review-healthz` URLs in `lakshinkhurana/kodeks` (with `KODEKS_RENDER_URL` fallback on forks). `/review-healthz` reports degraded health for 80 or more waiting jobs, a review failure in the past 20 minutes, or a queue storage outage. Uptime is not guaranteed, and GitHub does not report every Cloudflare check failure. See [edge/README.md](edge/README.md) for Worker health routing, scheduling limits, and probe rollback via `KODEKS_HEALTH_BASE_URL`, and use Cloudflare Cron Events, workflow runs, and Render logs to investigate failures.

Reviews post advisory comments by default. Set `KODEKS_ALLOW_BOT_APPROVALS=true` to opt into formal approvals for clean reviews with repository context. See [review data handling](docs/data-handling.md) before enabling the app on private repositories.

### 2. Static Analysis & Source of Truth (SOT)
Generic AI reviewers hallucinate architectural impact because they only see the diff chunk. KODEKS features an **AST-driven Source of Truth (SOT) engine** (`arch/sot/`):
* **Deterministic AST Indexing:** Parses repository source code with Python's native `ast` module to identify functions, methods, classes, type signatures, and docstrings.
* **Call Graph Resolution:** Traces inter-procedural function dependencies and call sites across modules.
* **Topological Region Clustering:** Clusters interrelated modules into dependency regions and tracks external upstream callers.
* **Bounded Context Projection:** When a PR modifies a file, the SOT identifies *only* the directly impacted regions and upstream callers, injecting a strictly bounded snippet (e.g., max 5 regions, 15 callers) into the model prompt.

### 3. LLM Reasoning & Strict Schema Enforcement
* **Prompt Assembly (`reviewer.py`):** Combines the code diff with the repository's architectural context, guiding Google Gemini to focus on logic flaws, security vulnerabilities, edge cases, and breaking changes.
* **Structured JSON Output:** Demands machine-readable JSON responses specifying exact filenames, target lines, and actionable commentary.

### 4. Hallucination Guardrails & Diff Line Mapping
* **Line Validation (`core/diff_parser.py`):** LLMs frequently suggest comments on unchanged or non-existent lines. KODEKS inspects the unified diff and cross-checks every candidate comment against the physically added/modified lines on the `RIGHT` side of the diff hunk.
* **Automatic Discard:** Any comment addressing unchanged lines, deleted lines, or incorrect files is discarded prior to submission.

### 5. Multi-Channel Feedback Delivery
* **Inline GitHub Reviews (`core/github_api.py`):** Formats validated comments into official GitHub PR inline comments and posts them in a single batch review (`EVENT: COMMENT`).
* **Maintainer Notification Digests (`core/emailer.py`):** Transmits an HTML/plain-text summary of findings directly to repository maintainers via SMTP.

---

## Key Engineering Highlights

* **Resilient Failsafe Design:** The SOT architectural enrichment is strictly **best-effort**. If the graph is missing, stale, or encountering an indexing error, the review pipeline gracefully falls back to diff-only analysis without crashing.
* **Zero-Leak Secret Management:** Cryptographic private keys and webhook secrets are isolated via environment variables and excluded from version control.
* **Deterministic & Reproducible:** Eliminates non-deterministic graph bloat by using AST content hashing (`sha256`) and structured provenance records (`ast` vs `model`).
* **Comprehensive Test Suite:** Fully verified with unit tests covering diff chunk parsing, AST symbol extraction, JSON persistence, GitHub API review creation, and SMTP dispatch.

---

## Tech Stack

* **Backend & Web:** Python 3.10+, FastAPI, Uvicorn, HTTPX, Pydantic
* **Static Analysis:** Python `ast` parser, custom inter-module call-graph analyzer
* **AI & LLM:** Google Gemini API
* **Security & Auth:** PyJWT, Cryptography (RS256), HMAC (SHA256)
* **Integrations:** GitHub Apps REST API v3, SMTP (smtplib)
* **Testing:** Python `unittest`, `unittest.mock`

---

## Directory Structure

```text
kodeks/
├── arch/
│   ├── graph.py             # AST parsing & static call-graph builder
│   └── sot/                 # Source of Truth (SOT) engine
│       ├── indexer.py       # Deterministic repository AST indexer
│       ├── models.py        # Symbol facts, dependency edges & regions
│       ├── store.py         # Document store for graph persistence
│       └── verifier.py      # Bounded architectural prompt builder
├── core/
│   ├── diff_parser.py       # Unidiff parser & inline comment validator
│   ├── emailer.py           # Multi-recipient SMTP notification delivery
│   ├── github_api.py        # GitHub PR diff retrieval & review submission
│   └── github_auth.py       # GitHub App JWT creation & installation tokens
├── docs/                    # Architectural plans and specifications
├── tests/                   # Automated test suite (Diff, Graph, SOT, Reviewer)
├── main.py                  # FastAPI application & webhook entry point
├── reviewer.py              # Review orchestrator & Gemini integration
├── requirements.txt         # Production dependencies
└── .env.example             # Environment configuration template
```

---

## Local Development Setup

### 1. Prerequisites
* Python 3.10 or higher
* A registered [GitHub App](https://docs.github.com/en/apps/creating-github-apps) with:
  * **Repository Permissions:** Pull requests (`Read and write`), Contents (`Read-only`), Metadata (`Read-only`)
  * **Webhook Subscriptions:** `Pull request`
* [ngrok](https://ngrok.com/) (or Cloudflare Tunnel) to expose your local server to GitHub webhooks

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/lakshinkhurana/kodeks.git
cd kodeks

# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Environment Configuration
Copy the example environment file:
```bash
cp .env.example .env
```

Configure the following variables in `.env`:
```ini
# GitHub App Configuration
APP_ID=123456
PRIVATE_KEY_PATH=secrets/your-app.private-key.pem
GITHUB_WEBHOOK_SECRET=your_webhook_secret

# AI Agent Configuration
AI_AGENT_KEY=your_api_key
AI_AGENT_URL=your_api_url

# Email Notifications (Optional)
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_FROM=reviews@example.com
SMTP_USERNAME=your_username
SMTP_PASSWORD=your_password
NOTIFICATION_EMAIL=maintainer@example.com
```

### 4. Running the Server
Start the development server with Uvicorn:
```bash
python3 -m uvicorn main:app --reload --port 8000
```

In a separate terminal, expose the server using ngrok:
```bash
ngrok http 8000
```
Update your GitHub App's **Webhook URL** to `https://<your-ngrok-subdomain>.ngrok-free.app/webhook`.

---

## Running Automated Tests

Run the complete test suite:
```bash
python3 -m unittest discover -s tests -p "test_*.py" -v
```

---

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
