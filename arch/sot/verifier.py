"""Source of Truth prompt context builder."""
from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import PurePosixPath
import re
import textwrap

from core.diff_parser import changed_files_for_context

from arch.sot.store import SourceOfTruthStore


def _diff_callees(diff: str) -> set[str]:
    callees = set()
    for section in re.split(r"(?=^diff --git )", diff, flags=re.MULTILINE):
        paths = changed_files_for_context(section)
        path = next((p for p in reversed(paths) if p.endswith(".py")), "")
        parent = PurePosixPath(path).parent
        package = ".".join(parent.parts) if str(parent) != "." else ""
        aliases = {}
        source_lines, added = [], []
        for line in section.splitlines():
            if line.startswith(("+++ ", "--- ")) or not line.startswith(("+", " ")):
                continue
            source = line[1:]
            source_lines.append(source)
            if line.startswith("+"):
                added.append(source)
        statements = []
        for source in ("\n".join(source_lines), "\n".join(added)):
            try:
                statements = list(ast.walk(ast.parse(textwrap.dedent(source))))
                break
            except SyntaxError:
                pass
        else:
            for source in source_lines:
                try:
                    statements.extend(ast.parse(source.strip()).body)
                except SyntaxError:
                    continue
        for stmt in statements:
            if isinstance(stmt, ast.Import):
                for item in stmt.names:
                    head = item.name.split(".", 1)[0]
                    aliases[item.asname or head] = item.name if item.asname else head
            elif isinstance(stmt, ast.ImportFrom):
                module = stmt.module or ""
                if stmt.level:
                    try:
                        module = resolve_name("." * stmt.level + module, package)
                    except (ImportError, ValueError):
                        continue
                if module:
                    for item in stmt.names:
                        if item.name != "*":
                            aliases[item.asname or item.name] = f"{module}.{item.name}"
        for call in re.findall(r"\b([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)\s*\(", "\n".join(added)):
            head, dot, tail = call.partition(".")
            if head in aliases:
                callees.add(aliases[head] + dot + tail)
            else:
                callees.add(call.rsplit(".", 1)[-1])
    return callees


def build_sot_context_prompt(
    repository: str,
    changed_files: list[str],
    store: SourceOfTruthStore,
    commit_sha: str = "HEAD",
    max_regions: int = 5,
    max_callers_per_region: int = 15,
    diff: str | None = None,
) -> str:
    """Builds bounded architectural context prompt from impacted SoT regions, caller sites, and callee contracts."""
    regions = store.get_impacted_regions(repository, changed_files, commit_sha)
    lines: list[str] = []

    if regions:
        sorted_regions = sorted(regions, key=lambda r: r.region_name)[:max_regions]
        lines.append("=== REPOSITORY ARCHITECTURAL CONTEXT ===")
        for r in sorted_regions:
            modules = sorted(r.root_modules)[:10]
            lines.append(f"- Region: {r.region_name} (Modules: {', '.join(modules)})")
            if r.upstream_callers:
                callers = sorted(r.upstream_callers)[:max_callers_per_region]
                lines.append(f"  Upstream Callers: {', '.join(callers)}")

    # 1. Exact Callers of Changed Symbols (eliminating diff myopia)
    changed_syms = store.get_symbols(repository, changed_files)
    caller_lines: list[str] = []
    for s in changed_syms[:10]:
        caller_edges = store.get_callers_for_symbol(repository, s.id)
        if caller_edges:
            call_sites = [f"{e.call_site.get('file', '')}:{e.call_site.get('line', '')}" for e in caller_edges[:5] if e.call_site]
            if call_sites:
                caller_lines.append(f"- Callers of '{s.qualname}': {', '.join(call_sites)}")
    if caller_lines:
        if not lines:
            lines.append("=== REPOSITORY ARCHITECTURAL CONTEXT ===")
        lines.append("Existing Callers of Modified Symbols:")
        lines.extend(caller_lines)

    # 2. Callee contracts for functions invoked in diff additions
    if diff:
        callee_lines: list[str] = []
        ignored = {"print", "len", "range", "str", "int", "float", "list", "dict", "set", "round", "isinstance", "super", "getattr", "setattr", "append", "get", "items", "keys", "values", "update"}
        for name in sorted(_diff_callees(diff) - ignored):
            if "." in name:
                symbol = store.get_symbol(repository, name)
                candidates = [symbol] if symbol else []
            else:
                candidates = store.find_symbols_by_name(repository, name)
            for sym in candidates[:2]:
                sync_warning = " [CRITICAL: Synchronous def - cannot be awaited]" if not sym.is_async else ""
                callee_lines.append(f"- Callee contract '{sym.qualname}': is_async={sym.is_async}, params={sym.parameters}{sync_warning}")
        if callee_lines:
            if not lines:
                lines.append("=== REPOSITORY ARCHITECTURAL CONTEXT ===")
            lines.append("External Callee Contracts Invoked in Diff:")
            lines.extend(callee_lines[:10])

    if lines:
        lines.append("=========================================\n")
        return "\n".join(lines)
    return ""


def record_candidate_hypothesis(
    repository: str,
    rule_statement: str,
    category: str = "convention",
    evidence_files: list[str] | None = None,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
) -> KnowledgeHypothesis | None:
    """Records a model-generated hypothesis as UNVERIFIED to avoid corrupting ground truth."""
    import hashlib
    from arch.sot.models import KnowledgeHypothesis, Provenance
    stmt_hash = hashlib.sha256(rule_statement.strip().encode("utf-8")).hexdigest()[:16]
    hyp_id = f"{repository}:hypothesis:{stmt_hash}"
    hypothesis = KnowledgeHypothesis(
        id=hyp_id,
        repository=repository,
        category=category,
        statement=rule_statement.strip(),
        evidence_files=evidence_files or [],
        provenance=Provenance(source="model", commit_sha=commit_sha, verified=False),
    )
    store.save_hypothesis(hypothesis)
    return hypothesis


def retrieve_context(*args, **kwargs):
    from arch.sot.retrieval import retrieve_context as retrieve
    return retrieve(*args, **kwargs)
