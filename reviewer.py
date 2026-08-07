import json
import logging
import os
from dataclasses import dataclass, field

import requests
from dotenv import load_dotenv

from core.diff_parser import validate_review_comments
from core.emailer import resolve_notification_email, send_review_email
from core.github_api import create_pr_review, fetch_pr_diff
from core.github_auth import get_installation_token

load_dotenv()
logger = logging.getLogger(__name__)

PROMPT = """You are a senior software engineer reviewing a pull-request diff. Return only a valid JSON array of high-confidence actionable comments. Each comment must have exactly: file (repository-relative path), line (an added line in the diff), and comment (concise fix guidance). Return [] when there are no findings.\n\nPR DIFF:\n\n"""


@dataclass
class ReviewResult:
    success: bool
    error: str | None = None
    comments: list[dict[str, object]] = field(default_factory=list)
    review_url: str | None = None
    email_sent: bool = False


def _parse_comments(text: str) -> list[dict[str, object]]:
    text = text.strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1]).strip()
    parsed = json.loads(text)
    if not isinstance(parsed, list) or not all(isinstance(item, dict) for item in parsed):
        raise ValueError("LLM response must be a JSON array of objects")
    return parsed


def _request_review(diff: str) -> ReviewResult:
    url, api_key = os.getenv("URL"), os.getenv("AI_AGENT_KEY")
    if not url or not api_key:
        return ReviewResult(False, "LLM configuration is missing")
    try:
        response = requests.post(f"{url}?key={api_key}", headers={"Content-Type": "application/json"}, json={"contents": [{"role": "user", "parts": [{"text": PROMPT + diff}]}]}, timeout=30)
        response.raise_for_status()
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return ReviewResult(True, comments=_parse_comments(text))
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.exception("LLM review request failed: %s", exc)
        return ReviewResult(False, "LLM review request failed")


def process_pull_request_review(installation_id: int, owner: str, repo: str, pr_number: int, head_sha: str) -> ReviewResult:
    try:
        token = get_installation_token(installation_id)
    except Exception as exc:
        logger.exception("Failed to get installation token: %s", exc)
        return ReviewResult(False, "GitHub authentication failed")
    diff = fetch_pr_diff(token, owner, repo, pr_number)
    if not diff:
        return ReviewResult(False, "No diff to evaluate")
    result = _request_review(diff)
    if not result.success:
        return result
    comments = validate_review_comments(result.comments, diff)
    if not comments:
        logger.info("No valid comments for %s/%s PR #%s", owner, repo, pr_number)
        result.comments = []
        return result
    review = create_pr_review(token, owner, repo, pr_number, head_sha, comments)
    if review is None:
        return ReviewResult(False, "GitHub rejected the review", comments)
    result.comments = comments
    result.review_url = review.get("html_url") if isinstance(review, dict) else None
    result.email_sent = send_review_email(resolve_notification_email(installation_id, f"{owner}/{repo}"), f"{owner}/{repo}", pr_number, comments, result.review_url)
    logger.info("Completed review for %s/%s PR #%s with %s comment(s)", owner, repo, pr_number, len(comments))
    return result