# Model Diff Review Pipeline

This document describes the current pull-request review pipeline, the code added for it, and the configuration required to test it manually against a GitHub pull request.

## What Changed

Codin-Cool now handles the full action path after receiving an eligible GitHub pull-request webhook:

```text
GitHub pull_request webhook
  -> FastAPI verifies signature and accepts the event
  -> background review task
  -> GitHub App installation token
  -> PR diff fetch
  -> LLM structured review request
  -> changed-line validation
  -> GitHub inline PR review
  -> SMTP email with the same recommendations
```

The webhook endpoint handles only `opened` and `synchronize` actions from `pull_request` events. It verifies `X-Hub-Signature-256` before parsing the JSON body when `GITHUB_WEBHOOK_SECRET` is configured, schedules the work in a FastAPI background task, and responds with `202 Accepted`.

The review task fetches the PR diff using an installation access token, asks the configured LLM for a JSON array of `{file, line, comment}` objects, and discards any comment that does not point to an added line in that diff. Valid comments are posted through GitHub's Pull Request Reviews API as a submitted `COMMENT` review.

An email is sent only after GitHub accepts the review. The email contains the same validated recommendations and a link to the GitHub review when available.

## Relevant Modules

| File | Responsibility |
| --- | --- |
| `main.py` | Webhook validation, event filtering, metadata extraction, and background-task scheduling. |
| `reviewer.py` | LLM request, JSON parsing, comment validation, review publishing, and notification orchestration. |
| `core/github_api.py` | Fetches unified PR diffs and creates GitHub pull-request reviews. |
| `core/diff_parser.py` | Parses added lines from unified diffs and filters invalid model locations. |
| `core/emailer.py` | Resolves notification recipients and sends SMTP email. |
| `core/github_auth.py` | Creates GitHub App JWTs and caches installation access tokens. |

## Required Configuration

Start with `.env.example`. For local development, create a local `.env`; for Docker, create `docker.env`. Do not commit either file or any private key. Docker images exclude `.env` files and PEM files so secrets are not included in a built image.

### GitHub App

```dotenv
APP_ID=123456
PRIVATE_KEY_PATH=path/to/your-app.private-key.pem
GITHUB_WEBHOOK_SECRET=the_same_secret_configured_in_github
```

`PRIVATE_KEY_PATH` may be absolute or relative to the project root. For Docker, mount the key as a read-only secret and use its container path, for example:

```dotenv
PRIVATE_KEY_PATH=/run/secrets/codin-cool.pem
```

An inline `PRIVATE_KEY` is supported for legacy local setups, but a PEM file path is preferred. Do not put a raw PEM key in `.env` or `docker.env`; multi-line keys can also produce `python-dotenv` parse warnings.

### LLM

```dotenv
URL=https://your-llm-provider.example/v1/models/model:generateContent
AI_AGENT_KEY=your_llm_api_key
```

The current request format is compatible with the endpoint pattern used by `reviewer.py`: a POST body containing `contents`, with the API key appended as `?key=...`. The model must return a JSON array of review comments, or `[]` when it has no actionable findings.

### Email Recipient

GitHub Apps do not reliably expose the installation owner's private email address. Configure the intended recipient explicitly.

Use a repository mapping for normal use:

```dotenv
NOTIFICATION_EMAILS_JSON={"owner/repository":"owner@example.com"}
```

An installation-ID mapping is also supported:

```dotenv
NOTIFICATION_EMAILS_JSON={"123456":"owner@example.com"}
```

Repository mappings take precedence. For a single local installation, this fallback is available:

```dotenv
NOTIFICATION_EMAIL=owner@example.com
```

### SMTP

```dotenv
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_FROM=reviews@example.com
SMTP_USERNAME=smtp-user
SMTP_PASSWORD=smtp-password
SMTP_USE_TLS=true
```

`SMTP_USERNAME` and `SMTP_PASSWORD` are optional only for SMTP servers that do not require authentication. The mail is not sent if no recipient, `SMTP_HOST`, or `SMTP_FROM` is configured.

## GitHub App Settings

Create or update the GitHub App with these permissions:

- Pull requests: Read and write
- Contents: Read
- Metadata: Read

