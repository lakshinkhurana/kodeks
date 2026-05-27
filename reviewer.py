import logging
import os
from dataclasses import dataclass, field

import requests
from dotenv import load_dotenv

from core.github_api import fetch_pr_diff

load_dotenv()

API_KEY = os.getenv("AI_AGENT_KEY")

prompt = """
You are a senior software engineer performing a code review.
Analyze the provided code diff. Look for:
- Bugs and logical errors
- Security vulnerabilities
- Performance issues
- Code quality and maintainability improvements

Be specific and reference line numbers where applicable. Provide actionable feedback.

You must respond ONLY in valid JSON format matching this schema:
[
  {
    "file": "path/to/file.py",
    "line": 42,
    "comment": "Your review comment here"
  }
]

PR DIFF:

"""

# TO DO : diff is done , finish reviewer.py and send to llm now , edit prompt and test
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class ReviewResult:
    success: bool
    response: str | None = None
    error: str | None = None
    retryable: bool = False
    status_code: int | None = None
    raw_response: str | None = None
    comments: list[dict] = field(default_factory=list)


class ReviewError(Exception):
    """Base error for reviewer failures."""


class DiffFetchError(ReviewError):
    """Raised when a PR diff cannot be fetched or used."""


class LLMResponseError(ReviewError):
    """Raised when the LLM response shape is not usable."""


def verifyDiff(token: str, owner: str, repo: str, pr_number: int):
    pr_diff = fetch_pr_diff(token, owner, repo, pr_number)
    if not pr_diff or not pr_diff.strip():
        logger.info("No diff to evaluate for %s/%s PR #%s", owner, repo, pr_number)
        raise DiffFetchError("No diff to be evaluated")

    final_prompt = prompt + pr_diff
    return final_prompt


URL = os.getenv("URL")


def _extract_review_text(result: dict) -> str:
    try:
        return result["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMResponseError("LLM response did not contain review text") from exc


def sendRequest(token: str, owner: str, repo: str, pr_number: int):
    try:
        final_prompt = verifyDiff(token, owner, repo, pr_number)
    except DiffFetchError as e:
        return ReviewResult(success=False, error=str(e))

    if not URL or not API_KEY:
        logger.error(
            "LLM request cannot be sent because URL or AI_AGENT_KEY is missing"
        )
        return ReviewResult(success=False, error="LLM configuration is missing")

    headers = {"Content-Type": "application/json"}

    payload = {"contents": [{"role": "user", "parts": [{"text": final_prompt}]}]}

    try:
        response = requests.post(
            f"{URL}?key={API_KEY}", headers=headers, json=payload, timeout=30
        )
    except requests.Timeout as e:
        logger.exception(
            "LLM request timed out for %s/%s PR #%s: %s", owner, repo, pr_number, e
        )
        return ReviewResult(
            success=False, error="LLM request timed out", retryable=True
        )
    except requests.RequestException as e:
        logger.exception(
            "LLM request failed for %s/%s PR #%s: %s", owner, repo, pr_number, e
        )
        return ReviewResult(success=False, error="LLM request failed", retryable=True)

    logger.info("Response Code: %s", response.status_code)
    logger.info("Response text: %s", response.text)

    resp_code = response.status_code

    if resp_code >= 400:
        logger.error("LLM request returned HTTP %s: %s", resp_code, response.text)
        return ReviewResult(
            success=False,
            error=f"LLM request failed with HTTP {resp_code}",
            retryable=resp_code >= 500,
            status_code=resp_code,
            raw_response=response.text,
        )

    try:
        result = response.json()
        review_text = _extract_review_text(result)
    except ValueError as e:
        logger.exception(
            "LLM response was not valid JSON for %s/%s PR #%s: %s",
            owner,
            repo,
            pr_number,
            e,
        )
        return ReviewResult(
            success=False,
            error="LLM response was not valid JSON",
            status_code=resp_code,
            raw_response=response.text,
        )
    except LLMResponseError as e:
        logger.exception(
            "LLM response shape was invalid for %s/%s PR #%s: %s",
            owner,
            repo,
            pr_number,
            e,
        )
        return ReviewResult(
            success=False,
            error=str(e),
            status_code=resp_code,
            raw_response=response.text,
        )

    return ReviewResult(
        success=True,
        response=review_text,
        status_code=resp_code,
        raw_response=response.text,
    )
