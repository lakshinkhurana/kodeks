"""Tests for the simplified NoSQL Source of Truth."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from arch.sot import (
    DependencyEdge,
    DependencyRegion,
    Provenance,
    SourceOfTruthStore,
    SymbolFact,
    build_sot_context_prompt,
    index_repository,
)

FIXTURES = Path(__file__).parent / "fixtures_graph"


class SourceOfTruthTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "sot.json"
        self.repo = "owner/repo"
        self.store = SourceOfTruthStore(storage_path=self.db_path)
        self.store.db.repositories.delete_many({"repository": self.repo})
        self.store.db.repositories.delete_many({"_id": self.repo})
        self.store.db.symbols.delete_many({"repository": self.repo})
        self.store.db.edges.delete_many({"repository": self.repo})
        self.store.db.regions.delete_many({"repository": self.repo})
        self.store.db.hypotheses.delete_many({"repository": self.repo})

    def tearDown(self):
        self.store.db.repositories.delete_many({"repository": self.repo})
        self.store.db.repositories.delete_many({"_id": self.repo})
        self.store.db.symbols.delete_many({"repository": self.repo})
        self.store.db.edges.delete_many({"repository": self.repo})
        self.store.db.regions.delete_many({"repository": self.repo})
        self.store.db.hypotheses.delete_many({"repository": self.repo})
        self.tmp_dir.cleanup()

    def test_symbol_facts_and_provenance(self):
        fact = SymbolFact(
            id="core.auth.login",
            repository=self.repo,
            module="core.auth",
            name="login",
            qualname="login",
            file="/path/to/auth.py",
            rel_file="core/auth.py",
            start_line=10,
            end_line=25,
            ast_hash="sha256:abc123",
            docstring="User login.",
            parameters=["username: str"],
            provenance=Provenance(source="ast", commit_sha="c1", verified=True),
        )
        self.store.save_symbols([fact])

        fetched = self.store.get_symbol(self.repo, "core.auth.login")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.provenance.source, "ast")
        self.assertTrue(fetched.provenance.verified)
        self.assertEqual(fetched.ast_hash, "sha256:abc123")

        # Persistence reload test
        reloaded = SourceOfTruthStore(storage_path=self.db_path)
        self.assertIsNotNone(reloaded.get_symbol(self.repo, "core.auth.login"))

    def test_repository_indexing_and_regions(self):
        stats = index_repository(FIXTURES, self.repo, commit_sha="v1.0", store=self.store)
        self.assertGreater(stats["symbols_count"], 0)
        self.assertGreater(stats["edges_count"], 0)
        self.assertGreater(stats["regions_count"], 0)

        sym = self.store.get_symbol(self.repo, "service.helper")
        self.assertIsNotNone(sym)
        self.assertTrue(sym.provenance.verified)

        edges = self.store.get_edges(self.repo)
        edge_pairs = {(e.from_symbol, e.to_symbol) for e in edges}
        self.assertIn(("service.Worker.run", "service.helper"), edge_pairs)

        regions = self.store.get_regions(self.repo, version_sha="v1.0")
        self.assertGreater(len(regions), 0)

        prompt_context = build_sot_context_prompt(self.repo, ["helpers.py"], self.store, commit_sha="v1.0")
        self.assertIn("REPOSITORY ARCHITECTURAL CONTEXT", prompt_context)

        # Enriched with diff
        diff_sample = "diff --git a/app.py b/app.py\n+ res = helper()\n"
        prompt_with_diff = build_sot_context_prompt(self.repo, ["helpers.py"], self.store, commit_sha="v1.0", diff=diff_sample)
        self.assertIn("Existing Callers of Modified Symbols", prompt_with_diff)
        self.assertIn("External Callee Contracts Invoked in Diff", prompt_with_diff)
        self.assertIn("helper", prompt_with_diff)

    def test_new_module_diff_resolves_aliased_base_contract(self):
        index_repository(FIXTURES, self.repo, commit_sha="base", store=self.store)
        diff = ("diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n"
                "@@ -0,0 +1,2 @@\n+from helpers import external as run_helper\n"
                "+result = run_helper()\n")
        context = build_sot_context_prompt(self.repo, ["new.py"], self.store, "base", diff=diff)
        self.assertIn("Callee contract 'external'", context)

    def test_new_module_resolves_multiline_relative_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "pkg"
            pkg.mkdir()
            (pkg / "helpers.py").write_text("def external(): pass\n")
            index_repository(tmp, self.repo, commit_sha="base", store=self.store)
            diff = ("diff --git a/pkg/new.py b/pkg/new.py\n--- /dev/null\n+++ b/pkg/new.py\n"
                    "@@ -0,0 +1,4 @@\n+from .helpers import (\n+    external as run_helper,\n+)\n"
                    "+result = run_helper()\n")
            context = build_sot_context_prompt(self.repo, ["pkg/new.py"], self.store, "base", diff=diff)
        self.assertIn("Callee contract 'external'", context)

    def test_hypothesis_quarantine_and_provenance(self):
        from arch.sot import record_candidate_hypothesis
        hyp = record_candidate_hypothesis(
            self.repo,
            rule_statement="Outbound HTTP calls must have explicit timeout.",
            category="reliability",
            evidence_files=["core/github_api.py"],
            commit_sha="v1.0",
            store=self.store,
        )
        self.assertIsNotNone(hyp)
        self.assertEqual(hyp.provenance.source, "model")
        self.assertFalse(hyp.provenance.verified)

        # Verified-only query must quarantine this unverified rule
        self.assertEqual(len(self.store.get_hypotheses(self.repo, verified_only=True)), 0)
        self.assertEqual(len(self.store.get_hypotheses(self.repo, verified_only=False)), 1)

    def test_single_repo_storage_format(self):
        from arch.sot.store import get_repo_storage_path
        expected_path = Path("data/repos/owner_repo/sot.json")
        self.assertEqual(get_repo_storage_path("owner/repo"), expected_path)

        store = SourceOfTruthStore(storage_path=self.db_path, repository=self.repo)
        store.set_commit_sha(self.repo, "sha123")
        self.assertEqual(store.get_commit_sha(self.repo), "sha123")

        # Reload from disk
        reloaded = SourceOfTruthStore(storage_path=self.db_path, repository=self.repo)
        self.assertEqual(reloaded.get_commit_sha(self.repo), "sha123")

    def test_reviewer_sot_fallback_and_enrichment(self):
        from unittest.mock import patch
        from reviewer import _get_sot_context

        # 1. Base branch SOT exists -> enriches review regardless of feature branch head SHA
        index_repository(FIXTURES, self.repo, commit_sha="abc1234", store=self.store)
        context = _get_sot_context(self.repo, ["helpers.py"], "feature_sha_999", sot_store=self.store)
        self.assertIsNotNone(context)
        self.assertIn("REPOSITORY ARCHITECTURAL CONTEXT", context)

        # 2. Unindexed repository with no local repo and no token -> returns None safely
        unindexed_ctx = _get_sot_context("unknown/repo", ["helpers.py"], "sha1", sot_store=self.store)
        self.assertIsNone(unindexed_ctx)

        # 3. Store exception -> fails open, returns None
        with patch.object(self.store, "get_commit_sha", side_effect=RuntimeError("disk error")):
            safe_context = _get_sot_context(self.repo, ["helpers.py"], "abc1234", sot_store=self.store)
            self.assertIsNone(safe_context)

    def test_empty_exact_snapshot_is_reused(self):
        from unittest.mock import patch
        from reviewer import _get_sot_context

        self.store.replace_snapshot(self.repo, "empty-sha", [], [], [])
        with patch("arch.sot.index_repository") as index:
            result = _get_sot_context(self.repo, ["app.js"], "head", self.store, base_sha="empty-sha")
        self.assertEqual(result, "")
        index.assert_not_called()

    def test_replace_snapshot_prunes_stale_symbols(self):
        # Initial index with symbols
        index_repository(FIXTURES, self.repo, commit_sha="c1", store=self.store)
        self.assertGreater(len(self.store.get_symbols(self.repo)), 0)

        # Re-index with empty/pruned symbols replaces completely
        self.store.replace_snapshot(self.repo, "c2", [], [], [])
        self.assertEqual(len(self.store.get_symbols(self.repo)), 0)
        self.assertEqual(len(self.store.get_edges(self.repo)), 0)
        self.assertEqual(len(self.store.get_regions(self.repo)), 0)
        self.assertEqual(self.store.get_commit_sha(self.repo), "c2")


if __name__ == "__main__":
    unittest.main()


class RemoteArchiveTests(unittest.TestCase):
    def run_archive(self, entries, **limits):
        import contextlib
        import io
        import tarfile
        from unittest.mock import patch
        import httpx
        from arch.sot import indexer

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as archive:
            for name, content, kind in entries:
                entry = tarfile.TarInfo(name)
                entry.type = kind
                entry.size = len(content) if kind == tarfile.REGTYPE else 0
                archive.addfile(entry, io.BytesIO(content) if entry.size else None)

        @contextlib.contextmanager
        def stream(*args, **kwargs):
            with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=buf.getvalue()))) as client:
                with client.stream("GET", "https://example.test") as response:
                    yield response

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(httpx, "stream", stream))
            stack.enter_context(patch.object(indexer, "index_repository", lambda root, *args, **kwargs: (root / "test.py").read_text()))
            for key, value in limits.items():
                stack.enter_context(patch.object(indexer, key, value))
            return indexer.index_remote_repository_tarball("t", "o", "r")

    def test_archive_and_limits(self):
        import tarfile
        valid = [("repo/test.py", b"def hello():\n    pass\n", tarfile.REGTYPE)]
        self.assertIn("hello", self.run_archive(valid))
        for entries in ([('../escape', b'x', tarfile.REGTYPE)], [('/escape', b'x', tarfile.REGTYPE)], [('repo/link', b'', tarfile.SYMTYPE)], [('repo/link', b'', tarfile.LNKTYPE)]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                self.run_archive(entries)
        for limits in ({"MAX_ARCHIVE_BYTES": 10}, {"MAX_EXTRACTED_BYTES": 5}, {"MAX_ARCHIVE_MEMBERS": 0}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                self.run_archive(valid, **limits)
