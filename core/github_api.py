"""GitHub API client for pull-request review operations."""

import logging

import httpx

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"


def _headers(token: str, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_pr_diff(token: str, owner: str, repo: str, pr_number: int) -> str | None:
    """Fetch a pull request's raw diff, returning None on GitHub or network errors."""
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}"
    try:
        response = httpx.get(
            url, headers=_headers(token, "application/vnd.github.diff"), timeout=30
        )
        if response.status_code >= 400:
            logger.warning(
                "GitHub API error fetching PR diff: %s %s",
                response.status_code,
                response.text[:500],
            )
            return None
        return response.text
    except httpx.HTTPError as exc:
        logger.warning("HTTP error fetching PR diff: %s", exc)
        return None


def create_pr_review(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    comments: list[dict[str, object]],
) -> dict | None:
    """Publish validated inline comments as a submitted pull-request review."""
    if not comments:
        return None

    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
    payload = {
        "commit_id": head_sha,
        "body": "Codin-Cool automated review",
        "event": "COMMENT",
        "comments": comments,
    }
    try:
        response = httpx.post(url, headers=_headers(token), json=payload, timeout=30)
        if response.status_code >= 400:
            logger.warning(
                "GitHub API error publishing PR review: %s %s",
                response.status_code,
                response.text[:500],
            )
            return None
        return response.json()
    except httpx.HTTPError as exc:
        logger.warning("HTTP error publishing PR review: %s", exc)
        return None