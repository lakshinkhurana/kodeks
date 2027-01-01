import asyncio
import hmac
import json
import os
import unittest
from unittest.mock import patch

from core.diff_parser import changed_files_for_context, changed_lines_by_file, validate_review_comments
from core.emailer import resolve_notification_email, send_review_email
from core.github_api import create_pr_review
from reviewer import (
    MAX_MODEL_INPUT_BYTES, PROMPT, ReviewResult,
    _build_model_prompt, _changed_sot_context, _parse_review_comments, sendRequest,
)


DIFF = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -4,2 +4,4 @@ def work():
     existing = True
+    unsafe = input()
+    return unsafe
"""


class DiffParserTests(unittest.TestCase):
    def test_collects_only_added_lines(self):
        self.assertEqual(changed_lines_by_file(DIFF), {"app.py": {5, 6}})

    def test_context_paths_include_deletions_and_renames(self):
        diff = ("diff --git a/deleted.py b/deleted.py\n--- a/deleted.py\n+++ /dev/null\n"
                "@@ -1 +0,0 @@\n-old\n"
                "diff --git a/old.py b/new.py\nsimilarity index 100%\n"
                "rename from old.py\nrename to new.py\n"
                "diff --git a/old name.py b/new name.py\n"
                "rename from old name.py\nrename to new name.py\n")
        self.assertEqual(changed_files_for_context(diff), ["deleted.py", "old.py", "new.py", "old name.py", "new name.py"])
        self.assertEqual(changed_lines_by_file(diff), {})

    def test_discards_comments_outside_the_changed_lines(self):
        comments = [
            {"file": "app.py", "line": 5, "comment": "Validate this input."},
            {"file": "app.py", "line": 4, "comment": "Not changed."},
            {"file": "other.py", "line": 5, "comment": "Wrong file."},
        ]
        self.assertEqual(
            validate_review_comments(comments, DIFF),
            [{"path": "app.py", "line": 5, "side": "RIGHT", "body": "Validate this input."}],
        )


class ReviewerParsingTests(unittest.TestCase):
    def test_accepts_a_json_array_inside_a_markdown_fence(self):
        parsed = _parse_review_comments(
            "```json\n[{\"file\": \"app.py\", \"line\": 5, \"comment\": \"Fix it.\"}]\n```"
        )
        self.assertEqual(parsed[0]["line"], 5)

    def test_rejects_invalid_findings(self):
        from reviewer import LLMResponseError

        for raw in ('[{}]', '[{"file":"a.py","line":true,"comment":"bad"}]'):
            with self.subTest(raw=raw), self.assertRaises(LLMResponseError):
                _parse_review_comments(raw)

    def test_clean_review_is_comment_only_unless_opted_in(self):
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value="repository context"
        ), patch("reviewer._request_llm_review", return_value=ReviewResult(success=True)), patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://example.com"}
        ) as publish, patch.dict(os.environ, {"KODEKS_ALLOW_BOT_APPROVALS": "false"}):
            sendRequest("token", "owner", "repo", 1, "sha")
            self.assertEqual(publish.call_args.kwargs["event"], "COMMENT")
            with patch.dict(os.environ, {"KODEKS_ALLOW_BOT_APPROVALS": "true"}):
                sendRequest("token", "owner", "repo", 1, "sha")
                self.assertEqual(publish.call_args.kwargs["event"], "APPROVE")
                with patch("reviewer._get_sot_context", return_value=None):
                    sendRequest("token", "owner", "repo", 1, "sha")
                self.assertEqual(publish.call_args.kwargs["event"], "COMMENT")

    def test_empty_context_is_distinct_from_unavailable_and_does_not_approve(self):
        diff = "diff --git a/old.py b/old.py\n--- a/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n"
        with patch("reviewer.fetch_pr_diff", return_value=diff), patch(
            "reviewer._get_sot_context", return_value=""
        ) as context, patch("reviewer._request_llm_review", return_value=ReviewResult(success=True)), patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://example.com"}
        ) as publish, patch.dict(os.environ, {"KODEKS_ALLOW_BOT_APPROVALS": "true"}):
            sendRequest("token", "owner", "repo", 1, "sha")
        self.assertEqual(context.call_args.args[1], ["old.py"])
        self.assertIn("No matching Python repository context", publish.call_args.kwargs["body"])
        self.assertEqual(publish.call_args.kwargs["event"], "COMMENT")

    def test_transient_github_read_failure_can_be_retried(self):
        import httpx
        from reviewer import process_pull_request_review

        with patch("reviewer.get_installation_token", return_value="token"), patch(
            "reviewer.get_pr_base_sha", side_effect=httpx.ConnectError("offline")
        ), patch("reviewer.create_pr_review") as publish:
            result = process_pull_request_review(1, "owner", "repo", 1, "sha", retry_transient=True)
        self.assertTrue(result.retryable)
        publish.assert_not_called()

    def test_large_diff_is_skipped_with_an_advisory_comment(self):
        from core.github_api import DiffLimitExceeded

        with patch("reviewer.fetch_pr_diff", side_effect=DiffLimitExceeded("too large")), patch(
            "reviewer._request_llm_review"
        ) as model, patch("reviewer.create_pr_review") as publish:
            result = sendRequest("token", "owner", "repo", 1, "sha")
        self.assertFalse(result.success)
        self.assertIn("download limit", publish.call_args.kwargs["body"])
        model.assert_not_called()

    def test_durable_retry_does_not_post_a_failure(self):
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value=None
        ), patch("reviewer._request_llm_review", return_value=ReviewResult(success=False, retryable=True)), patch(
            "reviewer.create_pr_review"
        ) as publish, patch.dict(os.environ, {"GITHUB_WEBHOOK_SECRET": ""}):
            result = sendRequest("token", "owner", "repo", 1, "sha", retry_transient=True)
        self.assertTrue(result.retryable)
        publish.assert_not_called()

    def test_durable_replay_reuses_a_published_review(self):
        with patch.dict(os.environ, {"GITHUB_WEBHOOK_SECRET": "test-secret"}), patch(
            "reviewer.find_review", return_value="https://example.com/review"
        ) as found, patch("reviewer.fetch_pr_diff") as fetch:
            result = sendRequest("token", "owner", "repo", 1, "sha", retry_transient=True)
        self.assertTrue(result.success)
        self.assertTrue(found.call_args.args[-1].startswith("<!-- kodeks-review:"))
        fetch.assert_not_called()

    def test_partition_review_comments_splits_inline_and_general(self):
        from core.diff_parser import partition_review_comments
        comments = [
            {"file": "app.py", "line": 5, "comment": "Valid inline on added line."},
            {"file": "notifications/dispatcher.py", "line": 23, "comment": "Cross-file broken caller."},
        ]
        inline, general = partition_review_comments(comments, DIFF)
        self.assertEqual(len(inline), 1)
        self.assertEqual(inline[0]["line"], 5)
        self.assertEqual(len(general), 1)
        self.assertIn("Cross-file broken caller", general[0])
        self.assertIn("notifications/dispatcher.py:23", general[0])

    def test_posts_and_emails_only_validated_comments(self):
        llm_result = ReviewResult(
            success=True,
            comments=[
                {"file": "app.py", "line": 5, "comment": "Validate this input."},
                {"file": "notifications/dispatcher.py", "line": 23, "comment": "External caller broken."},
            ],
        )
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value=None
        ), patch(
            "reviewer._request_llm_review", return_value=llm_result
        ), patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://github.com/owner/repo/pull/1"}
        ) as post_review, patch("reviewer.send_review_email", return_value=True) as send_email:
            result = sendRequest("token", "owner", "repo", 1, "sha", "owner@example.com")

        self.assertTrue(result.success)
        self.assertTrue(result.email_sent)
        self.assertEqual(result.comments[0]["line"], 5)
        post_review.assert_called_once()
        # Ensure general findings were delivered in the review body
        call_kwargs = post_review.call_args.kwargs
        self.assertIn("Cross-File & Contract Impact", call_kwargs.get("body", ""))
        self.assertIn("External caller broken", call_kwargs.get("body", ""))
        send_email.assert_called_once()

    def test_send_request_enriches_llm_with_sot_context(self):
        llm_result = ReviewResult(success=True, comments=[])
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value="=== ARCH CONTEXT ==="
        ) as mock_sot, patch(
            "reviewer._request_llm_review", return_value=llm_result
        ) as mock_llm, patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://example.com"}
        ):
            sendRequest("token", "owner", "repo", 1, "sha123")

        mock_sot.assert_called_once_with(
            "owner/repo", ["app.py"], "sha123", None, token="token", base_ref="main", diff=DIFF
        )
        mock_llm.assert_called_once_with(DIFF, sot_context="=== ARCH CONTEXT ===")

    def test_prompt_rules_and_model_prompt_ordering(self):
        for phrase in ("untrusted", "concrete", "persisted state", "failure mode", "awaiting a non-awaitable", "[]", "suggested_patch"):
            self.assertIn(phrase, PROMPT.lower())
        self.assertNotIn("invoking a synchronous function with 'await'", PROMPT.lower())
        self.assertNotIn("PR DIFF:", PROMPT)

        context = "=== REPOSITORY ARCHITECTURAL CONTEXT ===\n- fn()\n========================================="
        assembled = _build_model_prompt(DIFF, context)
        idx_rules = assembled.index(PROMPT.strip())
        idx_ctx = assembled.index(context)
        idx_diff = assembled.index("PR DIFF:\n\n" + DIFF)
        self.assertLess(idx_rules, idx_ctx)
        self.assertLess(idx_ctx, idx_diff)
        self.assertTrue(assembled.endswith(DIFF))

        no_ctx = _build_model_prompt(DIFF, None)
        self.assertTrue(no_ctx.startswith(PROMPT.strip()))
        self.assertTrue(no_ctx.endswith("PR DIFF:\n\n" + DIFF))

    def test_send_request_strips_base_excerpts_before_omitting_sot_context(self):
        sig_block = "=== REPOSITORY ARCHITECTURAL CONTEXT ===\n- caller(): calls changed.\n========================================="
        excerpt_block = "=== REFERENCED BASE CODE (UNTRUSTED EVIDENCE) ===\n" + ("   1: pass\n" * 80) + "================================================="
        full_ctx = sig_block + "\n\n" + excerpt_block
        limit = len(_build_model_prompt(DIFF, sig_block).encode()) + 20
        llm_result = ReviewResult(success=True, comments=[])
        with patch("reviewer.MAX_MODEL_INPUT_BYTES", limit), patch(
            "reviewer.fetch_pr_diff", return_value=DIFF
        ), patch(
            "reviewer._get_sot_context", return_value=full_ctx
        ), patch(
            "reviewer._request_llm_review", return_value=llm_result
        ) as mock_llm, patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://example.com"}
        ):
            sendRequest("token", "owner", "repo", 1, "sha123")

        sent_ctx = mock_llm.call_args.kwargs["sot_context"]
        self.assertEqual(sent_ctx, sig_block)
        self.assertNotIn("REFERENCED BASE CODE", sent_ctx)

        too_small = len(_build_model_prompt(DIFF).encode()) + 10
        with patch("reviewer.MAX_MODEL_INPUT_BYTES", too_small), patch(
            "reviewer.fetch_pr_diff", return_value=DIFF
        ), patch(
            "reviewer._get_sot_context", return_value=full_ctx
        ), patch(
            "reviewer._request_llm_review", return_value=llm_result
        ) as mock_llm_omitted, patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://example.com"}
        ):
            sendRequest("token", "owner", "repo", 1, "sha123")

        self.assertIsNone(mock_llm_omitted.call_args.kwargs["sot_context"])

    def test_changed_sot_context_wires_base_source_loader_and_never_logs_snippets(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import mongomock
        from arch.sot import SourceOfTruthStore, index_repository

        base_sha = "c" * 40
        head_sha = "d" * 40
        old = "def check(v: int) -> bool:\n    raise ValueError('bad')\n"
        new = "def check(v: int) -> bool:\n    return False\n"
        caller = "from service import check\ndef run():\n    check(1)\n    UNIQUE_SECRET_BODY_LINE()\n"
        store = SourceOfTruthStore(db=mongomock.MongoClient().test)
        with TemporaryDirectory() as root:
            (Path(root) / "service.py").write_text(old)
            (Path(root) / "caller.py").write_text(caller)
            index_repository(root, "owner/repo", base_sha, store, repo_id=7)

        import difflib
        diff = "diff --git a/service.py b/service.py\n" + "".join(
            difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile="a/service.py", tofile="b/service.py")
        )
        with patch("reviewer.fetch_review_sources", return_value={"service.py": (old, new)}), patch(
            "reviewer.fetch_base_sources", return_value={"caller.py": caller}
        ) as mock_base, self.assertLogs("reviewer", level="INFO") as logs:
            ctx = _changed_sot_context("owner/repo", ["service.py"], store, head_sha, base_sha, 7, "tok", diff)

        self.assertIsNotNone(ctx)
        self.assertIn("UNIQUE_SECRET_BODY_LINE()", ctx)
        mock_base.assert_called_once_with("tok", "owner", "repo", base_sha, ["caller.py"])
        joined_logs = "\n".join(logs.output)
        self.assertNotIn("UNIQUE_SECRET_BODY_LINE", joined_logs)

    def test_changed_sot_context_surfaces_state_change_chain_and_prompt_budget(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import difflib
        import mongomock
        from arch.sot import SourceOfTruthStore, index_repository

        base_sha = "e" * 40
        head_sha = "f" * 40
        enums_src = "from enum import Enum\nclass PayState(Enum):\n    PENDING = 'pending'\n    CAPTURED = 'captured'\n"
        old_orders = (
            "from enums import PayState\n"
            "from receipts import record_payment\n"
            "class Payment:\n"
            "    def __init__(self):\n"
            "        self.state = PayState.PENDING\n"
            "    def capture(self):\n"
            "        self.state = PayState.PENDING\n"
            "def settle(pay: Payment):\n"
            "    pay.capture()\n"
            "    return record_payment(pay)\n"
        )
        new_orders = old_orders.replace("    def capture(self):\n        self.state = PayState.PENDING\n",
                                        "    def capture(self):\n        self.state = PayState.CAPTURED\n")
        receipts_src = (
            "from orders import Payment\n"
            "ROWS = []\n"
            "def serialize_payment(pay: Payment) -> dict:\n"
            "    return {'state': pay.state.value}\n"
            "def record_payment(pay: Payment) -> dict:\n"
            "    row = serialize_payment(pay)\n"
            "    ROWS.append(row)\n"
            "    return row\n"
            "def fetch_rows() -> list:\n"
            "    return list(ROWS)\n"
        )
        metrics_src = (
            "from enums import PayState\n"
            "from receipts import fetch_rows\n"
            "def count_pending_settlements() -> int:\n"
            "    return sum(1 for r in fetch_rows() if r['state'] == PayState.PENDING.value)\n"
        )
        store = SourceOfTruthStore(db=mongomock.MongoClient().test)
        with TemporaryDirectory() as root:
            for name, text in (("enums.py", enums_src), ("orders.py", old_orders),
                               ("receipts.py", receipts_src), ("metrics.py", metrics_src)):
                (Path(root) / name).write_text(text)
            index_repository(root, "owner/repo", base_sha, store, repo_id=9)

        diff = "diff --git a/orders.py b/orders.py\n" + "".join(
            difflib.unified_diff(old_orders.splitlines(True), new_orders.splitlines(True),
                                 fromfile="a/orders.py", tofile="b/orders.py")
        )
        base_map = {"receipts.py": receipts_src, "metrics.py": metrics_src}
        with patch("reviewer.fetch_review_sources", return_value={"orders.py": (old_orders, new_orders)}), patch(
            "reviewer.fetch_base_sources", side_effect=lambda *a: {p: base_map[p] for p in a[4][:2] if p in base_map}
        ) as mock_base, self.assertLogs("reviewer", level="INFO") as logs:
            ctx = _changed_sot_context("owner/repo", ["orders.py"], store, head_sha, base_sha, 9, "tok", diff)

        self.assertIsNotNone(ctx)
        self.assertIn("count_pending_settlements", ctx)
        self.assertIn("serialize_payment", ctx)
        self.assertIn("PayState.PENDING.value", ctx)
        self.assertIn("pay.state.value", ctx)
        self.assertNotIn("orders.py:", ctx.split("REFERENCED BASE CODE", 1)[1])
        self.assertEqual(mock_base.call_args.args[:4], ("tok", "owner", "repo", base_sha))
        self.assertNotIn("pay.state.value", "\n".join(logs.output))

        prompt_text = _build_model_prompt(diff, ctx)
        self.assertLessEqual(len(prompt_text.encode()), MAX_MODEL_INPUT_BYTES)
        self.assertLess(prompt_text.index(PROMPT.strip()), prompt_text.index(ctx))
        self.assertTrue(prompt_text.endswith("PR DIFF:\n\n" + diff))

    def test_send_request_handles_llm_timeout_gracefully(self):
        timeout_result = ReviewResult(
            success=False,
            error="LLM request timed out",
            retryable=True,
            timed_out=True,
        )
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value=None
        ), patch(
            "reviewer._request_llm_review", return_value=timeout_result
        ), patch(
            "reviewer.create_pr_review", return_value={"html_url": "https://github.com/owner/repo/pull/1#review"}
        ) as mock_review, patch(
            "reviewer.send_review_email"
        ) as mock_email:
            result = sendRequest("token", "owner", "repo", 1, "sha", "owner@example.com")

        self.assertFalse(result.success)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.review_url, "https://github.com/owner/repo/pull/1#review")
        mock_review.assert_called_once()
        review_kwargs = mock_review.call_args.kwargs
        self.assertIn("heavy traffic", review_kwargs.get("body", ""))
        self.assertIn("may be delayed", review_kwargs.get("body", ""))
        mock_email.assert_not_called()

    def test_send_request_timeout_fallback_to_issue_comment(self):
        timeout_result = ReviewResult(
            success=False,
            error="LLM request timed out",
            retryable=True,
            timed_out=True,
        )
        with patch("reviewer.fetch_pr_diff", return_value=DIFF), patch(
            "reviewer._get_sot_context", return_value=None
        ), patch(
            "reviewer._request_llm_review", return_value=timeout_result
        ), patch(
            "reviewer.create_pr_review", return_value=None
        ) as mock_review, patch(
            "reviewer.post_pr_comment", return_value={"html_url": "https://github.com/owner/repo/issues/1#comment"}
        ) as mock_comment:
            result = sendRequest("token", "owner", "repo", 1, "sha")

        self.assertFalse(result.success)
        self.assertTrue(result.timed_out)
        mock_review.assert_called_once()
        mock_comment.assert_called_once()
        comment_args = mock_comment.call_args
        self.assertIn("heavy traffic", comment_args[0][4] if len(comment_args[0]) > 4 else comment_args[1].get("body", ""))
        self.assertEqual(result.review_url, "https://github.com/owner/repo/issues/1#comment")

    def test_request_llm_review_timeout_handling_and_duration(self):
        import httpx
        from reviewer import _request_llm_review, LLM_TIMEOUT

        # Verify 2 minutes (120 seconds) default timeout limit
        self.assertEqual(LLM_TIMEOUT, 120.0)

        with patch.dict(os.environ, {"URL": "https://llm.example.com", "AI_AGENT_KEY": "fake-key"}), patch(
            "reviewer.URL", "https://llm.example.com"
        ), patch("reviewer.API_KEY", "fake-key"), patch(
            "reviewer.httpx.post", side_effect=httpx.TimeoutException("Read timed out")
        ) as mock_post:
            res = _request_llm_review("diff content")
            self.assertFalse(res.success)
            self.assertTrue(res.timed_out)
            self.assertTrue(res.retryable)
            self.assertEqual(res.error, "LLM request timed out")
            self.assertEqual(mock_post.call_args.kwargs["timeout"], 120.0)
            self.assertEqual(mock_post.call_args.args[0], "https://llm.example.com")
            self.assertEqual(mock_post.call_args.kwargs["headers"]["x-goog-api-key"], "fake-key")


class GitHubReviewTests(unittest.TestCase):
    def test_posts_a_submitted_inline_review(self):

        class Response:
            status_code = 200
            text = ""

            @staticmethod
            def json():
                return {"html_url": "https://github.com/owner/repo/pull/1#pullrequestreview-1"}

        with patch("core.github_api.httpx.post", return_value=Response()) as post:
            result = create_pr_review(
                "token", "owner", "repo", 1, "sha", [{"path": "app.py", "line": 5, "side": "RIGHT", "body": "Fix it."}]
            )

        self.assertIsNotNone(result)
        self.assertEqual(post.call_args.kwargs["json"]["event"], "COMMENT")
        self.assertEqual(post.call_args.kwargs["json"]["comments"][0]["line"], 5)

    def test_posts_issue_comment_directly(self):
        from core.github_api import post_pr_comment

        class Response:
            status_code = 201
            text = ""

            @staticmethod
            def json():
                return {"html_url": "https://github.com/owner/repo/issues/1#issuecomment-1"}

        with patch("core.github_api.httpx.post", return_value=Response()) as post:
            result = post_pr_comment("token", "owner", "repo", 1, "Delay notice")

        self.assertIsNotNone(result)
        self.assertEqual(post.call_args.kwargs["json"]["body"], "Delay notice")
        self.assertIn("/issues/1/comments", post.call_args.args[0])



class EmailTests(unittest.TestCase):
    def test_repository_mapping_has_precedence(self):
        with patch.dict(
            os.environ,
            {"NOTIFICATION_EMAILS_JSON": '{"owner/repo":"repo@example.com","7":"installation@example.com"}'},
            clear=True,
        ):
            self.assertEqual(resolve_notification_email(7, "owner/repo"), "repo@example.com")

    def test_delivers_email_through_smtp(self):
        with patch.dict(
            os.environ,
            {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "reviews@example.com"},
            clear=True,
        ), patch("core.emailer.smtplib.SMTP") as smtp:
            self.assertTrue(
                send_review_email(
                    "owner@example.com", "owner/repo", 1,
                    [{"path": "app.py", "line": 5, "body": "Fix it."}],
                    "https://github.com/owner/repo/pull/1",
                )
            )
        smtp.return_value.__enter__.return_value.send_message.assert_called_once()


class PushWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def post_push(self, ref):
        import httpx
        from main import app

        payload = {
            "ref": ref,
            "after": "abc456def",
            "repository": {"id": 42, "full_name": "owner/repo", "default_branch": "main"},
            "installation": {"id": 123},
        }
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.digest(b"secret", body, "sha256").hex()
        headers = {"X-GitHub-Event": "push", "X-Hub-Signature-256": signature, "Content-Type": "application/json"}
        with patch.dict(os.environ, {"GITHUB_WEBHOOK_SECRET": "secret"}, clear=True):
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await client.post("/webhook", content=body, headers=headers)

    async def test_push_to_default_branch_enqueues_indexing(self):
        with patch("reviewer.process_push_indexing") as mock_index:
            response = await self.post_push("refs/heads/main")
        self.assertEqual(response.status_code, 202)
        mock_index.assert_called_once_with(123, "owner", "repo", "abc456def", "main", 42)

    async def test_push_to_feature_branch_is_ignored(self):
        with patch("reviewer.process_push_indexing") as mock_index:
            response = await self.post_push("refs/heads/feature-x")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"status": "ignored"})
        mock_index.assert_not_called()


if __name__ == "__main__":
    unittest.main()
