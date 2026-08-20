"""Data models for the NoSQL Source of Truth with strict provenance and trust tiers."""
from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from typing import Any


def _utcnow_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@dataclass
class Provenance:
    """Tracks origin, commit SHA, and verification status of repository knowledge."""
    source: str  # "ast" | "analysis" | "model" | "human"
    commit_sha: str = "HEAD"
    timestamp: str = field(default_factory=_utcnow_iso)
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SymbolFact:
    """Deterministic AST fact directly observed from source code."""
    id: str
    repository: str
    module: str
    name: str
    qualname: str
    file: str
    rel_file: str
    start_line: int
    end_line: int
    ast_hash: str
    class_name: str | None = None
    docstring: str | None = None
    parameters: list[str] = field(default_factory=list)
    return_type: str | None = None
    decorators: list[str] = field(default_factory=list)
    is_async: bool = False
    provenance: Provenance = field(default_factory=lambda: Provenance(source="ast", verified=True))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SymbolFact:
        data = data.copy()
        if "provenance" in data and isinstance(data["provenance"], dict):
            data["provenance"] = Provenance(**data["provenance"])
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class DependencyEdge:
    """Deterministic call relationship between functions."""
    id: str
    repository: str
    from_symbol: str
    to_symbol: str
    call_site: dict[str, Any] = field(default_factory=dict)
    commit_sha: str = "HEAD"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DependencyEdge:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class DependencyRegion:
    """Version-aware grouping of related symbols and their upstream callers."""
    id: str
    repository: str
    region_name: str
    version_sha: str
    root_modules: list[str] = field(default_factory=list)
    member_symbols: list[str] = field(default_factory=list)
    upstream_callers: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DependencyRegion:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class KnowledgeHypothesis:
    """Model-generated hypothesis or rule. Never treated as truth unless verified."""
    id: str
    repository: str
    category: str
    statement: str
    provenance: Provenance = field(default_factory=lambda: Provenance(source="model", verified=False))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KnowledgeHypothesis:
        data = data.copy()
        if "provenance" in data and isinstance(data["provenance"], dict):
            data["provenance"] = Provenance(**data["provenance"])
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
