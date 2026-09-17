"""GitHub API client for pull-request review operations."""

import logging

import httpx

logger = logging.getLogger(__name__)
GITHUB_API_BASE = "https://api.github.com"


def _headers(token: str, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}


def fetch_pr_diff(token: str, owner: str, repo: str, pr_number: int) -> str | None:
    try:
        response = httpx.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}",
            headers=_headers(token, "application/vnd.github.diff"),
            timeout=30,
        )
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.text
    except httpx.HTTPError as exc:
        logger.warning("Unable to fetch %s/%s PR #%s diff: %s", owner, repo, pr_number, exc)
        return None


def create_pr_review(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    comments: list[dict[str, object]],
    body: str = "Kodeks automated review",
    event: str = "COMMENT",
) -> dict | None:
    if not comments and not body:
        return None
    try:
        payload: dict[str, object] = {"commit_id": head_sha, "body": body, "event": event}
        if comments:
            payload["comments"] = comments
        response = httpx.post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            headers=_headers(token),
            json=payload,
            timeout=30,
        )
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        logger.warning("Unable to publish %s/%s PR #%s review: %s", owner, repo, pr_number, exc)
        return None


def post_pr_comment(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    body: str,
) -> dict | None:
    """Post an issue comment directly to the PR discussion."""
    if not body:
        return None
    try:
        response = httpx.post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/issues/{pr_number}/comments",
            headers=_headers(token),
            json={"body": body},
            timeout=30,
        )
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        logger.warning("Unable to post comment on %s/%s PR #%s: %s", owner, repo, pr_number, exc)
        return None