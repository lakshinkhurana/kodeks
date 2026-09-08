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
) -> str:
    """Builds bounded architectural context prompt from impacted SoT regions."""
    regions = store.get_impacted_regions(repository, changed_files, commit_sha)
    if not regions:
        return ""

    sorted_regions = sorted(regions, key=lambda r: r.region_name)[:max_regions]
    lines = ["=== REPOSITORY ARCHITECTURAL CONTEXT ==="]
    for r in sorted_regions:
        modules = sorted(r.root_modules)[:10]
        lines.append(f"- Region: {r.region_name} (Modules: {', '.join(modules)})")
        if r.upstream_callers:
            callers = sorted(r.upstream_callers)[:max_callers_per_region]
            lines.append(f"  Upstream Callers: {', '.join(callers)}")
    lines.append("=========================================\n")
    return "\n".join(lines)


def record_candidate_hypothesis(
    repository: str,
    rule_statement: str,
    category: str = "convention",
    evidence_files: list[str] | None = None,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
) -> KnowledgeHypothesis | None:
    """Records a model-generated hypothesis as UNVERIFIED to avoid corrupting ground truth."""
    if not store or not rule_statement.strip():
        return None

    from arch.sot.models import KnowledgeHypothesis, Provenance
    hyp_id = f"{repository}:hypothesis:{abs(hash(rule_statement))}"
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
