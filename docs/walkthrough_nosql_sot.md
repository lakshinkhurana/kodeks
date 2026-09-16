# Walkthrough: NoSQL Source of Truth (SoT), Versioned Dependency Regions & Anti-Hallucination Architecture

We have implemented the NoSQL-backed Repository Source of Truth (SoT) and continuous intelligence system for Codin-Cool as planned.

---

## Key Components Implemented

### 1. Source of Truth Storage Layer ([`arch/sot/store.py`](file:///home/lakshin/code/codin-cool/arch/sot/store.py) & [`schemas.py`](file:///home/lakshin/code/codin-cool/arch/sot/schemas.py))
- **`BaseSoTStore`**: Abstract document store interface with full CRUD and querying for symbols, call graph edges, dependency regions, repo invariants, review feedback, and version snapshots.
- **`EmbeddedJsonSoTStore`**: Zero-dependency, lightweight in-memory and atomic JSON store for local development, CI/CD, and single-instance deployments.
- **`MongoSoTStore`**: Production MongoDB / CosmosDB document storage backend with automatic fallback to embedded storage when MongoDB is unavailable.
- **Data Models**:
  - `SymbolNode`: Extracted AST symbols with SHA-256 AST hashes (`ast_hash`), parameter signatures, return types, decorators, async tags, docstrings, and semantic contracts.
  - `EdgeNode`: Caller-to-callee relationships with call site metadata and cross-module tracking.
  - `DependencyRegion`: Version-tagged architectural subgraphs (commit SHA) with member symbols, upstream callers, external dependencies, and blast-radius scores.
  - `RepoInvariant`: Learned rules and conventions with confidence ratings and violation counters.
  - `ReviewFeedback`: Pull request feedback logs with accepted/dismissed outcomes.

### 2. AST Enhancer & Repository Indexer ([`arch/graph.py`](file:///home/lakshin/code/codin-cool/arch/graph.py) & [`arch/sot/indexer.py`](file:///home/lakshin/code/codin-cool/arch/sot/indexer.py))
- **Deterministic AST Hashing**: Computes SHA-256 hashes of the canonical AST structure (`compute_ast_hash`).
- **Incremental Delta Indexing**: Compares incoming AST hashes against indexed symbols in the SoT. Unchanged symbols skip LLM enrichment, saving tokens and indexing time.
- **Global Call Graph Builder**: Maps multi-file callers to callees across the entire repository.

### 3. Version-Based Dependency Region Engine ([`arch/sot/region_builder.py`](file:///home/lakshin/code/codin-cool/arch/sot/region_builder.py))
- **Community & Module Clustering**: Groups symbols into named dependency regions (e.g. `core.github_auth_region`, `reviewer_region`).
- **Blast Radius & Impact Analysis**: Performs reverse call-graph traversal (BFS up to depth $k$) starting from modified files in a PR diff to calculate blast-radius scores and locate all potentially affected upstream callers.
- **Context Prompt Formulation**: Generates bounded architectural context slices, upstream caller lists, and active invariants for injection into LLM review prompts.

### 4. Multi-Tier Anti-Hallucination Grounder ([`arch/sot/grounder.py`](file:///home/lakshin/code/codin-cool/arch/sot/grounder.py))
- **Tier 1 (Diff Hunk Boundary)**: Drops comments on lines that were not added (`+`) in the unified PR diff.
- **Tier 2 (AST Symbol Grounding)**: Verifies that cited classes, functions, and methods actually exist in the repository AST.
- **Tier 3 (Call Graph Fact-Checking)**: Verifies claims like *"calls `Worker.run`"* or *"breaks `helper`"* against real edges in the AST call graph.

### 5. Continuous Learning & Self-Iteration Engine ([`arch/sot/learner.py`](file:///home/lakshin/code/codin-cool/arch/sot/learner.py))
- **Feedback & Reaction Logging**: Records review findings and tracks author responses.
- **Confidence Adjustment**: Reinforces (+0.05) or penalizes (-0.15) invariant confidence based on developer acceptance.
- **Convention Synthesis**: Automatically extracts codebase conventions (e.g., timeout rules, async adoption, primary HTTP client standards).
- **Symbol Contract Enrichment**: Updates symbol descriptions with observed constraints discovered and validated during review sessions.

### 6. Reviewer Integration ([`reviewer.py`](file:///home/lakshin/code/codin-cool/reviewer.py))
- Enriches the LLM prompt with blast-radius analysis and active region invariants.
- Applies the multi-tier `AntiHallucinationGrounder` pipeline before publishing reviews to GitHub.
- Automatically logs feedback and updates symbol contracts in the background.

---

## Verification Results

All 29 automated tests across 7 test suites are passing:

```text
test_docstring_request_retries_rate_limit (test_graph.GraphTests) ... ok
test_resolves_local_method_and_import_calls (test_graph.GraphTests) ... ok
test_result_is_json_serializable (test_graph.GraphTests) ... ok
test_drops_comment_on_unmodified_line (test_grounder.GrounderTests) ... ok
test_drops_empty_comment_or_invalid_structure (test_grounder.GrounderTests) ... ok
test_validates_grounded_symbol_and_call_claims (test_grounder.GrounderTests) ... ok
test_human_reaction_adjusts_confidence (test_learner.LearnerTests) ... ok
test_records_review_feedback (test_learner.LearnerTests) ... ok
test_synthesizes_invariants_from_feedback (test_learner.LearnerTests) ... ok
test_updates_symbol_contracts_from_verified_findings (test_learner.LearnerTests) ... ok
test_collects_only_added_lines (test_pr_pipeline.DiffParserTests) ... ok
test_discards_comments_outside_the_changed_lines (test_pr_pipeline.DiffParserTests) ... ok
test_delivers_email_through_smtp (test_pr_pipeline.EmailTests) ... ok
test_repository_mapping_has_precedence (test_pr_pipeline.EmailTests) ... ok
test_posts_a_submitted_inline_review (test_pr_pipeline.GitHubReviewTests) ... ok
test_accepts_a_json_array_inside_a_markdown_fence (test_pr_pipeline.ReviewerParsingTests) ... ok
test_posts_and_emails_only_validated_comments (test_pr_pipeline.ReviewerParsingTests) ... ok
test_blast_radius_detects_impacted_callers (test_region_builder.RegionBuilderTests) ... ok
test_builds_dependency_regions (test_region_builder.RegionBuilderTests) ... ok
test_format_region_context_prompt (test_region_builder.RegionBuilderTests) ... ok
test_edges_linked_correctly (test_sot_indexer.SoTIndexerTests) ... ok
test_full_index_extracts_ast_hash_and_signatures (test_sot_indexer.SoTIndexerTests) ... ok
test_incremental_index_detects_unchanged_symbols (test_sot_indexer.SoTIndexerTests) ... ok
test_edges_crud (test_sot_store.SoTStoreTests) ... ok
test_invariants_and_feedback (test_sot_store.SoTStoreTests) ... ok
test_mongo_fallback_when_unavailable (test_sot_store.SoTStoreTests) ... ok
test_regions_and_impact (test_sot_store.SoTStoreTests) ... ok
test_symbols_crud_and_persistence (test_sot_store.SoTStoreTests) ... ok
test_version_snapshots (test_sot_store.SoTStoreTests) ... ok

Ran 29 tests in 0.097s — OK
```

### Full Repository Indexing Run
Indexing `codin-cool` verified:
- Scanned 26 files, extracted 176 symbols and 97 call graph edges.
- Generated 16 versioned dependency regions with cross-module caller tracking.
