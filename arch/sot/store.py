"""NoSQL Source of Truth store backed by MongoDB / Document Collections."""
from __future__ import annotations

from dataclasses import asdict, fields
import logging
from pathlib import Path
from typing import Any

from arch.sot.db import get_db
from arch.sot.models import DependencyEdge, DependencyRegion, KnowledgeHypothesis, Provenance, SymbolFact

logger = logging.getLogger(__name__)

_SYM_FIELDS = {f.name for f in fields(SymbolFact)}
_EDGE_FIELDS = {f.name for f in fields(DependencyEdge)}
_REG_FIELDS = {f.name for f in fields(DependencyRegion)}
_HYP_FIELDS = {f.name for f in fields(KnowledgeHypothesis)}


def _doc_to_symbol(doc: dict[str, Any]) -> SymbolFact:
    data = {k: v for k, v in doc.items() if k in _SYM_FIELDS}
    prov = data.get("provenance")
    if isinstance(prov, dict):
        data["provenance"] = Provenance(**prov)
    elif not isinstance(prov, Provenance):
        data["provenance"] = Provenance(source="ast", verified=True)
    return SymbolFact(**data)


def _doc_to_edge(doc: dict[str, Any]) -> DependencyEdge:
    data = {k: v for k, v in doc.items() if k in _EDGE_FIELDS}
    return DependencyEdge(**data)


def _doc_to_region(doc: dict[str, Any]) -> DependencyRegion:
    data = {k: v for k, v in doc.items() if k in _REG_FIELDS}
    return DependencyRegion(**data)


def _doc_to_hypothesis(doc: dict[str, Any]) -> KnowledgeHypothesis:
    data = {k: v for k, v in doc.items() if k in _HYP_FIELDS}
    prov = data.get("provenance")
    if isinstance(prov, dict):
        data["provenance"] = Provenance(**prov)
    elif not isinstance(prov, Provenance):
        data["provenance"] = Provenance(source="model", verified=False)
    return KnowledgeHypothesis(**data)


