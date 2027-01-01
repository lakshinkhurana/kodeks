from __future__ import annotations

import copy
import dataclasses
import json
import socket
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest.mock import MagicMock, patch

import mongomock
import pymongo
from bson.errors import BSONError, InvalidBSON, InvalidDocument
from pymongo import ReadPreference, WriteConcern
from pymongo.errors import AutoReconnect, DuplicateKeyError, PyMongoError, WriteConcernError
from pymongo.read_concern import ReadConcern

from core.eval_ledger import (
    MAX_SPEC_BYTES,
    EvaluationBudgetDenied,
    EvaluationBudgetUnavailable,
    EvaluationCaseSpec,
    EvaluationLedger,
    EvaluationSpec,
)

CASE_IDS = ("O01", "O02", "O03", "O04", "O05", "O06")
BASE_SHA = "a" * 40


def _make_raw_spec(
    *,
    spec_id: str = "eval-run-01",
    repository: str = "Owner/Repo",
    repository_id: int = 42,
    base_sha: str = BASE_SHA,
    case_overrides: dict[str, dict[str, str]] | None = None,
) -> str:
    cases = {
        cid: {
            "head_sha": f"{idx:01x}" * 40,
            "diff_sha256": f"{idx + 6:01x}" * 64,
        }
        for idx, cid in enumerate(CASE_IDS, start=1)
    }
    if case_overrides:
        for cid, vals in case_overrides.items():
            cases[cid] = vals
    return json.dumps(
        {
            "id": spec_id,
            "repository": repository,
            "repository_id": repository_id,
            "base_sha": base_sha,
            "cases": cases,
        }
    )


class _AtomicMongomockCollection:
    """Thread-safe wrapper simulating MongoDB server single-document atomicity on mongomock."""

    def __init__(self, col, lock: threading.RLock | None = None):
        self._col = col
        self._lock = lock or threading.RLock()

    def with_options(self, **kwargs):
        return _AtomicMongomockCollection(self._col.with_options(**kwargs), self._lock)

    def insert_one(self, *args, **kwargs):
        with self._lock:
            return self._col.insert_one(*args, **kwargs)

    def find_one(self, *args, **kwargs):
        with self._lock:
            return self._col.find_one(*args, **kwargs)

    def find_one_and_update(self, *args, **kwargs):
        with self._lock:
            return self._col.find_one_and_update(*args, **kwargs)

    def update_one(self, *args, **kwargs):
        with self._lock:
            return self._col.update_one(*args, **kwargs)

    def count_documents(self, *args, **kwargs):
        with self._lock:
            return self._col.count_documents(*args, **kwargs)

    def index_information(self, *args, **kwargs):
        with self._lock:
            return self._col.index_information(*args, **kwargs)


class _MinimalCollectionWithoutWithOptions:
    """Minimal collection double lacking with_options."""

    def __init__(self, inner):
        self._inner = inner

    def insert_one(self, *args, **kwargs):
        return self._inner.insert_one(*args, **kwargs)

    def find_one(self, *args, **kwargs):
        return self._inner.find_one(*args, **kwargs)

    def find_one_and_update(self, *args, **kwargs):
        return self._inner.find_one_and_update(*args, **kwargs)


class _FailingCollection:
    """Minimal collection double raising a PyMongoError once and counting calls."""

    def __init__(self, exc: Exception, *, fail_on: str):
        self.exc = exc
        self.fail_on = fail_on
        self.calls = {"insert_one": 0, "find_one": 0, "find_one_and_update": 0}

    def insert_one(self, *args, **kwargs):
        self.calls["insert_one"] += 1
        if self.fail_on == "insert_one":
            raise self.exc
        return None

    def find_one(self, *args, **kwargs):
        self.calls["find_one"] += 1
        if self.fail_on == "find_one":
            raise self.exc
        return None

    def find_one_and_update(self, *args, **kwargs):
        self.calls["find_one_and_update"] += 1
        if self.fail_on == "find_one_and_update":
            raise self.exc
        return None


