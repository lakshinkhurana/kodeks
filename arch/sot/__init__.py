"""Source of Truth (SoT) repository intelligence package."""

from arch.sot.indexer import index_repository
from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    KnowledgeHypothesis,
    Provenance,
    SymbolFact,
)
from arch.sot.store import SourceOfTruthStore, get_default_store
from arch.sot.verifier import (
    build_sot_context_prompt,
    record_candidate_hypothesis,
    verify_review_comments,
)

__all__ = [
    "SourceOfTruthStore",
    "get_default_store",
    "SymbolFact",
    "DependencyEdge",
    "DependencyRegion",
    "KnowledgeHypothesis",
    "Provenance",
    "index_repository",
    "verify_review_comments",
    "build_sot_context_prompt",
    "record_candidate_hypothesis",
]
