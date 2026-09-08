# Implementation Plan: Safe SOT Integration into the PR Reviewer

## Goal

Connect the existing Source of Truth (SOT) system to the existing PR review pipeline as an **optional architectural-context enrichment layer**.

The existing PR review pipeline is already working and must remain functional even if SOT is missing, stale, malformed, unavailable, or fails during indexing/querying.

The desired behavior is:

```text
GitHub PR
   ↓
Existing reviewer pipeline
   ↓
Fetch diff
   ↓
Attempt SOT enrichment
   ├── SOT available and valid
   │      ↓
   │   generate architectural context
   │
   └── SOT unavailable/invalid/fails
          ↓
       no SOT context
   ↓
Existing LLM review
   ↓
Existing validation
   ↓
Existing GitHub review
```

SOT must never become a hard dependency of the review path.

---

# Critical Requirements

## 1. Do not break the existing request path

Do not modify the fundamental behavior of:

- webhook handling
- GitHub authentication
- PR retrieval
- diff retrieval
- review-comment validation
- GitHub review submission
- existing error handling unrelated to SOT

The existing diff-only reviewer must continue working exactly as before when SOT is unavailable.

---

## 2. SOT must be best-effort

Every SOT operation must be isolated behind safe failure handling.

Examples of SOT failures include:

- `sot.json` does not exist
- malformed JSON
- incompatible SOT schema
- repository directory does not exist
- local repository clone is stale
- indexing fails
- AST parsing fails
- dependency resolution fails
- SOT query fails
- filesystem permissions fail
- unexpected SOT exception
- SOT takes too long

In all of these cases:

```text
log the failure
disable SOT context for this review
continue with normal diff-only review
```

An SOT exception must never cause the PR review itself to fail.

---

# 3. Repository and commit identity must be explicit

The SOT being used for a review must correspond to the repository and PR revision being reviewed.

Do not use:

```python
commit_sha="HEAD"
```

as a substitute for the PR revision.

The reviewer must obtain the PR's actual head commit SHA from the GitHub PR data.

Conceptually:

```text
repository = owner/repo
pr_head_sha = actual PR head SHA
```

SOT lookup/indexing must use that SHA.

---

# 4. Local JSON storage

Continue using local JSON for the current implementation.

Use:

```text
data/
└── repos/
    └── <safe-repository-id>/
        └── sot.json
```

Example:

```text
data/repos/lakshinkhurana__test-repo/sot.json
```

The JSON itself must retain the canonical repository identifier:

```json
{
  "repository": "lakshinkhurana/test-repo",
  "commit_sha": "<actual-head-sha>",
  "symbols": {},
  "edges": [],
  "regions": {}
}
```

Do not introduce MongoDB in this task.

---

# 5. SOT lifecycle

For each PR review:

```text
1. Get repository name.
2. Get PR head SHA.
3. Locate repository-specific SOT file.
4. Load SOT.
5. Validate repository identity.
6. Validate commit SHA.
7. If valid:
      use SOT.
8. If missing:
      look for a local repository checkout.
9. Verify local checkout SHA.
10. Only index if checkout matches PR head SHA.
11. Persist SOT.
12. Query impacted regions.
13. Generate architectural context.
14. Inject context into the existing LLM prompt.
15. Otherwise:
      skip SOT and continue normal review.
```

---

# 6. Never use stale repository state

If a local repository exists but:

```text
local HEAD != PR head SHA
```

do not index it and do not use its SOT as if it were current.

Log something similar to:

```text
SOT unavailable: local repository is at <local-sha>, PR head is <pr-sha>
```

Then continue with the standard diff-only review.

Do not automatically perform destructive operations such as:

```bash
git reset
git checkout
git pull
git fetch
git rebase
```

as part of this task.

The SOT integration must not modify a user's local repository state.

---

# Proposed Changes

## 1. Repository-specific SOT storage resolution

Modify the SOT storage layer so the repository-specific path is deterministic.

Preferred API:

