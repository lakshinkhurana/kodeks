"""NoSQL Source of Truth store backed by MongoDB / Document Collections."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Callable
from uuid import uuid4

from pymongo import ReturnDocument, WriteConcern
from pymongo.errors import DuplicateKeyError
from pymongo.read_preferences import ReadPreference

from arch.sot.db import get_db
from arch.sot.models import DependencyEdge, DependencyRegion, KnowledgeHypothesis, Provenance, SymbolFact

_SYM_FIELDS = {f.name for f in fields(SymbolFact)}
_EDGE_FIELDS = {f.name for f in fields(DependencyEdge)}
_REG_FIELDS = {f.name for f in fields(DependencyRegion)}
_HYP_FIELDS = {f.name for f in fields(KnowledgeHypothesis)}

_BATCH_SIZE = 512
_MAJORITY = WriteConcern(w="majority")


@dataclass(frozen=True)
class Snapshot:
    repository: str
    commit_sha: str
    generation: str | None
    repo_id: int | None = None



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

    def get_snapshot(
        self, repository: str, commit_sha: str | None = None, repo_id: int | None = None,
        *, include_legacy: bool = True,
    ) -> Snapshot | None:
        if commit_sha is None:
            pointer = self.db.sot_active.with_options(read_preference=ReadPreference.PRIMARY).find_one(
                {"_id": repository}, {"active": 1},
            )
            if pointer and (active := pointer.get("active")):
                if repo_id is None or active.get("repo_id") == repo_id:
                    return Snapshot(repository, active["commit_sha"], active["generation"], active.get("repo_id"))
                return None
        else:
            criteria = {"repository": repository, "commit_sha": commit_sha, "state": "ready"}
            if repo_id is not None:
                criteria["repo_id"] = repo_id
            manifest = self.db.sot_snapshots.with_options(read_preference=ReadPreference.PRIMARY).find_one(
                criteria, {"repo_id": 1}, sort=[("created_at", -1), ("_id", -1)],
            )
            if manifest:
                return Snapshot(repository, commit_sha, manifest["_id"], manifest.get("repo_id"))

        if include_legacy:
            legacy = self.db.repositories.find_one({"_id": repository})
            if (legacy and legacy.get("commit_sha") and (commit_sha is None or legacy["commit_sha"] == commit_sha)
                    and (repo_id is None or legacy.get("repo_id") == repo_id)):
                return Snapshot(repository, legacy["commit_sha"], None, legacy.get("repo_id"))
        return None

    def get_commit_sha(self, repository: str) -> str | None:
        snapshot = self.get_snapshot(repository)
        return snapshot.commit_sha if snapshot else None

    def begin_activation(self, repository: str) -> int:
        pointers = self.db.sot_active.with_options(write_concern=_MAJORITY)
        match = {"_id": repository}
        increment = {"$inc": {"epoch": 1}}
        try:
            marker = pointers.find_one_and_update(match, increment, upsert=True, return_document=ReturnDocument.AFTER)
        except DuplicateKeyError:
            marker = pointers.find_one_and_update(match, increment, return_document=ReturnDocument.AFTER)
        return marker["epoch"]

    def replace_snapshot(
        self,
        repository: str,
        commit_sha: str,
        symbols: list[SymbolFact],
        edges: list[DependencyEdge],
        regions: list[DependencyRegion],
        repo_id: int | None = None,
        *,
        activate: bool = True,
        activation_allowed: Callable[[], bool] | None = None,
        write_epoch: int | None = None,
    ) -> Snapshot:
        if any(item.provenance.commit_sha not in (commit_sha, "HEAD") for item in symbols):
            raise ValueError("Graph symbol belongs to another revision")
        if any(item.commit_sha not in (commit_sha, "HEAD") for item in edges):
            raise ValueError("Graph edge belongs to another revision")
        if any(item.version_sha not in (commit_sha, "HEAD") for item in regions):
            raise ValueError("Graph region belongs to another revision")
        if activate and write_epoch is None:
            write_epoch = self.begin_activation(repository)
        generation = uuid4().hex
        manifest = self.db.sot_snapshots.with_options(write_concern=_MAJORITY)
        manifest.insert_one({
            "_id": generation, "repository": repository, "commit_sha": commit_sha, "repo_id": repo_id,
            "created_at": datetime.now(timezone.utc), "state": "building",
        })
        self._insert_snapshot_facts(self.db.sot_symbols, symbols, repository, generation)
        self._insert_snapshot_facts(self.db.sot_edges, edges, repository, generation)
        self._insert_snapshot_facts(self.db.sot_regions, regions, repository, generation)
        published = manifest.update_one({"_id": generation, "state": "building"}, {"$set": {"state": "ready"}})
        if published.matched_count != 1:
            raise RuntimeError("Graph snapshot staging was abandoned")
        snapshot = Snapshot(repository, commit_sha, generation, repo_id)
        if activate and (activation_allowed is None or activation_allowed()):
            # A ready generation stays readable even when activation is rejected or the write result is unknown.
            pointers = self.db.sot_active.with_options(write_concern=_MAJORITY)
            pointers.update_one(
                {"_id": repository, "epoch": write_epoch, "published_epoch": {"$ne": write_epoch}},
                {"$set": {
                    "published_epoch": write_epoch,
                    "active": {"commit_sha": commit_sha, "generation": generation, "repo_id": repo_id},
                }},
            )
        return snapshot

    @staticmethod
    def _insert_snapshot_facts(collection, facts, repository: str, generation: str) -> None:
        unique = {fact.id: fact for fact in facts}
        if any(fact.repository != repository for fact in unique.values()):
            raise ValueError("Graph snapshot fact belongs to another repository")
        collection = collection.with_options(write_concern=_MAJORITY)
        batch = []
        for fact in unique.values():
            batch.append({**asdict(fact), "snapshot_id": generation})
            if len(batch) == _BATCH_SIZE:
                collection.insert_many(batch, ordered=False)
                batch = []
        if batch:
            collection.insert_many(batch, ordered=False)

    def purge_stale_staging(self, repository: str, before: datetime, limit: int = 16) -> int:
        """Abandon and remove only unpublished staging data. Run while indexing is stopped."""
        if limit < 1:
            return 0
        manifests = self.db.sot_snapshots.with_options(write_concern=_MAJORITY)
        query = {"repository": repository, "created_at": {"$lt": before}, "state": {"$in": ["building", "abandoned"]}}
        count = 0
        for item in manifests.find(query, {"_id": 1}).sort("created_at", 1).limit(limit):
            generation = item["_id"]
            if not manifests.update_one({**query, "_id": generation},
                                        {"$set": {"state": "abandoned"}}).matched_count:
                continue
            for collection in (self.db.sot_symbols, self.db.sot_edges, self.db.sot_regions):
                collection.with_options(write_concern=_MAJORITY).delete_many({"snapshot_id": generation})
            manifests.delete_one({"_id": generation, "state": "abandoned"})
            count += 1
        return count

    def has_symbols(self, repository: str) -> bool:
        collection, query = self._fact_scope(repository, "symbols", self.get_snapshot(repository))
        return collection.find_one(query, {"_id": 1}) is not None

    def _fact_scope(self, repository: str, kind: str, snapshot: Snapshot | None):
        if snapshot is not None:
            if snapshot.repository != repository:
                raise ValueError("Graph snapshot belongs to another repository")
            if snapshot.generation is not None:
                return (self.db[f"sot_{kind}"].with_options(read_preference=ReadPreference.PRIMARY),
                        {"snapshot_id": snapshot.generation})
        return self.db[kind], {"repository": repository}

    def save_symbols(self, symbols: list[SymbolFact]) -> None:
        for s in symbols:
            doc_id = f"{s.repository}:{s.id}"
            doc = {**asdict(s), "_id": doc_id}
            self.db.symbols.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_symbols(
        self, repository: str, files: list[str] | None = None, *, snapshot: Snapshot | None = None,
        symbol_ids: list[str] | None = None,
    ) -> list[SymbolFact]:
        if symbol_ids == []:
            return []
        snapshot = snapshot or self.get_snapshot(repository)
        collection, query = self._fact_scope(repository, "symbols", snapshot)
        if snapshot is not None and snapshot.generation is None:
            query["provenance.commit_sha"] = {"$in": [snapshot.commit_sha, "HEAD"]}
        if symbol_ids is not None:
            query["id"] = {"$in": symbol_ids}
        if files:
            paths = sorted({Path(file).as_posix() for file in files})
            if snapshot and snapshot.generation and not any(Path(file).is_absolute() for file in paths):
                query["rel_file"] = {"$in": paths}
            else:
                query["$or"] = [{"rel_file": {"$in": paths}}, {"file": {"$in": paths}}]
        docs = collection.find(query, {**dict.fromkeys(_SYM_FIELDS, 1), "_id": 0}).sort("id", 1)
        return [_doc_to_symbol(doc) for doc in docs]

    def resolve_symbol_ids(
        self, repository: str, symbol_ids: list[str], *, snapshot: Snapshot,
    ) -> dict[str, SymbolFact]:
        """Resolve exact IDs and unique aliases in the pinned snapshot.

        Canonical IDs win over aliases. The alias query uses the compound
        (snapshot_id, aliases) multikey index for staged snapshots.
        """
        if not symbol_ids:
            return {}
        collection, scope = self._fact_scope(repository, "symbols", snapshot)
        if snapshot.generation is None:
            scope["provenance.commit_sha"] = {"$in": [snapshot.commit_sha, "HEAD"]}
        requested = set(symbol_ids)
        projection = {**dict.fromkeys(_SYM_FIELDS, 1), "_id": 0}
        canonical = {doc["id"]: _doc_to_symbol(doc) for doc in
                     collection.find({**scope, "id": {"$in": sorted(requested)}}, projection)}
        unresolved = requested - canonical.keys()
        aliases = {}
        for doc in collection.find({**scope, "aliases": {"$in": sorted(unresolved)}}, projection):
            fact = _doc_to_symbol(doc)
            for alias in unresolved.intersection(fact.aliases):
                aliases.setdefault(alias, {})[fact.id] = fact
        return {**{alias: next(iter(matches.values())) for alias, matches in aliases.items()
                   if len(matches) == 1}, **canonical}

    def get_symbol(self, repository: str, symbol_id: str) -> SymbolFact | None:
        return next(iter(self.get_symbols(repository, symbol_ids=[symbol_id])), None)

    def find_symbols_by_name(self, repository: str, name: str) -> list[SymbolFact]:
        collection, query = self._fact_scope(repository, "symbols", self.get_snapshot(repository))
        docs = collection.find({**query, "name": name}, {**dict.fromkeys(_SYM_FIELDS, 1), "_id": 0})
        return [_doc_to_symbol(doc) for doc in docs]

    def get_callers_for_symbol(self, repository: str, symbol_id: str) -> list[DependencyEdge]:
        snapshot = self.get_snapshot(repository)
        collection, query = self._fact_scope(repository, "edges", snapshot)
        if (snapshot and snapshot.generation) or "." in symbol_id:
            query["to_symbol"] = symbol_id
        else:
            query["to_symbol"] = {"$regex": rf"(?:^|\.){re.escape(symbol_id)}$"}
        return [_doc_to_edge(doc) for doc in collection.find(query)]

    def get_neighbors(
        self, snapshot: Snapshot, symbol_ids: list[str], *, incoming: bool, limit: int,
    ) -> list[DependencyEdge]:
        if not symbol_ids or limit < 1:
            return []
        collection, query = self._fact_scope(snapshot.repository, "edges", snapshot)
        if snapshot.generation is None:
            query["commit_sha"] = {"$in": [snapshot.commit_sha, "HEAD"]}
        key, other = ("to_symbol", "from_symbol") if incoming else ("from_symbol", "to_symbol")
        query[key] = {"$in": sorted(set(symbol_ids))}
        docs = collection.find(query, {**dict.fromkeys(_EDGE_FIELDS, 1), "_id": 0})
        return [_doc_to_edge(doc) for doc in docs.sort([(key, 1), (other, 1), ("id", 1)]).limit(limit)]

    def save_edges(self, edges: list[DependencyEdge]) -> None:
        for e in edges:
            doc_id = e.id if e.id.startswith(f"{e.repository}:") else f"{e.repository}:{e.id}"
            doc = {**asdict(e), "_id": doc_id}
            self.db.edges.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_edges(self, repository: str, commit_sha: str | None = None) -> list[DependencyEdge]:
        snapshot = self.get_snapshot(repository, None if commit_sha == "HEAD" else commit_sha)
        if commit_sha and commit_sha != "HEAD" and snapshot is None and self.get_snapshot(repository):
            return []
        collection, query = self._fact_scope(repository, "edges", snapshot)
        if not snapshot or snapshot.generation is None:
            sha = commit_sha or (snapshot.commit_sha if snapshot else None)
            if sha and sha != "HEAD":
                query["commit_sha"] = {"$in": [sha, "HEAD"]}
        return [_doc_to_edge(doc) for doc in collection.find(query)]

    def save_regions(self, regions: list[DependencyRegion]) -> None:
        for r in regions:
            doc_id = r.id if r.id.startswith(f"{r.repository}:") else f"{r.repository}:{r.id}"
            doc = {**asdict(r), "_id": doc_id}
            self.db.regions.replace_one({"_id": doc_id}, doc, upsert=True)

    def get_regions(self, repository: str, version_sha: str | None = None) -> list[DependencyRegion]:
        snapshot = self.get_snapshot(repository, None if version_sha == "HEAD" else version_sha)
        if version_sha and version_sha != "HEAD" and snapshot is None and self.get_snapshot(repository):
            return []
        collection, query = self._fact_scope(repository, "regions", snapshot)
        if not snapshot or snapshot.generation is None:
            sha = version_sha or (snapshot.commit_sha if snapshot else None)
            if sha and sha != "HEAD":
                query["version_sha"] = {"$in": [sha, "HEAD"]}
        return [_doc_to_region(doc) for doc in collection.find(query)]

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
