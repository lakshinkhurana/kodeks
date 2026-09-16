# Implementation Plan: Codin-Cool Review Accuracy & Context Remediation

## Goal Description

Address the critical vulnerabilities identified in [`docs/CODIN_COOL_EVALUATION_REPORT.md`](file:///home/lakshin/code/codin-cool/docs/CODIN_COOL_EVALUATION_REPORT.md), which evaluated Codin-Cool across 7 live scenarios (PR #56–#62) and scored overall review quality at **4.9 / 10**.

The goal is to eliminate **"Diff Myopia"**, eliminate **Cross-File Blindspots** (0% call graph recall), prevent **Hazardous Remediation Suggestions** (populating unreserved inventory, renaming presentation keys to adapt to bugs), catch **Dimensional Unit Mismatches**, and ensure **Dual-Channel Feedback Delivery** (diff inline comments + top-level PR summary body) so broken external callers are never silenced.

---

## User Review Required

> [!IMPORTANT]
> **Key Architecture Decisions for Review:**
> 1. **Dual-Channel Feedback Delivery:** GitHub's review API rejects inline comments on files outside the PR diff. To report broken callers in unchanged files (e.g. `notifications/dispatcher.py` in PR #59), we will deliver them via the top-level GitHub Review `body` (Markdown summary) while delivering line-specific findings via inline comments.
> 2. **Explicit Review Outcomes on Clean Diffs:** When a PR has 0 findings, Codin-Cool will post a clean summary approval comment rather than remaining completely silent, eliminating the ambiguity between "passed cleanly" and "failed/timed out silently".
> 3. **Callee Contract Resolution:** We will query SOT for external functions invoked in the diff and inject their signatures (`parameters`, `is_async`) into the prompt, enabling the model to catch synchronous calls with `await` (TC-02) and signature mismatches.

---

## Evaluation Baseline vs Target Metrics

| Metric | Current Baseline (Report) | Target Post-Remediation |
| :--- | :---: | :---: |
| **Overall Review Score** | **4.9 / 10** | **8.5+ / 10** |
| **Cross-File / Call Graph Recall** | **0.0%** | **85.0%+** |
| **Semantic Bug Recall** | **38.5%** | **80.0%+** |
| **Remediation Safety Score** | **50.0%** | **95.0%+** |
| **Silent Pass Rate on Logic Bugs** | **28.6%** | **< 5.0%** |

---

## Root Cause Analysis & Proposed Solutions

```mermaid
flowchart TD
    subgraph Current Vulnerabilities
        A[Git Diff Only] --> B[Diff Myopia: Unchanged callers ignored]
        A --> C[No Callee Contract: is_async unknown]
        A --> D[Diff Line Filter drops out-of-diff findings]
        A --> E[Prompt lacks remediation safety guardrails]
    end

    subgraph Proposed Remediation Pipeline
        F[PR Diff] --> G[Extract Modified Symbols & Invoked Calls]
        G --> H[SOT Query: Find all Callers of Modified Symbols]
        G --> I[SOT Query: Resolve Signatures of Invoked Callees]
        H & I --> J[Enriched Context Prompt]
        J --> K[Prompt with Remediation Safety & Fiscal Dimensional Rules]
        K --> L[LLM Reasoning]
        L --> M{Output Classifier}
        M -->|Line matches added diff| N[Inline PR Review Comments]
        M -->|Cross-file regression / Broken caller| O[Top-Level PR Review Summary Body]
    end
```

---

## Proposed Changes

Grouped by component and dependency order:

### 1. SOT Query Layer (`arch/sot/`)

Enhance the Source of Truth query and verifier engine to extract exact call sites for modified symbols and signature contracts for invoked callees.

#### [MODIFY] `arch/sot/store.py`
- Add `get_callers_for_symbol(repository, symbol_id)`: returns all `DependencyEdge` records pointing to `symbol_id`.
- Add `get_symbol_by_qualname(repository, name)`: lookup for functions/methods by name or suffix across the repository symbol table.

```python
def get_callers_for_symbol(self, repository: str, symbol_id: str) -> list[DependencyEdge]:
    return [e for e in self._edges.get(repository, []) if e.to_symbol == symbol_id or e.to_symbol.endswith(f".{symbol_id}")]

def find_symbols_by_name(self, repository: str, name: str) -> list[SymbolFact]:
    return [s for s in self._symbols.get(repository, {}).values() if s.name == name or s.qualname.endswith(f".{name}")]
```

#### [MODIFY] `arch/sot/verifier.py`
- Update `build_sot_context_prompt()` to extract:
  1. **Impacted Callers of Modified Functions:** Exact filenames and line numbers of callers across the entire repository.
  2. **External Callee Contracts Invoked in Diff:** Look up functions called in the added diff lines (e.g. `release_reservation`). If found in SOT, inject their exact signature:
     `- Function 'inventory_service.release_reservation': is_async=False, params=['self', 'sku', 'qty']. WARNING: Synchronous function; invoking with 'await' causes runtime TypeError.`

---

### 2. Diff & Contract Parsing (`core/`)

#### [MODIFY] `core/diff_parser.py`
- Add `extract_invoked_call_names(diff)`: lightweight AST/regex extraction of function calls added in `+` diff lines.
- Add `extract_modified_function_names(diff)`: identify which functions/methods were changed in `+` and `-` diff lines.
- Update `validate_review_comments()` to partition comments into:
  - `inline_comments`: valid lines in the diff.
  - `general_findings`: comments that reference unchanged lines or other files, redirected to the review body.

```python
@dataclass
class PartitionedReview:
    inline_comments: list[dict[str, object]]
    general_findings: list[str]
```

---

### 3. Reviewer Orchestration & Prompts (`reviewer.py`)

#### [MODIFY] `reviewer.py`
- **Revamp System Prompt:**
  - **Remediation Safety Rule:** *"Never suggest adapting presentation keys, local variable names, or caller contracts to match a corrupted callee return value. Always fix root causes at the function definition."*
  - **Resource Lifecycle Rule:** *"In rollback/compensation logic, never release, refund, or unlock resources that were never successfully acquired or reserved."*
  - **Dimensional Arithmetic Rule:** *"Check dimensional unit compatibility on financial variables (e.g. `_pct` vs `_rate`, decimal `0.08` vs percentage `8.0`). Never add percentages directly to decimals without `/ 100.0`. Verify that discounts are not deducted twice."*
  - **Side-Effect Rule:** *"Flag in-place mutation of caller arguments (e.g. `item['price'] = ...`) unless explicitly designed."*
- **Structured Output Schema:**
  Support dual output:
  ```json
  {
    "summary": "High-level summary and cross-file architectural warnings",
    "inline_comments": [
      {"file": "path", "line": 10, "comment": "..."}
    ],
    "cross_file_impacts": [
      "Modifying format_greeting broke external caller notifications/dispatcher.py:23"
    ]
  }
  ```
- **Failsafe Delivery:**
  If the model review times out or errors, post a review warning rather than remaining silent.
  If the review has 0 comments, post a clean summary approval note confirming verification.

---

### 4. GitHub Review Dispatch (`core/github_api.py`)

#### [MODIFY] `core/github_api.py`
- Update `create_pr_review`:
  Accept `summary_body: str` and `event: str = "COMMENT"`.
  When inline comments exist, submit them with the summary body.
  When only `cross_file_impacts` or general findings exist, submit a review with `body=summary_body` even if `comments=[]`.

---

## Verification Plan

### Automated Tests
Run the entire regression and unit test suite:
```bash
venv/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

Add dedicated test cases in `tests/test_evaluation_scenarios.py`:
1. **TC-01 (Cross-Function Contract):** Verify SOT informs the model of callers to `_calculate_discounts` and prevents key-renaming remediation.
2. **TC-02 (Async vs Sync):** Verify SOT flags `release_reservation` as `is_async=False` and catches `await sync_func()`.
3. **TC-04 (Cross-Module Breaking API):** Verify broken callers in unchanged files (`notifications/dispatcher.py`) are surfaced in the review summary body.
4. **TC-07 (Dimensional Analysis):** Verify arithmetic between `rate` (decimal) and `_pct` (percentage) is flagged as a dimensional conflict.
5. **Clean Pass Acknowledgement:** Verify clean diffs generate an explicit approval summary body instead of silent passes.

### Manual Live Verification
Re-run scenarios against `lakshinkhurana/test-repo` to verify higher recall, safe remediations, and zero silent passes.
