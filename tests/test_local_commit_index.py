from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from textwrap import dedent
import unittest
from unittest.mock import MagicMock, patch

import mongomock

from arch.sot import SourceOfTruthStore, indexer
from arch.sot.indexer import index_local_repository_commit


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


def _build_tar_bytes(entries: list[tuple[str, bytes, bytes, int | None]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as archive:
        for name, content, kind, size_override in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.size = len(content) if size_override is None else size_override
            archive.addfile(info, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
    return buf.getvalue()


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

            # Total streamed tar bytes bounded by MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES
            c2 = _commit_files(repo_dir, {"assets/bigger.bin": b"y" * 5000}, "bigger blob")
            with patch.object(indexer, "MAX_EXTRACTED_BYTES", 6000), patch.object(indexer, "MAX_ARCHIVE_BYTES", 100):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c2, store=self.store)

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

            def mock_popen(stream_bytes: bytes, wait_side_effect=None, returncode: int = 0):
                proc = MagicMock()
                proc.__enter__.return_value = proc
                proc.__exit__.return_value = False
                proc.stdout = io.BytesIO(stream_bytes)
                if wait_side_effect is not None:
                    proc.wait.side_effect = wait_side_effect
                else:
                    proc.wait.return_value = returncode
                return proc

            real_popen = subprocess.Popen

            def archive_popen(mock_proc):
                def _factory(cmd, *args, **kwargs):
                    if list(cmd)[:2] == ["git", "archive"]:
                        return mock_proc
                    return real_popen(cmd, *args, **kwargs)
                return _factory

            bad_streams = [
                _build_tar_bytes([("../escape.py", b"x = 1\n", tarfile.REGTYPE, None)]),
                _build_tar_bytes([("pkg\\escape.py", b"x = 1\n", tarfile.REGTYPE, None)]),
                _build_tar_bytes([("/abs.py", b"x = 1\n", tarfile.REGTYPE, None)]),
                _build_tar_bytes([(".", b"x = 1\n", tarfile.REGTYPE, None)]),
                _build_tar_bytes([("ok.py", b"x = 1\n", tarfile.REGTYPE, None)])[:600],  # truncated mid-file
                _build_tar_bytes([("ok.py", b"x = 1\n", tarfile.REGTYPE, None)])[:200],  # truncated header
            ]
            for payload in bad_streams:
                proc = mock_popen(payload)
                with patch.object(subprocess, "Popen", side_effect=archive_popen(proc)):
                    with self.assertRaises(ValueError):
                        index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
                proc.kill.assert_called()

            # Negative member size is rejected
            bad_member = tarfile.TarInfo("neg.py")
            bad_member.type = tarfile.REGTYPE
            bad_member.size = -1
            proc_neg = mock_popen(b"")
            with patch.object(subprocess, "Popen", side_effect=archive_popen(proc_neg)):
                with patch.object(tarfile, "open") as mock_tar_open:
                    mock_tar = MagicMock()
                    mock_tar.__enter__.return_value = mock_tar
                    mock_tar.__exit__.return_value = False
                    mock_tar.__iter__.return_value = iter([bad_member])
                    mock_tar_open.return_value = mock_tar
                    with self.assertRaises(ValueError):
                        index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            proc_neg.kill.assert_called()

            # Non-zero exit code from git archive
            valid_tar = _build_tar_bytes([("ok.py", b"def ok(): pass\n", tarfile.REGTYPE, None)])
            proc_err = mock_popen(valid_tar, returncode=128)
            with patch.object(subprocess, "Popen", side_effect=archive_popen(proc_err)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            proc_err.wait.assert_called_with(timeout=30)
            proc_err.kill.assert_called()

            # Timeout on process.wait(timeout=30)
            proc_timeout = mock_popen(valid_tar, wait_side_effect=subprocess.TimeoutExpired("git", 30))
            with patch.object(subprocess, "Popen", side_effect=archive_popen(proc_timeout)):
                with self.assertRaises(ValueError):
                    index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            proc_timeout.wait.assert_called_with(timeout=30)
            proc_timeout.kill.assert_called()

            # pax_global_header + dir + symlink skipped cleanly alongside regular .py
            mixed_tar = _build_tar_bytes([
                ("pax_global_header", b"", tarfile.XGLTYPE, 0),
                ("pkg", b"", tarfile.DIRTYPE, 0),
                ("pkg/link.py", b"", tarfile.SYMTYPE, 0),
                ("pkg/mod.py", b"def safe():\n    return 1\n", tarfile.REGTYPE, None),
            ])
            proc_ok = mock_popen(mixed_tar, returncode=0)
            with patch.object(subprocess, "Popen", side_effect=archive_popen(proc_ok)):
                index_local_repository_commit(repo_dir, self.repo, c1, store=self.store)
            proc_ok.wait.assert_called_with(timeout=30)
            self.assertEqual([s.id for s in self.store.get_symbols(self.repo)], ["pkg.mod.safe"])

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
