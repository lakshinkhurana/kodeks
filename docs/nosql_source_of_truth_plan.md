# Implementation Plan: NoSQL Repository Source of Truth (SoT) & Self-Iterating Architecture

## Goal Description
Build a **NoSQL-backed Repository Source of Truth (SoT)** engine for Codin-Cool that transforms the AI code reviewer from a stateless diff reader into a context-aware, continuously learning repository expert. 

The system will:
1. Store deterministic AST code intelligence (symbols, call graphs, import graphs, file boundaries) alongside model-generated semantic metadata (docstrings, architectural contracts, invariants).
2. Model **Version-Based Dependency Regions** across git commit SHAs, enabling blast-radius impact analysis for incoming pull requests.
3. Establish a **Self-Iterating Feedback Loop** where the model enriches and refines the SoT as it processes pull requests and learns from merged code and human developer feedback.
4. Implement a multi-layered **Anti-Hallucination Verification Framework** ensuring that the LLM only reasons over verified AST structures and diff hunks.

---

## User Review Required

> [!IMPORTANT]
> **NoSQL Backend Selection**:
> We propose an abstract document store interface (`SoTStore`) with two concrete implementations:
> 1. **Embedded / Local**: `TinyDB` / SQLite JSON for zero-dependency local development and CI testing.
> 2. **Production**: MongoDB / Azure CosmosDB / AWS DocumentDB for distributed, multi-tenant PR processing.
>
> Please confirm if MongoDB / Mongo-compatible API is preferred for your production NoSQL deployment.

> [!WARNING]
> **Storage & Token Scaling**:
> Graphing every file and generating docstrings on a large repo consumes LLM tokens during initial indexing. To manage costs, the initial AST extraction is 100% deterministic (0 tokens), and LLM semantic enrichment is batched, cached by content hash, and generated on-demand or asynchronously.

---

## Architecture & Data Flow

```mermaid
flowchart TB
    subgraph Ingestion["1. Ingestion & Analysis"]
        PR[GitHub PR Event] --> Webhook[FastAPI Webhook / Worker]
        Webhook --> DiffFetch[Fetch PR Diff & Metadata]
        DiffFetch --> ASTParser[AST Parser & Symbol Extractor]
    end

    subgraph SoT_Store["2. NoSQL Source of Truth (Document Store)"]
        direction TB
        RepoDoc[Repository Doc\nowner/repo, branches, head_sha]
        SymbolColl[(Symbols Collection\nid, qualname, AST hash, docstring, contract)]
        GraphColl[(Call & Dependency Graph\ncaller -> callee, call sites, import links)]
        RegionColl[(Versioned Dependency Regions\nregion_id, commit_sha, subgraphs, invariants)]
        RuleColl[(Learned Invariants & Conventions\nrepo patterns, anti-patterns, confidence)]
        FeedbackColl[(Review & Feedback Log\nPR findings, accepted/rejected comments)]
    end

    subgraph Intelligence["3. Context Builder & Reviewer"]
        ASTParser --> ImpactEngine[Blast Radius & Region Diff Engine]
        SoT_Store <--> ImpactEngine
        ImpactEngine --> ContextAssembler[Context Assembler\nDiff + Region Slices + Learned Invariants]
        ContextAssembler --> LLM[LLM Review Engine]
    end

    subgraph Verification["4. Anti-Hallucination Grounding Layer"]
        LLM --> RawComments[Raw LLM JSON Findings]
        RawComments --> ASTChecker[Deterministic AST Validator\nPath, Line & Symbol Check]
        RawComments --> GraphFactChecker[Call Graph Fact Checker\nEdge & Call Validation]
        RawComments --> DiffValidator[Changed-Line Filter\ncore/diff_parser.py]
        DiffValidator --> ValidReview[Verified High-Confidence Review]
    end

    subgraph FeedbackLoop["5. Self-Iteration & Learning Loop"]
        ValidReview --> GHAction[Post GitHub Review]
        GHAction --> PRMerge[PR Merged / Developer Reactions]
        PRMerge --> DeltaUpdater[Incremental SoT Updater]
        DeltaUpdater --> RegionColl
        PRMerge --> MemoryLearner[Convention & Invariant Synthesizer]
        MemoryLearner --> RuleColl
    end
```

---

## Document Schemas (NoSQL Collections)

