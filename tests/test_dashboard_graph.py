import unittest
from unittest.mock import patch

import httpx
import mongomock
from fastapi import HTTPException, Request

from arch.sot import DependencyEdge, Provenance, SourceOfTruthStore, SymbolFact
from core import dashboard_graph as graph

REPO = "Org/Project"
SHA = "b" * 40


class DashboardGraphTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().kodeks
        self.store = SourceOfTruthStore(db=self.db)
        self.db_lookup = self.enterContext(patch.object(graph, "get_db", return_value=self.db))
        self.github = self.enterContext(patch.object(httpx, "get"))
        self.store.set_commit_sha(REPO, SHA, repo_id=5)

    def read(self, name="project"):
        request = Request({"type": "http", "headers": []})
        return graph.graph("org", name, request, {5: REPO}, {"access_token": "user-token"})

    def symbol(self, name, repo=REPO, sha=SHA, path="pkg/foo.py"):
        return SymbolFact("foo." + name, repo, "foo", name, name, "/tmp/private/foo.py",
                          path, 9, 11, "digest", provenance=Provenance("ast", sha))

    def test_committed_snapshot_only_and_aggregate_calls(self):
        self.store.save_symbols([self.symbol("z"), self.symbol("a"), self.symbol("old", sha="old"),
                                 self.symbol("hidden", repo="Org/Other")])
        self.store.save_edges([
            DependencyEdge("1", REPO, "foo.z", "foo.a", commit_sha=SHA),
            DependencyEdge("2", REPO, "foo.z", "foo.a", commit_sha=SHA),
            DependencyEdge("3", REPO, "foo.a", "foo.z", commit_sha="old"),
            DependencyEdge("4", REPO, "foo.a", "foo.missing", commit_sha=SHA),
            DependencyEdge("5", "Org/Other", "foo.a", "foo.z", commit_sha=SHA),
        ])
        result = self.read()
        self.assertEqual(result["commit_sha"], SHA)
        self.assertEqual([n["id"] for n in result["nodes"]], ["foo.a", "foo.z"])
        self.assertEqual(result["nodes"][0], {"id": "foo.a", "name": "a", "qualname": "a",
                                              "file": "pkg/foo.py", "line": 9})
        self.assertEqual(result["edges"], [{"source": "foo.z", "target": "foo.a", "count": 2}])
        self.assertFalse(result["truncated"])
        self.github.assert_not_called()

    def test_limits_order_and_relative_paths(self):
        self.store.save_symbols([self.symbol("c"), self.symbol("b", path="/tmp/secret"),
                                 self.symbol("a", path="..\\secret.py")])
        self.store.save_edges([DependencyEdge("1", REPO, "foo.b", "foo.a", commit_sha=SHA),
                               DependencyEdge("2", REPO, "foo.a", "foo.b", commit_sha=SHA)])
        with patch.object(graph, "MAX_NODES", 2), patch.object(graph, "MAX_EDGES", 1):
            result = self.read()
        self.assertTrue(result["truncated"])
        self.assertEqual([n["file"] for n in result["nodes"]], ["", ""])
        self.assertEqual(result["edges"], [{"source": "foo.a", "target": "foo.b", "count": 1}])

    def test_inaccessible_reused_or_unpublished_repository(self):
        with self.assertRaises(HTTPException) as caught:
            self.read("other")
        self.assertEqual(caught.exception.status_code, 404)
        self.db_lookup.assert_not_called()
        self.store.set_commit_sha(REPO, SHA, repo_id=6)
        self.assertIsNone(self.read()["commit_sha"])
        self.db.repositories.delete_many({})
        self.assertEqual(self.read(), {"commit_sha": None, "nodes": [], "edges": [], "truncated": False})
        self.github.assert_not_called()

    def test_snapshot_replaced_while_loading(self):
        with patch.object(graph, "_snapshot", side_effect=lambda *_: self.db.repositories.delete_many({})):
            with self.assertRaises(HTTPException) as caught:
                self.read()
        self.assertEqual(caught.exception.status_code, 503)
        self.assertIn("Retry-After", caught.exception.headers)

    def test_legacy_snapshot_needs_confirmed_commit(self):
        self.db.repositories.update_one({"_id": REPO}, {"$unset": {"repo_id": ""}})
        url = f"https://api.github.com/repos/{REPO}/commits/{SHA}"
        for actual in ("other", SHA):
            self.github.return_value = httpx.Response(200, request=httpx.Request("GET", url), json={"sha": actual})
            self.assertEqual(self.read()["commit_sha"], SHA if actual == SHA else None)
        self.assertEqual(self.github.call_args.args[0], url)
        self.assertEqual(self.github.call_args.kwargs["headers"]["Authorization"], "Bearer user-token")
        self.github.return_value = httpx.Response(404)
        self.assertIsNone(self.read()["commit_sha"])

    def test_legacy_expired_session_and_rate_limit(self):
        self.store.set_commit_sha(REPO, SHA)
        self.github.return_value = httpx.Response(403, headers={"Retry-After": "45"})
        with self.assertRaises(HTTPException) as caught:
            self.read()
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(caught.exception.headers["Retry-After"], "45")
        self.github.return_value = httpx.Response(401)
        with patch.object(graph, "invalidate_session") as invalidate, self.assertRaises(HTTPException) as caught:
            self.read()
        self.assertEqual(caught.exception.status_code, 401)
        invalidate.assert_called_once()
