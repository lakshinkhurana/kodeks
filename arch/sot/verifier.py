"""Deterministic review verification and hallucination control."""
from __future__ import annotations

import logging
from typing import Any

from core.diff_parser import changed_lines_by_file
from arch.sot.models import KnowledgeHypothesis, Provenance
from arch.sot.store import SourceOfTruthStore

logger = logging.getLogger(__name__)


def build_sot_context_prompt(
    repository: str,
    changed_files: list[str],
    store: SourceOfTruthStore,
    commit_sha: str = "HEAD",
) -> str:
    """Builds a concise architectural context prompt from verified SoT regions."""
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


def verify_review_comments(
    comments: list[dict[str, Any]],
    diff: str,
    store: SourceOfTruthStore | None = None,
    repository: str | None = None,
    max_comments: int = 20,
) -> list[dict[str, Any]]:
    """Grounds LLM candidate comments strictly against verified diff additions."""
    changed_lines = changed_lines_by_file(diff)
    verified: list[dict[str, Any]] = []

    for c in comments:
        path = c.get("file")
        line = c.get("line")
        body = c.get("comment") or c.get("body")

        if not isinstance(path, str) or not isinstance(line, int) or not isinstance(body, str):
            continue

        body_clean = body.strip()
        if not body_clean:
            continue

        # Strict check: line must be an added line in the diff
        valid_lines = changed_lines.get(path, set())
        if line not in valid_lines:
            logger.info("Dropping ungrounded comment on %s:%s (not an added line)", path, line)
            continue

        verified.append({
            "path": path,
            "line": line,
            "side": "RIGHT",
            "body": body_clean,
        })

        if len(verified) >= max_comments:
            break

    return verified


def record_candidate_hypothesis(
    repository: str,
    rule_statement: str,
    category: str = "convention",
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
) -> KnowledgeHypothesis | None:
    """Records a model-generated hypothesis as UNVERIFIED to avoid corrupting ground truth."""
    if not store or not rule_statement.strip():
        return None

    hyp_id = f"{repository}:hypothesis:{abs(hash(rule_statement))}"
    hypothesis = KnowledgeHypothesis(
        id=hyp_id,
        repository=repository,
        category=category,
        statement=rule_statement.strip(),
        provenance=Provenance(source="model", commit_sha=commit_sha, verified=False),
    )
    store.save_hypothesis(hypothesis)
    return hypothesis