```python
get_default_store(repository: str | None = None)
```

For:

```text
lakshinkhurana/test-repo
```

resolve:

```text
data/repos/lakshinkhurana__test-repo/sot.json
```

The rest of the application must not manually construct SOT file paths.

The storage abstraction remains responsible for persistence.

Use a filesystem-safe repository identifier function. Do not allow arbitrary repository names to escape the intended `data/repos` directory.

---

# 2. Add safe SOT loading/enrichment in reviewer.py

Add a small helper responsible for SOT enrichment.

Conceptually:

```python
def _get_sot_context(
    repository: str,
    changed_files: list[str],
    pr_head_sha: str,
) -> str:
    ...
```

This function should:

1. Resolve the repository-specific store.
2. Attempt to load existing SOT.
3. Validate repository identity.
4. Validate commit SHA against the PR head SHA.
5. If valid, query impacted regions.
6. If SOT is missing, attempt to locate a local repository checkout.
7. Verify local checkout SHA.
8. Index only if checkout is already at the required PR head SHA.
9. Persist the newly generated SOT.
10. Query impacted regions.
11. Return formatted architectural context.
12. Return `""` on any recoverable SOT failure.

Keep this helper isolated from the actual review request logic.

The core reviewer should conceptually do:

```python
sot_context = _get_sot_context(
    repository,
    changed_files,
    pr_head_sha,
)

prompt = build_existing_review_prompt(
    diff=diff,
    sot_context=sot_context,
)
```

Do not make the entire review function dependent on successful SOT execution.

---

# 3. Local repository resolution

Create a dedicated resolver rather than scattering path checks around `reviewer.py`.

Potential configuration:

```text
REPOS_ROOT_DIR
```

Example:

```text
REPOS_ROOT_DIR=/home/lakshin/code
```

Then resolve a repository such as:

```text
/home/lakshin/code/test-repo
```

Do not assume the current working directory is the target repository.

Do not clone or automatically download repositories as part of this task.

Any resolved directory must:

- exist
- be a directory
- contain `.git`

Only use already-existing local repositories.

If `REPOS_ROOT_DIR` is unset, do not treat an empty environment variable as a meaningful repository root accidentally.

---

# 4. Verify git revision before indexing

Before calling:

```python
index_repository(...)
```

determine the local checkout's current commit SHA.

Use the project's existing git abstraction if one exists. Otherwise use a safe subprocess equivalent to:

```bash
git -C <repo_path> rev-parse HEAD
```

Require:

```text
local_sha == pr_head_sha
```

before indexing.

If they differ:

```text
do not index
do not use that checkout
fall back to diff-only review
```

Do not modify the local checkout.

---

# 5. Do not change the existing SOT graph model

Reuse the existing models:

```text
SymbolFact
DependencyEdge
DependencyRegion
SourceOfTruthStore
```

Do not introduce another dependency graph representation.

The pipeline remains:

```text
source files
   ↓
graph.py
   ↓
function/call extraction
   ↓
dependency resolution
   ↓
arch/sot/indexer.py
   ↓
SourceOfTruthStore
   ↓
sot.json
```

---

# 6. Validate SOT before consuming it

Before using loaded SOT data, verify at minimum:

```text
repository matches requested repository
commit_sha matches PR head SHA
symbols field exists
edges field exists
regions field exists if expected
JSON is parseable
```

Treat invalid data as unavailable.

Do not implement automatic repair of corrupted SOT in this task.

If validation fails, log the reason and use the normal diff-only review.

---

# 7. SOT context generation

Modify:

```text
arch/sot/verifier.py
```

so it generates concise architectural context from validated SOT.

The context may include:

- impacted regions
- relevant member modules
- upstream callers
- useful dependency relationships

Do not dump the entire dependency graph into the LLM prompt.

The context must be deliberately bounded.

Example:

```text
## REPOSITORY ARCHITECTURAL CONTEXT

Region: `payments_region`

Member modules:
- `payments`
- `payments.validation`

Upstream callers:
- `checkout.create_order`
- `checkout.process_payment`
```