Subscribe the app to the **Pull request** webhook event, enable the App webhook, and install the app on the repository used for testing. Set the webhook URL to your public HTTPS endpoint, for example `https://your-tunnel-host/webhook`, and set the same webhook secret in the GitHub App settings and `GITHUB_WEBHOOK_SECRET`.

## Local Test

For local testing, expose the FastAPI service through a tunnel such as ngrok:

```powershell
<<<<<<< HEAD
ngrok http 8000 --url https://peridial-inconstantly-debbi.ngrok-free.dev
=======
ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
>>>>>>> 1e1222b (edited documentation)
```

Start the API from the project root:

```powershell
python -m uvicorn main:app --port 8000
```

The local service is available at `http://127.0.0.1:8000/` when started on port 8000.

## Docker Test

Rebuild a fresh image after source changes, then mount the private key rather than placing it in `docker.env`:

```powershell
cd C:\Lakshin\projects\codin-cool
docker rm -f codin-cool-local
docker build --no-cache -t codin-cool:pr-pipeline .
docker run --rm --name codin-cool-local -p 8000:8000 --env-file docker.env -v "${PWD}\codin-cool.pem:/run/secrets/codin-cool.pem:ro" codin-cool:pr-pipeline
```

Run ngrok separately:

```powershell
<<<<<<< HEAD
ngrok http 8000 --url https://peridial-inconstantly-debbi.ngrok-free.dev
=======
ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
>>>>>>> 1e1222b (edited documentation)
```

Do not test with a stale `codin-cool` image. The current pipeline accepts the webhook in `main.py` and obtains the installation token inside `reviewer.py`.

## Manual PR Test

1. Configure `.env` for a local run or `docker.env` for Docker, using the values above.
2. Start the API or a freshly built Docker container and start the HTTPS tunnel.
3. Set the GitHub App webhook URL to the tunnel URL ending in `/webhook`.
4. Confirm the GitHub App is installed on the target repository and Recent Deliveries shows successful webhook POSTs.
5. Create a feature branch, make a small code change, push it, and open a pull request.
6. Confirm the application logs show an accepted `opened` event and a completed review task.
7. Inspect the pull request for inline comments from the GitHub App.
8. Confirm the configured recipient receives the recommendation email.
9. Push another commit to the same PR to test the `synchronize` event.

## Expected Behavior

A successful review produces these effects:

- GitHub receives `202 Accepted` quickly for the webhook.
- The LLM response is parsed as JSON.
- Only comments attached to newly added lines are retained.
- GitHub receives one submitted inline review containing those valid comments.
- SMTP sends one email containing those same comments.

No GitHub review or email is produced when the model returns no comments, returns malformed JSON, or proposes only lines that are not added in the PR. An email is also not sent if GitHub rejects the review. Closing, merging, and reopening a PR do not trigger the current review pipeline.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| GitHub does not reach the service | Confirm the tunnel is running and the GitHub App webhook URL ends with `/webhook`. |
| Webhook is ignored | Confirm the event is `pull_request`, the action is `opened` or `synchronize`, and the signature secret matches. |
| GitHub authentication fails | Confirm `APP_ID`, the private key, and the app installation are correct. Prefer `PRIVATE_KEY_PATH`. |
| No PR comments | Check the LLM URL/key, response JSON shape, and whether returned line numbers are added lines in the diff. |
| Email is not sent | Check recipient mapping, `SMTP_HOST`, `SMTP_FROM`, SMTP credentials, and the application log. GitHub must accept the review first. |
| Duplicate comments after a retry | This is a current limitation; delivery and review idempotency are part of the later scalability phase. |

## Current Scope and Follow-up Work

This milestone completes the in-process PR review and email action flow. The architecture document's scalability work is intentionally not implemented yet:

- FastAPI `BackgroundTasks` is not a durable queue.
- Delivery deduplication and reviewed-head-SHA idempotency are not stored.
- Large-diff file and hunk chunking is not implemented.
- Retry queues, dead-letter handling, and worker scaling are not implemented.
- Recipient mappings are environment configuration, not installation onboarding data in a database.

Those concerns should be addressed before treating the pipeline as production-scale infrastructure.