### 1. `symbols` (Collection)
Stores symbols (functions, methods, classes) with deterministic AST facts and LLM-enriched contracts:
```json
{
  "_id": "owner/repo:core.github_auth.get_installation_token",
  "repository": "owner/repo",
  "module": "core.github_auth",
  "name": "get_installation_token",
  "qualname": "get_installation_token",
  "class_name": null,
  "file": "core/github_auth.py",
  "start_line": 40,
  "end_line": 59,
  "ast_hash": "sha256:8f4c2e...",
  "docstring": "Retrieve and cache installation access tokens with a 5-minute safety margin.",
  "parameters": ["installation_id: int"],
  "return_type": "str",
  "side_effects": ["network_io", "in_memory_cache_write"],
  "semantic_contract": "Returns valid bearer token string. Throws RuntimeError on empty token.",
  "version_tags": ["commit:a1b2c3d", "v1.0.0"],
  "last_updated_at": "2026-08-19T17:30:00Z"
}
```

### 2. `edges` (Collection)
Stores call graphs, import dependencies, and type references:
```json
{
  "_id": "owner/repo:edge:core.github_auth.get_installation_token->core.github_auth._create_jwt",
  "repository": "owner/repo",
  "from_symbol": "core.github_auth.get_installation_token",
  "to_symbol": "core.github_auth._create_jwt",
  "edge_type": "calls",
  "call_site": {
    "file": "core/github_auth.py",
    "line": 48,
    "expression": "_create_jwt()"
  },
  "is_cross_module": false,
  "commit_sha": "a1b2c3d"
}
```

### 3. `dependency_regions` (Collection)
Represents functional clusters/domains bound to specific versions (commit SHAs):
```json
{
  "_id": "owner/repo:region:auth_subsystem:commit_a1b2c3d",
  "repository": "owner/repo",
  "region_name": "github_auth_subsystem",
  "version_sha": "a1b2c3d",
  "root_modules": ["core.github_auth", "core.github_api"],
  "member_symbols": [
    "core.github_auth.get_installation_token",
    "core.github_auth._create_jwt",
    "core.github_auth._private_key",
    "core.github_api._headers",
    "core.github_api.fetch_pr_diff",
    "core.github_api.create_pr_review"
  ],
  "external_dependencies": ["httpx", "jwt", "requests"],
  "invariants": [
    "Installation tokens must be cached with an expiration buffer (>300s).",
    "Private key path must support absolute paths and project-relative paths."
  ],
  "blast_radius_score": 0.85,
  "upstream_callers": ["reviewer.process_pull_request_review", "reviewer.sendRequest"],
  "created_at": "2026-08-19T17:30:00Z"
}
```

### 4. `repo_invariants` (Learned Conventions & Rules)
Stores rules extracted automatically by the model during review sessions and repository analysis:
```json
{
  "_id": "owner/repo:rule:http_client_standard",
  "repository": "owner/repo",
  "category": "library_usage",
  "rule": "Use httpx for all asynchronous/core HTTP operations rather than standard requests.",
  "evidence_symbols": ["core.github_api", "core.github_auth"],
  "confidence": 0.95,
  "violations_count": 0,
  "last_confirmed_sha": "a1b2c3d"
}
```

### 5. `review_feedback_log` (Continuous Learning Log)
```json
{
  "_id": "owner/repo:pr:42:review_1",
  "repository": "owner/repo",
  "pr_number": 42,
  "head_sha": "f9e8d7c",
  "comments": [
    {
      "path": "core/github_auth.py",
      "line": 45,
      "symbol_id": "core.github_auth.get_installation_token",
      "finding": "Cache TTL check missing boundary condition.",
      "outcome": "accepted_by_author"
    }
  ],
  "model_iteration_notes": "Author agreed with boundary check. Updated symbol contract."
}
```

---

## Anti-Hallucination Strategies

Hallucinations in automated code reviews destroy developer trust. We enforce a 6-tier defense-in-depth framework:

```mermaid
flowchart TD
    Raw[LLM Candidate Comment] --> T1{Tier 1: Diff Validity}
    T1 -- Invalid Line / File --> Reject1[Drop: Not in added lines]
    T1 -- Valid --> T2{Tier 2: AST Grounding}
    
    T2 -- Referenced Non-existent Symbol --> Reject2[Drop: Hallucinated symbol/method]
    T2 -- Valid --> T3{Tier 3: Graph Fact Check}
    
    T3 -- False Caller/Callee claim --> Reject3[Drop: Hallucinated relationship]
    T3 -- Valid --> T4{Tier 4: AST Hash Staleness}
    
    T4 -- Stale Cache / Outdated context --> Refresh[Re-parse node AST]
    Refresh --> T5
    T4 -- Fresh --> T5{Tier 5: Evidence Citation Check}
    
    T5 -- Missing Code Quote / Citation --> Reject4[Drop: Uncited speculative claim]
    T5 -- Valid --> T6[Tier 6: Output Gate: Valid GitHub Comment]
```

### Key Anti-Hallucination Safeguards:
1. **Deterministic Structural Backbone**:
   - Symbols, line spans, imports, and call sites are **always** produced by Python's `ast` parser, never guessed by an LLM.