Use bounded limits for:

- number of regions
- number of member modules
- number of upstream callers
- total context length

Prefer deterministic ordering so the generated context is stable between runs.

---

# 8. Preserve the existing LLM prompt

Do not replace the current review prompt wholesale.

Instead use:

```text
existing review instructions
+
optional SOT architectural context
+
existing diff
```

When no SOT is available:

```text
existing prompt
+
existing diff
```

The existing review behavior should remain unchanged except for the presence of additional architectural context when valid SOT is available.

Do not make unrelated prompt-engineering changes in this task.

---

# 9. Do not change LLM timeout as part of this task

Do not bundle a timeout redesign into the SOT integration.

Keep the existing timeout initially.

If a configurable timeout already exists, preserve it.

If later testing shows that the timeout needs adjustment, make that a separate change after measuring:

- prompt size
- SOT context size
- LLM latency
- provider behavior

Do not increase timeout merely to hide context-size or SOT problems.

---

# 10. Protect against context explosion

Add lightweight observability around SOT enrichment.

At minimum record:

```text
repository
PR head SHA
SOT used: true/false
SOT generated: true/false
number of regions
number of upstream callers
SOT context character length
```

Also measure total prompt size where practical.

Do not log:

- API keys
- authentication tokens
- secrets
- unnecessary full repository source
- sensitive repository content

The purpose is to determine whether SOT provides useful but bounded context.

---

# 11. Keep SOT work isolated from the core review request

Avoid restructuring the existing webhook/request architecture.

The intended dependency direction is:

```text
main.py
   ↓
reviewer.py
   ├── existing diff/review logic
   └── optional SOT enrichment
          ↓
       arch/sot/*
```

Do not introduce reverse dependencies where SOT code invokes the reviewer.

SOT should provide data/context to the reviewer, not control the review lifecycle.

---

# Verification Plan

## Test 1 — Existing behavior with no SOT

Use a repository without a SOT file.

Expected:

```text
SOT unavailable
↓
normal diff-only review
↓
review succeeds
```

This is mandatory.

---

## Test 2 — Existing valid SOT

Create or obtain:

```text
data/repos/<repo>/sot.json
```

with:

- correct repository
- correct PR head SHA
- valid symbols
- valid edges
- valid regions where applicable

Expected:

```text
SOT loaded
↓
impacted regions found
↓
architectural context generated
↓
existing review executes
```

---

## Test 3 — Missing SOT + matching local repository

Use a local checkout whose:

```text
HEAD == PR head SHA
```

Expected:

```text
SOT missing
↓
local repository found
↓
SHA verified
↓
index_repository()
↓
sot.json created
↓
SOT context generated
↓
review executes
```

Verify that the resulting JSON contains the actual PR head SHA.

---

## Test 4 — Stale local repository

Local checkout:

```text
HEAD = A
```

PR:

```text
head_sha = B
```

Expected:

```text
SOT not indexed
SOT not consumed
diff-only review
review succeeds
```

No checkout, reset, pull, fetch, or rebase should occur.

---

## Test 5 — Corrupt SOT

Create malformed JSON.

Expected:

```text
SOT load failure
↓
log
↓
diff-only review
↓
review succeeds
```

---

## Test 6 — Invalid SOT metadata

Use a valid JSON document with:

- wrong repository
- wrong commit SHA
- missing required fields

Expected:

```text
SOT rejected
↓
log reason
↓
diff-only review
↓
review succeeds
```

---

## Test 7 — SOT indexer failure

Force or simulate an indexing failure.

Expected:

```text
indexer failure
↓
log
↓
diff-only review
↓
review succeeds
```

The exception must not escape into the main review failure path.

---

## Test 8 — Correct dependency graph

Use the existing test repository containing multiple functions and dependencies.

Verify:

```text
changed function
↓
dependency region
↓
upstream callers
```

