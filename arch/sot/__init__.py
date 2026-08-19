"""Source of Truth (SoT) repository intelligence package."""

from arch.sot.indexer import index_repository
from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    Provenance,
    SymbolFact,
)
from arch.sot.store import SourceOfTruthStore, get_default_store
from arch.sot.verifier import build_sot_context_prompt

__all__ = [
    "SourceOfTruthStore",
    "get_default_store",
    "SymbolFact",
    "DependencyEdge",
    "DependencyRegion",
    "Provenance",
    "index_repository",
    "build_sot_context_prompt",
]
