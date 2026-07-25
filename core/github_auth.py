"""GitHub App JWT and installation access token handling."""

import os
import time
from pathlib import Path

import httpx
import jwt

_token_cache: dict[int, tuple[str, float]] = {}


def _legacy_multiline_private_key() -> str | None:
    """Read a raw multi-line PRIVATE_KEY from a legacy local .env file."""
    env_path = Path(".env")
    if not env_path.is_file():
        return None

    lines = env_path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("PRIVATE_KEY="):
            continue
        key_lines = [line.removeprefix("PRIVATE_KEY=")]
        for continuation in lines[index + 1 :]:
            key_lines.append(continuation)
            if "-----END " in continuation:
                key = "\n".join(key_lines)
                return key if "-----BEGIN " in key else None
    return None


def _private_key() -> str:
    key = os.getenv("PRIVATE_KEY")
    if key and "-----END " in key:
        return key.replace("\\n", "\n")

    key_path = os.getenv("PRIVATE_KEY_PATH")
    if key_path:
        path = Path(key_path)
        if not path.is_file():
            raise ValueError(f"PRIVATE_KEY_PATH does not exist or is not a file: {path}")
        return path.read_text(encoding="utf-8")

    legacy_key = _legacy_multiline_private_key()
    if legacy_key:
        return legacy_key
    raise ValueError("Set PRIVATE_KEY or PRIVATE_KEY_PATH")


def _create_jwt() -> str:
    app_id = os.getenv("APP_ID")
    if not app_id:
        raise ValueError("APP_ID environment variable is not set")

    now = int(time.time())
    payload = {
        "iat": now,
        "exp": now + (10 * 60),
        "iss": app_id,
    }
    return jwt.encode(payload, _private_key(), algorithm="RS256")


def get_installation_token(installation_id: int) -> str:
    """Exchange an App JWT for an installation access token, with caching."""
    cached = _token_cache.get(installation_id)
    if cached:
        token, expires_at = cached
        if expires_at - time.time() > 300:
            return token

    app_jwt = _create_jwt()
    response = httpx.post(
        f"https://api.github.com/app/installations/{installation_id}/access_tokens",
        headers={
            "Authorization": f"Bearer {app_jwt}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30,
    )
    response.raise_for_status()
    token = response.json().get("token")
    if not token:
        raise RuntimeError("GitHub did not return an access token")
    _token_cache[installation_id] = (token, time.time() + 3600)
    return token