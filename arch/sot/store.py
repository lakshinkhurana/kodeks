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

    def __init__(self, storage_path: str | Path | None = None, repository: str | None = None):
        self.storage_path = Path(storage_path) if storage_path else None
        self.repository = repository
        self._commit_shas: dict[str, str] = {}
        self._symbols: dict[str, dict[str, SymbolFact]] = {}
        self._edges: dict[str, list[DependencyEdge]] = {}
        self._regions: dict[str, dict[str, DependencyRegion]] = {}
        self._hypotheses: dict[str, dict[str, KnowledgeHypothesis]] = {}
        self._load()

    def set_commit_sha(self, repository: str, commit_sha: str) -> None:
        self._commit_shas[repository] = commit_sha
        self._persist()

    def get_commit_sha(self, repository: str) -> str | None:
        return self._commit_shas.get(repository)

    def _load(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            sym_fields = {f.name for f in fields(SymbolFact)}
            edge_fields = {f.name for f in fields(DependencyEdge)}
            reg_fields = {f.name for f in fields(DependencyRegion)}
            hyp_fields = {f.name for f in fields(KnowledgeHypothesis)}

            if "repository" in raw and isinstance(raw.get("symbols"), dict):
                repo = raw["repository"]
                self.repository = repo
                if "commit_sha" in raw:
                    self._commit_shas[repo] = raw["commit_sha"]

                self._symbols[repo] = {
                    k: SymbolFact(**{k2: v2 for k2, v2 in {**v, "provenance": Provenance(**v["provenance"]) if isinstance(v.get("provenance"), dict) else Provenance(source="ast")}.items() if k2 in sym_fields})
                    for k, v in raw.get("symbols", {}).items()
                }
                self._edges[repo] = [
                    DependencyEdge(**{k: v for k, v in e.items() if k in edge_fields})
                    for e in raw.get("edges", [])
                ]
                self._regions[repo] = {
                    k: DependencyRegion(**{k2: v2 for k2, v2 in v.items() if k2 in reg_fields})
                    for k, v in raw.get("regions", {}).items()
                }
                self._hypotheses[repo] = {
                    k: KnowledgeHypothesis(**{k2: v2 for k2, v2 in {**v, "provenance": Provenance(**v["provenance"]) if isinstance(v.get("provenance"), dict) else Provenance(source="model", verified=False)}.items() if k2 in hyp_fields})
                    for k, v in raw.get("hypotheses", {}).items()
                }
            else:
                for repo, syms in raw.get("symbols", {}).items():
                    self._symbols[repo] = {
                        k: SymbolFact(**{k2: v2 for k2, v2 in {**v, "provenance": Provenance(**v["provenance"]) if isinstance(v.get("provenance"), dict) else Provenance(source="ast")}.items() if k2 in sym_fields})
                        for k, v in syms.items()
                    }
                for repo, edges in raw.get("edges", {}).items():
                    self._edges[repo] = [DependencyEdge(**{k: v for k, v in e.items() if k in edge_fields}) for e in edges]
                for repo, regs in raw.get("regions", {}).items():
                    self._regions[repo] = {k: DependencyRegion(**{k2: v2 for k2, v2 in v.items() if k2 in reg_fields}) for k, v in regs.items()}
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
            target_repo = self.repository or (next(iter(self._symbols.keys())) if len(self._symbols) == 1 else None)
            if target_repo and (len(self._symbols) <= 1):
                syms = self._symbols.get(target_repo, {})
                edges = self._edges.get(target_repo, [])
                regs = self._regions.get(target_repo, {})
                hyps = self._hypotheses.get(target_repo, {})

                commit_sha = self._commit_shas.get(target_repo)
                if not commit_sha and edges:
                    commit_sha = edges[0].commit_sha
                if not commit_sha and regs:
                    commit_sha = next(iter(regs.values())).version_sha
                if not commit_sha:
                    commit_sha = "HEAD"

                data = {
                    "repository": target_repo,
                    "commit_sha": commit_sha,
                    "symbols": {k: asdict(v) for k, v in syms.items()},
                    "edges": [asdict(e) for e in edges],
                    "regions": {k: asdict(v) for k, v in regs.items()},
                }
                if hyps:
                    data["hypotheses"] = {k: asdict(v) for k, v in hyps.items()}
            else:
                data = {
                    "symbols": {r: {k: asdict(v) for k, v in syms.items()} for r, syms in self._symbols.items()},
                    "edges": {r: [asdict(e) for e in edges] for r, edges in self._edges.items()},
                    "regions": {r: {k: asdict(v) for k, v in regs.items()} for r, regs in self._regions.items()},
                    "hypotheses": {r: {k: asdict(v) for k, v in hyps.items()} for r, hyps in self._hypotheses.items()},
                }
            self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to persist SoT: %s", exc)

    def replace_snapshot(
        self,
        repository: str,
        commit_sha: str,
        symbols: list[SymbolFact],
        edges: list[DependencyEdge],
        regions: list[DependencyRegion],
    ) -> None:
        """Atomic snapshot swap: cleanly replaces stale symbols, edges, and regions for repository."""
        self._commit_shas[repository] = commit_sha
        self._symbols[repository] = {s.id: s for s in symbols}
        self._edges[repository] = edges
        self._regions[repository] = {r.id: r for r in regions}
        self._persist()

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

    def find_symbols_by_name(self, repository: str, name: str) -> list[SymbolFact]:
        return [s for s in self._symbols.get(repository, {}).values() if s.name == name or s.qualname.endswith(f".{name}")]

    def get_callers_for_symbol(self, repository: str, symbol_id: str) -> list[DependencyEdge]:
        short_name = symbol_id.split(".")[-1]
        return [
            e for e in self._edges.get(repository, [])
            if e.to_symbol == symbol_id or e.to_symbol.endswith(f".{symbol_id}") or e.to_symbol.endswith(f".{short_name}")
        ]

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


def get_repo_storage_path(repository: str, base_dir: str | Path = "data/repos") -> Path:
    safe_name = repository.replace("/", "_").replace(":", "_")
    return Path(base_dir) / safe_name / "sot.json"


def get_default_store(repository: str | None = None) -> SourceOfTruthStore:
    env_path = os.getenv("SOT_STORAGE_PATH")
    if env_path:
        return SourceOfTruthStore(storage_path=env_path, repository=repository)
    if repository:
        return SourceOfTruthStore(storage_path=get_repo_storage_path(repository), repository=repository)
    return SourceOfTruthStore(storage_path="data/repos/default/sot.json")

