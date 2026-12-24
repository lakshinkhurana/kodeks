import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import mongomock
from pymongo.errors import AutoReconnect

from core import review_sync
from core.dashboard_store import migrate, save_review
from reviewer import ReviewResult, process_pull_request_review


class ReviewSyncTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().kodeks
        migrate(self.db)
        self.enterContext(patch.dict(os.environ, {"MONGODB_URI": "mongomock://test", "GITHUB_WEBHOOK_SECRET": "fixture"}))
        for module in ("review_sync", "dashboard_store"):
            self.enterContext(patch(f"core.{module}.get_dashboard_db", return_value=self.db))
        self.review = {"id": 12, "html_url": "https://github.com/o/r/pull/9#pullrequestreview-12",
                       "submitted_at": "2026-12-15T10:00:00Z", "commit_id": "abc", "user": {"type": "Bot"}}
        self.comments = [{"id": 24, "path": "x.py", "line": 5, "original_line": 1, "body": "Check input"}]
        self.inline = {"file": "x.py", "line": 1, "comment": "Check input", "severity": "high",
                       "suggested_patch": "-old\n+new"}
        general = {"file": "caller.py", "line": 0, "comment": "Check the caller"}
        self.enterContext(patch("reviewer.get_installation_token", return_value="temporary-token"))
        self.token = self.enterContext(patch("core.review_sync.get_installation_token", return_value="fresh-token"))
        self.enterContext(patch("reviewer.fetch_pr_diff", return_value="+++ b/x.py\n@@ -0,0 +1 @@\n+value"))
        self.sot_context = self.enterContext(patch("reviewer._get_sot_context", return_value=""))
        self.enterContext(patch("reviewer.get_pr_base_sha", return_value="base"))
        self.enterContext(patch("reviewer.find_review", return_value=None))
        self.enterContext(patch("reviewer.send_review_email"))
        self.model = self.enterContext(patch("reviewer._request_llm_review",
            side_effect=lambda *a, **kw: ReviewResult(True, comments=[self.inline, general])))
        self.post = self.enterContext(patch("reviewer.create_pr_review", side_effect=self.publish))
        self.get = self.enterContext(patch("httpx.get", side_effect=self.github))

    def publish(self, *args, **kwargs):
        staged = self.db.pending_reviews.find_one()
        self.assertIn(staged["marker"], kwargs["body"])
        self.assertNotIn("temporary-token", str(staged))
        self.review["body"] = kwargs["body"]
        return self.review

    def github(self, url, **kwargs):
        self.assertIn(kwargs["headers"]["Authorization"], ["Bearer fresh-token", "Bearer temporary-token"])
        if url.endswith("/reviews"):
            data = [self.review]
        elif url.endswith("/reviews/12/comments"):
            data = self.comments
        else:
            self.fail(f"Unexpected URL {url}")
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    def run_review(self, repo_id=99):
        return process_pull_request_review(42, "o", "r", 9, "abc", repo_id=repo_id, retry_transient=True)

    def recover(self):
        self.db.pending_reviews.update_many({}, {"$set": {"next_attempt": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        self.assertTrue(review_sync.recover_one())
        self.assertFalse(review_sync.recover_one())

    def test_disconnect_after_publish_recovers_from_exact_github_marker(self):
        with patch.object(self.db.pending_reviews, "update_one", side_effect=AutoReconnect()):
            self.assertTrue(self.run_review().success)
        self.assertEqual(self.db.suggestions.count_documents({}), 0)
        self.assertNotIn("review", self.db.pending_reviews.find_one())
        self.recover()
        self.model.assert_called_once()
        self.post.assert_called_once()
        self.token.assert_called_once_with(42)
        self.assertEqual(self.db.suggestions.count_documents({}), 2)
        self.assertEqual(self.db.suggestions.find_one({"position": 0})["suggested_patch"], "-old\n+new")
        self.assertIsNone(self.db.pending_reviews.find_one())

    def test_partial_write_recovers_without_duplicate_or_status_reset(self):
        original = self.db.suggestions.update_one
        def disconnect(identity, *args, **kwargs):
            if identity["position"] == 1:
                raise AutoReconnect()
            return original(identity, *args, **kwargs)

        with patch.object(self.db.suggestions, "update_one", side_effect=disconnect):
            self.assertTrue(self.run_review().success)
        self.assertEqual(self.db.suggestions.count_documents({}), 1)
        self.db.suggestions.update_one({}, {"$set": {"status": "dismissed"}})
        self.recover()
        self.assertEqual(self.db.suggestions.count_documents({}), 2)
        self.assertEqual(self.db.suggestions.find_one({"position": 0})["status"], "dismissed")
        self.assertIsNone(self.db.pending_reviews.find_one())
        self.post.assert_called_once()

    def test_links_upgrade_but_never_regress(self):
        with patch("httpx.get", side_effect=httpx.ReadTimeout("offline")):
            self.assertTrue(self.run_review().success)
        self.assertEqual(self.db.suggestions.find_one({"position": 0})["comment_url"], self.review["html_url"])
        self.db.suggestions.update_one({"position": 0}, {"$set": {"status": "applied"}})
        self.recover()
        self.assertIsNone(self.db.pending_reviews.find_one())
        with patch("httpx.get", side_effect=httpx.ReadTimeout("offline")):
            save_review("token", 99, "o/r", 9, self.review, [(self.inline, True)])
        inline = self.db.suggestions.find_one({"position": 0})
        self.assertEqual(inline["comment_url"], "https://github.com/o/r/pull/9#discussion_r24")
        self.assertEqual(inline["status"], "applied")
        self.assertEqual(self.db.suggestions.find_one({"position": 1})["comment_url"], self.review["html_url"])

    def test_no_review_matched_after_interrupted_post(self):
        self.post.side_effect = None
        self.post.return_value = None
        self.assertFalse(self.run_review().success)
        self.recover()
        self.assertIsNone(self.db.suggestions.find_one())
        self.assertIsNotNone(self.db.pending_reviews.find_one())
        self.post.assert_called_once()

    def test_stage_failure_is_retryable_before_post(self):
        with patch.object(self.db.pending_reviews, "insert_one", side_effect=AutoReconnect()):
            result = self.run_review()
        self.assertFalse(result.success)
        self.assertTrue(result.retryable)
        self.post.assert_not_called()

    def test_legacy_job_uses_base_repository_id(self):
        with patch("reviewer.get_pr_base", return_value={"sha": "base", "repo": {"id": 99}}):
            self.assertTrue(self.run_review(repo_id=None).success)
        self.assertEqual(self.sot_context.call_args.kwargs["repo_id"], 99)
        self.assertEqual(self.db.suggestions.find_one()["repo_id"], 99)
        self.assertIsNone(self.db.pending_reviews.find_one())
