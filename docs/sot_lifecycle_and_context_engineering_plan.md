# Architectural Plan: Continuous SOT Lifecycle & Context Engineering

## Executive Summary

Source of Truth (SOT) indexing provides the structural and architectural context (dependency graphs, call hierarchies, upstream callers) that elevates automated PR reviews beyond shallow diff inspection.

This plan addresses three core limitations identified in the current system:
1. **Limitation B (Physical Constraint):** The server has no local repository checkouts for remote users who install the GitHub App.
2. **Problem 2A (Temporal Synchronization):** The SOT does not track repository changes over time (ignoring merged PRs and pushes to `main`).
3. **Problem 2B (Graph Drift & Ghost Symbols):** Re-indexing currently appends into an unbounded dictionary without pruning deleted functions, dead edges, or shifted line numbers.

In addition, it resolves the **Exact SHA Mismatch Trap** by shifting PR context engineering from requiring unmerged feature-branch indexing to evaluating PR diffs against the continuously updated **base branch (`main`)**.

---

## 1. Context Engineering Architecture: The Base-Branch Paradigm

### The Problem with PR Head Indexing
In the initial design, `_get_sot_context` checked:
```python
if stored_sha == pr_head_sha:
    ...
```
This created a catch-22:
- A new PR is opened on a feature branch with a unique `pr_head_sha`.
- That SHA has never been indexed before.
- To index it, the server would have to clone/download the complete feature branch before running the review, adding significant latency (10–30s) to the PR review cycle.

### The Solution: Base-Branch Context Projection
Architectural review questions are fundamentally about impact on the existing codebase:
> *"If this PR modifies `controllers/order_controller.py`, what existing subsystems, regions, and upstream callers in `main` are at risk of breaking?"*

```text
               ┌────────────────────────────────────────────────────────┐
               │              Continuous Background Tracking             │
               │  [App Install] or [Push to main]                        │
               │         ↓                                              │
               │  Ephemeral Tarball Indexing (Queue + Rate Limited)      │
               │         ↓                                              │
               │  Persist Fresh Snapshot: data/repos/<repo>/sot.json     │
               └──────────────────────────┬─────────────────────────────┘
                                          │
                                          │ (Always up-to-date SOT for main)
                                          ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        PR Review Webhook Flow                          │
│                                                                        │
│   PR #N Opened (feature branch)                                        │
│          ↓                                                             │
│   Extract changed files from diff (e.g. ['core/auth.py'])             │
│          ↓                                                             │
│   Load base branch SOT (from main)                                     │
│          ↓                                                             │
│   Project changed files onto base SOT regions & upstream callers       │
│          ↓                                                             │
│   Inject Bounded Architectural Context into LLM Prompt                 │
│          ↓                                                             │
│   Review completed with ZERO cold-start indexing latency               │
└────────────────────────────────────────────────────────────────────────┘
```

By maintaining an up-to-date SOT for the repository's default branch (`main`), any incoming PR can be enriched **instantly (<10ms)** without indexing feature branches.

### Note on PRs Targeting Non-Main Base Branches (`A -> B`)
> [!NOTE]
> **Future Enhancement: Non-Main Base Branch Handling**
> When a PR targets a non-main base branch (e.g. `feature-A -> staging`, or `branch-A -> branch-B`):
> 1. **Diff Pipeline (Unchanged):** GitHub's diff API automatically computes the three-dot diff (`merge-base(B, A)...A`), so candidate comment generation, physical line boundary validation, and inline posting work normally.
> 2. **SOT Architectural Projection (Tiered Fallback):**
>    - **Primary (Tracked Branches):** If branch `B` is a recognized long-lived branch (e.g., `staging`, `develop`), query its indexed SOT snapshot if available.
>    - **Fallback (Trunk Projection):** If branch `B` is an untracked or ephemeral feature branch, project the diff's changed files onto the **`main` branch SOT**. Because the vast majority of core modules, architectural contracts, and upstream callers originate in `main`, this catches regressions against the broader repository architecture with zero cold-start indexing latency.
>    - **Failsafe:** If no SOT is available, fall back gracefully to diff-only review.

---

## 2. Solving Limitation B: Ephemeral Tarball Indexing

When an external user installs the GitHub App, the server host has no git checkout on disk.

