"""Source of Truth (SoT) repository intelligence package."""

from arch.sot.indexer import index_remote_repository_tarball, index_repository
from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    KnowledgeHypothesis,
    Provenance,
    SymbolFact,
)
from arch.sot.store import SourceOfTruthStore, get_default_store, get_repo_storage_path
from arch.sot.verifier import build_sot_context_prompt, record_candidate_hypothesis

__all__ = [
    "SourceOfTruthStore",
    "get_default_store",
    "get_repo_storage_path",
    "SymbolFact",
    "DependencyEdge",
    "DependencyRegion",
    "KnowledgeHypothesis",
    "Provenance",
    "index_repository",
    "index_remote_repository_tarball",
    "build_sot_context_prompt",
    "record_candidate_hypothesis",
]
