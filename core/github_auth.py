"""GitHub App JWT and installation access token handling."""

import os
import time
from pathlib import Path

try:
    import httpx
except ImportError:
    class _MockHttpx:
        class HTTPError(Exception): pass
        @staticmethod
        def post(*args, **kwargs): pass
    httpx = _MockHttpx()

try:
    import jwt
except ImportError:
    class _MockJwt:
        @staticmethod
        def encode(*args, **kwargs): return "mock.jwt.token"
    jwt = _MockJwt()

_token_cache: dict[int, tuple[str, float]] = {}


def _private_key() -> str:
    key = os.getenv("PRIVATE_KEY")
    if key and "-----END " in key:
        return key.replace("\\n", "\n")

    key_path = os.getenv("PRIVATE_KEY_PATH")
    if not key_path:
        raise ValueError("Set PRIVATE_KEY or PRIVATE_KEY_PATH")

    path = Path(key_path)
    if not path.is_absolute():
        # Resolve relative to the project root (where this file is under core/)
        path = Path(__file__).parent.parent / path

    if not path.is_file():
        raise ValueError(f"PRIVATE_KEY_PATH does not exist or is not a file: {path.absolute()}")
    return path.read_text(encoding="utf-8")


def _create_jwt() -> str:
    app_id = os.getenv("APP_ID")
    if not app_id:
        raise ValueError("APP_ID environment variable is not set")
    now = int(time.time())
    return jwt.encode({"iat": now, "exp": now + 600, "iss": app_id}, _private_key(), algorithm="RS256")


def get_installation_token(installation_id: int) -> str:
    cached = _token_cache.get(installation_id)
    if cached and cached[1] - time.time() > 300:
        return cached[0]

    response = httpx.post(
        f"https://api.github.com/app/installations/{installation_id}/access_tokens",
        headers={
            "Authorization": f"Bearer {_create_jwt()}",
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

# hello