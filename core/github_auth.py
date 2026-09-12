"""GitHub App JWT and installation access token handling."""

import os
import time
from pathlib import Path

import httpx
import jwt
from dotenv import load_dotenv

load_dotenv()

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


# ponytail: syncs clock against GitHub Date header to handle local RTC timezone drift
_clock_offset: float | None = None


def _current_github_time() -> int:
    global _clock_offset
    if _clock_offset is None:
        try:
            import calendar
            import email.utils
            resp = httpx.get("https://api.github.com", timeout=5)
            date_header = resp.headers.get("Date")
            if date_header:
                _clock_offset = calendar.timegm(email.utils.parsedate(date_header)) - time.time()
        except Exception:
            _clock_offset = 0.0
    return int(time.time() + (_clock_offset or 0.0))


def _create_jwt() -> str:
    app_id = os.getenv("APP_ID")
    if not app_id:
        raise ValueError("APP_ID environment variable is not set")
    now = _current_github_time()
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": app_id}, _private_key(), algorithm="RS256")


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
    if response.status_code >= 400:
        import logging
        logging.getLogger(__name__).error(
            "GitHub token request failed (%s): %s", response.status_code, response.text
        )
    response.raise_for_status()
    token = response.json().get("token")
    if not token:
        raise RuntimeError("GitHub did not return an access token")
    _token_cache[installation_id] = (token, time.time() + 3600)
    return token