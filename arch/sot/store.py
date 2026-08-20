"""NoSQL-oriented Source of Truth store for repository knowledge."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from arch.sot.models import (
    DependencyEdge,
    DependencyRegion,
    KnowledgeHypothesis,
    SymbolFact,
)

logger = logging.getLogger(__name__)


class SourceOfTruthStore:
    """Document store for repository AST facts, dependency regions, and model hypotheses."""

    def __init__(self, storage_path: str | Path | None = None):
        self.storage_path = Path(storage_path) if storage_path else None
        self._symbols: dict[str, dict[str, SymbolFact]] = {}  # repo -> symbol_id -> SymbolFact
        self._edges: dict[str, list[DependencyEdge]] = {}  # repo -> list[DependencyEdge]
        self._regions: dict[str, dict[str, DependencyRegion]] = {}  # repo -> region_id -> DependencyRegion
        self._hypotheses: dict[str, dict[str, KnowledgeHypothesis]] = {}  # repo -> id -> KnowledgeHypothesis
        self._load()

    def _load(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            for repo, sym_dict in raw.get("symbols", {}).items():
                self._symbols[repo] = {k: SymbolFact.from_dict(v) for k, v in sym_dict.items()}
            for repo, edge_list in raw.get("edges", {}).items():
                self._edges[repo] = [DependencyEdge.from_dict(e) for e in edge_list]
            for repo, reg_dict in raw.get("regions", {}).items():
                self._regions[repo] = {k: DependencyRegion.from_dict(v) for k, v in reg_dict.items()}
            for repo, hyp_dict in raw.get("hypotheses", {}).items():
                self._hypotheses[repo] = {k: KnowledgeHypothesis.from_dict(v) for k, v in hyp_dict.items()}
        except Exception as exc:
            logger.warning("Failed to load SoT from %s: %s", self.storage_path, exc)

    def _persist(self) -> None:
        if not self.storage_path:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "symbols": {r: {k: v.to_dict() for k, v in syms.items()} for r, syms in self._symbols.items()},
                "edges": {r: [e.to_dict() for e in edges] for r, edges in self._edges.items()},
                "regions": {r: {k: v.to_dict() for k, v in regs.items()} for r, regs in self._regions.items()},
                "hypotheses": {r: {k: v.to_dict() for k, v in hyps.items()} for r, hyps in self._hypotheses.items()},
            }
            tmp = self.storage_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.storage_path)
        except Exception as exc:
            logger.warning("Failed to persist SoT to %s: %s", self.storage_path, exc)

    # --- Symbol Facts ---
    def save_symbols(self, symbols: list[SymbolFact]) -> None:
        for s in symbols:
            self._symbols.setdefault(s.repository, {})[s.id] = s
        self._persist()

    def get_symbols(self, repository: str, files: list[str] | None = None) -> list[SymbolFact]:
        all_syms = list(self._symbols.get(repository, {}).values())
        if not files:
            return all_syms
        norm_files = {Path(f).as_posix() for f in files}
        return [
            s for s in all_syms
            if Path(s.file).as_posix() in norm_files
            or (s.rel_file and Path(s.rel_file).as_posix() in norm_files)
            or any(Path(f).as_posix().endswith(s.rel_file) for f in norm_files if s.rel_file)
        ]

    def get_symbol(self, repository: str, symbol_id: str) -> SymbolFact | None:
        return self._symbols.get(repository, {}).get(symbol_id)

    # --- Dependency Edges ---
    def save_edges(self, edges: list[DependencyEdge]) -> None:
        for e in edges:
            curr = self._edges.setdefault(e.repository, [])
            self._edges[e.repository] = [x for x in curr if x.id != e.id] + [e]
        self._persist()

    def get_edges(self, repository: str, commit_sha: str | None = None) -> list[DependencyEdge]:
        edges = self._edges.get(repository, [])
        if commit_sha and commit_sha != "HEAD":
            return [e for e in edges if e.commit_sha == commit_sha or e.commit_sha == "HEAD"]
        return list(edges)

    # --- Dependency Regions ---
    def save_regions(self, regions: list[DependencyRegion]) -> None:
        for r in regions:
            self._regions.setdefault(r.repository, {})[r.id] = r
        self._persist()

    def get_regions(self, repository: str, version_sha: str | None = None) -> list[DependencyRegion]:
        regs = list(self._regions.get(repository, {}).values())
        if version_sha and version_sha != "HEAD":
            return [r for r in regs if r.version_sha == version_sha or r.version_sha == "HEAD"]
        return regs

    def get_impacted_regions(self, repository: str, changed_files: list[str], version_sha: str | None = None) -> list[DependencyRegion]:
        regions = self.get_regions(repository, version_sha)
        changed_symbols = {s.id for s in self.get_symbols(repository, changed_files)}
        impacted = []
        for r in regions:
            if any(s_id in changed_symbols for s_id in r.member_symbols):
                impacted.append(r)
            elif any(any(m in f.replace("/", ".") for m in r.root_modules) for f in changed_files):
                impacted.append(r)
        return impacted

    # --- Knowledge Hypotheses (Model-Generated, Unverified) ---
    def save_hypothesis(self, hypothesis: KnowledgeHypothesis) -> None:
        """Stores candidate hypothesis without modifying deterministic facts."""
        self._hypotheses.setdefault(hypothesis.repository, {})[hypothesis.id] = hypothesis
        self._persist()

    def get_hypotheses(self, repository: str, verified_only: bool = False) -> list[KnowledgeHypothesis]:
        hyps = list(self._hypotheses.get(repository, {}).values())
        if verified_only:
            return [h for h in hyps if h.provenance.verified]
        return hyps


def get_default_store() -> SourceOfTruthStore:
    """Returns the default Source of Truth store instance."""
    path = os.getenv("SOT_STORAGE_PATH", "sot_data.json")
    return SourceOfTruthStore(storage_path=path)
