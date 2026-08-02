# Model Diff Review Pipeline

Codin-Cool reviews pull requests after receiving `pull_request` webhooks with an `opened` or `synchronize` action. The webhook returns `202 Accepted`, then a background task fetches the PR diff, asks the configured LLM for JSON comments, validates every suggested file and line against added diff lines, posts a GitHub inline review, and emails the same validated recommendations through SMTP.

## Required Configuration

Create `docker.env` from `.env.example`. Do not put a raw PEM key in this file.

```dotenv
APP_ID=123456
PRIVATE_KEY_PATH=/run/secrets/codin-cool.pem
GITHUB_WEBHOOK_SECRET=the_same_secret_configured_in_github
URL=https://your-llm-provider.example/v1/models/model:generateContent
AI_AGENT_KEY=your_llm_api_key
NOTIFICATION_EMAILS_JSON={"owner/repository":"owner@example.com"}
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_FROM=reviews@example.com
SMTP_USERNAME=smtp-user
SMTP_PASSWORD=smtp-password
SMTP_USE_TLS=true
```

GitHub App requirements:

- Pull requests: Read and write
- Contents: Read
- Metadata: Read
- Subscribe to the **Pull request** event
- Enable the App webhook and install the App on the repository under test
- Set the webhook URL to `https://peridial-inconstantly-debbi.ngrok-free.dev/webhook`

GitHub Apps do not expose an installation owner's private email reliably. `NOTIFICATION_EMAILS_JSON` explicitly maps a repository or installation ID to the recipient. A repository key takes precedence.

## Docker Test

Docker images now exclude `.env` files and PEM files. This prevents accidental secret inclusion in a built image. Rebuild a fresh image after source changes:

```powershell
cd C:\Lakshin\projects\codin-cool
docker rm -f codin-cool-local
docker build --no-cache -t codin-cool:pr-pipeline .
docker run --rm --name codin-cool-local -p 8000:8000 --env-file docker.env -v "${PWD}\codin-cool.pem:/run/secrets/codin-cool.pem:ro" codin-cool:pr-pipeline
```

Run ngrok separately:

```powershell
ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
```

Do not run the old `codin-cool` image without rebuilding it. If the logs contain `Received webhook action` followed by token creation in `main.py`, that is the old code. The current pipeline accepts the webhook in `main.py` and gets the installation token inside `reviewer.py`.

## Manual PR Test

1. Start the fresh Docker container and ngrok tunnel.
2. Confirm the GitHub App's Recent Deliveries page shows successful POSTs to `/webhook`.
3. Open a new PR or push a commit to an open PR. These trigger `opened` and `synchronize`.
4. Confirm the container logs show `Accepted opened event` or `Accepted synchronize event`.
5. Confirm inline review comments appear in GitHub.
6. Confirm the mapped recipient receives the recommendation email.

Closing, merging, and reopening a PR do not trigger the current review pipeline. The current implementation also does not yet provide a durable queue, delivery deduplication, persisted review idempotency, or large-diff chunking; these belong to the planned scalability phase.