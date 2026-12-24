"""MongoDB storage for published reviews and dashboard sessions."""
import logging
import os
from datetime import datetime, timezone
from functools import lru_cache

import httpx
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

from arch.sot.db import get_db
from core.github_api import GITHUB_API_BASE, _headers

logger = logging.getLogger(__name__)
SEVERITIES = ("critical", "high", "medium", "low", "info", "unrated")


def migrate(db):
    db.repos.create_index("full_name")
    db.pull_requests.create_index([("repo_id", 1), ("pr_number", 1)], unique=True)
    db.suggestions.create_index([("repo_id", 1), ("review_id", 1), ("position", 1)], unique=True)
    db.suggestions.create_index([("repo_id", 1), ("created_at", -1), ("_id", -1)])
    db.suggestions.create_index([("repo_id", 1), ("status", 1), ("severity", 1)])
    db.pending_reviews.create_index("next_attempt")
    db.dashboard_sessions.create_index("expires_at", expireAfterSeconds=0)
    db.dashboard_states.create_index("expires_at", expireAfterSeconds=0)


@lru_cache(maxsize=1)
def get_dashboard_db():
    if os.getenv("MONGODB_URI"):
        db = get_db()
    elif uri := os.getenv("KODEKS_QUEUE_MONGODB_URI"):
        client = MongoClient(uri, timeoutMS=5000, retryWrites=True)
        db = client.get_default_database(default="kodeks")
    else:
        raise PyMongoError("Configure MongoDB for the dashboard")
    migrate(db)
    return db


def _comment_links(token, repository, number, review_id):
    url = f"{GITHUB_API_BASE}/repos/{repository}/pulls/{number}/reviews/{review_id}/comments"
    try:
        response = httpx.get(url, headers=_headers(token), params={"per_page": 100}, timeout=5)
        response.raise_for_status()
        links = {}
        for entry in response.json():
            key = (entry["path"], entry.get("original_line") or entry.get("line"), entry["body"].strip())
            links.setdefault(key, []).append(
                f"https://github.com/{repository}/pull/{number}#discussion_r{int(entry['id'])}"
            )
        return links
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        logger.warning("Comment links unavailable for review %s, linking to review", review_id)
        return {}


def _upsert(collection, identity, update):
    try:
        collection.update_one(identity, update, upsert=True)
    except DuplicateKeyError:
        if not collection.update_one(identity, update).matched_count:
            raise


def save_review(token, repo_id, repository, number, review, findings):
    db = get_dashboard_db()
    review_id = review["id"]
    review_url = review.get("html_url") or f"https://github.com/{repository}/pull/{number}#pullrequestreview-{review_id}"
    submitted = review.get("submitted_at")
    created = datetime.fromisoformat(submitted.replace("Z", "+00:00")) if submitted else datetime.now(timezone.utc)
    links = _comment_links(token, repository, number, review_id) if any(inline for _, inline in findings) else {}
    _upsert(db.repos, {"_id": repo_id}, {"$set": {"full_name": repository}, "$max": {"last_review_at": created}})
    pr = {"repo_id": repo_id, "pr_number": number}
    _upsert(db.pull_requests, pr, {"$max": {"last_review_at": created}})
    complete = True
    for position, (finding, inline) in enumerate(findings):
        path, line = finding["file"], finding["line"] or None
        body = finding["comment"].strip()
        matching = links.get((path, line, body)) if inline else None
        url = matching.pop(0) if matching else None
        identity = {"repo_id": repo_id, "review_id": review_id, "position": position}
        fields = {
            "pr_number": number, "file_path": path, "line_start": line, "line_end": line,
            "title": finding.get("title") or body.splitlines()[0][:100],
            "severity": finding.get("severity", "unrated"), "explanation": body,
            "suggested_patch": finding.get("suggested_patch"), "status": "open",
            "created_at": created,
        }
        update = {"$setOnInsert": fields}
        if url:
            update["$set"] = {"comment_url": url}
        else:
            fields["comment_url"] = review_url
            if inline:
                complete = False
        _upsert(db.suggestions, identity, update)
    return complete


def record_published_review(token, repo_id, repository, number, review, findings):
    if not repo_id or not isinstance(review, dict) or not review.get("id"):
        return
    for attempt in range(2):
        try:
            return save_review(token, repo_id, repository, number, review, findings)
        except PyMongoError:
            if not attempt:
                continue
        except Exception as exc:
            logger.error("Dashboard write failed for review %s (%s)", review["id"], type(exc).__name__)
            return None
    logger.error("Dashboard write failed twice for published review %s", review["id"])
    return None


if __name__ == "__main__":
    load_dotenv()
    get_dashboard_db()
    print("Dashboard collections and indexes ready")
