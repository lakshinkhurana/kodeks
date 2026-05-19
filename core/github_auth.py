"""GitHub App JWT and installation access token."""

import os
import time
from pathlib import Path

import httpx
import jwt

_token_cache = {}

def _load_private_key() -> bytes:
    path = os.getenv("PRIVATE_KEY_PATH")
    if not path:
        raise ValueError("PRIVATE_KEY_PATH environment variable is not set")
    key_path = Path(path)
    if not key_path.is_absolute():
        key_path = Path.cwd() / path
    if not key_path.exists():
        raise FileNotFoundError(f"Private key file not found: {key_path}")
    return key_path.read_bytes()


def _create_jwt() -> str:
    app_id = os.getenv("APP_ID")
    if not app_id:
        raise ValueError("APP_ID environment variable is not set")
    private_key = _load_private_key()
    now = int(time.time())
    payload = {
        "iat": now,
        "exp": now + (10 * 60),  # 10 minutes, max allowed by GitHub
        "iss": app_id,
    }
    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
    )


def get_installation_token(installation_id: int) -> str:
    """Exchange App JWT for an installation access token, with caching."""
    cached = _token_cache.get(installation_id)
    if cached:
        token, expires_at = cached
        if expires_at - time.time() > 300:
            return token

    jwt_token = _create_jwt()
    url = f"https://api.github.com/app/installations/{installation_id}/access_tokens"
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Accept": "application/vnd.github+json",
    }
    resp = httpx.post(url, headers=headers)
    resp.raise_for_status()
    data = resp.json()
    token = data.get("token")
    if not token:
        raise RuntimeError("GitHub did not return an access token")
    _token_cache[installation_id] = (token, time.time() + 3600)
    return token