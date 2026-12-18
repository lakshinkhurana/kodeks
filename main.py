import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pymongo.errors import PyMongoError

from reviewer import process_pull_request_review
from core.review_queue import ReviewQueue
from core import review_sync
from core.dashboard_auth import optional_session, require_session, router as auth_router
from core.dashboard_api import router as dashboard_api
from core.dashboard_graph import router as dashboard_graph
from arch.sot.db import DatabaseConnectionError
from anyio import to_thread

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    if not os.getenv("GITHUB_WEBHOOK_SECRET", "").strip():
        raise RuntimeError("GITHUB_WEBHOOK_SECRET is required")
    uri = os.getenv("KODEKS_QUEUE_MONGODB_URI")
    durable = None
    if uri:
        from core.mongo_review_queue import MongoReviewQueue
        durable = await to_thread.run_sync(MongoReviewQueue, uri)
        logger.info("Using durable MongoDB review queue")
    else:
        logger.warning("Using in-memory review queue (two workers, 100 pending); jobs do not survive restarts")
    app.state.review_queue = ReviewQueue(durable)
    app.state.review_queue.start()
    recovery = asyncio.create_task(review_sync.recovery_loop()) if review_sync.configured() else None
    try:
        yield
    finally:
        if recovery:
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)
        await app.state.review_queue.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(auth_router)
app.include_router(dashboard_api)
app.include_router(dashboard_graph)


@app.exception_handler(DatabaseConnectionError)
@app.exception_handler(PyMongoError)
async def database_unavailable(request: Request, exc: Exception):
    return JSONResponse({"detail": "Database temporarily unavailable"}, status_code=503,
                        headers={"Cache-Control": "no-store"})


@app.get("/dashboard-assets/dashboard.css", include_in_schema=False)
def dashboard_css():
    return FileResponse("templates/dashboard/dashboard.css")


@app.get("/dashboard-assets/dashboard.js", dependencies=[Depends(require_session)], include_in_schema=False)
def dashboard_js():
    return FileResponse("templates/dashboard/dashboard.js", headers={"Cache-Control": "private, no-store"})


@app.get("/dashboard-assets/graph.js", dependencies=[Depends(require_session)], include_in_schema=False)
def graph_js():
    return FileResponse("templates/dashboard/graph.js", headers={"Cache-Control": "private, no-store"})


@app.get("/dashboard", include_in_schema=False)
@app.get("/dashboard/{owner}/{name}", include_in_schema=False)
def dashboard(request: Request):
    if not optional_session(request):
        return RedirectResponse("/login", status_code=303, headers={"Cache-Control": "no-store"})
    return FileResponse("templates/dashboard/index.html", headers={
        "Cache-Control": "private, no-store", "Referrer-Policy": "same-origin",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                                   "font-src 'self' https://fonts.gstatic.com; frame-ancestors 'none'; "
                                   "base-uri 'none'; form-action 'self'",
    })


@app.get("/")
async def index():
    return FileResponse("templates/index.html")


@app.get("/healthz")
async def healthz():
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


@app.get("/review-healthz")
async def review_healthz(request: Request):
    queue = request.app.state.review_queue
    reason = None
    if queue.queue.qsize() >= 80:
        reason = "backlog"
    elif queue.last_failure is not None and time.monotonic() - queue.last_failure < 1200:
        reason = "recent_failure"
    if queue.durable:
        try:
            reason = await to_thread.run_sync(queue.durable.health) or reason
        except Exception:
            reason = "store_unavailable"
    body = {"status": "degraded", "reason": reason} if reason else {"status": "ok"}
    return JSONResponse(body, status_code=503 if reason else 200, headers={"Cache-Control": "no-store"})


def _verify_webhook_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    if not secret.strip() or not body or not signature_header:
        return False
    if not signature_header.isascii() or not signature_header.startswith("sha256="):
        return False
    expected = signature_header.removeprefix("sha256=")
    actual = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(actual, expected)


@app.post("/webhook", status_code=202)
async def webhook(request: Request):
    body = await request.body()
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not _verify_webhook_signature(body, request.headers.get("X-Hub-Signature-256"), secret):
        logger.warning("Webhook signature verification failed")
        return JSONResponse({"status": "forbidden"}, status_code=403)

    event = request.headers.get("X-GitHub-Event")
    if event not in {"pull_request", "push"}:
        logger.info("Ignoring GitHub event: %s", event)
        return {"status": "ignored"}

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        logger.warning("Webhook body was not valid JSON")
        return {"status": "ignored"}

    if event == "push":
        ref = payload.get("ref", "")
        default_branch = (payload.get("repository") or {}).get("default_branch", "main")
        if ref == f"refs/heads/{default_branch}":
            full_name = (payload.get("repository") or {}).get("full_name")
            after_sha = payload.get("after")
            installation_id = (payload.get("installation") or {}).get("id")
            if installation_id and full_name and after_sha and "/" in full_name:
                owner, repo = full_name.split("/", 1)
                from reviewer import process_push_indexing
                if not request.app.state.review_queue.submit(
                    process_push_indexing, (installation_id, owner, repo, after_sha, default_branch,
                                            payload["repository"].get("id"))
                ):
                    return JSONResponse({"status": "busy"}, status_code=503)
                logger.info("Accepted push on %s for %s @ %s", default_branch, full_name, after_sha[:7])
                return {"status": "accepted"}
        return {"status": "ignored"}

    action = payload.get("action")
    if action not in {"opened", "synchronize"}:
        logger.info("Ignoring pull_request action: %s", action)
        return {"status": "ignored"}

    installation_id = (payload.get("installation") or {}).get("id")
    full_name = (payload.get("repository") or {}).get("full_name")
    pull_request = payload.get("pull_request") or {}
    pr_number = pull_request.get("number")
    head_sha = (pull_request.get("head") or {}).get("sha")
    base_ref = (pull_request.get("base") or {}).get("ref", "main")
    if not all((installation_id, full_name, pr_number, head_sha)) or "/" not in full_name:
        logger.warning("Webhook is missing required pull-request metadata")
        return {"status": "ignored"}

    owner, repo = full_name.split("/", 1)
    repo_id = payload["repository"].get("id")
    args = (installation_id, owner, repo, pr_number, head_sha, base_ref, repo_id)
    queue = request.app.state.review_queue
    if queue.durable:
        if queue.stopping:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        try:
            await to_thread.run_sync(queue.durable.submit, args)
        except Exception as exc:
            logger.warning("Could not persist review job (%s)", type(exc).__name__)
            return JSONResponse({"status": "unavailable"}, status_code=503)
    elif not queue.submit(process_pull_request_review, args, key=(full_name.lower(), pr_number, head_sha)):
        return JSONResponse({"status": "busy"}, status_code=503)
    logger.info("Accepted %s event for %s PR #%s", action, full_name, pr_number)
    return {"status": "accepted"}