### Strategy: Ephemeral Archive Extraction
Rather than managing persistent git checkouts or requiring git CLI credentials on the host:
1. **Fetch Archive via GitHub REST API:**
   Call `GET /repos/{owner}/{repo}/tarball/{ref}` using the installation access token.
   GitHub streams a gzipped tarball of the entire repository at that specific commit.
2. **Stream & Extract into Ephemeral Sandbox:**
   Extract files using Python's standard `tarfile` module directly into a managed temporary directory (`tempfile.TemporaryDirectory`).
3. **Filter & Parse AST:**
   Execute `index_repository(temp_dir, repository, commit_sha=commit_sha, store=store)`.
4. **Instant Cleanup:**
   The `TemporaryDirectory` context manager guarantees automatic recursive deletion of the extracted files upon completion, ensuring zero residual disk usage.

```python
import tarfile
import tempfile
import httpx
from arch.sot.indexer import index_repository

def index_remote_repository_tarball(
    token: str,
    owner: str,
    repo: str,
    commit_sha: str = "HEAD",
    store: SourceOfTruthStore | None = None,
) -> dict:
    repository = f"{owner}/{repo}"
    url = f"https://api.github.com/repos/{owner}/{repo}/tarball/{commit_sha}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    
    with tempfile.TemporaryDirectory(prefix=f"sot_{owner}_{repo}_") as tmpdir:
        tmp_path = Path(tmpdir)
        with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            with tarfile.open(fileobj=resp.raw, mode="r|*") as tar:
                tar.extractall(path=tmp_path, filter="data")

        # GitHub tarballs nest contents inside a root directory like 'owner-repo-sha/'
        extracted_root = next(tmp_path.iterdir())
        return index_repository(extracted_root, repository, commit_sha=commit_sha, store=store)
```

---

## 3. Job Queueing, Rate Limiting & Concurrency Control

Triggering indexing across organizations or active repositories requires strict queuing and rate limiting to protect the server and avoid GitHub API abuse.

### A. Queue Architecture
Use a decoupled asynchronous worker queue (or FastAPI `BackgroundTasks` backed by an in-memory `asyncio.Queue` / worker pool):
- **Concurrency Cap:** Limit concurrent tarball downloads/parsing to a fixed maximum (e.g. `MAX_CONCURRENT_INDEXING = 2`) via `asyncio.Semaphore`.
- **Deduplication / Debouncing:**
  If a developer pushes 5 commits in rapid succession to `main`:
  Only the latest `head_commit.id` needs to be indexed. A per-repository pending job map discards intermediate commits:
  ```python
  pending_indexing_jobs: dict[str, str]  # repo -> target_sha
  ```

### B. Rate Limiting & Quotas
- **Installation Token Caching:** Cache installation tokens until expiration (typically 1 hour) in memory rather than requesting a new token for every background task.
- **Repository Size Guardrails:** Before downloading, check repository metadata via `GET /repos/{owner}/{repo}`:
  - Reject or warn on repositories exceeding a maximum size threshold (e.g. > 200 MB archive).
- **Graceful Failure:** If GitHub returns `429 Too Many Requests` or `403 Secondary Rate Limit`, back off exponentially and log a warning; PR reviews continue operating normally with diff-only fallbacks.

---

## 4. Solving Problem 2A: Event Lifecycle & Tracking Changes Over Time

