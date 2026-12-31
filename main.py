import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import re
import time
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pymongo.errors import PyMongoError
from starlette.requests import ClientDisconnect
from core.review_evaluation import ReviewEvaluation, router as review_evaluation_router
from core.eval_ledger import EvaluationBudgetDenied
from core.review_checkpoint import CheckpointUnavailable

from reviewer import process_pull_request_review
from core.review_queue import ReviewQueue
from core import dashboard_auth, review_sync
from core.dashboard_auth import optional_session, require_session, router as auth_router
from core.dashboard_api import router as dashboard_api
from core.dashboard_graph import router as dashboard_graph
from arch.sot.db import DatabaseConnectionError
from anyio import to_thread

load_dotenv()
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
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
    evaluation_durable = None
    try:
        if os.getenv("KODEKS_EVAL_CONFIG", "").strip():
            if durable is None:
                raise RuntimeError("The paired evaluation requires the durable review database")
            evaluation_durable = await to_thread.run_sync(
                lambda: MongoReviewQueue(uri, collection_name="review_evaluation_jobs")
            )
        app.state.review_evaluation = ReviewEvaluation.configured(evaluation_durable)
    except (RuntimeError, PyMongoError, EvaluationBudgetDenied, CheckpointUnavailable):
        for queue in (evaluation_durable, durable):
            if queue is not None:
                await to_thread.run_sync(queue.close)
        raise
    app.state.review_queue = ReviewQueue(durable)
    app.state.evaluation_queue = (
        ReviewQueue(evaluation_durable, app.state.review_evaluation) if evaluation_durable else None
    )
    queues = [app.state.review_queue]
    if app.state.evaluation_queue is not None:
        queues.append(app.state.evaluation_queue)
    for queue in queues:
        queue.start()
    recovery = asyncio.create_task(review_sync.recovery_loop()) if review_sync.configured() else None
    try:
        yield
    finally:
        if recovery:
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)
        await asyncio.gather(*(queue.stop() for queue in queues))


app = FastAPI(lifespan=lifespan)
app.include_router(auth_router)
app.include_router(dashboard_api)
app.include_router(dashboard_graph)
app.include_router(review_evaluation_router)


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


_KODEKS_WEBSITE_URL = "https://lakshinkhurana.github.io/kodeks/"


