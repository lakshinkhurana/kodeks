import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import httpx
from dotenv import load_dotenv

load_dotenv()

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


class LLMResponseError(ValueError):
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
        response = httpx.post(
            f"{URL}?key={API_KEY}",
            headers={"Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
    except httpx.TimeoutException:
        logger.exception("LLM request timed out")
        return ReviewResult(success=False, error="LLM request timed out", retryable=True)
    except httpx.HTTPError:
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


def _resolve_local_repo_path(repo_name: str) -> Path | None:
    raw_root = os.getenv("REPOS_ROOT_DIR")
    candidates = []
    if raw_root and raw_root.strip():
        candidates.append(Path(raw_root.strip()) / repo_name)
    candidates.extend([
        Path.cwd().parent / repo_name,
        Path.cwd().parent / repo_name.replace("-", "_"),
        Path.cwd() if Path.cwd().name == repo_name else None,
    ])
    for c in candidates:
        if c and c.is_dir() and (c / ".git").is_dir():
            return c
    return None


def _get_git_head_sha(repo_dir: Path) -> str | None:
    try:
        import subprocess
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception as exc:
        logger.debug("Failed to read HEAD from %s: %s", repo_dir, exc)
    return None


def _get_sot_context(
    repository: str,
    changed_files: list[str],
    pr_head_sha: str,
    sot_store: Any | None = None,
) -> str | None:
    """Safely enrich review with SOT context; fails open on any error."""
    try:
        from arch.sot import build_sot_context_prompt, get_default_store, index_repository
        store = sot_store or get_default_store(repository)

        stored_sha = store.get_commit_sha(repository)
        has_symbols = bool(store.get_symbols(repository))

        if has_symbols and stored_sha and stored_sha == pr_head_sha:
            context = build_sot_context_prompt(repository, changed_files, store, pr_head_sha)
            if context:
                logger.info(
                    "SOT enriched review for %s @ %s (context_len=%d)",
                    repository, pr_head_sha[:7], len(context)
                )
            return context or None

        # SOT missing or stale; look for a local repository clone
        owner, repo_name = repository.split("/", 1) if "/" in repository else ("", repository)
        local_repo_dir = _resolve_local_repo_path(repo_name)
        if not local_repo_dir:
            logger.info("SOT unavailable for %s (no SOT file and no local checkout found)", repository)
            return None

        local_sha = _get_git_head_sha(local_repo_dir)
        if local_sha != pr_head_sha:
            logger.info(
                "SOT unavailable for %s: local checkout at %s, PR head is %s",
                repository, (local_sha[:7] if local_sha else "unknown"), pr_head_sha[:7]
            )
            return None

        # Local checkout matches PR head; index it and persist SOT
        logger.info("Indexing SOT for %s at %s from %s", repository, pr_head_sha[:7], local_repo_dir)
        index_repository(local_repo_dir, repository, commit_sha=pr_head_sha, store=store)
        context = build_sot_context_prompt(repository, changed_files, store, pr_head_sha)
        if context:
            logger.info(
                "SOT indexed and enriched review for %s @ %s (context_len=%d)",
                repository, pr_head_sha[:7], len(context)
            )
        return context or None

    except Exception as exc:
        logger.warning("SOT enrichment failed gracefully: %s", exc)
        return None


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

    from core.diff_parser import changed_lines_by_file
    changed_files = list(changed_lines_by_file(diff).keys())
    if changed_files:
        sot_context = _get_sot_context(repository, changed_files, head_sha, sot_store)

    result = _request_llm_review(diff, sot_context=sot_context)
    if not result.success:
        return result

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
