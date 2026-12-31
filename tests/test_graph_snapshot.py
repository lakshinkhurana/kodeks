from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
import unittest
from unittest.mock import patch

from fastapi import Request
import mongomock
from pymongo.errors import AutoReconnect

from arch.sot.db import ensure_indexes
from arch.sot.models import DependencyEdge, DependencyRegion, Provenance, SymbolFact
from arch.sot.store import SourceOfTruthStore
from core import dashboard_graph

REPO = "owner/example"


def symbol(name, commit, path="pkg/function.py", repository=REPO):
    return SymbolFact(f"pkg.function.{name}", repository, "pkg.function", name, name,
                      f"/tmp/source/{path}", path, 1, 2, "hash",
                      provenance=Provenance("ast", commit))


class GraphSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().test
        ensure_indexes(self.db)
        self.store = SourceOfTruthStore(db=self.db)
        self.old = self.store.replace_snapshot(REPO, "old", [symbol("old", "old")], [], [], repo_id=7)

    def active_names(self):
        return [item.name for item in self.store.get_symbols(REPO)]

    def test_partial_failure_preserves_active_view_and_retry(self):
        insert = self.store._insert_snapshot_facts

        def fail_edges(collection, facts, repo, generation):
            if collection.name == "sot_edges":
                self.assertEqual(self.active_names(), ["old"])
                self.assertIsNone(self.store.get_snapshot(REPO, "revised"))
                raise OSError("edge batch failed")
            insert(collection, facts, repo, generation)

        with patch.object(self.store, "_insert_snapshot_facts", side_effect=fail_edges):
            with self.assertRaisesRegex(OSError, "edge batch"):
                self.store.replace_snapshot(REPO, "revised", [symbol("new", "revised")], [], [], repo_id=7)

        self.assertEqual(self.active_names(), ["old"])
        self.assertIsNone(self.store.get_snapshot(REPO, "revised"))
        abandoned = self.db.sot_snapshots.find_one({"state": "building"})["_id"]
        self.assertEqual(self.db.sot_symbols.count_documents({"snapshot_id": abandoned}), 1)
        self.assertEqual(self.store.purge_stale_staging(REPO, datetime.now(timezone.utc) + timedelta(seconds=1)), 1)
        self.assertEqual(self.db.sot_symbols.count_documents({"snapshot_id": abandoned}), 0)
        self.assertEqual(self.active_names(), ["old"])

        ready = self.store.replace_snapshot(REPO, "revised", [symbol("new", "revised")], [], [], repo_id=7)
        self.assertNotEqual(ready.generation, abandoned)
        self.assertEqual(self.active_names(), ["new"])
        self.assertEqual([item.name for item in self.store.get_symbols(REPO, snapshot=self.old)], ["old"])

    def test_overlapping_writer_cannot_revert_newer_activation(self):
        stage = Event()
        resume = Event()
        insert = self.store._insert_snapshot_facts

        def interleave(collection, facts, repo, generation):
            insert(collection, facts, repo, generation)
            if facts and collection.name == "sot_symbols" and facts[0].name == "slow":
                stage.set()
                if not resume.wait(5):
                    raise TimeoutError("test did not release writer")

        with patch.object(self.store, "_insert_snapshot_facts", side_effect=interleave):
            with ThreadPoolExecutor(max_workers=1) as executor:
                writer = executor.submit(self.store.replace_snapshot, REPO, "older-push",
                                         [symbol("slow", "older-push")], [], [], 7)
                try:
                    self.assertTrue(stage.wait(5))
                    pin = self.store.get_snapshot(REPO)
                    self.assertIsNone(self.store.get_snapshot(REPO, "older-push"))
                    newer = self.store.replace_snapshot(REPO, "newer-push",
                                                        [symbol("fast", "newer-push")], [], [], 7)
                finally:
                    resume.set()
                older = writer.result(timeout=5)
        self.assertEqual(self.store.get_snapshot(REPO), newer)
        self.assertEqual(self.store.get_snapshot(REPO, "older-push"), older)
        self.assertEqual([item.name for item in self.store.get_symbols(REPO, snapshot=pin)], ["old"])

    def test_review_stage_and_stale_head_do_not_change_active(self):
        revision = self.store.replace_snapshot(REPO, "historical", [symbol("candidate", "historical")],
                                               [], [], repo_id=7, activate=False)
        self.assertEqual(self.store.get_snapshot(REPO, "historical", repo_id=7), revision)
        self.assertIsNone(self.store.get_snapshot(REPO, "historical", repo_id=8))
        with patch.object(self.store, "begin_activation", wraps=self.store.begin_activation) as epoch:
            stale = self.store.replace_snapshot(REPO, "obsolete-push", [symbol("stale", "obsolete-push")],
                                                [], [], repo_id=7, activation_allowed=lambda: False)
            epoch.assert_called_once_with(REPO)
        self.assertEqual(self.store.get_snapshot(REPO, "obsolete-push"), stale)
        self.assertEqual(self.active_names(), ["old"])

    def test_activation_fence_is_single_use(self):
        epoch = self.store.begin_activation(REPO)
        first = self.store.replace_snapshot(REPO, "first", [symbol("first", "first")], [], [],
                                            write_epoch=epoch)
        second = self.store.replace_snapshot(REPO, "second", [symbol("second", "second")], [], [],
                                             write_epoch=epoch)
        self.assertEqual(self.store.get_snapshot(REPO), first)
        self.assertEqual(self.store.get_snapshot(REPO, "second"), second)

    def test_failed_and_ambiguous_activation_leave_complete_snapshots(self):
        coll = type(self.db.sot_active)
        update = coll.update_one

        def interrupt(collection, query, change, *args, **kwargs):
            if collection.name != "sot_active":
                return update(collection, query, change, *args, **kwargs)
            if change["$set"]["active"]["commit_sha"] == "applied":
                update(collection, query, change, *args, **kwargs)
            raise AutoReconnect("simulated acknowledgement loss")

        for sha in ("unapplied", "applied"):
            with patch.object(coll, "update_one", autospec=True, side_effect=interrupt):
                with self.assertRaises(AutoReconnect):
                    self.store.replace_snapshot(REPO, sha, [symbol(sha, sha)], [], [], repo_id=7)
            ready = self.store.get_snapshot(REPO, sha)
            self.assertEqual([item.name for item in self.store.get_symbols(REPO, snapshot=ready)], [sha])
            self.assertEqual(self.store.get_commit_sha(REPO), "old" if sha == "unapplied" else "applied")

    def test_revision_membership_and_bounded_indexed_neighbors(self):
        for args in (
            ([symbol("stale", "old")], [], []),
            ([], [DependencyEdge("old-edge", REPO, "a", "b", commit_sha="old")], []),
            ([], [], [DependencyRegion("old-region", REPO, "old", "old")]),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "another revision"):
                self.store.replace_snapshot(REPO, "new", *args)
        edges = [
            DependencyEdge("c", REPO, "callers.z", "pkg.function.needle", {"confidence":"qualified"}, "new"),
            DependencyEdge("b", REPO, "callers.a", "pkg.function.needle", {"confidence":"qualified"}, "new"),
            DependencyEdge("a", REPO, "callers.a", "elsewhere.needle", {}, "new"),
        ]
        new = self.store.replace_snapshot(REPO, "new", [symbol("needle", "new"), symbol("other", "new", "other.py")],
                                          edges, [], repo_id=7)
        self.assertEqual([item.name for item in self.store.get_symbols(REPO, ["other.py"], snapshot=new)], ["other"])
        self.assertEqual([item.name for item in self.store.get_symbols(
            REPO, snapshot=new, symbol_ids=["pkg.function.needle"])], ["needle"])
        matched = self.store.get_neighbors(new, ["pkg.function.needle"], incoming=True, limit=1)
        self.assertEqual([(edge.id, edge.call_site["confidence"]) for edge in matched], [("b", "qualified")])
        self.assertEqual(self.store.get_neighbors(self.old, ["pkg.function.needle"], incoming=True, limit=3), [])
        self.assertEqual(self.store.get_neighbors(new, ["pkg.function.needle"], incoming=True, limit=0), [])

    def test_dashboard_pins_generation_and_checks_repository_id(self):
        request = Request({"type": "http", "headers": []})
        original = dashboard_graph._snapshot

        def bump(db, repo, sha, generation):
            self.store.replace_snapshot(REPO, "new", [symbol("new", "new")], [], [], repo_id=7)
            return original(db, repo, sha, generation)

        with patch.object(dashboard_graph, "get_db", return_value=self.db):
            with patch.object(dashboard_graph, "_snapshot", side_effect=bump):
                before = dashboard_graph.graph("owner", "example", request, {7: REPO}, {"access_token":"local"})
            self.assertEqual(before["commit_sha"], "old")
            self.assertEqual([item["name"] for item in before["nodes"]], ["old"])
            after = dashboard_graph.graph("owner", "example", request, {7: REPO}, {"access_token":"local"})
            self.assertEqual(after["commit_sha"], "new")
            self.assertEqual([item["name"] for item in after["nodes"]], ["new"])
            reused = dashboard_graph.graph("owner", "example", request, {8: REPO}, {"access_token":"local"})
            self.assertIsNone(reused["commit_sha"])