2. **Citation-Enforced Prompts**:
   - The LLM must include exact code excerpts and symbol IDs in its JSON response.
3. **AST Symbol Existence Verifier**:
   - Every comment targeting a function or class is verified against the AST symbol table for that file at that specific `head_sha`.
4. **Call-Graph Fact Checking**:
   - If an LLM claims *"Function A breaks caller B"*, the validator verifies whether an edge `(B -> A)` actually exists in the `edges` collection. If no path exists, the claim is flagged as ungrounded speculation.
5. **AST Hash Staleness Guard**:
   - Nodes are keyed by `ast_hash = sha256(ast.dump(node))`. If formatting changes but AST is identical, cache hits are preserved. If AST changes, old semantic contracts are invalidated immediately.
6. **Strict Hunk Boundary Filtering**:
   - Existing `core/diff_parser.py` logic guarantees comments can only be anchored to lines with `+` in the unified diff.

---

## Self-Iterating Model Learning Loop

How the system continuously updates its Source of Truth and gets smarter:

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer / GitHub
    participant Receiver as FastAPI Webhook
    participant SoT as NoSQL SoT Store
    participant Parser as AST & Region Parser
    participant LLM as LLM Intelligence
    participant Reviewer as Reviewer Engine

    Note over Dev,Reviewer: Step 1: PR Ingestion & Review
    Dev->>Receiver: PR Opened (head_sha: H1, base_sha: B1)
    Receiver->>Parser: Extract modified AST nodes
    Parser->>SoT: Query base regions & symbols
    SoT-->>Parser: Region subgraphs & invariants
    Parser->>Reviewer: Build blast-radius context slice
    Reviewer->>LLM: Review diff with Region Context
    LLM-->>Reviewer: Structured comments + discovered invariants
    Reviewer->>Dev: Post verified inline comments

    Note over Dev,Reviewer: Step 2: Continuous Learning on PR Merge / Updates
    Dev->>Receiver: PR Merged into main
    Receiver->>Parser: Incremental re-index (only changed files)
    Parser->>SoT: Update Symbols & create new Versioned Region (H1)
    Parser->>LLM: Synthesize updated domain contracts & invariants
    LLM-->>SoT: Write refined Symbol contracts & Repo Rules
    SoT-->>SoT: Log PR feedback & update rule confidence scores
