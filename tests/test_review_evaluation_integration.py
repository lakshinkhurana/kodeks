import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
import mongomock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import AutoReconnect

from core import review_evaluation, review_sync
from core.eval_ledger import EvaluationBudgetDenied, EvaluationLedger, EvaluationSpec
from core.github_api import find_review
from core.review_checkpoint import CheckpointUnavailable, ReviewCheckpoint
from reviewer import PROMPT, _build_model_prompt, _checkpointed_generation, _request_llm_review, process_pull_request_review


DIFF = "diff --git a/x.py b/x.py\nindex 1234567..abcdef0 100644\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
BASE = "a" * 40
REPO = "o/r"
REPO_ID = 99
INSTALLATION_ID = 42
TOKEN = "valid_control_token_" + "z" * 32
EVAL_ID = "paired-test"


def fixture_spec():
    raw = {
        "id": EVAL_ID, "repository": REPO, "repository_id": REPO_ID, "base_sha": BASE,
        "cases": {
            f"O0{number}": {"head_sha": str(number) * 40,
                           "diff_sha256": review_evaluation.normalized_diff_sha(DIFF)}
            for number in range(1, 7)
        },
    }
    return EvaluationSpec.parse(json.dumps(raw))


class EvaluationIntegrationTests(TestCase):
    def setUp(self):
        local_mongo = os.getenv("KODEKS_TEST_REAL_EVALUATION_MONGO") == "1"
        if local_mongo:
            mongo = MongoClient("mongodb://127.0.0.1:27975/?directConnection=true", timeoutMS=3500)
        else:
            mongo = mongomock.MongoClient()
        self.addCleanup(mongo.close)
        self.db = mongo["test_kodeks_evaluation_" + uuid4().hex]
        self.addCleanup(mongo.drop_database, self.db.name)
        self.spec = fixture_spec()
        self.checkpoint = ReviewCheckpoint(self.db.review_inference_checkpoints)
        self.ledger = EvaluationLedger(self.db.review_evaluations, self.spec)
        self.ledger.prepare()
        self.evaluation = review_evaluation.ReviewEvaluation(
            self.spec, self.ledger, self.checkpoint, INSTALLATION_ID, sha256(TOKEN.encode()).hexdigest(),
        )
        self.case_id = "O01"
        self.head = self.spec.cases[self.case_id].head_sha
        self.pr = {
            "draft": False, "head": {"sha": self.head, "ref": f"kodeks-eval-{EVAL_ID}-o01", "repo": {"id": REPO_ID}},
            "base": {"sha": BASE, "ref": "main", "repo": {"id": REPO_ID}},
        }
        stack = self.enterContext(ExitStack())
        stack.enter_context(patch.dict(os.environ, {"GITHUB_WEBHOOK_SECRET": "test", "MONGODB_URI": "test"}))
        self.github = stack.enter_context(patch("reviewer.get_current_pr", side_effect=lambda *_: self.pr))
        for target, value in {
            "get_installation_token": "fixture-token",
            "get_pr_base_sha": BASE,
            "fetch_pr_diff": DIFF,
            "find_review": None,
            "resolve_notification_email": None,
            "send_review_email": False,
            "_get_sot_context": "Graph context",
        }.items():
            stack.enter_context(patch("reviewer." + target, return_value=value))
        stack.enter_context(patch("core.review_sync.get_dashboard_db", return_value=self.db))
        stack.enter_context(patch("core.dashboard_store.get_dashboard_db", return_value=self.db))
        stack.enter_context(patch("core.dashboard_store._comment_links", return_value={}))
        stack.enter_context(patch.multiple("reviewer", URL="https://inference.invalid/generate", API_KEY="test"))
        self.outputs = []
        self.post = stack.enter_context(patch("reviewer.create_pr_review", return_value={"id": 123, "html_url": "https://example.invalid/review"}))
        self.provider = stack.enter_context(patch("reviewer.httpx.post", side_effect=self.generate))

    def generate(self, url, *, headers, json, timeout):
        self.assertEqual(url, "https://inference.invalid/generate")
        self.outputs.append(json["contents"][0]["parts"][0]["text"])
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": '[{"file":"x.py","line":1,"comment":"Example finding"}]'}]}}],
            "modelVersion": "gemini-fixture",
            "usageMetadata": {"promptTokenCount": 70, "candidatesTokenCount": 12, "totalTokenCount": 82},
        })

    def review(self, checkpoint=None, evaluation=None):
        return process_pull_request_review(
            INSTALLATION_ID, "o", "r", 7, self.head, repo_id=REPO_ID, retry_transient=True,
            can_publish=lambda: True, checkpoint=checkpoint or self.checkpoint,
            evaluation=evaluation or self.evaluation,
        )

    def test_dashboard_stage_failure_and_restart_reuse_saved_findings(self):
        with patch("reviewer.review_sync.stage_review", side_effect=AutoReconnect):
            failed = self.review()
        self.assertTrue(failed.retryable)
        self.post.assert_not_called()
        restarted = ReviewCheckpoint(self.db.review_inference_checkpoints)
        self.evaluation.checkpoint = restarted
        self.assertTrue(self.review(checkpoint=restarted).success)
        self.assertEqual(len(self.outputs), 1)
        self.assertEqual(self.db.suggestions.count_documents({}), 1)
        self.post.assert_called_once()

    def test_transient_github_publish_reuses_saved_findings_and_pending_record(self):
        upstream = httpx.Request("POST", "https://example.invalid/review")
        self.post.side_effect = [
            httpx.HTTPStatusError("temporary", request=upstream, response=httpx.Response(503)),
            {"id": 123, "html_url": "https://example.invalid/review"},
        ]
        self.assertTrue(self.review().retryable)
        self.assertTrue(self.review().success)
        self.assertEqual(len(self.outputs), 1)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.db.pending_reviews.count_documents({}), 1)
        self.assertEqual(self.db.suggestions.count_documents({}), 1)

    def test_frozen_head_and_base_guard(self):
        self.pr["base"]["sha"] = "b" * 40
        self.assertTrue(self.review().skipped)
        self.provider.assert_not_called()

    def test_updated_head_on_reserved_branch_is_denied(self):
        self.head = "9" * 40
        self.assertTrue(self.review().skipped)
        self.provider.assert_not_called()

    def test_ledger_unavailable_blocks_both_provider_dispatch_and_budget_repair(self):
        self.db.review_evaluations.delete_one({"_id": EVAL_ID})
        refused = self.review()
        self.assertFalse(refused.success)
        self.assertTrue(refused.retryable)
        self.provider.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual(self.db.review_evaluations.count_documents({}), 0)
        self.ledger.prepare()
        self.assertTrue(self.review().success)
        self.provider.assert_called_once()

    def test_unknown_checkpoint_save_outcome_keeps_restarted_worker_from_generating(self):
        with patch.object(self.checkpoint, "save", side_effect=CheckpointUnavailable):
            stalled = self.review()
        self.assertTrue(stalled.retryable)
        restarted = ReviewCheckpoint(self.db.review_inference_checkpoints)
        self.evaluation.checkpoint = restarted
        self.assertTrue(self.review(checkpoint=restarted).retryable)
        self.assertEqual(self.ledger.read()["total"], 1)
        self.provider.assert_called_once()
        self.post.assert_not_called()

    def test_ordinary_durable_review_uses_checkpoint_without_evaluation_debit(self):
        result = process_pull_request_review(
            INSTALLATION_ID, "elsewhere", "repository", 8, self.head, repo_id=REPO_ID, retry_transient=True,
            can_publish=lambda: True, checkpoint=self.checkpoint, evaluation=self.evaluation,
        )
        self.assertTrue(result.success)
        self.provider.assert_called_once()
        self.assertEqual(self.ledger.read()["total"], 0)
        self.assertEqual(self.db.review_inference_checkpoints.count_documents({"state": "running"}), 0)

    def test_eval_checkpoint_schema_failure_suppresses_publication_without_repeating(self):
        with patch.object(self.checkpoint, "save", side_effect=ValueError("unsafe fixture details")):
            failure = self.review()
        self.assertFalse(failure.success)
        self.assertNotIn("unsafe fixture details", failure.error)
        self.assertTrue(self.review().retryable)
        self.provider.assert_called_once()
        self.post.assert_not_called()

    def test_eval_pr_validation_before_provider_releases_lock_on_malformed_response(self):
        with patch("reviewer.get_pr_base_sha", side_effect=ValueError("unexpected fixture response")):
            self.assertTrue(self.review().retryable)
            self.assertEqual(self.ledger.read()["total"], 0)
            self.provider.assert_not_called()
        self.assertTrue(self.review().success)
        self.provider.assert_called_once()

    def test_incomplete_and_timed_out_reviews_do_not_act_as_success_markers(self):
        marker = "<!-- kodeks-review:fixture -->"
        review = {"commit_id": self.head, "user": {"type": "Bot"}}
        history = [
            {**review, "html_url": "https://example.invalid/failure", "body": f"⚠️ **Kodeks Review Incomplete:** failed\n{marker}"},
            {**review, "html_url": "https://example.invalid/timeout",
             "body": f"### Kodeks Automated Review\n\nWe are currently experiencing heavy traffic\n{marker}"},
            {**review, "html_url": "https://example.invalid/success",
             "body": f"### Kodeks Automated Review\n\nNo issues identified.\n{marker}"},
        ]
        get = httpx.Request("GET", "https://example.invalid/reviews")
        with patch("core.github_api.httpx.get", return_value=httpx.Response(200, request=get, json=history)):
            self.assertEqual(find_review("fixture-token", "o", "r", 7, self.head, marker), history[-1]["html_url"])

    def test_dashboard_result_marker_recovery_does_not_regenerate(self):
        with patch("reviewer.review_sync.finish_review", side_effect=AutoReconnect):
            self.assertTrue(self.review().success)
        pending = self.db.pending_reviews.find_one()
        self.assertIn(pending["marker"], self.post.call_args.kwargs["body"])
        with patch("reviewer.find_review", return_value="https://example.invalid/review"):
            self.assertTrue(self.review().success)
        self.post.assert_called_once()
        self.provider.assert_called_once()

    def test_two_arms_use_shared_prompt_and_model_and_auth_is_required(self):
        application = FastAPI()
        application.state.review_evaluation = self.evaluation
        application.include_router(review_evaluation.router)
        headers = {"Authorization": "Bearer " + TOKEN}
        with TestClient(application) as client:
            slug = "/_internal/review-evaluation"
            self.assertEqual(client.get(slug + "/ledger").status_code, 404)
            self.assertEqual(client.post(slug + "/baseline/O01/7").status_code, 404)
            self.assertTrue(self.review().success)
            with patch.multiple(review_evaluation, get_installation_token=lambda _: "fixture",
                                get_current_pr=lambda *_: self.pr, fetch_pr_diff=lambda *_: DIFF):
                baseline = client.post(slug + "/baseline/O01/7", headers=headers)
                self.assertEqual(baseline.status_code, 200, baseline.text)
                again = client.post(slug + "/baseline/O01/7", headers=headers)
                self.assertEqual(again.json(), baseline.json())
            graph = client.get(slug + "/result/kodeks/O01/7", headers=headers)
            self.assertEqual(graph.status_code, 200)
            self.assertEqual(graph.json()["context_state"], "graph")
            self.assertEqual(graph.json()["placement"], ["inline"])
            self.assertEqual(baseline.json()["placement"], ["inline"])
            self.assertEqual(graph.json()["evidence"]["model_version"], "gemini-fixture")
            self.assertEqual(baseline.json()["evidence"]["model_version"], "gemini-fixture")
            self.assertEqual(baseline.json()["evidence"]["usage"]["promptTokenCount"], 70)
            self.assertEqual(graph.json()["evidence"]["shared_prompt_sha256"],
                             baseline.json()["evidence"]["shared_prompt_sha256"])
        self.assertEqual(self.outputs, [_build_model_prompt(DIFF, "Graph context"), _build_model_prompt(DIFF)])
        self.assertTrue(self.outputs[0].startswith(PROMPT.strip()))
        self.assertLess(self.outputs[0].index("Graph context"), self.outputs[0].index("PR DIFF:\n\n" + DIFF))
        self.post.assert_called_once()

    def test_baseline_endpoint_enforces_assembled_prompt_budget(self):
        application = FastAPI()
        application.state.review_evaluation = self.evaluation
        application.include_router(review_evaluation.router)
        headers = {"Authorization": "Bearer " + TOKEN}
        tight_limit = len(_build_model_prompt(DIFF).encode()) - 1
        with TestClient(application) as client, patch(
            "reviewer.MAX_MODEL_INPUT_BYTES", tight_limit
        ), patch.multiple(
            review_evaluation, get_installation_token=lambda _: "fixture",
            get_current_pr=lambda *_: self.pr, fetch_pr_diff=lambda *_: DIFF,
        ):
            response = client.post("/_internal/review-evaluation/baseline/O01/7", headers=headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["status"], "diff_too_large")
        self.provider.assert_not_called()

    def test_parallel_attempts_share_total_cap_across_both_arms(self):
        def attempt(identity):
            case_id, arm = identity
            ledger = EvaluationLedger(self.db.review_evaluations, self.spec)
            try:
                result = _request_llm_review(DIFF, reserve=lambda: ledger.reserve(case_id, arm))
                return result.evidence["attempt"]
            except EvaluationBudgetDenied:
                return None
        requests = [(case_id, arm) for _ in range(12) for case_id in self.spec.cases
                    for arm in ("kodeks", "diff_only")]
        with ThreadPoolExecutor(max_workers=20) as pool:
            accepted = [ordinal for ordinal in pool.map(attempt, requests) if ordinal is not None]
        self.assertEqual(sorted(accepted), list(range(1, 25)))
        self.assertEqual(len(self.outputs), 24)
        self.assertEqual(self.provider.call_count, 24)
        self.ledger.prepare()
        for case_id, arm in requests[:12]:
            with self.assertRaises(EvaluationBudgetDenied):
                self.ledger.reserve(case_id, arm)

    def test_repeated_transient_failures_debit_three_only(self):
        self.provider.side_effect = [httpx.Response(429)] * 3
        for expected in range(1, 5):
            result = _checkpointed_generation(
                self.checkpoint, self.evaluation.key(self.case_id, "kodeks", 7),
                lambda: _request_llm_review(DIFF, reserve=lambda: self.ledger.reserve(self.case_id, "kodeks")),
            )
            self.assertFalse(result.success)
            self.assertEqual(result.retryable, expected <= 3)
        self.assertEqual(self.provider.call_count, 3)
