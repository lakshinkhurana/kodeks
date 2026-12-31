"""Deterministic AST repository indexer for the Source of Truth."""
from __future__ import annotations

from collections import defaultdict
import logging
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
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
    for fact in symbol_facts:
        fact.aliases = aliases_by_id.get(fact.id, [])

    raw_edges = build_global_graph(raw_functions, registry)
    relative_paths = {f["id"]: f["rel_file"] for f in raw_functions}
    edges: list[DependencyEdge] = []
    callers_by_callee: dict[str, set[str]] = defaultdict(set)

    for e in raw_edges:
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


class _BoundedReader:
    """Stream wrapper enforcing an upper bound on expanded archive bytes read."""

    def __init__(self, source: Any, max_bytes: int):
        self.source = source
        self.remaining = max_bytes

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        limit = max(0, self.remaining) + 1
        to_read = limit if size is None or size < 0 else min(size, limit)
        data = self.source.read(to_read)
        if len(data) > self.remaining:
            raise ValueError("Archive exceeds expanded limit")
        self.remaining -= len(data)
        return data


def _extract_tar_member(archive: tarfile.TarFile, member: tarfile.TarInfo, target: Path) -> None:
    """Extract a regular-file tar member in 64KB chunks and reject truncated streams."""
    target.parent.mkdir(parents=True, exist_ok=True)
    source = archive.extractfile(member)
    if source is None:
        raise ValueError("Invalid archive member")
    with source, target.open("wb") as dest:
        remaining = member.size
        while remaining > 0:
            chunk = source.read(min(65536, remaining))
            if not chunk:
                raise ValueError("Truncated archive member")
            dest.write(chunk)
            remaining -= len(chunk)
        if remaining != 0:
            raise ValueError("Truncated archive member")


def _sanitized_git_env() -> dict[str, str]:
    """Strip inherited GIT_* overrides so repository provenance comes solely from cwd."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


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
    if not isinstance(commit_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit_sha):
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
        with subprocess.Popen(
            ["git", "archive", "--format=tar", commit_sha],
            cwd=repo_root,
            env=git_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                if process.stdout is None:
                    raise ValueError("Unable to read commit archive")
                try:
                    with tarfile.open(
                        fileobj=_BoundedReader(process.stdout, MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES),
                        mode="r|",
                    ) as archive:
                        total = 0
                        python_bytes = 0
                        for count, member in enumerate(archive, 1):
                            if count > MAX_ARCHIVE_MEMBERS:
                                raise ValueError("Commit tree exceeds member limit")
                            if not member.isfile():
                                continue
                            path = Path(member.name)
                            if (
                                path.is_absolute()
                                or not path.parts
                                or ".." in path.parts
                                or "\\" in member.name
                                or "\x00" in member.name
                                or member.size < 0
                            ):
                                raise ValueError("Invalid commit member")
                            total += member.size
                            if total > MAX_EXTRACTED_BYTES:
                                raise ValueError("Archive exceeds extraction limit")
                            if path.suffix != ".py":
                                continue
                            python_bytes += member.size
                            if python_bytes > MAX_PYTHON_BYTES:
                                raise ValueError("Commit exceeds Python indexing budget")
                            target = root / path
                            target_resolved = target.resolve()
                            if target_resolved == root_resolved or not target_resolved.is_relative_to(root_resolved):
                                raise ValueError("Invalid commit member")
                            _extract_tar_member(archive, member, target)
                except tarfile.TarError as exc:
                    raise ValueError("Invalid or truncated commit archive") from exc
                try:
                    returncode = process.wait(timeout=30)
                except subprocess.TimeoutExpired as exc:
                    raise ValueError("Timed out archiving the commit") from exc
                if returncode != 0:
                    raise ValueError("Unable to archive the commit")
            except BaseException:
                process.kill()
                raise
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
    write_epoch = target_store.begin_activation(repository) if activate else None
    url = f"https://api.github.com/repos/{owner}/{repo}/tarball/{commit_sha}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Accept-Encoding": "identity",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with tempfile.TemporaryDirectory(prefix=f"sot_{owner}_{repo}_") as tmpdir:
        tmp_path = Path(tmpdir)
        with tempfile.TemporaryFile() as archive:
            with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60.0) as resp:
                resp.raise_for_status()
                if resp.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Unexpected HTTP content encoding")
                downloaded = 0
                for chunk in resp.iter_bytes(chunk_size=65536):
                    downloaded += len(chunk)
                    if downloaded > MAX_ARCHIVE_BYTES or resp.num_bytes_downloaded > MAX_ARCHIVE_BYTES:
                        raise ValueError("Archive exceeds download limit")
                    archive.write(chunk)
            archive.seek(0)

            root = None
            with gzip.GzipFile(fileobj=archive) as expanded, tarfile.open(
                fileobj=_BoundedReader(expanded, MAX_EXTRACTED_BYTES + MAX_ARCHIVE_BYTES),
                mode="r|",
            ) as tar:
                total = 0
                python_bytes = 0
                for count, member in enumerate(tar, 1):
                    path = Path(member.name)
                    if (count > MAX_ARCHIVE_MEMBERS or path.is_absolute() or not path.parts
                            or ".." in path.parts or "\\" in member.name
                            or member.size < 0 or not (member.isfile() or member.isdir())):
                        raise ValueError("Unsafe archive member")
                    root = root or path.parts[0]
                    if path.parts[0] != root or (len(path.parts) == 1 and not member.isdir()):
                        raise ValueError("Archive must have one repository root")
                    total += member.size
                    if total > MAX_EXTRACTED_BYTES:
                        raise ValueError("Archive exceeds extraction limit")
                    if member.isfile() and path.suffix == ".py":
                        python_bytes += member.size
                        if python_bytes > MAX_PYTHON_BYTES:
                            raise ValueError("Repository exceeds Python indexing budget")
                    target = tmp_path / path
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        _extract_tar_member(tar, member, target)

        if not root:
            raise ValueError("Archive is empty")
        return index_repository(
            tmp_path / root, repository, commit_sha=commit_sha, store=target_store, repo_id=repo_id,
            activate=activate, activation_allowed=activation_allowed, _write_epoch=write_epoch,
        )


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Deterministic AST repository indexer for the Source of Truth")
    parser.add_argument("root_dir", help="Path to repository root directory")
    parser.add_argument("repository", help="Repository identifier (e.g. owner/repo)")
    parser.add_argument("--commit-sha", default="HEAD", help="Git commit SHA (default: HEAD)")
    args = parser.parse_args()

    result = index_repository(args.root_dir, args.repository, commit_sha=args.commit_sha)
    print(json.dumps(result, indent=2))
