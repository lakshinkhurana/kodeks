import hashlib
import hmac
import json
import logging
import os

#ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
#docker run -p 8000:8000 codin-cool

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.templating import Jinja2Templates

from reviewer import process_pull_request_review

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()
templates = Jinja2Templates(directory="templates")


@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


def _verify_webhook_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify X-Hub-Signature-256, or skip verification for local development."""
    if not secret:
        return True
    if not signature_header or not body or not signature_header.startswith("sha256="):
        return False
    expected = signature_header.removeprefix("sha256=")
    computed = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed, expected)


@app.post("/webhook", status_code=202)
async def webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.body()
    webhook_secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not _verify_webhook_signature(body, request.headers.get("X-Hub-Signature-256"), webhook_secret):
        logger.warning("Webhook signature verification failed")
        return {"status": "ignored"}

    if request.headers.get("X-GitHub-Event") != "pull_request":
        return {"status": "ignored"}

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        logger.warning("Webhook body was not valid JSON")
        return {"status": "ignored"}

    action = payload.get("action")
    if action not in {"opened", "synchronize"}:
        return {"status": "ignored"}

    installation_id = (payload.get("installation") or {}).get("id")
    full_name = (payload.get("repository") or {}).get("full_name")
    pull_request = payload.get("pull_request") or {}
    pr_number = pull_request.get("number")
    head_sha = (pull_request.get("head") or {}).get("sha")

    if not all((installation_id, full_name, pr_number, head_sha)) or "/" not in full_name:
        logger.warning("Webhook is missing required pull-request metadata")
        return {"status": "ignored"}

    owner, repo = full_name.split("/", 1)
    background_tasks.add_task(
        process_pull_request_review,
        installation_id,
        owner,
        repo,
        pr_number,
        head_sha,
    )
    logger.info("Accepted %s event for %s PR #%s", action, full_name, pr_number)
    return {"status": "accepted"}