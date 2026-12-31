"""Durable metadata-only queue for pull-request reviews."""
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern
from core.review_checkpoint import ReviewCheckpoint

logger = logging.getLogger(__name__)
LEASE_SECONDS = 300
MAX_ATTEMPTS = 3
CHECKPOINT_RETENTION_SECONDS = 30 * 24 * 60 * 60


class MongoReviewQueue:
    def __init__(self, uri, client=None, *, collection_name="review_jobs"):
        self.client = client or MongoClient(uri, timeoutMS=4500, serverSelectionTimeoutMS=4000, retryWrites=True)
        self.client.admin.command("ping")
        self.jobs = self.client.get_default_database(default="kodeks").get_collection(
            collection_name, write_concern=WriteConcern(w="majority"))
        checkpoints = self.jobs.database["review_inference_checkpoints"]
        checkpoints.create_index("created_at", expireAfterSeconds=CHECKPOINT_RETENTION_SECONDS)
        self.checkpoint = ReviewCheckpoint(checkpoints)
        self.jobs.create_index([("status", 1), ("available_at", 1)])
        self.jobs.create_index([("status", 1), ("lease_until", 1)])
        self.jobs.create_index([("status", 1), ("failed_at", 1)])
        self.jobs.create_index("expires_at", expireAfterSeconds=0)

    def submit(self, args, *, repo_id=None):
        # Keep the positional payload compatible with workers from before the dashboard.
        if len(args) == 7:
            *args, repo_id = args
        _, owner, repo, number, head, _ = args
        key = f"{owner.lower()}/{repo.lower()}:{number}:{head}"
        now = datetime.now(timezone.utc)
        job = {"_id": key, "args": list(args), "repo_id": repo_id,
               "status": "pending", "attempts": 0, "available_at": now, "created_at": now}
        try:
            self.jobs.insert_one(job)
        except DuplicateKeyError:
            # Only explicitly safe terminal failures may be manually redelivered.
            self.jobs.update_one({"_id": key, "status": "failed", "retryable": True},
                                 {"$set": {"status": "pending", "attempts": 0, "available_at": now},
                                  "$unset": {"expires_at": "", "retryable": ""}})
        return True

    def claim(self):
        now = datetime.now(timezone.utc)
        token = uuid4().hex
        job = self.jobs.find_one_and_update(
            {"attempts": {"$lt": MAX_ATTEMPTS},
             "$or": [{"status": "pending", "available_at": {"$lte": now}},
                     {"status": "running", "lease_until": {"$lte": now}}]},
            {"$set": {"status": "running", "lease_until": now + timedelta(seconds=LEASE_SECONDS),
                      "lease_token": token}, "$inc": {"attempts": 1}},
            sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)
        if job is None:
            expired = self.jobs.update_many(
                {"status": "running", "attempts": {"$gte": MAX_ATTEMPTS}, "lease_until": {"$lte": now}},
                {"$set": {"status": "failed", "expires_at": now + timedelta(days=7), "retryable": False, "failed_at": now},
                 "$unset": {"lease_token": "", "lease_until": ""}})
            if expired.modified_count:
                logger.warning("%d review jobs exhausted their lease attempts", expired.modified_count)
        return job

    def renew(self, job):
        now = datetime.now(timezone.utc)
        return self.jobs.update_one(
            {"_id": job["_id"], "status": "running", "lease_token": job["lease_token"], "lease_until": {"$gt": now}},
            {"$set": {"lease_until": now + timedelta(seconds=LEASE_SECONDS)}}).matched_count

    def finish(self, job, result=None):
        now = datetime.now(timezone.utc)
        success = bool(getattr(result, "success", False))
        skipped = bool(getattr(result, "skipped", False))
        retryable = bool(getattr(result, "retryable", False))
        retry = retryable and not success and not skipped and job["attempts"] < MAX_ATTEMPTS
        try:
            delay = max(1, min(3600, float(getattr(result, "retry_after", None) or 10 * 2 ** (job["attempts"] - 1))))
        except (TypeError, ValueError):
            delay = 30
        fields = {"status": "pending" if retry else ("succeeded" if success else "skipped" if skipped else "failed")}
        if retry:
            fields["available_at"] = now + timedelta(seconds=delay)
        else:
            fields.update(expires_at=now + timedelta(days=7), retryable=retryable)
        if not retry and not success and not skipped:
            fields["failed_at"] = now
        updated = self.jobs.update_one({"_id": job["_id"], "status": "running", "lease_token": job["lease_token"]},
                                       {"$set": fields, "$unset": {"lease_token": "", "lease_until": ""}})
        if updated.matched_count and not retry and not success and not skipped:
            logger.warning("Review job dead-lettered after %d attempts", job["attempts"])
        return updated.matched_count

    def health(self):
        if self.jobs.count_documents({"status": "pending"}, limit=80) >= 80:
            return "backlog"
        if self.jobs.find_one({"status": "failed", "failed_at": {"$gte": datetime.now(timezone.utc) - timedelta(minutes=20)}}, {"_id": 1}):
            return "recent_failure"
        return None

    def close(self):
        self.client.close()
