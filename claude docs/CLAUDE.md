# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

- **Install dependencies:** `python -m pip install -r requirements.txt`
  - *Note: `pyproject.toml` is present, but `requirements.txt` is the preferred straightforward install path according to the README.*
- **Run the local dev server:** `python -m uvicorn main:app --reload --port 8000`
<<<<<<< HEAD
- **Run ngrok (for GitHub webhooks):** `ngrok http 8000 --url https://peridial-inconstantly-debbi.ngrok-free.dev`
=======
- **Run ngrok (for GitHub webhooks):** `ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000`
>>>>>>> 1e1222b (edited documentation)
- **Run tests:** `python -m pytest tests/`

## Architecture and Structure

`codin-cool` is a FastAPI-powered GitHub App that listens for Pull Request events, analyzes the diff using an LLM, posts review comments back to the PR, and emails the result. 

### High-Level Flow (`main.py` -> `reviewer.py`)

1. **`main.py` (Entry Point):** Defines the FastAPI server and the `POST /webhook` endpoint. Validates GitHub webhook requests (via `X-Hub-Signature-256`), extracts PR events (`opened`, `synchronize`), and kicks off `process_pull_request_review` as a background task.
2. **`reviewer.py` (Review Orchestrator):** Implements `process_pull_request_review`. It orchestrates the entire logic flow by combining functions from `core/`: fetching the PR diff, calling the LLM via `requests` (`_request_review`), parsing the JSON response, validating the comments, posting the review to GitHub, and triggering the email notification.

### Core Modules (`core/`)

- **`github_auth.py`:** Handles GitHub App authentication. Generates a signed JWT with the private key (`.pem`) and swaps it for an installation access token.
- **`github_api.py`:** Interacts with the standard GitHub API. Fetches the PR diff (`Accept: application/vnd.github.diff`) and creates the PR review comments.
- **`diff_parser.py`:** Validates that the comments suggested by the LLM refer to valid files and accurately anchor to lines that were *added* or modified within the PR diff (`validate_review_comments`). 
- **`emailer.py`:** Resolves the notification email for the installation and sends a generated review summary using `jinja2` templates (located in `templates/`).

### Other Utilities

- **`arch/graph.py`:** A utility script to generate a project-local Python function call graph, using `ast` and the LLM to generate optional docstrings.
- **`.env`:** Configuration requires `APP_ID`, `PRIVATE_KEY_PATH`, `GITHUB_WEBHOOK_SECRET`, `URL`, and `AI_AGENT_KEY`.