Extend [`main.py`](file:///home/lakshin/code/codin-cool/main.py) to listen to repository lifecycle events:

### A. Event Matrix
| GitHub Event | Action / Condition | Triggered Action |
| :--- | :--- | :--- |
| `installation` | `created` | Queue initial baseline indexing for all accessible repositories on their default branch. |
| `installation_repositories` | `added` | Queue baseline indexing for each newly added repository. |
| `push` | `ref == "refs/heads/" + default_branch` | Queue updated snapshot indexing for `main` at `after` SHA. |
| `pull_request` | `opened`, `synchronize` | Execute PR review; enrich prompt using the latest indexed base-branch SOT. |

### B. Webhook Dispatcher Updates in `main.py`
```python
@app.post("/webhook", status_code=202)
async def webhook(request: Request, background_tasks: BackgroundTasks):
    # Signature verification...
    event = request.headers.get("X-GitHub-Event")

    if event == "push":
        payload = json.loads(body)
        ref = payload.get("ref", "")
        default_branch = (payload.get("repository") or {}).get("default_branch", "main")
        if ref == f"refs/heads/{default_branch}":
            repo_full_name = payload["repository"]["full_name"]
            after_sha = payload.get("after")
            installation_id = (payload.get("installation") or {}).get("id")
            if installation_id and after_sha:
                background_tasks.add_task(
                    enqueue_indexing_job, installation_id, repo_full_name, after_sha
                )
        return {"status": "accepted"}

    elif event in ("installation", "installation_repositories"):
        # Process onboarding of new repositories asynchronously
        ...
```

---

## 5. Solving Problem 2B: Pruning, Renames, and Graph Hygiene

The current store appends keys into `self._symbols[repo]` and `self._regions[repo]`, allowing deleted functions and phantom line-shift edges to linger indefinitely.

### A. Clean Snapshot Replacement for Main Branch
For the canonical base branch (`main`), a fresh commit represents the authoritative truth:
1. **Atomic Snapshot Swap:**
   When `index_repository()` finishes for a new commit on `main`, the symbol table, edge list, and region map for that repository are replaced atomically in the store:
   ```python
   self._symbols[repository] = fresh_symbols
   self._edges[repository] = fresh_edges
   self._regions[repository] = fresh_regions
   self._commit_shas[repository] = new_commit_sha
   self._persist()
   ```
   This immediately purges:
   - Deleted functions
   - Shifted-line duplicate edges
   - Obsolete regions

### B. Symbol Lineage & Rename Tracking
To prevent breaking knowledge hypotheses and audit trails when functions are renamed or moved:
1. Compare `previous_symbols` with `fresh_symbols`:
   - Match by `ast_hash` (the structural hash of the function body without comments/docstrings).
   - If `old_sym.ast_hash == new_sym.ast_hash` but `old_sym.id != new_sym.id`:
     Detect as a **Rename / Relocation**:
     ```python
     record_symbol_rename(repository, old_id=old_sym.id, new_id=new_sym.id)
     ```
2. **Hypothesis Migration:**
   Automatically migrate any active `KnowledgeHypothesis.evidence_files` or rule references from `old_sym.id` to `new_sym.id`, ensuring continuous learning without data corruption.

---

## 6. Implementation Phasing & Next Steps

### Phase 1: Clean Snapshot & Base-Branch Querying (Quick Win)
- Update [`reviewer.py:L179`](file:///home/lakshin/code/codin-cool/reviewer.py#L179) to query the base branch SOT instead of demanding `stored_sha == pr_head_sha`.
- Update [`arch/sot/store.py`](file:///home/lakshin/code/codin-cool/arch/sot/store.py) to support atomic snapshot replacement when indexing a new commit for a repository.

### Phase 2: Push Webhook & Continuous Indexing on Main
- Add `push` event handling to [`main.py`](file:///home/lakshin/code/codin-cool/main.py).
- When a push lands on `main`, re-index local checkout or trigger archive fetch.

### Phase 3: Ephemeral Archive Pipeline & Installation Listener
- Implement `index_remote_repository_tarball` using `httpx` and `tarfile`.
- Wire `installation` and `installation_repositories` webhook events.
- Implement in-memory debounced task queue with `asyncio.Semaphore`.

### Phase 4: Non-Main Base Branches & Multi-Branch Support (Future)
- Extract `pull_request.base.ref` and `pull_request.base.sha` in `main.py`.
- Implement tiered resolution: check for branch `B` SOT snapshot, fall back to `main` SOT trunk projection, or fail open to diff-only.

---

## 7. Verification & Testing Strategy

1. **Snapshot Hygiene Test:** Verify that indexing commit A followed by commit B (with a deleted function) leaves zero trace of the deleted function in `data/repos/<repo>/sot.json`.
2. **Base-Branch Projection Test:** Verify that opening a PR with a new branch SHA successfully pulls architectural regions from the existing `main` SOT without triggering re-indexing.
3. **Tarball Mock Test:** Unit-test the ephemeral tarball extraction pipeline using an in-memory tarball archive without requiring network calls.
4. **Queue Concurrency Test:** Verify that 10 concurrent push events for the same repository debounce down to a single indexing run of the latest SHA.
