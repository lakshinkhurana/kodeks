import asyncio
import hashlib
import hmac
import json
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from main import app
from reviewer import ReviewResult, sendRequest


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_capacity_dedup_failure_and_health(self):
        started = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        running = 0
        peak = 0
        calls = []

        def work(*args):
            nonlocal running, peak
            with lock:
                calls.append(args[3])
                running += 1
                peak = max(peak, running)
                if running == 2:
                    started.set()
            release.wait(5)
            with lock:
                running -= 1
            if args[3] == 1:
                raise RuntimeError("simulated")
            return ReviewResult(success=True)

        async def post(client, number, signature=True):
            body = json.dumps({"action": "opened", "installation": {"id": 1},
                "repository": {"full_name": "owner/repo"},
                "pull_request": {"number": number, "head": {"sha": str(number)}}}).encode()
            digest = hmac.new(b"secret", body, hashlib.sha256).hexdigest() if signature else "bad"
            return await client.post("/webhook", content=body, headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=" + digest})

        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "secret"}), patch("main.process_pull_request_review", side_effect=work):
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                self.assertEqual((await post(client, 1, False)).json(), {"status": "ignored"})
                self.assertEqual((await post(client, 1)).status_code, 202)
                self.assertEqual((await post(client, 2)).status_code, 202)
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.assertEqual((await post(client, 1)).status_code, 202)
                for number in range(3, 103):
                    self.assertEqual((await post(client, number)).status_code, 202)
                self.assertEqual((await post(client, 103)).status_code, 503)
                self.assertEqual((await client.get("/healthz")).status_code, 200)
                response = await client.get("/review-healthz")
                self.assertEqual(response.json(), {"status": "degraded", "reason": "backlog"})
                self.assertEqual(response.headers["cache-control"], "no-store")
                release.set()
                deadline = time.monotonic() + 5
                while len(calls) < 102 and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                await app.state.review_queue.queue.join()
                self.assertEqual((await client.get("/review-healthz")).json()["reason"], "recent_failure")
                self.assertEqual((await post(client, 2)).status_code, 202)
                self.assertEqual((await post(client, 103)).status_code, 202)
                self.assertEqual((await post(client, 1)).status_code, 202)
        self.assertEqual(peak, 2)
        self.assertEqual(calls.count(1), 2)
        self.assertEqual(calls.count(2), 1)
        self.assertEqual(len(calls), 104)

    async def test_review_health_skips_and_store_failure(self):
        from core.review_queue import ReviewQueue
        queue = ReviewQueue()
        app.state.review_queue = queue
        queue.start()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                self.assertEqual((await client.get("/review-healthz")).json(), {"status": "ok"})
                queue.submit(lambda: ReviewResult(success=False, skipped=True), (), key="skip")
                await queue.queue.join()
                self.assertEqual((await client.get("/review-healthz")).status_code, 200)
                class Offline:
                    def health(self):
                        raise RuntimeError("secret")
                queue.durable = Offline()
                response = await client.get("/review-healthz")
                self.assertEqual(response.json(), {"status": "degraded", "reason": "store_unavailable"})
                queue.durable = None
        finally:
            await queue.stop()

    def test_push_skips_stale_branch(self):
        from reviewer import process_push_indexing
        with patch("reviewer.get_installation_token", return_value="token"), \
             patch("reviewer.is_current_branch_head", return_value=False) as current, \
             patch("arch.sot.index_remote_repository_tarball") as index:
            process_push_indexing(1, "owner", "repo", "old", "release/next")
        current.assert_called_once_with("token", "owner", "repo", "release/next", "old")
        index.assert_not_called()

    def test_branch_lookup_encodes_name_and_fails_closed(self):
        from core.github_api import is_current_branch_head
        with patch("core.github_api.httpx.get") as get:
            get.return_value.json.return_value = {"commit": {"sha": "new"}}
            self.assertFalse(is_current_branch_head("token", "owner", "repo", "release/next", "old"))
            self.assertIn("/branches/release%2Fnext", get.call_args.args[0])
            self.assertTrue(is_current_branch_head("token", "owner", "repo", "release/next", "new"))
            get.side_effect = httpx.ConnectError("offline")
            self.assertFalse(is_current_branch_head("token", "owner", "repo", "release/next", "new"))

    def test_stale_head_prevents_fetch_and_publish(self):
        with patch("reviewer.get_pr_base_sha", return_value=None), patch("reviewer.fetch_pr_diff") as fetch:
            result = sendRequest("token", "owner", "repo", 1, "old", check_current=True)
        self.assertFalse(result.success)
        fetch.assert_not_called()

    def test_head_changes_before_publish(self):
        with patch("reviewer.get_pr_base_sha", side_effect=["base", None]), \
             patch("reviewer.fetch_pr_diff", return_value="diff"), \
             patch("reviewer._request_llm_review", return_value=ReviewResult(success=True)), \
             patch("reviewer.create_pr_review") as publish:
            result = sendRequest("token", "owner", "repo", 1, "old", check_current=True)
        self.assertFalse(result.success)
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
