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
from cryptography.fernet import Fernet
from fastapi import FastAPI

from core import dashboard_auth as auth

ORIGIN = "https://kodeks.test"
LOCAL_ORIGIN = "http://localhost:3000"


class DashboardAuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = mongomock.MongoClient().kodeks
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(patch.dict(os.environ, {
            "KODEKS_PUBLIC_URL": ORIGIN,
            "KODEKS_LOCAL_AUTH": "0",
            "GITHUB_CLIENT_ID": "client",
            "GITHUB_CLIENT_SECRET": "client-secret",
        }))
        os.environ.pop("RENDER", None)
        os.environ.pop("RENDER_SERVICE_ID", None)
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
        self.assertEqual(response.status_code, 307)
        location = urlsplit(response.headers["location"])
        self.assertEqual(location.hostname, "github.com")
        self.assertEqual(location.path, "/login/oauth/authorize")
        query = parse_qs(location.query)
        self.assertEqual(query["redirect_uri"], [ORIGIN + "/auth/callback"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["prompt"], ["select_account"])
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
        session_cookie = next(
            (v for v in response.headers.get_list("set-cookie") if v.startswith(auth.SESSION + "=")),
            "",
        )
        self.assertEqual(len(key), 43)
        self.assertNotIn('"', key)
        self.assertTrue(session_cookie.startswith(f"{auth.SESSION}={key};"))
        self.assertNotIn('"', session_cookie)
        self.assertEqual(session["_id"], hashlib.sha256(key.encode()).hexdigest())
        self.assertNotIn("access_token", session)
        self.assertIsInstance(session["encrypted_token"], bytes)
        self.assertNotIn("private-token", repr(session))
        self.assertNotIn(key, repr(session))
        self.assertNotIn(b"private-token", bytes(session["encrypted_token"]))
        self.assertNotIn(key.encode("ascii"), bytes(session["encrypted_token"]))
        self.assertEqual(
            Fernet((key + "=").encode("ascii")).decrypt(bytes(session["encrypted_token"])).decode("utf-8"),
            "private-token",
        )
        self.assertEqual((await self.client.get("/login")).headers["location"], "/dashboard")
        response = await self.client.get("/login/github")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/dashboard")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.client.cookies[auth.SESSION], key)
        self.assertEqual(self.db.dashboard_states.count_documents({}), 0)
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
        reauth = await self.begin()
        self.assertNotEqual(reauth["state"], params["state"])
        self.assertEqual((await self.client.get("/auth/callback", params=reauth)).status_code, 303)
        self.assertEqual((await self.client.get("/login")).headers["location"], "/dashboard")
        self.assertIn(auth.SESSION, self.client.cookies)
        self.assertIsNotNone(self.db.dashboard_sessions.find_one())
        response = await self.client.post("/logout", headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")
        self.assertNotIn(auth.SESSION, self.client.cookies)
        self.assertIsNone(self.db.dashboard_sessions.find_one())
        self.assertNotEqual((await self.begin())["state"], reauth["state"])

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

    async def test_http_origin_requires_exact_local_opt_in(self):
        for origin, opt_in in (
            (LOCAL_ORIGIN, "0"),
            (LOCAL_ORIGIN, "true"),
            ("http://localhost", "1"),
            ("http://localhost:3001", "1"),
            ("http://127.0.0.1:3000", "1"),
            ("http://localhost.example:3000", "1"),
            ("http://localhost:3000@other.test", "1"),
            (LOCAL_ORIGIN + "/", "1"),
            ("http://kodeks.test", "1"),
        ):
            with self.subTest(origin=origin, opt_in=opt_in), patch.dict(os.environ, {
                "KODEKS_PUBLIC_URL": origin, "KODEKS_LOCAL_AUTH": opt_in,
            }):
                response = await self.client.get("/login/github")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.db.dashboard_states.count_documents({}), 0)

    async def test_render_disables_local_opt_in(self):
        with patch.dict(os.environ, {"KODEKS_PUBLIC_URL": LOCAL_ORIGIN, "KODEKS_LOCAL_AUTH": "1"}):
            for marker in ("RENDER", "RENDER_SERVICE_ID"):
                with self.subTest(marker=marker), patch.dict(os.environ, {marker: "true"}):
                    response = await self.client.get("/login/github")
                    self.assertEqual(response.status_code, 503)
                    self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.db.dashboard_states.count_documents({}), 0)

    async def test_local_oauth_uses_exact_callback_and_secure_host_cookies(self):
        callback_url = LOCAL_ORIGIN + "/auth/callback"
        with patch.dict(os.environ, {"KODEKS_PUBLIC_URL": LOCAL_ORIGIN, "KODEKS_LOCAL_AUTH": "1"}):
            begin = await self.client.get(LOCAL_ORIGIN + "/login/github")
            self.assertEqual(begin.status_code, 307)
            query = parse_qs(urlsplit(begin.headers["location"]).query)
            self.assertEqual(query["redirect_uri"], [callback_url])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertEqual(query["prompt"], ["select_account"])
            # httpx does not implement the browser Secure-cookie exception for localhost.
            response = await self.client.get(
                callback_url, params={"state": query["state"][0], "code": "test-code"},
                headers={"Cookie": f"{auth.LOGIN}={begin.cookies[auth.LOGIN]}"},
            )
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers["location"], "/dashboard")
            self.assertEqual(self.exchange.call_args.kwargs["data"]["redirect_uri"], callback_url)
            self.assertEqual((await self.client.post("/logout", headers={"Origin": ORIGIN})).status_code, 403)
            self.assertEqual((await self.client.post("/logout", headers={"Origin": LOCAL_ORIGIN})).status_code, 303)

        for headers, name in ((begin.headers, auth.LOGIN), (response.headers, auth.SESSION)):
            cookie = next(value for value in headers.get_list("set-cookie") if value.startswith(name + "="))
            for attribute in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
                self.assertIn(attribute, cookie)
            self.assertNotIn("Domain=", cookie)

    async def test_missing_oauth_setup_returns_html_and_limits_local_instructions(self):
        for environment, local in (
            ({}, False),
            ({"KODEKS_PUBLIC_URL": LOCAL_ORIGIN}, False),
            ({"KODEKS_PUBLIC_URL": LOCAL_ORIGIN, "KODEKS_LOCAL_AUTH": "1"}, True),
            ({"KODEKS_PUBLIC_URL": LOCAL_ORIGIN, "KODEKS_LOCAL_AUTH": "1", "RENDER": "true"}, False),
        ):
            with self.subTest(environment=environment), patch.dict(os.environ, environment):
                for missing in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET"):
                    with self.subTest(missing=missing), patch.dict(os.environ, {missing: ""}):
                        response = await self.client.get("/login/github")
                        self.assertEqual(response.status_code, 503)
                        self.assertIn("text/html", response.headers["content-type"])
                        self.assertEqual(response.headers["cache-control"], "no-store")
                        self.assertIn('href="/login"', response.text)
                        for detail in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", LOCAL_ORIGIN + "/auth/callback"):
                            self.assertEqual(detail in response.text, local)
        self.assertEqual(self.db.dashboard_states.count_documents({}), 0)

    async def _run_failed_callback(self, status, *, env=None, leaks=(), user_called=False):
        params = await self.begin()
        exchange_calls, user_calls = self.exchange.call_count, self.user.call_count
        with patch.dict(os.environ, env or {}), self.assertLogs(auth.__name__, level="WARNING") as logs:
            response = await self.client.get("/auth/callback", params=params)
        self.assertEqual(response.status_code, status)
        self.assertEqual((await self.client.get("/auth/callback", params=params)).status_code, 400)
        self.assertEqual(self.exchange.call_count, exchange_calls + 1)
        self.assertEqual(self.user.call_count, user_calls + int(user_called))
        self.assertEqual(self.db.dashboard_states.count_documents({}), 0)
        self.assertIsNone(self.db.dashboard_sessions.find_one())
        self.assertNotIn(auth.SESSION, self.client.cookies)
        log_output = "\n".join(logs.output)
        for secret in (params["state"], params["code"], *leaks):
            self.assertNotIn(secret, response.text)
            self.assertNotIn(secret, log_output)
        return response

    async def test_oauth_errors_protect_secrets_and_limit_local_hints(self):
        local_env = {"KODEKS_PUBLIC_URL": LOCAL_ORIGIN, "KODEKS_LOCAL_AUTH": "1"}
        callback_url = LOCAL_ORIGIN + "/auth/callback"
        cases = {
            "incorrect_client_credentials": ("OAuth credentials", ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET")),
            "bad_verification_code": ("authorization is invalid or expired", ()),
            "redirect_uri_mismatch": ("OAuth callback URL", (callback_url,)),
            "unknown-provider-error": (None, ()),
        }
        post, local_bodies = httpx.Request("POST", ORIGIN), set()
        for error, (hint, details) in cases.items():
            detail = f"provider-detail-{error}"
            self.exchange.return_value = httpx.Response(200, request=post, json={"error": error, "error_description": detail})
            leaks = (detail,) if hint else (detail, error)
            for local in (False, True):
                with self.subTest(error=error, local=local):
                    response = await self._run_failed_callback(400, env=local_env if local else None, leaks=leaks)
                    self.assertNotIn(error, response.text)
                    expected = details if local else ()
                    for cfg in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", callback_url):
                        self.assertEqual(cfg in response.text, cfg in expected)
                    if callback_url not in expected:
                        self.assertNotIn(LOCAL_ORIGIN, response.text)
                        self.assertNotIn("/auth/callback", response.text)
                    if local and hint:
                        local_bodies.add(response.text)
                        self.assertIn(hint, response.text)
                    elif details:
                        self.assertNotIn(hint, response.text)
        self.assertEqual(len(local_bodies), 3)

    async def test_profile_and_transport_failures(self):
        self.exchange.side_effect = httpx.ConnectError("exchange-connect-failed")
        with self.subTest(case="exchange_transport"):
            await self._run_failed_callback(502, leaks=("exchange-connect-failed",))
        self.exchange.side_effect = None
        req = httpx.Request("GET", ORIGIN)
        for case, outcome, leak in (
            ("user_transport", httpx.ReadTimeout("user-read-timeout"), "user-read-timeout"),
            ("http_500", httpx.Response(500, request=req, text="profile-upstream-error"), "profile-upstream-error"),
            ("bad_json", httpx.Response(200, request=req, text="profile-not-json"), "profile-not-json"),
            ("missing_id", httpx.Response(200, request=req, json={"login": "partial-login"}), "partial-login"),
        ):
            with self.subTest(case=case):
                self.user.side_effect = outcome if isinstance(outcome, Exception) else None
                self.user.return_value = outcome
                await self._run_failed_callback(502, leaks=("private-token", leak), user_called=True)

    async def test_auth_pages_set_privacy_and_framing_headers(self):
        for path, params, status in (
            ("/login", None, 200),
            ("/auth/callback", {"code": "test-code", "state": "test-state"}, 400),
        ):
            with self.subTest(path=path):
                self.client.cookies.clear()
                response = await self.client.get(path, params=params)
                self.assertEqual(response.status_code, status)
                for header, expected in (
                    ("cache-control", "no-store"),
                    ("referrer-policy", "no-referrer"),
                    ("x-content-type-options", "nosniff"),
                    ("x-frame-options", "DENY"),
                ):
                    self.assertEqual(response.headers.get(header), expected)
                self.assertIn("frame-ancestors 'none'", response.headers.get("content-security-policy", ""))
