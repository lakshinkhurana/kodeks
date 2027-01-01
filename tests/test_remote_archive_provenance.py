from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import tarfile
import unittest
from unittest.mock import patch
import zlib

import httpx
import mongomock

from arch.sot import SourceOfTruthStore, indexer
from arch.sot.indexer import index_remote_repository_tarball


def _git_blob_sha(content: bytes) -> str:
    return hashlib.sha1(f"blob {len(content)}\0".encode("ascii") + content).hexdigest()


def _tar_gz_bytes(entries: list[tuple[str, bytes, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, content, kind in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.size = len(content) if kind == tarfile.REGTYPE else 0
            archive.addfile(info, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
    return buf.getvalue()


class RemoteArchiveProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().test
        self.store = SourceOfTruthStore(db=self.db)
        self.owner = "owner"
        self.repo_name = "repo"
        self.repository = f"{self.owner}/{self.repo_name}"
        self.token = "ghs_test_token"
        self.c1 = "1" * 40
        self.c2 = "2" * 40
        self.t1 = "a" * 40
        self.t2 = "b" * 40

    def _seed_c1(self) -> None:
        mod_a = b"def v1():\n    return 1\n"
        self._run_remote(
            self.c1,
            self.t1,
            [{"path": "mod.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_a)}],
            [("owner-repo-c1/mod.py", mod_a, tarfile.REGTYPE)],
            activate=True,
        )

    def _run_remote(
        self,
        commit_sha: str,
        tree_sha: str,
        tree_entries: list[dict],
        tar_entries: list[tuple[str, bytes, bytes]],
        *,
        commit_payload: dict | None = None,
        tree_payload: dict | None = None,
        commit_headers: dict[str, str] | None = None,
        tree_headers: dict[str, str] | None = None,
        tar_headers: dict[str, str] | None = None,
        commit_status: int = 200,
        tree_status: int = 200,
        activate: bool = True,
        raw_commit_bytes: bytes | None = None,
        raw_tree_bytes: bytes | None = None,
    ):
        calls: list[tuple[str, dict]] = []
        c_body = raw_commit_bytes if raw_commit_bytes is not None else json.dumps(
            commit_payload if commit_payload is not None else {"sha": commit_sha, "tree": {"sha": tree_sha}}
        ).encode("utf-8")
        t_body = raw_tree_bytes if raw_tree_bytes is not None else json.dumps(
            tree_payload if tree_payload is not None else {"sha": tree_sha, "truncated": False, "tree": tree_entries}
        ).encode("utf-8")
        tar_bytes = _tar_gz_bytes(tar_entries)

        def _encode_body(body: bytes, hdrs: dict[str, str] | None) -> bytes:
            enc = (hdrs or {}).get("content-encoding", "identity").lower()
            if enc == "gzip":
                return gzip.compress(body)
            if enc == "deflate":
                return zlib.compress(body)
            return body

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path.endswith(f"/git/commits/{commit_sha}"):
                return httpx.Response(
                    commit_status,
                    content=_encode_body(c_body, commit_headers),
                    headers={"content-encoding": "identity", **(commit_headers or {})},
                )
            if path.endswith(f"/git/trees/{tree_sha}"):
                return httpx.Response(
                    tree_status,
                    content=_encode_body(t_body, tree_headers),
                    headers={"content-encoding": "identity", **(tree_headers or {})},
                )
            if path.endswith(f"/tarball/{commit_sha}"):
                return httpx.Response(
                    200,
                    content=_encode_body(tar_bytes, tar_headers),
                    headers={"content-encoding": "identity", **(tar_headers or {})},
                )
            raise AssertionError(f"Unexpected request URL: {req.url}")

        @contextlib.contextmanager
        def fake_stream(method: str, url: str, **kwargs):
            calls.append((url, kwargs))
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                with client.stream(method, url, headers=kwargs.get("headers")) as resp:
                    yield resp

        with patch.object(httpx, "stream", fake_stream):
            res = index_remote_repository_tarball(
                self.token,
                self.owner,
                self.repo_name,
                commit_sha=commit_sha,
                store=self.store,
                repo_id=5,
                activate=activate,
            )
        return res, calls

    def test_valid_commit_sha_verifies_tree_and_blob_sha_for_activate_true_and_false(self):
        pkg_init = b"from .core import run as entry\n"
        pkg_core = b"def run():\n    return 10\n"
        script_py = b"#!/usr/bin/env python3\ndef cli():\n    return 2\n"
        readme = b"# Readme\n"
        entries = [
            {"path": "pkg", "mode": "040000", "type": "tree", "sha": "f" * 40},
            {"path": "pkg/__init__.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(pkg_init)},
            {"path": "pkg/core.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(pkg_core)},
            {"path": "script.py", "mode": "100755", "type": "blob", "sha": _git_blob_sha(script_py).upper()},
            {"path": "README.md", "mode": "100644", "type": "blob", "sha": _git_blob_sha(readme)},
        ]
        tar_entries = [
            ("owner-repo-111", b"", tarfile.DIRTYPE),
            ("owner-repo-111/pkg", b"", tarfile.DIRTYPE),
            ("owner-repo-111/pkg/__init__.py", pkg_init, tarfile.REGTYPE),
            ("owner-repo-111/pkg/core.py", pkg_core, tarfile.REGTYPE),
            ("owner-repo-111/script.py", script_py, tarfile.REGTYPE),
            ("owner-repo-111/README.md", b"ignored content mismatch on non-py", tarfile.REGTYPE),
        ]

        res1, calls1 = self._run_remote(self.c1.upper(), self.t1.upper(), entries, tar_entries, activate=True)
        self.assertEqual(res1["commit_sha"], self.c1.upper())
        self.assertEqual(
            [url for url, _ in calls1],
            [
                f"https://api.github.com/repos/owner/repo/git/commits/{self.c1.upper()}",
                f"https://api.github.com/repos/owner/repo/git/trees/{self.t1.upper()}?recursive=1",
                f"https://api.github.com/repos/owner/repo/tarball/{self.c1.upper()}",
            ],
        )
        for _, kw in calls1[:2]:
            self.assertFalse(kw.get("follow_redirects"))
            self.assertEqual(kw.get("timeout"), 30.0)
            self.assertEqual(kw["headers"]["Accept"], "application/vnd.github+json")
            self.assertEqual(kw["headers"]["Accept-Encoding"], "identity")
            self.assertEqual(kw["headers"]["Authorization"], f"Bearer {self.token}")
            self.assertEqual(kw["headers"]["X-GitHub-Api-Version"], "2022-11-28")

        active = self.store.get_snapshot(self.repository)
        self.assertIsNotNone(active)
        self.assertEqual(active.commit_sha, self.c1.upper())
        symbols1 = {s.id: s for s in self.store.get_symbols(self.repository)}
        self.assertEqual(set(symbols1), {"pkg.core.run", "script.cli"})
        self.assertEqual(symbols1["pkg.core.run"].aliases, ["pkg.entry"])

        # activate=False stages c2 without moving sot_active away from c1
        pkg_core_v2 = b"def run():\n    return 20\n"
        entries2 = [
            {"path": "pkg/__init__.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(pkg_init)},
            {"path": "pkg/core.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(pkg_core_v2)},
        ]
        tar_entries2 = [
            ("owner-repo-222/pkg/__init__.py", pkg_init, tarfile.REGTYPE),
            ("owner-repo-222/pkg/core.py", pkg_core_v2, tarfile.REGTYPE),
        ]
        self._run_remote(self.c2, self.t2, entries2, tar_entries2, activate=False)
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1.upper())
        c2_snap = self.store.get_snapshot(self.repository, self.c2, repo_id=5)
        self.assertIsNotNone(c2_snap)
        self.assertEqual([s.id for s in self.store.get_symbols(self.repository, snapshot=c2_snap)], ["pkg.core.run"])

    def test_truncated_tree_is_rejected_without_creating_or_activating_snapshot(self):
        self._seed_c1()
        mod_b = b"def v2():\n    return 2\n"
        for bad_truncated in (True, None, "false"):
            with self.subTest(truncated=bad_truncated):
                with self.assertRaises(ValueError):
                    self._run_remote(
                        self.c2,
                        self.t2,
                        [{"path": "mod.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_b)}],
                        [("owner-repo-c2/mod.py", mod_b, tarfile.REGTYPE)],
                        tree_payload={
                            "sha": self.t2,
                            "truncated": bad_truncated,
                            "tree": [{"path": "mod.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_b)}],
                        },
                    )
                self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
                self.assertIsNone(self.store.get_snapshot(self.repository, self.c2))
                self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

    def test_export_ignore_missing_py_rejected_without_snapshot(self):
        self._seed_c1()
        mod_a = b"def keep():\n    return 1\n"
        mod_ignored = b"def ignored():\n    return 2\n"
        with self.assertRaises(ValueError):
            self._run_remote(
                self.c2,
                self.t2,
                [
                    {"path": "keep.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_a)},
                    {"path": "ignored.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_ignored)},
                ],
                [("owner-repo-c2/keep.py", mod_a, tarfile.REGTYPE)],
            )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
        self.assertIsNone(self.store.get_snapshot(self.repository, self.c2))
        self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

    def test_export_subst_or_content_mismatch_rejected_without_snapshot(self):
        self._seed_c1()
        raw = b'MARKER = "$Format:%H$"\ndef fn():\n    return MARKER\n'
        expanded = raw.replace(b"$Format:%H$", self.c2.encode("ascii"))
        with self.assertRaises(ValueError):
            self._run_remote(
                self.c2,
                self.t2,
                [{"path": "mod.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(raw)}],
                [("owner-repo-c2/mod.py", expanded, tarfile.REGTYPE)],
            )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
        self.assertIsNone(self.store.get_snapshot(self.repository, self.c2))
        self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

    def test_extra_or_duplicate_py_in_tarball_rejected_without_snapshot(self):
        self._seed_c1()
        mod_a = b"def keep():\n    return 1\n"
        extra = b"def injected():\n    return 9\n"
        for tar_entries in (
            [
                ("owner-repo-c2/keep.py", mod_a, tarfile.REGTYPE),
                ("owner-repo-c2/extra.py", extra, tarfile.REGTYPE),
            ],
            [
                ("owner-repo-c2/keep.py", mod_a, tarfile.REGTYPE),
                ("owner-repo-c2/keep.py", extra, tarfile.REGTYPE),
            ],
        ):
            with self.subTest(tar_entries=len(tar_entries)):
                with self.assertRaises(ValueError):
                    self._run_remote(
                        self.c2,
                        self.t2,
                        [{"path": "keep.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(mod_a)}],
                        tar_entries,
                    )
                self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
                self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

    def test_sha_mismatch_oversized_json_bad_encoding_redirect_and_bad_tree_entries_rejected(self):
        self._seed_c1()
        mod = b"def ok():\n    return 1\n"
        mod_sha = _git_blob_sha(mod)
        valid_tree = [{"path": "ok.py", "mode": "100644", "type": "blob", "sha": mod_sha}]
        valid_tar = [("owner-repo-c2/ok.py", mod, tarfile.REGTYPE)]

        cases = [
            {"commit_payload": {"sha": "9" * 40, "tree": {"sha": self.t2}}},
            {"commit_payload": {"sha": self.c2, "tree": {"sha": "bad"}}},
            {"tree_payload": {"sha": "9" * 40, "truncated": False, "tree": valid_tree}},
            {"commit_headers": {"content-encoding": "gzip"}},
            {"tree_headers": {"content-encoding": "deflate"}},
            {"tar_headers": {"content-encoding": "gzip"}},
            {"commit_status": 302},
            {"tree_status": 302},
            {"tree_payload": {"sha": self.t2, "truncated": False, "tree": [{"path": "../evil.py", "mode": "100644", "type": "blob", "sha": mod_sha}]}},
            {"tree_payload": {"sha": self.t2, "truncated": False, "tree": [{"path": ".git/evil.py", "mode": "100644", "type": "blob", "sha": mod_sha}]}},
            {"tree_payload": {"sha": self.t2, "truncated": False, "tree": [{"path": "ok.py", "mode": "100644", "type": "blob", "sha": "not-hex"}]}},
        ]
        for idx, kwargs in enumerate(cases):
            with self.subTest(case=idx, kwargs=kwargs):
                with self.assertRaises(ValueError):
                    self._run_remote(self.c2, self.t2, valid_tree, valid_tar, **kwargs)
                self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
                self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

        # Oversized JSON response (> MAX_ARCHIVE_BYTES) rejected
        with patch.object(indexer, "MAX_ARCHIVE_BYTES", 64):
            with self.assertRaises(ValueError):
                self._run_remote(
                    self.c2,
                    self.t2,
                    valid_tree,
                    valid_tar,
                    raw_commit_bytes=b'{"sha":"' + self.c2.encode("ascii") + b'","pad":"' + b"x" * 100 + b'"}',
                )
            with self.assertRaises(ValueError):
                self._run_remote(
                    self.c2,
                    self.t2,
                    valid_tree,
                    valid_tar,
                    raw_tree_bytes=b'{"sha":"' + self.t2.encode("ascii") + b'","truncated":false,"pad":"' + b"x" * 100 + b'"}',
                )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)

    def test_mode_120000_py_symlink_in_tree_and_tarball_handled_safely_without_activating(self):
        self._seed_c1()
        good = b"def clean():\n    return 1\n"
        tree_with_symlink = [
            {"path": "good.py", "mode": "100644", "type": "blob", "sha": _git_blob_sha(good)},
            {"path": "link.py", "mode": "120000", "type": "blob", "sha": _git_blob_sha(b"/etc/passwd")},
        ]

        # 1. Tarball includes SYMTYPE member for link.py -> rejected safely without activating
        with self.assertRaises(ValueError):
            self._run_remote(
                self.c2,
                self.t2,
                tree_with_symlink,
                [
                    ("owner-repo-c2/good.py", good, tarfile.REGTYPE),
                    ("owner-repo-c2/link.py", b"", tarfile.SYMTYPE),
                ],
            )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
        self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

        # 2. Tampered tarball substitutes REGTYPE for mode 120000 symlink -> rejected via tree mismatch
        with self.assertRaises(ValueError):
            self._run_remote(
                self.c2,
                self.t2,
                tree_with_symlink,
                [
                    ("owner-repo-c2/good.py", good, tarfile.REGTYPE),
                    ("owner-repo-c2/link.py", b"def evil():\n    return 9\n", tarfile.REGTYPE),
                ],
            )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c1)
        self.assertEqual(self.db.sot_snapshots.count_documents({"repository": self.repository, "commit_sha": self.c2}), 0)

        # 3. Tarball omits symlink and includes only regular .py -> succeeds indexing only regular .py
        self._run_remote(
            self.c2,
            self.t2,
            tree_with_symlink,
            [("owner-repo-c2/good.py", good, tarfile.REGTYPE)],
            activate=True,
        )
        self.assertEqual(self.store.get_snapshot(self.repository).commit_sha, self.c2)
        self.assertEqual([s.id for s in self.store.get_symbols(self.repository)], ["good.clean"])


if __name__ == "__main__":
    unittest.main()
