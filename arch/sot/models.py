"""Data models for the NoSQL Source of Truth."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Provenance:
    source: str  # "ast" | "analysis" | "model" | "human"
    commit_sha: str = "HEAD"
    timestamp: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())
    verified: bool = False


@dataclass
class SymbolFact:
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
    aliases: list[str] = field(default_factory=list)


@dataclass
class DependencyEdge:
    id: str
    repository: str
    from_symbol: str
    to_symbol: str
    call_site: dict[str, Any] = field(default_factory=dict)
    commit_sha: str = "HEAD"


@dataclass
class DependencyRegion:
    id: str
    repository: str
    region_name: str
    version_sha: str
    root_modules: list[str] = field(default_factory=list)
    member_symbols: list[str] = field(default_factory=list)
    upstream_callers: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())


@dataclass
class KnowledgeHypothesis:
    id: str
    repository: str
    category: str
    statement: str
    evidence_files: list[str] = field(default_factory=list)
    provenance: Provenance = field(default_factory=lambda: Provenance(source="model", verified=False))

