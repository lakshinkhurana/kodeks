codin-cool
==========

codin-cool is an AI-powered code review SaaS that integrates with GitHub via a GitHub App. It listens for Pull Request events, analyzes the diff with an LLM, and (in later phases) posts review comments back to the PR.

Right now, Phase 1 focuses on authenticating as the GitHub App and fetching the raw PR diff. This README explains how to run the service locally and test the full webhook → GitHub → diff flow.

---

Local Setup
-----------

### 1. Prerequisites

- Python 3.10+ installed and available as `python`
- A GitHub App already created with:
  - Permissions: Pull Requests (read/write), Contents (read), Metadata (read)
  - Subscribed to **Pull Request** events
  - Installed on a test repo (e.g. `lakshinkhurana/test-repo`)
- `ngrok` (or similar) installed for exposing your local FastAPI server to GitHub

### 2. Clone and install dependencies

In a shell:

```bash
cd c:\Lakshin\projects
git clone <this-repo> codin-cool  # or open the existing directory
cd codin-cool

# Install dependencies
python -m pip install -r requirements.txt
```

> Note: A `pyproject.toml` is also present if you prefer Poetry, but the simplest path is `python -m pip install -r requirements.txt`.

### 3. Configure environment variables

Create a `.env` file based on `.env.example`:

```bash
cd c:\Lakshin\projects\codin-cool
copy .env.example .env
```

Then open `.env` and set:

- `APP_ID`: The numeric App ID from your GitHub App settings
- `PRIVATE_KEY_PATH`: Path to your GitHub App `.pem` private key file
  - This can be absolute (e.g. `C:\Users\you\keys\codin-cool.private-key.pem`)
  - Or relative to the project root (e.g. `secrets/codin-cool.private-key.pem`)
- (Optional) `GITHUB_WEBHOOK_SECRET`: If you configured a webhook secret on the GitHub App, set the same value here so signatures can be verified.

> Important: The `.pem` file and `.env` are already ignored by `.gitignore`. Never commit them.

---

Running the FastAPI App
-----------------------

From the project root:

```bash
cd c:\Lakshin\projects\codin-cool
python -m uvicorn main:app --reload --port 8000
```

You should see Uvicorn start and listen on `http://127.0.0.1:8000`.

The only exposed route right now is:

- `POST /webhook` — GitHub will hit this with Pull Request events.

---

Expose the Webhook with ngrok
-----------------------------

In a separate terminal, start ngrok to tunnel your local server:

```bash
<<<<<<< HEAD
ngrok http 8000 --url https://peridial-inconstantly-debbi.ngrok-free.dev
=======
ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
>>>>>>> 1e1222b (edited documentation)
```

Copy the HTTPS URL that ngrok prints, for example:

```text
https://your-static-subdomain.ngrok.io
```

You will use this as the base for the GitHub webhook URL.

---

Configure the GitHub App Webhook
--------------------------------

In your GitHub App settings:

1. Set **Webhook URL** to:
   - `https://your-static-subdomain.ngrok.io/webhook`
2. If you use a webhook secret:
   - Set **Webhook secret** to some strong string
   - Put the *same* value in `GITHUB_WEBHOOK_SECRET` in your `.env`
3. Ensure the app is **installed** on your test repo (e.g. `lakshinkhurana/test-repo`).

The app should already be subscribed to **Pull Request** events.

---

How Phase 1 Works
-----------------

The request flow is:

1. **GitHub** sends a `POST /webhook` webhook to codin-cool when a PR is **opened** or **synchronized**.
2. **`main.py`**:
   - Reads the raw request body.
   - Optionally verifies `X-Hub-Signature-256` against `GITHUB_WEBHOOK_SECRET`.
   - Parses the JSON payload.
   - Ignores events where `action` is not `\"opened\"` or `\"synchronize\"`.
   - Extracts:
     - `installation.id`
     - `repository.full_name` (owner/repo)
     - `pull_request.number`
3. **`core/github_auth.py`**:
   - Builds a GitHub App JWT from `APP_ID` + the `.pem` private key.
   - Calls `POST /app/installations/{installation_id}/access_tokens` to obtain an **installation access token**.
4. **`core/github_api.py`**:
   - Calls `GET /repos/{owner}/{repo}/pulls/{pull_number}` with:
     - `Authorization: Bearer <installation_token>`
     - `Accept: application/vnd.github.diff`
   - Returns the raw diff text.
5. **`main.py`** prints the diff to the terminal and always returns `200 OK` to GitHub.

Later phases will send this diff to an LLM, parse structured comments, and post them back to the PR.

---

Testing the End-to-End Workflow
-------------------------------

With everything running:

1. Ensure:
   - Uvicorn is running: `python -m uvicorn main:app --reload --port 8000`
   - ngrok is running and pointing to port 8000
   - Your GitHub App is configured with the ngrok URL + `/webhook`
2. Go to your test repo (e.g. `lakshinkhurana/test-repo`) and:
   - **Create a new branch**
   - Make some code changes
   - **Open a Pull Request** targeting the default branch
3. Watch the terminal where Uvicorn is running.
   - You should see the raw diff printed, starting with lines like:

```text
diff --git a/...
index ...
--- a/...
+++ b/...
@@ -1,4 +1,6 @@
...
```

4. Make another commit on the PR branch and push it.
   - GitHub will send a `synchronize` event.
   - You should again see the new diff printed.

If you see the diffs printed, Phase 1 is working correctly.

---

Troubleshooting
---------------

- **No webhook hits / nothing printed**
  - Check that ngrok is running and the URL in the GitHub App matches `https://.../webhook`.
  - Confirm the app is installed on the repo where you opened the PR.
  - Check the **Recent Deliveries** section in your GitHub App’s webhook settings for errors.

- **Signature verification failures**
  - If you set a webhook secret in GitHub, ensure `GITHUB_WEBHOOK_SECRET` in `.env` is exactly the same.
  - To temporarily disable verification for local dev, remove `GITHUB_WEBHOOK_SECRET` from `.env` (the code will skip verification when the secret is not set).

- **Auth errors / 401 from GitHub**
  - Double-check `APP_ID` and `PRIVATE_KEY_PATH` in `.env`.
  - Confirm the `.pem` file matches the current private key for your GitHub App.

- **Import errors / module not found**
  - Ensure you’re running commands from the project root (`c:\Lakshin\projects\codin-cool`).
  - Confirm dependencies are installed: `python -m pip install -r requirements.txt`.

Once this Phase 1 flow is stable, the next step is wiring the fetched diff into an LLM pipeline and posting structured review comments back to GitHub.
PR Reviews and Email Notifications
----------------------------------

On `pull_request` events with an `opened` or `synchronize` action, Codin-Cool now acknowledges the webhook with `202 Accepted` and runs the review in a FastAPI background task. The task fetches the diff, asks the LLM for JSON comments, accepts comments only when their file and line correspond to an added line, and posts the result as a GitHub pull-request review.

Recommendation emails are sent only after GitHub accepts that review. GitHub Apps cannot reliably retrieve an installation owner's private email address, so configure the recipient explicitly. `NOTIFICATION_EMAILS_JSON` is a JSON object keyed by either `owner/repository` or installation ID; repository keys take precedence. `NOTIFICATION_EMAIL` is a single-recipient fallback for local development.

Configure SMTP with `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_USE_TLS`. The `.env.example` file contains the complete setup template. This mapping is intentionally configuration-based for the current milestone; installation onboarding and durable storage belong in the later scalability phase.
