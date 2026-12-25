import asyncio
import hashlib
import hmac
import json
import logging
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from main import _GITHUB_MAX_BODY_BYTES, _verify_webhook_signature, app
from reviewer import ReviewResult, sendRequest


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_webhook_secret_required_before_startup(self):
        for env in ({}, {"GITHUB_WEBHOOK_SECRET": ""}, {"GITHUB_WEBHOOK_SECRET": " \t"}):
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True), patch("main.ReviewQueue") as queue:
                with self.assertRaises(RuntimeError):
                    async with app.router.lifespan_context(app):
                        self.fail("Started without a webhook secret")
                queue.assert_not_called()

    def test_blank_secrets_never_verify(self):
        for secret in ("", " \t"):
            digest = hmac.digest(secret.encode(), b"{}", "sha256").hex()
            self.assertFalse(_verify_webhook_signature(b"{}", "sha256=" + digest, secret))

    async def test_rejected_webhooks_never_submit(self):
        payload = {"action": "opened", "installation": {"id": 1}, "repository": {"full_name": "a/b"},
                   "pull_request": {"number": 1, "head": {"sha": "abc"}}}
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "secret"}, clear=True):
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                with patch.object(app.state.review_queue, "submit") as submit:
                    for signature in (None, b"sha256=bad", b"sha256=" + b"0" * 64, b"sha256=\xff"):
                        headers = {b"X-GitHub-Event": b"pull_request"}
                        if signature is not None:
                            headers[b"X-Hub-Signature-256"] = signature
                        response = await client.post("/webhook", json=payload, headers=headers)
                        self.assertEqual(response.status_code, 403)
                    submit.assert_not_called()

    async def test_malformed_webhook_signature_rejected_before_reading_body(self):
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "secret"}, clear=True), \
             patch("main._read_bounded_body") as read_body:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for signature in (
                    None,
                    b"",
                    b"sha256=bad",
                    b"sha256=" + b"A" * 64,
                    b"sha256=" + b"0" * 63,
                    b"sha256=" + b"0" * 65,
                    b"sha256=" + b"g" * 64,
                    b"sha1=" + b"0" * 40,
                    b"sha256=\xff",
                ):
                    headers = {b"X-GitHub-Event": b"pull_request"}
                    if signature is not None:
                        headers[b"X-Hub-Signature-256"] = signature
                    response = await client.post("/webhook", content=b"{}", headers=headers)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json(), {"status": "forbidden"})
            read_body.assert_not_called()

    async def test_webhook_size_limit_rejects_declared_and_streamed_bodies(self):
        self.assertEqual(_GITHUB_MAX_BODY_BYTES, 25 * 1024 * 1024)
        headers = {
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": "sha256=" + "0" * 64,
        }

        async def oversized_stream():
            yield b"a" * 40
            yield b"b" * 40

        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "secret"}, clear=True), \
             patch("main._GITHUB_MAX_BODY_BYTES", 64):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                declared = await client.post("/webhook", content=b"{}", headers={**headers, "Content-Length": "65"})
                self.assertEqual(declared.status_code, 413)
                self.assertEqual(declared.json(), {"status": "payload_too_large"})

                streamed = await client.post("/webhook", content=oversized_stream(), headers=headers)
                self.assertEqual(streamed.status_code, 413)
                self.assertEqual(streamed.json(), {"status": "payload_too_large"})

                invalid_cl = await client.post("/webhook", content=b"{}", headers={**headers, "Content-Length": "abc"})
                self.assertEqual(invalid_cl.status_code, 400)
                self.assertEqual(invalid_cl.json(), {"status": "invalid_request"})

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

        async def post(client, number):
            body = json.dumps({"action": "opened", "installation": {"id": 1},
                "repository": {"full_name": "owner/repo"},
                "pull_request": {"number": number, "head": {"sha": str(number)}}}).encode()
            digest = hmac.new(b"secret", body, hashlib.sha256).hexdigest()
            return await client.post("/webhook", content=body, headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=" + digest})

        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "secret"}, clear=True), patch("main.process_pull_request_review", side_effect=work):
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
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
                class Offline:
                    def health(self):
                        raise RuntimeError("secret")

                class StubHealth:
                    def __init__(self, reason):
                        self.reason = reason

                    def health(self):
                        return self.reason

                with self.assertLogs(level="INFO") as logs:
                    self.assertEqual((await client.get("/review-healthz?token=query-marker")).json(), {"status": "ok"})
                    queue.submit(lambda: ReviewResult(success=False, skipped=True), (), key="skip")
                    await queue.queue.join()
                    self.assertEqual((await client.get("/review-healthz")).status_code, 200)
                    queue.durable = Offline()
                    response = await client.get("/review-healthz?token=query-marker")
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json(), {"status": "degraded", "reason": "store_unavailable"})
                    for reason in ("backlog", "recent_failure", "raw-error-marker"):
                        queue.durable = StubHealth(reason)
                        resp = await client.get("/review-healthz")
                        self.assertEqual(resp.status_code, 503)
                        self.assertEqual(resp.json(), {"status": "degraded", "reason": reason})
                    queue.durable = None
                self.assertEqual(
                    [(r.name, r.levelno, r.getMessage()) for r in logs.records],
                    [
                        ("main", logging.INFO, "Review health check passed"),
                        ("main", logging.INFO, "Review health check passed"),
                        ("main", logging.WARNING, "Review health check failed: store_unavailable"),
                        ("main", logging.WARNING, "Review health check failed: backlog"),
                        ("main", logging.WARNING, "Review health check failed: recent_failure"),
                        ("main", logging.WARNING, "Review health check failed: unknown"),
                    ],
                )
                joined = "\n".join(logs.output)
                for marker in ("query-marker", "secret", "raw-error-marker"):
                    self.assertNotIn(marker, joined)
        finally:
            queue.durable = None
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
