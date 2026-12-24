import json
import unittest
from unittest.mock import patch

import mongomock
from pymongo.errors import AutoReconnect

from core.dashboard_store import migrate, record_published_review
from core.mongo_review_queue import MongoReviewQueue
from reviewer import ReviewResult, _parse_review_comments, sendRequest


class DashboardStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().kodeks
        migrate(self.db)
        migrate(self.db)
        self.review = {"id": 25, "html_url": "https://github.com/o/r/pull/3#pullrequestreview-25",
                       "submitted_at": "2026-12-01T01:00:00Z"}
        self.finding = {"file": "x.py", "line": 1, "comment": "Check the value", "severity": "high",
                        "suggested_patch": "@@ -1 +1 @@\n-old\n+new", "title": "Check input"}
        self.enterContext(patch("core.dashboard_store.get_dashboard_db", return_value=self.db))

    def test_published_review_stores_only_posted_findings_and_preserves_status(self):
        cross_file = {"file": "caller.py", "line": None, "comment": "Check the caller"}
        findings = _parse_review_comments(json.dumps([self.finding] * 21 + [cross_file]))
        diff = "+++ b/x.py\n@@ -0,0 +1 @@\n+value"
        url = "https://github.com/o/r/pull/3#discussion_r23"
        with patch("reviewer.fetch_pr_diff", return_value=diff), patch("reviewer._get_sot_context", return_value=""), \
             patch("reviewer._request_llm_review", side_effect=lambda *a, **kw: ReviewResult(True, comments=findings)), \
             patch("reviewer.create_pr_review", return_value=self.review) as post, patch("reviewer.send_review_email"), \
             patch("core.dashboard_store.httpx.get") as comments:
            comments.return_value.json.return_value = [{"id": 23, "path": "x.py", "line": 1, "body": "Check the value"}]
            for replay in (False, True):
                result = sendRequest("token", "o", "r", 3, "abc", repo_id=123)
                self.assertTrue(result.success)
                self.assertEqual(len(post.call_args.args[5]), 20)
                self.assertNotIn("severity", post.call_args.args[5][0])
                if not replay:
                    self.db.suggestions.update_one({"position": 0}, {"$set": {"status": "applied"}})
        self.assertEqual(self.db.suggestions.count_documents({}), 21)
        first = self.db.suggestions.find_one({"position": 0})
        self.assertEqual(first["status"], "applied")
        self.assertEqual((first["repo_id"], first["pr_number"], first["severity"]), (123, 3, "high"))
        self.assertEqual((first["comment_url"], first["suggested_patch"]), (url, self.finding["suggested_patch"]))
        last = self.db.suggestions.find_one({"position": 20})
        self.assertEqual((last["severity"], last["comment_url"]), ("unrated", self.review["html_url"]))
        self.assertEqual(self.db.pull_requests.count_documents({}), 1)
        self.assertEqual(self.db.repos.find_one()["_id"], 123)

    def test_clean_review_and_transient_failure(self):
        with patch("core.dashboard_store.get_dashboard_db", side_effect=[AutoReconnect(), self.db]):
            record_published_review("token", 7, "o/r", 1, self.review, [])
        self.assertEqual(self.db.repos.find_one()["_id"], 7)
        self.assertEqual(self.db.suggestions.count_documents({}), 0)

    def test_failed_post_writes_nothing(self):
        with patch("reviewer.fetch_pr_diff", return_value="diff"), patch("reviewer._get_sot_context", return_value=""), \
             patch("reviewer._request_llm_review", return_value=ReviewResult(True, comments=[self.finding])), \
             patch("reviewer.create_pr_review", return_value=None):
            self.assertFalse(sendRequest("token", "o", "r", 3, "abc", repo_id=123).success)
        self.assertIsNone(self.db.repos.find_one())

    def test_queue_preserves_repository_identity(self):
        queue = MongoReviewQueue("mongodb://unused", client=self.db.client)
        args = (1, "o", "r", 3, "abc", "main", 123)
        queue.submit(args)
        job = queue.claim()
        self.assertEqual(job["args"], list(args[:6]))
        self.assertEqual(job["repo_id"], 123)
