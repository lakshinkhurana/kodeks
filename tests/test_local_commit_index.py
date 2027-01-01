from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import tempfile
from textwrap import dedent
import unittest
from unittest.mock import MagicMock, patch

import mongomock

from arch.graph import analyze_source
from arch.sot import SourceOfTruthStore, indexer
from arch.sot.indexer import index_local_repository_commit, index_repository
from arch.sot.retrieval import retrieve_context


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.name=Test User", "-c", "user.email=test@example.com", *args],
        cwd=repo_dir,
        env=_clean_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo_dir: Path) -> None:
    _git(repo_dir, "init")


def _write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(dedent(content), encoding="utf-8")


def _commit_files(repo_dir: Path, files: dict[str, str | bytes], message: str) -> str:
    _write_files(repo_dir, files)
    _git(repo_dir, "add", *files.keys())
    _git(repo_dir, "commit", "-m", message)
    return _git(repo_dir, "rev-parse", "HEAD")


def _ls_tree_record(mode: str, obj_type: str, sha: str, size: int | str, path: str) -> bytes:
    size_field = f"{size:>7}" if isinstance(size, int) else f"{size:>7}"
    return f"{mode} {obj_type} {sha} {size_field}\t{path}\x00".encode("utf-8")


def _cat_file_entry(sha: str, payload: bytes) -> bytes:
    return f"{sha} blob {len(payload)}\n".encode("ascii") + payload + b"\n"


class LocalCommitIndexTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().test
        self.store = SourceOfTruthStore(db=self.db)
        self.repo = "owner/repo"

    def test_dirty_checkout_indexes_target_commit_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_dir = tmp_path / "repo"
            repo_dir.mkdir()
            outside_secret = tmp_path / "secret.py"
            outside_secret.write_text("def leaked_secret():\n    return 'secret'\n", encoding="utf-8")

            _init_repo(repo_dir)
            c1 = _commit_files(
                repo_dir,
                {
                    "pkg/__init__.py": "from .core import run as entry\n",
                    "pkg/core.py": """
                        class Base:
                            def method(self):
                                return 1
                        class Sub(Base):
                            pass
                        def run():
                            return 1
                        """,
                    "app.py": """
                        from pkg import entry
                        def go():
                            return entry()
                        """,
                },
                "commit 1",
            )
            _commit_files(
                repo_dir,
                {
                    "pkg/core.py": """
                        class Base:
                            def method(self):
                                return 2
                        class Sub(Base):
                            pass
                        def run():
                            return 2
                        def from_c2():
                            return 3
                        """,
                    "extra_c2.py": "def extra():\n    return 4\n",
                },
                "commit 2",
            )

            # Dirty working tree: unstaged edit, staged file, untracked file, and symlink
            (repo_dir / "pkg/core.py").write_text("def dirty_unstaged():\n    return 9\n", encoding="utf-8")
            (repo_dir / "staged.py").write_text("def staged_only():\n    return 10\n", encoding="utf-8")
            _git(repo_dir, "add", "staged.py")
            (repo_dir / "untracked.py").write_text("def untracked_only():\n    return 11\n", encoding="utf-8")
            (repo_dir / "symlink_leak.py").symlink_to(outside_secret)

            result = index_local_repository_commit(
                repo_dir, self.repo, c1, store=self.store, repo_id=7, activate=False,
            )
            self.assertEqual(result["commit_sha"], c1)

            # sot_active must remain untouched
            self.assertIsNone(self.store.get_snapshot(self.repo))
            self.assertIsNone(self.db.sot_active.find_one({"_id": self.repo}))

            snap = self.store.get_snapshot(self.repo, c1, repo_id=7)
            self.assertIsNotNone(snap)
            self.assertEqual(snap.commit_sha, c1)
            self.assertEqual(snap.repo_id, 7)

            symbols = {s.id: s for s in self.store.get_symbols(self.repo, snapshot=snap)}
            self.assertEqual(set(symbols), {"pkg.core.Base.method", "pkg.core.run", "app.go"})
            for sym in symbols.values():
                self.assertEqual(sym.provenance.commit_sha, c1)
            self.assertEqual(symbols["pkg.core.run"].aliases, ["app.entry", "pkg.entry"])
            self.assertEqual(symbols["pkg.core.Base.method"].aliases, ["pkg.core.Sub.method"])

            edges = self.store.get_edges(self.repo, commit_sha=c1)
            self.assertEqual(len(edges), 1)
            self.assertEqual(edges[0].from_symbol, "app.go")
            self.assertEqual(edges[0].to_symbol, "pkg.core.run")
            self.assertEqual(edges[0].call_site.get("delivery"), "forwarded")

    def test_publication_compatibility_and_default_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            c1 = _commit_files(repo_dir, {"mod.py": "def one():\n    return 1\n"}, "c1")
            c2 = _commit_files(repo_dir, {"mod.py": "def two():\n    return 2\n"}, "c2")

            index_local_repository_commit(repo_dir, self.repo, c1, store=self.store, repo_id=7, activate=True)
            active = self.store.get_snapshot(self.repo)
            self.assertIsNotNone(active)
            self.assertEqual(active.commit_sha, c1)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo)], ["mod.one"])

            # activation_allowed=False writes ready exact-revision snapshot without changing sot_active
            index_local_repository_commit(
                repo_dir,
                self.repo,
                c2,
                store=self.store,
                repo_id=7,
                activate=True,
                activation_allowed=lambda: False,
            )
            self.assertEqual(self.store.get_snapshot(self.repo).commit_sha, c1)
            c2_snap = self.store.get_snapshot(self.repo, c2, repo_id=7)
            self.assertIsNotNone(c2_snap)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo, snapshot=c2_snap)], ["mod.two"])

            # activate=False with existing active snapshot leaves sot_active intact
            c1_gen = active.generation
            c3 = _commit_files(repo_dir, {"mod.py": "def three():\n    return 3\n"}, "c3")
            with patch.object(self.store, "begin_activation", wraps=self.store.begin_activation) as spy_begin:
                index_local_repository_commit(repo_dir, self.repo, c3, store=self.store, repo_id=7, activate=False)
                spy_begin.assert_not_called()
            after_inactive = self.store.get_snapshot(self.repo)
            self.assertEqual(after_inactive.commit_sha, c1)
            self.assertEqual(after_inactive.generation, c1_gen)
            c3_snap = self.store.get_snapshot(self.repo, c3, repo_id=7)
            self.assertIsNotNone(c3_snap)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo, snapshot=c3_snap)], ["mod.three"])

            # store=None defaults to get_default_store(repository)
            default_db = mongomock.MongoClient().default_test
            default_store = SourceOfTruthStore(db=default_db)
            with patch.object(indexer, "get_default_store", return_value=default_store) as get_store:
                index_local_repository_commit(repo_dir, self.repo, c1, repo_id=9)
                get_store.assert_called_once_with(self.repo)
            self.assertEqual(default_store.get_snapshot(self.repo).commit_sha, c1)
            self.assertEqual([s.id for s in default_store.get_symbols(self.repo)], ["mod.one"])

    def test_bounded_reads_and_large_non_python_blob(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            c1 = _commit_files(
                repo_dir,
                {
                    "small.py": "def ok():\n    return 1\n",
                    "assets/blob.bin": b"x" * 2048,
                },
                "with blob",
            )

            with patch.object(indexer, "MAX_ARCHIVE_MEMBERS", 1):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)

            with patch.object(indexer, "MAX_PYTHON_BYTES", 5):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)

            # Large non-.py regular file must count toward MAX_EXTRACTED_BYTES
            with patch.object(indexer, "MAX_EXTRACTED_BYTES", 512):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)

            # Total streamed ls-tree bytes bounded by MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES
            c2 = _commit_files(repo_dir, {"assets/bigger.bin": b"y" * 10}, "small blob")
            with patch.object(indexer, "MAX_EXTRACTED_BYTES", 30), patch.object(indexer, "MAX_ARCHIVE_BYTES", 20):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c2, store=self.store)

    def test_gitattributes_export_ignore_and_export_subst_are_bypassed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_dir = tmp_path / "repo"
            repo_dir.mkdir()
            outside_secret = tmp_path / "secret.py"
            outside_secret.write_text("def leaked():\n    return 'no'\n", encoding="utf-8")

            raw_ignored = dedent("""
                COMMIT_MARKER = "$Format:%H$"
                ID_MARKER = "$Id$"

                def from_ignored():
                    return "$Format:%H$:$Id$"
            """)
            raw_kept = dedent("""
                from ignored_mod import from_ignored

                COMMIT_MARKER = "$Format:%H$"
                ID_MARKER = "$Id$"

                def call_ignored():
                    return from_ignored()
            """)
            _init_repo(repo_dir)
            c1 = _commit_files(
                repo_dir,
                {
                    ".gitattributes": "ignored_mod.py export-ignore\n*.py export-subst\n",
                    "ignored_mod.py": raw_ignored,
                    "kept.py": raw_kept,
                },
                "with export attributes",
            )

            # Dirty the checkout, stage a file, add an untracked file, and add a symlink
            (repo_dir / "kept.py").write_text("def dirty_edit():\n    return 0\n", encoding="utf-8")
            (repo_dir / "staged.py").write_text("def staged_only():\n    return 1\n", encoding="utf-8")
            _git(repo_dir, "add", "staged.py")
            (repo_dir / "untracked.py").write_text("def untracked_only():\n    return 2\n", encoding="utf-8")
            (repo_dir / "leak.py").symlink_to(outside_secret)

            expected_ignored_hash = analyze_source(raw_ignored, "ignored_mod.py")["functions"][0]["ast_hash"]
            expected_kept_hash = analyze_source(raw_kept, "kept.py")["functions"][0]["ast_hash"]

            captured_sources: dict[str, str] = {}
            real_index_repo = indexer.index_repository

            def spy_index(root, *args, **kwargs):
                for py_path in Path(root).rglob("*.py"):
                    captured_sources[py_path.relative_to(root).as_posix()] = py_path.read_text(encoding="utf-8")
                return real_index_repo(root, *args, **kwargs)

            with patch.object(indexer, "index_repository", side_effect=spy_index):
                index_local_repository_commit(repo_dir, self.repo, c1, store=self.store, repo_id=3)

            self.assertEqual(
                captured_sources,
                {"ignored_mod.py": raw_ignored, "kept.py": raw_kept},
            )
            symbols = {s.id: s for s in self.store.get_symbols(self.repo)}
            self.assertEqual(set(symbols), {"ignored_mod.from_ignored", "kept.call_ignored"})
            self.assertEqual(symbols["ignored_mod.from_ignored"].ast_hash, expected_ignored_hash)
            self.assertEqual(symbols["kept.call_ignored"].ast_hash, expected_kept_hash)
            edges = self.store.get_edges(self.repo, commit_sha=c1)
            self.assertEqual([(e.from_symbol, e.to_symbol) for e in edges], [("kept.call_ignored", "ignored_mod.from_ignored")])

    def test_duplicate_definitions_and_reexports_persist_no_fact_or_alias_and_never_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            files = {
                "dup_mod.py": """
                    def dup_fn():
                        return 1

                    def dup_fn():
                        return 2

                    class Box:
                        def m(self):
                            return 1

                        def m(self):
                            return 2

                    def dup_caller():
                        return unique_target()

                    def dup_caller():
                        return unique_target()
                """,
                "unique_mod.py": """
                    def unique_target():
                        return 42

                    def unique_caller():
                        return unique_target()
                """,
                "api.py": """
                    from dup_mod import dup_fn as public_dup, Box as PublicBox
                    from unique_mod import unique_target as public_target
                """,
                "pkg/__init__.py": """
                    from dup_mod import dup_fn as pkg_dup
                """,
                "app.py": """
                    from api import public_dup, public_target
                    from pkg import pkg_dup
                """,
            }
            c1 = _commit_files(repo_dir, files, "duplicates and reexports")

            direct_store = SourceOfTruthStore(db=mongomock.MongoClient().direct_test)
            commit_store = SourceOfTruthStore(db=mongomock.MongoClient().commit_test)
            index_repository(repo_dir, self.repo, commit_sha=c1, store=direct_store, repo_id=11)
            index_local_repository_commit(repo_dir, self.repo, c1, store=commit_store, repo_id=11)

            dup_ids = [
                "dup_mod.dup_fn",
                "dup_mod.Box.m",
                "dup_mod.dup_caller",
                "api.public_dup",
                "api.PublicBox.m",
                "pkg.pkg_dup",
                "app.public_dup",
                "app.pkg_dup",
            ]
            dup_diff = dedent("""\
                diff --git a/dup_mod.py b/dup_mod.py
                --- a/dup_mod.py
                +++ b/dup_mod.py
                @@ -1,3 +1,3 @@
                 def dup_fn():
                -    return 1
                +    return 99
            """)
            old_dup = dedent(files["dup_mod.py"])
            new_dup = old_dup.replace("return 1", "return 99", 1)

            old_app = dedent(files["app.py"])
            new_app = old_app + "def use_dup():\n    return public_dup()\n"
            app_diff = dedent("""\
                diff --git a/app.py b/app.py
                --- a/app.py
                +++ b/app.py
                @@ -2,3 +2,5 @@
                 from api import public_dup, public_target
                 from pkg import pkg_dup
                +def use_dup():
                +    return public_dup()
            """)

            unique_diff = dedent("""\
                diff --git a/unique_mod.py b/unique_mod.py
                --- a/unique_mod.py
                +++ b/unique_mod.py
                @@ -1,2 +1,2 @@
                 def unique_target():
                -    return 42
                +    return 43
            """)
            old_unique = dedent(files["unique_mod.py"])
            new_unique = old_unique.replace("42", "43")

            for label, target_store in (("index_repository", direct_store), ("index_local_repository_commit", commit_store)):
                with self.subTest(indexer=label):
                    snap = target_store.get_snapshot(self.repo, c1, repo_id=11)
                    self.assertIsNotNone(snap)
                    symbols = {s.id: s for s in target_store.get_symbols(self.repo, snapshot=snap)}
                    self.assertEqual(set(symbols), {"unique_mod.unique_target", "unique_mod.unique_caller"})
                    for sym in symbols.values():
                        for forbidden in dup_ids:
                            self.assertNotIn(forbidden, sym.aliases)

                    for forbidden in ("dup_mod.dup_fn", "dup_mod.Box.m", "dup_mod.dup_caller"):
                        self.assertIsNone(target_store.get_symbol(self.repo, forbidden))

                    edges = target_store.get_edges(self.repo, commit_sha=c1)
                    self.assertEqual([(e.from_symbol, e.to_symbol) for e in edges], [("unique_mod.unique_caller", "unique_mod.unique_target")])

                    regions = target_store.get_regions(self.repo, version_sha=c1)
                    all_members = {m for r in regions for m in r.member_symbols}
                    all_callers = {c for r in regions for c in r.upstream_callers}
                    self.assertEqual(all_members, {"unique_mod.unique_target", "unique_mod.unique_caller"})
                    self.assertEqual(all_callers, set())

                    self.assertEqual(target_store.resolve_symbol_ids(self.repo, dup_ids, snapshot=snap), {})
                    resolved_unique = target_store.resolve_symbol_ids(
                        self.repo, ["api.public_target", "app.public_target", "api.public_dup"], snapshot=snap,
                    )
                    self.assertEqual({k: v.id for k, v in resolved_unique.items()}, {
                        "api.public_target": "unique_mod.unique_target",
                        "app.public_target": "unique_mod.unique_target",
                    })

                    self.assertEqual(
                        retrieve_context(
                            self.repo, ["dup_mod.py"], target_store, c1,
                            diff=dup_diff, sources={"dup_mod.py": (old_dup, new_dup)}, repo_id=11,
                        ).items,
                        (),
                    )
                    self.assertEqual(
                        retrieve_context(
                            self.repo, ["app.py"], target_store, c1,
                            diff=app_diff, sources={"app.py": (old_app, new_app)}, repo_id=11,
                        ).items,
                        (),
                    )
                    unique_ctx = retrieve_context(
                        self.repo, ["unique_mod.py"], target_store, c1,
                        diff=unique_diff, sources={"unique_mod.py": (old_unique, new_unique)}, repo_id=11,
                    )
                    self.assertEqual([item.symbol_id for item in unique_ctx.items], ["unique_mod.unique_caller"])

    def test_committed_symlink_is_skipped_without_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            (repo_dir / "good.py").write_text("def clean():\n    return 1\n", encoding="utf-8")
            (repo_dir / "bad_link.py").symlink_to("/etc/passwd")
            _git(repo_dir, "add", "good.py", "bad_link.py")
            _git(repo_dir, "commit", "-m", "with symlink")
            c1 = _git(repo_dir, "rev-parse", "HEAD")

            index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo)], ["good.clean"])

    def test_unsafe_archive_members_truncated_streams_and_process_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            c1 = _commit_files(repo_dir, {"ok.py": "def ok():\n    pass\n"}, "ok")
            ok_sha = _git(repo_dir, "rev-parse", f"{c1}:ok.py")
            ok_bytes = b"def ok():\n    pass\n"
            valid_ls = _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "ok.py")
            valid_cat = _cat_file_entry(ok_sha, ok_bytes)

            def mock_popen(stdout_bytes: bytes, wait_side_effect=None, returncode: int = 0):
                proc = MagicMock()
                proc.__enter__.return_value = proc
                proc.__exit__.return_value = False
                proc.stdout = io.BytesIO(stdout_bytes)
                proc.stdin = io.BytesIO()
                if wait_side_effect is not None:
                    proc.wait.side_effect = wait_side_effect
                else:
                    proc.wait.return_value = returncode
                return proc

            real_popen = subprocess.Popen

            def git_popen(ls_proc, cat_proc=None):
                def _factory(cmd, *args, **kwargs):
                    argv = list(cmd)
                    if argv[:2] == ["git", "ls-tree"]:
                        return ls_proc
                    if argv[:2] == ["git", "cat-file"]:
                        if cat_proc is None:
                            raise AssertionError("cat-file should not be called")
                        return cat_proc
                    return real_popen(cmd, *args, **kwargs)
                return _factory

            # Bad ls-tree records and unsafe paths
            bad_ls_streams = [
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "../escape.py"),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "pkg\\escape.py"),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "/abs.py"),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "."),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "./ok.py"),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), ".git/config.py"),
                _ls_tree_record("100644", "blob", ok_sha, len(ok_bytes), "sub/.git/hook.py"),
                _ls_tree_record("100644", "blob", ok_sha, 5, "../escape.txt"),
                _ls_tree_record("100644", "blob", ok_sha, -1, "neg.py"),
                _ls_tree_record("100644", "blob", ok_sha, "-", "dash.py"),
                _ls_tree_record("100644", "blob", "not-a-sha", 5, "ok.py"),
                b"100644 blob " + ok_sha.encode("ascii") + b" 5 ok.py\x00",  # missing tab
                b"100644 blob " + ok_sha.encode("ascii") + b"\tok.py\x00",     # missing size
                valid_ls + valid_ls,  # duplicate path in ls-tree
                valid_ls[:-1],  # truncated before NUL terminator
            ]
            for ls_bytes in bad_ls_streams:
                ls_proc = mock_popen(ls_bytes)
                with self.subTest(ls_bytes=ls_bytes):
                    with patch.object(subprocess, "Popen", side_effect=git_popen(ls_proc)):
                        with self.assertRaises(ValueError):
                            index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
                    ls_proc.kill.assert_called()

            # Non-zero exit code & timeout from git ls-tree
            ls_err = mock_popen(valid_ls, returncode=128)
            with patch.object(subprocess, "Popen", side_effect=git_popen(ls_err)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            ls_err.wait.assert_called_with(timeout=30)
            ls_err.kill.assert_called()

            ls_timeout = mock_popen(valid_ls, wait_side_effect=subprocess.TimeoutExpired("git", 30))
            with patch.object(subprocess, "Popen", side_effect=git_popen(ls_timeout)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            ls_timeout.wait.assert_called_with(timeout=30)
            ls_timeout.kill.assert_called()

            # Bad cat-file --batch streams: truncated payload, header mismatch, missing delimiter, trailing garbage
            other_sha = "b" * 40
            bad_cat_streams = [
                f"{ok_sha} blob {len(ok_bytes)}\n".encode("ascii") + ok_bytes[:5],  # truncated payload
                f"{ok_sha} blob {len(ok_bytes)}\n".encode("ascii") + ok_bytes,      # missing trailing \n
                f"{ok_sha} blob {len(ok_bytes)}\n".encode("ascii") + ok_bytes + b"X",  # bad delimiter
                valid_cat + b"extra",                                               # trailing garbage
                f"{other_sha} blob {len(ok_bytes)}\n".encode("ascii") + ok_bytes + b"\n",  # wrong sha
                f"{ok_sha} commit {len(ok_bytes)}\n".encode("ascii") + ok_bytes + b"\n",   # wrong type
                f"{ok_sha} blob {len(ok_bytes) + 1}\n".encode("ascii") + ok_bytes + b"\n", # wrong size
                f"{ok_sha} missing\n".encode("ascii"),
                b"truncated-header-without-newline",
            ]
            for cat_bytes in bad_cat_streams:
                ls_proc = mock_popen(valid_ls)
                cat_proc = mock_popen(cat_bytes)
                with self.subTest(cat_bytes=cat_bytes):
                    with patch.object(subprocess, "Popen", side_effect=git_popen(ls_proc, cat_proc)):
                        with self.assertRaises(ValueError):
                            index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
                    cat_proc.kill.assert_called()

            # cat-file --batch non-zero exit code & timeout
            cat_err = mock_popen(valid_cat, returncode=1)
            with patch.object(subprocess, "Popen", side_effect=git_popen(mock_popen(valid_ls), cat_err)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            cat_err.wait.assert_called_with(timeout=30)
            cat_err.kill.assert_called()

            cat_timeout = mock_popen(valid_cat, wait_side_effect=subprocess.TimeoutExpired("git", 30))
            with patch.object(subprocess, "Popen", side_effect=git_popen(mock_popen(valid_ls), cat_timeout)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            cat_timeout.wait.assert_called_with(timeout=30)
            cat_timeout.kill.assert_called()

            # Tree, symlink (120000), and submodule (160000) skipped cleanly alongside executable regular .py (100755)
            mod_bytes = b"def safe():\n    return 1\n"
            mod_sha = "c" * 40
            mixed_ls = b"".join([
                _ls_tree_record("040000", "tree", "d" * 40, "-", "pkg"),
                _ls_tree_record("120000", "blob", "e" * 40, 10, "pkg/link.py"),
                _ls_tree_record("160000", "commit", "f" * 40, "-", "deps/submod"),
                _ls_tree_record("100755", "blob", mod_sha, len(mod_bytes), "pkg/mod.py"),
            ])
            mixed_cat = _cat_file_entry(mod_sha, mod_bytes)
            ls_ok = mock_popen(mixed_ls, returncode=0)
            cat_ok = mock_popen(mixed_cat, returncode=0)
            with patch.object(subprocess, "Popen", side_effect=git_popen(ls_ok, cat_ok)):
                index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            ls_ok.wait.assert_called_with(timeout=30)
            cat_ok.wait.assert_called_with(timeout=30)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo)], ["pkg.mod.safe"])

            # Empty commit tree succeeds without invoking cat-file
            empty_ls = mock_popen(b"", returncode=0)
            with patch.object(subprocess, "Popen", side_effect=git_popen(empty_ls, None)):
                res_empty = index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            self.assertEqual(res_empty["symbols_count"], 0)
            self.assertEqual(self.store.get_symbols(self.repo), [])

            # Oversized cat-file --batch stream exceeds MAX_PYTHON_BYTES + len(py_entries) * 128 + 65536
            oversized_payload = b"x" * (65536 + 200)
            oversized_cat = mock_popen(
                f"{ok_sha} blob {len(oversized_payload)}\n".encode("ascii") + oversized_payload + b"\n"
            )
            with patch.object(indexer, "MAX_PYTHON_BYTES", 100):
                with patch.object(
                    subprocess,
                    "Popen",
                    side_effect=git_popen(
                        mock_popen(_ls_tree_record("100644", "blob", ok_sha, 10, "ok.py")),
                        oversized_cat,
                    ),
                ):
                    with self.assertRaises(ValueError):
                        index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            oversized_cat.kill.assert_called()

            # High file count (>64KB stdin) feeds cat-file without pipe deadlock
            many_files = {f"m/f_{i:04d}.py": f"def fn_{i}():\n    return {i}\n" for i in range(1800)}
            c_many = _commit_files(repo_dir, many_files, "many files")
            res_many = index_local_repository_commit(repo_dir, self.repo, c_many, store=self.store)
            self.assertEqual(res_many["symbols_count"], 1801)

    def test_invalid_root_and_non_commit_sha_fail_without_bumping_epoch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_dir = tmp_path / "repo"
            repo_dir.mkdir()
            _init_repo(repo_dir)
            c1 = _commit_files(repo_dir, {"mod.py": "def fn():\n    return 1\n"}, "c1")
            tree_sha = _git(repo_dir, "rev-parse", f"{c1}^{{tree}}")
            blob_sha = _git(repo_dir, "rev-parse", f"{c1}:mod.py")
            _git(repo_dir, "tag", "-a", "v1", "-m", "annotated tag", c1)
            tag_sha = _git(repo_dir, "rev-parse", "v1")
            plain_file = tmp_path / "not_a_dir.txt"
            plain_file.write_text("hi", encoding="utf-8")

            with patch.object(self.store, "begin_activation", wraps=self.store.begin_activation) as spy_begin:
                for bad_root, bad_sha in [
                    (tmp_path / "missing", c1),
                    (plain_file, c1),
                    ("", c1),
                    (repo_dir, "HEAD"),
                    (repo_dir, c1[:7]),
                    (repo_dir, "z" * 40),
                    (repo_dir, "0" * 40),
                    (repo_dir, tree_sha),
                    (repo_dir, blob_sha),
                    (repo_dir, tag_sha),
                ]:
                    with self.subTest(bad_root=bad_root, bad_sha=bad_sha):
                        with self.assertRaises(ValueError):
                            index_local_repository_commit(bad_root, self.repo, bad_sha, store=self.store)
                spy_begin.assert_not_called()
            self.assertIsNone(self.db.sot_active.find_one({"_id": self.repo}))

    def test_inherited_git_env_vars_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_a = tmp_path / "repo_a"
            repo_b = tmp_path / "repo_b"
            plain_dir = tmp_path / "plain_dir"
            repo_a.mkdir()
            repo_b.mkdir()
            plain_dir.mkdir()

            _init_repo(repo_a)
            _init_repo(repo_b)
            c1 = _commit_files(repo_a, {"a_mod.py": "def from_a():\n    return 1\n"}, "a1")
            _commit_files(repo_b, {"b_mod.py": "def from_b():\n    return 2\n"}, "b1")

            # Inherited GIT_DIR pointing to repo_a must NOT allow plain_dir or repo_b to index c1
            with patch.dict(
                os.environ,
                {
                    "GIT_DIR": str(repo_a / ".git"),
                    "GIT_WORK_TREE": str(repo_a),
                    "GIT_INDEX_FILE": str(repo_a / ".git" / "index"),
                },
            ):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(plain_dir, self.repo, c1, store=self.store)
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_b, self.repo, c1, store=self.store)

            # Inherited GIT_DIR pointing to repo_b must NOT break indexing c1 from repo_a
            with patch.dict(
                os.environ,
                {
                    "GIT_DIR": str(repo_b / ".git"),
                    "GIT_WORK_TREE": str(repo_b),
                    "GIT_INDEX_FILE": str(repo_b / ".git" / "index"),
                },
            ):
                index_local_repository_commit(repo_a, self.repo, c1, store=self.store)
                self.assertEqual([s.id for s in self.store.get_symbols(self.repo)], ["a_mod.from_a"])


if __name__ == "__main__":
    unittest.main()
