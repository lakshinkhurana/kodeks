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