```

### Self-Iteration Mechanics:
1. **Incremental Delta Indexing**:
   - When files change in a PR, only modified files are AST-parsed.
   - Nodes that did not change retain their IDs, hashes, and existing docstrings without re-querying the LLM.
2. **Versioned Dependency Region Snapshots**:
   - When a commit is merged or a major tag is cut, a new snapshot of `dependency_regions` is tagged with the commit SHA, preserving historical evolution.
3. **Convention & Invariant Extraction**:
   - After analyzing multiple PRs, a background synthesis job analyzes common patterns (e.g. error handling conventions, naming schemes, forbidden dependencies) and stores them in `repo_invariants`.
4. **Human Feedback Reinforcement**:
   - If a developer replies or merges without modifying the flagged line, confidence in the rule increases. If dismissed, the false-positive rule is penalized.

---

## Proposed Changes & File Architecture

```
arch/
├── graph.py                    [MODIFY] Add AST hashing, class hierarchy, parameter/return extraction
├── sot/                        [NEW] Source of Truth Package
│   ├── __init__.py             [NEW] Exports
│   ├── store.py                [NEW] Abstract SoTStore + Mongo & TinyDB backends
│   ├── schemas.py              [NEW] Pydantic models for Symbols, Edges, Regions, Invariants
│   ├── indexer.py              [NEW] Full & Incremental AST Repository Indexer
│   ├── region_builder.py       [NEW] Version-based dependency region clustering & blast radius calculator
│   ├── grounder.py             [NEW] Multi-tier Anti-Hallucination & AST Grounding Verifier
│   └── learner.py              [NEW] Continuous learning & invariant synthesis engine
core/
├── diff_parser.py              [MODIFY] Support AST-node-aware hunk mapping
├── github_api.py               [MODIFY] Add commit-sha metadata helpers
reviewer.py                     [MODIFY] Integrate SoT region context & grounding pipeline
tests/
├── test_sot_store.py           [NEW] Test store CRUD and querying
├── test_sot_indexer.py         [NEW] Test incremental AST indexing & hash detection
├── test_region_builder.py      [NEW] Test versioned dependency regions & blast radius
├── test_grounder.py            [NEW] Test anti-hallucination validation filters
└── test_learner.py             [NEW] Test self-iteration & convention learning
```

---

### Implementation Details by Component

#### 1. Source of Truth Storage Layer (`arch/sot/store.py` & `schemas.py`)
- Pydantic models for `SymbolNode`, `EdgeNode`, `DependencyRegion`, `RepoInvariant`, `ReviewFeedback`.
- Abstract class `BaseSoTStore` with methods:
  - `upsert_symbols(symbols: list[SymbolNode])`
  - `get_symbols_for_files(repo: str, files: list[str]) -> list[SymbolNode]`
  - `get_dependency_region(repo: str, region_id: str, version_sha: str) -> DependencyRegion`
  - `get_impacted_regions(repo: str, changed_files: list[str]) -> list[DependencyRegion]`
  - `save_versioned_snapshot(repo: str, version_sha: str)`
- Concrete backends:
  - `TinyDBSoTStore`: Local JSON storage (no external daemon needed).
  - `MongoSoTStore`: Production MongoDB / CosmosDB document storage.

#### 2. AST Enhancer & Repository Indexer (`arch/graph.py` & `arch/sot/indexer.py`)
- Enhances `_Collector` in `arch/graph.py` to extract:
  - `ast_hash`: SHA256 of canonical AST dump (`ast.dump(node)`).
  - Parameter signatures, async tags, decorator names, and return annotations.
- `indexer.py`:
  - Scans files, compares existing `ast_hash` in SoT store.
  - If hash matches: skips LLM enrichment (0 cost).
  - If hash changed or new: parses AST, updates symbols and edges in SoT.

#### 3. Version-Based Dependency Region Engine (`arch/sot/region_builder.py`)
- Clusters tightly coupled symbols into named regions (e.g. `auth_subsystem`, `webhook_ingestion`, `diff_analysis`).
- Algorithms:
  - Community detection on the call graph (connected components / modularity clustering).
  - Directory & module hierarchy clustering fallback.
- Calculates **Blast Radius**:
  - Given changed functions in a PR diff, traverses caller edges up to depth $k$ (e.g., $k=2$) to identify all potentially impacted upstream functions across files.
- Generates a compact region slice string to pass to the LLM prompt.

#### 4. Anti-Hallucination Grounding Engine (`arch/sot/grounder.py`)
- Runs after LLM returns review comments.
- Performs:
  1. `validate_changed_lines()` (diff hunk boundary).
  2. `validate_symbol_existence()` (verifies that cited functions/classes exist in AST).
  3. `validate_call_claims()` (verifies that cited caller/callee relations exist in SoT call graph).
  4. Discards ungrounded or speculative claims before posting to GitHub.

#### 5. Self-Iterating Learner (`arch/sot/learner.py`)
- `record_review_feedback(pr_number, comments, outcome)`
- `synthesize_repo_invariants(repo_id)`: Periodically clusters common review patterns and generates codified rules in `repo_invariants`.
- `update_symbol_contracts(repo_id, validated_findings)`: Enriches symbol descriptions when new side-effects or constraints are discovered during reviews.

#### 6. Reviewer Integration (`reviewer.py`)
- In `sendRequest()`:
  1. Parse diff and identify changed files.
  2. Query SoT for impacted `DependencyRegions` and relevant `RepoInvariants`.
  3. Formulate enhanced prompt containing:
     - PR Diff
     - Active Dependency Region subgraphs & contracts
     - Repository-specific conventions
  4. Call LLM.
  5. Run `grounder.validate_review_comments_grounded(raw_comments, diff, sot_store)`.
  6. Post validated review to GitHub and notify via email.
  7. Schedule background SoT update task.

---

## Verification Plan

### Automated Tests
Run unit and integration test suite:
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

Specific test suites to implement:
1. **`tests/test_sot_store.py`**:
   - CRUD operations on symbols, edges, regions, and rules.
   - Version snapshotting and querying by commit SHA.
2. **`tests/test_sot_indexer.py`**:
   - Incremental indexing: modifying 1 file updates only that file's symbols and preserves unaffected hashes.
3. **`tests/test_region_builder.py`**:
   - Cluster verification on `tests/fixtures_graph`.
   - Blast radius calculation: verify that changing `helpers.external` correctly detects `service.Worker.run` as impacted.
4. **`tests/test_grounder.py`**:
   - Test discarding of hallucinated line numbers.
   - Test discarding of non-existent function claims.
   - Test discarding of fabricated call relationships.
5. **`tests/test_learner.py`**:
   - Invariant synthesis from feedback fixtures.

### Manual Verification
1. Run local indexing on the `codin-cool` codebase:
   ```bash
   python -m arch.sot.indexer --root . --store tinydb --output sot_data.json
   ```
2. Inspect the generated regions and symbol hashes.
3. Simulate a PR review modifying `core/github_auth.py` and verify that the LLM receives the `github_auth` dependency region context and that invalid/hallucinated findings are stripped.
