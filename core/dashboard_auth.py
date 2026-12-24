import base64
import hashlib
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from core.dashboard_store import get_dashboard_db
from core.github_api import GITHUB_API_BASE, _headers

router = APIRouter()
SESSION = "__Host-kodeks-session"
LOGIN = "__Host-kodeks-login"
COOKIE = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
SESSION_SECONDS = 8 * 3600
LOCAL_ORIGIN = "http://localhost:3000"


def _local_auth_enabled() -> bool:
    return (
        os.getenv("KODEKS_LOCAL_AUTH") == "1"
        and os.getenv("KODEKS_PUBLIC_URL") == LOCAL_ORIGIN
        and "RENDER" not in os.environ
        and "RENDER_SERVICE_ID" not in os.environ
    )


def _origin() -> str:
    if _local_auth_enabled():
        return LOCAL_ORIGIN
    url = os.getenv("KODEKS_PUBLIC_URL", "").strip().rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.path or parsed.query or parsed.fragment:
        raise HTTPException(503, "Dashboard HTTPS origin is not configured")
    return url


def require_same_origin(request: Request):
    if request.headers.get("origin") != _origin():
        raise HTTPException(403, "Invalid request origin")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def optional_session(request: Request) -> dict | None:
    key = request.cookies.get(SESSION)
    if key:
        return get_dashboard_db().dashboard_sessions.find_one({
            "_id": _digest(key), "expires_at": {"$gt": datetime.now(timezone.utc)}
        })
    return None


def require_session(request: Request) -> dict:
    session = optional_session(request)
    if not session:
        raise HTTPException(401, "Sign in with GitHub")
    return session


def invalidate_session(request: Request):
    key = request.cookies.get(SESSION)
    if key:
        get_dashboard_db().dashboard_sessions.delete_one({"_id": _digest(key)})


def github_rate_limit(response: httpx.Response) -> int | None:
    if response.status_code not in (403, 429):
        return None
    retry = response.headers.get("Retry-After")
    exhausted = response.headers.get("X-RateLimit-Remaining") == "0"
    if response.status_code == 403 and not (retry or exhausted or "rate limit" in response.text.lower()):
        return None
    try:
        if retry:
            return max(1, int(retry))
        if exhausted:
            return max(1, int(response.headers["X-RateLimit-Reset"]) - int(time.time()))
    except (KeyError, ValueError):
        pass
    return 60


@router.get("/login")
def login(request: Request):
    if optional_session(request):
        return RedirectResponse("/dashboard", status_code=303, headers=PRIVATE)
    return FileResponse("templates/dashboard/login.html", headers=PRIVATE)


@router.get("/login/github")
def begin_login():
    client_id = os.getenv("GITHUB_CLIENT_ID")
    if not client_id or not os.getenv("GITHUB_CLIENT_SECRET"):
        message = "<p>GitHub sign-in is not configured.</p>"
        if _local_auth_enabled():
            message += (
                "<p>Set <code>GITHUB_CLIENT_ID</code> and <code>GITHUB_CLIENT_SECRET</code> "
                "from your existing Kodeks GitHub App and add the callback URL "
                f"<code>{LOCAL_ORIGIN}/auth/callback</code> to the app.</p>"
            )
        return HTMLResponse(f'{message}<a href="/login">Return to sign in</a>', status_code=503, headers=PRIVATE)
    callback = _origin() + "/auth/callback"
    state = secrets.token_urlsafe(32)
    browser = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    get_dashboard_db().dashboard_states.insert_one({
        "_id": _digest(browser + ":" + state), "verifier": verifier,
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
    })
    query = urlencode({"client_id": client_id, "redirect_uri": callback, "state": state,
                       "code_challenge": challenge, "code_challenge_method": "S256"})
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + query, headers=PRIVATE)
    response.set_cookie(LOGIN, browser, max_age=600, **COOKIE)
    return response


def _error(status=400, retry=None):
    headers = dict(PRIVATE)
    message = "GitHub sign-in failed or expired."
    if retry:
        headers["Retry-After"] = str(retry)
        message = f"GitHub rate limit reached. Try again in {retry} seconds."
    return HTMLResponse(f'{message} <a href="/login">Return to sign in</a>', status_code=status, headers=headers)


@router.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = ""):
    browser = request.cookies.get(LOGIN)
    if not (browser and state and code):
        return _error()
    db = get_dashboard_db()
    now = datetime.now(timezone.utc)
    pending = db.dashboard_states.find_one_and_delete({
        "_id": _digest(browser + ":" + state), "expires_at": {"$gt": now}
    })
    if not pending:
        return _error()
    try:
        exchange = httpx.post("https://github.com/login/oauth/access_token", timeout=10,
                              headers={"Accept": "application/json"}, data={
                                  "client_id": os.environ["GITHUB_CLIENT_ID"],
                                  "client_secret": os.environ["GITHUB_CLIENT_SECRET"],
                                  "code": code, "redirect_uri": _origin() + "/auth/callback",
                                  "code_verifier": pending["verifier"],
                              })
        retry = github_rate_limit(exchange)
        if retry:
            return _error(429, retry)
        exchange.raise_for_status()
        data = exchange.json()
        if not isinstance(data, dict) or not data.get("access_token"):
            return _error()
        token = data["access_token"]
        lifetime = min(SESSION_SECONDS, int(data.get("expires_in", SESSION_SECONDS)))
        if lifetime <= 0 or not isinstance(token, str):
            return _error()
        user = httpx.get(f"{GITHUB_API_BASE}/user", headers=_headers(token), timeout=10)
        retry = github_rate_limit(user)
        if retry:
            return _error(429, retry)
        user.raise_for_status()
        account = user.json()
        if not isinstance(account, dict) or not account.get("id") or not account.get("login"):
            return _error(502)
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return _error(502)

    invalidate_session(request)
    key = secrets.token_urlsafe(32)
    db.dashboard_sessions.insert_one({
        "_id": _digest(key), "access_token": token, "user_id": account["id"], "login": account["login"],
        "expires_at": now + timedelta(seconds=lifetime),
    })
    response = RedirectResponse("/dashboard", status_code=303, headers=PRIVATE)
    response.delete_cookie(LOGIN, **COOKIE)
    response.set_cookie(SESSION, key, max_age=lifetime, **COOKIE)
    return response


@router.post("/logout")
def logout(request: Request):
    require_same_origin(request)
    invalidate_session(request)
    response = RedirectResponse("/login", status_code=303, headers=PRIVATE)
    response.delete_cookie(SESSION, **COOKIE)
    response.delete_cookie(LOGIN, **COOKIE)
    return response
