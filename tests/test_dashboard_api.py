import hashlib
import os
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import mongomock
from bson import ObjectId
from cryptography.fernet import Fernet

from core.dashboard_auth import LOCAL_ORIGIN, SESSION
from main import app

ORIGIN = "https://kodeks.test"
SUGGESTIONS = "/api/repos/org/project/suggestions"


class DashboardAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = mongomock.MongoClient().kodeks
        self.error = None
        self.page_errors = {}
        self.visible = True
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(patch.dict(os.environ, {"KODEKS_PUBLIC_URL": ORIGIN}))
        for module in ("dashboard_auth", "dashboard_api"):
            mocks.enter_context(patch(f"core.{module}.get_dashboard_db", return_value=self.db))
        client = httpx.Client
        mocks.enter_context(patch("core.dashboard_api.httpx.Client",
                                  side_effect=lambda **kw: client(transport=httpx.MockTransport(self.github), **kw)))
        raw_key = Fernet.generate_key()
        session_key = raw_key.decode("ascii").rstrip("=")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN,
                                        cookies={SESSION: session_key})
        self.addAsyncCleanup(self.client.aclose)
        now = datetime.now(timezone.utc)
        self.db.dashboard_sessions.insert_one({
            "_id": hashlib.sha256(session_key.encode("ascii")).hexdigest(),
            "encrypted_token": Fernet(raw_key).encrypt(b"test-user-token"),
            "login": "user", "user_id": 9, "expires_at": now + timedelta(hours=1),
        })
        self.db.repos.insert_one({"_id": 3, "full_name": "Org/Project", "last_review_at": now})
        rows = [(3, "open", "high"), (3, "open", "high"), (3, "open", "low"),
                (3, "dismissed", "high"), (4, "open", "high")]
        self.ids = []
        for number, (repo, status, severity) in enumerate(rows, 1):
            result = self.db.suggestions.insert_one({
                "repo_id": repo, "pr_number": number, "file_path": "api.py", "line_start": 2, "line_end": 2,
                "status": status, "severity": severity, "title": "Fix", "explanation": "Check input",
                "suggested_patch": "-old\n+new", "created_at": now - timedelta(minutes=number),
                "comment_url": f"https://github.com/Org/Project/pull/{number}#discussion_r123",
            })
            self.ids.append(str(result.inserted_id))

    def github(self, request):
        self.assertEqual(request.headers["Authorization"], "Bearer test-user-token")
        self.assertEqual(request.url.host, "api.github.com")
        if self.error:
            return self.error
        path = request.url.path
        page = int(request.url.params["page"])
        self.assertEqual(request.url.params["per_page"], "100")
        if (path, page) in self.page_errors:
            return self.page_errors[path, page]
        if path == "/user/installations":
            key, items = "installations", [{"id": 10}, {"id": 20}]
        elif path == "/user/installations/10/repositories":
            key, items = "repositories", [{"id": 1, "full_name": "user/demo"}]
        else:
            self.assertEqual(path, "/user/installations/20/repositories")
            key, items = "repositories", [{"id": 2, "full_name": "Org/Docs"}]
            if self.visible:
                items.append({"id": 3, "full_name": "Org/Project"})
        link = f'<https://api.github.com{path}?per_page=100&page=2>; rel="next"'
        return httpx.Response(200, json={key: items[page-1:page], "total_count": len(items)},
                              headers={"Link": link} if page < len(items) else {})

    def assert_no_token_exposure(self, response):
        for name, value in response.headers.items():
            self.assertNotIn("test-user-token", name)
            self.assertNotIn("test-user-token", value)
        self.assertNotIn("test-user-token", response.text)

    async def update(self, suggestion_id, status="applied", origin=ORIGIN):
        return await self.client.patch(f"/api/suggestions/{suggestion_id}", json={"status": status},
                                       headers={"Origin": origin})

    async def test_repos_follow_both_pagination_levels_and_scope_counts(self):
        response = await self.client.get("/api/repos")
        self.assertEqual(response.status_code, 200)
        repos = {r["full_name"]: r for r in response.json()["repos"]}
        self.assertEqual(set(repos), {"user/demo", "Org/Docs", "Org/Project"})
        self.assertEqual(repos["user/demo"]["installation_id"], 10)
        self.assertEqual(repos["Org/Project"]["installation_id"], 20)
        self.assertEqual(repos["Org/Project"]["open_count"], 3)
        self.assertTrue(repos["Org/Project"]["last_review_at"])
        self.assertEqual(repos["Org/Docs"]["open_count"], 0)
        self.assertIsNone(repos["Org/Docs"]["last_review_at"])
        self.assert_no_token_exposure(response)

    async def test_session_returns_only_login_without_github_lookup(self):
        self.error = httpx.Response(503)
        response = await self.client.get("/api/session")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"login": "user"})
        self.assertIn("no-store", response.headers["cache-control"])
        self.assert_no_token_exposure(response)

    async def test_removed_installation_discards_partial_pages_and_preserves_other_repos(self):
        self.page_errors["/user/installations/20/repositories", 2] = httpx.Response(404)
        response = await self.client.get("/api/repos")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([repo["id"] for repo in response.json()["repos"]], [1])
        self.assertEqual((await self.client.get("/api/repos/user/demo/suggestions")).status_code, 200)
        self.assertEqual((await self.client.get("/api/repos/Org/Docs/suggestions")).status_code, 404)
        self.assertEqual((await self.update(self.ids[0])).status_code, 404)
        self.page_errors = {("/user/installations/10/repositories", 1): httpx.Response(404)}
        self.assertEqual((await self.client.get(SUGGESTIONS)).status_code, 200)
        self.assertEqual((await self.update(self.ids[0])).status_code, 200)

    async def test_repository_page_errors_preserve_rate_limit_and_session_handling(self):
        key = ("/user/installations/20/repositories", 2)
        self.page_errors[key] = httpx.Response(429, headers={"Retry-After": "18"})
        response = await self.client.get("/api/repos")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "18")
        self.assert_no_token_exposure(response)
        self.page_errors[key] = httpx.Response(401)
        unauth = await self.client.get("/api/repos")
        self.assertEqual(unauth.status_code, 401)
        self.assert_no_token_exposure(unauth)
        self.assertIsNone(self.db.dashboard_sessions.find_one())

    async def test_suggestions_filter_and_paginate_case_insensitively_matched_repo(self):
        found = []
        for page in (1, 2):
            params = {"page": page, "per_page": 1, "status": "open", "severity": "high"}
            response = await self.client.get(SUGGESTIONS, params=params)
            self.assertEqual(response.status_code, 200)
            self.assert_no_token_exposure(response)
            data = response.json()
            self.assertEqual((data["page"], data["per_page"], data["total"]), (page, 1, 2))
            self.assertEqual(len(data["items"]), 1)
            item = data["items"][0]
            self.assertEqual(item["suggested_patch"], "-old\n+new")
            found.append(item["id"])
        self.assertCountEqual(found, self.ids[:2])

    async def suggestion_page(self, cursor=None, **params):
        if cursor is not None:
            params["cursor"] = cursor
        response = await self.client.get(SUGGESTIONS, params=params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def test_dismissal_does_not_skip_the_next_open_suggestion(self):
        params = {"per_page": 2, "status": "open"}
        first = await self.suggestion_page(**params)
        self.assertEqual([row["id"] for row in first["items"]], self.ids[:2])
        self.assertIsNone(first["previous_cursor"])
        self.assertEqual((await self.update(self.ids[1], "dismissed")).status_code, 200)
        second = await self.suggestion_page(first["next_cursor"], **params)
        self.assertEqual([row["id"] for row in second["items"]], [self.ids[2]])
        self.assertEqual(second["total"], 2)
        self.assertIsNone(second["next_cursor"])
        previous = await self.suggestion_page(second["previous_cursor"], **params)
        self.assertEqual([row["id"] for row in previous["items"]], [self.ids[0]])
        self.assertEqual((await self.update(self.ids[2], "dismissed")).status_code, 200)
        empty = await self.suggestion_page(first["next_cursor"], **params)
        self.assertEqual((empty["items"], empty["total"]), ([], 1))

    async def test_insertions_and_equal_timestamps_preserve_order_in_both_directions(self):
        stamp = datetime.now(timezone.utc)
        self.db.suggestions.update_many({}, {"$set": {"created_at": stamp}})
        first = await self.suggestion_page(per_page=2)
        self.assertEqual([row["id"] for row in first["items"]], self.ids[3:1:-1])
        new = self.db.suggestions.insert_one({"repo_id": 3, "created_at": stamp})
        second = await self.suggestion_page(first["next_cursor"], per_page=2)
        self.assertEqual([row["id"] for row in second["items"]], self.ids[1::-1])
        self.assertIsNone(second["next_cursor"])
        previous = await self.suggestion_page(second["previous_cursor"], per_page=2)
        self.assertEqual(previous["items"], first["items"])
        newest = await self.suggestion_page(previous["previous_cursor"], per_page=2)
        self.assertEqual([row["id"] for row in newest["items"]], [str(new.inserted_id)])
        self.assertIsNone(newest["previous_cursor"])
        self.assertEqual(newest["total"], 5)

    async def test_cursors_reject_invalid_or_unrelated_anchors(self):
        for cursor in ("", "next:bad", "unknown:" + self.ids[0], "next:" + str(ObjectId()),
                       "previous:" + self.ids[-1]):
            with self.subTest(cursor=cursor):
                response = await self.client.get(SUGGESTIONS, params={"cursor": cursor})
                self.assertEqual(response.status_code, 422)

    async def test_revocation_blocks_reads_and_updates(self):
        self.assertEqual((await self.client.get(SUGGESTIONS)).status_code, 200)
        self.visible = False
        for path in (SUGGESTIONS, "/api/repos/unknown/project/suggestions"):
            self.assertEqual((await self.client.get(path)).status_code, 404)
        for key in (self.ids[0], self.ids[-1], str(ObjectId())):
            self.assertEqual((await self.update(key)).status_code, 404)
        self.assertEqual(self.db.suggestions.count_documents({"status": "applied"}), 0)

    async def test_updates_require_same_origin_and_valid_status(self):
        key = self.ids[0]
        self.assertEqual((await self.update(key, origin="https://other.test")).status_code, 403)
        self.assertEqual((await self.update(key, status="unknown")).status_code, 422)
        for status in ("applied", "dismissed", "open"):
            response = await self.update(key, status)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"id": key, "status": status})
            self.assert_no_token_exposure(response)
            self.assertEqual(self.db.suggestions.find_one({"_id": ObjectId(key)})["status"], status)

    async def test_anonymous_requests_require_sign_in(self):
        self.client.cookies.clear()
        for path in ("/api/session", "/api/repos", SUGGESTIONS, "/api/repos/org/project/graph", "/dashboard-assets/graph.js"):
            self.assertEqual((await self.client.get(path)).status_code, 401)
        self.assertEqual((await self.update(self.ids[0])).status_code, 401)

    async def test_graph_rechecks_access_before_reading_symbols(self):
        path = "/api/repos/org/project/graph"
        with patch("core.dashboard_graph.get_db", return_value=self.db) as lookup:
            self.visible = False
            self.assertEqual((await self.client.get(path)).status_code, 404)
            lookup.assert_not_called()
            self.visible = True
            self.db.repositories.insert_one({"_id": "Org/Project", "commit_sha": "abc", "repo_id": 3})
            result = await self.client.get(path)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["commit_sha"], "abc")
            self.assertIn("no-store", result.headers["cache-control"])
            self.assert_no_token_exposure(result)

    async def test_dashboard_pages_are_private(self):
        paths = ["/dashboard", "/dashboard/org/project"]
        for path in paths:
            page = await self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn("no-store", page.headers["cache-control"])
            self.assert_no_token_exposure(page)
        self.client.cookies.clear()
        for path in paths:
            redirect = await self.client.get(path)
            self.assertEqual(redirect.status_code, 303)
            self.assertEqual(redirect.headers["location"], "/login")
        self.assertEqual((await self.client.get("/dashboard-assets/dashboard.js")).status_code, 401)
        self.assertEqual((await self.client.get("/login")).status_code, 200)

    async def test_root_redirects_to_kodeks_website_or_local_landing(self):
        self.client.cookies.clear()
        response = await self.client.get(
            "/",
            params={"next": "https://evil.test"},
            headers={"Host": "evil.test", "Origin": "https://evil.test", "X-Forwarded-Host": "evil.test"},
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "https://lakshinkhurana.github.io/kodeks/")
        self.assertEqual(response.headers["cache-control"], "no-store")
        with patch.dict(os.environ, {"KODEKS_LOCAL_AUTH": "1", "KODEKS_PUBLIC_URL": LOCAL_ORIGIN}):
            os.environ.pop("RENDER", None)
            os.environ.pop("RENDER_SERVICE_ID", None)
            local = await self.client.get("/")
        self.assertEqual(local.status_code, 303)
        self.assertEqual(local.headers["location"], LOCAL_ORIGIN + "/")
        self.assertEqual(local.headers["cache-control"], "no-store")

    async def test_rate_limit_preserves_session_and_expired_token_invalidates_it(self):
        self.error = httpx.Response(403, headers={"Retry-After": "24"})
        response = await self.client.get(SUGGESTIONS)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "24")
        self.assert_no_token_exposure(response)
        self.assertIsNotNone(self.db.dashboard_sessions.find_one())
        self.error = httpx.Response(401)
        unauth = await self.client.get("/api/repos")
        self.assertEqual(unauth.status_code, 401)
        self.assert_no_token_exposure(unauth)
        self.assertIsNone(self.db.dashboard_sessions.find_one())

    async def test_legacy_or_invalid_session_payloads_yield_signed_out(self):
        now = datetime.now(timezone.utc)
        valid_key = Fernet.generate_key().decode("ascii").rstrip("=")
        other_key = Fernet.generate_key()
        cases = (
            ("legacy-session", {"access_token": "test-user-token"}),
            (valid_key, {"access_token": "test-user-token"}),
            (valid_key, {"access_token": "test-user-token", "encrypted_token": b"invalid"}),
            (valid_key, {"encrypted_token": Fernet(other_key).encrypt(b"test-user-token")}),
            (valid_key, {"encrypted_token": "not-bytes"}),
            (valid_key, {"encrypted_token": None}),
            (valid_key, {}),
        )
        with patch.object(self, "github", wraps=self.github) as github_calls:
            for index, (cookie, payload) in enumerate(cases):
                doc = {
                    "_id": hashlib.sha256(cookie.encode("ascii")).hexdigest(),
                    "login": "user", "user_id": 9, "expires_at": now + timedelta(hours=1),
                    **payload,
                }
                for path, status in (("/api/repos", 401), ("/api/session", 401), ("/dashboard", 303)):
                    with self.subTest(index=index, path=path):
                        self.db.dashboard_sessions.delete_many({})
                        self.db.dashboard_sessions.insert_one(dict(doc))
                        self.client.cookies.clear()
                        self.client.cookies.set(SESSION, cookie)
                        response = await self.client.get(path)
                        self.assertEqual(response.status_code, status)
                        if status == 303:
                            self.assertEqual(response.headers["location"], "/login")
                        self.assert_no_token_exposure(response)
            github_calls.assert_not_called()