class SourceOfTruthStore:
    """Document store for repository AST facts, dependency regions, and candidate hypotheses.
    
    Uses MongoDB collections (repositories, symbols, edges, regions, hypotheses) as the
    authoritative source of truth. No local JSON persistence is used.
    """

    def __init__(
        self,
        storage_path: str | Path | None = None,
        repository: str | None = None,
        db: Any = None,
    ):
        self.repository = repository
        self.storage_path = Path(storage_path) if storage_path else None
        self.db = db if db is not None else get_db()
        # storage_path is deprecated and retained only for backward-compatible call signatures

    def set_commit_sha(self, repository: str, commit_sha: str, repo_id: int | None = None) -> None:
        self.db.repositories.replace_one(
            {"_id": repository},
            {"_id": repository, "repository": repository, "commit_sha": commit_sha, "repo_id": repo_id},
            upsert=True,
        )

    def get_commit_sha(self, repository: str) -> str | None:
        doc = self.db.repositories.find_one({"_id": repository})
        return doc.get("commit_sha") if doc else None

    def replace_snapshot(
        self,
        repository: str,
        commit_sha: str,
        symbols: list[SymbolFact],
        edges: list[DependencyEdge],
        regions: list[DependencyRegion],
        repo_id: int | None = None,
    ) -> None:
        """Publish the snapshot revision after its facts have been written."""
        self.db.repositories.delete_one({"_id": repository})
        self.db.symbols.delete_many({"repository": repository})
        self.db.edges.delete_many({"repository": repository})
        self.db.regions.delete_many({"repository": repository})

        if symbols:
            self.save_symbols(symbols)
        if edges:
            self.save_edges(edges)
        if regions:
            self.save_regions(regions)
        self.set_commit_sha(repository, commit_sha, repo_id)

    def has_symbols(self, repository: str) -> bool:
        return self.db.symbols.find_one({"repository": repository}, {"_id": 1}) is not None

    def save_symbols(self, symbols: list[SymbolFact]) -> None:
        for s in symbols:
            doc_id = f"{s.repository}:{s.id}"
            doc = {**asdict(s), "_id": doc_id}
            self.db.symbols.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_symbols(self, repository: str, files: list[str] | None = None) -> list[SymbolFact]:
        docs = list(self.db.symbols.find({"repository": repository}))
        syms = [_doc_to_symbol(d) for d in docs]
        if not files:
            return syms
        norm = {Path(f).as_posix() for f in files}
        return [
            s for s in syms
            if Path(s.file).as_posix() in norm or (s.rel_file and Path(s.rel_file).as_posix() in norm)
        ]

    def get_symbol(self, repository: str, symbol_id: str) -> SymbolFact | None:
        doc_id = f"{repository}:{symbol_id}"
        doc = self.db.symbols.find_one({"_id": doc_id})
        if not doc:
            doc = self.db.symbols.find_one({"repository": repository, "id": symbol_id})
        return _doc_to_symbol(doc) if doc else None

    def find_symbols_by_name(self, repository: str, name: str) -> list[SymbolFact]:
        docs = self.db.symbols.find({"repository": repository})
        results = []
        for d in docs:
            sym_name = d.get("name", "")
            qualname = d.get("qualname", "")
            if sym_name == name or qualname.endswith(f".{name}"):
                results.append(_doc_to_symbol(d))
        return results

    def get_callers_for_symbol(self, repository: str, symbol_id: str) -> list[DependencyEdge]:
        short_name = symbol_id.split(".")[-1]
        docs = self.db.edges.find({"repository": repository})
        results = []
        for d in docs:
            to_sym = d.get("to_symbol", "")
            if to_sym == symbol_id or to_sym.endswith(f".{symbol_id}") or to_sym.endswith(f".{short_name}"):
                results.append(_doc_to_edge(d))
        return results

    def save_edges(self, edges: list[DependencyEdge]) -> None:
        for e in edges:
            doc_id = e.id if e.id.startswith(f"{e.repository}:") else f"{e.repository}:{e.id}"
            doc = {**asdict(e), "_id": doc_id}
            self.db.edges.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_edges(self, repository: str, commit_sha: str | None = None) -> list[DependencyEdge]:
        query: dict[str, Any] = {"repository": repository}
        docs = self.db.edges.find(query)
        edges = [_doc_to_edge(d) for d in docs]
        return [
            e for e in edges
            if not commit_sha or commit_sha == "HEAD" or e.commit_sha in (commit_sha, "HEAD")
        ]

    def save_regions(self, regions: list[DependencyRegion]) -> None:
        for r in regions:
            doc_id = r.id if r.id.startswith(f"{r.repository}:") else f"{r.repository}:{r.id}"
            doc = {**asdict(r), "_id": doc_id}
            self.db.regions.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_regions(self, repository: str, version_sha: str | None = None) -> list[DependencyRegion]:
        query: dict[str, Any] = {"repository": repository}
        docs = self.db.regions.find(query)
        regs = [_doc_to_region(d) for d in docs]
        return [
            r for r in regs
            if not version_sha or version_sha == "HEAD" or r.version_sha in (version_sha, "HEAD")
        ]

    def get_impacted_regions(
        self,
        repository: str,
        changed_files: list[str],
        version_sha: str | None = None,
    ) -> list[DependencyRegion]:
        regions = self.get_regions(repository, version_sha)
        changed_symbols = {s.id for s in self.get_symbols(repository, changed_files)}
        return [
            r for r in regions
            if any(s in changed_symbols for s in r.member_symbols)
            or any(any(m in f.replace("/", ".") for m in r.root_modules) for f in changed_files)
        ]

    def save_hypothesis(self, hypothesis: KnowledgeHypothesis) -> None:
        doc_id = (
            hypothesis.id
            if hypothesis.id.startswith(f"{hypothesis.repository}:")
            else f"{hypothesis.repository}:{hypothesis.id}"
        )
        doc = {**asdict(hypothesis), "_id": doc_id}
        self.db.hypotheses.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_hypotheses(self, repository: str, verified_only: bool = False) -> list[KnowledgeHypothesis]:
        query: dict[str, Any] = {"repository": repository}
        if verified_only:
            query["provenance.verified"] = True
        docs = self.db.hypotheses.find(query)
        return [_doc_to_hypothesis(d) for d in docs]


def get_repo_storage_path(repository: str, base_dir: str | Path = "data/repos") -> Path:
    """Deprecated path helper retained for backward compatibility."""
    safe_name = repository.replace("/", "_").replace(":", "_")
    return Path(base_dir) / safe_name / "sot.json"


def get_default_store(repository: str | None = None) -> SourceOfTruthStore:
    """Return SourceOfTruthStore connected to the authoritative NoSQL database."""
    return SourceOfTruthStore(repository=repository)
