"""Source of Truth prompt context builder."""
from __future__ import annotations

from arch.sot.store import SourceOfTruthStore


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
        import re
        added_text = "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
        called_names = set(re.findall(r"\b([a-zA-Z_]\w*)\s*\(", added_text))
        callee_lines: list[str] = []
        ignored = {"print", "len", "range", "str", "int", "float", "list", "dict", "set", "round", "isinstance", "super", "getattr", "setattr", "append", "get", "items", "keys", "values", "update"}
        for name in sorted(called_names):
            if name in ignored:
                continue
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
