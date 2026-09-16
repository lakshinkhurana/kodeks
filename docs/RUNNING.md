# Running KODEKS: Complete Setup & Execution Guide

This document provides step-by-step instructions to configure, run, and verify the KODEKS Reconstructive Code Review Engine across backend, frontend, database, and GitHub integrations.

---

## 1. System Architecture Overview

```
GitHub (PR/Push Webhooks)
           │
           ▼
    ngrok / Reverse Proxy (Port 8000)
           │
           ▼
    FastAPI Backend (`main.py`)
     ├── Review Pipeline (`reviewer.py`)
     │    ├── SOT AST Indexer (`arch/sot/indexer.py`)
     │    ├── Source of Truth Store (`arch/sot/store.py`)
     │    └── LLM Review Engine (`core/llm_client.py`)
     └── Emailer Notification (`core/emailer.py`)
           │
           ▼
    MongoDB NoSQL Database (Port 27017)
     ├── `repositories`
     ├── `symbols`
     ├── `edges`
     ├── `regions`
     └── `hypotheses`

React + Vite Frontend (`frontend/`) -> Port 5173
```

---

## 2. Prerequisites

Ensure you have the following installed on your host system:

- **Python 3.12+**
- **Node.js 18+** and **npm**
- **MongoDB 6.0+** (or Docker for running MongoDB)
- **ngrok** (or cloudflared / alternative tunnel)
- A registered **GitHub App** with:
  - Repository permissions: `Pull requests: Read & write`, `Contents: Read`
  - Subscribed events: `Pull request`, `Push`
  - Downloaded `.pem` private key

---

## 3. Environment Configuration (`.env`)

Copy the example environment template to `.env` in the repository root:

```bash
cp .env.example .env
```

Edit `.env` and fill in the required variables:

```dotenv
# ==========================================
# 1. GitHub App Credentials
# ==========================================
APP_ID=123456
# Path to your downloaded GitHub App RSA private key file:
PRIVATE_KEY_PATH=codin-cool.pem
# Alternatively, specify literal key string:
# PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----"

# Webhook secret configured in your GitHub App settings:
GITHUB_WEBHOOK_SECRET=your_github_webhook_secret

# ==========================================
# 2. LLM Provider
# ==========================================
URL=https://your-llm-provider.example/v1/models/model:generateContent
AI_AGENT_KEY=your_llm_api_key

# ==========================================
# 3. NoSQL Database (MongoDB)
# ==========================================
MONGODB_URI=mongodb://localhost:27017
MONGODB_DATABASE=kodeks
# Optional connection timeout in milliseconds (default: 5000):
# MONGODB_TIMEOUT_MS=5000

# Note: If MONGODB_URI is omitted or empty, the backend automatically uses an
# in-memory NoSQL engine (mongomock) for ephemeral local testing.

# ==========================================
# 4. Email Notifications (Optional)
# ==========================================
# Recipient mapping per repository or installation ID:
NOTIFICATION_EMAILS_JSON={"owner/repo":"developer@example.com"}
# Or a global fallback:
NOTIFICATION_EMAIL=developer@example.com

# SMTP Server Details:
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_FROM=reviews@example.com
SMTP_USERNAME=your-email@gmail.com
SMTP_PASSWORD=your-app-password
SMTP_USE_TLS=true
```

---

## 4. Database Setup & Migration

### Option A: Running MongoDB via Docker (Recommended)
```bash
docker run -d \
  --name kodeks-mongo \
  -p 27017:27017 \
  -v kodeks_mongo_data:/data/db \
  mongo:latest
```

### Option B: Running MongoDB via System Service (Linux)
```bash
sudo systemctl start mongod
sudo systemctl status mongod
```

### Option C: In-Memory Mode (No Installation Required)
If `MONGODB_URI` is left unset in `.env`, KODEKS uses `mongomock` in-memory storage automatically for local development and test runs.

### One-Time Migration (If migrating from legacy files)
To import any legacy JSON datastores into your active MongoDB instance:
```bash
source venv/bin/activate
python -m arch.sot.migrate_json_to_nosql
```

