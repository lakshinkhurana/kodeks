import hmac
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import mongomock

from core.mongo_review_queue import MongoReviewQueue
from main import app


class DurableQueueTests(unittest.TestCase):
    def setUp(self):
        self.queue = MongoReviewQueue('mongodb://unused', client=mongomock.MongoClient())
        self.args = (1, 'Owner', 'Repo', 7, 'abc', 'main')

    def test_dedup_fenced_lease_and_safe_retry(self):
        self.queue.submit(self.args)
        self.queue.submit(self.args)
        self.assertEqual(self.queue.jobs.count_documents({}), 1)
        first = self.queue.claim()
        self.assertIsNone(self.queue.claim())
        self.queue.jobs.update_one({'_id': first['_id']}, {'$set': {'lease_until': datetime.now(timezone.utc) - timedelta(seconds=1)}})
        second = self.queue.claim()
        self.assertNotEqual(first['lease_token'], second['lease_token'])
        self.assertFalse(self.queue.finish(first, SimpleNamespace(success=True)))
        self.queue.finish(second, SimpleNamespace(success=False, retryable=True, retry_after=1))
        self.assertEqual(self.queue.jobs.find_one() ['status'], 'pending')
        self.queue.jobs.update_one({'_id': first['_id']}, {'$set': {'available_at': datetime.now(timezone.utc) - timedelta(seconds=1)}})
        third = self.queue.claim()
        self.queue.finish(third, SimpleNamespace(success=False, retryable=True))
        self.assertEqual(self.queue.jobs.find_one()['status'], 'failed')
        self.queue.submit(self.args)
        self.assertEqual(self.queue.jobs.find_one()['status'], 'pending')

    def test_health_counts_backlog_and_real_failures_but_not_skips(self):
        self.assertIsNone(self.queue.health())
        self.queue.submit(self.args)
        self.queue.finish(self.queue.claim(), SimpleNamespace(success=False, skipped=True))
        self.assertEqual(self.queue.jobs.find_one()["status"], "skipped")
        self.assertIsNone(self.queue.health())
        self.queue.submit((1, "owner", "repo", 8, "abc", "main"))
        self.queue.finish(self.queue.claim())
        self.assertEqual(self.queue.health(), "recent_failure")
        self.queue.jobs.update_one({"status": "failed"}, {"$set": {"failed_at": datetime.now(timezone.utc) - timedelta(minutes=21)}})
        self.assertIsNone(self.queue.health())
        for number in range(80):
            self.queue.submit((1, "owner", "repo", number + 100, "abc", "main"))
        self.assertEqual(self.queue.health(), "backlog")

    def test_ambiguous_failure_is_not_redelivered(self):
        self.queue.submit(self.args)
        self.queue.finish(self.queue.claim())
        self.queue.submit(self.args)
        self.assertEqual(self.queue.jobs.find_one()['status'], 'failed')


class WebhookStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_storage_failure_returns_503(self):
        class Failed:
            def submit(self, args):
                raise RuntimeError('offline')
        queue = SimpleNamespace(durable=Failed(), stopping=False)
        app.state.review_queue = queue
        payload = {'action': 'opened', 'installation': {'id': 1}, 'repository': {'full_name': 'a/b'},
                   'pull_request': {'number': 1, 'head': {'sha': 'abc'}}}
        body = json.dumps(payload).encode()
        signature = 'sha256=' + hmac.digest(b'secret', body, 'sha256').hex()
        headers = {'X-GitHub-Event': 'pull_request', 'X-Hub-Signature-256': signature}
        with patch.dict('os.environ', {'GITHUB_WEBHOOK_SECRET': 'secret'}, clear=True):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                response = await client.post('/webhook', content=body, headers=headers)
        self.assertEqual(response.status_code, 503)
