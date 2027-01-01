"""Admission and private measurement routes for the frozen paired evaluation."""

import hashlib
import hmac
import json
import os
import re

import httpx
from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from core.eval_ledger import EvaluationBudgetDenied, EvaluationLedger, EvaluationSpec
from core.github_api import DiffLimitExceeded, fetch_pr_diff, get_current_pr
from core.github_auth import get_installation_token
from core.review_checkpoint import CheckpointUnavailable, ReviewCheckpoint

router = APIRouter(prefix="/_internal/review-evaluation", include_in_schema=False)
_INDEX_HEADER = re.compile(r"index [0-9a-f]+\.\.[0-9a-f]+( [0-7]+)?\n")


def normalized_diff_sha(diff):
    # GitHub and local Git can abbreviate blob IDs to different lengths.
    normalized = "".join(line for line in diff.splitlines(keepends=True) if not _INDEX_HEADER.fullmatch(line))
    return hashlib.sha256(normalized.encode()).hexdigest()


def checkpoint_key(*identity):
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


class ReviewEvaluation:
    def __init__(self, spec, ledger, checkpoint, installation_id, token_sha256):
        self.spec = spec
        self.ledger = ledger
        self.checkpoint = checkpoint
        self.installation_id = installation_id
        self.token_sha256 = token_sha256

    @classmethod
    def configured(cls, durable):
        raw = os.getenv("KODEKS_EVAL_CONFIG")
        if raw is None or not raw.strip():
            return None
        if durable is None:
            raise RuntimeError("The paired evaluation requires the durable review database")
        try:
            spec = EvaluationSpec.parse(raw)
            installation_id = int(os.environ["KODEKS_EVAL_INSTALLATION_ID"])
            token_sha256 = os.environ["KODEKS_EVAL_CONTROL_TOKEN_SHA256"]
            if not 0 < installation_id < 2**53 or not re.fullmatch(r"[0-9a-f]{64}", token_sha256):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("Invalid paired evaluation configuration") from None
        ledger = EvaluationLedger(durable.jobs.database["review_evaluations"], spec)
        checkpoint = ReviewCheckpoint(durable.jobs.database["review_evaluation_checkpoints"])
        return cls(spec, ledger, checkpoint, installation_id, token_sha256)

    def in_repository(self, repository):
        return repository.lower() == self.spec.repository

    def is_reserved(self, pr, head_sha):
        ref = pr["head"].get("ref", "")
        return self.spec.case_id(head_sha) is not None or (
            isinstance(ref, str) and ref.startswith("kodeks-eval-")
        )

    def check_pr(self, pr, head_sha, installation_id):
        case_id = self.spec.case_id(head_sha)
        head, base = pr["head"], pr["base"]
        if (case_id is None or installation_id != self.installation_id
                or head.get("ref") != f"kodeks-eval-{self.spec.id}-{case_id.lower()}"
                or (head.get("repo") or {}).get("id") != self.spec.repository_id
                or (base.get("repo") or {}).get("id") != self.spec.repository_id
                or base.get("ref") != "main" or base["sha"] != self.spec.base_sha
                or pr.get("draft") is not False):
            raise EvaluationBudgetDenied("Pull request does not match the frozen evaluation")
        return case_id

    def check_diff(self, case_id, diff):
        if normalized_diff_sha(diff) != self.spec.cases[case_id].diff_sha256:
            raise EvaluationBudgetDenied("Pull request diff does not match the frozen evaluation")

    def key(self, case_id, arm, pr_number):
        return checkpoint_key("evaluation", self.spec.fingerprint, case_id, arm, pr_number)


def _reply(payload, status=200):
    return JSONResponse(jsonable_encoder(payload), status_code=status, headers={"Cache-Control": "private, no-store"})


def _result_reply(data):
    if data is None:
        return _reply({"status": "pending"}, 404)
    return _reply({"comments": data["comments"], **data["metadata"]})


def _ledger_reply(evaluation):
    stats = evaluation.ledger.read()
    revision = os.getenv("RENDER_GIT_COMMIT", "")
    stats["release_sha"] = revision if re.fullmatch(r"[0-9a-f]{40}", revision) else None
    return _reply(stats)


