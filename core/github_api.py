"""GitHub API client — fetch PR diff and related operations."""

import logging

import httpx

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"


def fetch_pr_diff(token: str, owner: str, repo: str, pr_number: int) -> str | None:
    """
    Fetch the raw diff for a pull request.
    Returns the diff text or None on error (logs and does not raise).
    """
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.diff",
    }
    try:
        with httpx.get(url, headers=headers) as resp:
            if resp.status_code >= 400:
                logger.warning(
                    "GitHub API error fetching PR diff: %s %s",
                    resp.status_code,
                    resp.text[:500],
                )
                return None
            return resp.text
    except httpx.HTTPError as e:
        logger.warning("HTTP error fetching PR diff: %s", e)
        return None
