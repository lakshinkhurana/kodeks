import asyncio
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
        with patch.dict('os.environ', {'GITHUB_WEBHOOK_SECRET': ''}):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                response = await client.post('/webhook', json=payload, headers={'X-GitHub-Event': 'pull_request'})
        self.assertEqual(response.status_code, 503)