class EvaluationSpecTests(unittest.TestCase):
    def test_parse_valid_and_canonical_lowercase_normalization(self):
        mixed_raw = json.dumps(
            {
                "cases": {
                    cid: {
                        "diff_sha256": (f"{idx + 6:01x}" * 64).upper(),
                        "head_sha": (f"{idx:01x}" * 40).upper(),
                    }
                    for idx, cid in enumerate(reversed(CASE_IDS), start=1)
                },
                "base_sha": BASE_SHA.upper(),
                "repository_id": 42,
                "repository": "MyOrg/My.Repo_1",
                "id": "Eval_Run-01.v2",
            }
        )
        # Re-build canonical matching heads for same index mapping
        canonical_cases = {
            cid: {
                "head_sha": f"{7 - idx:01x}" * 40,
                "diff_sha256": f"{13 - idx:01x}" * 64,
            }
            for idx, cid in enumerate(CASE_IDS, start=1)
        }
        lower_raw = json.dumps(
            {
                "id": "Eval_Run-01.v2",
                "repository": "myorg/my.repo_1",
                "repository_id": 42,
                "base_sha": BASE_SHA.lower(),
                "cases": canonical_cases,
            }
        )

        spec_mixed = EvaluationSpec.parse(mixed_raw)
        spec_lower = EvaluationSpec.parse(lower_raw)

        self.assertEqual(spec_mixed.id, "Eval_Run-01.v2")
        self.assertEqual(spec_mixed.repository, "myorg/my.repo_1")
        self.assertEqual(spec_mixed.repository_id, 42)
        self.assertEqual(spec_mixed.base_sha, BASE_SHA.lower())
        self.assertEqual(tuple(spec_mixed.cases.keys()), CASE_IDS)
        self.assertIsInstance(spec_mixed.cases["O01"], EvaluationCaseSpec)
        self.assertEqual(len(spec_mixed.fingerprint), 64)
        self.assertEqual(spec_mixed.fingerprint, spec_lower.fingerprint)

    def test_case_id_lookup_hit_miss_and_invalid(self):
        spec = EvaluationSpec.parse(_make_raw_spec())
        self.assertEqual(spec.case_id("1" * 40), "O01")
        self.assertEqual(spec.case_id(("6" * 40).upper()), "O06")
        self.assertIsNone(spec.case_id("f" * 40))
        self.assertIsNone(spec.case_id(BASE_SHA))
        for invalid in ("", "1" * 39, "1" * 41, "z" * 40, None, 123):
            with self.subTest(invalid=invalid):
                self.assertIsNone(spec.case_id(invalid))  # type: ignore[arg-type]

    def test_parse_rejects_duplicate_json_keys_at_all_levels(self):
        valid = _make_raw_spec()
        dup_top = '{"id": "a", "id": "b", ' + valid[1:]
        dup_escaped = '{"id": "a", "\\u0069d": "b", ' + valid[1:]
        dup_cases = valid.replace('"O01":', '"O02":', 1)
        dup_inner = valid.replace('"head_sha":', '"diff_sha256":', 1)
        for bad in (dup_top, dup_escaped, dup_cases, dup_inner):
            with self.subTest(bad=bad[:60]), self.assertRaises(ValueError):
                EvaluationSpec.parse(bad)

    def test_parse_rejects_non_string_empty_nul_and_oversized(self):
        for bad in (None, b"{}", 123, {}, "", "   ", _make_raw_spec(spec_id="ok\x00bad")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                EvaluationSpec.parse(bad)  # type: ignore[arg-type]

        # Short-circuit len(raw) > MAX_SPEC_BYTES before strip()/encode()
        for oversized_raw in (" " * (MAX_SPEC_BYTES + 1), "a" * (MAX_SPEC_BYTES + 1)):
            with self.subTest(oversized_len=len(oversized_raw)), self.assertRaises(ValueError) as ctx:
                EvaluationSpec.parse(oversized_raw)
            self.assertIn("byte size", str(ctx.exception))

        # Multi-byte UTF-8 padding exceeding MAX_SPEC_BYTES while char count < MAX_SPEC_BYTES
        big = _make_raw_spec() + (" " * MAX_SPEC_BYTES)
        self.assertGreater(len(big.encode("utf-8")), MAX_SPEC_BYTES)
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(big)

        # Exactly check multi-byte char count < MAX_SPEC_BYTES but utf-8 bytes > MAX_SPEC_BYTES
        multibyte_raw = '{"id": "' + ("\u00e9" * (MAX_SPEC_BYTES // 2 + 10)) + '"}'
        self.assertLess(len(multibyte_raw), MAX_SPEC_BYTES)
        self.assertGreater(len(multibyte_raw.encode("utf-8")), MAX_SPEC_BYTES)
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(multibyte_raw)

        # Lone UTF-16 surrogate and deeply nested JSON both raise ValueError cleanly
        with self.assertRaises(ValueError):
            EvaluationSpec.parse('{"id": "\ud800"}')
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(("[" * 1500) + ("]" * 1500))

    def test_parse_rejects_nan_and_infinity(self):
        base = json.loads(_make_raw_spec())
        for token in ("NaN", "Infinity", "-Infinity"):
            raw = json.dumps(base).replace("42", token)
            with self.subTest(token=token), self.assertRaises(ValueError):
                EvaluationSpec.parse(raw)

    def test_parse_rejects_missing_or_extra_top_level_keys_and_non_object(self):
        base = json.loads(_make_raw_spec())
        for key in list(base.keys()):
            missing = dict(base)
            del missing[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                EvaluationSpec.parse(json.dumps(missing))

        for extra_key in ("oracle", "prompt", "fingerprint", "extra"):
            extra = dict(base)
            extra[extra_key] = "unexpected"
            with self.subTest(extra=extra_key), self.assertRaises(ValueError):
                EvaluationSpec.parse(json.dumps(extra))

        for non_obj in ("[]", '"hello"', "123", "null"):
            with self.subTest(non_obj=non_obj), self.assertRaises(ValueError):
                EvaluationSpec.parse(non_obj)

    def test_parse_rejects_invalid_id(self):
        for bad_id in ("", "a" * 129, ".", "..", "a..b", "$bad", "a/b", "a b", "id\n", 123):
            with self.subTest(bad_id=bad_id), self.assertRaises(ValueError):
                EvaluationSpec.parse(_make_raw_spec(spec_id=bad_id))  # type: ignore[arg-type]

    def test_parse_rejects_invalid_repository(self):
        bad_repos = (
            "",
            "owner",
            "owner/",
            "/repo",
            "a/b/c",
            " owner/repo",
            "owner/repo ",
            "./repo",
            "owner/.",
            "../repo",
            "owner/..",
            "https://github.com/owner/repo",
            "$owner/repo",
            ("a" * 129) + "/repo",
            "owner/" + ("b" * 129),
            ("a" * 128) + "/" + ("b" * 128),
            123,
        )
        for repo in bad_repos:
            with self.subTest(repo=repo), self.assertRaises(ValueError):
                EvaluationSpec.parse(_make_raw_spec(repository=repo))  # type: ignore[arg-type]

        max_repo = ("a" * 128) + "/" + ("b" * 127)
        self.assertEqual(len(max_repo), 256)
        self.assertEqual(EvaluationSpec.parse(_make_raw_spec(repository=max_repo)).repository, max_repo)

    def test_parse_rejects_invalid_repository_id(self):
        for bad_rid in (True, False, 0, -1, -99, 1.5, "42", None, 1 << 63):
            with self.subTest(bad_rid=bad_rid), self.assertRaises(ValueError):
                EvaluationSpec.parse(_make_raw_spec(repository_id=bad_rid))  # type: ignore[arg-type]

    def test_parse_rejects_invalid_shas(self):
        for bad_base in ("", "a" * 39, "a" * 41, "g" * 40, "1" * 64, 123):
            with self.subTest(bad_base=bad_base), self.assertRaises(ValueError):
                EvaluationSpec.parse(_make_raw_spec(base_sha=bad_base))  # type: ignore[arg-type]

        for bad_head in ("", "1" * 39, "1" * 41, "z" * 40, None):
            with self.subTest(bad_head=bad_head):
                raw = _make_raw_spec(case_overrides={"O01": {"head_sha": bad_head, "diff_sha256": "7" * 64}})  # type: ignore[dict-item]
                with self.assertRaises(ValueError):
                    EvaluationSpec.parse(raw)

        for bad_diff in ("", "7" * 40, "7" * 63, "7" * 65, "g" * 64, None):
            with self.subTest(bad_diff=bad_diff):
                raw = _make_raw_spec(case_overrides={"O01": {"head_sha": "1" * 40, "diff_sha256": bad_diff}})  # type: ignore[dict-item]
                with self.assertRaises(ValueError):
                    EvaluationSpec.parse(raw)

    def test_parse_rejects_invalid_cases_and_repeated_heads(self):
        data = json.loads(_make_raw_spec())

        # Missing case
        missing_case = json.loads(_make_raw_spec())
        del missing_case["cases"]["O06"]
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(json.dumps(missing_case))

        # Extra case
        extra_case = json.loads(_make_raw_spec())
        extra_case["cases"]["O07"] = {"head_sha": "f" * 40, "diff_sha256": "f" * 64}
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(json.dumps(extra_case))

        # Extra inner key inside case
        extra_inner = json.loads(_make_raw_spec())
        extra_inner["cases"]["O01"]["oracle"] = "secret"
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(json.dumps(extra_inner))

        # Missing inner key inside case
        missing_inner = json.loads(_make_raw_spec())
        del missing_inner["cases"]["O01"]["diff_sha256"]
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(json.dumps(missing_inner))

        # Repeated head_sha across cases (case-insensitive)
        repeated = _make_raw_spec(
            case_overrides={
                "O02": {"head_sha": ("1" * 40).upper(), "diff_sha256": "8" * 64},
            }
        )
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(repeated)

        # Non-dict cases
        bad_cases = dict(data)
        bad_cases["cases"] = []
        with self.assertRaises(ValueError):
            EvaluationSpec.parse(json.dumps(bad_cases))

    def test_direct_construction_validates_fields_and_fingerprint(self):
        parsed = EvaluationSpec.parse(_make_raw_spec())
        rebuilt = EvaluationSpec(
            id=parsed.id,
            repository=parsed.repository,
            repository_id=parsed.repository_id,
            base_sha=parsed.base_sha,
            cases=dict(parsed.cases),
            fingerprint=parsed.fingerprint,
        )
        self.assertEqual(rebuilt, parsed)

        bad_kwargs_list = [
            {"id": "../bad"},
            {"repository": ("a" * 129) + "/repo"},
            {"repository": "owner/" + ("b" * 129)},
            {"repository": ("a" * 128) + "/" + ("b" * 128)},
            {"repository": "Owner/Repo"},
            {"repository_id": True},
            {"repository_id": 0},
            {"base_sha": BASE_SHA.upper()},
            {"fingerprint": "0" * 64},
            {"fingerprint": parsed.fingerprint.upper()},
            {"cases": {}},
        ]
        for kwargs in bad_kwargs_list:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                dataclasses.replace(parsed, **kwargs)  # type: ignore[arg-type]


class EvaluationLedgerTests(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.raw_col = self.client.kodeks.eval_ledger
        self.col = _AtomicMongomockCollection(self.raw_col)
        self.spec = EvaluationSpec.parse(_make_raw_spec())

    def test_missing_or_invalid_collection_fails_closed(self):
        class _MissingInsert:
            def find_one(self, *a, **kw): ...
            def find_one_and_update(self, *a, **kw): ...

        class _MissingFindOne:
            def insert_one(self, *a, **kw): ...
            def find_one_and_update(self, *a, **kw): ...

        class _MissingFindAndUpdate:
            def insert_one(self, *a, **kw): ...
            def find_one(self, *a, **kw): ...

        class _BrokenWithOptions:
            def insert_one(self, *a, **kw): ...
            def find_one(self, *a, **kw): ...
            def find_one_and_update(self, *a, **kw): ...
            def with_options(self, **kw):
                raise PyMongoError("mongodb://secret:pw@host/db")

        class _NotImplementedWithOptions(_BrokenWithOptions):
            def with_options(self, **kw):
                raise NotImplementedError("write_concern not supported secret")

        class _BsonBrokenWithOptions(_BrokenWithOptions):
            def with_options(self, **kw):
                raise InvalidDocument("secret doc failure")

        for bad_col in (
            None,
            {},
            object(),
            _MissingInsert(),
            _MissingFindOne(),
            _MissingFindAndUpdate(),
            _BrokenWithOptions(),
            _NotImplementedWithOptions(),
            _BsonBrokenWithOptions(),
        ):
            with self.subTest(bad_col=type(bad_col).__name__), self.assertRaises(EvaluationBudgetDenied) as ctx:
                EvaluationLedger(bad_col, self.spec)
            self.assertNotIn("secret", str(ctx.exception))

        # MagicMock collection double remains supported
        mock_col = MagicMock()
        mock_ledger = EvaluationLedger(mock_col, self.spec)
        mock_ledger.prepare()
        mock_col.insert_one.assert_called_once()

    def test_rejects_client_and_database_objects_without_secret_leak(self):
        class _DuckCollectionCallable:
            database = object()
            full_name = "kodeks.insert_one"
            def __call__(self, *a, **kw):
                raise AssertionError("should not be called")

        class _DuckDatabase:
            def __getattr__(self, name):
                return _DuckCollectionCallable()

        pm_client = pymongo.MongoClient(
            "mongodb://evaluser:VerySecretPass42@127.0.0.1:27017/kodeks",
            serverSelectionTimeoutMS=50,
            connectTimeoutMS=50,
        )
        try:
            pm_db = pm_client.kodeks
            mm_client = mongomock.MongoClient()
            mm_db = mm_client.kodeks
            for bad_target in (pm_client, pm_db, mm_client, mm_db, _DuckDatabase()):
                with self.subTest(target=type(bad_target).__name__), self.assertRaises(EvaluationBudgetDenied) as ctx:
                    EvaluationLedger(bad_target, self.spec)
                rendered = f"{ctx.exception} {repr(ctx.exception)}"
                for forbidden in ("evaluser", "VerySecretPass42", "127.0.0.1:27017", "mongodb://"):
                    self.assertNotIn(forbidden, rendered)
                self.assertIsNone(ctx.exception.__cause__)
        finally:
            pm_client.close()

    def test_tampered_or_unparsed_spec_fails_closed(self):
        def _tamper(field: str, value):
            clone = copy.copy(self.spec)
            object.__setattr__(clone, field, value)
            return clone

        tampered_fp = _tamper("fingerprint", "0" * 64)
        non_norm_repo = _tamper("repository", "Owner/Repo")
        non_norm_sha = _tamper("base_sha", BASE_SHA.upper())
        bad_rid = _tamper("repository_id", True)

        for bad_spec in (None, "spec", tampered_fp, non_norm_repo, non_norm_sha, bad_rid):
            with self.subTest(bad_spec=type(bad_spec).__name__), self.assertRaises(EvaluationBudgetDenied):
                EvaluationLedger(self.col, bad_spec)  # type: ignore[arg-type]

        # Mutate cases dict before passing to EvaluationLedger
        mutated_before = EvaluationSpec.parse(_make_raw_spec())
        mutated_before.cases["O01"] = EvaluationCaseSpec(head_sha="9" * 40, diff_sha256="9" * 64)
        with self.assertRaises(EvaluationBudgetDenied):
            EvaluationLedger(self.col, mutated_before)

        # Mutate cases dict AFTER constructing EvaluationLedger
        mutated_after = EvaluationSpec.parse(_make_raw_spec())
        ledger = EvaluationLedger(self.col, mutated_after)
        ledger.prepare()
        mutated_after.cases["O01"] = EvaluationCaseSpec(head_sha="9" * 40, diff_sha256="9" * 64)
        with self.assertRaises(EvaluationBudgetDenied):
            ledger.reserve("O01", "kodeks")
        with self.assertRaises(EvaluationBudgetDenied):
            ledger.read()

    def test_uses_majority_write_concern_and_primary_read_preference(self):
        calls = []
        orig_with_options = self.raw_col.with_options

        def spy_with_options(**kwargs):
            calls.append(kwargs)
            return orig_with_options(**kwargs)

        with patch.object(self.raw_col, "with_options", side_effect=spy_with_options):
            ledger = EvaluationLedger(self.raw_col, self.spec)
            ledger.prepare()

        self.assertTrue(any(c.get("write_concern") == WriteConcern(w="majority") for c in calls))
        self.assertTrue(
            any(
                c.get("read_preference") == ReadPreference.PRIMARY
                and c.get("read_concern") == ReadConcern("majority")
                for c in calls
            )
        )
        self.assertEqual(ledger._read_collection.read_preference, ReadPreference.PRIMARY)
        self.assertEqual(ledger._read_collection.read_concern, ReadConcern("majority"))

        # Minimal mock without with_options still succeeds
        minimal = _MinimalCollectionWithoutWithOptions(self.raw_col)
        ledger2 = EvaluationLedger(minimal, self.spec)
        ledger2.prepare()
        self.assertEqual(ledger2.reserve("O01", "kodeks"), 1)

    def test_no_ttl_or_destructive_cleanup(self):
        ledger = EvaluationLedger(self.col, self.spec)
        ledger.prepare()
        ledger.reserve("O01", "kodeks")
        indexes = self.raw_col.index_information()
        for info in indexes.values():
            self.assertNotIn("expireAfterSeconds", info)
        self.assertEqual(self.raw_col.count_documents({}), 1)

    def test_prepare_creates_doc_and_preserves_existing_charges_idempotently(self):
        ledger = EvaluationLedger(self.col, self.spec)
        ledger.prepare()

        doc = self.raw_col.find_one({"_id": self.spec.id})
        self.assertIsNotNone(doc)
        self.assertEqual(doc["fingerprint"], self.spec.fingerprint)
        self.assertEqual(doc["total"], 0)
        self.assertEqual(doc["arms"], {"kodeks": 0, "diff_only": 0})
        self.assertEqual(doc["debits"], [])
        for cid in CASE_IDS:
            self.assertEqual(doc["case_arms"][cid], {"kodeks": 0, "diff_only": 0})

        self.assertEqual(ledger.reserve("O01", "kodeks"), 1)
        # Re-preparing must preserve existing charges
        ledger.prepare()
        snap = ledger.read()
        self.assertEqual(snap["total"], 1)
        self.assertEqual(len(snap["attempts"]), 1)

    def test_prepare_concurrent_competing_producers_safe(self):
        def worker(i: int):
            spec = EvaluationSpec.parse(_make_raw_spec())
            ledger = EvaluationLedger(self.col, spec)
            ledger.prepare()
            return i

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(8)))

        self.assertEqual(results, list(range(8)))
        self.assertEqual(self.raw_col.count_documents({}), 1)

    def test_prepare_rejects_mismatched_spec_fingerprint_conflict(self):
        EvaluationLedger(self.col, self.spec).prepare()
        conflicting = EvaluationSpec.parse(
            _make_raw_spec(
                case_overrides={"O01": {"head_sha": "f" * 40, "diff_sha256": "7" * 64}}
            )
        )
        with self.assertRaises(EvaluationBudgetDenied):
            EvaluationLedger(self.col, conflicting).prepare()
        # Original fingerprint preserved
        self.assertEqual(self.raw_col.find_one({"_id": self.spec.id})["fingerprint"], self.spec.fingerprint)

    def test_prepare_rejects_corrupted_existing_doc(self):
        EvaluationLedger(self.col, self.spec).prepare()
        self.raw_col.update_one({"_id": self.spec.id}, {"$set": {"total": 2}})
        with self.assertRaises(EvaluationBudgetDenied):
            EvaluationLedger(self.col, self.spec).prepare()

    def test_prepare_duplicate_key_followed_by_missing_or_read_error_fails_closed(self):
        class _DupThenNone:
            def insert_one(self, *a, **kw):
                raise DuplicateKeyError("dup")
            def find_one(self, *a, **kw):
                return None
            def find_one_and_update(self, *a, **kw):
                return None

        class _DupThenReadErr(_DupThenNone):
            def __init__(self):
                self.find_calls = 0
            def find_one(self, *a, **kw):
                self.find_calls += 1
                raise AutoReconnect("mongodb://user:TopSecret123@mongo.local/db")

        with self.assertRaises(EvaluationBudgetDenied):
            EvaluationLedger(_DupThenNone(), self.spec).prepare()

        err_col = _DupThenReadErr()
        with self.assertRaises(EvaluationBudgetDenied) as ctx:
            EvaluationLedger(err_col, self.spec).prepare()
        self.assertEqual(err_col.find_calls, 1)
        self.assertNotIn("TopSecret123", f"{ctx.exception} {repr(ctx.exception)}")

    def test_real_pymongo_unreachable_fails_closed_without_uri_leak(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        client = pymongo.MongoClient(
            f"mongodb://evaluser:VerySecretPass42@127.0.0.1:{port}/kodeks",
            serverSelectionTimeoutMS=50,
            connectTimeoutMS=50,
        )
        try:
            ledger = EvaluationLedger(client.kodeks.eval_ledger, self.spec)
            for op in (ledger.prepare, ledger.read, lambda: ledger.reserve("O01", "kodeks")):
                with self.assertRaises(EvaluationBudgetDenied) as ctx:
                    op()
                rendered = f"{ctx.exception} {repr(ctx.exception)}"
                for forbidden in ("evaluser", "VerySecretPass42", f"127.0.0.1:{port}", "TopologyDescription"):
                    self.assertNotIn(forbidden, rendered)
                self.assertIsNone(ctx.exception.__cause__)
        finally:
            client.close()

    def test_reserve_before_prepare_fails_without_initializing(self):
        ledger = EvaluationLedger(self.col, self.spec)
        with self.assertRaises(EvaluationBudgetDenied):
            ledger.reserve("O01", "kodeks")
        self.assertEqual(self.raw_col.count_documents({}), 0)

    def test_reserve_case_or_arm_misuse_fails_without_db_write(self):
        failing_col = _FailingCollection(AssertionError("should not touch DB"), fail_on="never")
        ledger = EvaluationLedger(failing_col, self.spec)
        for bad_case, bad_arm in (
            ("O07", "kodeks"),
            ("o01", "kodeks"),
            ("", "kodeks"),
            ("$where", "kodeks"),
            (None, "kodeks"),
            ("O01", "baseline"),
            ("O01", "KODEKS"),
            ("O01", ""),
            ("O01", None),
        ):
            with self.subTest(bad_case=bad_case, bad_arm=bad_arm):
                with self.assertRaises(EvaluationBudgetDenied):
                    ledger.reserve(bad_case, bad_arm)  # type: ignore[arg-type]
        self.assertEqual(failing_col.calls, {"insert_one": 0, "find_one": 0, "find_one_and_update": 0})

    def test_reserve_enforces_exact_caps_and_ordinal_progression(self):
        ledger = EvaluationLedger(self.col, self.spec)
        ledger.prepare()

        ordinals = []
        # 6 cases x 3 kodeks = 18
        for cid in CASE_IDS:
            for _ in range(3):
                ordinals.append(ledger.reserve(cid, "kodeks"))
            # 4th kodeks for this case must be denied
            with self.assertRaises(EvaluationBudgetDenied):
                ledger.reserve(cid, "kodeks")

        self.assertEqual(ordinals, list(range(1, 19)))
        mid = ledger.read()
        self.assertEqual(mid["total"], 18)
        self.assertEqual(mid["arms"], {"kodeks": 18, "diff_only": 0})
        self.assertEqual(mid["remaining"]["total"], 6)
        self.assertEqual(mid["remaining"]["arms"], {"kodeks": 0, "diff_only": 6})

        # 6 cases x 1 diff_only = 6 -> total 24
        for cid in CASE_IDS:
            ordinals.append(ledger.reserve(cid, "diff_only"))
            # 2nd diff_only for this case must be denied
            with self.assertRaises(EvaluationBudgetDenied):
                ledger.reserve(cid, "diff_only")

        self.assertEqual(ordinals, list(range(1, 25)))
        final = ledger.read()
        self.assertEqual(final["total"], 24)
        self.assertEqual(final["arms"], {"kodeks": 18, "diff_only": 6})
        self.assertEqual(final["remaining"]["total"], 0)
        self.assertEqual(final["remaining"]["arms"], {"kodeks": 0, "diff_only": 0})

        for cid in CASE_IDS:
            for arm in ("kodeks", "diff_only"):
                with self.assertRaises(EvaluationBudgetDenied):
                    ledger.reserve(cid, arm)

    def test_reserve_fails_closed_on_corrupted_db_state(self):
        corruptions = [
            {"$set": {"total": -1}},
            {"$set": {"total": True}},
            {"$set": {"total": 1.5}},
            {"$set": {"arms.kodeks": -1}},
            {"$set": {"case_arms.O06.diff_only": -1}},
            {"$set": {"case_arms.O06.diff_only": True}},
            {"$set": {"debits": "not-a-list"}},
            {"$set": {"debits": [{"case_id": "O01", "arm": "kodeks", "timestamp": "t"}]}},
            {
                "$set": {
                    "total": 1,
                    "arms.kodeks": 1,
                    "case_arms.O01.kodeks": 1,
                    "debits": [{"case_id": "O01", "arm": "kodeks", "timestamp": "not-iso-timestamp"}],
                }
            },
            {"$set": {"fingerprint": "bad" + ("0" * 61)}},
        ]
        for idx, update in enumerate(corruptions):
            with self.subTest(idx=idx, update=update):
                col = mongomock.MongoClient().kodeks[f"eval_{idx}"]
                ledger = EvaluationLedger(col, self.spec)
                ledger.prepare()
                col.update_one({"_id": self.spec.id}, update)
                with self.assertRaises(EvaluationBudgetDenied):
                    ledger.reserve("O01", "kodeks")
                with self.assertRaises(EvaluationBudgetDenied):
                    ledger.read()
                with self.assertRaises(EvaluationBudgetDenied):
                    ledger.prepare()

    def test_pymongo_failures_raise_without_retry_or_secret_leak(self):
        secret_msg = "mongodb://eval_user:SuperSecretPass99@db.internal:27017/kodeks doc={'_id': 'leak'}"
        for method, exc in (
            ("insert_one", AutoReconnect(secret_msg)),
            ("insert_one", WriteConcernError(secret_msg)),
            ("insert_one", InvalidDocument(secret_msg)),
            ("insert_one", BSONError(secret_msg)),
            ("find_one", PyMongoError(secret_msg)),
            ("find_one", InvalidBSON(secret_msg)),
            ("find_one_and_update", AutoReconnect(secret_msg)),
            ("find_one_and_update", WriteConcernError(secret_msg)),
            ("find_one_and_update", InvalidDocument(secret_msg)),
            ("find_one_and_update", InvalidBSON(secret_msg)),
        ):
            with self.subTest(method=method, exc_type=type(exc).__name__):
                col = _FailingCollection(exc, fail_on=method)
                ledger = EvaluationLedger(col, self.spec)
                with self.assertRaises(EvaluationBudgetDenied) as ctx:
                    if method == "insert_one":
                        ledger.prepare()
                    elif method == "find_one":
                        ledger.read()
                    else:
                        ledger.reserve("O01", "kodeks")

                self.assertEqual(col.calls[method], 1)
                rendered = f"{ctx.exception} {repr(ctx.exception)}"
                for forbidden in ("SuperSecretPass99", "eval_user", "mongodb://", "db.internal", "leak"):
                    self.assertNotIn(forbidden, rendered)
                self.assertIsNone(ctx.exception.__cause__)

        class _DupThenBsonErr:
            def __init__(self):
                self.find_calls = 0
            def insert_one(self, *a, **kw):
                raise DuplicateKeyError("dup")
            def find_one(self, *a, **kw):
                self.find_calls += 1
                raise InvalidBSON(secret_msg)
            def find_one_and_update(self, *a, **kw):
                return None

        dup_bson_col = _DupThenBsonErr()
        with self.assertRaises(EvaluationBudgetDenied) as ctx:
            EvaluationLedger(dup_bson_col, self.spec).prepare()
        self.assertEqual(dup_bson_col.find_calls, 1)
        self.assertNotIn("SuperSecretPass99", f"{ctx.exception} {repr(ctx.exception)}")
        self.assertNotIn("leak", f"{ctx.exception} {repr(ctx.exception)}")
        self.assertIsNone(ctx.exception.__cause__)

    def test_concurrent_reserve_contention_enforces_exact_caps_and_ordinals(self):
        EvaluationLedger(self.col, self.spec).prepare()
        requests = (
            [(cid, "kodeks") for cid in CASE_IDS for _ in range(5)]
            + [(cid, "diff_only") for cid in CASE_IDS for _ in range(5)]
        )

        def attempt(item: tuple[str, str]):
            cid, arm = item
            ledger = EvaluationLedger(self.col, self.spec)
            try:
                return ("ok", ledger.reserve(cid, arm))
            except EvaluationBudgetDenied:
                return ("denied", None)

        with ThreadPoolExecutor(max_workers=12) as pool:
            outcomes = list(pool.map(attempt, requests))

        granted = sorted(val for kind, val in outcomes if kind == "ok")
        denied = [1 for kind, _ in outcomes if kind == "denied"]
        self.assertEqual(granted, list(range(1, 25)))
        self.assertEqual(len(denied), len(requests) - 24)

        snap = EvaluationLedger(self.col, self.spec).read()
        self.assertEqual(snap["total"], 24)
        self.assertEqual(snap["arms"], {"kodeks": 18, "diff_only": 6})
        self.assertEqual([a["ordinal"] for a in snap["attempts"]], list(range(1, 25)))

    def test_restart_new_ledger_instance_preserves_charges_and_ordinals(self):
        ledger1 = EvaluationLedger(self.col, self.spec)
        ledger1.prepare()
        self.assertEqual(ledger1.reserve("O01", "kodeks"), 1)
        self.assertEqual(ledger1.reserve("O01", "kodeks"), 2)
        self.assertEqual(ledger1.reserve("O01", "kodeks"), 3)
        self.assertEqual(ledger1.reserve("O02", "diff_only"), 4)

        reparsed = EvaluationSpec.parse(_make_raw_spec(repository="owner/repo"))
        ledger2 = EvaluationLedger(self.col, reparsed)
        ledger2.prepare()

        with self.assertRaises(EvaluationBudgetDenied):
            ledger2.reserve("O01", "kodeks")
        with self.assertRaises(EvaluationBudgetDenied):
            ledger2.reserve("O02", "diff_only")
        self.assertEqual(ledger2.reserve("O02", "kodeks"), 5)

        snap = ledger2.read()
        self.assertEqual(snap["total"], 5)
        self.assertEqual([a["ordinal"] for a in snap["attempts"]], [1, 2, 3, 4, 5])

    def test_read_unprepared_prepared_and_sanitized_copy(self):
        ledger = EvaluationLedger(self.col, self.spec)
        unprepared = ledger.read()
        self.assertFalse(unprepared["prepared"])
        self.assertEqual(unprepared["id"], self.spec.id)
        self.assertEqual(unprepared["repository"], self.spec.repository)
        self.assertEqual(unprepared["repository_id"], self.spec.repository_id)
        self.assertEqual(unprepared["base_sha"], self.spec.base_sha)
        self.assertEqual(unprepared["fingerprint"], self.spec.fingerprint)
        self.assertEqual(unprepared["total"], 0)
        self.assertEqual(unprepared["arms"], {"kodeks": 0, "diff_only": 0})
        self.assertEqual(unprepared["limits"], {"total": 24, "arms": {"kodeks": 18, "diff_only": 6}, "case_arms": {"kodeks": 3, "diff_only": 1}})
        self.assertEqual(unprepared["remaining"]["total"], 24)
        self.assertEqual(unprepared["attempts"], [])

        ledger.prepare()
        self.assertEqual(ledger.reserve("O03", "diff_only"), 1)
        self.assertEqual(ledger.reserve("O04", "kodeks"), 2)
        self.raw_col.update_one({"_id": self.spec.id}, {"$set": {"unexpected_secret": "leak"}})

        snap = ledger.read()
        self.assertTrue(snap["prepared"])
        self.assertNotIn("unexpected_secret", snap)
        self.assertEqual(snap["total"], 2)
        self.assertEqual(snap["arms"], {"kodeks": 1, "diff_only": 1})
        self.assertEqual(snap["case_arms"]["O03"], {"kodeks": 0, "diff_only": 1})
        self.assertEqual(snap["case_arms"]["O04"], {"kodeks": 1, "diff_only": 0})
        self.assertEqual(snap["remaining"]["case_arms"]["O03"], {"kodeks": 3, "diff_only": 0})
        self.assertEqual(len(snap["attempts"]), 2)
        self.assertEqual(snap["attempts"][0]["ordinal"], 1)
        self.assertEqual(snap["attempts"][0]["case_id"], "O03")
        self.assertEqual(snap["attempts"][0]["arm"], "diff_only")
        datetime.fromisoformat(snap["attempts"][0]["timestamp"])

        # Mutating returned dict does not affect stored state
        snap["arms"]["kodeks"] = 999
        snap["attempts"].clear()
        snap2 = ledger.read()
        self.assertEqual(snap2["arms"]["kodeks"], 1)
        self.assertEqual(len(snap2["attempts"]), 2)

    def test_read_rejects_mismatched_fingerprint_or_corrupted_doc(self):
        ledger = EvaluationLedger(self.col, self.spec)
        ledger.prepare()
        self.raw_col.update_one({"_id": self.spec.id}, {"$set": {"fingerprint": "1" * 64}})
        with self.assertRaises(EvaluationBudgetUnavailable):
            ledger.read()

    def test_unavailable_is_subclass_of_denied(self):
        self.assertTrue(issubclass(EvaluationBudgetUnavailable, EvaluationBudgetDenied))
        self.assertIsNot(EvaluationBudgetUnavailable, EvaluationBudgetDenied)

    def test_invalid_spec_and_arguments_raise_base_denied_not_unavailable(self):
        failing_col = _FailingCollection(AssertionError("should not touch DB"), fail_on="never")
        for bad_spec in (None, "bad"):
            with self.assertRaises(EvaluationBudgetDenied) as ctx:
                EvaluationLedger(failing_col, bad_spec)  # type: ignore[arg-type]
            self.assertNotIsInstance(ctx.exception, EvaluationBudgetUnavailable)

        ledger = EvaluationLedger(failing_col, self.spec)
        for bad_case, bad_arm in (("O07", "kodeks"), ("O01", "baseline"), (None, "kodeks"), ("O01", None)):
            with self.subTest(bad_case=bad_case, bad_arm=bad_arm):
                with self.assertRaises(EvaluationBudgetDenied) as ctx:
                    ledger.reserve(bad_case, bad_arm)  # type: ignore[arg-type]
                self.assertNotIsInstance(ctx.exception, EvaluationBudgetUnavailable)
        self.assertEqual(failing_col.calls, {"insert_one": 0, "find_one": 0, "find_one_and_update": 0})

    def test_storage_and_unprepared_or_corrupted_errors_raise_unavailable(self):
        # Unprepared reserve raises EvaluationBudgetUnavailable and does not initialize doc.
        ledger = EvaluationLedger(self.col, self.spec)
        with self.assertRaises(EvaluationBudgetUnavailable):
            ledger.reserve("O01", "kodeks")
        self.assertEqual(self.raw_col.count_documents({}), 0)

        # Invalid collection raises EvaluationBudgetUnavailable.
        with self.assertRaises(EvaluationBudgetUnavailable):
            EvaluationLedger(None, self.spec)

        # PyMongoError / BSONError in prepare / read / reserve raise EvaluationBudgetUnavailable.
        secret_msg = "mongodb://eval_user:SuperSecret99@mongo.internal/kodeks"
        for method, exc in (
            ("insert_one", AutoReconnect(secret_msg)),
            ("find_one", InvalidBSON(secret_msg)),
            ("find_one_and_update", WriteConcernError(secret_msg)),
        ):
            col = _FailingCollection(exc, fail_on=method)
            err_ledger = EvaluationLedger(col, self.spec)
            with self.assertRaises(EvaluationBudgetUnavailable) as ctx:
                if method == "insert_one":
                    err_ledger.prepare()
                elif method == "find_one":
                    err_ledger.read()
                else:
                    err_ledger.reserve("O01", "kodeks")
            self.assertNotIn("SuperSecret99", str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)

        # DuplicateKeyError followed by missing doc or read error in prepare raises EvaluationBudgetUnavailable.
        class _DupThenNone:
            def insert_one(self, *a, **kw):
                raise DuplicateKeyError("dup")
            def find_one(self, *a, **kw):
                return None
            def find_one_and_update(self, *a, **kw):
                return None

        with self.assertRaises(EvaluationBudgetUnavailable):
            EvaluationLedger(_DupThenNone(), self.spec).prepare()

        # Metadata mismatches (repository, repository_id, base_sha, fingerprint) raise EvaluationBudgetUnavailable.
        for bad_field in (
            {"fingerprint": "0" * 64},
            {"repository": "other/repo"},
            {"repository_id": 999999},
            {"base_sha": "b" * 40},
        ):
            with self.subTest(bad_field=bad_field):
                col = mongomock.MongoClient().kodeks.eval_mismatch
                m_ledger = EvaluationLedger(col, self.spec)
                m_ledger.prepare()
                col.update_one({"_id": self.spec.id}, {"$set": bad_field})
                with self.assertRaises(EvaluationBudgetUnavailable):
                    m_ledger.prepare()
                with self.assertRaises(EvaluationBudgetUnavailable):
                    m_ledger.read()
                with self.assertRaises(EvaluationBudgetUnavailable):
                    m_ledger.reserve("O01", "kodeks")

    def test_reserve_none_fallback_distinguishes_exhausted_vs_ambiguous_vs_corrupt(self):
        # 1. Confirmed case-arm / arm / total exhaustion raises exact EvaluationBudgetDenied (not Unavailable).
        ledger = EvaluationLedger(self.col, self.spec)
        ledger.prepare()
        for idx in range(3):
            self.assertEqual(ledger.reserve("O01", "kodeks"), idx + 1)

        with self.assertRaises(EvaluationBudgetDenied) as ctx:
            ledger.reserve("O01", "kodeks")
        self.assertNotIsInstance(ctx.exception, EvaluationBudgetUnavailable)
        self.assertEqual(ledger.read()["total"], 3)

        # Fill remaining budget to test arm and total caps.
        for cid in CASE_IDS[1:]:
            for _ in range(3):
                ledger.reserve(cid, "kodeks")
        with self.assertRaises(EvaluationBudgetDenied) as ctx:
            ledger.reserve("O02", "kodeks")
        self.assertNotIsInstance(ctx.exception, EvaluationBudgetUnavailable)

        for cid in CASE_IDS:
            ledger.reserve(cid, "diff_only")
        with self.assertRaises(EvaluationBudgetDenied) as ctx:
            ledger.reserve("O06", "diff_only")
        self.assertNotIsInstance(ctx.exception, EvaluationBudgetUnavailable)
        self.assertEqual(ledger.read()["total"], 24)

        # 2. Ambiguous None when snapshot still has room raises EvaluationBudgetUnavailable and preserves debits.
        col2 = mongomock.MongoClient().kodeks.eval_ambiguous
        ledger2 = EvaluationLedger(col2, self.spec)
        ledger2.prepare()
        self.assertEqual(ledger2.reserve("O01", "kodeks"), 1)
        before_doc = copy.deepcopy(col2.find_one({"_id": self.spec.id}))

        class _AmbiguousReserveCol:
            def __init__(self, inner):
                self._inner = inner
                self.find_calls = 0
                self.insert_calls = 0
                self.update_calls = 0

            def insert_one(self, *a, **kw):
                self.insert_calls += 1
                return self._inner.insert_one(*a, **kw)

            def find_one(self, *a, **kw):
                self.find_calls += 1
                return self._inner.find_one(*a, **kw)

            def find_one_and_update(self, *a, **kw):
                return None

            def update_one(self, *a, **kw):
                self.update_calls += 1
                return self._inner.update_one(*a, **kw)

        ambiguous_col = _AmbiguousReserveCol(col2)
        ambiguous_ledger = EvaluationLedger(ambiguous_col, self.spec)
        with self.assertRaises(EvaluationBudgetUnavailable):
            ambiguous_ledger.reserve("O01", "kodeks")
        self.assertEqual(ambiguous_col.find_calls, 1)
        self.assertEqual(ambiguous_col.insert_calls, 0)
        self.assertEqual(ambiguous_col.update_calls, 0)
        self.assertEqual(col2.find_one({"_id": self.spec.id}), before_doc)

        # 3. find_one error during reserve None fallback raises EvaluationBudgetUnavailable without retry.
        class _FallbackReadErrCol(_AmbiguousReserveCol):
            def find_one(self, *a, **kw):
                self.find_calls += 1
                raise AutoReconnect("mongodb://user:SecretPass@db.local/kodeks")

        err_fallback_col = _FallbackReadErrCol(col2)
        with self.assertRaises(EvaluationBudgetUnavailable) as ctx:
            EvaluationLedger(err_fallback_col, self.spec).reserve("O01", "kodeks")
        self.assertEqual(err_fallback_col.find_calls, 1)
        self.assertNotIn("SecretPass", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)

        # 4. Inconsistent post-update document returned by find_one_and_update raises EvaluationBudgetUnavailable.
        class _BadPostUpdateCol(_AmbiguousReserveCol):
            def find_one_and_update(self, *a, **kw):
                bad = copy.deepcopy(before_doc)
                bad["total"] = 99
                return bad

        with self.assertRaises(EvaluationBudgetUnavailable):
            EvaluationLedger(_BadPostUpdateCol(col2), self.spec).reserve("O01", "kodeks")


if __name__ == "__main__":
    unittest.main()
