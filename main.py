import hashlib
import hmac
import json
import logging
import os

#ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
#docker run -p 8000:8000 codin-cool
#now todo is 5 and 6 and then continue with architecture.md

from dotenv import load_dotenv
from fastapi import FastAPI, Request , BackgroundTasks
from fastapi.templating import Jinja2Templates

from core.github_api import fetch_pr_diff
from core.github_auth import get_installation_token
from reviewer import sendRequest

templates = Jinja2Templates(directory="templates")

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

    
def _verify_webhook_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify X-Hub-Signature-256. Returns True if valid or if no secret (skip verification)."""
    if not secret:
        return True
    if not signature_header or not body:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = signature_header.removeprefix("sha256=")
    computed = hmac.new(
        secret.encode(),
        body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(computed, expected)


@app.post("/webhook")
async def webhook(request: Request , background_tasks : BackgroundTasks):
    logger.info(f"Received webhook action: {request}")
    body = await request.body()
    payload = json.loads(body) if body else {}

    # Always return 200 so GitHub does not retry
    action = payload.get("action")
    if action not in ("opened", "synchronize"):
        return {"status": "ok"}

    webhook_secret = os.getenv("GITHUB_WEBHOOK_SECRET")
    sig = request.headers.get("X-Hub-Signature-256")
    if not _verify_webhook_signature(body, sig, webhook_secret or ""):
        logger.warning("Webhook signature verification failed")
        return {"status": "ok"}

    installation = payload.get("installation") or {}
    installation_id = installation.get("id")
    repository = payload.get("repository") or {}
    full_name = repository.get("full_name", "")
    pull_request = payload.get("pull_request") or {}
    pr_number = pull_request.get("number")

    if installation_id is None or not full_name or pr_number is None:
        logger.warning("Webhook missing installation_id, repository.full_name, or pull_request.number")
        return {"status": "ok"}

    parts = full_name.split("/", 1)
    owner, repo = (parts[0], parts[1]) if len(parts) == 2 else ("", "")

    if not owner or not repo:
        logger.warning("Invalid repository full_name: %s", full_name)
        return {"status": "ok"}

    try:
        token = get_installation_token(installation_id)
    except Exception as e:
        logger.exception("Failed to get installation token: %s", e)
        return {"status": "ok"}

    diff = fetch_pr_diff(token, owner, repo, pr_number)
    if diff:
        print(diff)
        print("\n\nSending for review")
        background_tasks.add_task(sendRequest, token, owner, repo, pr_number)
        return {"status": "ok"}
    else:
        logger.warning("No diff returned for %s PR #%s", full_name, pr_number)

    return {"status": "ok"}
