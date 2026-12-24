import hashlib
import hmac
import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import MagicMock, patch

import httpx
from starlette.requests import ClientDisconnect

import main as main_module
from core.mongo_review_queue import MongoReviewQueue
from core.review_queue import ReviewQueue
from main import app

try:
    import mongomock
except ImportError:  # pragma: no cover
    mongomock = None


_GITHUB_SECRET = "github-direct-secret"
_RELAY_SECRET = "relay-distinct-secret"
_FIXED_NOW = 1_700_000_000
_DELIVERY = "1111111a-222b-433c-844d-5555555555ef"
_SHA40 = "a" * 40
_SHA64 = "b" * 64


class _FakeDurableStore:
    def __init__(self, *, error: Exception | None = None, return_value: object = True):
        self.error = error
        self.return_value = return_value
        self.submitted: list[tuple] = []

    def submit(self, args):
        if self.error is not None:
            raise self.error
        self.submitted.append(args)
        return self.return_value

    def claim(self):
        return None

    def health(self):
        return None

    def close(self):
        pass


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _pr_payload(
    *,
    action: str = "opened",
    installation_id: object = 42,
    full_name: object = "octo-org/hello-world",
    pr_number: object = 7,
    head_sha: object = _SHA40,
    base_ref: object = "main",
) -> dict:
    return {
        "action": action,
        "installation": {"id": installation_id},
        "repository": {"full_name": full_name},
        "pull_request": {
            "number": pr_number,
            "head": {"sha": head_sha},
            "base": {"ref": base_ref},
        },
    }


def _push_payload(
    *,
    ref: object = "refs/heads/main",
    after: object = _SHA40,
    installation_id: object = 42,
    full_name: object = "octo-org/hello-world",
    default_branch: object = "main",
) -> dict:
    return {
        "ref": ref,
        "after": after,
        "installation": {"id": installation_id},
        "repository": {
            "full_name": full_name,
            "default_branch": default_branch,
        },
    }


def _relay_body(
    *,
    event: object = "pull_request",
    delivery: object = _DELIVERY,
    payload: object = None,
    sent_at: object = _FIXED_NOW,
) -> bytes:
    if payload is None:
        payload = _pr_payload()
    return json.dumps(
        {
            "event": event,
            "delivery": delivery,
            "payload": payload,
            "sent_at": sent_at,
        }
    ).encode("utf-8")


class WebhookRelayTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def _relay_client(
        self,
        *,
        queue: ReviewQueue | None = None,
        env: dict[str, str] | None = None,
    ):
        relay_env = (
            {"GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET, "KODEKS_RELAY_SECRET": _RELAY_SECRET}
            if env is None
            else env
        )
        previous = getattr(app.state, "review_queue", None)
        app.state.review_queue = queue
        try:
            with (
                patch.dict("os.environ", relay_env, clear=True),
                patch("main.time.time", return_value=_FIXED_NOW),
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    yield client
        finally:
            app.state.review_queue = previous

    async def _post_relay(
        self,
        client: httpx.AsyncClient,
        body: bytes,
        *,
        secret: str | None = _RELAY_SECRET,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        req_headers = dict(headers or {})
        if secret is not None and "X-Kodeks-Signature-256" not in req_headers:
            req_headers["X-Kodeks-Signature-256"] = _sign(body, secret)
        return await client.post("/webhook/relay", content=body, headers=req_headers)

    async def test_startup_does_not_require_relay_secret_and_fails_closed_when_disabled(self):
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET}, clear=True):
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
            ):
                self.assertEqual((await client.get("/healthz")).status_code, 200)
                body = _relay_body(event="ping", payload={})
                with patch("main.time.time", return_value=_FIXED_NOW):
                    for env in (
                        {"GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET},
                        {"GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET, "KODEKS_RELAY_SECRET": ""},
                        {"GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET, "KODEKS_RELAY_SECRET": " \t\n"},
                    ):
                        with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                            secret_used = env.get("KODEKS_RELAY_SECRET", "")
                            for candidate_secret in (secret_used, _GITHUB_SECRET):
                                resp = await self._post_relay(
                                    client,
                                    body,
                                    headers={"X-Kodeks-Signature-256": _sign(body, candidate_secret)},
                                )
                                self.assertEqual(resp.status_code, 403)
                                self.assertNotIn(_GITHUB_SECRET, resp.text)

    async def test_distinct_auth_direct_vs_relay_isolation(self):
        durable = _FakeDurableStore()
        async with self._relay_client(queue=ReviewQueue(durable=durable)) as client:
            # Relay secret equal to GitHub secret (or differing only by surrounding whitespace) must fail closed.
            body = _relay_body(event="ping", payload={})
            for bad_relay_secret in (_GITHUB_SECRET, f" {_GITHUB_SECRET} "):
                env = {
                    "GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET,
                    "KODEKS_RELAY_SECRET": bad_relay_secret,
                }
                with self.subTest(bad_relay_secret=bad_relay_secret), patch.dict("os.environ", env, clear=True):
                    resp = await self._post_relay(client, body, secret=bad_relay_secret)
                    self.assertEqual(resp.status_code, 403)

            pr_body = _relay_body()
            # GitHub secret or X-Hub-Signature-256 must never authorize /webhook/relay.
            for bad_headers in (
                {},
                {"X-Hub-Signature-256": _sign(pr_body, _GITHUB_SECRET)},
                {"X-Kodeks-Signature-256": _sign(pr_body, _GITHUB_SECRET)},
                {"X-Kodeks-Signature-256": "sha256=bad"},
                {b"X-Kodeks-Signature-256": b"sha256=\xff"},
            ):
                resp = await client.post("/webhook/relay", content=pr_body, headers=bad_headers)
                self.assertEqual(resp.status_code, 403)
            self.assertEqual(durable.submitted, [])

            # Direct /webhook keeps GitHub auth and extra GitHub fields, rejecting relay auth/headers.
            direct_payload = {**_pr_payload(), "sender": {"login": "octo"}}
            direct_payload["repository"]["id"] = 123
            direct_body = json.dumps(direct_payload).encode("utf-8")
            reject_direct = await client.post(
                "/webhook",
                content=direct_body,
                headers={
                    "X-GitHub-Event": "pull_request",
                    "X-Kodeks-Signature-256": _sign(direct_body, _RELAY_SECRET),
                    "X-Hub-Signature-256": _sign(direct_body, _RELAY_SECRET),
                },
            )
            self.assertEqual(reject_direct.status_code, 403)

            accept_direct = await client.post(
                "/webhook",
                content=direct_body,
                headers={
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": _sign(direct_body, _GITHUB_SECRET),
                },
            )
            self.assertEqual(accept_direct.status_code, 202)
            self.assertEqual(accept_direct.json(), {"status": "accepted"})
            self.assertEqual(durable.submitted, [(42, "octo-org", "hello-world", 7, _SHA40, "main", 123)])

            # Extra GitHub keys remain rejected on relay only.
            relay_extra = await self._post_relay(client, _relay_body(payload=direct_payload))
            self.assertEqual(relay_extra.status_code, 400)
            self.assertEqual(len(durable.submitted), 1)

    async def test_relay_pr_requires_durable_queue_and_handles_stopped_or_broken_store(self):
        body = _relay_body(payload=_pr_payload(action="synchronize", head_sha=_SHA64, base_ref="release/next"))

        async with self._relay_client() as client:
            # 1. No queue configured at all.
            app.state.review_queue = None
            self.assertEqual((await self._post_relay(client, body)).status_code, 503)

            # 2. Memory-only queue: MUST refuse PR with 503 and never enqueue in memory.
            mem_queue = ReviewQueue(durable=None)
            app.state.review_queue = mem_queue
            with patch.object(mem_queue, "submit") as mem_submit:
                self.assertEqual((await self._post_relay(client, body)).status_code, 503)
                mem_submit.assert_not_called()

            # 3. Stopping durable queue: MUST refuse with 503 without calling durable.submit.
            durable = _FakeDurableStore()
            stopping_queue = ReviewQueue(durable=durable)
            stopping_queue.stopping = True
            app.state.review_queue = stopping_queue
            self.assertEqual((await self._post_relay(client, body)).status_code, 503)
            self.assertEqual(durable.submitted, [])

            # 4. Broken store: MUST refuse with 503 without leaking exception message.
            broken_durable = _FakeDurableStore(error=RuntimeError("mongodb://user:topsecret@db:27017"))
            app.state.review_queue = ReviewQueue(durable=broken_durable)
            with self.assertLogs(main_module.logger, level="WARNING") as logs:
                resp = await self._post_relay(client, body)
            self.assertEqual(resp.status_code, 503)
            self.assertNotIn("topsecret", resp.text)
            self.assertFalse(any("topsecret" in entry for entry in logs.output))

            # 5. Non-True submit return values (False / None): MUST refuse with 503.
            for submit_return in (False, None):
                with self.subTest(submit_return=submit_return):
                    non_true_durable = _FakeDurableStore(return_value=submit_return)
                    app.state.review_queue = ReviewQueue(durable=non_true_durable)
                    resp = await self._post_relay(client, body)
                    self.assertEqual(resp.status_code, 503)
                    self.assertEqual(resp.json(), {"status": "unavailable"})
                    self.assertEqual(len(non_true_durable.submitted), 1)

            # 6. Healthy durable queue: persists exact args and returns 202 {"status": "accepted"}.
            healthy_durable = _FakeDurableStore()
            app.state.review_queue = ReviewQueue(durable=healthy_durable)
            resp = await self._post_relay(client, body)
            self.assertEqual(resp.status_code, 202)
            self.assertEqual(resp.json(), {"status": "accepted"})
            self.assertEqual(
                healthy_durable.submitted,
                [(42, "octo-org", "hello-world", 7, _SHA64, "release/next")],
            )

    async def test_sent_at_window_boundaries_and_refusals(self):
        durable = _FakeDurableStore()
        async with self._relay_client(queue=ReviewQueue(durable=durable)) as client:
            for delta in (-300, 0, 300):
                with self.subTest(accepted_delta=delta):
                    resp = await self._post_relay(client, _relay_body(sent_at=_FIXED_NOW + delta))
                    self.assertEqual(resp.status_code, 202)
                    self.assertEqual(resp.json(), {"status": "accepted"})
            self.assertEqual(len(durable.submitted), 3)

            for bad_sent_at in (
                _FIXED_NOW - 301,
                _FIXED_NOW + 301,
                0,
                -1,
                2**53,
                True,
                False,
                float(_FIXED_NOW),
                str(_FIXED_NOW),
                None,
            ):
                with self.subTest(bad_sent_at=bad_sent_at):
                    resp = await self._post_relay(client, _relay_body(sent_at=bad_sent_at))
                    self.assertGreaterEqual(resp.status_code, 400)
                    self.assertLess(resp.status_code, 500)
            self.assertEqual(len(durable.submitted), 3)

    async def test_event_comes_from_signed_body_only(self):
        durable = _FakeDurableStore()
        async with self._relay_client(queue=ReviewQueue(durable=durable)) as client:
            # Header claims pull_request, signed body says ping -> must run ping, never enqueue PR.
            ping_body = _relay_body(event="ping", payload={})
            resp = await self._post_relay(
                client,
                ping_body,
                headers={"X-GitHub-Event": "pull_request"},
            )
            self.assertEqual(resp.status_code, 202)
            self.assertEqual(durable.submitted, [])

            # Header claims ping, signed body says pull_request -> must enqueue PR.
            pr_body = _relay_body(event="pull_request", payload=_pr_payload())
            resp = await self._post_relay(
                client,
                pr_body,
                headers={"X-GitHub-Event": "ping"},
            )
            self.assertEqual(resp.status_code, 202)
            self.assertEqual(len(durable.submitted), 1)

    async def test_streamed_size_limit_32kib_and_client_disconnect(self):
        durable = _FakeDurableStore()
        async with self._relay_client(queue=ReviewQueue(durable=durable)) as client:
            base_body = _relay_body(event="ping", payload={})
            exact_body = base_body + b" " * (32 * 1024 - len(base_body))
            self.assertEqual(len(exact_body), 32 * 1024)
            self.assertEqual((await self._post_relay(client, exact_body)).status_code, 202)

            too_large = base_body + b" " * (32 * 1024 + 1 - len(base_body))
            self.assertEqual(len(too_large), 32 * 1024 + 1)
            self.assertEqual((await self._post_relay(client, too_large)).status_code, 413)

            async def chunked_stream():
                for _ in range(5):
                    yield b"x" * 8192

            resp_stream = await client.post(
                "/webhook/relay",
                content=chunked_stream(),
                headers={"X-Kodeks-Signature-256": _sign(too_large, _RELAY_SECRET)},
            )
            self.assertEqual(resp_stream.status_code, 413)

            async def disconnect_after_chunk(request_self):
                yield b"{"
                raise ClientDisconnect()

            async def disconnect_immediately(request_self):
                if False:  # pragma: no cover
                    yield b""
                raise ClientDisconnect()

            pr_body = _relay_body()
            for stream_fn in (disconnect_after_chunk, disconnect_immediately):
                with (
                    self.subTest(stream_fn=stream_fn.__name__),
                    patch.object(main_module.Request, "stream", stream_fn),
                ):
                    resp = await self._post_relay(client, pr_body)
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.json(), {"status": "invalid_request"})
            self.assertEqual(durable.submitted, [])

    async def test_malformed_json_invalid_shapes_control_chars_unsafe_numbers(self):
        durable = _FakeDurableStore()
        async with self._relay_client(queue=ReviewQueue(durable=durable)) as client:
            ping_raw = _relay_body(event="ping", payload={})
            raw_bad_bodies = [
                b"\xff\xfe",
                b"\xff\xfe" + ping_raw.decode("utf-8").encode("utf-16-le"),
                b"\xef\xbb\xbf" + ping_raw,
                b'{"event": "ping"',
                b"[]",
                b"null",
                b"[" * 2000 + b"]" * 2000,
                f'{{"event":"ping","event":"ping","delivery":"{_DELIVERY}","payload":{{}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{"v":NaN}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{"v":Infinity}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{"v":1e500}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{"v":{"9" * 30}}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping\\n","delivery":"{_DELIVERY}","payload":{{}},"sent_at":{_FIXED_NOW}}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{}},"sent_at":{_FIXED_NOW},"extra":1}}'.encode(),
                f'{{"event":"ping","delivery":"{_DELIVERY}","payload":{{}}}}'.encode(),
            ]
            for raw in raw_bad_bodies:
                with self.subTest(raw=raw[:60]):
                    resp = await self._post_relay(client, raw)
                    self.assertGreaterEqual(resp.status_code, 400)
                    self.assertLess(resp.status_code, 500)

            pr_base = _pr_payload()
            push_base = _push_payload()
            structured_bad = [
                {"event": "issues", "delivery": _DELIVERY, "payload": {}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY.upper(), "payload": {}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY.replace("-", ""), "payload": {}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": "{" + _DELIVERY + "}", "payload": {}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY + "\n", "payload": {}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY, "payload": [], "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY, "payload": None, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY, "payload": {"k": "a\x00b"}, "sent_at": _FIXED_NOW},
                {"event": "ping", "delivery": _DELIVERY, "payload": {"zen": "secret-ping-content"}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "extra": 1}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "installation": {"id": 42, "extra": 1}}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "repository": {"full_name": "octo-org/hello-world", "private": False}}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "pull_request": {**pr_base["pull_request"], "title": "x"}}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "pull_request": {**pr_base["pull_request"], "head": {"sha": _SHA40, "ref": "feat"}}}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": {**pr_base, "pull_request": {**pr_base["pull_request"], "base": {"ref": "main", "sha": _SHA40}}}, "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": {**push_base, "deleted": False}, "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": {**push_base, "installation": {"id": 42, "extra": 1}}, "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": {**push_base, "repository": {**push_base["repository"], "private": False}}, "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(action="closed"), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(installation_id=True), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(installation_id=-5), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(installation_id=0), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(installation_id=2**53), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(pr_number=False), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(pr_number=0), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(pr_number="7"), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(pr_number=2**53), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(head_sha="abc"), "sent_at": _FIXED_NOW},
                {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(head_sha="z" * 40), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(ref="refs/heads/feature"), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(ref="refs/tags/main"), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(default_branch=""), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(default_branch="a" * 256, ref="refs/heads/" + "a" * 256), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(default_branch="main\ud800", ref="refs/heads/main\ud800"), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(default_branch="main.lock", ref="refs/heads/main.lock"), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(installation_id=True), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(installation_id=2**53), "sent_at": _FIXED_NOW},
                {"event": "push", "delivery": _DELIVERY, "payload": _push_payload(after="1234"), "sent_at": _FIXED_NOW},
            ]
            for bad_name in (
                "owner",
                "a/b/c",
                "../repo",
                "./repo",
                "owner/.",
                "owner/..",
                "owner/repo\t",
                "-owner/repo",
                "owner-/repo",
                "_owner/repo",
                "owner_/repo",
                "own.er/repo",
                "üser/repo",
                "a" * 101 + "/repo",
                "owner/" + "b" * 101,
            ):
                structured_bad.append(
                    {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(full_name=bad_name), "sent_at": _FIXED_NOW}
                )
            for bad_ref in (
                "",
                "main\n",
                "main\t",
                "main\x00",
                "main\x7f",
                "main\x80",
                "main\x9f",
                "main branch",
                "main\u00a0branch",
                "@",
                "main@{0}",
                "a..b",
                "main.",
                ".hidden",
                "feat/.hidden",
                "main.lock",
                "feat.lock/sub",
                "/main",
                "main/",
                "feat//sub",
                "main~1",
                "main^",
                "a:b",
                "a?b",
                "a*b",
                "a[0]",
                "a\\b",
                "main\ud800",
                "main\udc00",
                "main\udc00\ud800",
                "a" * 256,
            ):
                structured_bad.append(
                    {"event": "pull_request", "delivery": _DELIVERY, "payload": _pr_payload(base_ref=bad_ref), "sent_at": _FIXED_NOW}
                )

            for doc in structured_bad:
                with self.subTest(doc=doc):
                    raw = json.dumps(doc).encode("utf-8")
                    resp = await self._post_relay(client, raw)
                    self.assertGreaterEqual(resp.status_code, 400)
                    self.assertLess(resp.status_code, 500)
            self.assertEqual(durable.submitted, [])

    async def test_valid_worker_aligned_boundaries_accepted(self):
        durable = _FakeDurableStore()
        queue = ReviewQueue(durable=durable)
        async with self._relay_client(queue=queue) as client:
            max_id = 2**53 - 1
            for payload in (
                _pr_payload(installation_id=max_id, pr_number=max_id, full_name="a/b", base_ref="a" * 255),
                _pr_payload(full_name="a" * 100 + "/" + "b" * 100, base_ref="feat/a.b"),
                _pr_payload(full_name="octo_org-1/my..repo", base_ref="feat/a.locker"),
                _pr_payload(full_name="octo/.hidden", base_ref="feat/@"),
                _pr_payload(base_ref="feat-\U0001f600"),
            ):
                with self.subTest(payload=payload):
                    resp = await self._post_relay(client, _relay_body(payload=payload))
                    self.assertEqual(resp.status_code, 202)
            self.assertEqual(len(durable.submitted), 5)

            with patch("reviewer.process_push_indexing"):
                max_branch = "a" * 255
                push_body = _relay_body(
                    event="push",
                    payload=_push_payload(default_branch=max_branch, ref=f"refs/heads/{max_branch}"),
                )
                self.assertEqual((await self._post_relay(client, push_body)).status_code, 202)
                self.assertEqual(queue.queue.qsize(), 1)

    async def test_ping_requires_durable_logs_only_guid_and_has_no_side_effects(self):
        ping_body = _relay_body(event="ping", payload={})
        non_empty_ping = _relay_body(event="ping", payload={"zen": "secret-ping-content"})

        async with self._relay_client() as client:
            # Missing queue must fail ping with 503.
            app.state.review_queue = None
            self.assertEqual((await self._post_relay(client, ping_body)).status_code, 503)

            # Memory-only queue must fail ping with 503.
            app.state.review_queue = ReviewQueue(durable=None)
            self.assertEqual((await self._post_relay(client, ping_body)).status_code, 503)

            # Stopping durable queue must fail ping with 503.
            durable = _FakeDurableStore()
            stopping_queue = ReviewQueue(durable=durable)
            stopping_queue.stopping = True
            app.state.review_queue = stopping_queue
            self.assertEqual((await self._post_relay(client, ping_body)).status_code, 503)

            # Active durable queue accepts {} ping, logs ONLY Accepted relay ping <guid>, no side effects.
            queue = ReviewQueue(durable=durable)
            app.state.review_queue = queue
            with (
                patch.object(queue, "submit") as mem_submit,
                patch("main.process_pull_request_review") as pr_mock,
                patch("reviewer.process_push_indexing") as push_mock,
            ):
                with self.assertLogs(main_module.logger, level="INFO") as logs:
                    resp = await self._post_relay(client, ping_body)
                self.assertEqual(resp.status_code, 202)
                self.assertEqual(resp.json(), {"status": "accepted"})
                self.assertEqual(
                    logs.output,
                    [f"INFO:{main_module.logger.name}:Accepted relay ping {_DELIVERY}"],
                )

                # Non-empty ping payload is rejected without logging private content or side effects.
                with self.assertLogs(main_module.logger, level="WARNING") as bad_logs:
                    bad_resp = await self._post_relay(client, non_empty_ping)
                self.assertEqual(bad_resp.status_code, 400)
                self.assertEqual(bad_resp.json(), {"status": "invalid_payload"})
                self.assertNotIn("secret-ping-content", bad_resp.text)
                self.assertFalse(any("secret-ping-content" in line for line in bad_logs.output))

                self.assertEqual(durable.submitted, [])
                mem_submit.assert_not_called()
                pr_mock.assert_not_called()
                push_mock.assert_not_called()

    async def test_push_best_effort_and_backpressure(self):
        push_body = _relay_body(
            event="push",
            payload=_push_payload(
                ref="refs/heads/release/next",
                default_branch="release/next",
                after=_SHA64,
            ),
        )
        # Memory-only queue still accepts default-branch push (in-memory best effort) and obeys maxsize=100 backpressure.
        queue = ReviewQueue(durable=None)
        with patch("reviewer.process_push_indexing") as push_fn:
            async with self._relay_client(queue=queue) as client:
                for _ in range(100):
                    resp = await self._post_relay(client, push_body)
                    self.assertEqual(resp.status_code, 202)
                    self.assertEqual(resp.json(), {"status": "accepted"})

                busy = await self._post_relay(client, push_body)
                self.assertEqual(busy.status_code, 503)
                self.assertEqual(busy.json(), {"status": "busy"})

                fn, args, _key = queue.queue.get_nowait()
                self.assertIs(fn, push_fn)
                self.assertEqual(
                    args,
                    (42, "octo-org", "hello-world", _SHA64, "release/next"),
                )

    async def test_direct_push_preserves_repository_id(self):
        queue = ReviewQueue()
        payload = _push_payload()
        payload["repository"]["id"] = 123
        body = json.dumps(payload).encode("utf-8")
        async with self._relay_client(queue=queue) as client:
            response = await client.post("/webhook", content=body, headers={
                "X-GitHub-Event": "push",
                "X-Hub-Signature-256": _sign(body, _GITHUB_SECRET),
            })
        self.assertEqual(response.status_code, 202)
        _, args, _ = queue.queue.get_nowait()
        self.assertEqual(args, (42, "octo-org", "hello-world", _SHA40, "main", 123))

    async def test_relay_pr_lifespan_with_mocked_mongo_store(self):
        env = {
            "GITHUB_WEBHOOK_SECRET": _GITHUB_SECRET,
            "KODEKS_RELAY_SECRET": _RELAY_SECRET,
            "KODEKS_QUEUE_MONGODB_URI": "mongodb://localhost/kodeks",
        }
        mock_durable = MagicMock()
        mock_durable.claim.return_value = None
        mock_durable.health.return_value = None
        mock_durable.submit.return_value = True

        with (
            patch.dict("os.environ", env, clear=True),
            patch("core.mongo_review_queue.MongoReviewQueue", return_value=mock_durable) as ctor,
            patch("main.time.time", return_value=_FIXED_NOW),
        ):
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
            ):
                ctor.assert_called_once_with("mongodb://localhost/kodeks")
                resp = await self._post_relay(client, _relay_body())
                self.assertEqual(resp.status_code, 202)
                self.assertEqual(resp.json(), {"status": "accepted"})
                mock_durable.submit.assert_called_once_with(
                    (42, "octo-org", "hello-world", 7, _SHA40, "main")
                )

    @unittest.skipIf(mongomock is None, "mongomock not installed")
    async def test_relay_pr_duplicates_with_mongomock(self):
        client_db = mongomock.MongoClient("mongodb://localhost/kodeks")
        mongo_queue = MongoReviewQueue("mongodb://localhost/kodeks", client=client_db)
        try:
            async with self._relay_client(queue=ReviewQueue(durable=mongo_queue)) as client:
                body_one = _relay_body(delivery=_DELIVERY)
                body_two = _relay_body(delivery="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
                r1 = await self._post_relay(client, body_one)
                r2 = await self._post_relay(client, body_two)
                self.assertEqual(r1.status_code, 202)
                self.assertEqual(r2.status_code, 202)
                self.assertEqual(mongo_queue.jobs.count_documents({}), 1)
                doc = mongo_queue.jobs.find_one({"_id": f"octo-org/hello-world:7:{_SHA40}"})
                self.assertIsNotNone(doc)
                self.assertEqual(doc["status"], "pending")

                # Retryable terminal failure may be redelivered once.
                mongo_queue.jobs.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "failed", "retryable": True}},
                )
                r3 = await self._post_relay(client, body_two)
                self.assertEqual(r3.status_code, 202)
                requeued = mongo_queue.jobs.find_one({"_id": doc["_id"]})
                self.assertEqual(requeued["status"], "pending")
                self.assertEqual(requeued["attempts"], 0)
        finally:
            mongo_queue.close()


if __name__ == "__main__":
    unittest.main()