def _authorized(request):
    evaluation = getattr(request.app.state, "review_evaluation", None)
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if evaluation and scheme.lower() == "bearer" and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        if hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), evaluation.token_sha256):
            return evaluation
    return None


@router.post("/prepare")
def prepare(request: Request):
    evaluation = _authorized(request)
    if not evaluation:
        return _reply({"status": "unavailable"}, 404)
    try:
        evaluation.ledger.prepare()
        return _ledger_reply(evaluation)
    except EvaluationBudgetDenied:
        return _reply({"status": "ledger_unavailable"}, 503)


@router.get("/ledger")
def ledger(request: Request):
    evaluation = _authorized(request)
    if not evaluation:
        return _reply({"status": "unavailable"}, 404)
    try:
        return _ledger_reply(evaluation)
    except EvaluationBudgetDenied:
        return _reply({"status": "ledger_unavailable"}, 503)


@router.get("/result/{arm}/{case_id}/{pr_number}")
def result(request: Request, arm: str, case_id: str, pr_number: int):
    evaluation = _authorized(request)
    if not evaluation or arm not in {"kodeks", "diff_only"} or case_id not in evaluation.spec.cases:
        return _reply({"status": "unavailable"}, 404)
    if not 0 < pr_number < 2**53:
        return _reply({"status": "unavailable"}, 404)
    try:
        data = evaluation.checkpoint.load(evaluation.key(case_id, arm, pr_number))
    except CheckpointUnavailable:
        return _reply({"status": "checkpoint_unavailable"}, 503)
    return _result_reply(data)


@router.post("/baseline/{case_id}/{pr_number}")
def baseline(request: Request, case_id: str, pr_number: int):
    evaluation = _authorized(request)
    if not evaluation or case_id not in evaluation.spec.cases or not 0 < pr_number < 2**53:
        return _reply({"status": "unavailable"}, 404)
    spec = evaluation.spec
    owner, repo = spec.repository.split("/")
    head_sha = spec.cases[case_id].head_sha
    key = evaluation.key(case_id, "diff_only", pr_number)
    try:
        cached = evaluation.checkpoint.load(key)
    except CheckpointUnavailable:
        return _reply({"status": "checkpoint_unavailable"}, 503)
    if cached is not None:
        return _result_reply(cached)
    try:
        token = get_installation_token(evaluation.installation_id)
        pr = get_current_pr(token, owner, repo, pr_number, head_sha)
        if pr is None or evaluation.check_pr(pr, head_sha, evaluation.installation_id) != case_id:
            return _reply({"status": "out_of_scope"}, 409)
        diff = fetch_pr_diff(token, owner, repo, pr_number)
        if not diff:
            return _reply({"status": "diff_unavailable"}, 503)
        evaluation.check_diff(case_id, diff)
    except EvaluationBudgetDenied:
        return _reply({"status": "out_of_scope"}, 409)
    except DiffLimitExceeded:
        return _reply({"status": "diff_too_large"}, 409)
    except (httpx.HTTPError, ValueError, RuntimeError):
        return _reply({"status": "github_unavailable"}, 503)

    from reviewer import MAX_MODEL_INPUT_BYTES, _build_model_prompt, _checkpointed_generation, _request_llm_review

    if len(_build_model_prompt(diff).encode()) > MAX_MODEL_INPUT_BYTES:
        return _reply({"status": "diff_too_large"}, 409)
    run = _checkpointed_generation(
        evaluation.checkpoint, key,
        lambda: _request_llm_review(diff, reserve=lambda: evaluation.ledger.reserve(case_id, "diff_only")),
        diff=diff,
    )
    if not run.success:
        return _reply({"status": "baseline_incomplete", "reason": run.error, "provider_status": run.status_code},
                      503 if run.retryable else 409)
    try:
        return _result_reply(evaluation.checkpoint.load(key))
    except CheckpointUnavailable:
        return _reply({"status": "checkpoint_unavailable"}, 503)
