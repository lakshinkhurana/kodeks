"""Recover published dashboard findings without re-running the model or posting again."""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from anyio import to_thread
from pymongo import ReturnDocument

from core.dashboard_store import get_dashboard_db, record_published_review
from core.github_api import find_review_details
from core.github_auth import get_installation_token

logger = logging.getLogger(__name__)


def configured():
    return bool(os.getenv("MONGODB_URI") or os.getenv("KODEKS_QUEUE_MONGODB_URI"))


def stage_review(installation_id, repo_id, repository, number, head_sha, findings, *, checkpoint_key=None):
    now = datetime.now(timezone.utc)
    key = checkpoint_key or uuid4().hex
    pending = {
        "_id": key, "installation_id": installation_id, "repo_id": repo_id, "repository": repository,
        "number": number, "head_sha": head_sha, "findings": findings, "created_at": now,
        "marker": f"<!-- kodeks-sync:{key} -->", "next_attempt": now + timedelta(minutes=2),
    }
    collection = get_dashboard_db().pending_reviews
    if checkpoint_key is None:
        collection.insert_one(pending)
        return pending
    return collection.find_one_and_update(
        {"_id": key}, {"$setOnInsert": pending}, upsert=True, return_document=ReturnDocument.AFTER,
    )


def finish_review(token, pending, review):
    collection = get_dashboard_db().pending_reviews
    identity = {"_id": pending["_id"]}
    if not pending.get("review"):
        metadata = {key: review.get(key) for key in ("id", "html_url", "submitted_at")}
        collection.update_one(identity, {"$set": {"review": metadata}})
    complete = record_published_review(token, pending["repo_id"], pending["repository"],
                                       pending["number"], review, pending["findings"])
    if complete:
        collection.delete_one(identity)
    return complete


def recover_one():
    now = datetime.now(timezone.utc)
    collection = get_dashboard_db().pending_reviews
    pending = collection.find_one_and_update(
        {"next_attempt": {"$lte": now}},
        {"$set": {"next_attempt": now + timedelta(minutes=5)}, "$inc": {"attempts": 1}},
        sort=[("next_attempt", 1)], return_document=ReturnDocument.AFTER,
    )
    if not pending:
        return False
    identity = {"_id": pending["_id"], "attempts": pending["attempts"]}
    try:
        token = get_installation_token(pending["installation_id"])
        review = pending.get("review")
        if not review:
            owner, repo = pending["repository"].split("/", 1)
            review = find_review_details(token, owner, repo, pending["number"], pending["head_sha"], pending["marker"])
        if review:
            if finish_review(token, pending, review):
                return True
        elif now - pending["created_at"].replace(tzinfo=timezone.utc) > timedelta(days=1):
            # A failed or interrupted POST may have no matching review on GitHub.
            collection.delete_one({**identity, "review": {"$exists": False}})
            return True
    except Exception as exc:
        logger.warning("Dashboard recovery deferred for %s (%s)", pending["_id"], type(exc).__name__)
    delay = min(86400, 60 * 2 ** min(11, pending["attempts"] - 1))
    collection.update_one(identity, {"$set": {"next_attempt": now + timedelta(seconds=delay)}})
    return True


async def recovery_loop():
    while True:
        try:
            if await to_thread.run_sync(recover_one, abandon_on_cancel=True):
                continue
        except Exception as exc:
            logger.warning("Dashboard recovery unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(30)
