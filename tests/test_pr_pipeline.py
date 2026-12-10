import asyncio
import os
import unittest
from unittest.mock import patch

from core.diff_parser import changed_files_for_context, changed_lines_by_file, validate_review_comments
from core.emailer import resolve_notification_email, send_review_email
from core.github_api import create_pr_review
from reviewer import ReviewResult, _parse_review_comments, sendRequest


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
    async def test_push_to_default_branch_enqueues_indexing(self):
        import httpx
        from main import app
        import json

        payload = {
            "ref": "refs/heads/main",
            "after": "abc456def",
            "repository": {"full_name": "owner/repo", "default_branch": "main"},
            "installation": {"id": 123},
        }
        with patch("reviewer.process_push_indexing") as mock_index:
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(
                    "/webhook",
                    headers={"X-GitHub-Event": "push", "Content-Type": "application/json"},
                    content=json.dumps(payload),
                )
                self.assertEqual(response.status_code, 202)
        mock_index.assert_called_once_with(123, "owner", "repo", "abc456def", "main")

    async def test_push_to_feature_branch_is_ignored(self):
        import httpx
        from main import app
        import json

        payload = {
            "ref": "refs/heads/feature-x",
            "after": "abc456def",
            "repository": {"full_name": "owner/repo", "default_branch": "main"},
            "installation": {"id": 123},
        }
        with patch("reviewer.process_push_indexing") as mock_index:
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(
                    "/webhook",
                    headers={"X-GitHub-Event": "push", "Content-Type": "application/json"},
                    content=json.dumps(payload),
                )
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json(), {"status": "ignored"})
                mock_index.assert_not_called()


if __name__ == "__main__":
    unittest.main()
