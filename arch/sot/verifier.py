"""Source of Truth prompt context builder."""
from __future__ import annotations

from arch.sot.store import SourceOfTruthStore


def build_sot_context_prompt(
    repository: str,
    changed_files: list[str],
    store: SourceOfTruthStore,
    commit_sha: str = "HEAD",
) -> str:
    """Builds architectural context prompt from impacted SoT regions."""
    regions = store.get_impacted_regions(repository, changed_files, commit_sha)
    if not regions:
        return ""

    lines = ["=== REPOSITORY ARCHITECTURAL CONTEXT ==="]
    for r in regions:
        lines.append(f"- Region: {r.region_name} (Modules: {', '.join(r.root_modules)})")
        if r.upstream_callers:
            lines.append(f"  Upstream Callers: {', '.join(r.upstream_callers)}")
    lines.append("=========================================\n")
    return "\n".join(lines)
