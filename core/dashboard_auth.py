import base64
import hashlib
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from core.dashboard_store import get_dashboard_db
from core.github_api import GITHUB_API_BASE, _headers

router = APIRouter()
SESSION = "__Host-kodeks-session"
LOGIN = "__Host-kodeks-login"
COOKIE = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}
PRIVATE = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "style-src 'self' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "form-action 'none'"
    ),
}
SESSION_SECONDS = 8 * 3600
LOCAL_ORIGIN = "http://localhost:3000"
logger = logging.getLogger(__name__)
_GENERIC_ERROR = "GitHub sign-in failed or expired."
_LOCAL_SETUP_HINT = (
    "<p>Set <code>GITHUB_CLIENT_ID</code> and <code>GITHUB_CLIENT_SECRET</code> "
    "from your existing Kodeks GitHub App and add the callback URL "
    f"<code>{LOCAL_ORIGIN}/auth/callback</code> to the app.</p>"
)
_CALLBACK_ERRORS = {
    "oauth_cancelled": "GitHub sign-in was cancelled.",
    "oauth_callback_error": _GENERIC_ERROR,
    "missing_login_cookie": "GitHub sign-in cookie is missing. Enable cookies and try signing in again.",
    "missing_callback_params": "GitHub sign-in callback is missing required parameters.",
    "invalid_pending_state": "GitHub sign-in session is invalid or expired. Please try signing in again.",
    "incorrect_client_credentials": _GENERIC_ERROR,
    "bad_verification_code": "GitHub sign-in authorization is invalid or expired. Please try signing in again.",
    "redirect_uri_mismatch": _GENERIC_ERROR,
    "oauth_token_error": _GENERIC_ERROR,
    "invalid_token_response": _GENERIC_ERROR,
    "token_exchange_failed": "Could not complete sign-in with GitHub.",
    "profile_lookup_failed": "Could not load your GitHub profile.",
    "github_rate_limited": _GENERIC_ERROR,
}
_LOCAL_CALLBACK_GUIDANCE = {
    "incorrect_client_credentials": (
        "<p>GitHub rejected the configured OAuth credentials. "
        "Check <code>GITHUB_CLIENT_ID</code> and <code>GITHUB_CLIENT_SECRET</code> "
        "for the same GitHub App and restart the server.</p>"
    ),
    "redirect_uri_mismatch": (
        "<p>GitHub rejected the OAuth callback URL. "
        f"Register the exact callback URL <code>{LOCAL_ORIGIN}/auth/callback</code>.</p>"
    ),
}
_TOKEN_ERROR_REASONS = (
    "incorrect_client_credentials",
    "bad_verification_code",
    "redirect_uri_mismatch",
)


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
    if not isinstance(key, str) or len(key) != 43:
        return None
    try:
        fernet = Fernet(f"{key}=".encode("ascii"))
    except (ValueError, TypeError):
        return None
    session = get_dashboard_db().dashboard_sessions.find_one({
        "_id": _digest(key), "expires_at": {"$gt": datetime.now(timezone.utc)}
    })
    if not isinstance(session, dict):
        return None
    encrypted_token = session.get("encrypted_token")
    if not isinstance(encrypted_token, bytes):
        return None
    try:
        token = fernet.decrypt(bytes(encrypted_token)).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        return None
    if not token.strip():
        return None
    session = dict(session)
    session.pop("encrypted_token", None)
    session["access_token"] = token
    return session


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
def begin_login(request: Request):
    if optional_session(request):
        return RedirectResponse("/dashboard", status_code=303, headers=PRIVATE)
    client_id = os.getenv("GITHUB_CLIENT_ID")
    if not client_id or not os.getenv("GITHUB_CLIENT_SECRET"):
        message = "<p>GitHub sign-in is not configured.</p>"
        if _local_auth_enabled():
            message += _LOCAL_SETUP_HINT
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
                       "code_challenge": challenge, "code_challenge_method": "S256",
                       "prompt": "select_account"})
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + query, headers=PRIVATE)
    response.set_cookie(LOGIN, browser, max_age=600, **COOKIE)
    return response


def _error(status=400, retry=None, reason="oauth_token_error"):
    headers = dict(PRIVATE)
    if reason not in _CALLBACK_ERRORS:
        reason = "oauth_token_error"
    logger.warning("GitHub sign-in callback failed: %s", reason)
    if retry:
        headers["Retry-After"] = str(retry)
        message = f"GitHub rate limit reached. Try again in {retry} seconds."
    elif _local_auth_enabled() and reason in _LOCAL_CALLBACK_GUIDANCE:
        message = _LOCAL_CALLBACK_GUIDANCE[reason]
    else:
        message = _CALLBACK_ERRORS[reason]
    return HTMLResponse(f'{message} <a href="/login">Return to sign in</a>', status_code=status, headers=headers)


@router.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return _error(reason="oauth_cancelled" if error == "access_denied" else "oauth_callback_error")
    browser = request.cookies.get(LOGIN)
    if not browser:
        return _error(reason="missing_login_cookie")
    if not code or not state:
        return _error(reason="missing_callback_params")
    db = get_dashboard_db()
    now = datetime.now(timezone.utc)
    pending = db.dashboard_states.find_one_and_delete({
        "_id": _digest(browser + ":" + state), "expires_at": {"$gt": now}
    })
    if not pending:
        return _error(reason="invalid_pending_state")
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
            return _error(429, retry, reason="github_rate_limited")
        exchange.raise_for_status()
        data = exchange.json()
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return _error(502, reason="token_exchange_failed")

    if not isinstance(data, dict):
        return _error(reason="invalid_token_response")
    provider_error = data.get("error")
    if provider_error:
        reason = provider_error if provider_error in _TOKEN_ERROR_REASONS else "oauth_token_error"
        return _error(reason=reason)
    token = data.get("access_token")
    raw_expires = data.get("expires_in", SESSION_SECONDS)
    if not isinstance(token, str) or not token.strip() or isinstance(raw_expires, (bool, float)):
        return _error(reason="invalid_token_response")
    try:
        lifetime = min(SESSION_SECONDS, int(raw_expires))
    except (TypeError, ValueError, OverflowError):
        return _error(reason="invalid_token_response")
    if lifetime <= 0:
        return _error(reason="invalid_token_response")

    try:
        user = httpx.get(f"{GITHUB_API_BASE}/user", headers=_headers(token), timeout=10)
        retry = github_rate_limit(user)
        if retry:
            return _error(429, retry, reason="github_rate_limited")
        user.raise_for_status()
        account = user.json()
    except (httpx.HTTPError, ValueError, TypeError):
        return _error(502, reason="profile_lookup_failed")
    if not (
        isinstance(account, dict)
        and type(account.get("id")) is int and account["id"] > 0
        and isinstance(account.get("login"), str) and account["login"].strip()
    ):
        return _error(502, reason="profile_lookup_failed")

    invalidate_session(request)
    # Cookie holds the unpadded Fernet key; Mongo stores only its SHA-256 digest and encrypted_token.
    raw_key = Fernet.generate_key()
    key = raw_key.decode("ascii").rstrip("=")
    encrypted_token = Fernet(raw_key).encrypt(token.encode("utf-8"))
    db.dashboard_sessions.insert_one({
        "_id": _digest(key), "encrypted_token": encrypted_token, "user_id": account["id"], "login": account["login"],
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
