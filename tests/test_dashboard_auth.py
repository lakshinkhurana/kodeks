import base64
import hashlib
import os
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import mongomock
from fastapi import FastAPI

from core import dashboard_auth as auth

ORIGIN = "https://kodeks.test"


class DashboardAuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = mongomock.MongoClient().kodeks
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(patch.dict(os.environ, {
            "KODEKS_PUBLIC_URL": ORIGIN,
            "GITHUB_CLIENT_ID": "client",
            "GITHUB_CLIENT_SECRET": "client-secret",
        }))
        mocks.enter_context(patch.object(auth, "get_dashboard_db", return_value=self.db))
        self.exchange = mocks.enter_context(patch.object(httpx, "post", return_value=httpx.Response(
            200, request=httpx.Request("POST", ORIGIN), json={"access_token": "private-token", "expires_in": 90}
        )))
        self.user = mocks.enter_context(patch.object(httpx, "get", return_value=httpx.Response(
            200, request=httpx.Request("GET", ORIGIN), json={"id": 12, "login": "test-user"}
        )))
        app = FastAPI()
        app.include_router(auth.router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    async def begin(self):
        response = await self.client.get("/login/github")
        location = urlsplit(response.headers["location"])
        self.assertEqual(location.hostname, "github.com")
        query = parse_qs(location.query)
        self.assertEqual(query["redirect_uri"], [ORIGIN + "/auth/callback"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertNotIn("client-secret", location.query)
        self.challenge = query["code_challenge"][0]
        return {"state": query["state"][0], "code": "test-code"}

    async def test_session_is_opaque_expires_and_requires_same_origin_logout(self):
        params = await self.begin()
        response = await self.client.get("/auth/callback", params=params)
        self.assertEqual(response.headers["location"], "/dashboard")
        self.assertNotIn("private-token", str(response.headers) + response.text)
        for expected in ("HttpOnly", "Secure", "SameSite=lax", "Max-Age=90"):
            self.assertIn(expected, response.headers["set-cookie"])
        verifier = self.exchange.call_args.kwargs["data"]["code_verifier"]
        digest = hashlib.sha256(verifier.encode()).digest()
        self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="), self.challenge)
        self.assertEqual(self.user.call_args.kwargs["headers"]["Authorization"], "Bearer private-token")
        session = self.db.dashboard_sessions.find_one()
        self.assertEqual(session["login"], "test-user")
        key = self.client.cookies[auth.SESSION]
        self.assertEqual(session["_id"], hashlib.sha256(key.encode()).hexdigest())
        self.assertEqual((await self.client.get("/login")).headers["location"], "/dashboard")
        for headers in ({}, {"Origin": "https://other.test"}):
            self.assertEqual((await self.client.post("/logout", headers=headers)).status_code, 403)
        self.assertIsNotNone(self.db.dashboard_sessions.find_one())
        expired = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.db.dashboard_sessions.update_one({}, {"$set": {"expires_at": expired}})
        self.assertEqual((await self.client.get("/login")).status_code, 200)
        response = await self.client.post("/logout", headers={"Origin": ORIGIN})
        self.assertEqual(response.headers["location"], "/login")
        self.assertNotIn(auth.SESSION, self.client.cookies)
        self.assertIsNone(self.db.dashboard_sessions.find_one())

    async def test_one_time_state_is_bound_to_the_browser(self):
        params = await self.begin()
        browser = self.client.cookies[auth.LOGIN]
        self.client.cookies.clear()
        self.client.cookies.set(auth.LOGIN, "other")
        self.assertEqual((await self.client.get("/auth/callback", params=params)).status_code, 400)
        self.exchange.assert_not_called()
        self.client.cookies.clear()
        self.client.cookies.set(auth.LOGIN, browser)
        self.assertEqual((await self.client.get("/auth/callback", params=params)).status_code, 303)
        self.assertEqual((await self.client.get("/auth/callback", params=params)).status_code, 400)
        self.exchange.assert_called_once()

    async def test_oauth_failure_never_exposes_github_response(self):
        self.exchange.return_value = httpx.Response(200, request=httpx.Request("POST", ORIGIN),
                                                    json={"error": "private-github-error"})
        response = await self.client.get("/auth/callback", params=await self.begin())
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("private-github-error", response.text)
        self.user.assert_not_called()
        self.assertIsNone(self.db.dashboard_sessions.find_one())

    async def test_github_limits_return_retry_after(self):
        self.user.return_value = httpx.Response(403, headers={"Retry-After": "42"})
        response = await self.client.get("/auth/callback", params=await self.begin())
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "42")
        self.assertIsNone(self.db.dashboard_sessions.find_one())
        self.assertIsNone(auth.github_rate_limit(httpx.Response(403, text="Access denied")))
