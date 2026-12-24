"""Tests for the NoSQL Source of Truth storage layer and database migration."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mongomock

from arch.sot.db import DatabaseConnectionError, get_db, reset_db_client
from arch.sot.migrate_json_to_nosql import migrate_file
from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    KnowledgeHypothesis,
    Provenance,
    SymbolFact,
)
from arch.sot.store import SourceOfTruthStore


class NoSQLStoreTests(unittest.TestCase):
    def setUp(self):
        reset_db_client()
        self.db = get_db(uri="mongomock://localhost/test_sot", db_name="test_sot")
        # Clear test collections
        self.db.repositories.delete_many({})
        self.db.symbols.delete_many({})
        self.db.edges.delete_many({})
        self.db.regions.delete_many({})
        self.db.hypotheses.delete_many({})
        self.store = SourceOfTruthStore(db=self.db)
        self.repo = "org/sample-repo"

    def tearDown(self):
        reset_db_client()

    def test_repository_commit_lifecycle(self):
        self.assertIsNone(self.store.get_commit_sha(self.repo))
        self.store.set_commit_sha(self.repo, "sha-100")
        self.assertEqual(self.store.get_commit_sha(self.repo), "sha-100")

        # Verify in raw collection
        repo_doc = self.db.repositories.find_one({"_id": self.repo})
        self.assertIsNotNone(repo_doc)
        self.assertEqual(repo_doc["commit_sha"], "sha-100")

    def test_symbols_crud_and_lookup(self):
        sym = SymbolFact(
            id="pkg.mod.calc",
            repository=self.repo,
            module="pkg.mod",
            name="calc",
            qualname="calc",
            file="pkg/mod.py",
            rel_file="pkg/mod.py",
            start_line=1,
            end_line=10,
            ast_hash="sha:123",
            parameters=["x: int"],
            return_type="int",
            is_async=False,
        )
        self.store.save_symbols([sym])

        # Retrieve by ID
        fetched = self.store.get_symbol(self.repo, "pkg.mod.calc")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "calc")
        self.assertEqual(fetched.return_type, "int")
        self.assertFalse(fetched.is_async)

        # Find by name
        by_name = self.store.find_symbols_by_name(self.repo, "calc")
        self.assertEqual(len(by_name), 1)
        self.assertEqual(by_name[0].id, "pkg.mod.calc")

        # Filter by file
        by_file = self.store.get_symbols(self.repo, files=["pkg/mod.py"])
        self.assertEqual(len(by_file), 1)

        other_file = self.store.get_symbols(self.repo, files=["other/file.py"])
        self.assertEqual(len(other_file), 0)

    def test_edges_and_caller_lookup(self):
        edge = DependencyEdge(
            id="edge:1",
            repository=self.repo,
            from_symbol="pkg.caller.invoke",
            to_symbol="pkg.mod.calc",
            call_site={"line": 5},
            commit_sha="c1",
        )
        self.store.save_edges([edge])

        callers = self.store.get_callers_for_symbol(self.repo, "pkg.mod.calc")
        self.assertEqual(len(callers), 1)
        self.assertEqual(callers[0].from_symbol, "pkg.caller.invoke")

        # Caller query by short name
        callers_short = self.store.get_callers_for_symbol(self.repo, "calc")
        self.assertEqual(len(callers_short), 1)

    def test_regions_and_impact(self):
        sym = SymbolFact(
            id="pkg.mod.target",
            repository=self.repo,
            module="pkg.mod",
            name="target",
            qualname="target",
            file="pkg/mod.py",
            rel_file="pkg/mod.py",
            start_line=1,
            end_line=5,
            ast_hash="h1",
        )
        self.store.save_symbols([sym])

        region = DependencyRegion(
            id="reg:1",
            repository=self.repo,
            region_name="mod_region",
            version_sha="c1",
            root_modules=["pkg.mod"],
            member_symbols=["pkg.mod.target"],
            upstream_callers=["pkg.caller.invoke"],
        )
        self.store.save_regions([region])

        impacted = self.store.get_impacted_regions(self.repo, ["pkg/mod.py"], version_sha="c1")
        self.assertEqual(len(impacted), 1)
        self.assertEqual(impacted[0].region_name, "mod_region")

    def test_hypotheses_quarantine(self):
        h1 = KnowledgeHypothesis(
            id="hyp:1",
            repository=self.repo,
            category="convention",
            statement="Use specific exceptions.",
            provenance=Provenance(source="model", verified=False),
        )
        h2 = KnowledgeHypothesis(
            id="hyp:2",
            repository=self.repo,
            category="convention",
            statement="Validated rule.",
            provenance=Provenance(source="human", verified=True),
        )
        self.store.save_hypothesis(h1)
        self.store.save_hypothesis(h2)

        verified = self.store.get_hypotheses(self.repo, verified_only=True)
        self.assertEqual(len(verified), 1)
        self.assertEqual(verified[0].id, "hyp:2")

        all_hyps = self.store.get_hypotheses(self.repo, verified_only=False)
        self.assertEqual(len(all_hyps), 2)

    def test_replace_snapshot_cleanses_previous_data(self):
        sym1 = SymbolFact(
            id="s1",
            repository=self.repo,
            module="m",
            name="s1",
            qualname="s1",
            file="f.py",
            rel_file="f.py",
            start_line=1,
            end_line=2,
            ast_hash="h",
        )
        self.store.save_symbols([sym1])
        self.assertEqual(len(self.store.get_symbols(self.repo)), 1)

        # Replace with empty snapshot
        self.store.replace_snapshot(self.repo, "sha-new", [], [], [])
        self.assertEqual(len(self.store.get_symbols(self.repo)), 0)
        self.assertEqual(self.store.get_commit_sha(self.repo), "sha-new")

    def test_database_connection_failure_fails_clearly(self):
        reset_db_client()
        with patch.dict(os.environ, {"MONGODB_URI": "mongodb://invalid-host-that-does-not-exist:27017", "MONGODB_TIMEOUT_MS": "200"}):
            with self.assertRaises(DatabaseConnectionError):
                get_db()

    def test_database_uses_queue_database_only_without_separate_mongodb(self):
        queue_uri = "mongodb://queue.example/review_queue"
        sot_uri = "mongodb://sot.example/default_sot"
        cases = (
            (queue_uri, {}, queue_uri, "review_queue"),
            ("mongodb://queue.example", {}, "mongodb://queue.example", "kodeks"),
            (queue_uri, {"MONGODB_URI": sot_uri}, sot_uri, "separate_sot"),
        )
        for queue, config, expected_uri, expected_database in cases:
            with self.subTest(queue=queue, config=config):
                reset_db_client()
                env = {"KODEKS_QUEUE_MONGODB_URI": queue, "MONGODB_DATABASE": "separate_sot", **config}
                with patch.dict(os.environ, env, clear=True), patch(
                    "arch.sot.db.pymongo.MongoClient", wraps=mongomock.MongoClient
                ) as connect:
                    self.assertEqual(get_db().name, expected_database)
                    self.assertEqual(connect.call_args.args[0], expected_uri)

    def test_json_migration_roundtrip_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_file = Path(tmp) / "sot.json"
            json_file.write_text(
                """{
                  "repository": "test/migrated",
                  "commit_sha": "sha-migrated",
                  "symbols": {
                    "mod.fn": {
                      "id": "mod.fn",
                      "repository": "test/migrated",
                      "module": "mod",
                      "name": "fn",
                      "qualname": "fn",
                      "file": "mod.py",
                      "rel_file": "mod.py",
                      "start_line": 1,
                      "end_line": 5,
                      "ast_hash": "hash-abc",
                      "is_async": true
                    }
                  },
                  "edges": [],
                  "regions": {}
                }""",
                encoding="utf-8",
            )

            res1 = migrate_file(json_file, self.db)
            self.assertEqual(res1["status"], "migrated")
            self.assertEqual(res1["symbols"], 1)

            # Re-run migration: must be idempotent, not produce duplicate records
            res2 = migrate_file(json_file, self.db)
            self.assertEqual(res2["status"], "migrated")

            sym_doc = self.db.symbols.find_one({"_id": "test/migrated:mod.fn"})
            self.assertIsNotNone(sym_doc)
            self.assertTrue(sym_doc["is_async"])
            self.assertEqual(self.db.symbols.count_documents({"repository": "test/migrated"}), 1)


if __name__ == "__main__":
    unittest.main()
