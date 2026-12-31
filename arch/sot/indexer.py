"""Deterministic AST repository indexer for the Source of Truth."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import threading
from typing import Any, Callable

from arch.graph import (
    analyze_file,
    build_global_graph,
    build_registry,
    get_python_files,
    resolve_aliases,
)
from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    Provenance,
    SymbolFact,
)
from arch.sot.store import SourceOfTruthStore, get_default_store

logger = logging.getLogger(__name__)


def _resolve_commit_sha(root: Path, commit_sha: str) -> str:
    if commit_sha == "HEAD":
        try:
            import subprocess
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            pass
    return commit_sha


def index_repository(
    root_dir: str | Path,
    repository: str,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
    repo_id: int | None = None,
    *,
    activate: bool = True,
    activation_allowed: Callable[[], bool] | None = None,
    _write_epoch: int | None = None,
) -> dict[str, Any]:
    """Indexes AST facts, call edges, and dependency regions into the Source of Truth."""
    root = Path(root_dir).resolve()
    target_store = store if store is not None else get_default_store(repository)
    commit_sha = _resolve_commit_sha(root, commit_sha)
    if activate and _write_epoch is None:
        _write_epoch = target_store.begin_activation(repository)
    files = get_python_files(root)

    raw_functions: list[dict[str, Any]] = []
    symbol_facts: list[SymbolFact] = []
    modules = []

    for filepath in files:
        if (module := analyze_file(filepath, root)) is None:
            continue
        modules.append({key: module[key] for key in ("classes", "exports")})
        raw_functions.extend(module["functions"])
        for f in module["functions"]:
            f.pop("source", None)
            fact = SymbolFact(
                id=f["id"],
                repository=repository,
                module=f["module"],
                name=f["name"],
                qualname=f["qualname"],
                class_name=f.get("class_name"),
                file=f["file"],
                rel_file=f.get("rel_file", f["file"]),
                start_line=f["start_line"],
                end_line=f["end_line"],
                ast_hash=f["ast_hash"],
                docstring=f.get("docstring"),
                parameters=f.get("parameters", []),
                return_type=f.get("return_type"),
                decorators=f.get("decorators", []),
                is_async=f.get("is_async", False),
                provenance=Provenance(source="ast", commit_sha=commit_sha, verified=True),
            )
            symbol_facts.append(fact)

    # Populate static aliases and build call graph edges
    registry = build_registry(raw_functions, modules=modules)
    aliases_by_id = resolve_aliases(raw_functions, registry)
    symbol_facts = [fact for fact in symbol_facts if fact.id in registry["by_id"]]
    for fact in symbol_facts:
        fact.aliases = aliases_by_id.get(fact.id, [])

    raw_edges = build_global_graph(raw_functions, registry)
    relative_paths = {f["id"]: f["rel_file"] for f in raw_functions}
    edges: list[DependencyEdge] = []
    callers_by_callee: dict[str, set[str]] = defaultdict(set)

    for e in raw_edges:
        if e["from"] not in registry["by_id"] or e["to"] not in registry["by_id"]:
            continue
        edge_id = f"{repository}:edge:{e['from']}->{e['to']}:{e['line']}:{e['column']}"
        callers_by_callee[e["to"]].add(e["from"])
        call_site = {
            "file": relative_paths[e["from"]],
            "expression": e["call"],
            **{
                key: e[key]
                for key in (
                    "line",
                    "column",
                    "keywords",
                    "positional_count",
                    "starred",
                    "result_keys",
                    "usage",
                    "awaited",
                    "confidence",
                )
            },
        }
        if "delivery" in e:
            call_site["delivery"] = e["delivery"]
        edges.append(
            DependencyEdge(
                id=edge_id,
                repository=repository,
                from_symbol=e["from"],
                to_symbol=e["to"],
                call_site=call_site,
                commit_sha=commit_sha,
            )
        )

    # Cluster into versioned dependency regions
    module_clusters: dict[str, list[str]] = defaultdict(list)
    for s in symbol_facts:
        parts = s.module.split(".")
        cluster = ".".join(parts[:2]) if len(parts) >= 2 else parts[0]
        module_clusters[cluster].append(s.id)

    regions: list[DependencyRegion] = []
    for cluster_name, member_syms in module_clusters.items():
        member_set = set(member_syms)
        external_callers: set[str] = set()
        for m in member_syms:
            for caller in callers_by_callee.get(m, set()):
                if caller not in member_set:
                    external_callers.add(caller)

        region = DependencyRegion(
            id=f"{repository}:region:{cluster_name}:{commit_sha}",
            repository=repository,
            region_name=f"{cluster_name}_region",
            version_sha=commit_sha,
            root_modules=[cluster_name],
            member_symbols=member_syms,
            upstream_callers=sorted(external_callers),
        )
        regions.append(region)

    target_store.replace_snapshot(
        repository, commit_sha, symbol_facts, edges, regions, repo_id,
        activate=activate, activation_allowed=activation_allowed, write_epoch=_write_epoch,
    )

    from arch.sot.verifier import record_candidate_hypothesis
    if symbol_facts:
        record_candidate_hypothesis(
            repository=repository,
            rule_statement=f"Repository {repository} organizes {len(symbol_facts)} symbols across {len(regions)} architectural regions.",
            category="architecture",
            evidence_files=[s.rel_file for s in symbol_facts[:5] if s.rel_file],
            commit_sha=commit_sha,
            store=target_store,
        )

    return {
        "repository": repository,
        "files_scanned": len(files),
        "symbols_count": len(symbol_facts),
        "edges_count": len(edges),
        "regions_count": len(regions),
        "hypotheses_count": len(target_store.get_hypotheses(repository)),
        "commit_sha": commit_sha,
        "storage_path": str(target_store.storage_path) if target_store.storage_path else None,
    }


MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_BYTES = 80 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 10_000
MAX_PYTHON_BYTES = 4 * 1024 * 1024


_HEX_40_RE = re.compile(r"[0-9a-fA-F]{40}")


class _BoundedReader:
    """Stream wrapper enforcing an upper bound on expanded archive bytes read."""

    def __init__(self, source: Any, max_bytes: int):
        self.source = source
        self.remaining = max_bytes

    def _read_bounded(self, reader: Callable[[int], bytes], size: int = -1) -> bytes:
        if size == 0:
            return b""
        limit = max(0, self.remaining) + 1
        to_read = limit if size is None or size < 0 else min(size, limit)
        data = reader(to_read)
        if len(data) > self.remaining:
            raise ValueError("Archive exceeds expanded limit")
        self.remaining -= len(data)
        return data

    def read(self, size: int = -1) -> bytes:
        return self._read_bounded(self.source.read, size)

    def readline(self, size: int = -1) -> bytes:
        return self._read_bounded(self.source.readline, size)


def _validate_rel_posix_path(rel_path: str, *, error_msg: str = "Invalid commit member") -> PurePosixPath:
    if not rel_path or "\\" in rel_path or "\x00" in rel_path or rel_path.startswith("/"):
        raise ValueError(error_msg)
    parts = rel_path.split("/")
    if any(part in ("", ".", "..", ".git") for part in parts):
        raise ValueError(error_msg)
    return PurePosixPath(*parts)


def _extract_tar_member(
    archive: tarfile.TarFile,
    member: tarfile.TarInfo,
    target: Path,
    *,
    compute_git_sha: bool = False,
) -> str | None:
    """Extract a regular-file tar member in 64KB chunks and reject truncated streams."""
    target.parent.mkdir(parents=True, exist_ok=True)
    source = archive.extractfile(member)
    if source is None:
        raise ValueError("Invalid archive member")
    hasher = hashlib.sha1(f"blob {member.size}\0".encode("ascii")) if compute_git_sha else None
    with source, target.open("wb") as dest:
        remaining = member.size
        while remaining > 0:
            chunk = source.read(min(65536, remaining))
            if not chunk:
                raise ValueError("Truncated archive member")
            dest.write(chunk)
            if hasher is not None:
                hasher.update(chunk)
            remaining -= len(chunk)
        if remaining != 0:
            raise ValueError("Truncated archive member")
    return hasher.hexdigest() if hasher is not None else None


def _sanitized_git_env() -> dict[str, str]:
    """Strip inherited GIT_* overrides so repository provenance comes solely from cwd."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def _list_commit_python_blobs(
    repo_root: Path,
    root_resolved: Path,
    commit_sha: str,
    git_env: dict[str, str],
) -> list[tuple[str, int, PurePosixPath]]:
    """List regular Python blobs from an immutable commit tree, ignoring gitattributes."""
    py_entries: list[tuple[str, int, PurePosixPath]] = []
    with subprocess.Popen(
        ["git", "ls-tree", "-r", "-l", "-z", "--full-tree", commit_sha],
        cwd=repo_root,
        env=git_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            if process.stdout is None:
                raise ValueError("Unable to read commit tree")
            bounded = _BoundedReader(process.stdout, MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES)
            buf = b""
            count = 0
            total = 0
            python_bytes = 0
            seen_paths: set[PurePosixPath] = set()
            while True:
                chunk = bounded.read(65536)
                if not chunk:
                    if buf:
                        raise ValueError("Malformed commit tree record")
                    break
                buf += chunk
                while (nul_idx := buf.find(b"\x00")) >= 0:
                    record = buf[:nul_idx]
                    buf = buf[nul_idx + 1 :]
                    count += 1
                    if count > MAX_ARCHIVE_MEMBERS:
                        raise ValueError("Commit tree exceeds member limit")
                    tab_idx = record.find(b"\t")
                    if tab_idx < 0:
                        raise ValueError("Malformed commit tree record")
                    try:
                        header = record[:tab_idx].decode("ascii")
                        rel_path = record[tab_idx + 1 :].decode("utf-8")
                    except UnicodeDecodeError as exc:
                        raise ValueError("Malformed commit tree record") from exc
                    fields = header.split()
                    if len(fields) != 4:
                        raise ValueError("Malformed commit tree record")
                    mode, obj_type, blob_sha, size_str = fields
                    if obj_type != "blob" or mode not in {"100644", "100755"}:
                        continue
                    if not _HEX_40_RE.fullmatch(blob_sha) or not re.fullmatch(r"-?[0-9]+", size_str):
                        raise ValueError("Malformed commit tree record")
                    blob_size = int(size_str)
                    if blob_size < 0:
                        raise ValueError("Invalid commit member")
                    rel = _validate_rel_posix_path(rel_path)
                    if rel in seen_paths:
                        raise ValueError("Duplicate commit member")
                    seen_paths.add(rel)
                    target_resolved = (root_resolved / Path(*rel.parts)).resolve()
                    if target_resolved == root_resolved or not target_resolved.is_relative_to(root_resolved):
                        raise ValueError("Invalid commit member")
                    total += blob_size
                    if total > MAX_EXTRACTED_BYTES:
                        raise ValueError("Archive exceeds extraction limit")
                    if rel.suffix != ".py":
                        continue
                    python_bytes += blob_size
                    if python_bytes > MAX_PYTHON_BYTES:
                        raise ValueError("Commit exceeds Python indexing budget")
                    py_entries.append((blob_sha.lower(), blob_size, rel))
            try:
                returncode = process.wait(timeout=30)
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Timed out listing the commit tree") from exc
            if returncode != 0:
                raise ValueError("Unable to list the commit tree")
        except BaseException:
            process.kill()
            raise
    return py_entries


def _extract_commit_blobs(
    repo_root: Path,
    root: Path,
    py_entries: list[tuple[str, int, PurePosixPath]],
    git_env: dict[str, str],
) -> None:
    """Stream exact Python blob contents via git cat-file --batch into the staging directory."""
    if not py_entries:
        return
    max_batch_bytes = MAX_PYTHON_BYTES + len(py_entries) * 128 + 65536
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=repo_root,
        env=git_env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as process:
        feeder: threading.Thread | None = None
        feeder_error: BaseException | None = None
        try:
            if process.stdin is None or process.stdout is None:
                raise ValueError("Unable to read commit blobs")
            stdin = process.stdin

            def _feed() -> None:
                nonlocal feeder_error
                try:
                    for blob_sha, _, _ in py_entries:
                        stdin.write(f"{blob_sha}\n".encode("ascii"))
                    stdin.flush()
                except BaseException as exc:
                    feeder_error = exc
                finally:
                    try:
                        stdin.close()
                    except BaseException:
                        pass

            feeder = threading.Thread(target=_feed, daemon=True)
            feeder.start()

            bounded = _BoundedReader(process.stdout, max_batch_bytes)
            for expected_sha, expected_size, rel in py_entries:
                header_line = bounded.readline(256)
                if not header_line.endswith(b"\n"):
                    raise ValueError("Invalid commit blob header")
                try:
                    header_parts = header_line[:-1].decode("ascii").split(" ")
                except UnicodeDecodeError as exc:
                    raise ValueError("Invalid commit blob header") from exc
                if (
                    len(header_parts) != 3
                    or header_parts[0].lower() != expected_sha
                    or header_parts[1] != "blob"
                    or header_parts[2] != str(expected_size)
                ):
                    raise ValueError("Commit blob header mismatch")

                target = root / Path(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as dest:
                    remaining = expected_size
                    while remaining > 0:
                        chunk = bounded.read(min(65536, remaining))
                        if not chunk:
                            raise ValueError("Truncated commit blob payload")
                        dest.write(chunk)
                        remaining -= len(chunk)
                if bounded.read(1) != b"\n":
                    raise ValueError("Truncated or malformed commit blob delimiter")

            if bounded.read(1):
                raise ValueError("Unexpected trailing data from commit blob stream")

            feeder.join(timeout=30)
            if feeder.is_alive():
                raise ValueError("Timed out feeding commit blob requests")
            if feeder_error is not None:
                raise ValueError("Failed writing commit blob requests") from feeder_error

            try:
                returncode = process.wait(timeout=30)
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Timed out reading commit blobs") from exc
            if returncode != 0:
                raise ValueError("Unable to read commit blobs")
        except BaseException:
            process.kill()
            if feeder is not None:
                feeder.join(timeout=1)
            raise


def index_local_repository_commit(
    root_dir: str | Path,
    repository: str,
    commit_sha: str,
    store: SourceOfTruthStore | None = None,
    repo_id: int | None = None,
    *,
    activate: bool = True,
    activation_allowed: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Index tracked Python source from the commit object, never the working files."""
    repo_root_raw = os.fspath(root_dir)
    if not repo_root_raw:
        raise ValueError("Repository root directory is required")
    repo_root = Path(repo_root_raw)
    if not repo_root.is_dir():
        raise ValueError("Repository root must be an existing directory")
    if not isinstance(commit_sha, str) or not _HEX_40_RE.fullmatch(commit_sha):
        raise ValueError("A local commit SHA is required")

    git_env = _sanitized_git_env()
    try:
        verify = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "--end-of-options", f"{commit_sha}^{{commit}}"],
            cwd=repo_root,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Unable to verify local commit") from exc
    if verify.returncode != 0 or verify.stdout.strip().lower() != commit_sha.lower():
        raise ValueError("A local commit SHA is required")

    target_store = store if store is not None else get_default_store(repository)
    epoch = target_store.begin_activation(repository) if activate else None
    with tempfile.TemporaryDirectory(prefix="sot-tree-") as temporary:
        root = Path(temporary)
        root_resolved = root.resolve()
        py_entries = _list_commit_python_blobs(repo_root, root_resolved, commit_sha, git_env)
        _extract_commit_blobs(repo_root, root, py_entries, git_env)
        return index_repository(
            root,
            repository,
            commit_sha,
            target_store,
            repo_id,
            activate=activate,
            activation_allowed=activation_allowed,
            _write_epoch=epoch,
        )


def _stream_bounded_http_bytes(resp: Any, write_chunk: Callable[[bytes], Any], limit_error: str) -> None:
    if resp.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("Unexpected HTTP content encoding")
    downloaded = 0
    for chunk in resp.iter_bytes(chunk_size=65536):
        downloaded += len(chunk)
        if downloaded > MAX_ARCHIVE_BYTES or resp.num_bytes_downloaded > MAX_ARCHIVE_BYTES:
            raise ValueError(limit_error)
        write_chunk(chunk)


def _fetch_github_json(url: str, headers: dict[str, str]) -> dict[str, Any]:
    import httpx

    with httpx.stream("GET", url, headers=headers, follow_redirects=False, timeout=30.0) as resp:
        if 300 <= resp.status_code < 400:
            raise ValueError(f"Unexpected HTTP redirect {resp.status_code}")
        resp.raise_for_status()
        chunks: list[bytes] = []
        _stream_bounded_http_bytes(resp, chunks.append, "GitHub metadata response exceeds limit")
    try:
        data = json.loads(b"".join(chunks))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid GitHub metadata payload") from exc
    if not isinstance(data, dict):
        raise ValueError("Invalid GitHub metadata payload")
    return data


def _fetch_expected_python_blobs(
    owner: str,
    repo: str,
    commit_sha: str,
    headers: dict[str, str],
) -> dict[str, str]:
    commit_url = f"https://api.github.com/repos/{owner}/{repo}/git/commits/{commit_sha}"
    commit_data = _fetch_github_json(commit_url, headers)
    if not isinstance(commit_data.get("sha"), str) or commit_data["sha"].lower() != commit_sha.lower():
        raise ValueError("Commit metadata SHA mismatch")
    tree_obj = commit_data.get("tree")
    tree_sha = tree_obj.get("sha") if isinstance(tree_obj, dict) else None
    if not isinstance(tree_sha, str) or not _HEX_40_RE.fullmatch(tree_sha):
        raise ValueError("Commit metadata missing valid tree SHA")

    tree_url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{tree_sha}?recursive=1"
    tree_data = _fetch_github_json(tree_url, headers)
    if not isinstance(tree_data.get("sha"), str) or tree_data["sha"].lower() != tree_sha.lower():
        raise ValueError("Tree metadata SHA mismatch")
    if tree_data.get("truncated") is not False:
        raise ValueError("Truncated GitHub recursive tree cannot be verified")
    entries = tree_data.get("tree")
    if not isinstance(entries, list) or len(entries) > MAX_ARCHIVE_MEMBERS:
        raise ValueError("Invalid or oversized GitHub tree payload")

    expected: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Malformed GitHub tree entry")
        if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
            continue
        raw_path = entry.get("path")
        if not isinstance(raw_path, str):
            raise ValueError("Malformed GitHub tree entry path")
        rel = _validate_rel_posix_path(raw_path, error_msg="Unsafe path in GitHub tree")
        if rel.suffix != ".py":
            continue
        blob_sha = entry.get("sha")
        if not isinstance(blob_sha, str) or not _HEX_40_RE.fullmatch(blob_sha):
            raise ValueError("Invalid blob SHA in GitHub tree")
        rel_str = rel.as_posix()
        if rel_str in expected:
            raise ValueError("Duplicate Python path in GitHub tree")
        expected[rel_str] = blob_sha.lower()
    return expected


def index_remote_repository_tarball(
    token: str,
    owner: str,
    repo: str,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
    repo_id: int | None = None,
    *,
    activate: bool = True,
    activation_allowed: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Downloads remote repository tarball to ephemeral tempdir, indexes SOT, and cleans up."""
    import gzip
    import httpx

    repository = f"{owner}/{repo}"
    target_store = store if store is not None else get_default_store(repository)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Accept-Encoding": "identity",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    expected_python_blobs: dict[str, str] | None = None
    if isinstance(commit_sha, str) and _HEX_40_RE.fullmatch(commit_sha):
        expected_python_blobs = _fetch_expected_python_blobs(owner, repo, commit_sha, headers)

    write_epoch = target_store.begin_activation(repository) if activate else None
    url = f"https://api.github.com/repos/{owner}/{repo}/tarball/{commit_sha}"
    with tempfile.TemporaryDirectory(prefix=f"sot_{owner}_{repo}_") as tmpdir:
        tmp_path = Path(tmpdir)
        with tempfile.TemporaryFile() as archive:
            with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60.0) as resp:
                resp.raise_for_status()
                _stream_bounded_http_bytes(resp, archive.write, "Archive exceeds download limit")
            archive.seek(0)

            root = None
            actual_python_blobs: dict[str, str] = {}
            with gzip.GzipFile(fileobj=archive) as expanded, tarfile.open(
                fileobj=_BoundedReader(expanded, MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES),
                mode="r|",
            ) as tar:
                total = 0
                python_bytes = 0
                for count, member in enumerate(tar, 1):
                    path = Path(member.name)
                    if (count > MAX_ARCHIVE_MEMBERS or path.is_absolute() or not path.parts
                            or ".." in path.parts or "\\" in member.name or "\x00" in member.name
                            or member.size < 0 or not (member.isfile() or member.isdir())):
                        raise ValueError("Unsafe archive member")
                    root = root or path.parts[0]
                    if path.parts[0] != root or (len(path.parts) == 1 and not member.isdir()):
                        raise ValueError("Archive must have one repository root")
                    total += member.size
                    if total > MAX_EXTRACTED_BYTES:
                        raise ValueError("Archive exceeds extraction limit")
                    is_python_file = member.isfile() and path.suffix == ".py"
                    if is_python_file:
                        python_bytes += member.size
                        if python_bytes > MAX_PYTHON_BYTES:
                            raise ValueError("Repository exceeds Python indexing budget")
                    target = tmp_path / path
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        verify_py = expected_python_blobs is not None and is_python_file
                        digest = _extract_tar_member(tar, member, target, compute_git_sha=verify_py)
                        if verify_py:
                            rel_posix = _validate_rel_posix_path(
                                PurePosixPath(*path.parts[1:]).as_posix(),
                                error_msg="Unsafe archive member",
                            ).as_posix()
                            if rel_posix in actual_python_blobs:
                                raise ValueError("Duplicate archive member")
                            actual_python_blobs[rel_posix] = digest

        if not root:
            raise ValueError("Archive is empty")
        if expected_python_blobs is not None and actual_python_blobs != expected_python_blobs:
            raise ValueError("Remote archive Python files do not match verified commit tree")
        return index_repository(
            tmp_path / root, repository, commit_sha=commit_sha, store=target_store, repo_id=repo_id,
            activate=activate, activation_allowed=activation_allowed, _write_epoch=write_epoch,
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Deterministic AST repository indexer for the Source of Truth")
    parser.add_argument("root_dir", help="Path to repository root directory")
    parser.add_argument("repository", help="Repository identifier (e.g. owner/repo)")
    parser.add_argument("--commit-sha", default="HEAD", help="Git commit SHA (default: HEAD)")
    args = parser.parse_args()

    result = index_repository(args.root_dir, args.repository, commit_sha=args.commit_sha)
    print(json.dumps(result, indent=2))