---

## 5. Starting the Backend Server

1. **Activate Virtual Environment**:
   ```bash
   source venv/bin/activate
   ```

2. **Install / Update Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Launch the FastAPI Uvicorn Server**:
   ```bash
   python3 -m uvicorn main:app --reload --port 8000
   ```

The backend server is now listening at `http://localhost:8000`.
- API endpoint: `http://localhost:8000`
- Webhook endpoint: `http://localhost:8000/webhook`

---

## 6. Starting the Frontend (KODEKS UI)

In a separate terminal window:

1. **Navigate to the frontend directory**:
   ```bash
   cd frontend
   ```

2. **Install Node dependencies**:
   ```bash
   npm install
   ```

3. **Start the Vite development server**:
   ```bash
   npm run dev
   ```

4. **Access the Frontend**:
   Open [http://localhost:5173](http://localhost:5173) in your browser.

---

## 7. Connecting GitHub Webhooks to Localhost

Because GitHub needs to deliver webhook POST requests to your server, expose port 8000 via a secure tunnel.

1. **Start ngrok**:
   ```bash
   ngrok http 8000
   ```
   *(Or if you have a reserved ngrok domain)*:
   ```bash
   ngrok http --url=your-domain.ngrok-free.dev 8000
   ```

2. **Configure GitHub App Settings**:
   - Go to **GitHub Settings** → **Developer Settings** → **GitHub Apps** → Select your App.
   - Set **Webhook URL** to:
     ```
     https://your-ngrok-domain.ngrok-free.dev/webhook
     ```
   - Set **Webhook secret** to the same string as `GITHUB_WEBHOOK_SECRET` in your `.env`.
   - Verify that **Active** is checked.
   - Under **Permissions & events**, subscribe to:
     - **Pull request** (triggers automated review on open/sync)
     - **Push** (triggers background SOT AST indexing on default branch push)

---

## 8. Verification & Validation

### Run the Backend Automated Test Suite
Ensure all components (AST indexing, NoSQL store, PR review pipeline, webhooks) pass:
```bash
venv/bin/python -m unittest discover tests
```
*Expected result:* 28 tests passing (`OK`).

### Test the Webhook Signature Verification
Send a simulated unsigned webhook request:
```bash
curl -i -X POST http://localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: ping" \
  -d '{"zen": "Practicality beats purity."}'
```
*Expected response:* `{"status":"ignored"}` or `202 Accepted` depending on whether `GITHUB_WEBHOOK_SECRET` is set.

---

## 9. Quick Startup Cheat-Sheet

To spin up everything quickly in 3 terminals:

| Terminal | Command | Purpose |
|---|---|---|
| **Terminal 1** | `source venv/bin/activate && uvicorn main:app --reload --port 8000` | Backend API & Webhook handler |
| **Terminal 2** | `cd frontend && npm run dev` | React / Vite UI on port 5173 |
| **Terminal 3** | `ngrok http 8000` | Expose webhook listener to GitHub |

---

## 10. Troubleshooting

| Issue | Cause | Fix |
|---|---|---|
| `401 Unauthorized` on installation token | Wrong `APP_ID` or invalid `.pem` private key | Check `.env` `APP_ID` matches GitHub App ID, ensure `PRIVATE_KEY_PATH` points to the correct `.pem` file. |
| `DatabaseConnectionError: Configured MongoDB database is unreachable` | MongoDB service is down or wrong `MONGODB_URI` | Start MongoDB (`docker start kodeks-mongo` or `sudo systemctl start mongod`). Or clear `MONGODB_URI` to use in-memory testing engine. |
| Webhook ignored with `Webhook signature verification failed` | Mismatched secret between GitHub and `.env` | Verify `GITHUB_WEBHOOK_SECRET` in `.env` matches the secret in GitHub App settings. |
| `SOT unavailable for <repo>` in logs | No local checkout or repository access token | Ensure the GitHub App is installed on the target repository, or test with a local repository clone. |
