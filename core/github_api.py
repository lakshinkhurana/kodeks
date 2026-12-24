"""GitHub API client for pull-request review operations."""

import logging
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)
GITHUB_API_BASE = "https://api.github.com"


def _headers(token: str, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}


def is_transient_api_error(exc: httpx.HTTPError) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        limited = status == 403 and ("Retry-After" in exc.response.headers or exc.response.headers.get("X-RateLimit-Remaining") == "0")
        return limited or status == 429 or status >= 500
    return isinstance(exc, httpx.RequestError)


def get_pr_base_sha(token: str, owner: str, repo: str, pr_number: int, head_sha: str) -> str | None:
    base = get_pr_base(token, owner, repo, pr_number, head_sha)
    return base["sha"] if base else None


def get_pr_base(token: str, owner: str, repo: str, pr_number: int, head_sha: str) -> dict | None:
    response = httpx.get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}", headers=_headers(token), timeout=30)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Malformed GitHub PR response")
    state = data.get("state")
    head = data.get("head")
    if state not in ("open", "closed") or not isinstance(head, dict):
        raise ValueError("Malformed GitHub PR response")
    sha = head.get("sha")
    if not isinstance(sha, str) or not sha.strip():
        raise ValueError("GitHub PR response omitted the head commit")
    if state == "closed" or sha != head_sha:
        return None
    base_data = data.get("base")
    base = base_data.get("sha") if isinstance(base_data, dict) else None
    if not isinstance(base, str) or not base:
        raise ValueError("GitHub PR response omitted the base commit")
    return base_data


def is_current_branch_head(token: str, owner: str, repo: str, branch: str, sha: str) -> bool:
    try:
        response = httpx.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches/{quote(branch, safe='')}",
            headers=_headers(token), timeout=30,
        )
        response.raise_for_status()
        return (response.json().get("commit") or {}).get("sha") == sha
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        logger.warning("Unable to verify branch head for %s/%s", owner, repo)
        return False


MAX_DIFF_BYTES = 10 * 1024 * 1024


class DiffLimitExceeded(Exception):
    """The pull request diff exceeded the download budget."""


def fetch_pr_diff(token: str, owner: str, repo: str, pr_number: int) -> str | None:
    try:
        with httpx.stream("GET", f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}",
                          headers={**_headers(token, "application/vnd.github.diff"), "Accept-Encoding": "identity"}, timeout=30) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                logger.warning("Unexpected content encoding for %s/%s PR #%s diff", owner, repo, pr_number)
                return None
            content = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                if len(content) + len(chunk) > MAX_DIFF_BYTES or response.num_bytes_downloaded > MAX_DIFF_BYTES:
                    raise DiffLimitExceeded("Pull request diff exceeds download limit")
                content.extend(chunk)
            return content.decode(response.encoding or "utf-8", errors="replace")
    except httpx.HTTPError as exc:
        if is_transient_api_error(exc):
            raise
        logger.warning("Unable to fetch %s/%s PR #%s diff", owner, repo, pr_number)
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


def find_review(token: str, owner: str, repo: str, pr_number: int, head_sha: str, marker: str) -> str | None:
    review = find_review_details(token, owner, repo, pr_number, head_sha, marker)
    return review["html_url"] if review else None


def find_review_details(token: str, owner: str, repo: str, pr_number: int, head_sha: str, marker: str) -> dict | None:
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
    for page in range(1, 11):
        response = httpx.get(url, params={"per_page": 100, "page": page}, headers=_headers(token), timeout=30)
        response.raise_for_status()
        reviews = response.json()
        if not isinstance(reviews, list):
            raise ValueError("Invalid GitHub review list")
        for review in reviews:
            if (review.get("commit_id") == head_sha and (review.get("user") or {}).get("type") == "Bot"
                    and marker in (review.get("body") or "") and review.get("html_url")):
                return review
        if "next" not in response.links:
            return None
    raise ValueError("GitHub review list exceeds reconciliation budget")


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
