import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

try:
    import requests
except ImportError:
    requests = None

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(): pass

from core.diff_parser import validate_review_comments
from core.emailer import resolve_notification_email, send_review_email
from core.github_api import create_pr_review, fetch_pr_diff
from core.github_auth import get_installation_token

logger = logging.getLogger(__name__)

API_KEY = os.getenv("AI_AGENT_KEY")
URL = os.getenv("URL")


PROMPT = """You are a senior software engineer reviewing a pull-request diff. Return only a valid JSON array of high-confidence actionable comments. Each comment must have exactly: file (repository-relative path), line (an added line in the diff), and comment (concise fix guidance). Return [] when there are no findings.\n\nPR DIFF:\n\n"""


@dataclass
class ReviewResult:
    success: bool
    error: str | None = None
    response: str | None = None
    retryable: bool = False
    status_code: int | None = None
    raw_response: str | None = None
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


class ReviewError(Exception):
    """Base error for reviewer failures."""


class DiffFetchError(ReviewError):
    """Raised when a PR diff cannot be fetched or used."""


class LLMResponseError(ReviewError):
    """Raised when the LLM response is not a usable review comment array."""


def _extract_review_text(result: dict) -> str:
    try:
        return result["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMResponseError("LLM response did not contain review text") from exc


def _parse_review_comments(review_text: str) -> list[dict[str, object]]:
    text = review_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1]).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMResponseError("LLM review was not valid JSON") from exc

    if not isinstance(parsed, list):
        raise LLMResponseError("LLM review must be a JSON array")
    if not all(isinstance(comment, dict) for comment in parsed):
        raise LLMResponseError("LLM review contains a non-object comment")
    return parsed


def _request_llm_review(diff: str, sot_context: str | None = None) -> ReviewResult:
    if not URL or not API_KEY:
        logger.error("LLM request cannot be sent because URL or AI_AGENT_KEY is missing")
        return ReviewResult(success=False, error="LLM configuration is missing")

    full_prompt = PROMPT
    if sot_context:
        full_prompt = f"{sot_context}\n\n{PROMPT}"
    full_prompt += diff

    payload = {"contents": [{"role": "user", "parts": [{"text": full_prompt}]}]}
    try:
        response = requests.post(
            f"{URL}?key={API_KEY}",
            headers={"Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
    except requests.Timeout:
        logger.exception("LLM request timed out")
        return ReviewResult(success=False, error="LLM request timed out", retryable=True)
    except requests.RequestException:
        logger.exception("LLM request failed")
        return ReviewResult(success=False, error="LLM request failed", retryable=True)

    if response.status_code >= 400:
        logger.error("LLM request returned HTTP %s: %s", response.status_code, response.text)
        return ReviewResult(
            success=False,
            error=f"LLM request failed with HTTP {response.status_code}",
            retryable=response.status_code >= 500,
            status_code=response.status_code,
            raw_response=response.text,
        )

    try:
        review_text = _extract_review_text(response.json())
        comments = _parse_review_comments(review_text)
    except ValueError:
        logger.exception("LLM response was not valid JSON")
        return ReviewResult(
            success=False,
            error="LLM response was not valid JSON",
            status_code=response.status_code,
            raw_response=response.text,
        )
    except LLMResponseError as exc:
        logger.exception("LLM response was invalid: %s", exc)
        return ReviewResult(
            success=False,
            error=str(exc),
            status_code=response.status_code,
            raw_response=response.text,
        )

    return ReviewResult(
        success=True,
        response=review_text,
        status_code=response.status_code,
        raw_response=response.text,
        comments=comments,
    )


def sendRequest(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    notification_email: str | None = None,
    sot_store: Any | None = None,
) -> ReviewResult:
    """Generate, validate, post, and notify about an automated PR review."""
    diff = fetch_pr_diff(token, owner, repo, pr_number)
    if not diff or not diff.strip():
        return ReviewResult(success=False, error="No diff to be evaluated")

    repository = f"{owner}/{repo}"
    sot_context = None

    # Retrieve SoT region context if available
    try:
        from arch.sot import build_sot_context_prompt, get_default_store
        store = sot_store or get_default_store()
        from core.diff_parser import changed_lines_by_file
        changed_files = list(changed_lines_by_file(diff).keys())
        if changed_files:
            sot_context = build_sot_context_prompt(repository, changed_files, store, head_sha)
    except Exception as exc:
        logger.debug("SoT context formulation skipped: %s", exc)

    result = _request_llm_review(diff, sot_context=sot_context)
    if not result.success:
        return result

    # Deterministic verification of candidate comments
    try:
        from arch.sot import verify_review_comments
        valid_comments = verify_review_comments(result.comments, diff)
    except Exception:
        valid_comments = validate_review_comments(result.comments, diff)

    if not valid_comments:
        logger.info("No valid inline review comments for %s/%s PR #%s", owner, repo, pr_number)
        result.comments = []
        return result

    review = create_pr_review(token, owner, repo, pr_number, head_sha, valid_comments)
    if review is None:
        return ReviewResult(
            success=False,
            error="GitHub rejected the pull-request review",
            comments=valid_comments,
        )

    result.comments = valid_comments
    result.review_url = review.get("html_url") if isinstance(review, dict) else None
    result.email_sent = send_review_email(
        notification_email,
        repository,
        pr_number,
        valid_comments,
        result.review_url,
    )
    return result


def process_pull_request_review(
    installation_id: int,
    owner: str,
    repo: str,
    pr_number: int,
    head_sha: str,
) -> ReviewResult:
    """Background entry point for a webhook-triggered pull-request review."""
    try:
        token = get_installation_token(installation_id)
    except Exception as exc:
        logger.exception("Failed to get installation token: %s", exc)
        return ReviewResult(success=False, error="GitHub authentication failed")

    recipient = resolve_notification_email(installation_id, f"{owner}/{repo}")
    result = sendRequest(token, owner, repo, pr_number, head_sha, recipient)
    if result.success:
        logger.info(
            "Completed review for %s/%s PR #%s with %s comment(s)",
            owner,
            repo,
            pr_number,
            len(result.comments),
        )
    else:
        logger.error("Review failed for %s/%s PR #%s: %s", owner, repo, pr_number, result.error)
    return result