@app.get("/")
async def index():
    target = dashboard_auth.LOCAL_ORIGIN + "/" if dashboard_auth._local_auth_enabled() else _KODEKS_WEBSITE_URL
    return RedirectResponse(target, status_code=303, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
async def healthz():
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


_REVIEW_HEALTH_REASONS = {
    "backlog": "backlog",
    "recent_failure": "recent_failure",
    "store_unavailable": "store_unavailable",
}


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
    if reason:
        safe_reason = _REVIEW_HEALTH_REASONS.get(reason, "unknown") if isinstance(reason, str) else "unknown"
        logger.warning("Review health check failed: %s", safe_reason)
    else:
        logger.info("Review health check passed")
    body = {"status": "degraded", "reason": reason} if reason else {"status": "ok"}
    return JSONResponse(body, status_code=503 if reason else 200, headers={"Cache-Control": "no-store"})


_GITHUB_MAX_BODY_BYTES = 25 * 1024 * 1024
_WEBHOOK_SIGNATURE_RE = re.compile(r"sha256=[0-9a-f]{64}")
_RELAY_MAX_BODY_BYTES = 32 * 1024
_RELAY_WINDOW_SECONDS = 300
_RELAY_MAX_INT = (1 << 53) - 1
_GUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SHA_RE = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
_FULL_NAME_RE = re.compile(
    r"([A-Za-z0-9](?:[A-Za-z0-9_-]{0,98}[A-Za-z0-9])?)/([A-Za-z0-9._-]{1,100})"
)


def _verify_webhook_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    if not secret.strip() or not body or not signature_header:
        return False
    if not signature_header.isascii() or not signature_header.startswith("sha256="):
        return False
    expected = signature_header.removeprefix("sha256=")
    actual = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(actual, expected)


def _relay_secret() -> str | None:
    relay_secret = os.getenv("KODEKS_RELAY_SECRET", "")
    github_secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not relay_secret.strip():
        return None
    if hmac.compare_digest(relay_secret.encode(), github_secret.encode()):
        return None
    if github_secret.strip() and hmac.compare_digest(
        relay_secret.strip().encode(), github_secret.strip().encode()
    ):
        return None
    return relay_secret


async def _read_bounded_body(request: Request, max_bytes: int) -> tuple[bytes | None, JSONResponse | None]:
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        cl = content_length.strip()
        if not cl or not cl.isascii() or not cl.isdigit():
            return None, JSONResponse({"status": "invalid_request"}, status_code=400)
        if len(cl) > 10 or int(cl) > max_bytes:
            return None, JSONResponse({"status": "payload_too_large"}, status_code=413)

    chunks: list[bytes] = []
    total = 0
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                return None, JSONResponse({"status": "payload_too_large"}, status_code=413)
            chunks.append(chunk)
    except ClientDisconnect:
        return None, JSONResponse({"status": "invalid_request"}, status_code=400)
    return b"".join(chunks), None


def _reject_json_constant(value: str):
    raise ValueError(f"Invalid JSON constant: {value}")


def _parse_json_float(value: str) -> float:
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("Non-finite float")
    return num


def _parse_json_int(value: str) -> int:
    if len(value) > 25:
        raise ValueError("Integer too large")
    return int(value)


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key")
        obj[key] = val
    return obj


def _parse_relay_json(body: bytes) -> dict[str, object] | None:
    try:
        parsed = json.loads(
            body.decode("utf-8"),
            parse_constant=_reject_json_constant,
            parse_float=_parse_json_float,
            parse_int=_parse_json_int,
            object_pairs_hook=_no_duplicate_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _RELAY_MAX_INT


def _is_valid_sha(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA_RE.fullmatch(value))


def _is_valid_full_name(value: object) -> bool:
    if not isinstance(value, str):
        return False
    match = _FULL_NAME_RE.fullmatch(value)
    return match is not None and match.group(2) not in {".", ".."}


def _is_valid_ref(value: object, max_len: int) -> bool:
    if not isinstance(value, str) or not (1 <= len(value) <= max_len):
        return False
    if value == "@" or value.endswith(".") or ".." in value or "@{" in value:
        return False
    for ch in value:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F or 0xD800 <= code <= 0xDFFF:
            return False
        if ch.isspace() or ch in "\\~^:?*[":
            return False
    for part in value.split("/"):
        if not part or part.startswith(".") or part.endswith(".lock"):
            return False
    return True


def _validate_relay_event(envelope: dict[str, object]):
    match envelope:
        case {
            "event": str(event),
            "delivery": str(delivery),
            "payload": dict(payload),
            "sent_at": sent_at,
        } if (
            len(envelope) == 4
            and _GUID_RE.fullmatch(delivery)
            and _is_positive_int(sent_at)
            and abs(sent_at - int(time.time())) <= _RELAY_WINDOW_SECONDS
        ):
            pass
        case _:
            return None

    match (event, payload):
        case ("ping", {}) if not payload:
            return event, delivery, ()
        case (
            "push",
            {
                "ref": ref,
                "after": after_sha,
                "installation": {"id": installation_id} as installation,
                "repository": {
                    "full_name": full_name,
                    "default_branch": default_branch,
                } as repository,
            },
        ) if (
            len(payload) == 4
            and len(installation) == 1
            and len(repository) == 2
            and _is_positive_int(installation_id)
            and _is_valid_full_name(full_name)
            and _is_valid_ref(default_branch, 255)
            and _is_valid_ref(ref, 266)
            and ref == f"refs/heads/{default_branch}"
            and _is_valid_sha(after_sha)
        ):
            return event, delivery, (installation_id, full_name, after_sha, default_branch)
        case (
            "pull_request",
            {
                "action": ("opened" | "synchronize") as action,
                "installation": {"id": installation_id} as installation,
                "repository": {"full_name": full_name} as repository,
                "pull_request": {
                    "number": pr_number,
                    "head": {"sha": head_sha} as head,
                    "base": {"ref": base_ref} as base,
                } as pull_request,
            },
        ) if (
            len(payload) == 4
            and len(installation) == 1
            and len(repository) == 1
            and len(pull_request) == 3
            and len(head) == 1
            and len(base) == 1
            and _is_positive_int(installation_id)
            and _is_valid_full_name(full_name)
            and _is_positive_int(pr_number)
            and _is_valid_sha(head_sha)
            and _is_valid_ref(base_ref, 255)
        ):
            return event, delivery, (installation_id, full_name, pr_number, head_sha, base_ref, action)
        case _:
            return None


def _dispatch_push(queue, installation_id, full_name, after_sha, default_branch, *, repo_id=None):
    if queue is None:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    owner, repo = full_name.split("/", 1)
    from reviewer import process_push_indexing
    args = (installation_id, owner, repo, after_sha, default_branch)
    if repo_id is not None:
        args += (repo_id,)
    if not queue.submit(process_push_indexing, args):
        return JSONResponse({"status": "busy"}, status_code=503)
    logger.info("Accepted push on %s for %s @ %s", default_branch, full_name, after_sha[:7])
    return {"status": "accepted"}


async def _dispatch_pull_request(
    queue,
    installation_id,
    full_name,
    pr_number,
    head_sha,
    base_ref,
    action,
    *,
    repo_id=None,
    require_durable: bool = False,
):
    if queue is None:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    owner, repo = full_name.split("/", 1)
    args = (installation_id, owner, repo, pr_number, head_sha, base_ref)
    if repo_id is not None:
        args += (repo_id,)
    if require_durable and not queue.durable:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    if queue.durable:
        if queue.stopping:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        try:
            submitted = await to_thread.run_sync(queue.durable.submit, args)
        except Exception as exc:
            logger.warning("Could not persist review job (%s)", type(exc).__name__)
            return JSONResponse({"status": "unavailable"}, status_code=503)
        if submitted is not True:
            return JSONResponse({"status": "unavailable"}, status_code=503)
    elif not queue.submit(process_pull_request_review, args, key=(full_name.lower(), pr_number, head_sha)):
        return JSONResponse({"status": "busy"}, status_code=503)
    logger.info("Accepted %s event for %s PR #%s", action, full_name, pr_number)
    return {"status": "accepted"}


@app.post("/webhook", status_code=202)
async def webhook(request: Request):
    signature_header = request.headers.get("X-Hub-Signature-256")
    if not signature_header or not _WEBHOOK_SIGNATURE_RE.fullmatch(signature_header):
        logger.warning("Webhook signature verification failed")
        return JSONResponse({"status": "forbidden"}, status_code=403)

    body, size_error = await _read_bounded_body(request, _GITHUB_MAX_BODY_BYTES)
    if size_error is not None:
        reason = "payload too large" if size_error.status_code == 413 else "invalid request"
        logger.warning("Webhook rejected: %s", reason)
        return size_error

    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not _verify_webhook_signature(body, signature_header, secret):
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
                return _dispatch_push(
                    request.app.state.review_queue, installation_id, full_name, after_sha, default_branch,
                    repo_id=payload["repository"].get("id"),
                )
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

    if _evaluation_repository(request, full_name):
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return await _dispatch_pull_request(
        request.app.state.review_queue,
        installation_id,
        full_name,
        pr_number,
        head_sha,
        base_ref,
        action,
        repo_id=payload["repository"].get("id"),
    )


def _evaluation_repository(request, repository):
    evaluation = getattr(request.app.state, "review_evaluation", None)
    return evaluation is not None and evaluation.in_repository(repository)


@app.post("/webhook/relay", status_code=202)
@app.post("/webhook/relay/evaluation", status_code=202, include_in_schema=False)
async def webhook_relay(request: Request):
    secret = _relay_secret()
    if secret is None:
        logger.warning("Relay webhook authentication failed")
        return JSONResponse({"status": "forbidden"}, status_code=403)

    body, size_error = await _read_bounded_body(request, _RELAY_MAX_BODY_BYTES)
    if size_error is not None:
        reason = "payload too large" if size_error.status_code == 413 else "invalid request"
        logger.warning("Relay webhook rejected: %s", reason)
        return size_error

    if not _verify_webhook_signature(body, request.headers.get("X-Kodeks-Signature-256"), secret):
        logger.warning("Relay webhook authentication failed")
        return JSONResponse({"status": "forbidden"}, status_code=403)

    envelope = _parse_relay_json(body)
    validated = _validate_relay_event(envelope) if envelope is not None else None
    if validated is None:
        logger.warning("Relay webhook rejected: invalid payload")
        return JSONResponse({"status": "invalid_payload"}, status_code=400)

    event, delivery, args = validated
    evaluation_ingress = request.url.path == "/webhook/relay/evaluation"
    if evaluation_ingress:
        if event != "pull_request" or not _evaluation_repository(request, args[1]):
            return JSONResponse({"status": "unavailable"}, status_code=503)
        queue = getattr(request.app.state, "evaluation_queue", None)
        return await _dispatch_pull_request(queue, *args, require_durable=True)
    if event == "pull_request" and _evaluation_repository(request, args[1]):
        return JSONResponse({"status": "unavailable"}, status_code=503)
    queue = getattr(request.app.state, "review_queue", None)
    if event == "ping":
        if queue is None or not queue.durable or queue.stopping:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        logger.info("Accepted relay ping %s", delivery)
        return {"status": "accepted"}
    if event == "push":
        return _dispatch_push(queue, *args)
    return await _dispatch_pull_request(queue, *args, require_durable=True)