are correctly represented in the generated architectural context.

Manually verify at least several dependency relationships against the source code.

---

## Test 9 — No impacted region

Use a PR for which SOT finds no relevant region.

Expected:

```text
no architectural context
↓
normal review
```

This is not an error.

---

## Test 10 — Large test PR

Use the extensive test PR already created in the test repository.

Measure:

```text
changed files
SOT symbols
SOT edges
SOT regions
SOT context size
total prompt size
LLM latency
```

Do not judge success merely by whether the request eventually completes.

Inspect whether the generated context is:

- relevant
- bounded
- correctly grounded
- free from stale commit data

---

# Testing Safety

Before running end-to-end tests:

1. Confirm the current git branch.
2. Confirm the current git working tree.
3. Do not run destructive git operations.
4. Do not modify the test repository's branch unexpectedly.
5. Do not commit unrelated changes.
6. Do not alter production credentials or `.env` values.

If tests require a repository checkout, use an existing local checkout only.

---

# Acceptance Criteria

The implementation is complete only when all of the following are true:

1. Existing review requests continue working without SOT.
2. Valid SOT for the exact PR head SHA is used automatically.
3. Missing SOT can optionally be generated from a matching local checkout.
4. A stale local checkout is never indexed or consumed.
5. Corrupt/malformed SOT does not break reviews.
6. Invalid repository/commit metadata does not break reviews.
7. SOT indexing failures do not break reviews.
8. SOT query failures do not break reviews.
9. SOT context is bounded and does not dump the entire graph.
10. Existing review prompt behavior remains functionally intact.
11. No automatic git checkout/reset/pull/fetch/rebase operations are introduced.
12. No MongoDB or production persistence changes are introduced.
13. Existing tests pass.
14. End-to-end testing demonstrates:
    - SOT-enabled review
    - SOT-disabled/fallback review
15. SOT data is always tied to the exact repository and PR head SHA it represents.
16. No API keys, secrets, or unnecessary repository contents are added to logs.

---

# Files Allowed to Change

Prefer changes only in:

```text
reviewer.py
arch/sot/store.py
arch/sot/verifier.py
arch/sot/indexer.py
```

Only add a new helper/module if necessary.

Do not modify unrelated:

- webhook code
- authentication code
- GitHub integration
- email code
- frontend code
- deployment configuration
- production infrastructure

If an unrelated file appears necessary, stop and explain why before modifying it.

---

# Implementation Constraints

Do not:

- introduce MongoDB
- introduce Redis
- redesign the SOT schema
- rewrite the entire reviewer
- replace the existing LLM prompt wholesale
- add automatic repository cloning
- perform automatic git synchronization
- add unrelated refactors
- increase LLM timeout as a workaround
- make SOT a mandatory prerequisite for reviews

Keep the implementation minimal and reversible.

---

# Final Report

After implementation, report:

- files changed
- exact SOT storage path
- repository used for testing
- PR number
- PR head SHA
- local repository SHA
- whether the SHAs matched
- number of symbols
- number of dependency edges
- number of regions
- SOT context size
- whether SOT was successfully used
- results of no-SOT fallback testing
- results of stale-SHA testing
- results of corrupt-SOT testing
- results of invalid-metadata testing
- results of indexing-failure testing
- results of the large test PR
- existing test-suite result
- confirmation that no destructive git operations were introduced
- confirmation that no request/authentication/GitHub behavior was changed

Do not make additional architectural changes beyond this plan.

---

# Execution Rule

Before modifying code:

1. Inspect the existing SOT implementation.
2. Inspect the existing reviewer flow.
3. Identify the exact PR head SHA source.
4. Identify the current SOT storage behavior.
5. Identify where the existing prompt is constructed.
6. Present any conflicts between this plan and the current codebase before proceeding.

If the existing code structure differs from assumptions in this plan, adapt the implementation to the existing architecture rather than forcing the exact pseudocode above.

The goal is a minimal, safe integration that can be reverted cleanly.
