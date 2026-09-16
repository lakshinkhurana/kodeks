"""Deterministic AST repository indexer for the Source of Truth."""
from __future__ import annotations

from collections import defaultdict
import logging
from pathlib import Path
from typing import Any

from arch.graph import (
    build_global_graph,
    get_python_files,
    parse_file,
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
) -> dict[str, Any]:
    """Indexes AST facts, call edges, and dependency regions into the Source of Truth."""
    root = Path(root_dir).resolve()
    target_store = store or get_default_store(repository)
    commit_sha = _resolve_commit_sha(root, commit_sha)
    target_store.set_commit_sha(repository, commit_sha)
    files = get_python_files(root)

    raw_functions: list[dict[str, Any]] = []
    symbol_facts: list[SymbolFact] = []

    for filepath in files:
        funcs = parse_file(filepath, root)
        raw_functions.extend(funcs)
        for f in funcs:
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

    # Build call graph edges
    raw_edges = build_global_graph(raw_functions)
    edges: list[DependencyEdge] = []
    callers_by_callee: dict[str, set[str]] = defaultdict(set)

    for e in raw_edges:
        edge_id = f"{repository}:edge:{e['from']}->{e['to']}:{e['line']}"
        callers_by_callee[e["to"]].add(e["from"])
        edges.append(
            DependencyEdge(
                id=edge_id,
                repository=repository,
                from_symbol=e["from"],
                to_symbol=e["to"],
                call_site={"file": e["from_file"], "line": e["line"], "expression": e["call"]},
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

    target_store.replace_snapshot(repository, commit_sha, symbol_facts, edges, regions)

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


def index_remote_repository_tarball(
    token: str,
    owner: str,
    repo: str,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
) -> dict[str, Any]:
    """Downloads remote repository tarball to ephemeral tempdir, indexes SOT, and cleans up."""
    import tarfile
    import tempfile
    import httpx

    repository = f"{owner}/{repo}"
    url = f"https://api.github.com/repos/{owner}/{repo}/tarball/{commit_sha}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with tempfile.TemporaryDirectory(prefix=f"sot_{owner}_{repo}_") as tmpdir:
        tmp_path = Path(tmpdir)
        with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            with tarfile.open(fileobj=resp.raw, mode="r|*") as tar:
                try:
                    tar.extractall(path=tmp_path, filter="data")
                except TypeError:
                    tar.extractall(path=tmp_path)

        extracted_root = next(tmp_path.iterdir())
        return index_repository(extracted_root, repository, commit_sha=commit_sha, store=store)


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
