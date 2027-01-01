import contextlib
import unittest
from unittest.mock import patch
import httpx
from core import github_api


class GitHubApiTests(unittest.TestCase):
    def test_base_sha_requires_matching_open_head(self):
        response = httpx.Response(200, json={"state": "open", "head": {"sha": "head"}, "base": {"sha": "base"}}, request=httpx.Request("GET", "https://example.test"))
        with patch.object(httpx, "get", return_value=response):
            self.assertEqual(github_api.get_pr_base_sha("t", "o", "r", 1, "head"), "base")
            self.assertIsNone(github_api.get_pr_base_sha("t", "o", "r", 1, "other"))

    def test_base_sha_rejects_malformed_state_and_head(self):
        request = httpx.Request("GET", "https://example.test")
        for data in ({}, {"state": "unknown", "head": {"sha": "head"}},
                     {"state": "closed", "head": {}}, {"state": "open", "head": []},
                     {"state": "open", "head": {"sha": " "}}, []):
            with self.subTest(data=data), patch.object(httpx, "get", return_value=httpx.Response(200, json=data, request=request)):
                with self.assertRaises(ValueError):
                    github_api.get_pr_base_sha("t", "o", "r", 1, "head")
        for data in ({"state": "closed", "head": {"sha": "head"}},
                     {"state": "open", "head": {"sha": "new"}}):
            with self.subTest(data=data), patch.object(httpx, "get", return_value=httpx.Response(200, json=data, request=request)):
                self.assertIsNone(github_api.get_pr_base_sha("t", "o", "r", 1, "head"))

    def test_diff_stream_limit(self):
        @contextlib.contextmanager
        def stream(*args, **kwargs):
            with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"abcdef"))) as client:
                with client.stream("GET", "https://example.test") as response:
                    yield response
        with patch.object(httpx, "stream", stream):
            with patch.object(github_api, "MAX_DIFF_BYTES", 6):
                self.assertEqual(github_api.fetch_pr_diff("t", "o", "r", 1), "abcdef")
            with patch.object(github_api, "MAX_DIFF_BYTES", 5), self.assertRaises(github_api.DiffLimitExceeded):
                github_api.fetch_pr_diff("t", "o", "r", 1)

    def test_fetch_base_sources_pins_base_sha_filters_safe_py_caps_files_and_logs_nothing(self):
        base_sha = "b" * 40
        requests = []

        def respond(request):
            requests.append(request)
            if request.url.path.endswith("/two.py"):
                return httpx.Response(404, request=request)
            if request.url.path.endswith("/bad_utf8.py"):
                return httpx.Response(200, content=b"\xff\xfe", request=request)
            return httpx.Response(200, text=f"# {request.url.path}\nSECRET_SNIPPET\n", request=request)

        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch("core.github_api.httpx.Client", return_value=client), self.assertNoLogs("core.github_api", level="DEBUG"):
            result = github_api.fetch_base_sources(
                "tok", "owner", "repo", base_sha,
                ["../escape.py", "/abs.py", "bad\\slash.py", "notes.md",
                 "pkg/one.py", "pkg/one.py", "pkg/two.py", "pkg/three.py", "pkg/four.py"],
                max_files=3,
            )

        self.assertEqual(result, {"pkg/one.py": "# /repos/owner/repo/contents/pkg/one.py\nSECRET_SNIPPET\n",
                                  "pkg/three.py": "# /repos/owner/repo/contents/pkg/three.py\nSECRET_SNIPPET\n"})
        self.assertEqual([r.url.path for r in requests], [
            "/repos/owner/repo/contents/pkg/one.py",
            "/repos/owner/repo/contents/pkg/two.py",
            "/repos/owner/repo/contents/pkg/three.py",
        ])
        self.assertTrue(all(r.url.params["ref"] == base_sha for r in requests))

    def test_fetch_base_sources_rejects_bad_sha_and_respects_short_deadline(self):
        self.assertEqual(github_api.fetch_base_sources("tok", "o", "r", "not-a-sha", ["a.py"]), {})
        with patch("core.github_api.httpx.Client") as client:
            client.return_value.__enter__.return_value.stream.side_effect = httpx.ReadTimeout("timed out")
            self.assertEqual(github_api.fetch_base_sources("tok", "o", "r", "a" * 40, ["a.py"], deadline_seconds=0.1), {})
