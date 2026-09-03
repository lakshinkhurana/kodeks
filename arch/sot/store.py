"""NoSQL-oriented Source of Truth store."""
from __future__ import annotations

from dataclasses import asdict, fields
import json
import logging
import os
from pathlib import Path

from arch.sot.models import DependencyEdge, DependencyRegion, KnowledgeHypothesis, Provenance, SymbolFact

logger = logging.getLogger(__name__)


class SourceOfTruthStore:
    """Document store for repository AST facts, dependency regions, and candidate hypotheses."""

    def __init__(self, storage_path: str | Path | None = None):
        self.storage_path = Path(storage_path) if storage_path else None
        self._symbols: dict[str, dict[str, SymbolFact]] = {}
        self._edges: dict[str, list[DependencyEdge]] = {}
        self._regions: dict[str, dict[str, DependencyRegion]] = {}
        self._hypotheses: dict[str, dict[str, KnowledgeHypothesis]] = {}
        self._load()

    def _load(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            sym_fields = {f.name for f in fields(SymbolFact)}
            for repo, syms in raw.get("symbols", {}).items():
                self._symbols[repo] = {
                    k: SymbolFact(**{k2: v2 for k2, v2 in {**v, "provenance": Provenance(**v["provenance"]) if isinstance(v.get("provenance"), dict) else Provenance(source="ast")}.items() if k2 in sym_fields})
                    for k, v in syms.items()
                }
            edge_fields = {f.name for f in fields(DependencyEdge)}
            for repo, edges in raw.get("edges", {}).items():
                self._edges[repo] = [DependencyEdge(**{k: v for k, v in e.items() if k in edge_fields}) for e in edges]
            reg_fields = {f.name for f in fields(DependencyRegion)}
            for repo, regs in raw.get("regions", {}).items():
                self._regions[repo] = {k: DependencyRegion(**{k2: v2 for k2, v2 in v.items() if k2 in reg_fields}) for k, v in regs.items()}
            hyp_fields = {f.name for f in fields(KnowledgeHypothesis)}
            for repo, hyps in raw.get("hypotheses", {}).items():
                self._hypotheses[repo] = {
                    k: KnowledgeHypothesis(**{k2: v2 for k2, v2 in {**v, "provenance": Provenance(**v["provenance"]) if isinstance(v.get("provenance"), dict) else Provenance(source="model", verified=False)}.items() if k2 in hyp_fields})
                    for k, v in hyps.items()
                }
        except Exception as exc:
            logger.warning("Failed to load SoT: %s", exc)

    def _persist(self) -> None:
        if not self.storage_path:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "symbols": {r: {k: asdict(v) for k, v in syms.items()} for r, syms in self._symbols.items()},
                "edges": {r: [asdict(e) for e in edges] for r, edges in self._edges.items()},
                "regions": {r: {k: asdict(v) for k, v in regs.items()} for r, regs in self._regions.items()},
                "hypotheses": {r: {k: asdict(v) for k, v in hyps.items()} for r, hyps in self._hypotheses.items()},
            }
            self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to persist SoT: %s", exc)

    def save_symbols(self, symbols: list[SymbolFact]) -> None:
        for s in symbols:
            self._symbols.setdefault(s.repository, {})[s.id] = s
        self._persist()

    def get_symbols(self, repository: str, files: list[str] | None = None) -> list[SymbolFact]:
        syms = list(self._symbols.get(repository, {}).values())
        if not files:
            return syms
        norm = {Path(f).as_posix() for f in files}
        return [s for s in syms if Path(s.file).as_posix() in norm or (s.rel_file and Path(s.rel_file).as_posix() in norm)]

    def get_symbol(self, repository: str, symbol_id: str) -> SymbolFact | None:
        return self._symbols.get(repository, {}).get(symbol_id)

    def save_edges(self, edges: list[DependencyEdge]) -> None:
        for e in edges:
            curr = self._edges.setdefault(e.repository, [])
            self._edges[e.repository] = [x for x in curr if x.id != e.id] + [e]
        self._persist()

    def get_edges(self, repository: str, commit_sha: str | None = None) -> list[DependencyEdge]:
        edges = self._edges.get(repository, [])
        return [e for e in edges if not commit_sha or commit_sha == "HEAD" or e.commit_sha in (commit_sha, "HEAD")]

    def save_regions(self, regions: list[DependencyRegion]) -> None:
        for r in regions:
            self._regions.setdefault(r.repository, {})[r.id] = r
        self._persist()

    def get_regions(self, repository: str, version_sha: str | None = None) -> list[DependencyRegion]:
        regs = list(self._regions.get(repository, {}).values())
        return [r for r in regs if not version_sha or version_sha == "HEAD" or r.version_sha in (version_sha, "HEAD")]

    def get_impacted_regions(self, repository: str, changed_files: list[str], version_sha: str | None = None) -> list[DependencyRegion]:
        regions = self.get_regions(repository, version_sha)
        changed_symbols = {s.id for s in self.get_symbols(repository, changed_files)}
        return [r for r in regions if any(s in changed_symbols for s in r.member_symbols) or any(any(m in f.replace("/", ".") for m in r.root_modules) for f in changed_files)]

    def save_hypothesis(self, hypothesis: KnowledgeHypothesis) -> None:
        self._hypotheses.setdefault(hypothesis.repository, {})[hypothesis.id] = hypothesis
        self._persist()

    def get_hypotheses(self, repository: str, verified_only: bool = False) -> list[KnowledgeHypothesis]:
        hyps = list(self._hypotheses.get(repository, {}).values())
        return [h for h in hyps if h.provenance.verified] if verified_only else hyps


def get_default_store() -> SourceOfTruthStore:
    return SourceOfTruthStore(storage_path=os.getenv("SOT_STORAGE_PATH", "sot_data.json"))
